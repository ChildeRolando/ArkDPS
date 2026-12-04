"""Stage owned client inputs and probe Win32 process creation without running the game."""

import _winapi
import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree


REPO = Path(__file__).resolve().parents[2]
BASE = Path('Arknights_Data/StreamingAssets/AB/Windows')
UPDATE = Path('Arknights_Data/PersistentData/Bundles')
MANIFEST = 'hot_update_list.json'
UPDATE_VERSION = '26-11-27-15-08-30-14016618'
WINDOWS_X64_BUILD = 'win-x64:814b3bc4344cc46df5d1e0b5817acb41510f46d22e611c509688e9829e660c81'


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def transfer(source, target):
    checksum = hashlib.sha256()
    with source.open('rb') as reader, target.open('xb') as writer:
        for block in iter(lambda: reader.read(1024 * 1024), b''):
            checksum.update(block)
            writer.write(block)
    return checksum.hexdigest()


def read_manifest(source, directory, report):
    original = source / directory / MANIFEST
    copied = report / (directory.name + '-' + MANIFEST)
    digest = transfer(original, copied)
    manifest = json.loads(copied.read_text(encoding='utf-8-sig'))
    return {'version': manifest['versionId'], 'manifest_version': manifest['manifestVersion'],
            'manifest_sha256': digest, 'manifest_assets': len(manifest['abInfos'] or []),
            'manifest_packs': len(manifest['packInfos'] or [])}


def desktop_api():
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    user.CreateDesktopW.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.CloseDesktop.restype = wintypes.BOOL
    user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user.GetThreadDesktop.restype = wintypes.HANDLE
    user.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    user.GetUserObjectInformationW.restype = wintypes.BOOL
    return user


def desktop_name(user, handle):
    name = ctypes.create_unicode_buffer(256)
    if not user.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return name.value


def active_desktop(user):
    handle = user.OpenInputDesktop(0, False, 0x0001)
    if not handle:
        return {'api': 'OpenInputDesktop', 'winerror': ctypes.get_last_error()}
    try:
        return desktop_name(user, handle)
    finally:
        user.CloseDesktop(handle)


def spawn(command, cwd, desktop, suspended):
    startup = subprocess.STARTUPINFO()
    startup.lpDesktop = desktop
    return _winapi.CreateProcess(command[0], subprocess.list2cmdline(command), None, None, False,
                                 subprocess.CREATE_NO_WINDOW | (4 if suspended else 0),
                                 None, str(cwd), startup)


def birth(handle, pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel.ProcessIdToSessionId.restype = wintypes.BOOL
    times = [wintypes.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    ticks = times[0].dwLowDateTime + (times[0].dwHighDateTime << 32)
    started = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ticks // 10)
    session = wintypes.DWORD()
    if not kernel.ProcessIdToSessionId(pid, ctypes.byref(session)):
        raise ctypes.WinError(ctypes.get_last_error())
    return {'pid': pid, 'created_utc': started.isoformat(), 'session_id': session.value}


def execution_level(path):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    module = wintypes.HMODULE
    kernel.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel.LoadLibraryExW.restype = module
    kernel.FreeLibrary.argtypes = [module]
    kernel.FindResourceW.argtypes = [module, ctypes.c_void_p, ctypes.c_void_p]
    kernel.FindResourceW.restype = wintypes.HANDLE
    kernel.LoadResource.argtypes = [module, wintypes.HANDLE]
    kernel.LoadResource.restype = wintypes.HANDLE
    kernel.SizeofResource.argtypes = [module, wintypes.HANDLE]
    kernel.SizeofResource.restype = wintypes.DWORD
    kernel.LockResource.argtypes = [wintypes.HANDLE]
    kernel.LockResource.restype = ctypes.c_void_p
    instance = kernel.LoadLibraryExW(str(path), None, 0x22)
    if not instance:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        resource = kernel.FindResourceW(instance, 1, 24)
        if not resource:
            return {'api': 'FindResourceW', 'winerror': ctypes.get_last_error()}
        data = kernel.LockResource(kernel.LoadResource(instance, resource))
        if not data:
            return {'api': 'LoadResource / LockResource', 'winerror': ctypes.get_last_error()}
        manifest = ElementTree.fromstring(ctypes.string_at(data, kernel.SizeofResource(instance, resource)).rstrip(b'\0'))
        required = manifest.find('.//{*}requestedExecutionLevel')
        return dict(required.attrib) if required is not None else {}
    finally:
        kernel.FreeLibrary(instance)


def child_probe(path):
    user = desktop_api()
    user.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                    wintypes.DWORD, *([ctypes.c_int] * 4),
                                    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    user.CreateWindowExW.restype = wintypes.HWND
    user.DestroyWindow.argtypes = [wintypes.HWND]
    kernel = ctypes.WinDLL('kernel32')
    desktop = desktop_name(user, user.GetThreadDesktop(kernel.GetCurrentThreadId()))
    window = user.CreateWindowExW(0, 'STATIC', 'ARK-40 hidden window probe', 0, 0, 0, 20, 20,
                                  None, None, None, None)
    result = {'desktop': desktop, 'window_created': bool(window)}
    if window:
        user.DestroyWindow(window)
    else:
        result['winerror'] = ctypes.get_last_error()
    save(path, result)


def launch_probes(work, client):
    user = desktop_api()
    before = active_desktop(user)
    name = 'ARK40-' + secrets.token_hex(6)
    desktop = user.CreateDesktopW(name, None, None, 0, 0x0001 | 0x0002 | 0x0040 | 0x0080, None)
    report = {'active_desktop_before': before,
              'executable_manifest': execution_level(client / 'Arknights.exe')}
    if not desktop:
        report['private_desktop'] = {'api': 'CreateDesktopW', 'winerror': ctypes.get_last_error()}
    else:
        child_out = work / (name + '-window.json')
        handle = thread = None
        try:
            handle, thread, pid, _ = spawn([sys.executable, '-B', str(Path(__file__).resolve()),
                                           '--window-probe', str(child_out)],
                                           work, name, False)
            wait = _winapi.WaitForSingleObject(handle, 10_000)
            report['private_desktop'] = {'name': name, 'probe_pid': pid,
                                         'process_exit': _winapi.GetExitCodeProcess(handle), 'wait': wait}
            if child_out.is_file():
                window = json.loads(child_out.read_text(encoding='utf-8'))
                report['private_desktop']['window_probe'] = window
                report['private_desktop']['requested_desktop_confirmed'] = window['desktop'] == name
            if wait == _winapi.WAIT_TIMEOUT:
                _winapi.TerminateProcess(handle, 1)
                _winapi.WaitForSingleObject(handle, 5000)
        except OSError as error:
            report['private_desktop'] = {'api': 'CreateProcessW', 'winerror': error.winerror}
        finally:
            if thread is not None:
                _winapi.CloseHandle(thread)
            if handle is not None:
                _winapi.CloseHandle(handle)

    process = initial_thread = None
    try:
        process, initial_thread, pid, _ = spawn([str(client / 'Arknights.exe')], client, name if desktop else None,
                                                suspended=True)
        report['client_process'] = {**birth(process, pid), 'initial_thread_resumed': False}
    except OSError as error:
        report['client_process'] = {'api': 'CreateProcessW' if process is None else 'GetProcessTimes or ProcessIdToSessionId',
                                    'winerror': error.winerror}
    finally:
        if process is not None:
            _winapi.TerminateProcess(process, 0)
            report['client_process']['terminated'] = _winapi.WaitForSingleObject(process, 5000) == 0
            _winapi.CloseHandle(initial_thread)
            _winapi.CloseHandle(process)
        if desktop:
            user.CloseDesktop(desktop)
    report['active_desktop_after'] = active_desktop(user)
    return report


def prepare(source, repo, copy_overlay, run_root):
    sys.path.insert(0, str(repo))
    from native_pc.probe_native_pc import verify_build

    live, _ = verify_build(source)
    if not live['known_build'] or not live['amd64'] or live['source_build'] != WINDOWS_X64_BUILD:
        raise RuntimeError('Source client is not the pinned official Windows x64 2.8.01 build')
    run_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='client-', dir=run_root))
    print(f'Client artifacts: {work}', flush=True)
    client = work / 'game'
    results = {'runtime_ready': False, 'source_build': live['source_build'],
               'base_resources': read_manifest(source, BASE, work),
               'update_resources': read_manifest(source, UPDATE, work)}
    if results['update_resources']['version'] != UPDATE_VERSION:
        raise RuntimeError('Source resource manifest is not the pinned Windows update')
    results['workspace_free_bytes'] = shutil.disk_usage(work).free
    results['base_resource_bytes'] = sum(p.stat().st_size for p in (source / BASE).rglob('*') if p.is_file())
    results['base_payload_staged'] = False
    for row in live['files']:
        relative = Path(row['file'])
        target = client / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if transfer(source / relative, target) != row['sha256']:
            raise RuntimeError(f'Source changed during copy of {relative}')
    copied, _ = verify_build(client)
    if copied != live:
        raise RuntimeError('Copied client files failed the same build gate')
    results['copied_build_evidence'] = copied
    if copy_overlay:
        manifest_rows = []
        for asset in sorted((source / UPDATE).rglob('*')):
            if not asset.is_file():
                continue
            relative = asset.relative_to(source)
            if asset.is_symlink():
                raise ValueError(f'Unexpected symlink {relative}')
            dst = client / relative
            dst.parent.mkdir(parents=True, exist_ok=True)
            manifest_rows.append({'path': relative.as_posix(), 'sha256': transfer(asset, dst),
                                  'size': dst.stat().st_size})
        manifest_index = work / 'staged-overlay.sha256.json'
        save(manifest_index, manifest_rows)
        copied_update = client / UPDATE / MANIFEST
        digest = hashlib.sha256(copied_update.read_bytes()).hexdigest()
        if digest != results['update_resources']['manifest_sha256']:
            raise RuntimeError('Source update manifest changed while staging its payload')
        results['staged_overlay'] = {'files': len(manifest_rows), 'bytes': sum(row['size'] for row in manifest_rows),
                                     'index_sha256': hashlib.sha256(manifest_index.read_bytes()).hexdigest()}
    results['startup_probe'] = launch_probes(work, client)
    save(work / 'client-receipt.json', results)
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source', type=Path)
    cli.add_argument('--arkdps', type=Path, default=REPO)
    cli.add_argument('--run-root', type=Path, help='Directory for fresh run artifacts')
    cli.add_argument('--copy-overlay', action='store_true')
    cli.add_argument('--window-probe', type=Path, help=argparse.SUPPRESS)
    args = cli.parse_args()
    if args.window_probe:
        child_probe(args.window_probe)
    else:
        if not args.source or not args.run_root:
            cli.error('--source and --run-root are required')
        prepare(args.source.resolve(strict=True), args.arkdps.resolve(strict=True), args.copy_overlay,
                args.run_root.resolve())
