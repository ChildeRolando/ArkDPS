"""Two ordinary Android openings from the production JS writer in an owned VM.

Only the transport receipts, process, lifecycle and independent samples are
synthetic. Keep the original hits, commits, clocks and Destroy fences intact.
"""
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
from runpy import run_path
import subprocess

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleRuntime
from capture_battles import replay_product
from collection_session import CollectionSession
from connection import ConnectionDiagnostics, VersionStatus
from event_observer import FridaEventObserver, ObserverStatus
from mumu_arm64_fakes import publication
from roster import CharacterEntry, RosterSnapshot
from test_battle_lifecycle import FakeCollector

ROOT = Path(__file__).resolve().parents[1]
tool = run_path(str(ROOT / 'tools/audit_ledger_coverage.py'))


@pytest.fixture(scope='module')
def reports():
    run = subprocess.run(['node', 'tests/native_pc_repeated_boundary_fixture.js', 'mumu'],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=30, check=True)
    return json.loads(run.stdout)


def exercise(producer, history, *, detailed=True, smoke=False):
    journal = []

    def record(kind, data):
        journal.append(dict(kind=kind, data=asdict(data) if kind == 'lifecycle_observation' else deepcopy(data)))

    record('log_header', dict(source='desktop_capture', desktop_run_id='a' * 32, build=dict(head='b' * 40)))
    runtime = BattleRuntime()
    record('lifecycle_header', dict(feed=runtime.feed.id, publication_version=2))
    collector = FakeCollector()
    collector._check_process_identity = lambda: None
    collector.diagnostics = ConnectionDiagnostics(connection_ok=True, version_actual='2.8.01',
                                                  version_status=VersionStatus.COMPATIBLE)
    collector.core.mc.process_instance = ('owned-boot', 55)
    collector.core.mc.pid = producer['first']['mark']['native_process_pid']
    session = CollectionSession(None, None, collector=collector, audit=record, debug_mode=lambda: detailed)
    session.enable_lifecycle(runtime)
    session._configure_observer(FridaEventObserver)
    observer = session.observer
    observer.status = ObserverStatus.READY
    observer._native_queue_generation = 1
    observer.probe_modes = dict(terminal_read_version=1)
    observer.binding.begin_session()
    acknowledgements = []

    def reply(operation, **args):
        end = mark['sequence']
        if operation == 'ack':
            assert args['sequence'] == end
            acknowledgements.append(end)
            return dict(acknowledged=end, queue_epoch=1)
        if operation == 'mark':
            result = deepcopy(source['terminal_mark'] if destroyed else mark)
        elif operation == 'read':
            assert args['through'] == end and not destroyed
            result = deepcopy(source['batch'] if end else source['zeroBatch'])
            if args.get('baseline') or args['after'] == end:
                assert args['after'] == end
                assert args.get('baseline') or acknowledgements[-1] == end
                result.update(events=[], hp_context=[])
            else:
                assert args['after'] == end - 2 and result['events'] == source['events']
            result.update(after=args['after'], through=end, sequence=end, epoch=mark['epoch'])
        else:
            assert operation == 'terminal_read' and destroyed and args['after'] == args['through'] == end
            result = deepcopy(source['terminal_batch'])
        result.update(queue_epoch=1, native_publication=publication(end, epoch=mark['epoch']))
        return result

    observer._post_request = reply
    if smoke:
        collector.lifecycle.update(battle=None, target='home', source='', state=0)
        assert runtime.poll(collector, observer).kind == 'waiting'
        collector.lifecycle.update(target='', source='level_a')
    for g, name in enumerate(('first',) if smoke else ('first', 'second'), 1):
        destroyed = False
        source = producer[name]
        mark = source['mark']
        assert mark['initial_boundary']['source'] == 'native-android-producer'
        assert mark['initial_boundary']['sequence'] == 2 * (g - 1)
        assert mark['atomic_hp_settlement_version'] == 8
        roots = {key: int(value, 16) for key, value in mark['native_identity'].items()}
        pair = roots['controller'], roots['native']
        collector.lifecycle.update(battle=pair, state=2, metadata=dict(platform='android',
            source_build='android:2.8.01', stage_id=mark['native_stage_id'], evidence='owned-fixture'))
        identity = ('owned-boot', 55, collector.core.mc.pid, pair[0], roots['stats'], roots['level'])
        collector.sample.update(battle_identity=pair, session=':'.join(map(str, identity)),
                                observer_logger=roots['logger'], presence_duration_supported=True)
        hit, commit = source['events']
        assert hit['kind'] == 'damage_settlement' and hit['amount'] == 0 and commit['kind'] == 'atomic_hp_commit'
        cid, uid = hit['source'], hit['source_character_uid']
        collector.sample['rows'][0].update(id=cid, healing=0.)
        collector.advance(time=1., frame=30, damage=0.)
        collector.roster = RosterSnapshot(30, (CharacterEntry(cid, uid, False, False, None, None, 0),),
                                          frozenset({uid}), True, 0)
        if smoke:
            mark = source['zero']
            collector.advance(time=0., frame=0, damage=0.)
            assert runtime.poll(collector, observer).kind == 'sample'
            record('published', runtime.display_sample())
            mark = source['mark']
            collector.advance(time=1., frame=30, damage=10.)
        opening = runtime.poll(collector, observer)
        sessions = runtime.sessions
        assert opening.kind == 'sample' and sessions.event_status == 'recording', sessions.event_error
        assert sessions.adapter.event_stream.baseline_sequence == (g - 1) * 2
        if smoke:
            assert opening.events['drain']['events'] == [hit, commit]
            record('published', runtime.display_sample())
            collector.lifecycle['metadata']['outcome'] = 'victory'
        else:
            assert opening.events['drain']['native_battle_start_events'] == [hit, commit]
            assert opening.events['drain']['hp_context'] == []
            assert opening.events['drain']['native_battle_start_hp_context'] == source['batch']['hp_context']
        collector.lifecycle['state'] = 3
        assert runtime.poll(collector, observer).kind == 'terminal'
        assert sessions.capture.terminal_pending
        if smoke:
            record('published', runtime.display_sample())
        destroyed = True
        collector.lifecycle['battle'] = None
        ending = runtime.poll(collector, observer)
        archive, = sessions.pop_archives()
        assert archive['event_status'] == 'finished', (archive['event_error'], ending.events.get('terminal_diagnostic'))
        assert archive['metadata']['terminal_ack_status'] == 'confirmed'
        assert archive['last_sample']['rows'][0]['damage'] == (10 if smoke else 0)
        lane = archive['statistics']['rows'][cid]['settled_damage']
        assert lane['observed_hits'] == 1 and lane['known_hp_damage'] == g * 10
        record('archive_ready', archive)
        assert history.save(BattleRecord.from_archive(archive)).written
        record('history_saved', dict(battle_id=archive['battle_id'], written=True, diagnostics=[]))
    assert acknowledgements == ([2] if smoke else [2, 4])
    if smoke:
        runtime.disconnected('capture_stopped')
    record('lifecycle_summary', runtime.sessions.live())
    record('coverage_closed', runtime.sessions.adapter.result())
    return journal


@pytest.fixture(scope='module')
def captured(reports, tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp('android-series')
    inputs = deepcopy(reports['valid'])
    history = BattleHistory(tmp_path / 'history')
    journal = exercise(inputs, history)
    assert inputs == reports['valid']
    return journal, tmp_path / 'history'


def test_repeated_android_openings_replay_through_history(captured, tmp_path):
    journal, directory = captured
    lines = [json.dumps(row, default=sorted) + '\n' for row in journal]
    assert replay_product(lines)['archives'] == 2
    path = tmp_path / 'run-part-000001.jsonl'
    path.write_text(''.join(lines), encoding='utf-8')
    audited = tool['audit_capture']([path], history_dir=directory, expected_head='b' * 40)
    assert [row['totals']['hp'] for row in audited['battles']] == [10, 20]
    assert [row['samples'] for row in audited['battles']] == [1, 1]
    assert all(tool['reconciled'](row) for row in audited['battles'])
    assert audited['delivery']['confirmed_through'] == 4 and audited['delivery']['replies'] == 2
    assert not audited['delivery']['terminal_review']
    assert [row['history']['archive_replay']['verified'] for row in audited['battles']] == [True, True]


def test_timing_disabled_never_changes_android_delivery(reports, tmp_path):
    journal = exercise(reports['valid'], BattleHistory(tmp_path), detailed=False)
    assert not any(row['kind'] == 'native_hook_request_timing' for row in journal)
    assert [row['data']['through'] for row in journal if row['kind'] == 'terminal_ack_decision'] == [2, 4]


@pytest.mark.parametrize('fault', [
    'before', 'drain', 'session', 'roots', 'capability', 'descriptor', 'pc', 'terminal', 'cursor',
    'second_birth', 'note', 'double_note',
])
def test_android_series_rejects_mixed_bindings_gaps_and_foreign_receipts(captured, tmp_path, fault):
    records, directory = captured
    rows = deepcopy(records)
    first, pending, end, second, _, _ = [r['data'] for r in rows if r['kind'] == 'lifecycle_observation']
    if fault == 'before':
        pending['events']['before']['native_identity']['stats'] = '0x20000'
    elif fault == 'drain':
        pending['events']['drain']['native_stage_id'] = 'other'
    elif fault == 'session':
        pending['sample']['session'] = 'changed:1'
    elif fault == 'roots':
        # Even when every later read agrees, the opening's logger cannot be replaced.
        pending['sample']['observer_logger'] = 0x20000
        for key in ('before', 'after', 'drain'):
            pending['events'][key]['native_identity']['logger'] = '0x20000'
    elif fault == 'capability':
        pending['events']['after']['atomic_hp_settlement_version'] = 8.0
    elif fault == 'descriptor':
        del first['events']['probe_contract']
    elif fault == 'pc':
        pending['sample']['native_window_guard'] = {'source': 'native_pc_guarded_read'}
    elif fault == 'terminal':
        end['events']['terminal_boundary']['active'] = False
    elif fault == 'cursor':
        replies = [r['data'] for r in rows if r['kind'] == 'native_hook_request_timing' and r['data']['op'] == 'ack']
        replies[0]['ack_returned'] += 1
    elif fault == 'second_birth':
        for point in (second['sample'], *(second['events'][k] for k in ('before', 'after', 'drain'))):
            point['native_session'] = point['native_session'].replace('owned-boot', 'different-boot')
    else:
        drain = first['events']['drain']
        if fault == 'note':
            drain['native_battle_start_hp_context'][0]['event_sequence'] += 1
        else:
            drain['hp_context'] = deepcopy(drain['native_battle_start_hp_context'])
        # Notes can invalidate diagnostic evidence but can never change payment.
        assert replay_product([json.dumps(row, default=sorted) for row in rows])['archives'] == 2
    path = tmp_path / 'run-part-000001.jsonl'
    path.write_text(''.join(json.dumps(row, default=sorted) + '\n' for row in rows), encoding='utf-8')
    with pytest.raises(ValueError):
        tool['audit_capture']([path], history_dir=directory, expected_head='b' * 40)


@pytest.mark.parametrize('case,reason', [
    ('unacked', 'events_precede_initial_boundary'), ('event_inside_transition', 'events_precede_initial_boundary'),
    ('clock', 'not_frame_zero'), ('closing_epoch', 'initial_observation_changed')])
def test_android_second_opening_requires_its_own_zero(reports, case, reason):
    mark = reports[case]['second']['zero']
    assert mark['initial_boundary'] is None
    assert mark['initial_boundary_diagnostics']['last_rejection'] == reason


def foreground_journal(captured):
    records, directory = captured
    probe = dict(assembly_version=6, settlement_writer='ledger', assembled_sha256='c' * 64,
                 native_sha256='d' * 64, bridge_sha256='e' * 64)
    header = dict(source='foreground_capture', debug_mode=True, settings=dict(platform='mumu'),
                  build=dict(head='b' * 40), desktop_run_id=None)
    rows = [
        dict(kind='metadata', data=dict(head='b' * 40, require_events=True, log_header=header)),
        dict(kind='connected', data=dict(pid=1234, process_instance=['owned-boot', 55], diagnostics=dict(
            platform='mumu', connection_ok=True, version_actual='2.8.01', version_status='compatible'))),
        dict(kind='observer_ready', data=dict(native_android_worker_version=1, probe_source=probe)),
        *deepcopy(records[1:]),
        dict(kind='stopped', data={}),
    ]
    return rows, directory


def test_foreground_uses_one_original_cli_file_without_a_desktop_run_id(captured, tmp_path):
    rows, directory = foreground_journal(captured)
    path = tmp_path / 'capture.jsonl'
    payload = b''.join((json.dumps(row, default=sorted) + '\n').encode() for row in rows)
    path.write_bytes(payload)
    result = tool['audit_capture']([path], history_dir=directory, expected_head='b' * 40, mumu_cli=True)
    assert result['source'] == 'foreground_capture' and 'desktop_run_id' not in result
    assert result['delivery']['status'] == 'observed_prefix_confirmed'
    assert result['writer_sha256'] == 'c' * 64 and result['through'] == 4
    assert [row['totals']['hp'] for row in result['battles']] == [10, 20]
    assert all(tool['reconciled'](row) for row in result['battles'])
    assert path.read_bytes() == payload
    with pytest.raises(ValueError, match='missing log header'):
        tool['audit_capture']([path], history_dir=directory, expected_head='b' * 40)


@pytest.mark.parametrize('fault', [
    'head', 'target', 'process', 'version', 'missing_ready', 'old_writer', 'capability', 'sha',
    'stop', 'error', 'late', 'mixed', 'no_history',
])
def test_foreground_does_not_relax_the_desktop_gate(captured, tmp_path, fault):
    rows, directory = foreground_journal(captured)
    if fault == 'head':
        rows[0]['data']['head'] = 'a' * 40
    elif fault == 'target':
        rows[0]['data']['log_header']['settings']['platform'] = 'native_pc'
    elif fault == 'process':
        rows[1]['data']['process_instance'][1] = 56
    elif fault == 'version':
        rows[1]['data']['diagnostics']['version_actual'] = '2.7.91'
    elif fault == 'missing_ready':
        del rows[2]
    elif fault == 'old_writer':
        rows[2]['data']['probe_source']['assembly_version'] = 3
    elif fault == 'capability':
        rows[2]['data']['native_android_worker_version'] = True
    elif fault == 'sha':
        del rows[2]['data']['probe_source']['bridge_sha256']
    elif fault == 'stop':
        rows.pop()
    elif fault == 'error':
        rows[-1]['data']['cleanup_errors'] = {'observer': ['no stop receipt']}
    elif fault == 'late':
        rows.append(dict(kind='failure', data={}))
    elif fault == 'no_history':
        directory = None
    path = tmp_path / 'capture.jsonl'
    path.write_text(''.join(json.dumps(row, default=sorted) + '\n' for row in rows), encoding='utf-8')
    with pytest.raises(ValueError):
        tool['audit_capture']([path, path] if fault == 'mixed' else [path], history_dir=directory,
                              expected_head='b' * 40, mumu_cli=True)


@pytest.fixture(scope='module')
def smoke_capture(reports, tmp_path_factory):
    directory = tmp_path_factory.mktemp('mumu-c8-acceptance')
    history = directory / 'history'
    rows, _ = foreground_journal((exercise(reports['valid'], BattleHistory(history), smoke=True), history))
    rows.insert(2, dict(kind='observer_game_init_ready', data=dict(pid=1234)))
    rows[3]['data']['remote'] = 'owned'
    return rows, history


def verify_smoke_journal(tmp_path, rows, history):
    from acceptance.verify_mumu_update import verify

    publications = [r['data'] for r in rows if r['kind'] == 'published']
    common = dict(pid=1234, process_instance=['owned-boot', 55], head='b' * 40, game_version='2.8.01',
                  frida_remote='owned', require_events=True)
    ready = dict(common, status='observer_ready', event_status='ready', event_error=None)
    closed, = [r['data'] for r in rows if r['kind'] == 'coverage_closed']
    summary = dict(common, samples=len(publications), error=None, last_sample=publications[-1],
                   final_statistics=closed)
    (tmp_path / 'capture.jsonl').write_text(''.join(json.dumps(row, default=sorted) + '\n' for row in rows),
                                          encoding='utf-8')
    for name, data in [('READY', ready), ('summary', summary)]:
        (tmp_path / (name + '.json')).write_text(json.dumps(data, default=sorted), encoding='utf-8')
    return verify(tmp_path, history_dir=history, expect_head=common['head'], game_version='2.8.01',
                  stage='Owned/OrdinaryFirst')


def test_mumu_update_smoke_requires_a_later_confirmed_archive(smoke_capture, tmp_path):
    rows, history = smoke_capture
    last = [r['data'] for r in rows if r['kind'] == 'published'][-1]
    assert last['event_status'] == 'recording' and last['lifecycle_state'] == 'finalizing'
    assert last['statistics']['ended'] is False
    result = verify_smoke_journal(tmp_path, rows, history)
    assert result['status'] == 'passed' and result['outcome'] == 'victory' and result['terminal_through'] == 2
    assert result['ledger_totals']['hp'] == 10 and result['positive_hp_owners'] == ['char_owned_source']
    assert not result['native_f32_replayed'] and not result['native_from_zero_verified']


@pytest.mark.parametrize('fault', [
    'unwritten', 'missing_decision', 'no_lobby', 'observer', 'published_rows', 'stale_clock',
    'terminal_note', 'extra_stream', 'missing_terminal', 'unreliable_sampling', 'rollback',
])
def test_android_c8_cannot_borrow_v7_or_other_battle_evidence(smoke_capture, tmp_path, fault):
    source, history = smoke_capture
    rows = deepcopy(source)
    publications = [r['data'] for r in rows if r['kind'] == 'published']
    observations = [r['data'] for r in rows if r['kind'] == 'lifecycle_observation']
    if fault == 'unwritten':
        next(r['data'] for r in rows if r['kind'] == 'history_saved')['written'] = False
    elif fault == 'missing_decision':
        rows = [r for r in rows if r['kind'] != 'terminal_ack_decision']
    elif fault == 'no_lobby':
        observations[0]['lifecycle']['target'] = 'loading'
    elif fault == 'observer':
        del rows[3]['data']['native_android_worker_version']
    elif fault == 'published_rows':
        publications[1]['native_rows'][0]['damage'] = 1000
    elif fault == 'stale_clock':
        publications[1]['event_watermark']['sequence'] = 0
    elif fault == 'terminal_note':
        next(r['data'] for r in rows if r['kind'] == 'coverage_closed')['ended'] = False
    elif fault == 'extra_stream':
        rows.insert(-1, dict(kind='drain', data=dict(events=[dict(sequence=3)])))
    elif fault == 'missing_terminal':
        rows = [r for r in rows if r['kind'] != 'lifecycle_observation' or r['data']['kind'] != 'end']
    elif fault == 'unreliable_sampling':
        publications[-1]['statistics_complete'] = False
    else:
        observations[2]['events']['drain']['events'].reverse()
    with pytest.raises(ValueError):
        verify_smoke_journal(tmp_path, rows, history)


def bracketed_opening(captured, *, overlap=False, deferred=False):
    from capture_battles import observation_from_json
    first = next(row['data'] for row in captured[0]
                 if row['kind'] == 'lifecycle_observation' and row['data']['kind'] == 'sample')
    row = deepcopy(first)
    sample = row['sample']
    sample.update(frame=32, game_time=1.25, guard=dict(start=32, end=32, complete=True))
    row['roster']['frame'] = 32
    window = row['events']
    before, after = window['before'], window['after']
    proof = []
    if overlap:
        before.update(frame=28, native_frame=28, game_time=.75, native_fixed_time=str(3 << 30),
                      epoch=1, sequence=0, native_publication=publication(0, epoch=1))
        proof.extend([[1, 30, 1.], [2, 30, 1.]])
    after.update(frame=34, native_frame=34, game_time=1.5, native_fixed_time=str(3 << 31))
    if deferred:
        proof.append([3, 33, 1.375])
        after.update(sequence=3, epoch=4, native_publication=publication(3, epoch=4))
    window['ordinary_event_window'] = dict(version=1, events=proof)
    return observation_from_json(row)


@pytest.mark.parametrize('overlap', [False, True])
@pytest.mark.parametrize('deferred', [False, True])
def test_ordinary_opening_preserves_the_real_counter_clock_and_exact_cut(captured, overlap, deferred):
    from battle_lifecycle import BattleSessions
    from event_capture import source_attribution_batch
    row = bracketed_opening(captured, overlap=overlap, deferred=deferred)
    sessions = BattleSessions(row.feed)
    window = row.events
    raw = deepcopy(window)
    owners = source_attribution_batch(window['drain'], 2, 2, sample=row.sample, mark=window['after'], window=window)
    assert list(owners['source_events']) == window['drain']['native_battle_start_events']
    sessions.consume(row)
    assert sessions.event_status == 'recording', sessions.event_error
    stream = sessions.adapter.event_stream
    assert (stream.baseline_sequence, stream.sequence, stream.frame, stream.game_time) == (0, 2, 32, 1.25)
    assert window == raw
    hit = window['drain']['native_battle_start_events'][0]
    assert sessions.adapter.result()['rows'][hit['source']]['settled_damage']['known_hp_damage'] == 10


@pytest.mark.parametrize('fault', [
    'no_window', 'cut', 'gap', 'overlap', 'clock', 'same_frame', 'missing_origin', 'future', 'guard',
])
def test_ordinary_opening_cannot_borrow_an_unproved_prefix(captured, fault):
    from event_probe import BarrierBusy, StreamGap, verified_native_battle_start
    row = bracketed_opening(captured, overlap=True, deferred=True)
    window = row.events
    proof = window['ordinary_event_window']['events']
    if fault == 'no_window':
        del window['ordinary_event_window']
    elif fault == 'cut':
        window['sequence'] = 3
    elif fault == 'gap':
        proof.pop()
    elif fault == 'overlap':
        proof[0][1] -= 1
    elif fault == 'clock':
        proof[0][2] = .875
    elif fault == 'same_frame':
        proof[-1][1] = 32
    elif fault == 'missing_origin':
        del window['before']['initial_boundary']
    elif fault == 'future':
        window['drain']['through'] = 3
    else:
        row.sample['guard']['end'] += 1
    with pytest.raises((StreamGap, BarrierBusy)):
        verified_native_battle_start(row.sample, window['drain'], window['after'], window=window)


def split_publication(captured):
    row = bracketed_opening(captured, overlap=True, deferred=True)
    window = row.events
    drain = window['drain']
    # The publisher has seen the next callback. The bounded range stops at
    # the two events covered by the earlier, independently guarded frame.
    drain.update(sequence=3, native_publication=window['after']['native_publication'])
    window['after']['ledger_coverage'] = deepcopy(drain['ledger_coverage'])
    data = asdict(row)
    audit, restored = tool['BattleSeries']().select(data, run_path(
        str(ROOT / 'tools/audit_event_receipts.py'))['EventReceipts']())
    batch = restored['events']['drain']
    follow = dict(batch, after=2, through=4, sequence=4, hp_context=[], events=[
        dict(kind='enemy_finish', sequence=3, frame=33, game_time=1.375),
        dict(kind='enemy_finish', sequence=4, frame=34, game_time=1.5)])
    return audit, restored, follow


def test_audit_verifies_delivery_past_a_pending_publication(captured):
    audit, row, follow = split_publication(captured)
    window = row['events']
    saved = deepcopy(window)
    audit.add(window['drain'], window=window, sample=row['sample'])
    assert audit.cursor == 2 and audit.coverage is None
    with pytest.raises(ValueError, match='unreleased'):
        audit.report()
    audit.add(follow)
    assert audit.report()['through'] == 4
    assert audit.total['hits'] == 1 and window == saved


@pytest.mark.parametrize('fault', ['proof', 'tip', 'publication', 'clock', 'skip', 'coverage', 'missing'])
def test_audit_cannot_skip_clock_or_coverage_at_an_intermediate_publication(captured, fault):
    audit, row, follow = split_publication(captured)
    window = row['events']
    batch = window['drain']
    if fault == 'proof':
        del window['ordinary_event_window']
    elif fault == 'tip':
        batch['sequence'] += 1
    elif fault == 'publication':
        batch['native_publication'] = {}
    elif fault == 'clock':
        follow['events'][0]['game_time'] += .01
    elif fault == 'skip':
        follow['after'] += 1
        follow['events'].pop(0)
    elif fault == 'coverage':
        batch['ledger_coverage'] = deepcopy(batch['ledger_coverage'])
        batch['ledger_coverage']['hits'] += 1
        window['after']['ledger_coverage'] = deepcopy(batch['ledger_coverage'])
    else:
        follow.update(events=[], sequence=2, through=2)
    with pytest.raises(ValueError):
        audit.add(batch, window=window, sample=row['sample'])
        audit.add(follow)
