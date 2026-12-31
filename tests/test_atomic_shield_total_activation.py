"""Legacy shield total settings remain testable but cannot select a live profile."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
import mumu_arm64_fakes as arm
from mumu import cloak as process_cloak

from native_pc import native_hook_source
from native_pc.legacy_profiles import atomic_shield_total
from test_atomic_ledger_build_flag import cli_without_profile, embedded_smoke, package, standard_package
from test_atomic_nominal_result_activation import installed_manifest

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'globalThis.arkdpsAtomicShieldTotal = true;\n'


@pytest.fixture(autouse=True)
def isolated_flags(monkeypatch):
    for name in ('ARKDPS_ATOMIC_HP_MAIN', 'ARKDPS_ATOMIC_LEDGER_WIRE',
                 'ARKDPS_ATOMIC_NOMINAL_RESULT', 'ARKDPS_ATOMIC_SHIELD_TOTAL'):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize('value,expected', [(True, True), (False, False), (1, False),
                                          ('true', False), (None, False), ({}, False)])
def test_only_literal_manifest_true_can_enable_total(tmp_path, value, expected):
    root = installed_manifest(tmp_path, atomic_hp_main=True, atomic_nominal_result=True,
                              dev_build_label='26', atomic_shield_total=value)
    assert atomic_shield_total(root) is expected


@pytest.mark.parametrize('main,nominal', [(False, False), (True, False), (False, True),
                                        (1, True), (True, 1), ('true', True), (True, 'true')])
def test_total_cannot_enable_its_dependent_capabilities(tmp_path, main, nominal):
    root = installed_manifest(tmp_path, atomic_hp_main=main, atomic_nominal_result=nominal,
                              dev_build_label='26', atomic_shield_total=True)
    with pytest.raises(ValueError, match='requires'):
        atomic_shield_total(root)


@pytest.mark.parametrize('label', [None, True, 26, '', '0', '01', 'dev.26', '1000000000'])
def test_installed_total_requires_a_valid_development_label(tmp_path, label):
    root = installed_manifest(tmp_path, atomic_hp_main=True, atomic_nominal_result=True,
                              dev_build_label=label, atomic_shield_total=True)
    with pytest.raises(ValueError, match='labeled development'):
        atomic_shield_total(root)


@pytest.mark.parametrize('value,expected', [('1', True), ('0', False), ('true', False), ('', False)])
def test_checkout_environment_requires_all_three_explicit_opt_ins(tmp_path, monkeypatch, value, expected):
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', value)
    assert atomic_shield_total(tmp_path) is expected


@pytest.mark.parametrize('enabled', [(), ('ARKDPS_ATOMIC_HP_MAIN',), ('ARKDPS_ATOMIC_NOMINAL_RESULT',)])
def test_environment_total_alone_does_not_infer_dependencies(tmp_path, monkeypatch, enabled):
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '1')
    for name in enabled:
        monkeypatch.setenv(name, '1')
    with pytest.raises(ValueError, match='requires'):
        atomic_shield_total(tmp_path)


def test_environment_cannot_upgrade_an_installed_public_build(tmp_path, monkeypatch):
    root = installed_manifest(tmp_path, atomic_hp_main=False, atomic_nominal_result=False)
    for name in ('ARKDPS_ATOMIC_HP_MAIN', 'ARKDPS_ATOMIC_NOMINAL_RESULT', 'ARKDPS_ATOMIC_SHIELD_TOTAL'):
        monkeypatch.setenv(name, '1')
    with pytest.raises(ValueError, match='labeled development'):
        atomic_shield_total(root)


def test_legacy_total_flag_leaves_source_and_environment_unchanged(monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    environment = native_hook_source._effective_native_environment()
    _, old = native_hook_source._native_source(ROOT, None)
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '0')
    _, off = native_hook_source._native_source(ROOT, None)
    assert off == old and PREFIX not in off
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '1')
    _, on = native_hook_source._native_source(ROOT, None)
    assert on == off and PREFIX not in on
    assert native_hook_source._effective_native_environment() == environment


@pytest.mark.parametrize('enabled', [False, True])
def test_frida_ignores_total_flag_and_keeps_version_guard(monkeypatch, enabled):
    import event_observer as module
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    if enabled:
        monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '1')
    monkeypatch.setitem(sys.modules, 'frida', SimpleNamespace(__version__='17.26.1'))
    seen = []

    class Script:
        def on(self, kind, callback):
            self.callback = callback

        def load(self):
            self.callback({'type': 'send', 'payload': arm.ready()}, None)

    class Session:
        is_detached = False

        def on(self, *args):
            pass

        def create_script(self, source):
            seen.append(source)
            return Script()

    diagnostics = SimpleNamespace(connection_ok=True, version_status=module.VersionStatus.INCOMPATIBLE)
    observer = module.FridaEventObserver(SimpleNamespace(diagnostics=diagnostics), None)
    monkeypatch.setattr(observer, '_attach_session', lambda _: pytest.fail('incompatible game attached'))
    with pytest.raises(RuntimeError):
        observer.start()
    diagnostics.version_status = module.VersionStatus.COMPATIBLE
    observer = module.FridaEventObserver(SimpleNamespace(diagnostics=diagnostics), None)
    monkeypatch.setattr(observer, '_attach_session', lambda _: Session())
    arm.install(monkeypatch, observer.collector)
    def owned_source():
        observer._configuration = dict(pid=123, writer=arm.ready()['native_writer_sha256'])
        return '// owned fixture'
    monkeypatch.setattr(observer, '_probe_source', owned_source)
    observer.start()
    assert [source for source in seen if source != process_cloak.source()] == ['// owned fixture']


@pytest.mark.parametrize('options', [
    {'atomic_shield_total': 1}, {'atomic_shield_total': 'true'}, {'atomic_shield_total': None},
    {'atomic_shield_total': True}, {'atomic_shield_total': True, 'dev_label': '26'},
    {'atomic_shield_total': True, 'atomic_hp_main': True, 'dev_label': '26'},
    {'atomic_shield_total': True, 'atomic_nominal_result': True, 'dev_label': '26'},
    {'atomic_shield_total': True, 'atomic_hp_main': True, 'atomic_nominal_result': True},
    {'atomic_shield_total': True, 'atomic_hp_main': 1, 'atomic_nominal_result': True, 'dev_label': '26'},
    {'atomic_shield_total': True, 'atomic_hp_main': True, 'atomic_nominal_result': 1, 'dev_label': '26'},
    *[dict(atomic_shield_total=True, atomic_hp_main=True, atomic_nominal_result=True, dev_label='26', **variant)
      for variant in ({'with_events': False}, {'internal_backend': True}, {'with_native_events': True},
                      {'with_native_hooks': True})],
])
def test_invalid_package_options_fail_before_inputs_or_build(tmp_path, monkeypatch, options):
    monkeypatch.setattr(package, 'candidate_head', lambda _: pytest.fail('build or input reached'))
    with pytest.raises(TypeError, match="unexpected keyword argument 'atomic_"):
        package.build(tmp_path / 'out', version='1.0.0', **options)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('enabled', [False, True])
def test_shield_total_profile_absent_from_standard_dev_package(tmp_path, monkeypatch, enabled):
    standard_package(tmp_path, monkeypatch, '26', atomic_shield_total=enabled, atomic_hp_main=True, atomic_nominal_result=True)


@pytest.mark.parametrize('enabled', [False, True])
def test_embedded_smoke_cannot_reactivate_shield_total(tmp_path, monkeypatch, enabled):
    embedded_smoke(tmp_path, monkeypatch, expected_atomic_shield_total=enabled)


@pytest.mark.parametrize('enabled', [False, True])
def test_cli_does_not_accept_shield_total(tmp_path, monkeypatch, enabled):
    cli_without_profile(tmp_path, monkeypatch, enabled, '--atomic-shield-total')


def test_hp_core_package_does_not_inherit_the_full_native_graph(monkeypatch, tmp_path):
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '1')
    root = installed_manifest(tmp_path, atomic_hp_main=True, atomic_nominal_result=True,
                              dev_build_label='35', atomic_hp_core=True)
    assert atomic_shield_total(root) is False
    from native_pc.legacy_profiles import atomic_diagnostics
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', '1')
    assert atomic_diagnostics(root) is False
    root = installed_manifest(tmp_path / 'conflict', atomic_hp_main=True, atomic_nominal_result=True,
                              dev_build_label='35', atomic_hp_core=True, atomic_shield_total=True)
    with pytest.raises(ValueError, match='mutually exclusive'):
        atomic_shield_total(root)
