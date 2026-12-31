"""A single PC ledger identity for standard, development and study builds."""
import hashlib
import json
import sys

import pytest

from native_pc import internal_entry, native_hook_source
from test_atomic_ledger_build_flag import package
from test_atomic_nominal_result_activation import ROOT, installed_manifest
from test_native_hooks_package import fake_build_environment


PROFILE = dict(dev_build_label='49', pc_settlement_version=8)
RETIRED = dict(dev_build_label='49', atomic_hp_main=True, atomic_hp_core=True,
               atomic_ledger_wire=True, atomic_nominal_result=True, atomic_hit_evidence=True)


@pytest.mark.parametrize('manifest', [
    {'pc_settlement_version': n} for n in (True, None, 7, 8.0, '8')
] + [RETIRED, dict(pc_settlement_version=8, **RETIRED), dict(pc_settlement_version=8, atomic_ledger_wire=False),
     dict(update_protocol=1, **RETIRED), dict(update_protocol=1, pc_settlement_version=8, dev_build_label='49')])
def test_public_manifest_rejects_ambiguous_profiles(tmp_path, manifest):
    root = installed_manifest(tmp_path, **manifest)
    with pytest.raises(ValueError):
        internal_entry.require_pc_ledger(root)


@pytest.mark.parametrize('base', [PROFILE, RETIRED], ids=['current', 'retired'])
@pytest.mark.parametrize('change', [
    {'dev_build_label': None}, {'dev_build_label': 49}, {'dev_build_label': '0'},
    {'atomic_hp_main': 1}, {'atomic_nominal_result': False}, {'atomic_ledger_wire': False},
    {'atomic_hp_core': False}, {'atomic_hit_evidence': 1}, {'atomic_hit_evidence': 'true'},
    {'atomic_shield_total': True}, {'atomic_diagnostics': True}, {'atomic_support_batch': None},
    {'atomic_support_batch_collection_only': False},
])
def test_malformed_or_mixed_declaration_cannot_activate(tmp_path, base, change):
    root = installed_manifest(tmp_path, **(base | change))
    with pytest.raises(ValueError):
        internal_entry.require_pc_ledger(root)


@pytest.mark.parametrize('requested', [None, False, True])
def test_build_source_exact_selection_and_isolation(monkeypatch, requested):
    for flag in ('SHIELD_TOTAL', 'DIAGNOSTICS', 'HIT_EVIDENCE'):
        monkeypatch.setenv('ARKDPS_ATOMIC_' + flag, '1')
    manifest = PROFILE.copy() if requested is True else RETIRED.copy()
    if requested is None:
        del manifest['atomic_hit_evidence']
    elif requested is False:
        manifest['atomic_hit_evidence'] = requested
    monkeypatch.setattr(internal_entry, 'portable_manifest', lambda path: manifest)
    if requested is not True:
        with pytest.raises(ValueError, match='C8 manifest'):
            native_hook_source._native_source(ROOT)
        return
    assembled, source = native_hook_source._native_source(ROOT)
    assert assembled.audit()['settlement_writer'] == 'ledger'
    for function in ('settleDamage', 'publishLegacyDamage', 'atomicHpWrite', 'overkillEvidence',
                     'verifiedInterleavedParent', 'matchOutputSettlement', 'finalizeUnverifiedSettlement'):
        assert 'function ' + function + '(' not in source
    assert 'globalThis.arkdpsAtomic' not in source
    assert internal_entry.pc_ledger_installed(ROOT) is True
    assert source.endswith(assembled.source)


def test_source_tree_cannot_opt_in_by_environment(monkeypatch, tmp_path):
    monkeypatch.setenv('ARKDPS_ATOMIC_HIT_EVIDENCE', '1')
    assert internal_entry.pc_ledger_installed(tmp_path) is False


def test_old_complete_development_declaration_is_not_a_live_version(tmp_path):
    root = installed_manifest(tmp_path, **RETIRED)
    assert not internal_entry.pc_ledger_installed(root)
    with pytest.raises(ValueError, match='requires a C8 manifest'):
        internal_entry.require_pc_ledger(root)


def test_isolated_pc_build_must_still_identify_itself(tmp_path):
    root = installed_manifest(tmp_path, pc_settlement_version=8,
                              native_pc_native_hooks={'scope': 'official-pc-startup-test'})
    with pytest.raises(ValueError, match='development label'):
        internal_entry.require_pc_ledger(root)


@pytest.mark.parametrize('options', [
    dict(dev_label=None), dict(dev_label='0'), dict(with_native_hooks=False, with_native_study=True), dict(native_hook_dll=None),
])
def test_package_rejects_invalid_profile_before_build(tmp_path, options):
    config = dict(dev_label='49', with_native_hooks=True, native_hook_dll=tmp_path / 'missing.dll')
    with pytest.raises(ValueError):
        package.build(tmp_path / 'out', version='1.0.0', **(config | options))
    assert not (tmp_path / 'out').exists()


def test_package_manifest_and_offline_startup_expect_the_same_capability(tmp_path, monkeypatch):
    env = fake_build_environment(tmp_path, monkeypatch)
    bundle = package.build(tmp_path / 'out', version='1.0.0', dev_label='49',
                           with_native_hooks=True, python_zip=env.python_zip, native_hook_dll=env.dll)
    manifest = json.loads((bundle / 'metadata/release.json').read_text(encoding='utf-8'))
    assert {k: manifest[k] for k in PROFILE} == PROFILE
    assert not any(key.startswith('atomic_') for key in manifest)
    assert 'update_protocol' not in manifest
    assert manifest['native_pc_native_hooks']['scope'] == 'official-pc-startup-test'
    assert manifest['frida'] is manifest['native_pc_gadget'] is None
    assert not {'collector/event_probe_legacy.js', 'collector/event_probe_android2791.js',
                'collector/event_observer.py', 'collector/native_pc/frida_runtime.py'} & manifest['files'].keys()
    assert all('collector/' + name in manifest['files']
               for name in ('atomic_resources.py', 'atomic_hp.py', 'atomic_components.py', 'event_probe_store.js'))
    assert internal_entry.pc_ledger_installed(bundle / 'collector') is True
    readme = (bundle / 'README.txt').read_text(encoding='utf-8-sig')
    assert '逐击账本' in readme
    archive, = (tmp_path / 'out').glob('*.zip')
    receipt = json.loads(archive.with_name(archive.name + '.acceptance.json').read_bytes())
    assert receipt['scenarios']['startup']['game_connected'] is False
    assert receipt['archive'] == archive.name
    assert receipt['sha256'] == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert archive.with_name(archive.name + '.sha256').read_text('ascii') == (
        f"{receipt['sha256']}  {archive.name}\n")


def test_pc_candidate_cannot_emit_public_release_or_snapshot(tmp_path):
    output = tmp_path / 'out'
    config = dict(dev_label='61', with_native_hooks=True, native_hook_dll=tmp_path / 'missing.dll')
    with pytest.raises(ValueError, match='must not consume an rc version'):
        package.build(output, version='1.0.0-rc.2026112401', **config)
    for extra in (dict(test_release_notes=True), dict(with_events=True), dict(internal_backend=True)):
        with pytest.raises(ValueError):
            package.build(output, version='1.0.0', **config, **extra)
    assert not output.exists()


def test_candidate_cli_requires_native_payload_and_dev_label(tmp_path, monkeypatch):
    options = {}
    monkeypatch.setattr(package, 'build', lambda output, **kw: options.update(kw))
    args = ['package_windows.py', '--output', str(tmp_path / 'out'), '--version', '1.0.0',
            '--with-native-hooks', '--native-hook-dll', 'fixture.dll']
    monkeypatch.setattr(sys, 'argv', args)
    with pytest.raises(SystemExit):
        package.main()
    args.extend(['--dev-label', '49'])
    package.main()
    assert options['with_native_hooks'] is True and options['dev_label'] == '49'


@pytest.mark.parametrize('operation', ['mark', 'read', 'terminal_read'])
def test_pc_wire_rejects_other_versions_before_admission(operation):
    from test_native_pipe_failure_origins import pipe_with_reply
    from test_native_pc_native_hooks import collector
    probe = native_hook_source.NativeHookEventProbe(collector())

    def decode(result):
        pipe = pipe_with_reply((json.dumps(dict(id=1, result=result)) + '\n').encode(), probe.pipe_factory)
        return pipe.request(operation)

    for version in (None, 7, 8.0):
        with pytest.raises(native_hook_source.StreamGap, match='C8'):
            decode(dict(partial_damage_version=8, atomic_hp_settlement_version=version))
    result = dict(partial_damage_version=8, atomic_hp_settlement_version=8)
    assert decode(result) == result
    assert decode({'retry': True}) == {'retry': True}


def test_source_snapshot_has_only_four_inputs_even_next_to_a_legacy_writer(tmp_path):
    from event_probe import assemble_probe_source
    paths = []
    def read_file(path):
        paths.append(path.name)
        return (ROOT / path.name).read_bytes()

    (tmp_path / 'event_probe_legacy.js').write_text('unusable module')
    program = assemble_probe_source('native_pc', directory=tmp_path, read_file=read_file)
    assert sorted(paths) == ['event_probe_autochess.js', 'event_probe_native_pc.js',
                             'event_probe_runtime.js', 'event_probe_store.js']
    assert program == assemble_probe_source('native_pc', directory=ROOT)
    paths.clear()
    android = assemble_probe_source('mumu', directory=tmp_path, read_file=read_file)
    assert sorted(paths) == ['event_probe_autochess.js', 'event_probe_native_pc.js',
                             'event_probe_runtime.js', 'event_probe_store.js']
    assert android == assemble_probe_source('mumu', directory=ROOT)
    assert android.assembly_version == 6 and program.assembly_version == 5
    assert android.assembled_sha256 == program.assembled_sha256
    with pytest.raises(FileNotFoundError):
        assemble_probe_source('mumu', directory=tmp_path)
    with pytest.raises(ValueError, match='missing isolated MuMu writer'):
        assemble_probe_source('mumu_v7_archive', directory=tmp_path)
