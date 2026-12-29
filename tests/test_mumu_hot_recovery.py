"""Lose only the MuMu event transport. The cumulative connection must survive."""
import json

import pytest

from capture_battles import replay_product
from capture_cli import json_value
from collection_session import WAITING_OBSERVER
from collector import ProcessChanged
from event_capture import CaptureRetry
from event_observer import ObserverStatus
from test_collection_session import LiveObserver, event
from test_mumu_observer_residency import guarded, SERVER


class Detachable(LiveObserver):
    lost = False
    status = ObserverStatus.READY

    def disconnect(self):
        self.lost = True
        self.status = ObserverStatus.FAILED
        self.error = 'connection-terminated'

    def should_reconnect_android(self):
        return self.lost

    def mark(self):
        if self.lost:
            raise RuntimeError('detached')
        return super().mark()


def open_session(factory=Detachable):
    session, collector, calls = guarded()
    records = []
    session.audit = lambda kind, data: records.append(json.loads(json.dumps(
        dict(kind=kind, data=data), default=json_value)))
    session.observer_factory = factory
    session.connect()
    return session, collector, calls, records


def step(collector, amount):
    collector.frame += 1
    collector.game_time += 1
    collector.damage += amount


def hit(session, collector, amount):
    step(collector, amount)
    observer = session.observer
    observer.sequence += 1
    observer.epoch += 1
    observer.events = [event(observer.sequence, collector.frame, collector.game_time, amount)]
    return session.read()


def test_same_battle_multiple_detaches_reset_only_event_cursor_and_replay_each_segment():
    session, collector, calls, journal = open_session()
    try:
        first = session.read()
        lease = session._observer_lease
        clock = session.runtime
        for iteration in range(1, 4):
            assert hit(session, collector, 20)['event_status'] == 'recording'
            old = session.observer
            old.disconnect()
            step(collector, 30)
            baseline = session.read()
            assert baseline['event_status'] == 'recording'
            assert session.observer is not old and session.runtime is clock
            assert session._observer_lease is lease and not session.android_recovering
            assert baseline['native_session'] == first['native_session']
            assert baseline['event_watermark']['sequence'] == 0
            assert baseline['statistics']['rows']['char_a']['damage'] == collector.damage
            assert baseline['statistics']['rows']['char_a']['observed_damage'] == 0
            sample = hit(session, collector, 15)
            row = sample['statistics']['rows']['char_a']
            assert row['observed_damage'] == 15 and row['damage'] == collector.damage
            assert row['event_coverage_complete'] is False
            assert calls.count('attach') == iteration + 1 and calls.count('detach') == iteration
            assert calls.count('transport') == 1 and 'collector_close' not in calls
    finally:
        session.close()
    assert [r['data']['iteration'] for r in journal if r['kind'] == 'observer_recovered'] == [1, 2, 3]
    assert not any(r['kind'] == 'observer_snapshot_fallback' for r in journal)
    assert all(r['data']['event_status'] == 'recording' for r in journal if r['kind'] == 'published')
    replay = replay_product(map(json.dumps, journal))
    assert replay['last_state']['statistics']['rows']['char_a']['damage'] == 295
    # Three sealed fragments, plus the last live one in the closing summary.
    assert replay['archives'] == 3 and replay['last_state']['event_status'] == 'gap'
    boundary = next(r['data'] for r in journal if r['kind'] == 'event_capture_segment')
    boundary['revision'] = 1
    with pytest.raises(ValueError, match='handoff'):
        replay_product(map(json.dumps, journal))


def test_same_battle_reconnect_rejects_replaced_service_and_keeps_lease_until_recovery():
    session, collector, calls, records = open_session()
    try:
        session.read()
        lease = session._observer_lease
        session.observer.disconnect()
        collector.core.mc.server = SERVER.replace('1234', '2234')
        for _ in range(2):
            with pytest.raises(CaptureRetry):
                session.read()
            assert session.android_recovering and session.event_status == WAITING_OBSERVER
            assert calls.count('attach') == 1 and session._observer_lease is lease
        assert calls.count('maps') == 3
        collector.core.mc.server = SERVER
        session._next_boot_check = 0
        assert session.read()['event_status'] == 'recording'
        assert calls.count('attach') == 2 and calls.count('transport') == 1
    finally:
        session.close()


def test_detached_process_change_does_not_grant_hot_reconnect():
    session, collector, calls, records = open_session()
    try:
        session.read()
        session.observer.disconnect()
        def changed():
            raise ProcessChanged('different birth')
        collector._check_process_identity = changed
        with pytest.raises(ProcessChanged):
            session.read()
        assert calls.count('attach') == 1 and not any(r['kind']=='observer_recovered' for r in records)
    finally:
        session.close()
