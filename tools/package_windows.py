"""Build the isolated, non-updating PC ledger development candidate."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from release_identity import candidate_head
from native_pc.internal_entry import HOST_NAME, HOST_PATH
# The vendored upstream also owns a regular package named tools.
sys.path.insert(0, str(ROOT / 'tools'))
from frida_gadget_asset import stage_gadget, gadget_metadata
import release_notes
from game_assets import MANIFESTS, read_snapshot
from game_assets_update import stage_game_assets
from windows_manifest import verify_executable_manifest
DEFAULT_VERSION = '1.0.0-rc.69'
UPDATE_PROTOCOL = 1
PACKAGE_DIRECTORIES = {'collector', 'python', 'metadata', 'licenses'}
ExecutableName = 'ArkDPS.Desktop.exe'
PACKAGE_ROOT = {ExecutableName, 'README.txt', *PACKAGE_DIRECTORIES}
DOTNET_BUNDLE_PATH = 'collector/dotnet'
DOTNET_FRAMEWORKS = ('Microsoft.NETCore.App', 'Microsoft.WindowsDesktop.App')
PRODUCT_ICON = 'collector/assets/arkdps.ico'
SHARED_PREFIXES = ('python/', 'collector/vendor/frida/', 'collector/frida-server/',
                   'collector/assets/', DOTNET_BUNDLE_PATH + '/')
UPDATE_ARCHIVE_SUFFIX = '-update.zip'
PYTHON_URL = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip'
PYTHON_SHA256 = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
FRIDA_VERSION = '17.26.1'
FRIDA_SHA256 = 'f4f6875afed9f0c493af790b2b2d18fe9bfb379a35ecb708f14c2d4b15df6e1e'
FRIDA_SERVER_NAME = f'frida-server-{FRIDA_VERSION}-android-x86_64.xz'
FRIDA_SERVER_PATH = f'collector/frida-server/{FRIDA_SERVER_NAME}'
FRIDA_SERVER_URL = f'https://github.com/frida/frida/releases/download/{FRIDA_VERSION}/{FRIDA_SERVER_NAME}'
FRIDA_SERVER_SHA256 = 'b51775e3e8f897800fd9bcd1a57cf27014b29436b08cac1ef2c157c4611fd04e'
FRIDA_SERVER_LICENSE_NAME = 'frida-server-COPYING.txt'
FRIDA_SERVER_LICENSE_URL = f'https://raw.githubusercontent.com/frida/frida-core/{FRIDA_VERSION}/COPYING'
FRIDA_SERVER_LICENSE_SHA256 = '5ea1544b51a28bc823b03159190d4108f9fb4f4ef912389f5137c6d295e175b2'
# Update ZIPs omit these license files; the installed bundle already holds them.
SHARED_EXTRA = {'licenses/' + FRIDA_SERVER_LICENSE_NAME}
# Nothing Tk-shaped may reach the portable package: the panel is sealed and the
# WPF client renders every surface itself.
TK_MARKERS = ('tkinter', '_tkinter', '/tcl', 'tcl/', 'tk8.', 'tcl8.', 'tk86t', 'tcl86t')
BACKEND = ('desktop_bridge.py', 'battle_history.py', 'battle_lifecycle.py', 'battle_share.py', 'boss_catalog.py',
           'capture_cli.py', 'capture_battles.py', 'collection_session.py', 'collection_failures.py', 'collector.py', 'damage_settlement.py', 'atomic_hp.py', 'atomic_components.py', 'atomic_resources.py',
           'deployment_lifecycle.py', 'terminal_counters.py',
           'connection.py', 'desktop_audit.py', 'log_context.py', 'event_capture.py', 'event_probe.py', 'event_stream.py',
           'frida_provision.py', 'stack_capture.py', 'stack_capture.wprp', 'game_fps.py', 'game_fps_android.py',
           'character_catalog.py', 'enemy_telemetry.py', 'game_assets.py', 'layout_store.py', 'metrics.py', 'panel_model.py',
           'roster.py', 'snapshot_adapter.py', 'source_classification.py',
           'stage_names.py', 'stats_core.py', 'native_pc_collector.py',
           'event_probe_store.js', 'event_probe_native_pc.js', 'event_probe_autochess.js', 'event_probe_runtime.js',
           'multiplayer_battle.py', 'autochess_context.py')


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check(path, expected):
    if digest(path) != expected:
        raise ValueError('Package input SHA-256 mismatch: ' + str(path))


def write_checksum(path, sha256):
    path.with_name(path.name + '.sha256').write_text(
        f'{sha256}  {path.name}\n', encoding='ascii')


def pinned_input(path, *, destination, url, sha256):
    if path is None:
        path = destination
        urllib.request.urlretrieve(url, path)
    check(path, sha256)
    return path


def unpack(source, destination):
    """Reject traversal, absolute names, symlinks and compressed-file bombs."""
    destination.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(source) as archive:
        if sum(i.file_size for i in archive.infolist()) > 750 * 1024 * 1024:
            raise ValueError('Archive expands beyond limit')
        for item in archive.infolist():
            target = (destination / item.filename).resolve()
            if destination.resolve() not in target.parents or (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError('Unsafe archive member: ' + item.filename)
        archive.extractall(destination)


def assert_no_tk_files(names):
    """The manifest itself must prove no Tk/Tcl runtime or screenshot code shipped."""
    bad = sorted(name for name in names
                 if any(marker in name.lower() for marker in TK_MARKERS))
    if bad:
        raise RuntimeError('Sealed Tk artifacts in package: ' + ', '.join(bad))


def archive_name(version, with_events, *, internal_backend=False, with_native_events=False,
                 with_native_hooks=False, dev_label=None):
    if with_native_hooks:
        suffix = '-native-hooks-startup-test'
    elif internal_backend:
        suffix = '-internal-events'
    elif with_native_events:
        suffix = '-native-events'
    else:
        suffix = '' if with_events else '-snapshot'
    # A development build never consumes an rc number: its archive carries an
    # explicit dev label instead, so it cannot be mistaken for a release.
    tag = version if dev_label is None else f'{version}-dev.{dev_label}'
    return f'ArkDPS-{tag}-win-x64{suffix}.zip'


def update_archive_name(full_archive_name):
    """Name of the layered update ZIP derived from the full package name."""
    assert full_archive_name.endswith('.zip')
    return full_archive_name[:-len('.zip')] + UPDATE_ARCHIVE_SUFFIX


def shared_update_path(name):
    """Whether a manifest path may be sourced from the installed bundle instead
    of the update ZIP: the pinned Python runtime, Frida client payloads, the
    Android server license, and the private .NET runtime. Worker code and
    the WPF app layer always ship in the ZIP."""
    # The tray icon follows the executable's branding. Reusing the old icon
    # would force a full download for a skin change alone.
    return name != PRODUCT_ICON and (name.startswith(SHARED_PREFIXES) or name in SHARED_EXTRA)


def layered_manifest_paths(manifest, update_members):
    """Resolve the complete bundle file map from a layered update ZIP.

    `update_members` are the payload paths present in the update ZIP (without
    the ArkDPS/ prefix). Returns every manifest path with its source layer.
    Raises ValueError if the archive and shared paths do not partition the full
    manifest according to the package policy.
    """
    declared = manifest['update_shared_paths']
    shared = set(declared)
    if len(shared) != len(declared):
        raise ValueError('Duplicate path in update_shared_paths')
    files = set(manifest['files'])
    unexpected_shared = shared - {name for name in files if shared_update_path(name)}
    if unexpected_shared:
        raise ValueError('Unexpected path in update_shared_paths: ' + ', '.join(sorted(unexpected_shared)))
    if update_members - files:
        raise ValueError('Update ZIP contains paths outside the manifest: '
                         + ', '.join(sorted(update_members - files)))
    resolved = {}
    for name in manifest['files']:
        if shared_update_path(name):
            if name not in shared:
                raise ValueError('Shared path is missing from update_shared_paths: ' + name)
            if name in update_members:
                raise ValueError('Shared path also shipped in the update ZIP: ' + name)
            resolved[name] = 'installed'
        else:
            if name not in update_members:
                raise ValueError('Update ZIP is missing a payload path: ' + name)
            resolved[name] = 'update'
    return resolved


def sdk_runtime_version(dotnet_root, sdk_version):
    """Use the runtime that ships with the SDK selected by global.json."""
    config = dotnet_root / 'sdk' / sdk_version / 'dotnet.runtimeconfig.json'
    framework = json.loads(config.read_text('utf-8'))['runtimeOptions']['framework']
    version = framework['version']
    if framework['name'] != DOTNET_FRAMEWORKS[0] or not re.fullmatch(r'10\.0\.[0-9]+', version):
        raise ValueError('Selected SDK does not use a released .NET 10 runtime: ' + str(config))
    return version


def stage_dotnet_runtime(dotnet_root, destination, version):
    paths = (Path('host/fxr') / version,
             *(Path('shared') / name / version for name in DOTNET_FRAMEWORKS))
    for path in paths:
        shutil.copytree(dotnet_root / path, destination / path)


def build_update_archive(path, bundle, manifest):
    metadata_path = 'metadata/release.json'
    prefix = 'ArkDPS/'
    shared = set(manifest['update_shared_paths'])
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as stream:
        stream.write(bundle / metadata_path, prefix + metadata_path)
        for name in sorted(manifest['files']):
            if name not in shared:
                stream.write(bundle / name, prefix + name)
    with zipfile.ZipFile(path) as stream:
        names = stream.namelist()
        metadata_name = prefix + metadata_path
        if len(names) != len(set(names)) or metadata_name not in names or any(
                not name.startswith(prefix) for name in names):
            raise ValueError('Update ZIP contains duplicate or invalid entries')
        layered_manifest_paths(manifest, {name[len(prefix):] for name in names if name != metadata_name})


EXCLUDED_EVENT_MODULES = (
    'frida_runtime.py', 'internal_capture.py', 'legacy_profiles.py',
    'live_event_bridge.py', 'live_event_producer.py', 'live_event_source.py',
)


def assert_no_frida_payload(names):
    """Source provisioning helpers are not a client, Gadget or server payload."""
    forbidden = ('python/lib/site-packages/frida', 'python/lib/site-packages/_frida',
                 'collector/vendor/frida/', 'collector/frida-server/', 'collector/mumu/')
    excluded = {'collector/native_pc/' + item for item in EXCLUDED_EVENT_MODULES}
    excluded.update(('collector/event_observer.py', 'collector/event_probe_legacy.js',
                     'collector/event_probe_android2791.js', 'collector/mumu_thread_guard.py',
                     'collector/mumu_observer.py', 'collector/mumu_diagnostics.py'))
    bad = sorted(name for name in names if name.lower().startswith(forbidden) or name.lower() in excluded)
    if bad:
        raise RuntimeError('Unexpected writer or Frida payload in PC ledger package: ' + ', '.join(bad))


def stage_native_hook_payload(binary, collector, notices):
    """Copy only an already-built, owning-source-validated native payload.

    This never builds or loads a DLL and never looks in ROOT/runtime. Both the
    supplied bytes and the final copied bytes use the loader's validation gate.
    """
    from native_pc.native_hook_source import (RUNTIME_SOURCES, NATIVE_HOOK_LICENSES,
        NATIVE_HOOK_PACKAGE_PATH, NATIVE_HOOK_BUILD_MANIFEST_PATH, validate_native_hook_payload)
    binary = Path(binary)
    source_dir = ROOT / 'native_pc/native_event_runtime'
    validate_native_hook_payload(binary, source_dir=source_dir, license_dir=binary.parent)
    destination = collector.parent / NATIVE_HOOK_PACKAGE_PATH
    build_manifest = collector.parent / NATIVE_HOOK_BUILD_MANIFEST_PATH
    destination.parent.mkdir(parents=True, exist_ok=False)
    shutil.copy2(binary, destination)
    shutil.copy2(binary.with_suffix('.build.json'), build_manifest)
    for name in RUNTIME_SOURCES:
        shutil.copy2(source_dir / name, destination.parent / name)
    for name in NATIVE_HOOK_LICENSES:
        shutil.copy2(binary.parent / name, notices / name)
    validate_native_hook_payload(destination, source_dir=destination.parent, license_dir=notices,
                                 build_manifest_path=build_manifest)


def native_hook_component(files, *, released=False):
    """Distribution shape is independent of candidate-specific live acceptance."""
    from native_pc.native_hook_source import NATIVE_HOOK_PACKAGE_PATH, NATIVE_HOOK_BUILD_MANIFEST_PATH
    from native_pc.probe_native_pc import KNOWN_BUILDS
    return dict(provider='arkdps-native-hooks', protocol=1, scope='official-pc' if released else 'official-pc-startup-test',
                path=NATIVE_HOOK_PACKAGE_PATH, build_manifest_path=NATIVE_HOOK_BUILD_MANIFEST_PATH,
                sha256=files[NATIVE_HOOK_PACKAGE_PATH],
                build_manifest_sha256=files[NATIVE_HOOK_BUILD_MANIFEST_PATH],
                default_platform='native_pc', default_backend='native', supported_source_builds=list(KNOWN_BUILDS),
                experimental=not released, performance_verified=False, autochess_handoff_verified=False)


def native_hooks_readme(version):
    return (
        f'ArkDPS {version} · PC 伤害账本验收包（实验候选）\n\n'
        '仅使用逐击账本。有效伤害、名义伤害与角色归属分别核验，证据不足仍显示星号。\n'
        '本包仅面向已适配构建的 Windows PC，不包含 Frida 客户端、Gadget 或服务端。\n'
        '无需安装 Python 或 .NET；不支持 MuMu、合作事件文件或自动更新。\n'
        '单独解压到新的可写目录，不要覆盖标准版；不要复制或继承旧 runtime、配置或战绩。\n'
        '先启动 ArkDPS.Desktop.exe，允许正常的管理员权限提示，在设置中填写游戏目录。\n'
        '确认界面显示「ArkPie 监听已就绪，请启动游戏」后，再正常启动游戏。\n'
        '此时仅启动监听已建立，尚未预载 DLL 或连接采集；不要等待 DLL ready 才启动游戏。\n'
        '若游戏已开，请先正常退出，再按此顺序重开。\n'
        '退出测试时先正常退出游戏，再退出 ArkDPS；不要强制结束相关进程。\n'
        '这是未签名的实验包，Windows 可能提示未知发布者；不确定时请停止并反馈。\n'
        '不要关闭或修改杀毒、防火墙、反作弊等安全防护，不保证其它机器或游戏构建兼容。\n\n'
        '已知限制：这是启动测试，不是正式上线或完整兼容验收。性能尚未验收；\n'
        '卫戍多阶段交接仍可能出现事件覆盖 gap / partial，不能把显示数值当完整逐笔账。\n'
        '不要据此宣称性能、卫戍完整性或所有战斗机制均已通过。性能体感仅作反馈，不是测量结论。\n\n'
        '手动反馈：Windows 版本、PC 客户端版本/文件校验结果、是否先启动 ArkDPS、\n'
        '监听/初始化状态、是否进入大厅、客户端错误码/崩溃、正常退出结果。\n'
        '启动失败可保留游戏错误截图及 collector/runtime/wpf-startup.log、\n'
        'collector/runtime/wpf-collector*.log，并在脱敏后手动反馈；本包不自动上传。\n'
        '不要发送或打包 native-hook-sessions/*.json 等会含 token 的会话配置，也不要发送认证信息。\n'
    )


def _no_frida_import_guard():
    return (
        'import importlib.abc, importlib.util, importlib.metadata, sys\n'
        'assert importlib.util.find_spec("frida") is None\n'
        'try:\n'
        '    importlib.metadata.version("frida")\n'
        'except importlib.metadata.PackageNotFoundError:\n'
        '    pass\n'
        'else:\n'
        '    raise RuntimeError("Frida distribution found")\n'
        'class NoFrida(importlib.abc.MetaPathFinder):\n'
        '    def find_spec(self, fullname, path=None, target=None):\n'
        '        if fullname.split(".")[0] in ("frida", "_frida") or fullname == "native_pc.frida_runtime":\n'
        '            raise RuntimeError("Frida import attempted")\n'
        'sys.meta_path.insert(0, NoFrida())\n'
    )


def verify_native_hooks_candidate(bundle, inputs, environment):
    """Embedded-Python-only smoke check; no GUI, DLL mapping or game access."""
    python = str(bundle / 'python/python.exe')
    collector = bundle / 'collector'
    guard = _no_frida_import_guard()
    script = (guard + 'import app, desktop_launcher, desktop_bridge, native_pc_collector\n'
              'from pathlib import Path\n'
              'from native_pc.native_hook_source import prepare_native_hook_material\n'
              'import native_pc.native_hook_runtime\n'
              'root = Path.cwd() / "collector"\n'
              'material = prepare_native_hook_material(root)\n'
              'assert material.release_sha256 and material.assembled.audit()["settlement_writer"] == "ledger"\n'
              'assert "tkinter" not in sys.modules\n')
    subprocess.run([python, '-I', '-B', '-c', script], cwd=bundle, env=environment,
                   check=True, capture_output=True, encoding='utf-8', timeout=30)
    commands = ('hello', 'snapshot', 'quit')
    request = ''.join(json.dumps(dict(version=1, id=index, op=op)) + '\n'
                      for index, op in enumerate(commands, start=1))
    worker_script = (guard + 'import runpy\n'
                     'sys.argv = sys.argv[1:]\n'
                     'runpy.run_path(sys.argv[0], run_name="__main__")\n')
    worker = subprocess.run([
        python, '-I', '-B', '-X', 'utf8', '-c', worker_script, str(collector / 'desktop_bridge.py'),
        '--offline', '--state-dir', str(inputs / 'native-hooks-offline-state'),
    ], cwd=bundle, env=environment, input=request, check=True, capture_output=True, encoding='utf-8', timeout=30)
    replies = [json.loads(line) for line in worker.stdout.splitlines()]
    if (len(replies) != len(commands) or any(not isinstance(reply, dict) or reply.get('ok') is not True
            or reply.get('kind') != kind for reply, kind in zip(replies, ('hello', 'snapshot', 'bye')))):
        raise RuntimeError('Unexpected native-hooks startup-test worker replies')
    hello = replies[0]['result']
    effective = replies[1]['state']['effective_connection_config']
    if ('frida' not in hello or hello['frida'] is not None
            or not isinstance(hello.get('native_hook_candidate'), dict)
            or hello['native_hook_candidate'].get('provider') != 'arkdps-native-hooks'
            or effective.get('platform') != 'native_pc' or effective.get('native_pc_event_backend') != 'native'
            or 'native_pc_event_feed' not in effective or effective['native_pc_event_feed'] not in (None, '')):
        raise RuntimeError('Native-hooks startup-test worker lost its no-Frida package defaults')
    if (collector / 'runtime').exists() or (bundle / '.arkdps-update').exists():
        raise RuntimeError('Offline startup check wrote to product state or update storage')
    return dict(scope='embedded-python-offline-startup-only', imports=True, manifest_validated=True,
                worker_commands=list(commands), frida=None, frida_import_blocked=True,
                effective_platform='native_pc', effective_backend='native', game_connected=False,
                desktop_started=False, performance_verified=False, autochess_handoff_verified=False,
                atomic_hit_evidence=True)


def verify_internal_candidate(bundle, inputs, environment, *, cases=None):
    python = str(bundle / 'python/python.exe')
    collector = bundle / 'collector'
    executable = str(bundle / 'ArkDPS.Desktop.exe')
    if subprocess.run([executable, '--offline', '--verify-internal'], cwd=bundle, env=environment,
                      capture_output=True, timeout=10).returncode != 1:
        raise RuntimeError('Internal desktop startup must require explicit source selection')
    if subprocess.run([python, '-I', '-B', str(collector / 'app.py'), '--capture-seconds', '1'],
                      cwd=bundle, env=environment, capture_output=True, timeout=10).returncode != 2:
        raise RuntimeError('Internal CLI startup must require explicit source selection')
    if cases is None:
        cases = {'normal': ('normal', 1, 0), 'autochess': ('autochess', 1, 4)}
    receipts = {}
    for name, (selector, expected_archives, expected_players) in cases.items():
        cli_dir = inputs / f'internal-cli-{name}'
        cli = subprocess.run([python, '-I', '-B', str(collector / 'app.py'),
            '--internal-capture', str(selector), '--state-dir', str(cli_dir)],
            cwd=bundle, env=environment, check=True, capture_output=True, encoding='utf-8', timeout=30)
        report = json.loads(cli.stdout)
        if (report.get('status') != 'ok' or report.get('archives') != expected_archives
                or report.get('game_connected') is not False):
            raise RuntimeError(f'Unexpected controlled CLI result for {name}')
        (cli_dir / 'cli-receipt.json').write_text(cli.stdout, encoding='utf-8')
        desktop_dir = inputs / f'internal-desktop-{name}'
        subprocess.run([executable, '--offline', '--internal-capture', str(selector),
                        '--state-dir', str(desktop_dir), '--verify-internal'],
                       cwd=bundle, env=environment, check=True, capture_output=True, timeout=45)
        desktop = json.loads((desktop_dir / 'wpf-internal-capture.json').read_text('utf-8'))
        cli_archive = internal_archives(cli_dir, report['battle_ids'])
        desktop_archive = internal_archives(desktop_dir, desktop['battle_ids'])
        if (cli_archive != desktop_archive or desktop.get('scenario') != report.get('scenario')
                or desktop.get('event_status') != 'finished' or desktop.get('history_count') != expected_archives
                or desktop.get('players') != expected_players):
            raise RuntimeError(f'Controlled CLI/WPF archived statistics or projection differ for {name}')
        screenshots = ('wpf-internal-capture.png', 'wpf-internal-history.png', 'wpf-internal-settings.png')
        receipts[name] = dict(
            fixture_sha256=report['fixture_sha256'],
            statistics_sha256=hashlib.sha256('\n'.join(cli_archive).encode('utf-8')).hexdigest(),
            cli=dict(battle_ids=report['battle_ids'], archives=report['archives'], samples=report['samples'],
                     game_connected=report['game_connected']),
            wpf=dict(desktop, screenshots={filename: digest(desktop_dir / filename) for filename in screenshots}),
        )
    if (collector / 'runtime').exists() or (bundle / '.arkdps-update').exists():
        raise RuntimeError('Internal capture touched the standard runtime or update directory')
    return receipts


def internal_archives(state_dir, battle_ids):
    records = [json.loads(path.read_text('utf-8')) for path in (state_dir / 'history').glob('*.json')]
    if (sorted(record['battle_id'] for record in records) != sorted(battle_ids)
            or not any(record['event_status'] == 'finished' for record in records)):
        raise RuntimeError(f'Invalid controlled battle archive in {state_dir}')
    # Each CLI/WPF run deliberately gets independent session identifiers.
    return sorted(json.dumps(
        dict(event_status=record['event_status'], statistics={
            name: value for name, value in record['statistics'].items() if name not in {'session', 'adapter_session'}
        }),
        sort_keys=True, separators=(',', ':'), allow_nan=False,
    ) for record in records)


def verify_cooperative_candidate(bundle, inputs, environment):
    python = str(bundle / 'python/python.exe')
    collector = bundle / 'collector'
    cli = subprocess.run([python, '-I', '-B', str(collector / 'app.py'), '--help'], cwd=bundle,
                         env=environment, check=True, capture_output=True, encoding='utf-8', timeout=10)
    if any(flag not in cli.stdout for flag in ('--native-pc-event-backend', '--native-pc-event-feed')):
        raise RuntimeError('Cooperative candidate CLI is missing its backend options')
    identity_check = (
        'from pathlib import Path; from native_pc.internal_entry import live_native_host; '
        'from native_pc.internal_event_source import InternalEventProbe\n'
        'probe = InternalEventProbe(live_native_host(Path.cwd() / "collector"))\n'
        'try:\n'
        '    probe.start()\n'
        '    import json; print(json.dumps(probe.probe_modes["probe_source"]))\n'
        'finally:\n'
        '    probe.stop()'
    )
    host = subprocess.run([python, '-I', '-B', '-c', identity_check], cwd=bundle, env=environment,
                          check=True, capture_output=True, encoding='utf-8', timeout=20)
    identity = json.loads(host.stdout)
    feed = inputs / 'cooperative-smoke.jsonl'
    mark = dict(sequence=0, frame=0, game_time=0, epoch=0, active=0, native_frame=0,
                native_fixed_time='0', native_generation=1, native_process_pid=42,
                native_stage_id='owned-smoke-stage',
                native_identity=dict(controller='0x10000', native='0x20000', logger='0x30000',
                                     stats='0x40000', level='0x50000'))
    subprocess.run([
        python, '-I', '-B', '-m', 'native_pc.live_event_bridge', '--output', str(feed),
        '--producer', 'owned-packaging-smoke', '--producer-version', '1', '--pid', '42',
        '--creation-filetime', '132245567890001234', '--source-build', 'owned-smoke-build',
    ], cwd=bundle, env=environment, input=json.dumps(dict(mark=mark, events=[], terminal=True)) + '\n',
        check=True, capture_output=True, encoding='utf-8', timeout=10)
    header, closing = [json.loads(line) for line in feed.read_bytes().splitlines()]
    if (header != dict(format='arkdps-pc-events', version=1, producer='owned-packaging-smoke',
                       producer_version=1, process_instance=[42, 132245567890001234], source_build='owned-smoke-build')
            or closing != dict(mark=mark, events=[], terminal_mark=mark)):
        raise RuntimeError('Packaged cooperative bridge did not publish the original fenced record')
    state_dir = inputs / 'cooperative-smoke-state'
    commands = ('hello', 'snapshot', 'quit')
    request = ''.join(json.dumps(dict(version=1, id=index, op=op)) + '\n'
                      for index, op in enumerate(commands, start=1))
    worker = subprocess.run([
        python, '-I', '-B', '-X', 'utf8', str(collector / 'desktop_bridge.py'),
        '--offline', '--platform', 'native_pc', '--state-dir', str(state_dir),
        '--native-pc-event-backend', 'native', '--native-pc-event-feed', str(feed),
    ], cwd=bundle, env=environment, input=request, check=True, capture_output=True, encoding='utf-8', timeout=30)
    replies = [json.loads(line) for line in worker.stdout.splitlines()]
    if [(reply['kind'], reply['ok']) for reply in replies] != [('hello', True), ('snapshot', True), ('bye', True)]:
        raise RuntimeError('Unexpected cooperative candidate worker replies')
    state = replies[1]['state']
    effective = state['effective_connection_config']
    saved = state['connection_config']
    if (replies[0]['result']['frida'] != FRIDA_VERSION or saved['native_pc_event_backend'] != 'frida'
            or effective['native_pc_event_backend'] != 'native' or Path(effective['native_pc_event_feed']) != feed):
        raise RuntimeError('Cooperative candidate lost backend selection or changed the Frida default')
    return dict(runtime_source=identity, frida=FRIDA_VERSION, saved_backend='frida',
                effective_backend='native', packaged_cli_options=True, packaged_cooperative_producer=True,
                game_connected=False)


DEV_LABEL = re.compile(r'[1-9][0-9]{0,8}')


def build(output, *, version=DEFAULT_VERSION, python_zip=None, native_hook_dll=None,
          with_native_hooks=False, dev_label=None, game_assets_candidate=None, with_native_study=False):
    release_notes.version_key(version)
    if not isinstance(dev_label, str) or not DEV_LABEL.fullmatch(dev_label):
        raise ValueError('dev-label must be a small positive integer, e.g. --dev-label 7')
    if '-rc.' in version:
        raise ValueError('a development build must not consume an rc version; pin the baseline version instead')
    if with_native_hooks is not True or native_hook_dll is None:
        raise ValueError('this branch builds only the isolated PC candidate with --with-native-hooks and --native-hook-dll')
    head = candidate_head(ROOT)
    output.mkdir(parents=True, exist_ok=True)
    inputs = Path(tempfile.mkdtemp(prefix='inputs-', dir=output))
    python_zip = pinned_input(python_zip, destination=inputs / 'python.zip',
                              url=PYTHON_URL, sha256=PYTHON_SHA256)
    bundle = Path(tempfile.mkdtemp(prefix='ArkDPS-win-x64-', dir=output))
    build_artifacts = inputs / 'dotnet'
    dotnet_executable = os.environ.get('ARKDPS_DOTNET') or shutil.which('dotnet')
    if not dotnet_executable:
        raise RuntimeError('.NET 10 SDK required; set ARKDPS_DOTNET for a task-local SDK')
    dotnet_root = Path(dotnet_executable).resolve().parent
    dotnet_sdk = subprocess.check_output([dotnet_executable, '--version'], cwd=ROOT, text=True).strip()
    dotnet_version = sdk_runtime_version(dotnet_root, dotnet_sdk)
    desktop_variant = ['-p:ArkDpsNativeHookCandidate=true']
    subprocess.run([dotnet_executable, 'publish', str(ROOT / 'desktop/ArkDPS.Desktop/ArkDPS.Desktop.csproj'),
        '-c', 'Release', '-r', 'win-x64', '--self-contained', 'false', '--nologo',
        '-p:ContinuousIntegrationBuild=true', '-p:PublishSingleFile=true',
        '-p:PublishTrimmed=false', '-p:DebugType=none',
        '-p:AppHostDotNetSearch=AppRelative', '-p:AppHostRelativeDotNet=' + DOTNET_BUNDLE_PATH,
        '-p:RuntimeFrameworkVersion=' + dotnet_version, '-p:RollForward=Disable', *desktop_variant,
        '--artifacts-path', str(build_artifacts), '-o', str(bundle)],
        cwd=ROOT, check=True)
    verify_executable_manifest(bundle / 'ArkDPS.Desktop.exe', internal_backend=False)
    runtime_config, = (build_artifacts / 'bin/ArkDPS.Desktop').glob('*/ArkDPS.Desktop.runtimeconfig.json')
    unpack(python_zip, bundle / 'python')
    # Isolated embedded interpreter: no user site, registry Python, PATH or pip.
    (bundle/'python/python312._pth').write_text('python312.zip\n.\n../collector\nLib/site-packages\n', encoding='ascii')
    collector = bundle / 'collector'
    collector.mkdir()
    stage_dotnet_runtime(dotnet_root, bundle / DOTNET_BUNDLE_PATH, dotnet_version)
    for name in BACKEND:
        shutil.copy2(ROOT / name, collector / name)
    if with_native_study:
        shutil.copy2(ROOT / 'event_probe_study.js', collector / 'event_probe_study.js')
    for name in ('vendor', 'native_pc'):
        # The separately built ArkFramework DLL belongs to its host, outside the Python worker.
        ignored = ('__pycache__', '*.pyc')
        if name == 'native_pc':
            ignored += ('arkframework', 'internal_event_host', 'native_event_runtime')
            ignored += EXCLUDED_EVENT_MODULES + ('atomic_support_catalog.json',)
        if name == 'vendor':
            ignored += ('frida',)
        shutil.copytree(ROOT / name, collector / name, ignore=shutil.ignore_patterns(*ignored))
    asset_receipt = stage_game_assets(collector, previous_root=ROOT, candidate_root=game_assets_candidate)
    icon = ROOT / 'assets/arkdps.ico'
    if icon.is_file():
        shutil.copy2(icon, bundle / PRODUCT_ICON)
    asset_report = collector / 'game-assets-build.json'
    asset_report.write_text(json.dumps(asset_receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for name in ('app.py', 'desktop_launcher.py', 'release_identity.py'):
        shutil.copy2(ROOT / name, collector / name)
    notices = bundle / 'licenses'
    notices.mkdir()
    for name in ('LICENSE', 'THIRD_PARTY.md'):
        shutil.copy2(ROOT / name, notices / name)
    stage_native_hook_payload(native_hook_dll, collector, notices)
    if (bundle / 'Assets').is_dir():
        (bundle / 'Assets').rename(notices / 'Assets')
    for name in ('LICENSE.txt', 'ThirdPartyNotices.txt'):
        if not (dotnet_root/name).is_file():
            raise FileNotFoundError('Required .NET redistribution notice missing: '+name)
        shutil.copy2(dotnet_root/name, notices/('dotnet-'+name))
    metadata = bundle / 'metadata'
    metadata.mkdir()
    readme = native_hooks_readme(f'{version}-dev.{dev_label}')
    (bundle / 'README.txt').write_text(readme, encoding='utf-8-sig')
    root_names = {entry.name for entry in bundle.iterdir()}
    if root_names != PACKAGE_ROOT:
        raise RuntimeError('Portable package root differs from the update protocol layout: '
                           + ', '.join(sorted(root_names ^ PACKAGE_ROOT)))
    # Later product/runtime copies must not invalidate the selected asset snapshot.
    if read_snapshot(collector, MANIFESTS[0]).version != asset_receipt['version']:
        raise ValueError('packaged asset snapshot differs from selected version')
    manifest = dict(format=2, version=version, protocol=1, target_framework='net10.0-windows',
        dotnet_sdk=dotnet_sdk, dotnet_runtime_version=dotnet_version,
        dotnet_runtime=json.loads(runtime_config.read_text('utf-8')), head=head,
        collector_sha256=digest(collector/'desktop_bridge.py'), python='3.12.10',
        python_source=PYTHON_URL, python_archive_sha256=PYTHON_SHA256,
        frida=None, frida_wheel_sha256=None, native_pc_gadget=None,
        game_assets=dict(version=asset_receipt['version'], report='collector/game-assets-build.json'),
        files={str(p.relative_to(bundle)).replace('\\','/'):digest(p) for p in sorted(bundle.rglob('*')) if p.is_file()})
    # The development label and the proof capabilities are one indivisible profile.
    # Do not write a release update protocol for this isolated artifact.
    manifest.update(dev_build_label=dev_label, atomic_ledger_wire=True, atomic_hp_main=True,
                    atomic_hp_core=True, atomic_nominal_result=True, atomic_hit_evidence=True)
    manifest['native_pc_native_hooks'] = native_hook_component(manifest['files'])
    assert_no_frida_payload(manifest['files'])
    assert_no_tk_files(manifest['files'])
    (metadata/'release.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    # Smoke import under embedded Python with a poisoned system Python environment.
    environment=dict(os.environ, PYTHONHOME='Z:/not-a-python', PYTHONPATH='Z:/not-a-python', DOTNET_MULTILEVEL_LOOKUP='0')
    archive = output / archive_name(version, False, with_native_hooks=True, dev_label=dev_label)
    staged_archive = inputs / archive.name
    with zipfile.ZipFile(staged_archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as stream:
        for path in sorted(bundle.rglob('*')):
            if path.is_file():
                stream.write(path,str(Path('ArkDPS')/path.relative_to(bundle)))
    sha256 = digest(staged_archive)
    extracted = inputs / 'clean-extract'
    unpack(staged_archive, extracted)
    clean_bundle = extracted / 'ArkDPS'
    clean_manifest = clean_bundle / 'metadata/release.json'
    files = {path.relative_to(clean_bundle).as_posix(): digest(path)
             for path in clean_bundle.rglob('*') if path.is_file() and path != clean_manifest}
    if json.loads(clean_manifest.read_text('utf-8')) != manifest or files != manifest['files']:
        raise RuntimeError('PC event candidate ZIP does not match its release manifest')
    assert_no_frida_payload(files)
    backend_key = 'native_pc_native_hooks'
    receipts = {'startup': verify_native_hooks_candidate(clean_bundle, inputs, environment)}
    staged_archive.replace(archive)
    write_checksum(archive, sha256)
    evidence = dict(head=head, archive=archive.name, sha256=sha256,
                    backend=manifest[backend_key], scenarios=receipts,
                    raw_evidence_directory=inputs.name)
    (output / (archive.name + '.acceptance.json')).write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    result = dict(bundle=str(bundle), archive=str(archive), sha256=sha256,
                  game_assets_version=asset_receipt['version'], game_assets_report=str(asset_report),
                  game_assets_status=asset_receipt['status'], game_assets_selection=asset_receipt['selection'])
    asset_evidence = output / (archive.name + '.game-assets.json')
    asset_evidence.write_text(json.dumps(dict(head=head, version=version, game_assets=asset_receipt,
        archive=archive.name, sha256=sha256, update_sha256=result.get('update_sha256')),
        ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    result['game_assets_evidence'] = str(asset_evidence)
    print(json.dumps(result,ensure_ascii=False))
    return bundle


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=ROOT/'runtime'/'packages')
    parser.add_argument('--version', default=DEFAULT_VERSION)
    parser.add_argument('--python-zip',type=Path)
    parser.add_argument('--with-native-hooks', action='store_true', required=True,
                        help='build the isolated PC C8 development package')
    parser.add_argument('--native-hook-dll', type=Path, required=True,
                        help='validated native runtime with its manifest and licenses')
    parser.add_argument('--game-assets-candidate', type=Path)
    parser.add_argument('--with-native-study', action='store_true',
                        help='include the opt-in PC settlement research module')
    parser.add_argument('--dev-label', required=True, help='positive development build number')
    args=parser.parse_args()
    build(args.output.resolve(), version=args.version, python_zip=args.python_zip,
          with_native_hooks=args.with_native_hooks, native_hook_dll=args.native_hook_dll,
          dev_label=args.dev_label, game_assets_candidate=args.game_assets_candidate,
          with_native_study=args.with_native_study)


if __name__=='__main__':
    main()
