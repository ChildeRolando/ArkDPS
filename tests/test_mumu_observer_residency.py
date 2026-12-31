"""MuMu service ownership and observer lifetimes, without an Android device."""
import pytest

from collector import Collector, ProcessChanged, SampleUnavailable
from collection_session import WAITING_OBSERVER
from event_capture import CaptureRetry
from event_probe import ObserverPending
from mumu_observer import exclusive_observer
from test_collection_session import session, event

DIRECTORY = 'arkdps-frida-' + 'a' * 32
ARM = f'00000000 08:23 111 /data/local/tmp/{DIRECTORY}/frida-agent-arm64.so linked'
NATIVE = '00000000 00:01 222 /memfd:frida-agent-64.so deleted'
CLEAR = 'end\ncomplete\n'
OWNED = '\n'.join([ARM, ARM.replace('00000000', '00001000'), NATIVE, CLEAR])
SERVER = f'1234\n111\n./frida-server-17.26.1\n--directory\n{DIRECTORY}\n-l\n127.0.0.1:27864\ncomplete'


def guarded(maps=OWNED):
    current, collector, calls = session()
    current.frida_remote = '127.0.0.1:27043'
    collector.observer_lease = Collector.observer_lease.__get__(collector)
    collector._check_process_identity = lambda: calls.append('identity')
    mc = collector.core.mc
    mc.adb_serial = 'emulator'
    mc.adb_host = lambda *args, **kwargs: b'emulator tcp:27043 tcp:27864\n'
    mc.maps, mc.server, mc.listener = maps, SERVER, '43/frida-server-17.26.1'
    def shell(command, timeout):
        assert timeout <= 5
        if f'/proc/{mc.pid}/maps' in command:
            calls.append('maps')
            return mc.maps
        if 'netstat' in command:
            assert '127.0.0.1:27864' in command
            return mc.listener
        assert '/proc/43/stat' in command and DIRECTORY in command and '/proc/43/cmdline' in command
        return mc.server
    mc.shell = shell
    return current, collector, calls


@pytest.mark.parametrize('maps', [OWNED, OWNED.replace('\n', '\r\n')])
def test_same_service_in_fresh_host_rebuilds_cursor_and_counts_only_post_seed_damage(maps):
    for i in range(3):
        current, collector, calls = guarded(maps)
        records = []
        current.audit = lambda kind, data: records.append((kind, data))
        try:
            current.connect()
            assert current.event_status == 'ready' and calls.count('attach') == 1
            assert ('observer_starting', {'agent': 'reuse'}) in records
            assert calls.count('maps') == 2 and calls.count('identity') == 4
            collector.damage = 100 + 50 * i
            seed = current.read()
            assert seed['event_status'] == 'recording'
            assert seed['statistics']['rows']['char_a']['damage'] == collector.damage
            collector.frame, collector.game_time, collector.damage = 2, 1, collector.damage + 20
            current.observer.sequence = current.observer.epoch = 1
            current.observer.events = [event(1, frame=2, game_time=1, amount=20)]
            sample = current.read()
            assert sample['statistics']['rows']['char_a']['observed_damage'] == 20
            assert sample['statistics']['rows']['char_a']['damage'] == collector.damage
            assert sample['event_watermark']['sequence'] == 1
            assert 'event_recovery' not in sample and calls.count('maps') == 2
        finally:
            current.close()
        assert calls.count('detach') == 1


def test_clean_first_connection_does_not_check_maps_each_poll():
    current, collector, calls = guarded(CLEAR)
    def audit(kind, data):
        if kind == 'observer_starting':
            assert data == {'agent': 'first'}
            collector.core.mc.maps = OWNED
    current.audit = audit
    try:
        current.connect()
        assert current.event_status == 'ready' and calls.count('attach') == 1
        assert current.read()['event_status'] == 'recording'
        assert calls.count('maps') == 2 and calls.count('identity') == 4
        collector.core.mc.server = SERVER.replace('1234', '1235')
        with pytest.raises(ObserverPending):
            current._observer_lease.recheck()
    finally:
        current.close()


def test_first_connection_without_confirmed_owner_never_gets_ready():
    current, collector, calls = guarded(CLEAR)
    current.audit = lambda kind, data: calls.append(kind)
    try:
        current.connect()
        assert current.event_status == WAITING_OBSERVER and 'observer_ready' not in calls
        assert calls.count('attach') == calls.count('detach') == 1
        assert current.observer is None
    finally:
        current.close()


@pytest.mark.parametrize('reply', [
    '', 'clear', 'complete', 'resident', 'bogus\ncomplete', 'clear\nresident\ncomplete',
    'resident\ncomplete\n', 'resident\r\ncomplete\r\n', OWNED.replace('linked', 'deleted'),
    OWNED.replace(DIRECTORY, 'other'), OWNED.replace('111', '0'), OWNED.replace('00:01 222', '00:01 0'),
    OWNED.replace(NATIVE + '\n', ''), ARM + '\n' + OWNED, NATIVE + '\n' + OWNED,
    ARM.replace('111', '333') + '\n' + OWNED, NATIVE.replace('222', '333') + '\n' + OWNED,
])
def test_unknown_or_multiple_providers_cannot_start_or_publish_degraded_samples(reply):
    current, collector, calls = guarded(reply)
    try:
        current.connect()
        assert 'attach' not in calls and current.observer is None
        assert current.event_status == WAITING_OBSERVER and '重启' not in current.event_error
        with pytest.raises(CaptureRetry):
            current.read()
        assert calls.count('maps') == 1
    finally:
        current.close()


@pytest.mark.parametrize('mismatch', ['device', 'port', 'listener', 'directory', 'inode', 'truncated'])
def test_route_or_service_change_waits_then_automatically_recovers_without_restarting_game(mismatch):
    current, collector, calls = guarded()
    mc = collector.core.mc
    if mismatch == 'device':
        mc.adb_serial = 'another'
    elif mismatch == 'port':
        current.frida_remote = 'localhost:1234'
    elif mismatch == 'listener':
        mc.listener = '43/another-process'
    elif mismatch == 'directory':
        mc.server = SERVER.replace(DIRECTORY, 'arkdps-frida-' + 'b' * 32)
    elif mismatch == 'inode':
        mc.server = SERVER.replace('111', '222')
    else:
        mc.server = SERVER[:-4]
    try:
        current.connect()
        assert current.event_status == WAITING_OBSERVER and 'attach' not in calls
        mc.adb_serial, mc.server, mc.listener = 'emulator', SERVER, '43/frida-server-17.26.1'
        current.frida_remote = '127.0.0.1:27043'
        current._next_boot_check = 0
        assert current.read()['event_status'] == 'recording'
        assert calls.count('attach') == 1 and current.event_error is None
    finally:
        current.close()


def test_server_generation_change_before_ready_retires_started_observer():
    current, collector, calls = guarded()
    def audit(kind, data):
        if kind == 'observer_starting':
            collector.core.mc.server = SERVER.replace('1234', '1235')
        calls.append(kind)
    current.audit = audit
    try:
        current.connect()
        assert current.event_status == WAITING_OBSERVER and 'observer_ready' not in calls
        assert calls.count('attach') == calls.count('detach') == 1
        assert current.observer is None
    finally:
        current.close()


@pytest.mark.parametrize('failure_at', [1, 2, 3, 4])
def test_transient_identity_read_retries_even_after_attach(failure_at):
    current, collector, calls = guarded()
    def check():
        calls.append('identity')
        if calls.count('identity') == failure_at:
            raise SampleUnavailable('identity transport interrupted')
    collector._check_process_identity = check
    try:
        current.connect()
        assert current.event_status == WAITING_OBSERVER and current.observer is None
        assert calls.count('attach') == calls.count('detach') == int(failure_at > 2)
        current._next_boot_check = 0
        assert current.read()['event_status'] == 'recording'
    finally:
        current.close()


def test_failed_release_after_ownership_change_keeps_retrying_without_second_consumer():
    current, collector, calls = guarded()
    def audit(kind, data):
        if kind == 'observer_starting' and 'attach' not in calls:
            collector.core.mc.server = SERVER.replace('1234', '1235')
            def stop():
                calls.append('release_attempt')
                if calls.count('release_attempt') <= 2:
                    raise RuntimeError('detach pending')
            current.observer.stop = stop
    current.audit = audit
    try:
        current.connect()
        collector.core.mc.server = SERVER
        current._next_boot_check = 0
        with pytest.raises(CaptureRetry):
            current.read()
        assert current.event_status == WAITING_OBSERVER
        assert calls.count('release_attempt') == 2 and calls.count('attach') == 1
        current._next_boot_check = 0
        assert current.read()['event_status'] == 'recording'
        assert calls.count('release_attempt') == 3 and calls.count('attach') == 2
    finally:
        current.close()


def test_identity_changed_during_mapping_check_neither_attaches_nor_uses_old_counters():
    current, collector, calls = guarded(CLEAR)
    def check():
        if 'maps' in calls:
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
        with exclusive_observer(pid):
            with pytest.raises(OSError):
                with exclusive_observer(pid):
                    pytest.fail('two concurrent loaders')
            raise ValueError('failed load')
    with exclusive_observer(pid):
        pass


def test_lock_extends_through_failed_cleanup_and_releases_on_retry():
    a, collector, calls = guarded()
    b, _, second = guarded()
    b.prepare_observer = lambda: (second.append('prepare') or True, 'ready')
    try:
        a.connect()
        stop = a.observer.stop
        def failed_stop():
            raise RuntimeError('pending unload')
        a.observer.stop = failed_stop
        with pytest.raises(RuntimeError, match='pending unload'):
            a.close()
        b.connect()
        assert b.event_status == WAITING_OBSERVER and 'prepare' not in second and 'attach' not in second
        a.observer.stop = stop
        a.close()
        b._next_boot_check = 0
        assert b.read()['event_status'] == 'recording'
        assert second.count('attach') == 1 and second.count('prepare') == 1
    finally:
        a.close()
        b.close()
