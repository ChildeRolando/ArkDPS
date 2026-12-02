from types import SimpleNamespace

import pytest

from collector import Collector, UnsupportedVersion
from connection import VersionStatus
from tools.enemy_health.android_runtime_build import CERTIFIED_ANDROID_BUILDS, read_android_fingerprint


def stub(version, build, *, metadata=None):
    calls = []
    commands = []

    def shell(command, timeout):
        commands.append(command)
        if command.startswith('dumpsys package '):
            return 'versionName=' + version
        if command.startswith('pm path '):
            return 'package:/data/app/~~abc=/com.hypergryph.arknights-xyz=/base.apk'
        assert 'set -o pipefail' in command
        assert 'lib/arm64-v8a/libil2cpp.so' in command
        assert 'global-metadata.dat' in command
        return f'{build.il2cpp_sha256}  -\n{metadata or build.metadata_sha256}  -\n'

    mc = SimpleNamespace(process_instance=(1, 2), pid=123, package='com.hypergryph.arknights',
                         shell=shell, channel=lambda: object())
    collector = Collector.__new__(Collector)
    collector.log = lambda *args: None
    collector.core = SimpleNamespace(mc=mc, connect=lambda: calls.append('transport'),
                                     select_android_layout=lambda version: calls.append(version))
    collector.locate_battle = lambda **kwargs: calls.append('locate')
    collector._check_process_identity = lambda: calls.append('check_process')
    return collector, calls, commands


@pytest.mark.parametrize('locate', [False, True])
@pytest.mark.parametrize('build', CERTIFIED_ANDROID_BUILDS)
def test_prebattle_connection_checks_the_build_even_if_the_display_version_changes(locate, build):
    collector, calls, _ = stub('2.8.99', build)
    collector.connect(locate=locate)
    assert collector.diagnostics.version_status == VersionStatus.COMPATIBLE
    assert collector.diagnostics.version_actual == '2.8.99'
    assert collector.diagnostics.version_expected == build.reference_version
    assert collector.android_build == build
    assert collector.core.read_instance_uids
    assert calls == ['transport', 'check_process', build.reference_version] + (['locate'] if locate else [])


def test_prebattle_observer_cannot_use_a_changed_build_with_a_known_version():
    build = CERTIFIED_ANDROID_BUILDS[0]
    collector, calls, _ = stub(build.reference_version, build, metadata='a' * 64)
    with pytest.raises(UnsupportedVersion):
        collector.connect(locate=False)
    assert collector.diagnostics.version_status is VersionStatus.INCOMPATIBLE
    assert collector.diagnostics.code == 'android_build_unsupported'
    assert calls == ['transport']


def test_android_fingerprint_refuses_invalid_package_paths():
    commands = []

    def shell(command, timeout):
        commands.append(command)
        return "package:/data/app/'$(command)'/base.apk"

    assert read_android_fingerprint(shell, 'com.hypergryph.arknights') is None
    assert commands == ['pm path com.hypergryph.arknights']
