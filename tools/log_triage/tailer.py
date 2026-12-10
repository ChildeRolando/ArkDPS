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

import json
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

from db import event_time_of, line_sha, metrics_of, signal_of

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
        self.roots = [Path(root) for root in roots]
        self.db = db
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
        if rescan:
            self.offsets.clear()
        for root in self.roots:
            for path in discover(root):
                key = self._offset_key(root, path)
                try:
                    got, took = self._read_part(path, key, rescan=rescan)
                except OSError as exc:
                    # A rotation may delete the file between listing and opening.
                    self._report(exc)
                    continue
                total += got
                kept += took
        if total or rescan:
            self._save_offsets()
        return total, kept

    @staticmethod
    def _offset_key(root, path):
        """Offsets are per build: two builds reuse part names exactly.

        The capture directory is always named ``captures``, so the directory
        *name* identifies nothing; the build root (two levels up) does. The same
        string becomes the ``part`` value in the database, so ``UNIQUE(part,
        line_no)`` cannot collapse two builds' parts into one.
        """
        root = Path(root)
        build = root.parents[2].name if len(root.parts) >= 3 else str(root)
        return '%s/%s' % (build, Path(path).name)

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
        start = cursor['offset']
        if start >= size:
            cursor['size'] = size
            self.offsets[key] = cursor
            return 0, 0

        match = CAPTURE_NAME.fullmatch(part_name)
        run = match.group('run') if match else part_name
        # Two builds produce identically named parts, so the stored identity
        # carries the directory too; otherwise one build's records would collide
        # with the other's on UNIQUE(part, line_no) and half would be dropped.
        stored_part = key
        rows = []
        scannable = 0
        line_no = int(cursor.get('line', 0))
        with path.open('rb') as stream:
            stream.seek(start)
            while True:
                beginning = stream.tell()
                line = stream.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                if not line.endswith(b'\n'):
                    # A writer may be mid-line. Rewind and retry next poll.
                    stream.seek(beginning)
                    break
                if len(line) > MAX_LINE_BYTES:
                    line_no += 1
                    self._report(ValueError('%s 第 %d 行超过 %d 字节，已跳过'
                                            % (part_name, line_no, MAX_LINE_BYTES)))
                    cursor['offset'] = stream.tell()
                    cursor['line'] = line_no
                    continue
                # Stored line numbers are 1-based, like an editor and like the
                # acceptance citations; the cursor keeps counting lines read.
                row = make_row(line, run=run, part=stored_part,
                               line_no=line_no + 1)
                line_no += 1
                scannable += 1
                cursor['offset'] = stream.tell()
                cursor['line'] = line_no
                if row is not None:
                    rows.append(row)

        cursor['size'] = size
        self.offsets[key] = cursor
        if scannable:
            self.db.bump('lines_scanned', scannable)
        if not rows:
            return 0, 0
        return self._ingest(rows)

    def _ingest(self, rows):
        inserted = self.db.ingest(rows)
        if inserted:
            self.db.bump('records_ingested', len(inserted))
        if not inserted:
            return len(rows), 0
        kept = 0
        if self.sink is not None:
            try:
                kept = self.sink(inserted) or 0
            except Exception as exc:
                self._report(exc)
        return len(rows), kept

    # -------------------------------------------------------------- driving

    def watch(self, *, once=False):
        """Poll forever (or one pass). Returns when ``stop`` was called."""
        while not self.stopped:
            total, kept = self.read_new()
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
    for container in (record, data):
        if not isinstance(container, dict):
            continue
        for key in ('utc', 'observed_at_utc', 'window_end_utc'):
            stamp = container.get(key)
            if isinstance(stamp, str) and stamp:
                utc = stamp
                break
        if utc:
            break
    metrics = metrics_of(kind, data)
    return {
        'sha': line_sha(body),
        'run': run,
        'part': part,
        'line_no': line_no,
        'kind': kind if isinstance(kind, str) else None,
        'signal': signal_of(kind, data),
        'utc': utc,
        # Event time, not import time. FPS/lifecycle records only carry
        # observed_at(_utc), so parse_log_time(utc) alone would leave them
        # unsorted; event_time_of also reads those fields.
        'log_time': event_time_of(record) or parse_log_time(utc),
        'round': metrics['round'],
        'frame': metrics['frame'],
        'fps': metrics['fps'],
        'age_ms': metrics['age_ms'],
        'gap_ms': metrics['gap_ms'],
        'backlog': metrics['backlog'],
        'failure_code': metrics['failure_code'],
        'feed': metrics['feed'],
        'generation': metrics['generation'],
        'raw': body,
        'record': record,
    }
