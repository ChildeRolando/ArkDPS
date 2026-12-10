"""Exercise native Windows updates and rollback with portable archives and offline state."""

import argparse
import base64
import ctypes
from ctypes import wintypes
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'tools')]

from battle_history import BattleHistory
from connection import ConnectionConfig, ConnectionConfigStore
from layout_store import Layout, LayoutStore
from package_windows import (FRIDA_SERVER_LICENSE_NAME, UPDATE_PROTOCOL, archive_name, digest, unpack,
                             update_archive_name)
from release_notes import NOTES_PATH, TEST_VERSION, generate_notes, json_bytes, sha256, version_key
from test_battle_history import record
from windows_manifest import require_admin_test_host, verify_executable_manifest
from verify_update_system import (saved_version, verify_notes_content, verify_notes_windows,
                                  verify_recovery_cases, verify_rollback_history)

FULL_ASSET_ID = 987654321
LAYERED_ASSET_ID = 987654322
LEGACY_VERSION = '1.0.0-rc.48'
LEGACY_HEAD = '1701cb40f6aa9c25323468d9f7c9d40511ab52c9'


def release_manifest(archive):
    with zipfile.ZipFile(archive) as package:
        manifest = json.loads(package.read('ArkDPS/metadata/release.json'))
    assert manifest['format'] == 2 and manifest['update_protocol'] == UPDATE_PROTOCOL
    assert manifest['frida'] is not None and archive.name == archive_name(manifest['version'], True)
    return manifest


def recovery_archive(source, output, version, label):
    """Independent synthetic release inputs; never modify the committed changelog or release catalog."""
    changelog = f'## {version}\n\n- Offline recovery acceptance: {label}.\n'.encode()
    catalog = json_bytes(dict(schema_version=1, releases=[], unverified=[]))
    output.mkdir(parents=True, exist_ok=True)
    (output / 'CHANGELOG.md').write_bytes(changelog)
    (output / 'public_releases.json').write_bytes(catalog)
    archive = output / archive_name(version, True)
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as candidate:
        manifest = json.loads(original.read('ArkDPS/metadata/release.json'))
        notes = json_bytes(generate_notes(changelog, catalog, version, manifest['head'], test=version == TEST_VERSION))
        manifest['version'] = version
        manifest['files'][NOTES_PATH] = sha256(notes)
        for item in original.infolist():
            if item.filename == 'ArkDPS/metadata/release.json':
                payload = json_bytes(manifest)
            elif item.filename == 'ArkDPS/' + NOTES_PATH:
                payload = notes
            else:
                payload = original.read(item)
            candidate.writestr(item, payload)
    return archive, release_manifest(archive)


def read_receipt(path):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (FileNotFoundError, json.JSONDecodeError):
            time.sleep(.25)
    raise TimeoutError(f'Hot update did not produce a valid receipt: {path}')


def wait_for_exit(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    synchronize = 0x00100000
    invalid_parameter = 87
    handle = kernel.OpenProcess(synchronize, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error == invalid_parameter:
            return  # The detached process already exited.
        raise ctypes.WinError(error)
    try:
        if kernel.WaitForSingleObject(handle, 30_000) != 0:
            raise TimeoutError(f'Hot update fixture process {pid} did not exit')
    finally:
        kernel.CloseHandle(handle)


def verify_scenario(source, target, old, new, primary_digest, output, case, scenario, *,
                    layered=None, expected_downloads=None, mismatched_donor=None, check_relaunch_recovery=False):
    install = Path(tempfile.mkdtemp(prefix=case + '-', dir=output))
    unpack(source, install / 'package')
    bundle = install / 'package' / 'ArkDPS'
    state = bundle / 'collector/runtime'
    state.mkdir()
    LayoutStore(state / 'layout.json').save(replace(Layout.default(), theme='babel'))
    connection = ConnectionConfig(serial='127.0.0.1:16384', auto_detect=False)
    ConnectionConfigStore(state / 'connection.json').save(connection)
    BattleHistory(state / 'history').save(record())
    history = {path.name: path.read_bytes() for path in (state / 'history').glob('*.json')}
    assert len(history) == 1
    capture = state / 'captures' / 'wpf-20261121-000000-000001-0123456789abcdef0123456789abcdef-part-000001.jsonl'
    capture.parent.mkdir()
    capture_record = b'{"kind":"connected","data":{}}\n'
    capture.write_bytes(capture_record)

    executable = bundle / 'ArkDPS.Desktop.exe'
    verify_executable_manifest(executable)
    old_manifest_path = bundle / 'metadata/release.json'
    installed_manifest = old
    donor_evidence = None
    if mismatched_donor is not None:
        donor_path = bundle / mismatched_donor
        expected_hash = new['files'][mismatched_donor]
        assert digest(donor_path) == old['files'][mismatched_donor] == expected_hash
        # Model a valid earlier installation with different shared bytes. The
        # existing ArkPie startup check verifies every source manifest digest.
        donor_path.write_bytes(b'Different shared-layer content for offline acceptance.\n')
        installed_hash = digest(donor_path)
        assert installed_hash != expected_hash
        installed_manifest = dict(old, files={**old['files'], mismatched_donor: installed_hash})
        old_manifest_path.write_text(json.dumps(installed_manifest), encoding='utf-8')
        donor_evidence = dict(path=mismatched_donor, installed_sha256=installed_hash, target_sha256=expected_hash)

    versions = bundle / '.arkdps-update' / 'versions'
    staged = versions / f"{new['version']}-{primary_digest[:16]}"
    environment = dict(os.environ, PYTHONHOME='Z:/missing-python', PYTHONPATH='Z:/missing-python',
        DOTNET_ROOT='Z:/missing-dotnet', DOTNET_ROOT_X64='Z:/missing-dotnet',
        DOTNET_BUNDLE_EXTRACT_BASE_DIR=str(install / 'dotnet-extraction'),
        DOTNET_MULTILEVEL_LOOKUP='0', PATH=str(Path(os.environ['WINDIR']) / 'System32'))

    def launch(mode, *, label=None, launcher=executable, runtime=state, child_kind=None,
               candidate=target, candidate_version=new['version']):
        label = mode if label is None else label
        receipt_path = install / f'process-{label}.json'
        request = install / f'request-{label}.json'
        payload = dict(archive=str(candidate), version=candidate_version,
            receipt=str(receipt_path), scenario=mode)
        if layered is not None and candidate == target:
            payload['layered_archive'] = str(layered)
        request.write_text(json.dumps(payload), encoding='utf-8')
        arguments = ['--offline', '--state-dir', str(runtime), '--verify-update', str(request)]
        if child_kind is not None:
            payload = base64.b64encode(json.dumps(dict(Kind=child_kind, Arguments=arguments)).encode()).decode()
            arguments = ['--arkdps-update-child', payload]
        process = subprocess.run([str(launcher), *arguments], cwd=install, env=environment,
                                 timeout=180)
        allowed_exit_codes = (0, 1) if mode == 'old_exit_failure' else (0,)
        if process.returncode not in allowed_exit_codes:
            failure = receipt_path.read_text(encoding='utf-8') if receipt_path.is_file() else None
            raise AssertionError((case, mode, process.returncode, receipt_path, failure))
        return receipt_path

    def require_result(receipt_path, outcome, expected, *, expected_bundle=None):
        receipt = read_receipt(receipt_path)
        assert receipt['outcome'] == outcome, receipt
        assert receipt['version'] == expected['version'] and receipt['protocol'] == expected['protocol'], receipt
        assert Path(receipt['state_directory']).resolve() == state.resolve()
        expected_directory = expected_bundle or (staged if expected is new else bundle)
        expected_executable = expected_directory / executable.name
        assert Path(receipt['executable']).resolve() == expected_executable.resolve()
        wait_for_exit(receipt['pid'])
        return receipt

    if scenario == 'interrupted':
        start_receipt = launch(scenario)
        marker = Path(str(start_receipt) + '.interrupted')
        interrupted = read_receipt(marker)
        wait_for_exit(interrupted['helper_pid'])
        wait_for_exit(interrupted['candidate_pid'])
        assert not (versions.parent / 'selection.json').exists()
        receipts = {case: interrupted,
                    case + '_relaunch': require_result(launch('relaunch'), 'selected', old)}
        verify_rollback_history(receipts[case + '_relaunch']['upgrade_history'],
                                old['version'], digest(old_manifest_path))
    else:
        outcome = {'success': 'updated', 'failure': 'rolled_back', 'tampered': 'rejected',
                   'old_exit_failure': 'rolled_back'}[scenario]
        expected = new if scenario == 'success' else old
        start_receipt = launch(scenario)
        receipts = {case: require_result(start_receipt, outcome, expected)}
        if scenario == 'success':
            updated_history = receipts[case]['upgrade_history']
            with zipfile.ZipFile(target) as package:
                target_identity = dict(Version=saved_version(new['version']),
                    ManifestSha256=sha256(package.read('ArkDPS/metadata/release.json')))
                notes_bytes = package.read('ArkDPS/' + NOTES_PATH)
            notes_package = dict(notes_sha256=sha256(notes_bytes), notes=json.loads(notes_bytes))
            assert updated_history['LastSuccess'] == target_identity, updated_history
            target_notices = [n for n in updated_history['Notices'] if n['Release'] == target_identity]
            assert len(target_notices) == 1 and not target_notices[0]['Read'], updated_history
            verify_notes_content(target_notices[0]['Snapshot'], notes_package)
            preview_path = start_receipt.with_suffix('.preview.json')
            offline = read_receipt(start_receipt.with_suffix('.offline-notes.json'))
            if preview_path.is_file():
                preview = read_receipt(preview_path)
                verify_notes_windows(preview, offline, target_notices[0]['Snapshot'], old['version'], new['version'])
                assert preview_path.with_suffix('.png').stat().st_size > 0
                receipts[case]['notes_windows'] = dict(before=preview, after=offline)
                receipts[case]['before_after_notes_verified'] = True
            else:
                # The published rc.48 parent cannot emit the new preview fixture.
                assert old['version'] == LEGACY_VERSION, case
                before = target_notices[0]['Snapshot']['From']
                parts = f"{before['Major']}.{before['Minor']}.{before['Patch']}"
                if before['Candidate']:
                    parts += f"-rc.{before['Candidate']}"
                assert parts == old['version'] and not target_notices[0]['CurrentVersionOnly'], case
                verify_notes_windows(None, offline, target_notices[0]['Snapshot'], old['version'], new['version'],
                                     preview_required=False)
                receipts[case]['notes_windows'] = dict(after=offline)
                receipts[case]['legacy_notes_interval_verified'] = True
            receipts[case + '_relaunch'] = require_result(launch('relaunch'), 'selected', new)
            restored = receipts[case + '_relaunch']['upgrade_history']
            assert restored['LastSuccess'] == target_identity, restored
            assert len(restored['Notices']) == len(updated_history['Notices']), restored
            assert next(n for n in restored['Notices'] if n['Id'] == target_notices[0]['Id'])['Read'], restored
            receipts[case]['offline_notes_verified'] = True
            receipts[case + '_relaunch']['unread_restored_and_closed'] = True
        elif scenario in ('failure', 'old_exit_failure'):
            lifecycle = receipts[case]['upgrade_history']
            assert receipts[case]['recovery_notes_read_only_verified'], receipts[case]
            verify_rollback_history(lifecycle, old['version'], digest(old_manifest_path))
    if expected_downloads is not None:
        transfers = read_receipt(start_receipt.with_suffix('.downloads.json'))
        assert transfers == expected_downloads, (case, transfers, expected_downloads)
        receipts[case]['downloads'] = transfers
    if donor_evidence is not None:
        receipts[case]['donor_mismatch'] = donor_evidence
    assert LayoutStore(state / 'layout.json').load().layout.theme == 'babel'
    assert ConnectionConfigStore(state / 'connection.json').load().config == connection
    assert {path.name: path.read_bytes() for path in (state / 'history').glob('*.json')} == history
    assert capture.read_bytes() == capture_record
    assert json.loads(old_manifest_path.read_text(encoding='utf-8')) == installed_manifest
    for name, expected_digest in installed_manifest['files'].items():
        assert digest(bundle / name) == expected_digest, name

    if scenario == 'success':
        metadata = staged / 'metadata/release.json'
        assert json.loads(metadata.read_text(encoding='utf-8')) == new
        files = {path.relative_to(staged).as_posix(): digest(path)
                 for path in staged.rglob('*') if path.is_file() and path != metadata}
        assert files == new['files'], sorted(files.keys() ^ new['files'].keys())
        if check_relaunch_recovery:
            runtime_version = new['dotnet_runtime_version']
            hostfxr = staged / 'collector/dotnet/host/fxr' / runtime_version / 'hostfxr.dll'
            original_hostfxr = hostfxr.read_bytes()
            try:
                hostfxr.write_bytes(b'Damaged private .NET host for restart recovery test.\n')
                recovery = launch('relaunch', label='relaunch-damaged-runtime')
                receipts['relaunch_damaged_runtime'] = require_result(recovery, 'selected', old)
                assert receipts['relaunch_damaged_runtime']['recovery_notes_read_only_verified']
            finally:
                hostfxr.write_bytes(original_hostfxr)
            # A preserved runtime migrated to a plain older package has no recovery selection.
            # Its existing unread low-version group remains accessible but cannot be acknowledged.
            unpack(source, install / 'manual-downgrade')
            lower = install / 'manual-downgrade' / 'ArkDPS'
            lower_state = lower / 'collector/runtime'
            lower_state.mkdir()
            journal = state / 'upgrade-history.json'
            before_downgrade = json.loads(journal.read_text(encoding='utf-8'))
            (lower_state / 'upgrade-history.json').write_bytes(journal.read_bytes())
            path = launch('relaunch', label='manual-downgrade', launcher=lower / executable.name, runtime=lower_state)
            downgraded = read_receipt(path)
            wait_for_exit(downgraded['pid'])
            assert downgraded['version'] == old['version'] and downgraded['outcome'] == 'selected', downgraded
            assert downgraded['recovery_notes_read_only_verified'], downgraded
            assert downgraded['upgrade_history']['Notices'] == before_downgrade['Notices'], downgraded
            assert downgraded['upgrade_history']['LastSuccess']['Version'] != before_downgrade['LastSuccess']['Version']
            receipts['manual_downgrade_read_only'] = downgraded

            # Re-enter the recovered source through the existing child protocol after repairing
            # the DLL. It checks and installs the same retained package through the real handoff.
            before_reinstall = json.loads(journal.read_text(encoding='utf-8'))
            reinstall = require_result(launch('recovery_reinstall', child_kind=3), 'updated', new)
            after_reinstall = reinstall['upgrade_history']
            assert before_reinstall['LastSuccess'] == after_reinstall['LastSuccess']
            assert before_reinstall['LastInstallationId'] != after_reinstall['LastInstallationId']
            assert after_reinstall['Notices'][:-1] == before_reinstall['Notices'], reinstall
            current = after_reinstall['Notices'][-1]
            assert not current['Read'] and current['Id'] not in {n['Id'] for n in before_reinstall['Notices']}, reinstall
            assert current['Snapshot']['From'] == downgraded['upgrade_history']['LastSuccess']['Version'], reinstall
            receipts['recovery_same_package_reinstall'] = reinstall
            restarted = require_result(launch('relaunch', label='reinstall-relaunch'), 'selected', new)
            assert len(restarted['upgrade_history']['Notices']) == len(after_reinstall['Notices']), restarted
            assert restarted['upgrade_history']['Notices'][-1]['Read'], restarted
            receipts['reinstall_relaunch_deduplicated'] = restarted

            # Fork the actual durable pre-reinstallation checkpoint for each changed release.
            # Both candidates pass real discovery, archive checks, Probe and Proceed from Recover.
            lower_version = f"{version_key(new['version'])[0] - 1}.0.0"
            assert version_key(old['version']) < version_key(lower_version) < version_key(new['version'])
            for label, version in (('recovery_replacement', new['version']), ('recovery_lower_target', lower_version)):
                candidate, candidate_manifest = recovery_archive(target, install / label, version, label)
                candidate_digest = digest(candidate)
                candidate_bundle = versions / f'{version}-{candidate_digest[:16]}'
                journal.write_bytes(json_bytes(before_reinstall))
                path = launch('recovery_reinstall', label=label, child_kind=3,
                              candidate=candidate, candidate_version=version)
                changed = require_result(path, 'updated', candidate_manifest, expected_bundle=candidate_bundle)
                saved = changed['upgrade_history']
                current = saved['Notices'][-1]
                assert saved['LastSuccess'] == current['Release'] != before_reinstall['LastSuccess'], changed
                assert saved['LastInstallationId'] != before_reinstall['LastInstallationId'], changed
                assert saved['Notices'][:-1] == before_reinstall['Notices'], changed
                assert current['Snapshot']['From'] == downgraded['upgrade_history']['LastSuccess']['Version'], changed
                assert current['Snapshot']['Target'] == saved['LastSuccess']['Version'] and not current['Read'], changed
                assert current['Snapshot']['Versions'][0]['Body'] == f'- Offline recovery acceptance: {label}.', changed
                assert not changed['recovery_notes_read_only_verified'], changed
                changed['archive_sha256'] = candidate_digest
                changed['manifest_sha256'] = digest(candidate_bundle / 'metadata/release.json')
                # Preserve raw installed bytes separately from the generated ZIP.
                material = candidate.parent
                shutil.copyfile(candidate_bundle / 'metadata/release.json', material / 'installed-release.json')
                shutil.copyfile(candidate_bundle / NOTES_PATH, material / 'installed-notes.json')
                changed['package_evidence'] = dict(
                    archive=candidate.relative_to(output).as_posix(),
                    installed_manifest=(material / 'installed-release.json').relative_to(output).as_posix(),
                    installed_notes=(material / 'installed-notes.json').relative_to(output).as_posix())
                assert saved['LastSuccess']['ManifestSha256'] == changed['manifest_sha256'], changed
                receipts[label] = changed
                path = launch('relaunch', label=label + '-relaunch', candidate=candidate, candidate_version=version)
                reopened = require_result(path, 'selected', candidate_manifest, expected_bundle=candidate_bundle)
                assert len(reopened['upgrade_history']['Notices']) == len(saved['Notices']), reopened
                assert reopened['upgrade_history']['Notices'][-1]['Read'], reopened
                receipts[label + '_relaunch'] = reopened
            verify_recovery_cases(receipts,
                dict(target=old, manifest_sha256=digest(old_manifest_path)),
                dict(target=new, files=new['files'], manifest_sha256=target_identity['ManifestSha256'], **notes_package),
                output)
    elif scenario == 'tampered':
        assert not any(versions.glob('*/ArkDPS.Desktop.exe'))
    elif scenario == 'old_exit_failure':
        # Assert what the actual handoff observed rather than the launcher's return code.
        assert '旧版采集器未确认正常退出' in (state / 'wpf-update.log').read_text(encoding='utf-8')
        selection = json.loads((versions.parent / 'selection.json').read_text(encoding='utf-8'))
        assert selection['Current'] is None
    return receipts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--layered-target', type=Path,
                        help='incremental asset for target, with measured download and fallback checks')
    parser.add_argument('--legacy-source', type=Path,
                        help='published rc.48 archive for upgrade and original-entry relaunch')
    args = parser.parse_args()
    require_admin_test_host()
    source, target, output = args.source.resolve(), args.target.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    old, new = release_manifest(source), release_manifest(target)
    assert old['version'] != new['version']
    target_digest = digest(target)
    full_transfer = dict(asset_id=FULL_ASSET_ID, bytes=target.stat().st_size)
    layered = args.layered_target.resolve() if args.layered_target else None
    layered_digest = None
    if layered is not None:
        assert layered.name == update_archive_name(target.name)
        with zipfile.ZipFile(layered) as package:
            assert json.loads(package.read('ArkDPS/metadata/release.json')) == new
        layered_digest = digest(layered)
        assert 0 < layered.stat().st_size < full_transfer['bytes'], 'layered asset is not smaller than the full asset'
    primary_transfers = [full_transfer]
    if layered is not None:
        primary_transfers = [dict(asset_id=LAYERED_ASSET_ID, bytes=layered.stat().st_size)]

    scenarios = {}

    def run(case, scenario, *, archive=source, source_manifest=old, use_layered=False, transfers=None,
            mismatched_donor=None, check_relaunch_recovery=False):
        print(f'Verifying hot update scenario {case}', flush=True)
        scenarios.update(verify_scenario(
            archive, target, source_manifest, new, layered_digest if use_layered else target_digest,
            output, case, scenario, layered=layered if use_layered else None, expected_downloads=transfers,
            mismatched_donor=mismatched_donor, check_relaunch_recovery=check_relaunch_recovery,
        ))

    run('full_only', 'success', transfers=[full_transfer], check_relaunch_recovery=True)
    if layered is not None:
        run('layered', 'success', use_layered=True, transfers=primary_transfers)
        mismatched_donor = 'licenses/' + FRIDA_SERVER_LICENSE_NAME
        assert mismatched_donor in new['update_shared_paths']
        run('layered_fallback', 'success', use_layered=True,
            transfers=[*primary_transfers, full_transfer], mismatched_donor=mismatched_donor)
    for scenario in ('failure', 'tampered', 'interrupted', 'old_exit_failure'):
        run(scenario, scenario, use_layered=layered is not None, transfers=primary_transfers)

    legacy = args.legacy_source.resolve() if args.legacy_source else None
    legacy_evidence = None
    if legacy is not None:
        manifest = release_manifest(legacy)
        assert (manifest['version'], manifest['head']) == (LEGACY_VERSION, LEGACY_HEAD), manifest['head']
        run('legacy_rc48', 'success', archive=legacy, source_manifest=manifest)
        legacy_evidence = dict(version=manifest['version'], head=manifest['head'], archive_sha256=digest(legacy))

    result = dict(status='PASS_OFFLINE_HOT_UPDATE', source_version=old['version'], source_head=old['head'],
        source_archive_sha256=digest(source), target_version=new['version'], target_head=new['head'],
        target_archive_sha256=target_digest, layered_archive_sha256=layered_digest, legacy_source=legacy_evidence,
        shared_capture_log_verified=True, scenarios=scenarios,
        limitations=['Synthetic data and simulated GitHub responses. No game device is contacted.'])
    (output / 'receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS_OFFLINE_HOT_UPDATE', output)


if __name__ == '__main__':
    main()
