"""A successful current preparation clears only its preceding sampling rejection."""
import queue
import sys
import threading
from types import SimpleNamespace

import pytest
import desktop_bridge as bridge
from connection import ConnectionConfig, ConnectionDiagnostics, DetectionStatus
from test_atomic_collection_presentation import accepted_sample


@pytest.mark.parametrize('observation', ['current', 'missing', 'wrong_feed', 'old_sequence',
                                        'gap', 'waiting', 'stale_owner'])
def test_worker_successful_preparation_none_uses_only_current_audit(tmp_path, monkeypatch, observation):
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
            self.collector = SimpleNamespace(diagnostics=diagnostic)
            self.audit = audit
            self.step = 0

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
                raise bridge.MappingRetry('owned actual retry; no current mapping proof', None)
            if self.step == 3:
                self.runtime.sessions.state = 'preparing'
                if observation != 'missing':
                    feed = self.runtime.feed.id
                    sequence = self.runtime.sessions.sequence
                    kind = 'preparing'
                    if observation == 'wrong_feed':
                        feed += '-old'
                    if observation == 'old_sequence':
                        sequence -= 1
                    if observation in ('gap', 'waiting'):
                        kind = observation
                        self.runtime.sessions.state = 'frozen' if observation == 'gap' else 'waiting'
                    self.audit('lifecycle_observation', SimpleNamespace(
                        feed=feed, sequence=sequence, kind=kind, reason='owned-presentation'))
                    if observation == 'stale_owner':
                        self.runtime = SimpleNamespace()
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
        assert events[1].outcome == 'retry' and events[1].sampling_rejection is not None
        assert events[2].outcome == 'sample' and events[2].sample is None
        if observation == 'current':
            assert state.sampling_rejection is None
            assert events[2].rejection_changed is True
            assert state.status()[0] == 'preparing'
        else:
            assert state.sampling_rejection is not None
            assert events[2].rejection_changed is False
            assert state.status()[0] == 'stale'
        assert state.last is old and old['captured_monotonic'] == timestamp
    finally:
        release.set()
        worker.stop.set()
        thread.join(5)
    assert not thread.is_alive()

