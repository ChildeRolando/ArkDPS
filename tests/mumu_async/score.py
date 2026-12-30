"""Verify one released owned arithmetic run offline and summarize its six matched groups."""
import argparse
import json
from pathlib import Path
from statistics import median
import subprocess

if __package__:
    from .oracle import validate
else:
    from oracle import validate


ROOT = Path(__file__).resolve().parents[2]
BACKENDS = ('plain', 'js', 'native')
PAIRS = 6
ITERATIONS = 64
CONTROLS = {
    'delayed': (0xffffffff, 3, 2, 64),
    'overflow': (7, 2, 2, 4),
    'reject': (7, 2, 3, 64),
    'recovered': (7, 2, 1, 64),
}
EXPECTED = {(f'pair-{i}', backend): (37 + i * 100, ITERATIONS, int(backend != 'plain'), 1024)
            for i in range(PAIRS) for backend in BACKENDS}
EXPECTED.update({(name, 'native'): spec for name, spec in CONTROLS.items()})
JOURNAL = """
const fs = require('node:fs'), vm = require('node:vm');
const files = ['event_probe_store.js', 'native_pc/native_event_runtime/publication.js',
               'tests/mumu_async/journal.js'];
const context = vm.createContext({});
vm.runInContext(files.map(p => fs.readFileSync(p, 'utf8')).join('\\n'), context);
const reports = JSON.parse(fs.readFileSync(0, 'utf8')).map(rows => context.verifyOwnedJournal(rows));
process.stdout.write(JSON.stringify(reports));
"""


def _expect(data, **fields):
    if type(data) is not dict:
        raise ValueError('expected a JSON object')
    for key, expected in fields.items():
        if key not in data or type(data[key]) is not type(expected) or data[key] != expected:
            raise ValueError(f'{key} must equal {expected!r}')


def _integer(data, key, low=1, high=0x7fffffff):
    value = data.get(key)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'invalid {key}')
    return value


def _check_case(case, spec, pid):
    first, count, mode, slots = spec
    name, backend = case['name'], case['backend']
    plain = backend == 'plain'
    _expect(case, first=first, count=count, mode=mode, slots=slots, listeners=0 if plain else 5, restored=True)
    result = case.get('result')
    _expect(result, total=sum(87 * n + 645 for n in range(first, first + count)),
            js_edges=10 * count if backend == 'js' else 0)
    if len({pid, _integer(result, 'producer'), _integer(result, 'consumer')}) != 3:
        raise ValueError('expected separate producer and consumer threads')
    for key in ('cpu_ns', 'wall_ns'):
        _integer(result, key, high=2**53 - 1)
    # The producer stops on the first failure. Overflow loses the first fp
    # entry, whereas a rejected quad read leaves the consumer's quad open.
    if name == 'overflow':
        error, attempted, accepted, depth, opened = 1, 5, 4, 1, 0
        words, reads, planned = 12 + 1 + 1 + 4, 1, 32
    elif name == 'reject':
        error, attempted, accepted, depth, opened = 3, 4, 3, 1, 1
        words, reads, planned = 12 + 1 + 1, 0, 0
    elif plain:
        error = attempted = accepted = depth = opened = words = reads = planned = 0
    else:
        error = depth = opened = 0
        attempted = accepted = 10 * count
        words, reads, planned = 33 * count, 5 * count, (32 + 4 * 16) * count
    _expect(result, error=error, attempted=attempted, accepted=accepted, drained=accepted,
            depth=depth, open=opened, payload_bytes=words * 8, queue_bytes=(words + 6 * accepted) * 8,
            plan_reads=reads, planned_bytes=planned, published=0 if error else accepted)
    _integer(result, 'preclose', 0, 0 if mode == 2 else accepted)
    if error or plain:
        _expect(result, records=[])
    else:
        return validate(result.get('records'), first, count, result['total'])


def _replay(batches):
    completed = subprocess.run(['node', '-e', JOURNAL], cwd=ROOT, text=True, encoding='utf-8',
                               input=json.dumps([rows for rows, _ in batches]), capture_output=True,
                               check=True, timeout=30)
    reports = json.loads(completed.stdout)
    if type(reports) is not list or len(reports) != len(batches):
        raise ValueError('missing arithmetic journal results')
    for (rows, info), report in zip(batches, reports):
        prefix = next(r[0] for r in rows if r[0] >= len(rows) / 2 and r[2] == r[5] == 1)
        _expect(report, domain='owned_arithmetic', first=info['first'], calls=info['calls'],
                records=info['records'], total=info['total'], prefix=prefix, acknowledged=info['last_ticket'],
                repeated_read=True, old_prefix_retired=True, unserved_ack_rejected=True,
                terminal_verified=True, retained_bytes=0)
    return dict(batches=len(reports), terminal_verified=sum(r['terminal_verified'] for r in reports),
                acknowledged=sum(r['acknowledged'] for r in reports), retained_bytes=0)


def _summary(samples):
    # For plain this denominator is equivalent arithmetic work. It has zero
    # actual callback edges. Never mix warmups or control cases into the median.
    units = ITERATIONS * 10
    totals = {key: sum(s[key] for s in samples) for key in
              ('attempted', 'js_edges', 'drained', 'preclose', 'payload_bytes', 'queue_bytes',
               'plan_reads', 'planned_bytes')}
    return dict(samples=len(samples), preclose_samples=sum(s['preclose'] > 0 for s in samples),
                median_cpu_ns_per_edge=median(s['cpu_ns'] / units for s in samples),
                median_wall_ns_per_edge=median(s['wall_ns'] / units for s in samples), **totals)


def score(receipt):
    _expect(receipt, released=True, cleanup_errors=[], error=None, messages=[])
    identity = receipt.get('identity')
    _expect(identity, arch='arm64', platform='linux', frida='17.26.1', pointer_size=8,
            library='libark_owned_probe.so')
    pid = _integer(identity, 'pid')
    cases = receipt.get('cases')
    if type(cases) is not list or len(cases) != len(EXPECTED):
        raise ValueError('expected exactly one complete run of 22 cases')
    checked, batches = {}, []
    for case in cases:
        _expect(case)
        key = case.get('name'), case.get('backend')
        if not all(type(v) is str for v in key) or key not in EXPECTED or key in checked:
            raise ValueError('unknown or duplicate case')
        if key[0] == 'recovered' and not all((n, 'native') in checked for n in ('overflow', 'reject')):
            raise ValueError('recovery must follow both failures')
        try:
            info = _check_case(case, EXPECTED[key], pid)
        except ValueError as error:
            raise ValueError(f'{key[0]}/{key[1]}: {error}') from error
        checked[key] = case['result']
        if info:
            batches.append((case['result']['records'], info))
    groups = {backend: _summary([checked[f'pair-{i}', backend] for i in range(PAIRS)]) for backend in BACKENDS}
    controls = {name: {key: checked[name, 'native'][key] for key in
                       ('error', 'attempted', 'drained', 'preclose', 'published')} for name in CONTROLS}
    return dict(domain='owned_arithmetic', pid=pid, cases=len(checked), pairs=PAIRS,
                nominal_edges_per_sample=10 * ITERATIONS, groups=groups, controls=controls, journal=_replay(batches))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('receipt', type=Path)
    args = cli.parse_args()
    try:
        print(json.dumps(score(json.loads(args.receipt.read_text(encoding='utf-8-sig'))), indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        cli.error(str(error))
