"""Offline checks for the game asset snapshot and its product consumers."""
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from struct import pack
from zlib import compress, crc32

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_share import json_bytes
from boss_catalog import classify_boss
from desktop_bridge import DesktopState, serve
import game_assets
from sample_data import sample
from test_battle_history import record
from test_desktop_native_autochess_projection import four_player_state, saved_native_record
from test_multiplayer_native_context import CID


STAGE = 'Activities/Fixture/level_test_01'
OPERATOR = 'char_002_amiya'


def png_chunk(kind, data):
    return pack('>I', len(data)) + kind + data + pack('>I', crc32(kind + data))


PNG = (b'\x89PNG\r\n\x1a\n'
       + png_chunk(b'IHDR', pack('>IIBBBBB', 1, 1, 8, 6, 0, 0, 0))
       + png_chunk(b'IDAT', compress(b'\0\0\0\0\0'))
       + png_chunk(b'IEND', b''))


def write_snapshot(root, *, previous=False, name='当前阿米娅', cell_size=1, stage_name='当前关卡',
                   stage_code='TS-1'):
    """Create independent paths so a damaged candidate cannot affect fallback."""
    base = 'assets/old' if previous else 'assets/new'
    inputs = {}

    def write(filename, payload):
        relative = f'{base}/{filename}'
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        path.write_bytes(raw)
        inputs[relative] = sha256(raw).hexdigest()
        return relative

    catalogs = dict(
        operator=write('operators.json', {OPERATOR: name, CID: '当前灰喉'}),
        enemy=write('enemies.json', {'enemy_fixture': {'name': '目录敌人', 'code': 'E1'}}),
        device=write('devices.json', dict(schema_version=1, names={'trap_fixture': '目录装置'})),
        summon=write('summons.json', {'token_fixture': '同名单位'}),
        npc=write('npcs.json', {'npc_fixture': '同名单位'}))
    stages = write('stages.json', dict(schema_version=1, stages={
        STAGE: ['test_01', 'ACTIVITY', stage_code, stage_name, '测试区域'],
    }, aliases={'alt_test_01': STAGE}))
    atlas = dict(manifest=write('portraits.json', dict(cell_size=cell_size, columns=1,
                    portraits={OPERATOR: {'index': 0}})),
                 normal=write('normal.png', PNG), muted=write('muted.png', PNG))
    relative = game_assets.MANIFESTS[previous]
    header = dict(schema_version=1, files=inputs, unit_catalogs=catalogs,
                  unit_overrides={}, stage_catalog=stages, atlases=[atlas],
                  coverage={'status': 'unverified', 'expected': None}, sources={})
    content = json.dumps(header).encode()
    (root / relative).write_bytes(content)
    return sha256(content).hexdigest()


@pytest.fixture
def assets_root(tmp_path, monkeypatch):
    root = tmp_path / 'fixture'
    read = game_assets.load_snapshot
    monkeypatch.setattr(game_assets, 'load_snapshot', lambda **kwargs: read(root, **kwargs))
    monkeypatch.delenv('ARKDPS_GAME_ASSET_MANIFESTS', raising=False)
    game_assets.current.cache_clear()
    yield root
    game_assets.current.cache_clear()


def test_snapshot_uses_exact_unit_ids_and_stage_aliases_across_consumers(assets_root, tmp_path):
    from tools.deploy_tracker.char_names import load_char_names
    from tools.enemy_health.enemy_db import load_enemy_db

    version = write_snapshot(assets_root)
    library = game_assets.current()
    assert library.version == version
    assert library.resolve_unit('enemy_fixture').name == '目录敌人'
    assert library.resolve_unit('trap_fixture').name == '目录装置'
    for native_id in ('token_fixture', 'npc_fixture'):
        result = library.resolve_unit(native_id)
        assert (result.native_id, result.name, result.portrait_known) == (native_id, '同名单位', False)
    assert library.portrait_location(OPERATOR) == ('assets/new/portraits.json', 0)
    assert library.resolve_unit(OPERATOR).portrait_known
    assert load_char_names(None)[OPERATOR] == '当前阿米娅'
    assert load_enemy_db()['trap_fixture']['name'] == '目录装置'

    data = record(stage_id='alt_test_01').to_dict()
    archived_rows = data['statistics']['rows']
    archived_rows[OPERATOR] = dict(archived_rows.pop('a'), name='旧阿米娅',
                                   sources=[OPERATOR, 'token_fixture'])
    # The saved label happens to be a known ID. It supplies no identity evidence.
    archived_rows['old-owner'] = dict(archived_rows[OPERATOR], name=OPERATOR, sources=[])
    original = BattleRecord.from_dict(data)
    state = DesktopState(tmp_path / 'runtime')
    state.history.save(original)
    archive = state.history.path_for(original.battle_id)
    before = archive.read_bytes()
    state.refresh_history()
    live = sample()
    live['statistics']['rows'] = deepcopy(archived_rows)
    live['battle_metadata'] = {'stage_id': STAGE}
    live['enemy'] = {'rows': [{'eid': 'enemy_fixture', 'name': '旧敌人', 'hp': 27.0}]}
    state.accept('sample', live)
    snapshot = state.snapshot()
    history = snapshot['history_selected']
    assert snapshot['stage'] == history['stage'] == 'TS-1 当前关卡'
    assert history['stage_raw'] == 'alt_test_01'
    assert '当前阿米娅' in snapshot['history'][0]['search']
    assert '旧阿米娅' not in snapshot['history'][0]['search']
    for view in (snapshot['panels'][0], history['view']):
        unit = view['source'][OPERATOR]
        assert (unit['name'], unit['portrait_id'], unit['sources']) == (
            '当前阿米娅', OPERATOR, [OPERATOR, 'token_fixture'])
        assert view['source']['old-owner']['name'] == OPERATOR
        assert view['source']['old-owner']['portrait_id'] is None
        entry = next(entry for entry in view['entries'] if entry['owner_id'] == OPERATOR)
        assert (entry['name'], entry['portrait_id'], entry['value']) == (
            '当前阿米娅', OPERATOR, archived_rows[OPERATOR]['damage'])
    assert snapshot['enemy']['rows'] == [
        dict(eid='enemy_fixture', name='目录敌人', code='E1', hp=27.0)]
    exported = json.loads(json_bytes(original))
    display = exported.pop('display')
    assert display['units'][OPERATOR] == dict(cid=OPERATOR, name='当前阿米娅', portrait_id=OPERATOR)
    assert display['stage']['catalog_version'] == version
    assert display['stage']['stage_name'] == history['stage']
    assert exported == json.loads(json.dumps(original.to_dict()))
    assert archive.read_bytes() == before


def test_native_multiplayer_history_renders_current_materials_without_changing_owner_or_ledger(
        assets_root, tmp_path):
    archived, path = saved_native_record(tmp_path / 'desktop')
    data = archived.to_dict()
    before = path.read_bytes()
    write_snapshot(assets_root)
    game_assets.current.cache_clear()  # Simulate a desktop restart after the archive was written.
    state = four_player_state(tmp_path / 'desktop')
    history = state.snapshot()['history_selected']
    multiplayer = history['multiplayer']
    owner = next(iter(history['view']['source']))
    current = history['view']['source'][owner]
    assert current['name'] == '当前灰喉' and current['portrait_id'] == CID
    assert current['player_uid'] == '910000003'
    for player in multiplayer['players']:
        entries = player['view']['entries']
        assert len(entries) == 1
        assert entries[0]['name'] == '当前灰喉' and entries[0]['portrait_id'] == CID
        assert entries[0]['owner_id'].startswith(player['player_uid'] + ':')
    assert '当前灰喉' in state.snapshot()['history'][0]['search']
    exported = json.loads(json_bytes(archived))
    assert exported.pop('display')['multiplayer_units'][owner] == {
        'cid': CID, 'name': '当前灰喉', 'portrait_id': CID}
    assert exported == data
    assert path.read_bytes() == before


def test_snapshot_is_pinned_and_incomplete_candidates_fall_back_as_one_version(assets_root, tmp_path):
    old = write_snapshot(assets_root, previous=True, name='旧版本名称')
    first = write_snapshot(assets_root, name='启动名称')
    state = DesktopState(tmp_path / 'runtime')
    request = StringIO('{"id":1,"op":"hello","version":1}\n')
    output = StringIO()
    serve(request, output, state)
    handshake = json.loads(output.getvalue().splitlines()[0])['result']['game_assets']
    assert handshake['version'] == first
    assert handshake['atlases'][0]['manifest'] == 'assets/new/portraits.json'
    assert write_snapshot(assets_root, name='下次启动名称') != first
    assert game_assets.current().version == first
    assert game_assets.current().resolve_unit(OPERATOR).name == '启动名称'
    # A damaged atlas prevents the candidate's otherwise valid names from activating.
    (assets_root / 'assets/new/normal.png').write_bytes(b'incomplete')
    game_assets.current.cache_clear()
    assert game_assets.current().version == old
    assert game_assets.current().resolve_unit(OPERATOR).name == '旧版本名称'
    assert game_assets.current().portrait_location(OPERATOR)[0] == 'assets/old/portraits.json'


@pytest.mark.parametrize('bad_snapshot', ['missing', 'invalid'])
def test_empty_snapshot_keeps_existing_runtime_diagnostics_and_safe_fallbacks(
        assets_root, tmp_path, bad_snapshot):
    if bad_snapshot == 'invalid':
        write_snapshot(assets_root, cell_size=2)
    state_dir = tmp_path / 'runtime'
    state_dir.mkdir()
    (state_dir / 'layout.json').write_text('{', encoding='utf-8')
    state = DesktopState(state_dir)
    saved = record(stage_name='旧保存关卡', stage_id=None)
    state.history.save(saved)
    state.refresh_history()
    live = sample()
    live['battle_metadata'] = {'stage_id': STAGE}
    state.accept('sample', live)
    snapshot = state.snapshot()
    assert not game_assets.current().version
    assert game_assets.current().resolve_unit(OPERATOR).name == OPERATOR
    assert not game_assets.current().resolve_unit(OPERATOR).portrait_known
    assert game_assets.current().portrait_location(OPERATOR) is None
    assert snapshot['stage'] == 'test_01' and snapshot['stage_detail'].endswith('代号 test_01')
    assert snapshot['history_selected']['stage'] == '旧保存关卡'
    warning, = snapshot['warnings']
    assert warning.startswith('布局配置无法读取')
    assert snapshot['history_notice'] == ''
    assert 'observer unavailable' in snapshot['event_text']
    assert classify_boss('enemy_1007_slime') is False
    assert classify_boss('enemy_1506_patrt') is True


@pytest.mark.parametrize('name, valid', [
    ('阿米娅\ud800', False),
    ('阿米娅\udfff', False),
    ('阿米娅\U00020000', True),
], ids=['unpaired-high', 'unpaired-low', 'non-bmp'])
@pytest.mark.parametrize('with_previous', [False, True], ids=['no-previous', 'with-previous'])
def test_asset_names_are_utf8_safe_in_startup_history_and_export(
        assets_root, tmp_path, name, valid, with_previous):
    previous_version = ''
    if with_previous:
        previous_version = write_snapshot(assets_root, previous=True, name='旧版本名称')
    current_version = write_snapshot(assets_root, name=name)
    if valid:
        expected_version, expected_name = current_version, name
        expected_atlases = ['assets/new/portraits.json']
    elif with_previous:
        expected_version, expected_name = previous_version, '旧版本名称'
        expected_atlases = ['assets/old/portraits.json']
    else:
        expected_version, expected_name = '', OPERATOR
        expected_atlases = []

    data = record(stage_id=STAGE).to_dict()
    rows = data['statistics']['rows']
    rows[OPERATOR] = dict(rows.pop('a'), name='旧阿米娅', sources=[OPERATOR])
    archived = BattleRecord.from_dict(data)
    state_dir = tmp_path / 'runtime'
    history = BattleHistory(state_dir / 'history')
    history.save(archived)
    path = history.path_for(archived.battle_id)
    original_bytes = path.read_bytes()

    output = StringIO()
    serve(StringIO('{"id":1,"op":"hello","version":1}\n'), output, DesktopState(state_dir))
    reply = json.loads(output.getvalue())
    assert reply['ok'], reply
    handshake = reply['result']['game_assets']
    assert handshake['version'] == expected_version
    assert [atlas['manifest'] for atlas in handshake['atlases']] == expected_atlases
    state = reply['state']
    unit = state['history_selected']['view']['source'][OPERATOR]
    assert unit['name'] == expected_name
    assert state['warnings'] == [] and state['history_notice'] == ''
    exported = json.loads(json_bytes(archived))
    assert exported.pop('display')['units'][OPERATOR] == {
        'cid': OPERATOR, 'name': expected_name, 'portrait_id': OPERATOR,
    }
    assert exported == archived.to_dict()
    assert path.read_bytes() == original_bytes


@pytest.mark.parametrize('metadata', [{'\ud800': 'key'}, {'value': ['\udfff']}],
                         ids=['object-key', 'nested-array-value'])
def test_snapshot_rejects_unpaired_surrogates_in_manifest_metadata(assets_root, metadata):
    write_snapshot(assets_root)
    path = assets_root / game_assets.MANIFESTS[0]
    manifest = json.loads(path.read_bytes())
    manifest['metadata'] = metadata
    path.write_text(json.dumps(manifest), encoding='utf-8')

    assert game_assets.current().desktop_atlases() == dict(version='', atlases=[])


def test_truncated_png_with_matching_file_digest_is_rejected(assets_root):
    write_snapshot(assets_root)
    path = assets_root / game_assets.MANIFESTS[0]
    manifest = json.loads(path.read_bytes())
    name = manifest['atlases'][0]['normal']
    incomplete = PNG[:-12]
    (assets_root / name).write_bytes(incomplete)
    manifest['files'][name] = sha256(incomplete).hexdigest()
    path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError, match='incomplete or corrupt atlas PNG'):
        game_assets.read_snapshot(assets_root, game_assets.MANIFESTS[0])
    assert not game_assets.current().version


@pytest.mark.parametrize('idat', [
    b'invalid zlib stream',
    compress(b'\0\0\0\0\0')[:-1],
    compress(b'\0\0\0\0'),
    compress(b'\0\0\0\0\0\0'),
    compress(b'\x05\0\0\0\0'),
], ids=['invalid-zlib', 'truncated-zlib', 'short-scanline', 'extra-pixels', 'invalid-filter'])
@pytest.mark.parametrize('with_previous', [False, True], ids=['empty-fallback', 'previous-fallback'])
def test_atlas_with_matching_crc_and_digest_requires_decodable_pixels(
        assets_root, idat, with_previous):
    previous_version = ''
    if with_previous:
        previous_version = write_snapshot(assets_root, previous=True, name='旧版本名称')
    write_snapshot(assets_root, name='损坏快照的名称')
    path = assets_root / game_assets.MANIFESTS[0]
    manifest = json.loads(path.read_bytes())
    name = manifest['atlases'][0]['muted']
    broken = PNG[:33] + png_chunk(b'IDAT', idat) + png_chunk(b'IEND', b'')
    (assets_root / name).write_bytes(broken)
    manifest['files'][name] = sha256(broken).hexdigest()
    path.write_text(json.dumps(manifest), encoding='utf-8')

    snapshot = game_assets.current()
    assert snapshot.version == previous_version
    assert snapshot.resolve_unit(OPERATOR).name == ('旧版本名称' if with_previous else OPERATOR)
    assert snapshot.portrait_location(OPERATOR) == (
        ('assets/old/portraits.json', 0) if with_previous else None
    )
    assert snapshot.resolve_stage(STAGE).known == with_previous


@pytest.mark.parametrize(('role', 'content'), [
    ('manifest', b'NaN'),
    ('manifest', b'Infinity'),
    ('manifest', b'-Infinity'),
    ('normal', b'[1, 1]'),
    ('muted', b'[1, 1]'),
], ids=['nan', 'infinity', 'negative-infinity', 'normal-json', 'muted-json'])
@pytest.mark.parametrize('with_previous', [False, True], ids=['empty-fallback', 'previous-fallback'])
def test_atlas_with_matching_digest_requires_json_index_and_png_images(
        assets_root, role, content, with_previous):
    previous_version = ''
    if with_previous:
        previous_version = write_snapshot(assets_root, previous=True, name='旧版本名称')
    write_snapshot(assets_root, name='损坏快照的名称')
    path = assets_root / game_assets.MANIFESTS[0]
    manifest = json.loads(path.read_bytes())
    atlas = manifest['atlases'][0]
    name = atlas[role]
    if role == 'manifest':
        index = (assets_root / name).read_bytes()
        content = index[:-1] + b', "optional_generation_metric": ' + content + b'}'
    else:
        del manifest['files'][name]
        name = atlas[role] = name.removesuffix('.png') + '.json'
    (assets_root / name).write_bytes(content)
    manifest['files'][name] = sha256(content).hexdigest()
    path.write_text(json.dumps(manifest), encoding='utf-8')

    snapshot = game_assets.current()
    assert snapshot.version == previous_version
    assert snapshot.resolve_unit(OPERATOR).name == ('旧版本名称' if with_previous else OPERATOR)
    assert snapshot.portrait_location(OPERATOR) == (
        ('assets/old/portraits.json', 0) if with_previous else None
    )
    assert snapshot.resolve_stage(STAGE).known == with_previous
    assert [atlas['manifest'] for atlas in snapshot.desktop_atlases()['atlases']] == (
        ['assets/old/portraits.json'] if with_previous else []
    )


@pytest.mark.parametrize('depth', [64, 65])
@pytest.mark.parametrize('with_previous', [False, True], ids=['no-previous', 'with-previous'])
def test_atlas_index_depth_matches_wpf(assets_root, depth, with_previous):
    previous_version = ''
    if with_previous:
        previous_version = write_snapshot(assets_root, previous=True, name='旧版本名称',
                                          stage_name='旧版本关卡')
    write_snapshot(assets_root)
    path = assets_root / game_assets.MANIFESTS[0]
    manifest = json.loads(path.read_bytes())
    atlas, = manifest['atlases']
    name = atlas['manifest']
    index_path = assets_root / name
    index = json.loads(index_path.read_bytes())
    metadata = 0
    for level in range(depth - 1):  # The index object is the first level.
        metadata = {'item': metadata} if level % 2 else [metadata]
    index['metadata'] = metadata
    raw_index = json.dumps(index).encode()
    index_path.write_bytes(raw_index)
    manifest['files'][name] = sha256(raw_index).hexdigest()
    raw_manifest = json.dumps(manifest).encode()
    path.write_bytes(raw_manifest)

    snapshot = game_assets.current()
    if depth == 64:
        assert snapshot.desktop_atlases() == dict(version=sha256(raw_manifest).hexdigest(), atlases=[atlas])
        assert snapshot.resolve_unit(OPERATOR).name == '当前阿米娅'
        assert snapshot.resolve_stage(STAGE).name == '当前关卡'
        assert snapshot.portrait_location(OPERATOR) == (name, 0)
    elif with_previous:
        assert snapshot.version == previous_version
        assert snapshot.resolve_unit(OPERATOR).name == '旧版本名称'
        assert snapshot.resolve_stage(STAGE).name == '旧版本关卡'
        assert snapshot.portrait_location(OPERATOR) == ('assets/old/portraits.json', 0)
        assert snapshot.desktop_atlases()['atlases'][0]['manifest'] == 'assets/old/portraits.json'
    else:
        assert snapshot.desktop_atlases() == dict(version='', atlases=[])
        assert snapshot.resolve_unit(OPERATOR).name == OPERATOR
        assert snapshot.resolve_stage(STAGE).label == 'test_01'
        assert snapshot.portrait_location(OPERATOR) is None


def test_png_scanlines_accept_valid_interlaced_and_split_image_data():
    # A 3x3 RGBA image has six nonempty scanlines across its Adam7 passes.
    header = png_chunk(b'IHDR', pack('>IIBBBBB', 3, 3, 8, 6, 0, 0, 1))
    scanlines = b''.join(bytes([filter_type]) + bytes(size) for filter_type, size in (
        (0, 4), (1, 4), (2, 8), (3, 4), (4, 4), (0, 12)
    ))
    compressed = compress(scanlines)
    data = png_chunk(b'IDAT', compressed[:3]) + png_chunk(b'IDAT', compressed[3:])
    assert game_assets._png_size(PNG[:8] + header + data + png_chunk(b'IEND', b'')) == (3, 3)
