"""Worker-scheduled recovery of a rejected independent clock, over owned reports."""
import pytest

from collector import NativeClockBusy
from event_capture import CaptureRetry
from event_probe import StreamGap, reset_probe_cursor
from sample_data import sample
from test_native_pc_clock_busy_cadence import run_worker
from test_sampling_transaction_continuation import world


def battle(monkeypatch, *, scheduler=True, failures=1):
    source, probe, busy, calls = world()
    probe._sampling_scheduler_supported = scheduler
    mark = source.mark
    monkeypatch.setattr(source, 'mark', lambda: dict(mark(), native_battle_state=2))
    assert source.poll().kind == 'sample'
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    read = source.collector.process.sample
    attempts = []

    def guarded(**kwargs):
        attempts.append(source.frame)
        if len(attempts) <= failures:
            return dict(status='sample_retry', reason='frame_or_lifecycle_changed')
        return read(**kwargs)

    monkeypatch.setattr(source.collector.process, 'sample', guarded)
    calls.clear()
    return source, probe, busy, calls, attempts


def busy_opening(source):
    with pytest.raises(CaptureRetry) as failed:
        source.poll()
    assert isinstance(failed.value.__cause__, NativeClockBusy)
    assert source.commits == [0]
    return getattr(failed.value.__cause__, 'retry_opening', None)


@pytest.mark.parametrize('cost,change', [
    (.001, None), (.18, None), (.18, 'oversleep'), (.18, 'stop'), (.18, 'revision'),
])
def test_worker_reuses_only_next_scheduled_attempt(tmp_path, monkeypatch, cost, change):
    source, probe, _, calls, attempts = battle(monkeypatch)

    def attach(session, worker):
        session.runtime = source.runtime
        raise CaptureRetry('fixture owner ready')

    def poll(session, worker):
        assert source.poll().kind == 'sample'
        worker.stop.set()
        return sample()

    def wait(worker, sessions, clock, delay):
        if len(attempts) == 1:
            if change == 'oversleep':
                clock.perf += .3
            elif change == 'stop':
                worker.stop.set()
            elif change == 'revision':
                worker.request(worker.effective[0], True)

    _, starts, waits, _, _ = run_worker(tmp_path, monkeypatch, [attach, poll, poll],
        observer_override=probe, read_cost=cost, backend='native', on_wait=wait)
    assert waits[1] == (.005 if cost < .04 else .2)
    if change == 'stop':
        assert len(starts) == 2 and len(attempts) == 1 and source.commits == [0]
        return
    assert len(starts) == 3 and len(attempts) == 2 and source.commits == [0, 1]
    assert [c['sampling'] for c in calls] == (['fresh', 'fresh', 'confirm'] if change else ['fresh', 'confirm'])
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


def test_second_clock_rejection_releases_opening(monkeypatch):
    source, _, _, calls, _ = battle(monkeypatch, failures=2)
    retry = busy_opening(source)
    assert retry is not None
    with source.runtime.feed.retry_guarded_opening(retry):
        assert busy_opening(source) is None
    source.poll()
    assert [c['sampling'] for c in calls] == ['fresh', 'fresh', 'confirm']
    assert source.commits == [0, 1]


def test_no_continuation_without_scheduler(monkeypatch):
    source, _, _, _, _ = battle(monkeypatch, scheduler=False)
    assert busy_opening(source) is None


def test_guard_retry_can_enter_a_real_confirmation_continuation(monkeypatch):
    source, _, busy, calls, attempts = battle(monkeypatch)
    retry = busy_opening(source)
    busy[0] = 1
    with source.runtime.feed.retry_guarded_opening(retry), pytest.raises(CaptureRetry):
        source.poll()
    assert source.commits == [0]
    source.poll()
    assert len(attempts) == 2 and source.commits == [0, 1]
    assert [c['sampling'] for c in calls] == ['fresh', 'confirm', 'confirm']
    assert calls[1]['publication_token'] == calls[2]['publication_token']
    assert calls[2]['sample_request'] == '9'


@pytest.mark.parametrize('change', ['revision', 'generation', 'pause', 'options', 'mode_epoch',
                                    'source_generation', 'sequence', 'publication', 'anchor', 'process'])
def test_changed_owner_requires_fresh_mark(monkeypatch, change):
    source, probe, _, calls, _ = battle(monkeypatch)
    retry = busy_opening(source)
    runtime, process = source.runtime, source.collector.process
    if change == 'revision':
        probe._capture_control_revision += 1
    elif change == 'generation':
        probe._capture_control_generation += 1
    elif change == 'pause':
        probe.capture_paused = True
    elif change == 'options':
        probe._autochess_enabled = lambda: True
    elif change == 'mode_epoch':
        runtime.sessions._last_event_mark['native_capture_scope_mode_epoch'] = 2
    elif change == 'source_generation':
        runtime.sessions._last_event_mark['native_generation'] += 1
    elif change == 'sequence':
        runtime.feed.sequence += 1
    elif change == 'publication':
        probe._publication_token = '0:8'
    elif change == 'anchor':
        probe.cancel_sampling_confirmation()
    elif change == 'process':
        process.process_alive = lambda: False
    # Reject the next independent read as well, to observe which opening
    # was requested without consuming anything on the mutated fixture.
    fresh = []
    def reject():
        fresh.append(True)
        raise CaptureRetry('new opening requested')
    monkeypatch.setattr(probe, 'mark', reject)
    with runtime.feed.retry_guarded_opening(retry), pytest.raises(CaptureRetry):
        source.poll()
    assert fresh == [True] and source.commits == [0]
    assert [c['sampling'] for c in calls] == ['fresh']


def test_replaced_cursor_cannot_reuse_opening(monkeypatch):
    source, probe, _, calls, _ = battle(monkeypatch)
    retry = busy_opening(source)
    reset_probe_cursor(probe)
    with source.runtime.feed.retry_guarded_opening(retry), pytest.raises(StreamGap):
        source.poll()
    assert [c['sampling'] for c in calls] == ['fresh'] and source.commits == [0]


def test_next_round_fails_ordinary_closing_proof(monkeypatch):
    source, _, _, calls, _ = battle(monkeypatch)
    retry = busy_opening(source)
    source.native_phase = 5
    source.autochess_epoch += 1
    with source.runtime.feed.retry_guarded_opening(retry), pytest.raises(CaptureRetry, match='identity changed'):
        source.poll()
    assert [c['sampling'] for c in calls] == ['fresh', 'confirm']
    assert source.commits == [0] and len(source.queue) == 1
    assert source.runtime.sessions.adapter.event_stream.sequence == 0


@pytest.mark.parametrize('change', ['serial', 'stage', 'terminal', 'pause', 'absence'])
def test_guarded_boundary_after_retry_never_confirms_old_opening(monkeypatch, change):
    source, probe, _, calls, _ = battle(monkeypatch)
    retry = busy_opening(source)
    process = source.collector.process
    attempt = process.sample

    def moved(**kwargs):
        if change == 'absence':
            return dict(status='waiting_for_battle', reason='singleton_is_null')
        if change == 'stage':
            source.stage += '_NEXT'
        if change == 'serial':
            process._serial += 1
        if change == 'pause':
            probe.capture_paused = True
        result = attempt(**kwargs)
        if change == 'terminal':
            result['sample']['battle_state'] = 3
        return result

    monkeypatch.setattr(process, 'sample', moved)
    with source.runtime.feed.retry_guarded_opening(retry):
        if change == 'absence':
            assert source.poll().kind == 'end'
        elif change == 'terminal':
            observation = source.poll()
            assert observation.kind == 'terminal' and observation.sample is None
            assert source.runtime.sessions.state == 'finalizing'
            assert not source.runtime.sessions.capture.closed
        else:
            with pytest.raises(CaptureRetry, match='retained opening lifecycle'):
                source.poll()
    expected = ['fresh', 'terminal'] if change == 'absence' else ['fresh']
    assert [c['sampling'] for c in calls] == expected
    assert source.commits == [0] and source.collector._pending is None
