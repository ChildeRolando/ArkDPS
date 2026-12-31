"""Verify the Windows release candidate, GitHub draft, or public release without publishing it."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import zipfile

import package_windows as package
import release_notes as notes
from native_pc.internal_entry import require_standard_pc_ledger

MANIFEST_PATH = 'metadata/release.json'
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_EXPANDED_BYTES = 750 * 1024 * 1024


def stream_digest(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(128 * 1024), b''):
        digest.update(chunk)
    return digest.hexdigest()


def member(archive, path, limit):
    name = 'ArkDPS/' + path
    if name not in archive.namelist() or archive.getinfo(name).file_size > limit:
        raise ValueError(f'Missing or oversized ZIP member: {path}')
    return archive.read(name)


def verify_archive(path, target, notes_bytes, *, layered):
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > 10000 or sum(item.file_size for item in members) > MAX_EXPANDED_BYTES:
            raise ValueError(f'Archive too large: {path.name}')
        names = {item.filename.casefold() for item in members}
        if len(names) != len(members) or any(not item.filename.startswith('ArkDPS/') for item in members):
            raise ValueError(f'Duplicate or invalid ZIP members: {path.name}')
        manifest_bytes = member(archive, MANIFEST_PATH, MAX_MANIFEST_BYTES)
        manifest = notes.read_json(manifest_bytes)
        if (manifest['version'] != target['version'] or manifest['head'] != target['head'] or
                manifest['update_protocol'] != package.UPDATE_PROTOCOL or
                manifest['update_executable'] != package.ExecutableName):
            raise ValueError(f'Package has the wrong release identity: {path.name}')
        paths = {item.filename[len('ArkDPS/'):] for item in members} - {MANIFEST_PATH}
        if layered:
            package.layered_manifest_paths(manifest, paths)
        elif paths != manifest['files'].keys():
            raise ValueError(f'ZIP members differ from release manifest: {path.name}')
        if member(archive, notes.NOTES_PATH, notes.MAX_NOTES_BYTES) != notes_bytes:
            raise ValueError(f'Packaged release notes differ from standalone asset: {path.name}')
        for name in paths:
            with archive.open('ArkDPS/' + name) as stream:
                if stream_digest(stream) != manifest['files'][name]:
                    raise ValueError(f'Payload digest mismatch in {path.name}: {name}')
        return manifest_bytes


def verify_ledger_payload(manifest):
    """Check the current writer inventory only for new candidates, never old update donors."""
    require_standard_pc_ledger(manifest)
    expected = {'collector/' + name for name in package.BACKEND}
    expected.update('collector/native_pc/' + name for name in (
        'frida_capture.py', 'frida_runtime.py', 'native_hook_source.py', 'native_hook_runtime.py'))
    files = manifest['files']
    missing = expected.difference(files)
    if missing:
        raise ValueError('PC C8 release missing collector files: ' + ', '.join(sorted(missing)))
    # Both listeners need the same runtime. Reconstruct the release declaration
    # from the already verified files instead of trusting two matching ZIPs.
    try:
        component = package.native_hook_component(files, released=True)
    except KeyError as exc:
        raise ValueError(f'PC C8 release missing native component {exc}') from exc
    if manifest.get('native_pc_native_hooks') != component:
        raise ValueError('PC C8 release does not identify the packaged native component')
    android = package.android_capture
    try:
        worker = android.component(files)
    except KeyError as exc:
        raise ValueError(f'PC C8 release missing MuMu ARM64 component {exc}') from exc
    declared = manifest.get(android.COMPONENT)
    if (declared != worker or type(declared.get('protocol')) is not int
            or type(declared.get('settlement_version')) is not int):
        raise ValueError('PC C8 release does not identify the MuMu ARM64 worker')
    for path in files:
        key = path.casefold()
        if key == 'collector/mumu_thread_guard.py':
            raise ValueError('Unexpected PC C8 probe: ' + path)
        if key.startswith('collector/mumu/') and path not in expected and path not in {
                'collector/' + name for name in android.PAYLOAD}:
            raise ValueError('Unexpected PC C8 probe: ' + path)
        if (key.startswith(('collector/event_probe', 'collector/mumu/event_probe'))
                and key.endswith('.js') and path not in expected):
            raise ValueError('Unexpected PC C8 probe: ' + path)


def verify_candidate(directory, version, head, *, test=False):
    expected = notes.committed_notes(package.ROOT, version, head, test=test)
    standalone = directory / notes.notes_asset_name(version)
    notes_bytes = standalone.read_bytes()
    if notes_bytes != notes.json_bytes(expected):
        raise ValueError('Standalone notes do not match the committed changelog and public catalog')
    body = notes.release_body(expected)
    if (directory / notes.body_file_name(version)).read_bytes() != body:
        raise ValueError('Generated Release body does not match the committed changelog')
    archive = directory / package.archive_name(version, True)
    update = directory / package.update_archive_name(archive.name)
    full_manifest = verify_archive(archive, expected['target'], notes_bytes, layered=False)
    update_manifest = verify_archive(update, expected['target'], notes_bytes, layered=True)
    if full_manifest != update_manifest:
        raise ValueError('Full and incremental release manifests differ')
    verify_ledger_payload(notes.read_json(full_manifest))
    assets = {}
    for path in (archive, update, standalone):
        with path.open('rb') as stream:
            digest = stream_digest(stream)
            size = stream.tell()
        checksum = path.with_name(path.name + '.sha256')
        if checksum.read_text('ascii') != f'{digest}  {path.name}\n':
            raise ValueError(f'Bad checksum sidecar: {checksum.name}')
        assets[path.name] = {'sha256': digest, 'size': size}
        payload = checksum.read_bytes()
        assets[checksum.name] = {'sha256': notes.sha256(payload), 'size': len(payload)}
    return expected['target'], assets


def github(endpoint):
    path = f'repos/{notes.REPOSITORY}'
    if endpoint:
        path += '/' + endpoint
    return notes.read_json(subprocess.check_output(
        ['gh', 'api', path], timeout=60))


def verify_github(target, assets, release_id, *, draft):
    if type(release_id) is not int or release_id <= 0:
        raise ValueError('Expected a positive GitHub Release ID')
    version, tag, head = target['version'], target['tag'], target['head']
    if target['intent'] != 'planned' or not target['body']:
        raise ValueError('Publishing requires a planned target with a CHANGELOG body')
    catalog = subprocess.check_output(
        ['git', 'show', f'{head}:{notes.CATALOG_PATH}'], cwd=package.ROOT)
    public, _ = notes.public_catalog(catalog)
    if version in public:
        raise ValueError(f'The public catalog already records this release version: {version}')
    if github('')['visibility'] != 'public':
        raise ValueError('Release repository must be public')
    if github(f'commits/tags/{tag}')['sha'] != head:
        raise ValueError('GitHub release tag does not point to the candidate commit')
    release = github(f'releases/{release_id}')
    canonical_url = f'https://github.com/{notes.REPOSITORY}/releases/tag/{tag}'
    if (release.get('id') != release_id or release.get('tag_name') != tag or
            release.get('draft') is not draft or release.get('prerelease') is not ('-rc.' in version) or
            (not draft and release.get('html_url') != canonical_url)):
        raise ValueError('Unexpected GitHub Release identity, status or channel')
    body = release.get('body')
    if not isinstance(body, str) or body.replace('\r\n', '\n').removesuffix('\n') != target['body']:
        raise ValueError('GitHub Release body differs from the generated CHANGELOG body')
    actual_assets = {}
    asset_ids = set()
    for asset in release['assets']:
        name = asset['name']
        if name not in assets:
            continue
        asset_id = asset['id']
        if (asset['state'] != 'uploaded' or
                asset.get('digest') != 'sha256:' + assets[name]['sha256'] or
                asset['size'] != assets[name]['size'] or type(asset_id) is not int or asset_id <= 0 or
                name in actual_assets or asset_id in asset_ids):
            raise ValueError(f'Unexpected GitHub Release asset identity or digest: {name}')
        actual_assets[name] = {'id': asset_id, **assets[name]}
        asset_ids.add(asset_id)
    if actual_assets.keys() != assets.keys():
        raise ValueError('Missing package, notes or checksum assets on GitHub Release')
    receipt = dict(repository=notes.REPOSITORY, release_id=release_id, version=version,
                   tag=tag, head=head, assets=actual_assets)
    if not draft:
        notes.require_publication_time(release.get('published_at'))
    return receipt, release.get('published_at')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('verify-candidate', 'verify-draft', 'record-publication'):
        sub = commands.add_parser(command)
        sub.add_argument('--directory', type=Path, required=True)
        sub.add_argument('--version', required=True)
        sub.add_argument('--head', required=True)
        if command == 'verify-candidate':
            sub.add_argument('--test-release-notes', action='store_true')
        else:
            sub.add_argument('--release-id', type=int, required=True)
            sub.add_argument('--receipt', type=Path, required=True)
            if command == 'record-publication':
                sub.add_argument('--draft-receipt', type=Path, required=True)
    args = parser.parse_args()
    try:
        target, assets = verify_candidate(args.directory, args.version, args.head,
                                          test=getattr(args, 'test_release_notes', False))
        if args.command == 'verify-candidate':
            print(f'Verified {args.version} at {args.head}: full ZIP, incremental ZIP, standalone notes, body and checksums')
            return
        draft = args.command == 'verify-draft'
        receipt, published_at = verify_github(target, assets, args.release_id, draft=draft)
        if not draft:
            if notes.read_json(args.draft_receipt.read_bytes()) != receipt:
                raise ValueError('Published Release differs from the verified draft')
            receipt = {'catalog_entry': {
                key: receipt[key] for key in ('version', 'tag', 'head', 'release_id')
            }, 'publication': receipt}
            receipt['catalog_entry'].update(
                status='published', published_at=published_at,
                evidence=f'https://github.com/{notes.REPOSITORY}/releases/tag/{target["tag"]}')
        args.receipt.write_bytes(notes.json_bytes(receipt))
        print(f'Verified {args.command} for {target["tag"]}: {args.receipt}')
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        parser.exit(1, f'Release verification failed: {error}\n')


if __name__ == '__main__':
    main()
