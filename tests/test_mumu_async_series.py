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


def exercise(producer, history, *, detailed=True):
    journal = []

    def record(kind, data):
        journal.append(dict(kind=kind, data=deepcopy(data)))

    record('log_header', dict(source='desktop_capture', desktop_run_id='a' * 32, build=dict(head='b' * 40)))
    runtime = BattleRuntime()
    record('lifecycle_header', dict(feed=runtime.feed.id, publication_version=2))
    runtime.record = lambda obs: record('lifecycle_observation', asdict(obs))
    runtime.record_terminal_ack = lambda data: record('terminal_ack_decision', data)
    collector = FakeCollector()
    collector._check_process_identity = lambda: None
    collector.diagnostics = ConnectionDiagnostics(connection_ok=True, version_actual='2.8.01',
                                                  version_status=VersionStatus.COMPATIBLE)
    collector.core.mc.process_instance = ('owned-boot', 55)
    collector.core.mc.pid = producer['first']['mark']['native_process_pid']
    session = CollectionSession(None, None, collector=collector, audit=record, debug_mode=lambda: detailed)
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
            result = deepcopy(source['batch'])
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
    for g, name in enumerate(('first', 'second'), 1):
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
        opening = runtime.poll(collector, observer)
        sessions = runtime.sessions
        assert opening.kind == 'sample' and sessions.event_status == 'recording', sessions.event_error
        assert sessions.adapter.event_stream.baseline_sequence == (g - 1) * 2
        assert opening.events['drain']['native_battle_start_events'] == [hit, commit]
        assert opening.events['drain']['hp_context'] == []
        assert opening.events['drain']['native_battle_start_hp_context'] == source['batch']['hp_context']
        collector.lifecycle['state'] = 3
        assert runtime.poll(collector, observer).kind == 'terminal'
        assert sessions.capture.terminal_pending
        destroyed = True
        collector.lifecycle['battle'] = None
        ending = runtime.poll(collector, observer)
        archive, = sessions.pop_archives()
        assert archive['event_status'] == 'finished', (archive['event_error'], ending.events.get('terminal_diagnostic'))
        assert archive['metadata']['terminal_ack_status'] == 'confirmed'
        assert archive['last_sample']['rows'][0]['damage'] == 0
        lane = archive['statistics']['rows'][cid]['settled_damage']
        assert lane['observed_hits'] == 1 and lane['known_hp_damage'] == g * 10
        record('archive_ready', archive)
        assert history.save(BattleRecord.from_archive(archive)).written
    assert acknowledgements == [2, 4]
    record('lifecycle_summary', runtime.sessions.live())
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
