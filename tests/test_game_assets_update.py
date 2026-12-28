"""Locked source, candidate validation and T01 consumer acceptance."""
from dataclasses import replace
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import sys

import pytest
from PIL import Image

from battle_history import BattleRecord
from battle_share import json_bytes
from desktop_bridge import DesktopState, serve
import game_assets
import game_assets_update
from game_assets_update import update_game_assets
from sample_data import sample
from test_battle_history import record
from test_game_assets import OPERATOR, PNG, STAGE, assets_root, write_snapshot


TARGET = {'version': 'fixture-2', 'channel': 'CN'}
NPC = 'npc_fixture'
SUMMON = 'token_fixture'
ENEMY = 'enemy_fixture'
DEVICE = 'trap_fixture'
MANIFEST = game_assets.MANIFESTS[0]


def lock(root, name, kind, data, **fields):
    path = root / name
    raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode('utf-8')
    path.write_bytes(raw)
    return dict(name=name, kind=kind, provider='offline-fixture', path=name, revision='fixture-v2',
                sha256=sha256(raw).hexdigest(), rights='test fixture', local_path=path, **fields)


def test_operator_names_include_alternate_professions_without_other_units(tmp_path):
    medic = 'char_1037_amiya3'
    sources = [
        lock(tmp_path, 'main', 'operator_names', {
            OPERATOR: {'name': '阿米娅', 'description': '<tag>术师</>'},
            SUMMON: {'name': '召唤物'}, DEVICE: {'name': '装置'}}),
        lock(tmp_path, 'patch', 'operator_names', {
            'patchInfos': {OPERATOR: {}},
            'patchChars': {medic: {'name': '阿米娅', 'profession': 'MEDIC'}}}),
    ]
    root = tmp_path / 'candidate'
    update_game_assets(TARGET, sources, root)
    library = game_assets.read_snapshot(root, MANIFEST)
    assert library.unit_names() == {OPERATOR: '阿米娅', medic: '阿米娅'}
    assert library.resolve_unit(OPERATOR).description == ''


def stage(name, *, raw=STAGE, key='fixture_01'):
    entry = dict(levelId=raw, name=name, code='FX-1', stageType='ACTIVITY', zoneId='z')
    return {'stages': {key: entry, key + '#f#': dict(entry, name='难度别名')}}


def warnings(result):
    return {(item['code'], item['id']): item for item in result['warnings']}


def test_locked_fixed_inputs_reach_live_history_and_export(tmp_path, assets_root):
    sources = [
        lock(tmp_path, 'characters', 'characters', {
            OPERATOR: {'name': '干员'}, DEVICE: {'name': '装置'}, SUMMON: {'name': '同名单位'}}),
        lock(tmp_path, 'npc', 'units', {NPC: {'name': '同名单位'}}, category='npc'),
        lock(tmp_path, 'enemy', 'enemies', {'enemyData': {
            ENEMY: {'name': '敌人', 'enemyIndex': 'E-1', 'enemyLevel': 'BOSS'}}}),
        lock(tmp_path, 'stage', 'stages', stage('新关卡')),
        lock(tmp_path, 'zones', 'zones', {'zones': {'z': {'zoneNameFirst': '新区域'}}}),
    ]
    units = dict(operator=OPERATOR, summon=SUMMON, npc=NPC, enemy=ENEMY, device=DEVICE)
    for category, native_id in units.items():
        sources.append(lock(tmp_path, f'{native_id}.png', 'portrait', PNG, category=category, id=native_id))
    expected = dict(stage=[STAGE, 'fixture_01#f#'], **{key: [value] for key, value in units.items()})
    candidate, replay = assets_root, tmp_path / 'replay'
    result = update_game_assets(TARGET, sources, candidate, expected=expected)
    assert result['status'] == 'updated', result['error']
    assert result['coverage']['status'] == 'verified'
    assert not result['warnings']
    assert result['manifest_sha256'] == sha256((candidate / MANIFEST).read_bytes()).hexdigest()
    same = update_game_assets(TARGET, list(reversed(sources)), replay, expected=expected)
    assert same['version'] == result['version']
    assert {p.relative_to(candidate): p.read_bytes() for p in candidate.rglob('*') if p.is_file()} == {
        p.relative_to(replay): p.read_bytes() for p in replay.rglob('*') if p.is_file()}
    unchanged = update_game_assets(TARGET, sources, tmp_path / 'unchanged', previous_root=candidate,
                                   expected=expected)
    assert unchanged['status'] == 'unchanged', unchanged['error']

    library = game_assets.current()
    assert library.resolve_unit(ENEMY).code == 'E-1'
    assert library.resolve_unit(DEVICE).name == '装置'
    assert library.portrait_location(SUMMON) != library.portrait_location(NPC)
    atlas, = library.desktop_atlases()['atlases']
    with Image.open(candidate / atlas['normal']) as image:
        assert image.size == (768, 48)
    assert library.resolve_stage('fixture_01#f#').zone == '新区域'

    data = record(stage_id='fixture_01#f#').to_dict()
    rows = data['statistics']['rows']
    saved = rows.pop('a')
    for native_id in (NPC, SUMMON):
        rows[native_id] = dict(saved, name='旧名称')
    original = BattleRecord.from_dict(data)
    state = DesktopState(tmp_path / 'runtime')
    state.history.save(original)
    archive = state.history.path_for(original.battle_id)
    before = archive.read_bytes()
    state.refresh_history()
    live = sample()
    live['statistics']['rows'] = rows
    live['battle_metadata'] = {'stage_id': STAGE}
    state.accept('sample', live)
    view = state.snapshot()
    assert view['stage'] == view['history_selected']['stage'] == 'FX-1 新关卡'
    assert view['warnings'] == [] and view['history_notice'] == ''
    for native_id in (NPC, SUMMON):
        live_row = view['panels'][0]['source'][native_id]
        assert (live_row['name'], live_row['portrait_id']) == ('同名单位', native_id)
        entry = next(item for item in view['panels'][0]['entries'] if item['owner_id'] == native_id)
        assert entry['value'] == saved['damage']
    exported = json.loads(json_bytes(original))
    display = exported.pop('display')
    assert display['stage']['catalog_version'] == result['version']
    assert set(display['units']) == {SUMMON, NPC}
    assert exported == data
    assert archive.read_bytes() == before
    response = StringIO()
    serve(StringIO('{"id":1,"op":"hello","version":1}\n'), response, state)
    hello = json.loads(response.getvalue().splitlines()[0])['result']['game_assets']
    assert hello == {'version': result['version'], 'atlases': [atlas]}


def test_conflicts_retained_rows_and_partial_coverage(tmp_path):
    old = tmp_path / 'old'
    old_version = write_snapshot(old)
    first = lock(tmp_path, 'first', 'characters', {
        OPERATOR: {'name': '上游一'}, SUMMON: {'name': '上游召唤物'},
        'npc_unclear': {'name': '无旧记录一'}, 'npc_nameless': {'name': None}})
    second = lock(tmp_path, 'second', 'characters', {
        OPERATOR: {'name': '上游二'}, 'npc_unclear': {'name': '无旧记录二'}})
    broken = lock(tmp_path, 'broken.png', 'portrait', PNG, category='operator', id=OPERATOR)
    broken['local_path'].write_bytes(b'different bytes')
    stages = lock(tmp_path, 'stages', 'stages', stage('普通阶段', key='first'))
    conflicting_stages = lock(tmp_path, 'conflicting-stages', 'stages',
                              stage('冲突阶段', key='second'))
    result = update_game_assets(TARGET, [first, second, broken, stages, conflicting_stages],
                                tmp_path / 'candidate', previous_root=old,
                                expected={'operator': [OPERATOR], 'stage': [STAGE, 'missing']})
    assert result['status'] == 'degraded', result['error']
    assert result['asset_status'] == 'degraded'
    assert result['fallback']['version'] == old_version
    assert result['coverage']['status'] == 'unverified'
    assert result['coverage']['categories']['operator']['conflicts'] == [OPERATOR]
    assert result['coverage']['categories']['enemy']['expected'] is None
    assert result['coverage']['categories']['stage']['missing'] == ['missing']
    report = warnings(result)
    assert report['conflict', OPERATOR]['fallback'] == 'previous_name'
    assert report['source_unverified', OPERATOR]['fallback'] == 'previous_portrait'
    assert report['conflict', 'npc_unclear']['fallback'] == 'native_id'
    assert report['missing_name', 'npc_nameless']['age'] == 'new'
    assert report['missing_portrait', SUMMON]['age'] == 'existing'
    assert report['conflict', STAGE]['fallback'] == 'previous_stage'
    library = game_assets.load_snapshot(tmp_path / 'candidate')
    assert library.resolve_unit(OPERATOR).name == '当前阿米娅'
    assert library.resolve_unit(OPERATOR).portrait_known
    assert library.resolve_unit(ENEMY).name == '目录敌人'
    assert library.resolve_unit(SUMMON).name == '上游召唤物'
    assert library.resolve_unit('npc_unclear').name == 'npc_unclear'
    assert library.resolve_stage(STAGE).name == '当前关卡'
    assert library.resolve_stage('first').name == ''
    assert game_assets.load_snapshot(old).version == old_version


@pytest.mark.parametrize('changed', ['display_version', 'resource_revision', 'source', 'content', 'coverage'])
def test_asset_status_distinguishes_display_version_from_resource_evidence(tmp_path, changed):
    target = dict(version='2.8.01', resource_revision='res-1', channel='CN')
    sources = [lock(tmp_path, 'npc', 'units', {NPC: 'Owned NPC'}, category='npc'),
               lock(tmp_path, 'portrait.png', 'portrait', PNG, category='npc', id=NPC)]
    expected = {category: [NPC] if category == 'npc' else []
                for category in ('operator', 'summon', 'enemy', 'device', 'npc', 'stage')}
    old = tmp_path / 'old'
    first = update_game_assets(target, sources, old, expected=expected)
    assert first['status'] == first['asset_status'] == 'updated'
    target['version'] = '2.8.02'
    if changed == 'resource_revision':
        target['resource_revision'] = 'res-2'
    elif changed == 'source':
        sources[0]['revision'] = 'fixture-v3'
    elif changed == 'content':
        sources[0] = lock(tmp_path, 'npc', 'units', {NPC: 'Updated NPC'}, category='npc')
    elif changed == 'coverage':
        expected['npc'] = []
    candidate = tmp_path / 'candidate'
    second = update_game_assets(target, sources, candidate, previous_root=old, expected=expected)
    assert second['status'] == 'updated'
    assert second['asset_status'] == ('unchanged' if changed == 'display_version' else 'updated')
    assert second['manifest_sha256'] != first['manifest_sha256']
    assert second['manifest_sha256'] == sha256((candidate / MANIFEST).read_bytes()).hexdigest()
    assert second['coverage']['status'] == 'verified'
    assert not second['warnings']
    assert json.loads((candidate / MANIFEST).read_bytes())['target'] == target
    assert json.loads((candidate / 'update-report.json').read_bytes())['asset_status'] == second['asset_status']
    if changed in ('display_version', 'resource_revision', 'coverage'):
        assert all(not entries for group in second['differences'].values() for entries in group.values())
    if changed == 'display_version':
        before = json.loads((old / MANIFEST).read_bytes())
        after = json.loads((candidate / MANIFEST).read_bytes())
        assert before['verification']['target_sha256'] != after['verification']['target_sha256']
        assert before['verification']['fields'] == after['verification']['fields']
        before['target']['version'] = target['version']
        before['verification']['target_sha256'] = after['verification']['target_sha256']
        assert before == after


def test_reviewed_revision_overrides_priority_and_survives_later_omission(tmp_path):
    name = lock(tmp_path, 'names', 'characters', {OPERATOR: '上游'}, priority=10)
    lower = lock(tmp_path, 'other', 'characters', {OPERATOR: '低优先级'})
    accepted = BytesIO()
    Image.new('RGBA', (1, 1), (255, 0, 0, 255)).save(accepted, format='PNG')
    portraits = [
        lock(tmp_path, 'upstream.png', 'portrait', PNG, category='operator', id=OPERATOR, priority=10),
        lock(tmp_path, 'reviewed.png', 'portrait', accepted.getvalue(), category='operator', id=OPERATOR),
    ]
    review = dict(version='review-1', edits=[
        dict(id=OPERATOR, category='operator', name='审核名称', basis='source reference',
             portrait='reviewed.png', reviewed_by='fixture reviewer'),
        dict(id=STAGE, category='stage', name='审核关卡', basis='level proof',
             reviewed_by='fixture reviewer'),
        dict(id='reviewed_alias', category='stage', alias_of=STAGE, basis='alias proof',
             reviewed_by='fixture reviewer'),
    ])
    first = tmp_path / 'first'
    result = update_game_assets(TARGET, [name, lower, *portraits], first, revisions=review)
    assert result['status'] == 'degraded', result['error']
    assert not any(w['code'] == 'conflict' for w in result['warnings'])
    assert any(item.get('basis') == 'source reference' and item['revision'] == 'review-1'
               for item in result['sources'].values())
    initial = game_assets.load_snapshot(first)
    assert initial.resolve_stage('reviewed_alias').name == '审核关卡'
    atlas, = initial.desktop_atlases()['atlases']
    with Image.open(first / atlas['normal']) as image:
        assert image.getpixel((0, 0)) == (255, 0, 0, 255)
    carried = tmp_path / 'carried'
    again = update_game_assets(TARGET, [name], carried, previous_root=first)
    assert again['status'] == 'degraded', again['error']
    replay = game_assets.load_snapshot(carried)
    assert replay.resolve_unit(OPERATOR).name == '审核名称'
    assert replay.resolve_unit(OPERATOR).portrait_known
    assert (carried / atlas['normal']).read_bytes() == (first / atlas['normal']).read_bytes()


@pytest.mark.parametrize('stage_name, stage_code', [('当前关卡', 'TS-1'), ('', 'OLD-42'), ('当前关卡', '')])
def test_reviewed_alias_can_reuse_retained_stage_without_confirming_coverage(tmp_path, stage_name, stage_code):
    old = tmp_path / 'old'
    old_version = write_snapshot(old, stage_name=stage_name, stage_code=stage_code)
    alias = 'reviewed_alias'
    review = dict(version='review-1', edits=[
        dict(id=alias, category='stage', alias_of=STAGE, basis='alias proof',
             reviewed_by='fixture reviewer'),
    ])
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [], candidate, previous_root=old, revisions=review,
                                expected={'stage': [STAGE, alias]})
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.load_snapshot(candidate)
    assert snapshot.resolve_stage(STAGE).label == ' '.join(filter(None, [stage_code, stage_name]))
    assert snapshot.resolve_stage(alias).label == snapshot.resolve_stage(STAGE).label
    assert snapshot.resolve_stage(alias).known
    coverage = result['coverage']['categories']['stage']
    assert coverage['matched'] == [] and coverage['missing'] == sorted([STAGE, alias])
    assert warnings(result)['unverified_target', alias]['fallback'] == 'previous_stage'
    if stage_name:
        assert ('missing_name', alias) not in warnings(result)
    else:
        diagnostic = warnings(result)['missing_name', alias]
        assert (diagnostic['field'], diagnostic['fallback'], diagnostic['age']) == (
            'alias', 'short_code', 'new')
    assert game_assets.load_snapshot(old).version == old_version


@pytest.mark.parametrize('repeat_alias', [False, True])
def test_retained_reviewed_alias_wins_over_upstream_native_stage(tmp_path, repeat_alias):
    alias = 'event_retained_alias'
    source = lock(tmp_path, 'old-stage', 'stages', stage('Reviewed target'))
    review = dict(version='review-1', edits=[
        dict(id=alias, category='stage', alias_of=STAGE, basis='alias proof',
             reviewed_by='fixture reviewer'),
    ])
    old = tmp_path / 'old'
    baseline = update_game_assets(TARGET, [source], old, revisions=review)
    assert baseline['error'] is None
    assert game_assets.load_snapshot(old).resolve_stage(alias).name == 'Reviewed target'
    rows = {'upstream-native': dict(levelId=alias, name='Conflicting upstream native')}
    if repeat_alias:
        rows[alias] = dict(levelId=STAGE)
    upstream = lock(tmp_path, 'new-stage', 'stages', {'stages': rows})
    expected = {'stage': [STAGE, alias]}
    for generation in ('candidate', 'retained'):
        candidate = tmp_path / generation
        result = update_game_assets(TARGET, [upstream], candidate, previous_root=old,
                                    expected=expected)
        assert result['status'] == 'degraded', result['error']
        snapshot = game_assets.load_snapshot(candidate)
        assert snapshot.resolve_stage(alias).name == 'Reviewed target'
        assert snapshot.resolve_stage(alias).label == snapshot.resolve_stage(STAGE).label
        assert result['coverage']['categories']['stage']['matched'] == []
        assert warnings(result)['unverified_target', alias]['fallback'] == (
            'previous_stage' if repeat_alias else 'previous_alias')
        manifest = json.loads((candidate / MANIFEST).read_bytes())
        refs = manifest['provenance']['stage'][alias]['alias']
        assert [result['sources'][ref]['basis'] for ref in refs] == ['alias proof']
        old = candidate


@pytest.mark.parametrize('with_alias', [False, True])
@pytest.mark.parametrize('with_expected', [False, True])
def test_legacy_nameless_stage_without_catalog_code_uses_per_id_fallback(tmp_path, with_alias, with_expected):
    old = tmp_path / 'old'
    write_snapshot(old, stage_name='')
    manifest_path = old / MANIFEST
    header = json.loads(manifest_path.read_bytes())
    stage_path = old / header['stage_catalog']
    catalog = json.loads(stage_path.read_bytes())
    catalog['stages'][STAGE][2] = ''
    if not with_alias:
        catalog['stages'][STAGE][0] = ''
        catalog['aliases'] = {}
    stage_path.write_text(json.dumps(catalog), encoding='utf-8')
    header['files'][header['stage_catalog']] = sha256(stage_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(header), encoding='utf-8')
    previous = game_assets.read_snapshot(old, MANIFEST)
    ids = [STAGE, 'test_01', 'alt_test_01'] if with_alias else [STAGE]
    labels = ['test_01', 'test_01', 'alt_test_01'] if with_alias else ['test_01']
    assert [previous.resolve_stage(key).label for key in ids] == labels
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [], candidate, previous_root=old,
                                expected={'stage': ids} if with_expected else None)
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    assert [snapshot.resolve_stage(key) for key in ids] == [
        replace(previous.resolve_stage(key), version=snapshot.version) for key in ids]
    diagnostic = warnings(result)['missing_name', STAGE]
    assert (diagnostic['age'], diagnostic['fallback']) == ('existing', 'short_code')
    assert dict(code='missing_name', category='stage', id=STAGE, field='display',
                action='short_code') in result['fallbacks']
    assert not snapshot.resolve_stage(STAGE).known
    assert game_assets.read_snapshot(old, MANIFEST).version == previous.version


def test_candidate_rejects_alias_retargeting_even_when_display_fields_match(tmp_path, monkeypatch):
    other = 'Activities/Fixture/level_other'
    rows = stage('Same Stage')['stages']
    rows['other'] = dict(rows['fixture_01'], levelId=other)
    source = lock(tmp_path, 'stage', 'stages', {'stages': rows})
    validate = game_assets_update._validate_candidate

    def retarget_alias(root, version, *args):
        manifest_path = root / MANIFEST
        header = json.loads(manifest_path.read_bytes())
        stage_path = root / header['stage_catalog']
        catalog = json.loads(stage_path.read_bytes())
        catalog['stages'][other] = catalog['stages'][STAGE]
        catalog['aliases']['fixture_01#f#'] = other
        stage_path.write_text(json.dumps(catalog), encoding='utf-8')
        header['files'][header['stage_catalog']] = sha256(stage_path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(header), encoding='utf-8')
        snapshot = game_assets.read_snapshot(root, MANIFEST)
        assert replace(snapshot.resolve_stage('fixture_01#f#'), raw=STAGE) == snapshot.resolve_stage(STAGE)
        validate(root, snapshot.version, *args)

    monkeypatch.setattr(game_assets_update, '_validate_candidate', retarget_alias)
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [source], candidate)
    assert result['status'] == 'failed'
    assert result['error'] == f'inconsistent stage name or fallback: {other}'
    assert not candidate.exists()


@pytest.mark.parametrize('stage_name', ['当前关卡', ''])
@pytest.mark.parametrize('stage_code', ['TS-1', ''])
@pytest.mark.parametrize('edited_id', [STAGE, 'alt_test_01'])
@pytest.mark.parametrize('with_expected', [False, True])
def test_unresolved_reviewed_alias_keeps_previous_native_stage_and_aliases(
        tmp_path, stage_name, stage_code, edited_id, with_expected):
    old = tmp_path / 'old'
    write_snapshot(old, stage_name=stage_name, stage_code=stage_code)
    previous = game_assets.read_snapshot(old, MANIFEST)
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    missing_target = 'Activities/Fixture/level_unknown'
    review = dict(version='review-1', edits=[
        dict(id=edited_id, category='stage', alias_of=missing_target,
             basis='alias proof', reviewed_by='fixture reviewer'),
    ])
    candidate = tmp_path / 'candidate'
    ids = [STAGE, 'test_01', 'alt_test_01']
    result = update_game_assets(TARGET, [], candidate, previous_root=old, revisions=review,
                                expected={'stage': ids} if with_expected else None)
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    assert [snapshot.resolve_stage(key) for key in ids] == [
        replace(previous.resolve_stage(key), version=snapshot.version) for key in ids]
    diagnostic, = (w for w in result['warnings']
                   if (w['code'], w['id'], w['field']) == ('missing_name', edited_id, 'alias')
                   and w['reason'] == f'alias target has no verified display name: {missing_target}')
    fallback = ('previous_stage' if edited_id == STAGE else 'previous_alias') if (
        stage_name or stage_code) else 'short_code'
    assert diagnostic['fallback'] == fallback
    final_gap = with_expected and edited_id == 'alt_test_01' and not stage_name
    assert {w['fallback'] for w in result['warnings'] if w['id'] == edited_id and w['field'] == 'alias'} == (
        {fallback, 'short_code'} if final_gap else {fallback})
    assert dict(code='missing_name', category='stage', id=edited_id, field='alias',
                action=fallback) in result['fallbacks']
    assert [result['sources'][ref]['basis'] for ref in diagnostic['sources']] == ['alias proof']
    actual = [w for w in result['warnings'] if w['id'] == edited_id and w['field'] == 'alias'
              and w['reason'] == 'no usable name']
    if final_gap:
        assert actual == [dict(code='missing_name', category='stage', id=edited_id, field='alias',
                               sources=[], reason='no usable name', fallback='short_code', age='existing')]
        assert dict(id=edited_id, code='missing_name', age='existing') in result['differences']['stage']['missing']
        assert dict(code='missing_name', category='stage', id=edited_id,
                    field='alias', action='short_code') in result['fallbacks']
    else:
        assert actual == []
    assert result['differences']['stage']['changed'] == []
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before


@pytest.mark.parametrize('stage_name', ['当前关卡', ''])
@pytest.mark.parametrize('stage_code', ['TS-1', ''])
def test_native_stage_alias_conflict_reports_actual_retained_fallback(tmp_path, stage_name, stage_code):
    old = tmp_path / 'old'
    write_snapshot(old, stage_name=stage_name, stage_code=stage_code)
    previous = game_assets.read_snapshot(old, MANIFEST)
    source = lock(tmp_path, 'stages', 'stages', stage('Other Stage', raw='level_other', key=STAGE))
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [source], candidate, previous_root=old,
                                expected={'stage': [STAGE]})
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    ids = [STAGE, 'test_01', 'alt_test_01']
    assert [snapshot.resolve_stage(key) for key in ids] == [
        replace(previous.resolve_stage(key), version=snapshot.version) for key in ids]
    diagnostic = warnings(result)['conflict', STAGE]
    fallback = 'previous_stage' if stage_name or stage_code else 'short_code'
    assert diagnostic['fallback'] == fallback
    assert dict(code='conflict', category='stage', id=STAGE, field='alias',
                action=fallback) in result['fallbacks']
    assert result['coverage']['categories']['stage']['conflicts'] == [STAGE]
    assert result['differences']['stage']['changed'] == []
    assert game_assets.read_snapshot(old, MANIFEST).version == previous.version


@pytest.mark.parametrize('stage_name', ['当前关卡', ''])
@pytest.mark.parametrize('stage_code', ['TS-1', ''])
@pytest.mark.parametrize('restore_target', [False, True])
def test_retained_alias_native_conflict_reports_actual_target_fallback(
        tmp_path, stage_name, stage_code, restore_target):
    old = tmp_path / 'old'
    write_snapshot(old, stage_name=stage_name, stage_code=stage_code)
    alias = 'Activities/Fixture/level_z_overlap'
    manifest_path = old / MANIFEST
    header = json.loads(manifest_path.read_bytes())
    stage_path = old / header['stage_catalog']
    catalog = json.loads(stage_path.read_bytes())
    catalog['aliases'][alias] = STAGE
    stage_path.write_text(json.dumps(catalog), encoding='utf-8')
    header['files'][header['stage_catalog']] = sha256(stage_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(header), encoding='utf-8')
    previous = game_assets.read_snapshot(old, MANIFEST)
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    source = lock(tmp_path, 'stages', 'stages', {'stages': {alias: dict(levelId=alias, name='Upstream Native')}})
    review = dict(version='review-1', edits=[
        dict(id=STAGE, category='stage', alias_of='Activities/Fixture/level_missing',
             basis='alias proof', reviewed_by='fixture reviewer'),
    ]) if restore_target else None
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [source], candidate, previous_root=old, revisions=review,
                                expected={'stage': [STAGE, alias]})
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    for native_id in (STAGE, 'test_01', 'alt_test_01', alias):
        assert snapshot.resolve_stage(native_id) == replace(
            previous.resolve_stage(native_id), version=snapshot.version)
    diagnostic = warnings(result)['conflict', alias]
    fallback = 'previous_alias' if stage_name or stage_code else 'short_code'
    assert diagnostic['fallback'] == fallback
    assert dict(code='conflict', category='stage', id=alias, field='display',
                action=fallback) in result['fallbacks']
    assert result['coverage']['categories']['stage']['conflicts'] == [alias]
    assert result['differences']['stage']['changed'] == []
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before


@pytest.mark.parametrize('category, prefix', [
    ('operator', 'char'), ('summon', 'token'), ('enemy', 'enemy'), ('device', 'trap'), ('npc', 'npc'),
])
@pytest.mark.parametrize('with_expected', [False, True])
def test_omitted_empty_legacy_unit_keeps_id_provenance_and_existing_gaps(
        tmp_path, category, prefix, with_expected):
    old = tmp_path / 'old'
    write_snapshot(old)
    native_id = prefix + '_missing_fixture'
    manifest_path = old / MANIFEST
    header = json.loads(manifest_path.read_bytes())
    filename = header['unit_catalogs'][category]
    catalog_path = old / filename
    catalog = json.loads(catalog_path.read_bytes())
    rows = catalog['names'] if category == 'device' else catalog
    rows[native_id] = {}
    catalog_path.write_text(json.dumps(catalog), encoding='utf-8')
    digest = header['files'][filename] = sha256(catalog_path.read_bytes()).hexdigest()
    header['sources']['legacy-empty'] = dict(provider='offline-fixture', path=filename,
                                            revision='legacy-v1', sha256=digest, rights='test fixture')
    header['provenance'] = {category: {native_id: {'display': ['legacy-empty']}}}
    manifest_path.write_text(json.dumps(header), encoding='utf-8')
    previous = game_assets.read_snapshot(old, MANIFEST)
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    expected = {category: [native_id]} if with_expected else None
    for generation in ('candidate', 'retained'):
        candidate = tmp_path / generation
        result = update_game_assets(TARGET, [], candidate, previous_root=old, expected=expected)
        assert result['status'] == 'degraded', result['error']
        snapshot = game_assets.read_snapshot(candidate, MANIFEST)
        assert snapshot.resolve_unit(native_id) == replace(
            previous.resolve_unit(native_id), version=snapshot.version)
        header = json.loads((candidate / MANIFEST).read_bytes())
        catalog = json.loads((candidate / header['unit_catalogs'][category]).read_bytes())
        rows = catalog['names'] if category == 'device' else catalog
        assert rows[native_id] == {'name': '', 'code': '', 'desc': ''}
        assert header['provenance'][category][native_id]['display'] == ['legacy-empty']
        assert result['sources']['legacy-empty']['sha256'] == digest
        diagnostics = warnings(result)
        for code, field, fallback in (('missing_name', 'display', 'native_id'),
                                      ('missing_portrait', 'portrait', 'placeholder')):
            diagnostic = diagnostics[code, native_id]
            assert (diagnostic['age'], diagnostic['fallback']) == ('existing', fallback)
            assert diagnostic['sources'] == ['legacy-empty']
            assert dict(code=code, category=category, id=native_id, field=field,
                        action=fallback) in result['fallbacks']
            assert dict(id=native_id, code=code, age='existing') in result['differences'][category]['missing']
        assert result['differences'][category]['added'] == result['differences'][category]['changed'] == []
        assert result['coverage']['categories'][category]['matched'] == []
        assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before
        old = candidate
        before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}


@pytest.mark.parametrize('reverse_edits', [False, True])
@pytest.mark.parametrize('short_code_only', [False, True])
@pytest.mark.parametrize('targets, labels, rejected', [
    (['b', 'missing'], ['Old B', 'Old B'], ['b']),
    (['b', 'c', 'missing'], ['Old A', 'Old C', 'Old C'], ['a', 'c']),
    (['b', 'a'], ['Old A', 'Old B'], ['a', 'b']),
    (['b', 'c', 'b'], ['Old B', 'Old B', 'Old C'], ['b', 'c']),
])
def test_reviewed_aliases_use_restored_native_targets(
        tmp_path, reverse_edits, short_code_only, targets, labels, rejected):
    ids = {key: f'Activities/Fixture/level_review_{key}' for key in ['a', 'b', 'c', 'missing']}
    keys = list('abc'[:len(targets)])
    source = lock(tmp_path, 'old-stages', 'stages', {'stages': {
        f'old_{key}': dict(levelId=ids[key], name='' if short_code_only else f'Old {key.upper()}',
                          code=f'OLD-{key.upper()}' if short_code_only else '') for key in keys}})
    old = tmp_path / 'old'
    baseline = update_game_assets(TARGET, [source], old)
    assert baseline['error'] is None
    edits = [dict(id=ids[key], category='stage', alias_of=ids[target], basis=f'proof {key}',
                  reviewed_by='fixture reviewer') for key, target in zip(keys, targets)]
    review = dict(version='review-1', edits=edits[::-1] if reverse_edits else edits)
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [], candidate, previous_root=old, revisions=review,
                                expected={'stage': [ids[key] for key in keys]})
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.load_snapshot(candidate)
    expected_labels = [value.replace('Old ', 'OLD-') for value in labels] if short_code_only else labels
    expected_names = [''] * len(keys) if short_code_only else labels
    assert [snapshot.resolve_stage(ids[key]).name for key in keys] == expected_names
    assert [snapshot.resolve_stage(ids[key]).label for key in keys] == expected_labels
    diagnostics = {w['id']: w for w in result['warnings'] if w['code'] == 'missing_name'}
    expected_missing = {ids[key] if key in rejected else f'old_{key}' for key in keys}
    if short_code_only:
        expected_missing.update(ids[key] for key in keys if key not in rejected)
        for key in set(keys) - set(rejected):
            diagnostic = diagnostics[ids[key]]
            assert (diagnostic['field'], diagnostic['fallback'], diagnostic['age']) == (
                'alias', 'short_code', 'new')
            assert result['sources'][diagnostic['sources'][0]]['availability'] == 'verified'
    assert set(diagnostics) == expected_missing
    for key in rejected:
        diagnostic = diagnostics[ids[key]]
        assert diagnostic['fallback'] == 'previous_stage'
        assert [result['sources'][ref]['basis'] for ref in diagnostic['sources']] == [f'proof {key}']
        assert snapshot.resolve_stage(f'old_{key}').label == (
            f'OLD-{key.upper()}' if short_code_only else f'Old {key.upper()}')
    assert result['coverage']['categories']['stage']['matched'] == []
    assert game_assets.load_snapshot(old).version == baseline['version']
    replay = update_game_assets(TARGET, [], tmp_path / 'replay', previous_root=old,
                               revisions=dict(review, edits=review['edits'][::-1]),
                               expected={'stage': [ids[key] for key in keys]})
    assert replay['version'] == result['version']
    assert replay['warnings'] == result['warnings']
    retained = update_game_assets(TARGET, [], tmp_path / 'retained', previous_root=candidate)
    assert retained['error'] is None
    assert [game_assets.load_snapshot(tmp_path / 'retained').resolve_stage(ids[key]).name
            for key in keys] == expected_names
    assert [game_assets.load_snapshot(tmp_path / 'retained').resolve_stage(ids[key]).label
            for key in keys] == expected_labels


@pytest.mark.parametrize('bundled', [False, True])
@pytest.mark.parametrize('with_expected', [False, True])
def test_stage_missing_names_remain_existing(tmp_path, bundled, with_expected):
    old = Path(__file__).resolve().parents[1] if bundled else tmp_path / 'old'
    if bundled:
        old_ids = ['Obt/Guide/level_guide_01', 'Obt/Guide/level_guide_02']
    else:
        write_snapshot(old, stage_name='')
        old_ids = [STAGE]
    header = json.loads((old / MANIFEST).read_bytes())
    if bundled:
        assert {w['id'] for w in header['warnings'] if w['category'] == 'stage'
                and w['code'] == 'missing_name' and w['fallback'] == 'short_code'} == set(old_ids)
    else:
        assert 'warnings' not in header  # Legacy snapshots predate the warning list.
    previous = game_assets.load_snapshot(old)
    assert all(previous.resolve_stage(native_id).name == '' for native_id in old_ids)
    new_id = 'Activities/Fixture/level_new_nameless'
    source = lock(tmp_path, 'new-stage', 'stages', {'stages': {new_id: dict(levelId=new_id)}})
    expected = {'stage': [*old_ids, new_id]} if with_expected else None
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [source], candidate, previous_root=old, expected=expected)
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.load_snapshot(candidate)
    diagnostics = warnings(result)
    for native_id in old_ids:
        assert snapshot.resolve_stage(native_id).label == previous.resolve_stage(native_id).label
        assert diagnostics['missing_name', native_id]['age'] == 'existing'
        assert diagnostics['missing_name', native_id]['fallback'] == 'short_code'
        assert dict(code='missing_name', category='stage', id=native_id, field='display',
                    action='short_code') in result['fallbacks']
        assert dict(id=native_id, code='missing_name', age='existing') in result['differences']['stage']['missing']
    assert diagnostics['missing_name', new_id]['age'] == 'new'
    assert dict(id=new_id, code='missing_name', age='new') in result['differences']['stage']['missing']
    assert game_assets.load_snapshot(old).version == previous.version


@pytest.mark.parametrize('availability, secondary_available', [
    ('unverified', True), ('unverified', False), (None, True), (None, False),
])
def test_previous_snapshot_selection_checks_provenance(tmp_path, availability, secondary_available):
    old = tmp_path / 'old'
    source = lock(tmp_path, 'npc', 'units', {NPC: 'Primary NPC'}, category='npc')
    primary = update_game_assets(TARGET, [source], old)
    assert primary['status'] == 'degraded', primary['error']
    manifest_path = old / MANIFEST
    header = json.loads(manifest_path.read_bytes())
    ref, = header['provenance']['npc'][NPC]['display']
    if availability is None:
        del header['sources'][ref]['availability']
    else:
        header['sources'][ref]['availability'] = availability
    raw = json.dumps(header).encode()
    manifest_path.write_bytes(raw)
    secondary = write_snapshot(old, previous=True) if secondary_available else None

    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [], candidate, previous_root=old)
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.load_snapshot(candidate)
    assert result['fallback']['version'] == secondary
    expected_fallback = 'previous_snapshot' if secondary_available else 'empty_catalog'
    assert result['fallback']['kind'] == expected_fallback
    assert warnings(result)['invalid_previous', None]['fallback'] == expected_fallback
    assert snapshot.resolve_unit(NPC).name == ('同名单位' if secondary_available else NPC)
    assert manifest_path.read_bytes() == raw


@pytest.mark.parametrize('with_expected', [True, False])
@pytest.mark.parametrize('stage_code', ['', 'RC-7'])
@pytest.mark.parametrize('kind', ['stages', 'roguelike'])
def test_nameless_stage_alias_reports_locked_source(tmp_path, with_expected, stage_code, kind):
    alias = 'fixture_01'
    rows = {'stages': {alias: dict(levelId=STAGE, code=stage_code)}}
    data = rows if kind == 'stages' else {'details': {'theme': rows}, 'topics': {'theme': {'name': 'Theme'}}}
    source = lock(tmp_path, 'stages', kind, data)
    expected = {'stage': [STAGE, alias]} if with_expected else None
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [source], candidate, expected=expected)
    assert result['status'] == 'degraded', result['error']
    diagnostic = warnings(result)['missing_name', STAGE if stage_code else alias]
    assert (diagnostic['field'], diagnostic['fallback'], diagnostic['age']) == (
        'display' if stage_code else 'alias', 'short_code', 'new')
    assert [result['sources'][ref]['name'] for ref in diagnostic['sources']] == ['stages']
    assert dict(code='missing_name', category='stage', id=diagnostic['id'],
                field=diagnostic['field'], action='short_code') in result['fallbacks']
    coverage = result['coverage']['categories']['stage']
    assert coverage['matched'] == []
    assert coverage['status'] == ('partial' if with_expected else 'unverified')
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    for native_id, derived in ((STAGE, 'test_01'), (alias, alias)):
        resolved = snapshot.resolve_stage(native_id)
        assert (resolved.label, resolved.code, resolved.name, resolved.known) == (
            stage_code or derived, stage_code, '', bool(stage_code))
    if stage_code:
        header = json.loads((candidate / MANIFEST).read_bytes())
        catalog = json.loads((candidate / header['stage_catalog']).read_bytes())
        assert catalog['aliases'][alias] == STAGE
        assert catalog['stages'][STAGE][2:4] == [stage_code, '']
        retained = tmp_path / 'retained'
        again = update_game_assets(TARGET, [], retained, previous_root=candidate, expected=expected)
        assert again['status'] == 'degraded', again['error']
        assert warnings(again)['missing_name', STAGE]['age'] == 'existing'
        assert again['coverage']['categories']['stage']['matched'] == []
        for native_id in (STAGE, alias):
            assert game_assets.read_snapshot(retained, MANIFEST).resolve_stage(native_id).label == stage_code


def test_nameless_alias_cannot_displace_named_native_stage(tmp_path):
    first = lock(tmp_path, 'nameless', 'stages', {'stages': {STAGE: dict(levelId='level_other')}})
    second = lock(tmp_path, 'named', 'stages', stage('Named Stage'))
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [first, second], candidate, expected={'stage': [STAGE]})
    assert result['status'] == 'degraded', result['error']
    assert result['coverage']['categories']['stage']['matched'] == [STAGE]
    diagnostic = warnings(result)['missing_name', STAGE]
    assert diagnostic['fallback'] == 'verified_stage'
    assert [result['sources'][ref]['name'] for ref in diagnostic['sources']] == ['nameless']
    assert game_assets.load_snapshot(candidate).resolve_stage(STAGE).name == 'Named Stage'


@pytest.mark.parametrize('kind', ['stages', 'roguelike'])
@pytest.mark.parametrize('partial_name', ['', 'Published Name', 'Conflicting Name'])
@pytest.mark.parametrize('separate_alias', [False, True])
def test_equal_priority_stage_sources_complete_missing_names(tmp_path, kind, partial_name, separate_alias):
    alias = 'fixture_05'
    partial_alias = alias + '_extra' if separate_alias else alias
    entry = dict(levelId=STAGE, name='Published Name', code='NEW-5', stageType='ACTIVITY')

    def table(key, row):
        data = {'stages': {key: row}}
        return data if kind == 'stages' else {'details': {'theme': data}, 'topics': {}}

    sources = [lock(tmp_path, 'complete', kind, table(alias, entry)),
               lock(tmp_path, 'partial', kind, table(partial_alias, dict(entry, name=partial_name)))]
    expected = {'stage': sorted({STAGE, alias, partial_alias})}
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, sources, candidate, expected=expected)
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    coverage = result['coverage']['categories']['stage']
    if partial_name == 'Conflicting Name':
        assert coverage['conflicts'] == sorted(expected['stage'])
        assert coverage['matched'] == []
        assert all(not snapshot.resolve_stage(key).known for key in expected['stage'])
    else:
        assert not result['warnings']
        assert coverage['conflicts'] == []
        assert coverage['matched'] == sorted(expected['stage'])
        for key in expected['stage']:
            resolved = snapshot.resolve_stage(key)
            assert (resolved.code, resolved.name, resolved.known) == ('NEW-5', 'Published Name', True)
        manifest = json.loads((candidate / MANIFEST).read_bytes())
        refs = manifest['provenance']['stage'][STAGE]['display']
        assert {manifest['sources'][ref]['name'] for ref in refs} == {'complete', 'partial'}
    replay = update_game_assets(TARGET, sources[::-1], tmp_path / 'replay', expected=expected)
    assert replay['version'] == result['version']
    assert replay['warnings'] == result['warnings']


@pytest.mark.parametrize('kind', ['stages', 'roguelike'])
def test_missing_normal_stage_name_does_not_borrow_difficulty_name(tmp_path, kind):
    data = stage('')
    if kind == 'roguelike':
        data = {'details': {'theme': data}, 'topics': {}}
    source = lock(tmp_path, 'stages', kind, data)
    candidate = tmp_path / 'candidate'
    ids = [STAGE, 'fixture_01', 'fixture_01#f#']
    result = update_game_assets(TARGET, [source], candidate, expected={'stage': ids})
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    for native_id in ids:
        assert (snapshot.resolve_stage(native_id).name, snapshot.resolve_stage(native_id).code) == ('', 'FX-1')
    assert result['coverage']['categories']['stage']['matched'] == []
    assert ('missing_name', STAGE) in warnings(result)


@pytest.mark.parametrize('stage_name', ['当前关卡', ''])
@pytest.mark.parametrize('stage_code', ['OLD-42', ''])
def test_stage_name_conflict_reports_actual_retained_fallback(tmp_path, stage_name, stage_code):
    old = tmp_path / 'old'
    write_snapshot(old, stage_name=stage_name, stage_code=stage_code)
    previous = game_assets.read_snapshot(old, MANIFEST)
    sources = [lock(tmp_path, 'first', 'stages', stage('First Name')),
               lock(tmp_path, 'second', 'stages', stage('Second Name'))]
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, sources, candidate, previous_root=old,
                                expected={'stage': [STAGE]})
    assert result['status'] == 'degraded', result['error']
    snapshot = game_assets.read_snapshot(candidate, MANIFEST)
    for native_id in [STAGE, 'test_01', 'alt_test_01']:
        assert snapshot.resolve_stage(native_id) == replace(
            previous.resolve_stage(native_id), version=snapshot.version)
    diagnostic = warnings(result)['conflict', STAGE]
    fallback = 'previous_stage' if stage_name or stage_code else 'short_code'
    assert diagnostic['fallback'] == fallback
    assert dict(code='conflict', category='stage', id=STAGE, field='display',
                action=fallback) in result['fallbacks']
    assert result['coverage']['categories']['stage']['conflicts'] == [STAGE, 'fixture_01', 'fixture_01#f#']
    assert result['coverage']['categories']['stage']['matched'] == []


def test_equal_priority_stage_sources_resolve_difficulty_aliases(tmp_path):
    ordinary = dict(levelId=STAGE, name='Same Stage', code='FX-1', stageType='ACTIVITY')
    variant = dict(ordinary, code='FX-EX-1')
    normal_id, ex_id = 'act1multi_01', 'act1multi_ex01'
    sources = [lock(tmp_path, 'normal', 'stages', {'stages': {normal_id: ordinary}}),
               lock(tmp_path, 'expert', 'stages', {'stages': {ex_id: variant}})]
    expected = {'stage': [STAGE, normal_id, ex_id]}
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, sources, candidate, expected=expected)
    assert result['status'] == 'degraded', result['error']
    assert not result['warnings']
    assert result['coverage']['categories']['stage']['matched'] == sorted(expected['stage'])
    snapshot = game_assets.load_snapshot(candidate)
    assert {snapshot.resolve_stage(key).label for key in expected['stage']} == {'FX-1 Same Stage'}
    manifest = json.loads((candidate / MANIFEST).read_bytes())
    origins = manifest['provenance']['stage']
    assert [manifest['sources'][ref]['name'] for ref in origins[ex_id]['alias']] == ['expert']
    assert [manifest['sources'][ref]['name'] for ref in origins[STAGE]['display']] == ['normal']
    replay = update_game_assets(TARGET, sources[::-1], tmp_path / 'replay', expected=expected)
    assert replay['version'] == result['version']

    different = dict(variant, name='Conflicting Name')
    conflicting_source = lock(tmp_path, 'other-expert', 'stages', {'stages': {ex_id: different}})
    conflict_result = update_game_assets(TARGET, [*sources, conflicting_source], tmp_path / 'conflict',
                                         expected=expected)
    assert conflict_result['status'] == 'degraded', conflict_result['error']
    assert conflict_result['coverage']['categories']['stage']['conflicts'] == sorted(expected['stage'])


def test_distinct_source_errors_are_retained_and_order_independent(tmp_path):
    bad, second_bad, unlocked = [lock(tmp_path, name, 'portrait', PNG, category='npc', id=NPC)
                                 for name in ('bad.png', 'second-bad.png', 'unlocked.png')]
    for item in (bad, second_bad):
        item['local_path'].write_bytes(b'bad input')
    unlocked['revision'] = ''
    sources = [bad, second_bad, unlocked]
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, sources, candidate)
    assert result['status'] == 'degraded', result['error']
    diagnostics = {w['reason']: (w['age'], w['fallback'],
                                 {result['sources'][ref]['name'] for ref in w['sources']})
                   for w in result['warnings'] if w['code'] == 'source_unverified' and w['id'] == NPC}
    assert diagnostics == {
        'input SHA-256 mismatch': ('new', 'placeholder', {'bad.png', 'second-bad.png'}),
        'missing source lock field: revision': ('new', 'placeholder', {'unlocked.png'}),
    }
    replay = update_game_assets(TARGET, sources[::-1], tmp_path / 'replay')
    assert replay['warnings'] == result['warnings']
    assert replay['version'] == result['version']
    recovered = update_game_assets(TARGET, [bad, unlocked], tmp_path / 'retained', previous_root=candidate)
    assert recovered['status'] == 'degraded', recovered['error']
    assert [(w['reason'], w['age']) for w in recovered['warnings']] == [
        ('input SHA-256 mismatch', 'existing'), ('missing source lock field: revision', 'existing'),
    ]


@pytest.mark.parametrize('old_available', [True, False])
@pytest.mark.parametrize('damage', ['digest', 'references', 'bounds', 'duplicate-key',
                                    'unknown-provenance', 'unverified-provenance', 'source-record',
                                    'swapped-portrait-cells'])
def test_damaged_candidate_is_never_published(tmp_path, monkeypatch, old_available, damage):
    old = tmp_path / 'old'
    old_version = write_snapshot(old) if old_available else None
    portrait = lock(tmp_path, 'portrait.png', 'portrait', PNG, category='operator', id=OPERATOR)
    colored = BytesIO()
    Image.new('RGBA', (1, 1), 'red').save(colored, format='PNG')
    other = lock(tmp_path, 'other.png', 'portrait', colored.getvalue(), category='npc', id=NPC)
    unverified = lock(tmp_path, 'unverified.png', 'portrait', PNG, category='operator', id=OPERATOR)
    unverified['revision'] = ''
    original = game_assets_update._validate_candidate

    def inject_damage(root, version, *args):
        manifest_path = root / MANIFEST
        manifest = json.loads(manifest_path.read_bytes())
        atlas = next(item for item in manifest['atlases'] if item['normal'].startswith('assets/updated'))
        index_path = root / atlas['manifest']
        index = json.loads(index_path.read_bytes())
        if damage == 'digest':
            (root / atlas['normal']).write_bytes(b'bad PNG')
        if damage == 'bounds':
            index['portraits'][OPERATOR]['index'] = 16
            index_path.write_text(json.dumps(index), encoding='utf-8')
        if damage == 'swapped-portrait-cells':
            first, second = index['portraits'][OPERATOR], index['portraits'][NPC]
            first['index'], second['index'] = second['index'], first['index']
            index_path.write_text(json.dumps(index), encoding='utf-8')
        if damage == 'duplicate-key':
            index_path.write_text('{"columns":16,"columns":16}', encoding='utf-8')
        manifest['files'][atlas['manifest']] = sha256(index_path.read_bytes()).hexdigest()
        if damage == 'references':
            del manifest['files'][atlas['manifest']]
        if damage == 'unknown-provenance':
            manifest['provenance']['operator'][OPERATOR]['portrait'] = ['unknown-source']
        if damage == 'unverified-provenance':
            ref = next(ref for ref, record in manifest['sources'].items()
                       if record.get('availability') == 'unverified')
            manifest['provenance']['operator'][OPERATOR]['portrait'] = [ref]
        if damage == 'source-record':
            ref, = manifest['provenance']['operator'][OPERATOR]['portrait']
            manifest['sources'][ref]['rights'] = 'altered source rights'
        raw = json.dumps(manifest).encode()
        manifest_path.write_bytes(raw)
        original(root, sha256(raw).hexdigest(), *args)

    monkeypatch.setattr(game_assets_update, '_validate_candidate', inject_damage)
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [portrait, other, unverified], candidate, previous_root=old)
    assert result['status'] == 'failed'
    assert result['asset_status'] == 'failed'
    assert not candidate.exists()
    assert result['fallback']['version'] == old_version
    assert result['fallback']['kind'] == ('previous_snapshot' if old_available else 'empty_catalog')
    if old_available:
        assert game_assets.load_snapshot(old).version == old_version
    else:
        empty = game_assets.load_snapshot(candidate)
        assert empty.resolve_unit(OPERATOR).name == OPERATOR
        assert not empty.resolve_unit(OPERATOR).portrait_known


def test_unlocked_and_duplicate_sources_are_never_used_and_cli_preserves_previous(tmp_path):
    source = lock(tmp_path, 'duplicate.json', 'characters', b'{"npc_x":"one","npc_x":"two"}')
    unknown = lock(tmp_path, 'unlocked.json', 'characters', {'npc_mystery': 'unknown'})
    unknown['revision'] = ''
    old = tmp_path / 'old'
    old_version = write_snapshot(old)
    request = tmp_path / 'request.json'
    for item in (unknown, source):
        item['local_path'] = item['local_path'].name
    request.write_text(json.dumps(dict(target=TARGET, sources=[source, unknown], previous_root='old')),
                       encoding='utf-8')
    root = Path(game_assets.__file__).parent
    output = tmp_path / 'candidate'
    run = subprocess.run([sys.executable, str(root / 'tools/build_portraits.py'), str(request), str(output)],
                         check=True, capture_output=True, text=True)
    report = json.loads(run.stdout)
    assert report['status'] == 'degraded'
    assert len([entry for entry in report['warnings'] if entry['code'] == 'source_unverified']) == 2
    assert game_assets.load_snapshot(output).resolve_unit('npc_x').name == 'npc_x'
    assert game_assets.load_snapshot(output).resolve_unit('npc_mystery').name == 'npc_mystery'
    assert game_assets.load_snapshot(old).version == old_version
    before = (output / MANIFEST).read_bytes()
    result = update_game_assets(TARGET, [], output, previous_root=old)
    assert result['status'] == 'failed'
    assert (output / MANIFEST).read_bytes() == before
