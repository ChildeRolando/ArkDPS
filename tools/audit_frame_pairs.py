"""Pre-register and check four-configuration, five-block frame experiments.

This is an offline consistency check. Exit, reset, input and trajectory
attestations must also be verified against the experiment records.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median

if __package__:
    from .audit_frame_times import audit, utc
else:
    from audit_frame_times import audit, utc


# Four balanced orders plus a reversed control. No adjacent runs of one
# configuration inside a block. The order belongs to the frozen plan.
ORDER = ['game off v8c5 v7', 'off v7 game v8c5', 'v7 v8c5 off game',
         'v8c5 game v7 off', 'v7 v8c5 off game']
CONTRASTS = (('game', 'v8c5'), ('game', 'off'), ('off', 'v7'), ('v7', 'v8c5'))
CONDITIONS = ('setup_sha256', 'initial_sha256', 'trajectory_sha256', 'observer_sha256')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fingerprint(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value)


def _measure(run, design, folder):
    # Resolve only local experiment artifacts. Hash the same bytes we parse.
    rows, sources = [], []
    for item in run['journals']:
        path = (folder / item['file']).resolve()
        require(path.is_relative_to(folder) and path.suffix == '.jsonl' and path.is_file(), 'invalid journal path')
        blob = path.read_bytes()
        digest = sha256(blob).hexdigest()
        require(blob.endswith(b'\n') and digest == item['sha256'] and digest not in sources,
                'journal truncated, reused or changed')
        sources.append(digest)
        for line in blob.splitlines():
            record = json.loads(line)
            if record.get('kind') == 'game_fps':
                rows.append(record['data'])
    pid, birth = run['pid'], run['birth']
    require(rows and all(r.get('pid') == pid and r.get('process_created_filetime') == birth
                         for r in rows if r.get('source') == 'dxgi_present' and r.get('pid') is not None),
            'expected journals from a single process instance')
    fps = design['target_fps']
    metrics = {}
    prior = None
    for phase in run['phases']:
        name = phase['name']
        begin, end = utc(phase['start']), utc(phase['end'])
        require(name not in metrics and (prior is None or prior <= begin), 'phase ordering')
        prior = end
        summary = audit(rows, pid, birth, phase['start'], phase['end'], target_fps=fps)
        require(summary['coverage'] == 'complete', f"incomplete {name} timeline: {summary['issues']}")
        seconds = summary['timeline_windows']
        require(seconds >= 2 and summary['intervals'] >= 100, f'insufficient frame intervals in {name}')
        require(max(summary['first_offset_ms'], summary['last_offset_ms']) < 2000 / fps,
                f'censored long gap in {name}')
        metrics[name] = dict(p95_ms=summary['p95_ms'], p99_ms=summary['p99_ms'], max_ms=summary['max_ms'],
                             long_per_minute=60 * summary['long_count'] / seconds,
                             longest_run=summary['longest_long_run'], long_count=summary['long_count'],
                             zero_seconds=summary['zero_present_seconds_max'],
                             fps=summary['frames'] / seconds, duration_s=(end - begin).total_seconds())
    require(list(metrics) == design['phases'], 'phase mismatch')
    return dict(config=run['config'], sources=sources, pid=pid, birth=birth,
                start=run['phases'][0]['start'], end=run['phases'][-1]['end'], metrics=metrics)


def _runs(inputs, design, folder, order, *, prior=None, used=()):
    require([r['config'] for r in inputs] == order, 'missing runs, wrong order or budget exceeded')
    unique = set()
    sources = {digest for prior_row in used for digest in prior_row['sources']}
    prior_ids = {(v['pid'], v['birth']) for v in used}
    output = []
    for run in inputs:
        require(run['normal_exit'] is True and run['reset_verified'] is True, 'unsafe exit or unknown reset')
        require(all(run[k] == design[k] for k in CONDITIONS), 'setup, initial state, trajectory or observer changed')
        require(run['head'] == (None if run['config'] == 'game' else design['head']), 'candidate changed')
        row = _measure(run, design, folder.resolve())
        identity = row['pid'], row['birth']
        require(identity not in unique and identity not in prior_ids and not sources.intersection(row['sources']),
                'reused process or input')
        unique.add(identity)
        sources.update(row['sources'])
        require(prior is None or utc(row['start']) > prior, 'runs overlap or predate plan')
        prior = utc(row['end'])
        output.append(row)
    return output


def _limits(fps):
    # Operational ceilings, NOT confidence bounds derived from candidate data.
    period = 1000 / fps
    return dict(p95_ms=.03 * period, p99_ms=.06 * period, max_ms=.25 * period, long_per_minute=1.,
                longest_run=1, zero_seconds=1, fps=.5, duration_pct=1.)


def _delta(base, test, key):
    if key == 'duration_pct':
        # Symmetric relative change at fixed logical progress, including transitions.
        a, b = base['duration_s'], test['duration_s']
        return 200 * (b - a) / (a + b)
    return test[key] - base[key]


def freeze(spec, folder, now):
    design = spec['design']
    require(design['scenario'] in ('ordinary', 'garrison4') and all(fingerprint(design[k]) for k in CONDITIONS)
            and re.fullmatch('[0-9a-f]{40}', design['head']) and type(design['target_fps']) is int
            and 1 <= design['target_fps'] <= 512, 'invalid reference')
    expected = ['main'] if design['scenario'] == 'ordinary' else ['r12', 'r13', 'r14', 'r15']
    require(set(expected + ['transition', 'idle']) <= set(design['phases']), 'missing required phase')
    # The last two are the two budgeted preflights. Never spend new game
    # sessions on a missing independent archive or use the trials as noise.
    history = spec['history']
    require(history and len(spec['preflight']) == 2, 'require prior independent evidence and two preflights')
    controls = _runs(history + spec['preflight'], design, folder, ['game'] * (len(history) + 2))
    require(utc(controls[-1]['end']) < now, 'control runs must precede freeze')
    limits = _limits(design['target_fps'])
    noise = {}
    for phase in design['phases']:
        points = [r['metrics'][phase] for r in controls]
        noise[phase] = {k: max(abs(_delta(a, b, k)) for a in points for b in points) for k in limits}
        for k, limit in limits.items():
            require(noise[phase][k] < limit, f'game-only noise exceeds {phase} {k} margin')
    return dict(version=1, frozen_utc=now.isoformat(), design=design, order=ORDER, controls=controls,
                independent_noise=noise, margins=limits, prior_count=len(history))


def compare(plan, inputs, folder):
    design = plan['design']
    require(plan['version'] == 1 and plan['order'] == ORDER and plan['margins'] == _limits(design['target_fps']),
            'unsupported plan or changed margins')
    trials = _runs(inputs, design, folder, ' '.join(ORDER).split(), prior=utc(plan['frozen_utc']),
                   used=plan['controls'])
    blocks = [{r['config']: r['metrics'] for r in trials[i:i + 4]} for i in range(0, 20, 4)]
    checks, problems = {}, []
    for before, after in CONTRASTS:
        key = f'{after}_minus_{before}'
        checks[key] = {}
        for phase in design['phases']:
            pairs = [(b[before][phase], b[after][phase]) for b in blocks]
            metrics = {}
            for name, margin in plan['margins'].items():
                values = [_delta(left, right, name) for left, right in pairs]
                # Five independent blocks. At either non-equivalence boundary,
                # P(all five strictly inside that side) <= 2^-5. Ties fail.
                within = min(values) > -margin and max(values) < margin
                metrics[name] = dict(deltas=values, median=median(values), low=min(values), high=max(values),
                                     equivalent=within)
                if not within:
                    problems.append([key, phase, name, 'outside_or_inconclusive'])
            extra = [i for i, (a, b) in enumerate(pairs, 1)
                     if any(b[k] > a[k] for k in ('long_count', 'longest_run', 'zero_seconds'))]
            if extra:
                problems.append([key, phase, 'additional_long_frames', 'repeated' if len(extra) >= 2 else 'isolated'])
            checks[key][phase] = dict(metrics=metrics, extra_blocks=extra)
    return dict(version=1, design=design, blocks=5, trials=trials, checks=checks, problems=problems,
                status='investigate' if problems else 'within_frozen_margins',
                scope='Recorded Present completions only. Requires independent blocks and verified run attestations.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('freeze', 'compare'))
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--pin')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raw = args.manifest.read_bytes()
    manifest = json.loads(raw)
    folder = args.manifest.parent
    if args.action == 'freeze':
        result = freeze(manifest, folder, datetime.now(timezone.utc))
    else:
        if not args.plan or not args.pin:
            parser.error('comparison requires a separately pinned plan')
        plan = args.plan.read_bytes()
        require(sha256(plan).hexdigest() == args.pin, 'plan digest changed')
        result = compare(json.loads(plan), manifest['runs'], folder)
        result['plan_sha256'] = args.pin
    result['manifest_sha256'] = sha256(raw).hexdigest()
    blob = (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf8')
    with args.output.open('xb') as stream:
        stream.write(blob)
    print(json.dumps(dict(status=result.get('status', 'frozen'), sha256=sha256(blob).hexdigest())))
    return 2 if result.get('problems') else 0


if __name__ == '__main__':
    raise SystemExit(main())
