"""Independent frame audit should fail closed on lost evidence."""
from datetime import datetime, timedelta, timezone

from pathlib import Path
from runpy import run_path

import pytest


_module = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_frame_times.py'))
audit = _module['audit']


def stamp(n):
    return (datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(seconds=n)).isoformat()


def row(n, offsets=(10, 60, 90), **updates):
    timeline = dict(version=1, trace_id='a', chain_epoch=1, frequency=1000, start_qpc=5000+n*1000,
                    stop_offsets=list(offsets), overflow=False, utc_skew_us=4, clock_span_qpc=1)
    original = dict(source='dxgi_present', pid=42, process_created_filetime=110, status='ok',
                    clock_source='windows_qpc', window_start_utc=stamp(n), window_end_utc=stamp(n+1),
                    observed_at_utc=stamp(n+3), fps=len(offsets), frame_count=len(offsets),
                    duration_ms=1000, present_timeline=timeline, longest_completed_present_us=99)
    original.update(updates)
    return original


def detailed_rows():
    rows = [row(0, [990]), row(1, [30, 47])]
    for r in rows:
        r['present_timeline']['cpu_tick_100ns'] = 10000
    rows[0]['present_timeline']['present_calls'] = [[2, 76, 0, 1, 9, 8, 10, 8]]
    rows[1]['present_timeline']['present_calls'] = [
        [3, 76, 0, 1, 12, 13, 12, 14], [2, 76, 0, 1, 12, 16, 12, 16]]
    return rows


def test_submitter_charges_cross_windows_and_bracketing():
    rows = detailed_rows()
    result = audit(rows, 42, 110, stamp(0), stamp(2))
    s = result['submission']
    assert s['coverage'] == 'complete' and s['threads'] == 1 and s['cpu_tick_ms'] == 1
    assert s['long'] == dict(n=1, before_ms=37, call_ms=3, before_charged_ms=7, call_charged_ms=1)
    assert s['other'] == dict(n=1, before_ms=15, call_ms=2, before_charged_ms=2, call_charged_ms=0)
    assert s['sync_and_flags'] == {'1/0': 2}
    assert s['cpu_issues'] == {}
    cut = audit([row(-1, ()), *rows, row(2, ())], 42, 110, stamp(1), stamp(1.015), bracket=True)
    assert cut['submission']['long'] == s['long'] and cut['submission']['other']['n'] == 0
    assert 'submission' not in audit([row(0)], 42, 110, stamp(0), stamp(1))


@pytest.mark.parametrize('index,value,reason', [
    (1, 18, 'submitter_changed'), (4, None, 'no_charge'), (5, 7, 'counter_regressed'),
    (6, 1900, 'impossible_charge'), (7, True, 'no_charge')])
def test_thread_cpu_unknown_does_not_discard_valid_call_cost(index, value, reason):
    rows = detailed_rows()
    rows[1]['present_timeline']['present_calls'][0][index] = value
    s = audit(rows, 42, 110, stamp(0), stamp(2))['submission']
    assert s['cpu_tick_ms'] is None and s['cpu_issues'][reason] > 0
    assert s['long']['call_ms'] == 3 and s['long']['before_charged_ms'] is None
    assert s['other']['call_charged_ms'] is None


def test_submitter_rounding_allowance_cannot_accumulate_on_every_frame():
    rows = detailed_rows()
    first, last = rows[1]['present_timeline']['present_calls']
    # One millisecond per tick. Each pair by itself is only two ticks over,
    # but the same endpoints cannot account for four extra ticks overall.
    first[4:] = [51, 8, 52, 8]
    last[4:] = [70, 8, 71, 8]
    s = audit(rows, 42, 110, stamp(0), stamp(2))['submission']
    assert s['coverage'] == 'complete' and s['long']['before_ms'] == 37
    assert s['cpu_issues'] == {'impossible_charge': 1}
    assert s['long']['before_charged_ms'] is None


@pytest.mark.parametrize('fault', ['zero', 'timer', 'absent', 'length', 'overlap', 'bool'])
def test_no_false_idle_and_no_frame_loss_from_bad_optional_data(fault):
    rows = detailed_rows()
    d = rows[1]['present_timeline']
    if fault == 'zero':
        for r in rows:
            for c in r['present_timeline']['present_calls']:
                c[4:] = [0]*4
    elif fault == 'timer':
        d['cpu_tick_100ns'] = None
    elif fault == 'absent':
        del d['present_calls']
    elif fault == 'length':
        d['present_calls'].pop()
    elif fault == 'overlap':
        d['present_calls'][0][0] = 41
    else:
        d['present_calls'][0][0] = False
    result = audit(rows, 42, 110, stamp(0), stamp(2))
    assert result['coverage'] == 'complete' and result['long_count'] == 1
    s = result['submission']
    if fault in ('timer', 'zero'):
        assert s['cpu_tick_ms'] is None and s['cpu_issues']
    else:
        assert s['coverage'] == 'incomplete'


def test_frame_audit_separates_call_duration_from_inter_frame_stutter():
    rows = [row(0, (800, 970)), row(1, (10, 26, 42)), row(2, ()), row(3, (150, 200))]
    mixed = [*reversed(rows), row(0, (20,), pid=51), row(1, process_created_filetime=111), rows[2]]
    result = audit(mixed, 42, 110, stamp(0), stamp(4))
    assert result['coverage'] == 'complete'
    assert result['intervals'] == 6 and result['fps_windows'] == 4
    assert result['clock'] == dict(frequency=1000, first_qpc=5000, first_utc=stamp(0), last_qpc=9000)
    assert audit([], 42, 110, stamp(0), stamp(4))['clock'] is None
    assert result['max_ms'] == result['p95_ms'] == result['p99_ms'] == 3150 - 1042
    assert result['zero_present_seconds_max'] == 1
    assert [v['gap_ms'] for v in result['long_frames']] == [170, 40, 2108, 50]
    assert result['longest_long_run'] == 2
    assert result['long_frames'][1]['end_qpc'] == 6010
    # Discard the partial leading and trailing buckets; no cross-phase gap.
    part = audit(mixed, 42, 110, stamp(.25), stamp(3.25))
    assert part['timeline_windows'] == 2 and part['max_ms'] == 16
    assert part['long_count'] == 0


def test_bracketing_includes_only_intersecting_gaps_and_nominal_stops():
    # Neither the long gap before the phase nor the one well after it belongs
    # to this phase. Two gaps overlap the fractional-second edges.
    rows = [row(-1), row(0, (10, 100, 300, 310)), row(1, (5, 15, 25)),
            row(2, (90, 110, 410, 900)), row(3)]
    phase = audit(rows, 42, 110, stamp(.25), stamp(2.25), bracket=True)
    assert phase['coverage'] == 'complete' and phase['bracketed']
    assert phase['frames'] == 7 and phase['intervals'] == 8
    assert phase['timeline_windows'] == 1 and phase['padding_windows'] == 4
    assert [x['gap_ms'] for x in phase['long_frames']] == [200, 695, 1065, 300]
    assert phase['first_offset_ms'] is phase['last_offset_ms'] is None
    assert phase['start_utc'] == stamp(.25) and phase['end_utc'] == stamp(2.25)


def test_join_uncertainty_cannot_hide_a_frame_loss_just_before_start():
    rows = [row(-2), row(-1, (950, 999)), row(0, (0, 999)), row(1, (0, 10, 90)), row(2)]
    result = audit(rows, 42, 110, stamp(0), stamp(1), bracket=True)
    assert result['coverage'] == 'complete' and result['frames'] == 2
    assert [x['gap_ms'] for x in result['long_frames']] == [49, 999]
    assert result['long_count'] == 2
    assert result['longest_long_run'] == 1
    assert audit(rows[1:], 42, 110, stamp(0), stamp(1), bracket=True)['coverage'] == 'incomplete'
    empty = [row(-2, ()), row(-1, ()), *rows[2:]]
    assert 'unbracketed_phase_edges' in audit(empty, 42, 110, stamp(0), stamp(1), bracket=True)['issues']


def test_no_fake_frame_times_from_legacy_or_empty_journals():
    old = row(1)
    del old['present_timeline']
    report = audit([old], 42, 110, stamp(1), stamp(2))
    assert report['fps_windows'] == 1 and report['coverage'] == 'incomplete'
    assert report['issues']['missing_timeline'] == 1
    assert report['p95_ms'] is None and report['long_count'] is None
    assert audit([old], 42, 111, stamp(1), stamp(2))['issues']['no_complete_window'] == 1
    for t in (stamp(1), stamp(2)[:-6]):
        with pytest.raises(ValueError):
            audit([old], 42, 110, stamp(1), t)


@pytest.mark.parametrize('detail,issue', [
    ({'stop_offsets': [10, 10, 100]}, 'invalid_offsets'),
    ({'stop_offsets': [10, 90, 60]}, 'invalid_offsets'),
    ({'stop_offsets': [10, 90, 1000]}, 'invalid_offsets'),
    ({'stop_offsets': [10]}, 'invalid_offsets'),
    ({'overflow': True, 'stop_offsets': None}, 'overflow'),
    ({'frequency': 0}, 'invalid_timeline'),
    ({'utc_skew_us': 5000}, 'clock_uncertain'),
    ({'trace_id': 'b'}, 'clock_or_chain_break'),
    ({'chain_epoch': 2}, 'clock_or_chain_break'),
    ({'start_qpc': 6001}, 'clock_or_chain_break'),
])
def test_coverage_breaks_reset_frame_pairs(detail, issue):
    middle = row(1)
    middle['present_timeline'].update(detail)
    result = audit([row(0), middle, row(2)], 42, 110, stamp(0), stamp(3))
    assert result['coverage'] == 'incomplete' and result['issues'][issue] >= 1
    assert result['max_ms'] == 50


@pytest.mark.parametrize('middle', [
    [], [row(1, status='lost')], [row(1), row(1, (12, 66, 99))],
    [row(1), row(1, status='lost')], [row(1, duration_ms=995)]
])
def test_missing_or_retracted_bucket_never_bridges_neighbors(middle):
    result = audit([row(0), *middle, row(2)], 42, 110, stamp(0), stamp(3))
    assert result['coverage'] == 'incomplete' and result['intervals'] == 4
    assert result['p99_ms'] == 50


def test_edge_offsets_are_censored_and_not_reported_as_completed_intervals():
    result = audit([row(0, (100, 120)), row(1, (980,))], 42, 110, stamp(0), stamp(2))
    assert (result['frames'], result['intervals']) == (3, 2)
    assert (result['first_offset_ms'], result['last_offset_ms']) == (100, 20)
    assert result['long_count'] == 1
    for key in ('version', 'overflow'):
        broken = row(0)
        broken['present_timeline'][key] = True
        assert audit([broken], 42, 110, stamp(0), stamp(1))['coverage'] == 'incomplete'


def test_reported_fps_can_hide_one_long_frame():
    offsets = [i*16 for i in range(60)]
    offsets[18:]=[v+41 for v in offsets[18:]]
    result = audit([row(1, offsets)], 42, 110, stamp(1), stamp(2))
    assert result['fps_min'] == 60 and result['long_count'] == 1 and result['max_ms'] == 57
