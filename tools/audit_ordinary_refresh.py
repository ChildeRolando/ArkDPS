"""Audit one frozen ordinary desktop run. Never infer an accepted sample from RPC success."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import median


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _number(value):
    _check(type(value) in (float, int) and isfinite(value) and value >= 0, 'invalid timestamp or duration')
    return value


def _describe(values):
    values = sorted(values)
    if not values:
        return dict(count=0)
    return dict(count=len(values), median=median(values), p95=values[ceil(.95 * len(values)) - 1],
                maximum=values[-1])


def _records(directory, manifest):
    files = sorted(directory.glob('wpf-*-part-*.jsonl'))
    _check(files and len({p.name.rsplit('-part-', 1)[0] for p in files}) == 1, 'expected one capture run')
    for part, path in enumerate(files, 1):
        _check(path.name.endswith(f'-part-{part:06d}.jsonl'), 'missing capture part')
        digest = sha256()
        with path.open('rb') as stream:
            header = stream.readline()
            digest.update(header)
            record = json.loads(header)
            data = record['data']
            _check(record['kind'] == 'log_header' and data['source'] == 'desktop_capture'
                   and data['debug_mode'] is True, 'need a complete debug capture')
            identity = data['desktop_run_id'], data['build']['head']
            _check(all(isinstance(v, str) and v for v in identity), 'missing run or build')
            if part == 1:
                manifest.update(run=identity[0], head=identity[1], parts={})
            _check(identity == (manifest['run'], manifest['head']), 'mixed desktop runs')
            for line in stream:
                digest.update(line)
                _check(line.endswith(b'\n'), 'truncated capture')
                record = json.loads(line)
                _check(record['kind'] not in ('log_header', 'debug_mode'), 'incomplete capture')
                yield record['kind'], record['data']
        manifest['parts'][path.name] = digest.hexdigest()


def _inspect_waits(trace, waits, left, right):
    """Record the wait even when no fresh RPC follows it."""
    for pos, row in enumerate(trace):
        if 'retry_wait' not in row:  # Version 1 has only per-mark timings.
            continue
        following = trace[pos + 1] if pos + 1 < len(trace) else None
        retried = following is not None and following['attempt'] > 1
        wait = row['retry_wait']
        if wait is None:
            _check(not retried, 'retry without a recorded wait')
            continue
        _check(following and row['attempt'] < 3 and row['outcome'] != 'sample', 'orphan wait')
        start, due, woke = (_number(wait[k]) for k in ('start', 'due', 'woke'))
        target = wait['target']
        if target is not None:
            _check(row['start'] < _number(target) < row['burst'] + .040, 'retry target outside burst')
        if 'opening_frames' in wait or 'opening_seconds' in wait:
            elapsed = _number(wait.get('opening_seconds'))
            delta = wait.get('opening_frames')
            _check(target is not None and type(delta) is int and delta >= 12 and 0 < elapsed <= 2.
                   and 55 * elapsed <= delta <= 65 * elapsed, 'invalid opening clock progress')
            _check(type(left['frame']) is int and type(right['frame']) is int
                   and 0 <= left['frame'] < left['frame'] + delta <= right['frame']
                   and elapsed <= right['clock'] - left['clock'] + 1e-6,
                   'opening clock outside accepted samples')
            phase = row.get('stage')
            if row['outcome'] == 'native_clock_busy' and (row.get('native_window') or {}).get('clock') == 1:
                ticks = 1.5
            elif row['outcome'] == 'event_barrier_busy' and phase in ('ordinary_opening', 'guarded_events'):
                ticks = 1.25 if phase == 'ordinary_opening' else 1 + 2/3
            else:
                raise ValueError('opening progress without crossing')
            _check(abs(target - min(row['burst'] + .038, row['start'] + ticks / 60)) <= 1e-6,
                   'wrong opening clock target')
        _check(row['finish'] <= start <= woke <= following['start'] and
               abs(due - max(start + .005, target or 0)) <= 1e-6, 'invalid retry deadline')
        check = wait['checked']
        if check is None:
            _check(not retried, 'unchecked retry')
            outcome = 'interrupted'
        else:
            _check(woke <= _number(check) <= following['start'], 'invalid admission clock')
            if check - row['burst'] < .040:
                _check(retried and check == following['start'], 'unmatched admitted retry')
                outcome = 'admitted'
            else:
                _check(not retried, 'admitted expired retry')
                if due - row['burst'] >= .040:
                    outcome = 'due_after_budget'
                elif woke - row['burst'] >= .040:
                    outcome = 'expired_at_wake'
                else:
                    outcome = 'expired_at_check'
        waits['paced' if target is not None else 'rest'].append((outcome, wait))


def _summarize_waits(rows):
    return dict(count=len(rows), outcomes=Counter(k for k, _ in rows),
                opening_hints=sum('opening_frames' in r for _, r in rows),
                scheduled_ms=_describe(1000 * (r['due'] - r['start']) for _, r in rows),
                wake_minus_due_ms=_describe(1000 * (r['woke'] - r['due']) for _, r in rows),
                check_after_wake_ms=_describe(1000 * (r['checked'] - r['woke'])
                                              for _, r in rows if r['checked'] is not None))


def _details(pairs, attempts):
    outcomes, stages, shape = Counter(), Counter(), Counter()
    elapsed, late, spans, transport, clocks = [], [], [], [], []
    groups = failed = matched = named = marks = incomplete = 0
    waits = {'paced': [], 'rest': []}
    offered = wait_traces = 0
    errors = Counter()
    for sample, following in pairs:
        requests = following['marks']
        marks += len(requests)
        named += sum(r.get('sampling') in ('fresh', 'confirm') for r in requests)
        errors.update(r['outcome'] for r in requests if r['outcome'] != 'success')
        transport.extend(_number(r['transport_ms']) for r in requests)
        # All requests between the two observations, including rejected retries.
        if not attempts.get(sample['sequence']):
            continue
        trace = attempts[sample['sequence']]
        if [a['outcome'] == 'sample' for a in trace] != [False] * (len(trace) - 1) + [True]:
            continue
        _inspect_waits(trace, waits, sample, following)
        if all('retry_wait' in row for row in trace):
            wait_traces += 1
            offered += sum(row['offered_opening'] for row in trace)
        offset = 0
        previous = None
        bursts = 0
        for row in trace:
            start, finish, burst = map(_number, (row['start'], row['finish'], row['burst']))
            index = row['attempt']
            _check(type(index) is int and 1 <= index <= 3 and burst <= start <= finish
                   and start - burst < .040, 'impossible attempt window')
            if index == 1:
                _check(start == burst, 'burst has no opening')
                bursts += 1
            else:
                _check(previous and burst == previous['burst'] and index == previous['attempt'] + 1,
                       'missing attempt in burst')
            end = offset
            while end < len(requests) and requests[end]['started_perf_counter'] <= finish:
                _check(requests[end]['started_perf_counter'] >= start, 'mark outside attempt')
                end += 1
            batch = requests[offset:end]
            offset = end
            phases = [r.get('sampling') for r in batch]
            shape['+'.join(p or 'unknown' for p in phases) or 'no_mark'] += 1
            if phases == ['fresh', 'confirm']:
                spans.append(1000 * (batch[1]['started_perf_counter'] - batch[0]['started_perf_counter']))
            for r in batch:
                if 'retry_elapsed_ms' in r:
                    delta = _number(r['retry_elapsed_ms'])
                    _check(index > 1 and r.get('sampling') == 'fresh'
                           and abs((start - previous['start']) * 1000 - delta) <= .001, 'unbound retry')
                    due = _number(r['retry_due_ms'])
                    if 'retry_wait' in previous:
                        wait = previous['retry_wait']
                        _check(wait and wait['target'] is not None and
                               abs((wait['due'] - previous['start']) * 1000 - due) <= .001 and
                               abs((wait['target'] - previous['start']) * 1000
                                   - _number(r['retry_target_ms'])) <= .001, 'mark schedule changed')
                    elapsed.append(delta)
                    late.append(delta - due)
            outcome = row['outcome']
            if outcome == 'sample' and (not phases or phases[-1] != 'confirm'
                                        or batch[-1]['outcome'] != 'success'):
                incomplete += 1
            outcomes[outcome] += 1
            if 'stage' in row:
                stages[row['stage']] += 1
            window = row.get('native_window', {})
            if window.get('clock') and 'window_us' in window:
                clocks.append(_number(window['window_us']) / 1000)
            previous = row
        _check(offset == len(requests), 'unmatched mark')
        matched += 1
        groups += bursts
        failed += bursts - 1
    seconds = sum(y['at'] - x['at'] for x, y in pairs)
    events = [y['events'] for x, y in pairs]
    # Accumulate every logged request, including retries. This is elapsed
    # transport time per observed second, not CPU time or a frame-time loss.
    transport_total = sum(transport) if transport else None
    return dict(pairs=len(pairs), marks=marks, named_marks=named, mark_failures=errors,
                missing_final_confirm=incomplete,
                events_per_second=sum(events) / seconds if seconds and None not in events else None,
                marks_per_sample=marks / len(pairs) if pairs else None,
                marks_per_second=marks / seconds if seconds else None,
                observed_pair_seconds=seconds if pairs else None,
                mark_transport_total_ms=transport_total,
                mark_transport_ms_per_second=transport_total / seconds if seconds and transport else None,
                samples_per_second=len(pairs) / seconds if seconds else None,
                trace_pairs=matched, bursts=groups if matched else None, failed_bursts=failed if matched else None,
                wait_trace_pairs=wait_traces, offered_openings=offered if wait_traces else None,
                waits={k: _summarize_waits(v) for k, v in waits.items()} if wait_traces else None,
                outcomes=outcomes, stages=stages, requests_per_attempt=shape, mark_transport_ms=_describe(transport),
                paced_ms=_describe(elapsed), wake_minus_due_ms=_describe(late),
                fresh_to_confirm_ms=_describe(spans), rejected_clock_window_ms=_describe(clocks))


def _speed_changes(pairs, attempts, traced, issues):
    """Keep both edges of a transition separate from established double speed."""
    groups = {'into_double': [], 'first_double_pair': [], 'following_double': []}
    for i, (x, y) in enumerate(pairs):
        if not y['double']:
            continue
        if x['slow']:
            groups['into_double'].append((x, y))
        elif x['double']:
            first = i > 0 and pairs[i-1][0]['slow']
            groups['first_double_pair' if first else 'following_double'].append((x, y))
    result = dict(active_trace=traced)
    for key, subset in groups.items():
        detail = _details(subset, attempts)
        detail['observed_ms'] = _describe(1000 * (y['at'] - x['at']) for x, y in subset)
        detail['over_one_second'] = [y['sequence'] for x, y in subset if y['at'] - x['at'] > 1]
        if traced and (detail['wait_trace_pairs'] != len(subset) or detail['trace_pairs'] != len(subset)
                       or detail['missing_final_confirm'] or detail['marks'] != detail['named_marks']
                       or any(w['outcomes']['interrupted'] for w in (detail['waits'] or {}).values())):
            issues['incomplete_transition_evidence'] += 1
        result[key] = detail
    return result


def analyze(records):
    samples, attempts, marks = [], defaultdict(list), []
    health, issues = Counter(), Counter()
    last_attempt = last_request = -1
    scopes = set()
    observed = None
    ended = archived = stopped = False
    for kind, data in records:
        if kind == 'native_hook_request_timing':
            at = _number(data['started_perf_counter'])
            _check(at >= last_request, 'unordered request timing')
            last_request = at
            if data['op'] == 'mark':
                marks.append(data)
        elif kind == 'native_sample_attempts':
            version = data['version']
            _check(type(version) is int and version in (1, 2) and 1 <= len(data['attempts']) <= 8,
                   'unsupported trace')
            scope = data.get('scope')
            _check(scope is None or (version == 2 and scope == 'ordinary_active'), 'unexpected attempt scope')
            scopes.add(scope)
            _check(len(scopes) == 1, 'mixed attempt scope')
            if data['dropped'] != 0:
                issues['dropped_attempts'] += 1
            for row in data['attempts']:
                wait = row.get('retry_wait')
                if wait and ('opening_frames' in wait or 'opening_seconds' in wait):
                    _check(scope == 'ordinary_active', 'opening progress needs active trace')
                _check(('retry_wait' in row) == (version == 2) and
                       (version == 1 or type(row['offered_opening']) is bool), 'incomplete wait evidence')
                _check(_number(row['start']) >= last_attempt, 'overlapping attempt trace')
                last_attempt = _number(row['finish'])
                attempts[row['previous']].append(row)
        elif kind == 'lifecycle_observation' and data['kind'] == 'sample':
            sample = data['sample']
            metadata = sample['battle_metadata']
            stage = metadata['stage_id']
            identity = data['feed'], data['generation'], sample['session'], stage
            _check(not ended and (observed is None or observed == identity)
                   and metadata['platform'] == 'native_pc' and stage and 'AUTOCHESS' not in stage.upper(),
                   'expected one ordinary PC battle')
            observed = identity
            at = _number(sample['observed_at'])
            clock = _number(sample['captured_monotonic'])
            if samples:
                prev = samples[-1]
                _check(at > prev['at'] and clock > prev['clock'], 'sample time regressed')
                if data['sequence'] != prev['sequence'] + 1:
                    issues['discontinuous_samples'] += 1
                if not marks:
                    issues['missing_marks'] += 1
            batch = ((data.get('events') or {}).get('drain') or {}).get('events')
            samples.append(dict(sequence=data['sequence'], at=at, clock=clock, marks=marks, frame=sample.get('frame'),
                                events=len(batch) if type(batch) is list else None,
                                slow=type(sample['speed']) is int and sample['speed'] in (0, 1)
                                     and sample['state'] == 2 and sample['paused'] is False,
                                double=sample['speed'] == 2 and sample['state'] == 2 and sample['paused'] is False))
            marks = []
        elif kind == 'lifecycle_observation' and data['kind'] == 'end' and observed:
            ended = (data['feed'], data['generation']) == observed[:2]
        elif kind == 'capture_health' and observed and data.get('generation') == observed[1]:
            health[data['phase']] += 1
        elif kind == 'archive_ready' and observed and data['generation'] == observed[1]:
            archived = data['event_status'] == 'finished' and not data.get('event_error')
        elif kind == 'worker_stopped':
            stopped = data.get('cleanup_ok') is True and data.get('pending_history_count') == 0
        elif kind in ('capture_error', 'history_error', 'native_hook_request_failed'):
            issues[kind] += 1
    _check(len(samples) >= 2, 'insufficient samples')
    pairs = list(zip(samples, samples[1:]))
    double = [(x, y) for x, y in pairs if x['double'] and y['double']]
    # Match the frozen dev.45 convention. The tail includes all speeds after
    # the first double-speed point in the final 45 s, including pauses.
    start = next((s['at'] for s in samples if s['double'] and s['at'] >= samples[-1]['at'] - 45), None)
    tail = [(x, y) for x, y in pairs if start is not None and x['at'] >= start]
    detail = _details(double, attempts)
    changes = _speed_changes(pairs, attempts, 'ordinary_active' in scopes, issues)
    if not double or not tail:
        issues['insufficient_speed_coverage'] += 1
    if detail['waits'] and (detail['wait_trace_pairs'] != len(double) or
                            any(item['outcomes']['interrupted'] for item in detail['waits'].values())):
        issues['incomplete_wait_evidence'] += 1
    if not ended or not archived or not stopped:
        issues['incomplete_run'] += 1
    if (detail['trace_pairs'] != len(double) or detail['marks'] != detail['named_marks']
            or detail['missing_final_confirm']):
        issues['incomplete_attempt_evidence'] += 1
    intervals = {label: _describe(1000 * (y['at'] - x['at']) for x, y in subset)
                 for label, subset in [('all', pairs), ('double', double), ('tail', tail)]}
    over = [y['sequence'] for x, y in pairs if y['clock'] - x['clock'] > 2]
    return dict(stage=observed[3], samples=len(samples), double_speed=detail, observed_interval_ms=intervals,
                speed_changes=changes,
                captured_interval_ms=_describe(1000 * (y['clock'] - x['clock']) for x, y in pairs),
                captured_over_2s=over, health=health, issues=issues, complete=not issues,
                fresh_within_2s=None if issues else not (over or health['stale'] or health['still_stale']),
                scope='ordinary refresh only; check replay, inputs, terminal, rendering and FPS separately')


def audit(directory):
    manifest = {}
    return dict(analyze(_records(directory, manifest)), source=manifest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = audit(args.captures)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(text + '\n')
    else:
        print(text)
