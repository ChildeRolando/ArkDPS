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
REQUIRED_DISTRIBUTION_CONFIGS = {
    Path(name): entry for name, entry in json.loads(
        Path(__file__).with_name('distribution_config_inputs.json').read_text(encoding='utf-8')).items()
}
RUN_RESERVE = 20 * 1024**3


def group_for(path):
    name = path.parts[0].lower()
    if path in REQUIRED_DISTRIBUTION_CONFIGS:
        return 'required_distribution_config'
    if path.is_relative_to(UPDATE):
        return 'resource_overlay'
    if path.is_relative_to(BASE):
        return 'resource_base'
    if name in STATE_DIRS or name == 'eld_arknights.db' or path.is_relative_to(UPDATE.parent):
        return 'excluded_state'
    if name in INSTALL_METADATA:
        return 'opaque_install_metadata'
    if name == 'arknights_data' or name in {'arknights.exe', 'gameassembly.dll', 'unityplayer.dll', 'baselib.dll'}:
        return 'client_core'
    return 'bundled_dependencies'


def directory_entries(root):
    def fail(error):
        raise error

    inspect_path(root)
    for folder, dirs, files in os.walk(root, onerror=fail):
        for name in dirs + files:
            path = Path(folder) / name
            status = inspect_path(path)
            if stat.S_ISREG(status.st_mode):
                yield path.relative_to(root), status.st_size


def inspect_path(path):
    status = path.lstat()
    if status.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f'Cannot use junction or symlink: {path}')
    return status


def file_sha256(path, size):
    before = inspect_path(path)
    if not stat.S_ISREG(before.st_mode) or before.st_size != size or path.resolve() != path:
        raise ValueError(f'Unexpected file path, type or size: {path}')
    checksum = hashlib.sha256()
    read = 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
            read += len(block)
    after = inspect_path(path)
    if read != size or (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError(f'File changed while hashing: {path}')
    return checksum.hexdigest()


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


def launcher_metadata(root, build, files, evidence_path):
    observed = {name.casefold() for name in files}
    missing = sorted(INSTALL_METADATA - observed)
    if missing:
        raise ValueError('Launcher install metadata missing: ' + ', '.join(missing))
    if observed != INSTALL_METADATA or len(files) != len(INSTALL_METADATA):
        raise ValueError('Expected exactly three root-level installation metadata files')

    evidence = json.loads(evidence_path.read_text(encoding='utf-8-sig'))
    parsed = evidence.get('evidence', {})
    if (Path(evidence.get('source_root', '')) != root
            or evidence.get('launcher_config_entry_md5_matches_source_and_copy') is not True
            or not parsed.get('original_config_parse_time_local')
            or not parsed.get('source_config_launch_version')
            or parsed.get('source_config_entry', '').casefold() != 'arknights.exe'):
        raise ValueError('Launcher evidence must bind the source to the official parsed entry')
    checks = evidence.get('build_checks', {})
    for row in build['files']:
        check = checks.get(row['file'], {})
        if check.get('source_sha256') != row['sha256'] or check.get('copy_sha256') != row['sha256']:
            raise ValueError(f'Launcher evidence build mismatch: {row["file"]}')

    recorded = {row['name'].casefold(): row for row in evidence.get('created_files', [])}
    if recorded.keys() != INSTALL_METADATA or len(evidence['created_files']) != len(INSTALL_METADATA):
        raise ValueError('Launcher evidence must contain exactly the three installation metadata files')
    hashes = {}
    for name, size in files.items():
        row = recorded[name.casefold()]
        if (size <= 0 or row.get('bytes') != size or row.get('readback_matched') is not True
                or file_sha256(root / name, size) != row.get('sha256')):
            raise ValueError(f'Launcher install metadata does not match verified bytes: {name}')
        hashes[name] = row['sha256']
    return hashes


def distribution_config_hashes(root, files):
    present = {Path(name): name for name in files}
    hashes = {}
    for path, expected in REQUIRED_DISTRIBUTION_CONFIGS.items():
        if path not in present:
            raise ValueError(f'Required distribution config missing: {path.as_posix()}')
        name = present[path]
        if files[name] != expected['bytes'] or file_sha256(root / name, files[name]) != expected['sha256']:
            raise ValueError(f'Required distribution config differs from the official repair: {name}')
        hashes[name] = expected['sha256']
    return hashes


def source_payload(root, launcher_install_evidence=None):
    sys.path.insert(0, str(REPO))
    from native_pc.probe_native_pc import verify_build

    if root.resolve(strict=True) != root:
        raise ValueError('Source must be an absolute path without aliases')
    inspect_path(root)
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
    distribution_hashes = distribution_config_hashes(root, groups.get('required_distribution_config', {}))
    install_hashes = {}
    if launcher_install_evidence is not None:
        install_hashes = launcher_metadata(root, build, groups.get('opaque_install_metadata', {}),
                                           launcher_install_evidence)
    payload = {name: size for group, files in groups.items()
               if group not in {'excluded_state', 'opaque_install_metadata'}
               for name, size in files.items()}
    payload.update({name: groups['opaque_install_metadata'][name] for name in install_hashes})
    pinned = {row['file']: row['sha256'] for row in build.get('files', [])}
    pinned.update({(BASE / MANIFEST).as_posix(): resources['base']['sha256'],
                   (UPDATE / MANIFEST).as_posix(): resources['overlay']['sha256']})
    pinned.update(distribution_hashes)
    pinned.update(install_hashes)
    return build, resources, groups, payload, pinned


def snapshot(root, existing, target, *, include_files, launcher_install_evidence=None):
    build, resources, groups, payload, pinned = source_payload(root, launcher_install_evidence)
    from native_pc.probe_native_pc import verify_build

    original_app = root / 'Arknights.exe'
    app_id = read_app_id(original_app)
    distribution_names = sorted(groups.get('required_distribution_config', {}))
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
        invalid_configs = [name for name in distribution_names if name in missing or name in changed
                           or file_sha256(copy / name, payload[name]) != pinned[name]]
        summary['invalid_required_distribution_configs'] = invalid_configs
        if launcher_install_evidence is not None:
            mismatched = [name for name in sorted(groups['opaque_install_metadata'])
                          if name in files_on_disk and name not in changed
                          and file_sha256(copy / name, payload[name]) != pinned[name]]
            summary['launcher_metadata_hash_mismatch_paths'] = mismatched
            summary['launcher_precheck_passed'] = not (missing or changed or mismatched or invalid_configs) and copy_build == build
        checked.append(summary)

    free = shutil.disk_usage(target.anchor).free
    owned_size = sum(payload.values())
    report = {
        'observed_utc': datetime.now(timezone.utc).isoformat(),
        'runtime_ready': False,
        'client_started': False,
        'payload_mode': 'direct' if launcher_install_evidence is None else 'launcher-compatible',
        'launcher_recognition_verified': False,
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
    parser.add_argument('--launcher-install-evidence', type=Path,
                        help='Use launcher-compatible payload with verified same-build metadata')
    args = parser.parse_args()
    if not args.target.is_absolute():
        parser.error('--target must be an absolute Windows path')
    result = snapshot(args.source.absolute(), [path.absolute() for path in args.existing],
                      args.target, include_files=args.include_files,
                      launcher_install_evidence=args.launcher_install_evidence)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(any(copy['invalid_required_distribution_configs'] or not copy.get('launcher_precheck_passed', True)
                 for copy in result['existing_test_copies']))
