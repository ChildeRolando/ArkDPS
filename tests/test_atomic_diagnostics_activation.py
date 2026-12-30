"""Legacy diagnostics settings remain testable but cannot select a live profile."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from native_pc import native_hook_source
from native_pc.legacy_profiles import atomic_diagnostics
from test_atomic_ledger_build_flag import cli_without_profile, embedded_smoke, package, standard_package
from test_atomic_nominal_result_activation import installed_manifest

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


def test_native_source_diagnostics_cannot_modify_valid_ledger_package(tmp_path, monkeypatch):
    root = installed_manifest(tmp_path, dev_build_label='31', pc_settlement_version=8)
    monkeypatch.setattr(native_hook_source, 'assemble_probe_source',
                        lambda *args, **kwargs: SimpleNamespace(source='// owned probe fixture'))
    environment = native_hook_source._effective_native_environment()
    _, off = native_hook_source._native_source(root)
    assert PREFIX not in off
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', '1')
    _, on = native_hook_source._native_source(root)
    assert on == off
    assert native_hook_source._effective_native_environment() == environment


def test_native_source_refuses_legacy_install_even_with_diagnostics(tmp_path, monkeypatch):
    root = installed_manifest(tmp_path, version='1.0.0-rc.54')
    for setting in ('0', '1'):
        monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', setting)
        with pytest.raises(ValueError, match='C8 manifest'):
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
    with pytest.raises(TypeError, match="unexpected keyword argument 'atomic_"):
        package.build(tmp_path / 'out', version='1.0.0', **options)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('enabled', [False, True])
def test_diagnostics_profile_absent_from_standard_dev_package(tmp_path, monkeypatch, enabled):
    standard_package(tmp_path, monkeypatch, '31', atomic_diagnostics=enabled, **CAPABILITIES)


@pytest.mark.parametrize('enabled', [False, True])
def test_embedded_smoke_cannot_reactivate_diagnostics(tmp_path, monkeypatch, enabled):
    embedded_smoke(tmp_path, monkeypatch, expected_atomic_diagnostics=enabled)


@pytest.mark.parametrize('enabled', [False, True])
def test_cli_does_not_accept_diagnostics(tmp_path, monkeypatch, enabled):
    cli_without_profile(tmp_path, monkeypatch, enabled, '--atomic-diagnostics')
