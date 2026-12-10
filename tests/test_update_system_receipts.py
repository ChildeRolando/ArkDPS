"""Reject incomplete or mixed candidate evidence at the joint acceptance boundary."""
import importlib.util
import copy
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
    base = dict(target=dict(version='1.0.0-rc.1'), manifest_sha256='1' * 64, assets={
        'ArkDPS-1.0.0-rc.1-win-x64.zip': dict(sha256='b' * 64, size=100)})
    target = dict(target=dict(version='999.0.0'), manifest_sha256='2' * 64, assets={
        'ArkDPS-999.0.0-win-x64.zip': dict(sha256='c' * 64, size=100),
        'ArkDPS-999.0.0-win-x64-update.zip': dict(sha256='d' * 64, size=10)},
        files={'licenses/shared.txt': 'e' * 64}, update_shared_paths=['licenses/shared.txt'])
    data = dict(status='PASS_OFFLINE_HOT_UPDATE', source_head=HEAD, target_head=HEAD,
        source_version='1.0.0-rc.1', target_version='999.0.0',
        source_archive_sha256='b' * 64, target_archive_sha256='c' * 64,
        layered_archive_sha256='d' * 64, legacy_source=dict(archive_sha256=J.LEGACY_SHA256,
            version='1.0.0-rc.48', head='1701cb40f6aa9c25323468d9f7c9d40511ab52c9'),
        scenarios={name: {} for name in J.HOT_CASES}, limitations=['synthetic data'])
    version = dict(Major=999, Minor=0, Patch=0, Candidate=0)
    identity = dict(Version=version, ManifestSha256=target['manifest_sha256'])
    history = dict(LastSuccess=copy.deepcopy(identity), Notices=[
        dict(Id='target', Release=copy.deepcopy(identity), Read=False,
             CurrentVersionOnly=False,
             Snapshot=dict(From=dict(Major=1, Minor=0, Patch=0, Candidate=1), Target=copy.deepcopy(version)))])
    for name in ('full_only', 'layered', 'layered_fallback', 'legacy_rc48'):
        case_history = copy.deepcopy(history)
        if name == 'legacy_rc48':
            case_history['Notices'][0]['Snapshot']['From']['Candidate'] = 48
        data['scenarios'][name] = dict(outcome='updated', before_after_notes_verified=True,
            offline_notes_verified=True, version='999.0.0', upgrade_history=copy.deepcopy(case_history))
        data['scenarios'][name + '_relaunch'] = dict(unread_restored_and_closed=True,
            outcome='selected', version='999.0.0', upgrade_history=copy.deepcopy(case_history))
        data['scenarios'][name + '_relaunch']['upgrade_history']['Notices'][0]['Read'] = True
        window = dict(snapshot=copy.deepcopy(case_history['Notices'][0]['Snapshot']),
            title='v1.0.0-rc.1 → v999.0.0 的更新内容', status='', rendered_text='v999.0.0\nBody',
            content_rendered=True, reader_visible=True)
        data['scenarios'][name]['notes_windows'] = dict(before=copy.deepcopy(window), after=copy.deepcopy(window))
        data['scenarios'][name]['notes_windows']['after']['title'] = '本次更新 · ' + window['title']
        if name == 'legacy_rc48':
            del data['scenarios'][name]['notes_windows']['before']
            data['scenarios'][name]['notes_windows']['after']['title'] = '本次更新 · v1.0.0-rc.48 → v999.0.0 的更新内容'
    source_version = dict(Major=1, Minor=0, Patch=0, Candidate=1)
    source_identity = dict(Version=source_version, ManifestSha256=base['manifest_sha256'])
    source_history = dict(LastSuccess=copy.deepcopy(source_identity), Notices=[
        dict(Id='source', Release=copy.deepcopy(source_identity), Read=False, CurrentVersionOnly=True,
             Snapshot=dict(From=copy.deepcopy(source_version), Target=copy.deepcopy(source_version)))])
    for name in ('failure', 'old_exit_failure'):
        data['scenarios'][name] = dict(outcome='rolled_back', version='1.0.0-rc.1',
            recovery_notes_read_only_verified=True, upgrade_history=copy.deepcopy(source_history))
    data['scenarios']['legacy_rc48']['legacy_notes_interval_verified'] = True
    data['scenarios']['full_only']['downloads'] = [dict(asset_id=987654321, bytes=100)]
    data['scenarios']['layered']['downloads'] = [dict(asset_id=987654322, bytes=10)]
    data['scenarios']['layered_fallback']['downloads'] = [
        dict(asset_id=987654322, bytes=10), dict(asset_id=987654321, bytes=100)]
    data['scenarios']['layered_fallback']['donor_mismatch'] = dict(path='licenses/shared.txt',
        installed_sha256='f' * 64, target_sha256='e' * 64)
    data['scenarios']['interrupted'] = dict(helper_pid=1, candidate_pid=2)
    data['scenarios']['interrupted_relaunch'] = dict(outcome='selected', version='1.0.0-rc.1',
        upgrade_history=dict(LastSuccess=dict(Version=dict(Major=1, Minor=0, Patch=0, Candidate=1))))
    data['scenarios']['tampered'] = dict(outcome='rejected')
    return base, target, data


@pytest.mark.parametrize('scenario,field,replacement', [
    ('layered_fallback', 'donor_mismatch', None),
    ('layered_fallback', 'downloads', None),
    ('layered_fallback', 'downloads', [dict(asset_id=987654322, bytes=10)]),
    ('layered_fallback', 'downloads', [dict(asset_id=987654321, bytes=100), dict(asset_id=987654322, bytes=10)]),
    ('layered_fallback', 'downloads', [dict(asset_id=987654322, bytes=10), dict(asset_id=987654321, bytes=99)]),
    ('layered_fallback', 'donor_mismatch', dict(path='licenses/shared.txt', installed_sha256='e'*64, target_sha256='e'*64)),
    ('layered_fallback', 'donor_mismatch', dict(path='licenses/shared.txt', installed_sha256='f'*64, target_sha256='f'*64)),
    ('layered_fallback', 'donor_mismatch', dict(path='unknown', installed_sha256='f'*64, target_sha256='e'*64)),
    ('legacy_rc48', 'offline_notes_verified', None),
    ('legacy_rc48', 'outcome', 'rolled_back'),
    ('legacy_rc48_relaunch', None, {}),
    ('legacy_rc48_relaunch', 'unread_restored_and_closed', False),
    ('legacy_rc48_relaunch', 'outcome', 'updated'),
    ('legacy_rc48_relaunch', 'version', '1.0.0-rc.48'),
    ('legacy_rc48_relaunch', 'upgrade_history', {}),
    ('interrupted', None, {}),
    ('interrupted_relaunch', None, {}),
    ('interrupted_relaunch', 'outcome', 'updated'),
    ('interrupted_relaunch', 'version', '999.0.0'),
    ('interrupted_relaunch', 'upgrade_history', dict(LastSuccess=dict(Version=dict(Major=999, Minor=0, Patch=0, Candidate=0)))),
])
def test_hot_update_gate_rejects_missing_or_contradictory_recovery_evidence(tmp_path, scenario, field, replacement):
    base, target, data = inputs(tmp_path)
    if field is None:
        data['scenarios'][scenario] = replacement
    elif replacement is None:
        del data['scenarios'][scenario][field]
    else:
        data['scenarios'][scenario][field] = replacement
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('fault', ['unread', 'snapshot', 'extra_notice'])
def test_unread_confirmation_must_preserve_the_original_notice(tmp_path, fault):
    base, target, data = inputs(tmp_path)
    notices = data['scenarios']['legacy_rc48_relaunch']['upgrade_history']['Notices']
    if fault == 'unread':
        notices[0]['Read'] = False
    elif fault == 'snapshot':
        notices[0]['Snapshot']['Target']['Major'] = 998
    else:
        notices.append(copy.deepcopy(notices[0]))
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('field,replacement', [
    (None, None), ('content_rendered', False), ('reader_visible', False),
    ('snapshot', {}), ('rendered_text', ''), ('rendered_text', 'omitted body'),
    ('status', 'loading'), ('title', 'v0.9.0 → v999.0.0 的更新内容'),
])
def test_gate_requires_rendered_product_window_before_installation(tmp_path, field, replacement):
    base, target, data = inputs(tmp_path)
    case = data['scenarios']['layered']
    if field is None:
        del case['notes_windows']
    else:
        case['notes_windows']['before'][field] = replacement
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['full_only', 'layered', 'layered_fallback'])
def test_only_legacy_parent_may_omit_preview(tmp_path, scenario):
    base, target, data = inputs(tmp_path)
    data['scenarios'][scenario]['notes_windows']['before'] = None
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('title', [None, '', 'v0.9.0 → v999.0.0 的更新内容',
    '本次更新 · v1.0.0-rc.1 → v998.0.0 的更新内容',
    '此前未读 · v1.0.0-rc.1 → v999.0.0 的更新内容'])
def test_gate_rejects_wrong_offline_window_interval(tmp_path, title):
    base, target, data = inputs(tmp_path)
    data['scenarios']['layered']['notes_windows']['after']['title'] = title
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('fault', ['windows', 'after', 'title', 'rendered', 'visible',
    'snapshot', 'body', 'status'])
def test_legacy_gate_requires_actual_offline_window(tmp_path, fault):
    base, target, data = inputs(tmp_path)
    installed = data['scenarios']['legacy_rc48']
    windows = installed['notes_windows']
    if fault == 'windows':
        del installed['notes_windows']
    elif fault == 'after':
        del windows['after']
    else:
        field, value = dict(title=('title', '本次更新 · v1.0.0-rc.47 → v999.0.0 的更新内容'),
            rendered=('content_rendered', False), visible=('reader_visible', False),
            snapshot=('snapshot', {}), body=('rendered_text', ''), status=('status', None))[fault]
        windows['after'][field] = value
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['full_only', 'layered', 'layered_fallback', 'legacy_rc48'])
@pytest.mark.parametrize('digest', ['source', 'replacement', 'missing'])
def test_success_identity_requires_target_manifest_even_when_all_records_agree(tmp_path, scenario, digest):
    base, target, data = inputs(tmp_path)
    for name in (scenario, scenario + '_relaunch'):
        history = data['scenarios'][name]['upgrade_history']
        for identity in (history['LastSuccess'], history['Notices'][0]['Release']):
            if digest == 'missing':
                del identity['ManifestSha256']
            else:
                identity['ManifestSha256'] = base['manifest_sha256'] if digest == 'source' else '3' * 64
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['failure', 'old_exit_failure'])
@pytest.mark.parametrize('fault', ['history', 'identity', 'target_success', 'source_digest',
    'missing_digest', 'notices', 'target_notice', 'extra_notice', 'read', 'mode', 'from', 'target'])
def test_rollback_requires_unchanged_source_success_and_unread_notice(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    case = data['scenarios'][scenario]
    history = case['upgrade_history']
    notice = history['Notices'][0]
    if fault == 'history':
        del case['upgrade_history']
    elif fault == 'identity':
        del history['LastSuccess']
    elif fault == 'target_success':
        case['upgrade_history'] = copy.deepcopy(data['scenarios']['layered']['upgrade_history'])
    elif fault == 'source_digest':
        history['LastSuccess']['ManifestSha256'] = target['manifest_sha256']
        notice['Release'] = copy.deepcopy(history['LastSuccess'])
    elif fault == 'missing_digest':
        del history['LastSuccess']['ManifestSha256']
        del notice['Release']['ManifestSha256']
    elif fault == 'notices':
        del history['Notices']
    elif fault == 'target_notice':
        notice['Release'] = copy.deepcopy(data['scenarios']['layered']['upgrade_history']['LastSuccess'])
    elif fault == 'extra_notice':
        history['Notices'].append(copy.deepcopy(data['scenarios']['layered']['upgrade_history']['Notices'][0]))
    elif fault == 'read':
        notice['Read'] = True
    elif fault == 'mode':
        notice['CurrentVersionOnly'] = False
    else:
        notice['Snapshot'][fault.capitalize()]['Major'] = 999
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['full_only', 'layered', 'layered_fallback', 'legacy_rc48'])
@pytest.mark.parametrize('fault', ['from', 'target', 'missing_from', 'missing_target', 'current_only', 'missing_mode', 'release'])
def test_gate_binds_saved_notice_to_actual_package_interval(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    installed = data['scenarios'][scenario]
    notice = installed['upgrade_history']['Notices'][0]
    if fault in ('from', 'target'):
        notice['Snapshot'][fault.capitalize()]['Candidate'] = 47
    elif fault in ('missing_from', 'missing_target'):
        del notice['Snapshot'][fault.removeprefix('missing_').capitalize()]
    elif fault == 'current_only':
        notice['CurrentVersionOnly'] = True
    elif fault == 'missing_mode':
        del notice['CurrentVersionOnly']
    else:
        notice['Release']['Version']['Major'] = 998
        installed['upgrade_history']['LastSuccess'] = copy.deepcopy(notice['Release'])
    # Keep every observation internally consistent: only the real package interval exposes the lie.
    for window in installed['notes_windows'].values():
        window['snapshot'] = copy.deepcopy(notice['Snapshot'])
    restored = copy.deepcopy(installed['upgrade_history'])
    restored['Notices'][0]['Read'] = True
    data['scenarios'][scenario + '_relaunch']['upgrade_history'] = restored
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('prefixed', [False, True])
def test_shared_window_check_accepts_current_notice_title(tmp_path, prefixed):
    _, _, data = inputs(tmp_path)
    case = data['scenarios']['full_only']
    windows = case['notes_windows']
    if not prefixed:
        windows['after']['title'] = windows['before']['title']
    J.verify_notes_windows(windows['before'], windows['after'],
        case['upgrade_history']['Notices'][0]['Snapshot'], data['source_version'], data['target_version'])


@pytest.mark.parametrize('field', ['From', 'Target'])
def test_package_window_check_rejects_internally_consistent_wrong_snapshot(tmp_path, field):
    _, _, data = inputs(tmp_path)
    case = data['scenarios']['full_only']
    snapshot = case['upgrade_history']['Notices'][0]['Snapshot']
    snapshot[field]['Candidate'] = 47
    windows = case['notes_windows']
    for window in windows.values():
        window['snapshot'] = copy.deepcopy(snapshot)
    with pytest.raises(ValueError, match='interval differs'):
        J.verify_notes_windows(windows['before'], windows['after'], snapshot,
            data['source_version'], data['target_version'])


@pytest.mark.parametrize('fault', [
    None, 'head', 'package', 'missing', 'preview', 'unread', 'legacy', 'legacy_version', 'legacy_head', 'rollback', 'tampered'])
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
    elif fault == 'legacy_version':
        data['legacy_source']['version'] = '1.0.0-rc.47'
    elif fault == 'legacy_head':
        data['legacy_source']['head'] = 'e' * 40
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
