"""A --atomic-ledger-wire build declares the key; a default build never does."""
import json
import zipfile

import test_native_hooks_package as base
from test_native_hooks_package import fake_build_environment

# Reuse the packager instance the shared fixtures monkeypatch (candidate_head,
# pinned_input, subprocess, staging) so this test exercises the same module.
package = base.package


def _inputs(tmp_path):
    wheel = tmp_path / 'frida.whl'
    with zipfile.ZipFile(wheel, 'w') as stream:
        stream.writestr('frida/__init__.py', '# owned fixture')
    server, license_file = tmp_path / 'server.xz', tmp_path / 'COPYING'
    server.write_bytes(b'owned-server')
    license_file.write_bytes(b'owned-license')
    return wheel, server, license_file


def test_atomic_ledger_flag_writes_manifest_key(tmp_path, monkeypatch):
    env = fake_build_environment(tmp_path, monkeypatch)
    wheel, server, license_file = _inputs(tmp_path)
    (env.root / 'vendor/frida/COPYING').write_text('owned Gadget license')
    monkeypatch.setattr(package, 'pinned_input', lambda path, **kw: path)
    monkeypatch.setattr(package, 'check', lambda *a: None)

    def gadget(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'FridaGadget.dll').write_bytes(b'owned-gadget')
    monkeypatch.setattr(package, 'stage_gadget', gadget)
    seen = {}
    def verify(*args, **kwargs):
        seen.update(kwargs)
        return {'verified': True}
    monkeypatch.setattr(package, 'verify_native_hooks_release', verify)
    output = tmp_path / 'output'
    bundle = package.build(output, version='1.0.0', dev_label='7', python_zip=env.python_zip, frida_wheel=wheel,
        frida_server=server, frida_server_license=license_file, native_hook_dll=env.dll,
        atomic_ledger_wire=True)
    release = json.loads((bundle / 'metadata/release.json').read_text())
    assert release['atomic_ledger_wire'] is True
    assert package.release_notes.NOTES_PATH not in release['files']
    assert 'update_protocol' not in release
    # The acceptance probe verifies the same declaration the probe will read.
    assert seen.get('expected_atomic') is True
    readme = (bundle / 'README.txt').read_text(encoding='utf-8-sig')
    assert '原子结算账本' in readme and '调试模式' in readme


def test_atomic_ledger_flag_absent_by_default(tmp_path, monkeypatch):
    env = fake_build_environment(tmp_path, monkeypatch)
    wheel, server, license_file = _inputs(tmp_path)
    (env.root / 'vendor/frida/COPYING').write_text('owned Gadget license')
    monkeypatch.setattr(package, 'pinned_input', lambda path, **kw: path)
    monkeypatch.setattr(package, 'check', lambda *a: None)

    def gadget(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'FridaGadget.dll').write_bytes(b'owned-gadget')
    monkeypatch.setattr(package, 'stage_gadget', gadget)
    seen = {}
    def verify(*args, **kwargs):
        seen.update(kwargs)
        return {'verified': True}
    monkeypatch.setattr(package, 'verify_native_hooks_release', verify)
    notes = base.install_fixture_notes(monkeypatch)
    bundle = package.build(tmp_path / 'output', version=notes.TEST_VERSION, test_release_notes=True,
                           python_zip=env.python_zip, frida_wheel=wheel,
        frida_server=server, frida_server_license=license_file, native_hook_dll=env.dll)
    release = json.loads((bundle / 'metadata/release.json').read_text())
    assert 'atomic_ledger_wire' not in release
    assert notes.NOTES_PATH in release['files']
    assert seen.get('expected_atomic') is False
    assert '原子结算账本' not in (bundle / 'README.txt').read_text(encoding='utf-8-sig')
