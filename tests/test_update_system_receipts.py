"""Reject incomplete or mixed candidate evidence at the joint acceptance boundary."""
import importlib.util
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import zipfile

import pytest

SPEC = importlib.util.spec_from_file_location('joint_verifier',
    Path(__file__).resolve().parents[1] / 'tools/verify_update_system.py')
J = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(J)
HEAD = 'a' * 40
RECOVERY_CASES = [
    'relaunch_damaged_runtime', 'manual_downgrade_read_only',
    'recovery_same_package_reinstall', 'reinstall_relaunch_deduplicated',
    'recovery_replacement', 'recovery_replacement_relaunch',
    'recovery_lower_target', 'recovery_lower_target_relaunch',
]


def notes_fixture(version):
    return dict(target=dict(version=version, body='Body'), history=[
        dict(version='1.2.0-rc.2', body=None, status='published', published_at='2026-01-02T00:30:00Z'),
        dict(version='1.2.0-rc.1', body='Retained withdrawn body', status='withdrawn',
             published_at='2026-01-01T00:00:00Z')],
        missing=[dict(version='1.2.0-rc.2', reason='missing_changelog'),
                 dict(version='1.1.0-rc.1', reason='public_history_unverified'),
                 dict(version='1.1.0-rc.2', reason='public_history_unverified'),
                 dict(after_version='0.9.0', before_version='1.1.0', reason='public_history_unverified')])


def snapshot_fixture(source, target, digest, notes):
    entries = [dict(Version=J.saved_version(e['version']), Body=e['body'],
                    Withdrawn=e.get('status') == 'withdrawn', Published=e.get('published_at'))
               for e in [notes['target'], *notes['history']]
               if J.release.notes.version_key(source) < J.release.notes.version_key(e['version'])
                  <= J.release.notes.version_key(target)]
    return dict(From=J.saved_version(source), Target=J.saved_version(target),
                Versions=entries, Gaps=['v1.2.0-rc.2 缺少更新正文。',
                    'v1.1.0-rc.1 的公开发行记录暂无法核实。', 'v1.1.0-rc.2 的公开发行记录暂无法核实。',
                    f'v{source} 至 v1.1.0 之间的公开发行记录暂无法核实。'], Sha256=digest)


def rendered(snapshot):
    return ''.join(block + '\n' for block in rendered_blocks(snapshot))


def rendered_blocks(snapshot):
    blocks = list(snapshot['Gaps'])
    for n in snapshot['Versions']:
        heading = 'v' + version_text(n['Version']) + ('（已撤回）' if n['Withdrawn'] else '')
        if n['Published']:
            heading += '  ·  ' + datetime.fromisoformat(n['Published'].replace('Z', '+00:00')).astimezone(
                timezone.utc).strftime('%Y-%m-%d')
        blocks.extend([heading, n['Body'] if n['Body'] is not None else '正文暂不可用'])
    return blocks


def version_text(version):
    result = f"{version['Major']}.{version['Minor']}.{version['Patch']}"
    return result + (f"-rc.{version['Candidate']}" if version['Candidate'] else '')


def inputs(tmp_path):
    base = dict(target=dict(version='1.0.0-rc.1'), manifest_sha256='1' * 64, assets={
        'ArkDPS-1.0.0-rc.1-win-x64.zip': dict(sha256='b' * 64, size=100)})
    target = dict(target=dict(version='999.0.0', head=HEAD), manifest_sha256='2' * 64, assets={
        'ArkDPS-999.0.0-win-x64.zip': dict(sha256='c' * 64, size=100),
        'ArkDPS-999.0.0-win-x64-update.zip': dict(sha256='d' * 64, size=10)},
        files={'licenses/shared.txt': J.release.notes.sha256(b'shared payload')}, update_shared_paths=['licenses/shared.txt'])
    base.update(notes_sha256='6' * 64, notes=notes_fixture('1.0.0-rc.1'))
    target.update(notes_sha256='7' * 64, notes=notes_fixture('999.0.0'))
    data = dict(status='PASS_OFFLINE_HOT_UPDATE', source_head=HEAD, target_head=HEAD,
        source_version='1.0.0-rc.1', target_version='999.0.0',
        source_archive_sha256='b' * 64, target_archive_sha256='c' * 64,
        layered_archive_sha256='d' * 64, legacy_source=dict(archive_sha256=J.LEGACY_SHA256,
            version='1.0.0-rc.48', head='1701cb40f6aa9c25323468d9f7c9d40511ab52c9'),
        scenarios={name: {} for name in J.HOT_CASES}, limitations=['synthetic data'])
    version = dict(Major=999, Minor=0, Patch=0, Candidate=0)
    identity = dict(Version=version, ManifestSha256=target['manifest_sha256'])
    history = dict(Schema=1, LastSuccess=copy.deepcopy(identity), LastInstallationId='a' * 32, Notices=[
        dict(Id='target', Release=copy.deepcopy(identity), Read=False,
             CurrentVersionOnly=False,
             Snapshot=snapshot_fixture('1.0.0-rc.1', '999.0.0', target['notes_sha256'], target['notes']))])
    for name in ('full_only', 'layered', 'layered_fallback', 'legacy_rc48'):
        case_history = copy.deepcopy(history)
        if name == 'legacy_rc48':
            case_history['Notices'][0]['Snapshot']['From']['Candidate'] = 48
            case_history['Notices'][0]['Snapshot']['Gaps'][-1] = 'v1.0.0-rc.48 至 v1.1.0 之间的公开发行记录暂无法核实。'
        data['scenarios'][name] = dict(outcome='updated', before_after_notes_verified=True,
            offline_notes_verified=True, version='999.0.0', upgrade_history=copy.deepcopy(case_history))
        data['scenarios'][name + '_relaunch'] = dict(unread_restored_and_closed=True,
            outcome='selected', version='999.0.0', upgrade_history=copy.deepcopy(case_history))
        data['scenarios'][name + '_relaunch']['upgrade_history']['Notices'][0]['Read'] = True
        window = dict(snapshot=copy.deepcopy(case_history['Notices'][0]['Snapshot']),
            title='v1.0.0-rc.1 → v999.0.0 的更新内容', status='部分版本的更新说明暂不可用。',
            rendered_text=rendered(case_history['Notices'][0]['Snapshot']),
            rendered_blocks=rendered_blocks(case_history['Notices'][0]['Snapshot']),
            content_rendered=True, reader_visible=True)
        data['scenarios'][name]['notes_windows'] = dict(before=copy.deepcopy(window), after=copy.deepcopy(window))
        data['scenarios'][name]['notes_windows']['after']['title'] = '本次更新 · ' + window['title']
        if name == 'legacy_rc48':
            del data['scenarios'][name]['notes_windows']['before']
            data['scenarios'][name]['notes_windows']['after']['title'] = '本次更新 · v1.0.0-rc.48 → v999.0.0 的更新内容'
    source_version = dict(Major=1, Minor=0, Patch=0, Candidate=1)
    source_identity = dict(Version=source_version, ManifestSha256=base['manifest_sha256'])
    source_history = dict(Schema=1, LastSuccess=copy.deepcopy(source_identity), LastInstallationId=None, Notices=[
        dict(Id='source', Release=copy.deepcopy(source_identity), Read=False, CurrentVersionOnly=True,
             Snapshot=dict(From=copy.deepcopy(source_version), Target=copy.deepcopy(source_version),
                 Versions=[dict(Version=copy.deepcopy(source_version), Body='Body', Withdrawn=False, Published=None)],
                 Gaps=[], Sha256=base['notes_sha256']))])
    for name in ('failure', 'old_exit_failure'):
        data['scenarios'][name] = dict(outcome='rolled_back', version='1.0.0-rc.1',
            recovery_notes_read_only_verified=True, upgrade_history=copy.deepcopy(source_history))
    data['scenarios']['legacy_rc48']['legacy_notes_interval_verified'] = True
    data['scenarios']['full_only']['downloads'] = [dict(asset_id=987654321, bytes=100)]
    data['scenarios']['layered']['downloads'] = [dict(asset_id=987654322, bytes=10)]
    data['scenarios']['layered_fallback']['downloads'] = [
        dict(asset_id=987654322, bytes=10), dict(asset_id=987654321, bytes=100)]
    data['scenarios']['layered_fallback']['donor_mismatch'] = dict(path='licenses/shared.txt',
        installed_sha256='f' * 64, target_sha256=target['files']['licenses/shared.txt'])
    data['scenarios']['interrupted'] = dict(helper_pid=1, candidate_pid=2)
    data['scenarios']['interrupted_relaunch'] = dict(outcome='selected', version='1.0.0-rc.1',
        upgrade_history=copy.deepcopy(source_history))
    checkpoint = data['scenarios']['full_only_relaunch']['upgrade_history']
    for name in ('relaunch_damaged_runtime', 'manual_downgrade_read_only'):
        data['scenarios'][name] = dict(outcome='selected', version='1.0.0-rc.1',
            recovery_notes_read_only_verified=True, upgrade_history=copy.deepcopy(checkpoint))
    data['scenarios']['manual_downgrade_read_only']['upgrade_history']['LastSuccess'] = copy.deepcopy(source_identity)
    for index, (name, restart, v, sha) in enumerate((
        ('recovery_same_package_reinstall', 'reinstall_relaunch_deduplicated', '999.0.0', target['manifest_sha256']),
        ('recovery_replacement', 'recovery_replacement_relaunch', '999.0.0', '3' * 64),
        ('recovery_lower_target', 'recovery_lower_target_relaunch', '998.0.0', '4' * 64),
    )):
        saved = copy.deepcopy(checkpoint)
        saved['LastInstallationId'] = str(index + 1) * 32
        saved['LastSuccess'] = dict(Version=J.saved_version(v), ManifestSha256=sha)
        notice = copy.deepcopy(history['Notices'][0])
        notice.update(Id=name, Release=copy.deepcopy(saved['LastSuccess']))
        if name != 'recovery_same_package_reinstall':
            notice['Snapshot'] = dict(From=copy.deepcopy(source_version), Target=J.saved_version(v),
                Versions=[dict(Version=J.saved_version(v), Body=f'- Offline recovery acceptance: {name}.',
                               Withdrawn=False, Published=None)], Gaps=[], Sha256=f'{index + 8:x}' * 64)
        saved['Notices'].append(notice)
        data['scenarios'][name] = dict(outcome='updated', version=v,
            recovery_notes_read_only_verified=False, upgrade_history=saved)
        if name != 'recovery_same_package_reinstall':
            material = tmp_path / name
            material.mkdir()
            notes = J.release.notes.json_bytes(J.release.notes.generate_notes(
                f'## {v}\n\n- Offline recovery acceptance: {name}.\n'.encode(),
                J.release.notes.json_bytes(dict(schema_version=1, releases=[], unverified=[])),
                v, HEAD, test=v == '999.0.0'))
            manifest = J.release.notes.json_bytes(dict(version=v, head=HEAD,
                update_protocol=J.release.package.UPDATE_PROTOCOL, update_executable=J.release.package.ExecutableName,
                files={**target['files'], J.release.notes.NOTES_PATH: J.release.notes.sha256(notes)}))
            archive = material / J.release.package.archive_name(v, True)
            with zipfile.ZipFile(archive, 'w') as package:
                package.writestr('ArkDPS/metadata/release.json', manifest)
                package.writestr('ArkDPS/' + J.release.notes.NOTES_PATH, notes)
                package.writestr('ArkDPS/licenses/shared.txt', b'shared payload')
            (material / 'installed-release.json').write_bytes(manifest)
            (material / 'installed-notes.json').write_bytes(notes)
            data['scenarios'][name].update(manifest_sha256=J.release.notes.sha256(manifest),
                archive_sha256=J.proof(archive)['sha256'], package_evidence=dict(
                    archive=archive.relative_to(tmp_path).as_posix(),
                    installed_manifest=f'{name}/installed-release.json', installed_notes=f'{name}/installed-notes.json'))
            saved['LastSuccess']['ManifestSha256'] = J.release.notes.sha256(manifest)
            notice['Release']['ManifestSha256'] = J.release.notes.sha256(manifest)
            notice['Snapshot']['Sha256'] = J.release.notes.sha256(notes)
        data['scenarios'][restart] = copy.deepcopy(data['scenarios'][name])
        data['scenarios'][restart]['outcome'] = 'selected'
        data['scenarios'][restart]['upgrade_history']['Notices'][-1]['Read'] = True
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


@pytest.mark.parametrize('scenario', ['full_only', 'layered', 'layered_fallback', 'legacy_rc48'])
@pytest.mark.parametrize('fault', ['visible_body', 'body', 'history_body', 'omitted_version',
    'withdrawn', 'digest', 'missing_digest', 'missing_placeholder', 'missing_gap'])
def test_notes_must_render_the_target_package_artifact(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    installed = data['scenarios'][scenario]
    snapshot = installed['upgrade_history']['Notices'][0]['Snapshot']
    if fault == 'body':
        snapshot['Versions'][0]['Body'] = 'Unrelated body'
    elif fault == 'history_body':
        snapshot['Versions'][-1]['Body'] = 'Unrelated history'
    elif fault == 'omitted_version':
        snapshot['Versions'].pop()
    elif fault == 'withdrawn':
        snapshot['Versions'][-1]['Withdrawn'] = False
    elif fault == 'digest':
        snapshot['Sha256'] = base['notes_sha256']
    elif fault == 'missing_digest':
        del snapshot['Sha256']
    # Make saved state and every observed copy agree; only the package exposes tampering.
    for window in installed['notes_windows'].values():
        window['snapshot'] = copy.deepcopy(snapshot)
        window['rendered_text'] = rendered(snapshot)
        if fault == 'visible_body':
            window['rendered_text'] = 'Unrelated visible text'
        elif fault == 'missing_placeholder':
            window['rendered_text'] = window['rendered_text'].replace('正文暂不可用', '')
        elif fault == 'missing_gap':
            window['rendered_text'] = window['rendered_text'].replace(snapshot['Gaps'][0], '')
    restored = copy.deepcopy(installed['upgrade_history'])
    restored['Notices'][0]['Read'] = True
    data['scenarios'][scenario + '_relaunch']['upgrade_history'] = restored
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['full_only', 'layered', 'layered_fallback', 'legacy_rc48'])
@pytest.mark.parametrize('fault', ['omitted_gaps', 'wrong_gap', 'extra_gap', 'missing_status', 'swapped_bodies', 'swapped_blocks'])
def test_notes_gap_and_paragraph_evidence_cannot_agree_on_a_false_view(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    installed = data['scenarios'][scenario]
    snapshot = installed['upgrade_history']['Notices'][0]['Snapshot']
    if fault == 'omitted_gaps':
        snapshot['Gaps'] = []
    elif fault == 'wrong_gap':
        snapshot['Gaps'][-1] = 'An unrelated unknown interval'
    elif fault == 'extra_gap':
        snapshot['Gaps'].append('An invented gap')
    for window in installed['notes_windows'].values():
        window.update(snapshot=copy.deepcopy(snapshot), rendered_text=rendered(snapshot),
                      rendered_blocks=rendered_blocks(snapshot))
        if fault in ('omitted_gaps', 'missing_status'):
            window['status'] = ''
        if fault in ('swapped_bodies', 'swapped_blocks'):
            blocks = window['rendered_blocks']
            blocks[-1], blocks[-3] = blocks[-3], blocks[-1]
            if fault == 'swapped_bodies':
                window['rendered_text'] = ''.join(block + '\n' for block in blocks)
    restored = copy.deepcopy(installed['upgrade_history'])
    restored['Notices'][0]['Read'] = True
    data['scenarios'][scenario + '_relaunch']['upgrade_history'] = restored
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['recovery_replacement', 'recovery_lower_target'])
@pytest.mark.parametrize('fault', ['archive_digest', 'notes_digest', 'manifest_digest',
    'archive_bytes', 'manifest_bytes', 'notes_bytes', 'missing_archive'])
def test_recovery_identity_requires_actual_variant_package_bytes(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    case = data['scenarios'][scenario]
    if fault == 'archive_digest':
        case['archive_sha256'] = data['target_archive_sha256']
    elif fault == 'notes_digest':
        for name in (scenario, scenario + '_relaunch'):
            data['scenarios'][name]['upgrade_history']['Notices'][-1]['Snapshot']['Sha256'] = target['notes_sha256']
    elif fault == 'manifest_digest':
        case['manifest_sha256'] = target['manifest_sha256']
        for name in (scenario, scenario + '_relaunch'):
            history = data['scenarios'][name]['upgrade_history']
            history['LastSuccess']['ManifestSha256'] = target['manifest_sha256']
            history['Notices'][-1]['Release']['ManifestSha256'] = target['manifest_sha256']
    else:
        key = dict(archive_bytes='archive', manifest_bytes='installed_manifest',
                   notes_bytes='installed_notes', missing_archive='archive')[fault]
        item = tmp_path / case['package_evidence'][key]
        if fault == 'missing_archive':
            item.unlink()
        else:
            item.write_bytes(b'changed material')
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, OSError, zipfile.BadZipFile)):
        J.hot_update(path, base, target, HEAD)


def test_variant_identity_material_can_be_verified_after_download(tmp_path):
    base, target, data = inputs(tmp_path)
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    original = J.hot_update(path, base, target, HEAD)
    relocated = tmp_path.with_name(tmp_path.name + '-downloaded')
    tmp_path.rename(relocated)
    try:
        assert J.hot_update(relocated / path.name, base, target, HEAD) == original
    finally:
        relocated.rename(tmp_path)


@pytest.mark.parametrize('fault', ['digest', 'missing_digest', 'notices', 'extra_notice', 'read', 'mode'])
def test_interrupted_restart_preserves_full_source_history(tmp_path, fault):
    base, target, data = inputs(tmp_path)
    history = data['scenarios']['interrupted_relaunch']['upgrade_history']
    if fault == 'digest':
        history['LastSuccess']['ManifestSha256'] = target['manifest_sha256']
    elif fault == 'missing_digest':
        del history['LastSuccess']['ManifestSha256']
    elif fault == 'notices':
        del history['Notices']
    elif fault == 'extra_notice':
        history['Notices'].append(copy.deepcopy(data['scenarios']['layered']['upgrade_history']['Notices'][0]))
    else:
        history['Notices'][0]['Read' if fault == 'read' else 'CurrentVersionOnly'] = fault == 'read'
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', RECOVERY_CASES)
@pytest.mark.parametrize('fault', ['empty', 'outcome', 'version', 'read_only', 'identity',
    'notices', 'prior_notice', 'installation'])
def test_recovery_cases_require_results_and_preserved_state(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    case = data['scenarios'][scenario]
    if fault == 'empty':
        case.clear()
    elif fault in ('outcome', 'version'):
        case[fault] = 'wrong'
    elif fault == 'read_only':
        case['recovery_notes_read_only_verified'] = not case['recovery_notes_read_only_verified']
    else:
        history = case['upgrade_history']
        if fault == 'identity':
            history['LastSuccess']['ManifestSha256'] = 'f' * 64
        elif fault == 'notices':
            history['Notices'] = []
        elif fault == 'prior_notice':
            history['Notices'][0]['Id'] = 'rewritten'
        else:
            history['LastInstallationId'] = None
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['recovery_same_package_reinstall', 'recovery_replacement', 'recovery_lower_target'])
@pytest.mark.parametrize('fault', ['reused_installation', 'reused_notice', 'read', 'from', 'target', 'release', 'mode'])
def test_reinstallation_requires_a_new_unread_notice_and_actual_interval(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    history = data['scenarios'][scenario]['upgrade_history']
    notice = history['Notices'][-1]
    if fault == 'reused_installation':
        history['LastInstallationId'] = data['scenarios']['relaunch_damaged_runtime']['upgrade_history']['LastInstallationId']
    elif fault == 'reused_notice':
        notice['Id'] = history['Notices'][0]['Id']
    elif fault in ('read', 'mode'):
        notice['Read' if fault == 'read' else 'CurrentVersionOnly'] = True
    elif fault == 'release':
        notice['Release']['ManifestSha256'] = 'f' * 64
    else:
        notice['Snapshot'][fault.capitalize()]['Major'] = 997
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises((ValueError, KeyError)):
        J.hot_update(path, base, target, HEAD)


@pytest.mark.parametrize('scenario', ['reinstall_relaunch_deduplicated',
    'recovery_replacement_relaunch', 'recovery_lower_target_relaunch'])
@pytest.mark.parametrize('fault', ['unread', 'extra_notice', 'snapshot'])
def test_reinstall_restart_only_acknowledges_the_new_notice(tmp_path, scenario, fault):
    base, target, data = inputs(tmp_path)
    notices = data['scenarios'][scenario]['upgrade_history']['Notices']
    if fault == 'unread':
        notices[-1]['Read'] = False
    elif fault == 'extra_notice':
        notices.append(copy.deepcopy(notices[-1]))
    else:
        notices[-1]['Snapshot']['Versions'][0]['Body'] = 'rewritten'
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


@pytest.mark.parametrize('scenario', ['full_only', 'layered', 'layered_fallback', 'legacy_rc48'])
@pytest.mark.parametrize('index', [0, 1, 2])
@pytest.mark.parametrize('fault', ['omitted', 'missing', 'wrong', 'naive', 'invalid', 'non_string'])
def test_notes_dates_must_match_the_verified_package_even_when_all_copies_agree(tmp_path, scenario, index, fault):
    base, target, data = inputs(tmp_path)
    case = data['scenarios'][scenario]
    snapshot = case['upgrade_history']['Notices'][0]['Snapshot']
    original = copy.deepcopy(snapshot)
    note = snapshot['Versions'][index]
    if fault == 'missing':
        del note['Published']
    else:
        note['Published'] = dict(omitted=None, wrong='2000-01-01T00:00:00Z',
            naive='2026-01-02T00:30:00', invalid='bad date', non_string=123)[fault]
    # Keep the saved notice, restart and both window observations mutually consistent.
    for observed in data['scenarios'].values():
        for notice in observed.get('upgrade_history', {}).get('Notices', []):
            if notice['Snapshot'] == original:
                notice['Snapshot'] = copy.deepcopy(snapshot)
        for window in observed.get('notes_windows', {}).values():
            if window['snapshot'] == original:
                window['snapshot'] = copy.deepcopy(snapshot)
                if fault in ('omitted', 'wrong'):
                    window.update(rendered_text=rendered(snapshot), rendered_blocks=rendered_blocks(snapshot))
    path = tmp_path / 'hot.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    if index == 0 and fault == 'omitted':  # The simulated target has no published_at metadata.
        assert len(J.hot_update(path, base, target, HEAD)['scenarios']) == 21
    else:
        with pytest.raises((ValueError, KeyError)):
            J.hot_update(path, base, target, HEAD)


def test_notes_dates_accept_equivalent_utc_instants_and_require_known_target_metadata(tmp_path):
    _, target, data = inputs(tmp_path)
    snapshot = data['scenarios']['full_only']['upgrade_history']['Notices'][0]['Snapshot']
    snapshot['Versions'][1]['Published'] = '2026-01-01T19:30:00-05:00'
    J.verify_notes_content(snapshot, target)
    window = dict(rendered_blocks=rendered_blocks(snapshot), rendered_text=rendered(snapshot),
                  status='部分版本的更新说明暂不可用。')
    J.verify_notes_rendered(window, snapshot)
    assert '2026-01-02' in window['rendered_blocks'][6]
    target['notes']['target']['published_at'] = '2026-02-01T00:00:00Z'
    with pytest.raises(ValueError):
        J.verify_notes_content(snapshot, target)
    snapshot['Versions'][0]['Published'] = '2026-02-01T00:00:00+00:00'
    J.verify_notes_content(snapshot, target)


@pytest.mark.parametrize('fault', [None, 'both_manifests', 'full_manifest', 'delta_manifest', 'notes_head', 'notes_version'])
def test_asset_matrix_binds_package_manifests_and_notes_to_the_receipt_candidate(tmp_path, fault):
    for name in J.ASSET_CASES:
        directory = tmp_path / ('test_zip_update_uses_target_hashes_' + name)
        output = directory / 'output'
        output.mkdir(parents=True)
        png = directory / 'installed-target.png'
        png.write_bytes(b'owned screenshot fixture')
        notes = J.release.notes.json_bytes(dict(target=dict(
            version='998.0.0' if fault == 'notes_version' else '999.0.0',
            head='b' * 40 if fault == 'notes_head' else HEAD)))
        header = b'owned asset manifest'
        payloads = {J.release.notes.NOTES_PATH: notes, 'collector/' + J.MANIFESTS[0]: header}
        manifest = dict(version='999.0.0', head=HEAD,
            update_protocol=J.release.package.UPDATE_PROTOCOL, update_executable=J.release.package.ExecutableName,
            files={key: J.release.notes.sha256(raw) for key, raw in payloads.items()},
            update_shared_paths=[key for key in payloads if J.release.package.shared_update_path(key)],
            game_assets=dict(version=J.release.notes.sha256(header)))
        for layered in (False, True):
            changed = fault == 'both_manifests' or fault == ('delta_manifest' if layered else 'full_manifest')
            candidate = dict(manifest, head='b' * 40) if changed else manifest
            archive_name = J.release.package.archive_name('999.0.0', True)
            if layered:
                archive_name = J.release.package.update_archive_name(archive_name)
            with zipfile.ZipFile(output / archive_name, 'w') as archive:
                archive.writestr('ArkDPS/metadata/release.json', J.release.notes.json_bytes(candidate))
                for key, raw in payloads.items():
                    if not layered or key not in manifest['update_shared_paths']:
                        archive.writestr('ArkDPS/' + key, raw)
        data = dict(scenario=name, source_head=HEAD, reader_exit=0, python_reader_exit=0,
            reused=name == 'same', png_sha256=J.proof(png)['sha256'], asset_version=manifest['game_assets']['version'],
            full_sha256=J.proof(output / J.release.package.archive_name('999.0.0', True))['sha256'],
            update_sha256=J.proof(output / J.release.package.update_archive_name(
                J.release.package.archive_name('999.0.0', True)))['sha256'])
        (directory / 'receipt.json').write_text(json.dumps(data), encoding='utf-8')
    if fault:
        with pytest.raises(ValueError, match='release identity|notes use another candidate'):
            J.asset_cases(tmp_path, HEAD)
    else:
        assert J.asset_cases(tmp_path, HEAD).keys() == J.ASSET_CASES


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
