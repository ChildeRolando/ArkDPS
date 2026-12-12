import hashlib
import json

import pytest

from acceptance.local_runtime import serve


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
