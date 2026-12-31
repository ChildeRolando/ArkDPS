"""Arm64 worker integrity and the lifetime of one device-side staging directory."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import struct

from event_probe import assemble_probe_source, unique_message_fields
from native_pc.internal_entry import portable_manifest, require_pc_ledger

BINARY = 'libarkdps_events.so'
MANIFEST = 'libarkdps_events.build.json'
BRIDGE = 'mumu/arm64.js'
PAYLOAD = ('mumu/' + BINARY, 'mumu/' + MANIFEST)
COMPONENT = 'mumu_native_events'
NOTICE = 'licenses/Android-NDK-NOTICE.txt'
NDK_VERSION = '25.2.9519653'
_PROVIDER = 'arkdps-android-arm64'
_TARGET = 'aarch64-linux-android24'


def component(files):
    return dict(protocol=1, provider=_PROVIDER, settlement_version=8, target=_TARGET,
                sha256=files['collector/' + PAYLOAD[0]],
                build_manifest_sha256=files['collector/' + PAYLOAD[1]],
                bridge_sha256=files['collector/' + BRIDGE], notice_sha256=files[NOTICE])


def digest(data):
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class Material:
    binary: Path
    sha256: str
    bridge: str
    writer: dict
    bridge_sha256: str

    def source(self, device_path, configuration):
        def encode(value):
            return json.dumps(value, separators=(',', ':'), allow_nan=False)
        return ("'use strict';\nconst captureConfig=" + encode(configuration)
                + ',capturePath=' + encode(device_path) + ',captureDigest=' + encode(self.sha256)
                + ';\n' + self.bridge)


def material(root=None, *, output=None):
    """Fail before attachment on an incomplete build or a mixed installation."""
    root = Path(root) if root else Path(__file__).resolve().parents[1]
    require_pc_ledger(root)
    release = portable_manifest(root)
    if release is not None and output is not None:
        raise ValueError('MuMu 安装目录不能替换采集组件')
    directory = root / 'mumu' if release is not None else root / 'runtime/mumu/native'
    binary = Path(output) if output is not None else directory / BINARY
    if binary.name != BINARY:
        raise ValueError('MuMu 原生组件文件名不符')
    try:
        image = binary.read_bytes()
        manifest = binary.with_name(MANIFEST).read_bytes()
        bridge = (root / BRIDGE).read_bytes()
    except FileNotFoundError as exc:
        raise RuntimeError('缺少 MuMu ARM64 采集组件，请重新构建或安装完整包') from exc
    hashes = dict(zip((*PAYLOAD, BRIDGE), map(digest, (image, manifest, bridge))))
    if release is not None:
        try:
            files = release['files']
            expected = component(files)
        except (KeyError, TypeError) as exc:
            raise ValueError('MuMu ARM64 发行清单不完整') from exc
        if (release.get(COMPONENT) != expected or type(release[COMPONENT]['protocol']) is not int
                or type(release[COMPONENT]['settlement_version']) is not int
                or any(files.get('collector/' + name) != value for name, value in hashes.items())):
            raise ValueError('MuMu ARM64 采集组件与发行清单不匹配')
    info = json.loads(manifest, object_pairs_hook=unique_message_fields)
    def read_writer(path):
        data = path.read_bytes()
        if release is not None and files.get('collector/' + path.relative_to(root).as_posix()) != digest(data):
            raise ValueError('MuMu 写入器与发行清单不匹配')
        return data

    writer = assemble_probe_source('mumu', directory=root, read_file=read_writer).audit()
    if (type(info) is not dict or set(info) != {'protocol', 'provider', 'target', 'sha256', 'sources',
            'dependencies', 'writer', 'bridge_sha256', 'ndk', 'notice_sha256'}
            or info['ndk'] != NDK_VERSION or (release is not None and info['notice_sha256'] != expected['notice_sha256'])
            or type(info['protocol']) is not int or info['protocol'] != 1 or info['provider'] != _PROVIDER
            or info['target'] != _TARGET or info['writer'] != writer or info['sha256'] != hashes[PAYLOAD[0]]
            or info['bridge_sha256'] != hashes[BRIDGE] or writer['assembly_version'] != 6
            or writer['settlement_writer'] != 'ledger'
            or not image.startswith(b'\x7fELF\x02\x01\x01') or len(image) < 64
            or struct.unpack_from('<HHI', image, 16) != (3, 183, 1)
            or writer['assembled_sha256'].encode('ascii') + b'\0' not in image
            or any(b'ArkDps' + symbol + b'\0' not in image for symbol in (
                b'AndroidImportName', b'AndroidStartBound', b'AndroidReady', b'AndroidRequest', b'AndroidComplete', b'AndroidClose',
                b'AndroidCloakBegin', b'AndroidWorkerThreads', b'AndroidTakeThreads', b'AndroidReleaseThreads',
                b'FridaEnter', b'FridaLeave', b'FridaTarget', b'FridaInstalled', b'FridaPending', b'FridaRetired'))):
        raise ValueError('MuMu ARM64 采集组件与 C8 写入器版本不匹配')
    if release is None:
        from mumu.native.build import ANDROID_FILES
        from native_pc.native_event_runtime.build import ARCHIVES, CORE_FILES, JSON_FILES
        names = (['native_pc/native_event_runtime/' + name for name in CORE_FILES]
                 + ['mumu/native/' + name for name in ANDROID_FILES])
        if (info['notice_sha256'] != digest(binary.with_name(Path(NOTICE).name).read_bytes())
                or info['sources'] != {name: digest((root / name).read_bytes()) for name in names}
                or info['dependencies'] != {a[0]: a[2] for a in (ARCHIVES[0], *JSON_FILES)}):
            raise ValueError('MuMu ARM64 采集组件源码已经更新，请重新构建')
    return Material(binary, info['sha256'], bridge.decode('utf-8'), writer, info['bridge_sha256'])


def configuration(collector, worker, budget, options):
    from collector import android_event_layout
    from connection import event_queue_memory_mib
    layout = android_event_layout(collector.android_build)
    enabled = options.get('autochess_enabled', False)
    pid = collector.core.mc.pid
    if type(enabled) is not bool or type(pid) is not int or pid <= 0:
        raise ValueError('MuMu 进程或采集偏好无效')
    trace = os.environ.get('ARKDPS_TRACE_HP_CONTEXT') == '1'
    return dict(pid=pid, writer=worker.writer['assembled_sha256'], layout=layout, all=enabled,
                budget=event_queue_memory_mib(budget), trace=trace,
                nested=trace and os.environ.get('ARKDPS_TRACE_NESTED_PARENT') == '1')


class StagedWorker:
    """Only remove our own, non-reused directory. No shared executable cache."""

    def __init__(self, mc):
        self.mc = mc
        self.directory = '/data/local/tmp/arkdps-c8-' + secrets.token_hex(16)
        self.path = self.directory + '/' + BINARY
        self.created = False

    def push(self, worker):
        if self.created or not re.fullmatch(r'[a-f0-9]{64}', worker.sha256):
            raise ValueError('invalid MuMu staging request')
        if self.mc.shell(f'mkdir -m 755 {self.directory} && echo created', timeout=8).strip() != 'created':
            raise RuntimeError('无法创建 MuMu 原生采集目录')
        self.created = True
        self.mc.adb('push', str(worker.binary), self.path, timeout=20)
        result = self.mc.shell(f'chmod 555 {self.path} && sha256sum {self.path}', timeout=10)
        if result.split() != [worker.sha256, self.path]:
            raise RuntimeError('MuMu 设备上的原生组件校验失败')

    def release(self):
        if self.created:
            reply = self.mc.shell(f'rm -f {self.path} && rmdir {self.directory} && echo released', timeout=8)
            if reply.strip() != 'released':
                raise RuntimeError('MuMu 临时组件未确认清理')
            self.created = False
