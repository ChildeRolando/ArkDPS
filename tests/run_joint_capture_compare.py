"""Compare two compiled engines with identical owned input. No game or DLL."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'tests/capture_demand_engine_run.py'
# The burst overlaps the paused worker, then the original rate continues.
WORKLOADS = {
    'unpaced': (400, 0, 0, 0),
    'sustained': (3200, 400, 0, 0),
    'burst': (2800, 300, 700, 500),
    'overload': (2800, 700, 0, 500),
}


def execute(binary, directory, workload, previous):
    count, rate, burst, pause = WORKLOADS[workload]
    args = [sys.executable, '-B', str(DRIVER), '--binary', str(binary),
            '--source-root', str(ROOT), '--output', str(directory),
            '--callbacks', '--count', str(count), '--hp-padding', '100',
            '--rate', str(rate), '--pause-at-ms', '1000', '--pause-ms', str(pause)]
    if burst:
        args.extend(['--burst-rate', str(burst), '--burst-ms', '1000'])
    if previous:
        args.extend(['--compare', str(previous)])
    with directory.with_suffix('.log').open('xb') as log:
        subprocess.run(args, cwd=ROOT, check=True, timeout=140, stdout=log, stderr=log)
    receipt = json.loads((directory / 'receipt.json').read_text())
    r = receipt['report']
    if (r['failure'] or r['fatal'] or r['producer_error'] or r['cycles'] != count
            or r['raw'] != r['processed'] or r['raw'] != r['closed'] or r['raw'] != r['published']
            or r['captured_bytes'] != r['consumed_bytes'] or not receipt['static_tls']):
        raise RuntimeError(f'incomplete callback or publication receipt in {directory}')
    if previous:
        prior = json.loads((previous / 'receipt.json').read_text())
        if prior['script_sha256'] != receipt['script_sha256'] or not (
                receipt['comparison']['same_events'] and receipt['comparison']['same_owned_input']):
            raise RuntimeError(f'different input or output in {directory}')
    summary = {k: v for k, v in r.items() if k != 'samples'}
    summary.update({k: receipt[k] for k in ('owned_input_sha256', 'event_sha256', 'binary_sha256',
                                            'script_sha256', 'producer_reader')})
    if burst:
        summary['burst_MB_s'] = r['burst_bytes'] / (1000 * r['burst_ms'])
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('before', 'after', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    engines = {'before': args.before.resolve(), 'after': args.after.resolve()}
    builds = [json.loads((f.parent / 'build-receipt.json').read_text()) for f in engines.values()]
    if builds[0]['dependency_sha256'] != builds[1]['dependency_sha256']:
        raise ValueError('use the same QuickJS and header inputs')
    report = {'scope': 'owned mixed engine, producer wall includes harness, single final publication, excludes game and FPS'}
    for name in WORKLOADS:
        previous = None
        rows = report[name] = {k: [] for k in engines}
        for i in range(8 if name == 'unpaced' else 1):
            for label in (list(reversed(engines)) if i % 2 else engines):
                directory = out / f'{name}-{i}-{label}'
                item = execute(engines[label], directory, name, previous)
                previous = previous or directory
                rows[label].append(item)
                print(directory.name, item['edges'], item['produce_ms'], item['elapsed_ms'],
                      item['catchup_ms'], item.get('burst_MB_s'), flush=True)
        (out / 'measurements.json').write_text(json.dumps(report, indent=2))
    print('producer wall time, median ms', {label: statistics.median(
        item['produce_ms'] for item in rows) for label, rows in report['unpaced'].items()})


if __name__ == '__main__':
    main()
