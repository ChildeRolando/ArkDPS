"""Exercise the MuMu start boundary without a live game or device."""
import pytest

from collector import (AndroidObserverResident, Collector, ProcessChanged,
                       _exclusive_observer_start)
from test_collection_session import session


def attach_guard(collector, verdict):
    calls = []
    collector.guard_observer_start = Collector.guard_observer_start.__get__(collector)
    collector._check_process_identity = lambda: calls.append('identity')
    def shell(command, timeout):
        assert f'/proc/{collector.core.mc.pid}/maps' in command and timeout <= 5
        calls.append('maps')
        return verdict
    collector.core.mc.shell = shell
    return calls


@pytest.mark.parametrize('answer', ['resident\ncomplete\n', 'resident\r\ncomplete\r\n'])
def test_resident_observer_prevents_a_second_load_across_hosts_and_preserves_totals(answer):
    for _ in range(2):
        current, collector, calls = session()
        checks = attach_guard(collector, answer)
        records = []
        current.audit = lambda kind, data: records.append((kind, data))
        try:
            current.connect()
            assert current.observer is None and current.event_recovery == 'restart_game'
            assert current.event_status == 'failed' and '重启游戏' in current.event_error
            assert not any(k in ('observer_starting', 'observer_ready', 'observer_error') for k, _ in records)
            assert [('observer_snapshot_fallback', dict(code='android_observer_resident',
                                                          event_status='failed'))] == [
                r for r in records if r[0] == 'observer_snapshot_fallback']
            for frame in (1, 2):
                collector.frame, collector.game_time, collector.damage = frame, frame, 100 + frame
                row = current.read()
                assert row['event_status'] == 'failed' and row['event_recovery'] == 'restart_game'
                assert row['rows'][0]['damage'] == 100 + frame
            assert 'attach' not in calls and 'detach' not in calls
            assert checks == ['identity', 'maps', 'identity']
        finally:
            current.close()


def test_clean_first_connection_does_not_check_maps_each_poll():
    current, collector, calls = session()
    checks = attach_guard(collector, 'clear\ncomplete\n')
    try:
        current.connect()
        assert current.event_status == 'ready' and current.event_recovery is None
        assert calls.count('attach') == 1
        assert current.read()['event_status'] == 'recording'
        assert checks == ['identity', 'maps', 'identity']
    finally:
        current.close()


@pytest.mark.parametrize('reply', ['', 'clear', 'complete', 'resident', 'bogus\ncomplete', 'clear\nresident\ncomplete'])
def test_unavailable_map_is_not_permission_to_load_or_claim_a_known_exit(reply):
    current, collector, calls = session()
    attach_guard(collector, reply)
    try:
        current.connect()
        assert 'attach' not in calls and current.observer is None
        assert current.event_recovery is None
        assert current.read()['rows'][0]['damage'] > 0
    finally:
        current.close()


def test_identity_changed_during_mapping_check_neither_attaches_nor_uses_old_counters():
    current, collector, calls = session()
    checks = attach_guard(collector, 'clear\ncomplete\n')
    def check():
        if checks:
            raise ProcessChanged('replaced')
    collector._check_process_identity = check
    try:
        with pytest.raises(ProcessChanged):
            current.connect()
        assert 'attach' not in calls and 'lifecycle' not in calls
    finally:
        current.close()


def test_concurrent_hosts_cannot_both_pass_preflight_and_os_releases_lock_on_failure():
    pid = 29382
    with pytest.raises(ValueError):
        with _exclusive_observer_start(pid):
            with pytest.raises(OSError):
                with _exclusive_observer_start(pid):
                    pytest.fail('two concurrent loaders')
            raise ValueError('failed load')
    with _exclusive_observer_start(pid):
        pass
