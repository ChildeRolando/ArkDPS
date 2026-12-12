"""SQLite store for captured log records.

Two tables with different lifetimes:

``raw``
    Every record line that was written recently, zlib-compressed, with the
    SHA-256 of the original bytes. Rows expire by age, so the table stays near
    a fixed size no matter how long the capture runs. This replaces the shipped
    journal's whole-file rotation, which deleted two hours of evidence at once.

``kept``
    Copies of records a rule selected, plus the context around them. These
    survive raw expiry and are bounded by an explicit byte budget.

Every stored line keeps the original byte length and digest, so a reader can
prove that what came out is what the writer put in.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fps import CONTEXT_SECONDS, utc_timestamp

SCHEMA_VERSION = 4

FPS_MARGIN_SECONDS = CONTEXT_SECONDS
FPS_MAX_WINDOW_SECONDS = 10
FPS_CONTEXT_KINDS = frozenset(('native_performance_timing', 'native_capture_pressure',
                               'performance_timing', 'capture_health', 'lifecycle_observation',
                               'lifecycle_state'))
# A rotated or very late capture stream can outlive raw. Keep a bounded bridge
# for the newest eligible anchors after expiry (at most 32 MiB uncompressed).
FPS_ANCHOR_BRIDGE = 256
FPS_BODY_LIMIT = 128 * 1024
HEALTH_PHASES = ('stale', 'still_stale', 'recovered')


def _health_bucket(second, phase):
    # One slow but successful read can emit stale and recovered together.
    # Separate the phases by more than the entire datetime epoch range so
    # upgrading a v3 slot cannot collide with a different original second.
    if phase in HEALTH_PHASES:
        return second + (HEALTH_PHASES.index(phase) + 1) * (1 << 40)
    return second


def _game_identity(data):
    if not isinstance(data, dict):
        return {}
    return {key: data[key] for key in ('pid', 'process_created_filetime')
            if type(data.get(key)) is int and 0 < data[key] < 2**64}


def _capture_anchor(row):
    if row['kind'] not in FPS_CONTEXT_KINDS:
        return None
    data = row['record'].get('data')
    if not isinstance(data, dict):
        return None
    locator = {}
    when = utc_timestamp(row.get('utc'))
    if row['kind'] == 'capture_health' and data.get('phase') in HEALTH_PHASES:
        locator['health_phase'] = data['phase']
    # performance_timing.pid is the collector. Only the native capture
    # payload identifies the game process after a desktop reconnect.
    if row['kind'] in ('native_performance_timing', 'native_capture_pressure'):
        for field in ('async_capture', 'native'):
            for key, value in _game_identity(data.get(field)).items():
                if locator.setdefault(key, value) != value:
                    return None
    if row['kind'] == 'lifecycle_observation':
        sample = data.get('sample')
        if isinstance(sample, dict):
            stamp = sample.get('observed_at')
            if type(stamp) in (int, float) and 0 < stamp < 253402300799 and math.isfinite(stamp):
                when = stamp
                locator['observed_at'] = stamp
            context = sample.get('autochess_context')
            if type(data.get('generation')) is int:
                locator['generation'] = data['generation']
            if type(sample.get('paused')) is bool:
                locator['paused'] = sample['paused']
            for key, obj in (('frame', sample), ('round', context), ('phase', context)):
                if isinstance(obj, dict) and type(obj.get(key)) is int:
                    locator[key] = obj[key]
    if when is None:
        return None
    return when, json.dumps(locator, separators=(',', ':'))

RAW_SECONDS_DEFAULT = 30 * 60
ALERT_BYTES_DEFAULT = 6 * 1024 ** 3
LIMIT_BYTES_DEFAULT = 10 * 1024 ** 3
CLEANUP_BATCH_BYTES = 200 * 1024 ** 2
COMPRESS_LEVEL = 6

# Kept context defaults: how far back to hold raw rows around a hit. Chosen so
# that the run of empty_roster / capture_retry records before a gap in the real
# captures is inside the copy.
CONTEXT_BEFORE_DEFAULT = 200
CONTEXT_AFTER_DEFAULT = 40

_SIGNAL_FIELDS = ('code', 'error_type', 'reason', 'state', 'kind', 'previous')


def compress(raw):
    return zlib.compress(raw, COMPRESS_LEVEL)


def decompress(body):
    return zlib.decompress(body)


def line_sha(raw):
    return hashlib.sha256(raw).hexdigest()


def signal_of(kind, data):
    """A short ASCII projection of the record, for search and for the agent."""
    parts = []
    if kind:
        parts.append(str(kind))
    if isinstance(data, dict):
        for name in _SIGNAL_FIELDS:
            value = data.get(name)
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                parts.append(str(value))
        detail = data.get('read_error')
        if isinstance(detail, dict):
            parts.append(str(detail.get('type')))
            parts.append(str(detail.get('message')))
            diagnostic = detail.get('diagnostic')
            if isinstance(diagnostic, dict):
                for name in ('actual_class', 'expected_class'):
                    if name in diagnostic:
                        parts.append('%s=%s' % (name, diagnostic[name]))
        window = data.get('window_failure')
        if isinstance(window, dict):
            parts.append(str(window.get('api')))
            parts.append(str(window.get('win32_error')))
    # Keep the projection bounded and free of separators that would confuse the
    # full-text tokenizer.
    text = ' '.join(part for part in parts if part and part != 'None')
    return ' '.join(text.split())[:600]


def parse_utc(record):
    """Return the record's own UTC stamp when it carries one, else None."""
    for container in (record, record.get('data') if isinstance(record, dict) else None):
        if isinstance(container, dict):
            stamp = container.get('utc')
            if isinstance(stamp, str) and stamp:
                return stamp
    return None


KEPT_TABLE = """
CREATE TABLE IF NOT EXISTS kept (
    id        INTEGER PRIMARY KEY,
    sha       TEXT    NOT NULL,
    run       TEXT    NOT NULL,
    part      TEXT    NOT NULL,
    line_no   INTEGER NOT NULL,
    kind      TEXT,
    signal    TEXT,
    utc       TEXT,
    ingested  REAL    NOT NULL,
    raw_bytes INTEGER NOT NULL,
    body      BLOB    NOT NULL,
    rule      TEXT,
    note      TEXT,
    seed      INTEGER NOT NULL DEFAULT 0,
    agent_tag    TEXT,
    agent_keep   INTEGER,
    agent_before INTEGER,
    agent_after  INTEGER,
    agent_reason TEXT,
    agent_arm    TEXT,
    agent_at     REAL,
    agent_confidence REAL,
    agent_evidence   TEXT,
    resolved  INTEGER NOT NULL DEFAULT 0,
    kept_at   REAL    NOT NULL,
    UNIQUE(part, line_no)
)
"""


class TriageDB:
    """One SQLite file holding the hot window and the kept evidence."""

    def __init__(self, path, *, raw_seconds=RAW_SECONDS_DEFAULT,
                 alert_bytes=ALERT_BYTES_DEFAULT, limit_bytes=LIMIT_BYTES_DEFAULT,
                 alert_path=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.raw_seconds = raw_seconds
        self.alert_bytes = alert_bytes
        self.limit_bytes = limit_bytes
        self.alert_path = (Path(alert_path) if alert_path is not None
                           else self.path.parent / 'ALERT.json')
        self.connection = sqlite3.connect(str(self.path), timeout=30.0,
                                          isolation_level=None,
                                          check_same_thread=False)
        # The tailer and the analyser run on different threads and both write.
        # One connection with an explicit lock keeps their transactions from
        # interleaving, which is simpler and more predictable than a connection
        # pool when the write volume is one record at a time.
        self.lock = threading.RLock()
        self.connection.row_factory = sqlite3.Row
        try:
            self._init_schema()
        except BaseException:
            self.connection.close()
            raise

    def _locked(self):
        """Serialize access to the shared connection.

        The tailer and the analyser are separate threads and both write. Every
        public method that touches the connection takes this lock, so no
        transaction can interleave with another on the same connection.
        """
        return self.lock

    # ---------------------------------------------------------------- schema

    def _init_schema(self):
        db = self.connection
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=NORMAL')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA temp_store=MEMORY')
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS raw (
                id        INTEGER PRIMARY KEY,
                sha       TEXT    NOT NULL,
                run       TEXT    NOT NULL,
                part      TEXT    NOT NULL,
                line_no   INTEGER NOT NULL,
                kind      TEXT,
                signal    TEXT,
                utc       TEXT,
                log_time  REAL,
                ingested  REAL    NOT NULL,
                raw_bytes INTEGER NOT NULL,
                body      BLOB    NOT NULL,
                UNIQUE (part, line_no)
            );
            CREATE INDEX IF NOT EXISTS raw_ingested ON raw (ingested);
            CREATE INDEX IF NOT EXISTS raw_sha      ON raw (sha);
            CREATE INDEX IF NOT EXISTS raw_kind     ON raw (kind);

            CREATE TABLE IF NOT EXISTS state (
                name  TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS raw_fts
                USING fts5(signal, content='raw', content_rowid='id');
            CREATE VIRTUAL TABLE IF NOT EXISTS kept_fts
                USING fts5(signal, content='kept', content_rowid='id');

            CREATE TRIGGER IF NOT EXISTS raw_ai AFTER INSERT ON raw BEGIN
                INSERT INTO raw_fts (rowid, signal) VALUES (new.id, new.signal);
            END;
            CREATE TRIGGER IF NOT EXISTS raw_ad AFTER DELETE ON raw BEGIN
                INSERT INTO raw_fts (raw_fts, rowid, signal)
                    VALUES ('delete', old.id, old.signal);
            END;
            """
        )
        with self._transaction():
            self._migrate()

    @contextmanager
    def _transaction(self):
        """Join ingestion's transaction when keeping evidence in a sink callback."""
        db = self.connection
        if db.in_transaction:
            yield
            return
        db.execute('BEGIN IMMEDIATE')
        try:
            yield
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise

    def _columns(self, table):
        return {row['name'] for row in
                self.connection.execute('PRAGMA table_info(%s)' % table)}

    def _migrate(self):
        db = self.connection
        if 'log_time' not in self._columns('raw'):
            db.execute('ALTER TABLE raw ADD COLUMN log_time REAL')
        version = int(self._get_state('schema_version', 1))
        if version > SCHEMA_VERSION:
            raise ValueError(f'unsupported triage schema version {version}')
        old_columns = self._columns('kept')
        if old_columns and version < 2:
            # Keep row ids: verdicts, resolved flags and evidence links refer to them.
            db.execute('ALTER TABLE kept RENAME TO kept_v1')
            db.execute(KEPT_TABLE)
            columns = ','.join(sorted(old_columns))
            db.execute(f'INSERT INTO kept ({columns}) SELECT {columns} FROM kept_v1')
            db.execute('DROP TABLE kept_v1')
            db.execute("INSERT INTO kept_fts(kept_fts) VALUES('rebuild')")
            # Early databases may contain raw rows written before the FTS triggers.
            db.execute("INSERT INTO raw_fts(raw_fts) VALUES('rebuild')")
        else:
            db.execute(KEPT_TABLE)
        db.execute('CREATE INDEX IF NOT EXISTS raw_log_time ON raw(log_time)')
        db.execute('CREATE INDEX IF NOT EXISTS kept_seed ON kept(seed)')
        db.execute('CREATE INDEX IF NOT EXISTS kept_agent ON kept(agent_at,seed)')
        db.execute('CREATE INDEX IF NOT EXISTS kept_resolved ON kept(resolved)')
        db.execute('CREATE INDEX IF NOT EXISTS kept_kept_at ON kept(kept_at)')
        for table in ('raw', 'kept'):
            db.execute(f"CREATE INDEX IF NOT EXISTS {table}_position ON {table}"
                       "(run, substr(part,1,instr(part,'/')), length(part), part, line_no)")
        db.execute("""CREATE TRIGGER IF NOT EXISTS kept_ai AFTER INSERT ON kept BEGIN
            INSERT INTO kept_fts(rowid,signal) VALUES(new.id,new.signal); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS kept_ad AFTER DELETE ON kept BEGIN
            INSERT INTO kept_fts(kept_fts,rowid,signal) VALUES('delete',old.id,old.signal);
            END""")
        db.execute("""CREATE TABLE IF NOT EXISTS following_context (
            seed_id INTEGER PRIMARY KEY REFERENCES kept(id) ON DELETE CASCADE,
            part TEXT NOT NULL, line_no INTEGER NOT NULL, remaining INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS triage_part_session (
            part TEXT PRIMARY KEY, source TEXT NOT NULL, desktop_run_id TEXT NOT NULL,
            stream TEXT NOT NULL)""")
        db.execute('CREATE INDEX IF NOT EXISTS triage_session_parts ON triage_part_session'
                   '(source, desktop_run_id, stream, part)')
        db.execute("""CREATE TABLE IF NOT EXISTS fps_windows (
            seed_id INTEGER PRIMARY KEY REFERENCES kept(id) ON DELETE CASCADE, part TEXT NOT NULL,
            start_utc TEXT, end_utc TEXT, start REAL, end REAL, dirty INTEGER NOT NULL DEFAULT 1)""")
        db.execute('CREATE INDEX IF NOT EXISTS fps_window_time ON fps_windows(part,start)')
        db.execute('CREATE INDEX IF NOT EXISTS fps_window_dirty ON fps_windows(seed_id) WHERE dirty=1')
        db.execute("""CREATE TABLE IF NOT EXISTS fps_anchors (
            part TEXT NOT NULL, line_no INTEGER NOT NULL, run TEXT NOT NULL, kind TEXT NOT NULL,
            at REAL NOT NULL, locator TEXT NOT NULL, sha TEXT NOT NULL, raw_bytes INTEGER NOT NULL,
            ingested REAL NOT NULL, retired INTEGER NOT NULL DEFAULT 0, spare_body BLOB,
            PRIMARY KEY(part,line_no))""")
        db.execute('CREATE INDEX IF NOT EXISTS fps_anchor_clock ON fps_anchors(part,at)')
        db.execute('CREATE INDEX IF NOT EXISTS fps_anchor_age ON fps_anchors(ingested) WHERE retired=0')
        db.execute('CREATE INDEX IF NOT EXISTS fps_anchor_bridge ON fps_anchors(ingested) WHERE retired=1')
        db.execute("""CREATE TRIGGER IF NOT EXISTS raw_drop_fps_anchor AFTER DELETE ON raw BEGIN
            DELETE FROM fps_anchors WHERE part=old.part AND line_no=old.line_no AND retired=0; END""")
        db.execute("""CREATE TABLE IF NOT EXISTS fps_links (
            seed_id INTEGER NOT NULL REFERENCES fps_windows(seed_id) ON DELETE CASCADE,
            kind TEXT NOT NULL, bucket INTEGER NOT NULL, part TEXT NOT NULL, line_no INTEGER NOT NULL,
            at REAL NOT NULL, locator TEXT NOT NULL, sha TEXT NOT NULL, raw_bytes INTEGER NOT NULL,
            kept_id INTEGER REFERENCES kept(id) ON DELETE SET NULL,
            PRIMARY KEY(seed_id,kind,bucket))""")
        db.execute('CREATE INDEX IF NOT EXISTS fps_link_record ON fps_links(kept_id)')
        if version < 3 and old_columns:
            self._index_existing_captures()
        if version == 3:
            self._split_health_phases()
        self._set_state('schema_version', str(SCHEMA_VERSION))

    def _split_health_phases(self):
        """Restore v3 same-second transitions when their source still survives."""
        db = self.connection
        for row in db.execute("""SELECT a.rowid,a.sha,coalesce(a.spare_body,r.body) AS body
                FROM fps_anchors a LEFT JOIN raw r ON a.part=r.part AND a.line_no=r.line_no
                WHERE a.kind='capture_health'"""):
            locator = self._health_locator(row)
            if locator:
                db.execute('UPDATE fps_anchors SET locator=? WHERE rowid=?',
                           (json.dumps(locator), row['rowid']))
        for row in db.execute("""SELECT l.rowid,l.sha,l.bucket,k.body FROM fps_links l
                LEFT JOIN kept k ON k.id=l.kept_id WHERE l.kind='capture_health'"""):
            locator = self._health_locator(row)
            if locator:
                db.execute('UPDATE fps_links SET bucket=?,locator=? WHERE rowid=?',
                           (_health_bucket(row['bucket'], locator['health_phase']),
                            json.dumps(locator), row['rowid']))
        db.execute("UPDATE fps_windows SET dirty=1 WHERE seed_id IN "
                   "(SELECT seed_id FROM fps_links WHERE kind='capture_health')")
        self.refresh_fps_context()

    @staticmethod
    def _health_locator(row):
        if row['body'] is None:
            return None
        raw = decompress(row['body'])
        if line_sha(raw) != row['sha']:
            return None
        phase = json.loads(raw)['data'].get('phase')
        return {'health_phase': phase} if phase in HEALTH_PHASES else None

    def _index_existing_captures(self):
        """Upgrade the hot window without rescanning files, replaying rules or moving offsets."""
        kinds = (*FPS_CONTEXT_KINDS, 'log_header')
        sql = 'SELECT * FROM raw WHERE kind IN (%s)' % ','.join('?' for _ in kinds)
        for existing in self.connection.execute(sql, kinds):
            row = dict(existing)
            body = decompress(row.pop('body'))
            if line_sha(body) != row['sha']:
                continue
            row['record'] = json.loads(body)
            if row['kind'] == 'log_header':
                self.remember_header(row)
            else:
                self._index_anchor(row, row['raw_bytes'], row['ingested'])

    def _get_state(self, name, default=None):
        row = self.connection.execute(
            'SELECT value FROM state WHERE name = ?', (name,)).fetchone()
        return row['value'] if row is not None else default

    def _set_state(self, name, value):
        self.connection.execute(
            'INSERT INTO state (name, value) VALUES (?, ?) '
            'ON CONFLICT(name) DO UPDATE SET value = excluded.value', (name, str(value)))

    def close(self):
        self.connection.close()

    # --------------------------------------------------------------- counters

    def bump(self, name, amount=1):
        """Add to a persistent counter. Survives restarts; totals are cumulative."""
        with self._locked():
            self.connection.execute(
                'INSERT INTO state (name, value) VALUES (?, ?) '
                'ON CONFLICT(name) DO UPDATE SET value = '
                'CAST(CAST(value AS INTEGER) + ? AS TEXT)',
                ('counter:' + name, int(amount), int(amount)))

    def counter(self, name):
        raw = self._get_state('counter:' + name, '0')
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0

    def counters(self):
        names = ('lines_scanned', 'records_ingested', 'errors_found', 'kept_records',
                 'analysed', 'analysis_failed')
        return {name: self.counter(name) for name in names}

    def status(self, *, rule_ids=None, analyse_rules=None):
        """One snapshot of everything an operator wants to see at a glance.

        ``analyse_rules`` mirrors the analyser's ``only_rules`` filter: when it
        is given, ``seeds_unjudged`` counts only seeds the analyser will actually
        pick up, and ``seeds_excluded`` counts the rest. Without it the panel
        said "2 待分析" while the agent was idle — true only if you knew those
        two rules were filtered out.
        """
        with self._locked():
            budget = self.budget()
            annotation = self.annotation_stats()
            encountered, rules = {}, {}
            if rule_ids:
                placeholders = ','.join('?' * len(rule_ids))
                for row in self.connection.execute(
                        'SELECT rule, COUNT(*) AS n FROM kept '
                        'WHERE seed = 1 AND rule IN (%s) GROUP BY rule' % placeholders,
                        list(rule_ids)):
                    rules[row['rule']] = row['n']
            seed_total = self.connection.execute(
                'SELECT COUNT(*) FROM kept WHERE seed = 1').fetchone()[0]
            unjudged = self.connection.execute(
                'SELECT COUNT(*) FROM kept WHERE seed = 1 AND agent_at IS NULL').fetchone()[0]
            excluded = 0
            if analyse_rules:
                placeholders = ','.join('?' * len(analyse_rules))
                unjudged = self.connection.execute(
                    'SELECT COUNT(*) FROM kept WHERE seed = 1 AND agent_at IS NULL '
                    'AND rule IN (%s)' % placeholders, list(analyse_rules)).fetchone()[0]
                excluded = self.connection.execute(
                    'SELECT COUNT(*) FROM kept WHERE seed = 1 AND agent_at IS NULL '
                    'AND rule NOT IN (%s)' % placeholders,
                    list(analyse_rules)).fetchone()[0]
            counters = self.counters()
            resolved = self.connection.execute(
                'SELECT COUNT(*) FROM kept WHERE resolved = 1').fetchone()[0]
        return {
            'counters': counters,
            'budget': budget,
            'seeds_total': seed_total,
            'seeds_unjudged': unjudged,
            'seeds_excluded': excluded,
            'kept_resolved': resolved,
            'agent_tags': annotation,
            'rules_hit': rules,
            'encountered': encountered,
        }

    def status_line(self, *, rule_ids=None, analyse_rules=None):
        """The status as one dense line, for a clocked console panel."""
        snap = self.status(rule_ids=rule_ids, analyse_rules=analyse_rules)
        counters, budget = snap['counters'], snap['budget']
        mib = 1024 ** 2
        gib = 1024 ** 3
        # Use the counter, not the tag histogram: the histogram includes rows
        # labelled in earlier runs, while this figure means "judged by this
        # tool's analyser so far".
        analysed = counters['analysed']
        if budget['kept_bytes'] >= 100 * mib:
            permanent = '%.1f MB' % (budget['kept_bytes'] / mib)
        else:
            permanent = '%.0f KB' % (budget['kept_bytes'] / 1024.0)
        if budget['raw_bytes'] >= 100 * mib:
            temporary = '%.1f MB' % (budget['raw_bytes'] / mib)
        else:
            temporary = '%.0f KB' % (budget['raw_bytes'] / 1024.0)
        return (
            '扫描 %(lines)d 行 | 入库 %(records)d | 规则命中 %(errors)d | '
            '留存 %(kept_records)d 条 | 已分析 %(analysed)d 失败 %(failed)d | '
            '待分析 %(pending)d%(excluded)s | 临时 %(temporary)s / %(raw_min).0f 分钟 | '
            '永久 %(permanent)s（%(pct).1f%% of %(limit_gb).0f GB）'
            % {
                'lines': counters['lines_scanned'],
                'records': counters['records_ingested'],
                'errors': counters['errors_found'],
                'kept_records': counters['kept_records'],
                'analysed': analysed,
                'failed': counters['analysis_failed'],
                'pending': snap['seeds_unjudged'],
                'excluded': ('（另有 %d 组未启用）' % snap['seeds_excluded']
                             if snap['seeds_excluded'] else ''),
                'temporary': temporary,
                'raw_min': budget['raw_seconds'] / 60.0,
                'permanent': permanent,
                'pct': 100.0 * budget['kept_bytes'] / max(budget['kept_limit_bytes'], 1),
                'limit_gb': budget['kept_limit_bytes'] / gib,
            })

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    # ------------------------------------------------------------ ingestion

    def _dirty_fps_windows(self, part, low, high):
        """Only revisit FPS windows an arriving capture batch overlaps."""
        self.connection.execute(
            """UPDATE fps_windows SET dirty=1 WHERE part IN (
                SELECT f.part FROM triage_part_session c JOIN triage_part_session f
                ON f.source=c.source AND f.desktop_run_id=c.desktop_run_id
                WHERE c.part=? AND c.stream='capture' AND f.stream='fps')
                AND start BETWEEN ? AND ? AND end>=?""",
            (part, low - FPS_MARGIN_SECONDS - FPS_MAX_WINDOW_SECONDS,
             high + FPS_MARGIN_SECONDS, low - FPS_MARGIN_SECONDS))

    def remember_header(self, row):
        data = row['record'].get('data')
        if row['kind'] != 'log_header' or not isinstance(data, dict):
            return
        desktop_run = data.get('desktop_run_id')
        if isinstance(desktop_run, str) and re.fullmatch('[0-9a-f]{32}', desktop_run):
            stream = 'fps' if data.get('source') == 'game_fps' else 'capture'
            self.remember_part_session(row['part'], desktop_run, stream)

    def remember_part_session(self, part, desktop_run_id, stream):
        """Only a writer's header can pair the two independently named journals."""
        if not isinstance(desktop_run_id, str) or not desktop_run_id or stream not in ('capture', 'fps'):
            return
        with self._locked(), self._transaction():
            db = self.connection
            changed = db.execute('INSERT OR IGNORE INTO triage_part_session VALUES(?,?,?,?)',
                                 (part, part.rpartition('/')[0], desktop_run_id, stream)).rowcount
            if not changed:
                return
            if stream == 'fps':
                db.execute('UPDATE fps_windows SET dirty=1 WHERE part=?', (part,))
            else:
                low, high = db.execute('SELECT min(at),max(at) FROM fps_anchors WHERE part=?',
                                       (part,)).fetchone()
                if low is not None:
                    self._dirty_fps_windows(part, low, high)

    def _index_anchor(self, row, size, first_seen):
        anchor = _capture_anchor(row)
        if anchor is None:
            return None
        when, locator = anchor
        added = self.connection.execute(
            """INSERT INTO fps_anchors(part,line_no,run,kind,at,locator,sha,raw_bytes,ingested)
            VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(part,line_no) DO UPDATE SET
            retired=0, spare_body=NULL, ingested=excluded.ingested
            WHERE fps_anchors.retired=1 AND fps_anchors.sha=excluded.sha""",
            (row['part'], row['line_no'], row['run'], row['kind'], when, locator,
             row['sha'], size, first_seen)).rowcount
        return when if added else None

    def _insert_raw(self, rows, revisit):
        inserted, visited = [], []
        changed_clocks = {}
        now = time.time()
        db = self.connection
        for row in rows:
            raw = row['raw']
            cursor = db.execute(
                'INSERT OR IGNORE INTO raw '
                '(sha, run, part, line_no, kind, signal, utc, log_time, ingested, raw_bytes, body) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (row['sha'], row['run'], row['part'], row['line_no'], row['kind'], row['signal'],
                 row['utc'], row.get('log_time'), now, len(raw), compress(raw)))
            first_seen = now
            if cursor.rowcount:
                item = (cursor.lastrowid, row)
                inserted.append(item)
                visited.append(item)
            elif revisit:
                old = db.execute('SELECT id,sha,ingested FROM raw WHERE part=? AND line_no=?',
                                 (row['part'], row['line_no'])).fetchone()
                if old['sha'] != row['sha']:
                    raise ValueError('changed capture bytes at %s line %d' % (row['part'], row['line_no']))
                visited.append((old['id'], row))
                first_seen = old['ingested']
            else:
                continue
            when = self._index_anchor(row, len(raw), first_seen)
            if when is not None:
                low, high = changed_clocks.get(row['part'], (when, when))
                changed_clocks[row['part']] = min(low, when), max(high, when)
        for part, (low, high) in changed_clocks.items():
            self._dirty_fps_windows(part, low, high)
        return inserted, visited

    def ingest(self, rows):
        """Return the newly inserted (raw id, record) pairs."""
        with self._locked(), self._transaction():
            inserted, _ = self._insert_raw(rows, False)
            return inserted

    def ingest_capture(self, rows, sink):
        """Commit raw, rule hits and following context together before advancing the tail."""
        with self._locked(), self._transaction():
            inserted, visited = self._insert_raw(rows, sink is not None)
            kept = (sink(visited) or 0) if sink is not None else 0
            self.bump('records_ingested', len(inserted))
            return len(rows), kept

    # ------------------------------------------------------------- retention

    def expire_raw(self, now=None):
        """Drop raw rows older than the window. Kept rows are untouched."""
        with self._locked(), self._transaction():
            cutoff = (now if now is not None else time.time()) - self.raw_seconds
            db = self.connection
            # A process can exit after ingest commits but before a scan finishes.
            self.refresh_fps_context()
            # Allow a late FPS stream to find a bounded tail of already expired
            # capture records, even across process restart and file rotation.
            db.execute("""UPDATE fps_anchors SET retired=1, spare_body=(
                SELECT body FROM raw WHERE part=fps_anchors.part AND line_no=fps_anchors.line_no
                AND sha=fps_anchors.sha AND raw_bytes<=?) WHERE rowid IN (
                SELECT rowid FROM fps_anchors WHERE retired=0 AND ingested<?
                ORDER BY ingested DESC,at DESC LIMIT ?)""", (FPS_BODY_LIMIT, cutoff, FPS_ANCHOR_BRIDGE))
            cursor = db.execute('DELETE FROM raw WHERE ingested < ?', (cutoff,))
            db.execute("""DELETE FROM fps_anchors WHERE rowid IN (SELECT rowid FROM fps_anchors
                WHERE retired=1 ORDER BY ingested DESC,at DESC LIMIT -1 OFFSET ?)""", (FPS_ANCHOR_BRIDGE,))
            if cursor.rowcount:
                # A delayed FPS stream can have an expired header but no
                # first sample yet. Keep it while its paired anchors survive.
                db.execute("""DELETE FROM triage_part_session WHERE
                    NOT EXISTS (SELECT 1 FROM raw WHERE raw.part=triage_part_session.part) AND
                    NOT EXISTS (SELECT 1 FROM kept WHERE kept.part=triage_part_session.part) AND
                    NOT EXISTS (SELECT 1 FROM fps_anchors WHERE fps_anchors.part=triage_part_session.part)
                    AND (stream <> 'fps' OR NOT EXISTS (
                        SELECT 1 FROM triage_part_session p JOIN fps_anchors a ON p.part=a.part
                        WHERE p.source=triage_part_session.source AND p.stream='capture'
                        AND p.desktop_run_id=triage_part_session.desktop_run_id))""")
            return cursor.rowcount

    def budget(self):
        with self._locked():
            kept = self.connection.execute(
                'SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(body)), 0) AS b FROM kept').fetchone()
            raw = self.connection.execute(
                'SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(body)), 0) AS b FROM raw').fetchone()
            return {
                'kept_records': kept['n'],
                'kept_bytes': kept['b'],
                'kept_alert_bytes': self.alert_bytes,
                'kept_limit_bytes': self.limit_bytes,
                'raw_records': raw['n'],
                'raw_bytes': raw['b'],
                'raw_seconds': self.raw_seconds,
            }

    def cleanup_kept(self, limit_bytes=None):
        """Delete kept evidence until the table fits.

        Resolved evidence goes first, oldest first; unresolved only after all
        resolved evidence is gone.
        """
        with self._locked():
            limit = self.limit_bytes if limit_bytes is None else limit_bytes
            db = self.connection
            total = db.execute('SELECT COALESCE(SUM(LENGTH(body)), 0) FROM kept').fetchone()[0]
            freed = 0
            while total > limit:
                batch, size = [], 0
                for row in db.execute(
                        'SELECT id, LENGTH(body) AS n FROM kept '
                        'ORDER BY resolved DESC, kept_at ASC, id ASC LIMIT 2000'):
                    batch.append(row['id'])
                    size += row['n']
                    if size >= CLEANUP_BATCH_BYTES:
                        break
                if not batch:
                    break
                db.execute('BEGIN IMMEDIATE')
                try:
                    db.executemany('DELETE FROM kept WHERE id = ?', [(i,) for i in batch])
                    db.execute('COMMIT')
                except Exception:
                    db.execute('ROLLBACK')
                    raise
                total -= size
                freed += size
            return freed

    def check_alert(self):
        """Write ALERT.json when kept crosses the alert line. Returns the state."""
        with self._locked():
            used = self.connection.execute(
                'SELECT COALESCE(SUM(LENGTH(body)), 0) FROM kept').fetchone()[0]
            level = ('limit' if used >= self.limit_bytes else
                     'alert' if used >= self.alert_bytes else 'ok')
            previous = self._get_state('alert_level', 'ok')
            if level != previous:
                self._set_state('alert_level', level)
                if level in ('alert', 'limit'):
                    self._write_alert(level, used)
                    notify('ArkDPS 日志留存已达 %s（%.1f GB）' % (
                        '上限，开始自动清理' if level == 'limit' else '报警线', used / 1024 ** 3))
            return {'level': level, 'bytes': used,
                    'alert_bytes': self.alert_bytes, 'limit_bytes': self.limit_bytes}

    def _write_alert(self, level, used):
        payload = {
            'level': level,
            'bytes': used,
            'alert_bytes': self.alert_bytes,
            'limit_bytes': self.limit_bytes,
            'at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            'message': ('留存已达报警线，请决定是否清理' if level == 'alert'
                        else '留存已达上限，已按已解决优先、同类最旧优先自动清理'),
        }
        try:
            self.alert_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError:
            pass

    def alerts(self):
        with self._locked():
            try:
                return json.loads(self.alert_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return {'level': 'ok', 'bytes': self.budget()['kept_bytes']}

    # ---------------------------------------------------------------- keeping

    def _neighbours(self, table, point, count, *, following, columns='id, part, line_no'):
        """Find neighbours in journal order within one source and run, across parts."""
        if count <= 0:
            return []
        part = point['part']
        # Source keys contain no slash; filenames include the run id followed by
        # a zero-padded part number. Length sorts the unnumbered and longer parts.
        source = part.rpartition('/')[0]
        source = source + '/' if source else ''
        op, order = ('>', 'ASC') if following else ('<', 'DESC')
        return self.connection.execute(
            f"SELECT {columns} FROM {table} WHERE run=? AND substr(part,1,instr(part,'/'))=? "
            f"AND (length(part), part, line_no) {op} (?,?,?) "
            f"ORDER BY length(part) {order}, part {order}, line_no {order} LIMIT ?",
            (point['run'], source, len(part), part, point['line_no'], int(count))).fetchall()

    def _ordered_window(self, table, anchor, before, after, columns):
        left = self._neighbours(table, anchor, before, following=False, columns=columns)
        right = self._neighbours(table, anchor, after, following=True, columns=columns)
        return [*reversed(left), anchor, *right]

    def _keep_row(self, raw_id, *, seed=False, rule=None, note=None):
        db = self.connection
        inserted = db.execute(
            'INSERT INTO kept '
            '(sha,run,part,line_no,kind,signal,utc,ingested,raw_bytes,body,seed,rule,note,kept_at) '
            'SELECT sha,run,part,line_no,kind,signal,utc,ingested,raw_bytes,body,?,?,?,? '
            'FROM raw WHERE id=? ON CONFLICT(part,line_no) DO NOTHING',
            (int(seed), rule, note, time.time(), raw_id))
        if inserted.rowcount or not seed:
            return inserted.rowcount
        # A previously copied context row is now a seed. Keep prior verdicts.
        return db.execute(
            'UPDATE kept SET seed=1, rule=?, note=? WHERE seed=0 AND (part,line_no)='
            '(SELECT part,line_no FROM raw WHERE id=?)', (rule, note, raw_id)).rowcount

    def keep_ids(self, raw_ids, *, rule='manual', note=None,
                 before=CONTEXT_BEFORE_DEFAULT, after=CONTEXT_AFTER_DEFAULT, labels=None):
        """Retain every hit plus the union of its windows; resume unfinished right windows."""
        labels = labels or {}
        db = self.connection
        with self._locked(), self._transaction():
            added = 0
            context_ids = set()
            new_hits = 0
            for raw_id in sorted(set(raw_ids)):
                point = db.execute('SELECT run,part,line_no FROM raw WHERE id=?', (raw_id,)).fetchone()
                if point is None:
                    continue
                own_rule, own_note = labels.get(raw_id, (rule, note))
                new_hits += self._keep_row(raw_id, seed=True, rule=own_rule, note=own_note)
                left = self._neighbours('raw', point, before, following=False)
                right = self._neighbours('raw', point, after, following=True)
                context_ids.update(row['id'] for row in left)
                context_ids.update(row['id'] for row in right)
                if len(right) < after:
                    last = right[-1] if right else point
                    db.execute('INSERT INTO following_context(seed_id,part,line_no,remaining) '
                               'SELECT id,?,?,? FROM kept WHERE part=? AND line_no=? '
                               'ON CONFLICT(seed_id) DO NOTHING',
                               (last['part'], last['line_no'], after - len(right),
                                point['part'], point['line_no']))
            if labels and new_hits:
                self.bump('errors_found', new_hits)
            for raw_id in sorted(context_ids):
                added += self._keep_row(raw_id)
            return new_hits + added

    def extend_context(self, run, part):
        """Commit any new rows following earlier hits, including after rotation/restart."""
        db = self.connection
        source = part.rpartition('/')[0]
        with self._locked(), self._transaction():
            pending = db.execute(
                "SELECT f.*,k.run FROM following_context f JOIN kept k ON k.id=f.seed_id "
                "WHERE k.run=? AND substr(k.part,1,instr(k.part,'/'))=?",
                (run, source + '/' if source else '')).fetchall()
            count = 0
            for point in pending:
                rows = self._neighbours('raw', point, point['remaining'], following=True)
                if not rows:
                    continue
                for row in rows:
                    count += self._keep_row(row['id'])
                remaining = point['remaining'] - len(rows)
                if remaining:
                    db.execute('UPDATE following_context SET part=?,line_no=?,remaining=? WHERE seed_id=?',
                               (rows[-1]['part'], rows[-1]['line_no'], remaining, point['seed_id']))
                else:
                    db.execute('DELETE FROM following_context WHERE seed_id=?', (point['seed_id'],))
            return count

    def keep_fps_context(self, raw_id):
        """Register a kept FPS seed. Only actual presentation-window clocks qualify."""
        with self._locked(), self._transaction():
            db = self.connection
            row = db.execute("""SELECT k.id,r.part,r.body FROM raw r JOIN kept k
                ON k.part=r.part AND k.line_no=r.line_no AND k.sha=r.sha
                WHERE r.id=? AND r.kind='game_fps' AND k.seed=1""", (raw_id,)).fetchone()
            if row is None:
                return
            data = json.loads(decompress(row['body'])).get('data')
            if not isinstance(data, dict):
                return
            start_utc, end_utc = data.get('window_start_utc'), data.get('window_end_utc')
            if data.get('source') != 'dxgi_present':
                start_utc = end_utc = None
            start, end = utc_timestamp(start_utc), utc_timestamp(end_utc)
            if start is None or end is None or not 0 <= end - start <= FPS_MAX_WINDOW_SECONDS:
                start = end = None
            start_utc = start_utc if isinstance(start_utc, str) else None
            end_utc = end_utc if isinstance(end_utc, str) else None
            db.execute("""INSERT OR IGNORE INTO fps_windows(seed_id,part,start_utc,end_utc,start,end)
                VALUES(?,?,?,?,?,?)""", (row['id'], row['part'], start_utc, end_utc, start, end))

    def _link_capture_window(self, window):
        db = self.connection
        seed = db.execute('SELECT body FROM kept WHERE id=?', (window['seed_id'],)).fetchone()
        identity = _game_identity(json.loads(decompress(seed['body'])).get('data'))
        center = (window['start'] + window['end']) / 2
        # Sample timing every five seconds. Keep one-second slots for pressure,
        # health and game frames. Preserve scarce source positions, including large
        # sample locators, without copying repeated snapshot/event payloads.
        anchors = db.execute("""
            SELECT a.part,a.line_no,a.run,a.sha,a.raw_bytes,a.at,a.kind,a.locator,a.retired,
                   CAST(a.at / (CASE WHEN a.kind IN ('capture_health','native_capture_pressure',
                       'lifecycle_observation') THEN 1 ELSE 5 END)
                      AS INTEGER) AS slot FROM triage_part_session part JOIN fps_anchors a
            ON a.part=part.part WHERE part.stream='capture' AND part.source=? AND part.desktop_run_id=?
            AND a.at BETWEEN ? AND ? ORDER BY a.raw_bytes>?,abs(a.at-?),a.part,a.line_no""",
            (window['source'], window['desktop_run_id'], window['start'] - FPS_MARGIN_SECONDS,
             window['end'] + FPS_MARGIN_SECONDS, FPS_BODY_LIMIT, center))
        occupied = {(r['kind'], r['bucket']) for r in db.execute(
            'SELECT kind,bucket FROM fps_links WHERE seed_id=?', (window['seed_id'],))}
        saved = 0
        for anchor in anchors:
            location = json.loads(anchor['locator'])
            bucket = anchor['slot']
            if anchor['kind'] == 'capture_health':
                bucket = _health_bucket(bucket, location.get('health_phase'))
            slot = anchor['kind'], bucket
            if slot in occupied:
                continue
            if any(key in location and location[key] != value for key, value in identity.items()):
                continue
            occupied.add(slot)
            kept_id = None
            if anchor['raw_bytes'] <= FPS_BODY_LIMIT:
                origin = db.execute('SELECT id FROM raw WHERE part=? AND line_no=? AND sha=?',
                                    (anchor['part'], anchor['line_no'], anchor['sha'])).fetchone()
                if origin is not None:
                    saved += self._keep_row(origin['id'])
                elif anchor['retired']:
                    reserve = db.execute('SELECT spare_body,ingested FROM fps_anchors WHERE part=? AND line_no=?',
                                         (anchor['part'], anchor['line_no'])).fetchone()
                    record = json.loads(decompress(reserve['spare_body']))
                    saved += db.execute("""INSERT OR IGNORE INTO kept
                        (sha,run,part,line_no,kind,signal,utc,ingested,raw_bytes,body,kept_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                        (anchor['sha'], anchor['run'], anchor['part'], anchor['line_no'], anchor['kind'],
                         signal_of(anchor['kind'], record.get('data')), parse_utc(record),
                         reserve['ingested'], anchor['raw_bytes'], reserve['spare_body'], time.time())).rowcount
                stored = db.execute('SELECT id FROM kept WHERE part=? AND line_no=? AND sha=?',
                                    (anchor['part'], anchor['line_no'], anchor['sha'])).fetchone()
                if stored:
                    kept_id = stored['id']
            db.execute("""INSERT INTO fps_links
                (seed_id,kind,bucket,part,line_no,at,locator,sha,raw_bytes,kept_id)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (window['seed_id'], *slot, anchor['part'], anchor['line_no'], anchor['at'],
                 anchor['locator'], anchor['sha'], anchor['raw_bytes'], kept_id))
        return saved

    def refresh_fps_context(self):
        """Complete new and overlapping, late-arriving windows under the store lock."""
        saved = 0
        with self._locked(), self._transaction():
            db = self.connection
            while True:
                windows = db.execute("""SELECT w.*,p.source,p.desktop_run_id FROM fps_windows w
                    LEFT JOIN triage_part_session p ON p.part=w.part AND p.stream='fps'
                    WHERE w.dirty=1 LIMIT 128""").fetchall()
                if not windows:
                    break
                for window in windows:
                    if window['start'] is not None and window['desktop_run_id'] is not None:
                        saved += self._link_capture_window(window)
                    db.execute('UPDATE fps_windows SET dirty=0 WHERE seed_id=?', (window['seed_id'],))
            if saved:
                self.bump('kept_records', saved)
        return saved

    def related_capture(self, kept_id, max_chars=4000):
        """Return source-verifiable capture evidence separately from same-stream context."""
        with self._locked():
            db = self.connection
            window = db.execute("""SELECT w.*,p.desktop_run_id FROM fps_windows w
                LEFT JOIN triage_part_session p ON p.part=w.part AND p.stream='fps'
                WHERE w.seed_id=?""", (kept_id,)).fetchone()
            if window is None:
                return None
            records = []
            for row in db.execute("""SELECT l.*,k.body FROM fps_links l
                    LEFT JOIN kept k ON k.id=l.kept_id WHERE seed_id=? ORDER BY at,part,line_no""", (kept_id,)):
                raw = decompress(row['body']) if row['body'] is not None else None
                contents = raw.decode('utf-8', 'replace') if raw is not None else ''
                if max_chars and len(contents) > max_chars:
                    contents = contents[:max_chars] + '…（已截断）'
                records.append(dict(id=row['kept_id'], part=row['part'], line_no=row['line_no'],
                                    kind=row['kind'], utc=datetime.fromtimestamp(row['at'], timezone.utc).isoformat(),
                                    locator=json.loads(row['locator']), raw_bytes=row['raw_bytes'],
                                    sha256=row['sha'], raw_retained=raw is not None,
                                    verified=raw is not None and line_sha(raw) == row['sha'], text=contents))
            if window['start'] is None:
                status = 'missing_event_time'
            elif window['desktop_run_id'] is None:
                status = 'missing_session'
            else:
                status = 'matched' if records else 'no_capture_evidence'
            return dict(status=status, desktop_run_id=window['desktop_run_id'],
                        window_start_utc=window['start_utc'], window_end_utc=window['end_utc'],
                        margin_seconds=FPS_MARGIN_SECONDS, records=records)

    def mark(self, kept_ids, resolved):
        with self._locked():
            status = 1 if resolved else 0
            db = self.connection
            db.execute('BEGIN IMMEDIATE')
            try:
                changed = 0
                for kept_id in kept_ids:
                    changed += db.execute(
                        'UPDATE kept SET resolved = ? WHERE id = ?',
                        (status, int(kept_id))).rowcount
                db.execute('COMMIT')
            except Exception:
                db.execute('ROLLBACK')
                raise
            return changed

    # ------------------------------------------------------- agent annotation

    def unanalysed_seeds(self, *, limit=20, severity=None):
        """Kept seeds the agent has not judged yet, oldest first.

        Only seeds are returned: context rows belong to a seed's episode and
        judging them separately would produce many verdicts for one event.
        """
        with self._locked():
            sql = ('SELECT id, run, part, line_no, kind, signal, utc, raw_bytes, rule, note, '
                   'kept_at FROM kept WHERE seed = 1 AND agent_at IS NULL')
            params = []
            if severity is not None:
                sql += ' AND rule IN (%s)' % ','.join('?' * len(severity))
                params.extend(severity)
            sql += ' ORDER BY id LIMIT ?'
            params.append(int(limit))
            return [dict(row) for row in self.connection.execute(sql, params)]

    def seeds(self, *, limit=200, offset=0, tag=None, rule=None, query=None):
        """Seed rows for the console's investigation list, newest first.

        ``tag='pending'`` means "the analyser has not judged it yet"; any other
        tag matches ``agent_tag``. ``query`` is a substring of signal, rule or
        run, so an operator can jump from a code they saw in the capture.
        """
        where, params = ['seed = 1'], []
        if tag == 'pending':
            where.append('agent_at IS NULL')
        elif tag and tag != 'all':
            where.append('agent_tag = ?')
            params.append(tag)
        if rule:
            where.append('rule = ?')
            params.append(rule)
        if query:
            like = '%' + query + '%'
            where.append('(signal LIKE ? OR rule LIKE ? OR run LIKE ? OR note LIKE ?)')
            params.extend([like, like, like, like])
        clause = ' AND '.join(where)
        with self._locked():
            total = self.connection.execute(
                'SELECT COUNT(*) FROM kept WHERE ' + clause, params).fetchone()[0]
            rows = self.connection.execute(
                'SELECT id, run, rule, kind, signal, utc, kept_at, agent_tag, '
                'agent_keep, agent_confidence, agent_at, agent_before, agent_after '
                'FROM kept WHERE ' + clause + ' ORDER BY id DESC LIMIT ? OFFSET ?',
                params + [int(limit), int(offset)]).fetchall()
            return {'total': int(total), 'items': [dict(row) for row in rows]}

    def seed(self, kept_id):
        """One seed row with everything the detail page shows."""
        with self._locked():
            row = self.connection.execute(
                'SELECT id, run, part, line_no, kind, signal, utc, rule, note, '
                'raw_bytes, seed, agent_tag, agent_keep, agent_before, agent_after, '
                'agent_reason, agent_arm, agent_at, agent_confidence, agent_evidence, '
                'resolved, kept_at FROM kept WHERE id = ? AND seed = 1',
                (int(kept_id),)).fetchone()
            return dict(row) if row is not None else None

    def seed_rules(self):
        """Rule hit counts, for the console's filter chips."""
        with self._locked():
            return [dict(row) for row in self.connection.execute(
                'SELECT rule, COUNT(*) AS n, SUM(agent_at IS NULL) AS pending '
                'FROM kept WHERE seed = 1 GROUP BY rule ORDER BY n DESC, rule')]

    def seed_summary(self, seed_id, *, around=12, max_chars=2400):
        """A compact text view of one episode, for the analyser prompt.

        Deliberately not the raw JSON: the largest records here are ~700 KiB and
        most of that is repeated state. The projection keeps what a decision
        needs — record kind, error codes, reasons and the shape of transitions.
        """
        with self._locked():
            db = self.connection
            columns = 'id,run,part,line_no,seed,kind,signal,utc'
            seed = db.execute(f'SELECT {columns} FROM kept WHERE id=?', (seed_id,)).fetchone()
            if seed is None:
                return None
            rows = self._ordered_window('kept', seed, around, around, columns)
            lines = []
            for row in rows:
                marker = '*' if row['id'] == seed_id else ' '
                signal = (row['signal'] or '')
                lines.append('%s%04d %-24s %s' % (marker, row['id'], (row['kind'] or '')[:24],
                                                  signal[:160]))
            text = '\n'.join(lines)
            if len(text) > max_chars:
                text = text[:max_chars] + '\n…（已截断）'
            return text

    def annotate(self, seed_id, decision):
        """Store one arm verdict on a seed and record it on its episode.

        A verdict never deletes anything and never reorders the budget: cleanup
        still runs on the resolved/oldest rule. A 'noise' tag is information for
        a human, not an instruction to drop evidence.
        """
        with self._locked():
            db = self.connection
            now = time.time()
            extras = {key: decision.get(key) for key in
                      ('cause', 'evidence', 'related_ids', 'model', 'elapsed_seconds')
                      if decision.get(key) is not None}
            evidence = json.dumps(extras, ensure_ascii=False) if extras else None
            confidence = decision.get('confidence')
            if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
                confidence = None
            db.execute('BEGIN IMMEDIATE')
            try:
                changed = db.execute(
                    'UPDATE kept SET agent_tag = ?, agent_keep = ?, agent_before = ?, '
                    'agent_after = ?, agent_reason = ?, agent_arm = ?, agent_at = ?, '
                    'agent_confidence = ?, agent_evidence = ? WHERE id = ?',
                    (decision['tag'], 1 if decision['keep'] else 0,
                     int(decision['before']), int(decision['after']),
                     decision['reason'], decision.get('arm'), now,
                     confidence, evidence, int(seed_id))).rowcount
                db.execute('COMMIT')
            except Exception:
                db.execute('ROLLBACK')
                raise
            return changed

    def mark_analysis_failed(self, seed_id, reason):
        """Record that an arm tried and could not judge, so the queue advances.

        Without this a permanently failing arm would retry the same seed forever
        and block everything behind it.
        """
        with self._locked():
            db = self.connection
            now = time.time()
            db.execute('BEGIN IMMEDIATE')
            try:
                changed = db.execute(
                    'UPDATE kept SET agent_tag = ?, agent_reason = ?, agent_arm = ?, '
                    'agent_at = ? WHERE id = ?',
                    ('unknown', ('判定失败：' + str(reason))[:500], 'failed', now,
                     int(seed_id))).rowcount
                db.execute('COMMIT')
            except Exception:
                db.execute('ROLLBACK')
                raise
            return changed

    def annotation_stats(self):
        with self._locked():
            rows = self.connection.execute(
                'SELECT agent_tag, COUNT(*) AS n FROM kept WHERE seed = 1 '
                'GROUP BY agent_tag').fetchall()
            return {row['agent_tag'] or 'unjudged': row['n'] for row in rows}

    # -------------------------------------------------------------- querying

    def search(self, query, *, limit=50, table='kept'):
        """Full-text search over the short signal projection."""
        with self._locked():
            if table not in ('kept', 'raw'):
                raise ValueError('unknown table')
            fts = 'kept_fts' if table == 'kept' else 'raw_fts'
            extra = ', t.resolved, t.rule, t.kept_at' if table == 'kept' else ''
            if query.strip().lower() in ('low-fps', 'low fps'):
                query = '低帧率'
            if table == 'kept' and query.strip() in ('低帧率', '掉帧', '卡顿'):
                return [dict(row) for row in self.connection.execute(
                    """SELECT id,run,part,line_no,kind,signal,utc,raw_bytes,resolved,rule,kept_at
                       FROM kept WHERE seed=1 AND rule='low-fps' ORDER BY utc DESC,id DESC LIMIT ?""",
                    (int(limit),))]
            rows = self.connection.execute(
                'SELECT t.id, t.run, t.part, t.line_no, t.kind, t.signal, t.utc, '
                f't.raw_bytes{extra} '
                'FROM %s f JOIN %s t ON t.id = f.rowid '
                'WHERE %s MATCH ? ORDER BY rank LIMIT ?' % (fts, table, fts),
                (query, int(limit))).fetchall()
            return [dict(row) for row in rows]

    def episode(self, raw_id, *, before=CONTEXT_BEFORE_DEFAULT, after=CONTEXT_AFTER_DEFAULT,
                table='raw'):
        """Return a window of records around one row, original bytes included."""
        with self._locked():
            if table not in ('kept', 'raw'):
                raise ValueError('unknown table')
            db = self.connection
            columns = 'id,run,part,line_no,kind,signal,utc,raw_bytes,body,sha'
            seed = db.execute(f'SELECT {columns} FROM {table} WHERE id=?', (raw_id,)).fetchone()
            if seed is None:
                return None
            rows = self._ordered_window(table, seed, before, after, columns)
            records = []
            for row in rows:
                raw = decompress(row['body'])
                records.append({
                    'id': row['id'],
                    'part': row['part'],
                    'line_no': row['line_no'],
                    'kind': row['kind'],
                    'utc': row['utc'],
                    'raw_bytes': row['raw_bytes'],
                    'sha256': row['sha'],
                    'verified': line_sha(raw) == row['sha'],
                    'text': raw.decode('utf-8', 'replace'),
                })
            return {'seed': int(raw_id), 'table': table, 'records': records}

    def kept_context(self, kept_id, *, before=40, after=40, max_chars=4000):
        """Full original records around a kept row, for an investigating agent.

        ``episode`` shows the kept projection, which truncates each signal to a
        couple of hundred characters. An agent needs the original JSON to read
        ``read_error.diagnostic`` and friends. Prefer the ``raw`` table (the
        exact part/line_no window); once raw has expired, fall back to the kept
        rows of the same run so old seeds can still be investigated.
        """
        with self._locked():
            columns = 'id,run,part,line_no,kind,utc,body,sha'
            kept = self.connection.execute(f'SELECT {columns} FROM kept WHERE id=?',
                                           (int(kept_id),)).fetchone()
            if kept is None:
                return None
            origin = self.connection.execute(f'SELECT {columns} FROM raw WHERE part=? AND line_no=?',
                                             (kept['part'], kept['line_no'])).fetchone()
            source = 'raw' if origin is not None else 'kept'
            # Some neighbours may have expired from raw before the seed. Union
            # both windows and trim by source position rather than insertion id.
            rows_by_position = {}
            for table, anchor in (('kept', kept), ('raw', origin or kept)):
                for row in self._ordered_window(table, anchor, before, after, columns):
                    rows_by_position[(len(row['part']), row['part'], row['line_no'])] = row
            keys = sorted(rows_by_position)
            center = keys.index((len(kept['part']), kept['part'], kept['line_no']))
            window = keys[max(0, center - before):center + after + 1]
            rows = (rows_by_position[key] for key in window)
            records = []
            for row in rows:
                raw = decompress(row['body'])
                text = raw.decode('utf-8', 'replace')
                if max_chars and len(text) > max_chars:
                    text = text[:max_chars] + '…（已截断）'
                is_seed = (row['part'], row['line_no']) == (kept['part'], kept['line_no'])
                records.append({
                    'id': row['id'],
                    'part': row['part'],
                    'sha256': row['sha'],
                    'line_no': row['line_no'],
                    'kind': row['kind'],
                    'utc': row['utc'],
                    'is_seed': is_seed,
                    'verified': line_sha(raw) == row['sha'],
                    'text': text,
                })
            return {'seed': int(kept_id), 'run': kept['run'],
                    'part': kept['part'], 'line_no': kept['line_no'],
                    'source': source, 'records': records,
                    'related_capture': self.related_capture(kept_id, max_chars)}

    def timeline(self, since=None, until=None, *, limit=500, table='kept'):
        with self._locked():
            if table not in ('kept', 'raw'):
                raise ValueError('unknown table')
            stamp = 'kept_at' if table == 'kept' else 'ingested'
            sql = ('SELECT id, run, part, line_no, kind, signal, utc, raw_bytes, %s AS at '
                   'FROM %s' % (stamp, table))
            clauses, params = [], []
            if since is not None:
                clauses.append('%s >= ?' % stamp)
                params.append(float(since))
            if until is not None:
                clauses.append('%s <= ?' % stamp)
                params.append(float(until))
            if clauses:
                sql += ' WHERE ' + ' AND '.join(clauses)
            sql += ' ORDER BY %s LIMIT ?' % stamp
            params.append(int(limit))
            return [dict(row) for row in self.connection.execute(sql, params).fetchall()]

    def stats(self):
        with self._locked():
            kinds = [dict(row) for row in self.connection.execute(
                'SELECT kind, COUNT(*) AS n, COALESCE(SUM(LENGTH(body)), 0) AS bytes, '
                'SUM(resolved) AS resolved FROM kept GROUP BY kind ORDER BY bytes DESC')]
            raw_kinds = [dict(row) for row in self.connection.execute(
                'SELECT kind, COUNT(*) AS n, COALESCE(SUM(LENGTH(body)), 0) AS bytes '
                'FROM raw GROUP BY kind ORDER BY bytes DESC')]
            return {'budget': self.budget(), 'kept_kinds': kinds, 'raw_kinds': raw_kinds,
                    'alert': self.alerts()}


def notify(message):
    """Best-effort Windows toast. Never raises."""
    if sys.platform != 'win32':
        return
    script = (
        '[reflection.assembly]::loadwithpartialname("System.Windows.Forms") | Out-Null;'
        '$n=New-Object System.Windows.Forms.NotifyIcon;'
        '$n.Icon=[System.Drawing.SystemIcons]::Warning;'
        '$n.Visible=$true;'
        '$n.ShowBalloonTip(10000,"ArkDPS 日志留存",%s,[System.Windows.Forms.ToolTipIcon]::Warning);'
        'Start-Sleep -Seconds 10;$n.Dispose()'
    ) % json.dumps(message, ensure_ascii=False)
    try:
        subprocess.Popen(['powershell', '-NoProfile', '-NonInteractive', '-WindowStyle',
                          'Hidden', '-Command', script],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError:
        pass
