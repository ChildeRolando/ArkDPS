"""Prepare or supervise one ARK-40 Windows Sandbox run containing only owned fixtures."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
import uuid
from xml.etree import ElementTree as ET


RUN_ROOT = Path(r'D:\ArkDPS-ARK40\CN-2.8.01\runs')
WSB = Path.home() / 'AppData/Local/Microsoft/WindowsApps/wsb.exe'
GUEST_INPUT = r'C:\ArkDpsWsb\Input'
GUEST_OUTPUT = r'C:\ArkDpsWsb\Output'
SCRIPT = 'sandbox_fixture_guest.ps1'
EXE = 'bootstrap_lifecycle_fixture.exe'
MANIFEST = 'manifest.json'
LIMITS = dict(list=8, start=90, execute=120, stop=30)
CONFIG = {
    'Networking': 'Disable', 'ClipboardRedirection': 'Disable', 'AudioInput': 'Disable',
    'VideoInput': 'Disable', 'PrinterRedirection': 'Disable', 'vGPU': 'Disable', 'MemoryInMB': '4096',
}
ID_FIELDS = {'id', 'sandboxid', 'environmentid', 'windowssandboxid', 'windowssandboxenvironmentid'}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_json(path, data):
    temporary = path.with_suffix('.tmp')
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    temporary.replace(path)


def secure_dir(path):
    """Do not silently follow a redirected directory into a mapped tree."""
    for component in reversed((path, *path.parents)):
        metadata = component.lstat()
        if not component.is_dir() or metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'Unsafe directory component: {component}')


def own_file(path):
    metadata = path.lstat()
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or
            metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f'Unsafe file: {path.name}')


def run_paths(run_id):
    if str(uuid.UUID(run_id)) != run_id:
        raise ValueError('Expected the canonical run GUID from prepare')
    return RUN_ROOT / ('wsb-' + run_id)


def config_xml(run):
    root = ET.Element('Configuration')
    for key, value in CONFIG.items():
        ET.SubElement(root, key).text = value
    folders = ET.SubElement(root, 'MappedFolders')
    for host, guest, read_only in (('input', GUEST_INPUT, 'true'), ('output', GUEST_OUTPUT, 'false')):
        folder = ET.SubElement(folders, 'MappedFolder')
        ET.SubElement(folder, 'HostFolder').text = str(run / host)
        ET.SubElement(folder, 'SandboxFolder').text = guest
        ET.SubElement(folder, 'ReadOnly').text = read_only
    return ET.tostring(root, encoding='unicode')


def powershell_bootstrap(run_id, manifest_sha):
    # Run only Microsoft's local PowerShell until both owned inputs are copied and verified.
    return rf"""
$ErrorActionPreference = 'Stop'
$inputRoot = '{GUEST_INPUT}'
$outputRoot = '{GUEST_OUTPUT}'
$runId = '{run_id}'
$localRoot = 'C:\ArkDpsWsb-Local-{run_id}'
try {{
    $manifestPath = Join-Path $inputRoot '{MANIFEST}'
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $manifestPath).Hash -ne '{manifest_sha}') {{
        throw 'Mapped input manifest hash mismatch'
    }}
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    if ($manifest.run_id -ne $runId -or $manifest.schema -ne 1) {{ throw 'Invalid input manifest' }}
    New-Item -Path $localRoot -ItemType Directory -ErrorAction Stop | Out-Null
    foreach ($name in @('{SCRIPT}', '{EXE}')) {{
        $source = Join-Path $inputRoot $name
        $copy = Join-Path $localRoot $name
        Copy-Item -LiteralPath $source -Destination $copy -ErrorAction Stop
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $copy).Hash -ne $manifest.files.$name) {{
            throw "Guest-local copy hash mismatch for $name"
        }}
    }}
    & (Join-Path $localRoot '{SCRIPT}') -RunId $runId -OutputRoot $outputRoot
    if (-not $?) {{ exit 1 }}
}} catch {{
    $_ | Out-String | Set-Content -LiteralPath (Join-Path $outputRoot 'bootstrap-error.txt') -Encoding UTF8
    exit 1
}}
""".strip()


def arguments(run, run_id, manifest_sha):
    xml = config_xml(run)
    bootstrap = powershell_bootstrap(run_id, manifest_sha)
    encoded = base64.b64encode(bootstrap.encode('utf-16-le')).decode('ascii')
    shell = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
    command = f'{shell} -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {encoded}'
    return {
        'list': ['list', '--raw'],
        'start': ['start', '--id', run_id, '--config', xml, '--raw'],
        'execute': ['exec', '--id', run_id, '-c', command, '-r', 'System', '-d', 'C:\\', '--raw'],
        'stop': ['stop', '--id', run_id, '--raw'],
    }, bootstrap


def prepare(fixture, expected_sha):
    own_file(fixture)
    if fixture.name.lower() != EXE or sha256(fixture) != expected_sha.lower():
        raise ValueError('Use the reviewed Stage B executable and its SHA-256')
    secure_dir(RUN_ROOT.parent)
    RUN_ROOT.mkdir(exist_ok=True)
    secure_dir(RUN_ROOT)
    run_id = str(uuid.uuid4())
    run = run_paths(run_id)
    run.mkdir()
    for name in ('input', 'output', 'host'):
        (run / name).mkdir()
    source = Path(__file__).with_name(SCRIPT)
    snapshots = {name: run / 'input' / name for name in (SCRIPT, EXE)}
    shutil.copyfile(source, snapshots[SCRIPT])
    shutil.copyfile(fixture, snapshots[EXE])
    files = {name: sha256(path) for name, path in snapshots.items()}
    if files[EXE] != expected_sha.lower() or files[SCRIPT] != sha256(source):
        raise ValueError('Input changed during staging')
    manifest = run / 'input' / MANIFEST
    write_json(manifest, {'schema': 1, 'run_id': run_id, 'files': files})
    commands, bootstrap = arguments(run, run_id, sha256(manifest))
    plan = {
        'schema': 1, 'run_id': run_id, 'cli': str(WSB), 'arguments': commands, 'timeouts_seconds': LIMITS,
        'manifest_sha256': sha256(manifest), 'bootstrap_plaintext': bootstrap,
        'runtime_ready': False, 'bootstrap_observation': 'not_executed',
    }
    destination = run / 'host' / 'plan.json'
    write_json(destination, plan)
    print(json.dumps({'plan': str(destination), 'plan_sha256': sha256(destination), 'run_id': run_id}, indent=2))


def parse_id(value):
    if isinstance(value, str):
        return str(uuid.UUID(value))
    if isinstance(value, dict):
        matches = [item for key, item in value.items() if key.lower() in ID_FIELDS]
        if len(matches) == 1 and isinstance(matches[0], str):
            return parse_id(matches[0])
    raise ValueError('Unrecognized or ambiguous CLI ID')


def list_ids(output):
    result = json.loads(output)
    if not isinstance(result, dict) or not isinstance(result.get('WindowsSandboxEnvironments'), list):
        raise ValueError('Unexpected wsb list --raw schema')
    ids = [parse_id(row) for row in result['WindowsSandboxEnvironments']]
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate Sandbox IDs in list')
    return ids


def start_id(output):
    result = json.loads(output)
    if isinstance(result, dict) and set(result) == {'WindowsSandboxEnvironment'}:
        result = result['WindowsSandboxEnvironment']
    return parse_id(result)


class Cli:
    def __init__(self, plan, run):
        self.plan = plan
        self.logs = run / 'host' / ('cli-' + uuid.uuid4().hex)
        self.logs.mkdir()
        self.sequence = 0

    def call(self, operation):
        self.sequence += 1
        record = {'operation': operation, 'exit': None, 'stdout': '', 'stderr': '', 'error': None}
        try:
            result = subprocess.run(
                [self.plan['cli'], *self.plan['arguments'][operation]],
                capture_output=True, timeout=LIMITS[operation], creationflags=subprocess.CREATE_NO_WINDOW,
            )
            record.update(exit=result.returncode, stdout=result.stdout.decode('utf-8-sig', errors='replace'),
                          stderr=result.stderr.decode('utf-8-sig', errors='replace'))
        except subprocess.TimeoutExpired as error:
            record.update(error='timeout', stdout=(error.stdout or b'').decode('utf-8-sig', errors='replace'),
                          stderr=(error.stderr or b'').decode('utf-8-sig', errors='replace'))
        except OSError as error:
            record['error'] = str(error)
        write_json(self.logs / f'{self.sequence:02d}-{operation}.json', record)
        return record

    def list(self):
        result = self.call('list')
        if result['exit'] != 0:
            raise ValueError('wsb list failed; see CLI logs')
        return list_ids(result['stdout'])


def release(cli, run_id, acknowledged, attempts=5, pause=time.sleep, seen=False):
    """The requested fresh ID is the only candidate. Empty readback after ambiguity is not proof of ownership."""
    owned = acknowledged
    stops = 0
    stop_succeeded = False
    absent = 0
    for attempt in range(attempts):
        try:
            visible = cli.list()
        except ValueError:
            visible = None
        present = visible is not None and run_id in visible
        if present:
            seen = owned = True
        absent = absent + 1 if visible is not None and not present else 0
        if absent >= 2 and (seen or stop_succeeded):
            return {'status': 'absent_confirmed', 'stop_attempts': stops, 'confirmed_absent_reads': absent}
        if owned and ((stops == 0 and (present or visible is None or not seen)) or (stops == 1 and present)):
            # If the start reply identified our ID, it remains safe to target even if list is unreadable.
            stops += 1
            stop_succeeded = cli.call('stop')['exit'] == 0 or stop_succeeded
            absent = 0
        if attempt + 1 < attempts:
            pause(2)
    status = 'cleanup_unconfirmed' if owned else 'start_outcome_uncertain'
    return {'status': status, 'stop_attempts': stops, 'consecutive_absent_reads': absent}


def load_plan(run_id, expected_sha):
    run = run_paths(run_id)
    secure_dir(run / 'host')
    plan_path = run / 'host' / 'plan.json'
    own_file(plan_path)
    if sha256(plan_path) != expected_sha.lower():
        raise ValueError('Prepared plan SHA-256 mismatch')
    plan = read_json(plan_path)
    commands, bootstrap = arguments(run, run_id, plan['manifest_sha256'])
    if (plan['run_id'] != run_id or plan['cli'] != str(WSB) or plan['arguments'] != commands or
            plan['bootstrap_plaintext'] != bootstrap or plan['timeouts_seconds'] != LIMITS or
            not re.fullmatch('[0-9a-f]{64}', plan['manifest_sha256'])):
        raise ValueError('Prepared plan violates the fixed command contract')
    return plan, run


def check_inputs(run, plan):
    secure_dir(run / 'input')
    secure_dir(run / 'output')
    if list((run / 'output').iterdir()):
        raise ValueError('Guest output mapping must be empty before start')
    if {path.name for path in (run / 'input').iterdir()} != {SCRIPT, EXE, MANIFEST}:
        raise ValueError('Input mapping contains unexpected items')
    manifest_path = run / 'input' / MANIFEST
    own_file(manifest_path)
    if sha256(manifest_path) != plan['manifest_sha256']:
        raise ValueError('Input manifest changed after review')
    manifest = read_json(manifest_path)
    if manifest['schema'] != 1 or manifest['run_id'] != plan['run_id'] or set(manifest['files']) != {SCRIPT, EXE}:
        raise ValueError('Invalid input manifest')
    for name, expected in manifest['files'].items():
        path = run / 'input' / name
        own_file(path)
        if sha256(path) != expected:
            raise ValueError(f'Prepared input changed: {name}')
    return manifest['files']


def validate_guest(data, run_id, files):
    if (data['schema'] != 1 or data['run_id'] != run_id or data['status'] != 'passed' or
            data['bootstrap_observation'] != 'not_executed' or data['runtime_ready'] is not False or
            data['game_started'] is not False or
            data['identity']['system'] is not True or data['identity']['sid'] != 'S-1-5-18' or
            data['local_state']['marker_removed'] is not True or
            data['local_state']['local_marker_separate_from_output'] is not True or
            data['inputs'] != files or data['network']['no_external_path_observed'] is not True or
            data['network']['external_requests_sent'] is not False):
        raise ValueError('Guest receipt did not establish the expected fixture observations')
    network = data['network']
    if not network['loopback_indices'] or any(
            network['families'][family][kind] < 1 for family in ('IPv4', 'IPv6') for kind in ('interfaces', 'routes')
    ) or any(network[key] != 0 for key in (
        'up_non_loopback_adapter_count', 'connected_non_loopback_interface_count', 'default_route_count',
        'non_loopback_route_count',
    )):
        raise ValueError('Unexpected path in guest network counters')
    controls = data['loopback']
    if (len(controls) != 4 or {(item['address'], item['protocol']) for item in controls} !=
            {(ip, proto) for ip in ('127.0.0.1', '::1') for proto in ('tcp', 'udp')} or
            any(item['passed'] is not True for item in controls)):
        raise ValueError('Incomplete loopback positive controls')
    jobs = data['job']
    if (set(jobs) != {'normal', 'guard-exit'} or any(
            row['boundary'] != 'file-marker' or row['ordered'] is not True or row['active_at_release'] != 0 or
            row['active_after_drain'] != 0 or row['qpc_drained'] >= row['qpc_release'] for row in jobs.values()
    ) or jobs['guard-exit']['guard']['exit_code'] != 70):
        raise ValueError('Incomplete owned Job evidence')
    if any(not 0 < int(job[role]['born_filetime']) <= int(job[role]['exit_filetime'])
           for job in jobs.values() for role in ('root', 'descendant')):
        raise ValueError('Incomplete owned process identity')


def execute(plan, run):
    run_id = plan['run_id']
    expected = check_inputs(run, plan)
    cli = Cli(plan, run)
    host = run / 'host'
    first = cli.list()
    if first:
        raise ValueError('Sandbox already listed; no instance was started or stopped')
    # Exclusive intent records the exact ID and empty baseline before invoking start.
    with (host / 'start-intent.json').open('x', encoding='utf-8') as intent:
        json.dump({'run_id': run_id, 'baseline': []}, intent)
    acknowledged = False
    listed = False
    receipt = {'run_id': run_id, 'status': 'failed', 'runtime_ready': False,
               'bootstrap_observation': 'not_executed'}
    try:
        start = cli.call('start')
        acknowledged = start_id(start['stdout']) == run_id
        if start['exit'] != 0 or not acknowledged:
            raise ValueError('start did not confirm the requested ID')
        write_json(host / 'start-ack.json', {'run_id': run_id})
        if cli.list() != [run_id]:
            raise ValueError('Post-start list did not show exactly the requested Sandbox')
        listed = True
        write_json(host / 'start-ack.json', {'run_id': run_id, 'listed': True})
        if cli.call('execute')['exit'] != 0:
            raise ValueError('System exec failed or timed out; see CLI and mapped output')
        guest = run / 'output' / 'guest-receipt.json'
        own_file(guest)
        validate_guest(read_json(guest), run_id, expected)
        receipt['status'] = 'fixture_passed'
    except (OSError, ValueError, KeyError, TypeError) as error:
        receipt['error'] = str(error)
    finally:
        receipt['cleanup'] = release(cli, run_id, acknowledged, seen=listed)
        if receipt['cleanup']['status'] != 'absent_confirmed':
            receipt['status'] = 'failed'
        write_json(host / 'run-receipt.json', receipt)
    print(json.dumps(receipt, indent=2))
    return int(receipt['status'] != 'fixture_passed')


def recover(plan, run):
    run_id = plan['run_id']
    host = run / 'host'
    if read_json(host / 'start-intent.json') != {'run_id': run_id, 'baseline': []}:
        raise ValueError('No recorded empty baseline and start intent for this GUID')
    ack = host / 'start-ack.json'
    evidence = read_json(ack) if ack.is_file() else {}
    acknowledged = evidence.get('run_id') == run_id
    result = release(Cli(plan, run), run_id, acknowledged, seen=acknowledged and evidence.get('listed') is True)
    write_json(host / ('recovery-' + uuid.uuid4().hex + '.json'), result)
    print(json.dumps(result, indent=2))
    return int(result['status'] != 'absent_confirmed')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest='mode', required=True)
    staging = modes.add_parser('prepare', help='static staging only, never calls wsb')
    staging.add_argument('--fixture', type=Path, required=True)
    staging.add_argument('--fixture-sha256', required=True)
    for mode in ('execute', 'recover'):
        action = modes.add_parser(mode)
        action.add_argument('--run-id', required=True)
        action.add_argument('--plan-sha256', required=True)
    args = cli.parse_args()
    if args.mode == 'prepare':
        prepare(args.fixture, args.fixture_sha256)
        return 0
    plan, run = load_plan(args.run_id, args.plan_sha256)
    return (execute if args.mode == 'execute' else recover)(plan, run)


if __name__ == '__main__':
    raise SystemExit(main())
