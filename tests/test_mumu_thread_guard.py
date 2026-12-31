import sys
from types import SimpleNamespace

import pytest
import mumu_arm64_fakes as arm

from connection import VersionStatus
from event_observer import FridaEventObserver, ObserverStatus
import mumu_thread_guard as guard_module


class FakeShell:
    def __init__(self, handlers):
        self.handlers = handlers
        self.calls = []

    def shell(self, command, timeout=30):
        self.calls.append(command)
        for marker, response in self.handlers:
            if marker in command:
                return response
        return ''


def test_android_major_reads_release_and_tolerates_failure():
    assert guard_module.android_major(SimpleNamespace(shell=lambda cmd, timeout=30: '15\r\n')) == 15
    assert guard_module.android_major(SimpleNamespace(shell=lambda cmd, timeout=30: '12\n')) == 12
    assert guard_module.android_major(SimpleNamespace()) is None
    assert guard_module.android_major(SimpleNamespace(shell=lambda cmd, timeout=30: 'garbage')) is None


def test_find_scan_thread_uses_nanosleep_timespec_and_prefers_pool3_scanner():
    tasks = ('54159|35|0x1000|0x3000|pool-3-thread-1\n'
             '54160|35|0x1001|0x4000|pool-3-thread-1\n'
             '54074|35|0x2000|0x0|FMOD mixer thread\n'
             '54159x|0|0|0|running\n')
    shell = FakeShell([
        ('for t in /proc/193/task/*', tasks),
        ('skip=512 ', '4 0\n'),
        ('skip=513 ', '4 0\n'),
        ('skip=1024 ', '2 0\n'),
    ])
    assert guard_module.find_scan_thread(shell, 193) == 54159
    assert any('skip=512' in call for call in shell.calls)


def test_find_scan_thread_retries_racy_timespec_read_and_handles_clock_nanosleep():
    calls = {'n': 0}

    def shell_with_retry(command, timeout=30):
        calls['n'] += 1
        if calls['n'] == 1:
            return '700|230|0|0x3000|worker\n'
        if calls['n'] == 2:
            return '999999999999 0\n'
        return '4 0\n'

    mc = SimpleNamespace(shell=shell_with_retry)
    assert guard_module.find_scan_thread(mc, 193) == 700


def test_find_scan_thread_returns_none_without_four_second_sleeper():
    shell = FakeShell([
        ('for t in /proc/193/task/*', '54074|35|0x2000|0x0|FMOD mixer thread\n'),
        ('skip=1024 ', '2 0\n'),
    ])
    assert guard_module.find_scan_thread(shell, 193) is None


def test_wait_for_scan_pass_detects_marker_and_never_raises():
    shell = FakeShell([('schedstat', 'ARKDPS_SCAN_PASS\n')])
    assert guard_module.wait_for_scan_pass(shell, 193, 54159) is True
    broken = SimpleNamespace(shell=lambda command, timeout=30: (_ for _ in ()).throw(TimeoutError()))
    assert guard_module.wait_for_scan_pass(broken, 193, 54159) is False


def test_thread_name_guard_attaches_scans_and_releases_in_order():
    events = []

    class Script:
        is_destroyed = False

        def on(self, event, callback):
            assert event == 'message'

        def load(self):
            events.append('load_guard')

        def post(self, request):
            events.append(('post', request))

        def unload(self):
            self.is_destroyed = True
            events.append('unload_guard')

    class Session:
        is_detached = False

        def __init__(self):
            self.script = Script()

        def create_script(self, source):
            assert 'arkdps-thread-guard' in source
            return self.script

        def detach(self):
            self.is_detached = True
            events.append('detach_guard')

    session = Session()
    device = SimpleNamespace(attach=lambda pid, *, realm: (events.append(('attach', pid, realm)), session)[1])
    frida = SimpleNamespace(get_device_manager=lambda: SimpleNamespace(add_remote_device=lambda remote: device))
    guard = guard_module.ThreadNameGuard(frida, '127.0.0.1:27043', 193)
    guard.attach()
    guard.scan()
    guard.release()
    assert events == [('attach', 193, 'native'), 'load_guard', ('post', {'type': 'scan'}),
                      'unload_guard', 'detach_guard']
    assert guard.session is guard.script is None


def test_thread_name_guard_detaches_when_script_load_fails():
    events = []

    class Script:
        def on(self, event, callback):
            pass

        def load(self):
            raise RuntimeError('load failed')

    class Session:
        is_detached = False

        def create_script(self, source):
            return Script()

        def detach(self):
            self.is_detached = True
            events.append('detach')

    session = Session()
    device = SimpleNamespace(attach=lambda pid, *, realm: session)
    frida = SimpleNamespace(get_device_manager=lambda: SimpleNamespace(add_remote_device=lambda remote: device))
    guard = guard_module.ThreadNameGuard(frida, '127.0.0.1:27043', 193)
    with pytest.raises(RuntimeError, match='load failed'):
        guard.attach()
    assert events == ['detach']
    assert guard.session is None


def test_android_15_observer_owns_only_the_emulated_session_and_releases_it(monkeypatch):
    events = []
    active = arm.install(monkeypatch, pid=193)

    from mumu import cloak as process_cloak

    class ProbeScript:
        is_destroyed = False

        def on(self, event, callback):
            assert event == 'message'
            self.callback = callback

        def load(self):
            events.append('load')
            self.callback({'type': 'send', 'payload': arm.ready(193)}, None)

        @property
        def exports_sync(self):
            return self

        def stop(self):
            events.append('stop')
            return arm.stopped()

        def unload(self):
            self.is_destroyed = True
            events.append('unload')

    class CloakScript:
        is_destroyed = False

        def on(self, event, callback):
            assert event == 'message'
            self.callback = callback

        def load(self):
            events.append('load-cloak')

        @property
        def exports_sync(self):
            return SimpleNamespace(status=lambda: dict(kind=process_cloak.KIND, installed=True,
                                                       already=False, cloaked=12))

        def eternalize(self):
            events.append('eternalize')
            self.is_destroyed = True

        def unload(self):
            events.append('unload-cloak')
            self.is_destroyed = True

    class ProbeSession:
        is_detached = False

        def on(self, event, callback):
            assert event == 'detached'

        def create_script(self, source):
            if source == process_cloak.source():
                events.append('create-cloak')
                return CloakScript()
            assert 'arkdps-thread-guard' not in source
            assert 'new CModule(' in source and 'AndroidStartBound' in source and 'AndroidImportName' in source
            assert len(active.core.mc.staged) == 1
            return ProbeScript()

        def detach(self):
            self.is_detached = True
            events.append('detach')

    session = ProbeSession()

    def attach(pid, *, realm):
        events.append(('attach', pid, realm))
        assert realm == 'emulated'
        return session

    manager = SimpleNamespace(add_remote_device=lambda remote: SimpleNamespace(attach=attach))
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(
        __version__='17.26.1', get_device_manager=lambda: manager))
    observer = FridaEventObserver(active, '127.0.0.1:27043')
    observer.start()
    assert observer.status == ObserverStatus.READY
    assert not active.core.mc.staged
    assert events == [('attach', 193, 'emulated'), 'create-cloak', 'load-cloak', 'load']
    observer.stop()
    observer.stop()
    assert session.is_detached
    assert not hasattr(observer, '_thread_guard')
    assert events == [('attach', 193, 'emulated'), 'create-cloak', 'load-cloak', 'load', 'stop',
                      'unload', 'eternalize', 'detach']


def test_android_12_observer_attaches_without_thread_guard(monkeypatch):
    realms = []
    active = arm.install(monkeypatch, pid=193)

    def attach(pid, *, realm):
        realms.append((pid, realm))
        raise OSError('owned session closed')

    manager = SimpleNamespace(add_remote_device=lambda remote: SimpleNamespace(attach=attach))
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(
        __version__='17.26.1', get_device_manager=lambda: manager, NotSupportedError=ValueError))
    observer = FridaEventObserver(active, '127.0.0.1:27043')
    with pytest.raises(OSError, match='owned session closed'):
        observer.start()
    assert realms == [(193, 'emulated')]
    assert observer.status == ObserverStatus.FAILED
    assert observer.script is observer.session is observer._staged is None
    assert not active.core.mc.staged and not hasattr(observer, '_thread_guard')
