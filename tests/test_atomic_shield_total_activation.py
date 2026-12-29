"""Complete shield certificates require their own explicit development opt-in."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from native_pc import native_hook_source
from native_pc.legacy_profiles import atomic_shield_total
from test_atomic_ledger_build_flag import _inputs, package
from test_atomic_nominal_result_activation import installed_manifest
from test_native_hooks_package import fake_build_environment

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


def test_false_keeps_the_existing_native_source_and_frozen_environment_shape(monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    environment = native_hook_source._effective_native_environment()
    _, old = native_hook_source._native_source(ROOT, None)
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '0')
    _, off = native_hook_source._native_source(ROOT, None)
    assert off == old and PREFIX not in off
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '1')
    _, on = native_hook_source._native_source(ROOT, None)
    assert on.count(PREFIX) == 1 and on.replace(PREFIX, '', 1) == off
    assert native_hook_source._effective_native_environment() == environment


@pytest.mark.parametrize('enabled', [False, True])
def test_frida_submits_the_same_total_flag_without_bypassing_game_version(monkeypatch, enabled):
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
            self.callback({'type': 'send', 'payload': {'ready': True}}, None)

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
    monkeypatch.setattr(observer, '_probe_source', lambda: '// owned fixture')
    observer.start()
    assert seen == ['globalThis.arkdpsAtomicLedgerWire = true;\n'
                    'globalThis.arkdpsAtomicHpMain = true;\n'
                    'globalThis.arkdpsAtomicNominalResult = true;\n'
                    + (PREFIX if enabled else '') + '// owned fixture']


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
    with pytest.raises(ValueError):
        package.build(tmp_path / 'out', version='1.0.0', **options)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('enabled', [False, True])
def test_tiny_standard_dev_package_projects_only_the_requested_total_capability(tmp_path, monkeypatch, enabled):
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
    monkeypatch.setattr(package, 'verify_native_hooks_release', lambda *args, **kwargs: seen.update(kwargs) or {'verified': True})
    bundle = package.build(tmp_path / 'out', version='1.0.0', dev_label='26', atomic_hp_main=True,
        atomic_nominal_result=True, atomic_shield_total=enabled, python_zip=env.python_zip, frida_wheel=wheel,
        frida_server=server, frida_server_license=license_file, native_hook_dll=env.dll)
    manifest = json.loads((bundle / 'metadata/release.json').read_text(encoding='utf-8'))
    assert manifest['atomic_hp_main'] is manifest['atomic_nominal_result'] is manifest['atomic_ledger_wire'] is True
    assert manifest['dev_build_label'] == '26' and 'update_protocol' not in manifest
    expected = dict(expected_atomic=True, expected_atomic_hp_main=True, expected_atomic_nominal_result=True)
    if enabled:
        assert manifest['atomic_shield_total'] is True
        expected['expected_atomic_shield_total'] = True
    else:
        assert 'atomic_shield_total' not in manifest and manifest['atomic_hp_core'] is True
    assert seen == expected and atomic_shield_total(bundle / 'collector') is enabled
    assert f'capability {6 if enabled else 5}' in (bundle / 'README.txt').read_text(encoding='utf-8-sig')


@pytest.mark.parametrize('enabled', [False, True])
def test_offline_startup_projection_adds_no_total_field_when_false(tmp_path, monkeypatch, enabled):
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        replies = [dict(kind='hello', ok=True, result=dict(frida=package.FRIDA_VERSION, native_hook_candidate=None)),
                   dict(kind='snapshot', ok=True, state=dict(effective_connection_config=dict(
                       platform='native_pc', native_pc_event_backend='native'))), dict(kind='bye', ok=True)]
        return SimpleNamespace(stdout='\n'.join(json.dumps(reply) for reply in replies), returncode=0)

    monkeypatch.setattr(package.subprocess, 'run', run)
    receipt = package.verify_native_hooks_release(tmp_path / 'bundle', tmp_path / 'inputs', {},
        expected_atomic=True, expected_atomic_hp_main=True, expected_atomic_nominal_result=True,
        expected_atomic_shield_total=enabled)
    assert ('from native_pc.internal_entry import atomic_shield_total\n' in calls[0][-1]) is enabled
    assert ('atomic_shield_total' in receipt) is enabled
    if enabled:
        assert receipt['atomic_shield_total'] is True
    assert receipt['game_connected'] is receipt['desktop_started'] is False


@pytest.mark.parametrize('enabled', [False, True])
def test_cli_default_does_not_add_a_new_build_keyword(tmp_path, monkeypatch, enabled):
    calls = []
    monkeypatch.setattr(package, 'build', lambda output, **kwargs: calls.append(kwargs))
    argv = ['package_windows.py', '--output', str(tmp_path / 'out'), '--version', '1.0.0',
            '--dev-label', '26', '--atomic-hp-main', '--atomic-nominal-result']
    if enabled:
        argv.append('--atomic-shield-total')
    monkeypatch.setattr(sys, 'argv', argv)
    package.main()
    assert calls[0]['atomic_hp_main'] is calls[0]['atomic_nominal_result'] is True
    assert ('atomic_shield_total' in calls[0]) is enabled
    if enabled:
        assert calls[0]['atomic_shield_total'] is True


def test_hp_core_package_does_not_inherit_the_full_native_graph(monkeypatch, tmp_path):
    monkeypatch.setenv('ARKDPS_ATOMIC_SHIELD_TOTAL', '1')
    root = installed_manifest(tmp_path, atomic_hp_main=True, atomic_nominal_result=True,
                              dev_build_label='35', atomic_hp_core=True)
    assert atomic_shield_total(root) is False
    from native_pc.internal_entry import atomic_diagnostics
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', '1')
    assert atomic_diagnostics(root) is False
    root = installed_manifest(tmp_path / 'conflict', atomic_hp_main=True, atomic_nominal_result=True,
                              dev_build_label='35', atomic_hp_core=True, atomic_shield_total=True)
    with pytest.raises(ValueError, match='mutually exclusive'):
        atomic_shield_total(root)
