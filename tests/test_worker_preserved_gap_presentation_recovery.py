"""A successful current preparation clears only its preceding sampling rejection."""
import queue
import sys
import threading
from types import SimpleNamespace

import pytest
import desktop_bridge as bridge
from connection import ConnectionConfig, ConnectionDiagnostics, DetectionStatus
from test_atomic_collection_presentation import accepted_sample
from test_host_gap_source_ownership import source
from collection_session import CollectionSession
from event_probe import StreamGap
from event_observer import ObserverStatus
from native_pc.native_hook_source import NativeHookEventProbe


@pytest.mark.parametrize('observation', ['current', 'subclass', 'retry_preparing', 'retry_waiting', 'retry_end', 'retry_terminal', 'missing', 'wrong_feed', 'old_sequence', 'gap', 'stale_owner', 'failed', 'new_error', 'ordinary_retry', 'new_observer', 'new_lifetime', 'new_revision', 'unknown_source', 'wrong_state'])
def test_preserved_gap_error_is_closed_only_by_current_owned_observation(tmp_path, monkeypatch, observation):
    state = bridge.DesktopState(tmp_path / 'state')
    config = ConnectionConfig(platform='native_pc', native_pc_event_backend='native')
    state.connection = state.effective_connection = config
    worker = bridge.CollectionWorker(state)
    old = accepted_sample(age=99)
    timestamp = old['captured_monotonic']
    ready, release = threading.Event(), threading.Event()
    events = []

    class CompletedQueue(queue.Queue):
        def put(self, event, *args, **kwargs):
            super().put(event, *args, **kwargs)
            if event[0] == 'collection_presentation':
                events.append(event[1])
                if len(events) == 3:
                    ready.set()
                    assert release.wait(5)
                    worker.stop.set()

    worker.events = CompletedQueue()
    diagnostic = ConnectionDiagnostics(status=DetectionStatus.READY_UNIQUE,
        platform='native_pc', version_actual='owned-presentation-only')

    class Session:
        cleanup_errors = {}
        event_status, event_error, observer = 'ready', None, None

        def __init__(self, *_args, audit, **_kwargs):
            self.owned, self.observer, self.pipe = source()
            if observation == 'subclass':
                class OwnedProbe(NativeHookEventProbe):
                    pass
                self.observer.__class__ = OwnedProbe
            self.collector = self.owned.collector
            self.collector.diagnostics = diagnostic
            self.closed = False
            self.audit = audit
            self.step = 0

        preserve_host_stream_gap = CollectionSession.preserve_host_stream_gap

        def _is_native_pc(self):
            return True

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            pass

        def close(self):
            pass

        def read(self):
            self.step += 1
            if self.step == 1:
                self.runtime.sessions.state = 'playing'
                self.runtime.sessions.sequence = 1
                return old
            if self.step == 2:
                self.runtime.sessions.state = 'playing'
                raise StreamGap('owned rejected event window')
            if self.step == 3:
                self.runtime.sessions.state = 'preparing'
                if observation not in ('missing', 'ordinary_retry'):
                    feed = self.runtime.feed.id
                    sequence = self.runtime.sessions.sequence
                    kind = 'preparing'
                    if observation == 'wrong_feed':
                        feed += '-old'
                    if observation == 'old_sequence':
                        sequence -= 1
                    if observation.startswith('retry_'):
                        kind = observation[6:]
                        self.runtime.sessions.state = {'end':'ended','terminal':'finalizing'}.get(kind, kind)
                    if observation == 'gap':
                        kind = 'gap'
                        self.runtime.sessions.state = 'frozen'
                    self.audit('lifecycle_observation', SimpleNamespace(
                        feed=feed, sequence=sequence, kind=kind, reason='owned-presentation'))
                    if observation == 'stale_owner':
                        self.runtime = SimpleNamespace()
                if observation == 'new_observer':
                    self.observer = source()[1]
                if observation == 'new_lifetime':
                    self.observer._cursor_lifetime = object()
                if observation == 'new_revision':
                    worker._request_revision += 1
                if observation == 'unknown_source':
                    self.observer = SimpleNamespace()
                if observation == 'wrong_state':
                    self.runtime.sessions.state = 'frozen'
                if observation == 'failed':
                    self.observer.status = ObserverStatus.FAILED
                if observation == 'new_error':
                    raise bridge.MappingRetry('new mapping failure', None)
                if observation == 'ordinary_retry':
                    raise bridge.CaptureRetry('no consumed observation')
                if observation.startswith('retry_'):
                    raise bridge.CaptureRetry('consumed non-sample')
                return None
            raise AssertionError('unexpected further sampling')

    monkeypatch.setattr(bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(bridge, 'CollectionSession', Session)
    monkeypatch.setitem(sys.modules, 'native_pc_collector', SimpleNamespace(
        NativePcCollector=lambda *_args, **_kwargs: SimpleNamespace(diagnostics=diagnostic)))
    worker.request(config, False)
    thread = threading.Thread(target=worker.run, name='owned-preparing-none')
    thread.start()
    try:
        assert ready.wait(5), [(kind, type(value).__name__) for kind, value in list(worker.events.queue)]
        bridge._drain_worker_events(worker, state)
        assert len(events) == 3
        assert events[1].outcome == 'error'
        recovered = observation in ('current', 'subclass') or observation.startswith('retry_')
        if recovered:
            assert state.error == ''
            assert events[2].error == ''
        else:
            assert state.error == 'owned rejected event window'
            assert events[2].error is None
        assert state.last is old and old['captured_monotonic'] == timestamp
    finally:
        release.set()
        worker.stop.set()
        thread.join(5)
    assert not thread.is_alive()



@pytest.mark.parametrize('outcome', ['sample', 'retry'])
def test_non_error_presentation_can_only_close_error_with_empty_string(outcome):
    with pytest.raises(ValueError):
        bridge.CollectionPresentation(outcome, lifecycle='preparing', error='new failure')
    with pytest.raises(ValueError):
        bridge.CollectionPresentation(outcome, lifecycle='playing', error='')
    assert bridge.CollectionPresentation(outcome, lifecycle='preparing', error='').events()[-1] == ('error', '')
