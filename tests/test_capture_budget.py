"""Owned cumulative counters and real journal shapes. No live process required."""
from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location(
    'audit_capture_budget', Path(__file__).resolve().parents[1] / 'tools/audit_capture_budget.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
INSTANCE = dict(pid=123, process_created_filetime=456)
STAGE = 'owned'
HZ = 1000000


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def point(t, *, volume=128, draws=1, ticks=100, second=False):
    lane = dict(available=True, lane=0, lane_generation=1, thread_id=42, thread_birth='77',
                counter_snapshot_consistent=True, captured_records=volume * t, consumed_records=volume * t,
                captured_bytes=volume * t * 10, consumed_bytes=volume * t * 10, capture_uncertain_records=0)
    cell = dict(available=True, lane=0, lane_generation=1, thread_id=42, thread_birth='77',
                hook='Entity.ApplyModifier', edge='entry', hook_id=1, sample_count=draws * t,
                sample_sum_qpc=ticks * t, sample_native_reads=t * 40 * draws,
                sample_enqueued_bytes=draws * t * 100, sample_drops=0)
    timer = dict(available=True, enabled=True, selection=audit.SELECTION, scope=audit.SCOPE,
                 includes_original_function=False, sample_sums_are_not_extrapolated=True,
                 qpc_frequency=HZ, samples=[cell])
    capture = dict(**INSTANCE, available=True, queue_epoch=1, failure_code=0, queue_age_qpc_frequency=HZ,
                   lane_metrics=[lane], callback_timing=timer, captured_prefix_lag_records=2,
                   processed_ticket=t*volume, published_ticket=t*volume-1)
    if second:
        capture['lane_metrics'].append(dict(lane, lane=1, thread_id=43, captured_records=t*100,
                                            consumed_records=t*100))
        timer['samples'].append(dict(cell, lane=1, thread_id=43, sample_count=t*2, sample_sum_qpc=640*t))
    return t, dict(utc=utc(t), async_capture=capture, queue_dropped=0)


def test_disjoint_system_read_delta_never_changes_budget_or_picks_the_peak():
    rows = [point(t, second=True) for t in range(10, 17)]
    base = audit.measure(rows, 10, 16)
    for t, row in rows:
        timing = row['async_capture']['callback_timing']
        data = [dict({k: cell[k] for k in ('lane', 'lane_generation', 'thread_id', 'thread_birth',
                                          'hook_id', 'hook', 'edge')},
                     callback_count=t, read_count=t*5, read_qpc=t*7, snapshot_qpc=t*10)
                for cell in timing['samples']]
        timing['system_reads'] = dict(version=1, selection='xorshift_disjoint_1_in_64', samples=data)
    result = audit.measure(rows, 10, 16)
    for period in ('whole', 'peak'):
        [cost] = result[period].pop('instrumented_system_reads')
        n = result[period]['seconds'] * 2
        assert cost == dict(hook='Entity.ApplyModifier', edge='entry', start=10, end=result[period]['end'],
                            snapshots=n, system_reads=5*n,
                            reads_per_snapshot=5, read_us=7*n, snapshot_us=10*n,
                            instrumented_read_fraction=.7)
    assert result == base
    fresh = deepcopy(rows)
    for _, row in fresh[:2]:
        del row['async_capture']['callback_timing']['system_reads']
    result = audit.measure(fresh, 10, 16)
    [suffix] = result['whole']['instrumented_system_reads']
    assert (suffix['start'], suffix['end'], suffix['snapshots']) == (12, 16, 8)
    assert result['whole']['ms_s'] == base['whole']['ms_s']
    for bad in ({'lane_generation': 2}, {'thread_birth': '88'}, {'hook': 'other'}, {'hook_id': True},
                {'read_count': 54}, {'read_qpc': 90}, {'callback_count': 11}, {'read_count': None}):
        copy = deepcopy(rows)
        copy[2][1]['async_capture']['callback_timing']['system_reads']['samples'][0].update(bad)
        assert audit.measure(copy, 10, 16) == base
    for bad in (None, {}, {'samples': []}):
        rows[2][1]['async_capture']['callback_timing']['system_reads'] = bad
        assert audit.measure(rows, 10, 16) == base


@pytest.mark.parametrize('selection', [audit.SELECTION, audit.BLOCK_SELECTION])
def test_query_only_draws_have_their_own_subtotal_and_cannot_change_the_gate(selection):
    rows = [point(t, second=True) for t in range(10, 17)]
    for _, row in rows:
        row['async_capture']['callback_timing']['selection'] = selection
    base = audit.measure(rows, 10, 16)
    for t, row in rows:
        timing = row['async_capture']['callback_timing']
        samples = [dict({k: cell[k] for k in ('lane', 'lane_generation', 'thread_id', 'thread_birth',
                                            'hook_id', 'hook', 'edge')},
                        callback_count=t, read_count=0, read_qpc=0, snapshot_qpc=t*10,
                        query_count=t, query_pages=4*t, query_accepted=3*t, query_qpc=2*t)
                   for cell in timing['samples']]
        timing['system_reads'] = dict(version=2, selection=audit.SYSTEM_SELECTION[selection], samples=samples)
    mixed = deepcopy(rows)
    change = mixed[3][1]['async_capture']['callback_timing']
    other = audit.SELECTION if selection == audit.BLOCK_SELECTION else audit.BLOCK_SELECTION
    change['system_reads']['selection'] = audit.SYSTEM_SELECTION[other]
    assert audit.measure(mixed, 10, 16) == base
    change['selection'] = other
    with pytest.raises(ValueError, match='sampling_method_changed'):
        audit.measure(mixed, 10, 16)
    assert base.get('selection', audit.SELECTION) == selection
    result = audit.measure(rows, 10, 16)
    for period in ('whole', 'peak'):
        [cost] = result[period].pop('instrumented_system_reads')
        n = result[period]['seconds'] * 2
        assert cost['system_reads'] == 0 and cost['instrumented_read_fraction'] == 0
        assert cost['instrumented_system_fraction'] == .2 and cost['query_us'] == n*2
        assert (cost['queries'], cost['requested_pages'], cost['eligible_pages']) == (n, 4*n, 3*n)
    assert result == base
    for bad in ({'query_qpc': 33}, {'read_qpc': 1}, {'query_count': 13}, {'query_count': 11},
                {'query_pages': 45}, {'query_pages': 80}, {'query_pages': 96}, {'query_accepted': 38}, {'query_pages': False}):
        copy = deepcopy(rows)
        copy[2][1]['async_capture']['callback_timing']['system_reads']['samples'][0].update(bad)
        assert audit.measure(copy, 10, 16) == base
    rows[2][1]['async_capture']['callback_timing']['system_reads']['version'] = 1
    assert audit.measure(rows, 10, 16) == base


def test_exact_publication_subtotal_replaces_only_the_sampled_overlap():
    rows = [point(t, second=True) for t in range(10, 17)]
    for t, row in rows:
        a, b = row['async_capture']['lane_metrics']
        a['publication_snapshots'] = dict(count=t, total_qpc=t*80, draws=t, draw_qpc=t*80)
        b['publication_snapshots'] = dict(count=t, total_qpc=t*90, draws=0, draw_qpc=0)
    result = audit.measure(rows, 10, 16)
    assert result['status'] == 'over_budget'
    for window in (result['whole'], result['peak']):
        assert window['ms_s'] == pytest.approx(44.8)
        cost = window['publication_snapshots']
        assert cost['exact_ms_s'] == pytest.approx(.17)
        assert cost['sampled_ms_s'] == pytest.approx(10.24)
        assert cost['adjusted_ms_s'] == pytest.approx(34.73)
    lane = rows[2][1]['async_capture']['lane_metrics'][0]
    for bad in (None, {}, dict(count=0, total_qpc=0, draws=0, draw_qpc=0)):
        lane['publication_snapshots'] = bad
        assert 'publication_snapshots' not in audit.measure(rows, 10, 16)['whole']


def test_volume_calibration_precedes_lane_sum_and_cumulative_differences():
    rows = [point(t, second=True) for t in range(10, 17)]
    result = audit.measure(rows, 10, 16)
    assert result['status'] == 'over_budget'
    # 128 * 0.1 + 100 * 0.32, a pooled estimator would incorrectly say 56.24
    assert result['whole']['ms_s'] == pytest.approx(44.8)
    assert result['whole']['check_128_ms_s'] == pytest.approx(94.72)
    assert result['whole']['samples'] == 18
    assert result['whole']['records'] == 1368
    assert result['windows'] == 2
    assert result['peak']['seconds'] == 5


def test_peak_breakdown_preserves_per_lane_weights_and_the_original_cut():
    rows = [point(t, second=True) for t in range(10, 18)]
    for t, row in rows:
        timer = row['async_capture']['callback_timing']
        timer['samples'][1].update(hook='Unit.OnTakeDamage', edge='leave', hook_id=2)
        if t == 17:
            timer['samples'][0]['sample_sum_qpc'] += 500
    result = audit.measure(rows, 10, 17)
    assert (result['peak']['start'], result['peak']['end']) == (12, 17)
    for period in ('whole', 'peak'):
        stats = result[period]
        opening, closing = stats['sampled_edges']
        assert opening['estimated_records_s'] == pytest.approx(128)
        assert closing['estimated_records_s'] == pytest.approx(100)
        assert (closing['hook'], closing['edge']) == ('Unit.OnTakeDamage', 'leave')
        assert closing['ms_s'] == pytest.approx(32)
        assert opening['ms_s'] + closing['ms_s'] == pytest.approx(stats['ms_s'])
    assert result['peak']['sampled_edges'][0]['ms_s'] == pytest.approx(25.6)


def test_short_spike_exceeds_five_second_budget_under_mean_limit():
    rows = [point(t, volume=100, ticks=1) for t in range(21)]
    for t, d in rows:
        d['async_capture']['callback_timing']['samples'][0]['sample_sum_qpc'] += 2800 if t >= 7 else 0
    result = audit.measure(rows, 0, 20)
    assert result['whole']['ms_s'] == pytest.approx(14.1)
    assert result['peak']['ms_s'] == pytest.approx(56.1)
    assert result['status'] == 'over_budget'


def test_threshold_inclusive_with_first_snapshot_at_least_five_seconds_away():
    rows = [point(t, volume=100, ticks=200) for t in [0, 2, 4, 6]]
    result = audit.measure(rows, 0, 6)
    assert result['status'] == 'within_budget'
    assert result['peak']['seconds'] == 6


def test_no_draws_in_active_interval_is_not_free_work():
    rows = [point(t, volume=1, draws=0, ticks=0) for t in range(6)]
    with pytest.raises(ValueError, match='missing_draws'):
        audit.measure(rows, 0, 5)
    last = point(6, volume=1, draws=1, ticks=1)
    last[1]['async_capture']['callback_timing']['samples'][0].update(
        sample_count=1, sample_native_reads=40, sample_enqueued_bytes=100)
    rows.append(last)
    result = audit.measure(rows, 0, 6)
    assert result['status'] == 'insufficient_evidence'
    assert result['extended_windows'] == result['missing_draw_windows'] == 1
    assert result['whole']['ms_s'] > 0


@pytest.mark.parametrize('fault', ['pid', 'birth', 'queue', 'thread_birth', 'generation', 'disappear',
                                  'drop', 'counter', 'reset', 'clock_gap', 'sample_loss', 'zero_freq',
                                  'capture_failure', 'disabled', 'repeated_cell', 'stale_identity'])
def test_guard_against_mid_segment_discontinuity(fault):
    rows = [point(t) for t in range(7)]
    raw = rows[3][1]
    a = raw['async_capture']
    timing = a['callback_timing']
    lane, = a['lane_metrics']
    cell, = timing['samples']
    if fault == 'pid':
        a['pid'] += 1
    elif fault == 'birth':
        a['process_created_filetime'] += 1
    elif fault == 'queue':
        a['queue_epoch'] += 1
    elif fault == 'thread_birth':
        lane['thread_birth'] = cell['thread_birth'] = '9999'
    elif fault == 'generation':
        lane['lane_generation'] = cell['lane_generation'] = 42
    elif fault == 'disappear':
        timing['samples'].clear()
    elif fault == 'drop':
        raw['queue_dropped'] = 1
    elif fault == 'counter':
        lane['counter_snapshot_consistent'] = False
    elif fault == 'reset':
        cell['sample_sum_qpc'] = 0
    elif fault == 'clock_gap':
        del rows[2:5]
    elif fault == 'sample_loss':
        cell['sample_drops'] = 1
    elif fault == 'zero_freq':
        timing['qpc_frequency'] = 0
    elif fault == 'capture_failure':
        a['failure_code'] = 4
    elif fault == 'disabled':
        timing['enabled'] = False
    elif fault == 'repeated_cell':
        timing['samples'].append(deepcopy(cell))
    else:
        cell['thread_id'] = 203
    with pytest.raises(ValueError):
        audit.measure(rows, 0, 6)


def journal(root, records, *, part=1, run='desk', head='abc', fps=False):
    source, folder = ('game_fps', 'performance/fps') if fps else ('desktop_capture', 'captures')
    path = root / folder / f'wpf-{run}-part-{part:06}.jsonl'
    path.parent.mkdir(exist_ok=True, parents=True)
    header = dict(source=source, desktop_run_id=run, build=dict(head=head))
    text = ''.join(json.dumps(dict(kind=k, data=d)) + '\n' for k, d in [('log_header', header), *records])
    path.write_text(text, encoding='utf8')
    return path


def combat(profile=(7, None)):
    for t in range(7):
        guard = dict(process_instance_before=[123, 456], process_instance_after=[123, 456],
                     before=dict(stage_id=STAGE))
        sample = dict(session='feed:1', game_time=t, observed_at=t, native_window_guard=guard,
                      autochess_context=dict(round=15, phase=6))
        drain = dict(partial_damage_version=profile[0], atomic_hp_settlement_version=profile[1])
        yield 'lifecycle_observation', dict(kind='sample', feed='feed', sequence=t+1,
                                            generation=1, sample=sample, events=dict(drain=drain))
        yield 'native_performance_timing', point(t)[1]


@pytest.mark.parametrize('profile', [(7, None), (8, 5), (8, 6), (8, 7), (8, 8)])
def test_raw_journals_join_recovered_parts_and_complete_actual_windows(tmp_path, profile):
    records = list(combat(profile))
    journal(tmp_path / 'extra', records[:6])
    records.extend([('capture_health', dict(utc=utc(5), phase='stale', generation=1)),
                    ('capture_health', dict(utc=utc(6), phase='recovered', generation=1, gap_ms=2710)),
                    ('archive_ready', dict(battle_id='feed:1', event_status='finished')),
                    ('history_saved', dict(battle_id='feed:1', written=True))])
    journal(tmp_path, records[6:], part=2)
    frames = [dict(**INSTANCE, status='ok', fps=v, frame_count=v, duration_ms=1000,
                   source='dxgi_present', window_start_utc=utc(i), window_end_utc=utc(i+1),
                   observed_at_utc=utc(38+i)) for i, v in enumerate([59, 29, 31, 41, 56, 55])]
    frames += [frames[2], dict(frames[1], pid=124, fps=0, frame_count=0)]
    journal(tmp_path, [('game_fps', frame) for frame in frames], fps=True)
    assert audit.main([str(tmp_path), '--supplement', str(tmp_path / 'extra'),
                       '--output', str(tmp_path / 'out.json')]) == 0
    report = json.loads((tmp_path / 'out.json').read_bytes())
    assert report['requires_independent_review'] and not report['warnings']
    segment, = report['segments']
    assert segment['budget']['status'] == 'within_budget'
    assert (segment['version'], segment['capability']) == profile
    assert segment['queue']['max_pending'] == 2 and segment['queue']['max_unpublished'] == 1
    assert segment['fps'] == dict(complete_seconds=6, continuous=True, median=48, minimum=29,
                                  below_45=3, below_30=1, longest_below_45=3)
    assert segment['health']['reported_excess_ms'] == 710
    assert segment['review'] == ['low_fps_review', 'freshness_review']


def present_rows(first=-2, end=8):
    for t in range(first, end):
        # One long frame within [2,3), one crossing from [3,4) into [4,5).
        omitted = {2: {15, 16, 17}, 4: {0, 1}}.get(t, set())
        offsets = [round(i * 1000 / 60) for i in range(60) if i not in omitted]
        yield dict(**INSTANCE, source='dxgi_present', status='ok', clock_source='windows_qpc',
                   window_start_utc=utc(t), window_end_utc=utc(t + 1), duration_ms=1000,
                   fps=len(offsets), frame_count=len(offsets), observed_at_utc=utc(t + 3),
                   present_timeline=dict(version=1, overflow=False, trace_id='owned', chain_epoch=1,
                                         start_qpc=10000 + 1000*t, frequency=1000, stop_offsets=offsets,
                                         utc_skew_us=7, clock_span_qpc=1))


def test_optional_present_alignment_preserves_counter_audit_and_excludes_boundary_gaps(tmp_path):
    records = list(combat())
    for kind, row in records:
        if kind == 'native_performance_timing' and audit._utc(row['utc']) >= 3:
            row['async_capture']['callback_timing']['samples'][0]['sample_sum_qpc'] += 50
    journal(tmp_path, records)
    frames = list(present_rows())
    frames.append(dict(frames[4], process_created_filetime=457, present_timeline=None))
    journal(tmp_path, [('game_fps', frame) for frame in frames], fps=True)
    legacy, = audit.audit(tmp_path)['segments']
    assert 'frame_times' not in legacy
    report = audit.audit(tmp_path, frame_target_fps=60)
    segment, = report['segments']
    assert segment['budget'] == legacy['budget'] and segment['review'] == legacy['review']
    assert segment['frame_times']['coverage'] == 'complete'
    assert segment['frame_times']['long_count'] == 2
    alignment = segment['frame_alignment']
    assert alignment['status'] == 'descriptive_only'
    assert alignment['buckets'][2]['long_intervals'] == [0]
    assert alignment['buckets'][3]['touches_boundary'] == alignment['buckets'][4]['touches_boundary'] == [1]
    assert alignment['with_long_intervals'] == dict(windows=1, median_ms_s=pytest.approx(19.2))
    assert alignment['without_long_intervals'] == dict(windows=3, median_ms_s=pytest.approx(12.8))
    assert not alignment['outside_indices']


@pytest.mark.parametrize('failure', ['legacy', 'missing', 'conflict', 'unlocated', 'truncated', 'counter_reset'])
def test_incomplete_evidence_never_constructs_a_smooth_control(tmp_path, failure):
    records = list(combat())
    if failure == 'counter_reset':
        records[-1][1]['async_capture']['queue_epoch'] += 1
    journal(tmp_path, records)
    frames = list(present_rows())
    if failure == 'legacy':
        for row in frames:
            row.pop('present_timeline')
    elif failure == 'missing':
        frames.pop(3)
    elif failure == 'conflict':
        frames.append(dict(frames[2], present_timeline=dict(frames[2]['present_timeline'], trace_id='other')))
    elif failure == 'unlocated':
        frames.append(dict(**INSTANCE, source='dxgi_present', status='lost', observed_at_utc=utc(6)))
    path = journal(tmp_path, [('game_fps', frame) for frame in frames], fps=True)
    if failure == 'truncated':
        with path.open('ab') as stream:
            stream.write(b'{"kind":')
    result, = audit.audit(tmp_path, frame_target_fps=60)['segments']
    if failure != 'counter_reset':
        assert result['frame_times']['coverage'] == 'incomplete'
    assert result['frame_alignment'] == {'status': 'insufficient_evidence'}


def test_between_observations_is_separate_and_never_crosses_a_process_restart():
    logs = audit._Run()
    logs.frame_rows = list(present_rows())
    def segment(start, end, birth, generation):
        return dict(start=start, end=end, process=(123, birth), generation=generation,
                    budget={'status': 'insufficient_evidence'})
    segments = [segment(0, 1, 456, 1), segment(5, 6, 457, 3), segment(3, 4, 456, 2)]
    result = audit._present_report(logs, segments, 60, [])
    gap, = result['between_observations']
    assert (gap['previous_generation'], gap['next_generation']) == (1, 2)
    assert (gap['start'], gap['end']) == (1, 3)
    assert gap['frame_times']['long_count'] == 1
    assert segments[1]['frame_times']['coverage'] == 'incomplete'


def test_wrong_run_or_build_or_conflicting_duplicate_cannot_join(tmp_path):
    journal(tmp_path, combat())
    journal(tmp_path, combat(), run='other')
    with pytest.raises(ValueError, match='run-id'):
        audit.audit(tmp_path)
    journal(tmp_path / 'duplicate', list(combat())[:-1])
    with pytest.raises(ValueError, match='conflicting copies'):
        audit.audit(tmp_path, [tmp_path / 'duplicate'], 'desk')
    journal(tmp_path, [], head='different', fps=True)
    with pytest.raises(ValueError, match='mixed_or_missing_build'):
        audit.audit(tmp_path, run_id='desk')


@pytest.mark.parametrize('field,reason', [('lane_metrics', 'invalid_lane_row'),
                                          ('samples', 'invalid_sample_row')])
def test_sanitized_placeholder_is_a_missing_row_not_a_missing_birth(tmp_path, field, reason):
    records = list(combat((8, 5)))
    capture = records[7][1]['async_capture']
    rows = capture[field] if field == 'lane_metrics' else capture['callback_timing'][field]
    rows.append(dict(available=False, reason=reason))
    journal(tmp_path, records)
    segment, = audit.audit(tmp_path)['segments']
    assert segment['budget'] == dict(status='insufficient_evidence', reason=reason)


def test_recovery_reply_blocks_budget_even_when_periodic_counters_are_clean(tmp_path):
    data = dict(**INSTANCE, utc=utc(3), queue_epoch=1, queue_recovery_code=4)
    records = list(combat()) + [('native_source_diagnostics', data),
                                ('native_source_diagnostics_checkpoint', data),
                                ('native_source_diagnostics', dict(data, process_created_filetime=457,
                                                                   queue_recovery_code=10))]
    journal(tmp_path, records)
    report = audit.audit(tmp_path)
    assert len(report['queue_recoveries']) == 2
    assert report['warnings']
    segment, = report['segments']
    assert segment['queue']['recovery_codes'] == [4]
    assert segment['budget'] == dict(status='insufficient_evidence', reason='queue_recovery')


@pytest.mark.parametrize('key', ['opening_queue_gap', 'queue_gap'])
def test_reset_between_combat_samples_retains_gap_without_misattributing_cause(tmp_path, key):
    gap = dict(after=130973, through=147362)
    before, after = ('feed', 'next') if key == 'queue_gap' else ('prior', 'feed')
    boundary = dict(reason='native_event_queue_reset', previous_feed=before, feed=after,
                    queue_reset=dict(version=1, generation=3, sequence=147362), queue_gap=gap)
    report_time = 30 if key == 'queue_gap' else -30
    recovery = dict(**INSTANCE, utc=utc(report_time), queue_epoch=2, queue_recovery_code=10)
    reset = [('native_source_diagnostics_checkpoint', recovery), ('event_capture_segment', boundary)]
    records = list(combat()) + reset if key == 'queue_gap' else reset + list(combat())
    records.append(('archive_ready', dict(battle_id='feed:1', event_status='gap',
                                          metadata=dict(capture_segment={key: gap}))))
    journal(tmp_path, records)
    report = audit.audit(tmp_path)
    recovery, = report['queue_recoveries']
    assert recovery['queue_recovery_code'] == 10 and recovery['queue_epoch'] == 2
    receipt, = report['queue_resets']
    assert receipt['previous_feed'] == before and receipt['feed'] == after
    assert receipt['queue_gap'] == dict(gap, missing_sequences=16389)
    segment, = report['segments']
    assert segment['queue']['recovery_codes'] == []
    assert segment['queue'][key] == receipt['queue_gap']
    assert 'queue_reset' in segment['review']
    assert segment['budget']['status'] == 'insufficient_evidence'


def test_incomplete_recording_cannot_pass_on_quiet_segments(tmp_path):
    records = list(combat())
    records.pop(4)
    journal(tmp_path, records)
    segment, = audit.audit(tmp_path)['segments']
    assert segment['budget']['status'] == 'insufficient_evidence'
    assert 'discontinuous_lifecycle' in segment['review']
    assert 'fps_incomplete' in segment['review']
    assert 'archive_incomplete' in segment['review']


@pytest.mark.parametrize('changed', [7, 8., 9, True, None])
def test_ledger_only_timing_requires_the_exact_same_profile(tmp_path, changed):
    records = list(combat((8, 8)))
    records[6][1]['events']['drain']['atomic_hp_settlement_version'] = changed
    journal(tmp_path, records)
    segment, = audit.audit(tmp_path)['segments']
    assert segment['budget']['reason'] == 'mixed_or_unverified_profile'


def test_wrong_profile_and_unsupported_log_content_fail_closed(tmp_path):
    records = list(combat((8, 5)))
    records[6][1]['events']['drain']['atomic_hp_settlement_version'] = 6
    journal(tmp_path, records)
    segment, = audit.audit(tmp_path)['segments']
    assert segment['budget']['reason'] == 'mixed_or_unverified_profile'
    path = journal(tmp_path, combat())
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b''.join(lines[:6] + [b'{invalid}\n'] + lines[6:]))
    report = audit.audit(tmp_path)
    assert report['invalid_rows'] == {path.name: 1}
    assert report['segments'][0]['budget']['reason'] == 'invalid_capture_rows'


def test_ui_detail_matches_only_same_desktop_run(tmp_path):
    journal(tmp_path, combat())
    rows = [dict(source='wpf', utc='1970-01-01T00:00:01.9999234+00:00', qpc_frequency=HZ,
                 desktop_run_id=run, phases=[dict(phase='ApplyState', max_ticks=ticks)])
            for run, ticks in [('desk', 1520), ('other', 123000)]]
    (tmp_path / 'wpf-performance.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf8')
    segment, = audit.audit(tmp_path)['segments']
    assert segment['auxiliary']['phase_peaks_ms'] == {'wpf.ApplyState': 1.52}


def test_flat_freeze_matches_ordinary_contact_and_actual_terminal_without_timing(tmp_path):
    records = []
    for kind, data in combat((8, 5)):
        if kind != 'lifecycle_observation':
            continue
        sample = data['sample']
        del sample['autochess_context']
        sample['sum_damage'] = 20 if sample['game_time'] >= 2 else 0
        records.append((kind, data))
    last = deepcopy(records[-1][1])
    last['kind'] = 'terminal'
    last['sample']['observed_at'] = 7
    records.append(('lifecycle_observation', last))
    capture = journal(tmp_path / 'nested', records)
    capture.rename(tmp_path / 'wpf-capture-part-000001.jsonl')
    fps = journal(tmp_path / 'nested', [
        ('game_fps', dict(**INSTANCE, status='ok', fps=v, frame_count=v, duration_ms=1000,
                          source='dxgi_present', window_start_utc=utc(i), window_end_utc=utc(i+1)))
        for i, v in enumerate([49, 42, 59, 60, 60, 60, 60])], fps=True)
    fps.rename(tmp_path / 'wpf-fps-part-000001.jsonl')
    segment, = audit.audit(tmp_path)['segments']
    assert segment['contact_to_terminal_fps']['minimum'] == 59
    assert segment['contact_to_terminal_fps']['complete_seconds'] == 5
    assert segment['fps']['minimum'] == 42
    assert segment['budget'] == dict(status='insufficient_evidence', reason='missing_timing')
