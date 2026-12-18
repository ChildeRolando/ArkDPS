"""Costly investigation capture is independent from shield business proofs."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from native_pc import native_hook_source
from native_pc.legacy_profiles import atomic_diagnostics
from test_atomic_ledger_build_flag import _inputs, package
from test_atomic_nominal_result_activation import installed_manifest
from test_native_hooks_package import fake_build_environment

PREFIX = 'globalThis.arkdpsAtomicDiagnostics = true;\n'
FLAGS = ('ARKDPS_ATOMIC_HP_MAIN', 'ARKDPS_ATOMIC_LEDGER_WIRE',
         'ARKDPS_ATOMIC_NOMINAL_RESULT', 'ARKDPS_ATOMIC_SHIELD_TOTAL',
         'ARKDPS_ATOMIC_DIAGNOSTICS')
CAPABILITIES = dict(atomic_hp_main=True, atomic_nominal_result=True, atomic_shield_total=True)


@pytest.fixture(autouse=True)
def isolated_flags(monkeypatch):
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize('value,expected', [(True, True), (False, False), (1, False),
                                          ('true', False), (None, False), ({}, False)])
def test_only_literal_manifest_true_enables_diagnostics(tmp_path, value, expected):
    root = installed_manifest(tmp_path, dev_build_label='31', atomic_diagnostics=value, **CAPABILITIES)
    assert atomic_diagnostics(root) is expected


def test_shield_capability_does_not_imply_diagnostics(tmp_path):
    root = installed_manifest(tmp_path, dev_build_label='31', **CAPABILITIES)
    assert atomic_diagnostics(root) is False


@pytest.mark.parametrize('label', [None, True, 31, '', '0', '01', 'dev.31', '1000000000'])
def test_installed_diagnostics_require_valid_development_label(tmp_path, label):
    root = installed_manifest(tmp_path, dev_build_label=label, atomic_diagnostics=True, **CAPABILITIES)
    with pytest.raises(ValueError, match='labeled development'):
        atomic_diagnostics(root)


@pytest.mark.parametrize('value', [False, None, 1, 'true'])
def test_diagnostics_do_not_enable_shield_business_capability(tmp_path, value):
    root = installed_manifest(tmp_path, dev_build_label='31', atomic_diagnostics=True,
                              atomic_hp_main=True, atomic_nominal_result=True, atomic_shield_total=value)
    with pytest.raises(ValueError, match='shield total'):
        atomic_diagnostics(root)


@pytest.mark.parametrize('declared', [False, True])
def test_public_install_rejects_even_inherited_environment_request(tmp_path, monkeypatch, declared):
    root = installed_manifest(tmp_path, version='1.0.0-rc.54', atomic_diagnostics=declared)
    for name in FLAGS:
        monkeypatch.setenv(name, '1')
    with pytest.raises(ValueError, match='labeled development'):
        atomic_diagnostics(root)


@pytest.mark.parametrize('value,expected', [('1', True), ('0', False), ('true', False), ('', False)])
def test_checkout_requires_independent_exact_environment_request(tmp_path, monkeypatch, value, expected):
    for name in FLAGS[:4]:
        monkeypatch.setenv(name, '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', value)
    assert atomic_diagnostics(tmp_path) is expected


def test_diagnostics_alone_cannot_enable_checkout_business_capabilities(tmp_path, monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', '1')
    with pytest.raises(ValueError, match='shield total'):
        atomic_diagnostics(tmp_path)


def test_native_source_default_off_and_explicit_opt_in_change_only_the_prefix(tmp_path, monkeypatch):
    root = installed_manifest(tmp_path, dev_build_label='31', **CAPABILITIES)
    monkeypatch.setattr(native_hook_source, 'assemble_probe_source',
                        lambda *args, **kwargs: SimpleNamespace(source='// owned probe fixture'))
    environment = native_hook_source._effective_native_environment()
    _, off = native_hook_source._native_source(root)
    assert PREFIX not in off
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', '1')
    _, on = native_hook_source._native_source(root)
    assert on.count(PREFIX) == 1 and on.replace(PREFIX, '', 1) == off
    assert native_hook_source._effective_native_environment() == environment


def test_native_source_public_default_has_no_diagnostic_opt_in(tmp_path, monkeypatch):
    root = installed_manifest(tmp_path, version='1.0.0-rc.54')
    monkeypatch.setattr(native_hook_source, 'assemble_probe_source',
                        lambda *args, **kwargs: SimpleNamespace(source='// owned production fixture'))
    _, source = native_hook_source._native_source(root)
    assert source == '// owned production fixture'
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', '1')
    with pytest.raises(ValueError, match='labeled development'):
        native_hook_source._native_source(root)


@pytest.mark.parametrize('options', [
    {'atomic_diagnostics': 1}, {'atomic_diagnostics': 'true'}, {'atomic_diagnostics': None},
    {'atomic_diagnostics': True}, {'atomic_diagnostics': True, 'dev_label': '31'},
    {'atomic_diagnostics': True, 'atomic_shield_total': True},
    {'atomic_diagnostics': True, 'atomic_shield_total': 1, 'dev_label': '31'},
    {'atomic_diagnostics': True, 'atomic_shield_total': True, 'dev_label': '31'},
    *[dict(atomic_diagnostics=True, dev_label='31', **CAPABILITIES, **variant)
      for variant in ({'with_events': False}, {'internal_backend': True},
                      {'with_native_events': True}, {'with_native_hooks': True})],
])
def test_invalid_package_diagnostics_fail_before_any_build(tmp_path, monkeypatch, options):
    monkeypatch.setattr(package, 'candidate_head', lambda _: pytest.fail('build or input reached'))
    with pytest.raises(ValueError):
        package.build(tmp_path / 'out', version='1.0.0', **options)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('enabled', [False, True])
def test_dev_package_independently_records_diagnostic_profile(tmp_path, monkeypatch, enabled):
    env = fake_build_environment(tmp_path, monkeypatch)
    wheel, server, license_file = _inputs(tmp_path)
    (env.root / 'vendor/frida/COPYING').write_text('owned license', encoding='utf-8')
    monkeypatch.setattr(package, 'pinned_input', lambda path, **kwargs: path)
    monkeypatch.setattr(package, 'check', lambda *args: None)

    def gadget(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'FridaGadget.dll').write_bytes(b'owned-gadget')

    monkeypatch.setattr(package, 'stage_gadget', gadget)
    seen = {}
    monkeypatch.setattr(package, 'verify_native_hooks_release',
                        lambda *args, **kwargs: seen.update(kwargs) or {'verified': True})
    bundle = package.build(tmp_path / 'out', version='1.0.0', dev_label='31',
        atomic_diagnostics=enabled, **CAPABILITIES, python_zip=env.python_zip,
        frida_wheel=wheel, frida_server=server, frida_server_license=license_file,
        native_hook_dll=env.dll)
    manifest = json.loads((bundle / 'metadata/release.json').read_text(encoding='utf-8'))
    assert ('atomic_diagnostics' in manifest) is enabled
    if enabled:
        assert manifest['atomic_diagnostics'] is True
    assert ('DIAGNOSTIC DEVELOPMENT BUILD' in (bundle / 'README.txt').read_text(encoding='utf-8-sig')) is enabled
    assert atomic_diagnostics(bundle / 'collector') is enabled
    assert seen == dict(expected_atomic=True, expected_atomic_hp_main=True,
                        expected_atomic_nominal_result=True, expected_atomic_shield_total=True,
                        **({'expected_atomic_diagnostics': True} if enabled else {}))


@pytest.mark.parametrize('enabled', [False, True])
def test_embedded_smoke_asserts_both_diagnostic_default_and_opt_in(tmp_path, monkeypatch, enabled):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        replies = [dict(kind='hello', ok=True, result=dict(frida=package.FRIDA_VERSION)),
                   dict(kind='snapshot', ok=True, state=dict(effective_connection_config=dict(
                       platform='native_pc', native_pc_event_backend='native'))), dict(kind='bye', ok=True)]
        return SimpleNamespace(stdout='\n'.join(json.dumps(reply) for reply in replies), returncode=0)

    monkeypatch.setattr(package.subprocess, 'run', run)
    receipt = package.verify_native_hooks_release(tmp_path / 'bundle', tmp_path / 'inputs', {},
        expected_atomic=True, expected_atomic_hp_main=True, expected_atomic_nominal_result=True,
        expected_atomic_shield_total=True, expected_atomic_diagnostics=enabled)
    assert f'assert atomic_diagnostics(Path.cwd() / "collector") is {enabled}\n' in calls[0][-1]
    assert ('atomic_diagnostics' in receipt) is enabled
    assert receipt['game_connected'] is receipt['desktop_started'] is False


@pytest.mark.parametrize('enabled', [False, True])
def test_cli_diagnostic_keyword_is_absent_by_default(tmp_path, monkeypatch, enabled):
    calls = []
    monkeypatch.setattr(package, 'build', lambda output, **kwargs: calls.append(kwargs))
    argv = ['package_windows.py', '--output', str(tmp_path / 'out'), '--version', '1.0.0',
            '--dev-label', '31', '--atomic-hp-main', '--atomic-nominal-result', '--atomic-shield-total']
    if enabled:
        argv.append('--atomic-diagnostics')
    monkeypatch.setattr(sys, 'argv', argv)
    package.main()
    assert ('atomic_diagnostics' in calls[0]) is enabled
    if enabled:
        assert calls[0]['atomic_diagnostics'] is True
