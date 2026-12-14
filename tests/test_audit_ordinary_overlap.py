"""Test QPC brackets without any live processes or archived input."""
import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest


tool = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ordinary_overlap.py'))
analyze = tool['analyze']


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
    frames['clock'] = dict(frequency=1000, first_qpc=500, last_qpc=3500,
                           first_utc=datetime.fromtimestamp(100000.5, timezone.utc).isoformat())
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


def ui(end, *pairs, omitted=0):
    durations = [b-a for a, b in pairs]
    return dict(source='wpf', desktop_run_id='r', pid=123, qpc_frequency=1000, qpc=end,
                emission_failures=0, window_ticks=1000, schema=1,
                phases=([dict(phase='ApplyState', calls=len(pairs) + omitted, ticks=sum(durations) + omitted,
                              max_ticks=max(durations))] if pairs else []),
                apply_state=dict(version=1, pairs_qpc=[k for pair in pairs for k in pair], omitted=omitted))


def ui_report(path, rows, *gaps, alter=False, span=None):
    _, budget = data(*gaps)
    file = path / 'wpf-performance.jsonl'
    if rows is not None:
        file.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf8')
        budget['sha256'] = {file.name: sha256(file.read_bytes()).hexdigest()}
        if alter:
            file.write_text(file.read_text(encoding='utf8') + '{}\n', encoding='utf8')
    else:
        budget['sha256'] = {}
    return tool['_desktop_report'](path, budget, span)


def test_apply_pairs_use_only_real_intersections_and_clip_across_windows(tmp_path):
    rows = [dict(kind='log_header'), dict(ui(1200), desktop_run_id='other'), ui(1500, (1100, 1150)),
            ui(2500, (1200, 1600), (1600, 1750), (2010, 2020))]
    report = ui_report(tmp_path, rows, gap(1150, 1200), gap(1490, 1610), gap(1900, 2000))
    assert (report['status'], report['pid'], report['recorded'], report['run_maximum_ms']) == ('observed', 123, 4, 400)
    before, cross, after = report['gaps']
    assert before['apply_state'] == after['apply_state'] == []
    assert cross['apply_state'] == [dict(begin_qpc=1200, end_qpc=1600, overlap_ms=110),
                                    dict(begin_qpc=1600, end_qpc=1750, overlap_ms=10)]


def test_legacy_missing_incomplete_and_modified_desktop_inputs_are_not_negatives(tmp_path):
    old = ui(2000)
    del old['apply_state']
    assert ui_report(tmp_path, None)['status'] == 'missing'
    assert ui_report(tmp_path, [old]) == dict(status='legacy')
    assert ui_report(tmp_path, [ui(2000)], alter=True) == dict(status='invalid')
    assert ui_report(tmp_path, [ui(2000)], gap(900, 1050))['status'] == 'incomplete'
    assert ui_report(tmp_path, [ui(2000), ui(3100)])['status'] == 'incomplete'
    assert ui_report(tmp_path, [dict(ui(2000), emission_failures=1)])['status'] == 'incomplete'
    pairs = [(1200+i*10, 1205+i*10) for i in range(16)]
    assert ui_report(tmp_path, [ui(2000, *pairs, omitted=2)], gap(1100, 1400)) == dict(
        status='incomplete', recorded=16, omitted=2)
    assert ui_report(tmp_path, [ui(2000, *pairs)])['status'] == 'observed'
    assert ui_report(tmp_path, [ui(2000)])['run_maximum_ms'] is None


@pytest.mark.parametrize('problem', ['pid', 'frequency', 'frame_clock', 'regress', 'zero', 'reversed',
                                     'too_many', 'negative', 'shape', 'omitted', 'schema', 'version',
                                     'changed', 'phase', 'duplicate', 'overlap', 'invalid_timestamp',
                                     'calls', 'sum', 'peak', 'stale', 'future'])
def test_desktop_timing_does_not_invent_alignment(tmp_path, problem):
    a, b = ui(2000), ui(3000, (2400, 2411))
    record = b['apply_state']
    if problem == 'pid':
        b['pid'] += 1
    elif problem == 'frequency':
        b['qpc_frequency'] += 1
    elif problem == 'frame_clock':
        a['qpc_frequency'] = b['qpc_frequency'] = 999
    elif problem == 'regress':
        b['qpc'] = 1900
    elif problem == 'zero':
        b = ui(3000, (0, 2411))
    elif problem == 'reversed':
        record['pairs_qpc'].reverse()
    elif problem == 'too_many':
        b = ui(3000, *((2300+i, 2301+i) for i in range(17)))
    elif problem == 'negative':
        record['omitted'] = -1
    elif problem == 'shape':
        record['pairs_qpc'].pop()
    elif problem == 'omitted':
        record['omitted'] = 1
    elif problem == 'schema':
        b['schema'] = True
    elif problem == 'version':
        record['version'] = 2
    elif problem == 'changed':
        del a['apply_state']
    elif problem == 'phase':
        b['phases'] = []
    elif problem == 'duplicate':
        b['phases'] *= 2
    elif problem == 'overlap':
        b = ui(3000, (2100, 2401), (2400, 2499))
    elif problem == 'invalid_timestamp':
        record['pairs_qpc'][1] = 2411.0
    elif problem in ('calls', 'sum', 'peak'):
        b['phases'][0][dict(calls='calls', sum='ticks', peak='max_ticks')[problem]] += 1
    elif problem == 'stale':
        b = ui(3000, (1400, 1401))
    else:
        b = ui(3000, (2300, 3001))
    assert ui_report(tmp_path, [a, b], gap(2350, 2450)) == dict(status='invalid')


def test_sample_clock_uses_both_edges_even_without_a_long_frame():
    records, budget = data()
    span = analyze(records, budget)['sample_span_seconds']
    assert [round(seconds * 1000) for seconds in span] == [1000, 1409]
    records[-1][1]['sample']['observed_at'] += .02
    with pytest.raises(ValueError, match='clock mismatch'):
        analyze(records, budget)
    records, budget = data()
    clock = budget['segments'][0]['frame_times']['clock']
    clock['last_qpc'] = 1408
    assert analyze(records, budget)['sample_span_seconds'] is None


def status(end, before, after, *changes, omitted=0, apply=True):
    row = ui(end, *((end - 900, end - 890),) if apply else ())
    row['stale_status'] = dict(version=1, before=before, after=after, changes_qpc=list(changes), omitted=omitted)
    return row


def test_label_changes_keep_causes_and_same_tick_recovery(tmp_path):
    rows = [status(2000, 0, 2, 1050, 1, 1400, 2),
            status(3000, 2, 1, 2000, 3, 2030, 1, 2080, 4, 2080, 1)]
    x = ui_report(tmp_path, rows, span=[1.1, 2.3])['stale_status']
    assert x == dict(status='observed', begin_qpc=1100, end_qpc=2300, episodes=[
        dict(begin_qpc=1400, end_qpc=2030, causes=['snapshot', 'response_timeout'],
             duration_ms=630, clipped_left=False, clipped_right=False),
        dict(begin_qpc=2080, end_qpc=2080, causes=['update_error'],
             duration_ms=0, clipped_left=False, clipped_right=False)])
    assert ui_report(tmp_path, rows, span=[1.05, 1.39])['stale_status']['episodes'] == []


def test_status_carry_and_clipped_edges(tmp_path):
    rows = [status(2000, 2, 2), status(3000, 2, 2)]
    x = ui_report(tmp_path, rows, span=[1.25, 2.2])['stale_status']
    assert x['episodes'] == [dict(begin_qpc=1250, end_qpc=2200, causes=['snapshot'], duration_ms=950,
                                  clipped_left=True, clipped_right=True)]
    rows[0] = status(2000, 0, 2, 1250, 2)
    assert not ui_report(tmp_path, rows, span=[1.25, 2.2])['stale_status']['episodes'][0]['clipped_left']
    rows[0] = status(2000, 1, 2, 1249, 2)
    assert ui_report(tmp_path, rows, span=[1.25, 2.2])['stale_status']['episodes'][0]['clipped_left']


def test_incomplete_status_cannot_certify_zero(tmp_path):
    assert ui_report(tmp_path, [ui(2000)])['stale_status'] == dict(status='legacy')
    valid = status(2000, 1, 1)
    assert ui_report(tmp_path, [valid])['stale_status'] == dict(status='incomplete')
    for span in [[.99, 1.2], [1., 2.01], [1.4, 1.5]]:
        assert ui_report(tmp_path, [valid], span=span)['stale_status'] == dict(status='incomplete')
    full = [k for i in range(16) for k in (1200+i, 2 if i % 2 == 0 else 1)]
    for row in [status(2000, 1, 1, apply=False), status(2000, 0, 0), status(2000, 0, 1, 1101, 1),
                status(2000, 1, 2, *full, omitted=1)]:
        assert ui_report(tmp_path, [row], span=[1.1, 1.9])['stale_status'] == dict(status='incomplete')
    exact = status(2000, 1, 1, *full)
    assert len(ui_report(tmp_path, [exact], span=[1.1, 1.9])['stale_status']['episodes']) == 8


@pytest.mark.parametrize('change', [
    dict(before=2), dict(after=4), dict(after=True), dict(version=2), dict(omitted=1), dict(omitted=-1),
    dict(changes_qpc=None), dict(changes_qpc=[2201]), dict(changes_qpc=[2200, True]),
    dict(changes_qpc=[2200., 1]), dict(changes_qpc=[2200, 0]), dict(changes_qpc=[2200, 5]),
    dict(changes_qpc=[2200, 1]), dict(changes_qpc=[2300, 2, 2200, 1]),
    dict(changes_qpc=[1999, 2, 2200, 1]), dict(changes_qpc=[2010, 2, 3001, 1]),
    dict(changes_qpc=[2200, 2, 2200, 1] * 9), None])
def test_invalid_status_does_not_destroy_independent_apply_evidence(tmp_path, change):
    a, b = status(2000, 1, 1), status(3000, 1, 1)
    if change is None:
        del b['stale_status']
    else:
        b['stale_status'].update(change)
    r = ui_report(tmp_path, [a, b], gap(1095, 1150), span=[1., 3.])
    assert r['status'] == 'observed' and r['gaps'][0]['apply_state'][0]['overlap_ms'] == 10
    assert r['stale_status'] == dict(status='invalid')


def test_frame_clock_is_checked_without_long_frames(tmp_path):
    wrong = dict(status(2000, 1, 1), qpc_frequency=999)
    assert ui_report(tmp_path, [wrong], span=[1.1, 1.3]) == dict(status='invalid')
