"""Real ZIP/manifest paths and the headless Windows updater, with owned runtimes."""
from hashlib import sha256
from io import BytesIO
from collections import Counter
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest
from PIL import Image

from battle_history import BattleRecord
from battle_share import json_bytes
from desktop_bridge import DesktopState
import game_assets
from game_asset_sources import CATEGORIES
from game_assets_update import stage_game_assets, update_game_assets
from sample_data import sample
from test_battle_history import record
from test_game_assets import OPERATOR, PNG, STAGE, write_snapshot
from test_game_assets_update import TARGET, lock, stage
from test_native_hooks_package import fake_build_environment, package, ROOT


RUN = subprocess.run  # The package fixture replaces only the runtime build/launch calls.


def rewrite(root, mutate):
    path = root / game_assets.MANIFESTS[0]
    header = json.loads(path.read_bytes())
    mutate(header)
    for name in header['files']:
        header['files'][name] = sha256((root / name).read_bytes()).hexdigest()
    path.write_text(json.dumps(header), encoding='utf-8')


def test_reject_bad_candidate_select_previous_and_record_actual_bytes(tmp_path):
    old, bad, bundle = (tmp_path / name for name in ('old', 'bad', 'bundle'))
    version = write_snapshot(old)
    write_snapshot(bad, name='must never ship')
    (bad / 'assets/new/normal.png').write_bytes(b'broken')
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    receipt = stage_game_assets(bundle, previous_root=old, candidate_root=bad)
    assert receipt['selection'] == 'previous_snapshot' and receipt['version'] == version
    assert receipt['rejected'][0]['selection'] == 'candidate'
    assert receipt['coverage']['expected'] is None and receipt['status'] == 'degraded'
    assert game_assets.load_snapshot(bundle).resolve_unit(OPERATOR).name == '当前阿米娅'
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before
    assert (bundle / 'assets/new/normal.png').read_bytes() != b'broken'


def test_bad_primary_selects_secondary_and_first_install_serializes_minimum(tmp_path):
    old, bundle = tmp_path / 'old', tmp_path / 'bundle'
    version = write_snapshot(old, previous=True)
    (old / game_assets.MANIFESTS[0]).write_bytes(b'broken')
    receipt = stage_game_assets(bundle, previous_root=old)
    assert receipt['selection'] == 'previous_snapshot' and receipt['version'] == version
    assert not (bundle / game_assets.MANIFESTS[1]).exists()
    empty = tmp_path / 'empty'
    receipt = stage_game_assets(empty, previous_root=None, candidate_root=old)
    assert receipt['selection'] == 'empty_catalog' and receipt['rejected']
    library = game_assets.load_snapshot(empty)
    assert library.version == receipt['version']
    assert library.resolve_unit(OPERATOR).name == OPERATOR
    assert not library.resolve_unit(OPERATOR).portrait_known
    assert not library.resolve_stage(STAGE).known


@pytest.mark.parametrize('fault', ['source', 'non_display', 'report'])
def test_digest_consistent_invalid_candidate_cannot_replace_bundled_snapshot(tmp_path, fault):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    version = write_snapshot(old)
    write_snapshot(candidate)
    def damage(header):
        if fault == 'source':
            header['provenance'] = {'operator': {OPERATOR: {'display': ['missing-source']}}}
        elif fault == 'report':
            header['coverage'] = 'verified'
        else:
            name = 'vendor/ark-source/game_data/catalogs/enemy_handbook.json'
            path = candidate / name
            path.parent.mkdir(parents=True)
            path.write_text('{}')
            header['files'][name] = ''
    rewrite(candidate, damage)
    receipt = stage_game_assets(tmp_path / 'bundle', previous_root=old, candidate_root=candidate)
    assert receipt['selection'] == 'previous_snapshot' and receipt['version'] == version


@pytest.fixture(scope='module')
def desktop_package_runner():
    if os.name != 'nt':
        pytest.skip('WPF package reader requires Windows')
    command = ['dotnet', 'build', str(ROOT / 'desktop/ArkDPS.Desktop.Tests'),
               '--configuration', 'Release', '--nologo']
    result = RUN(command, cwd=ROOT, capture_output=True, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr
    return ['dotnet', str(ROOT / 'desktop/ArkDPS.Desktop.Tests/bin/Release/net10.0-windows/ArkDPS.Desktop.Tests.dll')]


def build_owned_package(tmp_path, monkeypatch, candidate, bundled=None, *, product_icon=None):
    # Preserve the actual source identity before the generic runtime fixture stubs git.
    head = RUN(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    env = fake_build_environment(tmp_path, monkeypatch)
    monkeypatch.setattr(package, 'candidate_head', lambda source: head)
    if product_icon is not None:
        (env.root / 'assets/arkdps.ico').write_bytes(product_icon)
    # Execute the shipped reader after extraction, not an empty fixture module.
    shutil.copyfile(ROOT / 'game_assets.py', env.root / 'game_assets.py')
    if bundled is not None:
        stage_game_assets(env.root, previous_root=bundled)
    # Real updater bootstrap validation still applies, even to owned text runtimes.
    for name in ('hostpolicy.dll', 'coreclr.dll', 'System.Private.CoreLib.dll',
                 'Microsoft.NETCore.App.deps.json', 'Microsoft.NETCore.App.runtimeconfig.json'):
        (tmp_path / 'dotnet/shared/Microsoft.NETCore.App/10.0.0' / name).write_text(name)
    for name in ('Microsoft.WindowsDesktop.App.deps.json', 'Microsoft.WindowsDesktop.App.runtimeconfig.json'):
        (tmp_path / 'dotnet/shared/Microsoft.WindowsDesktop.App/10.0.0' / name).write_text(name)
    wheel = tmp_path / 'frida.whl'
    with zipfile.ZipFile(wheel, 'w') as stream:
        stream.writestr('frida/__init__.py', '# owned fixture')
    server, license_file = tmp_path / 'server.xz', tmp_path / 'COPYING'
    server.write_bytes(b'owned-server')
    license_file.write_bytes(b'owned-license')
    (env.root / 'vendor/frida/COPYING').write_text('owned Gadget license')
    monkeypatch.setattr(package, 'pinned_input', lambda path, **kw: path)
    monkeypatch.setattr(package, 'check', lambda *a: None)
    def gadget(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'FridaGadget.dll').write_bytes(b'owned-gadget')
    monkeypatch.setattr(package, 'stage_gadget', gadget)
    monkeypatch.setattr(package, 'verify_native_hooks_release', lambda *a, **kw: {'owned_stub': True})
    notes = package.release_notes
    fixture = ROOT / notes.TEST_INPUT
    monkeypatch.setattr(notes, 'committed_notes', lambda root, version, head, **kw:
                        notes.generate_notes((fixture / 'CHANGELOG.md').read_bytes(),
                            (fixture / 'public_releases.json').read_bytes(), version, head, test=True))
    output = tmp_path / 'output'
    bundle = package.build(output, version=notes.TEST_VERSION, test_release_notes=True,
        python_zip=env.python_zip, frida_wheel=wheel, frida_server=server,
        frida_server_license=license_file, native_hook_dll=env.dll, game_assets_candidate=candidate)
    return bundle, output


@pytest.mark.parametrize('previous', [False, True])
def test_full_package_records_real_fallback_and_never_ships_bad_candidate(tmp_path, monkeypatch, previous):
    candidate, old = tmp_path / 'candidate', tmp_path / 'old'
    write_snapshot(candidate, name='rejected name')
    (candidate / 'assets/new/normal.png').write_bytes(b'bad candidate pixels')
    old_version = write_snapshot(old) if previous else None
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if previous else None)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == ('previous_snapshot' if previous else 'empty_catalog')
    assert receipt['rejected'] and receipt['status'] == 'degraded'
    library = game_assets.load_snapshot(bundle / 'collector')
    assert library.version == receipt['version']
    if previous:
        assert library.version == old_version
    else:
        assert not library.resolve_unit(OPERATOR).known
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        for name, digest in release['files'].items():
            raw = archive.read('ArkDPS/' + name)
            assert sha256(raw).hexdigest() == digest
            assert raw != b'bad candidate pixels'


def verified_candidate(root):
    root.mkdir()
    candidate = root / 'candidate'
    expected = {category: [] for category in CATEGORIES}
    expected.update(operator=[OPERATOR], stage=[STAGE, 'fixture_01#f#'])
    result = update_game_assets(TARGET, [
        lock(root, 'characters', 'characters', {OPERATOR: {'name': 'Verified name'}}),
        lock(root, 'portrait.png', 'portrait', PNG, category='operator', id=OPERATOR),
        lock(root, 'stages', 'stages', stage('Verified stage')),
    ], candidate, expected=expected)
    assert result['coverage']['status'] == 'verified' and not result['warnings']
    return candidate, result


def test_display_version_only_update_keeps_asset_status_and_full_target_package_proof(tmp_path):
    old, first = verified_candidate(tmp_path / 'inputs')
    inputs, candidate = tmp_path / 'inputs', tmp_path / 'candidate'
    target = dict(TARGET, version='next-display-version')
    result = update_game_assets(target, [
        lock(inputs, 'characters', 'characters', {OPERATOR: {'name': 'Verified name'}}),
        lock(inputs, 'portrait.png', 'portrait', PNG, category='operator', id=OPERATOR),
        lock(inputs, 'stages', 'stages', stage('Verified stage')),
    ], candidate, previous_root=old,
        expected={category: row['expected'] for category, row in first['coverage']['categories'].items()})
    assert result['status'] == 'updated' and result['asset_status'] == 'unchanged'
    assert result['version'] != first['version'] and not result['warnings']
    receipt = stage_game_assets(tmp_path / 'installed', previous_root=old, candidate_root=candidate)
    assert receipt['selection'] == 'candidate' and not receipt['rejected']
    assert receipt['version'] == result['version']
    # Asset comparison ignores display version; package proof must still reject
    # a different full target even when all catalog/source/member bytes match.
    rewrite(candidate, lambda header: header['target'].update(version='unbound-version'))
    rejected = stage_game_assets(tmp_path / 'rejected', previous_root=old, candidate_root=candidate)
    assert rejected['selection'] == 'previous_snapshot'
    assert rejected['version'] == first['version']
    assert 'verification' in rejected['rejected'][0]['reason']


@pytest.mark.parametrize('fault', ['no_expected_manifest', 'missing_category', 'unknown_category',
    'missing_expected', 'wrong_category_status', 'wrong_total_status', 'duplicate_id',
    'unexpected_match', 'overlapping_conflict', 'missing_partition', 'missing_name',
    'missing_portrait', 'missing_provenance'])
def test_full_package_rejects_unproven_or_inconsistent_coverage(tmp_path, monkeypatch, fault):
    candidate, _ = verified_candidate(tmp_path / 'inputs')
    old = tmp_path / 'old'
    old_version = write_snapshot(old)
    before = (old / game_assets.MANIFESTS[0]).read_bytes()
    def damage(header):
        coverage = header['coverage']
        row = coverage['categories']['operator']
        if fault == 'no_expected_manifest':
            header['coverage'] = {'status': 'verified', 'expected': None}
        elif fault == 'missing_category':
            del coverage['categories']['npc']
        elif fault == 'unknown_category':
            coverage['categories']['unknown'] = coverage['categories']['npc']
        elif fault == 'missing_expected':
            row['expected'] = None
        elif fault == 'wrong_category_status':
            row['status'] = 'partial'
        elif fault == 'wrong_total_status':
            coverage['status'] = 'partial'
        elif fault == 'duplicate_id':
            row['expected'].append(OPERATOR)
        elif fault == 'unexpected_match':
            row['expected'] = []
        elif fault == 'overlapping_conflict':
            row['conflicts'] = [OPERATOR]
        elif fault == 'missing_partition':
            row['matched'] = []
        elif fault == 'missing_name':
            path = candidate / header['unit_catalogs']['operator']
            path.write_text(json.dumps({OPERATOR: {'name': ''}}))
        elif fault == 'missing_portrait':
            header['atlases'] = []
        else:
            header['provenance']['operator'][OPERATOR]['portrait'] = []
    rewrite(candidate, damage)
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'previous_snapshot' and receipt['version'] == old_version
    assert receipt['rejected'][0]['selection'] == 'candidate'
    assert receipt['status'] == 'degraded' and receipt['coverage']['status'] == 'unverified'
    assert (old / game_assets.MANIFESTS[0]).read_bytes() == before
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        assert archive.read('ArkDPS/collector/assets/game-assets.json') == before


def test_full_package_keeps_verified_coverage_with_expected_ids_and_evidence(tmp_path, monkeypatch):
    candidate, result = verified_candidate(tmp_path / 'inputs')
    bundle, _ = build_owned_package(tmp_path, monkeypatch, candidate)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'candidate' and receipt['version'] == result['version']
    assert receipt['coverage'] == result['coverage'] and receipt['status'] == 'ready'
    assert receipt['warnings'] == []


@pytest.mark.parametrize('category,manifest', [
    ('operator', 'assets/portraits/manifest.json'),
    ('enemy', 'assets/enemy_portraits/manifest.json'),
    ('device', 'assets/trap_portraits/manifest.json'),
])
def test_full_zip_replaces_bundled_portrait_and_preserves_other_cells_and_sources(
        tmp_path, monkeypatch, category, manifest):
    old_header = json.loads((ROOT / game_assets.MANIFESTS[0]).read_bytes())
    old_index = json.loads((ROOT / manifest).read_bytes())
    native_id, retained_id = list(old_index['portraits'])[:2]
    before = {name: (ROOT / name).read_bytes()
              for name in [game_assets.MANIFESTS[0], *old_header['files']]}
    pixels = BytesIO()
    Image.new('RGBA', (48, 48), (255, 0, 0, 255)).save(pixels, format='PNG')
    source = lock(tmp_path, 'replacement.png', 'portrait', pixels.getvalue(),
                  category=category, id=native_id)
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [source], candidate, previous_root=ROOT)
    assert result['status'] == 'degraded' and result['version'], result['error']
    assert result['version'] != sha256(before[game_assets.MANIFESTS[0]]).hexdigest()
    header = json.loads((candidate / game_assets.MANIFESTS[0]).read_bytes())
    retained = next(atlas for atlas in header['atlases']
                    if retained_id in json.loads((candidate / atlas['manifest']).read_bytes())['portraits'])
    assert retained['manifest'] != manifest
    assert manifest not in header['files']
    assert header['sources']['bundled_atlases']['inputs'][manifest] == old_header['files'][manifest]
    assert header['provenance'][category][retained_id]['portrait'] == ['bundled_atlases']
    replacement_ref, = header['provenance'][category][native_id]['portrait']
    assert all(header['sources'][replacement_ref][key] == source[key]
               for key in ('name', 'provider', 'path', 'revision', 'sha256', 'rights'))
    filtered = json.loads((candidate / retained['manifest']).read_bytes())
    assert filtered['portraits'] == {key: value for key, value in old_index['portraits'].items()
                                     if key != native_id}
    assert header['files'][retained['manifest']] != old_header['files'][manifest]
    # Identical input selects the same derived index path and snapshot version.
    replay = update_game_assets(TARGET, [source], tmp_path / 'replay', previous_root=ROOT)
    assert replay['version'] == result['version'], replay['error']
    # A later update can retain this derived index without changing its input evidence.
    carried = tmp_path / 'carried'
    carry_result = update_game_assets(TARGET, [], carried, previous_root=candidate)
    assert carry_result['version'], carry_result['error']
    assert game_assets.load_snapshot(carried).portrait_location(retained_id) == (
        retained['manifest'], old_index['portraits'][retained_id]['index'])
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, ROOT)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'candidate' and not receipt['rejected']
    assert receipt['version'] == result['version']
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
        archive.extractall(tmp_path / 'installed')
    installed = tmp_path / 'installed/ArkDPS/collector'
    library = game_assets.load_snapshot(installed)
    assert library.version == result['version'] == release['game_assets']['version']
    assert (installed / game_assets.MANIFESTS[0]).read_bytes() == (candidate / game_assets.MANIFESTS[0]).read_bytes()
    assert library.resolve_unit(native_id) == replace(
        game_assets.load_snapshot(ROOT).resolve_unit(native_id), version=result['version'])
    old_atlas = next(atlas for atlas in old_header['atlases'] if atlas['manifest'] == manifest)
    for atlas in header['atlases']:
        index = json.loads((installed / atlas['manifest']).read_bytes())
        if native_id in index['portraits']:
            assert index['portraits'][native_id]['source_sha256'] == source['sha256']
            for mode, color in [('normal', (255, 0, 0, 255)), ('muted', (76, 76, 76, 255))]:
                with Image.open(installed / atlas[mode]) as image:
                    assert image.getpixel((0, 0)) == color
        elif atlas['manifest'] == retained['manifest']:
            assert library.portrait_location(retained_id) == (
                retained['manifest'], old_index['portraits'][retained_id]['index'])
            for mode in ('normal', 'muted'):
                assert (installed / atlas[mode]).read_bytes() == before[old_atlas[mode]]
    assert {name: (ROOT / name).read_bytes() for name in before} == before


@pytest.mark.parametrize('previous', [False, True])
@pytest.mark.parametrize('override', ['none', 'existing-id', 'new-id', 'with-basis'])
def test_full_zip_rejects_overrides_added_to_current_snapshot(
        tmp_path, monkeypatch, previous, override):
    candidate, result = verified_candidate(tmp_path / 'inputs')
    old = tmp_path / 'old'
    old_version = write_snapshot(old)
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    invalid = override != 'none'
    injected_id = 'char_unreviewed' if override == 'new-id' else OPERATOR
    if invalid:
        def damage(header):
            row = {'name': 'Unreviewed name'}
            if override == 'with-basis':
                row['basis'] = 'a label is not a serialized reviewed source'
            header['unit_overrides'] = {'operator': {injected_id: row}}
        rewrite(candidate, damage)
    candidate_before = (candidate / game_assets.MANIFESTS[0]).read_bytes()
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if previous else None)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == ('candidate' if not invalid else
                                    'previous_snapshot' if previous else 'empty_catalog')
    assert bool(receipt['rejected']) == invalid
    assert receipt['status'] == ('degraded' if invalid else 'ready')
    if invalid:
        assert 'unit_overrides' in receipt['rejected'][0]['reason']
        assert receipt['rejected'][0]['selection'] == 'candidate'
        assert receipt['version'] != sha256(candidate_before).hexdigest()
        if previous:
            assert receipt['version'] == old_version
    else:
        assert receipt['version'] == result['version']
        assert receipt['coverage'] == result['coverage'] and not receipt['warnings']
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert library.resolve_unit(OPERATOR).name == (
            'Verified name' if not invalid else '当前阿米娅' if previous else OPERATOR)
        assert library.resolve_unit('char_unreviewed').name == 'char_unreviewed'
        header = json.loads((root / game_assets.MANIFESTS[0]).read_bytes())
        assert not any(header['unit_overrides'].values())
        if not invalid:
            ref, = header['provenance']['operator'][OPERATOR]['display']
            assert header['sources'][ref]['sha256'] == sha256((tmp_path / 'inputs/characters').read_bytes()).hexdigest()
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert (candidate / game_assets.MANIFESTS[0]).read_bytes() == candidate_before
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before


def test_full_zip_keeps_reviewed_legacy_override(tmp_path, monkeypatch):
    candidate = tmp_path / 'legacy'
    write_snapshot(candidate)
    rewrite(candidate, lambda header: header.update(unit_overrides={
        'operator': {OPERATOR: {'name': 'Reviewed legacy name', 'basis': 'legacy reviewed correction'}}}))
    before = (candidate / game_assets.MANIFESTS[0]).read_bytes()
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'candidate' and not receipt['rejected']
    assert receipt['status'] == 'degraded' and receipt['coverage']['expected'] is None
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        library = game_assets.load_snapshot(tmp_path / 'installed/ArkDPS/collector')
        assert library.resolve_unit(OPERATOR).name == 'Reviewed legacy name'
        assert library.version == receipt['version'] == sha256(before).hexdigest()
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert (candidate / game_assets.MANIFESTS[0]).read_bytes() == before


@pytest.mark.parametrize('previous', [False, True])
@pytest.mark.parametrize('omit_warning', [False, True])
def test_full_zip_reports_expected_stage_without_catalog_row(
        tmp_path, monkeypatch, previous, omit_warning):
    missing = 'Activities/Fixture/level_missing'
    inputs = tmp_path / 'inputs'
    inputs.mkdir()
    candidate, old = tmp_path / 'candidate', tmp_path / 'old'
    write_snapshot(old)
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    expected = {category: [] for category in CATEGORIES}
    expected['stage'] = [STAGE, 'fixture_01#f#', missing]
    result = update_game_assets(TARGET, [lock(inputs, 'stages', 'stages', stage('New stage'))],
                                candidate, expected=expected)
    assert result['version'], result['error']
    assert result['coverage']['status'] == 'partial'
    header = json.loads((candidate / game_assets.MANIFESTS[0]).read_bytes())
    expected_warnings = [w for w in header['warnings'] if w['id'] == missing]
    assert len(expected_warnings) == 1
    assert expected_warnings[0]['code'] == 'missing_name'
    assert expected_warnings[0]['fallback'] == 'short_code'
    if omit_warning:
        rewrite(candidate, lambda header: header.update(
            warnings=[w for w in header['warnings'] if w['id'] != missing]))
    candidate_before = (candidate / game_assets.MANIFESTS[0]).read_bytes()
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if previous else None)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'candidate' and not receipt['rejected']
    assert receipt['coverage'] == result['coverage'] and receipt['status'] == 'degraded'
    assert [w for w in receipt['warnings'] if w['id'] == missing] == expected_warnings
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        installed_receipt = json.loads((root / 'game-assets-build.json').read_bytes())
        assert installed_receipt == receipt
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert library.resolve_stage(STAGE).name == 'New stage'
        display = library.resolve_stage(missing)
        assert display.raw == missing and display.label == 'missing' and not display.known
        header = json.loads((root / game_assets.MANIFESTS[0]).read_bytes())
        catalog = json.loads((root / header['stage_catalog']).read_bytes())
        assert missing not in catalog['stages'] and missing not in catalog.get('aliases', {})
        assert (root / game_assets.MANIFESTS[0]).read_bytes() == candidate_before
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert (candidate / game_assets.MANIFESTS[0]).read_bytes() == candidate_before
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before


@pytest.mark.parametrize('bundled', [False, True])
@pytest.mark.parametrize('mapping', ['previous_stage', 'short_code', 'verified_alias', 'previous_alias'])
@pytest.mark.parametrize('fault', ['none', 'missing', 'wrong_fallback', 'wrong_mapping',
                                 'missing_sources', 'changed_native', 'wrong_status'])
def test_full_zip_validates_stage_conflict_receipt(tmp_path, monkeypatch, bundled, mapping, fault):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    write_snapshot(old, stage_name='Retained stage', stage_code='OLD-42')
    rewrite(old, lambda header: header.update(sources={'legacy_fixture': dict(
        provider='owned-fixture', paths=sorted(header['files']),
        revision='fixture-v1', rights='owned test fixture')}))
    old_version = game_assets.read_snapshot(old, game_assets.MANIFESTS[0]).version
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    sources = [lock(tmp_path, 'first', 'stages', stage('First name')),
               lock(tmp_path, 'second', 'stages', stage('Second name'))]
    expected = {category: [] for category in CATEGORIES}
    expected['stage'] = [STAGE]
    previous = old if mapping == 'previous_stage' else None
    revisions = None
    if mapping.endswith('alias'):
        target = 'level_verified_target'
        sources.append(lock(tmp_path, 'target', 'stages', stage('Verified target', raw=target, key='target')))
        revisions = dict(version='review-1', edits=[dict(
            id=STAGE, category='stage', alias_of=target, basis='alias proof', reviewed_by='reviewer')])
        if mapping == 'previous_alias':
            previous = tmp_path / 'reviewed'
            reviewed = update_game_assets(TARGET, sources, previous, expected=expected, revisions=revisions)
            assert reviewed['version'], reviewed['error']
            revisions = None
    result = update_game_assets(TARGET, sources, candidate, expected=expected,
                                previous_root=previous, revisions=revisions)
    assert result['status'] == 'degraded', result['error']
    assert STAGE in result['coverage']['categories']['stage']['conflicts']
    def matches(warning):
        return (warning['code'], warning['category'], warning['id']) == ('conflict', 'stage', STAGE)
    header = json.loads((candidate / game_assets.MANIFESTS[0]).read_bytes())
    original, = [w for w in header['warnings'] if matches(w)]
    assert original['fallback'] == mapping and original['sources']
    expected_display = game_assets.load_snapshot(candidate).resolve_stage(STAGE)
    def damage(header):
        if fault == 'changed_native':
            path = candidate / header['stage_catalog']
            catalog = json.loads(path.read_bytes())
            code, name = ('NEW-1', 'Injected stage') if mapping == 'short_code' else ('', '')
            catalog['stages'][STAGE] = ['', 'ACTIVITY', code, name, '']
            path.write_text(json.dumps(catalog), encoding='utf-8')
            header['provenance'].setdefault('stage', {}).setdefault(STAGE, {})['display'] = original['sources']
        if fault == 'missing':
            header['warnings'] = [w for w in header['warnings'] if not matches(w)]
        for warning in header['warnings']:
            if matches(warning):
                if fault == 'wrong_fallback':
                    warning['fallback'] = 'previous_stage' if mapping == 'short_code' else 'short_code'
                elif fault == 'wrong_mapping':
                    warning['fallback'] = 'previous_stage' if mapping.endswith('alias') else 'previous_alias'
                elif fault == 'wrong_status':
                    warning['fallback'] = ('previous_alias' if mapping == 'verified_alias' else
                                           'verified_alias' if mapping == 'previous_alias' else 'verified_stage')
                elif fault == 'missing_sources':
                    warning['sources'] = []
    rewrite(candidate, damage)
    candidate_before = {p.relative_to(candidate): p.read_bytes()
                        for p in candidate.rglob('*') if p.is_file()}
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if bundled else None)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        receipt = json.loads((root / 'game-assets-build.json').read_bytes())
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert receipt['status'] == 'degraded'
        if fault == 'none':
            assert receipt['selection'] == 'candidate' and not receipt['rejected']
            assert [w for w in receipt['warnings'] if matches(w)] == [original]
            assert receipt['coverage'] == result['coverage']
            assert library.version == sha256(candidate_before[Path(game_assets.MANIFESTS[0])]).hexdigest()
            installed = library.resolve_stage(STAGE)
            assert (installed.label, installed.known) == (expected_display.label, expected_display.known)
        else:
            assert receipt['selection'] == ('previous_snapshot' if bundled else 'empty_catalog')
            assert receipt['rejected'][0]['selection'] == 'candidate'
            expected_reason = 'verification' if fault == 'changed_native' else 'stage conflict'
            assert expected_reason in receipt['rejected'][0]['reason']
            if bundled:
                assert library.version == old_version
                assert library.resolve_stage(STAGE).label == 'OLD-42 Retained stage'
            else:
                assert library.resolve_stage(STAGE).label == 'test_01'
                assert not library.resolve_stage(STAGE).known
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before
    assert {p.relative_to(candidate): p.read_bytes()
            for p in candidate.rglob('*') if p.is_file()} == candidate_before


@pytest.mark.parametrize('category', CATEGORIES[:-1])
@pytest.mark.parametrize('field', ['display', 'portrait'])
@pytest.mark.parametrize('retained', [False, True])
@pytest.mark.parametrize('bundled', [False, True])
@pytest.mark.parametrize('fault', ['none', 'missing', 'wrong_fallback', 'missing_sources', 'unknown_source'])
def test_full_zip_validates_unit_conflict_receipts(
        tmp_path, monkeypatch, category, field, retained, bundled, fault):
    native_id = dict(operator=OPERATOR, summon='token_fixture', enemy='enemy_fixture',
                     device='trap_fixture', npc='npc_fixture')[category]
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    old_sources = [lock(tmp_path, 'old-name', 'units', {native_id: 'Retained name'}, category=category),
                   lock(tmp_path, 'old.png', 'portrait', PNG, category=category, id=native_id)]
    prior = update_game_assets(dict(TARGET, version='previous'), old_sources, old)
    assert prior['version'], prior['error']
    old_bytes = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    sources = [lock(tmp_path, 'first-name', 'units', {native_id: 'First name'}, category=category),
               lock(tmp_path, 'first.png', 'portrait', PNG, category=category, id=native_id)]
    if field == 'display':
        sources.append(lock(tmp_path, 'second-name', 'units', {native_id: 'Second name'}, category=category))
    else:
        pixels = BytesIO()
        Image.new('RGBA', (1, 1), 'red').save(pixels, format='PNG')
        sources.append(lock(tmp_path, 'second.png', 'portrait', pixels.getvalue(),
                            category=category, id=native_id))
    # A conflict outside the target IDs must still degrade a fully verified target.
    expected = {group: [] for group in CATEGORIES}
    result = update_game_assets(TARGET, sources, candidate, expected=expected,
                                previous_root=old if retained else None)
    assert result['status'] == 'degraded', result['error']
    assert result['coverage']['status'] == 'verified'
    assert result['coverage']['categories'][category]['conflicts'] == [native_id]
    def matches(warning):
        return (warning['code'], warning['category'], warning['id'], warning['field']) == (
            'conflict', category, native_id, field)
    header = json.loads((candidate / game_assets.MANIFESTS[0]).read_bytes())
    original, = [w for w in header['warnings'] if matches(w)]
    fallback = ('previous_name' if retained else 'native_id') if field == 'display' else (
        'previous_portrait' if retained else 'placeholder')
    assert original['fallback'] == fallback
    def damage(header):
        if fault == 'missing':
            header['warnings'] = [w for w in header['warnings'] if not matches(w)]
        for warning in header['warnings']:
            if matches(warning):
                if fault == 'wrong_fallback':
                    warning['fallback'] = dict(previous_name='native_id', native_id='previous_name',
                                               previous_portrait='placeholder', placeholder='previous_portrait')[fallback]
                elif fault == 'missing_sources':
                    warning['sources'] = []
                elif fault == 'unknown_source':
                    warning['sources'] = ['unknown-source']
    rewrite(candidate, damage)
    candidate_bytes = {p.relative_to(candidate): p.read_bytes()
                       for p in candidate.rglob('*') if p.is_file()}
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if bundled else None)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        receipt = json.loads((root / 'game-assets-build.json').read_bytes())
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert receipt['status'] == 'degraded'
        unit = library.resolve_unit(native_id)
        if fault == 'none':
            assert receipt['selection'] == 'candidate' and not receipt['rejected']
            assert [w for w in receipt['warnings'] if matches(w)] == [original]
            assert receipt['coverage'] == result['coverage']
            assert library.version == sha256(candidate_bytes[Path(game_assets.MANIFESTS[0])]).hexdigest()
            assert unit.name == (('Retained name' if retained else native_id)
                                 if field == 'display' else 'First name')
            assert unit.portrait_known == (retained if field == 'portrait' else True)
        else:
            assert receipt['selection'] == ('previous_snapshot' if bundled else 'empty_catalog')
            assert receipt['rejected'][0]['selection'] == 'candidate'
            assert 'unit conflict' in receipt['rejected'][0]['reason'] or (
                fault == 'unknown_source' and 'asset source' in receipt['rejected'][0]['reason'])
            assert unit.name == ('Retained name' if bundled else native_id)
            assert unit.portrait_known == bundled
            if bundled:
                assert library.version == prior['version']
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == old_bytes
    assert {p.relative_to(candidate): p.read_bytes()
            for p in candidate.rglob('*') if p.is_file()} == candidate_bytes


@pytest.mark.parametrize('expected', [None, {}, {'operator': [OPERATOR]}])
@pytest.mark.parametrize('fault', ['none', 'missing', 'extra', 'invalid_field', 'verified_field'])
def test_package_checks_unit_conflicts_independent_of_expected_ids(tmp_path, expected, fault):
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [
        lock(tmp_path, 'first', 'units', {OPERATOR: 'First name'}, category='operator'),
        lock(tmp_path, 'second', 'units', {OPERATOR: 'Second name'}, category='operator'),
        lock(tmp_path, 'portrait', 'portrait', PNG, category='operator', id=OPERATOR),
    ], candidate, expected=expected)
    assert result['version'], result['error']
    def damage(header):
        if fault == 'missing':
            header['warnings'] = [w for w in header['warnings'] if w['code'] != 'conflict']
        elif fault == 'extra':
            header['coverage']['categories']['operator']['conflicts'] = []
            # Keep coverage internally consistent; only the warning/partition comparison rejects this.
            if expected and expected.get('operator'):
                header['coverage']['categories']['operator']['missing'] = [OPERATOR]
        elif fault in ('invalid_field', 'verified_field'):
            warning = next(w for w in header['warnings'] if w['code'] == 'conflict')
            warning['field'] = 'alias' if fault == 'invalid_field' else 'portrait'
            if fault == 'verified_field':
                warning['fallback'] = 'previous_portrait'
    rewrite(candidate, damage)
    receipt = stage_game_assets(tmp_path / 'installed', previous_root=None, candidate_root=candidate)
    assert receipt['selection'] == ('candidate' if fault == 'none' else 'empty_catalog')
    assert receipt['status'] == 'degraded'
    if fault != 'none':
        assert 'unit conflict' in receipt['rejected'][0]['reason']


@pytest.mark.parametrize('retained', [False, True])
@pytest.mark.parametrize('fault', ['none', 'missing_receipt', 'wrong_field', 'wrong_fallback', 'wrong_source'])
@pytest.mark.parametrize('source_fault', ['missing_file', 'missing_revision', 'invalid_digest'])
def test_full_zip_keeps_current_stage_with_unavailable_reviewed_classification_portrait(
        tmp_path, monkeypatch, retained, fault, source_fault):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    if retained:
        prior = update_game_assets(dict(TARGET, version='previous'), [
            lock(tmp_path, 'old-name', 'units', {OPERATOR: 'Retained name'}, category='operator'),
            lock(tmp_path, 'old.png', 'portrait', PNG, category='operator', id=OPERATOR),
            lock(tmp_path, 'old-stage', 'stages', stage('Previous stage')),
        ], old)
        assert prior['version'], prior['error']
    portrait = lock(tmp_path, 'missing.png', 'portrait', PNG, category='operator', id=OPERATOR)
    if source_fault == 'missing_file':
        portrait['local_path'].unlink()
    elif source_fault == 'missing_revision':
        del portrait['revision']
    else:
        portrait['sha256'] = 'invalid'
    revisions = dict(version='review-v1', edits=[dict(category='operator', id=OPERATOR,
        portrait='missing.png', basis='reviewed image', reviewed_by='fixture reviewer')])
    expected = {category: [] for category in CATEGORIES}
    expected['stage'] = [STAGE]
    result = update_game_assets(TARGET, [
        lock(tmp_path, 'operator', 'units', {OPERATOR: 'Proposed operator'}, category='operator'),
        lock(tmp_path, 'npc', 'units', {OPERATOR: 'Proposed NPC'}, category='npc'),
        lock(tmp_path, 'current-stage', 'stages', stage('Current stage')), portrait,
    ], candidate, expected=expected, previous_root=old if retained else None, revisions=revisions)
    assert result['status'] == 'degraded', result['error']
    assert result['coverage']['categories']['stage']['matched'] == [STAGE]
    fallback = 'previous_portrait' if retained else 'placeholder'
    assert any(w['code'] == 'source_unverified' and w['fallback'] == fallback for w in result['warnings'])
    def damage(header):
        reports = header['warnings']
        if fault == 'missing_receipt':
            header['warnings'] = [w for w in reports if w['code'] != 'source_unverified']
        elif fault != 'none':
            warning = next(w for w in reports if w['code'] == 'source_unverified')
            if fault == 'wrong_source':
                warning['sources'] = [next(ref for ref, source in header['sources'].items()
                                           if source.get('name') == 'operator')]
            else:
                warning['field' if fault == 'wrong_field' else 'fallback'] = (
                    'display' if fault == 'wrong_field' else 'other_verified_portrait')
    rewrite(candidate, damage)
    before = {p.relative_to(candidate): p.read_bytes() for p in candidate.rglob('*') if p.is_file()}
    old_before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if retained else None)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        receipt = json.loads((root / 'game-assets-build.json').read_bytes())
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert receipt['status'] == 'degraded'
        if fault == 'none':
            assert receipt['selection'] == 'candidate' and not receipt['rejected']
            assert library.version == sha256(before[Path(game_assets.MANIFESTS[0])]).hexdigest()
            assert library.resolve_stage(STAGE).label == 'FX-1 Current stage'
            assert library.resolve_unit(OPERATOR).portrait_known == retained
            for code in ('category_conflict', 'source_unverified'):
                actual = [w for w in receipt['warnings'] if w['code'] == code]
                assert actual == [{k: v for k, v in w.items() if k != 'age'}
                                  for w in result['warnings'] if w['code'] == code]
            assert receipt['coverage'] == result['coverage']
        else:
            assert receipt['selection'] == ('previous_snapshot' if retained else 'empty_catalog')
            assert receipt['rejected'][0]['selection'] == 'candidate'
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert {p.relative_to(candidate): p.read_bytes() for p in candidate.rglob('*') if p.is_file()} == before
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == old_before


@pytest.mark.parametrize('retained', [False, True])
@pytest.mark.parametrize('classification', [False, True])
@pytest.mark.parametrize('fault', ['none', 'display', 'portrait', 'missing_evidence', 'wrong_type'])
def test_full_zip_requires_each_unit_conflict_field_and_kind(
        tmp_path, monkeypatch, retained, classification, fault):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    prior = None
    if retained:
        baseline = update_game_assets(dict(TARGET, version='previous'), [
            lock(tmp_path, 'old-name', 'units', {OPERATOR: 'Retained name'}, category='operator'),
            lock(tmp_path, 'old.png', 'portrait', PNG, category='operator', id=OPERATOR),
        ], old)
        assert baseline['version'], baseline['error']
        prior = baseline['version']
    old_before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    pixels = BytesIO()
    Image.new('RGBA', (1, 1), 'red').save(pixels, format='PNG')
    sources = [lock(tmp_path, 'first', 'units', {OPERATOR: 'First'}, category='operator'),
               lock(tmp_path, 'second', 'units', {OPERATOR: 'Second'}, category='operator'),
               lock(tmp_path, 'first.png', 'portrait', PNG, category='operator', id=OPERATOR),
               lock(tmp_path, 'second.png', 'portrait', pixels.getvalue(), category='operator', id=OPERATOR)]
    if classification:
        sources.append(lock(tmp_path, 'npc', 'units', {OPERATOR: 'NPC'}, category='npc'))
    expected = {category: [] for category in CATEGORIES}
    result = update_game_assets(TARGET, sources, candidate, expected=expected,
                                previous_root=old if retained else None)
    assert result['status'] == 'degraded', result['error']
    assert result['coverage']['status'] == 'verified'
    assert {w['field'] for w in result['warnings'] if w['code'] == 'conflict'} == {'display', 'portrait'}
    def damage(header):
        if fault == 'missing_evidence':
            header['verification'].pop('unit_conflicts', None)
        else:
            for warning in list(header['warnings']):
                if warning['code'] == 'conflict' and warning['field'] == (
                        'display' if fault == 'wrong_type' else fault):
                    if fault == 'wrong_type':
                        warning['code'] = 'category_conflict'
                    else:
                        header['warnings'].remove(warning)
    rewrite(candidate, damage)
    before = {p.relative_to(candidate): p.read_bytes() for p in candidate.rglob('*') if p.is_file()}
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if retained else None)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        receipt = json.loads((root / 'game-assets-build.json').read_bytes())
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert receipt['status'] == 'degraded'
        if fault == 'none':
            assert receipt['selection'] == 'candidate' and not receipt['rejected']
            assert library.version == sha256(before[Path(game_assets.MANIFESTS[0])]).hexdigest()
            assert receipt['coverage'] == result['coverage']
            assert Counter((w['code'], w['category'], w['id'], w['field'])
                           for w in receipt['warnings'] if w['code'] in ('conflict', 'category_conflict')) == Counter(
                (w['code'], w['category'], w['id'], w['field'])
                for w in result['warnings'] if w['code'] in ('conflict', 'category_conflict'))
        else:
            assert receipt['selection'] == ('previous_snapshot' if retained else 'empty_catalog')
            assert receipt['rejected'][0]['selection'] == 'candidate'
            if retained:
                assert library.version == prior
        assert library.resolve_unit(OPERATOR).portrait_known == retained
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert {p.relative_to(candidate): p.read_bytes() for p in candidate.rglob('*') if p.is_file()} == before
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == old_before


def test_package_keeps_classification_conflict_for_retained_fields_without_proposals(tmp_path):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    prior = update_game_assets(dict(TARGET, version='previous'), [
        lock(tmp_path, 'old-name', 'units', {OPERATOR: 'Retained name'}, category='operator'),
        lock(tmp_path, 'old.png', 'portrait', PNG, category='operator', id=OPERATOR),
    ], old)
    assert prior['version'], prior['error']
    result = update_game_assets(TARGET, [
        lock(tmp_path, 'other-category', 'units', {OPERATOR: 'Wrong category'}, category='npc'),
    ], candidate, previous_root=old)
    assert result['version'], result['error']
    retained = [w for w in result['warnings'] if (w['code'], w['category']) == ('category_conflict', 'operator')]
    assert {w['fallback'] for w in retained} == {'previous_name', 'previous_portrait'}
    assert all(not w['sources'] for w in retained)
    receipt = stage_game_assets(tmp_path / 'installed', previous_root=None, candidate_root=candidate)
    assert receipt['selection'] == 'candidate' and not receipt['rejected']
    library = game_assets.load_snapshot(tmp_path / 'installed')
    assert library.resolve_unit(OPERATOR).name == 'Retained name'
    assert library.resolve_unit(OPERATOR).portrait_known


@pytest.mark.parametrize('category', CATEGORIES[:-1])
@pytest.mark.parametrize('bundled', [False, True])
@pytest.mark.parametrize('fault', ['none', 'missing', 'wrong_fallback'])
def test_full_zip_validates_unit_category_conflicts(tmp_path, monkeypatch, category, bundled, fault):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    old_version = write_snapshot(old)
    other = CATEGORIES[(CATEGORIES.index(category) + 1) % 5]
    sources = [lock(tmp_path, group, 'units', {OPERATOR: 'Unresolved name'}, category=group)
               for group in (category, other)]
    result = update_game_assets(TARGET, sources, candidate)
    assert result['status'] == 'degraded', result['error']
    assert result['coverage']['categories'][category]['expected'] is None
    assert result['coverage']['categories'][category]['conflicts'] == [OPERATOR]
    def matches(w):
        return (w['code'], w['category'], w['id']) == ('category_conflict', category, OPERATOR)
    header = json.loads((candidate / game_assets.MANIFESTS[0]).read_bytes())
    original, = [w for w in header['warnings'] if matches(w)]
    def damage(header):
        if fault == 'missing':
            header['warnings'] = [w for w in header['warnings'] if not matches(w)]
        elif fault == 'wrong_fallback':
            next(w for w in header['warnings'] if matches(w))['fallback'] = 'previous_name'
    rewrite(candidate, damage)
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if bundled else None)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        receipt = json.loads((root / 'game-assets-build.json').read_bytes())
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert receipt['status'] == 'degraded'
        if fault == 'none':
            assert receipt['selection'] == 'candidate' and not receipt['rejected']
            assert [w for w in receipt['warnings'] if matches(w)] == [original]
            assert not library.resolve_unit(OPERATOR).known
        else:
            assert receipt['selection'] == ('previous_snapshot' if bundled else 'empty_catalog')
            assert 'unit conflict' in receipt['rejected'][0]['reason']
            if bundled:
                assert library.version == old_version
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())


@pytest.mark.parametrize('bundled', [False, True])
@pytest.mark.parametrize('expected_known', [False, True])
@pytest.mark.parametrize('fault', ['none', 'absent', 'legacy'])
def test_full_zip_requires_current_coverage_with_conflicts(
        tmp_path, monkeypatch, bundled, expected_known, fault):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    old_version = write_snapshot(old, stage_name='Retained stage')
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    sources = [lock(tmp_path, 'first', 'stages', stage('First name')),
               lock(tmp_path, 'second', 'stages', stage('Second name'))]
    result = update_game_assets(TARGET, sources, candidate,
                                expected={'stage': [STAGE]} if expected_known else None)
    assert result['status'] == 'degraded', result['error']
    assert STAGE in result['coverage']['categories']['stage']['conflicts']
    assert result['coverage']['status'] == 'unverified'
    if not expected_known:
        assert all(row['expected'] is None for row in result['coverage']['categories'].values())
    def damage(header):
        if fault == 'absent':
            del header['coverage']
        elif fault == 'legacy':
            header['coverage'] = {'status': 'unverified', 'expected': None}
        if fault != 'none':
            header['warnings'] = [w for w in header['warnings'] if not (
                w['code'] == 'conflict' and w['category'] == 'stage' and w['id'] == STAGE)]
    rewrite(candidate, damage)
    candidate_before = {p.relative_to(candidate): p.read_bytes()
                        for p in candidate.rglob('*') if p.is_file()}
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if bundled else None)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        receipt = json.loads((root / 'game-assets-build.json').read_bytes())
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert receipt['status'] == 'degraded'
        if fault == 'none':
            assert receipt['selection'] == 'candidate' and not receipt['rejected']
            assert receipt['coverage'] == result['coverage']
            assert any(w['code'] == 'conflict' and w['id'] == STAGE for w in receipt['warnings'])
            assert library.version == sha256(candidate_before[Path(game_assets.MANIFESTS[0])]).hexdigest()
        else:
            assert receipt['selection'] == ('previous_snapshot' if bundled else 'empty_catalog')
            assert receipt['rejected'][0]['selection'] == 'candidate'
            assert 'coverage' in receipt['rejected'][0]['reason']
            if bundled:
                assert library.version == old_version
                assert library.resolve_stage(STAGE).name == 'Retained stage'
            else:
                assert not library.resolve_stage(STAGE).known
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before
    assert {p.relative_to(candidate): p.read_bytes()
            for p in candidate.rglob('*') if p.is_file()} == candidate_before


@pytest.mark.parametrize('retained', [False, True])
@pytest.mark.parametrize('fault', ['none', 'target', 'value', 'sources', 'source_record', 'missing',
                                 'missing_field', 'non_boolean'])
def test_package_field_verification_binds_selected_value_sources_and_target(tmp_path, retained, fault):
    source = lock(tmp_path, 'stages', 'stages', stage('Locked name'))
    candidate = tmp_path / 'current'
    result = update_game_assets(TARGET, [source], candidate)
    assert result['version'], result['error']
    if retained:
        previous, candidate = candidate, tmp_path / 'retained'
        result = update_game_assets(dict(TARGET, version='next-target'), [], candidate, previous_root=previous)
        assert result['version'], result['error']
    def damage(header):
        if fault == 'target':
            header['target']['version'] = 'unrelated-target'
        elif fault == 'value':
            path = candidate / header['stage_catalog']
            catalog = json.loads(path.read_bytes())
            catalog['stages'][STAGE][3] = 'Unrelated value'
            path.write_text(json.dumps(catalog), encoding='utf-8')
        elif fault == 'sources':
            ref = header['provenance']['stage'][STAGE]['display'][0]
            header['sources']['other-ref'] = dict(header['sources'][ref])
            header['provenance']['stage'][STAGE]['display'] = ['other-ref']
        elif fault == 'source_record':
            ref = header['provenance']['stage'][STAGE]['display'][0]
            header['sources'][ref]['revision'] = 'unrelated-revision'
        elif fault == 'missing':
            del header['verification']
        elif fault == 'missing_field':
            del header['verification']['fields']['stage'][STAGE]['display']
        elif fault == 'non_boolean':
            header['verification']['fields']['stage'][STAGE]['display']['verified'] = int(not retained)
    rewrite(candidate, damage)
    before = {p.relative_to(candidate): p.read_bytes() for p in candidate.rglob('*') if p.is_file()}
    receipt = stage_game_assets(tmp_path / 'bundle', previous_root=None, candidate_root=candidate)
    if fault == 'none':
        assert receipt['selection'] == 'candidate' and not receipt['rejected']
        header = json.loads(before[Path(game_assets.MANIFESTS[0])])
        assert header['verification']['fields']['stage'][STAGE]['display']['verified'] is (not retained)
    else:
        assert receipt['selection'] == 'empty_catalog'
        assert 'verification' in receipt['rejected'][0]['reason']
    assert {p.relative_to(candidate): p.read_bytes() for p in candidate.rglob('*') if p.is_file()} == before


@pytest.mark.parametrize('previous', [False, True])
@pytest.mark.parametrize('fault', ['valid', 'missing-inputs', 'missing-name-input',
                                 'invalid-name-input', 'null-inputs', 'list-inputs'])
def test_full_zip_validates_retained_aggregate_input_digests(
        tmp_path, monkeypatch, previous, fault):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    write_snapshot(old)
    rewrite(old, lambda header: header['sources'].update(legacy=dict(
        provider='owned-fixture', revision='legacy-v1', rights='test fixture',
        paths=list(header['files']))))
    old_header = json.loads((old / game_assets.MANIFESTS[0]).read_bytes())
    old_version = sha256((old / game_assets.MANIFESTS[0]).read_bytes()).hexdigest()
    before = {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()}
    result = update_game_assets(TARGET, [lock(tmp_path, 'stages', 'stages', stage('New stage'))],
                                candidate, previous_root=old)
    assert result['version'], result['error']
    name_path = old_header['unit_catalogs']['operator']
    header = json.loads((candidate / game_assets.MANIFESTS[0]).read_bytes())
    assert name_path not in header['files']  # Reserialized catalogs have new paths.
    refs = header['provenance']['operator'][OPERATOR]['display']
    assert refs == ['legacy']
    assert header['sources']['legacy']['inputs'][name_path] == old_header['files'][name_path]
    def damage(header):
        source = header['sources']['legacy']
        if fault == 'missing-inputs':
            del source['inputs']
        elif fault == 'missing-name-input':
            del source['inputs'][name_path]
        elif fault == 'invalid-name-input':
            source['inputs'][name_path] = 'not-a-digest'
        elif fault in ('null-inputs', 'list-inputs'):
            source['inputs'] = None if fault == 'null-inputs' else []
    rewrite(candidate, damage)
    candidate_version = sha256((candidate / game_assets.MANIFESTS[0]).read_bytes()).hexdigest()
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old if previous else None)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    valid = fault == 'valid'
    assert receipt['selection'] == ('candidate' if valid else
                                    'previous_snapshot' if previous else 'empty_catalog')
    assert receipt['status'] == 'degraded'
    if valid:
        assert not receipt['rejected'] and receipt['version'] == candidate_version
    else:
        assert receipt['rejected'][0]['selection'] == 'candidate'
        assert any(word in receipt['rejected'][0]['reason'] for word in ('input', 'sha256'))
        assert receipt['version'] != candidate_version
        if previous:
            assert receipt['version'] == old_version
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        root = tmp_path / 'installed/ArkDPS/collector'
        library = game_assets.load_snapshot(root)
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert library.resolve_unit(OPERATOR).name == (
            '当前阿米娅' if valid or previous else OPERATOR)
        assert library.resolve_stage(STAGE).name == (
            'New stage' if valid else '当前关卡' if previous else '')
        installed_header = json.loads((root / game_assets.MANIFESTS[0]).read_bytes())
        if valid:
            assert installed_header['sources']['legacy']['inputs'][name_path] == old_header['files'][name_path]
            assert installed_header['provenance']['operator'][OPERATOR]['display'] == refs
        elif previous:
            assert (root / game_assets.MANIFESTS[0]).read_bytes() == before[Path(game_assets.MANIFESTS[0])]
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert {p.relative_to(old): p.read_bytes() for p in old.rglob('*') if p.is_file()} == before


@pytest.mark.parametrize('fault', ['implicit-member-digest', 'explicit-member-digest',
                                 'invalid-member-digest', 'mismatched-member-digest'])
def test_legacy_aggregate_uses_verified_same_path_member_digest(tmp_path, fault):
    candidate = tmp_path / 'candidate'
    write_snapshot(candidate)
    def source(header):
        name = header['unit_catalogs']['operator']
        record = dict(provider='owned-fixture', revision='legacy-v1', rights='test fixture', paths=[name])
        if fault != 'implicit-member-digest':
            record['inputs'] = {name: header['files'][name] if fault == 'explicit-member-digest'
                                else 'not-a-digest' if fault == 'invalid-member-digest' else '0' * 64}
        header['sources']['legacy'] = record
    rewrite(candidate, source)
    receipt = stage_game_assets(tmp_path / 'bundle', previous_root=None, candidate_root=candidate)
    valid = fault in ('implicit-member-digest', 'explicit-member-digest')
    assert receipt['selection'] == ('candidate' if valid else 'empty_catalog')
    assert bool(receipt['rejected']) == (not valid)


@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('scalar_digest', [False, True])
def test_update_carries_all_verified_legacy_member_digests(tmp_path, partial, scalar_digest):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    write_snapshot(old)
    def source(header):
        record = dict(provider='owned-fixture', revision='legacy-v1', rights='test fixture',
                      paths=list(header['files']))
        if partial:
            name = header['stage_catalog']
            record['inputs'] = {name: header['files'][name]}
        if scalar_digest:
            record['sha256'] = '0' * 64  # A scalar cannot replace per-path input digests.
        header['sources']['legacy'] = record
    rewrite(old, source)
    before = (old / game_assets.MANIFESTS[0]).read_bytes()
    result = update_game_assets(TARGET, [lock(tmp_path, 'stages', 'stages', stage('New stage'))],
                                candidate, previous_root=old)
    assert result['version'], result['error']
    header = json.loads((candidate / game_assets.MANIFESTS[0]).read_bytes())
    assert header['sources']['legacy']['inputs'] == json.loads(before)['files']
    library = game_assets.load_snapshot(candidate)
    assert library.resolve_unit(OPERATOR).name == '当前阿米娅'
    assert library.resolve_stage(STAGE).name == 'New stage'
    assert (old / game_assets.MANIFESTS[0]).read_bytes() == before


@pytest.mark.parametrize('confirmed', [True, False])
def test_full_package_keeps_reviewed_name_and_current_stage_with_honest_coverage(
        tmp_path, monkeypatch, confirmed):
    old, _ = verified_candidate(tmp_path / 'old-inputs')
    def review(header):
        header['unit_overrides'] = {'operator': {OPERATOR: {
            'name': 'Reviewed name', 'basis': 'legacy reviewed correction'}}}
        del header['provenance']['operator'][OPERATOR]['display']
        header['coverage'] = {'status': 'unverified', 'expected': None}
    rewrite(old, review)
    before = (old / game_assets.MANIFESTS[0]).read_bytes()
    inputs = tmp_path / 'new-inputs'
    inputs.mkdir()
    candidate = tmp_path / 'candidate'
    expected = {category: [] for category in CATEGORIES}
    expected.update(operator=[OPERATOR], stage=[STAGE, 'fixture_01#f#'])
    portrait = BytesIO()
    Image.new('RGBA', (1, 1), (255, 0, 0, 255)).save(portrait, format='PNG')
    result = update_game_assets(TARGET, [
        lock(inputs, 'characters', 'characters', {
            OPERATOR: {'name': 'Reviewed name' if confirmed else 'Upstream alternative'}}),
        lock(inputs, 'portrait.png', 'portrait', portrait.getvalue(), category='operator', id=OPERATOR),
        lock(inputs, 'stages', 'stages', stage('Updated stage')),
    ], candidate, expected=expected, previous_root=old)
    assert result['version'], result['error']
    assert result['coverage']['status'] == ('verified' if confirmed else 'partial')
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'candidate' and receipt['version'] == result['version']
    assert receipt['coverage'] == result['coverage']
    assert receipt['status'] == ('ready' if confirmed else 'degraded')
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        installed = tmp_path / 'installed'
        archive.extractall(installed)
        root = installed / 'ArkDPS/collector'
        library = game_assets.load_snapshot(root)
        assert library.version == result['version']
        assert library.resolve_unit(OPERATOR).name == 'Reviewed name'
        assert library.resolve_stage(STAGE).name == 'Updated stage'
        atlas, = library.desktop_atlases()['atlases']
        with Image.open(root / atlas['normal']) as image:
            assert image.getpixel((0, 0)) == (255, 0, 0, 255)
        header = json.loads((root / game_assets.MANIFESTS[0]).read_bytes())
        refs = header['provenance']['operator'][OPERATOR]['display']
        records = [header['sources'][ref] for ref in refs]
        assert any(record.get('basis') == 'legacy reviewed correction' for record in records)
        assert any(record.get('name') == 'characters' and record['availability'] == 'verified'
                   for record in records) == confirmed
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert (old / game_assets.MANIFESTS[0]).read_bytes() == before


@pytest.mark.parametrize('field', ['provider', 'path', 'revision', 'rights', 'sha256'])
@pytest.mark.parametrize('value', [None, '', '   ', 123])
def test_full_package_rejects_incomplete_current_source_lock(tmp_path, monkeypatch, field, value):
    candidate, _ = verified_candidate(tmp_path / 'inputs')
    old = tmp_path / 'old'
    old_version = write_snapshot(old)
    before = (old / game_assets.MANIFESTS[0]).read_bytes()
    def damage(header):
        ref, = header['provenance']['operator'][OPERATOR]['display']
        if value is None:
            del header['sources'][ref][field]
        else:
            header['sources'][ref][field] = value
    rewrite(candidate, damage)
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'previous_snapshot' and receipt['version'] == old_version
    assert receipt['status'] == 'degraded' and receipt['rejected'][0]['selection'] == 'candidate'
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        assert archive.read('ArkDPS/collector/assets/game-assets.json') == before
    assert (old / game_assets.MANIFESTS[0]).read_bytes() == before


@pytest.mark.parametrize('field,value', [
    ('path', '../outside'), ('path', '/absolute'), ('path', 'C:/absolute'),
    ('path', 'folder\\file'), ('path', 'folder//file'), ('sha256', 'not-a-digest'),
])
def test_package_rejects_malformed_current_source_lock(tmp_path, field, value):
    candidate, _ = verified_candidate(tmp_path / 'inputs')
    def damage(header):
        ref, = header['provenance']['operator'][OPERATOR]['display']
        header['sources'][ref][field] = value
    rewrite(candidate, damage)
    receipt = stage_game_assets(tmp_path / 'bundle', previous_root=None, candidate_root=candidate)
    assert receipt['selection'] == 'empty_catalog' and receipt['rejected']


@pytest.mark.parametrize('expected', [None, {'stage': [STAGE, 'fixture_01#f#']},
    {category: [STAGE, 'fixture_01#f#'] if category == 'stage' else [] for category in CATEGORIES}],
    ids=['no-expected-ids', 'stage-only', 'stage-only-verified'])
@pytest.mark.parametrize('field', ['display', 'portrait'])
@pytest.mark.parametrize('fault', ['valid-lock', 'missing-rights', 'empty-refs', 'absent-refs',
                                 'missing-availability', 'missing-availability-and-rights',
                                 'invalid-availability'])
def test_full_zip_validates_delivered_sources_outside_coverage(
        tmp_path, monkeypatch, expected, field, fault):
    inputs = tmp_path / 'inputs'
    inputs.mkdir()
    candidate, old = tmp_path / 'candidate', tmp_path / 'old'
    result = update_game_assets(TARGET, [
        lock(inputs, 'characters', 'characters', {OPERATOR: {'name': 'New name'}}),
        lock(inputs, 'portrait.png', 'portrait', PNG, category='operator', id=OPERATOR),
        lock(inputs, 'stages', 'stages', stage('New stage')),
    ], candidate, expected=expected)
    assert result['version'], result['error']
    old_version = write_snapshot(old)
    before = (old / game_assets.MANIFESTS[0]).read_bytes()
    invalid = fault != 'valid-lock'
    if invalid:
        def damage(header):
            fields = header['provenance']['operator'][OPERATOR]
            ref, = fields[field]
            source = header['sources'][ref]
            if fault == 'empty-refs':
                fields[field] = []
            elif fault == 'absent-refs':
                del fields[field]
            elif fault == 'invalid-availability':
                source['availability'] = 'unknown'
            else:
                if 'availability' in fault:
                    del source['availability']
                if 'rights' in fault:
                    del source['rights']
        rewrite(candidate, damage)
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == ('previous_snapshot' if invalid else 'candidate')
    assert receipt['version'] == (old_version if invalid else result['version'])
    if invalid:
        reason = ('rights' if 'rights' in fault else 'source reference' if fault.endswith('refs')
                  else 'unverified asset source')
        assert reason in receipt['rejected'][0]['reason']
        assert receipt['rejected'][0]['selection'] == 'candidate'
        assert receipt['status'] == 'degraded'
    else:
        assert not receipt['rejected'] and receipt['coverage'] == result['coverage']
        if result['coverage']['status'] == 'verified':
            assert receipt['status'] == 'ready' and not receipt['warnings']
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        archive.extractall(tmp_path / 'installed')
        library = game_assets.load_snapshot(tmp_path / 'installed/ArkDPS/collector')
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert library.resolve_unit(OPERATOR).name == ('当前阿米娅' if invalid else 'New name')
        assert library.resolve_stage(STAGE).name == ('当前关卡' if invalid else 'New stage')
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert (old / game_assets.MANIFESTS[0]).read_bytes() == before


@pytest.mark.parametrize('member', ['assets/arkdps.ico', 'assets/ARKDPS.ICO',
                                  'assets/arkdps.ico.', 'assets/arkdps.ico/extra.json'])
def test_full_zip_rejects_asset_member_conflicting_with_product_icon(tmp_path, monkeypatch, member):
    candidate, _ = verified_candidate(tmp_path / 'inputs')
    old = tmp_path / 'old'
    old_version = write_snapshot(old)
    before = (old / game_assets.MANIFESTS[0]).read_bytes()
    path = candidate / member
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{}')  # A digest-consistent, reader-valid asset member.
    rewrite(candidate, lambda header: header['files'].update({member: ''}))
    assert game_assets.read_snapshot(candidate, game_assets.MANIFESTS[0]).version
    icon = (ROOT / 'assets/arkdps.ico').read_bytes()
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, old, product_icon=icon)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'previous_snapshot' and receipt['version'] == old_version
    assert receipt['rejected'] and receipt['status'] == 'degraded'
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        assert archive.read('ArkDPS/collector/assets/arkdps.ico') == icon
        assert archive.read('ArkDPS/collector/assets/game-assets.json') == before
        archive.extractall(tmp_path / 'installed')
        library = game_assets.load_snapshot(tmp_path / 'installed/ArkDPS/collector')
        assert library.version == receipt['version'] == release['game_assets']['version']
        assert library.resolve_unit(OPERATOR).name == '当前阿米娅'
        assert all(sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
                   for name, digest in release['files'].items())
    assert (old / game_assets.MANIFESTS[0]).read_bytes() == before


@pytest.mark.parametrize('member', ['assets/game-assets.json', 'assets/catalogs/operator.json'])
def test_build_rechecks_final_asset_bytes_before_release_manifest(tmp_path, monkeypatch, member):
    candidate, _ = verified_candidate(tmp_path / 'inputs')
    copy = shutil.copy2
    def copy_and_change_assets(source, destination, *args, **kwargs):
        result = copy(source, destination, *args, **kwargs)
        if Path(destination).name == 'arkdps.ico':
            selected = Path(destination).parent.parent / member
            if member == game_assets.MANIFESTS[0]:
                header = json.loads(selected.read_bytes())
                header['target']['version'] = 'changed-after-staging'
                selected.write_text(json.dumps(header), encoding='utf-8')
            else:
                selected.write_bytes(b'{}')
        return result
    monkeypatch.setattr(package.shutil, 'copy2', copy_and_change_assets)
    with pytest.raises(ValueError, match='asset (digest mismatch|snapshot differs)'):
        build_owned_package(tmp_path, monkeypatch, candidate, product_icon=b'owned-icon')
    assert not list((tmp_path / 'output').glob('*.zip'))
    assert not list((tmp_path / 'output').glob('ArkDPS-win-x64-*/metadata/release.json'))


def test_empty_verified_claim_uses_minimal_first_install_fallback(tmp_path, monkeypatch):
    candidate = tmp_path / 'candidate'
    result = update_game_assets(TARGET, [], candidate)
    assert result['coverage']['status'] == 'unverified'
    rewrite(candidate, lambda header: header.update(coverage={'status': 'verified', 'expected': None}))
    bundle, _ = build_owned_package(tmp_path, monkeypatch, candidate)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'empty_catalog' and receipt['rejected']
    assert receipt['coverage']['status'] == 'unverified' and receipt['status'] == 'degraded'
    assert game_assets.load_snapshot(bundle / 'collector').version == receipt['version']


def test_partial_candidate_keeps_coverage_and_deduplicates_existing_warnings(tmp_path, monkeypatch):
    old, candidate = tmp_path / 'old', tmp_path / 'candidate'
    write_snapshot(old)
    # A retained legacy aggregate is traceable even without a current availability marker.
    rewrite(old, lambda header: header['sources'].update(legacy=dict(
        provider='owned-fixture', revision='legacy-v1', rights='test fixture',
        paths=list(header['files']))))
    result = update_game_assets(TARGET, [], candidate, previous_root=old,
                               expected={'operator': [OPERATOR, 'char_missing']})
    bundle, _ = build_owned_package(tmp_path, monkeypatch, candidate)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'candidate' and receipt['coverage'] == result['coverage']
    assert receipt['status'] == 'degraded'
    header = json.loads((bundle / 'collector/assets/game-assets.json').read_bytes())
    assert header['sources']['legacy']['rights'] == 'test fixture'
    assert 'availability' not in header['sources']['legacy']
    assert header['provenance']['operator'][OPERATOR]['display'] == ['legacy']
    missing = [w for w in receipt['warnings'] if w['code'].startswith('missing_')]
    assert len(missing) == 7  # Five retained units lack portraits; the expected new unit lacks both.
    assert {(w['code'], w['id'], w['fallback']) for w in missing if w['id'] == 'char_missing'} == {
        ('missing_name', 'char_missing', 'native_id'), ('missing_portrait', 'char_missing', 'placeholder')}
    assert len({(w['code'], w['category'], w['id'], w['reason'], w['fallback']) for w in missing}) == 7


def test_default_full_package_reports_existing_missing_names_and_portraits(tmp_path, monkeypatch):
    bundle, output = build_owned_package(tmp_path, monkeypatch, None, ROOT)
    receipt = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert receipt['selection'] == 'bundled' and receipt['status'] == 'degraded'
    manifest = game_assets.MANIFESTS[0]
    assert receipt['version'] == sha256((ROOT / manifest).read_bytes()).hexdigest()
    library = game_assets.read_snapshot(bundle / 'collector', manifest)
    operators = {
        'char_002_amiya': '阿米娅', 'char_1001_amiya2': '阿米娅（近卫）',
        'char_1037_amiya3': '阿米娅（医疗）', 'char_4152_morphs': '莫菲丝',
        'char_4240_roland': '罗兰', 'char_4241_renatu': '初旬',
    }
    for native_id, name in operators.items():
        unit = library.resolve_unit(native_id)
        assert unit.name == name and unit.portrait_known
    assert len({library.portrait_location(key) for key in operators}) == len(operators)
    missing = [warning for warning in receipt['warnings'] if warning['code'].startswith('missing_')]
    assert Counter(w['code'] for w in missing) == {'missing_portrait': 433, 'missing_name': 171}
    assert len({(w['code'], w['category'], w['id'], w['reason'], w['fallback']) for w in missing}) == 604
    by_id = {(w['code'], w['id']): w for w in missing}
    assert by_id['missing_name', 'trap_106_smpow']['fallback'] == 'native_id'
    assert by_id['missing_portrait', 'trap_002_emp']['fallback'] == 'placeholder'
    assert all(w['category'] in CATEGORIES and w['id'] and w['sources'] for w in missing)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    with zipfile.ZipFile(output / package.archive_name(release['version'], True)) as archive:
        assert json.loads(archive.read('ArkDPS/collector/game-assets-build.json')) == receipt


def product_projection(root, library, monkeypatch):
    original = game_assets.load_snapshot
    monkeypatch.setattr(game_assets, 'load_snapshot', lambda **kwargs: library)
    game_assets.current.cache_clear()
    data = record(stage_id=STAGE).to_dict()
    rows = data['statistics']['rows']
    rows[OPERATOR] = dict(rows.pop('a'), name='saved old name')
    archived = BattleRecord.from_dict(data)
    state = DesktopState(root / 'state')
    state.history.save(archived)
    path = state.history.path_for(archived.battle_id)
    before = path.read_bytes()
    state.refresh_history()
    live = sample()
    live['statistics']['rows'] = rows
    live['battle_metadata'] = {'stage_id': STAGE}
    state.accept('sample', live)
    snapshot = state.snapshot()
    history = snapshot['history_selected']
    assert snapshot['warnings'] == [] and snapshot['history_notice'] == ''
    assert snapshot['stage'] == history['stage'] == library.resolve_stage(STAGE).label
    for view in (snapshot['panels'][0], history['view']):
        row = view['source'][OPERATOR]
        assert row['name'] == library.resolve_unit(OPERATOR).name
        entry = next(item for item in view['entries'] if item['owner_id'] == OPERATOR)
        assert entry['value'] == rows[OPERATOR]['damage']
    exported = json.loads(json_bytes(archived))
    assert exported.pop('display')['stage']['catalog_version'] == library.version
    assert exported == data and path.read_bytes() == before
    monkeypatch.setattr(game_assets, 'load_snapshot', original)
    game_assets.current.cache_clear()
    return history


@pytest.mark.parametrize('change,reuse', [('same', True), ('name', False), ('portrait', False),
                                       ('stage', False), ('coordinates', False),
                                       ('missing', False), ('corrupt', False)])
def test_zip_update_uses_target_hashes_and_restarts_both_readers(
        tmp_path, monkeypatch, desktop_package_runner, change, reuse):
    candidate = tmp_path / 'candidate'
    write_snapshot(candidate, name='目标名称' if change == 'name' else '当前阿米娅',
                   stage_name='目标关卡' if change == 'stage' else '当前关卡')
    pixel = [0, 0, 0, 0]
    if change in ('portrait', 'coordinates'):
        width = 2 if change == 'coordinates' else 1
        image = Image.new('RGBA', (width, 1), (255, 0, 0, 255))
        if width == 2:
            image.putpixel((0, 0), (0, 0, 0, 0))
        pixel = [0, 0, 255, 255]  # WPF Bgra32
        raw = BytesIO()
        image.save(raw, format='PNG')
        for name in ('normal', 'muted'):
            (candidate / f'assets/new/{name}.png').write_bytes(raw.getvalue())
        if width == 2:
            index = candidate / 'assets/new/portraits.json'
            value = json.loads(index.read_bytes())
            value['columns'], value['portraits'][OPERATOR]['index'] = 2, 1
            index.write_text(json.dumps(value))
        rewrite(candidate, lambda header: None)
    icon = (ROOT / 'assets/arkdps.ico').read_bytes()
    bundle, output = build_owned_package(tmp_path, monkeypatch, candidate, product_icon=icon)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    selected = game_assets.load_snapshot(bundle / 'collector')
    assert selected.version == release['game_assets']['version']
    report = json.loads((bundle / 'collector/game-assets-build.json').read_bytes())
    assert report['selection'] == 'candidate' and report['status'] == 'degraded'
    assert report['coverage']['status'] == 'unverified'
    # A different application version with the previous display snapshot.
    donor = tmp_path / 'installed'
    shutil.copytree(bundle, donor)
    write_snapshot(donor / 'collector')
    # A new application icon must not disqualify otherwise reusable game assets.
    (donor / 'collector/assets/arkdps.ico').write_bytes(b'previous product icon')
    if change == 'missing':
        (donor / 'collector/assets/new/normal.png').unlink()
    elif change == 'corrupt':
        (donor / 'collector/assets/new/normal.png').write_bytes(b'corrupt local atlas')
    full = output / package.archive_name(release['version'], True)
    layered = output / package.update_archive_name(full.name)
    candidate_head = RUN(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    assert release['head'] == candidate_head
    with zipfile.ZipFile(full) as archive, zipfile.ZipFile(layered) as delta:
        assert archive.read('ArkDPS/metadata/release.json') == delta.read('ArkDPS/metadata/release.json')
        for source in (archive, delta):
            notes = json.loads(source.read('ArkDPS/' + package.release_notes.NOTES_PATH))
            assert notes['target']['head'] == candidate_head and notes['target']['version'] == release['version']
        for name, digest in release['files'].items():
            assert sha256(archive.read('ArkDPS/' + name)).hexdigest() == digest
        assert 'ArkDPS/collector/game-assets-build.json' in delta.namelist()
        assert 'collector/assets/arkdps.ico' not in release['update_shared_paths']
        assert delta.read('ArkDPS/collector/assets/arkdps.ico') == icon
        assert 'collector/assets/game-assets.json' in release['update_shared_paths']
    request = tmp_path / 'case.json'
    history = product_projection(tmp_path, selected, monkeypatch)
    request.write_text(json.dumps(dict(full=str(full), layered=str(layered), donor=str(donor),
        destination=str(tmp_path / 'installed-target'), version=release['version'], reuse=reuse,
        hello=selected.desktop_atlases(), id=OPERATOR, pixel=pixel, history=history,
        name=selected.resolve_unit(OPERATOR).name, stage=selected.resolve_stage(STAGE).label)), encoding='utf-8')
    result = RUN([*desktop_package_runner, '--game-assets-package-case', str(request)],
                 cwd=ROOT, capture_output=True, encoding='utf-8')
    (tmp_path / 'reader.stdout.txt').write_text(result.stdout, encoding='utf-8')
    (tmp_path / 'reader.stderr.txt').write_text(result.stderr, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'package assets PASS' in result.stdout
    installed = tmp_path / 'installed-target/collector'
    assert (installed / 'assets/arkdps.ico').read_bytes() == icon
    assert (donor / 'collector/assets/arkdps.ico').read_bytes() == b'previous product icon'
    python_reader = RUN([sys.executable, '-I', '-c', '''
import json, os, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
os.environ.pop('ARKDPS_GAME_ASSET_MANIFESTS', None)
import game_assets
assert pathlib.Path(game_assets.__file__).resolve() == root / 'game_assets.py'
library = game_assets.current()
print(json.dumps(dict(version=library.version, unit=library.resolve_unit(sys.argv[2]).name,
                      stage=library.resolve_stage(sys.argv[3]).label)))
''', str(installed), OPERATOR, STAGE], cwd=installed, capture_output=True, encoding='utf-8')
    (tmp_path / 'python-reader.stdout.txt').write_text(python_reader.stdout, encoding='utf-8')
    (tmp_path / 'python-reader.stderr.txt').write_text(python_reader.stderr, encoding='utf-8')
    assert python_reader.returncode == 0, python_reader.stdout + python_reader.stderr
    assert json.loads(python_reader.stdout) == dict(version=selected.version,
        unit=selected.resolve_unit(OPERATOR).name, stage=selected.resolve_stage(STAGE).label)
    restarted = game_assets.load_snapshot(tmp_path / 'installed-target/collector')
    assert restarted.version == selected.version
    assert restarted.resolve_unit(OPERATOR) == selected.resolve_unit(OPERATOR)
    assert restarted.resolve_stage(STAGE) == selected.resolve_stage(STAGE)
    (tmp_path / 'receipt.json').write_text(json.dumps(dict(scenario=change,
        source_head=candidate_head,
        scope='owned-runtime ZIPs and real headless updater/readers; no game or desktop input',
        asset_version=restarted.version, full_sha256=package.digest(full),
        update_sha256=package.digest(layered), reused=reuse, reader_exit=result.returncode,
        python_reader_exit=python_reader.returncode,
        png_sha256=package.digest(tmp_path / 'installed-target.png')), indent=2), encoding='utf-8')
