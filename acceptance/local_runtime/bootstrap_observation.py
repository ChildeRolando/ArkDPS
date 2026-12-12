"""ARK-40 read-only client plan and owned Windows socket/profile fixtures."""

import argparse
import ctypes
import hashlib
import ipaddress
import json
import mmap
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import winreg
import zipfile

from plan_client import read_app_id
from probe_client import BASE, MANIFEST, REPO, UPDATE, WINDOWS_X64_BUILD, birth, execution_level, save
from serve import MYSQL_ZIP_SHA, SERVER_ZIP_SHA, require_hash, sha256


METADATA = ('config.ini', 'game_files', 'verify_files')
TARGETS = ('Arknights.exe', 'PlatformProcess.exe', 'QtWebEngineProcess.exe', 'CefView/CefViewWing.exe')
CLIENT_SCAN = (*TARGETS, 'ArknightsBase.dll', 'GameAssembly.dll', 'UnityPlayer.dll', 'PlatformProcess.dll',
               'hgsdk.dll', 'hgdownloadsdk.dll', 'U8SDK.dll', 'webviewsdk.dll')
ACE = {'AntiCheatExpert/ACE-Setup64.exe', 'AntiCheatExpert/ACE-Service64.exe'}
RESOURCE_MANIFESTS = (BASE / MANIFEST, UPDATE / MANIFEST)
CLIENT_ROOT = Path('D:/ArkDPS-ARK40/CN-2.8.01/game')
FIXED_ARCHIVES = {'localarknights.zip': SERVER_ZIP_SHA, 'mysql-8.0.46-winx64.zip': MYSQL_ZIP_SHA}


def owned_path(path):
    path = path.absolute()
    for part in (path, *path.parents):
        if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'Reparse point: {part}')
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f'Expected an independent file: {path}')
    return path


def references(path):
    with path.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as binary:
        return [name for name in METADATA
                if any(re.search(re.escape(name.encode(encoding)), binary, re.IGNORECASE)
                       for encoding in ('ascii', 'utf-16le'))]


def file_shape(path):
    data = path.read_bytes()
    try:
        data.decode('utf-8-sig')
        utf8 = True
    except UnicodeDecodeError:
        utf8 = False
    return {'bytes': len(data), 'utf8': utf8, 'nul_bytes': b'\0' in data,
            'block_aligned_16': len(data) % 16 == 0,
            'ini_section': bool(re.search(br'(?m)^\s*\[[a-zA-Z0-9_. -]+\]\s*$', data)),
            'recognized_container': next((label for magic, label in (
                (b'PK\x03\x04', 'ZIP'), (bytes.fromhex('377abcaf271c'), '7z'),
                (b'SQLite format 3\0', 'SQLite'), (b'\x1f\x8b', 'gzip'), (b'MZ', 'PE'))
                if data.startswith(magic)), None)}


def plan(args):
    sys.path.insert(0, str(REPO))
    from native_pc.probe_native_pc import verify_build

    client = args.client.absolute()
    if client != CLIENT_ROOT:
        raise ValueError(f'Expected the approved resource copy at {CLIENT_ROOT}')
    freeze = json.loads(args.freeze.read_text(encoding='utf-8-sig'))
    frozen = {row['path']: row for row in freeze['files']}
    build, _ = verify_build(client)
    if not build['known_build'] or not build['amd64'] or build['source_build'] != WINDOWS_X64_BUILD:
        raise ValueError('Client failed the pinned three-file build gate')

    for name in (*TARGETS, *(path.as_posix() for path in RESOURCE_MANIFESTS)):
        path = owned_path(client / name)
        if sha256(path) != frozen[name]['sha256']:
            raise ValueError(f'Frozen input changed: {name}')
    images = {path.relative_to(client).as_posix() for path in client.rglob('*.exe')}
    if images != {*TARGETS, *ACE}:
        raise ValueError('Executable set changed; review every image before proceeding')

    scope = {}
    for name in TARGETS:
        test = read_app_id(client / name)
        live = read_app_id(args.source / name)
        if not test.get('app_id_sha256') or not live.get('app_id_sha256') or test == live:
            raise ValueError(f'Cannot distinguish copied and source images for WFP: {name}')
        scope[name] = {'sha256': frozen[name]['sha256'], 'copy_app_id': test, 'source_app_id': live}

    source_shapes = {name: file_shape(args.source / name) for name in METADATA}
    hits = {name: references(client / name) for name in CLIENT_SCAN}
    launcher_hits = {name: references(args.launcher / name) for name in (
        'Launcher.exe', 'Games.exe', 'Patch.exe', 'Updater.exe', 'Uninstall.exe', 'hgdownloadsdk.dll')}
    archive_hits = {}
    for archive in args.archive:
        if archive.name not in FIXED_ARCHIVES:
            raise ValueError(f'Archive not covered by the fixed server inputs: {archive.name}')
        require_hash(archive, FIXED_ARCHIVES[archive.name])
        with zipfile.ZipFile(archive) as file:
            archive_hits[archive.name] = sorted({Path(name).name for name in file.namelist()
                                                 if Path(name).name.lower() in METADATA})
    if any(os.path.lexists(client / name) for name in METADATA):
        raise ValueError('Copy contains unexpected install metadata; verify clean provenance first')
    return {
        'runtime_ready': False,
        'bootstrap_observation': 'not_executed',
        'launch_allowed': False,
        'build': build,
        'execution_level': execution_level(client / TARGETS[0]),
        'frozen_manifest_sha256': sha256(args.freeze),
        'metadata': {'installed_shapes_only': source_shapes, 'literal_name_matches': hits,
                     'launcher_literal_name_matches': launcher_hits,
                     'launcher_games_sha256': sha256(args.launcher / 'Games.exe'),
                     'archive_members': archive_hits,
                     'frozen_members': sorted(set(METADATA) & set(frozen)), 'copied_members': [],
                     'reconstructed': []},
        'planned_blocks': scope,
        'excluded_shared_ace': sorted(ACE),
        'remaining_gates': ['actual blocking evidence', 'DNS and shared broker containment',
                            'independent user state', 'explicit approval for one launch'],
    }


def known_local_appdata():
    # SHGetFolderPathW (CSIDL_LOCAL_APPDATA), independently of the environment string.
    path = ctypes.create_unicode_buffer(260)
    status = ctypes.windll.shell32.SHGetFolderPathW(None, 0x401c, None, 0, path)
    if status != 0:
        raise OSError(f'SHGetFolderPathW HRESULT={status & 0xffffffff:#x}')
    return path.value


def profile_fixture(work):
    env = os.environ.copy()
    for key in ('USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP'):
        directory = work / key
        directory.mkdir()
        env[key] = str(directory)
    # Give a USERPROFILE-relative known-folder lookup a real directory as well.
    (work / 'USERPROFILE' / 'AppData' / 'Local').mkdir(parents=True)
    # Only emit comparisons, including no account name, profile path or SID.
    code = """
import ctypes, hashlib, json, os, sys, winreg
path = ctypes.create_unicode_buffer(260)
status = ctypes.windll.shell32.SHGetFolderPathW(None, 0x401c, None, 0, path)
if status:
    print(f'SHGetFolderPathW HRESULT={status & 0xffffffff:#x}')
    sys.exit(2)
known = os.path.normcase(path.value)
with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
    hive_profile = winreg.QueryValueEx(key, 'USERPROFILE')[0]
print(json.dumps({
    'known_local_appdata_still_current_profile': hashlib.sha256(known.encode()).hexdigest() == sys.argv[1],
    'known_local_appdata_matches_env': known == os.path.normcase(os.environ['LOCALAPPDATA']),
    'known_local_appdata_under_env_userprofile': known.startswith(os.path.normcase(os.environ['USERPROFILE']) + chr(92)),
    'current_hkcu_volatile_profile_unchanged': hashlib.sha256(os.path.normcase(hive_profile).encode()).hexdigest() == sys.argv[2],
    'hkcu_volatile_profile_matches_env': os.path.normcase(hive_profile) == os.path.normcase(os.environ['USERPROFILE']),
}))
"""
    expected = hashlib.sha256(os.path.normcase(known_local_appdata()).encode()).hexdigest()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        hive_profile = winreg.QueryValueEx(key, 'USERPROFILE')[0]
    hive_digest = hashlib.sha256(os.path.normcase(hive_profile).encode()).hexdigest()
    result = subprocess.run([sys.executable, '-I', '-B', '-c', code, expected, hive_digest],
                            env=env, capture_output=True, text=True, timeout=5, check=False)
    if result.returncode:
        raise RuntimeError(f'Profile control failed: exit={result.returncode}, probe={result.stdout.strip()!r}')
    return {'environment_redirect_applied': True, **json.loads(result.stdout)}


def echo_once(listener, protocol, nonce, received):
    try:
        if protocol == 'udp':
            data, address = listener.recvfrom(64)
            if data == nonce:
                received.set()
                listener.sendto(data, address)
        else:
            stream, _ = listener.accept()
            with stream:
                stream.settimeout(1)
                with stream.makefile('rb') as reader:
                    data = reader.read(len(nonce))
                if data == nonce:
                    received.set()
                    stream.sendall(data)
                    stream.recv(1)  # Let the client close first, including when exercising port 53.
    except TimeoutError:
        pass


def dial(image, address, protocol, port=0):
    # bind() first, so a typo or a remote address cannot generate external traffic.
    version = ipaddress.ip_address(address).version
    family = socket.AF_INET if version == 4 else socket.AF_INET6
    kind = socket.SOCK_STREAM if protocol == 'tcp' else socket.SOCK_DGRAM
    nonce = secrets.token_hex(16)
    received = threading.Event()
    with socket.socket(family, kind) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        if version == 6:
            listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        bind_address = socket.getaddrinfo(
            address, port, family, kind, flags=socket.AI_NUMERICHOST | socket.AI_NUMERICSERV)[0][4]
        listener.bind(bind_address)
        if protocol == 'tcp':
            listener.listen(1)
        listener.settimeout(1.8)
        port = listener.getsockname()[1]
        thread = threading.Thread(target=echo_once, args=(listener, protocol, nonce.encode('ascii'), received))
        thread.start()
        with subprocess.Popen([image, 'dial', protocol, address, str(port), nonce],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            identity = birth(int(process._handle), process.pid)
            try:
                out, err = process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                out, err = process.communicate()
                err = 'socket probe deadline expired'
        thread.join(timeout=2)
    return {**identity, 'version': version, 'loopback': ipaddress.ip_address(address).is_loopback,
            'protocol': protocol, 'port': port, 'exit': process.returncode,
            'echo': out.strip() == 'echo' and received.is_set(), 'listener_received': received.is_set(),
            'socket_error': err.strip()}


def matrix(image, addresses):
    results = []
    for address in addresses:
        port = 53 if ipaddress.ip_address(address).is_loopback else 0
        for protocol in ('tcp', 'udp'):
            results.append(dial(image, address, protocol, port))
    return results


def collect_lines(process, lines, active):
    for line in process.stdout:
        lines.put(line.strip())
        if line.strip() == 'active':
            active.set()


def guarded(args, work, targets, target, control, addresses, report):
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError('Use an explicitly approved elevated console for the owned fixture')
    lines = queue.SimpleQueue()
    active = threading.Event()
    with (work / 'wfp.stderr.txt').open('w', encoding='utf-8') as errors:
        with subprocess.Popen([args.helper, 'hold-blocks', '45', *targets],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True) as guard:
            reader = threading.Thread(target=collect_lines, args=(guard, lines, active))
            reader.start()
            try:
                if not active.wait(5) or guard.poll() is not None:
                    raise RuntimeError('WFP policy activation failed or timed out')
                if args.force_probe_failure:
                    raise RuntimeError('Requested owned-fixture rollback check')
                report['guarded_probes'] = matrix(target, addresses)
                report['unmatched_control'] = matrix(control, addresses)
            finally:
                try:
                    guard.stdin.write('close\n')
                    guard.stdin.flush()
                    guard.wait(timeout=6)
                except (BrokenPipeError, subprocess.TimeoutExpired):
                    if guard.poll() is None:
                        guard.kill()
                    guard.wait(timeout=5)
                reader.join(timeout=3)
                report['wfp'] = [lines.get_nowait() for _ in range(lines.qsize())]
                report['wfp_exit'] = guard.returncode
                report['after_removal'] = matrix(target, addresses)
                report['rollback_confirmed'] = (
                    'removed 4' in report['wfp'] and not report['wfp_exit'] and
                    all(row['echo'] for row in report['after_removal']))
    events = [line.split() for line in report['wfp'] if line.startswith('drop ')]
    filters = [line.split() for line in report['wfp'] if line.startswith('filter 0 connect-')]
    ids_by_version = {int(fields[2][-1]): fields[3] for fields in filters}
    for row in report['guarded_probes']:
        ip_protocol = '6' if row['protocol'] == 'tcp' else '17'
        # Require a matching classify-drop from our filter and no owned listener delivery.
        # The WFP header must include the IP protocol and remote port.
        observed = any(fields[2] == ids_by_version.get(row['version']) and int(fields[4]) & 0x11 == 0x11
                       and fields[5] == ip_protocol and int(fields[7]) == row['port']
                       for fields in events)
        if row['listener_received'] or not observed:
            raise RuntimeError('Owned WFP rejection was not demonstrated for every flow')
    if (not report['rollback_confirmed'] or any(not row['echo'] for row in report['unmatched_control']) or
            any(line.startswith('drop-enumeration-saturated') for line in report['wfp'])):
        raise RuntimeError('Unmatched control or rollback was not demonstrated')
    report['fixture_guard_pass'] = True


def fixture(args):
    report = {'runtime_ready': False, 'bootstrap_observation': 'not_executed',
              'fixture_guard_pass': False, 'system_filters_requested': args.with_rules}
    args.helper = owned_path(args.helper)
    root = args.run_root.resolve(strict=True)
    # Run the harness only with loopback and optional local-interface addresses of this host.
    addresses = list(dict.fromkeys(['127.0.0.1', '::1', *args.local_address]))
    if len(addresses) > 4:
        raise ValueError('Use at most two extra local addresses per bounded fixture run')
    work = Path(tempfile.mkdtemp(prefix='ark40-bootstrap-', dir=root))
    print(f'Receipt directory: {work}', flush=True)
    target = work / 'target' / 'bootstrap_wfp.exe'
    control = work / 'control' / 'bootstrap_wfp.exe'
    try:
        report['fixture_sha256'] = sha256(args.helper)
        for path in (target, control):
            path.parent.mkdir()
            shutil.copyfile(args.helper, path)
            owned_path(path)
            if sha256(path) != report['fixture_sha256']:
                raise RuntimeError('Fixture executable changed during staging')
        report['fixture_app_ids'] = [read_app_id(path) for path in (target, control)]
        ids = {row.get('app_id_sha256') for row in report['fixture_app_ids']}
        if None in ids or len(ids) != 2:
            raise RuntimeError('Identical fixture binary copies have no distinct WFP App IDs')
        report['profile_control'] = profile_fixture(work)
        job = subprocess.run([args.helper, 'job-probe', target], capture_output=True, text=True, timeout=8)
        if job.returncode:
            raise RuntimeError(f'Owned job fixture failed: {job.stderr.strip()}')
        pid, filetime = map(int, job.stdout.split())
        report['job_control'] = {'owned_child_pid': pid, 'creation_filetime_utc': filetime,
                                 'exited_after_job_handle_close': True}
        report['baseline'] = matrix(target, addresses)
        if any(not row['echo'] for row in report['baseline']):
            raise RuntimeError('Fixture failed without ARK-40 rules; cannot interpret blocked flows')
        if args.with_rules:
            guarded(args, work, [target], target, control, addresses, report)
    except Exception as error:
        report['error'] = str(error)
        raise
    finally:
        save(work / 'fixture-receipt.json', report)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest='mode', required=True)
    planning = modes.add_parser('plan', help='read-only verification of the copied build and metadata sources')
    planning.add_argument('--source', required=True, type=Path)
    planning.add_argument('--client', default=CLIENT_ROOT, type=Path)
    planning.add_argument('--launcher', required=True, type=Path, help='Launcher 1.6.0 binary directory')
    planning.add_argument('--freeze', required=True, type=Path)
    planning.add_argument('--archive', default=[], action='append', type=Path)
    planning.add_argument('--receipt', type=Path)
    testing = modes.add_parser('fixture', help='owned loopback probes, optionally with reviewed temporary rules')
    testing.add_argument('--helper', required=True, type=Path)
    testing.add_argument('--run-root', required=True, type=Path)
    testing.add_argument('--local-address', default=[], action='append', help='optional bound host interface IP')
    testing.add_argument('--with-rules', action='store_true', help='requires separately authorized elevation')
    testing.add_argument('--force-probe-failure', action='store_true', help='exercise cleanup after activation')
    args = cli.parse_args()
    if args.mode == 'plan':
        result = plan(args)
        if args.receipt:
            save(args.receipt, result)
        else:
            print(json.dumps(result, indent=2))
    else:
        if args.force_probe_failure and not args.with_rules:
            cli.error('--force-probe-failure requires --with-rules')
        fixture(args)


if __name__ == '__main__':
    main()
