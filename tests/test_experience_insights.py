"""Private synthetic fixtures for operator analysis, one-off cases and the service host."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from pathlib import Path
import threading
from urllib.request import build_opener, ProxyHandler, Request

import pytest

from experience_service.analytics import summarize
from experience_service.insights import release_health
from experience_service.receiver import LocalServer, Receiver
from experience_service.store import (FEEDBACK, FORGET, REPORTS, RULES, Rejected, database,
                                      expire, identity, ingest)
from experience_service.windows_service import run
from ops.experience import edge
from ops.experience.pack import build

NOW = date(2026, 12, 14)
OLD = '1.0.0-rc.60'
NEW = '1.0.0-rc.61'
SECRET = 'a' * 64
TICKET = identity(SECRET)
LOG = [{'ago': 15, 'event': 'stale', 'detail': 'read_failed'},
       {'ago': 0, 'event': 'fps', 'detail': 'low'}]
NOTE = '卡住几秒后恢复，HUD 掉帧。'


@pytest.fixture
def db():
    with database(':memory:') as conn:
        yield conn


def feedback(**changes):
    return json.dumps(dict(dict(schema=1, day=NOW.isoformat(), ticket=TICKET, version=NEW,
                                issue='lag', platform='native_pc', status='playing', fps='low'),
                           **changes)).encode()


def submit(db, actor, age, version=NEW, entry='returning', outcome='complete', *,
           counts=None, labels=None, slot=0):
    day = NOW - timedelta(days=age)
    item = dict(report_id=f'{age * 1000 + slot:032x}', day=day.isoformat(), version=version, entry=entry,
                outcome=outcome, groups=list(RULES['groups']), labels=labels or {}, counts=counts or {})
    body = dict(schema=1, experience_id=f'{actor:032x}', reports=[item])
    ingest(db, REPORTS, json.dumps(body).encode(), now=day)


def test_feedback_anonymous_idempotent_independently_erasable(db):
    submit(db, 1, 0)
    payload = feedback(trace=LOG, note=NOTE)
    for _ in range(2):
        ingest(db, FEEDBACK, payload, now=NOW)
    ingest(db, FEEDBACK, feedback(ticket='b' * 32), now=NOW)
    saved = db.execute('SELECT note,trace FROM feedback_details').fetchall()
    assert len(saved) == 1 and saved[0][0] == NOTE and json.loads(saved[0][1]) == LOG
    assert TICKET not in str(db.execute('SELECT * FROM feedback').fetchall())
    for changed in (feedback(), feedback(issue='stalled'), feedback(note=NOTE), feedback(fps='mid')):
        with pytest.raises(Rejected) as exc:
            ingest(db, FEEDBACK, changed, now=NOW)
        assert exc.value.status == 409
    ingest(db, FORGET, json.dumps(dict(schema=1, secret=SECRET)).encode(), now=NOW)
    assert db.execute('SELECT count(*) FROM feedback_details').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM feedback').fetchone()[0] == 1
    assert db.execute('SELECT count(*) FROM reports').fetchone()[0] == 1
    with pytest.raises(Rejected) as exc:
        ingest(db, FEEDBACK, payload, now=NOW)
    assert exc.value.status == 410


@pytest.mark.parametrize('changes', [
    dict(note=''), dict(note=None), dict(note='  '), dict(note='UID 12345'), dict(note='x@example.com'),
    dict(note='账号'), dict(note='Z:\\private'), dict(note='www.example.com'), dict(note='123 456'),
    dict(note='x\ny'), dict(note='a' * 25), dict(note='长' * 161), dict(note='<img>'),
    dict(ticket=SECRET), dict(issue='other private'), dict(experience_id='b' * 32), dict(utc='yesterday'),
    dict(status=None), dict(platform='windows_name'), dict(fps=42), dict(version='candidate'),
    dict(day='2026-12-07'), dict(console='raw'), dict(trace=None), dict(trace=[]),
    dict(trace=LOG * 13), dict(trace=LOG[::-1]), dict(trace=LOG, issue='history'),
    dict(trace=[dict(LOG[0], ago=True)]), dict(trace=[dict(LOG[0], ago=121)]),
    dict(trace=[dict(LOG[0], ago=3)]), dict(trace=[dict(LOG[0], age_ms=1000)]),
    dict(trace=[dict(LOG[0], detail='exception message')]), dict(trace=[dict(LOG[0], event='player')]),
    dict(trace=[None]), dict(trace=[dict(LOG[0], event={})])
])
def test_closed_feedback_contract(db, changes):
    with pytest.raises(Rejected):
        ingest(db, FEEDBACK, feedback(**changes), now=NOW)
    assert db.execute('SELECT count(*) FROM feedback').fetchone()[0] == 0


def test_aggregate_never_reads_case_details_and_respects_expiration(db):
    for i in range(9):
        ingest(db, FEEDBACK, feedback(ticket=f'{i:032x}', note=NOTE, trace=LOG), now=NOW)
    assert not summarize(db, now=NOW)['feedback']
    ingest(db, FEEDBACK, feedback(status='unknown', fps='unknown'), now=NOW)
    data = summarize(db, now=NOW)
    assert data['feedback'] == [dict(issue='lag', tickets=10, low=None, stale=None)]
    assert all(k not in json.dumps(data, ensure_ascii=False) for k in (TICKET, NOTE, 'read_failed', 'reference'))
    ingest(db, FEEDBACK, feedback(ticket='d' * 32, status='stale', fps='high'), now=NOW)
    assert summarize(db, now=NOW)['feedback'][0] == dict(issue='lag', tickets=11, low=[9, 10], stale=[1, 10])
    with db:
        expire(db, NOW + timedelta(days=29))
    assert db.execute('SELECT count(*) FROM feedback_details').fetchone()[0] == 9
    with db:
        expire(db, NOW + timedelta(days=30))
    assert db.execute('SELECT count(*) FROM feedback_details').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM feedback').fetchone()[0] == 0


def test_disjoint_request_budgets_and_recovery():
    with LocalServer(('127.0.0.1', 0), Receiver) as server:
        for path, limit in ((REPORTS, 48), (FEEDBACK, 12), (FORGET, 24)):
            assert all(server.admit(path, at=4.0) for _ in range(limit))
            assert not server.admit(path, at=4.999)
            assert server.admit(path, at=5.0)


def test_service_shutdown_and_reopen_with_same_private_state(tmp_path):
    path = tmp_path / 'receiver.sqlite'
    for _ in range(2):
        ports, stop, started = [], threading.Event(), threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(run, path, stop, lambda port: (ports.append(port), started.set()), port=0)
            try:
                assert started.wait(4)
                from experience_service.store import today
                payload = feedback(day=today().isoformat(), note=NOTE, trace=LOG)
                request = Request(f'http://127.0.0.1:{ports[0]}/v1/feedback', payload,
                                  {'Content-Type': 'application/json'})
                with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
                    assert response.status == 204 and response.read() == b''
            finally:
                stop.set()
            task.result(timeout=4)
    with database(path) as state:
        assert state.execute('SELECT count(*) FROM feedback_details').fetchone()[0] == 1


def test_mature_funnel_first_observation_segment_and_distinct_incidents(db):
    for actor in range(20):
        counts = dict(worker_started=1, worker_stopped=1, connection_attempt=1, layout_seen=1,
                      check_failed=1, stale=2, history_saved=1, sample_seen=1)
        if actor < 10:
            counts.update(connected=1, side_enabled=1, hud_configured=1)
        else:
            counts.update(connection_failed=1)
        labels = dict(platform='native_pc', game='2.8.01', backend='native',
                      first_result='connected' if actor < 10 else 'failed')
        submit(db, actor, 21, OLD, 'new', counts=counts, labels=labels)
        submit(db, actor, 21, OLD, counts={'stale': 1, 'check_failed': 1}, labels={'platform': 'native_pc'}, slot=1)
        if actor < 10:
            submit(db, actor, 14)
        submit(db, actor, 7)
    data = summarize(db, now=NOW)
    g = data['growth']
    assert g['segments']['first_connected']['7'] == [10, 10]
    assert g['segments']['first_failed']['7'] == [0, 10]
    assert g['segments']['hud_on'] == g['segments']['side_on']
    assert g['segments']['side_off']['7'] == [0, 10]
    assert g['funnel']['all'] == g['funnel'][OLD] == [20, 20, 10, 10, 10]
    assert g['new'] == g['battle_active'] == g['repeat_check_errors'] == 20
    assert g['observed_span'] == 15 and g['saves_per_active_writer'] == 1
    assert data['recent']['sizes']['affected:stale'] == 20
    assert any(c['affected'] == 10 and c['item'] == 'connection_failed' and c['observed'] == 20
               for c in data['health']['clusters'])


@pytest.mark.parametrize('first,back,expected', [(22, 7, 10), (21, 7, None), (21, 6, None)])
def test_return_needs_fourteen_whole_days_and_late_window(db, first, back, expected):
    for actor in range(10):
        submit(db, actor, first, entry='existing')
        submit(db, actor, back)
    data = summarize(db, now=NOW)
    assert data['growth']['returned'] == expected
    assert data['growth']['new'] is None and data['growth']['existing'] == 10
    assert data['retention']['7'] is None


def test_adoption_unknown_days_and_complete_quality_on_upgrade(db):
    for actor in range(40):
        submit(db, actor, 19, OLD)
        if actor < 20:
            submit(db, actor, 11, NEW if actor < 12 else OLD)
        elif actor < 30:
            submit(db, actor, 11, NEW)
            submit(db, actor, 11, OLD, slot=1)
    data = summarize(db, now=NOW)
    old = next(x for x in data['adoption'] if x['version'] == OLD)
    assert old['up'] == [12, 20] and old['down'] == [0, 20]
    assert old['ambiguous'] == old['absent'] == [10, 40]
    assert data['moves'] == [[OLD, NEW, 12]]
    assert data['adoption'][0]['current'] == [12, 30] and data['adoption'][0]['saved'] is None
    for actor in range(40, 60):
        submit(db, actor, 20, OLD)
        submit(db, actor, 14, NEW, outcome='complete' if actor < 50 else 'partial')
        if actor < 45 or actor >= 50:
            submit(db, actor, 7, NEW, counts={'history_saved': 1})
    new = summarize(db, now=NOW)['adoption'][0]
    assert new['saved'] == [5, 10] and new['milestones'][0] is not None


@pytest.mark.parametrize('next_value,expected', [(None, 'pending'), (2, 'near_baseline'), (4, 'watch'), (7, 'persists')])
def test_review_alert_follow_up_requires_a_large_enough_denominator(next_value, expected):
    def sample(failed, total):
        return {'values': {'check_failed': failed, 'check_ok': total - failed}, 'sizes': {}}
    latest = '1.0.0-rc.62'
    releases = {latest: sample(next_value or 0, 100 if next_value else 99),
                NEW: sample(6, 100), OLD: sample(1, 100)}
    alert, = release_health(releases)['alerts']
    assert alert['state'] == expected and alert['reference'] == [1, 100]
    assert alert['target'] == NEW and alert['change'] == 5 and alert['threshold'] == 5
    releases[OLD] = sample(0, 99)
    assert release_health(releases)['alerts'] == []


def test_scoped_edge_delta_and_bundle_are_reproducible(tmp_path):
    snippet = (Path(edge.__file__).parent / 'Caddyfile.inc').read_text(encoding='utf-8')
    old = b'example.com {\r\n    reverse_proxy 127.0.0.1:3100\r\n}\r\n'
    new = edge.insert(old, 'example.com', snippet)
    assert new.startswith(b'example.com {\r\n') and new.endswith(old.split(b'\r\n', 1)[1])
    assert b'log_skip' in new and b'127.0.0.1:9086' in new
    with pytest.raises(edge.Refuse):
        edge.insert(new, 'example.com', snippet)
    with pytest.raises(edge.Refuse):
        edge.verify_delta({'unrelated': 2}, {'unrelated': 4})
    assert build(tmp_path / 'a.zip') == build(tmp_path / 'b.zip')


@pytest.mark.parametrize('n,affected,flag', [(19, 12, None), (20, 9, False), (20, 10, True)])
def test_same_version_compatibility_alert_requires_distinct_environments(db, n, affected, flag):
    from experience_service.admin import drafts
    for actor in range(n):
        label = {'platform': 'native_pc'}
        submit(db, actor, 9, counts={'connection_attempt': 1}, labels=label)
        counts = dict(connection_attempt=1)
        if actor < affected:
            counts['connection_failed'] = 12
        for slot in range(2):
            submit(db, actor, 2, counts=counts, labels=label, slot=slot)
        submit(db, actor, 0, counts=dict(connection_attempt=1, connection_failed=1),
               labels=label, outcome='partial')
    data = summarize(db, now=NOW)
    rows = data['health']['compatibility']
    if flag is None:
        assert not rows and not drafts(data)
        return
    result = next(r for r in rows if r['item'] == 'connection_failed')
    assert result['previous'] == [0, n] and result['recent'] == [affected, n] and result['review'] == flag
    assert bool(drafts(data)) == flag
    if flag:
        draft, = drafts(data)
        assert draft['key'].endswith('native_pc/connection_failed') and draft['start_agent'] is False


def test_private_admin_export_integrity_and_separation(db, capsys, tmp_path):
    from hashlib import sha256
    from ops.experience.bootstrap import envelope, export_cases, export_summary
    from experience_service.admin import cases_text, render, unpack
    path = tmp_path / 'private.sqlite'
    with database(path) as conn:
        from experience_service.store import today
        ingest(conn, FEEDBACK, feedback(day=today().isoformat(), note=NOTE, trace=LOG))
    ref = sha256(('ArkDPS/v1/' + TICKET).encode('ascii')).hexdigest().upper()[:12]
    export_cases(path, 1, ref)
    sealed = capsys.readouterr().out
    case = cases_text(unpack(sealed, cases=True))
    assert ref in case and NOTE in case and 'read_failed' in case and TICKET not in case
    with pytest.raises(ValueError):
        unpack(sealed, cases=False)
    export_cases(path, 2)
    assert unpack(capsys.readouterr().out, cases=True) == []
    export_summary(path)
    encoded = capsys.readouterr().out
    with pytest.raises(ValueError):
        unpack(encoded[:-9], cases=False)
    summary = unpack(encoded, cases=False)
    dest = tmp_path / 'internal.html'
    assert not render(summary, dest)
    assert ref not in dest.read_text(encoding='utf-8') and dest.with_suffix('.drafts.json').is_file()
    summary['growth']['note'] = NOTE
    with pytest.raises(ValueError):
        render(summary, dest)
    envelope({'unknown': 1}, 'SUMMARY')
    with pytest.raises(ValueError):
        render(unpack(capsys.readouterr().out, cases=False), dest)


def test_operator_draft_identity_is_stable_but_not_reused_after_payload_changes(db):
    from experience_service.admin import drafts
    data = summarize(db, now=NOW)
    data['health'] = release_health({
        NEW: {'values': dict(check_ok=80, check_failed=20), 'sizes': {}},
        OLD: {'values': dict(check_ok=99, check_failed=1), 'sizes': {}}
    })
    first = drafts(data)[0]
    assert first == drafts(data)[0] and not first['start_agent']
    assert 'request_id' not in drafts(data, demo=True)[0]
    data['through'] = '2026-12-15'
    later = drafts(data)[0]
    assert later['key'] == first['key'] and later['request_id'] != first['request_id']


def test_service_upgrade_from_original_schema_preserves_existing_reports(tmp_path):
    dbfile = tmp_path / 'old.sqlite'
    with database(dbfile) as db:
        submit(db, 1, 0)
        db.executescript('DROP TABLE feedback_details; DROP TABLE feedback;')
    with database(dbfile) as db:
        ingest(db, FEEDBACK, feedback(note=NOTE, trace=LOG), now=NOW)
        assert db.execute('SELECT count(*) FROM reports').fetchone()[0] == 1
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
