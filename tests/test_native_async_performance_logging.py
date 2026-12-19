from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from metrics import sanitize_native_async_capture
from desktop_audit import _performance_fields


def untimed_async():
    raw = raw_async()
    raw['queue_age_available'] = False
    raw['callback_timing'].update(enabled=False, samples=[])
    for lane in raw['lane_metrics']:
        lane.update(queue_age_available=False, age_sample_count=0,
                    last_capture_to_replay_qpc=None, maximum_capture_to_replay_qpc=None,
                    observed_pending_age_lower_bound_qpc=None)
    return raw


def test_pressure_counts_survive_without_debug_or_callback_timing(monkeypatch, tmp_path):
    from native_pc import native_hook_source as module
    from event_observer import ObserverStatus
    from desktop_audit import DesktopCaptureJournal
    from capture_cli import json_value
    probe = module.NativeHookEventProbe(SimpleNamespace(process=SimpleNamespace(process_alive=lambda: True)))
    probe.status = ObserverStatus.READY
    probe._owned_process_instance = (123, 99)
    state, calls, records = [0.0], [], []
    result = dict(retry=True, mark_retry_reason='native_fresh_publication_not_ready',
                  native_async_capture=untimed_async())
    result['native_async_capture']['lane_metrics'][0]['ordinary_cold_edges'] = 3
    result['native_async_capture']['thread_birth_cache_slot_available'] = False
    result['native_async_capture']['thread_birth_cache_kind'] = 'per_entry_query'
    result['native_async_capture'].update(buff_identity_entries=7, buff_leaf_pairs=5)
    def request(operation, **arguments):
        calls.append((operation, arguments))
        return result
    probe._pipe = SimpleNamespace(request=request)
    probe.set_request_timing_audit(lambda kind, data: records.append((kind, data)), enabled=lambda: False)
    monkeypatch.setattr(module.time, 'perf_counter', lambda: state[0])
    for now in (0., 1.99, 2., 2.01, 2.99, 3.):
        state[0] = now
        assert probe._raw_request('mark') is result
    assert [kind for kind, _ in records] == ['native_capture_pressure'] * 2
    assert all('native_timing' not in args for _, args in calls)
    result['retry'] = False
    state[0] = 3.1
    probe._raw_request('mark')
    probe._raw_request('mark')
    assert [data['phase'] for _, data in records] == ['pending', 'pending', 'recovered']
    assert all(data['async_capture']['available'] for _, data in records)
    assert all(data['async_capture']['queue_age_available'] is False for _, data in records)
    assert all(data['async_capture']['lane_metrics'][0]['maximum_capture_to_replay_qpc'] is None
               for _, data in records)
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
        header=lambda *a, **k: dict(kind='log_header', data=dict(debug_mode=False))) as journal:
        for kind, data in records:
            journal.write(kind, dict(data, private='hidden'))
    rows = [json.loads(s) for s in next(tmp_path.glob('wpf-*.jsonl')).read_text(encoding='utf-8').splitlines()]
    assert [r['data']['phase'] for r in rows[1:]] == ['pending', 'pending', 'recovered']
    assert all('private' not in r['data'] and 'callback_timing' not in r['data']['async_capture'] for r in rows[1:])
    assert all(r['data']['async_capture']['captured_prefix_lag_records'] == 2 for r in rows[1:])
    assert all(r['data']['async_capture']['lane_metrics'][0]['ordinary_cold_edges'] == 3 for r in rows[1:])
    assert all(r['data']['async_capture']['thread_birth_cache_slot_available'] is False for r in rows[1:])
    assert all(r['data']['async_capture']['thread_birth_cache_kind'] == 'per_entry_query' for r in rows[1:])
    assert all((r['data']['async_capture']['buff_identity_entries'],
                r['data']['async_capture']['buff_leaf_pairs']) == (7, 5) for r in rows[1:])


@pytest.mark.parametrize('entries,pairs', [(None, 0), (3, None), (True, 0), (4, -1), (3, 4), (10, 9)])
def test_reject_invalid_buff_replay_counts(entries, pairs):
    data = untimed_async()
    data.update(buff_identity_entries=entries, buff_leaf_pairs=pairs)
    result = sanitize_native_async_capture(data, identity=(123, 99))
    assert not result['available'] and result['reason'] == 'invalid_numbers'


@pytest.mark.parametrize('value', [None, True, -1, 21])
def test_unavailable_ordinary_cold_count_preserves_other_lane_metrics(value):
    snapshot = untimed_async()
    if value is not None:
        snapshot['lane_metrics'][0]['ordinary_cold_edges'] = value
    row = sanitize_native_async_capture(snapshot, identity=(123, 99))['lane_metrics'][0]
    assert row['available'] and row['captured_records'] == 20
    assert 'ordinary_cold_edges' not in row


def test_planned_span_counts_preserve_old_and_inconsistent_lane_diagnostics():
    snapshot = untimed_async()
    lane = snapshot['lane_metrics'][0]
    fields = dict(planned_span_edges=16, planned_span_records=2, planned_timing_samples=1)
    def sanitized():
        return sanitize_native_async_capture(snapshot, identity=(123, 99))['lane_metrics'][0]
    assert not fields.keys() & sanitized().keys()
    lane.update(fields)
    assert all(sanitized()[key] == value for key, value in fields.items())
    for key, invalid in (('planned_span_edges', True), ('planned_span_records', 17), ('planned_timing_samples', 5)):
        lane[key] = invalid
        row = sanitized()
        assert row['available'] and not fields.keys() & row.keys()
        lane.update(fields)


@pytest.fixture
def opening_pressure(monkeypatch):
    from battle_lifecycle import BattleFeed
    from native_pc import native_hook_source as module
    from roster import RosterSnapshot

    observer = probe()
    observer._sampling_supported = True
    observer.binding = SimpleNamespace(bind=lambda _operation, raw: raw)
    collector = observer.collector
    collector.process.pid, collector.process.process_instance = 123, (123, 99)
    state = SimpleNamespace(now=0., calls=[], records=[], feed=BattleFeed())
    absent = dict(battle=None, ready=False, transiting=False, source='', target='', state=None)
    state.lifecycle, state.read_error = absent, None
    raw = untimed_async()
    raw.update(reserved_ticket=20, processed_ticket=20, closed_ticket=20, published_ticket=20,
               published_event_sequence=7, delivered_event_sequence=7,
               captured_prefix_lag_records=0, publication_lag_records=0, read_prefix_lag_events=0,
               sampling=dict(version=1, plan_available=True, attempts=120, serial='2',
                             request='8', completed_request='6', retry_reason='sampling_capture_error_4'))
    state.response = dict(retry=True, native_sample_request='8',
                          mark_retry_reason='native_fresh_publication_not_ready', native_async_capture=raw)

    def request(operation, **arguments):
        assert operation == 'mark'
        state.calls.append(arguments.get('sampling'))
        return deepcopy(state.response)

    def read_lifecycle():
        state.calls.append('lifecycle')
        if state.read_error is not None:
            raise state.read_error
        return deepcopy(state.lifecycle)

    def read_guarded_pair(lifecycle):
        state.calls.append('pair')
        return (dict(battle_identity=lifecycle['battle'], state=lifecycle['state'], frame=30,
                     game_time=1., rows=[dict(id='a')], session='battle'), RosterSnapshot(30))

    observer._pipe = SimpleNamespace(request=request)
    observer.set_request_timing_audit(lambda kind, data: state.records.append((kind, data)), enabled=lambda: False)
    collector.read_lifecycle, collector.read_guarded_pair = read_lifecycle, read_guarded_pair
    monkeypatch.setattr(module.time, 'perf_counter', lambda: state.now)
    state.acquire = lambda: state.feed.acquire(collector, observer)
    return state


def test_confirmed_idle_pressure_is_coalesced_with_an_exact_recovery_summary(opening_pressure, tmp_path):
    from capture_cli import json_value
    from desktop_audit import DesktopCaptureJournal

    state = opening_pressure
    for now in (0., .5, 2., 8., 11.5):
        state.now = now
        observation = state.acquire()
        assert (observation.kind, observation.reason) == ('waiting', 'battle_absent')
    assert state.calls == ['fresh', 'lifecycle'] * 5
    assert [row['phase'] for _, row in state.records] == ['waiting']

    state.now = 12.
    state.lifecycle.update(battle=(42,), ready=True, state=2)
    state.response.update(retry=False, frame=30, game_time=1., sequence=7, epoch=1,
                          native_publication=publication())
    state.response['native_async_capture']['sampling'].update(
        request='8', completed_request='8', retry_reason='')
    assert state.acquire().kind == 'sample'
    assert state.calls[-4:] == ['fresh', 'lifecycle', 'pair', 'confirm']
    assert [row['phase'] for _, row in state.records] == ['waiting', 'recovered']
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
                               header=lambda *a, **k: dict(kind='log_header', data=dict(debug_mode=False)),
                               debug_mode=lambda: False) as journal:
        for kind, data in state.records:
            journal.write(kind, dict(data, private='not exported'))
    rows = [json.loads(line) for line in next(tmp_path.glob('wpf-*.jsonl')).read_text(encoding='utf-8').splitlines()]
    pressure = [row['data'] for row in rows if row['kind'] == 'native_capture_pressure']
    assert [(row['phase'], row['waiting_retry_count'], row['waiting_duration_ms']) for row in pressure] == [
        ('waiting', 1, 0), ('recovered', 5, 12000)]
    assert all('private' not in row for row in pressure)


def test_first_entering_battle_failure_keeps_elapsed_pressure_timer(opening_pressure):
    from event_capture import CaptureRetry

    state = opening_pressure
    for now in (0., 2., 10.):
        state.now = now
        assert state.acquire().kind == 'waiting'

    state.now = 10.5
    state.lifecycle.update(battle=(42,), ready=True, state=2)
    sampling = state.response['native_async_capture']['sampling']
    sampling['retry_reason'] = 'sampling_projection_not_ready'
    with pytest.raises(CaptureRetry):
        state.acquire()
    assert [row['phase'] for _, row in state.records] == ['waiting', 'pending']
    assert state.records[-1][1]['async_capture']['sampling']['retry_reason'] == 'sampling_projection_not_ready'

    state.now = 11.
    state.response.update(retry=False, frame=30, game_time=1., sequence=7, epoch=1,
                          native_publication=publication())
    sampling.update(request='8', completed_request='8', retry_reason='')
    assert state.acquire().kind == 'sample'
    assert [row['phase'] for _, row in state.records] == ['waiting', 'pending', 'recovered']
    assert state.records[-1][1]['waiting_retry_count'] == 3


@pytest.mark.parametrize('lifecycle', ['unknown', 'initializing', 'battle', 'settlement'])
def test_missing_root_remains_diagnostic_outside_confirmed_idle(opening_pressure, lifecycle):
    from event_capture import CaptureRetry

    state = opening_pressure
    assert state.acquire().kind == 'waiting'
    if lifecycle == 'unknown':
        state.read_error = CaptureRetry('lifecycle is not known')
    elif lifecycle == 'initializing':
        state.lifecycle.update(battle=(42,), state=1)
    elif lifecycle == 'battle':
        state.lifecycle.update(battle=(42,), ready=True, state=2)
    else:
        state.lifecycle.update(transiting=True, target='battle_finish')

    for now in (1., 3., 4.):
        state.now = now
        if lifecycle in ('unknown', 'battle'):
            with pytest.raises(CaptureRetry):
                state.acquire()
        else:
            assert state.acquire().kind == 'waiting'
    assert state.calls.count('fresh') == 4
    phases = [row['phase'] for _, row in state.records]
    assert phases[0] == 'waiting'
    assert phases[1:] and set(phases[1:]) == {'pending'}


@pytest.mark.parametrize('condition', ['projection', 'queue_failure', 'queue_lag', 'mode_change'])
def test_confirmed_absence_does_not_mask_other_capture_pressure(opening_pressure, condition):
    state = opening_pressure
    raw = state.response['native_async_capture']
    if condition == 'projection':
        raw['sampling']['retry_reason'] = 'sampling_projection_not_ready'
    elif condition == 'queue_failure':
        raw['failure_code'] = 1
    elif condition == 'queue_lag':
        raw.update(reserved_ticket=21, captured_prefix_lag_records=1)
    else:
        raw['desired_mode_epoch'] += 1
    for now in (0., 2.):
        state.now = now
        assert state.acquire().kind == 'waiting'
    assert [row['phase'] for _, row in state.records] == ['pending']


def test_pressure_reason_and_identity_are_not_taken_from_arbitrary_text():
    data = dict(schema=1, source='native_runtime', phase='pending', reason='C:/private', async_capture=clean())
    assert _performance_fields('native_capture_pressure', data) is None
    data['reason'] = 'native_fresh_publication_not_ready'
    data['async_capture']['process_created_filetime'] = -1
    assert _performance_fields('native_capture_pressure', data)['async_capture']['available'] is False


def test_healthy_native_counters_are_sparse_and_do_not_enable_callback_timing(monkeypatch):
    from native_pc import native_hook_source as module
    from event_observer import ObserverStatus
    probe = module.NativeHookEventProbe(SimpleNamespace(process=SimpleNamespace(process_alive=lambda: True)))
    probe.status = ObserverStatus.READY
    probe._owned_process_instance = (123, 99)
    result = dict(native_async_capture=untimed_async())
    state, records, calls = [0.0], [], []
    def request(operation, **arguments):
        calls.append((operation, arguments))
        return result
    probe._pipe = SimpleNamespace(request=request)
    probe.set_request_timing_audit(lambda kind, data: records.append((kind, data)), enabled=lambda: False)
    monkeypatch.setattr(module.time, 'perf_counter', lambda: state[0])
    for now in (0., .1, 1., 4.99, 5., 5.1):
        state[0] = now
        assert probe._raw_request('mark') is result
    assert [data['phase'] for _, data in records] == ['steady', 'steady']
    assert all('native_timing' not in arguments for _, arguments in calls)


def test_optional_replay_costs_and_sampling_stages_are_atomic():
    raw = raw_async()
    groups = ('empty_hp', 'hp', 'paired_buff', 'other_buff', 'apply', 'unit', 'other')
    raw['replay_work'] = dict(version=1, **{k: dict(edges=2, ns=320) for k in groups})
    row = raw['callback_timing']['samples'][0]
    row.update(sample_snapshot_count=4, sample_snapshot_sum_qpc=430)
    clean = sanitize_native_async_capture(raw, identity=(123, 99))
    assert clean['replay_work'] == raw['replay_work']
    assert clean['callback_timing']['samples'][0]['sample_snapshot_sum_qpc'] == 430
    record = dict(schema=1, source='native_runtime', available=True, native=native(), async_capture=clean)
    filtered = _performance_fields('native_performance_timing', record)['async_capture']
    assert filtered['replay_work'] == raw['replay_work']
    assert filtered['callback_timing']['samples'][0]['sample_snapshot_count'] == 4
    for key, value in [('edges', 1), ('edges', 10), ('ns', -1), ('ns', True)]:
        changed = deepcopy(raw)
        changed['replay_work']['paired_buff'][key] = value
        assert 'replay_work' not in sanitize_native_async_capture(changed, identity=(123, 99))
    for n, ticks in [(0, 2), (6, 0), (4, 501), (3, None), (True, 3)]:
        row.update(sample_snapshot_count=n, sample_snapshot_sum_qpc=ticks)
        sample = sanitize_native_async_capture(raw, identity=(123, 99))['callback_timing']['samples'][0]
        assert sample['available'] and sample['sample_sum_qpc'] == 500
        assert 'sample_snapshot_count' not in sample and 'sample_snapshot_sum_qpc' not in sample


def test_read_timer_is_a_separate_bounded_diagnostic():
    raw = raw_async()
    row = dict(lane=0, lane_generation=3, hook_id=0, hook='Buff.OnTakeDamage', edge='entry',
               callback_count=2, read_count=14, read_qpc=50, snapshot_qpc=120, raw_addresses='secret')
    probe = dict(version=1, selection='xorshift_disjoint_1_in_64', samples=[row], details='secret')
    raw['callback_timing']['system_reads'] = probe
    normal = clean()['callback_timing']['samples']
    capture = clean(clean(raw))
    timing = capture['callback_timing']
    assert timing['samples'] == normal and 'secret' not in str(timing)
    measured = timing['system_reads']['samples']
    assert measured == [dict(thread_id=200, thread_birth='133700000000000001',
                              **{k: v for k, v in row.items() if k != 'raw_addresses'})]
    record = dict(schema=1, source='native_runtime', available=True, native=native(), async_capture=capture)
    assert _performance_fields('native_performance_timing', record)['async_capture']['callback_timing'] == timing
    disabled = untimed_async()
    disabled['callback_timing']['system_reads'] = probe
    assert 'system_reads' not in clean(disabled)['callback_timing']
    for key, val in [('lane_generation', 4), ('lane', 1), ('hook_id', 128), ('hook', 'hp.Entity.SetHpInternal'),
                     ('hook', 'Entity.SetHpInternalDirectly'), ('hook', 'Entity.OnAttributeDirty'),
                     ('hook', 'untrusted'), ('edge', []), ('callback_count', True), ('callback_count', 0),
                     ('read_count', 1), ('read_count', 131073), ('read_qpc', -1), ('read_qpc', 121),
                     ('snapshot_qpc', None)]:
        changed = deepcopy(raw)
        changed['callback_timing']['system_reads']['samples'][0][key] = val
        filtered = clean(changed)['callback_timing']
        assert 'system_reads' not in filtered and filtered['samples'] == normal
    for change in [dict(samples=[]), dict(samples=[row, row]), dict(samples=[row]*4097), dict(version=True),
                   dict(selection='xorshift_approximately_1_in_128')]:
        changed = deepcopy(raw)
        changed['callback_timing']['system_reads'].update(change)
        assert 'system_reads' not in clean(changed)['callback_timing']


@pytest.mark.parametrize('block', [False, True])
def test_query_diagnostics_round_trip_without_addresses_or_impossible_combinations(block):
    raw = raw_async()
    row = dict(lane=0, lane_generation=3, hook_id=0, hook='Buff.OnTakeDamage', edge='entry',
               callback_count=2, read_count=0, read_qpc=0, snapshot_qpc=120,
               query_count=2, query_pages=20, query_accepted=18, query_qpc=40, raw_pages='secret')
    timing = raw['callback_timing']
    if block:
        timing['selection'] = 'xorshift_block_1_in_128'
    timing['system_reads'] = dict(version=2, samples=[row], selection=(
        'xorshift_block_disjoint_1_in_64' if block else 'xorshift_disjoint_1_in_64'))
    changed = deepcopy(raw)
    changed['callback_timing']['system_reads']['selection'] = (
        'xorshift_disjoint_1_in_64' if block else 'xorshift_block_disjoint_1_in_64')
    assert 'system_reads' not in clean(changed)['callback_timing']
    if block:
        changed = deepcopy(raw)
        changed['callback_timing']['system_reads']['version'] = 1
        assert 'system_reads' not in clean(changed)['callback_timing']
    capture = clean(clean(raw))
    timing = capture['callback_timing']
    assert timing['samples'] == clean()['callback_timing']['samples']
    assert 'secret' not in str(timing)
    assert timing['selection'] == raw['callback_timing']['selection']
    assert timing['system_reads']['version'] == 2
    measured, = timing['system_reads']['samples']
    assert measured == dict(thread_id=200, thread_birth='133700000000000001',
                            **{k: v for k, v in row.items() if k != 'raw_pages'})
    record = dict(schema=1, source='native_runtime', available=True, native=native(), async_capture=capture)
    assert _performance_fields('native_performance_timing', record)['async_capture']['callback_timing'] == timing
    wide = deepcopy(raw)
    wide['callback_timing']['system_reads']['samples'][0]['query_pages'] = 102
    assert clean(wide)['callback_timing']['system_reads']['samples'][0]['query_pages'] == 102
    for bad in [dict(query_count=1), dict(query_count=3), dict(query_count=False), dict(query_pages=3),
                dict(query_pages=103), dict(query_accepted=21), dict(query_qpc=121), dict(read_qpc=1),
                dict(read_count=3, read_qpc=81), dict(query_pages=None),
                dict(read_count=2, query_count=0, query_pages=0, query_accepted=0)]:
        changed = deepcopy(raw)
        changed['callback_timing']['system_reads']['samples'][0].update(bad)
        assert 'system_reads' not in clean(changed)['callback_timing']


def test_unsolicited_replies_do_not_turn_a_skipped_table_into_a_timer_observation():
    raw = raw_async()
    raw['callback_timing'] = dict(available=False, reason='not_requested', samples=[dict(raw='private')])
    timing = clean(clean(raw))['callback_timing']
    assert timing == dict(available=False, reason='not_requested')
    fields = _performance_fields('native_capture_pressure', dict(
        schema=1, source='native_runtime', phase='steady', reason='none', async_capture=clean(raw)))
    assert 'callback_timing' not in fields['async_capture']
    # The next explicitly requested table still carries cumulative work.
    assert clean()['callback_timing']['samples'][0]['sample_count'] > 0


def raw_async():
    return dict(version=1, reserved_ticket=20, processed_ticket=18, closed_ticket=18, published_ticket=16,
        desired_mode_epoch=1, published_mode_epoch=1, publication_ready=True, activity_generation=40,
        active=0, failure_code=0, captured_prefix_lag_records=2, publication_lag_records=2,
        published_event_sequence=10, delivered_event_sequence=8, read_prefix_lag_events=2,
        queue_age_available=True, queue_age_qpc_frequency=10_000_000,
        lane_metrics=[dict(lane=0, captured_records=20, consumed_records=18, capture_uncertain_records=0, captured_bytes=2048, consumed_bytes=1024,
            counter_snapshot_consistent=True, resident_records_approx=2, resident_bytes_approx=1024,
            thread_id=200, thread_birth='133700000000000001', lane_generation=3,
            peak_resident_records=8, peak_resident_bytes=4096, queue_age_available=True,
            age_sample_count=5, last_capture_to_replay_qpc=100, maximum_capture_to_replay_qpc=300,
            observed_pending_age_lower_bound_qpc=None)],
        callback_timing=dict(enabled=True, selection='xorshift_approximately_1_in_128',
            scope='after_sampling_decision_through_capture_enqueue', includes_first_touch=False,
            includes_original_function=False, includes_identity_lookup=True, includes_metrics_recording=False,
            sample_sums_are_not_extrapolated=True, qpc_frequency=10_000_000,
            samples=[dict(lane=0, lane_generation=3, hook_id=2, hook='hp.Entity.SetHpInternal', edge='leave',
                sample_count=5, sample_sum_qpc=500, sample_max_qpc=200, sample_native_reads=70,
                sample_native_read_bytes=1000, sample_enqueued_bytes=3000, sample_drops=0)]))


def native():
    return dict(schema=1, pid=123, process_created_filetime=99, qpc_frequency=10_000_000, rows=[])


def clean(value=None):
    return sanitize_native_async_capture(raw_async() if value is None else value,
        native=native(), identity=(123, 99))


def test_async_summary_is_strict_bounded_and_identity_bound():
    raw = raw_async()
    raw['events'] = ['secret']; raw['lane_metrics'][0]['source'] = 'secret'
    result = clean(raw)
    assert result['available'] and result['pid'] == 123 and result['process_created_filetime'] == 99
    lane = result['lane_metrics'][0]
    assert lane['thread_birth'] == '133700000000000001' and lane['lane_generation'] == 3
    assert lane['observed_pending_age_lower_bound_qpc'] is None
    assert lane['captured_bytes'] == 2048 and lane['consumed_bytes'] == 1024
    assert lane['capture_uncertain_records'] == 0
    assert result['callback_timing']['samples'][0]['thread_birth'] == lane['thread_birth']
    assert 'secret' not in str(result)
    assert sanitize_native_async_capture(raw, native=native(), identity=(124, 99))['reason'] == 'identity_mismatch'
    assert sanitize_native_async_capture(raw)['reason'] == 'identity_unavailable'
    assert clean({})['available'] is False


@pytest.mark.parametrize('change', [
    lambda x: x.update(version=True), lambda x: x.update(active=float('nan')),
    lambda x: x.update(reserved_ticket=2**64), lambda x: x.update(failure_code=15),
    lambda x: x.update(captured_prefix_lag_records=0),
    lambda x: x.update(lane_metrics=x['lane_metrics']*17),
    lambda x: x.update(lane_metrics=x['lane_metrics']*2),
])
def test_invalid_async_top_is_unavailable_without_zero_fill(change):
    raw = raw_async(); change(raw)
    result = clean(raw)
    assert result['available'] is False and 'reserved_ticket' not in result


@pytest.mark.parametrize('code', [10, 11, 12, 13, 14])
def test_current_native_fault_codes_survive_pressure_logging(code):
    raw = raw_async(); raw['failure_code'] = code
    result = clean(raw)
    assert result['available'] is True and result['failure_code'] == code


@pytest.mark.parametrize('change', [
    lambda r: r.update(thread_birth='9'*10000), lambda r: r.update(lane=True),
    lambda r: r.update(captured_records=-1), lambda r: r.update(captured_bytes=0),
    lambda r: r.update(consumed_bytes=True), lambda r: r.update(resident_records_approx=0),
])
def test_invalid_lane_is_explicit_unavailable_and_cannot_bind_sample(change):
    raw = raw_async(); change(raw['lane_metrics'][0]); result = clean(raw)
    assert result['lane_metrics'] == [dict(available=False, reason='invalid_lane_row')]
    assert result['callback_timing']['samples'] == [dict(available=False, reason='invalid_sample_row')]


@pytest.mark.parametrize('change', [
    lambda r: r.update(hook='private text'), lambda r: r.update(edge='other'),
    lambda r: r.update(sample_native_read_bytes=float('inf')),
    lambda r: r.update(lane_generation=2), lambda r: r.update(sample_max_qpc=1000),
])
def test_invalid_callback_sample_is_unavailable(change):
    raw = raw_async(); change(raw['callback_timing']['samples'][0])
    assert clean(raw)['callback_timing']['samples'] == [dict(available=False, reason='invalid_sample_row')]


def test_shield_execute_keeps_both_timing_edges_through_journal_sanitization():
    raw = raw_async()
    samples = raw['callback_timing']['samples']
    samples.extend(dict(samples[0], hook_id=12, hook='BlockDamage.Execute', edge=edge)
                   for edge in ('entry', 'leave'))
    samples.append(dict(samples[0], hook_id=13, hook='BlockDamage.Execute.extra'))
    # Timing passes through both the observer and the desktop logger.
    sanitized = clean(clean(raw))['callback_timing']['samples']
    for index, edge in enumerate(('entry', 'leave'), 1):
        assert sanitized[index] == dict(samples[index], available=True, thread_id=200,
                                        thread_birth='133700000000000001')
    assert sanitized[-1] == dict(available=False, reason='invalid_sample_row')


def test_native_study_timings_survive_the_observer_and_the_journal(tmp_path):
    from desktop_audit import DesktopCaptureJournal
    from capture_cli import json_value
    hooks = ('Entity.DoApplyModifier', 'BattleLogger.LogModifier', 'EPController.OnElementBreak',
             'BattleLogger.LogEpBreakModifier', 'EPController._CreateBrokenBuff', 'Entity.AddBuffById',
             'NoSourceDamage.Execute', 'NoSourceDamageNew.Execute', 'FixedValueDamage.Execute',
             'Buff.AddDerivedBuff', 'DamageScale.Execute')
    raw = raw_async()
    example = raw['callback_timing']['samples'][0]
    samples = [dict(example, hook_id=i, hook=label, edge=edge)
               for i, label in enumerate(hooks, 20) for edge in ('entry', 'leave')]
    samples.append(dict(example, hook_id=50, hook='DamageScale.Execute.private'))
    raw['callback_timing']['samples'] = samples
    data = dict(schema=1, source='native_runtime', available=True, native=native(), async_capture=clean(raw))
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
        header=lambda *a, **k: dict(kind='log_header', data=dict(debug_mode=False)), debug_mode=lambda: False) as journal:
        journal.write('native_performance_timing', data)
    text = next(tmp_path.glob('wpf-*.jsonl')).read_text(encoding='utf-8')
    rows = json.loads(text.splitlines()[-1])['data']['async_capture']['callback_timing']['samples']
    assert rows[:-1] == [dict(sample, available=True, thread_id=200, thread_birth='133700000000000001')
                         for sample in samples[:-1]]
    assert rows[-1] == dict(available=False, reason='invalid_sample_row')
    assert 'DamageScale.Execute.private' not in text


def pending_sample():
    raw = raw_async()
    raw['sampling'] = dict(version=1, plan_available=True, attempts=8, serial='7', request='2',
                           completed_request='1', retry_reason='sampling_projection_not_ready',
                           attempt_timing=dict(version=1, qpc_frequency=10_000_000,
                               cold=dict(attempts=4, total_qpc=60, max_qpc=18),
                               non_cold=dict(attempts=2, total_qpc=16, max_qpc=8)))
    return raw


def test_worker_publication_tally_is_optional_and_numeric_only():
    raw = pending_sample()
    expected = dict(version=1, worker_first=21, grants=2, records=3, cold=1, graph_installs=4)
    raw['sampling']['publication_work'] = dict(expected, private='discard')
    assert clean(clean(raw))['sampling']['publication_work'] == expected
    raw['sampling']['publication_work'] = dict(expected, graph_updates=3)
    assert clean(clean(raw))['sampling']['publication_work'] == dict(expected, graph_updates=3)
    for invalid in (True, -1, 4.5, 5):
        raw['sampling']['publication_work']['graph_updates'] = invalid
        assert clean(raw)['sampling']['publication_work'] == expected
    for bad in (None, dict(expected, version=True), dict(expected, cold=4), dict(expected, records=-1),
                dict(expected, grants=False), dict(expected, worker_first=1.5)):
        raw['sampling']['publication_work'] = bad
        assert clean(raw)['sampling'] == pending_sample()['sampling']


def test_publication_snapshot_cost_tracks_overlap_without_extrapolation():
    raw = raw_async()
    lane = raw['lane_metrics'][0]
    good = dict(count=3, total_qpc=2005, max_qpc=2000, draws=1, draw_qpc=2000)
    lane['publication_snapshots'] = dict(good, private='discard')
    assert clean(clean(raw))['lane_metrics'][0]['publication_snapshots'] == good
    for change in (dict(total_qpc=1), dict(max_qpc=1), dict(draws=4), dict(draws=True), dict(draw_qpc=-1),
                   dict(draw_qpc=2001), dict(draws=0), dict(draws=3)):
        lane['publication_snapshots'] = dict(good, **change)
        assert 'publication_snapshots' not in clean(raw)['lane_metrics'][0]


def test_retry_records_worker_attempt_cost_even_without_native_timing_reply(tmp_path):
    from desktop_audit import DesktopCaptureJournal
    from capture_cli import json_value
    p = probe(); records = []
    p.set_performance_diagnostics(lambda *row: records.append(row), enabled=lambda: True)
    raw = pending_sample()
    raw['sampling']['attempt_timing']['cold']['private'] = 'drop'
    response = dict(retry=True, mark_retry_reason='native_fresh_publication_not_ready',
                    native_sample_request='2', native_async_capture=raw)
    p._pipe = SimpleNamespace(request=lambda *_a, **_k: deepcopy(response))
    p._raw_request('mark', sampling='fresh')
    (kind, data), = records
    assert kind == 'native_performance_timing' and data['available'] is False
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
                               header=lambda *a, **k: dict(kind='log_header', data=dict(debug_mode=True)),
                               debug_mode=lambda: True) as journal:
        journal.write(kind, data)
    lines = next(tmp_path.glob('wpf-*.jsonl')).read_bytes().splitlines()
    assert json.loads(lines[-1])['data']['async_capture']['sampling'] == pending_sample()['sampling']


@pytest.mark.parametrize('change', [
    lambda t: t.update(version=True), lambda t: t.update(qpc_frequency=1),
    lambda t: t.pop('cold'), lambda t: t['cold'].update(attempts=7),
    lambda t: t['cold'].update(max_qpc=0), lambda t: t['cold'].update(total_qpc=0),
    lambda t: t['non_cold'].update(attempts=True), lambda t: t['non_cold'].update(max_qpc=2**64),
])
def test_rejected_sampling_cost_does_not_replace_valid_queue_observations(change):
    raw = pending_sample()
    change(raw['sampling']['attempt_timing'])
    data = clean(clean(raw))
    assert data['available'] and data['sampling']['attempts'] == 8
    assert 'attempt_timing' not in data['sampling']


def test_unknown_residency_and_unsampled_age_remain_null():
    raw = raw_async(); lane = raw['lane_metrics'][0]
    lane.update(captured_records=17, counter_snapshot_consistent=False, resident_records_approx=None,
                resident_bytes_approx=None, queue_age_available=False, age_sample_count=0,
                last_capture_to_replay_qpc=None, maximum_capture_to_replay_qpc=None)
    result = clean(raw)['lane_metrics'][0]
    assert result['available'] and result['resident_records_approx'] is None
    assert result['last_capture_to_replay_qpc'] is None


def probe():
    from event_observer import ObserverStatus
    from native_pc.native_hook_source import NativeHookEventProbe
    p = NativeHookEventProbe(SimpleNamespace(process=SimpleNamespace(process_alive=lambda: True)))
    p.status = ObserverStatus.READY; p._owned_process_instance = (123, 99)
    return p


def publication():
    return dict(version=1, token='2:1', closed_ticket='2', activity_begin='5', activity_end='6', sequence=7, epoch=1)


def test_only_one_second_reports_and_stats_face_has_no_async_but_validates_token(monkeypatch):
    from native_pc import native_hook_source as module
    p = probe(); records = []; ticks = iter([0., .2, 1.1])
    monkeypatch.setattr(module.time, 'perf_counter', lambda: next(ticks))
    p.set_performance_diagnostics(lambda *row: records.append(row), enabled=lambda: True)
    response = dict(sequence=7, epoch=1, native_publication=publication(), native_async_capture=raw_async(),
                    native_timing=native(), native_timing_control=dict(version=1, enabled=True))
    p._pipe = SimpleNamespace(request=lambda *_a, **_k: deepcopy(response))
    seen = []
    p.binding = SimpleNamespace(bind=lambda op, raw: (seen.append('native_async_capture' in raw) or dict(raw)))
    for _ in range(3):
        result = p.mark()
        assert 'native_async_capture' not in result and 'native_timing' not in result
    assert seen == [False]*3 and len(records) == 2
    assert records[0][1]['async_capture']['available']
    p._performance_enabled = lambda: False
    monkeypatch.setattr(module.time, 'perf_counter', lambda: pytest.fail('disabled diagnostics read clock'))
    response.pop('native_publication')
    with pytest.raises(RuntimeError, match='异步采集缺少完整'):
        p.mark()  # Presence of async protocol MUST still require a token before stripping.


def test_async_reaches_normal_journal_with_debug_off_and_does_not_override_native(tmp_path):
    from desktop_audit import DesktopCaptureJournal
    from capture_cli import json_value
    data = dict(schema=1, source='native_runtime', available=True, native=native(), async_capture=clean())
    filtered = _performance_fields('native_performance_timing', data)
    assert filtered['async_capture'] == clean()
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
        header=lambda *a, **k: dict(kind='log_header', data=dict(debug_mode=False)), debug_mode=lambda: False) as journal:
        journal.write('native_performance_timing', data)
    rows = [json.loads(s) for s in next(tmp_path.glob('wpf-*.jsonl')).read_text(encoding='utf-8').splitlines()]
    assert rows[-1]['data']['async_capture']['callback_timing']['samples'][0]['sample_count'] == 5
    unavailable = _performance_fields('native_performance_timing', dict(data, available=False, native=None))
    assert unavailable['available'] is False and unavailable['async_capture']['available'] is True


def test_terminal_raw_diagnostics_never_enter_terminal_bind_or_saved_raw(monkeypatch):
    from native_pc import native_hook_source as module
    p = probe(); p._raw_request = lambda *a, **k: dict(ok=True, native_async_capture=raw_async())
    p.binding = SimpleNamespace(bind_terminal_mark=lambda raw: dict(raw))
    assert p.read_terminal_mark() == dict(ok=True) and p.last_terminal_response == dict(ok=True)
    def acquire(observer, request, after, **kwargs):
        assert request('mark') == dict(ok=True)
        assert request('terminal_read', after=after, through=after + 1) == dict(ok=True)
        assert request('mark') == dict(ok=True)
        return 'complete'
    monkeypatch.setattr(module, 'acquire_native_terminal_tail', acquire)
    assert p.read_terminal_tail(0) == 'complete'


def test_uncertain_capture_counter_missing_is_unknown_and_not_zero():
    raw = raw_async(); raw['lane_metrics'][0].pop('capture_uncertain_records')
    row = clean(raw)['lane_metrics'][0]
    assert row == dict(available=False, reason='invalid_lane_row')
    for value in (True, -1, 2**64):
        raw = raw_async(); raw['lane_metrics'][0]['capture_uncertain_records'] = value
        assert clean(raw)['lane_metrics'][0] == row


def test_uncertain_counter_allows_crossed_atomic_snapshot_and_preserves_generation_in_journal(tmp_path):
    from desktop_audit import DesktopCaptureJournal
    from capture_cli import json_value
    records = []
    for generation, count in ((3, 21), (4, 2)):
        raw = raw_async()
        raw['lane_metrics'][0].update(lane_generation=generation, capture_uncertain_records=count)
        raw['callback_timing']['samples'][0]['lane_generation'] = generation
        data = dict(schema=1, source='native_runtime', available=True, native=native(), async_capture=clean(raw))
        row = _performance_fields('native_performance_timing', data)['async_capture']['lane_metrics'][0]
        assert row['available'] and row['capture_uncertain_records'] == count
        records.append(data)
    # 21 > captured_records20 is a permitted split-atomic observation, not a
    # reason to clamp it or declare a successful zero-uncertainty measurement.
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
        header=lambda *a, **k: dict(kind='log_header', data=dict(debug_mode=False)), debug_mode=lambda: False) as journal:
        for data in records:
            journal.write('native_performance_timing', data)
    saved = [json.loads(s) for s in next(tmp_path.glob('wpf-*.jsonl')).read_text(encoding='utf-8').splitlines()]
    rows = [r['data']['async_capture']['lane_metrics'][0] for r in saved if r['kind']=='native_performance_timing']
    assert [(r['lane_generation'], r['capture_uncertain_records']) for r in rows] == [(3, 21), (4, 2)]



def test_sampling_diagnostic_keeps_request_and_finite_rejection_without_game_values():
    raw=raw_async()
    raw['sampling']=dict(version=1, plan_available=True, attempts=10, serial='7', request='8',
                         completed_request='6', retry_reason='sampling_native_activity_changed', secret='private')
    value=clean(raw)
    assert value['available'] is True
    assert value['sampling']['request']=='8'
    assert value['sampling']['retry_reason']=='sampling_native_activity_changed'
    assert 'private' not in repr(value)
    raw['sampling']['retry_reason']='C:/private/config'
    assert clean(raw)['available'] is False


def test_sampling_cutoff_summary_distinguishes_waiting_from_ready_without_serving_events():
    raw = raw_async()
    raw['sampling'] = dict(version=1, plan_available=True, attempts=10, serial='7', request='8',
        completed_request='6', retry_reason='sampling_raw_prefix_open', kind='confirm',
        cutoff_pending=True, cutoff_ticket='20', cutoff_ready=False)
    result = clean(raw)
    assert result['available'] is True
    assert result['sampling']['kind'] == 'confirm'
    assert result['sampling']['cutoff_ticket'] == '20'
    assert result['sampling']['cutoff_ready'] is False
    assert result['delivered_event_sequence'] == raw['delivered_event_sequence']
    invalid_ready = deepcopy(raw)
    invalid_ready['sampling']['cutoff_ready'] = True
    assert clean(invalid_ready)['available'] is False
    invalid_future = deepcopy(raw)
    invalid_future['sampling']['cutoff_ticket'] = '21'
    assert clean(invalid_future)['available'] is False
    raw['sampling'].update(cutoff_ready=True, cutoff_ticket='18')
    assert clean(raw)['sampling']['cutoff_ready'] is True
    raw['sampling'].update(cutoff_pending=False, cutoff_ticket=None, cutoff_ready=False)
    assert clean(raw)['sampling']['cutoff_ticket'] is None
    for change in (dict(kind='PRIVATE'), dict(cutoff_pending=1), dict(cutoff_ticket='01'),
                   dict(cutoff_ready=True), dict(cutoff_ticket='18446744073709551616')):
        broken = deepcopy(raw)
        broken['sampling'].update(change)
        assert clean(broken)['available'] is False


def _independent_publication(kind='fresh'):
    raw = raw_async()
    raw.update(closed_ticket=14, queue_epoch=2)
    raw['sampling'] = dict(version=1, plan_available=True, attempts=10, serial='7', request='8',
        completed_request='8', retry_reason='', kind=kind, cutoff_pending=False, cutoff_ticket=None,
        cutoff_ready=False, published_checkpoint=dict(kind=kind, ticket='16', request='8',
            serial='7', mode_epoch=1, queue_epoch=2))
    return raw


@pytest.mark.parametrize('kind', ['fresh', 'confirm'])
def test_independent_publication_preserves_raw_close_and_survives_later_terminal_wait(kind):
    raw = _independent_publication(kind)
    sampling = raw['sampling']
    sampling['published_checkpoint']['private'] = 'PRIVATE'
    for current in (kind, 'terminal'):
        if current == 'terminal':
            sampling.update(kind='terminal', request='9', serial='9', retry_reason='sampling_terminal_not_current')
        result = clean(raw)
        assert result['available'] and clean(result) == result
        assert result['closed_ticket'] == 14 and result['published_ticket'] == 16
        assert result['publication_lag_records'] == 2 and result['delivered_event_sequence'] == 8
        assert result['sampling']['kind'] == current
        assert result['sampling']['published_checkpoint'] == dict(
            kind=kind, ticket='16', request='8', serial='7', mode_epoch=1, queue_epoch=2)
        assert 'PRIVATE' not in repr(result)


@pytest.mark.parametrize('change', [
    lambda x: x.pop('sampling'), lambda x: x['sampling'].pop('published_checkpoint'),
    lambda x: x['sampling'].update(published_checkpoint=None),
    lambda x: x['sampling'].update(plan_available=False), lambda x: x['sampling'].update(completed_request='7'),
    lambda x: x['sampling'].update(kind='terminal'), lambda x: x['sampling'].update(request='6'),
    lambda x: x.update(publication_ready=False), lambda x: x.update(published_mode_epoch=2),
    lambda x: x.update(queue_epoch=3), lambda x: x.pop('queue_epoch'),
    lambda x: x.update(processed_ticket=15, publication_lag_records=0, captured_prefix_lag_records=5),
    lambda x: x.update(closed_ticket=19),
])
def test_unproved_or_mismatched_publication_cannot_relax_raw_close(change):
    raw = _independent_publication()
    change(raw)
    assert clean(raw)['available'] is False


@pytest.mark.parametrize('bad', [dict(kind='terminal'), dict(kind='none'), dict(kind='confirm'),
    dict(ticket='016'), dict(ticket='15'), dict(ticket=16), dict(request='7'), dict(request='0'),
    dict(serial='0'), dict(serial='8'), dict(serial='7'*30), dict(mode_epoch=True), dict(queue_epoch=1)])
def test_independent_checkpoint_must_match_publication_not_only_current_request(bad):
    raw = _independent_publication()
    raw['sampling']['published_checkpoint'].update(bad)
    assert clean(raw)['available'] is False


@pytest.mark.parametrize('kind', ['fresh', 'confirm'])
def test_ready_held_point_can_trail_raw_closure_only_for_an_ordinary_pending_sample(kind):
    raw = raw_async()
    raw.update(queue_epoch=2, closed_ticket=16)
    raw['sampling'] = dict(version=1, plan_available=True, attempts=10, serial='7', request='8',
        completed_request='6', retry_reason='sampling_raw_prefix_open', kind=kind,
        cutoff_pending=True, cutoff_ticket='18', cutoff_ready=True)
    result = clean(raw)
    assert result['available'] and clean(result) == result
    assert result['sampling']['cutoff_ready'] and result['closed_ticket'] == 16
    assert result['published_ticket'] == 16 and result['processed_ticket'] == 18
    for bad in (dict(kind='terminal'), dict(kind='none'), dict(cutoff_ticket='17'),
                dict(plan_available=False), dict(request='6'), dict(attempts=0)):
        changed = deepcopy(raw)
        changed['sampling'].update(bad)
        assert clean(changed)['available'] is False
