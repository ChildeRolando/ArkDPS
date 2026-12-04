"""Stage maintenance receipts and damaged-candidate isolation through the public API."""
from hashlib import sha256
import json

import pytest

import game_assets
import game_assets_update
from game_assets_update import update_game_assets
from test_game_assets import STAGE, write_snapshot
from test_game_assets_update import MANIFEST, TARGET, lock, stage, warnings


@pytest.mark.parametrize('with_previous', [False, True])
def test_current_reviewed_alias_is_not_reported_as_previous(tmp_path, with_previous):
    old = tmp_path / 'old'
    if with_previous:
        write_snapshot(old)
    target = 'level_verified_target'
    sources = [lock(tmp_path, 'first', 'stages', stage('First')),
               lock(tmp_path, 'second', 'stages', stage('Second')),
               lock(tmp_path, 'target', 'stages', stage('Verified target', raw=target, key='target'))]
    review = dict(version='review-1', edits=[dict(
        id=STAGE, category='stage', alias_of=target, basis='alias proof', reviewed_by='reviewer')])
    for generation in ('current', 'retained'):
        candidate = tmp_path / generation
        result = update_game_assets(TARGET, sources, candidate,
                                    previous_root=old if with_previous or generation == 'retained' else None,
                                    revisions=review if generation == 'current' else None)
        assert result['status'] == 'degraded', result['error']
        snapshot = game_assets.read_snapshot(candidate, MANIFEST)
        assert snapshot.resolve_stage(STAGE).label == snapshot.resolve_stage(target).label
        assert snapshot.resolve_stage(STAGE).known
        diagnostic = warnings(result)['conflict', STAGE]
        action = 'verified_alias' if generation == 'current' else 'previous_alias'
        assert diagnostic['fallback'] == action
        assert dict(code='conflict', category='stage', id=STAGE,
                    field=diagnostic['field'], action=action) in result['fallbacks']
        persisted = json.loads((candidate / 'update-report.json').read_bytes())
        assert persisted['warnings'] == result['warnings']
        assert persisted['fallbacks'] == result['fallbacks']
        old = candidate


@pytest.mark.parametrize('kind', ['stages', 'roguelike'])
@pytest.mark.parametrize('stage_name', ['', 'Named target'])
@pytest.mark.parametrize('initial_expected', [False, True])
def test_expected_alias_missing_name_has_its_own_receipt(tmp_path, kind, stage_name, initial_expected):
    alias = 'fixture_alias'
    rows = {'stages': {alias: dict(levelId=STAGE, code='RC-7', name=stage_name)}}
    data = rows if kind == 'stages' else {'details': {'theme': rows}, 'topics': {'theme': {'name': 'Theme'}}}
    source = lock(tmp_path, 'stage', kind, data)
    expected = {'stage': [STAGE, alias]}
    previous = None
    for generation in ('current', 'retained'):
        candidate = tmp_path / generation
        requested = expected if initial_expected or previous else None
        result = update_game_assets(TARGET, [source] if previous is None else [], candidate,
                                    previous_root=previous, expected=requested)
        assert result['status'] == 'degraded', result['error']
        snapshot = game_assets.read_snapshot(candidate, MANIFEST)
        assert snapshot.resolve_stage(alias).label == snapshot.resolve_stage(STAGE).label
        assert snapshot.resolve_stage(alias).known
        diagnostic = warnings(result).get(('missing_name', alias))
        if stage_name or requested is None:
            assert diagnostic is None
        else:
            coverage = result['coverage']['categories']['stage']
            assert alias in coverage['missing']
            assert (diagnostic['field'], diagnostic['fallback'], diagnostic['age']) == (
                'alias', 'short_code', 'existing' if previous else 'new')
            assert [result['sources'][ref]['name'] for ref in diagnostic['sources']] == ['stage']
            assert dict(id=alias, code='missing_name', age=diagnostic['age']) in (
                result['differences']['stage']['missing'])
            assert dict(code='missing_name', category='stage', id=alias,
                        field='alias', action='short_code') in result['fallbacks']
            persisted = json.loads((candidate / 'update-report.json').read_bytes())
            assert persisted['warnings'] == result['warnings']
        previous = candidate


@pytest.mark.parametrize('with_previous', [False, True])
@pytest.mark.parametrize('stage_type', ['MAIN', 'ACTIVITY', 'ROGUELIKE'])
@pytest.mark.parametrize('stage_name', ['', 'Unchanged name'])
def test_self_consistent_wrong_stage_code_cannot_be_published(
        tmp_path, monkeypatch, with_previous, stage_type, stage_name):
    old = tmp_path / 'old'
    old_version = write_snapshot(old) if with_previous else None
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    source = lock(tmp_path, 'stage', 'stages', {'stages': {STAGE: dict(
        levelId=STAGE, code='NEW-1', name=stage_name, stageType=stage_type)}})
    validate = game_assets_update._validate_candidate

    def inject_wrong_code(root, version, *args):
        manifest_path = root / MANIFEST
        header = json.loads(manifest_path.read_bytes())
        path = root / header['stage_catalog']
        catalog = json.loads(path.read_bytes())
        assert STAGE not in catalog['aliases']
        catalog['stages'][STAGE][2] = 'WRONG-1'
        path.write_text(json.dumps(catalog), encoding='utf-8')
        header['files'][header['stage_catalog']] = sha256(path.read_bytes()).hexdigest()
        raw = json.dumps(header).encode()
        manifest_path.write_bytes(raw)
        # Structure and all hashes still pass T01; the update validator must catch the semantics.
        assert game_assets.read_snapshot(root, MANIFEST).resolve_stage(STAGE).code == 'WRONG-1'
        validate(root, sha256(raw).hexdigest(), *args)

    monkeypatch.setattr(game_assets_update, '_validate_candidate', inject_wrong_code)
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [source], candidate, previous_root=old if with_previous else None)
    assert result['status'] == 'failed'
    assert not candidate.exists()
    assert result['fallback']['kind'] == ('previous_snapshot' if with_previous else 'empty_catalog')
    assert result['fallback']['version'] == old_version
    if with_previous:
        assert game_assets.read_snapshot(old, MANIFEST).resolve_stage(STAGE).code == 'TS-1'
        assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before
    else:
        empty = game_assets.load_snapshot(candidate).resolve_stage(STAGE)
        assert (empty.label, empty.code, empty.known) == ('test_01', '', False)
