"""Test QPC brackets without any live processes or archived input."""
from datetime import datetime, timezone
from pathlib import Path
from runpy import run_path

import pytest


analyze = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ordinary_overlap.py'))['analyze']


def gap(start, end):
    return dict(frequency=1000, end_qpc=end, ticks=end - start,
                end_utc=datetime.fromtimestamp(100000 + end / 1000, timezone.utc).isoformat())


def request(tick, phase='fresh', cost=2, outcome='success'):
    return 'native_hook_request_timing', dict(started_perf_counter=tick / 1000, transport_ms=cost,
                binding_ms=1, op='read' if phase == 'read' else 'mark', sampling=phase, outcome=outcome)


def pair(index, start, before, after, through):
    def mark(ticket, offset):
        pub = dict(version=1, kind='sampling_checkpoint', sequence=through, closed_ticket=str(ticket),
                   sample_request=str(2 * index + offset), sampling_serial=str(2 * index + offset + 100))
        return dict(native_stage_id='ordinary', native_session='12:23:s', native_generation=3, frame=index * 12,
                    native_capture_scope_mode_epoch=4, damage_settlement_scope=1, active=0, source_build='pc',
                    sequence=through, native_publication=pub)
    sample = dict(native_session='12:23:s', session='f:1', frame=index * 12, speed=2,
                  observed_at=100000 + (start + 4)/1000)
    events = dict(sequence=through, before=mark(before, 0), after=mark(after, 1))
    return [request(start), request(start + 6, 'confirm'), request(start + 10, 'read'),
            ('lifecycle_observation', dict(kind='sample', sample=sample, feed='f', generation=1,
                                           sequence=index, events=events))]


def data(*gaps):
    records = pair(1, 1000, 5, 6, 1) + pair(2, 1200, 6, 7, 1) + pair(3, 1400, 26, 27, 3)
    frames = dict(long_frames=gaps, long_count=len(gaps), target_fps=60, coverage='complete', bracketed=True,
                  issues={}, pid=12, process_created_filetime=23, max_utc_error_us=5000)
    seg = dict(samples=3, stage='ordinary', battle='f:1', generation=1, process=(12, 23), frame_times=frames,
               budget=dict(status='insufficient_evidence'))
    budget = dict(run_id='r', build='b', invalid_rows={}, skipped=[], queue_recoveries=[], queue_resets=[],
                  segments=[seg])
    return records, budget


def test_independent_brackets_exclude_edges_and_do_not_upgrade_budget():
    report = analyze(*data(gap(1013, 1199), gap(1180, 1220), gap(901, 1000), gap(1400, 1500)))
    assert report['callback_budget'] == 'insufficient_evidence' and report['sample_pairs'] == 3
    idle, crossing, start, tail = report['gaps']
    assert idle['recorded_requests'] == [] and idle['closed_delta'] == idle['event_delta'] == 0
    assert idle['left']['ticket'] == idle['right']['ticket'] == 6
    assert (crossing['left']['sample'], crossing['right']['sample']) == (1, 3)
    assert (crossing['closed_delta'], crossing['event_delta']) == (20, 2)
    assert crossing['bracket_ms'] > crossing['gap_ms']
    assert [r['op'] for r in crossing['recorded_requests']] == ['fresh', 'confirm', 'read']
    for unavailable in (start, tail):
        assert unavailable['status'] == 'outside_verified_marks'
        assert 'recorded_requests' not in unavailable and 'closed_delta' not in unavailable


def test_exact_endpoints_have_zero_overlap_and_need_strictly_outer_marks():
    row, = analyze(*data(gap(1013, 1200)))['gaps']
    assert row['recorded_requests'] == []
    assert row['left']['phase'] == row['right']['phase'] == 'confirm'
    assert row['closed_delta'] == 1


def test_clips_retry_and_mark_including_binding_to_actual_overlap():
    records, budget = data(gap(1160, 1202))
    records.insert(4, request(1157, cost=6, outcome='retry'))
    retry, fresh = analyze(records, budget)['gaps'][0]['recorded_requests']
    assert retry['outcome'] == 'retry' and fresh['op'] == 'fresh'
    assert retry['overlap_ms'] == pytest.approx(4)
    assert fresh['overlap_ms'] == pytest.approx(2)


@pytest.mark.parametrize('reason', ['wrong clock', 'terminal', 'binding', 'mixed', 'gap', 'fresh',
    'reset', 'process', 'stage', 'target', 'serial', 'queue', 'sequence', 'birth', 'interval', 'phase',
    'request order', 'incomplete', 'duration'])
def test_cannot_infer_no_work_from_damaged_evidence(reason):
    records, budget = data(gap(1180, 1220))
    seg = budget['segments'][0]
    frames = seg['frame_times']
    mark = records[7][1]['events']['before']
    if reason == 'wrong clock':
        frames['long_frames'][0]['end_utc'] = gap(1013, 1200)['end_utc']
    elif reason == 'terminal':
        mark['native_publication']['kind'] = 'terminal'
    elif reason == 'binding':
        records[5][1]['binding_ms'] = False
    elif reason == 'mixed':
        mark['native_generation'] = 5
    elif reason == 'gap':
        records[7][1]['sequence'] = 9
    elif reason == 'fresh':
        records.pop(4)
    elif reason == 'reset':
        mark['native_publication']['closed_ticket'] = '5'
    elif reason == 'process':
        mark['native_session'] = '12:230:s'
    elif reason == 'stage':
        seg['stage'] = 'AutoChess/ordinary'
    elif reason == 'target':
        frames['target_fps'] = 30
    elif reason == 'serial':
        mark['native_publication']['sampling_serial'] = '103'
    elif reason == 'queue':
        budget['queue_resets'].append({})
    elif reason == 'sequence':
        mark['native_publication']['sequence'] += 1
    elif reason == 'birth':
        frames['process_created_filetime'] += 1
    elif reason == 'interval':
        frames['long_frames'][0]['ticks'] = 0
    elif reason == 'phase':
        records[4][1]['sampling'] = 'confirm'
    elif reason == 'request order':
        records[5][1]['started_perf_counter'] = 1.19
    elif reason == 'incomplete':
        frames['coverage'] = 'incomplete'
    elif reason == 'duration':
        records[5][1]['transport_ms'] = float('nan')
    with pytest.raises(ValueError):
        analyze(records, budget)
