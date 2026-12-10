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
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 2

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
        if old_columns and version < SCHEMA_VERSION:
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
        self._set_state('schema_version', str(SCHEMA_VERSION))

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

    def _insert_raw(self, rows, revisit):
        inserted, visited = [], []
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
            if cursor.rowcount:
                item = (cursor.lastrowid, row)
                inserted.append(item)
                visited.append(item)
            elif revisit:
                old = db.execute('SELECT id,sha FROM raw WHERE part=? AND line_no=?',
                                 (row['part'], row['line_no'])).fetchone()
                if old['sha'] != row['sha']:
                    raise ValueError('changed capture bytes at %s line %d' % (row['part'], row['line_no']))
                visited.append((old['id'], row))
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
            for table in ('kept', 'raw'):
                for row in self._ordered_window(table, origin or kept, before, after, columns):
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
