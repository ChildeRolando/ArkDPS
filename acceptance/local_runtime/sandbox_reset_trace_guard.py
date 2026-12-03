"""Prepare a named, bounded host ETW session for one separately supervised Sandbox start."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import time

from sandbox_fixture_host import load_plan, own_file, read_json, record_output, secure_dir, sha256, write_json


# Local logman metadata. Only Hyper-V channel keywords, without performance/transport providers.
PROVIDERS = (
    ('Microsoft-Windows-Hyper-V-Compute', '{17103E3F-3C6E-4677-BB17-3B267EB5BE57}', '0xE000000000000000'),
    ('Microsoft-Windows-Hyper-V-Chipset', '{DE9BA731-7F33-4F44-98C9-6CAC856B9F83}', '0xC000000000000000'),
    ('Microsoft-Windows-Hyper-V-CrashDump', '{C7C9E4F7-C41D-5C68-F104-D72A920016C7}', '0xC000000000000000'),
)
WINDOW_SECONDS = 25
MAX_MB = 16


def provider_text():
    return ''.join(f'{guid} {mask} 0x6\n' for _, guid, mask in PROVIDERS)


def make_plan(run_id, sandbox_sha):
    sandbox, run = load_plan(run_id, sandbox_sha)
    if sandbox.get('kind') != 'unmapped-start' or set(sandbox['arguments']) != {'list', 'start', 'stop'}:
        raise ValueError('Trace preparation requires the sealed unmapped start-only plan')
    folder = run / 'host' / 'guest-reset-trace'
    session = f'ARK40-{run_id}'
    output = str(folder / 'reset.etl')
    commands = {
        'inventory': ['query', '-ets'],
        'create': ['create', 'trace', session, '-ets', '-o', output, '-f', 'bincirc', '-max', str(MAX_MB),
                   '-bs', '64', '-nb', '8', '32', '-ft', '00:00:01', '-ct', 'perf',
                   '-pf', str(folder / 'providers.txt')],
        'query': ['query', session, '-ets'],
        'stop': ['stop', session, '-ets'],
    }
    return {
        'schema': 1,
        'sandbox_request_guid': run_id, 'sandbox_plan_sha256': sandbox_sha.lower(),
        'session_name': session, 'etl': output, 'window_seconds': WINDOW_SECONDS, 'max_mb': MAX_MB,
        'logman': str(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'logman.exe'),
        'providers': [list(provider) for provider in PROVIDERS], 'arguments': commands,
        'timeouts_seconds': {'inventory': 5, 'create': 5, 'query': 5, 'stop': 8},
        'bootstrap_observation': 'not_executed', 'runtime_ready': False,
    }, folder


def call(plan, folder, operation, tag):
    output = {'exit': None, 'error': None, 'started_utc': datetime.now(timezone.utc).isoformat()}
    stdout = stderr = b''
    try:
        result = subprocess.run([plan['logman'], *plan['arguments'][operation]], capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                                timeout=plan['timeouts_seconds'][operation])
        output['exit'] = result.returncode
        stdout, stderr = result.stdout, result.stderr
    except subprocess.TimeoutExpired as error:
        stdout, stderr = error.stdout or b'', error.stderr or b''
        output['error'] = 'timeout'
    except OSError as error:
        output['error'] = str(error)
    output['finished_utc'] = datetime.now(timezone.utc).isoformat()
    record_output(output, 'stdout', stdout)
    record_output(output, 'stderr', stderr)
    public = output
    if operation == 'inventory':
        # Do not persist names and settings of other trace sessions.
        output['own_name_present'] = bool(re.search(
            rf'(?im)^\s*{re.escape(plan["session_name"])}(?=\s|$)', output['stdout']))
        public = {key: output[key] for key in ('exit', 'error', 'started_utc', 'finished_utc', 'own_name_present')}
    write_json(folder / f'{tag}.json', public)
    return output


def same_output(plan, result):
    if result['exit'] != 0:
        return False
    for value in (plan['session_name'], plan['etl']):
        if not re.search(rf'(?i)(?:^|[\s"]){re.escape(value)}(?=$|[\s"])', result['stdout']):
            return False
    return True


def guard(plan, folder):
    run = folder.parent
    if (run / 'start-intent.json').exists() or (folder / 'trace-intent.json').exists() or list(folder.glob('*.etl')):
        raise ValueError('Sandbox or ETL evidence already exists')
    before = call(plan, folder, 'inventory', 'inventory-before')
    if before['exit'] != 0 or before['own_name_present']:
        raise ValueError('Cannot establish trace name ownership')
    with (folder / 'trace-intent.json').open('x', encoding='utf-8') as intent:
        json.dump({'session_name': plan['session_name'], 'etl': plan['etl'], 'absent_before': True}, intent)
    deadline = time.monotonic() + WINDOW_SECONDS
    expires = datetime.now(timezone.utc) + timedelta(seconds=WINDOW_SECONDS)
    created = False
    creation_attempted = False
    trace_ready = False
    first_start_path = None
    outcome = {'sandbox_request_guid': plan['sandbox_request_guid'], 'status': 'capture_unconfirmed'}
    try:
        creation_attempted = True
        start = call(plan, folder, 'create', 'trace-create')
        created = start['exit'] == 0
        query = call(plan, folder, 'query', 'trace-query')
        created = created or same_output(plan, query)
        if start['exit'] != 0 or not same_output(plan, query) or time.monotonic() >= deadline:
            raise RuntimeError('Trace enablement or exact output could not be verified')
        trace_ready = True
        write_json(folder / 'trace-ready.json', {'session_name': plan['session_name'],
                   'expires_utc': expires.isoformat()})
        print(f'Trace ready until {expires.isoformat()}', flush=True)
        while time.monotonic() < deadline and not (folder / 'cancel.request').exists():
            first_start_path = next(run.glob('cli-*/??-start.json'), None)
            if first_start_path:
                # Include the short notification tail without extending the deadline.
                time.sleep(max(0, min(1, deadline - time.monotonic())))
                break
            time.sleep(max(0, min(0.1, deadline - time.monotonic())))
        if (folder / 'cancel.request').exists():
            outcome['error'] = 'cancel requested'
        elif not first_start_path:
            outcome['error'] = 'capture window elapsed before a Sandbox start receipt'
    except KeyboardInterrupt:
        outcome['error'] = 'cancelled'
    except (OSError, RuntimeError, ValueError) as error:
        outcome['error'] = str(error)
    finally:
        if creation_attempted and not created:
            # A timeout can leave an in-progress creation. Require both fresh name and our ETL path.
            created = same_output(plan, call(plan, folder, 'query', 'trace-query-after-ambiguity'))
        if created:
            call(plan, folder, 'stop', 'trace-stop')
        final_query = call(plan, folder, 'query', 'trace-query-final')
        after = call(plan, folder, 'inventory', 'inventory-after')
        outcome['trace_cleanup'] = ('absent_confirmed' if created and after['exit'] == 0 and
                                    final_query['exit'] not in (None, 0) and
                                    not after['own_name_present'] else 'unconfirmed')
        outcome['trace_ready'] = trace_ready
        outcome['sandbox_start_receipt'] = str(first_start_path.relative_to(run)) if first_start_path else None
        etl = Path(plan['etl'])
        if etl.is_file():
            outcome['etl_bytes'] = etl.stat().st_size
            outcome['etl_sha256'] = sha256(etl)
        if (trace_ready and first_start_path and outcome['trace_cleanup'] == 'absent_confirmed' and
                0 < outcome.get('etl_bytes', 0) < MAX_MB * 1024 * 1024 and 'error' not in outcome):
            outcome['status'] = 'trace_retained'
        write_json(folder / 'trace-receipt.json', outcome)
    return int(outcome['status'] != 'trace_retained')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'verify', 'run'))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--sandbox-plan-sha256', required=True)
    parser.add_argument('--trace-plan-sha256')
    args = parser.parse_args()
    plan, folder = make_plan(args.run_id, args.sandbox_plan_sha256)
    sealed = folder / 'trace-plan.json'
    providers = folder / 'providers.txt'
    if args.mode == 'prepare':
        folder.mkdir()
        providers.write_bytes(provider_text().encode('ascii'))
        write_json(sealed, plan)
        print(json.dumps({'trace_plan_sha256': sha256(sealed), 'plan': str(sealed)}))
        return 0
    secure_dir(folder)
    for path in (sealed, providers):
        own_file(path)
    if (sha256(sealed) != args.trace_plan_sha256 or read_json(sealed) != plan or
            providers.read_bytes() != provider_text().encode('ascii')):
        raise ValueError('Trace plan, hash or provider list changed')
    if args.mode == 'verify':
        print('Trace plan and provider list verified; no CLI invoked')
        return 0
    return guard(plan, folder)


if __name__ == '__main__':
    raise SystemExit(main())
