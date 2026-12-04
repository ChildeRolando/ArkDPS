import hashlib
import json
import os
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows client inventory and copy')
LOCAL_RUNTIME = Path(__file__).resolve().parents[1] / 'acceptance' / 'local_runtime'


def test_release_pdb_is_required_and_can_be_copied_and_read_back(tmp_path, monkeypatch):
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
