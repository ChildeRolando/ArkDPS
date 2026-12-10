"""Reject incomplete or mixed candidate evidence at the joint acceptance boundary."""
import importlib.util
import json
from pathlib import Path
import zipfile

import pytest

SPEC = importlib.util.spec_from_file_location('joint_verifier',
    Path(__file__).resolve().parents[1] / 'tools/verify_update_system.py')
J = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(J)
HEAD = 'a' * 40


def inputs(tmp_path):
    base = dict(target=dict(version='1.0.0-rc.1'), assets={
        'ArkDPS-1.0.0-rc.1-win-x64.zip': dict(sha256='b' * 64)})
    target = dict(target=dict(version='999.0.0'), assets={
        'ArkDPS-999.0.0-win-x64.zip': dict(sha256='c' * 64),
        'ArkDPS-999.0.0-win-x64-update.zip': dict(sha256='d' * 64)})
    data = dict(status='PASS_OFFLINE_HOT_UPDATE', source_head=HEAD, target_head=HEAD,
        source_version='1.0.0-rc.1', target_version='999.0.0',
        source_archive_sha256='b' * 64, target_archive_sha256='c' * 64,
        layered_archive_sha256='d' * 64, legacy_source=dict(archive_sha256=J.LEGACY_SHA256),
        scenarios={name: {} for name in J.HOT_CASES}, limitations=['synthetic data'])
    for name in ('full_only', 'layered', 'layered_fallback'):
        data['scenarios'][name] = dict(outcome='updated', before_after_notes_verified=True,
                                      offline_notes_verified=True)
        data['scenarios'][name + '_relaunch'] = dict(unread_restored_and_closed=True)
    for name in ('failure', 'old_exit_failure'):
        data['scenarios'][name] = dict(outcome='rolled_back', recovery_notes_read_only_verified=True)
    data['scenarios']['legacy_rc48'] = dict(legacy_notes_interval_verified=True)
    data['scenarios']['tampered'] = dict(outcome='rejected')
    return base, target, data


@pytest.mark.parametrize('fault', [
    None, 'head', 'package', 'missing', 'preview', 'unread', 'legacy', 'rollback', 'tampered'])
def test_hot_update_gate_rejects_mixed_or_incomplete_proofs(tmp_path, fault):
    base, target, data = inputs(tmp_path)
    if fault == 'head':
        data['source_head'] = 'e' * 40
    elif fault == 'package':
        data['target_archive_sha256'] = 'e' * 64
    elif fault == 'missing':
        del data['scenarios']['recovery_lower_target_relaunch']
    elif fault == 'preview':
        data['scenarios']['full_only']['before_after_notes_verified'] = False
    elif fault == 'unread':
        data['scenarios']['layered_relaunch']['unread_restored_and_closed'] = False
    elif fault == 'legacy':
        data['legacy_source']['archive_sha256'] = 'e' * 64
    elif fault == 'rollback':
        data['scenarios']['failure']['outcome'] = 'updated'
    elif fault == 'tampered':
        data['scenarios']['tampered']['outcome'] = 'updated'
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    if fault:
        with pytest.raises(ValueError):
            J.hot_update(path, base, target, HEAD)
    else:
        assert len(J.hot_update(path, base, target, HEAD)['scenarios']) == 21


def test_missing_asset_matrix_is_not_a_pass(tmp_path):
    with pytest.raises(ValueError, match='scenarios are missing'):
        J.asset_cases(tmp_path, HEAD)


def test_rehashed_non_zip_asset_evidence_is_rejected(tmp_path):
    for name in J.ASSET_CASES:
        directory = tmp_path / ('test_zip_update_uses_target_hashes_' + name)
        output = directory / 'output'
        output.mkdir(parents=True)
        png = directory / 'installed-target.png'
        png.write_bytes(b'owned screenshot fixture')
        full = output / 'ArkDPS-999.0.0-win-x64.zip'
        delta = output / 'ArkDPS-999.0.0-win-x64-update.zip'
        full.write_bytes(b'not a ZIP')
        delta.write_bytes(b'not a ZIP either')
        data = dict(scenario=name, source_head=HEAD, reader_exit=0, python_reader_exit=0,
                    reused=name == 'same', png_sha256=J.proof(png)['sha256'],
                    full_sha256=J.proof(full)['sha256'], update_sha256=J.proof(delta)['sha256'])
        (directory / 'receipt.json').write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(zipfile.BadZipFile):
        J.asset_cases(tmp_path, HEAD)


def test_missing_input_clears_old_success_receipt(tmp_path):
    output = tmp_path / 'receipt.json'
    output.write_text('stale PASS', encoding='utf-8')
    with pytest.raises(SystemExit):
        J.main(['--base-directory', str(tmp_path), '--target-directory', str(tmp_path),
                '--hot-update', str(tmp_path / 'missing.json'), '--regression', str(tmp_path),
                '--head', HEAD, '--output', str(output)])
    assert not output.exists()

