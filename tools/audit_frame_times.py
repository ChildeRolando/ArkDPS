"""Audit successful primary DXGI Present completion intervals in one UTC phase.

Times are not display scanout times. A Present's own duration is also a
different quantity. Use only complete one-second buckets of one process.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path


SECOND = timedelta(seconds=1)
MAX_JOIN_ERROR_US = 5_000
MAX_STAMPS = 512


def utc(value):
    instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if instant.tzinfo is None:
        raise ValueError('time must include a UTC offset')
    return instant.astimezone(timezone.utc)


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p / 100) - 1] if values else None


def _integer(value, low=0):
    return type(value) is int and value >= low


def _timeline(row):
    detail = row.get('present_timeline')
    if not isinstance(detail, dict):
        return 'missing_timeline'
    if detail.get('overflow') is True:
        return 'overflow'
    if (not _integer(detail.get('version')) or detail['version'] != 1 or detail.get('overflow') is not False
            or not isinstance(detail.get('trace_id'), str) or not detail['trace_id']
            or any(not _integer(detail.get(k), 1) for k in ('frequency', 'chain_epoch'))
            or any(not _integer(detail.get(k)) for k in ('start_qpc', 'clock_span_qpc'))
            or type(detail.get('utc_skew_us')) is not int):
        return 'invalid_timeline'
    hz = detail['frequency']
    offsets = detail.get('stop_offsets')
    if (not isinstance(offsets, list) or len(offsets) != row['frame_count'] or len(offsets) > MAX_STAMPS
            or any(not _integer(v) or v >= hz for v in offsets)
            or any(x >= y for x, y in zip(offsets, offsets[1:]))):
        return 'invalid_offsets'
    # UTC samples are truncated to milliseconds. Conservatively include both
    # QPC brackets, rather than assuming clock reads have zero duration.
    error = abs(detail['utc_skew_us']) + math.ceil(detail['clock_span_qpc'] * 1_000_000 / hz) + 1000
    if error > MAX_JOIN_ERROR_US:
        return 'clock_uncertain'
    return None


def audit(rows, pid, birth, start, end, *, target_fps=60, bracket=False):
    """Use [start,end). Strict comparisons require observed stops on both sides."""
    start, end = utc(start), utc(end)
    if end <= start or not _integer(target_fps, 1) or not _integer(pid, 1) or not _integer(birth, 1):
        raise ValueError('invalid phase, process instance or target FPS')
    phase_start, phase_end = start, end
    if bracket:
        # Keep at least one complete neighboring window on each side even
        # when a logical phase starts part-way through a QPC second.
        start -= 2 * SECOND
        end += 2 * SECOND
    buckets, bad, unknown = {}, set(), Counter()
    for r in rows:
        if (r.get('source') != 'dxgi_present' or r.get('pid') != pid
                or r.get('process_created_filetime') != birth):
            continue
        if not r.get('window_start_utc'):
            if r.get('status') == 'lost' and r.get('observed_at_utc'):
                # Buffer loss has no reliable event window. Do not clear a
                # neighboring phase merely because its last bucket was emitted.
                if start <= utc(r['observed_at_utc']) < end + 3 * SECOND:
                    unknown['unlocated_loss'] += 1
            continue
        t = utc(r['window_start_utc'])
        if t < start or t + SECOND > end:
            continue
        if (r.get('status') != 'ok' or r.get('clock_source') != 'windows_qpc'
                or not r.get('window_end_utc') or utc(r['window_end_utc']) != t + SECOND
                or r.get('duration_ms') != 1000 or not _integer(r.get('frame_count'))
                or not _integer(r.get('fps')) or r['frame_count'] != r['fps']):
            bad.add(t)
        elif t in buckets and any(r.get(k) != buckets[t].get(k) for k in ('frame_count', 'present_timeline')):
            bad.add(t)
        else:
            buckets[t] = r

    times, long_frames = [], []
    prior_window = previous = None
    run = longest = valid = zero_run = longest_zero = 0
    fps = []
    first_stop = last_stop = first_qpc = last_end = None
    ordered = sorted(set(buckets) | bad)
    if not ordered:
        unknown['no_complete_window'] += 1
    elif ordered[0] - start >= SECOND or end - ordered[-1] >= 2 * SECOND:
        unknown['missing_edge_window'] += 1
    prior_t = None
    before = after = False
    phase_frames = phase_windows = 0
    us = timedelta(microseconds=1)
    phase_length = (phase_end - phase_start) // us
    for t in ordered:
        if prior_t is not None and t != prior_t + SECOND:
            unknown['window_gap_or_overlap'] += 1
            prior_window = previous = None
            run = zero_run = 0
        prior_t = t
        if t in bad:
            unknown['invalid_or_conflicting_window'] += 1
            prior_window = previous = None
            run = zero_run = 0
            continue
        r = buckets[t]
        full = phase_start <= t and t + SECOND <= phase_end
        if full:
            fps.append(r['frame_count'])
        problem = _timeline(r)
        if problem:
            unknown[problem] += 1
            prior_window = previous = None
            run = zero_run = 0
            continue
        d = r['present_timeline']
        hz, qpc = d['frequency'], d['start_qpc']
        chain = (d['trace_id'], d['chain_epoch'], hz)
        if prior_window is not None and prior_window != (chain, qpc):
            unknown['clock_or_chain_break'] += 1
            previous = None
            run = zero_run = 0
        prior_window = chain, qpc + hz
        if first_qpc is None:
            first_qpc = qpc
        last_end = qpc + hz
        valid += 1
        phase_windows += int(full)
        zero_run = zero_run + 1 if full and not d['stop_offsets'] else 0
        longest_zero = max(longest_zero, zero_run)
        origin_us = (t - phase_start) // us
        for offset in d['stop_offsets']:
            stamp = qpc + offset
            if bracket:
                # Compare integer ticks against UTC microseconds without rounding
                # a Present onto the wrong side of a phase boundary. FPS counts
                # nominal stops. Include the full gap, even when it crosses the
                # phase edge within the clock uncertainty. Adjacent phases may
                # therefore describe the same gap and must not be summed.
                pos = origin_us * hz + offset * 1_000_000
                low, high = -MAX_JOIN_ERROR_US * hz, (phase_length + MAX_JOIN_ERROR_US) * hz
                phase_frames += int(0 <= pos < phase_length * hz)
                before |= pos <= low
                after |= pos >= high
                if pos <= low:
                    previous = stamp
                    continue
                if previous is not None and pos - (stamp - previous) * 1_000_000 >= high:
                    previous = stamp
                    continue
            if first_stop is None:
                first_stop = stamp
            last_stop = stamp
            if previous is not None:
                ticks = stamp - previous
                value = 1000 * ticks / hz
                times.append(value)
                if ticks * target_fps >= 2 * hz:
                    run += 1
                    longest = max(run, longest)
                    long_frames.append(dict(end_utc=(t + timedelta(seconds=offset / hz)).isoformat(),
                                            end_qpc=stamp, ticks=ticks, frequency=hz,
                                            gap_ms=round(value, 4)))
                else:
                    run = 0
            previous = stamp
    if bracket and not (before and after):
        unknown['unbracketed_phase_edges'] += 1
    if not times:
        unknown['no_frame_intervals'] += 1
    return dict(version=1, kind='dxgi_present_completion_intervals', pid=pid,
                process_created_filetime=birth, start_utc=phase_start.isoformat(), end_utc=phase_end.isoformat(),
                bracketed=bracket, padding_windows=valid - phase_windows,
                target_fps=target_fps, max_utc_error_us=MAX_JOIN_ERROR_US,
                # Cross-check other QPC streams even if no frame was long.
                clock=None if unknown else dict(frequency=hz, first_qpc=first_qpc,
                                                first_utc=ordered[0].isoformat(), last_qpc=last_end),
                coverage='incomplete' if unknown else 'complete', issues=dict(unknown),
                fps_windows=len(fps), fps_min=min(fps, default=None), fps_p50=percentile(fps, 50),
                below_45_seconds=sum(v < 45 for v in fps), below_30_seconds=sum(v < 30 for v in fps),
                timeline_windows=phase_windows, intervals=len(times), p95_ms=percentile(times, 95),
                # These two gaps are censored, never complete frame intervals.
                frames=None if unknown else (phase_frames if bracket else sum(fps)),
                first_offset_ms=None if unknown or bracket else 1000 * (first_stop - first_qpc) / hz,
                last_offset_ms=None if unknown or bracket else 1000 * (last_end - last_stop) / hz,
                p99_ms=percentile(times, 99), max_ms=max(times, default=None),
                long_count=len(long_frames) if times else None, long_frames=long_frames,
                longest_long_run=longest if times else None,
                zero_present_seconds_max=longest_zero if valid else None)


def read_rows(paths):
    for path in paths:
        with path.open('rb') as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get('kind') == 'game_fps':
                    yield row['data']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='FPS journal file or directory of .jsonl parts')
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--birth', type=int, required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--target-fps', type=int, default=60)
    parser.add_argument('--bracket', action='store_true', help='include observed gaps crossing phase edges')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    files = sorted(args.input.glob('*.jsonl')) if args.input.is_dir() else [args.input]
    if not files:
        parser.error('no FPS parts')
    result = audit(read_rows(files), args.pid, args.birth, args.start, args.end,
                   target_fps=args.target_fps, bracket=args.bracket)
    result['sources'] = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2, allow_nan=False)
    print(json.dumps({k: v for k, v in result.items() if k not in ('sources', 'long_frames')}))
    return 0 if result['coverage'] == 'complete' else 2


if __name__ == '__main__':
    raise SystemExit(main())
