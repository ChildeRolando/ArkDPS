import hashlib
import json

import pytest

from acceptance.local_runtime import serve


def test_manifest_only_does_not_change_default_resources(tmp_path, monkeypatch):
    path = tmp_path / 'hot_update_list.json'
    path.write_text('{"versionId":"fixture-2"}', encoding='utf-8')
    with pytest.raises(ValueError, match='Unknown or inconsistent'):
        serve.select_manifest(path)
    digest = serve.sha256(path)
    monkeypatch.setitem(serve.WINDOWS_MANIFEST_VERSIONS, digest, 'fixture-1')
    with pytest.raises(ValueError, match='Unknown or inconsistent'):
        serve.select_manifest(path)
    monkeypatch.setitem(serve.WINDOWS_MANIFEST_VERSIONS, digest, 'fixture-2')
    assert serve.select_manifest(path) == ('fixture-2', digest)
    assert serve.select_manifest(None) == (serve.WINDOWS_ASSETS, serve.WINDOWS_ASSETS_MANIFEST_SHA)
    path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError, match='Unknown or inconsistent'):
        serve.select_manifest(path)


def test_manifest_only_cannot_mix_with_index(tmp_path):
    with pytest.raises(ValueError, match='mutually exclusive'):
        serve.run(None, None, tmp_path / 'manifest', tmp_path / 'out', resource_index=tmp_path / 'index')
    assert not (tmp_path / 'out').exists()


@pytest.fixture
def overlay(tmp_path, monkeypatch):
    client = tmp_path / 'game'
    rows = []
    for name, data in (
        ('hot_update_list.json', b'fixed manifest'),
        ('activity/ui/[uc]sample.ab', b'frozen bundle'),
        ('unrelated/[uc]sample.ab', b'other bundle'),
    ):
        relative = serve.WINDOWS_OVERLAY / name
        path = client.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        rows.append({'path': relative.as_posix(), 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    index = tmp_path / 'staged-overlay.sha256.json'
    index.write_text(json.dumps(rows), encoding='utf-8')
    monkeypatch.setattr(serve, 'WINDOWS_OVERLAY_INDEX_SHA', serve.sha256(index))
    monkeypatch.setattr(serve, 'WINDOWS_ASSETS_MANIFEST_SHA', rows[0]['sha256'])
    return client, index, tmp_path / 'server' / 'assets' / serve.WINDOWS_ASSETS / 'direct'


def test_stages_bundle_bytes_at_distinct_server_routes(overlay):
    _, _, destination = overlay
    staged = serve.stage_windows_overlay(*overlay)

    assert staged['files'] == 3
    assert (destination / 'hot_update_list.json').read_bytes() == b'fixed manifest'
    assert (destination / 'activity_ui_[uc]sample.ab').read_bytes() == b'frozen bundle'
    assert (destination / 'unrelated_[uc]sample.ab').read_bytes() == b'other bundle'
    assert serve.sha256(destination / staged['probe']['name']) == staged['probe']['sha256']


def test_rejects_changed_index(overlay):
    _, index, destination = overlay
    index.write_bytes(index.read_bytes() + b' ')

    with pytest.raises(ValueError, match='overlay index checksum mismatch'):
        serve.stage_windows_overlay(*overlay)
    assert not destination.exists()


def test_rejects_same_size_resource_with_different_bytes(overlay):
    client, _, _ = overlay
    path = client.joinpath(*serve.WINDOWS_OVERLAY.parts, 'activity', 'ui', '[uc]sample.ab')
    path.write_bytes(b'altered bytes')

    with pytest.raises(ValueError, match='Checksum mismatch for activity_ui_'):
        serve.stage_windows_overlay(*overlay)


def test_rejects_flat_route_collision(overlay, monkeypatch):
    _, index, destination = overlay
    rows = json.loads(index.read_bytes())
    rows.append({**rows[1], 'path': (serve.WINDOWS_OVERLAY / 'activity_ui_[uc]sample.ab').as_posix()})
    index.write_text(json.dumps(rows), encoding='utf-8')
    monkeypatch.setattr(serve, 'WINDOWS_OVERLAY_INDEX_SHA', serve.sha256(index))

    with pytest.raises(ValueError, match='duplicate Windows resource route'):
        serve.stage_windows_overlay(*overlay)
    assert not destination.exists()
