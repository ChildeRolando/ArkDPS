"""Inventory a pinned Windows client and proposed launch root without launching it."""

import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys

from probe_client import BASE, MANIFEST, REPO, UPDATE, UPDATE_VERSION, WINDOWS_X64_BUILD, execution_level


STATE_DIRS = {'crashsightlog', 'hgeventlog_encrypted', 'launcher_tmp', 'mmkv', 'sdkdata', 'sdklogs', 'u8data'}
INSTALL_METADATA = {'config.ini', 'game_files', 'verify_files'}
RUN_RESERVE = 20 * 1024**3


def group_for(path):
    name = path.parts[0].lower()
    if path.is_relative_to(UPDATE):
        return 'resource_overlay'
    if path.is_relative_to(BASE):
        return 'resource_base'
    if name in STATE_DIRS or name == 'eld_arknights.db' or path.is_relative_to(UPDATE.parent):
        return 'excluded_state'
    if name in INSTALL_METADATA:
        return 'opaque_install_metadata'
    if path.suffix.lower() == '.pdb':
        return 'optional_symbols'
    if name == 'arknights_data' or name in {'arknights.exe', 'gameassembly.dll', 'unityplayer.dll', 'baselib.dll'}:
        return 'client_core'
    return 'bundled_dependencies'


def directory_entries(root):
    def fail(error):
        raise error

    for folder, dirs, files in os.walk(root, onerror=fail):
        for name in dirs + files:
            path = Path(folder) / name
            status = path.lstat()
            if status.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f'Cannot inventory through junction or symlink: {path.relative_to(root)}')
            if stat.S_ISREG(status.st_mode):
                yield path.relative_to(root), status.st_size


def totals(entries):
    return {'files': len(entries), 'bytes': sum(entries.values())}


class AppIdBlob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]


def read_app_id(executable):
    wfp = ctypes.WinDLL('fwpuclnt')
    wfp.FwpmGetAppIdFromFileName0.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.POINTER(AppIdBlob))]
    wfp.FwpmGetAppIdFromFileName0.restype = wintypes.DWORD
    wfp.FwpmFreeMemory0.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    wfp.FwpmFreeMemory0.restype = None
    blob = ctypes.POINTER(AppIdBlob)()
    code = wfp.FwpmGetAppIdFromFileName0(str(executable), ctypes.byref(blob))
    if code:
        return {'api_status': f'0x{code:08X}'}
    try:
        value = ctypes.string_at(blob.contents.data, blob.contents.size)
        return {'api_status': '0x00000000', 'app_id_sha256': hashlib.sha256(value).hexdigest()}
    finally:
        allocated = ctypes.cast(blob, ctypes.c_void_p)
        wfp.FwpmFreeMemory0(ctypes.byref(allocated))


def snapshot(root, existing, target, *, include_files):
    sys.path.insert(0, str(REPO))
    from native_pc.probe_native_pc import verify_build

    build, _ = verify_build(root)
    if build.get('source_build') != WINDOWS_X64_BUILD or not build.get('known_build'):
        raise ValueError('Source client failed the existing official x64 2.8.01 build gate')

    resources = {}
    for label, relative in (('base', BASE), ('overlay', UPDATE)):
        contents = (root / relative / MANIFEST).read_bytes()
        config = json.loads(contents.decode('utf-8-sig'))
        resources[label] = {'version': config['versionId'], 'sha256': hashlib.sha256(contents).hexdigest()}
    if resources['overlay']['version'] != UPDATE_VERSION:
        raise ValueError('Source resource manifest does not match the pinned update version')

    groups = {}
    for path, size in directory_entries(root):
        groups.setdefault(group_for(path), {})[path.as_posix()] = size
    payload = {name: size for group, files in groups.items()
               if group not in {'excluded_state', 'optional_symbols'} for name, size in files.items()}

    original_app = root / 'Arknights.exe'
    app_id = read_app_id(original_app)
    checked = []
    for copy in existing:
        files_on_disk = {path.as_posix(): size for path, size in directory_entries(copy)}
        missing = {name: size for name, size in payload.items() if name not in files_on_disk}
        changed = {name: size for name, size in payload.items()
                   if name in files_on_disk and files_on_disk[name] != size}
        copy_build, _ = verify_build(copy)
        copy_id = read_app_id(copy / 'Arknights.exe')
        summary = {'path': str(copy), 'files_on_disk': totals(files_on_disk), 'missing': totals(missing),
                   'size_mismatch': totals(changed), 'build_matches': copy_build == build,
                   'missing_by_group': {group: totals({name: missing[name] for name in names if name in missing})
                                        for group, names in groups.items() if group != 'excluded_state'},
                   'wfp_app_id': copy_id,
                   'wfp_app_id_distinct_from_source': (app_id.get('app_id_sha256') is not None
                                                      and copy_id.get('app_id_sha256') is not None
                                                      and app_id != copy_id)}
        if include_files:
            summary['missing_paths'] = sorted(missing)
            summary['size_mismatch_paths'] = sorted(changed)
        checked.append(summary)

    free = shutil.disk_usage(target.anchor).free
    owned_size = sum(payload.values())
    report = {
        'observed_utc': datetime.now(timezone.utc).isoformat(),
        'runtime_ready': False,
        'client_started': False,
        'source': str(root),
        'source_build': build,
        'embedded_execution_level': execution_level(original_app),
        'resources': resources,
        'groups': {group: totals(files) for group, files in groups.items()},
        'staging_payload_budget': totals(payload),
        'existing_test_copies': checked,
        'source_wfp_app_id': app_id,
        'target': {'root': str(target), 'exists': target.exists(), 'free_bytes': free,
                   'free_after_payload_bytes': free - owned_size,
                   'recommended_minimum_free_bytes': owned_size + RUN_RESERVE,
                   'meets_storage_budget': free >= owned_size + RUN_RESERVE,
                   'writes_attempted': False},
    }
    if include_files:
        # Keep filenames of installed payloads, without collecting user state filenames or contents.
        report['payload_files'] = sorted(payload.items())
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--target', required=True, type=Path, help='Proposed absolute path, only used for reads')
    parser.add_argument('--existing', action='append', default=[], type=Path, help='Previously staged test client')
    parser.add_argument('--include-files', action='store_true', help='Include every candidate payload file and size')
    args = parser.parse_args()
    if not args.target.is_absolute():
        parser.error('--target must be an absolute Windows path')
    result = snapshot(args.source.resolve(strict=True), [path.resolve(strict=True) for path in args.existing],
                      args.target, include_files=args.include_files)
    print(json.dumps(result, ensure_ascii=False, indent=2))
