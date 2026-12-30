"""Resolve packaged event hosts and isolate the controlled replay entrypoint."""

import hashlib
import json
from pathlib import Path
import re


HOST_NAME = 'ArkDPS.NativeEventHost.exe'
HOST_PATH = f'collector/native_pc/internal_event_host/{HOST_NAME}'
NATIVE_HOOK_CANDIDATE_KEY = 'native_pc_native_hooks'
PC_SETTLEMENT_KEY = 'pc_settlement_version'
# The previous isolated PC build recorded a bundle of development capabilities.
ATOMIC_LEDGER_WIRE_KEY = 'atomic_ledger_wire'
ATOMIC_HP_MAIN_KEY = 'atomic_hp_main'
ATOMIC_HP_CORE_KEY = 'atomic_hp_core'
ATOMIC_NOMINAL_RESULT_KEY = 'atomic_nominal_result'
ATOMIC_SHIELD_TOTAL_KEY = 'atomic_shield_total'
ATOMIC_HIT_EVIDENCE_KEY = 'atomic_hit_evidence'
ATOMIC_DIAGNOSTICS_KEY = 'atomic_diagnostics'
ATOMIC_SUPPORT_BATCH_KEY = 'atomic_support_batch'
ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY = 'atomic_support_batch_collection_only'
# A development build carries this label instead of an rc version. The desktop
# treats it as a non-release and disables in-app update.
DEV_BUILD_LABEL_KEY = 'dev_build_label'


def atomic_hit_evidence(root):
    """Check the platform-specific wire identity, never a runtime or environment switch."""
    return _pc_ledger_manifest(portable_manifest(Path(root)))


def require_standard_pc_ledger(manifest):
    """Both installation and release checks use the same PC writer contract."""
    version = manifest.get(PC_SETTLEMENT_KEY)
    if type(version) is not int or version != 8 or any(k.startswith('atomic_') for k in manifest):
        raise ValueError('invalid or mixed PC C8 manifest')
    if 'update_protocol' in manifest and DEV_BUILD_LABEL_KEY in manifest:
        raise ValueError('PC C8 release cannot be a development build')


def _pc_ledger_manifest(manifest):
    if manifest is None:
        return False
    if not isinstance(manifest, dict):
        raise ValueError('invalid PC ledger manifest')
    if PC_SETTLEMENT_KEY in manifest or 'update_protocol' in manifest:
        require_standard_pc_ledger(manifest)
        return True
    if ATOMIC_HIT_EVIDENCE_KEY not in manifest:
        return False
    requested = manifest[ATOMIC_HIT_EVIDENCE_KEY]
    if type(requested) is not bool:
        raise ValueError('invalid atomic hit evidence declaration')
    if not requested:
        return False
    if not all(manifest.get(key) is True for key in (
            ATOMIC_LEDGER_WIRE_KEY, ATOMIC_HP_MAIN_KEY, ATOMIC_HP_CORE_KEY, ATOMIC_NOMINAL_RESULT_KEY)):
        raise ValueError('atomic hit evidence requires the explicit HP core development profile')
    if (any(manifest.get(key, False) is not False for key in (ATOMIC_SHIELD_TOTAL_KEY, ATOMIC_DIAGNOSTICS_KEY))
            or ATOMIC_SUPPORT_BATCH_KEY in manifest or ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY in manifest):
        raise ValueError('atomic hit evidence excludes the complete shield and diagnostic profiles')
    label = manifest.get(DEV_BUILD_LABEL_KEY)
    if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
        raise ValueError('atomic hit evidence requires a labeled development build')
    return True


def require_pc_ledger(root):
    """Allow a source checkout, but never infer a writer from a partial installation."""
    root = Path(root)
    manifest = portable_manifest(root)
    if (root.name.casefold() != 'collector' and not (root.parent / 'metadata').exists()
            and manifest is None):
        return
    if not _pc_ledger_manifest(manifest):
        raise ValueError('PC live collection requires a C8 manifest')


def native_hook_package_profile(root):
    """Validate the packaged backend before deciding its launch policy."""
    manifest = portable_manifest(Path(root))
    if manifest is None or NATIVE_HOOK_CANDIDATE_KEY not in manifest:
        return None
    # The owning loader validates the exact profile, DLL, six source inputs,
    # build manifest and release file hashes. Do not invent a second trust path.
    from native_pc.native_hook_source import native_hook_binary
    native_hook_binary(root)
    profile = manifest[NATIVE_HOOK_CANDIDATE_KEY]
    if isinstance(profile, dict) and profile.get('scope') == 'official-pc':
        # The loader owns payload integrity and the release capability fields.
        # A standard package adds a selectable backend to the existing settings.
        return dict(profile)
    if (not isinstance(profile, dict) or profile.get('provider') != 'arkdps-native-hooks'
            or type(profile.get('protocol')) is not int or profile['protocol'] != 1
            or profile.get('scope') != 'official-pc-startup-test'
            or profile.get('default_platform') != 'native_pc' or profile.get('default_backend') != 'native'
            or profile.get('experimental') is not True or profile.get('performance_verified') is not False
            or profile.get('autochess_handoff_verified') is not False
            or manifest.get('internal_event_backend') or manifest.get('native_pc_event_backend')):
        raise ValueError('ArkPie 启动候选配置与便携包清单不一致。')
    return dict(profile)


def native_hook_candidate_profile(root):
    profile = native_hook_package_profile(root)
    return profile if profile and profile.get('scope') == 'official-pc-startup-test' else None


def validate_native_hook_candidate_connection(profile, config):
    if profile is not None and (config.platform != 'native_pc'
            or config.native_pc_event_backend != 'native' or config.native_pc_event_feed):
        raise ValueError('此启动测试候选仅支持 PC ArkPie 实时采集；不支持 MuMu、Frida 或合作事件文件。')


def native_hook_candidate_defaults(profile, config):
    if profile is None:
        return config
    from dataclasses import replace
    return replace(config, platform='native_pc', native_pc_event_backend='native', native_pc_event_feed=None)


def native_hook_candidate_arguments(profile, args):
    if profile is None:
        return
    if (args.platform not in (None, 'native_pc') or args.native_pc_event_backend not in (None, 'native')
            or args.native_pc_event_feed or args.frida_remote not in (None, '')
            or args.adb is not None or args.serial is not None or args.arkframework_root is not None
            or args.internal_capture is not None):
        raise ValueError('此启动测试候选仅支持 PC ArkPie 实时采集；不支持 MuMu、Frida、合作文件或内部回放。')
    args.platform, args.native_pc_event_backend, args.native_pc_event_feed = 'native_pc', 'native', None


def portable_manifest(root):
    path = root.parent / 'metadata' / 'release.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def internal_host(root):
    return _event_host(root, 'internal_event_backend', 'controlled-replay')


def live_native_host(root):
    return _event_host(root, 'native_pc_event_backend', 'cooperative-live')


def _event_host(root, manifest_key, scope):
    manifest = portable_manifest(root)
    if manifest is None:
        host = root / 'runtime' / 'native-pc' / 'internal-event-host' / HOST_NAME
    else:
        component = manifest.get(manifest_key)
        if not isinstance(component, dict):
            raise ValueError('此便携包没有 ArkPie 事件后端。')
        from native_pc.internal_event_source import PROTOCOL_VERSION, SOURCE_PROVIDER, SOURCE_VERSION

        host = root.parent / HOST_PATH
        files = manifest.get('files')
        expected = files.get(HOST_PATH) if isinstance(files, dict) else None
        if (type(component.get('protocol')) is not int or component['protocol'] != PROTOCOL_VERSION
                or type(component.get('source_version')) is not int or component['source_version'] != SOURCE_VERSION
                or component.get('provider') != SOURCE_PROVIDER or component.get('scope') != scope
                or component.get('path') != HOST_PATH or component.get('sha256') != expected
                or not isinstance(expected, str) or not host.is_file()
                or hashlib.sha256(host.read_bytes()).hexdigest() != expected):
            raise ValueError('ArkPie 事件宿主与便携包清单不一致。')
    if not host.is_file():
        raise ValueError(f'找不到 ArkPie 事件宿主：{host}')
    return host


def internal_state_dir(root, directory, *, desktop=False):
    if directory is None:
        raise ValueError('内部候选必须指定独立的 --state-dir。')
    directory = Path(directory).resolve()
    product_state = (root / 'runtime').resolve()
    if (directory == product_state or directory in product_state.parents
            or product_state in directory.parents):
        raise ValueError('内部候选的状态目录必须与标准运行目录分开。')
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / '.arkdps-internal-capture'
    if not marker.is_file():
        entries = tuple(directory.iterdir())
        if any(not (desktop and entry.is_file() and (
                entry.name == 'wpf-startup.log'
                or re.fullmatch(r'wpf-collector-\d{8}-\d{6}-\d{3}\.log', entry.name)))
                for entry in entries):
            raise ValueError('首次运行内部候选必须使用空状态目录。')
        marker.touch(exist_ok=True)
    return directory
