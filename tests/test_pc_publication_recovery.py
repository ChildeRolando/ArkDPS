"""PC Frida producer replacement starts a new segment, never resumes the dead cursor."""
from contextlib import nullcontext
import sys
from types import SimpleNamespace

import pytest

from capture_battles import _replay_capture_segment
from event_observer import NativePcFridaObserver, ObserverStatus
from test_native_fault_snapshot_fallback import owned_pipe, owned_session


# rc.70, four-player support phase. Only the original protocol fields matter.
PUBLICATION = dict(version=1, failure_code=9, reason_code=6, origin=2, sampling_stage=5,
    store_state_available=True, acknowledged=50040, read_through=50040,
    store_sequence=50043, store_event_count=3, store_retained_bytes=7635,
    published_through=50040, marks_count=2, metadata_bytes=93342,
    max_events=100000, max_bytes=67108864, max_marks=256)


@pytest.fixture(autouse=True)
def offline_listener(monkeypatch):
    # Keep the real Frida observer's retirement checks, without a device.
    class Cancellation(nullcontext):
        def cancel(self):
            pass
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(Cancellable=Cancellation))


def fail_mark(source, **changes):
    source._owned_process_instance = source.collector.process.process_instance
    source._transport_endpoint = ('fixture', 'fixture', source.collector.diagnostics.version_actual)
    source._started = True
    source.hook_disable_confirmed = False
    source._committed_sequence = source._acknowledged_sequence = 50040
    source.script = SimpleNamespace(is_destroyed=False, unload=lambda: None)
    source.session = SimpleNamespace(is_detached=False, detach=lambda: None)
    source._listener_owner = (source.script, source.session)
    source._pipe = owned_pipe(lambda op, values: dict(error='native runtime mark failed',
        publication_failure=dict(PUBLICATION, **changes)))
    source._pipe.close = lambda: None
    with pytest.raises(RuntimeError, match='native runtime mark failed'):
        source._raw_request('mark')
    assert source.has_owned_transport_failure()


def setup(tmp_path, *, stop='quiet', attach=True, **changes):
    session, process, old, records, acks, calls = owned_session(tmp_path, source_type=NativePcFridaObserver)
    session._event_identity_only = True
    del old.stop
    old_pipe = old._pipe
    fail_mark(old, **changes)

    def confirm():
        calls.append('stop')
        if stop == 'quiet':
            return dict(native_quiet=True, active=0)
        if stop == 'lost':
            old.script.is_destroyed = True
        raise RuntimeError('worker endpoint unavailable')

    old._confirm_stop = confirm
    old.script.exports_sync = SimpleNamespace(retired=lambda: stop == 'retired')
    audit = []
    session.audit = lambda kind, data: audit.append((kind, data))

    def factory(collector, remote):
        assert old.script is old.session is None
        calls.append('replace')
        replacement = NativePcFridaObserver(collector, remote)

        def start():
            if not attach:
                raise RuntimeError('reattach failed')
            replacement._pipe = old_pipe
            replacement.status = ObserverStatus.READY

        replacement.start = start
        return replacement

    session.observer_factory = factory
    assert session._enter_native_snapshot_fallback()
    process.frame, process.when = 30, 1
    return session, process, old, acks, calls, audit


@pytest.mark.parametrize('stop', ['quiet', 'retired'])
def test_same_process_first_valid_prefix_starts_new_segment(tmp_path, stop):
    session, process, old, acks, calls, audit = setup(tmp_path, stop=stop)
    previous = session.runtime.sessions
    sample = session.read()
    assert old.frida_retirement_confirmed and old.hook_disable_confirmed == (stop == 'quiet')
    assert old._acknowledged_sequence == 50040 and acks == []
    assert sample['event_status'] == 'recording' and sample['event_watermark']['sequence'] == 0
    assert session.observer is not old and session.observer._cursor_lifetime is not old._cursor_lifetime
    assert session.collector.event_identity_only is True
    assert session.runtime.sessions.metadata['capture_segment'] == dict(reason='pc_observer_reconnected', complete=False)
    assert session.runtime.sessions.adapter.statistics.event_coverage_broken is True
    boundary, = [data for kind, data in audit if kind == 'event_capture_segment']
    assert boundary['reason'] == 'pc_observer_reconnected'
    assert session.runtime.feed.id != previous.feed_id
    assert previous.metadata['capture_segment']['complete'] is False
    replay, *_ = setup(tmp_path)
    sessions = replay.runtime.sessions
    replay_boundary = dict(boundary, previous_feed=sessions.feed_id)
    assert _replay_capture_segment(sessions, replay_boundary, {sessions.feed_id}).feed_id == session.runtime.feed.id
    # A second fatal in the same process does not create a restart loop.
    fail_mark(session.observer)
    assert session._enter_native_snapshot_fallback()
    process.frame, process.when = 60, 2
    assert session.read()['event_recovery'] == 'restart_game'
    assert calls == ['stop', 'replace'] and acks == []


@pytest.mark.parametrize('stop,attach,calls_expected', [
    ('unknown', True, ['stop']), ('lost', True, ['stop']), ('quiet', False, ['stop', 'replace'])])
def test_unconfirmed_retirement_script_loss_or_start_failure_keeps_snapshots(tmp_path, stop, attach, calls_expected):
    session, process, old, acks, calls, audit = setup(tmp_path, stop=stop, attach=attach)
    for frame in (30, 60):
        process.frame, process.when = frame, frame / 30
        assert session.read()['event_recovery'] == 'restart_game'
    assert calls == calls_expected and not acks
    assert not any(kind == 'event_capture_segment' for kind, data in audit)
    assert (old in session._pending_observers) == (stop == 'unknown')


@pytest.mark.parametrize('fault', ['script', 'ack', 'certificate', 'rejected', 'process_budget', 'paused'])
def test_publication_diagnostic_alone_cannot_approve_a_restart(tmp_path, fault):
    changes = dict(reason_code=7) if fault == 'certificate' else {}
    if fault == 'rejected':
        changes.update(read_through=50041)
    session, process, old, acks, calls, audit = setup(tmp_path, **changes)
    if fault == 'script':
        old.script.is_destroyed = True
    elif fault == 'ack':
        old._committed_sequence += 1
    elif fault == 'process_budget':
        session.runtime.pc_publication_restarts.add(process.process_instance)
    elif fault == 'paused':
        session.events_paused = True
    assert session.read()['event_recovery'] == 'restart_game'
    assert calls == acks == []
