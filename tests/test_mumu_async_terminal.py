"""Exercise Android C8 through lifecycle, final transaction and history."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from battle_history import BattleRecord
from connection import VersionStatus
from event_observer import FridaEventObserver, ObserverStatus
from event_probe import MUMU_C8_CONTRACT
from mumu_arm64_fakes import publication
from test_native_pc_terminal_tail import owned_battle, ROOTS
from test_terminal_counters import packet


def android_source(*, later=False, corrupt=None):
    collector, runtime, base, records, calls, closed = owned_battle(atomic_hp_version=8)
    del collector.process, collector.observer_binding
    collector.core.mc.process_instance = ('owned-boot', 100)
    collector._check_process_identity = lambda: None
    collector.diagnostics = SimpleNamespace(version_actual='2.8.01', version_status=VersionStatus.COMPATIBLE)
    collector.lifecycle['metadata'].update(platform='android', source_build='android:2.8.01')
    identity = tuple(int(ROOTS[key], 16) for key in ('controller', 'native'))
    collector.lifecycle['battle'] = identity
    session = ':'.join(map(str, ('owned-boot', 100, 42, identity[0], int(ROOTS['stats'], 16), int(ROOTS['level'], 16))))
    collector.sample.update(session=session, observer_logger=int(ROOTS['logger'], 16), battle_identity=identity)
    collector.sample['rows'][0]['healing'] = 0.
    observer = FridaEventObserver(collector, 'offline')
    observer.session = SimpleNamespace(is_detached=False)
    observer.script = SimpleNamespace(is_destroyed=False)
    observer.status = ObserverStatus.READY
    observer.probe_modes = dict(terminal_read_version=1)
    observer._native_queue_generation = 1

    def request(operation, **arguments):
        reply = base._pipe.request(operation, **arguments)
        reply['queue_epoch'] = 1
        if operation != 'ack':
            reply['native_publication'] = publication(reply['sequence'], epoch=reply['epoch'])
            reply['terminal_counter_snapshot_version'] = 1
            if closed[0]:
                fence = reply['terminal_boundary']
                frame, when = (60, 20.) if later else (30, 10.)
                clock = dict(frame=frame, game_time=when, native_frame=frame,
                             native_fixed_time=str(int(when * (1 << 32))))
                fence.update(clock, native_generation=7, native_process_pid=42,
                             native_identity=deepcopy(ROOTS), native_stage_id='owned-stage')
                reply.update(clock)
                fence['terminal_counter_snapshot'] = packet(fence)
                if corrupt:
                    corrupt(operation, reply)
        return reply
    observer._post_request = request
    return collector, runtime, observer, records, calls, closed


def android_battle(*, later=False, corrupt=None):
    collector, runtime, observer, records, calls, closed = android_source(later=later, corrupt=corrupt)
    start = runtime.poll(collector, observer)
    assert runtime.sessions.event_status == 'recording', (runtime.sessions.event_error, start.events)
    assert observer.binding._terminal_cache is not None
    if not later:
        collector.lifecycle['state'] = 3
        assert runtime.poll(collector, observer).kind == 'terminal'
        assert runtime.sessions.capture.terminal_pending
        assert runtime.sessions.adapter.statistics.end_time is None
    records.append(dict(sequence=1, frame=40 if later else 30, game_time=13. if later else 10.,
                        source='a', kind='skill_end', amount=1, proof=dict(method='Character.OnSkillFinish')))
    closed[0] = True
    collector.lifecycle['battle'] = None
    ending = runtime.poll(collector, observer)
    archive, = runtime.sessions.pop_archives()
    return runtime, archive, ending, calls


@pytest.mark.parametrize('later', [False, True])
def test_android_c8_closes_only_after_destroy_tail_and_persists_independent_counters(later):
    runtime, archive, ending, calls = android_battle(later=later)
    assert archive['event_status'] == 'finished', (archive.get('event_error'), ending.events.get('terminal_diagnostic'))
    assert runtime.sessions.capture.contract is MUMU_C8_CONTRACT
    assert archive['metadata']['terminal_ack_status'] == 'confirmed'
    assert archive['metadata']['final_counter_status'] == 'verified_at_final_watermark'
    assert archive['metadata']['native_counter_watermark']['frame'] == (60 if later else 30)
    assert archive['statistics']['game_time'] == (20. if later else 10.)
    assert archive['last_sample']['frame'] == 30
    assert archive['statistics']['hp_settlement_basis'] == 'atomic_hp_v8_ledger_only'
    assert archive['statistics']['rows']['a']['damage'] == 55
    # Native counter revisions cannot manufacture HP ledger payments.
    assert archive['statistics']['rows']['a']['settled_damage']['known_hp_damage'] == 0
    assert runtime.sessions.adapter.event_stream.sequence == 1
    assert [call for call in calls if call[0] == 'ack'] == [('ack', 1)]
    assert BattleRecord.from_archive(archive).to_dict()['duration'] == (20. if later else 10.)


@pytest.mark.parametrize('case', ['mirror', 'session', 'scope', 'missing', 'downgrade', 'root', 'stale', 'sum'])
def test_android_counter_cannot_authorize_a_new_clock_or_ack_without_proof(case):
    def corrupt(operation, reply):
        fence = reply['terminal_boundary']
        certificate = fence['terminal_counter_snapshot']
        if case == 'mirror' and operation == 'terminal_read':
            certificate['global_total'] += 1
        if case == 'session':
            fence['native_session'] = 'old-process'
        if case == 'scope':
            fence['native_stage_id'] = 'ACT3AUTOCHESS'
        if case == 'missing':
            del fence['terminal_counter_snapshot']
        if case == 'downgrade':
            reply['atomic_hp_settlement_version'] = 7
        if case == 'root':
            fence['native_identity']['logger'] = '0x60000'
        if case == 'stale':
            certificate.update(frame=30, native_frame=30)
        if case == 'sum':
            certificate['rows'][0]['damage'] += 1
    runtime, archive, _, calls = android_battle(later=True, corrupt=corrupt)
    assert archive['event_status'] == 'gap'
    assert archive['metadata'].get('terminal_ack_status') != 'confirmed'
    assert runtime.sessions.adapter.event_stream.sequence == 0
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage'] == 0
    assert not [call for call in calls if call[0] == 'ack']


@pytest.mark.parametrize('on_sample', [False, True])
def test_ordinary_window_defers_next_frame_and_retries_if_a_callback_crosses_the_sample(on_sample):
    collector, runtime, owner, records, calls, _ = android_source()
    post = owner._post_request
    seen = []

    def advance(frame):
        collector.advance(time=float(frame - 20), frame=frame, damage=0.)
        collector.sample['guard'] = dict(start=frame, end=frame, complete=True)

    def push(frame):
        records.append(dict(sequence=len(records) + 1, frame=frame, game_time=float(frame - 20),
                            source='a', kind='skill_end', amount=1, proof=dict(method='Character.OnSkillFinish')))

    def request(op, **args):
        if op == 'mark' and args['sampling'] == 'confirm' and collector.sample['frame'] == 32:
            advance(33)
            push(33)
        reply = post(op, **args)
        if op != 'ack':
            reply['native_publication']['bounded_read_version'] = 1
            if op == 'read':
                reply.update(bounded_read_version=1, hp_context=[])
        if op == 'mark' and args['sampling'] == 'fresh':
            seen.append((collector.sample['frame'], owner._committed_sequence))
            if collector.sample['frame'] == 31:
                advance(32)
                push(32 if on_sample else 31)
        return reply

    owner._post_request = request
    advance(30)
    runtime.poll(collector, owner)
    advance(31)
    push(31)
    accepted = runtime.poll(collector, owner)
    if on_sample:
        assert seen == [(30, 0), (31, 0), (33, 0)]
        assert accepted.sample['frame'] == 33 and 'ordinary_event_window' not in accepted.events
    else:
        assert accepted.sample['frame'] == 32
        assert accepted.events['ordinary_event_window']['events'] == [[2, 31, 11.], [3, 33, 13.]]
        assert owner._committed_sequence == 2
        assert accepted.events['drain']['events'] == records[:2]
        assert runtime.poll(collector, owner).events['drain']['events'] == records[2:]
    assert owner._committed_sequence == runtime.sessions.adapter.event_stream.sequence == 3
    assert [call[1] for call in calls if call[0] == 'ack'] == ([3] if on_sample else [2, 3])


@pytest.mark.parametrize('later_event', [False, True])
def test_cross_frame_sample_binds_destroy_without_acking_a_future_callback(later_event):
    collector, runtime, owner, records, calls, closed = android_source(later=True)
    post = owner._post_request

    def advance(frame):
        collector.advance(time=float(frame - 20), frame=frame, damage=0.)
        collector.sample['guard'] = dict(start=frame, end=frame, complete=True)

    def push():
        records.append(dict(sequence=1, frame=33, game_time=13., source='a', kind='skill_end',
                            amount=1, proof=dict(method='Character.OnSkillFinish')))

    def request(op, **args):
        if op == 'mark' and args.get('sampling') == 'confirm' and not closed[0]:
            advance(33)
            if later_event:
                push()
        reply = post(op, **args)
        if op != 'ack':
            reply['native_publication']['bounded_read_version'] = 1
            if op in ('read', 'terminal_read'):
                reply.update(bounded_read_version=1, hp_context=[])
        if op == 'mark' and args.get('sampling') == 'fresh' and not closed[0]:
            advance(32)
        return reply

    owner._post_request = request
    advance(30)
    sample = runtime.poll(collector, owner)
    assert sample.sample['frame'] == 32 and sample.events['after']['frame'] == 33
    assert owner.binding._terminal_cache is not None and owner._committed_sequence == 0
    assert not [call for call in calls if call[0] == 'ack']
    if not later_event:
        push()
        records[0].update(frame=40, game_time=16.)
    closed[0] = True
    collector.lifecycle['battle'] = None
    end = runtime.poll(collector, owner)
    archive, = runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished', (archive.get('event_error'), end.events)
    assert archive['metadata']['terminal_ack_status'] == 'confirmed'
    assert archive['last_sample']['frame'] == 32
    assert archive['metadata']['native_counter_watermark']['frame'] == 60
    assert [call for call in calls if call[0] == 'ack'] == [('ack', 1)]
