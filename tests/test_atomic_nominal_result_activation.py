"""Legacy nominal result settings remain testable but cannot select a live profile."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
import mumu_arm64_fakes as arm
from mumu import cloak as process_cloak

from native_pc.legacy_profiles import atomic_nominal_result
from native_pc import native_hook_source
from test_atomic_ledger_build_flag import cli_without_profile, embedded_smoke, package, standard_package


ROOT = Path(__file__).resolve().parents[1]
NOMINAL_PREFIX = 'globalThis.arkdpsAtomicNominalResult = true;\n'


@pytest.fixture(autouse=True)
def isolated_development_flags(monkeypatch):
    for name in ('ARKDPS_ATOMIC_HP_MAIN', 'ARKDPS_ATOMIC_LEDGER_WIRE', 'ARKDPS_ATOMIC_NOMINAL_RESULT'):
        monkeypatch.delenv(name, raising=False)


def installed_manifest(tmp_path, **values):
    root = tmp_path / 'install' / 'collector'
    root.mkdir(parents=True)
    metadata = root.parent / 'metadata'
    metadata.mkdir()
    (metadata / 'release.json').write_text(json.dumps(values), encoding='utf-8')
    return root


@pytest.mark.parametrize('value,expected', [(True, True), (False, False), (1, False),
                                          ('true', False), (None, False), ({}, False)])
def test_manifest_requires_literal_boolean(tmp_path, value, expected):
    root = installed_manifest(tmp_path, atomic_hp_main=True, dev_build_label='26', atomic_nominal_result=value)
    assert atomic_nominal_result(root) is expected


@pytest.mark.parametrize('value', [None, False, 1, 'true'])
def test_manifest_cannot_request_nominal_without_main(tmp_path, value):
    root = installed_manifest(tmp_path, atomic_hp_main=value, dev_build_label='26', atomic_nominal_result=True)
    with pytest.raises(ValueError, match='atomic HP main'):
        atomic_nominal_result(root)


@pytest.mark.parametrize('label', [None, True, 26, '', '0', '01', 'dev.26', '1000000000'])
def test_installed_nominal_requires_valid_development_label(tmp_path, label):
    root = installed_manifest(tmp_path, atomic_hp_main=True, dev_build_label=label, atomic_nominal_result=True)
    with pytest.raises(ValueError, match='labeled development'):
        atomic_nominal_result(root)


@pytest.mark.parametrize('value,expected', [('1', True), ('0', False), ('true', False), ('', False)])
def test_checkout_requires_explicit_environment_opt_in(tmp_path, monkeypatch, value, expected):
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', value)
    assert atomic_nominal_result(tmp_path) is expected


def test_environment_cannot_promote_an_installed_public_build(tmp_path, monkeypatch):
    root = installed_manifest(tmp_path, atomic_hp_main=False)
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    with pytest.raises(ValueError, match='labeled development'):
        atomic_nominal_result(root)


def test_environment_nominal_alone_cannot_enable_main(tmp_path, monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    with pytest.raises(ValueError, match='atomic HP main'):
        atomic_nominal_result(tmp_path)


def test_legacy_nominal_flag_leaves_source_and_environment_unchanged(monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    environment = native_hook_source._effective_native_environment()
    _, old = native_hook_source._native_source(ROOT, None)
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '0')
    _, off = native_hook_source._native_source(ROOT, None)
    assert off == old
    assert NOMINAL_PREFIX not in off
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    _, on = native_hook_source._native_source(ROOT, None)
    assert on == off and NOMINAL_PREFIX not in on
    assert native_hook_source._effective_native_environment() == environment


@pytest.mark.parametrize('enabled', [False, True])
def test_frida_ignores_nominal_flag_and_keeps_version_guard(monkeypatch, enabled):
    import event_observer as module
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    if enabled:
        monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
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
    assert seen == []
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
    {'atomic_nominal_result': 1}, {'atomic_nominal_result': 'true'}, {'atomic_nominal_result': None},
    {'atomic_nominal_result': True},
    {'atomic_nominal_result': True, 'dev_label': '26'},
    {'atomic_nominal_result': True, 'atomic_hp_main': True},
    {'atomic_nominal_result': True, 'atomic_hp_main': 1, 'dev_label': '26'},
    {'atomic_nominal_result': True, 'atomic_hp_main': True, 'dev_label': '26', 'with_events': False},
    {'atomic_nominal_result': True, 'atomic_hp_main': True, 'dev_label': '26', 'internal_backend': True},
    {'atomic_nominal_result': True, 'atomic_hp_main': True, 'dev_label': '26', 'with_native_hooks': True},
    {'atomic_nominal_result': True, 'atomic_hp_main': True, 'dev_label': '26', 'with_native_events': True},
])
def test_invalid_package_opt_in_fails_before_any_build_or_inputs(tmp_path, monkeypatch, options):
    monkeypatch.setattr(package, 'candidate_head', lambda root: pytest.fail('candidate/build reached'))
    with pytest.raises(TypeError, match="unexpected keyword argument 'atomic_"):
        package.build(tmp_path / 'out', version='1.0.0', **options)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('enabled', [False, True])
def test_nominal_result_profile_absent_from_standard_dev_package(tmp_path, monkeypatch, enabled):
    standard_package(tmp_path, monkeypatch, '26', atomic_nominal_result=enabled, atomic_hp_main=True)


@pytest.mark.parametrize('enabled', [False, True])
def test_embedded_smoke_cannot_reactivate_nominal_result(tmp_path, monkeypatch, enabled):
    embedded_smoke(tmp_path, monkeypatch, expected_atomic_nominal_result=enabled)


@pytest.mark.parametrize('enabled', [False, True])
def test_cli_does_not_accept_nominal_result(tmp_path, monkeypatch, enabled):
    cli_without_profile(tmp_path, monkeypatch, enabled, '--atomic-nominal-result')
