"""Worker scheduling is independent of the game and display clocks."""

from types import SimpleNamespace

import pytest

import desktop_bridge as bridge
from test_native_pc_clock_busy_cadence import run_worker
from test_native_pc_retry_wait import ordinary


def worker_trace(tmp_path, monkeypatch, samples, *, version=(3, 12), platform='win32',
                 lifecycle='playing', backend='native', **kwargs):
    monkeypatch.setattr(bridge, 'sys', SimpleNamespace(**dict(vars(bridge.sys), platform=platform,
                                                              version_info=version)))
    points = iter(samples)

    def accept(session, worker):
        sessions = session.runtime.sessions
        sessions.state = lifecycle
        sessions.latest_sample = next(points)
        return sessions.latest_sample

    _, starts, waits, _, _ = run_worker(tmp_path, monkeypatch, [accept] * len(samples),
                                         backend=backend, **kwargs)
    return starts, waits


@pytest.mark.parametrize('speed', [1, 2])
@pytest.mark.parametrize('cost', [.001, .015625, .025, .149, .170, .2, .4])
def test_ordinary_start_to_start_includes_read_and_never_catches_up(tmp_path, monkeypatch, speed, cost):
    points = [dict(ordinary(), speed=speed, frame=i, observed_at=i / 30) for i in range(3)]
    starts, waits = worker_trace(tmp_path, monkeypatch, points, read_cost=cost)
    expected = max(.2, cost + .05)
    # The harness freezes the coarse clock. The last read is the stop sentinel.
    assert starts == pytest.approx([i * expected for i in range(4)])
    assert all(delay > 0 for delay in waits)


@pytest.mark.parametrize('updates,options', [
    (dict(speed=0), {}), (dict(paused=True), {}), (dict(paused=None), {}),
    (dict(battle_metadata=dict(platform='native_pc', stage_id='AUTOCHESS/round')), {}),
    (dict(session=''), {}), (dict(observed_at=float('nan')), {}), (dict(state=0), {}),
    ({}, dict(lifecycle='preparing')), ({}, dict(lifecycle='finished')),
    ({}, dict(backend='frida')), ({}, dict(backend='native', opt_in=False)),
    ({}, dict(enabled=False)), ({}, dict(version=(3, 10))), ({}, dict(platform='linux')),
    ({}, dict(native_owner='foreign')),
])
def test_noneligible_path_keeps_original_event_wait(tmp_path, monkeypatch, updates, options):
    starts, waits = worker_trace(tmp_path, monkeypatch, [dict(ordinary(), **updates)], read_cost=.011, **options)
    assert starts == pytest.approx([0, .211])
    assert waits[0] == .2


def test_same_frame_does_not_schedule_an_extra_live_read(tmp_path, monkeypatch):
    starts, _ = worker_trace(tmp_path, monkeypatch, [ordinary(), ordinary()], read_cost=.011)
    assert starts == pytest.approx([0, .2, .411])


@pytest.mark.parametrize('phase', ['bulk', 'tail'])
def test_stop_prevents_next_read(tmp_path, monkeypatch, phase):
    def interrupt(worker, sessions, clock, delay):
        if (delay > .005) == (phase == 'bulk'):
            worker.stop.set()

    starts, waits = worker_trace(tmp_path, monkeypatch, [ordinary()], read_cost=.011, on_wait=interrupt)
    assert starts == [0.]
    assert len(waits) == (1 if phase == 'bulk' else 2)


@pytest.mark.parametrize('overrun', [.003, .012, .030, .250])
def test_late_wake_is_charged_once(tmp_path, monkeypatch, overrun):
    bulk = []

    def wake(worker, sessions, clock, delay):
        if not bulk:
            bulk.append(delay)
            clock.perf += overrun

    starts, waits = worker_trace(tmp_path, monkeypatch, [ordinary()], read_cost=.011, on_wait=wake)
    assert starts[1] == pytest.approx(max(.2, .011 + bulk[0] + overrun))
    assert all(delay > 0 for delay in waits)


def test_os_failure_waits_only_for_the_residual(monkeypatch):
    clock = SimpleNamespace(now=4.011)
    delays = []

    def wait(delay):
        delays.append(delay)
        clock.now += delay

    def unavailable(delay):
        raise OSError('no high resolution timer')

    monkeypatch.setattr(bridge, 'time', SimpleNamespace(perf_counter=lambda: clock.now, sleep=unavailable))
    bridge._wait_for_native_cadence(SimpleNamespace(wait=wait, is_set=lambda: False), 4.)
    assert len(delays) == 2 and min(delays) > 0
    assert clock.now == pytest.approx(4.2)
