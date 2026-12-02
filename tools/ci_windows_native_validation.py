"""Build a pinned ArkPie DLL and collect receipts from self-owned Windows fixtures."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from shutil import copyfile
import subprocess
import sys


# Fixture path, whether it accepts a separate source checkout, and its cases.
SUITES = {
    'terminal-handoff': ('native_terminal_handoff_owned.py', True, ('terminal-handoff',)),
    'shutdown-receipts': ('native_shutdown_receipts_owned.py', True, ('fatal', 'fatal-dropped', 'stop')),
    'queue-recovery': ('native_queue_recovery_owned.py', False, ('queue-recovery',)),
    'transport-recovery': ('native_transport_recovery_owned.py', False, ('transport-recovery',)),
}


def checkout_sha(path):
    return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=path, text=True).strip()


def capture(command, cwd, output, name, timeout):
    stdout = output / f'{name}.stdout.log'
    stderr = output / f'{name}.stderr.log'
    with stdout.open('wb') as out, stderr.open('wb') as err:
        try:
            result = subprocess.run(command, cwd=cwd, stdout=out, stderr=err, timeout=timeout)
            exit_code = result.returncode
        except subprocess.TimeoutExpired:
            err.write(f'\nTimed out after {timeout} seconds.\n'.encode('ascii'))
            exit_code = 124
    print(f'{name}: exit {exit_code}', flush=True)
    return dict(exit_code=exit_code, stdout=stdout.name, stderr=stderr.name)


def run(args, receipt):
    fixture = args.fixture.resolve()
    candidate = args.candidate.resolve()
    output = args.output.resolve()
    receipt['fixture_sha'] = checkout_sha(fixture)
    receipt['candidate_sha'] = checkout_sha(candidate)
    if receipt['fixture_sha'] != args.fixture_sha.lower() or receipt['candidate_sha'] != args.candidate_sha.lower():
        raise ValueError('Checked-out revisions do not match the requested inputs')

    filename, takes_baseline, cases = SUITES[args.suite]
    if not takes_baseline and receipt['fixture_sha'] != receipt['candidate_sha']:
        raise ValueError(f'{args.suite} imports its own source, so both inputs must name the same commit')
    script = fixture / 'tests' / filename
    receipt['fixture_sha256'] = sha256(script.read_bytes()).hexdigest()

    # Keep the binary and its build sidecar together outside the uploaded logs.
    binary = output.parent / f'{output.name}-build' / 'ArkDPS.NativeEvents.dll'
    build = [sys.executable, '-B', '-m', 'native_pc.native_event_runtime.build', '--output', str(binary)]
    receipt['build'] = capture(build, candidate, output, 'build', timeout=480)
    if receipt['build']['exit_code'] != 0:
        return receipt['build']['exit_code']

    manifest = binary.with_suffix('.build.json')
    copyfile(manifest, output / manifest.name)
    receipt['dll_sha256'] = sha256(binary.read_bytes()).hexdigest()
    if json.loads(manifest.read_text(encoding='utf-8'))['sha256'] != receipt['dll_sha256']:
        raise ValueError('Build manifest SHA-256 does not match the built DLL')

    command = [sys.executable, '-B', str(script), '--binary', str(binary)]
    if takes_baseline:
        command.extend(['--baseline', str(candidate)])
    results = receipt['cases']
    for case in cases:
        case_args = [case] if args.suite == 'shutdown-receipts' else []
        result = capture(command + case_args, fixture, output, case, timeout=90)
        results[case] = result
        if result['exit_code'] != 0 or not takes_baseline:
            continue

        try:
            report = json.loads((output / result['stdout']).read_text(encoding='utf-8'))
            if report['dll_sha256'] != receipt['dll_sha256']:
                raise ValueError('Fixture reported a different DLL')
            if args.suite == 'terminal-handoff':
                if report['status'] != 'pass':
                    raise ValueError('Fixture did not report a pass')
                result['first_completion_queries'] = [row['first_completion_query'] for row in report['old_client_io']]
            elif (report['case'] != case or report['baseline'] != receipt['candidate_sha']
                  or report['fixture_sha256'] != receipt['fixture_sha256']):
                raise ValueError('Shutdown fixture receipt does not identify the requested inputs')
        except (KeyError, TypeError, ValueError) as error:
            result['receipt_error'] = str(error)
    return int(any(result['exit_code'] != 0 or 'receipt_error' in result for result in results.values()))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--suite', choices=SUITES, required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--fixture-sha', required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--candidate-sha', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('requires Windows')

    args.output.mkdir(parents=True, exist_ok=True)
    receipt = dict(suite=args.suite, os=platform.platform(), python=platform.python_version(),
                   workflow_sha=os.environ.get('GITHUB_SHA'), cases={})
    try:
        return run(args, receipt)
    finally:
        result = json.dumps(receipt, indent=2)
        (args.output / 'results.json').write_text(result + '\n', encoding='utf-8')
        print(result, flush=True)


if __name__ == '__main__':
    sys.exit(main())
