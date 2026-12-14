"""Offline PC callback-budget audit of a frozen collector/runtime directory.

    python tools/audit_capture_budget.py RUNTIME --output report.json
    python tools/audit_capture_budget.py RUNTIME --supplement RECOVERED --run-id ID

Enable detailed capture and native timing for the match. Supplements have the same
captures/ and performance/fps/ layout. Flat frozen journals also work. Only headed parts from one desktop run and
build are eligible. The output measures observed combat segments, never causation,
single-frame cost, terminal ACK, or permission to release.
"""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from pathlib import Path
from runpy import run_path
from statistics import median
import sys


MEAN_LIMIT = 20.0
BURST_LIMIT = 50.0
BURST_SECONDS = 5
# A missing second at the normal one-second cadence cannot be certified quiet.
MAX_INTERVAL = 2.0
SELECTION = 'xorshift_approximately_1_in_128'
BLOCK_SELECTION = 'xorshift_block_1_in_128'
SYSTEM_SELECTION = {SELECTION: 'xorshift_disjoint_1_in_64',
                    BLOCK_SELECTION: 'xorshift_block_disjoint_1_in_64'}
SCOPE = 'after_sampling_decision_through_capture_enqueue'
CELL_FIELDS = ('sample_count', 'sample_sum_qpc', 'sample_native_reads', 'sample_enqueued_bytes')
LANE_FIELDS = ('captured_records', 'captured_bytes', 'consumed_records', 'consumed_bytes')


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _uint(number, minimum=0):
    _require(type(number) is int and minimum <= number < 2**64, 'invalid_counter')
    return number


def _utc(value):
    # .NET emits up to seven fractional digits. Python 3.10 accepts exactly three or six.
    value = re.sub(r'\.(\d+)(?=[Z+-])', lambda m: '.' + m[1][:6].ljust(6, '0'), value)
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    _require(stamp.tzinfo is not None, 'missing_timezone')
    return stamp.timestamp()


def _process(data):
    return _uint(data['pid'], 1), _uint(data['process_created_filetime'], 1)


def _lane_id(row, invalid='invalid_lane_row'):
    # Sanitization intentionally strips identity and counters from rejected rows.
    _require(type(row) is dict and row.get('available') is True, invalid)
    birth = row.get('thread_birth')
    _require(isinstance(birth, str)
             and birth.isascii() and birth.isdecimal() and not birth.startswith('0'), 'invalid_lane')
    return _uint(row['lane']), _uint(row['lane_generation']), _uint(row['thread_id'], 1), _uint(int(birth), 1)


def _snapshot(pressure):
    timer = pressure['callback_timing']
    _require(pressure['available'] is True and timer['available'] is True and timer['enabled'] is True
             and type(timer['selection']) is str and timer['selection'] in SYSTEM_SELECTION
             and timer['scope'] == SCOPE
             and timer['includes_original_function'] is False
             and timer['sample_sums_are_not_extrapolated'] is True, 'unsupported_timer')
    hz = _uint(timer['qpc_frequency'], 1)
    _require(hz == pressure['queue_age_qpc_frequency'], 'timer_frequency_mismatch')
    lanes = {}
    identities = set()
    for lane in pressure['lane_metrics']:
        key = _lane_id(lane)
        _require(key[0] not in identities and lane['counter_snapshot_consistent'] is True,
                 'inconsistent_lane')
        identities.add(key[0])
        _require(_uint(lane['capture_uncertain_records']) == 0, 'uncertain_capture')
        lanes[key] = tuple(_uint(lane[k]) for k in LANE_FIELDS), {}
    _require(lanes, 'no_active_lane')
    for cell in timer['samples']:
        key = _lane_id(cell, 'invalid_sample_row')
        _require(key in lanes and _uint(cell['sample_drops']) == 0, 'sample_loss_or_wrong_lane')
        cells = lanes[key][1]
        tag = _uint(cell['hook_id']), cell['edge']
        _require(tag not in cells and tag[1] in ('entry', 'leave') and cell['hook'], 'invalid_sample_cell')
        cells[tag] = (cell['hook'], *(_uint(cell[k]) for k in CELL_FIELDS))
    return hz, lanes


def _validate_snapshots(points):
    """Reject a reset even if counters have caught up again by the last snapshot."""
    for (t0, hz, old), (t1, frequency, new) in zip(points, points[1:]):
        _require(0 < t1 - t0 <= MAX_INTERVAL, 'timing_discontinuity')
        _require(hz == frequency and old.keys() == new.keys(), 'lane_or_frequency_changed')
        for lane, (values, cells) in old.items():
            ends, current = new[lane]
            _require(all(a <= b for a, b in zip(values, ends)), 'record_counter_reset')
            for tag, row in cells.items():
                _require(tag in current and current[tag][0] == row[0], 'cell_disappeared_or_renamed')
                _require(all(a <= b for a, b in zip(row[1:], current[tag][1:])), 'sample_counter_reset')


def _window(first, last, *, breakdown=False):
    """Calibrate by measured volume per lane, never by an average across lanes."""
    begin, hz, old = first
    end, _, new = last
    seconds = end - begin
    total_ms = samples = records = size = ticks = 0
    details = defaultdict(Counter)
    for lane, (values, cells) in new.items():
        initial, before = old[lane]
        volume = values[0] - initial[0]
        records += volume
        size += values[1] - initial[1]
        lane_ticks = count = 0
        contributions = []
        for tag, (name, *row) in cells.items():
            baseline = before.get(tag, (name, 0, 0, 0, 0))
            n, cost, reads, queued = (a - b for a, b in zip(row, baseline[1:]))
            _require(n or not (cost or reads or queued), 'sample_totals_without_count')
            count += n
            lane_ticks += cost
            if breakdown and n:
                detail = details[name, tag[1]]
                detail.update(n=n, ticks=cost, reads=reads, queued=queued)
                contributions.append((detail, n, cost))
        if not count and volume:
            return None   # A small active lane may have no draws. Extend the interval.
        if count:
            _require(count <= volume, 'more_samples_than_records')
            total_ms += 1000 * volume * lane_ticks / (hz * count)
            # Calibrate each edge before combining threads. Two lanes need
            # not draw the same fraction of their recorded callbacks.
            for detail, draws, cost in contributions:
                detail['records_s'] += volume * draws / (count * seconds)
                detail['ms_s'] += 1000 * volume * cost / (hz * count * seconds)
            samples += count
            ticks += lane_ticks
    result = dict(start=begin, end=end, seconds=seconds, records=records, samples=samples,
                  ms_s=total_ms / seconds, check_128_ms_s=128000 * ticks / hz / seconds,
                  written_MB_s=size / 1e6 / seconds)
    if breakdown:
        result['sampled_edges'] = [
            dict(hook=hook, edge=edge, samples=stats['n'],
                 estimated_records_s=stats['records_s'], ms_s=stats['ms_s'],
                 mean_us=stats['ticks'] * 1e6 / hz / stats['n'],
                 mean_reads=stats['reads'] / stats['n'], mean_enqueued_bytes=stats['queued'] / stats['n'])
            for (hook, edge), stats in sorted(details.items())]
    return result


def _publication_cost(rows, points):
    """Supplement the unmodified gate with a census of requested snapshots.

    Remove only the snapshot portion of an overlapping draw. All other
    work on that same callback (including enqueue) stays in the estimator.
    Missing, reset or torn optional counters cannot prove a zero cost.
    """
    fields = ('count', 'total_qpc', 'draws', 'draw_qpc')
    series = defaultdict(list)
    for _, row in rows:
        for lane in row['async_capture']['lane_metrics']:
            pub = lane.get('publication_snapshots')
            if not isinstance(pub, dict):
                return None
            try:
                values = tuple(_uint(pub.get(k)) for k in fields)
            except ValueError:
                return None
            series[_lane_id(lane)].append(values)
    exact = extrapolated = 0.0
    claimed = overlap = 0
    hz = points[0][1]
    for key, observations in series.items():
        for a, b in zip(observations, observations[1:]):
            n, ticks, draws, shared = (y-x for x, y in zip(a, b))
            if not (0 <= draws <= n and 0 <= shared <= ticks and (draws or not shared)
                    and (draws < n or ticks == shared)):
                return None
        first, before = points[0][2][key]
        last, after = points[-1][2][key]
        n, ticks, draws, shared = (b-a for a, b in zip(observations[0], observations[-1]))
        count, sampled = (sum(r[i] for r in after.values()) - sum(r[i] for r in before.values())
                          for i in (1, 2))
        volume = last[0] - first[0]
        if n > volume or draws > count or shared > sampled:
            return None
        claimed += n
        overlap += draws
        exact += ticks * 1000 / hz
        if shared:
            extrapolated += shared * 1000 / hz * volume / count
    seconds = points[-1][0] - points[0][0]
    return dict(count=claimed, draws=overlap, exact_ms_s=exact / seconds,
                sampled_ms_s=extrapolated / seconds)


def _system_read_cost(rows, points):
    """Disjoint instrumented snapshots only. No extrapolation into the gate."""
    # A fresh process emits no group until its first measured system call.
    # Start differencing at the first actual baseline. Never bridge a hole.
    first = next((i for i, (_, d) in enumerate(rows)
                  if 'system_reads' in d['async_capture']['callback_timing']), len(rows))
    if first + 1 >= len(rows):
        return None
    rows, points = rows[first:], points[first:]
    previous, totals = {}, {}
    version = None
    hz = points[0][1]
    for index, ((_, row), (_, _, lanes)) in enumerate(zip(rows, points)):
        timer = row['async_capture']['callback_timing']
        sample = timer.get('system_reads')
        if (not isinstance(sample, dict) or type(sample.get('version')) is not int
                or sample['version'] not in (1, 2) or sample.get('selection') != SYSTEM_SELECTION[timer['selection']]
                or (timer['selection'] == BLOCK_SELECTION and sample['version'] != 2)
                or (version is not None and version != sample['version'])
                or not isinstance(sample.get('samples'), list) or not sample['samples']):
            return None
        version = sample['version']
        current, counts = {}, {}
        for r in sample['samples']:
            if not isinstance(r, dict):
                return None
            lane = _lane_id({'available': True, **r})
            tag = _uint(r['hook_id']), r['edge']
            hook = r['hook']
            key = lane, tag
            if (lane not in lanes or key in current or tag[0] >= 128 or tag[1] not in ('entry', 'leave')
                    or not isinstance(hook, str) or not hook or hook.startswith('hp.')):
                return None
            ordinary = lanes[lane][1].get(tag)
            if ordinary and ordinary[0] != hook:
                return None
            values = tuple(_uint(r[k]) for k in ('callback_count', 'read_count', 'read_qpc', 'snapshot_qpc'))
            values += (tuple(_uint(r[k]) for k in ('query_count', 'query_pages', 'query_accepted', 'query_qpc'))
                       if version == 2 else (0, 0, 0, 0))
            current[key] = hook, values
            name, old = previous.get(key, (hook, (0,) * len(values)))
            delta = tuple(b-a for a, b in zip(old, values))
            n, reads, ticks, elapsed, batches, pages, accepted, query_ticks = delta
            if (name != hook or not values[0] or min(delta) < 0 or reads > n*65536
                    or reads + batches < n or batches > n or not 2*batches <= pages <= 51*batches
                    or accepted > pages or (not batches and query_ticks) or (not reads and ticks)
                    or ticks + query_ticks > elapsed or (not n and elapsed)):
                return None
            counts[lane] = counts.get(lane, 0) + n
            if index and n:
                sums = totals.setdefault((hook, tag[1]), [0]*len(delta))
                for i, value in enumerate(delta):
                    sums[i] += value
        if previous.keys() - current.keys():
            return None
        for lane, count in counts.items():
            before = points[index-1][2][lane][0][0] if index else 0
            if count > lanes[lane][0][0] - before:
                return None
        previous = current
    if totals:
        costs = []
        for (hook, edge), values in sorted(totals.items()):
            n, reads, ticks, elapsed, batches, pages, accepted, query_ticks = values
            cost = dict(hook=hook, edge=edge, start=points[0][0], end=points[-1][0],
                        snapshots=n, system_reads=reads, reads_per_snapshot=reads/n,
                        read_us=ticks*1e6/hz, snapshot_us=elapsed*1e6/hz,
                        instrumented_read_fraction=ticks/elapsed if elapsed else None)
            if version == 2:
                cost.update(queries=batches, requested_pages=pages, eligible_pages=accepted,
                            query_us=query_ticks*1e6/hz,
                            instrumented_system_fraction=(ticks+query_ticks)/elapsed if elapsed else None)
            costs.append(cost)
        return costs


def measure(rows, start, end):
    """Rows are chronological (UTC seconds, raw native_performance_timing data)."""
    _require(len(rows) >= 2, 'missing_timing')
    points = []
    epochs = set()
    for t, row in rows:
        _require(_uint(row['queue_dropped']) == 0, 'timing_drops')
        data = row['async_capture']
        _require(_uint(data['failure_code']) == 0, 'capture_failure')
        epochs.add((_process(data), _uint(data['queue_epoch'], 1)))
        points.append((t, *_snapshot(data)))
    _require(len(epochs) == 1, 'process_or_queue_changed')
    selections = {v['async_capture']['callback_timing']['selection'] for _, v in rows}
    _require(len(selections) == 1, 'sampling_method_changed')
    _validate_snapshots(points)
    times = [p[0] for p in points]
    _require(0 <= times[0] - start <= MAX_INTERVAL and 0 <= end - times[-1] <= MAX_INTERVAL,
             'timing_does_not_cover_segment')
    whole = _window(points[0], points[-1], breakdown=True)
    _require(whole and whole['samples'], 'missing_draws')
    windows, missing, extended = [], 0, 0
    for i, t in enumerate(times):
        j = bisect_left(times, t + BURST_SECONDS)
        if j == len(points):
            break
        window = _window(points[i], points[j])
        if window is None:
            missing += 1
            # Keep a longer diagnostic estimate but do not certify this five-second interval.
            for further in points[j+1:]:
                window = _window(points[i], further)
                if window is not None:
                    extended += 1
                    break
        if window is not None:
            windows.append(window)
    peak = max(windows, key=lambda w: w['ms_s'], default=None)
    # Select the same peak and retain the original approval thresholds.
    for period in (whole, peak):
        if period:
            i, j = bisect_left(times, period['start']), bisect_left(times, period['end']) + 1
            if period is peak:
                # Expand just the selected interval, without changing which
                # rolling window won or mixing in the disjoint read draws.
                period['sampled_edges'] = _window(points[i], points[j-1], breakdown=True)['sampled_edges']
            try:
                reads = _system_read_cost(rows[i:j], points[i:j])
            except (TypeError, KeyError, ValueError):
                reads = None
            if reads:
                period['instrumented_system_reads'] = reads
            costs = _publication_cost(rows[i:j], points[i:j])
            if costs is not None and costs['sampled_ms_s'] <= period['ms_s'] + 1e-9:
                period['publication_snapshots'] = dict(costs,
                    adjusted_ms_s=period['ms_s'] - costs['sampled_ms_s'] + costs['exact_ms_s'])
    over = whole['ms_s'] > MEAN_LIMIT or (peak and peak['ms_s'] > BURST_LIMIT)
    status = 'over_budget' if over else 'insufficient_evidence' if missing or not peak else 'within_budget'
    result = dict(status=status, whole=whole, peak=peak, windows=len(windows),
                  missing_draw_windows=missing, extended_windows=extended)
    if BLOCK_SELECTION in selections:
        result['selection'] = BLOCK_SELECTION
    return result


def _files(roots, run_id):
    files = defaultdict(dict)
    skipped = []
    for root in roots:
        layout = [('captures', 'desktop_capture'), ('performance/fps', 'game_fps')]
        if not (root / 'captures').is_dir() and not (root / 'performance/fps').is_dir():
            layout = [('.', None)]
        for folder, expected_source in layout:
            for path in sorted((root / folder).glob('wpf-*.jsonl')):
                with path.open('rb') as stream:
                    line = stream.readline()
                if not line.strip():
                    skipped.append(path.name)  # A sparse file with no verifiable header.
                    continue
                row = json.loads(line)
                header = row['data']
                source = header['source']
                if expected_source is None and source not in ('desktop_capture', 'game_fps'):
                    continue
                _require(row['kind'] == 'log_header' and (not expected_source or expected_source == source),
                         'invalid log header')
                run = header['desktop_run_id']
                if run_id and run_id != run:
                    continue
                files[run].setdefault((source, path.name), []).append((path, header['build']['head']))
    runs = [r for r in files if any(source == 'desktop_capture' for source, _ in files[r])]
    _require(len(runs) == 1, 'specify --run-id from capture runs: ' + ', '.join(runs))
    run, = runs
    selected = files[run]
    heads = {head for copies in selected.values() for _, head in copies}
    _require(len(heads) == 1 and all(isinstance(h, str) and h for h in heads), 'mixed_or_missing_build')
    return run, heads.pop(), selected, skipped


def _fps(rows, start, end):
    selected = sorted((t, value) for t, (stop, value) in rows.items() if start <= t and stop <= end)
    values = [v for _, v in selected]
    continuous = bool(selected and selected[0][0] - start < 1.002 and end - selected[-1][0] < 2.002)
    low = longest = 0
    previous = None
    for t, value in selected:
        if previous is not None and abs(t - previous - 1) > .002:
            low = 0
            continuous = False
        low = low + 1 if value < 45 else 0
        longest = max(longest, low)
        previous = t
    return dict(complete_seconds=len(values), continuous=continuous,
                median=median(values) if values else None, minimum=min(values, default=None),
                below_45=sum(v < 45 for v in values), below_30=sum(v < 30 for v in values),
                longest_below_45=longest)


def _auxiliary(pressure, phases, start, end):
    """Supplementary observations only. Phase timings can overlap, so never add them."""
    maxima = {}
    for t, values in phases:
        if start <= t <= end:
            for label, ms in values.items():
                maxima[label] = max(maxima.get(label, 0), ms)
    memory = [p['vm_memory']['malloc_size'] for p in pressure
              if (p.get('vm_memory') or {}).get('malloc_size') is not None]
    return dict(phase_peaks_ms=maxima, reported_allocator_peak_bytes=max(memory, default=None))


def _queue_gap(value):
    after, through = _uint(value['after']), _uint(value['through'])
    _require(after < through < 2**53, 'invalid_queue_gap')
    return dict(after=after, through=through, missing_sequences=through-after)


def _queue_reset(data):
    old, new = data['previous_feed'], data['feed']
    receipt = data['queue_reset']
    _require(all(isinstance(f, str) and f for f in (old, new)) and old != new
             and _uint(receipt['version']) == 1, 'invalid_queue_reset')
    generation, sequence = _uint(receipt['generation'], 2), _uint(receipt['sequence'])
    _require(max(generation, sequence) < 2**53, 'invalid_queue_reset')
    result = dict(previous_feed=old, feed=new, generation=generation, sequence=sequence)
    if 'queue_gap' in data:
        gap = _queue_gap(data['queue_gap'])
        _require(gap['through'] == sequence, 'queue_gap_mismatch')
        result['queue_gap'] = gap
    return result


class _Run:
    def __init__(self):
        self.battles = defaultdict(list)
        self.health = defaultdict(list)
        self.archives = defaultdict(list)
        self.saved = Counter()
        self.terminal = {}
        self.pressure = defaultdict(list)
        self.recoveries = {}
        self.resets = []
        self.archive_gaps = defaultdict(dict)
        self.fps = defaultdict(dict)
        self.frame_rows = None
        self.receipts = None
        self.errors = []
        self.phases = []
        self.invalid = Counter()

    def read_wpf(self, path, run):
        if not path.exists():
            return
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for line in stream:
                digest.update(line)
                try:
                    row = json.loads(line)
                    if row.get('source') == 'wpf' and row.get('desktop_run_id') == run:
                        hz = _uint(row['qpc_frequency'], 1)
                        maxima = {'wpf.' + phase['phase']: _uint(phase['max_ticks']) * 1000 / hz
                                  for phase in row['phases']}
                        self.phases.append((_utc(row['utc']), maxima))
                except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                    self.invalid[path.name] += 1
        return digest.hexdigest()

    def ingest(self, kind, data):
        if kind == 'game_fps' and self.frame_rows is not None:
            self.frame_rows.append(data)
        if kind == 'game_fps' and data['status'] == 'ok' and data['source'] == 'dxgi_present':
            t, end = _utc(data['window_start_utc']), _utc(data['window_end_utc'])
            value = _uint(data['frame_count'])
            _require(data['duration_ms'] == 1000 and abs(end - t - 1) <= .002
                     and data['fps'] == value, 'invalid_fps_window')
            frames = self.fps[_process(data)]
            _require(frames.setdefault(t, (end, value)) == (end, value), 'conflicting_fps_window')
        elif kind == 'performance_timing':
            maxima = {'collector.' + phase: _uint(row['max_ns']) / 1e6
                      for phase, row in data['phases'].items()}
            self.phases.append((_utc(data['utc']), maxima))
        elif kind == 'lifecycle_observation' and data['kind'] == 'terminal' and data.get('sample'):
            sample = data['sample']
            guard = sample['native_window_guard']
            pid, birth = guard['process_instance_before']
            _require([pid, birth] == guard['process_instance_after'], 'terminal_process_mismatch')
            self.terminal.setdefault((sample['session'], (pid, birth)), sample['observed_at'])
        elif kind == 'lifecycle_observation' and data['kind'] == 'sample':
            sample = data['sample']
            context = sample.get('autochess_context') or {}
            if context and context.get('phase') not in (4, 5, 6):
                return
            guard = sample['native_window_guard']
            pid, birth = guard['process_instance_before']
            _require([pid, birth] == guard['process_instance_after'], 'sample_process_mismatch')
            process = _uint(pid, 1), _uint(birth, 1)
            generation = _uint(data['generation'])
            battle = f"{data['feed']}:{generation}"
            _require(sample['session'] == battle, 'sample_session_mismatch')
            drain = (data.get('events') or {}).get('drain') or {}
            observed = sample['observed_at']
            _require(type(observed) in (int, float) and math.isfinite(observed), 'invalid_observation_time')
            key = (battle, generation, process, context.get('round'), context.get('phase'))
            self.battles[key].append(dict(t=observed, sequence=_uint(data['sequence']),
                clock=sample['game_time'], stage=guard['before'].get('stage_id'), errors=sum(self.invalid.values()),
                positive=(sample.get('sum_damage') or 0) > 0,
                version=drain.get('partial_damage_version'), capability=drain.get('atomic_hp_settlement_version')))
        elif kind == 'archive_ready':
            self.archives[data['battle_id']].append(data.get('event_status'))
            segment = (data.get('metadata') or {}).get('capture_segment') or {}
            for field in ('opening_queue_gap', 'queue_gap'):
                if field in segment:
                    self.archive_gaps[data['battle_id']][field] = _queue_gap(segment[field])
        elif kind == 'event_capture_segment' and data.get('reason') == 'native_event_queue_reset':
            self.resets.append(_queue_reset(data))
        elif kind in ('native_source_diagnostics', 'native_source_diagnostics_checkpoint'):
            # Rotation repeats the last source checkpoint. A recovery reply belongs
            # to the failed epoch, even when every periodic failure_code is zero.
            if 'queue_recovery_code' in data:
                process, t = _process(data), _utc(data['utc'])
                epoch, code = _uint(data['queue_epoch'], 1), _uint(data['queue_recovery_code'], 1)
                _require(epoch < 2**53 and code <= 255, 'invalid_queue_recovery')
                self.recoveries[process, t, epoch, code] = dict(
                    process=process, utc=data['utc'], queue_epoch=epoch, queue_recovery_code=code)
        elif kind == 'history_saved' and data.get('written') is True:
            self.saved[data['battle_id']] += 1
        elif kind == 'capture_health':
            self.health[data['generation']].append(data)
        elif kind in ('native_performance_timing', 'native_capture_pressure'):
            capture = data['async_capture']
            self.pressure[_process(capture)].append((_utc(data['utc']), kind, data))

    def read(self, source, path):
        receipts = self.receipts if source == 'desktop_capture' else None
        if receipts is not None:
            receipts.start_part(path.name)
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for number, line in enumerate(stream, 1):
                digest.update(line)
                if number == 1:
                    continue
                try:
                    if line in (b'\n', b'\r\n'):
                        raise ValueError('sparse line')
                    row = json.loads(line)
                    kind = row['kind']
                    _require((source == 'game_fps') == (kind == 'game_fps'), 'journal_source_mismatch')
                    if receipts is not None:
                        receipts.ingest(kind, row['data'], number)
                    self.ingest(kind, row['data'])
                except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
                    self.invalid[path.name] += 1
                    if self.invalid[path.name] == 1 and len(self.errors) < 12:
                        self.errors.append(f'{path.name}:{number} {exc}')
        return digest.hexdigest()

    def segment(self, key, samples):
        battle, generation, process, rd, phase = key
        first, last = samples[0], samples[-1]
        start, end = first['t'], last['t']
        issues = []
        if any(a['sequence'] + 1 != b['sequence'] or a['t'] >= b['t']
               for a, b in zip(samples, samples[1:])):
            issues.append('discontinuous_lifecycle')
        profile = first['version'], first['capability']
        if profile not in ((7, None), (8, 5), (8, 6), (8, 7), (8, 8)) or any(
                type(s['version']) is not int or (s['capability'] is not None and type(s['capability']) is not int)
                or (s['version'], s['capability']) != profile for s in samples):
            issues.append('mixed_or_unverified_profile')
        archive = self.archives[battle]
        if archive != ['finished'] or self.saved[battle] != 1:
            issues.append('archive_incomplete')
        fps = _fps(self.fps[process], start, end)
        # Ordinary maps expose an independent cumulative total. AutoChess has
        # events-only projections, so retain its full per-round observation range.
        contact = next((s['t'] for s in samples if s['positive']), None)
        terminal = self.terminal.get((battle, process))
        contact_fps = None
        if phase is None and contact is not None and terminal and terminal >= end:
            contact_fps = _fps(self.fps[process], contact, terminal)
        if not fps['continuous']:
            issues.append('fps_incomplete')
        if fps['below_45']:
            issues.append('low_fps_review')

        health = [h for h in self.health[generation] if start <= _utc(h['utc']) <= end + MAX_INTERVAL]
        recoveries = [h['gap_ms'] for h in health if h['phase'] == 'recovered']
        stale = sum(h['phase'] == 'stale' for h in health)
        gap = max((b['t'] - a['t'] for a, b in zip(samples, samples[1:])), default=None)
        if stale or recoveries or (gap is not None and gap > 2):
            issues.append('freshness_review')
        rows = [(t, kind, d) for t, kind, d in self.pressure[process] if start <= t <= end]
        timings = [(t, d) for t, kind, d in rows if kind == 'native_performance_timing']
        pressure = [d['async_capture'] for _, _, d in rows]
        codes = sorted({code for pid, t, _, code in self.recoveries if pid == process and start <= t <= end})
        gaps = self.archive_gaps[battle]
        if codes:
            issues.append('queue_recovery')
        if gaps:
            issues.append('queue_reset')
        try:
            _require(first['errors'] == last['errors'], 'invalid_capture_rows')
            _require('discontinuous_lifecycle' not in issues, 'discontinuous_lifecycle')
            _require('mixed_or_unverified_profile' not in issues, 'mixed_or_unverified_profile')
            _require(not codes, 'queue_recovery')
            _require(all(p.get('available') is True and _uint(p['failure_code']) == 0
                         and not p.get('queue_failure') for p in pressure), 'queue_failure')
            _require(len({p['queue_epoch'] for p in pressure}) <= 1, 'queue_reset')
            budget = measure(timings, start, end)
            # A reset may fall entirely between two sample windows. Retain
            # measured work and stronger failures, never certify a partial span.
            if gaps and budget['status'] == 'within_budget':
                budget.update(status='insufficient_evidence', reason='queue_reset')
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            budget = dict(status='insufficient_evidence', reason=str(exc))
        if budget['status'] != 'within_budget':
            issues.append(budget['status'])
        return dict(battle=battle, generation=generation, process=process, round=rd, phase=phase,
                    stage=first['stage'], version=first['version'], capability=first['capability'],
                    start=start, end=end, observed_seconds=end-start, samples=len(samples),
                    near_origin=first['clock'] < 5, budget=budget, fps=fps, contact_to_terminal_fps=contact_fps,
                    health=dict(stale=stale, recovered=len(recoveries), max_reported_gap_ms=max(recoveries, default=None),
                                max_observation_interval_s=gap,
                                reported_excess_ms=sum(max(0, age - 2000) for age in recoveries)),
                    queue=dict(snapshots=len(pressure), recovery_codes=codes, **gaps,
                               max_pending=max((p['captured_prefix_lag_records'] for p in pressure
                                                if 'captured_prefix_lag_records' in p), default=None),
                               max_unpublished=max((p['processed_ticket'] - p['published_ticket'] for p in pressure
                                                    if 'processed_ticket' in p and 'published_ticket' in p), default=None)),
                    auxiliary=_auxiliary(pressure, self.phases, start, end),
                    archive=archive, history_writes=self.saved[battle], review=issues)


def _align_present_counters(summary, segment, timings):
    """Overlap in journal UTC only. Never assign a callback to a specific frame."""
    if summary['coverage'] != 'complete' or segment['budget']['status'] not in ('within_budget', 'over_budget'):
        return dict(status='insufficient_evidence')
    if segment['budget']['missing_draw_windows'] or segment['queue']['recovery_codes'] or 'queue_reset' in segment['review']:
        return dict(status='insufficient_evidence')
    # Only use consecutive snapshots already checked by measure(). A short
    # interval without draws is unknown even if a five-second span is valid.
    points = [(t, *_snapshot(c)) for t, c in timings]
    buckets, times = [], [p[0] for p in points]
    for i, (left, right) in enumerate(zip(points, points[1:])):
        result = _window(left, right)
        counter = timings[i + 1][1]
        buckets.append(dict(start=left[0], end=right[0], long_intervals=[], touches_boundary=[],
                            callback_ms_s=result['ms_s'] if result and result['samples'] else None,
                            lag_records=counter.get('captured_prefix_lag_records')))
    # The Present clock projection has a bounded error. The response time of
    # a native poll is NOT the exact time at which the counter was captured.
    error = summary['max_utc_error_us'] / 1_000_000
    outside = []
    for index, frame in enumerate(summary['long_frames']):
        end = _utc(frame['end_utc'])
        begin = end - frame['ticks'] / frame['frequency']
        lo, hi = begin - error, end + error
        if lo < times[0] or hi > times[-1]:
            outside.append(index)
        for j in range(max(0, bisect_left(times, lo) - 1), min(len(buckets), bisect_left(times, hi))):
            bucket = buckets[j]
            if bucket['end'] <= lo:
                continue
            field = 'long_intervals' if bucket['start'] <= lo and hi <= bucket['end'] else 'touches_boundary'
            bucket[field].append(index)
    groups = {}
    for name, impacted in (('with_long_intervals', True), ('without_long_intervals', False)):
        # A gap intersecting the edge of a bucket cannot be a clean control.
        values = [b['callback_ms_s'] for b in buckets if b['callback_ms_s'] is not None
                  and not b['touches_boundary'] and bool(b['long_intervals']) == impacted]
        groups[name] = dict(windows=len(values), median_ms_s=median(values) if values else None)
    return dict(status='descriptive_only', buckets=buckets, outside_indices=outside, **groups)


def _present_report(logs, segments, target_fps, skipped):
    # The collector uses a different, vendored package named "tools".
    # Load the offline helpers beside this file without changing sys.path.
    frames = run_path(str(Path(__file__).with_name('audit_frame_times.py')))['audit']

    def period(process, start, end):
        if end <= start:
            return dict(coverage='incomplete', issues={'empty_observation': 1})
        try:
            result = frames(logs.frame_rows, *process, datetime.fromtimestamp(start, timezone.utc).isoformat(),
                            datetime.fromtimestamp(end, timezone.utc).isoformat(), target_fps=target_fps, bracket=True)
        except (OverflowError, OSError, KeyError, TypeError, ValueError, AttributeError) as error:
            return dict(coverage='incomplete', issues={'malformed_timeline': 1}, detail=str(error))
        if logs.invalid or skipped:
            result.update(coverage='incomplete', frames=None)
            result['issues']['unverified_journal_rows_or_parts'] = 1
        return result

    transitions = []
    previous = {}
    for segment in sorted(segments, key=lambda row: row['start']):
        process = segment['process']
        start, end = segment['start'], segment['end']
        detail = period(process, start, end)
        segment['frame_times'] = detail
        timings = [(t, row['async_capture']) for t, kind, row in logs.pressure[process]
                   if kind == 'native_performance_timing' and start <= t <= end]
        segment['frame_alignment'] = _align_present_counters(detail, segment, timings)
        old = previous.get(process)
        if old and old['end'] < start:
            transitions.append(dict(process=process, previous_generation=old['generation'],
                                    next_generation=segment['generation'], start=old['end'], end=start,
                                    frame_times=period(process, old['end'], start)))
        if old is None or old['end'] <= end:
            previous[process] = segment
    return dict(target_fps=target_fps, between_observations=transitions,
                scope='DXGI Present completion intervals. Gaps can overlap phase edges. '
                      'UTC counter windows describe coincidence only, not individual frame costs or causation.')


def audit(runtime, supplements=(), run_id=None, *, frame_target_fps=None, event_receipts=False):
    run, head, selected, skipped = _files([runtime, *supplements], run_id)
    logs = _Run()
    if event_receipts:
        receipts = run_path(str(Path(__file__).with_name('audit_event_receipts.py')))
        logs.receipts = receipts['EventReceipts']()
    if frame_target_fps is not None:
        _require(type(frame_target_fps) is int and 1 <= frame_target_fps <= 512, 'invalid frame target')
        logs.frame_rows = []
    hashes = {}
    for (source, name), copies in sorted(selected.items()):
        hashes[name] = logs.read(source, copies[0][0])
        for duplicate, _ in copies[1:]:
            digest = hashlib.sha256()
            with duplicate.open('rb') as f:
                for block in iter(lambda: f.read(1 << 20), b''):
                    digest.update(block)
            _require(digest.hexdigest() == hashes[name], 'conflicting copies of ' + name)
    wpf = runtime / 'wpf-performance.jsonl'
    wpf_digest = logs.read_wpf(wpf, run)
    if wpf_digest:
        hashes[wpf.name] = wpf_digest
    segments = [logs.segment(key, values) for key, values in logs.battles.items()]
    warnings = list(logs.errors)
    if not segments:
        warnings.append('no detailed combat samples, enable debug logging for native PC capture')
    if skipped:
        warnings.append('headerless parts excluded')
    if logs.recoveries or logs.resets:
        warnings.append('native queue recovery or reset observed, including outside combat sample windows')
    report = dict(schema=1, run_id=run, build=head, measurement='sampled_capture_only',
                requires_independent_review=True,
                queue_recoveries=list(logs.recoveries.values()), queue_resets=logs.resets,
                limits=dict(mean_ms_s=MEAN_LIMIT, peak_ms_s=BURST_LIMIT, peak_span_s=BURST_SECONDS),
                warnings=warnings, invalid_rows=logs.invalid, skipped=skipped, segments=segments, sha256=hashes)
    if logs.receipts is not None:
        report['event_receipts'] = logs.receipts.report(incomplete=bool(logs.invalid or skipped or logs.resets))
    if frame_target_fps is not None:
        report['present'] = _present_report(logs, segments, frame_target_fps, skipped)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('--supplement', action='append', type=Path, default=[])
    parser.add_argument('--run-id', help='required when multiple desktop runs are present')
    parser.add_argument('--event-receipts', action='store_true',
                        help='verify sequenced producer ACKs against the observed lifecycle prefixes')
    parser.add_argument('--frame-target-fps', type=int,
                        help='also align Present intervals using the configured game frame target')
    parser.add_argument('--output', type=Path, help='write JSON here instead of stdout')
    args = parser.parse_args(argv)
    try:
        report = audit(args.runtime, args.supplement, args.run_id, frame_target_fps=args.frame_target_fps,
                       event_receipts=args.event_receipts)
        result = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        if args.output:
            args.output.write_text(result + '\n', encoding='utf-8')
        else:
            print(result)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    # A successful audit can report over-budget costs. Never infer L2 from process exit.
    return 0


if __name__ == '__main__':
    sys.exit(main())
