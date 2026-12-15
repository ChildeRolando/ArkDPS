from io import BytesIO
import json
from pathlib import Path
import stat
from types import SimpleNamespace
import warnings
from zipfile import ZipFile, ZipInfo

import pytest

from acceptance import prepare_ark41 as prep


def test_rc58_frozen_profile_matches_both_ark39_runs_without_granting_go():
    preflight = {'framework': {'sha256': '34c498f95481f03084ee27bdf170284d571e7f05b564ae51b03f07ba6d490838'},
                 'candidate': {'tag': 'v1.0.0-rc.56'}, 'scene': {'file': 'legacy.json'}}
    assert prep.select_profile(preflight, 'rc56') is preflight
    result = prep.select_profile(preflight, 'rc58')
    assert result['candidate']['tag'] == 'v1.0.0-rc.58'
    assert result['scene']['file'] == 'ark39-sk5.json'
    assert result['framework'] == preflight['framework']
    assert preflight['candidate']['tag'] == 'v1.0.0-rc.56'
    assert preflight['scene']['file'] == 'legacy.json'
    assert prep.OFFLINE_STATUS['execution_ready'] is False
    assert prep.OFFLINE_STATUS['runtime_ready'] is False
    with pytest.raises(ValueError, match='framework SHA-256 mismatch'):
        prep.select_profile({'framework': {'sha256': '0' * 64}}, 'rc58')
    with pytest.raises(ValueError, match='unknown fixed'):
        prep.select_profile(preflight, 'latest')


def test_rc58_refuses_modified_report_and_scene(tmp_path, monkeypatch):
    source = Path(prep.__file__).parent / 'local_runtime'
    scenario = (source / 'scenarios' / 'ark39-sk5.json').read_bytes().replace(b'\r\n', b'\n')
    dest = tmp_path / prep.RC58_SCENE['file']
    dest.write_bytes(scenario)
    assert prep.read_pinned_small_file(dest, prep.RC58_SCENE['sha256']) == scenario
    dest.write_bytes(scenario + b' ')
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        prep.read_pinned_small_file(dest, prep.RC58_SCENE['sha256'])
    monkeypatch.setattr(prep, 'RC58_EVIDENCE_SHA256', '0' * 64)
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        prep.select_profile({}, 'rc58')


def test_next_battle_profile_keeps_rc58_identity_separate():
    preflight = {'framework': {'sha256': '34c498f95481f03084ee27bdf170284d571e7f05b564ae51b03f07ba6d490838'}}
    historical = prep.select_profile(preflight, 'rc58')
    candidate = prep.select_profile(preflight, 'ark41-next-battle')
    assert historical['candidate']['head'] == 'b0b2e7a4e6e31944a82a6e5226d8537334e03b84'
    assert candidate['candidate']['head'] == '17594bacd12d8f6dc7acd282050dc0f484f42e43'
    assert historical['candidate']['tag'] == candidate['candidate']['tag']
    for key in ('archive', 'sha256', 'head'):
        assert historical['candidate'][key] != candidate['candidate'][key]
    assert historical['framework'] == candidate['framework'] == preflight['framework']
    assert historical['scene'] == candidate['scene']
    assert candidate['candidate']['members_sha256']['collector/event_capture.py']
    assert 'candidate' not in preflight


@pytest.mark.parametrize('profile', ['rc58', 'ark41-next-battle'])
def test_both_fixed_profiles_still_require_original_framework_and_comparison(profile, monkeypatch):
    with pytest.raises(ValueError, match='framework SHA-256 mismatch'):
        prep.select_profile({'framework': {'sha256': '0'*64}}, profile)
    monkeypatch.setattr(prep, 'RC58_EVIDENCE_SHA256', '0'*64)
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        prep.select_profile({}, profile)


def zip_files(path, root, files):
    with ZipFile(path, 'w') as archive:
        for name, data in files.items():
            archive.writestr(f'{root}/{name}', data)


def hashes(files):
    return {name: prep.stream_sha256(BytesIO(data)) for name, data in files.items()}


def stage_pin(inputs, archive, tag, head, files):
    return dict(archive=archive, tag=tag, head=head, sha256=prep.file_sha256(inputs / archive),
                members_sha256=hashes(files))


@pytest.fixture
def materials(tmp_path, monkeypatch):
    inputs, lab = tmp_path / 'inputs', tmp_path / 'lab'
    inputs.mkdir()
    game = lab / 'game'
    game.mkdir(parents=True)
    (game / 'Arknights.exe').write_bytes(b'game fixture; never execute')
    client_files = [{'file': 'Arknights.exe', 'sha256': prep.file_sha256(game / 'Arknights.exe')}]
    client = dict(source_build='test-build', files=client_files)
    monkeypatch.setattr(prep, 'verify_build', lambda root: (dict(client, known_build=True, amd64=True), None))

    binary = 'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.dll'
    monkeypatch.setattr(prep, 'native_hook_binary', lambda root: root.parent / binary)
    head = 'a' * 40
    candidate = {'collector/app.py': b'raise SystemExit(91)', 'python/python.exe': b'not an executable',
                 binary: b'fixture DLL'}
    release = json.dumps(dict(head=head, version='1.2.3', python='embedded', files=hashes(candidate),
                              native_pc_native_hooks=dict(scope='official-pc', provider='fixture', protocol=1)))
    zip_files(inputs / 'candidate.zip', 'ArkDPS', {**candidate, 'metadata/release.json': release})
    framework = {'ArkFramework.dll': b'core', 'ArkFrameworkLoader.exe': b'loader',
                 'ArkBootstrap.dll': b'bootstrap', 'BetterBattleWeb/ui/fixtures/timeline.json': b'fixture asset',
                 **{f'plugins/{name}': name.encode() for name in prep.GROUP_PLUGINS['B']}}
    zip_files(inputs / 'framework.zip', 'ArkFramework',
              {**framework, **dict.fromkeys(prep.FRAMEWORK_RUN_FILES, b'old run')})
    scene_name = 'ark39-sk5-replay.json'
    (inputs / scene_name).write_text(json.dumps({'meta': {'stage_code': 'SK-5', 'stage_id': 'wk_armor_5',
                                                          'seed': 20261203}}), encoding='utf-8')
    preflight = {
        'candidate': stage_pin(inputs, 'candidate.zip', 'v1.2.3', head, candidate),
        'framework': stage_pin(inputs, 'framework.zip', '1.0.0', 'b' * 40, framework),
        'scene': {'file': scene_name, 'sha256': prep.file_sha256(inputs / scene_name)},
        'selected_client_channel': 'official',
        'local_disk_only': {'official': client},
    }
    (inputs / prep.PREFLIGHT).write_text(json.dumps(preflight), encoding='utf-8')
    (inputs / prep.REPRO).write_text('Historical input', encoding='utf-8')
    monkeypatch.setattr(prep, 'PREFLIGHT_SHA256', prep.file_sha256(inputs / prep.PREFLIGHT))
    monkeypatch.setattr(prep, 'REPRO_SHA256', prep.file_sha256(inputs / prep.REPRO))
    monkeypatch.setattr(prep, 'FREE_RESERVE', 0)
    return inputs, lab


def test_prepares_separate_clean_groups_and_bound_plan(materials):
    inputs, lab = materials
    before = {path.name: prep.file_sha256(path) for path in inputs.iterdir()}
    receipt_path = prep.prepare(inputs, lab_root=lab)
    receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    assert receipt['status'] == 'prepared_only'
    assert receipt['execution_ready'] is receipt['runtime_ready'] is False
    assert receipt['bootstrap_observation'] == 'not_executed'
    assert receipt['normal_terminal'] == 'unverified'
    assert set(receipt['framework_exclusions']) == prep.FRAMEWORK_RUN_FILES.keys() | {'plugins/damage_meter.dll'}
    assert {path.name: prep.file_sha256(path) for path in inputs.iterdir()} == before
    inventory_path = receipt_path.parent / receipt['inventory']['file']
    assert prep.file_sha256(inventory_path) == receipt['inventory']['sha256']
    inventory = json.loads(inventory_path.read_text(encoding='utf-8'))
    for group_name, group in receipt['groups'].items():
        candidate, framework = Path(group['candidate']), Path(group['framework'])
        assert not list(Path(group['output']).iterdir())
        assert {p.name for p in (framework / 'plugins').iterdir()} == set(prep.GROUP_PLUGINS[group_name])
        assert not any((framework / name).exists() for name in prep.FRAMEWORK_RUN_FILES)
        assert (framework / 'BetterBattleWeb/ui/fixtures/timeline.json').read_bytes() == b'fixture asset'
        assert (framework / 'ArkBootstrap.dll').read_bytes() == b'bootstrap'
        for directory in (candidate, framework):
            assert {p.relative_to(directory).as_posix(): prep.file_sha256(p)
                    for p in directory.rglob('*') if p.is_file()} == inventory[group_name][directory.name]
        plan = group['future_commands']
        args = plan['capture_argv']
        assert args[:2] == [str(candidate / 'python/python.exe'), str(candidate / 'collector/app.py')]
        assert args[args.index('--expect-head') + 1] == 'a' * 40
        assert 'pid' in plan['runtime_bindings_required'] and '--pid' not in args


@pytest.mark.parametrize('names, message', [
    (['ArkDPS/../escape'], 'unsafe ZIP member'),
    (['/ArkDPS/escape'], 'unsafe ZIP member'),
    (['ArkDPS/a\\b'], 'unsafe ZIP member'),
    (['ArkDPS/a:stream'], 'unsafe ZIP member'),
    (['ArkDPS/NUL.txt'], 'unsafe ZIP member'),
    (['ArkDPS/a.'], 'unsafe ZIP member'),
    (['ArkDPS/a', 'ArkDPS/a'], 'duplicate ZIP member'),
    (['ArkDPS/Foo/a', 'ArkDPS/foo/b'], 'case-conflicting ZIP member'),
    (['ArkDPS/a/b', 'ArkDPS/a'], 'file/directory conflict'),
])
def test_rejects_unsafe_zip_names(names, message):
    data = BytesIO()
    with ZipFile(data, 'w') as archive, warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        for name in names:
            member = ZipInfo(name)
            member.filename = name  # Keep malformed separators on Windows as raw ZIP names.
            archive.writestr(member, b'')
    with ZipFile(data) as archive, pytest.raises(ValueError, match=message):
        prep.archive_members(archive, 'ArkDPS')


def test_rejects_link_member():
    data = BytesIO()
    with ZipFile(data, 'w') as archive:
        member = ZipInfo('ArkDPS/link')
        member.create_system = 3
        member.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(member, '../escape')
    with ZipFile(data) as archive, pytest.raises(ValueError, match='unsafe ZIP member'):
        prep.archive_members(archive, 'ArkDPS')


def test_refuses_mismatched_archive_before_allocating_output(materials):
    inputs, lab = materials
    with (inputs / 'candidate.zip').open('ab') as stream:
        stream.write(b'changed')
    with pytest.raises(ValueError, match='candidate.zip SHA-256 mismatch'):
        prep.prepare(inputs, lab_root=lab)
    assert not list(lab.glob('ark41-prepare-*'))


def test_refuses_output_escape_and_existing_directory(materials):
    inputs, lab = materials
    with pytest.raises(ValueError, match='single ark41-prepare'):
        prep.prepare(inputs, '../ark41-prepare-old', lab_root=lab)
    existing = lab / 'ark41-prepare-old'
    existing.mkdir()
    (existing / 'sentinel').write_bytes(b'keep')
    with pytest.raises(FileExistsError, match='output already exists'):
        prep.prepare(inputs, existing.name, lab_root=lab)
    assert {p.name: p.read_bytes() for p in existing.iterdir()} == {'sentinel': b'keep'}


def test_preserves_failed_attempt_and_never_awards_prepared(materials, monkeypatch):
    inputs, lab = materials

    def fail(*args):
        raise OSError('simulated extraction failure')

    monkeypatch.setattr(prep, 'extract', fail)
    name = 'ark41-prepare-failed'
    with pytest.raises(RuntimeError, match='simulated extraction failure'):
        prep.prepare(inputs, name, lab_root=lab)
    with pytest.raises(FileExistsError):
        prep.prepare(inputs, name, lab_root=lab)
    failed = lab / name / 'prepare-failure.json'
    assert json.loads(failed.read_text(encoding='utf-8')) == {
        **prep.OFFLINE_STATUS, 'status': 'prepare_failed', 'error': 'simulated extraction failure',
    }
    assert not (lab / name / 'prepare-result.json').exists()


def test_requires_free_space_before_allocating_output(materials, monkeypatch):
    inputs, lab = materials
    monkeypatch.setattr(prep.shutil, 'disk_usage', lambda path: SimpleNamespace(free=0))
    with pytest.raises(ValueError, match='20 GiB reserve'):
        prep.prepare(inputs, lab_root=lab)
    assert not list(lab.glob('ark41-prepare-*'))
