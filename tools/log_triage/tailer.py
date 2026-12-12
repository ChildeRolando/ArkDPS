"""Incremental reader for the desktop capture journal.

The shipped journal rotates by whole file: every 64 MiB it opens a new
``-part-NNNNNN.jsonl``, and once the directory holds 512 MiB it deletes the
oldest files outright. Anything not read before that deletion is gone. So this
tailer polls the directory, reads only complete lines, and commits them to the
database before the next rotation check can run.

Offsets are persisted per part file so a restart resumes rather than re-reading.
Re-reading is harmless anyway: ``raw`` is unique on ``(part, line_no)``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

# tools/ is not a package (no __init__.py); modules here import each other by
# plain name, so the directory has to be on sys.path however we were loaded.
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from db import line_sha, signal_of
from discovery import journal_directories
from fps import LOW_FPS, present_window, utc_timestamp

CAPTURE_NAME = re.compile(
    r'(?P<run>wpf-\d{8}-\d{6}-\d{6}-[0-9a-f]{32})(?:-part-(?P<part>\d{6,}))?\.jsonl',
    re.ASCII)

DEFAULT_POLL_SECONDS = 10.0
OFFSET_STATE_KEY = 'tailer_offsets'
MAX_LINE_BYTES = 16 * 1024 * 1024


def part_sort_key(path):
    match = CAPTURE_NAME.fullmatch(path.name)
    if match is None:
        return (2, '', 0, path.name)
    part = int(match.group('part') or 0)
    return (0, match.group('run'), part, path.name)


def discover(root):
    """All capture part files under ``root``, oldest run/part first."""
    root = Path(root)
    if not root.is_dir():
        return []
    found = [path for path in root.iterdir()
             if path.is_file() and CAPTURE_NAME.fullmatch(path.name)]
    return sorted(found, key=part_sort_key)


class Tailer:
    """Reads new lines out of capture part files and hands them to a sink.

    Several capture directories may be watched at once: each installed build
    writes its own, and evidence is deleted per directory. Offsets are keyed by
    directory *and* file name, because two builds routinely produce parts with
    identical names (same run id shape, same part number).
    """

    def __init__(self, roots, db, *, poll_seconds=DEFAULT_POLL_SECONDS, sink=None,
                 on_error=None):
        if isinstance(roots, (str, Path)):
            roots = [roots]
        self.roots = list(dict.fromkeys(Path(root).resolve() for root in roots))
        self.inputs = {}
        for root in self.roots:
            directories = journal_directories(root)
            self.inputs.update((path, directories[0]) for path in directories)
        self.db = db
        self.source_names = self._source_names()
        self.poll_seconds = poll_seconds
        self.sink = sink
        self.on_error = on_error
        self.offsets = self._load_offsets()
        self.stopped = False

    @property
    def root(self):
        """The first root, kept for callers that only watch one directory."""
        return self.roots[0] if self.roots else None

    # ------------------------------------------------------------ offsets

    def _load_offsets(self):
        try:
            raw = self.db._get_state(OFFSET_STATE_KEY)
            data = json.loads(raw) if raw else {}
            return {str(k): dict(v) for k, v in data.items()
                    if isinstance(v, dict) and isinstance(v.get('offset'), int)}
        except (ValueError, TypeError):
            return {}

    def _save_offsets(self):
        try:
            self.db._set_state(OFFSET_STATE_KEY, json.dumps(self.offsets, sort_keys=True))
        except Exception as exc:  # offsets are an optimisation, never fatal
            self._report(exc)

    def _report(self, exc):
        if self.on_error is not None:
            try:
                self.on_error(exc)
                return
            except Exception:
                pass
        print('tailer: %s: %s' % (type(exc).__name__, exc), flush=True)

    # ------------------------------------------------------------- reading

    def read_new(self, *, rescan=False):
        """One pass over every part file. Returns ``(records_read, kept_count)``.

        ``rescan`` ignores stored offsets and re-reads every file from the start.
        Records already present are skipped by the table's uniqueness, so this
        is safe; it costs I/O only. Use it after the database was rebuilt or a
        capture directory was moved, where offsets no longer describe what has
        actually been ingested.
        """
        total = 0
        kept = 0
        previous_offsets = dict(self.offsets)
        if rescan:
            self.offsets.clear()
        # Scan capture logs first so that a newly triggered FPS window can
        # keep already-written capture evidence during the same poll.
        for directory, root in sorted(self.inputs.items(), key=lambda item: item[0] != item[1]):
            for path in discover(directory):
                key = self._offset_key(root, path, fps_stream=directory != root)
                try:
                    got, took = self._read_part(path, key, rescan=rescan)
                except OSError as exc:
                    # A rotation may delete the file between listing and opening.
                    self._report(exc)
                    continue
                total += got
                kept += took
        if self.sink is not None and hasattr(self.sink, 'refresh_fps_context'):
            kept += self.sink.refresh_fps_context()
        if self.offsets != previous_offsets:
            self._save_offsets()
        return total, kept

    def _source_names(self):
        """Persist distinct source names; retain unambiguous v1 build-name keys."""
        roots = {root: os.path.normcase(str(root.resolve())) for root in self.inputs.values()}
        builds = {root: root.parents[2].name if len(root.parents) >= 3 else root.name
                  for root in roots}
        with self.db._locked(), self.db._transaction():
            assigned = json.loads(self.db._get_state('capture_sources', '{}'))
            for root, path in roots.items():
                if path in assigned:
                    continue
                name = builds[root]
                collisions = {roots[item] for item in roots if builds[item] == name}
                if len(collisions) > 1 or name in assigned.values() or not name:
                    name = '@' + hashlib.sha256(os.fsencode(path)).hexdigest()
                assigned[path] = name
            self.db._set_state('capture_sources', json.dumps(assigned, sort_keys=True))
            return {root: assigned[path] for root, path in roots.items()}

    def _offset_key(self, root, path, *, fps_stream=False):
        filename = ('fps-' if fps_stream else '') + path.name
        return self.source_names[root] + '/' + filename

    def _read_part(self, path, key=None, *, rescan=False):
        part_name = path.name
        key = key or part_name
        cursor = None if rescan else self.offsets.get(key)
        try:
            size = path.stat().st_size
        except OSError:
            return 0, 0
        if cursor is None or cursor.get('size', 0) > size:
            # New file, unknown file, or one truncated/replaced: start at zero.
            cursor = {'offset': 0, 'line': 0, 'size': 0}
        cursor = dict(cursor)
        start = cursor['offset']
        if start >= size:
            cursor['size'] = size
            self.offsets[key] = cursor
            return 0, 0

        match = CAPTURE_NAME.fullmatch(part_name)
        run = match.group('run') if match else part_name
        if key.rpartition('/')[2].startswith('fps-'):
            run = 'fps-' + run
        # Two builds produce identically named parts, so the stored identity
        # carries the directory too; otherwise one build's records would collide
        # with the other's on UNIQUE(part, line_no) and half would be dropped.
        stored_part = key
        rows = []
        scanned = total = kept = batch_bytes = 0
        line_no = int(cursor.get('line', 0))
        with path.open('rb') as stream:
            # After a long idle period expiry may have removed this part's
            # session. Restore it only when the file grows, including on v2 upgrades.
            if start and hasattr(self.sink, 'remember_header'):
                header = make_row(stream.readline(64 * 1024), run=run, part=key, line_no=0)
                if header is not None:
                    self.sink.remember_header(header)
            stream.seek(start)
            while True:
                line = stream.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                oversized = len(line) > MAX_LINE_BYTES
                if oversized:
                    while line and not line.endswith(b'\n'):
                        line = stream.readline(MAX_LINE_BYTES + 1)
                if not line or not line.endswith(b'\n'):
                    # Including an incomplete oversized line: it still occupies
                    # exactly one source position when its terminator arrives.
                    break
                if oversized:
                    line_no += 1
                    self._report(ValueError('%s 第 %d 行超过 %d 字节，已跳过'
                                            % (part_name, line_no, MAX_LINE_BYTES)))
                    cursor.update(offset=stream.tell(), line=line_no)
                    scanned += 1
                    continue
                row = make_row(line, run=run, part=stored_part, line_no=line_no)
                line_no += 1
                scanned += 1
                cursor['offset'] = stream.tell()
                cursor['line'] = line_no
                if row is not None:
                    rows.append(row)
                    batch_bytes += len(line)
                    if batch_bytes >= 4 * 1024 * 1024:
                        count, saved = self.db.ingest_capture(rows, self.sink)
                        total += count
                        kept += saved
                        rows.clear()
                        batch_bytes = 0

        if rows:
            count, saved = self.db.ingest_capture(rows, self.sink)
            total += count
            kept += saved
        if scanned:
            self.db.bump('lines_scanned', scanned)
        cursor['size'] = size
        self.offsets[key] = cursor
        return total, kept

    # -------------------------------------------------------------- driving

    def watch(self, *, once=False):
        """Poll forever (or one pass). Returns when ``stop`` was called."""
        while not self.stopped:
            try:
                total, kept = self.read_new()
            except Exception as exc:
                if once:
                    raise
                self._report(exc)
                total = kept = 0
            self.db.expire_raw()
            freed = self.db.cleanup_kept()
            self.db.check_alert()
            if self.sink is not None and hasattr(self.sink, 'tick'):
                try:
                    self.sink.tick()
                except Exception as exc:
                    self._report(exc)
            if once:
                return total, kept
            if total or freed:
                print('tailer: +%d 条，保留 %d 条，清理 %.1f MB'
                      % (total, kept, freed / 1024 ** 2), flush=True)
            deadline = time.monotonic() + self.poll_seconds
            while not self.stopped and time.monotonic() < deadline:
                time.sleep(min(0.25, self.poll_seconds))
        return 0, 0

    def stop(self):
        self.stopped = True


def parse_log_time(utc):
    """Turn an ISO-8601 UTC stamp into epoch seconds, or None if absent.

    The capture writer stamps a minority of records with `utc` (238 of 8,055 in
    one measured run), so this is a best-effort ordering key, not a guarantee.
    """
    if not isinstance(utc, str) or not utc:
        return None
    text = utc.strip().replace('Z', '+00:00')
    try:
        return datetime.fromisoformat(text).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def make_row(line, *, run, part, line_no):
    """Build a database row from one raw line, or None if it is not a record."""
    body = line.rstrip(b'\r\n')
    if not body:
        return None
    try:
        record = json.loads(body)
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    kind = record.get('kind')
    data = record.get('data')
    utc = None
    if isinstance(data, dict) and isinstance(data.get('utc'), str):
        utc = data['utc']
    elif isinstance(record.get('utc'), str):
        utc = record['utc']
    log_time = parse_log_time(utc)
    signal = signal_of(kind, data)
    if isinstance(data, dict) and kind == 'game_fps':
        utc = (data.get('window_end_utc') if data.get('source') == 'dxgi_present'
               else data.get('observed_at_utc'))
        log_time = utc_timestamp(utc)
        if log_time is None:
            utc = None
        fps = data.get('fps')
        if present_window(data) is not None:
            signal = 'game_fps fps=%g' % fps
            if fps < LOW_FPS:
                signal += ' 低帧率 掉帧 卡顿'
    elif log_time is None and kind == 'lifecycle_observation' and isinstance(data, dict):
        sample = data.get('sample')
        observed = sample.get('observed_at') if isinstance(sample, dict) else None
        if type(observed) in (int, float) and 0 < observed < 253402300799:
            log_time = observed
            utc = datetime.utcfromtimestamp(observed).isoformat() + "+00:00"
    return {
        'sha': line_sha(body),
        'run': run,
        'part': part,
        'line_no': line_no,
        'kind': kind if isinstance(kind, str) else None,
        'signal': signal,
        'utc': utc,
        'log_time': log_time,
        'raw': body,
        'record': record,
    }
