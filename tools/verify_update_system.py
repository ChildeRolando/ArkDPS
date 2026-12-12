"""Join the existing package, update and maintainer receipts for one candidate.

This is an offline acceptance gate, never a publication or live-game receipt.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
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
LEGACY_VERSION = '1.0.0-rc.48'
LEGACY_HEAD = '1701cb40f6aa9c25323468d9f7c9d40511ab52c9'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return release.notes.read_json(Path(path).read_bytes())


def proof(path):
    path = Path(path)
    with path.open('rb') as stream:
        return dict(sha256=release.stream_digest(stream), size=path.stat().st_size)


def saved_version(version):
    major, minor, patch, _, candidate = release.notes.version_key(version)
    return dict(Major=major, Minor=minor, Patch=patch, Candidate=candidate)


def verify_notes_interval(snapshot, source_version, target_version):
    require(snapshot.get('From') == saved_version(source_version)
            and snapshot.get('Target') == saved_version(target_version),
            'saved notes interval differs from package versions')


def version_text(version):
    text = f"{version['Major']}.{version['Minor']}.{version['Patch']}"
    return text + (f"-rc.{version['Candidate']}" if version['Candidate'] else '')


def publication_time(value):
    if value is None:
        return None
    require(isinstance(value, str), 'publication timestamp must be a string or null')
    published = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(published.utcoffset() is not None, 'publication timestamp requires a timezone')
    return published.astimezone(timezone.utc)


def verify_notes_content(snapshot, package):
    """Compare saved bodies with independently verified target-package bytes."""
    require(snapshot['Sha256'] == package['notes_sha256'], 'saved notes digest differs from target package')
    source = release.notes.version_key(version_text(snapshot['From']))
    target = release.notes.version_key(version_text(snapshot['Target']))
    entries = [package['notes']['target'], *package['notes']['history']]
    # The simulated release API has no target publication date. Historical dates
    # come from the independently verified catalog, including withdrawn/null-body entries.
    expected = [(saved_version(e['version']), e['body'], e.get('status') == 'withdrawn',
                 publication_time(e.get('published_at')))
                for e in sorted(entries, key=lambda e: release.notes.version_key(e['version']), reverse=True)
                if source < release.notes.version_key(e['version']) <= target]
    observed = [(e['Version'], e['Body'], e['Withdrawn'], publication_time(e['Published']))
                for e in snapshot['Versions']]
    require(observed == expected, 'saved notes content or dates differ from target package')
    # ReleaseNotes.Parse adds absent-body gaps; View clips unknown ranges at From.
    missing = list(package['notes']['missing'])
    declared = {e['version'] for e in missing if 'version' in e}
    missing.extend(dict(version=e['version'], reason='missing_changelog') for e in entries
                   if e['body'] is None and e['version'] not in declared)
    gaps = []
    for gap in missing:
        if 'version' in gap:
            if release.notes.version_key(gap['version']) > source:
                message = (' 缺少更新正文。' if gap['reason'] == 'missing_changelog'
                           else ' 的公开发行记录暂无法核实。')
                gaps.append('v' + gap['version'] + message)
        elif release.notes.version_key(gap['before_version']) > source:
            start = max(gap['after_version'], version_text(snapshot['From']), key=release.notes.version_key)
            gaps.append(f"v{start} 至 v{gap['before_version']} 之间的公开发行记录暂无法核实。")
    require(snapshot['Gaps'] == gaps, 'saved notes gaps differ from target package')


def verify_notes_rendered(window, snapshot):
    # Observe paragraph boundaries as well as full text: a body's version matters.
    blocks = list(snapshot['Gaps'])
    for note in snapshot['Versions']:
        heading = 'v' + version_text(note['Version']) + ('（已撤回）' if note['Withdrawn'] else '')
        if note['Published'] is not None:
            heading += '  ·  ' + publication_time(note['Published']).strftime('%Y-%m-%d')
        body = note['Body'] if note['Body'] is not None else '正文暂不可用'
        blocks.extend([heading, body])
    expected = [block.replace('\r\n', '\n') for block in blocks]
    require([block.replace('\r\n', '\n') for block in window['rendered_blocks']] == expected
            and window['rendered_text'].replace('\r\n', '\n') == ''.join(block + '\n' for block in expected),
            'notes window paragraphs differ from saved version groups')
    require(window['status'] == ('部分版本的更新说明暂不可用。' if snapshot['Gaps'] else ''),
            'notes window status differs from verified gaps')


def verify_notes_windows(preview, offline, snapshot, source_version, target_version, *, preview_required=True):
    """Bind rendered windows to the saved notice; rc.48 has no preview fixture."""
    verify_notes_interval(snapshot, source_version, target_version)
    require(preview is not None or not preview_required, 'missing preview window')
    for window in ((offline,) if preview is None else (preview, offline)):
        require(isinstance(window, dict) and window.get('content_rendered') is True
                and window.get('reader_visible') is True,
                'notes window did not finish rendering')
        require(window.get('snapshot') == snapshot and isinstance(window.get('rendered_text'), str)
                and bool(window['rendered_text']) and isinstance(window.get('status'), str),
                'notes window differs from saved notice')
        verify_notes_rendered(window, snapshot)
    title = f'v{source_version} → v{target_version} 的更新内容'
    require(offline.get('title') in (title, '本次更新 · ' + title), 'wrong offline interval')
    if preview is None:
        return
    require(preview.get('title') == title, 'wrong preview interval')
    require(preview['rendered_text'] == offline['rendered_text']
            and preview['status'] == offline['status'],
            'before/after notes windows differ')


def verify_rollback_history(history, source_version, manifest_sha256):
    """The fresh fixture's source notice must survive recovery without advancement."""
    version = saved_version(source_version)
    identity = dict(Version=version, ManifestSha256=manifest_sha256)
    require(history['LastSuccess'] == identity, 'rollback changed successful source identity')
    notices = history['Notices']
    require(len(notices) == 1, 'rollback changed source notice count')
    notice = notices[0]
    require(notice['Release'] == identity and notice.get('Read') is False
            and notice.get('CurrentVersionOnly') is True,
            'rollback changed source notice identity or flags')
    verify_notes_interval(notice['Snapshot'], source_version, source_version)


def verify_recovery_package(case, target, evidence_root):
    """Re-read the variant ZIP and copies of the actually installed identity bytes."""
    materials = {name: evidence_path(evidence_root, relative)
                 for name, relative in case['package_evidence'].items()}
    archive = materials['archive']
    require(proof(archive)['sha256'] == case['archive_sha256'], 'recovery archive digest differs')
    notes_bytes = materials['installed_notes'].read_bytes()
    manifest_bytes = release.verify_archive(archive, dict(version=case['version'], head=target['target']['head']),
                                            notes_bytes, layered=False)
    require(manifest_bytes == materials['installed_manifest'].read_bytes()
            and release.notes.sha256(manifest_bytes) == case['manifest_sha256'],
            'recovery installed manifest differs from archive')
    notes_digest = release.notes.sha256(notes_bytes)
    manifest = release.notes.read_json(manifest_bytes)
    require(manifest['files'] == {**target['files'], release.notes.NOTES_PATH: notes_digest},
            'recovery variant changed unrelated candidate files')
    notes = release.notes.read_json(notes_bytes)
    require(notes['target']['head'] == target['target']['head'] and notes['target']['version'] == case['version'],
            'recovery notes use another candidate')
    return dict(notes=notes, notes_sha256=notes_digest,
                evidence={name: dict(path=case['package_evidence'][name], **proof(path))
                          for name, path in materials.items()})


def evidence_path(root, relative):
    path = Path(relative)
    require(not path.is_absolute() and path.parts and '..' not in path.parts,
            'evidence path must be relative to its receipt')
    resolved = (Path(root) / path).resolve()
    require(resolved.is_relative_to(Path(root).resolve()), 'evidence path escapes its receipt directory')
    return resolved


def verify_recovery_cases(cases, base, target, evidence_root):
    """Validate the durable checkpoint, new installation and restart transitions."""
    source_version, target_version = base['target']['version'], target['target']['version']
    source_identity = dict(Version=saved_version(source_version), ManifestSha256=base['manifest_sha256'])
    checkpoint = cases['full_only_relaunch']['upgrade_history']

    def history(name, outcome, version, read_only):
        case = cases[name]
        require(case['outcome'] == outcome and case['version'] == version
                and case['recovery_notes_read_only_verified'] is read_only,
                'wrong recovery result: ' + name)
        return case['upgrade_history']

    damaged = history('relaunch_damaged_runtime', 'selected', source_version, True)
    require(damaged == checkpoint, 'damaged runtime changed the retained successful history')
    downgraded = history('manual_downgrade_read_only', 'selected', source_version, True)
    require(downgraded == dict(checkpoint, LastSuccess=source_identity),
            'manual downgrade changed retained notices or source identity')
    previous_id = checkpoint['LastInstallationId']
    require(isinstance(previous_id, str) and re.fullmatch(r'[0-9a-f]{32}', previous_id) is not None,
            'missing previous installation identity')
    lower_version = f"{release.notes.version_key(target_version)[0] - 1}.0.0"
    require(release.notes.version_key(source_version) < release.notes.version_key(lower_version)
            < release.notes.version_key(target_version), 'invalid lower recovery target')
    packages = {}
    for name, restart, version in (
            ('recovery_same_package_reinstall', 'reinstall_relaunch_deduplicated', target_version),
            ('recovery_replacement', 'recovery_replacement_relaunch', target_version),
            ('recovery_lower_target', 'recovery_lower_target_relaunch', lower_version)):
        saved = history(name, 'updated', version, False)
        restored = history(restart, 'selected', version, False)
        same_package = name == 'recovery_same_package_reinstall'
        manifest = target['manifest_sha256'] if same_package else cases[name]['manifest_sha256']
        if not same_package:
            require(re.fullmatch(r'[0-9a-f]{64}', manifest) is not None
                    and manifest != target['manifest_sha256']
                    and re.fullmatch(r'[0-9a-f]{64}', cases[name]['archive_sha256']) is not None,
                    'missing changed recovery package identity: ' + name)
        identity = dict(Version=saved_version(version), ManifestSha256=manifest)
        installation_id = saved['LastInstallationId']
        require(isinstance(installation_id, str) and re.fullmatch(r'[0-9a-f]{32}', installation_id) is not None
                and installation_id != previous_id, 'recovery reused installation identity: ' + name)
        notices = saved['Notices']
        require(len(notices) == len(checkpoint['Notices']) + 1
                and notices[:-1] == checkpoint['Notices'], 'recovery changed retained notices: ' + name)
        current = notices[-1]
        require(saved['LastSuccess'] == current['Release'] == identity
                and current['Read'] is False and current['CurrentVersionOnly'] is False
                and isinstance(current['Id'], str) and bool(current['Id'])
                and current['Id'] not in {n['Id'] for n in notices[:-1]},
                'recovery did not create a new unread success notice: ' + name)
        verify_notes_interval(current['Snapshot'], source_version, version)
        if same_package:
            verify_notes_content(current['Snapshot'], target)
        else:
            package = verify_recovery_package(cases[name], target, evidence_root)
            verify_notes_content(current['Snapshot'], package)
            packages[name] = package['evidence']
            require(re.fullmatch(r'[0-9a-f]{64}', current['Snapshot']['Sha256']) is not None
                    and current['Snapshot']['Versions'] == [dict(Version=saved_version(version),
                        Body=f'- Offline recovery acceptance: {name}.', Published=None, Withdrawn=False)]
                    and current['Snapshot']['Gaps'] == [], 'wrong changed recovery notes: ' + name)
        require(restored == dict(saved, Notices=[*notices[:-1], dict(current, Read=True)]),
                'recovery restart changed state or failed to acknowledge: ' + name)
    return packages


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
                files=manifest['files'], update_shared_paths=manifest['update_shared_paths'],
                asset_version=version, sources=header['sources'],
                asset_report=asset_report, notes_sha256=release.notes.sha256(notes_bytes),
                notes_source=notes['source'], notes=notes)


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
    require(data['legacy_source'] == dict(archive_sha256=LEGACY_SHA256, version=LEGACY_VERSION, head=LEGACY_HEAD),
            'legacy package is not the pinned release')
    cases = data['scenarios']
    require(HOT_CASES <= cases.keys(), 'hot update scenarios are missing')
    def result(name, outcome, version):
        case = cases[name]
        require(case.get('outcome') == outcome and case.get('version') == version,
                'wrong outcome/version: ' + name)
        return case

    for name in ('full_only', 'layered', 'layered_fallback', 'legacy_rc48'):
        installed = result(name, 'updated', data['target_version'])
        restarted = result(name + '_relaunch', 'selected', data['target_version'])
        require(installed.get('offline_notes_verified') is True, 'missing offline notes proof: ' + name)
        if name != 'legacy_rc48':
            require(installed.get('before_after_notes_verified') is True, 'missing notes proof: ' + name)
        require(restarted.get('unread_restored_and_closed') is True,
                'missing unread restart proof: ' + name)
        history, restored = installed['upgrade_history'], restarted['upgrade_history']
        require(history['LastSuccess'] == dict(Version=saved_version(data['target_version']),
                ManifestSha256=target['manifest_sha256']),
                'successful identity differs from target package: ' + name)
        require(history['LastSuccess'] == restored['LastSuccess'], 'restart changed successful identity: ' + name)
        current = [n for n in history['Notices'] if n['Release'] == history['LastSuccess']]
        require(len(current) == 1 and current[0]['Read'] is False, 'missing unread target notice: ' + name)
        source_version = LEGACY_VERSION if name == 'legacy_rc48' else data['source_version']
        verify_notes_interval(current[0]['Snapshot'], source_version, data['target_version'])
        verify_notes_content(current[0]['Snapshot'], target)
        require(current[0].get('CurrentVersionOnly') is False,
                'reliable source lost its notes interval: ' + name)
        windows = installed['notes_windows']
        preview = None if name == 'legacy_rc48' else windows['before']
        verify_notes_windows(preview, windows['after'], current[0]['Snapshot'],
                             source_version, data['target_version'], preview_required=name != 'legacy_rc48')
        expected = [dict(n, Read=True) if n['Id'] == current[0]['Id'] else n for n in history['Notices']]
        require(restored['Notices'] == expected, 'restart changed notice or did not acknowledge it: ' + name)
    require(cases['legacy_rc48'].get('legacy_notes_interval_verified') is True,
            'missing legacy interval proof')
    for name in ('failure', 'old_exit_failure'):
        rolled_back = result(name, 'rolled_back', data['source_version'])
        require(rolled_back['recovery_notes_read_only_verified'] is True,
                'missing rollback proof: ' + name)
        verify_rollback_history(rolled_back['upgrade_history'], data['source_version'], base['manifest_sha256'])
    full = target['assets'][release.package.archive_name(data['target_version'], True)]
    delta = target['assets'][release.package.update_archive_name(release.package.archive_name(data['target_version'], True))]
    full_transfer = dict(asset_id=987654321, bytes=full['size'])
    delta_transfer = dict(asset_id=987654322, bytes=delta['size'])
    for name, transfers in (('full_only', [full_transfer]), ('layered', [delta_transfer]),
                            ('layered_fallback', [delta_transfer, full_transfer])):
        require(cases[name].get('downloads') == transfers, 'missing/wrong package transfers: ' + name)
    donor = cases['layered_fallback'].get('donor_mismatch', {})
    donor_path = donor.get('path')
    require(donor_path in target['update_shared_paths']
            and donor.get('target_sha256') == target['files'].get(donor_path)
            and re.fullmatch(r'[0-9a-f]{64}', donor.get('installed_sha256', '')) is not None
            and donor['installed_sha256'] != donor['target_sha256'], 'missing/invalid shared donor mismatch')
    interrupted = cases['interrupted']
    require(all(type(interrupted.get(key)) is int and interrupted[key] > 0
                for key in ('helper_pid', 'candidate_pid')), 'missing interrupted process evidence')
    recovered = result('interrupted_relaunch', 'selected', data['source_version'])
    verify_rollback_history(recovered['upgrade_history'], data['source_version'], base['manifest_sha256'])
    recovery_packages = verify_recovery_cases(cases, base, target, Path(path).parent)
    require(cases['tampered']['outcome'] == 'rejected', 'tampered package was not rejected')
    return dict(receipt=proof(path), scenarios=sorted(cases), recovery_packages=recovery_packages,
                scope=data['limitations'])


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
        expected = dict(version=release.notes.TEST_VERSION, head=head)
        full_manifest = release.verify_archive(full, expected, notes_bytes, layered=False)
        require(release.verify_archive(delta, expected, notes_bytes, layered=True) == full_manifest,
                'asset case full/incremental manifests differ')
        notes = release.notes.read_json(notes_bytes)
        require(notes['target']['head'] == head and notes['target']['version'] == expected['version'],
                'asset case notes use another candidate')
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
        candidate = evidence_path(report_path.parent, index['candidates'][name])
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
