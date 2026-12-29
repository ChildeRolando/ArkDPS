import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from collection_presentation_events import presentation_events

import desktop_bridge
from collector import BattleChanged, NativeClockBusy
from desktop_bridge import CollectionWorker, DesktopState, _CaptureHealth, _capture_retry_code
from event_capture import CaptureRetry
from event_probe import CallbackBusyMark, PublicationPending
from test_battle_lifecycle import FakeCollector


@pytest.mark.parametrize(('cause', 'expected'), [(OSError('private failure'), 'read_failed'),
                                                 (RuntimeError('private failure'), 'capture_retry')])
def test_health_busy_wrapper_does_not_hide_deeper_failure(cause, expected):
    busy = NativeClockBusy('clock changed')
    busy.__cause__ = cause
    retry = CaptureRetry('acquisition retry')
    retry.__cause__ = busy
    assert _capture_retry_code(retry, None, None) == expected


def test_health_stale_heartbeat_and_recovery_use_acquisition_clock():
    events = []
    health = _CaptureHealth(events.append)

    def report(now, *, captured=None, code=None):
        health.observe(now=now, started=now - .125, generation=1, active=True, captured=captured, code=code)

    report(10., captured=10.)
    report(12., code='native_clock_busy')
    assert events == []
    report(12.25, code='callback_busy')
    report(40., code='observer_retry')
    report(42.25, code='event_barrier_busy')
    report(44., captured=43.75)

    assert events == [
        dict(phase='stale', code='callback_busy', age_ms=2250, attempt_ms=125, retry_count=2, generation=1),
        dict(phase='still_stale', code='event_barrier_busy', age_ms=32250, attempt_ms=125,
             retry_count=4, generation=1),
        dict(phase='recovered', code='event_barrier_busy', age_ms=250, gap_ms=34000, attempt_ms=125,
             retry_count=4, generation=1),
    ]


def test_health_observes_slow_success_and_resets_between_generations_and_idle():
    events = []
    health = _CaptureHealth(events.append)
    health.observe(now=10, started=10, generation=1, active=True, captured=10)
    health.observe(now=13, started=10, generation=1, active=True, captured=13)
    health.observe(now=16, started=13, generation=2, active=True, captured=16)
    health.observe(now=20, started=20, generation=2, active=False, code='lifecycle_transition')
    health.observe(now=26, started=26, generation=2, active=True, captured=26)
    assert events == [
        dict(phase='stale', code='sample_gap', age_ms=3000, attempt_ms=3000, retry_count=0, generation=1),
        dict(phase='recovered', code='sample_gap', age_ms=0, gap_ms=3000, attempt_ms=3000,
             retry_count=0, generation=1),
    ]


def test_native_window_episode_counts_overlap_without_crossing_recovery_or_generation():
    events = []
    health = _CaptureHealth(events.append)
    first = dict(attempts=1, clock=1, counters=1, window_us=123, optional_us=20)
    second = dict(attempts=1, clock=1, metadata=1, window_us=34, optional_us=13)
    health.observe(now=0, started=0, generation=1, active=True, captured=0)
    health.observe(now=3, started=2, generation=1, active=True, code='native_clock_busy', native_window=first)
    health.observe(now=4, started=4, generation=1, active=True, code='event_barrier_busy', native_window=second)
    health.observe(now=5, started=5, generation=1, active=True, captured=5)
    assert events[0]['native_window'] == first
    assert events[1]['native_window'] == dict(attempts=2, clock=2, counters=1, metadata=1,
                                              window_us=157, optional_us=33)
    health.observe(now=8, started=8, generation=1, active=True, code='observer_retry')
    assert 'native_window' not in events[-1]
    health.observe(now=9, started=9, generation=1, active=True, code='native_clock_busy', native_window=first)
    health.observe(now=10, started=10, generation=2, active=True, captured=10)
    health.observe(now=13, started=13, generation=2, active=True, code='observer_retry')
    assert 'native_window' not in events[-1]


def test_health_aged_sample_does_not_count_as_recovered():
    events = []
    health = _CaptureHealth(events.append)
    health.observe(now=12, started=9, generation=1, active=True, captured=9)
    health.observe(now=13, started=12, generation=1, active=True, captured=10)
    health.observe(now=14, started=13, generation=1, active=True, captured=13)
    assert [(event['phase'], event['code'], event['age_ms']) for event in events] == [
        ('stale', 'publication_delay', 3000), ('recovered', 'publication_delay', 1000)]


def test_worker_logs_typed_stale_and_recovery_without_debug(tmp_path, monkeypatch):
    clock = 0.
    attempts = 0
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    worker = CollectionWorker(DesktopState(tmp_path / 'state'))

    def wait(delay):
        nonlocal clock
        clock += delay
        if attempts == 4:
            worker.stop.set()

    class Session:
        cleanup_errors = {}
        collector = SimpleNamespace(diagnostics=diagnostics)

        def __init__(self, *_args, **_kwargs):
            pass

        def enable_lifecycle(self, runtime):
            self.runtime = runtime
            runtime.sessions.state = 'playing'
            runtime.sessions.generation = 1

        def connect(self):
            pass

        def read(self):
            nonlocal clock, attempts
            attempts += 1
            if attempts in (2, 3):
                clock += 1
                raise CaptureRetry('C:/private/cause') from CallbackBusyMark('private callback detail')
            return dict(state=2, battle_id='live', frame=attempts, captured_monotonic=clock)

        def close(self):
            pass

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(desktop_bridge, 'time', SimpleNamespace(monotonic=lambda: clock))
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(worker.effective[0], False)
    worker.run()

    path, = (tmp_path / 'state' / 'captures').glob('wpf-*.jsonl')
    journal = path.read_text(encoding='utf-8')
    assert 'private' not in journal
    records = [json.loads(line) for line in journal.splitlines()]
    events = [record['data'] for record in records if record['kind'] == 'capture_health']
    assert [(event['phase'], event['age_ms'], event['attempt_ms'], event['retry_count']) for event in events] == [
        ('stale', 2400, 1000, 2), ('recovered', 0, 0, 2)]
    assert all({key: event[key] for key in ('code', 'platform', 'event_backend', 'observer_status',
                                        'lifecycle', 'generation')} == dict(code='callback_busy', platform='mumu',
                   event_backend='disabled', observer_status='disabled', lifecycle='playing', generation=1)
               for event in events)
    assert events[1]['gap_ms'] == 2600
    assert [value['captured_monotonic'] for kind, value in presentation_events(worker.events.queue)
            if kind == 'sample'] == pytest.approx([0., 2.6])


def test_pair_counts_survive_heartbeat_and_unrelated_failure_then_clear():
    events = []
    health = _CaptureHealth(events.append)
    context = dict(generation=1, active=True)
    health.observe(now=0, started=0, captured=0, **context)
    health.observe(now=3, started=2, code='read_failed', pair_mismatch='both', **context)
    health.observe(now=33, started=32, code='read_failed', pair_mismatch='lifecycle_changed', **context)
    health.observe(now=34, started=33, code='sample_unavailable', **context)
    health.observe(now=35, started=34, captured=35, **context)
    health.observe(now=38, started=37, code='read_failed', **context)
    assert [e['phase'] for e in events] == ['stale', 'still_stale', 'recovered', 'stale']
    assert events[0]['pair_mismatches'] == {'both': 1}
    assert events[1]['pair_mismatches'] == events[2]['pair_mismatches'] == dict(both=1, lifecycle_changed=1)
    assert events[2]['code'] == 'sample_unavailable' and events[2]['retry_count'] == 3
    assert 'pair_mismatches' not in events[3]


def run_snapshot_worker(tmp_path, monkeypatch, steps, *, debug=False):
    """Real session, runtime, worker and journal with synthetic reads and time."""
    clock = 0.
    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state)
    worker.set_debug_mode(debug)
    worker.history = None
    diagnostics = desktop_bridge.ConnectionDiagnostics()
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    pending = iter(steps)
    views = []

    class Reader(FakeCollector):
        def connect(self, *, locate):
            assert not locate
            self.reads = 0
            self.after = None

        def locate_lifecycle(self):
            pass

        def close(self):
            pass

        def read_lifecycle(self):
            nonlocal clock
            if steps[len(views)][0] == 'idle':
                _, duration = next(pending)
                clock += duration
                return dict(self.lifecycle, battle=None, ready=False)
            return super().read_lifecycle()

        def read(self):
            nonlocal clock
            action, duration = next(pending)
            if action == 'disconnect':
                raise BattleChanged('connection lost')
            if action == 'publication':
                clock += duration
                raise PublicationPending('C:/private/producer')
            if action == 'initializing':
                clock += duration
                raise CaptureRetry('waiting for initialization')
            frame = 1 if action == 'new' else self.sample['frame'] + 1
            self.advance(frame, frame, frame * 10.)
            self.after = (dict(self.lifecycle, target='scene') if action in ('life', 'both') else None)
            if action in ('frames', 'both'):
                self.roster = replace(self.roster, frame=frame + 1)
            self.sample['captured_monotonic'] = clock
            clock += duration
            return super().read()

    def wait(delay):
        nonlocal clock
        while not worker.events.empty():
            state.accept(*worker.events.get_nowait())
        views.append((state.status()[0], state.last and state.last['captured_monotonic']))
        clock += delay
        if len(views) >= len(steps):
            worker.stop.set()

    reader = Reader()
    reader.diagnostics = diagnostics
    monkeypatch.setattr('collection_session.Collector', lambda *_args, **_kwargs: reader)
    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(desktop_bridge, 'time', SimpleNamespace(monotonic=lambda: clock))
    desktop_bridge_age = desktop_bridge.observation_age
    monkeypatch.setattr(desktop_bridge, 'observation_age', lambda sample: desktop_bridge_age(sample, clock))
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    config = worker.effective[0]
    state.expect_connection_request(config, worker.request(config, False))
    worker.run()
    path, = (tmp_path / 'state' / 'captures').glob('wpf-*.jsonl')
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    assert len(views) == len(steps) and next(pending, None) is None
    return (views, [r['data'] for r in rows if r['kind'] == 'capture_retry'],
            [r['data'] for r in rows if r['kind'] == 'capture_health'])


@pytest.mark.parametrize('debug', [False, True])
def test_first_sample_typed_retries_are_throttled_without_stale_or_error_text(tmp_path, monkeypatch, debug):
    steps = [('idle', 3.), ('initializing', 3.), ('publication', 1.), ('publication', 1.),
             ('publication', 4.), ('both', 5.), ('ok', 0.)]
    views, retries, health = run_snapshot_worker(tmp_path, monkeypatch, steps, debug=debug)
    assert views[:-1] == [('waiting', None)] * (len(steps) - 1)
    assert views[-1][0] in ('live', 'degraded')
    assert health == []
    assert [r['code'] for r in retries] == (
        ['observer_retry', 'observer_retry', 'read_failed'] if debug else ['observer_retry', 'read_failed'])
    assert retries[-1]['pair_mismatch'] == 'both'
    assert all(r['before_first_sample'] is True for r in retries)
    assert 'private' not in json.dumps(retries)
    if debug:
        assert [r['count'] for r in retries] == [1, 2, 1]
        assert all(b['monotonic'] - a['monotonic'] >= 5 for a, b in zip(retries, retries[1:]))


def test_native_first_publication_retries_keep_the_request_and_log_no_idle_transition(tmp_path, monkeypatch):
    from test_native_pc_clock_busy_cadence import run_worker
    from test_sampling_transaction_continuation import scheduled_wait, world

    source, probe, _, _ = world()
    probe._sampling_scheduler_supported = True
    requests = []

    def pending(operation, **kwargs):
        assert operation == 'mark' and kwargs['sampling'] == 'fresh'
        requests.append(kwargs.get('sample_request'))
        return scheduled_wait('8')

    monkeypatch.setattr(probe, '_raw_request', pending)
    actions = ['waiting', 'preparing', 'end'] + [lambda *_: source.poll()] * 4
    _, _, waits, _, _ = run_worker(tmp_path, monkeypatch, actions, backend='native')
    rows = [json.loads(line) for path in tmp_path.rglob('wpf-*.jsonl')
            for line in path.read_text(encoding='utf-8').splitlines()]
    assert [(r['kind'], r['data']['code']) for r in rows if r['kind'] in ('capture_retry', 'capture_health')] == [
        ('capture_retry', 'observer_retry')]
    assert waits == pytest.approx([.2] * (len(actions) + 1))
    assert requests == [None, '8', '8', '8'] and source.commits == []


@pytest.mark.parametrize('debug', [False, True])
def test_snapshot_worker_reports_mixed_rejections_across_22_second_gap(tmp_path, monkeypatch, debug):
    failures = [('life', .4), ('frames', .4), ('both', .4)] * 11 + [('life', .4), ('frames', 1.2)]
    views, retries, events = run_snapshot_worker(
        tmp_path, monkeypatch, [('ok', 0.), *failures, ('ok', 0.)], debug=debug)
    assert views[4:-1] == [('stale', 0.)] * 32
    assert views[-1][0] in ('live', 'degraded') and views[-1][1] == pytest.approx(22.)
    assert retries[0]['pair_mismatch'] == 'lifecycle_changed'
    assert all(r['code'] == 'read_failed' for r in retries + events)
    assert all(r['event_backend'] == r['observer_status'] == 'disabled' for r in events)
    assert [(e['phase'], e['retry_count']) for e in events] == [('stale', 4), ('recovered', 35)]
    assert events[0]['pair_mismatches'] == dict(lifecycle_changed=2, counter_roster_frame=1, both=1)
    assert events[1]['pair_mismatches'] == dict(lifecycle_changed=12, counter_roster_frame=12, both=11)
    assert events[1]['gap_ms'] == 22000
    if debug:
        assert len(retries) == 4
        assert all(b['monotonic'] - a['monotonic'] >= 5 for a, b in zip(retries, retries[1:]))
    else:
        assert len(retries) == 1 and 'reason' not in retries[0]  # Identical throttled samples coalesce.


@pytest.mark.parametrize('boundary', ['new', 'disconnect'])
def test_snapshot_worker_does_not_recover_a_previous_episode(tmp_path, monkeypatch, boundary):
    steps = [('ok', 0.), ('life', 1.), ('frames', 1.), (boundary, 0.)]
    if boundary == 'disconnect':
        steps.append(('ok', 0.))
    views, retries, events = run_snapshot_worker(
        tmp_path, monkeypatch, steps + [('both', 4.), ('ok', 0.)], debug=True)
    assert views[2] == ('stale', 0.)
    if boundary == 'disconnect':
        assert views[3] == ('disconnected', 0.)
    assert [e['phase'] for e in events] == ['stale', 'stale', 'recovered']
    assert [e['retry_count'] for e in events] == [2, 1, 1]
    assert events[1]['pair_mismatches'] == events[2]['pair_mismatches'] == {'both': 1}
    assert events[2]['gap_ms'] == 4400
    assert [(r['pair_mismatch'], r['count']) for r in retries] == [('lifecycle_changed', 1), ('both', 1)]
    if boundary == 'new':
        assert events[0]['generation'] + 1 == events[1]['generation'] == events[2]['generation']
