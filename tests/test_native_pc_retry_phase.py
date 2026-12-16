"""Use real worker admission with a simulated stopwatch and no game."""
from types import SimpleNamespace

import pytest

import desktop_bridge as bridge
from test_native_pc_clock_busy_cadence import retry, run_worker
from test_native_pc_retry_wait import failure, ordinary


def distance(starts, at):
    return min(abs(((at - t) * 60 + .5) % 1 - .5) / 60 for t in starts)


def test_phase_spacing_does_not_move_a_clear_or_unavailable_start():
    shift = bridge._avoid_repeated_phase
    assert shift([0, .025, .250], .270, .275) == pytest.approx(.270833333333)
    assert shift([0, .025, .250], .276, .275) == .275
    assert shift([0, .021, .250], .267, .275) == .275
    assert shift([0, .025, .250], .274, .275) == .275


def test_fixed_grid_spreads_repeat_collisions_without_moving_later():
    moved = 0
    for tick in range(60):
        for cost in range(3, 21):
            starts = [0, .025, .038, .2 + tick / 1000]
            earliest, planned = starts[-1] + (cost + 5) / 1000, starts[-1] + .025
            at = bridge._avoid_repeated_phase(starts, earliest, planned)
            assert earliest - 1e-12 <= at <= planned
            if at != planned:
                moved += 1
                assert distance(starts, at) > bridge.NATIVE_WAKE_MARGIN
                assert distance(starts, at) > distance(starts, planned)
    assert moved > 0


@pytest.mark.parametrize('reset', ['owner', 'sequence', 'point'])
def test_old_windows_do_not_follow_another_owner_or_sample(reset):
    token = (1, object(), object())
    history = bridge._OrdinaryMisses(token, 12, ('point',), 1., (1., 1.025))
    assert history.matches(token, 12, ('point',))
    assert not history.matches((1, object(), token[-1]) if reset == 'owner' else token,
                               13 if reset == 'sequence' else 12,
                               ('new',) if reset == 'point' else ('point',))


@pytest.mark.parametrize('repeated', [False, True])
def test_sustained_rejections_keep_three_start_cap_and_reset_on_success(tmp_path, monkeypatch, repeated):
    monkeypatch.setattr(bridge, 'sys', SimpleNamespace(**dict(vars(bridge.sys), platform='win32', version_info=(3, 12))))
    samples = iter((dict(ordinary(), frame=10, observed_at=10.5), ordinary(),
                    dict(ordinary(), frame=70, observed_at=11.5)))

    def accept(session, worker):
        sessions = session.runtime.sessions
        sessions.state = 'playing'
        sessions.latest_sample = next(samples)
        return sessions.latest_sample

    def busy(session, worker):
        retry(failure('clock'))

    waits_seen = []

    def align(worker, sessions, clock, delay):
        # Reproduce a periodic wake after the previous burst.
        if delay == .2:
            waits_seen.append(delay)
        if repeated and delay == .2 and len(waits_seen) == 3:
            clock.perf += .006

    _, starts, waits, _, _ = run_worker(tmp_path, monkeypatch,
        [accept, accept, busy, busy, busy, busy, busy, accept, busy, busy, busy],
        backend='native', read_cost=.006, on_wait=align)
    starts = [t - starts[2] for t in starts[2:]]
    assert starts[:3] == pytest.approx([0., .025, .038])
    assert starts[3] == pytest.approx(.250 if repeated else .244)
    assert starts[4] - starts[3] == pytest.approx(.75 / 60 if repeated else .025)
    assert starts[5] - starts[3] < .04
    assert starts[7] - starts[6] == pytest.approx(.025)
    assert len(starts) == 10


def test_earlier_start_cannot_buy_an_extra_read(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge, 'sys', SimpleNamespace(**dict(vars(bridge.sys), platform='win32', version_info=(3, 12))))
    samples = iter((dict(ordinary(), frame=10, observed_at=10.5), ordinary()))

    def accept(session, worker):
        sessions = session.runtime.sessions
        sessions.state = 'playing'
        sessions.latest_sample = next(samples)
        return sessions.latest_sample

    def busy(session, worker):
        retry(failure('clock'))

    rests = []

    def align(worker, sessions, clock, delay):
        if delay == .2:
            rests.append(delay)
            if len(rests) == 3:
                clock.perf += .014

    _, starts, _, _, _ = run_worker(tmp_path, monkeypatch,
        [accept, accept, busy, busy, busy, busy], backend='native', read_cost=.011, on_wait=align)
    rel = [t - starts[2] for t in starts[2:]]
    assert rel[:3] == pytest.approx([0., .025, .250])
    assert rel[3] - rel[2] == pytest.approx(1.25 / 60)
    assert rel[3] + .011 + .005 < rel[2] + .04
    assert rel[4] - rel[3] == pytest.approx(.211)
