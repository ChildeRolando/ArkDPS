import sys
from types import SimpleNamespace

import pytest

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


def test_android_15_observer_starts_guard_before_emulated_session_and_releases_it(monkeypatch):
    class InvalidOperationError(Exception):
        pass

    class NotSupportedError(Exception):
        pass

    events = []
    realms = []

    class GuardScript:
        is_destroyed = False

        def on(self, event, callback):
            pass

        def load(self):
            events.append('guard_loaded')

        def post(self, request):
            events.append('guard_scan')

        def unload(self):
            self.is_destroyed = True
            events.append('guard_unloaded')

    class GuardSession:
        is_detached = False

        def create_script(self, source):
            assert 'arkdps-thread-guard' in source
            return GuardScript()

        def detach(self):
            self.is_detached = True
            events.append('guard_detached')

    class ProbeScript:
        is_destroyed = False

        def __init__(self, session):
            self.session = session
            self.exports_sync = self

        def stop(self):
            events.append('probe_stop')

        def on(self, event, callback):
            self.notify = callback

        def load(self):
            events.append('probe_loaded')
            self.notify({'type': 'send', 'payload': {'ready': True, 'arch': 'arm64'}}, None)

        def unload(self):
            self.is_destroyed = True
            events.append('probe_unloaded')

    class ProbeSession:
        is_detached = False

        def on(self, event, callback):
            assert event == 'detached'

        def create_script(self, source):
            return ProbeScript(self)

        def detach(self, reason='application-requested', crash=None):
            self.is_detached = True
            events.append('probe_detached')

    guard_session = GuardSession()
    probe_session = ProbeSession()

    def attach(pid, *, realm):
        realms.append((pid, realm))
        events.append(('attach', realm))
        return guard_session if realm == 'native' else probe_session

    device = SimpleNamespace(attach=attach)
    manager = SimpleNamespace(add_remote_device=lambda remote: device)
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(
        __version__='17.26.1', get_device_manager=lambda: manager,
        InvalidOperationError=InvalidOperationError, NotSupportedError=NotSupportedError,
    ))
    shell = FakeShell([
        ('ro.build.version.release', '15\n'),
        ('for t in /proc/193/task/*', '54159|35|0x1000|0x3000|pool-3-thread-1\n'),
        ('/schedstat 2>/dev/null | cut -d" " -f1); i=0;', 'ARKDPS_SCAN_PASS\n'),
        ('skip=512 ', '4 0\n'),
    ])
    active = SimpleNamespace(
        diagnostics=SimpleNamespace(connection_ok=True, version_status=VersionStatus.COMPATIBLE),
        core=SimpleNamespace(mc=SimpleNamespace(pid=193, shell=shell.shell)),
    )
    observer = FridaEventObserver(active, '127.0.0.1:27043')
    monkeypatch.setattr(observer, '_probe_source', lambda: 'fixture')
    observer.start()
    assert observer.status == ObserverStatus.READY
    assert realms == [(193, 'native'), (193, 'emulated')]
    assert events.index(('attach', 'native')) < events.index(('attach', 'emulated'))
    assert events.count('guard_scan') >= 2
    observer.stop()
    assert guard_session.is_detached is True
    assert probe_session.is_detached is True
    assert events.index('probe_unloaded') < events.index('guard_unloaded')
    assert events.index('probe_detached') < events.index('guard_detached')


def test_android_12_observer_attaches_without_thread_guard(monkeypatch):
    class NotSupportedError(Exception):
        pass

    realms = []
    device = SimpleNamespace(attach=lambda pid, *, realm: (realms.append((pid, realm)),
                                                          SimpleNamespace(is_detached=True))[1])
    manager = SimpleNamespace(add_remote_device=lambda remote: device)
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(
        __version__='17.26.1', get_device_manager=lambda: manager,
        NotSupportedError=NotSupportedError,
    ))
    shell = FakeShell([('ro.build.version.release', '12\n')])
    active = SimpleNamespace(
        diagnostics=SimpleNamespace(connection_ok=True, version_status=VersionStatus.COMPATIBLE),
        core=SimpleNamespace(mc=SimpleNamespace(pid=193, shell=shell.shell)),
    )
    observer = FridaEventObserver(active, '127.0.0.1:27043')
    with pytest.raises(Exception):
        observer.start()
    assert realms == [(193, 'emulated')]
    assert observer._thread_guard is None
