"""Offline worker scheduling tests. No game or real timers."""
from types import SimpleNamespace

import pytest

import desktop_bridge as bridge
from collector import NativeClockBusy
from event_capture import CaptureRetry
from event_probe import BarrierBusy
from test_native_pc_clock_busy_cadence import retry, run_worker


def ordinary():
    return dict(state=2, speed=2, paused=False, session='run:1', frame=40, observed_at=11.,
                battle_metadata=dict(platform='native_pc', stage_id='Activities/ACT11D0/level_act11d0_08'))


def target(current, error):
    previous = dict(ordinary(), frame=10, observed_at=10.5)
    return bridge._ordinary_retry_target(bridge._ordinary_clock_point(previous),
                                         bridge._ordinary_clock_point(current), error)


def failure(stage):
    if stage == 'clock':
        cause = NativeClockBusy('busy')
        cause.native_window = {'attempts': 1, 'clock': 1}
    else:
        cause = BarrierBusy('busy')
        stamp = dict(native_generation=2, damage_settlement_scope=12)
        cause.window_failure = dict(stage=stage, before=dict(frame=40, **stamp),
                                    snapshot=dict(frame=41 if stage == 'ordinary_opening' else 40),
                                    after=dict(frame=41, **stamp))
    return cause


def wrapped(cause):
    exc = CaptureRetry('retry')
    exc.__cause__ = cause
    return exc


@pytest.mark.parametrize('updates', [
    dict(session='run:2'), dict(frame=35), dict(frame=45), dict(frame=None),
    dict(observed_at=10.5), dict(observed_at=10.), dict(observed_at=None),
    dict(speed=1), dict(speed=0), dict(speed=None), dict(state=3), dict(paused=True), dict(paused=None),
    dict(battle_metadata=None), dict(battle_metadata=dict(platform='android', stage_id='level')),
    dict(battle_metadata=dict(platform='native_pc', stage_id='Activities/ACT3AUTOCHESS/level')),
    dict(battle_metadata=dict(platform='native_pc', stage_id='')),
])
def test_unknown_slow_paused_and_scoped_samples_keep_the_normal_wait(updates):
    assert target(dict(ordinary(), **updates), wrapped(failure('clock'))) is None


def test_counters_or_generic_busy_alone_do_not_show_crossing():
    error = failure('clock')
    error.native_window = dict(attempts=1, counters=1)
    assert target(ordinary(), wrapped(error)) is None
    error.native_window = dict(attempts=1, clock=1)
    error.__cause__ = BarrierBusy('opening rejected')
    assert target(ordinary(), wrapped(error)) is None
    error = failure('guarded_events')
    error.window_failure['after'] = dict(frame=40)
    assert target(ordinary(), wrapped(error)) is None
    assert target(ordinary(), wrapped(failure('unknown'))) is None


@pytest.mark.parametrize('speed', [0, 1, 2])
def test_opening_can_measure_progress_without_two_fast_samples(speed):
    sample = dict(ordinary(), speed=speed, native_session='owner', captured_monotonic=42.)
    cause = failure('clock')
    cause.ordinary_retry_clock = ('owner', sample['battle_metadata']['stage_id'], 52)
    progress = bridge._ordinary_opening_progress(sample, 42.2, wrapped(cause))
    assert progress == pytest.approx((12, .2))
    assert bridge._ordinary_opening_progress(sample, 42.2, wrapped(failure('clock'))) is None


@pytest.mark.parametrize('update', [
    dict(speed=None), dict(speed=True), dict(speed=3), dict(speed=2.), dict(paused=True),
    dict(paused=None), dict(state=3), dict(state=2.), dict(frame=-1), dict(frame=True), dict(session=''),
    dict(native_session=None), dict(native_session='other'), dict(observed_at=float('nan')),
    dict(captured_monotonic=None), dict(captured_monotonic=float('nan')), dict(captured_monotonic=True),
    dict(battle_metadata=dict(platform='android', stage_id='ordinary')),
    dict(battle_metadata=dict(platform='native_pc', stage_id='autochess')),
])
def test_transition_clock_refuses_unverified_prior_sample(update):
    sample = dict(ordinary(), speed=0, native_session='owner', captured_monotonic=42.)
    sample.update(update)
    cause = failure('clock')
    cause.ordinary_retry_clock = ('owner', sample['battle_metadata']['stage_id'], 52)
    assert bridge._ordinary_opening_progress(sample, 42.2, wrapped(cause)) is None


@pytest.mark.parametrize('at,opening', [
    (42.2, None), (42.2, ()), (42.2, ('owner',)), (42.2, ('owner', 'ordinary', True)),
    (42.2, ('owner', 'different', 52)), (42.2, ('foreign', 'ordinary', 52)),
    (42.2, ('owner', 'ordinary', 40)), (42.2, ('owner', 'ordinary', 39)),
    (42.2, ('owner', 'ordinary', 50)), (42.2, ('owner', 'ordinary', 54)),
    (42.19, ('owner', 'ordinary', 51)),  # plausible rate, too few frames
    (42.1, ('owner', 'ordinary', 46)), (42., ('owner', 'ordinary', 52)),
    (44.5, ('owner', 'ordinary', 190)), (float('nan'), ('owner', 'ordinary', 52)),
])
def test_transition_clock_refuses_slow_short_stale_and_foreign_openings(at, opening):
    sample = dict(ordinary(), speed=0, native_session='owner', captured_monotonic=42.,
                  battle_metadata=dict(platform='native_pc', stage_id='ordinary'))
    cause = failure('clock')
    cause.ordinary_retry_clock = opening
    assert bridge._ordinary_opening_progress(sample, at, wrapped(cause)) is None


@pytest.mark.parametrize('window', [dict(clock=1), dict(attempts=1, clock=True), dict(attempts=2, clock=2)])
def test_clock_hint_requires_one_real_guard_rejection(window):
    error = failure('clock')
    error.native_window = window
    assert target(ordinary(), wrapped(error)) is None


@pytest.mark.parametrize('stage', ['ordinary_opening', 'guarded_events'])
@pytest.mark.parametrize('fault', ['no_snapshot', 'moved_too_far', 'nested'])
def test_phase_hint_requires_an_unambiguous_single_tick(stage, fault):
    error = failure(stage)
    if fault == 'no_snapshot':
        error.window_failure.pop('snapshot')
    elif fault == 'moved_too_far':
        error.window_failure['snapshot' if stage == 'ordinary_opening' else 'after']['frame'] += 1
    else:
        error.__cause__ = BarrierBusy('busy')
    assert target(ordinary(), wrapped(error)) is None


@pytest.mark.parametrize('detail', ['state', 'binding', 'roots', 'logger', 'stats', 'metadata', 'idle_binding'])
def test_lifecycle_change_with_clock_crossing_is_not_a_timing_hint(detail):
    error = failure('clock')
    error.native_window[detail] = 1
    assert target(ordinary(), wrapped(error)) is None


@pytest.mark.parametrize('field', ['native_generation', 'damage_settlement_scope'])
def test_replaced_or_unverified_producer_is_not_a_timing_hint(field):
    error = failure('guarded_events')
    error.window_failure['after'][field] += 1
    assert target(ordinary(), wrapped(error)) is None
    del error.window_failure['after'][field]
    assert target(ordinary(), wrapped(error)) is None


def run(tmp_path, monkeypatch, stage, *, backend='native', version=(3, 12), **options):
    points = iter((dict(ordinary(), frame=10, observed_at=10.5), ordinary()))

    def accept(session, worker):
        session.runtime.sessions.state = 'playing'
        session.runtime.sessions.latest_sample = next(points)
        return session.runtime.sessions.latest_sample

    # Warm-up may use multiple interruptible sleeps. Measure only the
    # rejected burst, including its original backoff and final stop.
    rejected = False
    on_wait = options.pop('on_wait', None)
    retry_waits = []

    def reject(session, worker):
        nonlocal rejected
        rejected = True
        retry(failure(stage))

    def observe(worker, sessions, clock, delay):
        if rejected:
            retry_waits.append(delay)
            if on_wait:
                on_wait(worker, sessions, clock, delay)

    monkeypatch.setattr(bridge, 'sys', SimpleNamespace(**dict(vars(bridge.sys), platform='win32', version_info=version)))
    worker, starts, _, sessions, events = run_worker(
        tmp_path, monkeypatch, [accept, accept, reject, reject, reject], backend=backend,
        on_wait=observe, **options)
    return worker, [t - starts[2] for t in starts[2:]], retry_waits, sessions, events


@pytest.mark.parametrize('stage,target', [
    ('ordinary_opening', 1.25 / 60), ('clock', 1.5 / 60), ('guarded_events', (1 + 2 / 3) / 60),
])
def test_pacing_changes_start_time_only_within_the_same_three_attempts(tmp_path, monkeypatch, stage, target):
    _, starts, waits, _, _ = run(tmp_path, monkeypatch, stage, read_cost=.006)
    assert starts[:2] == pytest.approx([0., target])
    assert starts[2] == pytest.approx(max(.038, target + .011))
    assert starts[2] < .04 and starts[3] - starts[2] == pytest.approx(.206)
    assert waits.count(.2) == 2 and max(w for w in waits if w != .2) <= .005


@pytest.mark.parametrize('options', [dict(backend='frida'), dict(version=(3, 10))])
def test_other_backends_and_old_timers_keep_event_wait(tmp_path, monkeypatch, options):
    _, starts, waits, _, _ = run(tmp_path, monkeypatch, 'clock', read_cost=.011, **options)
    assert waits == [.005, .005, .2, .2] and starts[:3] == pytest.approx([0., .016, .032])


@pytest.mark.parametrize('outcome', ['late', 'stop'])
def test_retry_rechecks_stop_and_oversleep(tmp_path, monkeypatch, outcome):
    def wake(worker, sessions, clock, delay):
        if delay < .2:
            if outcome == 'stop':
                worker.stop.set()
            else:
                clock.perf += .05
    _, starts, waits, _, _ = run(tmp_path, monkeypatch, 'clock', read_cost=.011, on_wait=wake)
    assert [t for t in starts if t < .2] == [0.]
    assert waits[0] == .005
    if outcome == 'stop':
        assert len(starts) == 1
    else:
        assert waits[1] == .2


def test_timer_error_falls_back_to_the_stop_event(monkeypatch):
    waits = []
    def unavailable(delay):
        raise OSError('timer')
    monkeypatch.setattr(bridge, 'time', SimpleNamespace(sleep=unavailable, perf_counter=lambda: 0.))
    bridge._wait_for_native_retry(SimpleNamespace(is_set=lambda: False, wait=waits.append), .011)
    assert waits == [.011]


@pytest.mark.parametrize('stage,spacing', [
    ('ordinary_opening', 1.25 / 60), ('clock', 1.5 / 60), ('guarded_events', (1 + 2 / 3) / 60),
])
@pytest.mark.parametrize('speeds', [(2, 2), (0, 2), (0, 0)])
@pytest.mark.parametrize('read_cost,oversleep', [(.011, 0.), (.018, .00125), (.011, .050)])
def test_production_acquisition_carries_real_crossing_to_worker(tmp_path, monkeypatch, stage, spacing,
                                                               read_cost, oversleep, speeds):
    import json

    from pathlib import Path
    from runpy import run_path

    from collection_session import CollectionSession
    from event_capture import LiveEventCapture
    from log_context import LogContext
    from native_pc import native_hook_source
    from test_native_ordinary_opening import ordinary as make_ordinary
    from test_multiplayer_native_context import hit
    from test_native_pc_collector import OPERATOR, TOKEN

    collector, probe, process, commits, requests, _ = make_ordinary(tmp_path, monkeypatch)
    sample, pair, request = process.sample, collector.read_guarded_pair, probe._raw_request
    read_events = probe.read_through
    # One event arrives after the second success. Its rejected sample must never ACK it.
    queued = hit(1, 1, 1.5, 100, uid=20, cid=TOKEN, frame=48)
    del queued['native_autochess_scope']
    probe.stop = lambda: None
    monkeypatch.setattr(bridge, 'sys', SimpleNamespace(**dict(vars(bridge.sys), platform='win32', version_info=(3, 12))))
    monkeypatch.setenv('ARKDPS_DESKTOP_RUN_ID', 'a' * 32)
    monkeypatch.setattr(bridge, 'LogContext', lambda directory: LogContext(directory, build_head='fixture'))
    runtimes = []
    attempt = 0

    def sample_at_speed(**kwargs):
        if attempt == 3 and stage == 'clock':
            return dict(status='sample_retry', reason='frame_or_lifecycle_changed',
                        diagnostic=dict(native_window=dict(clock=1, attempts=1)))
        report = sample(**kwargs)
        report['sample'].update(speed_level=speeds[attempt-1] if attempt <= 2 else 2, paused=False)
        if attempt >= 3 and report['sample'].get('actor_rows'):
            report['sample']['actor_rows'][0].update(damage=100., physical=100.)
            report['sample']['total_damage'] = 100.
        return report

    def guarded_pair(lifecycle):
        raw, roster = pair(lifecycle)
        raw['observed_at'] = 100 + raw['frame'] / 60
        raw['captured_monotonic'] = 10 + raw['frame'] / 60
        return raw, roster

    def checkpoint(response):
        n = int(attempt >= 3)
        response.update(sequence=n, epoch=n, damage_settlement_scope=1)
        publication = response['native_publication']
        publication.update(sequence=n, epoch=n, closed_ticket=str(n),
                           token=f"{n}:{publication['sampling_serial']}")
        return response

    def raw_request(operation, **options):
        if attempt == 3 and stage == 'guarded_events' and options['sampling'] == 'confirm':
            process.frame += 1
            process.when = process.frame / 32
        return checkpoint(request(operation, **options))

    def batch(sequence):
        return dict(checkpoint(read_events(sequence)), events=[dict(queued)] if sequence else [])

    process.sample, collector.read_guarded_pair, probe._raw_request = sample_at_speed, guarded_pair, raw_request
    probe.read_through = probe.read_baseline = batch

    def factory(worker, clock, starts, sessions):
        worker.set_debug_mode(True)
        worker.set_performance_diagnostics(True)
        # The new opening advanced 30 frames from the previous sample in .5 s,
        # even when the last published speed was still in slow motion.
        monkeypatch.setattr(bridge.time, 'monotonic', lambda: 11.)
        # Use the same simulated perf counter for request and worker clocks.
        monkeypatch.setattr(native_hook_source, 'time', SimpleNamespace(
            **dict(vars(native_hook_source.time), perf_counter=lambda: clock.perf)))

        def create(*_args, audit, **_kwargs):
            probe.set_request_timing_audit(audit)
            session = CollectionSession(None, None, collector=collector, audit=audit)
            sessions.append(session)
            session.observer, probe.runtime = probe, worker.pc_runtime
            session.event_status, session.event_error = 'ready', None

            def connect():
                runtimes.append(session.runtime)
                session.capture = LiveEventCapture(collector, probe, audit=audit)

            session.connect = connect
            read = session.read

            def read_actual():
                nonlocal attempt
                attempt += 1
                starts.append(clock.perf)
                clock.perf += read_cost
                if attempt >= 4:
                    worker.stop.set()
                process.frame = (0, 30, 60, 62)[attempt - 1]
                process.when = process.frame / 32
                process.lag = int(attempt == 3 and stage == 'ordinary_opening')
                return read()

            session.read = read_actual
            return session
        return create

    def late_wake(worker, sessions, clock, delay):
        if attempt >= 3 and delay < .2:
            clock.perf += oversleep

    _, starts, _, _, events = run_worker(tmp_path, monkeypatch, session_factory=factory, backend='native',
                                          on_wait=late_wake)
    assert len(starts) == 4
    actual = starts[3] - starts[2]
    due = max(spacing, read_cost + .005)
    logs = [record for path in sorted(tmp_path.rglob('wpf-*.jsonl'))
            for record in map(json.loads, path.read_text('utf8').splitlines())]
    timings = [record['data'] for record in logs if record['kind'] == 'native_hook_request_timing']
    traces = [record['data'] for record in logs if record['kind'] == 'native_sample_attempts']
    assert all(t['version'] == 2 and t['dropped'] == 0 for t in traces)
    attempts = [row for trace in traces for row in trace['attempts']]
    assert [row['start'] for row in attempts] == starts[1:]
    assert [row['attempt'] for row in attempts] == [1, 1, 1 if oversleep >= .04 else 2]
    assert [row['outcome'] for row in attempts] == [
        'sample', 'native_clock_busy' if stage == 'clock' else 'event_barrier_busy', 'sample']
    assert attempts[-2]['previous'] == attempts[-1]['previous']
    assert attempts[0]['retry_wait'] is None and attempts[-1]['retry_wait'] is None
    wait = attempts[-2]['retry_wait']
    assert all(t['scope'] == 'ordinary_active' for t in traces)
    if speeds == (2, 2):
        assert 'opening_frames' not in wait and 'opening_seconds' not in wait
    else:
        assert (wait['opening_frames'], wait['opening_seconds']) == (30, .5)
    assert wait['target'] == pytest.approx(starts[2] + spacing)
    assert wait['due'] == pytest.approx(starts[2] + due)
    assert wait['woke'] >= wait['start'] >= attempts[-2]['finish']
    assert wait['woke'] <= wait['checked'] <= starts[3]
    if oversleep >= .04:
        assert wait['checked'] - starts[2] >= .04 and wait['checked'] < starts[3]
    else:
        assert wait['checked'] == starts[3]
    assert (attempts[-2]['burst'] == attempts[-1]['burst']) == (oversleep < .04)
    if stage == 'clock':
        assert attempts[-2]['native_window']['clock'] == 1
    else:
        assert attempts[-2]['stage'] == stage
    assert all(row['finish'] >= row['start'] for row in attempts)
    phases = [t.get('sampling') for t in timings]
    paced = [t for t in timings if 'retry_elapsed_ms' in t]
    if oversleep >= .04:
        assert actual > .2 and not paced  # Discarded retry cannot taint the later regular read.
    else:
        assert paced == [timings[-2]] and due <= actual + 1e-9 < .04
        if oversleep:
            assert actual > due
        assert paced[0]['retry_target_ms'] == pytest.approx(spacing * 1000, abs=.001)
        assert paced[0]['retry_due_ms'] == pytest.approx(due * 1000, abs=.001)
        assert paced[0]['retry_elapsed_ms'] == pytest.approx(actual * 1000, abs=.001)
    good = ['fresh', 'confirm']
    assert phases == requests == good * 2 + (good if stage == 'guarded_events' else ['fresh']) + good
    assert commits == [0, 0, 1]
    stream = runtimes[0].sessions.adapter.event_stream
    assert stream.sequence == len(stream.received) == 1
    published = [value for kind, value in events if kind == 'sample']
    assert [sample['frame'] for sample in published] == [0, 30, 62]
    assert [sample['statistics']['rows'][OPERATOR]['damage'] for sample in published] == [0., 0., 100.]

    # The worker stops mid-battle. Missing closure must remain visible while
    # the offline auditor binds all attempts to the unmodified desktop log.
    tool = Path(__file__).resolve().parents[1] / 'tools/audit_ordinary_refresh.py'
    report = run_path(str(tool))['audit'](tmp_path / 'state' / 'captures')
    if speeds != (2, 2):
        assert report['issues']['incomplete_run'] == 1 and report['fresh_within_2s'] is None
        edge = 'into_double' if speeds[1] == 0 else 'first_double_pair'
        detail = report['speed_changes'][edge]
        assert detail['wait_trace_pairs'] == detail['pairs'] == 1
        assert detail['waits']['paced']['opening_hints'] == 1
        assert detail['waits']['paced']['outcomes'] == {('expired_at_wake' if oversleep >= .04 else 'admitted'): 1}
        return
    assert report['issues'] == {'incomplete_run': 1}
    assert report['fresh_within_2s'] is None
    detail = report['double_speed']
    assert detail['pairs'] == detail['trace_pairs'] == detail['wait_trace_pairs'] == 2
    assert detail['marks'] == detail['named_marks'] == len(requests) - 2
    paced = detail['waits']['paced']
    assert paced['outcomes'] == {('expired_at_wake' if oversleep >= .04 else 'admitted'): 1}
    # Sleeps are sliced at 5 ms. A 50 ms delay on the first slice
    # skips the remaining slices, so only part of it falls past the due time.
    expected_wake = (read_cost + .005 if oversleep >= .04 else due) + oversleep
    assert wait['woke'] == pytest.approx(starts[2] + expected_wake, abs=1e-9)
    assert paced['wake_minus_due_ms']['p95'] == pytest.approx((expected_wake - due) * 1000, abs=.001)
