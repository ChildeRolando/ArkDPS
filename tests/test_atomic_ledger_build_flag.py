"""Standard and development builds use one PC writer. Legacy flags must be absent."""
import json
import sys
from types import SimpleNamespace

import pytest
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


def standard_package(tmp_path, monkeypatch, label=None, **retired):
    """Reject the old API before any build, then exercise a real combined build."""
    output = tmp_path / 'output'
    if retired:
        with pytest.raises(TypeError, match="unexpected keyword argument 'atomic_"):
            package.build(output, version='1.0.0', dev_label=label, **retired)
        assert not output.exists()
    env = fake_build_environment(tmp_path, monkeypatch)
    wheel, server, license_file = _inputs(tmp_path)
    (env.root / 'vendor/frida/COPYING').write_text('owned Gadget license')
    monkeypatch.setattr(package, 'pinned_input', lambda path, **kw: path)
    monkeypatch.setattr(package, 'check', lambda *a: None)

    def gadget(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination / 'FridaGadget.dll').write_bytes(b'owned-gadget')

    monkeypatch.setattr(package, 'stage_gadget', gadget)
    seen = []

    def verify(bundle, inputs, environment):
        seen.append(json.loads((bundle / 'metadata/release.json').read_bytes()))
        return {'verified': True}

    monkeypatch.setattr(package, 'verify_native_hooks_release', verify)
    options = dict(version='1.0.0', dev_label=label)
    if not label:
        notes = base.install_fixture_notes(monkeypatch)
        options = dict(version=notes.TEST_VERSION, test_release_notes=True)
    bundle = package.build(output, **options, python_zip=env.python_zip, frida_wheel=wheel,
                           frida_server=server, frida_server_license=license_file, native_hook_dll=env.dll)
    release = json.loads((bundle / 'metadata/release.json').read_bytes())
    assert seen == [release]
    assert release['pc_settlement_version'] == 8
    assert release['mumu_native_events'] == package.android_capture.component(release['files'])
    assert release['mumu_native_events']['settlement_version'] == 8
    assert not any(k.startswith('atomic_') for k in release)
    assert release.get('dev_build_label') == label
    assert ('update_protocol' in release) is (not label)
    assert (package.release_notes.NOTES_PATH in release['files']) is (not label)
    for item in ('atomic_hp.py', 'atomic_components.py', 'atomic_resources.py',
                 'event_probe_runtime.js', 'native_publication.py', 'mumu/arm64.js',
                 'mumu/cloak.py', 'mumu/cloak.js', *package.android_capture.PAYLOAD):
        assert 'collector/' + item in release['files']
    for item in ('mumu/event_probe_runtime.js', 'mumu/event_probe_store.js', 'event_probe_android2791.js',
                 'event_probe_legacy.js', 'native_pc/legacy_profiles.py',
                 'native_pc/atomic_support_catalog.json', 'event_probe_study.js'):
        assert 'collector/' + item not in release['files']
    readme = (bundle / 'README.txt').read_text(encoding='utf-8-sig')
    assert '逐击账本' in readme and 'MuMu' in readme and '星号' in readme
    return bundle


def embedded_smoke(tmp_path, monkeypatch, **retired):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        replies = [dict(kind='hello', ok=True, result=dict(frida=package.FRIDA_VERSION)),
                   dict(kind='snapshot', ok=True, state=dict(effective_connection_config=dict(
                       platform='native_pc', native_pc_event_backend=command[-1]))), dict(kind='bye', ok=True)]
        return SimpleNamespace(stdout='\n'.join(json.dumps(reply) for reply in replies), returncode=0)

    monkeypatch.setattr(package.subprocess, 'run', run)
    args = tmp_path / 'bundle', tmp_path / 'inputs', {}
    with pytest.raises(TypeError, match="unexpected keyword argument 'expected_atomic"):
        package.verify_native_hooks_release(*args, **retired)
    assert calls == []
    receipt = package.verify_native_hooks_release(*args)
    assert len(calls) == 3
    assert [call[-2:] for call in calls[1:]] == [
        ['--native-pc-event-backend', 'frida'], ['--native-pc-event-backend', 'native']]
    assert receipt['verified_backends'] == ['frida', 'native']
    assert 'assert pc_ledger_installed(root)' in calls[0][-1]
    assert "pc.audit()['settlement_writer'] == 'ledger'" in calls[0][-1]
    assert "android.assembled_sha256 == pc.assembled_sha256" in calls[0][-1]
    assert "android_material(root).writer == android.audit()" in calls[0][-1]
    assert receipt['pc_settlement_version'] == receipt['mumu_settlement_version'] == 8
    assert receipt['mumu_assembly_version'] == 6
    assert not any(k.startswith('atomic_') for k in receipt)
    assert receipt['game_connected'] is receipt['desktop_started'] is False


def cli_without_profile(tmp_path, monkeypatch, enabled, *removed):
    calls = []
    monkeypatch.setattr(package, 'build', lambda output, **kwargs: calls.append(kwargs))
    args = ['package_windows.py', '--output', str(tmp_path / 'out'), '--version', '1.0.0', '--dev-label', '31']
    monkeypatch.setattr(sys, 'argv', args + (list(removed) if enabled else []))
    if enabled:
        with pytest.raises(SystemExit) as failure:
            package.main()
        assert failure.value.code == 2 and not calls
    else:
        package.main()
        assert len(calls) == 1 and calls[0]['dev_label'] == '31'
        assert not any(k.startswith('atomic_') for k in calls[0])


def test_ledger_wire_switch_removed_from_development_builds(tmp_path, monkeypatch):
    standard_package(tmp_path, monkeypatch, '7', atomic_ledger_wire=True)


def test_pc_ledger_present_by_default_in_updateable_release(tmp_path, monkeypatch):
    standard_package(tmp_path, monkeypatch)


@pytest.mark.parametrize('defect', ['undeclared', 'v7', 'float', 'mixed', 'development',
                                    'atomic_resources.py', 'mumu/event_probe_runtime.js',
                                    'event_probe_legacy.js', 'event_probe_study.js',
                                    'native_pc/frida_capture.py', 'native_pc/native_hook_runtime.py',
                                    'missing-core', 'wrong-core', 'no-core-profile', 'mumu-v7', 'mumu-forged',
                                    'mumu/arm64.js', 'mumu/libarkdps_events.so', 'mumu/libarkdps_events.build.json'])
def test_release_rejects_consistent_archives_with_wrong_ledger(tmp_path, monkeypatch, defect):
    """Both archives, checksums and notes agree. The writer contract must still hold."""
    import verify_windows_release as gate

    bundle = standard_package(tmp_path, monkeypatch)
    manifest = json.loads((bundle / 'metadata/release.json').read_bytes())
    output = tmp_path / 'output'
    version = manifest['version']
    full = output / package.archive_name(version, True)
    name = 'collector/' + defect
    extra = b'non-production writer'
    if defect == 'undeclared':
        del manifest['pc_settlement_version']
    elif defect == 'v7':
        manifest['pc_settlement_version'] = 7
    elif defect == 'float':
        manifest['pc_settlement_version'] = 8.0
    elif defect == 'mixed':
        manifest['atomic_hit_evidence'] = True
    elif defect == 'development':
        manifest['dev_build_label'] = '49'
    elif defect == 'mumu-v7':
        manifest['mumu_native_events']['settlement_version'] = 7
    elif defect == 'mumu-forged':
        manifest['mumu_native_events']['sha256'] = '0' * 64
    elif defect == 'missing-core':
        name = manifest['native_pc_native_hooks']['path']
        del manifest['files'][name]
    elif defect == 'wrong-core':
        manifest['native_pc_native_hooks']['sha256'] = '0' * 64
    elif defect == 'no-core-profile':
        del manifest['native_pc_native_hooks']
    elif name in manifest['files']:
        del manifest['files'][name]
    else:
        manifest['files'][name] = gate.notes.sha256(extra)
    for path in (full, output / package.update_archive_name(full.name)):
        with zipfile.ZipFile(path) as original:
            files = {k: original.read(k) for k in original.namelist()}
        if name in manifest['files']:
            files['ArkDPS/' + name] = extra
        else:
            files.pop('ArkDPS/' + name, None)
        files['ArkDPS/metadata/release.json'] = json.dumps(manifest).encode()
        with zipfile.ZipFile(path, 'w') as archive:
            for key, data in files.items():
                archive.writestr(key, data)
        package.write_checksum(path, package.digest(path))
    with pytest.raises(ValueError, match='PC C8'):
        gate.verify_candidate(output, version, base.HEAD, test=True)
