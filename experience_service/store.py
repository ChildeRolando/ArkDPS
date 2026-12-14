"""Allowlisted, idempotent ingestion. The database never contains raw client identifiers."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RULES = json.loads(Path(__file__).with_name('contract.json').read_text(encoding='utf-8'))
ZONE = timezone(timedelta(hours=8))
VERSION = re.compile(r'(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}(?:-rc\.[1-9][0-9]{0,5})?')
HEX_ID = re.compile(r'[a-f0-9]{32}')
FORGET = '/v1/forget'
REPORTS = '/v1/reports'
FEEDBACK = '/v1/feedback'
MAX_DATABASE_BYTES = 256 * 1024 * 1024


class Rejected(ValueError):
    """A closed error vocabulary. Never echo user-controlled values."""

    def __init__(self, status=400):
        super().__init__('invalid report')
        self.status = status


def today():
    return datetime.now(ZONE).date()


def require(ok):
    if not ok:
        raise Rejected()


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def decode(body):
    if len(body) > RULES['max_bytes']:
        raise Rejected(413)
    try:
        obj = json.loads(body.decode('utf-8'), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as exc:
        raise Rejected() from exc
    require(type(obj) is dict and type(obj.get('schema')) is int and obj['schema'] == RULES['schema'])
    return obj


def check_common(record, now):
    require(type(record['day']) is str and type(record['version']) is str and VERSION.fullmatch(record['version']))
    try:
        day = date.fromisoformat(record['day'])
    except ValueError as exc:
        raise Rejected() from exc
    require(day.isoformat() == record['day'] and 0 <= (now - day).days < RULES['pending_days'])


def check_report(record, now):
    require(type(record) is dict and set(record) == {
        'report_id', 'day', 'version', 'entry', 'outcome', 'groups', 'labels', 'counts'})
    check_common(record, now)
    require(type(record['report_id']) is str and HEX_ID.fullmatch(record['report_id']))
    require(record['entry'] in ('new', 'existing', 'returning', 'unknown'))
    require(record['outcome'] in ('complete', 'partial', 'unconfirmed'))
    groups = record['groups']
    require(type(groups) is list and 0 < len(groups) <= len(RULES['groups']))
    require(all(type(g) is str and g in RULES['groups'] for g in groups)
            and len(set(groups)) == len(groups))
    labels, counts = record['labels'], record['counts']
    require(type(labels) is dict and type(counts) is dict)
    allowed = {name: values for g in groups for name, values in RULES['groups'][g]['labels'].items()}
    counters = {key for g in groups for key in RULES['groups'][g]['counters']}
    require(all(k in allowed and v in allowed[k] for k, v in labels.items()))
    require(all(k in counters and type(v) is int and 1 <= v <= 1_000_000 for k, v in counts.items()))
    n = lambda key: counts.get(key, 0)
    first = labels.get('first_result')
    if first is not None:
        require(n('connection_attempt') > 0)
        require(first != 'connected' or n('connected') > 0)
        require(first != 'failed' or n('connection_failed') > 0)
    require('connect_time' not in labels or first == 'connected')
    require(n('coverage_complete') + n('coverage_incomplete') <= n('event_finished')
            <= n('history_reviewed') <= n('history_saved'))
    require(n('shield_unknown') <= n('event_finished') and n('mapping_conflict') <= n('history_reviewed'))
    require(n('recovered_10s') <= n('recovered') <= n('stale'))
    require(n('stale_busy') + n('stale_read') <= n('stale'))
    require(n('update_found') <= n('check_ok'))
    require(n('layout_seen') <= 1 and n('sample_seen') <= 1)
    require(all(n(k) <= n('layout_seen') for k in ('side_enabled', 'multiplayer_enabled', 'hud_configured')))


def identity(secret):
    # Only /forget receives the random 32-byte erasure capability.
    return hashlib.sha256(bytes.fromhex(secret)).hexdigest()[:32]


def _key(identifier):
    return hashlib.sha256(('ArkDPS/v1/' + identifier).encode('ascii')).digest()


def check_diagnostics(data):
    """Optional, individually previewed bug details. Never part of automatic reports."""
    rules = RULES['diagnostics']
    note, events = data.get('note', ''), data.get('trace', [])
    if 'note' in data:
        require(type(note) is str and 0 < len(note) <= rules['note_limit'] and note == note.strip())
        require(re.fullmatch(rules['note_alphabet'], note) and not re.search(rules['note_reject'], note))
    if 'trace' in data:
        require(type(events) is list and 0 < len(events) <= rules['max_events'])
        previous = rules['seconds']
        for row in events:
            require(type(row) is dict and set(row) == {'ago', 'event', 'detail'})
            age, event = row['ago'], row['event']
            require(type(age) is int and 0 <= age <= previous and age % 5 == 0)
            require(event in rules['related'][data['issue']] and row['detail'] in rules['events'][event])
            previous = age
    return (note, json.dumps(events, sort_keys=True, separators=(',', ':'))) if note or events else None


@contextmanager
def database(path):
    conn = sqlite3.connect(path, timeout=1)
    try:
        conn.execute('PRAGMA secure_delete = ON')
        conn.execute('PRAGMA foreign_keys = ON')
        page = conn.execute('PRAGMA page_size').fetchone()[0]
        conn.execute(f'PRAGMA max_page_count = {MAX_DATABASE_BYTES // page}')
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS reports (
                subject BLOB NOT NULL, report TEXT NOT NULL, day TEXT NOT NULL,
                version TEXT NOT NULL, entry TEXT NOT NULL, outcome TEXT NOT NULL,
                groups_json TEXT NOT NULL, labels_json TEXT NOT NULL, counts_json TEXT NOT NULL,
                PRIMARY KEY(subject, report)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS by_day ON reports(day);
            CREATE TABLE IF NOT EXISTS forgotten (
                subject BLOB PRIMARY KEY, until_day TEXT NOT NULL
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS by_expiry ON forgotten(until_day);
            CREATE TABLE IF NOT EXISTS feedback (
                ticket BLOB PRIMARY KEY, day TEXT NOT NULL, version TEXT NOT NULL, issue TEXT NOT NULL,
                platform TEXT NOT NULL, status TEXT NOT NULL, fps TEXT NOT NULL
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS by_feedback_day ON feedback(day);
            CREATE TABLE IF NOT EXISTS feedback_details (
                ticket BLOB PRIMARY KEY REFERENCES feedback(ticket) ON DELETE CASCADE,
                note TEXT NOT NULL, trace TEXT NOT NULL
            ) WITHOUT ROWID;
        ''')
        yield conn
    finally:
        conn.close()


def expire(conn, now):
    cutoff = (now - timedelta(days=RULES['retention_days'] - 1)).isoformat()
    conn.execute('DELETE FROM reports WHERE day < ?', (cutoff,))
    conn.execute('DELETE FROM feedback WHERE day < ?',
                 ((now - timedelta(days=RULES['feedback_days'] - 1)).isoformat(),))
    conn.execute('DELETE FROM forgotten WHERE until_day < ?', (now.isoformat(),))


def ingest(conn, path, body, *, now=None):
    now = now or today()
    data = decode(body)
    if path == FORGET:
        require(set(data) == {'schema', 'secret'} and type(data['secret']) is str
                and re.fullmatch(r'[0-9a-f]{64}', data['secret']))
        key = _key(identity(data['secret']))
        with conn:
            expire(conn, now)
            conn.execute('DELETE FROM reports WHERE subject = ?', (key,))
            conn.execute('DELETE FROM feedback WHERE ticket = ?', (key,))
            # An older, already in-flight request must not recreate deleted rows.
            until = (now + timedelta(days=RULES['pending_days'])).isoformat()
            conn.execute('INSERT OR REPLACE INTO forgotten VALUES (?, ?)', (key, until))
        return
    if path == FEEDBACK:
        # An independent random deletion capability per ticket. A short
        # typed note and a bounded, categorized trace are explicitly optional.
        require(set(data) - {'note', 'trace'} == {'schema', 'ticket', 'day', 'version', *RULES['feedback']})
        require(type(data['ticket']) is str and HEX_ID.fullmatch(data['ticket']))
        check_common(data, now)
        require(all(data[k] in values for k, values in RULES['feedback'].items()))
        details = check_diagnostics(data)
        key = _key(data['ticket'])
        row = (key, data['day'], data['version'], data['issue'], data['platform'], data['status'], data['fps'])
        with conn:
            expire(conn, now)
            if conn.execute('SELECT 1 FROM forgotten WHERE subject = ?', (key,)).fetchone():
                raise Rejected(410)
            result = conn.execute('INSERT OR IGNORE INTO feedback VALUES(?,?,?,?,?,?,?)', row)
            if result.rowcount:
                if details:
                    conn.execute('INSERT INTO feedback_details VALUES(?,?,?)', (key, *details))
            else:
                saved = conn.execute('SELECT * FROM feedback WHERE ticket = ?', (key,)).fetchone()
                extra = conn.execute('SELECT note, trace FROM feedback_details WHERE ticket = ?', (key,)).fetchone()
                if saved != row or extra != details:
                    raise Rejected(409)
        return
    require(path == REPORTS and set(data) == {'schema', 'experience_id', 'reports'})
    require(type(data['experience_id']) is str and HEX_ID.fullmatch(data['experience_id']))
    reports = data['reports']
    require(type(reports) is list and 1 <= len(reports) <= RULES['max_reports'])
    for record in reports:
        check_report(record, now)
    require(len({r['report_id'] for r in reports}) == len(reports))
    key = _key(data['experience_id'])
    with conn:
        expire(conn, now)
        if conn.execute('SELECT 1 FROM forgotten WHERE subject = ?', (key,)).fetchone():
            raise Rejected(410)
        for rec in reports:
            row = (key, rec['report_id'], rec['day'], rec['version'], rec['entry'], rec['outcome'],
                   *(json.dumps(rec[k], sort_keys=True, separators=(',', ':')) for k in ('groups', 'labels', 'counts')))
            inserted = conn.execute('INSERT OR IGNORE INTO reports VALUES(?,?,?,?,?,?,?,?,?)', row)
            if not inserted.rowcount:
                old = conn.execute('SELECT * FROM reports WHERE subject = ? AND report = ?', row[:2]).fetchone()
                if old != row:
                    raise Rejected(409)
