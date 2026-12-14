"""Only synthetic client payloads and ephemeral local receivers."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from http.client import HTTPConnection
import json
from pathlib import Path

import pytest

from experience_service.__main__ import export
from experience_service.analytics import MIN_SUBJECTS, summarize, version_key
from experience_service.receiver import LocalServer, Receiver
from experience_service.store import (FORGET, REPORTS, Rejected, RULES, database, expire,
                                      identity, ingest, today)
from experience_service.synthetic import populate


NOW = date(2026, 12, 14)
SECRET = 'c' * 64
SUBJECT = identity(SECRET)
FIRST = '1.0.0-rc.61'


def report(**changes):
    return dict(dict(report_id='a' * 32, day=NOW.isoformat(), version=FIRST, entry='new', outcome='complete',
                     groups=['connection'], labels={'first_result': 'connected'},
                     counts={'connection_attempt': 1, 'connected': 1}), **changes)


def payload(*reports, subject=SUBJECT):
    return json.dumps(dict(schema=1, experience_id=subject, reports=reports or [report()])).encode()


@pytest.fixture
def db():
    with database(':memory:') as conn:
        yield conn


def count(db):
    return db.execute('SELECT count(*) FROM reports').fetchone()[0]


def test_loopback_receipts_do_not_echo_or_log_client_data(db, capsys):
    with LocalServer(('127.0.0.1', 0), Receiver) as server, ThreadPoolExecutor(max_workers=1) as pool:
        server.db = db
        server.timeout = 3

        def submit(path, body, media='application/json'):
            def request():
                client = HTTPConnection('127.0.0.1', server.server_port, timeout=4)
                try:
                    client.request('POST', path, body, {'Content-Type': media})
                    response = client.getresponse()
                    assert response.read() == b'' and response.getheader('Cache-Control') == 'no-store'
                    return response.status
                finally:
                    client.close()

            task = pool.submit(request)
            server.handle_request()
            return task.result(timeout=5)

        valid = payload(report(day=today().isoformat()))
        assert submit(REPORTS, valid, 'text/plain') == 415
        assert submit(REPORTS, payload(report(account='sample-only'))) == 400
        assert count(db) == 0
        assert submit(REPORTS, valid) == submit(REPORTS, valid) == 204 and count(db) == 1
        assert submit(FORGET, json.dumps({'secret': SECRET, 'schema': 1}).encode()) == 204
        assert submit(REPORTS, valid) == 410 and count(db) == 0
        assert capsys.readouterr() == ('', '')


def test_dedupe_and_collision_are_atomic(db):
    ingest(db, REPORTS, payload(), now=NOW)
    ingest(db, REPORTS, payload(), now=NOW)
    assert count(db) == 1
    with pytest.raises(Rejected) as exc:
        ingest(db, REPORTS, payload(report(report_id='b' * 32), report(entry='existing')), now=NOW)
    assert exc.value.status == 409 and count(db) == 1
    assert SUBJECT not in str(db.execute('SELECT * FROM reports').fetchall())


@pytest.mark.parametrize('changes', [
    {'account': 'player'}, {'labels': {'platform': 'private-hostname'}}, {'counts': {'player_uid': 1}},
    {'counts': {'connection_attempt': -1}}, {'counts': {'connected': True}}, {'counts': {'connected': 3.5}},
    {'counts': {'connected': 1000001}}, {'counts': {'connected': 0}},
    {'labels': {'theme': 'babel'}}, {'counts': {'pc_fps_low': 10}}, {'groups': []},
    {'labels': {'connect_time': 'under_5s'}}, {'counts': {'connection_attempt': 1}},
    {'labels': {'first_result': 'failed'}}, {'counts': {'connected': 1}},
    {'groups': ['connection', 'connection']}, {'groups': ['quality', 'other']},
    {'groups': ['quality'], 'labels': {}, 'counts': {'coverage_complete': 2, 'history_saved': 1}},
    {'groups': ['performance'], 'labels': {}, 'counts': {'stale': 1, 'recovered': 2}},
    {'groups': ['features'], 'labels': {}, 'counts': {'hud_configured': 1}},
    {'report_id': 'a' * 31}, {'version': '1.0.0-rc.1/username'}, {'entry': 'arbitrary text'},
    {'version': '01.0.0'}, {'day': '2026-12-15'}, {'day': '2026-12-07'},
    {'day': '20261214'}, {'day': '2026-12-14T09:10:00Z'}, {'outcome': 'debug'},
    {'groups': [None]}, {'counts': None}, {'labels': []}
])
def test_no_unknown_or_out_of_scope_fields_persist(db, changes):
    with pytest.raises(Rejected):
        ingest(db, REPORTS, payload(report(**changes)), now=NOW)
    assert count(db) == 0


@pytest.mark.parametrize('body', [
    b'{', b'\xff', b'[]', b'null', b' ' * 32769, b'[' * 1100 + b']' * 1100,
    payload().replace(b'"schema": 1', b'"schema": true'),
    payload().replace(b'"schema": 1', b'"schema": 1,"schema": 1'),
    payload().replace(b'"connected": 1', b'"connected": 1,"connected": 1'),
    payload().replace(b'"schema": 1', b'"schema": 1,"username": "private"'),
    payload(report(), report()), payload(*[report(report_id=f'{i:032x}') for i in range(17)]),
    payload(subject='invalid')
], ids=['truncated', 'encoding', 'array', 'null', 'too-large', 'too-deep', 'bool',
        'duplicate-top', 'duplicate-counter', 'unknown', 'duplicate-id', 'batch-limit', 'bad-id'])
def test_invalid_envelopes(db, body):
    with pytest.raises(Rejected):
        ingest(db, REPORTS, body, now=NOW)
    assert count(db) == 0


def test_deletion_needs_credential_and_rejects_late_delivery(db):
    ingest(db, REPORTS, payload(), now=NOW)
    other = 'f' * 32
    ingest(db, REPORTS, payload(subject=other), now=NOW)
    with pytest.raises(Rejected):
        ingest(db, FORGET, json.dumps({'schema': 1, 'secret': SUBJECT}).encode(), now=NOW)
    assert count(db) == 2
    for _ in range(2):
        ingest(db, FORGET, json.dumps({'schema': 1, 'secret': SECRET}).encode(), now=NOW)
    assert count(db) == 1
    with pytest.raises(Rejected) as exc:
        ingest(db, REPORTS, payload(), now=NOW)
    assert exc.value.status == 410
    with db:
        expire(db, NOW + timedelta(days=8))
    assert db.execute('SELECT count(*) FROM forgotten').fetchone()[0] == 0
    assert count(db) == 1


def test_expiry_on_idle_and_cohort_suppression(db):
    ingest(db, REPORTS, payload(), now=NOW)
    result = summarize(db, now=NOW)
    assert result['recent'] is None and result['releases'] == {} and result['activity'] == [None] * 3
    with db:
        expire(db, NOW + timedelta(days=RULES['retention_days'] - 1))
    assert count(db) == 1
    with db:
        expire(db, NOW + timedelta(days=RULES['retention_days']))
    assert count(db) == 0


def test_unique_subjects_and_mature_cohorts(db):
    first = NOW - timedelta(days=14)
    for i in range(MIN_SUBJECTS):
        subject = f'{i:032x}'
        ingest(db, REPORTS, payload(report(day=first.isoformat()), subject=subject), now=first)
        if i < 6:
            day = first + timedelta(days=7)
            ingest(db, REPORTS, payload(report(day=day.isoformat(), report_id='1'*32, entry='returning'),
                                        subject=subject), now=day)
        ingest(db, REPORTS, payload(report(report_id='2'*32, entry='returning'),
                                    report(report_id='3'*32, entry='returning'), subject=subject), now=NOW)
    result = summarize(db, now=NOW)
    assert result['retention'] == {'1': [0, 10], '3': [0, 10], '7': [6, 10], '14': None, '30': None, '90': None}
    assert result['activity'] == [10, 10, 10]
    assert result['recent']['values']['reports'] == 36
    assert 'history_saved' not in result['recent']['values']
    assert 'theme' not in result['recent']['sizes']


def test_demo_is_independent_and_aggregate_only(db, tmp_path):
    populate(db, NOW)
    summary = summarize(db, now=NOW)
    assert summary['pairs'] and summary['moves'] and len(summary['daily']) == 30
    assert summary['retention']['90'][1] == 68
    assert summary['releases'][FIRST]['values']['new_observed'] >= MIN_SUBJECTS
    assert summary['recent']['values']['recovered_10s'] > 0
    assert version_key('1.0.0') > version_key('1.0.0-rc.90') > version_key('1.0.0-rc.9')
    path = tmp_path / 'dashboard.html'
    export(summary, path, demo=True)
    text = path.read_text(encoding='utf-8')
    assert '"demo":true' in text and '/*EXPERIENCE_DATA*/' not in text
    assert all(word not in text for word in ('report_id', 'experience_id', 'private-player', 'fetch(', 'https://'))
    assert all(row[0] not in text for row in db.execute('SELECT report FROM reports LIMIT 10'))


def test_large_group_does_not_expose_sparse_source_or_partial_first_session(db):
    for i in range(MIN_SUBJECTS):
        counts = {'connection_attempt': 1, 'worker_started': 1, 'worker_stopped': 1}
        if i == 0:
            counts.update(pc_fps_low=10000, history_saved=5, connected=1)
        ingest(db, REPORTS, payload(report(
            groups=['connection', 'quality', 'performance'], counts=counts,
            labels={'first_result': 'connected'} if i == 0 else {},
            outcome='partial' if i == 0 else 'complete'), subject=f'{i:032x}'), now=NOW)
    summary = summarize(db, now=NOW)['recent']
    assert summary['values']['reports_performance'] == MIN_SUBJECTS
    assert summary['values']['new_unknown'] == MIN_SUBJECTS - 1
    for name in ('pc_fps_low', 'pc_fps_unknown', 'history_saved', 'new_connected', 'new_saved', 'new_observed'):
        assert name not in summary['values']
    assert 'pc_fps' not in summary['sizes']


def test_unambiguous_group_ownership():
    counters = [v for group in RULES['groups'].values() for v in group['counters']]
    labels = [v for group in RULES['groups'].values() for v in group['labels']]
    assert len(set(labels + counters)) == len(labels + counters)


def test_no_experience_dependency_in_game_or_live_poll():
    root = Path(__file__).resolve().parents[1]
    for name in ('desktop_bridge.py', 'desktop_audit.py', 'collector.py', 'collection_session.py',
                 'battle_lifecycle.py', 'event_capture.py', 'game_fps.py', 'battle_history.py'):
        assert 'experience_service' not in (root / name).read_text(encoding='utf-8')
    app = root / 'desktop/ArkDPS.Desktop'
    for name in ('MainWindow.GameFps.cs', 'MainWindow.EventCapture.cs', 'BridgeClient.cs', 'PerformanceTimings.cs'):
        assert 'experience' not in (app / name).read_text(encoding='utf-8').lower()
    code = (app / 'MainWindow.xaml.cs').read_text(encoding='utf-8')
    calls = [line.strip() for line in code.splitlines() if 'experience' in line.lower()]
    assert len(calls) == 3
    assert calls[0] == 'StartExperience();' and 'experience.Finish(' in calls[-1]
    reducer = (app / 'ExperienceReducer.cs').read_text(encoding='utf-8')
    assert all(word not in reducer for word in ('BridgeClient', 'RequestAsync', 'Process.', 'Timer', 'HttpClient'))
