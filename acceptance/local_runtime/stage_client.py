"""Freeze and stage the planned Windows client payload without starting it."""

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import sys
from uuid import uuid4

from plan_client import RUN_RESERVE, directory_entries, file_sha256, inspect_path, source_payload
from probe_client import transfer


def freeze(source, launcher_install_evidence=None):
    build, resources, _, payload, pins = source_payload(source, launcher_install_evidence)
    files = []
    for name, size in sorted(payload.items()):
        digest = file_sha256(source / name, size)
        if name in pins and digest != pins[name]:
            raise ValueError(f'Pinned source fingerprint changed: {name}')
        files.append({'path': name, 'bytes': size, 'sha256': digest})
    if not pins.keys() <= payload.keys():
        raise ValueError('A pinned file is absent from the staging payload')
    return {'source': str(source), 'source_build': build['source_build'], 'resources': resources,
            'payload_mode': 'direct' if launcher_install_evidence is None else 'launcher-compatible',
            'files': files}


def stage(source, target, manifest, launcher_install_evidence=None):
    build, resources, _, payload, pins = source_payload(source, launcher_install_evidence)
    mode = 'direct' if launcher_install_evidence is None else 'launcher-compatible'
    if (Path(manifest['source']) != source or manifest['source_build'] != build['source_build']
            or manifest['resources'] != resources or manifest['payload_mode'] != mode):
        raise ValueError('Frozen manifest source, build, resources or payload mode differs from the plan')
    entries = {entry['path']: entry for entry in manifest['files']}
    missing = sorted(payload.keys() - entries.keys())
    extra = sorted(entries.keys() - payload.keys())
    if (missing or extra or len(entries) != len(manifest['files'])
            or len({name.casefold() for name in entries}) != len(entries)):
        raise ValueError(f'Frozen manifest differs from the planned payload (missing={missing}, extra={extra})')
    for name, row in entries.items():
        if row['bytes'] != payload[name] or (name in pins and row['sha256'] != pins[name]):
            raise ValueError(f'Frozen size or pinned fingerprint differs from the plan: {name}')

    if (target.resolve() != target or source.is_relative_to(target) or target.is_relative_to(source)
            or not target.parent.is_dir()):
        raise ValueError('Use a separate absolute target under an existing parent without aliases')
    if target.exists() and not target.is_dir():
        raise ValueError('The staging target must be a directory')
    present = dict((path.as_posix(), size) for path, size in directory_entries(target)) if target.exists() else {}
    unknown = sorted(present.keys() - entries.keys())
    if unknown:
        raise ValueError(f'Target contains files outside the frozen payload: {unknown}')
    for name in present:
        path = target / name
        row = entries[name]
        if inspect_path(path).st_nlink != 1 or file_sha256(path, row['bytes']) != row['sha256']:
            raise ValueError(f'Existing target differs from the frozen payload: {name}')

    pending = sorted(entries.keys() - present.keys())
    remaining_bytes = sum(entries[name]['bytes'] for name in pending)
    if shutil.disk_usage(target.parent).free < remaining_bytes + RUN_RESERVE:
        raise ValueError('Not enough free space for pending files plus 20 GiB reserve')
    target.mkdir(exist_ok=True)
    inspect_path(target)
    for name in pending:
        input_file = source / name
        if not stat.S_ISREG(inspect_path(input_file).st_mode) or input_file.resolve() != input_file:
            raise ValueError(f'Unexpected source file type or path: {name}')
        output_file = target / name
        if output_file.parent.resolve() != output_file.parent:
            raise ValueError(f'Target parent resolves through an alias: {name}')
        output_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = output_file.with_name(f'.stage-{uuid4().hex}.part')
        row = entries[name]
        try:
            if (transfer(input_file, temporary) != row['sha256']
                    or file_sha256(temporary, row['bytes']) != row['sha256']):
                raise ValueError(f'Copied bytes differ from frozen payload: {name}')
            # Windows rename preserves a destination published by anyone else in the meantime.
            temporary.rename(output_file)
        finally:
            temporary.unlink(missing_ok=True)

    return {'destination': str(target), 'source_build': build['source_build'], 'payload_mode': mode,
            'copied_files': len(pending), 'already_verified_files': len(present),
            'planned_payload_complete': True, 'launcher_recognition_verified': False, 'runtime_ready': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('freeze', 'copy'))
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True, help='New freeze output or existing copy input')
    parser.add_argument('--target', type=Path, help='Game directory to create or resume (copy only)')
    parser.add_argument('--launcher-install-evidence', type=Path,
                        help='Use launcher-compatible payload with verified same-build metadata')
    args = parser.parse_args()
    source = args.source.absolute()
    if os.name != 'nt':
        parser.error('Staging requires Windows')
    if args.action == 'copy' and args.target is None:
        parser.error('copy requires --target')
    if args.action == 'freeze' and args.manifest.resolve().is_relative_to(source):
        parser.error('Write the freeze manifest outside the source installation')
    try:
        if args.action == 'freeze':
            frozen = freeze(source, args.launcher_install_evidence)
            with args.manifest.open('x', encoding='utf-8') as stream:
                json.dump(frozen, stream, indent=2)
                stream.write('\n')
        else:
            manifest = json.loads(args.manifest.read_text(encoding='utf-8-sig'))
            result = stage(source, args.target.absolute(), manifest, args.launcher_install_evidence)
            print(json.dumps(result, indent=2))
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(json.dumps({'planned_payload_complete': False, 'runtime_ready': False, 'error': str(error)}))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
