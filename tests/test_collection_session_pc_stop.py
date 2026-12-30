"""Retry native shutdown through the session that owns the original process."""
from types import SimpleNamespace

import pytest

from collection_session import CollectionSession
from event_observer import NativePcFridaObserver, ObserverStatus
from native_pc.native_hook_source import BUILD_ID, NativeHookEventProbe
from native_pc_collector import NativePcCollector
from test_native_transport_recovery import TestPipe, receipt


def owned_session(probe_type, *, startup):
    calls = []
    collector = NativePcCollector(None)
    collector.diagnostics.version_actual = BUILD_ID
    process = collector.process = SimpleNamespace(
        pid=42, process_instance=(42, 100), handle=object(), alive=True,
        process_alive=lambda: process.alive, close=lambda: calls.append('collector'))
    session = CollectionSession(None, None, frida_remote=None, collector=collector)
    probe = session.observer = probe_type(collector)
    probe._owned_process_instance = process.process_instance
    probe.hook_disable_confirmed = False
    endpoint = ('owned-pipe', 'fixture-token', BUILD_ID)
    if startup:
        probe.status = ObserverStatus.FAILED
        probe._startup_cleanup_endpoint = endpoint
    else:
        probe.status = ObserverStatus.READY
        probe._transport_endpoint = endpoint
        probe._native_queue_generation = 1
        probe._started = True
    if isinstance(probe, NativePcFridaObserver):
        probe._process_owner = process, process.handle
        probe.script = SimpleNamespace(is_destroyed=False, unload=lambda: calls.append('unload'))
        probe.session = SimpleNamespace(is_detached=False, detach=lambda: calls.append('detach'))
        probe._listener_owner = probe.script, probe.session
    return session, probe, calls


@pytest.mark.parametrize('probe_type', [NativePcFridaObserver, NativeHookEventProbe])
@pytest.mark.parametrize('startup', [False, True])
def test_session_retries_stop_on_same_process_after_pipe_loss(probe_type, startup):
    session, probe, calls = owned_session(probe_type, startup=startup)
    process = session.collector.process
    original = probe._pipe = TestPipe(lambda *_: original.drop())
    available = False
    replacement = TestPipe(lambda op, args: receipt() if op == 'resume' else dict(active=0, native_quiet=True))

    def reopen(name, pid, *, timeout):
        assert (name, pid) == ('owned-pipe', 42)
        if not available:
            raise OSError(2, 'cleanup endpoint unavailable')
        return replacement

    probe.pipe_factory = reopen
    if startup:
        assert not session._retire_observer()
        assert session.observer is None and session._pending_observers == [probe]
    with pytest.raises(OSError, match='cleanup endpoint unavailable'):
        session.close()
    assert session.collector.process is process and not calls
    assert original.handle is None and not probe.hook_disable_confirmed
    assert not session._resources_closed and session.cleanup_errors['observer']

    available = True
    session.close()
    if startup:
        assert replacement.calls == [('stop', {'token': 'fixture-token'})]
    else:
        assert replacement.calls == [
            ('resume', dict(token='fixture-token', ack_lower=0, ack_upper=0, queue_epoch=1)), ('stop', {})]
    assert probe.hook_disable_confirmed and replacement.handle is None
    assert calls == (['unload', 'detach', 'collector'] if probe_type is NativePcFridaObserver else ['collector'])
    assert session.collector.process is None and not session._pending_observers
    assert session._resources_closed and not session.closed and session.cleanup_errors['observer']


def test_frida_retry_can_still_prove_process_exit_after_failed_stop():
    session, probe, calls = owned_session(NativePcFridaObserver, startup=False)
    original = probe._pipe = TestPipe(lambda *_: original.drop())

    def unavailable(*args, **kwargs):
        raise OSError(2, 'cleanup endpoint unavailable')

    probe.pipe_factory = unavailable
    with pytest.raises(OSError, match='cleanup endpoint unavailable'):
        session.close()
    assert session.collector.process is not None and not calls
    session.collector.process.alive = False
    session.close()
    assert probe.hook_disable_confirmed and calls == ['unload', 'detach', 'collector']
    assert original.calls == [('stop', {})]


def test_frida_detach_failure_after_quiet_stop_does_not_retain_collector():
    session, probe, calls = owned_session(NativePcFridaObserver, startup=False)
    probe._pipe = TestPipe(lambda *_: dict(active=0, native_quiet=True))

    def fail():
        raise RuntimeError('detach pending')

    probe.session.detach = fail
    with pytest.raises(RuntimeError, match='detach pending'):
        session.close()
    assert probe.hook_disable_confirmed and calls == ['unload', 'collector']
    assert session.collector.process is None and probe.session is not None
    probe.session.detach = lambda: calls.append('detach')
    session.close()
    assert calls == ['unload', 'collector', 'detach'] and probe.session is None
