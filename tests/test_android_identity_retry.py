"""Identity reads may fail independently of a live MuMu game and observer."""
import errno
import subprocess
from types import SimpleNamespace

import pytest

import collector
from collector import Collector, ProcessChanged, SampleUnavailable
from event_capture import CaptureRetry
from mumu_diagnostics import Target
from test_lifecycle_events import advance, connected
from tools.enemy_health.memcore import MemCore


def stat(birth=1, boot='boot'):
    return f'{boot}\n123 (name with ) space) S ' + '0 ' * 18 + str(birth)


def bound():
    c = Collector.__new__(Collector)
    c.last_pid_check = 9.
    c.core = SimpleNamespace(mc=SimpleNamespace(
        package='game', pid=123, process_instance=('boot', 1),
        _pid_for_known_package=lambda: ('game', 123), shell=lambda *a, **kw: stat()))
    return c


@pytest.mark.parametrize('boundary', ['opening', 'closing'])
@pytest.mark.parametrize('fault', ['pid_marker', 'pid_timeout', 'stat_short', 'stat_offline'])
def test_transient_identity_read_rejects_pair_without_replacing_observer(boundary, fault):
    session, c, calls, records = connected()
    try:
        observer = session.observer
        ack = []
        observer.commit_events = ack.append
        first = session.read()
        advance(session, c)
        mc = c.core.mc
        mc.package = 'game'
        mc._pid_for_known_package = lambda: MemCore._pid_for_known_package(mc)
        c.diagnostics.version_actual = None
        c._lifecycle_reader = SimpleNamespace(sample=c.read_lifecycle)
        c._check_process_identity = Collector._check_process_identity.__get__(c)
        c.read_lifecycle = Collector.read_lifecycle.__get__(c)
        checks = 0

        def shell(command, **kwargs):
            nonlocal checks
            pid = command.startswith('pidof ')
            if pid:
                checks += 1
            if checks == (1 if boundary == 'opening' else 2):
                if pid and fault == 'pid_marker':
                    return '123\n'
                if pid and fault == 'pid_timeout':
                    raise subprocess.TimeoutExpired('adb', 8)
                if not pid and fault == 'stat_short':
                    return 'boot\n123 (game) S 0'
                if not pid and fault == 'stat_offline':
                    raise OSError(errno.EIO, 'offline')
            return '123\n\nARKDPS_PID_QUERY:0\n' if pid else stat()

        mc.shell = shell
        with pytest.raises(CaptureRetry):
            session.read()
        assert ack == [0]
        assert [k for k, _ in records if k in ('archive_ready', 'published')] == ['published']
        result = session.read()
        assert result['battle_id'] == first['battle_id']
        assert result['statistics']['rows']['char_a']['observed_damage'] == 20
        assert ack == [0, 1]
        assert session.observer is observer and calls.count('attach') == 1 and 'detach' not in calls
    finally:
        session.close()


@pytest.mark.parametrize('fault', ['pid', 'stat'])
def test_persistent_identity_failure_reaches_reconnect_without_claiming_process_exit(monkeypatch, fault):
    c = bound()
    mc = c.core.mc
    now = 10.
    monkeypatch.setattr(collector, 'time', SimpleNamespace(monotonic=lambda: now))

    def fail(*args, **kwargs):
        raise RuntimeError('no reply')

    for start in (10., 100.):
        with monkeypatch.context() as patch:
            patch.setattr(mc, '_pid_for_known_package' if fault == 'pid' else 'shell', fail)
            previous = c.last_pid_check
            for now in (start, start + collector.IDENTITY_RETRY_SECONDS - .01):
                with pytest.raises(SampleUnavailable) as caught:
                    c._check_process_identity()
                assert not isinstance(caught.value, ProcessChanged)
            now = start + collector.IDENTITY_RETRY_SECONDS
            with pytest.raises(RuntimeError) as caught:
                c._check_process_identity()
            assert not isinstance(caught.value, SampleUnavailable)
            assert c.last_pid_check == previous
        c._check_process_identity()
        assert c.last_pid_check == now


@pytest.mark.parametrize('change', ['absent', 'pid', 'boot', 'birth'])
def test_confirmed_exit_or_replacement_preempts_uncertainty(change):
    c = bound()
    mc = c.core.mc
    mc.shell = lambda *a, **kw: ''
    with pytest.raises(SampleUnavailable):
        c._check_process_identity()
    if change in ('absent', 'pid'):
        mc._pid_for_known_package = lambda: ('', 0) if change == 'absent' else ('game', 345)
    else:
        mc.shell = lambda *a, **kw: stat(boot='next') if change == 'boot' else stat(birth=2)
    with pytest.raises(ProcessChanged):
        c._check_process_identity()
    assert c.last_pid_check == 9.


@pytest.mark.parametrize('error', [InterruptedError(), MemoryError(), OSError(errno.ENOMEM, 'exhausted')])
@pytest.mark.parametrize('operation', ['_pid_for_known_package', 'shell'])
def test_identity_checks_do_not_hide_cancellation_or_exhaustion(error, operation):
    c = bound()

    def fail(*args, **kwargs):
        raise error

    setattr(c.core.mc, operation, fail)
    with pytest.raises(type(error)) as caught:
        c._check_process_identity()
    assert caught.value is error


def test_delayed_snapshot_verifies_birth_before_channel_access():
    c = bound()
    c.last_pid_check = float('-inf')
    c.core.mc.shell = lambda *a, **kw: stat(birth=2)
    with pytest.raises(ProcessChanged):
        c.read_snapshot_pair()


def test_post_loss_diagnostics_cannot_read_desktop_protocol_stdin(monkeypatch):
    def run(command, **kwargs):
        assert kwargs['stdin'] == subprocess.DEVNULL
        return subprocess.CompletedProcess(command, 0, stdout=b'12')

    monkeypatch.setattr(subprocess, 'run', run)
    assert Target('adb', 'serial', 'game', 123, 'boot', 1).shell('version') == '12'
