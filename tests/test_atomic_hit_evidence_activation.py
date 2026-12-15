"""Only an explicitly labelled PC HP core package may advertise capability 8, ledger only."""
import json
import sys

import pytest

from native_pc import internal_entry, native_hook_source
from test_atomic_ledger_build_flag import _inputs, package
from test_atomic_nominal_result_activation import ROOT, installed_manifest
from test_native_hooks_package import fake_build_environment


PROFILE = dict(dev_build_label='49', atomic_hp_main=True, atomic_hp_core=True,
               atomic_ledger_wire=True, atomic_nominal_result=True, atomic_hit_evidence=True)
PREFIX = 'globalThis.arkdpsAtomicHitEvidence = true;\n'


@pytest.mark.parametrize('change', [
    {'dev_build_label': None}, {'dev_build_label': 49}, {'dev_build_label': '0'},
    {'atomic_hp_main': 1}, {'atomic_nominal_result': False}, {'atomic_ledger_wire': False},
    {'atomic_hp_core': False}, {'atomic_hit_evidence': 1}, {'atomic_hit_evidence': 'true'},
    {'atomic_shield_total': True}, {'atomic_diagnostics': True}, {'atomic_support_batch': None},
    {'atomic_support_batch_collection_only': False},
])
def test_malformed_or_mixed_declaration_cannot_activate(tmp_path, change):
    root = installed_manifest(tmp_path, **(PROFILE | change))
    with pytest.raises(ValueError):
        internal_entry.atomic_hit_evidence(root)


@pytest.mark.parametrize('requested', [None, False, True])
def test_build_source_exact_selection_and_isolation(monkeypatch, requested):
    for flag in ('SHIELD_TOTAL', 'DIAGNOSTICS', 'HIT_EVIDENCE'):
        monkeypatch.setenv('ARKDPS_ATOMIC_' + flag, '1')
    manifest = PROFILE.copy()
    if requested is None:
        del manifest['atomic_hit_evidence']
    else:
        manifest['atomic_hit_evidence'] = requested
    monkeypatch.setattr(internal_entry, 'portable_manifest', lambda path: manifest)
    assembled, source = native_hook_source._native_source(ROOT)
    assert assembled.audit()['settlement_writer'] == ('ledger' if requested is True else 'legacy')
    for function in ('settleDamage', 'publishLegacyDamage', 'atomicHpWrite', 'overkillEvidence',
                     'verifiedInterleavedParent', 'matchOutputSettlement', 'finalizeUnverifiedSettlement'):
        assert source.count('function ' + function + '(') == int(requested is not True)
    assert source.count(PREFIX) == int(requested is True)
    assert 'globalThis.arkdpsAtomicNominalResult = true;\n' in source
    assert 'globalThis.arkdpsAtomicShieldTotal = true;\n' not in source
    assert 'globalThis.arkdpsAtomicDiagnostics = true;\n' not in source
    assert internal_entry.atomic_hit_evidence(ROOT) is (requested is True)


def test_source_tree_cannot_opt_in_by_environment(monkeypatch, tmp_path):
    monkeypatch.setenv('ARKDPS_ATOMIC_HIT_EVIDENCE', '1')
    assert internal_entry.atomic_hit_evidence(tmp_path) is False


@pytest.mark.parametrize('options', [
    dict(dev_label=None), dict(atomic_hit_evidence=1), dict(atomic_nominal_result=False),
    dict(atomic_hp_main=False), dict(atomic_shield_total=True), dict(atomic_support_batch={}),
    dict(atomic_diagnostics=True), dict(with_events=False), dict(with_native_hooks=True),
    dict(with_native_events=True), dict(internal_backend=True),
])
def test_package_rejects_invalid_profile_before_build(tmp_path, options):
    config = dict(dev_label='49', atomic_hit_evidence=True, atomic_hp_main=True, atomic_nominal_result=True)
    with pytest.raises(ValueError):
        package.build(tmp_path / 'out', version='1.0.0', **(config | options))
    assert not (tmp_path / 'out').exists()


def test_package_manifest_and_offline_startup_expect_the_same_capability(tmp_path, monkeypatch):
    env = fake_build_environment(tmp_path, monkeypatch)
    wheel, server, license_file = _inputs(tmp_path)
    (env.root / 'vendor/frida/COPYING').write_text('owned license', encoding='utf-8')
    monkeypatch.setattr(package, 'pinned_input', lambda path, **kwargs: path)
    monkeypatch.setattr(package, 'check', lambda *args: None)

    def gadget(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'FridaGadget.dll').write_bytes(b'fixture')

    monkeypatch.setattr(package, 'stage_gadget', gadget)
    seen = {}
    monkeypatch.setattr(package, 'verify_native_hooks_release', lambda *a, **kw: seen.update(kw) or {'verified': True})
    bundle = package.build(tmp_path / 'out', version='1.0.0', dev_label='49', atomic_hp_main=True,
                           atomic_nominal_result=True, atomic_hit_evidence=True, python_zip=env.python_zip,
                           frida_wheel=wheel, frida_server=server, frida_server_license=license_file,
                           native_hook_dll=env.dll)
    manifest = json.loads((bundle / 'metadata/release.json').read_text(encoding='utf-8'))
    assert {k: manifest[k] for k in PROFILE} == PROFILE
    assert 'atomic_shield_total' not in manifest and 'update_protocol' not in manifest
    assert seen == dict(expected_atomic=True, expected_atomic_hp_main=True,
                        expected_atomic_nominal_result=True, expected_atomic_hit_evidence=True)
    assert internal_entry.atomic_hit_evidence(bundle / 'collector') is True
    readme = (bundle / 'README.txt').read_text(encoding='utf-8-sig')
    assert 'capability 8, ledger only' in readme
    assert 'legacy proof rules' not in readme and 'legacy components' not in readme


@pytest.mark.parametrize('enabled', [True, False])
def test_cli_only_forwards_explicit_option(tmp_path, monkeypatch, enabled):
    options = {}
    monkeypatch.setattr(package, 'build', lambda output, **kw: options.update(kw))
    args = ['package_windows.py', '--output', str(tmp_path / 'out'), '--atomic-hp-main',
            '--atomic-nominal-result', '--dev-label', '49']
    if enabled:
        args.append('--atomic-hit-evidence')
    monkeypatch.setattr(sys, 'argv', args)
    package.main()
    assert ('atomic_hit_evidence' in options) is enabled
    assert options.get('atomic_hit_evidence', False) is enabled
