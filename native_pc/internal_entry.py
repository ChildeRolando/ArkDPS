"""Resolve packaged event hosts and isolate the controlled replay entrypoint."""

import hashlib
import json
from pathlib import Path
import re


HOST_NAME = 'ArkDPS.NativeEventHost.exe'
HOST_PATH = f'collector/native_pc/internal_event_host/{HOST_NAME}'
NATIVE_HOOK_CANDIDATE_KEY = 'native_pc_native_hooks'
# A package opts into the atomic settlement ledger by this exact manifest
# boolean. It enables both the probe-side ledger and the debug-mode per-hit
# journal; a bare environment variable remains an independent override.
ATOMIC_LEDGER_WIRE_KEY = 'atomic_ledger_wire'
ATOMIC_HP_MAIN_KEY = 'atomic_hp_main'
ATOMIC_HP_CORE_KEY = 'atomic_hp_core'
ATOMIC_NOMINAL_RESULT_KEY = 'atomic_nominal_result'
ATOMIC_SHIELD_TOTAL_KEY = 'atomic_shield_total'
ATOMIC_HIT_EVIDENCE_KEY = 'atomic_hit_evidence'
ATOMIC_DIAGNOSTICS_KEY = 'atomic_diagnostics'
ATOMIC_SUPPORT_BATCH_KEY = 'atomic_support_batch'
ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY = 'atomic_support_batch_collection_only'
ATOMIC_SUPPORT_UNIVERSE_SHA256 = 'c0381daa9d685c913c4a30131ffd70cda35b87d5903e559f1f901d78b39eee22'
ATOMIC_SUPPORT_CATALOG = Path(__file__).with_name('atomic_support_catalog.json')
# A development build carries this label instead of an rc version. The desktop
# treats it as a non-release and disables in-app update.
DEV_BUILD_LABEL_KEY = 'dev_build_label'


def atomic_ledger_wire(root):
    """Whether this install should run the atomic settlement ledger on the wire.

    The manifest declaration is read only from the portable layout
    (``<install>/metadata/release.json``); an uninstalled source checkout has
    no such file and stays off unless the environment variable opts in.
    """
    import os
    manifest = portable_manifest(Path(root))
    if manifest is not None and (manifest.get(ATOMIC_LEDGER_WIRE_KEY) is True
                                 or manifest.get(ATOMIC_HP_MAIN_KEY) is True):
        return True
    return (os.environ.get('ARKDPS_ATOMIC_LEDGER_WIRE') == '1'
            or os.environ.get('ARKDPS_ATOMIC_HP_MAIN') == '1')



def atomic_hp_main(root):
    """Explicit development capability; ordinary installs stay on v7."""
    import os
    manifest = portable_manifest(Path(root))
    return (manifest is not None and manifest.get(ATOMIC_HP_MAIN_KEY) is True
            or os.environ.get('ARKDPS_ATOMIC_HP_MAIN') == '1')


def atomic_nominal_result(root):
    """Opt into the next nominal proof only in an explicit development context."""
    import os
    manifest = portable_manifest(Path(root))
    requested = (manifest is not None and manifest.get(ATOMIC_NOMINAL_RESULT_KEY) is True
                 or os.environ.get('ARKDPS_ATOMIC_NOMINAL_RESULT') == '1')
    if not requested:
        return False
    if not atomic_hp_main(root):
        raise ValueError('atomic nominal result requires atomic HP main mode')
    if manifest is not None:
        label = manifest.get(DEV_BUILD_LABEL_KEY)
        if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
            raise ValueError('atomic nominal result requires a labeled development build')
    return True


def atomic_hit_evidence(root):
    """C7 is an explicit PC development package profile, with no environment override."""
    manifest = portable_manifest(Path(root))
    if manifest is None or ATOMIC_HIT_EVIDENCE_KEY not in manifest:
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
    return atomic_nominal_result(root)  # Also check the numeric development label.


def atomic_shield_total(root):
    """Enable complete shield proofs only with both development capabilities."""
    import os
    manifest = portable_manifest(Path(root))
    # A packaged v5 profile must not silently install the v6 capture graph
    # due to an environment left over from a diagnostic run.
    if manifest is not None and manifest.get(ATOMIC_HP_CORE_KEY) is True:
        if manifest.get(ATOMIC_SHIELD_TOTAL_KEY) is True:
            raise ValueError('atomic HP core and shield total are mutually exclusive')
        return False
    requested = (manifest is not None and manifest.get(ATOMIC_SHIELD_TOTAL_KEY) is True
                 or os.environ.get('ARKDPS_ATOMIC_SHIELD_TOTAL') == '1')
    if not requested:
        return False
    if not atomic_hp_main(root) or not atomic_nominal_result(root):
        raise ValueError('atomic shield total requires atomic HP main and nominal result modes')
    if manifest is not None:
        label = manifest.get(DEV_BUILD_LABEL_KEY)
        if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
            raise ValueError('atomic shield total requires a labeled development build')
    return True


def atomic_diagnostics(root):
    """Opt into costly ledger diagnostics independently of business evidence.

    Packaged diagnostics require an explicit development label even when the
    request came from an inherited environment. A source checkout is already a
    development context, but still requires the complete shield capability.
    """
    import os
    manifest = portable_manifest(Path(root))
    if manifest is not None and manifest.get(ATOMIC_HP_CORE_KEY) is True:
        if manifest.get(ATOMIC_DIAGNOSTICS_KEY) is True:
            raise ValueError('atomic HP core and diagnostics are mutually exclusive')
        return False
    requested = (manifest is not None and manifest.get(ATOMIC_DIAGNOSTICS_KEY) is True
                 or os.environ.get('ARKDPS_ATOMIC_DIAGNOSTICS') == '1')
    if not requested:
        return False
    if manifest is not None and ATOMIC_SUPPORT_BATCH_KEY in manifest:
        raise ValueError('atomic support batch forbids extra diagnostics')
    if manifest is not None:
        label = manifest.get(DEV_BUILD_LABEL_KEY)
        if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
            raise ValueError('atomic diagnostics require a labeled development build')
    if not atomic_shield_total(root):
        raise ValueError('atomic diagnostics require atomic shield total mode')
    return True


def validate_atomic_support_batch(value):
    """Validate a selection against one pinned installed-method inventory.

    Empty selects only the existing 43 common hooks. Selecting all 56 is also
    useful as a collection-only control; neither grants a total certificate.
    """
    if (type(value) is not dict or set(value) != {'version', 'universe_sha256', 'selected_names'}
            or type(value['version']) is not int or value['version'] != 1
            or type(value['universe_sha256']) is not str
            or value['universe_sha256'] != ATOMIC_SUPPORT_UNIVERSE_SHA256):
        raise ValueError('invalid atomic support batch schema or universe')
    rows = json.loads(ATOMIC_SUPPORT_CATALOG.read_text(encoding='utf-8'))
    encoded = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    if hashlib.sha256(encoded).hexdigest() != ATOMIC_SUPPORT_UNIVERSE_SHA256:
        raise ValueError('atomic support catalog fingerprint mismatch')
    names = [row['name'] for row in rows]
    if len(names) != 56 or len(set(names)) != 56:
        raise ValueError('invalid atomic support catalog')
    selected = value['selected_names']
    if (type(selected) is not list or len(selected) > len(names)
            or any(type(name) is not str or name not in names for name in selected)
            or len(set(selected)) != len(selected)
            or selected != [name for name in names if name in selected]):
        raise ValueError('invalid atomic support batch selection or order')
    return dict(version=1, universe_sha256=ATOMIC_SUPPORT_UNIVERSE_SHA256,
                selected_names=list(selected))


def atomic_support_batch(root):
    """Portable-only diagnostic selection; no environment override exists."""
    manifest = portable_manifest(Path(root))
    if manifest is None or ATOMIC_SUPPORT_BATCH_KEY not in manifest:
        if manifest is not None and ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY in manifest:
            raise ValueError('collection-only marker requires an atomic support batch')
        return None
    label = manifest.get(DEV_BUILD_LABEL_KEY)
    if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
        raise ValueError('atomic support batch requires a labeled development build')
    if any(manifest.get(key) is not True for key in (
            ATOMIC_HP_MAIN_KEY, ATOMIC_NOMINAL_RESULT_KEY, ATOMIC_SHIELD_TOTAL_KEY)):
        raise ValueError('atomic support batch requires explicit atomic shield development capabilities')
    if manifest.get(ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY) is not True:
        raise ValueError('atomic support batch must be collection-only')
    if manifest.get(ATOMIC_DIAGNOSTICS_KEY, False) is not False or atomic_diagnostics(root):
        raise ValueError('atomic support batch forbids extra diagnostics')
    return validate_atomic_support_batch(manifest[ATOMIC_SUPPORT_BATCH_KEY])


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
