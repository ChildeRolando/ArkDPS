"""Run the Stage B process-only fixture and preserve exit and rollback evidence."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


SCENARIOS = {
    'normal': 0, 'controller-exit': 0, 'guard-exit': 0, 'timeout': 0,
    'early-release': 3, 'proof-withheld': 4,
}


def verify_case(row, scenario, expected):
    events = row['events']
    if row['process_exit'] != expected or events['boundary'] != 'file-marker':
        raise ValueError('unexpected exit status or boundary')
    if events['active_after_drain'] != 0 or not events['qpc_armed'] < events['qpc_stop'] < events['qpc_drained']:
        raise ValueError('unconfirmed Job drain')
    for role in ('root', 'descendant'):
        member = events[role]
        if not 0 < int(member['born_filetime']) <= int(member['exit_filetime']):
            raise ValueError(f'missing process birth/exit time: {role}')

    release = events['qpc_release']
    active = events['active_at_release']
    marker = row['marker_present']
    if expected == 0 and not (events['qpc_drained'] < release and active == 0 and not marker and events['ordered']):
        raise ValueError('boundary did not outlast the Job')
    if expected == 3 and not (events['qpc_stop'] < release < events['qpc_drained'] and active == 2 and not marker):
        raise ValueError('early release control did not reproduce the violation')
    if expected == 4 and not (marker and events['boundary_held'] and release == 0 and active is None):
        raise ValueError('boundary was released despite absent approval')
    role = {'controller-exit': 'controller', 'guard-exit': 'guard', 'early-release': 'guard'}.get(scenario)
    if role and events[role]['exit_code'] != 70:
        raise ValueError(f'owned abrupt exit was not observed: {role}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--run-root', type=Path, required=True)
    args = parser.parse_args()
    fixture = args.fixture.resolve(strict=True)
    if fixture.name.lower() != 'bootstrap_lifecycle_fixture.exe':
        parser.error('use the compiled Stage B bootstrap_lifecycle_fixture.exe')
    work = Path(tempfile.mkdtemp(prefix='ark40-stage-b-', dir=args.run_root.resolve(strict=True)))
    receipt = {'collected_utc': datetime.now(timezone.utc).isoformat(),
               'fixture_sha256': hashlib.sha256(fixture.read_bytes()).hexdigest(),
               'bootstrap_observation': 'not_executed', 'runtime_ready': False,
               'boundary': 'file marker, no WFP or network action', 'scenarios': []}
    for scenario, expected in SCENARIOS.items():
        for iteration in range(1, 4):
            marker = work / f'{scenario}-{iteration}.marker'
            row = {'scenario': scenario, 'iteration': iteration, 'expected_exit': expected}
            try:
                result = subprocess.run([fixture, scenario, marker], capture_output=True, text=True, timeout=30)
                row.update(process_exit=result.returncode, stderr=result.stderr.strip(), marker_present=marker.exists())
                row['events'] = json.loads(result.stdout)
                verify_case(row, scenario, expected)
            except (KeyError, OSError, TypeError, subprocess.TimeoutExpired, ValueError) as error:
                row['error'] = str(error)
                row['marker_present'] = marker.exists()
            receipt['scenarios'].append(row)
        matches = sum(row['scenario'] == scenario and 'error' not in row for row in receipt['scenarios'])
        print(f'{scenario}: {matches}/3', flush=True)
    path = work / 'stage-b-lifecycle.json'
    path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(path)
    return int(any('error' in row for row in receipt['scenarios']))


if __name__ == '__main__':
    raise SystemExit(main())
