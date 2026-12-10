import hashlib
import json
import os
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows client inventory and copy')
LOCAL_RUNTIME = Path(__file__).resolve().parents[1] / 'acceptance' / 'local_runtime'


@pytest.fixture
def distribution_configs(monkeypatch):
    monkeypatch.syspath_prepend(str(LOCAL_RUNTIME))
    import plan_client

    files = {name.as_posix(): f'fixture: {name.as_posix()}'.encode()
             for name in plan_client.REQUIRED_DISTRIBUTION_CONFIGS}
    monkeypatch.setattr(plan_client, 'REQUIRED_DISTRIBUTION_CONFIGS', {
        Path(name): {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in files.items()
    })
    return files


def test_release_pdb_is_required_and_can_be_copied_and_read_back(tmp_path, monkeypatch, distribution_configs):
    monkeypatch.syspath_prepend(str(LOCAL_RUNTIME))
    import plan_client
    from native_pc import probe_native_pc
    from probe_client import transfer

    # Keep the real filesystem inventory, manifests and copy path. Synthetic files
    # stand in for the pinned executables without asking Windows to open an image.
    build = {'known_build': True, 'source_build': plan_client.WINDOWS_X64_BUILD}
    monkeypatch.setattr(probe_native_pc, 'verify_build', lambda root: (build, None))
    monkeypatch.setattr(plan_client, 'read_app_id', lambda executable: {})
    monkeypatch.setattr(plan_client, 'execution_level', lambda executable: {})

    source = tmp_path / 'source'
    target = tmp_path / 'copy'
    release = {
        'Arknights.exe': b'client fixture',
        'UnityPlayer.pdb': b'Unity release symbols',
        (plan_client.BASE / plan_client.MANIFEST).as_posix():
            json.dumps({'versionId': 'fixture-base'}).encode(),
        (plan_client.UPDATE / plan_client.MANIFEST).as_posix():
            json.dumps({'versionId': plan_client.UPDATE_VERSION}).encode(),
        **distribution_configs,
    }
    state = {
        'ELD_Arknights.db': b'fixture account data',
        'Launcher_tmp/download.part': b'download cache',
        'SDKLogs/session.log': b'log',
        'SDKLogs/session.pdb': b'local SDK state with a symbol extension',
    }
    pdb = 'UnityPlayer.pdb'
    for name, contents in (release | state).items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        if name in release and name != pdb:
            copied = target / name
            copied.parent.mkdir(parents=True, exist_ok=True)
            transfer(path, copied)

    report = plan_client.snapshot(source, [target], target, include_files=True)
    assert dict(report['payload_files']) == {path: len(data) for path, data in release.items()}
    payload_bytes = sum(map(len, release.values()))
    assert report['staging_payload_budget'] == {'files': len(release), 'bytes': payload_bytes}
    assert report['target']['recommended_minimum_free_bytes'] == payload_bytes + plan_client.RUN_RESERVE
    assert report['groups']['excluded_state']['files'] == len(state)
    missing = report['existing_test_copies'][0]
    assert missing['missing_paths'] == [pdb]
    assert missing['missing'] == {'files': 1, 'bytes': len(release[pdb])}
    assert missing['missing_by_group']['bundled_dependencies'] == missing['missing']

    # Freeze the SHA-256 of the missing entry selected by the inventory, then read
    # the bytes back from the independent destination after the real copy.
    frozen = hashlib.sha256((source / pdb).read_bytes()).hexdigest()
    assert transfer(source / pdb, target / pdb) == frozen
    assert hashlib.sha256((target / pdb).read_bytes()).hexdigest() == frozen
    complete = plan_client.snapshot(source, [target], target, include_files=True)['existing_test_copies'][0]
    assert complete['missing_paths'] == []
    assert complete['missing'] == complete['size_mismatch'] == {'files': 0, 'bytes': 0}


@pytest.fixture
def launcher_payload(tmp_path, monkeypatch, distribution_configs):
    monkeypatch.syspath_prepend(str(LOCAL_RUNTIME))
    import plan_client
    from native_pc import probe_native_pc

    source = tmp_path / 'source'
    core = {
        'Arknights.exe': b'fixture client',
        'GameAssembly.dll': b'fixture assembly',
        'Arknights_Data/il2cpp_data/Metadata/global-metadata.dat': b'fixture metadata',
    }
    install = {'config.ini': b'opaque fixture config', 'game_files': b'fixture index',
               'verify_files': b'fixture checksums'}
    release = {
        **core,
        **install,
        **distribution_configs,
        'UnityPlayer.pdb': b'fixture symbols',
        (plan_client.BASE / plan_client.MANIFEST).as_posix(): json.dumps({'versionId': 'fixture-base'}).encode(),
        (plan_client.UPDATE / plan_client.MANIFEST).as_posix():
            json.dumps({'versionId': plan_client.UPDATE_VERSION}).encode(),
    }
    for name, contents in {**release, 'sdkdata/session.bin': b'fixture private SDK state',
                           'U8Data/config/session.bin': b'fixture private login session',
                           'Launcher_tmp/download.part': b'fixture cache'}.items():
        file = source / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(contents)

    def hash_bytes(contents):
        return hashlib.sha256(contents).hexdigest()

    hashes = {name: hash_bytes(contents) for name, contents in core.items()}

    def verify_build(root):
        observed = {name: hash_bytes((root / name).read_bytes()) for name in core if (root / name).is_file()}
        return {'known_build': observed == hashes, 'source_build': plan_client.WINDOWS_X64_BUILD,
                'files': [{'file': name, 'sha256': digest} for name, digest in observed.items()]}, None

    monkeypatch.setattr(probe_native_pc, 'verify_build', verify_build)
    monkeypatch.setattr(plan_client, 'read_app_id', lambda _: {})
    monkeypatch.setattr(plan_client, 'execution_level', lambda _: {})
    import stage_client
    monkeypatch.setattr(stage_client, 'RUN_RESERVE', 0)

    evidence = {
        'source_root': str(source),
        'launcher_config_entry_md5_matches_source_and_copy': True,
        'evidence': {'original_config_parse_time_local': '2026-12-04 15:58:23.894',
                     'source_config_launch_version': '80.0.0', 'source_config_entry': 'Arknights.exe'},
        'build_checks': {name: {'source_sha256': digest, 'copy_sha256': digest} for name, digest in hashes.items()},
        'created_files': [{'name': name, 'bytes': len(contents), 'sha256': hash_bytes(contents), 'readback_matched': True}
                          for name, contents in install.items()],
    }
    proof = tmp_path / 'launcher-repair.json'
    proof.write_text(json.dumps(evidence), encoding='utf-8')
    return source, release, install, proof


def test_launcher_mode_rejects_historical_held_files_and_copies_exact_plan(tmp_path, launcher_payload):
    import plan_client
    import stage_client

    source, release, install, proof = launcher_payload
    target = tmp_path / 'game'
    plan = plan_client.snapshot(source, [], target, include_files=True, launcher_install_evidence=proof)
    frozen = stage_client.freeze(source, proof)
    assert dict(plan['payload_files']) == {row['path']: row['bytes'] for row in frozen['files']}
    assert dict(plan['payload_files']) == {name: len(contents) for name, contents in release.items()}

    # The old copy stage could complete with all three planned names held aside.
    held = {**frozen, 'files': [row for row in frozen['files'] if row['path'] not in install],
            'held_metadata': sorted(install)}
    with pytest.raises(ValueError, match=r'missing=\[.config.ini., .game_files., .verify_files.\]'):
        stage_client.stage(source, target, held, proof)
    assert not target.exists()

    receipt = stage_client.stage(source, target, frozen, proof)
    assert receipt['planned_payload_complete'] and receipt['copied_files'] == len(release)
    assert not receipt['launcher_recognition_verified'] and not receipt['runtime_ready']
    assert {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob('*') if path.is_file()} == release
    assert stage_client.stage(source, target, frozen, proof)['already_verified_files'] == len(release)
    checked = plan_client.snapshot(source, [target], target, include_files=True, launcher_install_evidence=proof)
    assert checked['existing_test_copies'][0]['launcher_precheck_passed']
    assert not checked['launcher_recognition_verified']


def test_launcher_precheck_requires_metadata_and_hash_readback(tmp_path, launcher_payload):
    import plan_client
    import stage_client

    source, _, install, proof = launcher_payload
    target = tmp_path / 'game'
    direct = stage_client.freeze(source)
    assert not install.keys() & {row['path'] for row in direct['files']}
    stage_client.stage(source, target, direct)
    planned = plan_client.snapshot(source, [target], target, include_files=True, launcher_install_evidence=proof)
    copy = planned['existing_test_copies'][0]
    assert copy['build_matches'] and not copy['launcher_precheck_passed']
    assert copy['missing_paths'] == sorted(install)

    frozen = stage_client.freeze(source, proof)
    stage_client.stage(source, target, frozen, proof)
    changed = b'!' * len(install['config.ini'])
    (target / 'config.ini').write_bytes(changed)
    planned = plan_client.snapshot(source, [target], target, include_files=True, launcher_install_evidence=proof)
    copy = planned['existing_test_copies'][0]
    assert not copy['launcher_precheck_passed'] and copy['launcher_metadata_hash_mismatch_paths'] == ['config.ini']
    with pytest.raises(ValueError, match='Existing target differs.*config.ini'):
        stage_client.stage(source, target, frozen, proof)
    assert (target / 'config.ini').read_bytes() == changed

    stale = json.loads(proof.read_text(encoding='utf-8'))
    stale['build_checks']['GameAssembly.dll']['source_sha256'] = '0' * 64
    stale_proof = tmp_path / 'stale.json'
    stale_proof.write_text(json.dumps(stale), encoding='utf-8')
    with pytest.raises(ValueError, match='Launcher evidence build mismatch: GameAssembly.dll'):
        stage_client.freeze(source, stale_proof)

    (source / 'config.ini').write_bytes(changed)
    with pytest.raises(ValueError, match='does not match verified bytes: config.ini'):
        stage_client.freeze(source, proof)
    (source / 'config.ini').unlink()
    with pytest.raises(ValueError, match='Launcher install metadata missing: config.ini'):
        stage_client.freeze(source, proof)


def test_directory_exclusions_preserve_only_verified_distribution_configs(tmp_path, launcher_payload):
    import plan_client
    import stage_client

    source, release, _, _ = launcher_payload
    target = tmp_path / 'game'
    required = {
        'U8Data/config/config.gryph', 'U8Data/config/config.bin', 'U8Data/config/u8ExtraConfig.bin',
        'sdkdata/sdk_hgsdk_config.gryph', 'sdkdata/sdk_hgsdk_config.bin',
    }
    state = {'sdkdata/session.bin', 'U8Data/config/session.bin'}
    plan = plan_client.snapshot(source, [], target, include_files=True)
    frozen = stage_client.freeze(source)
    names = {row['path'] for row in frozen['files']}
    assert required <= names == dict(plan['payload_files']).keys()
    assert not (state & names)
    assert plan['groups']['required_distribution_config']['files'] == 5

    # The historical directory filter removed the five legitimate files along with account/session files.
    held = {**frozen, 'files': [row for row in frozen['files'] if row['path'] not in required]}
    with pytest.raises(ValueError, match='Frozen manifest differs from the planned payload'):
        stage_client.stage(source, target, held)
    assert not target.exists()
    stage_client.stage(source, target, frozen)
    assert all((target / name).read_bytes() == release[name] for name in required)
    assert all(not (target / name).exists() for name in state)

    name = 'U8Data/config/config.bin'
    changed = b'!' * len(release[name])
    (target / name).write_bytes(changed)
    checked = plan_client.snapshot(source, [target], target, include_files=True)['existing_test_copies'][0]
    assert checked['build_matches'] and checked['invalid_required_distribution_configs'] == [name]
    with pytest.raises(ValueError, match='Existing target differs.*U8Data/config/config.bin'):
        stage_client.stage(source, target, frozen)
    assert (target / name).read_bytes() == changed

    (source / name).write_bytes(changed)
    with pytest.raises(ValueError, match='Required distribution config differs.*U8Data/config/config.bin'):
        stage_client.freeze(source)
    (source / name).unlink()
    with pytest.raises(ValueError, match='Required distribution config missing: U8Data/config/config.bin'):
        stage_client.freeze(source)
