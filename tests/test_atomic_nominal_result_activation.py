"""The new nominal proof is an explicit development capability, never a setting."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from native_pc.legacy_profiles import atomic_nominal_result
from native_pc import native_hook_source
from test_atomic_ledger_build_flag import _inputs, package
from test_native_hooks_package import fake_build_environment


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


def test_native_source_changes_only_for_explicit_true_without_changing_environment_tuple(monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN', '1')
    environment = native_hook_source._effective_native_environment()
    _, old = native_hook_source._native_source(ROOT, None)
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '0')
    _, off = native_hook_source._native_source(ROOT, None)
    assert off == old
    assert NOMINAL_PREFIX not in off
    monkeypatch.setenv('ARKDPS_ATOMIC_NOMINAL_RESULT', '1')
    _, on = native_hook_source._native_source(ROOT, None)
    assert on.replace(NOMINAL_PREFIX, '', 1) == off
    assert on.count(NOMINAL_PREFIX) == 1
    assert native_hook_source._effective_native_environment() == environment


@pytest.mark.parametrize('enabled', [False, True])
def test_frida_source_has_same_opt_in_and_keeps_version_guard(monkeypatch, enabled):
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
    assert seen == []
    diagnostics.version_status = module.VersionStatus.COMPATIBLE
    observer = module.FridaEventObserver(SimpleNamespace(diagnostics=diagnostics), None)
    monkeypatch.setattr(observer, '_attach_session', lambda _: Session())
    monkeypatch.setattr(observer, '_probe_source', lambda: '// owned fixture')
    observer.start()
    expected = ('globalThis.arkdpsAtomicLedgerWire = true;\n'
                'globalThis.arkdpsAtomicHpMain = true;\n'
                + (NOMINAL_PREFIX if enabled else '') + '// owned fixture')
    assert seen == [expected]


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
    with pytest.raises(ValueError):
        package.build(tmp_path / 'out', version='1.0.0', **options)
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('enabled', [False, True])
def test_tiny_package_propagates_development_opt_in_without_public_update(tmp_path, monkeypatch, enabled):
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
    monkeypatch.setattr(package, 'verify_native_hooks_release', lambda *a, **kw: seen.update(kw) or {'verified': True})
    bundle = package.build(tmp_path / 'out', version='1.0.0', dev_label='26', atomic_hp_main=True,
                           atomic_nominal_result=enabled, python_zip=env.python_zip, frida_wheel=wheel,
                           frida_server=server, frida_server_license=license_file, native_hook_dll=env.dll)
    manifest = json.loads((bundle / 'metadata/release.json').read_text(encoding='utf-8'))
    assert manifest['atomic_hp_main'] is manifest['atomic_ledger_wire'] is True
    assert manifest['dev_build_label'] == '26' and 'update_protocol' not in manifest
    expected = {'expected_atomic': True, 'expected_atomic_hp_main': True}
    if enabled:
        assert manifest['atomic_nominal_result'] is True
        expected['expected_atomic_nominal_result'] = True
    else:
        assert 'atomic_nominal_result' not in manifest
    assert seen == expected
    assert atomic_nominal_result(bundle / 'collector') is enabled
    readme = (bundle / 'README.txt').read_text(encoding='utf-8-sig')
    assert f'capability {5 if enabled else 4}' in readme


@pytest.mark.parametrize('enabled', [False, True])
def test_offline_startup_receipt_only_adds_new_capability_when_requested(tmp_path, monkeypatch, enabled):
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        replies = [dict(kind='hello', ok=True, result=dict(frida=package.FRIDA_VERSION, native_hook_candidate=None)),
                   dict(kind='snapshot', ok=True, state=dict(effective_connection_config=dict(
                       platform='native_pc', native_pc_event_backend='native'))), dict(kind='bye', ok=True)]
        return SimpleNamespace(stdout='\n'.join(json.dumps(value) for value in replies), returncode=0)

    monkeypatch.setattr(package.subprocess, 'run', run)
    receipt = package.verify_native_hooks_release(tmp_path / 'bundle', tmp_path / 'inputs', {},
        expected_atomic=True, expected_atomic_hp_main=True, expected_atomic_nominal_result=enabled)
    assert ('from native_pc.internal_entry import atomic_nominal_result\n' in calls[0][-1]) is enabled
    assert ('atomic_nominal_result' in receipt) is enabled
    if enabled:
        assert receipt['atomic_nominal_result'] is True
    assert receipt['game_connected'] is receipt['desktop_started'] is False


@pytest.mark.parametrize('enabled', [False, True])
def test_cli_propagates_true_and_keeps_old_kwargs_when_false(tmp_path, monkeypatch, enabled):
    calls = []
    monkeypatch.setattr(package, 'build', lambda output, **kwargs: calls.append(kwargs))
    args = ['package_windows.py', '--output', str(tmp_path / 'out'), '--atomic-hp-main', '--dev-label', '26']
    if enabled:
        args.append('--atomic-nominal-result')
    monkeypatch.setattr(sys, 'argv', args)
    package.main()
    assert calls[0]['atomic_hp_main'] is True
    assert ('atomic_nominal_result' in calls[0]) is enabled
    if enabled:
        assert calls[0]['atomic_nominal_result'] is True
