"""Freeze the SDK-only normal-UAC work package; never launches a client."""
import argparse
import hashlib
import json
import os
import re
import uuid
from urllib.parse import urlsplit
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from acceptance.local_runtime.sdk_route_inputs import game_descriptor, sha256, add_dispatch_helper
from acceptance.local_runtime.sdk_route_observer import SCRIPT, policy_digest, validate_synthetic_identity
from native_pc.frida_runtime import FRIDA_VERSION, GADGET_NAME, GADGET_SHA256

GAME = Path('D:/ArkDPS-ARK40/CN-2.8.01/game')
PREPARED = Path('D:/ArkDPS-ARK40/CN-2.8.01/ark41-prepare-rc56-332e67a/A/ArkDPS')
HERE = Path(__file__).resolve().parent


def assert_plain(path):
    for part in (path, *path.parents):
        stat = part.stat()
        if stat.st_file_attributes & 0x400:
            raise ValueError('reparse_input_rejected')


def ps_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def windows_powershell_env():
    # PS7/host-inherited paths can hide Utility/Get-FileHash in Windows PS 5.1.
    # Change only this child environment, never the user's process/global settings.
    child = {key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'}
    child['PSModulePath'] = os.pathsep.join([
        str(Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/Modules'),
        str(Path(os.environ['ProgramFiles']) / 'WindowsPowerShell/Modules'),
    ])
    return child


def freeze_synthetic_identity(source,run_root):
    assert_plain(source.resolve(strict=True))
    identity=validate_synthetic_identity(json.loads(source.read_text(encoding='utf-8')))
    target=run_root/'private-inputs'/'synthetic-account.json'
    target.parent.mkdir(exist_ok=True)
    with target.open('x',encoding='utf-8') as stream: json.dump(identity,stream)
    return target,{'path':target.relative_to(run_root).as_posix(),'sha256':sha256(target)}


def local_service_policy(service, account_path, request=None):
    """Rebuild only the targets observed on the admitted CN 2.8.01 build."""
    if re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}', service) is None:
        raise ValueError('explicit_loopback_service_required')
    port = urlsplit(service).port
    if not 1 <= port <= 65535:
        raise ValueError('invalid_service_port')
    assert_plain(account_path.resolve(strict=True))
    account = validate_synthetic_identity(json.loads(account_path.read_text(encoding='utf-8')))
    if request is None:
        from acceptance.local_runtime.serve import request
    version = request(port, '/api/game/get_latest?platform=Windows')
    network = request(port, '/api/remote_config/1/prod/default/Windows/network_config')
    expected = {'gs': service, 'as': service, 'u8': service + '/u8',
                'hv': service + '/config/prod/official/{0}/version',
                'hu': service + '/assetbundle/official'}
    if (version.get('version') != '80.0.0' or version.get('pkg', {}).get('packs') != '[]'
            or network.get('funcVer') != 'V080'
            or any(not isinstance(network.get(key), str) or network[key].rstrip('/') != target
                   for key, target in expected.items())):
        raise ValueError('local_service_contract_mismatch')
    reply = request(port, '/user/auth/v1/token_by_phone_password', account)
    token = reply.get('data', {}).get('token')
    if reply.get('status') != 0 or not isinstance(token, str) or re.fullmatch('[a-f0-9]{32}', token) is None:
        raise ValueError('synthetic_service_login_rejected')
    grant = request(port, '/user/oauth2/v2/grant', {'token': token})
    if grant.get('status') != 0 or grant.get('data', {}).get('code') != token:
        raise ValueError('synthetic_service_grant_mismatch')
    version_query = '?appcode=GzD1CpaWgmSq1wew&channel=1&version=80.0.0&platform=Windows&sub_channel=1&source=game'
    pairs = [('https://launcher.hypergryph.com/api/game/get_latest' + version_query,
              '/api/game/get_latest?platform=Windows')]
    for suffix in ('network_config', 'remote_config'):
        path = '/api/remote_config/1/prod/default/Windows/' + suffix
        pairs.append(('https://game-config.hypergryph.com' + path, path))
    for path in ('/app/v1/config?appCode=7318def77669979d&platform=2', '/general/v1/server_time',
                 '/user/auth/v1/token_by_phone_password', '/user/oauth2/v2/grant',
                 '/user/online/v1/loginout', '/user/info/v1/basic?token=' + token,
                 '/u8/user/info/v2/agreement_version?token=' + token):
        pairs.append(('https://as.hypergryph.com' + path, path))
    pairs.append((service + '/u8/user/v1/getToken', '/u8/user/v1/getToken'))
    policy = {'schema': 1, 'candidate': True,
              'routes': [{'original': source, 'local': service + path} for source, path in pairs],
              'extra_config': {'sha256': '2a6095c9654b2fac211c5d63972eca6dbd4e213a335deb81aa020ec381bf6cca',
                               'router_url': service + '/'}}
    policy_digest(policy)
    target = account_path.parent / ('client-policy-' + uuid.uuid4().hex + '.private.json')
    with target.open('x', encoding='utf-8') as stream:
        json.dump(policy, stream, indent=2)
    return target


def freeze(policy_path, ttl_seconds, synthetic_account=None, dispatch_build=None, observation_seconds=25,
           coexistence=None):
    if observation_seconds not in (25,35):
        raise ValueError('Observation must remain within the fixed 45-second owner budget')
    if not 120 <= ttl_seconds <= 3600:
        raise ValueError('SDK route TTL must be 120..3600 seconds')
    policy = {'schema': 1, 'candidate': True, 'routes': []} if policy_path is None else json.loads(policy_path.read_text())
    policy_hash = policy_digest(policy)
    expires = int((time.time() + ttl_seconds) * 1000)
    assert_plain(GAME); assert_plain(PREPARED)
    binding = game_descriptor(GAME, policy, expires)
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    prepared = subprocess.run([str(shell), '-NoProfile', '-File', str(HERE / 'prepare_host_direct.ps1'), '-ObserveSdk'],
                              check=True, capture_output=True, text=True, encoding='utf-8', timeout=30,
                              env=windows_powershell_env())
    original = json.loads(prepared.stdout)
    run_root = Path(original['run_root'])
    assert_plain(run_root)
    plan_path = run_root / 'plan.json'
    plan = json.loads(plan_path.read_text(encoding='utf-8-sig'))
    if len(plan['files']) != 17:
        raise ValueError('expected_repaired_17_input_set')
    for relative, digest in plan['files'].items():
        path = GAME / relative
        assert_plain(path)
        if sha256(path) != digest:
            raise ValueError('frozen_client_input_mismatch: ' + relative)
    collector = run_root / 'collector'
    collector.mkdir()
    copied = [run_root / name for name in ('host_direct_observation.ps1', 'host_direct_native.cs', 'invoke_host_direct.ps1')]
    # Local stdlib modules and the existing runtime's imports; no UI is started.
    sources = list(ROOT.glob('*.py')) + list((ROOT / 'native_pc').rglob('*.py'))
    sources += [HERE / name for name in ('sdk_route_client.py', 'sdk_route_observer.py', 'sdk_route_probe.js',
                                        'coexistence.py')]
    for source in sources:
        relative = source.relative_to(ROOT)
        target = collector / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        copied.append(target)
    asset = PREPARED / 'collector/vendor/frida' / FRIDA_VERSION / GADGET_NAME
    if sha256(asset) != GADGET_SHA256:
        raise ValueError('prepared_gadget_hash_mismatch')
    target = collector / 'vendor/frida' / FRIDA_VERSION / GADGET_NAME
    target.parent.mkdir(parents=True)
    shutil.copyfile(asset, target); copied.append(target)
    if synthetic_account is not None:
        if dispatch_build is None: raise ValueError('MSVC_dispatch_build_required')
        build=json.loads((dispatch_build/'build.json').read_text(encoding='utf-8'))
        helper=dispatch_build/'ark50_sdk_dispatch.dll'
        if build['source_sha256']!=sha256(HERE/'sdk_dispatch.cpp') or build['dll_sha256']!=sha256(helper):
            raise ValueError('dispatch_build_hash_mismatch')
        target,identity_spec=freeze_synthetic_identity(synthetic_account,run_root)
        copied.append(target)
        dll=target.parent/'ark50_sdk_dispatch.dll'; shutil.copyfile(helper,dll)
        if sha256(dll)!=build['dll_sha256']: raise ValueError('dispatch_helper_copy_mismatch')
        copied.append(dll)
        add_dispatch_helper(binding,dll)
        binding['synthetic_identity_file']=identity_spec
    binding_path = run_root / 'private-inputs' / 'sdk-route-binding.json'
    binding_path.parent.mkdir(exist_ok=True)
    binding_path.write_text(json.dumps(binding, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    copied.append(binding_path)
    python = PREPARED / 'python'
    python_paths = [path for path in python.iterdir() if path.suffix.lower() in ('.exe', '.dll', '.pyd', '.zip', '._pth')]
    python_paths += [python / 'Lib/site-packages/frida' / name for name in ('__init__.py', '_frida.pyd')]
    plan['sdk_route'] = {'schema': 1, 'candidate': True, 'game_root': str(GAME), 'python': str(python / 'python.exe'),
        'entry': 'collector/acceptance/local_runtime/sdk_route_client.py', 'binding_file': binding_path.relative_to(run_root).as_posix(),
        'expires_unix_ms': expires, 'policy_sha256': policy_hash, 'script_sha256': sha256(SCRIPT),
        'bundle_files': {str(path.relative_to(run_root)): sha256(path) for path in copied},
        'python_files': {str(path): sha256(path) for path in python_paths},
        'observation_seconds': observation_seconds, 'owner_deadline_seconds': 45, 'root_exit_wait_seconds': 10,
        'runtime_ready': False}
    if coexistence is not None:
        from acceptance.local_runtime.coexistence import freeze_inputs
        plan['coexistence'], material = freeze_inputs(run_root, coexistence)
        plan['sdk_route']['observation_seconds'] = plan['coexistence']['observation_seconds']
        plan['sdk_route']['owner_deadline_seconds'] = plan['coexistence']['observation_seconds'] + 10
        if plan['coexistence']['require_checkin']:
            folder = synthetic_account.parent
            log, config = folder / 'first-hop-access.log', folder / 'server/config.json'
            assert_plain(log)
            assert_plain(config)
            service = json.loads(config.read_text(encoding='utf-8'))['server']['url']
            if (not re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}', service)
                    or service + '/' != policy['extra_config']['router_url']):
                raise ValueError('mismatched_local_service')
            plan['coexistence']['service_access_log'] = str(log.resolve(strict=True))
        plan['sdk_route']['bundle_files'].update({
            str(path.relative_to(run_root)): sha256(path) for path in material})
    # This is this preparer's new, unconsumed plan; the old external plan is not reused.
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    digest = sha256(plan_path)
    entry = run_root / 'invoke_host_direct.ps1'
    result = {'run_id': plan['run_id'], 'run_root': str(run_root), 'plan_sha256': digest,
        'policy_sha256': policy_hash, 'script_sha256': sha256(SCRIPT), 'entry_sha256': sha256(entry), 'runtime_ready': False,
        'preflight_command': '& ' + ps_literal(entry) + ' -PlanSha256 ' + ps_literal(digest) + ' -PreflightOnly',
        'execute_command': '& ' + ps_literal(entry) + ' -PlanSha256 ' + ps_literal(digest),
        'cleanup': 'The normal-UAC parent stops only its retained root, confirms exit, then waits for the controller. Private product backup is preserved; no automatic registry/LocalLow restore or shared-service changes.'}
    (run_root / 'sdk-route-frozen.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--policy', type=Path)
    source.add_argument('--local-service', help='Verified owned loopback origin; rebuild exact CN2.8.01 targets using --synthetic-account.')
    parser.add_argument('--dispatch-build',type=Path)
    parser.add_argument('--synthetic-account',type=Path,help='Owned loopback service account only (000 prefix); copied privately and hash-pinned.')
    parser.add_argument('--ttl-seconds', type=int, default=900)
    parser.add_argument('--observation-seconds',type=int,choices=(25,35),default=25)
    parser.add_argument('--coexistence', type=Path,
                        help='ARK-39 pinned candidate/framework/scenario inputs for one bounded coexistence run')
    args = parser.parse_args()
    if args.local_service:
        if args.synthetic_account is None:
            parser.error('--local-service requires --synthetic-account from this service run')
        args.policy = local_service_policy(args.local_service, args.synthetic_account)
    coexistence = json.loads(args.coexistence.read_text(encoding='utf-8')) if args.coexistence else None
    freeze(args.policy, args.ttl_seconds,args.synthetic_account,args.dispatch_build,args.observation_seconds,coexistence)
