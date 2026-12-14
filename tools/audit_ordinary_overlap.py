"""Locate recorded worker traffic around long Present gaps in one ordinary PC battle.

Run on a sealed desktop capture root. This is a diagnostic view. A published
ticket delta covers a wider interval than the gap and does not time callbacks.
It cannot certify a budget, attribute a hitch, or exclude other host work.
"""
import argparse
from bisect import bisect_left, bisect_right
from datetime import datetime
from hashlib import sha256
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


def _sample_span(points, frames):
    """Bound the desktop check using both ends of the accepted sample stream."""
    clock = frames.get('clock')
    if clock is None:
        return None
    hz = _integer(clock['frequency'])
    stamp = datetime.fromisoformat(clock['first_utc'])
    _require(hz > 0 and stamp.tzinfo is not None, 'missing frame clock')
    first, last = _integer(clock['first_qpc']), _integer(clock['last_qpc'])
    origin = stamp.timestamp() - first / hz
    error = _number(frames['max_utc_error_us']) / 1e6
    for start, stop in (points[:2], points[-2:]):
        observed = start['observed'] - origin
        _require(start['start'] - error <= observed <= stop['end'] + error, 'sample clock mismatch')
    lo, hi = points[0]['start'], points[-1]['end']
    if first <= round(lo * hz) < round(hi * hz) <= last:
        return [lo, hi]
    return None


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
                sample_span_seconds=_sample_span(points, frames), gaps=_join(frames, points, requests), scope=__doc__)


def _apply_windows(path, run, expected_sha):
    """Read the sealed desktop file. Never turn a legacy aggregate into a timestamp."""
    digest = sha256()
    with path.open('rb') as stream:
        for line in stream:
            digest.update(line)
            row = json.loads(line)
            if row.get('source') == 'wpf' and row.get('desktop_run_id') == run:
                yield row
    _require(digest.hexdigest() == expected_sha, 'desktop timing file changed')


def _apply_row(row):
    meta = row['apply_state']
    _require(_integer(row['schema']) == _integer(meta['version']) == 1, 'unknown desktop schema')
    flat = meta['pairs_qpc']
    omitted = _integer(meta['omitted'])
    _require(type(flat) is list and len(flat) <= 32 and not len(flat) % 2 and
             (not omitted or len(flat) == 32), 'invalid desktop timing capacity')
    pairs = list(zip(map(_integer, flat[::2]), map(_integer, flat[1::2])))
    total = sum(stop - start for start, stop in pairs)
    peak = max((stop - start for start, stop in pairs), default=0)
    phases = [p for p in row['phases'] if p['phase'] == 'ApplyState']
    _require(len(phases) == int(bool(pairs)), 'missing or duplicate ApplyState totals')
    if phases:
        calls, ticks, maximum = (_integer(phases[0][k]) for k in ('calls', 'ticks', 'max_ticks'))
        _require(calls == len(pairs) + omitted and peak <= maximum <= ticks <= maximum * calls and
                 total <= ticks <= total + maximum * omitted and (omitted or maximum == peak),
                 'inconsistent ApplyState totals')
    return pairs, omitted


_STALE_CAUSES = {2: 'snapshot', 3: 'response_timeout', 4: 'update_error'}


def _status_episodes(windows, hz, span, application):
    """Changes to the assigned status, including changes of cause within one episode.

    Retain simultaneous assignments, even a same-tick recovery. This measures
    neither rendering nor the time a player could see a particular label.
    """
    if not windows:
        return dict(status='legacy')
    changes = []
    previous = None
    for begin, end, row in windows:
        before, after = _integer(row['before']), _integer(row['after'])
        count = _integer(row['omitted'])
        flat = row['changes_qpc']
        _require(_integer(row['version']) == 1 and before <= 4 and after <= 4
                 and (previous is None or previous == before), 'inconsistent status carry')
        _require(type(flat) is list and not len(flat) % 2 and len(flat) <= 32
                 and (not count or len(flat) == 32), 'invalid status capacity')
        state = before
        for tick, code in zip(map(_integer, flat[::2]), map(_integer, flat[1::2])):
            _require(begin <= tick <= end and (not changes or changes[-1][0] <= tick)
                     and 1 <= code <= 4 and code != state, 'invalid status transition')
            changes.append((tick, code))
            state = code
        if count:
            return dict(status='incomplete')
        _require(state == after, 'status changes do not reach final state')
        previous = after

    if span is None or not application:
        return dict(status='incomplete')
    lo, hi = (round(_number(t) * hz) for t in span)
    if not windows[0][0] <= lo < hi <= windows[-1][1]:
        return dict(status='incomplete')
    state = windows[0][2]['before']
    within = []
    for tick, code in changes:
        if tick < lo:
            state = code
        elif tick <= hi:
            within.append((tick, code))
    if not state and (not within or within[0][0] != lo):
        return dict(status='incomplete')

    episodes = []
    active = None
    if state in _STALE_CAUSES:
        active = dict(begin_qpc=lo, clipped_left=True, causes=[_STALE_CAUSES[state]])
    # A sentinel closes any episode still active at the last confirmation.
    for tick, code in [*within, (hi, None)]:
        if code in _STALE_CAUSES:
            if active is None:
                active = dict(begin_qpc=tick, clipped_left=False, causes=[])
            active['causes'].append(_STALE_CAUSES[code])
        elif active is not None:
            active.update(end_qpc=tick, clipped_right=code is None,
                          duration_ms=(tick - active['begin_qpc']) * 1000 / hz)
            episodes.append(active)
            active = None
    return dict(status='observed', begin_qpc=lo, end_qpc=hi, episodes=episodes)


def _desktop(rows, frames, span=None):
    """Align only recorded ApplyState spans. An empty intersection cannot exclude other UI work."""
    gaps = frames['long_frames']
    hits = [[] for _ in gaps]
    starts = [g['end_qpc'] - g['ticks'] for g in gaps]
    stops = [g['end_qpc'] for g in gaps]
    _require(all(stops[i - 1] <= starts[i] for i in range(1, len(gaps))), 'unordered Present intervals')
    windows = recorded = omitted = missing = 0
    first = last = previous = maximum = 0
    pid = hz = None
    legacy = False
    status_windows = []
    applied_in_span = False
    for row in rows:
        if 'apply_state' not in row:
            legacy = True
            continue
        pid = pid or _integer(row['pid'])
        hz = hz or _integer(row['qpc_frequency'])
        _require(_integer(row['pid']) == pid > 0 and _integer(row['qpc_frequency']) == hz > 0,
                 'desktop process or clock changed')
        end = _integer(row['qpc'])
        begin = end - _integer(row['window_ticks'])
        _require(last <= begin < end, 'desktop timeline regressed')
        if windows and last != begin:
            missing += 1
        missing += int(bool(_integer(row['emission_failures'])))
        if not windows:
            first = begin
        windows += 1
        last = end
        if 'stale_status' in row:
            status_windows.append((begin, end, row['stale_status']))
        pairs, dropped = _apply_row(row)
        omitted += dropped
        recorded += len(pairs)
        for start, stop in pairs:
            # ApplyState runs on the UI thread. Its start may precede the
            # window if another thread finished a bridge call in the meantime.
            _require(0 < start <= stop and begin <= stop <= end and previous <= start,
                     'invalid ApplyState interval')
            previous = stop
            if span is not None and round(span[0] * hz) <= stop <= round(span[1] * hz):
                applied_in_span = True
            maximum = max(maximum, stop - start)
            for i in range(bisect_right(stops, start), bisect_left(starts, stop)):
                overlap = min(stop, stops[i]) - max(start, starts[i])
                if overlap > 0:
                    hits[i].append(dict(begin_qpc=start, end_qpc=stop, overlap_ms=overlap * 1000 / hz))
    if not windows:
        return dict(status='legacy' if legacy else 'missing')
    _require(not legacy and all(g['frequency'] == hz for g in gaps), 'different desktop timing versions or clocks')
    if omitted or missing or any(g['end_qpc'] - g['ticks'] < first or g['end_qpc'] > last for g in gaps):
        return dict(status='incomplete', recorded=recorded, omitted=omitted)
    if frames.get('clock') is not None:
        _require(_integer(frames['clock']['frequency']) == hz, 'different desktop and frame clocks')
    try:
        _require(len(status_windows) in (0, windows), 'partial status timeline')
        status = _status_episodes(status_windows, hz, span, applied_in_span)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        status = dict(status='invalid')
    return dict(status='observed', pid=pid, frequency=hz, windows=windows, recorded=recorded,
                stale_status=status,
                omitted=0, run_maximum_ms=maximum * 1000 / hz if recorded else None,
                gaps=[dict(end_qpc=g['end_qpc'], apply_state=m) for g, m in zip(gaps, hits)])


def _desktop_report(directory, budget, span=None):
    path = directory / 'wpf-performance.jsonl'
    if path.name not in budget['sha256']:
        return dict(status='missing')
    try:
        rows = _apply_windows(path, budget['run_id'], budget['sha256'][path.name])
        return _desktop(rows, budget['segments'][0]['frame_times'], span)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
        # The worker/request evidence has a separate source. A damaged or
        # rotated UI stream cannot turn it into a positive or negative match.
        return dict(status='invalid')


def audit(directory, target_fps):
    tools = Path(__file__).parent
    budget = run_path(str(tools / 'audit_capture_budget.py'))['audit'](directory, frame_target_fps=target_fps)
    manifest = {}
    records = run_path(str(tools / 'audit_ordinary_refresh.py'))['_records'](directory / 'captures', manifest)
    result = analyze(records, budget)
    _require((manifest['run'], manifest['head']) == (result['run'], result['head'])
             and all(budget['sha256'][k] == v for k, v in manifest['parts'].items()), 'capture changed')
    return dict(result, sha256=budget['sha256'],
                desktop=_desktop_report(directory, budget, result['sample_span_seconds']))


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
