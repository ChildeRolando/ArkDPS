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
import os
import sqlite3
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

SCHEMA_VERSION = 1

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

_SIGNAL_FIELDS = ('code', 'error_type', 'reason', 'state', 'kind', 'previous',
                  'phase', 'status', 'fps', 'frame', 'round', 'age_ms', 'gap_ms')


def _metric_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _metric_float(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def metrics_of(kind, data):
    """Numeric fields the performance/incident views filter on.

    They are pulled out at ingest so a round or a stale sample is an indexed
    column instead of a JSON substring search. The record body stays the source
    of truth; these are projections, never edits.
    """
    metrics = {'round': None, 'frame': None, 'fps': None,
               'age_ms': None, 'gap_ms': None, 'backlog': None,
               'failure_code': None}
    if not isinstance(data, dict):
        return metrics
    sample = data.get('sample')
    context = data.get('autochess_context')
    if isinstance(sample, dict):
        metrics['frame'] = _metric_int(sample.get('frame'))
        if isinstance(sample.get('autochess_context'), dict):
            context = sample['autochess_context']
    if isinstance(context, dict):
        metrics['round'] = _metric_int(context.get('round'))
    if metrics['round'] is None:
        metrics['round'] = _metric_int(data.get('round'))
    if kind == 'game_fps':
        metrics['fps'] = _metric_float(data.get('fps'))
    elif kind == 'capture_health':
        metrics['age_ms'] = _metric_int(data.get('age_ms'))
        metrics['gap_ms'] = _metric_int(data.get('gap_ms'))
    # Both native_capture_pressure and native_performance_timing carry the
    # async_capture block. The acceptance's largest observed backlog (66,604)
    # sits in native_performance_timing, not in the pressure record.
    async_capture = data.get('async_capture')
    if isinstance(async_capture, dict):
        metrics['backlog'] = _metric_int(
            async_capture.get('captured_prefix_lag_records'))
        metrics['failure_code'] = _metric_int(
            async_capture.get('failure_code'))
    return metrics


def event_time_of(record):
    """The best event-time epoch a record carries, for an event timeline.

    The capture journal stamps few records with a top-level ``utc`` (238 of
    8,055 in one measured run). FPS and lifecycle records instead carry
    ``observed_at_utc`` / ``observed_at``; without those the record would be
    ordered by import time, which is exactly the trap the frontline trial hit
    when it imported an old incident.
    """
    if not isinstance(record, dict):
        return None
    data = record.get('data')
    containers = [record]
    if isinstance(data, dict):
        containers.append(data)
    for container in containers:
        for key in ('utc', 'observed_at_utc', 'window_end_utc'):
            stamp = container.get(key)
            if isinstance(stamp, str) and stamp:
                from tailer import parse_log_time
                value = parse_log_time(stamp)
                if value is not None:
                    return value
    if isinstance(data, dict):
        sample = data.get('sample')
        if isinstance(sample, dict):
            value = sample.get('observed_at')
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
        value = data.get('observed_at')
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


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
        sample = data.get('sample')
        if isinstance(sample, dict):
            for name in ('frame', 'round', 'paused'):
                value = sample.get(name)
                if isinstance(value, (int, str)):
                    parts.append(str(value))
            context = sample.get('autochess_context')
            if isinstance(context, dict) and context.get('round') is not None:
                parts.append('round=%s' % context['round'])
        pressure = data.get('async_capture')
        if isinstance(pressure, dict):
            lag = pressure.get('captured_prefix_lag_records')
            if isinstance(lag, int) and not isinstance(lag, bool):
                parts.append('backlog=%s' % lag)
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


def compress(raw):
    return zlib.compress(raw, COMPRESS_LEVEL)


def decompress(body):
    return zlib.decompress(body)


def line_sha(raw):
    return hashlib.sha256(raw).hexdigest()


def parse_utc(record):
    """Return the record's own UTC stamp when it carries one, else None."""
    for container in (record, record.get('data') if isinstance(record, dict) else None):
        if isinstance(container, dict):
            stamp = container.get('utc')
            if isinstance(stamp, str) and stamp:
                return stamp
    return None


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
        self._init_schema()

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
                round     INTEGER,
                frame     INTEGER,
                fps       REAL,
                age_ms    INTEGER,
                gap_ms    INTEGER,
                backlog   INTEGER,
                failure_code INTEGER,
                ingested  REAL    NOT NULL,
                raw_bytes INTEGER NOT NULL,
                body      BLOB    NOT NULL,
                UNIQUE (part, line_no)
            );
            CREATE INDEX IF NOT EXISTS raw_ingested ON raw (ingested);
            CREATE INDEX IF NOT EXISTS raw_sha      ON raw (sha);
            CREATE INDEX IF NOT EXISTS raw_kind     ON raw (kind);

            CREATE TABLE IF NOT EXISTS kept (
                id        INTEGER PRIMARY KEY,
                sha       TEXT    NOT NULL UNIQUE,
                run       TEXT    NOT NULL,
                part      TEXT    NOT NULL,
                line_no   INTEGER NOT NULL,
                kind      TEXT,
                signal    TEXT,
                utc       TEXT,
                log_time  REAL,
                round     INTEGER,
                frame     INTEGER,
                fps       REAL,
                age_ms    INTEGER,
                gap_ms    INTEGER,
                backlog   INTEGER,
                failure_code INTEGER,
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
                kept_at   REAL    NOT NULL
            );
            CREATE INDEX IF NOT EXISTS kept_resolved ON kept (resolved);
            CREATE INDEX IF NOT EXISTS kept_kept_at  ON kept (kept_at);
            -- kept_seed / kept_agent are created in _migrate(), after the
            -- columns they reference are guaranteed to exist on old databases.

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
            CREATE TRIGGER IF NOT EXISTS kept_ai AFTER INSERT ON kept BEGIN
                INSERT INTO kept_fts (rowid, signal) VALUES (new.id, new.signal);
            END;
            CREATE TRIGGER IF NOT EXISTS kept_ad AFTER DELETE ON kept BEGIN
                INSERT INTO kept_fts (kept_fts, rowid, signal)
                    VALUES ('delete', old.id, old.signal);
            END;
            """
        )
        self._set_state_default('schema_version', str(SCHEMA_VERSION))
        self._migrate()

    def _columns(self, table):
        return {row['name'] for row in
                self.connection.execute('PRAGMA table_info(%s)' % table)}

    def _migrate(self):
        """Bring a database written by an older build up to the current schema.

        `CREATE TABLE IF NOT EXISTS` silently does nothing when the table is
        already there, so a new column has to be added explicitly. Every step is
        additive: no column is ever dropped or retyped, so an upgrade cannot
        lose evidence.
        """
        raw_columns = self._columns('raw')
        for column, decl in (('log_time', 'REAL'), ('round', 'INTEGER'),
                             ('frame', 'INTEGER'), ('fps', 'REAL'),
                             ('age_ms', 'INTEGER'), ('gap_ms', 'INTEGER'),
                             ('backlog', 'INTEGER'), ('failure_code', 'INTEGER')):
            if column not in raw_columns:
                self.connection.execute(
                    'ALTER TABLE raw ADD COLUMN %s %s' % (column, decl))
        kept_columns = self._columns('kept')
        for column, decl in (('agent_tag', 'TEXT'), ('agent_keep', 'INTEGER'),
                             ('agent_before', 'INTEGER'), ('agent_after', 'INTEGER'),
                             ('agent_reason', 'TEXT'), ('agent_arm', 'TEXT'),
                             ('agent_at', 'REAL'), ('agent_confidence', 'REAL'),
                             ('agent_evidence', 'TEXT'),
                             ('seed', 'INTEGER NOT NULL DEFAULT 0'),
                             ('log_time', 'REAL'), ('round', 'INTEGER'),
                             ('frame', 'INTEGER'), ('fps', 'REAL'),
                             ('age_ms', 'INTEGER'), ('gap_ms', 'INTEGER'),
                             ('backlog', 'INTEGER'), ('failure_code', 'INTEGER')):
            if column not in kept_columns:
                self.connection.execute(
                    'ALTER TABLE kept ADD COLUMN %s %s' % (column, decl))
        # Indexes reference columns that may only have just been added.
        self.connection.executescript(
            """
            CREATE INDEX IF NOT EXISTS raw_log_time ON raw (log_time);
            CREATE INDEX IF NOT EXISTS raw_round    ON raw (round);
            CREATE INDEX IF NOT EXISTS raw_event    ON raw (kind, log_time);
            CREATE INDEX IF NOT EXISTS kept_seed    ON kept (seed);
            CREATE INDEX IF NOT EXISTS kept_agent   ON kept (agent_at, seed);
            CREATE INDEX IF NOT EXISTS kept_log_time ON kept (log_time);
            CREATE INDEX IF NOT EXISTS kept_round   ON kept (round);
            CREATE INDEX IF NOT EXISTS kept_event   ON kept (kind, log_time);
            """
        )
        # Line numbers are 1-based from the tailer. Databases written by the
        # earlier 0-based build are shifted once; the two-step offset avoids
        # colliding with UNIQUE(part, line_no) while every row moves by one.
        if self._get_state('line_no_base') != '1':
            for table in ('raw', 'kept'):
                count = self.connection.execute(
                    'SELECT COUNT(*) FROM %s' % table).fetchone()[0]
                if count:
                    self.connection.execute(
                        'UPDATE %s SET line_no = line_no + 1000000000' % table)
                    self.connection.execute(
                        'UPDATE %s SET line_no = line_no - 999999999' % table)
            self._set_state('line_no_base', '1')
        self._set_state('schema_version', str(SCHEMA_VERSION))

    def _get_state(self, name, default=None):
        row = self.connection.execute(
            'SELECT value FROM state WHERE name = ?', (name,)).fetchone()
        return row['value'] if row is not None else default

    def _set_state(self, name, value):
        self.connection.execute(
            'INSERT INTO state (name, value) VALUES (?, ?) '
            'ON CONFLICT(name) DO UPDATE SET value = excluded.value', (name, str(value)))

    def _set_state_default(self, name, value):
        self.connection.execute(
            'INSERT OR IGNORE INTO state (name, value) VALUES (?, ?)', (name, str(value)))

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
            '扫描 %(lines)d 行 | 入库 %(records)d | 命中错误 %(errors)d | '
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

    def ingest(self, rows):
        """Insert parsed records; return ``[(raw_id, record), ...]`` for new ones.

        ``rows`` are dicts with ``sha``, ``run``, ``part``, ``line_no``,
        ``kind``, ``signal``, ``utc``, ``raw`` (original bytes) and ``record``
        (the decoded object, for rule evaluation).
        """
        with self._locked():
            if not rows:
                return []
            inserted = []
            now = time.time()
            db = self.connection
            db.execute('BEGIN IMMEDIATE')
            try:
                for row in rows:
                    raw = row['raw']
                    cursor = db.execute(
                        'INSERT OR IGNORE INTO raw '
                        '(sha, run, part, line_no, kind, signal, utc, log_time, '
                        'round, frame, fps, age_ms, gap_ms, backlog, failure_code, '
                        'ingested, raw_bytes, body) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (row['sha'], row['run'], row['part'], row['line_no'], row['kind'],
                         row['signal'], row['utc'], row.get('log_time'),
                         row.get('round'), row.get('frame'), row.get('fps'),
                         row.get('age_ms'), row.get('gap_ms'), row.get('backlog'),
                         row.get('failure_code'),
                         now, len(raw), compress(raw)))
                    if cursor.rowcount:
                        inserted.append((cursor.lastrowid, row))
                db.execute('COMMIT')
            except Exception:
                db.execute('ROLLBACK')
                raise
            return inserted

    # ------------------------------------------------------------- retention

    def expire_raw(self, now=None):
        """Drop raw rows older than the window. Kept rows are untouched."""
        with self._locked():
            cutoff = (now if now is not None else time.time()) - self.raw_seconds
            cursor = self.connection.execute(
                'DELETE FROM raw WHERE ingested < ?', (cutoff,))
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

    def keep_ids(self, raw_ids, *, rule='manual', note=None,
                 before=CONTEXT_BEFORE_DEFAULT, after=CONTEXT_AFTER_DEFAULT, labels=None):
        """Copy raw rows and their context into ``kept``.

        Windows are merged so a run of nearby hits produces one episode rather
        than 200 copies of the same rows. Every requested id is still marked as
        a seed: which record a rule matched must never depend on whether some
        other record's window happened to reach it first.

        ``labels`` optionally maps a raw id to ``(rule, note)`` for per-record
        attribution; ids absent from it use the ``rule``/``note`` arguments.
        """
        with self._locked():
            raw_ids = sorted({int(i) for i in raw_ids})
            if not raw_ids:
                return 0
            labels = labels or {}
            db = self.connection

            # Resolve runs and decide which seeds open a window.
            seeds = []
            window_starts = []
            for raw_id in raw_ids:
                seed = db.execute('SELECT run FROM raw WHERE id = ?', (raw_id,)).fetchone()
                if seed is None:
                    continue
                seeds.append((raw_id, seed['run']))
                if window_starts and seed['run'] == window_starts[-1][0] \
                        and raw_id - window_starts[-1][1] <= before:
                    continue
                window_starts.append((seed['run'], raw_id))
            if not seeds:
                return 0
            seed_ids = {raw_id for raw_id, _ in seeds}

            wanted = {}
            for run, raw_id in window_starts:
                for row in db.execute(
                        'SELECT id FROM raw WHERE run = ? AND id BETWEEN ? AND ?',
                        (run, raw_id - before, raw_id + after)):
                    wanted.setdefault(row['id'], raw_id)

            now = time.time()
            count = 0
            db.execute('BEGIN IMMEDIATE')
            try:
                for raw_id in sorted(wanted):
                    row = db.execute(
                        'SELECT sha, run, part, line_no, kind, signal, utc, log_time, '
                        'round, frame, fps, age_ms, gap_ms, backlog, failure_code, '
                        'ingested, raw_bytes, body FROM raw WHERE id = ?',
                        (raw_id,)).fetchone()
                    if row is None:
                        continue
                    is_seed = raw_id in seed_ids
                    own_rule, own_note = labels.get(raw_id, (rule, note))
                    # Only a matched record carries a rule name; context rows keep
                    # them NULL so `rule` never overstates what fired.
                    cursor = db.execute(
                        'INSERT OR IGNORE INTO kept '
                        '(sha, run, part, line_no, kind, signal, utc, log_time, '
                        'round, frame, fps, age_ms, gap_ms, backlog, failure_code, '
                        'ingested, raw_bytes, body, rule, note, seed, resolved, kept_at) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
                        '?, ?, ?, ?, ?, 0, ?)',
                        (row['sha'], row['run'], row['part'], row['line_no'], row['kind'],
                         row['signal'], row['utc'], row['log_time'], row['round'],
                         row['frame'], row['fps'], row['age_ms'], row['gap_ms'],
                         row['backlog'], row['failure_code'],
                         row['ingested'], row['raw_bytes'],
                         row['body'], own_rule if is_seed else None,
                         own_note if is_seed else None, 1 if is_seed else 0, now))
                    count += cursor.rowcount
                    if not cursor.rowcount and is_seed:
                        # Already present as context; promote it to a seed now that
                        # we know a rule matched it.
                        count += db.execute(
                            'UPDATE kept SET seed = 1, rule = ?, note = ? '
                            'WHERE sha = ? AND seed = 0', (own_rule, own_note, row['sha'])).rowcount
                db.execute('COMMIT')
            except Exception:
                db.execute('ROLLBACK')
                raise
            return count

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
            seed = db.execute('SELECT id, run FROM kept WHERE id = ?', (int(seed_id),)).fetchone()
            if seed is None:
                return None
            rows = db.execute(
                'SELECT id, seed, kind, signal, utc FROM kept '
                'WHERE run = ? AND id BETWEEN ? AND ? ORDER BY id',
                (seed['run'], seed['id'] - around, seed['id'] + around)).fetchall()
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
            rows = self.connection.execute(
                'SELECT t.id, t.run, t.part, t.line_no, t.kind, t.signal, t.utc, '
                't.raw_bytes, t.resolved, t.rule, t.kept_at '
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
            seed = db.execute('SELECT run, id FROM %s WHERE id = ?' % table,
                              (int(raw_id),)).fetchone()
            if seed is None:
                return None
            rows = db.execute(
                'SELECT id, run, part, line_no, kind, signal, utc, raw_bytes, body, sha '
                'FROM %s WHERE run = ? AND id BETWEEN ? AND ? ORDER BY id'
                % table, (seed['run'], seed['id'] - before, seed['id'] + after)).fetchall()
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
            kept = self.connection.execute(
                'SELECT id, run, part, line_no FROM kept WHERE id = ?',
                (int(kept_id),)).fetchone()
            if kept is None:
                return None
            rows = self.connection.execute(
                'SELECT id, part, line_no, kind, utc, body, sha FROM raw '
                'WHERE part = ? AND line_no BETWEEN ? AND ? ORDER BY line_no',
                (kept['part'], int(kept['line_no']) - int(before),
                 int(kept['line_no']) + int(after))).fetchall()
            source = 'raw'
            if not rows:
                # raw keeps 30 minutes; kept is the permanent copy. Its ids are
                # a different sequence, so this window is anchored on the seed's
                # kept id instead of the original line number.
                rows = self.connection.execute(
                    'SELECT id, part, line_no, kind, utc, body, sha FROM kept '
                    'WHERE run = ? AND id BETWEEN ? AND ? ORDER BY id',
                    (kept['run'], int(kept_id) - int(before),
                     int(kept_id) + int(after))).fetchall()
                source = 'kept'
            records = []
            for row in rows:
                raw = decompress(row['body'])
                text = raw.decode('utf-8', 'replace')
                if max_chars and len(text) > max_chars:
                    text = text[:max_chars] + '…（已截断）'
                is_seed = (row['id'] == kept['id'] if source == 'kept'
                           else row['line_no'] == kept['line_no'])
                records.append({
                    'id': row['id'],
                    'line_no': row['line_no'],
                    'kind': row['kind'],
                    'utc': row['utc'],
                    'is_seed': is_seed,
                    'verified': line_sha(raw) == row['sha'],
                    'text': text,
                })
            return {'seed': int(kept_id), 'run': kept['run'],
                    'part': kept['part'], 'line_no': kept['line_no'],
                    'source': source, 'records': records}

    def timeline(self, since=None, until=None, *, limit=500, table='kept',
                 by='ingest'):
        """Rows ordered by import time or by the record's own event time.

        ``by='event'`` uses ``log_time``, which is filled from the record's
        ``utc`` / ``observed_at_utc`` / ``sample.observed_at`` at ingest. When
        an old incident is imported later, import order and incident order are
        hours apart; ordering by import time silently answers the wrong
        question.
        """
        with self._locked():
            if table not in ('kept', 'raw'):
                raise ValueError('unknown table')
            if by not in ('ingest', 'event'):
                raise ValueError('by must be ingest or event')
            stamp = ('log_time' if by == 'event'
                     else 'kept_at' if table == 'kept' else 'ingested')
            sql = ('SELECT id, run, part, line_no, kind, signal, utc, log_time, '
                   'round, frame, fps, age_ms, backlog, raw_bytes, %s AS at '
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

    def event_range(self, since, until, *, kinds=None, table='raw', limit=4000):
        """Records whose own clock falls in ``[since, until]``, decompressed.

        Used by the incident view. Only the requested kinds are decoded: a
        lifecycle sample is hundreds of kilobytes and the window may hold
        seconds of them, so widening this query is a deliberate act.
        """
        with self._locked():
            if table not in ('kept', 'raw'):
                raise ValueError('unknown table')
            sql = ('SELECT id, run, part, line_no, kind, signal, utc, log_time, '
                   'round, frame, fps, age_ms, gap_ms, backlog, failure_code, '
                   'raw_bytes, body '
                   'FROM %s WHERE log_time BETWEEN ? AND ?' % table)
            params = [float(since), float(until)]
            if kinds:
                kinds = list(kinds)
                sql += ' AND kind IN (%s)' % ','.join('?' * len(kinds))
                params.extend(kinds)
            sql += ' ORDER BY log_time, id LIMIT ?'
            params.append(int(limit))
            records = []
            for row in self.connection.execute(sql, params):
                raw = decompress(row['body'])
                item = dict(row)
                item.pop('body', None)
                item['text'] = raw.decode('utf-8', 'replace')
                item['table'] = table
                records.append(item)
            return records

    def record(self, record_id, *, table='raw'):
        """One decompressed row plus its SHA, for the raw-record viewer."""
        with self._locked():
            if table not in ('kept', 'raw'):
                raise ValueError('unknown table')
            row = self.connection.execute(
                'SELECT id, run, part, line_no, kind, signal, utc, log_time, '
                'round, frame, fps, age_ms, gap_ms, backlog, failure_code, '
                'raw_bytes, sha, body, ingested '
                'FROM %s WHERE id = ?' % table, (int(record_id),)).fetchone()
            if row is None:
                return None
            raw = decompress(row['body'])
            item = dict(row)
            item.pop('body', None)
            item['verified'] = line_sha(raw) == row['sha']
            item['text'] = raw.decode('utf-8', 'replace')
            item['table'] = table
            return item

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
