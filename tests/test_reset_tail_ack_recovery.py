"""Real Frida request/reply ACK uncertainty after a verified reset-domain tail."""
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_capture import CaptureRetry
from event_observer import FridaEventObserver, ObserverStatus
from event_probe import NATIVE_PC_CONTRACT
from test_autochess_scope_end import OwnedScopeEnd
from test_boss_round_transition_tail import local_damage
from test_continuity_reset_retained_tail import install_observed_zero_receipt
from test_pc_serial_clock_reset_end import CollectorClockBattle, reset_native_clock


def test_reset_tail_unknown_ack_uses_issued_receipt_before_new_scope_or_read(monkeypatch):
    import test_autochess_scope_end

    class Source(CollectorClockBattle):
        def __init__(self):
            super().__init__()
            original = self.observer
            probe = FridaEventObserver(self.collector, None)
            probe.contract = NATIVE_PC_CONTRACT
            # The historical fixture already supplies bound PC envelopes.
            # Exercise the real request-ID and receipt owner below the live ABI.
            probe._request = probe._post_request
            probe._sampling_supported = probe._sampling_scheduler_supported = False
            probe.status = ObserverStatus.READY
            probe.request_timeout = 0
            probe.session = SimpleNamespace(is_detached=False)
            self.operations, self.remote_ack, self.lost = [], 0, 2

            def post(request):
                operation = request['operation']
                self.operations.append((operation, request.get('sequence')))
                if operation == 'mark':
                    reply = original.mark()
                elif operation == 'read':
                    reply = dict(original.read_through(request['through']), events=deepcopy([
                        event for event in self.queue if request['after'] < event['sequence'] <= request['through']]))
                elif operation == 'ack':
                    sequence = request['sequence']
                    original.commit_events(sequence)
                    self.remote_ack = max(self.remote_ack, sequence)
                    if sequence == 2 and self.lost:
                        self.lost -= 1
                        return
                    reply = dict(acknowledged=self.remote_ack)
                else:
                    raise AssertionError(operation)
                probe._message({'type': 'send', 'payload': {
                    'kind': 'arkdps-event-response', 'id': request['id'], 'result': reply}}, None)

            probe.script = SimpleNamespace(is_destroyed=False, post=post)
            probe.stop = lambda: pytest.fail('healthy Frida source must not be reinstalled')
            self.observer = probe

    monkeypatch.setattr(test_autochess_scope_end, 'CrossingPcBattle', Source)
    case = OwnedScopeEnd('native_pc', phase=6, mode='all')
    source = case.fixture
    source.collector.process.process_alive = lambda: True
    case.advance(1.25, amount=75)
    case.advance(1.5, phase=6, next_round=True)
    reset_native_clock(case)
    install_observed_zero_receipt(case, previous_clock={
        'frame': 45, 'game_time': 1.5, 'native_fixed_time': str(3 << 31)})
    case.advance(.5, amount=75)
    assert source.poll().kind == 'preparing'
    assert local_damage(source) == 375 and source.remote_ack == 2
    pending = source.runtime._pending_event_ack
    assert pending is not None and pending[5] is not None
    assert len(source.queue) == 1
    operations, records = len(source.operations), len(case.records)
    with pytest.raises(CaptureRetry):
        source.poll()
    assert source.operations[operations:] == [('ack', 2)]
    assert len(case.records) == records and source.runtime._pending_event_ack is pending
    assert local_damage(source) == 375 and source.observer.status is ObserverStatus.READY
    assert source.poll().kind == 'sample'
    assert local_damage(source) == 75 and source.remote_ack == 3 and source.queue == []
    assert source.runtime._pending_event_ack is None
    assert [seq for operation, seq in source.operations if operation == 'ack' and seq == 2] == [2, 2, 2]
    source.poll()
    assert local_damage(source) == 75
    replay = BattleSessions(source.runtime.feed.id)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    archives = list(source.runtime.sessions.pop_archives())
    assert archives[0]['last_sample']['multiplayer']['players'][2]['observed_damage'] == 375
    assert list(replay.pop_archives()) == archives
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
