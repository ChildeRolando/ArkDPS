"""A development build keeps the baseline version and never looks like a release."""
import json
import zipfile

import pytest

import test_native_hooks_package as base
from test_native_hooks_package import fake_build_environment

package = base.package


def _prepare(tmp_path, monkeypatch):
    env = fake_build_environment(tmp_path, monkeypatch)
    wheel = tmp_path / 'frida.whl'
    with zipfile.ZipFile(wheel, 'w') as stream:
        stream.writestr('frida/__init__.py', '# owned fixture')
    server, license_file = tmp_path / 'server.xz', tmp_path / 'COPYING'
    server.write_bytes(b'owned-server')
    license_file.write_bytes(b'owned-license')
    (env.root / 'vendor/frida/COPYING').write_text('owned Gadget license')
    monkeypatch.setattr(package, 'pinned_input', lambda path, **kw: path)
    monkeypatch.setattr(package, 'check', lambda *a: None)

    def gadget(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'FridaGadget.dll').write_bytes(b'owned-gadget')
    monkeypatch.setattr(package, 'stage_gadget', gadget)
    monkeypatch.setattr(package, 'verify_native_hooks_release', lambda *a, **kw: {'verified': True})
    return env, wheel, server, license_file


def test_dev_build_keeps_baseline_version_and_tags_the_label(tmp_path, monkeypatch):
    env, wheel, server, license_file = _prepare(tmp_path, monkeypatch)
    output = tmp_path / 'output'
    bundle = package.build(output, version='1.0.0', python_zip=env.python_zip, frida_wheel=wheel,
        frida_server=server, frida_server_license=license_file, native_hook_dll=env.dll,
        dev_label='7')
    release = json.loads((bundle / 'metadata/release.json').read_text())
    # The manifest version is the untouched baseline; the label is separate.
    assert release['version'] == '1.0.0'
    assert release['dev_build_label'] == '7'
    # A development build is not updatable: no update protocol / layer paths.
    assert 'update_protocol' not in release
    assert 'update_shared_paths' not in release
    assert release['pc_settlement_version'] == 8 and 'atomic_ledger_wire' not in release
    archive = output / 'ArkDPS-1.0.0-dev.7-win-x64.zip'
    assert archive.is_file()
    assert not (output / 'ArkDPS-1.0.0-dev.7-win-x64-update.zip').exists()
    readme = (bundle / 'README.txt').read_text(encoding='utf-8-sig')
    assert 'ArkDPS 1.0.0-dev.7' in readme


def test_dev_label_refuses_to_consume_an_rc_version(tmp_path, monkeypatch):
    env, wheel, server, license_file = _prepare(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match='must not consume an rc version'):
        package.build(tmp_path / 'output', version='1.0.0-rc.58', python_zip=env.python_zip,
            frida_wheel=wheel, frida_server=server, frida_server_license=license_file,
            native_hook_dll=env.dll, dev_label='7')


def test_dev_label_must_be_a_small_integer(tmp_path, monkeypatch):
    env, wheel, server, license_file = _prepare(tmp_path, monkeypatch)
    for bad in ('', 'v7', '-1', '0', 'abc', 7):
        with pytest.raises(ValueError, match='dev-label'):
            package.build(tmp_path / 'output', version='1.0.0', python_zip=env.python_zip,
                frida_wheel=wheel, frida_server=server, frida_server_license=license_file,
                native_hook_dll=env.dll, dev_label=bad)


def test_archive_name_tags_dev_label():
    assert package.archive_name('1.0.0', True, dev_label='12') == 'ArkDPS-1.0.0-dev.12-win-x64.zip'
    assert package.archive_name('1.0.0', True) == 'ArkDPS-1.0.0-win-x64.zip'
