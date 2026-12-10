"""Freeze the SDK-only normal-UAC work package; never launches a client."""
import argparse
import hashlib
import json
import os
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


def freeze(policy_path, ttl_seconds, synthetic_account=None, dispatch_build=None, observation_seconds=25):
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
    sources += [HERE / name for name in ('sdk_route_client.py', 'sdk_route_observer.py', 'sdk_route_probe.js')]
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
    parser.add_argument('--policy', type=Path)
    parser.add_argument('--dispatch-build',type=Path)
    parser.add_argument('--synthetic-account',type=Path,help='Owned loopback service account only (000 prefix); copied privately and hash-pinned.')
    parser.add_argument('--ttl-seconds', type=int, default=900)
    parser.add_argument('--observation-seconds',type=int,choices=(25,35),default=25)
    args = parser.parse_args()
    freeze(args.policy, args.ttl_seconds,args.synthetic_account,args.dispatch_build,args.observation_seconds)
