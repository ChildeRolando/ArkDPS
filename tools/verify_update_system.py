"""Join the existing package, update and maintainer receipts for one candidate.

This is an offline acceptance gate, never a publication or live-game receipt.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
import verify_windows_release as release
from game_assets import MANIFESTS, read_snapshot

ASSET_CASES = {'same', 'name', 'portrait', 'stage', 'coordinates', 'missing', 'corrupt'}
HOT_CASES = {
    'full_only', 'full_only_relaunch', 'layered', 'layered_relaunch',
    'layered_fallback', 'layered_fallback_relaunch', 'failure', 'tampered',
    'interrupted', 'interrupted_relaunch', 'old_exit_failure', 'legacy_rc48',
    'legacy_rc48_relaunch', 'relaunch_damaged_runtime', 'manual_downgrade_read_only',
    'recovery_same_package_reinstall', 'reinstall_relaunch_deduplicated',
    'recovery_replacement', 'recovery_replacement_relaunch',
    'recovery_lower_target', 'recovery_lower_target_relaunch',
}
MAINTENANCE_CASES = {
    'resource_only': ('known_layout', 'updated', 'verified', 'passed', 'completed', None),
    'upstream_lag': ('known_layout', 'degraded', 'unverified', 'passed', 'completed_with_warnings', None),
    'unknown_layout': ('layout_review_needed', 'updated', 'verified', 'passed', 'blocked', 'layout'),
    'failed_check': ('known_layout', 'updated', 'verified', 'failed', 'blocked', 'validation'),
}
LEGACY_SHA256 = '4c3c05d9fbbe5b3c787b28ce53724316f573cb562ed1af4d4fa2ff905c6f0bb3'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return release.notes.read_json(Path(path).read_bytes())


def proof(path):
    path = Path(path)
    with path.open('rb') as stream:
        return dict(sha256=release.stream_digest(stream), size=path.stat().st_size)


def bundle(directory, head, *, test=False):
    directory = Path(directory)
    archives = list(directory.glob('ArkDPS-*-win-x64.zip'))
    require(len(archives) == 1, 'expected one full package in ' + str(directory))
    with zipfile.ZipFile(archives[0]) as archive:
        manifest_bytes = release.member(archive, release.MANIFEST_PATH, release.MAX_MANIFEST_BYTES)
        manifest = release.notes.read_json(manifest_bytes)
        target, assets = release.verify_candidate(directory, manifest['version'], head, test=test)
        asset_report = release.notes.read_json(archive.read('ArkDPS/collector/game-assets-build.json'))
        header_bytes = archive.read('ArkDPS/collector/' + MANIFESTS[0])
        header = release.notes.read_json(header_bytes)
        version = release.notes.sha256(header_bytes)
        require(version == manifest['game_assets']['version'] == asset_report['version'],
                'package mixes game asset versions')
        require(asset_report['manifest_sha256'] == version, 'asset receipt digest differs')
        notes_bytes = archive.read('ArkDPS/' + release.notes.NOTES_PATH)
        notes = release.notes.read_json(notes_bytes)
    return dict(target=target, assets=assets, manifest_sha256=release.notes.sha256(manifest_bytes),
                files=manifest['files'], asset_version=version, sources=header['sources'],
                asset_report=asset_report, notes_sha256=release.notes.sha256(notes_bytes),
                notes_source=notes['source'])


def hot_update(path, base, target, head):
    data = read(path)
    require(data['status'] == 'PASS_OFFLINE_HOT_UPDATE', 'hot update did not pass')
    require(data['source_head'] == data['target_head'] == head, 'hot update uses another candidate')
    require(data['source_version'] == base['target']['version']
            and data['target_version'] == target['target']['version'], 'hot update version mismatch')
    for key, candidate, layered in (
            ('source_archive_sha256', base, False),
            ('target_archive_sha256', target, False),
            ('layered_archive_sha256', target, True)):
        name = release.package.archive_name(candidate['target']['version'], True)
        if layered:
            name = release.package.update_archive_name(name)
        require(data[key] == candidate['assets'][name]['sha256'], 'hot update package digest mismatch: ' + key)
    require(data['legacy_source']['archive_sha256'] == LEGACY_SHA256, 'legacy package is not the pinned release')
    cases = data['scenarios']
    require(HOT_CASES <= cases.keys(), 'hot update scenarios are missing')
    for name in ('full_only', 'layered', 'layered_fallback'):
        require(cases[name]['outcome'] == 'updated'
                and cases[name].get('before_after_notes_verified') is True
                and cases[name].get('offline_notes_verified') is True, 'missing notes proof: ' + name)
        require(cases[name + '_relaunch'].get('unread_restored_and_closed') is True,
                'missing unread restart proof: ' + name)
    require(cases['legacy_rc48'].get('legacy_notes_interval_verified') is True,
            'missing legacy interval proof')
    for name in ('failure', 'old_exit_failure'):
        require(cases[name]['outcome'] == 'rolled_back'
                and cases[name]['recovery_notes_read_only_verified'] is True, 'missing rollback proof: ' + name)
    require(cases['tampered']['outcome'] == 'rejected', 'tampered package was not rejected')
    return dict(receipt=proof(path), scenarios=sorted(cases), scope=data['limitations'])


def asset_cases(regression, head):
    paths = {p.resolve() for p in Path(regression).glob('test_zip_update_uses_target_ha*/receipt.json')}
    cases = {}
    for path in sorted(paths):
        data = read(path)
        name = data['scenario']
        require(name not in cases and name in ASSET_CASES, 'duplicate or unknown asset case')
        require(data['source_head'] == head, 'asset reader uses another candidate')
        require(data['reader_exit'] == data['python_reader_exit'] == 0, 'asset reader failed')
        require(data['reused'] is (name == 'same'), 'asset reuse/fallback result differs')
        require(proof(path.parent / 'installed-target.png')['sha256'] == data['png_sha256'],
                'asset PNG evidence differs')
        package_paths = []
        for key, suffix in (('full_sha256', '-win-x64.zip'), ('update_sha256', '-win-x64-update.zip')):
            archives = list((path.parent / 'output').glob('ArkDPS-*' + suffix))
            require(len(archives) == 1 and proof(archives[0])['sha256'] == data[key],
                    'asset case package digest differs')
            package_paths.append(archives[0])
        full, delta = package_paths
        with zipfile.ZipFile(full) as archive:
            manifest = release.notes.read_json(release.member(
                archive, release.MANIFEST_PATH, release.MAX_MANIFEST_BYTES))
            notes_bytes = release.member(archive, release.notes.NOTES_PATH, release.notes.MAX_NOTES_BYTES)
            asset_bytes = release.member(archive, 'collector/' + MANIFESTS[0], release.MAX_MANIFEST_BYTES)
        full_manifest = release.verify_archive(full, manifest, notes_bytes, layered=False)
        require(release.verify_archive(delta, manifest, notes_bytes, layered=True) == full_manifest,
                'asset case full/incremental manifests differ')
        require(release.notes.sha256(asset_bytes) == manifest['game_assets']['version'] == data['asset_version'],
                'asset reader snapshot differs from its package')
        cases[name] = dict(receipt=proof(path), **data)
    require(cases.keys() == ASSET_CASES, 'asset package scenarios are missing')
    return cases


def maintenance(path, head):
    index = read(path)
    require(index['source_head'] == head and index['scope'] == 'synthetic_layout_offline',
            'maintenance fixture scope/candidate mismatch')
    require(index['reports'].keys() == MAINTENANCE_CASES.keys(), 'maintenance scenarios are missing')
    results = {}
    for name, relative in index['reports'].items():
        report_path = path.parent / relative
        report = read(report_path)
        observed = tuple(report[key] for key in (
            'layout_status', 'asset_status', 'validation_status', 'automation_status', 'stop_stage'))
        expected = MAINTENANCE_CASES[name]
        require(observed == (*expected[:2], *expected[3:]), 'maintenance gate mismatch: ' + name)
        require(report['asset_coverage']['status'] == expected[2], 'maintenance coverage mismatch: ' + name)
        require(report['candidate_commit'] == head, 'maintenance uses another candidate')
        require(report['review_status'] == 'pending_review'
                and report['publication_status'] == 'not_published'
                and report['warning_audience'] == 'developer_maintainer_only',
                'maintenance completion confused with review/publication')
        checks = report['checks']
        require(checks and any(c['required'] and c['kind'] == 'offline' for c in checks),
                'maintenance required check missing')
        logs = {}
        for check in checks:
            require(check['kind'] == 'offline' and check['input_verification'] == 'verified',
                    'maintenance check is unverified or claims a live run')
            expected_exit = 7 if name == 'failed_check' else 0
            require(check['exit_code'] == expected_exit
                    and check['status'] == ('failed' if expected_exit else 'passed'),
                    'maintenance check did not execute the expected result')
            require(check['logs'], 'maintenance check has no logs')
            for filename, digest in check['logs'].items():
                item = report_path.parent / filename
                require(proof(item)['sha256'] == digest, 'maintenance log changed')
                logs[filename] = proof(item)
        candidate = Path(report['assets']['path'])
        require(proof(candidate)['sha256'] == report['assets']['manifest_sha256'],
                'maintenance candidate digest differs')
        snapshot = read_snapshot(candidate.parent.parent, MANIFESTS[0])
        require(snapshot.version == report['assets']['version'], 'maintenance snapshot differs')
        if name == 'upstream_lag':
            require(report['assets']['warnings'] and not report['inputs']['request']['sources'],
                    'old assets are incorrectly described as current source coverage')
        results[name] = dict(receipt=proof(report_path), logs=logs, asset_version=snapshot.version,
                             states=expected, sources=read(candidate)['sources'])
    return dict(receipt=proof(path), scope=index['scope'], scenarios=results)


def verify(base_directory, target_directory, hot_path, regression, head):
    require(re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'full candidate commit required')
    base = bundle(base_directory, head)
    target = bundle(target_directory, head, test=True)
    require(base['asset_version'] == target['asset_version'], 'base/test target asset snapshots differ')
    indices = {p.resolve() for p in Path(regression).glob('test_joint_candidate_receipts*/joint-receipt.json')}
    require(len(indices) == 1, 'expected one maintenance matrix')
    return dict(schema_version=1, status='PASS_OFFLINE_UPDATE_SYSTEM', candidate_head=head,
                publication_status='not_published', review_status='pending_review',
                packages=dict(base=base, test_target=target),
                hot_update=hot_update(hot_path, base, target, head),
                asset_cases=asset_cases(regression, head),
                maintenance=maintenance(next(iter(indices)), head),
                limitations=['Synthetic layouts/data and simulated GitHub. No live game verification.',
                             'Test-target and owned-runtime fixture ZIPs are not public releases.',
                             'Public release requires the existing maintainer publication receipt.'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('base-directory', 'target-directory', 'hot-update', 'regression', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--head', required=True)
    args = parser.parse_args(argv)
    args.output.unlink(missing_ok=True)
    try:
        result = verify(args.base_directory, args.target_directory, args.hot_update, args.regression, args.head)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix('.tmp')
        temporary.write_bytes(release.notes.json_bytes(result))
        temporary.replace(args.output)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        parser.exit(1, f'Joint acceptance failed: {error}\n')
    print('PASS_OFFLINE_UPDATE_SYSTEM', args.output)


if __name__ == '__main__':
    main()

