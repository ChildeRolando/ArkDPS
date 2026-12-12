"""Cross-stream FPS evidence uses the original presentation clock and source identity."""
import hashlib
import json
from datetime import datetime, timezone

from test_log_triage import db, tailer_mod


def utc(second):
    return datetime.fromtimestamp(1796923000 + second, timezone.utc).isoformat()


def write(store, part, line_no, kind, **data):
    body = json.dumps({'kind': kind, 'data': data}).encode()
    row = tailer_mod.make_row(body, run=part.split('/')[-1].split('-part')[0],
                              part=part, line_no=line_no)
    return store.ingest([row])[0][0], hashlib.sha256(body).hexdigest()


def seed(store, part, line_no=1, start=100, end=101):
    raw_id, _ = write(store, part, line_no, 'game_fps', fps=0, status='ok',
                      source='dxgi_present', pid=1234, process_created_filetime=11,
                      window_start_utc=utc(start) if start is not None else None,
                      window_end_utc=utc(end) if end is not None else None,
                      observed_at_utc=utc(180))
    store.keep_ids([raw_id], before=0, after=0)
    store.keep_fps_context(raw_id)
    return store.connection.execute('SELECT id FROM kept WHERE part=? AND line_no=?',
                                    (part, line_no)).fetchone()[0]


def test_rotation_and_late_events_survive_expiry_and_restart(tmp_path):
    path = tmp_path / 'triage.db'
    fps, cap = 'build/fps-part-1', 'build/cap-part-1'
    with db.TriageDB(path, raw_seconds=2) as store:
        store.remember_part_session(cap, 'desktop-run', 'capture')
        store.remember_part_session(fps, 'desktop-run', 'fps')
        _, first_sha = write(store, cap, 1, 'native_capture_pressure', utc=utc(88))
        # An old sample from a separate round, or a different stream from the
        # same second, must never become evidence for this FPS window.
        write(store, cap, 2, 'capture_health', utc=utc(20))
        for other, session in [('other/cap', 'desktop-run'), ('build/old-run', 'yesterday')]:
            store.remember_part_session(other, session, 'capture')
            write(store, other, 1, 'capture_health', utc=utc(99))
        store.expire_raw(now=10**10)
        assert store.budget()['raw_records'] == 0
    with db.TriageDB(path, raw_seconds=2) as store:
        hit = seed(store, fps)
        assert store.refresh_fps_context() == 1
        # The other stream can rotate and arrive after the seed's raw row is gone.
        store.expire_raw(now=10**10)
    with db.TriageDB(path, raw_seconds=2) as store:
        next_cap = 'build/cap-part-2'
        store.remember_part_session(next_cap, 'desktop-run', 'capture')
        _, second_sha = write(store, next_cap, 1, 'capture_health', utc=utc(115), age_ms=2500)
        write(store, next_cap, 2, 'performance_timing', utc=utc(117))
        assert store.refresh_fps_context() == 1
        assert store.refresh_fps_context() == 0
        store.expire_raw(now=10**10)
        context = store.kept_context(hit, before=0, after=0, max_chars=0)
        assert context['source'] == 'kept'
        assert [r['kind'] for r in context['records']] == ['game_fps']
        related = context['related_capture']
        assert related['status'] == 'matched' and related['desktop_run_id'] == 'desktop-run'
        assert [(r['part'], r['line_no'], r['sha256']) for r in related['records']] == [
            (cap, 1, first_sha), (next_cap, 1, second_sha)]
        assert all(r['verified'] and hashlib.sha256(r['text'].encode()).hexdigest() == r['sha256']
                   for r in related['records'])


def test_bounded_anchors_and_large_samples_keep_position_and_observed_frame(tmp_path):
    with db.TriageDB(tmp_path/'store.db') as store:
        fps, cap = 'build/fps', 'build/capture'
        hit = seed(store, fps)
        store.remember_part_session(fps, 's', 'fps')
        store.remember_part_session(cap, 's', 'capture')
        for i in range(60):
            write(store, cap, i, 'native_performance_timing', utc=utc(101+i/100))
        _, digest = write(store, cap, 61, 'lifecycle_observation', sample={
            'frame': 1770, 'observed_at': 1796923100.25,
            'autochess_context': {'phase': 4, 'round': 10}, 'large': 'x' * db.FPS_BODY_LIMIT})
        write(store, cap, 62, 'desktop_enemy_state_delta_v1', utc=utc(100), large='x'*65536)
        store.refresh_fps_context()
        store.expire_raw(now=10**10)
        related = store.related_capture(hit, max_chars=20)
        assert [r['kind'] for r in related['records']] == ['lifecycle_observation','native_performance_timing']
        frame, timing = related['records']
        assert frame['locator'] == {'frame':1770, 'round':10, 'phase':4,'observed_at':1796923100.25}
        assert frame['sha256'] == digest and not frame['raw_retained'] and not frame['verified']
        assert timing['verified'] and '已截断' in timing['text']
        assert store.budget()['kept_records'] == 2


def test_fps_requires_headers_and_actual_presentation_clock(tmp_path):
    with db.TriageDB(tmp_path/'store.db') as store:
        hit = seed(store, 'one/fps')
        android = seed(store, 'two/fps', start=None, end=None)
        assert store.related_capture(hit)['status'] == 'missing_session'
        store.remember_part_session('one/fps', 's', 'fps')
        store.remember_part_session('two/fps', 's2', 'fps')
        write(store, 'one/capture', 0, 'performance_timing', utc=utc(99))
        store.refresh_fps_context()
        assert store.related_capture(hit)['status'] == 'no_capture_evidence'
        assert store.related_capture(android)['status'] == 'missing_event_time'
        store.remember_part_session('one/capture', 's', 'capture')
        store.refresh_fps_context()
        assert store.related_capture(hit)['status'] == 'matched'


def test_same_desktop_reconnect_rejects_wrong_game_pid_or_birth_before_sampling(tmp_path):
    with db.TriageDB(tmp_path / 'reconnect.db') as store:
        fps, cap = 'package/fps', 'package/cap'
        hit = seed(store, fps)
        store.remember_part_session(fps, 's', 'fps')
        store.remember_part_session(cap, 's', 'capture')
        for i, (pid, birth) in enumerate([(1234, 12), (4242, 11), (1234, 11)]):
            write(store, cap, i, 'native_capture_pressure', utc=utc(100.5 + i / 10),
                  async_capture=dict(pid=pid, process_created_filetime=birth))
        write(store, cap, 3, 'performance_timing', utc=utc(101), pid=6543)
        write(store, cap, 4, 'native_performance_timing', utc=utc(101), native=dict(pid=4242))
        store.refresh_fps_context()
        records = store.related_capture(hit)['records']
        assert [r['line_no'] for r in records] == [2, 3]
        assert records[0]['locator']['process_created_filetime'] == 11
        assert 'pid' not in records[1]['locator']


def test_android_does_not_reuse_foreign_presentation_clock(tmp_path):
    with db.TriageDB(tmp_path / 'android.db') as store:
        raw_id, _ = write(store, 'pkg/fps', 1, 'game_fps', source='surfaceflinger',
                          window_start_utc=utc(100), window_end_utc=utc(101))
        store.keep_ids([raw_id], before=0, after=0)
        store.keep_fps_context(raw_id)
        assert store.related_capture(1)['status'] == 'missing_event_time'


def test_upgrade_recovers_v2_hot_window_without_rescanning_source(tmp_path):
    path = tmp_path / 'hot.db'
    cap = 'pkg/cap'
    session = 'a' * 32
    with db.TriageDB(path) as old:
        write(old, cap, 0, 'log_header', desktop_run_id=session, source='desktop_capture')
        _, sha = write(old, cap, 1, 'lifecycle_observation', sample={
            'observed_at': 1796923100.4, 'frame': 1770, 'paused': False})
        old.connection.execute('DELETE FROM fps_anchors')
        old._set_state('schema_version', '2')
        old._set_state('tailer_offsets', '{"pkg/cap":{"offset":1234}}')
    with db.TriageDB(path) as store:
        assert store.budget()['raw_records'] == 2
        assert store._get_state('tailer_offsets') == '{"pkg/cap":{"offset":1234}}'
        hit = seed(store, 'pkg/fps')
        store.remember_part_session('pkg/fps', session, 'fps')
        store.refresh_fps_context()
        store.expire_raw(now=10**10)
        records = store.related_capture(hit)['records']
        assert len(records) == 1 and records[0]['sha256'] == sha and records[0]['verified']
        assert records[0]['locator']['frame'] == 1770


def test_watch_recovers_header_after_old_sessions_expired(tmp_path):
    from test_log_triage import keeper_mod, rules_mod, part_name

    cap = tmp_path / 'captures'
    fps = tmp_path / 'performance' / 'fps'
    cap.mkdir()
    fps.mkdir(parents=True)
    def append(folder, kind, **data):
        with (folder / part_name(1)).open('ab') as stream:
            stream.write(json.dumps(dict(kind=kind, data=data)).encode() + b'\n')
    for directory, source in [(cap, 'desktop_capture'), (fps, 'game_fps')]:
        append(directory, 'log_header', desktop_run_id='b' * 32, source=source)
    with db.TriageDB(tmp_path / 'idle.db') as store:
        tail = tailer_mod.Tailer(cap, store, sink=keeper_mod.RuleSink(store, rules_mod.load_rules()))
        assert tail.read_new()[0] == 2
        store.expire_raw(now=10**10)
        assert not store.connection.execute('SELECT 1 FROM triage_part_session').fetchall()
        append(cap, 'capture_health', utc=utc(100))
        append(fps, 'game_fps', status='ok', source='dxgi_present', frame_count=0, fps=0,
               duration_ms=1000, sample_seq=1, pid=1, process_created_filetime=12,
               window_start_utc=utc(100), window_end_utc=utc(101))
        assert tail.read_new()[0] == 2
        assert store.related_capture(store.seeds()['items'][0]['id'])['status'] == 'matched'


def test_one_worker_read_can_report_stale_and_recovered_at_the_exact_same_time(tmp_path):
    path = tmp_path / 'pair.db'
    cap = 'pkg/cap'
    with db.TriageDB(path) as store:
        store.remember_part_session(cap, 's', 'capture')
        store.remember_part_session('pkg/fps', 's', 'fps')
        hit = seed(store, 'pkg/fps')
        write(store, cap, 506, 'capture_health', utc=utc(100), phase='stale', age_ms=2047)
        store.refresh_fps_context()
        write(store, cap, 507, 'capture_health', utc=utc(100), phase='recovered', gap_ms=2047)
        store.refresh_fps_context()
        store.expire_raw(now=10**10)
    with db.TriageDB(path) as store:
        rows = store.related_capture(hit)['records']
        assert [r['line_no'] for r in rows] == [506, 507]
        assert [json.loads(r['text'])['data']['phase'] for r in rows] == ['stale', 'recovered']
        assert all(r['verified'] for r in rows)


def test_v3_migration_recovers_other_phase_from_existing_hot_records(tmp_path):
    path = tmp_path / 'v3.db'
    cap = 'pkg/cap'
    with db.TriageDB(path) as store:
        store.remember_part_session(cap, 's', 'capture')
        store.remember_part_session('pkg/fps', 's', 'fps')
        hit = seed(store, 'pkg/fps')
        write(store, cap, 1, 'capture_health', utc=utc(100), phase='recovered')
        store.refresh_fps_context()
        write(store, cap, 2, 'capture_health', utc=utc(100), phase='stale')
        store.connection.execute("UPDATE fps_links SET locator='{}', bucket=CAST(at AS INTEGER)")
        store.connection.execute("UPDATE fps_anchors SET locator='{}'")
        store.connection.execute("UPDATE fps_windows SET dirty=0")
        store._set_state('schema_version', '3')
    for _ in range(2):
        with db.TriageDB(path) as store:
            rows = store.related_capture(hit)['records']
            assert [r['line_no'] for r in rows] == [1, 2]
            assert store.refresh_fps_context() == 0
