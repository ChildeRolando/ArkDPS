"""Locate recorded worker traffic around long Present gaps in one ordinary PC battle.

Run on a sealed desktop capture root. This is a diagnostic view. A published
ticket delta covers a wider interval than the gap and does not time callbacks.
It cannot certify a budget, attribute a hitch, or exclude other host work.
"""
import argparse
from bisect import bisect_left, bisect_right
from datetime import datetime
import json
from math import isfinite
from pathlib import Path
from runpy import run_path


def _require(valid, reason):
    if not valid:
        raise ValueError(reason)


def _number(x):
    _require(type(x) in (int, float) and 0 <= x < 2**53 and isfinite(x), 'invalid time')
    return x


def _integer(x):
    _require(type(x) is int and 0 <= x <= 2**64 - 1, 'invalid unsigned integer')
    return x


def _counter(x):
    _require(type(x) is str and x.isascii() and x.isdecimal() and len(x) <= 20, 'invalid cursor')
    return _integer(int(x))


def _request(data):
    start = _number(data['started_perf_counter'])
    # These are host request intervals, including binding. Missing timing
    # on a rejected transport means the transport ran until the final clock.
    binding = data['binding_ms']
    _require(binding is not None or data['outcome'] != 'success', 'missing binding duration')
    end = start + (_number(data['transport_ms']) + (0 if binding is None else _number(binding))) / 1000
    op = data['op']
    if op == 'mark':
        op = data['sampling']
        _require(op in ('fresh', 'confirm', 'terminal'), 'unknown mark phase')
    else:
        _require(op in ('read', 'ack'), 'unknown operation')
    _require(data['outcome'] in ('success', 'retry', 'error'), 'unknown request outcome')
    return dict(start=start, end=end, op=op, outcome=data['outcome'])


def _points(records, segment):
    requests, points = [], []
    process = ':'.join(str(_integer(x)) for x in segment['process']) + ':'
    owner = None
    prior_request_count = 0
    for kind, data in records:
        if kind == 'native_hook_request_timing':
            r = _request(data)
            _require(not requests or r['start'] >= requests[-1]['end'] - 1e-7, 'overlap or clock regression')
            requests.append(r)
        elif kind == 'lifecycle_observation' and data['kind'] == 'sample':
            s = data['sample']
            _require(s['session'] == segment['battle'] == f"{data['feed']}:{data['generation']}"
                     and data['generation'] == segment['generation']
                     and s['native_session'].startswith(process), 'different battle or process')
            seq = _integer(data['sequence'])
            _require(len(requests) - prior_request_count >= 3 and
                     [r['op'] for r in requests[-3:]] == ['fresh', 'confirm', 'read']
                     and all(r['outcome'] == 'success' for r in requests[-3:]), 'unbound sampling pair')
            prior_request_count = len(requests)
            if points:
                _require(seq == points[-1]['sample'] + 1 and s['observed_at'] > points[-1]['observed'],
                         'nonconsecutive samples')
            for name, r in zip(('before', 'after'), requests[-3:-1]):
                mark = data['events'][name]
                identity = (mark['native_session'], _integer(mark['native_generation']),
                            _integer(mark['native_capture_scope_mode_epoch']),
                            _integer(mark['damage_settlement_scope']), mark['source_build'])
                if owner is None:
                    owner = identity
                _require(owner == identity and identity[0] == s['native_session']
                         and mark['native_stage_id'] == segment['stage']
                         and _integer(mark['active']) == 0 and _integer(mark['frame']) == s['frame'],
                         'mark owner or clock changed')
                pub = mark['native_publication']
                _require(_integer(pub['version']) == 1 and pub['kind'] == 'sampling_checkpoint'
                         and _integer(pub['sequence']) == mark['sequence'] == data['events']['sequence'],
                         'unbound publication')
                ticket = _counter(pub['closed_ticket'])
                request = _counter(pub['sample_request'])
                serial = _counter(pub['sampling_serial'])
                if points:
                    prev = points[-1]
                    _require(ticket >= prev['ticket'] and pub['sequence'] >= prev['through']
                             and request > prev['request'] and serial > prev['serial'], 'publication discontinuity')
                points.append(dict(sample=seq, speed=s.get('speed'), frame=_integer(s['frame']),
                                   ticket=ticket, through=pub['sequence'], observed=_number(s['observed_at']),
                                   request=request, serial=serial, start=r['start'], end=r['end'], phase=r['op']))
    _require(len(points) == 2 * segment['samples'] and len(points) >= 4, 'incomplete capture')
    return points, requests


def _join(frames, points, requests):
    """Use the same Windows QPC for Present completions and Python perf_counter.

    No projection of UTC or coarse captured_monotonic onto a frame boundary.
    Check the clock origin against both surrounding accepted observations.
    """
    if not frames['long_frames']:
        return []
    hz = _integer(frames['long_frames'][0]['frequency'])
    _require(hz > 0, 'invalid frequency')
    # Reconstruct the integral clock before comparing equal endpoints.
    starts = [round(p['start'] * hz) for p in points]
    ends = [round(p['end'] * hz) for p in points]
    req_ends = [round(r['end'] * hz) for r in requests]
    req_starts = [round(r['start'] * hz) for r in requests]
    result = []
    for gap in frames['long_frames']:
        stop, ticks = (_integer(gap[k]) for k in ('end_qpc', 'ticks'))
        _require(0 < ticks <= stop and _integer(gap['frequency']) == hz and
                 ticks * frames['target_fps'] >= 2 * hz, 'invalid long gap')
        begin = stop - ticks
        # A request ending at the first completion or starting at the last
        # has zero overlap. Keep one tick of separation for bounding marks.
        left, right = bisect_left(ends, begin) - 1, bisect_right(starts, stop)
        row = dict(end_qpc=stop, gap_ms=1000 * ticks / hz, status='outside_verified_marks')
        result.append(row)
        if left < 0 or right == len(points):
            continue
        a, b = points[left], points[right]
        wall = datetime.fromisoformat(gap['end_utc'])
        _require(wall.tzinfo is not None, 'missing UTC offset')
        origin = wall.timestamp() - stop / hz
        error = _number(frames['max_utc_error_us']) / 1e6
        for pos in (left, right):
            # The independent sample falls within its fresh/confirm pair.
            first = points[pos - pos % 2]
            last = points[pos - pos % 2 + 1]
            observed = first['observed'] - origin
            _require(first['start'] - error <= observed <= last['end'] + error, 'QPC origin mismatch')
        overlaps = []
        for i in range(bisect_right(req_ends, begin), bisect_left(req_starts, stop)):
            r = requests[i]
            span = min(stop, req_ends[i]) - max(begin, req_starts[i])
            if span > 0:
                overlaps.append(dict(op=r['op'], outcome=r['outcome'], overlap_ms=span * 1000 / hz))
        row.update(status='bracketed', left=a, right=b, closed_delta=b['ticket'] - a['ticket'],
                   event_delta=b['through'] - a['through'], bracket_ms=(b['end'] - a['start']) * 1000,
                   recorded_requests=overlaps)
    return result


def analyze(records, budget):
    _require(len(budget['segments']) == 1 and not any(budget[k] for k in
             ('skipped', 'invalid_rows', 'queue_recoveries', 'queue_resets')), 'need one uninterrupted battle')
    segment = budget['segments'][0]
    frames = segment['frame_times']
    _require(frames['coverage'] == 'complete' and frames['bracketed'] and not frames['issues']
             and len(frames['long_frames']) == frames['long_count']
             and list(segment['process']) == [frames['pid'], frames['process_created_filetime']]
             and segment['stage'] and 'AUTOCHESS' not in segment['stage'].upper(), 'wrong or incomplete timeline')
    points, requests = _points(records, segment)
    return dict(run=budget['run_id'], head=budget['build'], battle=segment['battle'],
                callback_budget=segment['budget']['status'], sample_pairs=len(points) // 2,
                gaps=_join(frames, points, requests), scope=__doc__)


def audit(directory, target_fps):
    tools = Path(__file__).parent
    budget = run_path(str(tools / 'audit_capture_budget.py'))['audit'](directory, frame_target_fps=target_fps)
    manifest = {}
    records = run_path(str(tools / 'audit_ordinary_refresh.py'))['_records'](directory / 'captures', manifest)
    result = analyze(records, budget)
    _require((manifest['run'], manifest['head']) == (result['run'], result['head'])
             and all(budget['sha256'][k] == v for k, v in manifest['parts'].items()), 'capture changed')
    return dict(result, sha256=budget['sha256'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('--target-fps', required=True, type=int)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    body = json.dumps(audit(args.runtime, args.target_fps), ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(body + '\n')
    else:
        print(body)
