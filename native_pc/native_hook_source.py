"""Process-bound PC event backend using the shared settlement observer.

The established JS settlement observer runs on QuickJS, with a small native
memory/metadata adapter and a provider-specific interceptor. Native snapshots remain the authority for
totals. This module never elevates privileges or changes a protection service.
"""
import ctypes
from contextlib import contextmanager
from copy import deepcopy
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from itertools import count
import json
from math import isfinite
import os
from connection import DEFAULT_EVENT_QUEUE_MEMORY_MIB, event_queue_memory_mib
from collection_failures import can_contain_feature_failure
from pathlib import Path, PurePosixPath
from metrics import (timed, diagnostic_enabled, sanitize_native_async_capture, NATIVE_CAPTURE_RETRY_REASONS,
                     sanitize_native_pipe_failure, sanitize_native_runtime_failure,
                     sanitize_native_vm_memory, sanitize_native_retained_state,
                     sanitize_native_source_diagnostics, NATIVE_RECOVERY_COUNTERS)
import re
import secrets
from threading import Lock
import tempfile
import time

from connection import VersionStatus
from event_probe import ObserverStatus, require_pc_ledger_reply
from event_probe import (NATIVE_PC_CONTRACT, NativePcBinding, ObserverReadRetry, AssembledProbeSource,
                         CallbackBusyMark, PublicationPending, acknowledgement_matches,
                         assemble_probe_source, ready_probe_modes, acquire_native_terminal_tail, native_pc_event_source,
                         reset_probe_cursor, commit_probe_prefix, check_round_start_range, read_probe_range,
                         request_capture_pause, check_cursor_lifetime, native_queue_reset_receipt,
                         atomic_publication_supports_pages, read_atomic_publication_pages,
                         finite_message_number as _finite_number,
                         reject_message_constant as _reject_constant,
                         unique_message_fields as _unique_fields)
from event_stream import StreamGap
from native_pc.probe_native_pc import BUILD_ID
from native_pc import probe_native_pc as access
from native_pc.windows_dll_loader import WindowsDllLoader


def _stopped_diagnostic_context(value):
    """Recognize only the two retained debug domains, never business facts."""
    if type(value) is not dict:
        return False
    if value.get('kind') == 'atomic_settlement_shadow':
        return type(value.get('shield_total_trace')) is dict
    keys = {'kind', 'diagnostic_version', 'hook', 'point', 'frame', 'game_time',
            'source', 'reason', 'target', 'target_uid', 'hp_before', 'hp_current',
            'observed_hp_drop', 'hp_identity_verified', 'entry_cached_uid',
            'entry_fresh_uid', 'return_cached_uid', 'return_fresh_uid',
            'entry_native_present', 'return_native_present'}
    checks = {'entry_source_check', 'return_source_check'}
    source_checks = ('unconfigured', 'getter_unavailable', 'getter_replaced',
                     'reference_unavailable', 'lineage_unavailable', 'valid',
                     'source_null', 'source_cached_uid', 'source_unity_invalid')
    if (set(value) not in (keys, keys | checks) or value.get('kind') != 'source_identity_hp_endpoints'
            or type(value['diagnostic_version']) is not int or value['diagnostic_version'] != 1
            or value['hook'] != 'Entity.ApplyModifier' or value['point'] != 'leave'
            or type(value['frame']) is not int or not 0 <= value['frame'] <= 9007199254740991
            or value['source'] is not None
            or value['reason'] not in ('source_cached_uid', 'source_unity_invalid',
                                       'source_null', 'source_evidence_unavailable')
            or not (value['target'] is None or type(value['target']) is str and len(value['target']) <= 200)
            or type(value['hp_identity_verified']) is not bool):
        return False
    if checks <= set(value) and any(type(value[key]) is not str or value[key] not in source_checks for key in checks):
        return False
    for key in ('target_uid', 'entry_cached_uid', 'entry_fresh_uid',
                'return_cached_uid', 'return_fresh_uid'):
        if not (value[key] is None or type(value[key]) is int and 0 <= value[key] <= 0xffffffff):
            return False
    for key in ('entry_native_present', 'return_native_present'):
        if value[key] is not None and type(value[key]) is not bool:
            return False
    try:
        if (type(value['game_time']) not in (int, float) or not isfinite(value['game_time'])
                or value['game_time'] < 0):
            return False
        for key in ('hp_before', 'hp_current', 'observed_hp_drop'):
            if value[key] is not None and (type(value[key]) not in (int, float) or not isfinite(value[key])):
                return False
    except OverflowError:
        return False
    return True


def retained_atomic_diagnostic_tail(value):
    """Validate stop-only debug evidence; never return a component or ACK fact."""
    keys={'version','domain','sequence','acknowledged','read_through','eligible','omitted','bytes','contexts'}
    integer=lambda v,upper=9007199254740991:type(v)is int and 0<=v<=upper
    if (type(value)is not dict or set(value)!=keys or type(value['version'])is not int or value['version']!=1
            or value['domain']!='retained_context_snapshot'
            or any(not integer(value[key])for key in ('sequence','acknowledged','read_through','eligible','omitted'))
            or not value['acknowledged']<=value['read_through']<=value['sequence']
            or not integer(value['bytes'],3*1024*1024) or type(value['contexts'])is not list
            or len(value['contexts'])>33 or value['eligible']-value['omitted']!=len(value['contexts'])):
        return None
    for item in value['contexts']:
        if (type(item)is not dict or set(item)!={'eventSequence','context'}
                or not integer(item['eventSequence']) or not value['acknowledged']<item['eventSequence']<=value['sequence']+1
                or not _stopped_diagnostic_context(item['context'])):
            return None
    try:
        if len(json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8'))>3*1024*1024:
            return None
    except (TypeError,ValueError,UnicodeError,RecursionError,OverflowError):
        return None
    return deepcopy(value)


def unpublished_study_receipt(value):
    """Inspect a bounded worker stop response without creating a drain or ACK."""
    if type(value) is not dict or set(value) != {'scope', 'last_edge', 'tail'}:
        return None
    tail = value['tail']
    keys = {'version', 'domain', 'sequence', 'acknowledged', 'read_through',
            'eligible', 'omitted', 'bytes', 'contexts'}
    if type(tail) is not dict or set(tail) != keys or tail['domain'] != 'retained_context_snapshot':
        return None
    numbers = [value['scope'], value['last_edge'], *(tail[k] for k in keys - {'domain', 'contexts'})]
    if (any(type(i) is not int or not 0 <= i < 2**53 for i in numbers)
            or not value['scope'] or tail['version'] != 1 or not 1024 <= tail['bytes'] <= 128*1024
            or not tail['sequence'] == tail['read_through'] == tail['acknowledged']
            or type(tail['contexts']) is not list or len(tail['contexts']) > 64
            or tail['eligible'] != tail['omitted'] + len(tail['contexts'])):
        return None
    for item in tail['contexts']:
        if (type(item) is not dict or set(item) != {'eventSequence', 'context'}
                or type(item['eventSequence']) is not int or item['eventSequence'] != tail['sequence']+1):
            return None
        note = item['context']
        if (type(note) is not dict or note.get('kind') != 'native_settlement_study'
                or type(note.get('version')) is not int or note['version'] != 1
                or type(note.get('id')) is not int or type(note.get('end')) is not int
                or not 0 < note['id'] < note['end'] <= value['last_edge']):
            return None
    try:
        if len(json.dumps(value, allow_nan=False, separators=(',', ':'))) <= 128*1024:
            return deepcopy(value)
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    return None


def unadmitted_atomic_diagnostic(value):
    """A bounded failed diagnostic admission is evidence of failure, not money."""
    if (type(value)is not dict or set(value)!={'version','domain','admission','sequence','context'}
            or type(value['version'])is not int or value['version']!=1 or value['domain']!='unadmitted_trace'
            or value['admission']not in ('count_budget','byte_budget','stopped')
            or type(value['sequence'])is not int or not 0<=value['sequence']<=9007199254740991
            or not _stopped_diagnostic_context(value['context'])):
        return None
    try:
        if len(json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8'))>256*1024:
            return None
    except (TypeError,ValueError,UnicodeError,RecursionError,OverflowError):
        return None
    return deepcopy(value)


# The wire diagnostic is reconstructed by server.cpp from this finite vocabulary.
# Never retain an arbitrary exception substring in normal capture logs.
SAMPLING_FAILURE_REASONS = {'sampling plan requires independent clock roots and cold fallback': 'plan_contract',
 'sampling clock bracket is not independent and paired': 'clock_contract',
 'invalid sampling capture plan': 'invalid_plan',
 'sampling checkpoint serial exhausted': 'serial_exhausted',
 'sampling owned view rejected structural capture': 'owned_view_structure',
 'sampling checkpoint violated owned boundary': 'owned_boundary',
 'sampling publication failed': 'publication_failed',
 'sampling publication certificate mismatch': 'publication_certificate_mismatch',
 'invalid sampling transaction operation': 'invalid_transaction',
 'invalid sample request identity': 'invalid_request_identity',
 'sample request no longer active': 'request_inactive',
 'sample request transaction binding changed': 'transaction_binding_changed',
 'sample request identity exhausted': 'request_identity_exhausted',
 'native sampling capture plan changed during setup': 'plan_changed_during_setup',
 'sampling checkpoint lacks native authority': 'checkpoint_authority',
 'invalid sampling checkpoint': 'invalid_checkpoint',
 'sampling publication lacks native authority': 'publication_authority'}


def sampling_failure_diagnostic(message):
    match = re.fullmatch(
        r'native runtime (?:mark|read|ack|terminal_read|initialize|request) failed; '
        r'error_type=(?:std::exception|Error|InternalError|TypeError|ReferenceError|RangeError|SyntaxError); ([^\r\n]+)',
        message)
    if match is None:
        return {}
    detail = match[1]
    parts = detail.split('; ')
    values = {}
    if parts[0].startswith('native_sampling_failure:'):
        stage = re.fullmatch(r'native_sampling_failure:v1,s=([1-7]),c=(0|[1-9]|[12][0-9]|3[0-2]),j=(0|[1-5][0-9]{2})', parts.pop(0))
        if stage is None:
            return {}
        values.update(sampling_failure_reason='native_stage_failure', sampling_stage=int(stage[1]),
                      sampling_lane_fault=int(stage[2]), sampling_json_exception_id=int(stage[3]))
    if parts and parts[0].startswith('native_sampling_gap:'):
        gap = re.fullmatch(r'native_sampling_gap:v1,t=(0|[1-9][0-9]{0,19}),r=(0|[1-9][0-9]{0,4}),'
            r'p=(0|[1-9][0-9]{0,4}),f=(-1|0|[1-9][0-9]{0,4}),g=([1-9]|1[0-6]),m=(0|[1-9][0-9]{0,6}),'
            r'k=((?:0|[1-9]|[12][0-9]|3[01])(?:\.(?:0|[1-9]|[12][0-9]|3[01])){0,15}),'
            r'q=(0|[12]:[0-9]{1,6}(?:\.[12]:[0-9]{1,6}){0,2})', parts.pop(0))
        if gap is None or int(gap[1]) > 2**64-1 or any(int(gap[i]) > 65535 for i in (2, 3, 4)) or int(gap[6]) > 1048576:
            return {}
        values.update(code='native_sampling_gap', replay_ticket=int(gap[1]), replay_role_id=int(gap[2]),
            replay_checkpoint=int(gap[3]), replay_field_id=int(gap[4]), replay_gap_count=int(gap[5]),
            metadata_read_size=int(gap[6]), replay_reason_codes=gap[7], replay_script_lines=gap[8])
        values.setdefault('sampling_failure_reason', 'owned_boundary')
    if values:
        return values if not parts else {}
    reason = SAMPLING_FAILURE_REASONS.get(detail)
    if reason is not None:
        return dict(sampling_failure_reason=reason)
    structural = re.fullmatch(r'sampling structural capture error: (0|[1-9]|10)', detail)
    if structural is not None:
        return dict(sampling_failure_reason='structural_capture_error',
                    sampling_capture_error_code=int(structural[1]))
    return {}


DLL_NAME = 'ArkDPS.NativeEvents.dll'
PROVIDER = 'arkdps-native-hooks'
PROTOCOL = 1
RUNTIME_SOURCES = ('engine.cpp', 'engine.h', 'engine_interceptor.h', 'engine_worker.h', 'engine_capture_lane.h',
                   'engine_capture_plan.h', 'engine_capture_config.h', 'engine_capture_pipeline.h', 'engine_terminal_fence.h', 'engine_capture_timing.h', 'engine_gc_policy.h', 'engine_vm_allocator.h',
                   'capture_queue.h', 'capture_descriptor.h', 'capture_planned_span.h', 'capture_memory_budget.h', 'capture_spill_pool.h', 'native_capture.cpp', 'native_capture.h',
                   'owned_replay_view.h', 'owned_replay_js.h', 'owned_role_index.h',
                   'server.cpp', 'hooks.S', 'thread_birth_tls.c', 'observed_page.c', 'bridge.js', 'publication.js', 'cold_plan.js', 'build.py',
                   'quickjs-2025-09-13-autoinit-retry.json')
NATIVE_HOOK_LICENSES = {
    'quickjs-LICENSE': '598fd7fc928e4350abce36e337ba5a1346923c5c692f5be92c3d8e29ddd7c18d',
    'minhook-LICENSE.txt': 'd5c2224982b0b95a16b098a561335fa93f3eaf4d0aa964b7843edb986df78dc8',
    'nlohmann-json-LICENSE.MIT': '86b998c792894ccb911a1cb7994f7a9652894e7a094c0b5e45be2f553f45cf14',
}
NATIVE_HOOK_DEPENDENCIES = tuple(dict(file=name, url=url, sha256=digest) for name, url, digest in (
    ('quickjs-2025-09-13.tar.xz', 'https://bellard.org/quickjs/quickjs-2025-09-13.tar.xz',
     '6f1f322aea3bb3a90858db85c9fe717013fde4df7dfcafe2f57e78f5bb4b4a0c'),
    ('minhook-1.3.4.tar.gz', 'https://codeload.github.com/TsudaKageyu/minhook/tar.gz/refs/tags/v1.3.4',
     '1aebeae4ca898330c507860acc2fca2eb335fe446a3a2b8444c3bf8b2660a14e'),
    ('json.hpp', 'https://raw.githubusercontent.com/nlohmann/json/v3.11.3/single_include/nlohmann/json.hpp',
     '9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'),
    ('nlohmann-json-LICENSE.MIT', 'https://raw.githubusercontent.com/nlohmann/json/v3.11.3/LICENSE.MIT',
     '86b998c792894ccb911a1cb7994f7a9652894e7a094c0b5e45be2f553f45cf14'),
))
NATIVE_HOOK_PACKAGE_PATH = 'collector/native_pc/native_event_runtime/' + DLL_NAME
NATIVE_HOOK_BUILD_MANIFEST_PATH = 'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.build.json'
NATIVE_HOOK_REQUIRED_SOURCES = (
    'app.py', 'desktop_bridge.py', 'desktop_launcher.py', 'capture_cli.py',
    'collection_session.py', 'collector.py', 'battle_lifecycle.py', 'event_capture.py',
    'event_probe.py', 'event_stream.py', 'snapshot_adapter.py',
    'stats_core.py', 'multiplayer_battle.py', 'autochess_context.py',
    'source_classification.py', 'native_pc_collector.py',
    'native_pc/__init__.py', 'native_pc/event_source.py', 'native_pc/internal_entry.py',
    'native_pc/internal_event_source.py', 'native_pc/native_hook_source.py',
    'native_pc/native_hook_runtime.py', 'native_pc/windows_dll_loader.py',
    'native_pc/pc_runtime_layout.py', 'native_pc/probe_native_pc.py', 'native_pc/probe_native_pc_battle.py',
    'native_pc/probe_native_pc_rows.py',
    'event_probe_native_pc.js', 'event_probe_runtime.js', 'event_probe_autochess.js', 'event_probe_store.js',
    'atomic_hp.py', 'atomic_components.py', 'atomic_resources.py', 'damage_settlement.py',
    'terminal_counters.py', 'boss_catalog.py',
)
_SHA256 = re.compile(r'[0-9a-f]{64}')


def _bounded_file_bytes(path, *, limit=64 * 1024 * 1024):
    # BufferedReader.read(limit + 1) can allocate the entire allowance even for
    # tiny files. Read through EOF in small blocks without trusting a stat size;
    # short reads and files growing during the read still obey the same limit.
    if limit < 0:
        raise ValueError('native hook payload exceeds limit')
    chunks, size = [], 0
    with path.open('rb') as stream:
        while True:
            chunk = stream.read(min(64 * 1024, limit - size + 1))
            if not chunk:
                return b''.join(chunks)
            size += len(chunk)
            if size > limit:
                raise ValueError('native hook payload exceeds limit')
            chunks.append(chunk)


def _portable_bytes(package, name, *, limit=64 * 1024 * 1024):
    path = package.joinpath(*PurePosixPath(name).parts)
    if not path.resolve().is_relative_to(package) or not path.is_file():
        raise RuntimeError('PC 组件缺件或路径越界。')
    try:
        return _bounded_file_bytes(path, limit=limit)
    except ValueError:
        raise RuntimeError('PC 组件文件超出大小限制。') from None


def _portable_json(data):
    value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_fields,
                       parse_float=_finite_number, parse_constant=_reject_constant)
    if not isinstance(value, dict):
        raise ValueError('package JSON must be an object')
    return value


def validate_native_hook_payload(binary, *, source_dir, license_dir=None, build_manifest_path=None,
                                 require_distribution_pins=True, read_file=None):
    """Validate existing bytes for packager, development or portable admission.

    Never compiles, imports supplied build code, downloads or loads a DLL.
    The portable reader additionally binds every read to release.files. The
    legacy development layout may omit redistribution pins/licenses only.
    """
    return _verify_payload_files(binary, source_dir=source_dir, license_dir=license_dir,
        build_manifest_path=build_manifest_path, require_distribution_pins=require_distribution_pins,
        read_file=read_file, source_names=RUNTIME_SOURCES)


def _verify_payload_files(binary, *, source_dir, license_dir, build_manifest_path=None,
                          require_distribution_pins=True, read_file=None, source_names):
    binary, source_dir = Path(binary), Path(source_dir)
    manifest_path = Path(build_manifest_path) if build_manifest_path else binary.with_suffix('.build.json')

    def read(path):
        if read_file is not None:
            return read_file(path)
        return _bounded_file_bytes(path)

    try:
        manifest_bytes = read(manifest_path)
        if len(manifest_bytes) > 4 * 1024 * 1024:
            raise ValueError('native hook build manifest exceeds limit')
        manifest = _portable_json(manifest_bytes)
        if (not isinstance(manifest.get('sha256'), str) or _SHA256.fullmatch(manifest['sha256']) is None
                or manifest['sha256'] != sha256(read(binary)).hexdigest()):
            raise RuntimeError('PC 实时 DLL 与构建清单摘要不一致，请重新构建。')
        sources = manifest.get('sources')
        if (manifest.get('provider') != PROVIDER or type(manifest.get('protocol')) is not int
                or manifest['protocol'] != PROTOCOL or not isinstance(sources, dict)
                or not source_names or set(sources) != set(source_names)
                or any(not isinstance(sources[name], str) or _SHA256.fullmatch(sources[name]) is None
                       or sha256(read(source_dir / name)).hexdigest() != sources[name]
                       for name in source_names)):
            raise RuntimeError('PC 实时组件源码与构建清单不一致，请重新构建。')
        if require_distribution_pins:
            if (manifest.get('dependencies') != list(NATIVE_HOOK_DEPENDENCIES)
                    or manifest.get('licenses') != NATIVE_HOOK_LICENSES or license_dir is None):
                raise ValueError('native hook dependency/license pins mismatch')
            for name, expected in NATIVE_HOOK_LICENSES.items():
                if sha256(read(Path(license_dir) / name)).hexdigest() != expected:
                    raise ValueError('native hook license bytes mismatch')
        return manifest
    except RuntimeError:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        raise RuntimeError('PC 实时组件载荷、构建清单或许可不一致，拒绝加载。') from None


def _portable_native_hook_binary(root, *, _read_capture=None):
    """Admit the explicit native component in a standard or isolated package.

    Hashes bind this bundle's files to its manifest, not to a digital signature
    or an adversary-proof trust root. No file from a developer runtime is used.
    This gate also runs when Python is invoked without the WPF entrypoint.
    """
    return _verify_portable_files(root, _read_capture=_read_capture, archived=None)


def _verify_portable_files(root, *, _read_capture=None, archived):
    """Pure inventory check. Loading always uses the current source set above."""
    root = root.resolve()
    package = root.parent
    try:
        if root.resolve() != package / 'collector':
            raise ValueError('fixed collector directory required')
        release_bytes = _portable_bytes(package, 'metadata/release.json', limit=16 * 1024 * 1024)
        release = _portable_json(release_bytes)
        source_names = RUNTIME_SOURCES
        if archived is not None:
            release_digest, build_digest, source_names = archived
            if (_read_capture is not None or sha256(release_bytes).hexdigest() != release_digest
                    or release.get('files', {}).get(NATIVE_HOOK_BUILD_MANIFEST_PATH) != build_digest):
                raise ValueError('pinned archive inventory changed')
        if _read_capture is not None:
            _capture_material_bytes(_read_capture, package / 'metadata/release.json', release_bytes)
        if (type(release.get('format')) is not int or release['format'] != 2
                or type(release.get('protocol')) is not int or release['protocol'] != PROTOCOL
                or not isinstance(release.get('head'), str) or re.fullmatch(r'[0-9a-f]{40}', release['head']) is None):
            raise ValueError('invalid release identity')
        component = release.get('native_pc_native_hooks')
        if not isinstance(component, dict):
            raise RuntimeError('此便携包未包含 PC 事件组件。')
        # These flags record acceptance facts, not ABI or distribution support.
        released = component.get('scope') == 'official-pc'
        if (type(component.get('protocol')) is not int or component['protocol'] != PROTOCOL
                or component.get('provider') != PROVIDER
                or component.get('scope') not in ('official-pc', 'official-pc-startup-test')
                or component.get('path') != NATIVE_HOOK_PACKAGE_PATH
                or component.get('build_manifest_path') != NATIVE_HOOK_BUILD_MANIFEST_PATH
                or component.get('experimental') is not (not released)
                or component.get('default_platform') != 'native_pc' or component.get('default_backend') != 'native'
                or component.get('supported_source_builds') != list(access.KNOWN_BUILDS)
                or type(component.get('performance_verified')) is not bool
                or type(component.get('autochess_handoff_verified')) is not bool
                or not released and (component['performance_verified'] or component['autochess_handoff_verified'])):
            raise ValueError('invalid native component')
        if not released and (any(release.get(key) is not None for key in ('frida', 'frida_wheel_sha256', 'native_pc_gadget'))
                or any(key in release for key in ('frida_server', 'update_protocol',
                                                  'native_pc_event_backend', 'internal_event_backend'))):
            raise ValueError('not an isolated no-Frida startup-test variant')
        files = release.get('files')
        if not isinstance(files, dict) or not files or len(files) > 100000:
            raise ValueError('invalid file inventory')
        canonical = set()
        for name, digest in files.items():
            if (not isinstance(name, str) or not name or '\\' in name or ':' in name
                    or PurePosixPath(name).is_absolute() or PurePosixPath(name).as_posix() != name
                    or any(part in ('', '.', '..') or part.endswith((' ', '.')) for part in name.split('/'))
                    or name.casefold() in canonical or not isinstance(digest, str) or _SHA256.fullmatch(digest) is None):
                raise ValueError('invalid or aliased inventory path/hash')
            canonical.add(name.casefold())
            if not released and name.casefold().startswith(('python/lib/site-packages/frida', 'python/lib/site-packages/_frida',
                                           'collector/vendor/frida/', 'collector/frida-server/')):
                raise ValueError('Frida payload in startup-test inventory')
        site_packages = package / 'python/Lib/site-packages'
        if not released and (any(path.exists() for path in (root / 'vendor/frida', root / 'frida-server'))
                or (site_packages.is_dir() and any(path.name.casefold().startswith(('frida', '_frida'))
                                                  for path in site_packages.iterdir()))):
            raise ValueError('unlisted Frida payload in startup-test bundle')

        def verified(name):
            expected = files.get(name)
            if not isinstance(expected, str) or _SHA256.fullmatch(expected) is None:
                raise ValueError('required file missing from inventory')
            data = _portable_bytes(package, name)
            if sha256(data).hexdigest() != expected:
                raise ValueError('packaged file hash mismatch')
            if _read_capture is not None:
                _capture_material_bytes(_read_capture, package / name, data)
            return data

        for field, name in (('sha256', NATIVE_HOOK_PACKAGE_PATH),
                            ('build_manifest_sha256', NATIVE_HOOK_BUILD_MANIFEST_PATH)):
            if (not isinstance(component.get(field), str) or _SHA256.fullmatch(component[field]) is None
                    or component[field] != files.get(name)):
                raise ValueError('component hash differs from release inventory')
        build = _verify_payload_files(package / NATIVE_HOOK_PACKAGE_PATH, source_names=source_names,
            source_dir=package / 'collector/native_pc/native_event_runtime', license_dir=package / 'licenses',
            read_file=lambda path: verified(path.relative_to(package).as_posix()))
        if build['sha256'] != component['sha256']:
            raise ValueError('component/build digest mismatch')
        for name in NATIVE_HOOK_REQUIRED_SOURCES:
            verified('collector/' + name)
        # New optional collector modules are not a way around the fixed core
        # list. Runtime data is not imported source and is intentionally local.
        code_paths = {path.relative_to(package).as_posix() for path in root.rglob('*')
                      if path.is_file() and path.suffix.casefold() in ('.py', '.js')
                      and path.relative_to(root).parts[0] != 'runtime'
                      and '__pycache__' not in path.parts}
        code_paths.update(name for name in files if name.startswith('collector/')
                          and PurePosixPath(name).suffix.casefold() in ('.py', '.js')
                          and not name.startswith('collector/runtime/'))
        for name in code_paths:
            verified(name)
        return package / NATIVE_HOOK_PACKAGE_PATH
    except RuntimeError:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        raise RuntimeError('PC 组件与便携包清单不一致，拒绝加载。') from None


class _Overlapped(ctypes.Structure):
    _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD), ('hEvent', wintypes.HANDLE)]


class NativeRequestRejected(ObserverReadRetry):
    """A complete, authenticated reply rejected this operation only."""

    def __init__(self, code):
        super().__init__(f'PC 请求未完成（{code}）')
        self.code = code

    @classmethod
    def from_result(cls, result):
        error = result['native_request_error']
        if (set(result) - {'native_request_error', 'queue_epoch'} or type(error) is not dict
                or ('queue_epoch' in result and (type(result['queue_epoch']) is not int
                    or not 1 <= result['queue_epoch'] <= 2**53-1))):
            raise RuntimeError('invalid native request rejection')
        code = error.get('code')
        if code == 'response_too_large':
            if (set(error) - {'code', 'bytes', 'limit', 'requested_event_count'}
                    or any(type(error.get(key)) is not int or not 0 < error[key] <= 2**53-1
                           for key in ('limit', 'bytes')) or error['bytes'] <= error['limit']
                    or ('requested_event_count' in error and (type(error['requested_event_count']) is not int
                        or not 0 <= error['requested_event_count'] <= 2**53-1))):
                raise RuntimeError('invalid native response limit diagnostic')
        elif (code not in ('request_rejected', 'resume_rejected')
                or set(error) - {'code', 'diagnostic'}
                or ('diagnostic' in error and (type(error['diagnostic']) is not str
                    or len(error['diagnostic']) > 300))):
            raise RuntimeError('invalid native request rejection')
        return cls(code)


class NativePipe:
    """One serial newline channel, bounded I/O, no reuse after a timed-out RPC."""

    max_response_bytes = 9 * 1024 * 1024
    max_request_bytes = 2 * 1024 * 1024

    def __init__(self, name, pid, *, timeout=5.0):
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        signatures = (
            ('CreateFileW', [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE], wintypes.HANDLE),
            ('WaitNamedPipeW', [wintypes.LPCWSTR, wintypes.DWORD], wintypes.BOOL),
            ('GetNamedPipeServerProcessId', [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            ('CreateEventW', [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE),
            ('ReadFile', [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                           ctypes.POINTER(_Overlapped)], wintypes.BOOL),
            ('WriteFile', [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                            ctypes.POINTER(_Overlapped)], wintypes.BOOL),
            ('GetOverlappedResult', [wintypes.HANDLE, ctypes.POINTER(_Overlapped),
                                     ctypes.POINTER(wintypes.DWORD), wintypes.BOOL], wintypes.BOOL),
            ('CancelIoEx', [wintypes.HANDLE, ctypes.POINTER(_Overlapped)], wintypes.BOOL),
            ('WaitForSingleObject', [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
            ('CloseHandle', [wintypes.HANDLE], wintypes.BOOL),
        )
        for key, arguments, result in signatures:
            function = getattr(self.kernel, key)
            function.argtypes, function.restype = arguments, result
        self.handle = None
        self._pending = None
        self._lock = Lock()
        self._id = 0
        self._poisoned = False
        self._buffer = bytearray()
        deadline = time.monotonic() + timeout
        while True:
            handle = self.kernel.CreateFileW(name, 0xC0000000, 0, None, 3, 0x40000000, None)
            if handle not in (None, ctypes.c_void_p(-1).value):
                self.handle = handle
                break
            error = ctypes.get_last_error()
            remaining = deadline - time.monotonic()
            if error not in (2, 231) or remaining <= 0:
                raise OSError(error, 'native observer pipe is unavailable')
            self.kernel.WaitNamedPipeW(name, max(1, min(50, int(remaining * 1000))))
            time.sleep(max(0, min(.01, deadline - time.monotonic())))
        owner = wintypes.DWORD()
        if not self.kernel.GetNamedPipeServerProcessId(self.handle, ctypes.byref(owner)) or owner.value != pid:
            self.close()
            raise RuntimeError('native observer pipe belongs to a different process')

    def _io(self, operation, buffer, size, deadline):
        event = self.kernel.CreateEventW(None, True, False, None)
        if not event:
            raise ctypes.WinError(ctypes.get_last_error())
        overlap = _Overlapped(hEvent=event)
        transferred = wintypes.DWORD()
        try:
            done = getattr(self.kernel, operation)(self.handle, buffer, size, ctypes.byref(transferred),
                                                   ctypes.byref(overlap))
            if not done:
                error = ctypes.get_last_error()
                if error != 997:
                    raise OSError(error, 'native observer pipe I/O failed')
                remaining = max(0, int((deadline - time.monotonic()) * 1000))
                status = self.kernel.WaitForSingleObject(event, remaining)
                if status != 0:
                    self._poisoned = True
                    # Cancellation is a request. The retired connection holds
                    # these objects until the event confirms actual completion.
                    self._pending = (buffer, overlap, event, transferred)
                    event = None
                    self.kernel.CancelIoEx(self.handle, ctypes.byref(overlap))
                    raise ObserverReadRetry('native observer pipe I/O timed out; connection cannot be reused')
                if not self.kernel.GetOverlappedResult(self.handle, ctypes.byref(overlap),
                                                       ctypes.byref(transferred), False):
                    raise OSError(ctypes.get_last_error(), 'native observer pipe completion failed')
            return transferred.value
        finally:
            if event is not None:
                self.kernel.CloseHandle(event)

    def _record_request_failure(self, error, reason, stage, request_bytes, response_bytes):
        # Failure-only context from this request, never raw reply/exception text.
        # It grants no recovery authority and cannot replace the original error.
        if can_contain_feature_failure(error):
            try:
                error.native_pipe_failure = sanitize_native_pipe_failure(dict(
                    version=1, reason=reason, stage=stage, request_id=self._id,
                    request_bytes=request_bytes, response_bytes=response_bytes))
            except Exception:
                pass

    def request(self, operation, *, timeout=5.0, **arguments):
        with self._lock:
            if self.handle is None or self._poisoned:
                error = RuntimeError('native observer pipe is closed or has an incomplete request')
                self._record_request_failure(error, 'unavailable', 'admission', 0, 0)
                raise error
            request_id = self._id + 1
            try:
                raw = json.dumps(dict(id=request_id, operation=operation, **arguments),
                                 ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8') + b'\n'
            except (ValueError, TypeError, OverflowError) as exc:
                raise NativeRequestRejected('invalid_local_request') from exc
            if len(raw) > self.max_request_bytes:
                raise NativeRequestRejected('request_too_large')
            self._id = request_id
            deadline = time.monotonic() + timeout
            stage, reason, response_bytes = 'write', None, len(self._buffer)
            try:
                written = 0
                while written < len(raw):
                    chunk = ctypes.create_string_buffer(raw[written:])
                    count = self._io('WriteFile', chunk, len(raw) - written, deadline)
                    if not count:
                        reason = 'write_no_progress'
                        raise RuntimeError('native observer pipe stopped accepting requests')
                    written += count
                stage = 'read'
                while b'\n' not in self._buffer:
                    if len(self._buffer) > self.max_response_bytes:
                        reason = 'response_too_large'
                        raise RuntimeError('native observer response exceeds its limit')
                    chunk = ctypes.create_string_buffer(65536)
                    count = self._io('ReadFile', chunk, len(chunk), deadline)
                    if not count:
                        reason = 'response_closed'
                        raise RuntimeError('native observer pipe closed before replying')
                    self._buffer.extend(chunk.raw[:count])
                    response_bytes = len(self._buffer)
                stage = 'decode'
                line, _, tail = self._buffer.partition(b'\n')
                self._buffer = bytearray(tail)
                if len(line) > self.max_response_bytes or tail:
                    reason = 'unsolicited_data' if tail else 'response_too_large'
                    raise RuntimeError('native observer returned oversized or unsolicited data')
                try:
                    reply = json.loads(line.decode('utf-8'), object_pairs_hook=_unique_fields,
                                       parse_float=_finite_number, parse_constant=_reject_constant)
                except ValueError as exc:
                    reason = 'invalid_json'
                    raise RuntimeError('native observer returned invalid JSON') from exc
                stage = 'envelope'
                if (not isinstance(reply, dict) or type(reply.get('id')) is not int
                        or reply['id'] != self._id or set(reply) - {'id', 'result', 'error', 'queue_failure', 'publication_failure', 'runtime_failure'}
                        or (any(key in reply for key in ('queue_failure', 'publication_failure', 'runtime_failure'))
                            and (not reply.get('error') or 'result' in reply))):
                    reason = 'envelope_mismatch'
                    raise RuntimeError('native observer response ID or envelope mismatch')
                if reply.get('error'):
                    stage, reason = 'server', 'runtime_error'
                    failure = None
                    publication_failure = None
                    if 'queue_failure' in reply:
                        from metrics import sanitize_native_queue_failure
                        failure = sanitize_native_queue_failure(reply['queue_failure'])
                    if 'publication_failure' in reply:
                        from metrics import sanitize_native_publication_failure
                        publication_failure = sanitize_native_publication_failure(reply['publication_failure'])
                    runtime_failure = sanitize_native_runtime_failure(reply.get('runtime_failure'))
                    if failure is not None or publication_failure is not None or runtime_failure is not None:
                        error = RuntimeError(str(reply['error']))
                        if failure is not None:
                            error.queue_failure = failure
                        if publication_failure is not None:
                            error.publication_failure = publication_failure
                        if runtime_failure is not None:
                            error.runtime_failure = runtime_failure
                        raise error
                    raise RuntimeError(str(reply['error']))
                stage = 'result'
                if not isinstance(reply.get('result'), dict):
                    reason = 'result_not_object'
                    raise RuntimeError('native observer returned a non-object result')
                result = reply['result']
                if 'native_request_error' in result:
                    raise NativeRequestRejected.from_result(result)
                return result
            except NativeRequestRejected:
                raise
            except BaseException as exc:
                self._poisoned = True
                if reason is None:
                    reason = ('io_timeout' if isinstance(exc, ObserverReadRetry)
                              else 'io_error' if isinstance(exc, OSError) else 'unexpected_error')
                self._record_request_failure(exc, reason, stage, len(raw), response_bytes)
                raise

    def close(self):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError('native observer pipe request is still active')
        try:
            if self.handle is None:
                return
            if self._pending is not None:
                _buffer, _overlap, event, _transferred = self._pending
                if self.kernel.WaitForSingleObject(event, 0) != 0:
                    raise RuntimeError('native observer pipe cancellation is still pending')
                self.kernel.CloseHandle(event)
                self._pending = None
            self.kernel.CloseHandle(self.handle)
            self.handle = None
        finally:
            self._lock.release()


class PcLedgerPipe(NativePipe):
    """Admit only C8 game data. Transport controls and offline readers own no payment."""

    def request(self, operation, **arguments):
        return require_pc_ledger_reply(operation, super().request(operation, **arguments))


def native_hook_binary(root, *, _read_capture=None):
    """Resolve development bytes or the validated portable native component."""
    root = Path(root)
    if root.name.casefold() == 'collector' or (root.parent / 'metadata').exists():
        return _portable_native_hook_binary(root, _read_capture=_read_capture)
    binary = root / 'runtime/native-pc/native-event-runtime' / DLL_NAME
    manifest_path = binary.with_suffix('.build.json')
    if not binary.is_file() or not manifest_path.is_file():
        raise RuntimeError('请先构建 PC 实时组件：python native_pc/native_event_runtime/build.py')
    def read(path):
        data = _bounded_file_bytes(Path(path))
        _capture_material_bytes(_read_capture, path, data)
        return data
    validate_native_hook_payload(binary, source_dir=root / 'native_pc/native_event_runtime',
                                 require_distribution_pins=False, read_file=read if _read_capture is not None else None)
    return binary


def _effective_native_environment():
    hp = os.environ.get('ARKDPS_TRACE_HP_CONTEXT') == '1'
    native = os.environ.get('ARKDPS_STUDY_NATIVE_SETTLEMENT') == '1'
    return (hp, hp and os.environ.get('ARKDPS_TRACE_NESTED_PARENT') == '1',
            os.environ.get('ARKDPS_STUDY_APPLY_RESULTS') == '1',
            native, native and os.environ.get('ARKDPS_STUDY_NATIVE_SCALE') == '1')


def _current_native_environment(value):
    return (type(value) is tuple and all(type(v) is bool for v in value)
            and value == _effective_native_environment())


def _native_source(root, autochess_enabled=None, *, read_file=None, effective_env=None):
    from native_pc.internal_entry import require_pc_ledger
    require_pc_ledger(root)
    assembled = assemble_probe_source('native_pc', directory=root, read_file=read_file)
    source = assembled.source
    if autochess_enabled is not None:
        source = 'globalThis.arkdpsAutoChessMode = ' + json.dumps(
            'all' if autochess_enabled() else 'local') + ';\n' + source
    hp, nested, study, native, scale = _effective_native_environment() if effective_env is None else effective_env
    if native:
        if study or hp:
            raise ValueError('原生结算研究须单独启用，不能叠加其他诊断。')
        path = Path(root) / 'event_probe_study.js'
        content = path.read_bytes() if read_file is None else read_file(path)
        if type(content) is not bytes:
            raise TypeError('study source must be immutable bytes')
        source = content.decode('utf-8').replace('\r\n', '\n') + '\n' + source
        if scale:
            source = 'globalThis.arkdpsStudyNativeScale=true;\n' + source
    if study:
        source = 'globalThis.arkdpsStudyApplyResults=true;\n' + source
    if hp:
        source = 'globalThis.arkdpsTraceHpContext = true;\n' + source
        if nested:
            source = 'globalThis.arkdpsTraceNestedParent = true;\n' + source
    return assembled, source


def _capture_material_bytes(capture, path, data):
    if capture is None:
        return
    if type(data) is not bytes:
        raise TypeError('native material requires immutable file bytes')
    path = Path(path).resolve()
    if path in capture and capture[path] != data:
        raise RuntimeError('原生载荷在同次完整校验期间改变')
    capture[path] = data


@dataclass(frozen=True)
class NativeHookMaterial:
    """Private per-owner validated bytes, not a path/Boolean cache or credential.

    Critical prepare code is already imported at this module's top level. No
    supplied Python/build source is imported or executed by material creation.
    Hashes prove byte consistency, not an adversary-proof package signature.
    """
    root: Path
    image: bytes = field(repr=False)
    assembled: AssembledProbeSource = field(repr=False)
    source: str = field(repr=False)
    effective_env: tuple
    image_sha256: str
    build_manifest_sha256: str
    release_sha256: str | None
    provenance: tuple = field(repr=False)


def prepare_native_hook_material(root):
    """Run every existing hash gate once, assemble from those exact JS reads.

    A new call always revalidates. Callers may keep this immutable result only
    for their current root/environment lifecycle, before arming their watch.
    """
    root = Path(root).resolve()
    environment = _effective_native_environment()
    captured = {}
    binary = native_hook_binary(root, _read_capture=captured)
    binary_key, manifest_key = binary.resolve(), binary.with_suffix('.build.json').resolve()
    image, manifest_bytes = captured[binary_key], captured[manifest_key]
    portable = root.name.casefold() == 'collector' or (root.parent / 'metadata').exists()
    def source_read(path):
        key = Path(path).resolve()
        if key not in captured:
            if portable:
                raise RuntimeError('原生便携包缺少同次已校验的业务源码')
            _capture_material_bytes(captured, path, Path(path).read_bytes())
        return captured[key]
    assembled, source = _native_source(root, None, read_file=source_read, effective_env=environment)
    if _effective_native_environment() != environment:
        raise RuntimeError('原生探针环境参数在完整校验期间改变')
    image_hash = sha256(image).hexdigest()
    if _portable_json(manifest_bytes).get('sha256') != image_hash:
        raise RuntimeError('原生已验证字节与构建摘要不一致')
    base = root.parent if portable else root
    provenance = []
    for path, data in captured.items():
        try:
            name = path.relative_to(base).as_posix()
        except ValueError:
            raise RuntimeError('原生已验证载荷路径越界') from None
        provenance.append((name, sha256(data).hexdigest()))
    release = captured.get((root.parent / 'metadata/release.json').resolve()) if portable else None
    return NativeHookMaterial(root, image, assembled, source, environment, image_hash,
        sha256(manifest_bytes).hexdigest(), sha256(release).hexdigest() if release is not None else None,
        tuple(sorted(provenance)))


def default_native_staging_root():
    """Return the local fast-volume directory for birth-independent staging.

    The collector runtime directory can live on a slow or busy volume (for
    example the E: SATA disk used by dev.53 packages). Creating a session
    directory and copying the DLL there only after process birth delayed the
    remote LoadLibraryW until the game had already initialized. Stage on the
    user's local volume before arming instead. Resolve before the game starts;
    this is never called from the post-birth hot path.
    """
    base = os.environ.get('LOCALAPPDATA') or tempfile.gettempdir()
    return (Path(base).expanduser() / 'ArkDPS' / 'native-hook-sessions').resolve()


@dataclass(frozen=True)
class _NativeHookSession:
    folder: Path
    staged: Path
    nonce: str
    token: str


class PrestagedNativeHooks:
    """Validated, birth-independent session material prepared before arming.

    A preflight creates the first nonce directory and writes the immutable DLL
    once on a local fast volume. Each process birth then acquires a session:
    the first uses the pre-created directory; later births for the same frozen
    material create a fresh nonce directory with a hard link (or copy fallback)
    so the 5.3 MiB DLL is never rewritten on the post-birth hot path. Only the
    birth-bound JSON configuration is written after process birth.
    """

    def __init__(self, *, game_root, root, runtime_dir, staging_root, material, source_build,
                 source, source_json, image_sha256, folder, staged, nonce, token, expected_exe):
        self.game_root = game_root
        self.root = root
        self.runtime_dir = runtime_dir
        self.staging_root = staging_root
        self.material = material
        self.source_build = source_build
        self.source = source
        self.source_json = source_json
        self.image_sha256 = image_sha256
        self.folder = folder
        self.staged = staged
        self.nonce = nonce
        self.token = token
        self.expected_exe = expected_exe
        self._lock = Lock()
        self._first_available = True
        self._used = False
        self._closed = False

    def _effective_environment(self):
        return self.material.effective_env

    def config_bytes(self, pipe, token, process_instance):
        """Serialize the birth-bound config without re-encoding the large source."""
        prefix = ('{"pipe": ' + json.dumps(pipe, ensure_ascii=False, allow_nan=False)
                  + ', "token": ' + json.dumps(token, ensure_ascii=False, allow_nan=False)
                  + ', "process_instance": ' + json.dumps(list(process_instance),
                      ensure_ascii=False, allow_nan=False)
                  + ', "source": ').encode('utf-8')
        return prefix + self.source_json + b'}'

    def acquire(self):
        with self._lock:
            if self._closed:
                raise RuntimeError('原生预留会话已关闭')
            if self._first_available:
                self._first_available = False
                self._used = True
                return _NativeHookSession(self.folder, self.staged, self.nonce, self.token)
            nonce, token = secrets.token_hex(16), secrets.token_hex(32)
            folder = self.staging_root / nonce
            folder.mkdir(parents=True, exist_ok=False)
            staged = folder / DLL_NAME
            try:
                try:
                    os.link(self.staged, staged)
                except OSError:
                    staged.write_bytes(self.material.image)
            except BaseException:
                try:
                    staged.unlink(missing_ok=True)
                except OSError:
                    pass
                try:
                    folder.rmdir()
                except OSError:
                    pass
                raise
            self._used = True
            return _NativeHookSession(folder, staged, nonce, token)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._used:
                # Leave attempted session files as evidence, matching the
                # existing ownership cleanup contract. Only the JSON config is
                # removed by the preparation/observer owner.
                return
            errors = {}
            try:
                self.staged.unlink(missing_ok=True)
            except Exception as exc:
                errors['staged'] = str(exc)
            if 'staged' not in errors:
                try:
                    self.folder.rmdir()
                except Exception as exc:
                    errors['folder'] = str(exc)
            if errors:
                raise RuntimeError('; '.join(f'{key}: {value}' for key, value in errors.items()))


class PreparedNativeHooks:
    """Own an ordinary early DLL load, without connecting or evaluating JS.

    The native server waits at most 120 seconds for its first connection. A
    preparation belongs to exactly one process birth and is never resubmitted.
    When created by NativeHookRuntime, all heavy validation and staging happen
    in prestage() during preflight before arming; prepare() after process birth
    only verifies cheap identity facts, writes the small birth-bound config on
    the local staging volume, and issues the remote load.
    """

    valid_seconds = 120.0

    @classmethod
    def prestage(cls, game_root, *, root=None, runtime_dir=None, staging_root=None,
                 material=None, source_build=None):
        """Create and validate all birth-independent session material.

        Must run before arming the process watch. This function performs the
        game-build-independent material validation, session directory creation,
        and immutable DLL write that previously ran after process birth.
        """
        game_root = Path(game_root).expanduser().resolve()
        root_path = Path(root) if root else Path(__file__).resolve().parents[1]
        if source_build is None:
            build, _ = access.verify_build(game_root)
            if build.get('known_build') is not True or build.get('amd64') is not True:
                raise RuntimeError('预加载需要已适配且指纹匹配的 Windows x64 PC 客户端')
            source_build = build.get('source_build')
        if type(source_build) is not str or source_build not in access.KNOWN_BUILDS:
            raise RuntimeError('预加载需要已适配且指纹匹配的 Windows x64 PC 客户端')
        root_path = root_path.resolve()
        if material is None:
            material = prepare_native_hook_material(root_path)
        if (type(material) is not NativeHookMaterial or material.root != root_path
                or not _current_native_environment(material.effective_env)
                or type(material.image) is not bytes or type(material.source) is not str
                or type(material.assembled) is not AssembledProbeSource
                or sha256(material.image).hexdigest() != material.image_sha256):
            raise RuntimeError('原生已校验载荷类型、源码目录、环境或字节摘要不匹配')
        source = native_pc_event_source(material.source, source_build)
        runtime_path = (Path(runtime_dir) if runtime_dir
                        else root_path / 'runtime/native-pc/native-hook-sessions')
        base = (Path(staging_root).expanduser().resolve() if staging_root is not None
                else default_native_staging_root())
        base.mkdir(parents=True, exist_ok=True)
        nonce, token = secrets.token_hex(16), secrets.token_hex(32)
        folder = base / nonce
        folder.mkdir(parents=True, exist_ok=False)
        staged = folder / DLL_NAME
        try:
            staged.write_bytes(material.image)
        except BaseException:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                folder.rmdir()
            except OSError:
                pass
            raise
        source_json = json.dumps(source, ensure_ascii=False, allow_nan=False).encode('utf-8')
        expected_exe = os.path.normcase(os.path.abspath(str(game_root / 'Arknights.exe')))
        return PrestagedNativeHooks(game_root=game_root, root=root_path, runtime_dir=runtime_path,
            staging_root=base, material=material, source_build=source_build, source=source,
            source_json=source_json, image_sha256=material.image_sha256, folder=folder, staged=staged,
            nonce=nonce, token=token, expected_exe=expected_exe)

    def __init__(self, game_root, *, root=None, runtime_dir=None, loader_factory=WindowsDllLoader,
                 material=None, prestaged=None):
        if prestaged is not None:
            if type(prestaged) is not PrestagedNativeHooks:
                raise TypeError('预加载需要原生预留会话')
            if Path(game_root).expanduser() != prestaged.game_root:
                raise RuntimeError('原生预留会话与游戏目录不匹配')
            if root is not None and Path(root) != prestaged.root:
                raise RuntimeError('原生预留会话与源码目录不匹配')
            if runtime_dir is not None and Path(runtime_dir) != prestaged.runtime_dir:
                raise RuntimeError('原生预留会话与运行时目录不匹配')
            if material is not None and material is not prestaged.material:
                raise RuntimeError('原生预留会话与已校验物料不匹配')
            self.game_root = prestaged.game_root
            self.root = prestaged.root
            self.runtime_dir = prestaged.runtime_dir
            self.material = prestaged.material
            self._expected_exe = prestaged.expected_exe
            self._expected_game = os.path.normcase(os.path.abspath(str(prestaged.game_root)))
        else:
            self.game_root = Path(game_root).expanduser().resolve()
            self.root = Path(root).resolve() if root else Path(__file__).resolve().parents[1]
            self.runtime_dir = Path(runtime_dir) if runtime_dir else self.root / 'runtime/native-pc/native-hook-sessions'
            self.material = material
            self._expected_exe = self._expected_game = None
        self._prestaged = prestaged
        self.loader_factory = loader_factory
        self.process_instance = None
        self.prepared_at = self.expires_at = self.prepared_wall_time = None
        self.claimed = False
        self.hook_disable_confirmed = True  # No authentication or JS has run.
        self.cleanup_errors = {}
        self.cancelled = lambda: False
        self.commit = lambda operation: operation()
        self._lock = Lock()
        self._attempted = self._prepared = self._closed = False
        self.source_build = None
        self._loader = self._config = self._staged = None
        self._assembled = self._source = self._pipe_name = self._token = None
        self._image_sha256 = self._config_sha256 = None

    def _same_game_image(self, image):
        if self._expected_exe is not None:
            # Fast lexical comparison avoids opening the running executable on
            # the game volume after birth. Fall back to canonical resolution
            # for a symlinked launch path so the old identity contract holds.
            if os.path.normcase(os.path.abspath(str(image))) == self._expected_exe:
                return True
            return access.same_path(image, self.game_root / 'Arknights.exe')
        return access.same_path(image, self.game_root / 'Arknights.exe')

    def _same_selected_root(self, selected_root):
        if self._expected_game is not None:
            if os.path.normcase(os.path.abspath(str(selected_root))) == self._expected_game:
                return True
            return access.same_path(selected_root, self.game_root)
        return access.same_path(selected_root, self.game_root)

    def _identity(self):
        loader = self._loader
        if (loader.created_filetime != self.process_instance[1]
                or loader.api.process_times(loader.handle)[0] != self.process_instance[1]
                or loader.api.exit_code(loader.handle) != 259
                or not self._same_game_image(loader.api.image_path(loader.handle))):
            raise RuntimeError('预加载目标进程实例或游戏路径已变化')

    def prepare(self, process_instance):
        with self._lock:
            if self._attempted or self._closed:
                raise RuntimeError('原生组件准备对象不能重复加载')
            self._attempted = True
            if (not isinstance(process_instance, (tuple, list)) or len(process_instance) != 2
                    or any(type(part) is not int or part <= 0 for part in process_instance)):
                raise ValueError('预加载需要有效的进程实例')
            self.process_instance = tuple(process_instance)
            if self.cancelled():
                raise InterruptedError('原生组件预加载已取消')
            prestaged = self._prestaged
            if prestaged is not None:
                # All build verification, material hashing, session directory
                # creation and immutable DLL writes happened before arming.
                if prestaged._closed:
                    raise RuntimeError('原生预留会话已关闭')
                if prestaged._effective_environment() != _effective_native_environment():
                    raise RuntimeError('原生已校验载荷环境或字节摘要不匹配')
                material = self.material
                if material is not prestaged.material:
                    raise RuntimeError('原生预留会话与已校验物料不匹配')
                source_build = prestaged.source_build
                if type(source_build) is not str or source_build not in access.KNOWN_BUILDS:
                    raise RuntimeError('预加载需要已适配且指纹匹配的 Windows x64 PC 客户端')
                if (type(material) is not NativeHookMaterial or material.root != self.root
                        or not _current_native_environment(material.effective_env)
                        or type(material.image) is not bytes or type(material.source) is not str
                        or type(material.assembled) is not AssembledProbeSource
                        or material.image_sha256 != prestaged.image_sha256):
                    raise RuntimeError('原生已校验载荷类型、源码目录、环境或字节摘要不匹配')
                self.source_build = source_build
                image, self._image_sha256 = material.image, prestaged.image_sha256
                self._assembled = material.assembled
                self._source = prestaged.source
                if native_pc_event_source(material.source, source_build) != self._source:
                    raise RuntimeError('原生预留会话的探针源码已变化')
            else:
                build, _ = access.verify_build(self.game_root)
                source_build = build.get('source_build')
                if (build.get('known_build') is not True or build.get('amd64') is not True
                        or type(source_build) is not str or source_build not in access.KNOWN_BUILDS):
                    raise RuntimeError('预加载需要已适配且指纹匹配的 Windows x64 PC 客户端')
                self.source_build = source_build
                material = self.material
                if material is None:
                    material = prepare_native_hook_material(self.root)
                if (type(material) is not NativeHookMaterial or material.root != self.root
                        or not _current_native_environment(material.effective_env)
                        or type(material.image) is not bytes or type(material.source) is not str
                        or type(material.assembled) is not AssembledProbeSource
                        or sha256(material.image).hexdigest() != material.image_sha256):
                    raise RuntimeError('原生已校验载荷类型、源码目录、环境或字节摘要不匹配')
                self.material = material
                image, self._image_sha256 = material.image, material.image_sha256
                self._assembled = material.assembled
                self._source = native_pc_event_source(material.source, source_build)
            self._loader = self.loader_factory(self.process_instance[0])
            self._identity()
            self._loader.cancelled = lambda: self.cancelled()
            self._loader.commit = lambda operation: self.commit(operation)
            self._loader.before_mutation = self._identity
            if prestaged is not None:
                session = prestaged.acquire()
                nonce, self._token = session.nonce, session.token
                self._staged = session.staged
            else:
                nonce, self._token = secrets.token_hex(16), secrets.token_hex(32)
                folder = self.runtime_dir / nonce
                folder.mkdir(parents=True, exist_ok=False)
                self._staged = folder / DLL_NAME
                self._staged.write_bytes(image)
            self._pipe_name = rf'\\.\pipe\ArkDPS.NativeEvents.{self.process_instance[0]}-{nonce}'
            self._config = self._staged.with_suffix('.json')
            if prestaged is not None:
                raw = prestaged.config_bytes(self._pipe_name, self._token, self.process_instance)
            else:
                raw = json.dumps(dict(pipe=self._pipe_name, token=self._token,
                                     process_instance=list(self.process_instance), source=self._source),
                                 ensure_ascii=False, allow_nan=False).encode('utf-8')
            with self._config.open('xb') as stream:
                stream.write(raw)
            self._config_sha256 = sha256(raw).hexdigest()
            try:
                self._loader.load(self._staged)
            except TimeoutError:
                deadline = time.monotonic() + 5
                while not self._loader.poll(wait_ms=25):
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Windows 预加载仍未返回，保留加载器所有权等待清理')
                if self._loader.load_error:
                    raise self._loader.load_error
            self._identity()
            self.prepared_at, self.prepared_wall_time = time.monotonic(), time.time()
            self.expires_at = self.prepared_at + self.valid_seconds
            self._prepared = True
            return self

    def _claim(self, probe):
        with self._lock:
            if not self._prepared or self._closed or self.claimed:
                raise RuntimeError('原生预加载尚未就绪、已关闭或已移交')
            if time.monotonic() >= self.expires_at:
                raise RuntimeError('原生预加载已超过 120 秒有效期，请正常重启游戏；不会重复加载')
            process = probe.collector.process
            selected_root = getattr(probe.collector, 'game_root', None)
            if selected_root is None:
                selected_root = getattr(probe.collector.diagnostics, 'native_game_root', None)
            if (tuple(process.process_instance) != self.process_instance or process.pid != self.process_instance[0]
                    or selected_root is None or not self._same_selected_root(selected_root)
                    or probe.root.resolve() != self.root
                    or probe.collector.diagnostics.version_actual != self.source_build):
                raise RuntimeError('原生预加载与采集器进程实例、游戏路径、源码目录或客户端版本不匹配')
            self._identity()
            # The immutable prepared program contains no UI preference prefix.
            # Preferences use the existing typed mark control, not a weaker
            # source comparison or a rewrite of already consumed config bytes.
            _, requested_source = _native_source(probe.root, None)
            if native_pc_event_source(requested_source, self.source_build) != self._source:
                raise RuntimeError('原生预加载的探针源码或采集参数已变化，不能重新初始化或加载')
            if (sha256(self._config.read_bytes()).hexdigest() != self._config_sha256
                    or sha256(self._staged.read_bytes()).hexdigest() != self._image_sha256):
                raise RuntimeError('原生预加载的配置或 DLL 已变化')
            probe._loader, probe._config = self._loader, self._config
            self._loader = self._config = None
            self.claimed = True
            return self._assembled, self._source, self._image_sha256, self._pipe_name, self._token

    def diagnostics(self):
        with self._lock:
            loader = self._loader
            return dict(prepared=self._prepared, claimed=self.claimed, closed=self._closed,
                        process_instance=self.process_instance, prepared_at=self.prepared_at,
                        prepared_wall_time=self.prepared_wall_time, expires_at=self.expires_at,
                        valid_seconds=self.valid_seconds, source_build=self.source_build,
                        source_sha256=sha256(self._source.encode('utf-8')).hexdigest() if self._source else None,
                        dll_sha256=self._image_sha256, hook_disable_confirmed=self.hook_disable_confirmed,
                        cleanup_errors=dict(self.cleanup_errors),
                        loader=loader.diagnostics() if loader and hasattr(loader, 'diagnostics') else None)

    def close(self):
        with self._lock:
            if self.claimed:
                return  # The observer exclusively owns transferred resources.
            errors = {}
            if self._loader is not None:
                try:
                    self._loader.close()
                except Exception as exc:
                    errors['loader'] = str(exc)
                else:
                    self._loader = None
            if self._config is not None and self._loader is None:
                try:
                    self._config.unlink(missing_ok=True)
                except Exception as exc:
                    errors['config'] = str(exc)
                else:
                    self._config = None
            self.cleanup_errors = errors
            if errors:
                raise RuntimeError('; '.join(f'{key}: {value}' for key, value in errors.items()))
            self._closed = True


# Diagnostic aliases only. A cursor reset can reuse event numbers. Never
# export an object address or retain a history of previous cursors.
_ack_timing_ids = count(1)


def _ack_timing(probe, lifetime, previous, sequence, outcome, reply):
    if getattr(probe, '_timed_ack_lifetime', None) is not lifetime:
        probe._timed_ack_lifetime, probe._timed_ack_id = lifetime, next(_ack_timing_ids)

    def number(value):
        return value if type(value) is int and 0 <= value < 2**53 else None

    requested = number(sequence)
    returned = number(reply.get('acknowledged')) if isinstance(reply, dict) else None
    return dict(ack_version=1, ack_cursor=probe._timed_ack_id,
                ack_same_cursor=probe._cursor_lifetime is lifetime,
                ack_previous=number(previous), ack_requested=requested,
                ack_returned=returned, ack_reply_matches=outcome == 'success' and requested is not None
                and acknowledgement_matches(reply, requested))


class NativeHookEventProbe:
    """One PC capture owner, publication cursor and recovery protocol."""

    interceptor = 'arkpie'
    _wraps_request_timing = False

    contract = NATIVE_PC_CONTRACT
    transfers_event_records = True
    provides_autochess_context = True
    # stop closes the process-lifetime runtime. A different battle or a rejected
    # sample cannot authorize rebuilding that input in the same game process.
    can_restart_in_process = False
    # Opt in to the existing guarded PC paths; neither capability bypasses
    # opening-mark/independent-root proof or the host's typed retry budget.
    native_autochess_identity_sampling = True
    native_clock_busy_retry = True
    request_timeout = 5.0
    terminal_mark_timeout = .5
    reconnect_timeout = .75
    reconnect_interval = .25

    def owns_live_process(self):
        """Prove the original process birth, independently of failed transport."""
        owned = self._owned_process_instance
        if (type(owned) is not tuple or len(owned) != 2
                or any(type(value) is not int or value <= 0 for value in owned)):
            return False
        process = getattr(self.collector, 'process', None)
        instance = getattr(process, 'process_instance', None)
        if (type(instance) not in (tuple, list) or tuple(instance) != owned
                or getattr(process, 'pid', None) != owned[0]):
            return False
        try:
            return process.process_alive() is True
        except Exception:
            return False

    def _listener_live(self):
        return True

    def _listener_gone(self):
        return False

    def has_live_owned_transport(self):
        """A live process alone cannot make a failed or poisoned pipe usable."""
        pipe = self._pipe
        return (self.status == ObserverStatus.READY and isinstance(pipe, NativePipe)
                and pipe._poisoned is False and pipe.handle is not None
                and self.owns_live_process() and self._listener_live())

    def can_restore_owned_transport(self):
        endpoint = self._transport_endpoint
        return (endpoint is not None and isinstance(self._pipe, NativePipe)
                and (self._pipe._poisoned or self._pipe.handle is None) and self.owns_live_process()
                and self.collector.diagnostics.version_actual == endpoint[2] and self._listener_live())

    def can_retry_owned_ack(self, sequence):
        return (self._transport_endpoint is not None and self.status == ObserverStatus.READY
                and self.queue_recovery_generation is None and self._ack_error is None
                and type(sequence) is int and sequence == self._committed_sequence
                and self.collector.diagnostics.version_actual == self._transport_endpoint[2]
                and (self.has_live_owned_transport() or self.can_restore_owned_transport()))

    def is_owned_transport_failure(self, error):
        """Recognize only the original error from our open pipe becoming poisoned."""
        return self.has_owned_transport_failure() and error is self._transport_failure[0]

    def _current_request_failure(self):
        receipt = self._transport_failure
        return (receipt is not None and self.status == ObserverStatus.FAILED
                and self._pipe is receipt[1] and isinstance(self._pipe, NativePipe)
                and self._cursor_lifetime is receipt[2])

    def has_owned_transport_failure(self):
        """A failed source alone grants no permission to discard its event domain."""
        return (self._current_request_failure() and self._transport_failure[3]
                and self._pipe._poisoned is True)

    def raise_uncontained_request_failure(self):
        """Preserve fundamental failures even if a feed converted them to a retry."""
        if self._current_request_failure() and not self._transport_failure[3]:
            raise self._transport_failure[0]

    def __init__(self, collector, remote=None, *, root=None, runtime_dir=None,
                 loader_factory=WindowsDllLoader, pipe_factory=PcLedgerPipe, prepared=None):
        if remote is not None:
            raise ValueError('PC 实时组件只支持本机进程')
        self.collector = collector
        self.root = Path(root) if root else Path(__file__).resolve().parents[1]
        self.runtime_dir = Path(runtime_dir) if runtime_dir else self.root / 'runtime/native-pc/native-hook-sessions'
        self.loader_factory, self.pipe_factory = loader_factory, pipe_factory
        self.prepared = prepared
        self.binding = NativePcBinding(collector)
        self.status = ObserverStatus.STOPPED
        self.error = None
        self.probe_modes = {}
        self.capture_paused = False
        self._capture_control_revision = self._capture_control_generation = 0
        self.cleanup_errors = {}
        self._loader = self._pipe = self._config = None
        self._started = self._attempted = False
        self._owned_process_instance = None
        self._transport_failure = None
        self._transport_endpoint = None
        self._startup_cleanup_endpoint = None
        self._transport_retry_at = 0.0
        self._resume_pipe = None
        self._native_queue_generation = None
        self._native_queue_floor = 0
        self.queue_recovery_generation = None
        self._queue_reset_attempted = None
        self._queue_reset_resume_floor = None
        # A chained outer observer may only detach after this native layer
        # has explicitly disabled and drained its hooks (or never submitted).
        self.hook_disable_confirmed = True
        reset_probe_cursor(self)
        self._autochess_enabled = None
        self._timing_sink = self._timing_enabled = None
        self._performance_sink = None
        self._performance_enabled = lambda: False
        self._performance_next_snapshot = 0.0
        self._native_timing_may_be_enabled = False
        self._native_timing_confirmed = False
        self._publication_token = None
        self._atomic_publication = None
        self.configured_event_queue_memory_mib = DEFAULT_EVENT_QUEUE_MEMORY_MIB
        self.effective_event_queue_memory_mib = None
        self._queue_memory_supported = False
        self._sampling_supported = False
        self._sampling_scheduler_supported = False
        self._configured_options = None
        self._terminal_sample_request = None
        self._sample_request = None
        self._sample_options = None
        self._sampling_anchor = None
        self._confirm_sample_request = None
        self._pressure_since = None
        self._pressure_next = 0.0
        self._pressure_reported = False
        self._capture_status_next = 0.0
        self._opening_pressure = None
        self._waiting_pressure = None
        self._diagnostic_identity = None
        self._diagnostic_recovery = dict.fromkeys(NATIVE_RECOVERY_COUNTERS, 0)
        self._diagnostic_vm = self._diagnostic_retained = None
        self._diagnostic_runtime_failure = self._diagnostic_pipe_failure = None
        self._diagnostic_runtime_failure_epoch = self._diagnostic_pipe_failure_epoch = None
        self._diagnostic_runtime_failure_utc = self._diagnostic_pipe_failure_utc = None
        self._diagnostic_next = 0.

    def _prepare_diagnostic_identity(self):
        identity = self._owned_process_instance
        if identity != self._diagnostic_identity:
            self._diagnostic_identity = identity
            self._diagnostic_recovery = dict.fromkeys(NATIVE_RECOVERY_COUNTERS, 0)
            self._diagnostic_vm = self._diagnostic_retained = None
            self._diagnostic_runtime_failure = self._diagnostic_pipe_failure = None
            self._diagnostic_runtime_failure_epoch = self._diagnostic_pipe_failure_epoch = None
            self._diagnostic_runtime_failure_utc = self._diagnostic_pipe_failure_utc = None
            self._diagnostic_next = 0.

    def _note_recovery(self, family, outcome):
        try:
            self._prepare_diagnostic_identity()
            key = f'{family}_{outcome}'
            self._diagnostic_recovery[key] = min(2**53 - 1, self._diagnostic_recovery[key] + 1)
        except Exception:
            pass  # Even diagnostic allocation failure cannot affect recovery.

    def _audit_source_diagnostics(self, snapshot=None, *, runtime_failure=None, pipe_failure=None,
                                  queue_recovery_code=None, force=False):
        """Cache bounded worker measurements; never request a sample or grant an ACK."""
        try:
            self._prepare_diagnostic_identity()
            if type(snapshot) is dict:
                vm = sanitize_native_vm_memory(snapshot.get('vm_memory'))
                retained = sanitize_native_retained_state(snapshot.get('retained_state'))
                if vm is not None:
                    self._diagnostic_vm = vm
                if retained is not None:
                    self._diagnostic_retained = retained
            if runtime_failure is not None:
                clean = sanitize_native_runtime_failure(runtime_failure)
                if clean is not None and clean != self._diagnostic_runtime_failure:
                    observed = datetime.now(timezone.utc).isoformat()
                    self._diagnostic_runtime_failure = clean
                    self._diagnostic_runtime_failure_epoch = self._native_queue_generation
                    self._diagnostic_runtime_failure_utc = observed
            if pipe_failure is not None:
                clean = sanitize_native_pipe_failure(pipe_failure)
                if clean is not None and clean != self._diagnostic_pipe_failure:
                    observed = datetime.now(timezone.utc).isoformat()
                    self._diagnostic_pipe_failure = clean
                    self._diagnostic_pipe_failure_epoch = self._native_queue_generation
                    self._diagnostic_pipe_failure_utc = observed
            now = time.monotonic()
            if self._timing_sink is None or (not force and now < self._diagnostic_next):
                return
            identity = self._diagnostic_identity
            if type(identity) not in (tuple, list) or len(identity) != 2:
                return
            data = sanitize_native_source_diagnostics(dict(version=1, pid=identity[0],
                process_created_filetime=identity[1], queue_epoch=self._native_queue_generation,
                utc=datetime.now(timezone.utc).isoformat(),
                recovery=self._diagnostic_recovery, queue_recovery_code=queue_recovery_code,
                vm_memory=self._diagnostic_vm,
                retained_state=self._diagnostic_retained, last_runtime_failure=self._diagnostic_runtime_failure,
                last_runtime_failure_epoch=self._diagnostic_runtime_failure_epoch,
                last_runtime_failure_utc=self._diagnostic_runtime_failure_utc,
                last_pipe_failure=self._diagnostic_pipe_failure,
                last_pipe_failure_epoch=self._diagnostic_pipe_failure_epoch,
                last_pipe_failure_utc=self._diagnostic_pipe_failure_utc))
            if data is not None:
                self._timing_sink('native_source_diagnostics', data)
                self._diagnostic_next = now + 10.
        except Exception:
            pass  # No payload/formatting/sink failure, including OOM, owns the source.

    def set_event_queue_memory_mib(self, value):
        value = event_queue_memory_mib(value)
        if self._attempted or self._started:
            raise RuntimeError('事件队列预算仅能在游戏进程初始化前设置')
        self.configured_event_queue_memory_mib = value

    def queue_memory_status(self):
        return {'configured_mib': self.configured_event_queue_memory_mib,
                'effective_mib': self.effective_event_queue_memory_mib,
                'applicable': True, 'supported': self._queue_memory_supported}

    def set_request_timing_audit(self, sink=None, *, enabled=None):
        self._timing_sink, self._timing_enabled = sink, enabled

    def set_performance_diagnostics(self, sink=None, *, enabled=None):
        self._performance_sink = sink
        self._performance_enabled = enabled or (lambda: False)

    def set_autochess_setting(self, enabled):
        self._autochess_enabled = enabled

    @contextmanager
    def opening_capture_pressure_audit(self):
        """Classify opening retries using the lifecycle read from the same poll."""
        reports = self._opening_pressure = []
        classification = dict(waiting=False, recovered=False)

        def classify(*, waiting, recovered):
            classification.update(waiting=waiting, recovered=recovered)

        try:
            yield classify
        finally:
            self._opening_pressure = None
            for report in reports:
                try:
                    self._record_capture_pressure(*report, **classification)
                except Exception:
                    pass

    def _audit_capture_pressure(self, result):
        # Counts already travel with each reply. This does not enable callback
        # timers, issue extra requests, or enter the statistics stream.
        snapshot = result.get('native_async_capture')
        if self._timing_sink is None or not isinstance(snapshot, dict):
            return
        pending = result.get('retry') is True
        reason = result.get('mark_retry_reason') if pending else 'none'
        report = (time.perf_counter(), pending, reason, snapshot)
        if self._opening_pressure is not None:
            self._opening_pressure.append(report)
        else:
            self._record_capture_pressure(*report)

    def _record_capture_pressure(self, now, pending, reason, snapshot, *, waiting=False, recovered=False):
        if pending and self._pressure_since is None:
            self._pressure_since = now
        sampling = snapshot.get('sampling')
        if (waiting and pending and reason == 'native_fresh_publication_not_ready'
                and isinstance(sampling, dict) and sampling.get('retry_reason') == 'sampling_capture_error_4'
                and all(type(snapshot.get(key)) is int and snapshot[key] == 0 for key in (
                    'active', 'failure_code', 'captured_prefix_lag_records',
                    'publication_lag_records', 'read_prefix_lag_events'))
                and snapshot.get('queue_failure') is None
                and type(snapshot.get('desired_mode_epoch')) is int
                and snapshot['desired_mode_epoch'] == snapshot.get('published_mode_epoch')):
            if self._waiting_pressure is not None:
                started, count = self._waiting_pressure
                self._waiting_pressure = started, count + 1
                return
            self._waiting_pressure = now, 1
            self._emit_capture_pressure('waiting', reason, snapshot,
                                        waiting_retry_count=1, waiting_duration_ms=0)
            return

        waiting_summary = {}
        if recovered and not pending and self._waiting_pressure is not None:
            # Measure elapsed time from the first idle retry to the successful opening.
            started, count = self._waiting_pressure
            self._waiting_pressure = None
            waiting_summary = dict(waiting_retry_count=count, waiting_duration_ms=round((now - started) * 1000))
        if pending:
            if now - self._pressure_since < 2.0 or now < self._pressure_next:
                return
        else:
            self._pressure_since = None
            if not waiting_summary and not self._pressure_reported and now < self._capture_status_next:
                return
        if type(reason) is not str or reason not in NATIVE_CAPTURE_RETRY_REASONS:
            reason = 'other'
        phase = 'pending' if pending else 'recovered' if waiting_summary or self._pressure_reported else 'steady'
        self._emit_capture_pressure(phase, reason, snapshot, **waiting_summary)
        self._pressure_next = now + 1.0
        self._pressure_reported = pending
        if not pending:
            self._capture_status_next = now + 5.0

    def _emit_capture_pressure(self, phase, reason, snapshot, **waiting_summary):
        try:
            self._timing_sink('native_capture_pressure', dict(
                schema=1, source='native_runtime', phase=phase,
                reason=reason, utc=datetime.now(timezone.utc).isoformat(),
                async_capture=sanitize_native_async_capture(snapshot, identity=self._owned_process_instance),
                **waiting_summary))
        except Exception:
            pass  # Diagnostic failures cannot change native delivery or ACK.

    @staticmethod
    def _interrupted_transport(error):
        failure = getattr(error, 'native_pipe_failure', None)
        return (can_contain_feature_failure(error)
                and (isinstance(error, (OSError, ObserverReadRetry))
                     or (failure is not None and failure['stage'] != 'server')))

    def _initialize_transport(self, token):
        return self._pipe.request('initialize', token=token, timeout=20,
                                  event_queue_memory_mib=self.configured_event_queue_memory_mib)

    def _recover_selection(self, prior, epoch):
        endpoint = self._startup_cleanup_endpoint
        lifetime = self._cursor_lifetime
        if (endpoint is None or self.status != ObserverStatus.ATTACHING or self._started
                or not isinstance(prior, NativePipe) or not prior._poisoned
                or self._committed_sequence != 0 or self._acknowledged_sequence != 0 or self._ack_error
                or not self.owns_live_process() or self.collector.diagnostics.version_actual != endpoint[2]):
            return False
        deadline = time.monotonic() + self.reconnect_timeout
        candidate = None
        recovered = False
        self._note_recovery('transport', 'attempts')
        try:
            prior.close()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            candidate = self.pipe_factory(endpoint[0], self._owned_process_instance[0], timeout=remaining)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            reply = candidate.request('resume', token=endpoint[1], ack_lower=0, ack_upper=0,
                                      queue_epoch=epoch, timeout=remaining)
            if (not isinstance(reply, dict)
                    or type(reply.get('transport_resume_version')) is not int or reply['transport_resume_version'] != 1
                    or type(reply.get('transport_resume_select_version')) is not int or reply['transport_resume_select_version'] != 1
                    or type(reply.get('queue_epoch')) is not int or reply['queue_epoch'] != epoch
                    or type(reply.get('sequence_floor')) is not int or reply['sequence_floor'] != 0
                    or type(reply.get('acknowledged')) is not int or reply['acknowledged'] != 0
                    or type(reply.get('delivered')) is not int or not 0 <= reply['delivered'] <= 2**53 - 1
                    or self._pipe is not prior or self._cursor_lifetime is not lifetime
                    or self.status != ObserverStatus.ATTACHING or not self.owns_live_process()
                    or self._committed_sequence != 0 or self._acknowledged_sequence != 0 or self._ack_error):
                return False
            self._pipe, candidate = candidate, None
            recovered = True
            self._audit_transport_recovery('select_transport_resume', 'recovered')
            return True
        except (OSError, ObserverReadRetry) as error:
            if not can_contain_feature_failure(error):
                raise
            return False
        except RuntimeError as error:
            if isinstance(error, RecursionError) or not can_contain_feature_failure(error):
                raise
            detail = getattr(error, 'native_pipe_failure', None)
            if detail is not None and detail['stage'] == 'server':
                raise
            return False
        finally:
            self._note_recovery('transport', 'successes' if recovered else 'failures')
            self._audit_source_diagnostics(force=True)
            if candidate is not None:
                self._resume_pipe = candidate
                try:
                    candidate.close()
                except RuntimeError:
                    pass
                else:
                    self._resume_pipe = None

    def _select_transport_resume(self, hello):
        version = hello.get('transport_resume_version')
        selection = hello.get('transport_resume_select_version')
        mismatch = 'PC 原生会话恢复协议不匹配'
        if 'transport_resume_version' not in hello:
            if 'transport_resume_select_version' in hello:
                raise RuntimeError(mismatch)
            return None  # Verified older payload, with its original one-shot contract.
        if type(version) is not int or not 1 <= version <= 2**53 - 1:
            raise RuntimeError(mismatch)
        if version != 1:
            if 'transport_resume_select_version' in hello:
                raise RuntimeError(mismatch)
            return None

        epoch = hello.get('queue_epoch')
        if (type(selection) is not int or selection != 1
                or type(epoch) is not int or not 1 <= epoch <= 2**53 - 1):
            raise RuntimeError(mismatch)
        if not self.owns_live_process():
            raise RuntimeError('PC 原游戏进程身份已变化')
        prior = self._pipe
        try:
            reply = prior.request('select_transport_resume', timeout=self.request_timeout,
                                  transport_resume_version=1, queue_epoch=epoch)
        except Exception as error:
            if self._interrupted_transport(error) and self._recover_selection(prior, epoch):
                return epoch
            raise
        if (type(reply.get('transport_resume_version')) is not int
                or reply['transport_resume_version'] != 1
                or type(reply.get('queue_epoch')) is not int or reply['queue_epoch'] != epoch):
            raise RuntimeError(mismatch)
        return epoch

    def _initial_preferences(self, options):
        operation = 'configure_mode' if self._sampling_scheduler_supported else 'mark'
        if self._transport_endpoint is None:
            return self._pipe.request(operation, timeout=self.request_timeout, **options)
        # The selected source already belongs to this observer. A lost initial
        # control reply can reuse that owner before READY is published. The
        # mode operation is idempotent for the same desired preference.
        deadline = time.monotonic() + self.request_timeout + self.reconnect_timeout
        while True:
            remaining = max(0, deadline - time.monotonic())
            try:
                return self._raw_request(operation, timeout=min(self.request_timeout, remaining), **options)
            except ObserverReadRetry:
                if not self.can_restore_owned_transport() or remaining <= 0:
                    raise
                time.sleep(min(.01, remaining))

    def _source_audit(self, assembled, source, image_sha256):
        return dict(assembled.audit(), provider=PROVIDER, protocol=PROTOCOL,
                submitted_sha256=sha256(source.encode('utf-8')).hexdigest(),
                dll_sha256=image_sha256, frida_required=self.interceptor == "frida", interceptor=self.interceptor,
                experimental=False, live_acceptance='not_verified_for_this_run')

    def _load_core(self, staged):
        process = self.collector.process
        self._loader = self.loader_factory(process.pid)
        if self._loader.created_filetime != process.process_instance[1]:
            raise RuntimeError('游戏进程实例在加载前发生变化')
        def validate_mutation():
            if not process.process_alive() or not process.observer_boot_ready():
                raise RuntimeError('游戏进程或 IL2CPP 初始化状态在加载前发生变化')
        self._loader.before_mutation = validate_mutation
        try:
            self._loader.load(staged)
        except TimeoutError:
            deadline = time.monotonic() + 5
            while not self._loader.poll(wait_ms=25):
                if time.monotonic() >= deadline:
                    raise RuntimeError('Windows 加载仍未返回，保留加载器所有权等待清理')
            if self._loader.load_error:
                raise self._loader.load_error

    def start(self):
        if self.status != ObserverStatus.STOPPED or self._attempted:
            raise RuntimeError('native hook observer cannot be started twice')
        # Both PC entries, including a prepared session, must reject a
        # retired installation before inspecting the target or taking ownership.
        from native_pc.internal_entry import require_pc_ledger
        require_pc_ledger(self.root)
        self._attempted = True
        diagnostics, process = self.collector.diagnostics, self.collector.process
        if (not diagnostics.connection_ok or diagnostics.version_status != VersionStatus.COMPATIBLE
                or type(diagnostics.version_actual) is not str
                or diagnostics.version_actual not in access.KNOWN_BUILDS):
            self.status = ObserverStatus.INCOMPATIBLE
            raise RuntimeError('PC 实时采集需要已适配且指纹匹配的 Windows x64 PC 客户端')
        instance = getattr(process, 'process_instance', None)
        if (type(instance) in (tuple, list) and len(instance) == 2
                and all(type(value) is int and value > 0 for value in instance)
                and instance[0] == process.pid):
            self._owned_process_instance = tuple(instance)
        self.status = ObserverStatus.ATTACHING
        try:
            if not process.process_alive() or not process.observer_boot_ready():
                raise RuntimeError('游戏 IL2CPP 尚未完成初始化')
            if self.prepared is not None:
                assembled, source, image_sha256, pipe_name, token = self.prepared._claim(self)
            else:
                binary = native_hook_binary(self.root)
                image = binary.read_bytes()
                build_manifest = json.loads(binary.with_suffix('.build.json').read_text(encoding='utf-8'),
                                            object_pairs_hook=_unique_fields)
                image_sha256 = sha256(image).hexdigest()
                if not isinstance(build_manifest, dict) or build_manifest.get('sha256') != image_sha256:
                    raise RuntimeError('PC 实时 DLL 在准备期间改变，请重新构建后重试。')
                assembled, source = _native_source(self.root, self._autochess_enabled)
                source = native_pc_event_source(source, diagnostics.version_actual)
                nonce, token = secrets.token_hex(16), secrets.token_hex(32)
                folder = self.runtime_dir / nonce
                folder.mkdir(parents=True, exist_ok=False)
                staged = folder / DLL_NAME
                # Stage precisely the single read whose digest was verified, not
                # a second read racing a concurrent successful rebuild.
                staged.write_bytes(image)
                pipe_name = rf'\\.\pipe\ArkDPS.NativeEvents.{process.pid}-{nonce}'
                self._config = staged.with_suffix('.json')
                config = dict(pipe=pipe_name, token=token, process_instance=list(process.process_instance), source=source)
                if self.interceptor == 'frida':
                    config['interceptor'] = self.interceptor
                with self._config.open('x', encoding='utf-8') as stream:
                    json.dump(config, stream, ensure_ascii=False, allow_nan=False)
                self.probe_modes['probe_source'] = self._source_audit(assembled, source, image_sha256)
                self._load_core(staged)
            self._pipe = self.pipe_factory(pipe_name, process.pid)
            self.hook_disable_confirmed = False
            hello = self._initialize_transport(token)
            if (hello.get('provider') != PROVIDER or type(hello.get('protocol')) is not int
                    or hello['protocol'] != PROTOCOL or not isinstance(hello.get('ready'), dict)
                    or hello['ready'].get('ready') is not True or hello['ready'].get('arch') != 'x64'):
                raise RuntimeError('PC 实时组件握手或架构不匹配')
            if (hello['ready'].get('interceptor', 'arkpie') != self.interceptor
                    or self.status != ObserverStatus.ATTACHING):
                raise RuntimeError(self.error or 'PC 采集入口与请求不符')
            selection = hello.get('transport_resume_select_version')
            if type(selection) is int and selection == 1 and self.owns_live_process():
                # The source may accept selection before its reply arrives.
                # Only an authenticated resume can turn this cleanup authority
                # into an admitted transport; the advertisement alone cannot.
                self._startup_cleanup_endpoint = (pipe_name, token, diagnostics.version_actual)
            epoch = self._select_transport_resume(hello)
            if epoch is not None:
                self._transport_endpoint = (pipe_name, token, diagnostics.version_actual)
                self._native_queue_generation = epoch
            queue_version = hello['ready'].get('event_queue_memory_version')
            if queue_version is not None:
                if type(queue_version) is not int or queue_version != 1:
                    raise RuntimeError('PC 事件队列预算能力版本不匹配')
                self.effective_event_queue_memory_mib = event_queue_memory_mib(
                    hello['ready'].get('effective_event_queue_memory_mib'))
                self._queue_memory_supported = True

            if not process.process_alive():
                raise RuntimeError('游戏进程在原生组件初始化期间退出')
            sampling_version = hello['ready'].get('native_sampling_version')
            self._sampling_supported = type(sampling_version) is int and sampling_version == 1
            scheduler = hello.get('native_mark_scheduler_version')
            self._sampling_scheduler_supported = type(scheduler) is int and scheduler == 1
            if self._sampling_scheduler_supported and (not self._sampling_supported
                    or type(hello.get('mode_control_version')) is not int or hello['mode_control_version'] != 1):
                raise RuntimeError('native sampling scheduler lacks mode control capability')
            if self._autochess_enabled is not None:
                options = self._mark_options()
                if type(options['autochess_enabled']) is not bool:
                    raise ValueError('autochess_enabled must be boolean')
                # The bridge applies the preference before trying to acquire a
                # watermark. A retry (e.g. no battle in the lobby) is harmless:
                # this is only a control request, never a baseline, read or ACK.
                initial = self._initial_preferences(options)
                if initial.get('error') or initial.get('stopped'):
                    raise RuntimeError(initial.get('error') or 'native observer stopped before applying preferences')
                if self._sampling_scheduler_supported:
                    self._validate_mode_control(initial, options)
                    self._configured_options = tuple(sorted(options.items()))
                if not process.process_alive():
                    raise RuntimeError('游戏进程在原生组件偏好初始化期间退出')
            self.probe_modes = ready_probe_modes(hello['ready'])
            if type(hello.get('capture_pause_version')) is int and hello['capture_pause_version'] == 1:
                self.probe_modes['native_capture_pause_version'] = 1
            self.probe_modes['probe_source'] = self._source_audit(assembled, source, image_sha256)
            self.binding.reset()
            self._started = True
            if self.status != ObserverStatus.ATTACHING or not self._listener_live():
                raise RuntimeError(self.error or 'PC 采集入口已断开')
            self.status = ObserverStatus.READY
            # Server has consumed the immutable startup configuration.
            try:
                self._config.unlink(missing_ok=True)
            except OSError as exc:
                if not can_contain_feature_failure(exc):
                    raise
                self.cleanup_errors['config'] = str(exc)
            else:
                self._config = None
                self.cleanup_errors.pop('config', None)
            self._startup_cleanup_endpoint = None
        except BaseException as exc:
            self.error = str(exc)
            self.status = ObserverStatus.FAILED
            try:
                if self._transport_endpoint is None and self._startup_cleanup_endpoint is None:
                    self._release()
                else:
                    self.stop()
            except Exception:
                pass  # Keep failed resources and cleanup_errors for retry.
            self.status = ObserverStatus.FAILED
            raise

    def _restore_transport(self, prior, *, deadline=None):
        """Replace the pipe while preserving the observer and admitted cursor."""
        if prior is not self._pipe or not self.can_restore_owned_transport():
            return False
        if time.monotonic() < self._transport_retry_at:
            return False
        now = time.monotonic()
        self._transport_retry_at = now + self.reconnect_interval
        recovery_deadline = now + self.reconnect_timeout
        if deadline is not None:
            recovery_deadline = min(recovery_deadline, deadline)
        pipe_name, token, _ = self._transport_endpoint
        lifetime = self._cursor_lifetime
        lower, upper = self._acknowledged_sequence, self._committed_sequence
        epoch = self._native_queue_generation
        candidate = None
        recovered = False
        self._note_recovery('transport', 'attempts')
        try:
            if self._resume_pipe is not None:
                self._resume_pipe.close()
                self._resume_pipe = None
            prior.close()
            remaining = recovery_deadline - time.monotonic()
            if remaining <= 0:
                return False
            candidate = self.pipe_factory(pipe_name, self._owned_process_instance[0], timeout=remaining)
            remaining = recovery_deadline - time.monotonic()
            if remaining <= 0:
                return False
            result = candidate.request('resume', token=token, ack_lower=lower, ack_upper=upper,
                                       queue_epoch=epoch, timeout=remaining)
            acknowledged, delivered, resumed_epoch, floor = (result.get(key) for key in
                ('acknowledged', 'delivered', 'queue_epoch', 'sequence_floor'))
            valid_epoch = (resumed_epoch == epoch or self.queue_recovery_generation == epoch
                           and self._queue_reset_attempted == epoch and resumed_epoch == epoch + 1)
            if (type(result.get('transport_resume_version')) is not int
                    or result['transport_resume_version'] != 1
                    or type(result.get('transport_resume_select_version')) is not int
                    or result['transport_resume_select_version'] != 1
                    or any(type(value) is not int or not 0 <= value <= 2**53-1
                           for value in (acknowledged, delivered, resumed_epoch, floor))
                    or not valid_epoch or not lower <= acknowledged <= upper
                    or (resumed_epoch == epoch and floor != self._native_queue_floor)
                    or (resumed_epoch != epoch and floor < max(upper, self._native_queue_floor))
                    or max(upper, floor) > max(delivered, floor)
                    or self._pipe is not prior or self._cursor_lifetime is not lifetime
                    or not self.can_restore_owned_transport()):
                raise NativeRequestRejected('resume_rejected')
            # An ACK may have been applied before the broken reply. Keep the
            # host cursor unchanged and let its existing pending ACK retry it.
            self._pipe, candidate = candidate, None
            self._queue_reset_resume_floor = floor if resumed_epoch != epoch else None
            self._transport_retry_at = 0.0
            recovered = True
            return True
        except NativeRequestRejected as exc:
            if exc.code == 'resume_rejected':
                raise
            return False
        except (OSError, ObserverReadRetry) as exc:
            if not can_contain_feature_failure(exc):
                raise
            return False
        except RuntimeError as exc:
            if isinstance(exc, RecursionError) or not can_contain_feature_failure(exc):
                raise
            if (candidate is None or (getattr(exc, 'native_pipe_failure', None)
                                     and exc.native_pipe_failure['stage'] != 'server')):
                return False
            raise
        finally:
            self._note_recovery('transport', 'successes' if recovered else 'failures')
            self._audit_source_diagnostics(force=True)
            if candidate is not None:
                # Windows can still own a cancelled buffer on the candidate.
                # Keep its handle until a later poll or stop can finish closing.
                self._resume_pipe = candidate
                try:
                    candidate.close()
                except RuntimeError:
                    pass
                else:
                    self._resume_pipe = None

    def _audit_transport_recovery(self, operation, outcome, error=None):
        if outcome == 'retry':
            self._note_recovery('transport', 'retries')
        try:
            self._audit_source_diagnostics(pipe_failure=getattr(error, 'native_pipe_failure', None), force=True)
            if self._timing_sink is None:
                return
            data = dict(op=operation if operation in ('mark', 'read', 'terminal_read', 'ack',
                        'queue_reset', 'stop', 'capture_control', 'capture_status', 'configure_mode')
                        else 'other', outcome=outcome)
            if error is not None:
                detail = sanitize_native_pipe_failure(getattr(error, 'native_pipe_failure', None))
                if detail is not None:
                    data['native_pipe_failure'] = detail
            self._timing_sink('native_hook_transport_recovery', data)
        except Exception:
            pass  # Diagnostics do not own pipe recovery.

    @timed('native_transport')
    def _raw_request(self, operation, *, timeout=None, **arguments):
        initial_control = (self.status == ObserverStatus.ATTACHING and not self._started
            and self._transport_endpoint is not None and operation in ('configure_mode', 'mark'))
        if (self.status != ObserverStatus.READY and not initial_control) or self._pipe is None:
            raise RuntimeError(self.error or 'native hook observer is not ready')
        if not self.collector.process.process_alive():
            raise RuntimeError('游戏进程已退出')
        if self._transport_endpoint is not None and (not self.owns_live_process() or not self._listener_live()):
            raise RuntimeError('PC 原游戏进程或采集入口身份已变化')
        if self.queue_recovery_generation is not None and operation not in ('queue_reset', 'stop'):
            raise ObserverReadRetry('PC 原生事件队列等待恢复')
        report_timing = False
        if operation == 'mark':
            enabled = diagnostic_enabled(self._performance_enabled)
            if enabled or self._native_timing_may_be_enabled:
                now = time.perf_counter() if enabled else 0.0
                report_timing = enabled and now >= self._performance_next_snapshot
                if report_timing:
                    self._performance_next_snapshot = now + 1.0
                if report_timing or not enabled or not self._native_timing_confirmed:
                    arguments['native_timing'] = dict(version=1, enabled=enabled, snapshot=report_timing)
                # Retain this until a matching disable ACK, including lost replies.
                self._native_timing_may_be_enabled |= enabled
        deadline = None if timeout is None else time.monotonic() + timeout
        pipe, lifetime = self._pipe, self._cursor_lifetime
        intact_pipe = (isinstance(pipe, NativePipe) and pipe.handle is not None
                       and pipe._poisoned is False)
        try:
            if self.can_restore_owned_transport():
                if not self._restore_transport(self._pipe, deadline=deadline):
                    raise ObserverReadRetry('PC 正在恢复原生通信管道')
                pipe = self._pipe
                intact_pipe = True
                self._audit_transport_recovery(operation, 'recovered')
            if deadline is not None:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    raise ObserverReadRetry('PC 原生请求已到截止时间')
            if operation == 'queue_reset':
                self._queue_reset_attempted = arguments['generation']
            result = self._pipe.request(operation,
                timeout=self.request_timeout if timeout is None else timeout, **arguments)
        except NativeRequestRejected as exc:
            if exc.code == 'resume_rejected':
                self._audit_transport_recovery(operation, 'rejected')
                raise ObserverReadRetry('PC 原生事件游标无法安全续接') from exc
            if exc.code == 'request_rejected' and operation == 'mark':
                self._sample_request = self._terminal_sample_request = None
                self.cancel_sampling_confirmation()
            if exc.code == 'request_rejected' and operation == 'ack':
                # A complete ACK rejection is a cursor error, not a missing
                # response. Let commit_probe_prefix mark that cursor unusable.
                raise RuntimeError('PC 拒绝当前事件确认位置') from exc
            raise
        except BaseException as exc:
            if isinstance(exc, ObserverReadRetry) and timeout is not None and timeout <= 0:
                raise  # The outer terminal deadline expired without another pipe request.
            resource_or_lifecycle = (not can_contain_feature_failure(exc)
                                     or isinstance(exc, RecursionError))
            failure = getattr(exc, 'native_pipe_failure', None)
            self._audit_source_diagnostics(runtime_failure=getattr(exc, 'runtime_failure', None),
                                           pipe_failure=failure, force=True)
            if (not resource_or_lifecycle and self.can_restore_owned_transport()
                    and self._interrupted_transport(exc)):
                self._audit_transport_recovery(operation, 'retry', exc)
                raise ObserverReadRetry('PC 正在恢复原生通信管道') from exc
            self.status = ObserverStatus.FAILED
            if ((intact_pipe or self._transport_endpoint is not None)
                    and self._pipe is pipe and self._cursor_lifetime is lifetime):
                self._transport_failure = (exc, pipe, lifetime,
                    not resource_or_lifecycle and pipe._poisoned is True)
            if resource_or_lifecycle:
                raise
            self.error = str(exc)
            if self._timing_sink is not None:
                try:
                    diagnostic = dict(
                        op=operation if operation in ('mark', 'read', 'ack', 'terminal_read', 'stop',
                            'capture_control', 'queue_reset', 'capture_status', 'configure_mode') else 'other',
                        error_type=type(exc).__name__,
                        win32_error=getattr(exc, 'winerror', None) or getattr(exc, 'errno', None),
                        utc=datetime.now(timezone.utc).isoformat())
                    pipe_failure = sanitize_native_pipe_failure(getattr(exc, 'native_pipe_failure', None))
                    if pipe_failure is not None:
                        diagnostic['native_pipe_failure'] = pipe_failure
                    runtime_failure = sanitize_native_runtime_failure(getattr(exc, 'runtime_failure', None))
                    if runtime_failure is not None:
                        diagnostic['runtime_failure'] = runtime_failure
                    oversized = re.fullmatch(
                        r'response_too_large; bytes=([0-9]{1,12}); limit=([0-9]{1,12})'
                        r'(?:; requested_event_count=([0-9]{1,16}))?', str(exc))
                    if oversized:
                        diagnostic.update(code='response_too_large', response_bytes=int(oversized[1]),
                                          response_limit=int(oversized[2]))
                        if oversized[3] is not None:
                            diagnostic['requested_event_count'] = int(oversized[3])
                    diagnostic.update(sampling_failure_diagnostic(str(exc)))
                    capture_failure = re.search(
                        r'(?:^|; )native capture failed: code=([0-9])$', str(exc))
                    if capture_failure:
                        diagnostic.update(code='native_capture_failed',
                                          native_failure_code=int(capture_failure[1]))
                    replay_gap = re.search(
                        r'(?:^|; )native_replay_gap:v1,h=([0-9]{1,5}),e=([01]),t=([0-9]{1,20}),'
                        r'r=([0-9]{1,5}),p=([0-9]{1,5}),f=(-1|[0-9]{1,5}),g=([0-9]{1,2}),'
                        r'm=([0-9]{1,7}),k=([0-9]{1,2}(?:\.[0-9]{1,2}){0,15}),'
                        r'q=(0|[12]:[0-9]{1,6}(?:\.[12]:[0-9]{1,6}){0,2})$', str(exc))
                    if replay_gap:
                        values = [int(replay_gap[i]) for i in range(1, 9)]
                        codes = [int(v) for v in replay_gap[9].split('.')]
                        if (values[2] <= 2**64 - 1 and max(values[3:6]) <= 65535
                                and 1 <= values[6] <= 16 and values[7] <= 1048576
                                and all(v <= 31 for v in codes)):
                            diagnostic.update(code='native_replay_gap', replay_hook_id=values[0],
                                replay_edge=values[1], replay_ticket=values[2], replay_role_id=values[3],
                                replay_checkpoint=values[4], replay_field_id=values[5],
                                replay_gap_count=values[6], metadata_read_size=values[7],
                                replay_reason_codes=replay_gap[9], replay_script_lines=replay_gap[10])
                            combined = re.search(r'(?:^|; )native capture failed: code=([0-9]); '
                                                 r'(?=native_replay_gap:v1,)', str(exc))
                            if combined:
                                diagnostic['native_failure_code'] = int(combined[1])
                    if getattr(exc, 'queue_failure', None) is not None:
                        from metrics import sanitize_native_queue_failure
                        queue_failure = sanitize_native_queue_failure(exc.queue_failure)
                        if queue_failure is not None:
                            diagnostic['queue_failure'] = queue_failure
                    if getattr(exc, 'publication_failure', None) is not None:
                        from metrics import sanitize_native_publication_failure
                        publication_failure = sanitize_native_publication_failure(exc.publication_failure)
                        if publication_failure is not None:
                            diagnostic['publication_failure'] = publication_failure
                    self._timing_sink('native_hook_request_failed', diagnostic)
                except Exception:
                    pass  # Failure reporting cannot replace the transport error.
            raise
        if self._transport_endpoint is not None:
            if not self._listener_live():
                raise ObserverReadRetry('PC 采集入口已断开')
            epoch = result.pop('queue_epoch', None)
            expected_epoch = self._native_queue_generation
            if operation == 'queue_reset' and native_queue_reset_receipt(result.get('native_queue_reset')):
                expected_epoch += 1
            if type(epoch) is not int or epoch != expected_epoch:
                raise StreamGap('PC 回复不属于当前事件队列世代')
        if (isinstance(result, dict) and result.get('retry') is True
                and result.get('mark_retry_reason') == 'native_queue_recovery_required'
                and operation != 'stop'):
            generation = result.get('native_queue_generation')
            if type(generation) is not int or generation != self._native_queue_generation:
                raise RuntimeError('PC 队列恢复请求缺少当前队列身份')
            self.queue_recovery_generation = generation
            self._audit_source_diagnostics(result.get('native_async_capture'),
                runtime_failure=result.get('runtime_failure'),
                queue_recovery_code=result.get('native_queue_failure_code'), force=True)
            if result.get('native_queue_failure_code') == 11:
                failure = sanitize_native_runtime_failure(result.get('runtime_failure'))
                if self._timing_sink is not None:
                    try:
                        self._timing_sink('native_replay_recovery_required', dict(
                            generation=generation, runtime_failure=failure))
                    except Exception:
                        pass
            raise ObserverReadRetry('PC 原生事件队列等待恢复')
        if operation == 'mark' and isinstance(result, dict):
            self._audit_source_diagnostics(result.get('native_async_capture'))
            try:
                self._audit_capture_pressure(result)
            except Exception:
                pass
            control = result.get('native_timing_control')
            if isinstance(control, dict) and control.get('version') == 1 and type(control.get('enabled')) is bool:
                self._native_timing_confirmed = control['enabled']
            if isinstance(control, dict) and control.get('version') == 1 and control.get('enabled') is False:
                self._native_timing_may_be_enabled = False
            if report_timing and self._performance_sink is not None:
                native = result.get('native_timing')
                data = dict(schema=1, source='native_runtime', utc=datetime.now(timezone.utc).isoformat(),
                            available=isinstance(native, dict), native=native if isinstance(native, dict) else None,
                            async_capture=sanitize_native_async_capture(result.get('native_async_capture'),
                                native=native, identity=self._owned_process_instance))
                try:
                    self._performance_sink('native_performance_timing', data)
                except Exception:
                    pass
            # Diagnostic extensions never enter binding, replay, archives or UI statistics.
            result.pop('native_timing_control', None)
            result.pop('native_timing', None)
        return result

    def recover_event_queue(self):
        generation = self.queue_recovery_generation
        if generation is None:
            return None
        self._note_recovery('queue', 'attempts')
        outcome = 'failures'
        try:
            result = self._raw_request('queue_reset', generation=generation)
            if result.get('retry') is True:
                raise ObserverReadRetry('PC 正在等待原生队列排空')
            reset = result.get('native_queue_reset')
            if (not native_queue_reset_receipt(reset) or reset['generation'] != generation + 1
                    or reset['sequence'] < max(self._committed_sequence, self._native_queue_floor)
                    or (self._queue_reset_resume_floor is not None
                        and reset['sequence'] != self._queue_reset_resume_floor)):
                raise StreamGap('PC 队列恢复回执与当前游标不一致')
            self._native_queue_generation = reset['generation']
            self._native_queue_floor = reset['sequence']
            self.queue_recovery_generation = None
            self._queue_reset_attempted = None
            self._queue_reset_resume_floor = None
            committed, acknowledged = self._committed_sequence, self._acknowledged_sequence
            reset_probe_cursor(self)
            self._committed_sequence, self._acknowledged_sequence = committed, acknowledged
            self.binding.reset()
            self._publication_token = self._terminal_sample_request = self._sample_request = None
            self._atomic_publication = None
            self.cancel_sampling_confirmation()
            self.last_terminal_response = self.last_terminal_batch = None
            outcome = 'successes'
            return reset
        except ObserverReadRetry:
            outcome = 'retries'
            raise
        finally:
            self._note_recovery('queue', outcome)
            self._audit_source_diagnostics(force=True)

    def _read_wire_range(self, operation, *, timeout=None, **arguments):
        """Retry a large wire reply in contiguous pages of the same journal entry."""
        deadline = time.monotonic() + (self.request_timeout if timeout is None else timeout)
        publication_token = arguments.get('publication_token')
        lifetime = self._cursor_lifetime

        def verify_page(page, start, end):
            events = page.get('events')
            try:
                page_token = self._validated_publication_token(page)
            except RuntimeError as exc:
                raise StreamGap('PC 事件分页缺少发布凭证') from exc
            if (page_token != publication_token
                    or type(page.get('after')) is not int or page['after'] != start
                    or type(page.get('through')) is not int or page['through'] != end
                    or type(events) is not list or len(events) != end - start
                    or any(type(event) is not dict or type(event.get('sequence')) is not int
                           or event['sequence'] != seq
                           for seq, event in enumerate(events, start + 1))
                    or type(page.get('hp_context')) is not list):
                raise StreamGap('PC 事件分页改变了发布身份或事件范围')

        def read(kind, after, through):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ObserverReadRetry('PC 事件分页读取等待下一次采样')
            try:
                check_cursor_lifetime(self, lifetime)
                page = self._raw_request(kind, timeout=remaining, **dict(arguments, after=after, through=through))
                check_cursor_lifetime(self, lifetime)
                return page
            except NativeRequestRejected as exc:
                if exc.code != 'response_too_large':
                    raise
                if publication_token is None or through - after <= 1:
                    raise StreamGap('PC 单条事件或发布元数据超过回复上限') from exc
            middle = after + (through - after) // 2
            if arguments.get('bounded_read_version') == 1:
                # v8 already permits a shorter page. Return it to its owner
                # so every page retains the terminal fence and is checked
                # against the entire capability and quality envelope.
                return read(kind, after, middle)
            left = read('read', after, middle)
            if any(left.get(key) for key in ('retry', 'error', 'stopped')):
                return left
            verify_page(left, after, middle)
            right = read(kind, middle, through)
            if any(right.get(key) for key in ('retry', 'error', 'stopped')):
                return right
            verify_page(right, middle, through)
            if not NativePcBinding._same(left['native_publication'], right['native_publication']):
                raise StreamGap('PC 事件分页改变了发布凭证')
            # A terminal read may end in a separate terminal-only envelope.
            # Both halves of an ordinary read must describe one identical origin.
            if kind == 'read' and not NativePcBinding._same(left.get('initial_boundary'), right.get('initial_boundary')):
                raise StreamGap('PC 事件分页改变了开场边界')
            for field in ('native_frame', 'native_fixed_time', 'native_generation',
                          'native_process_pid', 'native_identity', 'native_stage_id',
                          'native_autochess_context', 'damage_settlement_scope'):
                if not NativePcBinding._same(left.get(field), right.get(field)):
                    raise StreamGap('PC 事件分页改变了战局归属')
            return dict(right, after=after, events=left['events'] + right['events'],
                        hp_context=left['hp_context'] + right['hp_context'])

        return read(operation, arguments['after'], arguments['through'])

    @timed('native_request_and_binding')
    def _request(self, operation, *, timeout=None, bind_read=True, _timing_failure=None, **arguments):
        if _timing_failure is not None:
            _timing_failure['stage'] = 'transport'
        requested_publication = None
        if operation == 'read' and self._publication_token is not None:
            requested_publication = arguments.get('publication_token', self._publication_token)
            arguments['publication_token'] = requested_publication
        request = self._read_wire_range if operation == 'read' else self._raw_request

        def bind(raw):
            if _timing_failure is not None:
                from event_probe import native_pc_producer_retry_diagnostic
                _timing_failure['stage'] = 'host_binding'
                _timing_failure.update(native_pc_producer_retry_diagnostic(operation, raw) or {})
            async_protocol = 'native_async_capture' in raw
            raw.pop('native_async_capture', None)
            scheduler_wait = False
            if operation == 'mark' and self._sampling_supported:
                request = raw.get('native_sample_request')
                if request is not None and (not isinstance(request, str)
                        or re.fullmatch(r'[1-9][0-9]{0,19}', request) is None
                        or int(request) > 0xffffffffffffffff):
                    raise RuntimeError('PC 采样请求身份无效')
                resumable = (raw.get('retry')
                    and raw.get('mark_retry_reason') != 'native_publication_token_expired')
                scheduled = self._sampling_scheduler_supported and arguments.get('sampling') in ('fresh', 'confirm')
                issued = arguments.get('sample_request')
                if (scheduled and resumable and not raw.get('error') and not raw.get('stopped')
                        and issued is not None and request is not None and request != issued):
                    self._sample_request = None
                    self.cancel_sampling_confirmation()
                    raise StreamGap('PC 采样重试返回了不同的请求身份')
                scheduler_wait = (scheduled and request is not None and raw.get('retry') is True
                    and raw.get('stopped') is False and raw.get('error') is None and raw.get('active_hooks') == []
                    and raw.get('mark_retry_reason') == 'native_fresh_publication_not_ready')
                if arguments.get('sampling') == 'confirm':
                    self._confirm_sample_request = request if resumable else None
                if arguments.get('sampling') == 'fresh':
                    # Binding can yield before returning to mark(). Keep the
                    # still-unfulfilled producer request across that retry.
                    self._sample_request = request if resumable else None
            try:
                result = (raw if operation == 'read' and not bind_read and not raw.get('retry')
                          else self.binding.bind(operation, raw))
            except CallbackBusyMark:
                if not scheduler_wait:
                    raise
                # This reply names an unfinished sampling request. Its active count is
                # a snapshot at timeout. It did not reject the mark on a callback fence.
                raise PublicationPending('PC 原生采样发布尚未就绪') from None
            if operation in ('mark', 'read') and not any(result.get(key) for key in ('retry', 'error', 'stopped')):
                publication = result.get('native_publication')
                if publication is not None or async_protocol:
                    token = self._validated_publication_token(result)
                    if operation == 'mark':
                        self._publication_token = token
                        self._atomic_publication = (deepcopy(publication)
                                                    if atomic_publication_supports_pages(result) else None)
                    elif token != requested_publication:
                        raise RuntimeError('PC 异步采集读取更换了已选定的发布前缀')
            result.pop('native_async_capture', None)
            return result

        if self._wraps_request_timing or self._timing_sink is None or (self._timing_enabled is not None
                and not diagnostic_enabled(self._timing_enabled)):
            return bind(request(operation, timeout=timeout, **arguments))
        started = time.perf_counter()
        if operation == 'ack':
            ack_lifetime = getattr(self, '_cursor_lifetime', None)
            ack_previous = getattr(self, '_acknowledged_sequence', None)
        received = raw = None
        outcome = 'transport_error'
        try:
            raw = request(operation, timeout=timeout, **arguments)
            received = time.perf_counter()
            outcome = 'binding_error'
            result = bind(raw)
            outcome = 'success'
            return result
        except ObserverReadRetry:
            outcome = 'retry'
            raise
        finally:
            finished = time.perf_counter()
            try:
                self._timing_sink('native_hook_request_timing', dict(
                    op=operation, outcome=outcome, started_perf_counter=started,
                    **(_ack_timing(self, ack_lifetime, ack_previous, arguments.get('sequence'), outcome, raw)
                       if operation == 'ack' and ack_lifetime is not None else {}),
                    **({'sampling': arguments['sampling']} if operation == 'mark'
                       and arguments.get('sampling') in ('fresh', 'confirm', 'terminal') else {}),
                    transport_ms=((finished if received is None else received)-started)*1000,
                    binding_ms=None if received is None else (finished-received)*1000,
                    active=raw.get('active') if isinstance(raw, dict) else None,
                    batch_size=len(raw['events']) if isinstance(raw, dict) and isinstance(raw.get('events'), list) else None,
                    reason=raw.get('mark_retry_reason') if isinstance(raw, dict) else None,
                    **({key: raw[key] for key in ('native_quiet_boundary_version', 'native_deferred_callbacks')
                        if type(raw.get(key)) is int} if isinstance(raw, dict) else {})))
            except Exception:
                pass  # Diagnostics must not change delivery or ACK behavior.

    def remember_verified_mark(self, sample, mark):
        return self.binding.remember_verified_mark(sample, mark)

    def _mark_options(self):
        return {} if self._autochess_enabled is None else dict(autochess_enabled=self._autochess_enabled())

    @staticmethod
    def _validate_mode_control(result, options):
        if (result.get('mode_control_version') != 1 or type(result.get('mode_control_version')) is not int
                or result.get('applied') is not True or type(result.get('mode_epoch')) is not int
                or not 0 <= result['mode_epoch'] <= 9007199254740991
                or result.get('desired_mode') != ('all' if options['autochess_enabled'] else 'local')):
            raise RuntimeError('native mode control did not confirm the requested preference')

    def _scheduled_options(self, options):
        if not self._sampling_scheduler_supported:
            return options
        current = tuple(sorted(options.items()))
        if options and current != self._configured_options:
            if type(options['autochess_enabled']) is not bool:
                raise ValueError('autochess_enabled must be boolean')
            self._validate_mode_control(self._raw_request('configure_mode', **options), options)
            self._configured_options = current
            self._sample_request = self._terminal_sample_request = None
        return {}

    def mark(self):
        options = self._mark_options()
        wire_options = self._scheduled_options(options)
        self.cancel_sampling_confirmation()
        self._terminal_sample_request = None
        arguments = {}
        if self._sampling_supported:
            current = tuple(sorted(options.items()))
            if current != self._sample_options:
                self._sample_request = None
            self._sample_options = current
            controls = self._capture_control_revision, self._capture_control_generation
            arguments['sampling'] = 'fresh'
            if self._sample_request is not None:
                arguments['sample_request'] = self._sample_request
        result = self._request('mark', native_publication_version=1, **arguments, **wire_options)
        if self._sampling_supported:
            self._sampling_anchor = result, self._cursor_lifetime, controls
        return result

    def can_retry_guarded_opening(self, opening):
        anchor = self._sampling_anchor
        return (self._sampling_scheduler_supported is True and not self.capture_paused
                and self._confirm_sample_request is None and self._sample_request is None
                and anchor is not None and anchor[0] is opening and anchor[1] is self._cursor_lifetime
                and anchor[2] == (self._capture_control_revision, self._capture_control_generation)
                and self._publication_token is not None
                and self._publication_token == (opening.get('native_publication') or {}).get('token'))

    def confirm_mark(self, opening):
        if not getattr(self, '_sampling_supported', False):
            return self.mark()
        anchor = self._sampling_anchor
        if anchor is None or anchor[0] is not opening:
            raise RuntimeError('PC 采样确认不是当前事务的原始标记')
        check_cursor_lifetime(self, anchor[1])
        token = self._validated_publication_token(opening)
        options = self._mark_options()
        if tuple(sorted(options.items())) != self._sample_options:
            self.cancel_sampling_confirmation()
            raise ObserverReadRetry('PC confirmation mode changed')
        arguments = {}
        if self._confirm_sample_request is not None:
            arguments['sample_request'] = self._confirm_sample_request
        try:
            result = self._request('mark', sampling='confirm', publication_token=token,
                native_publication_version=1, **arguments, **self._scheduled_options(options))
        except ObserverReadRetry:
            if self._confirm_sample_request is None:
                self.cancel_sampling_confirmation()
            raise
        except Exception:
            self.cancel_sampling_confirmation()
            raise
        self.cancel_sampling_confirmation()
        return result

    def cancel_sampling_confirmation(self):
        # Only host transaction ownership; raw records and ACK never change.
        self._sampling_anchor = None
        self._confirm_sample_request = None

    @staticmethod
    def _validated_publication_token(result):
        publication = result.get('native_publication')
        sampling = isinstance(publication, dict) and publication.get('kind') == 'sampling_checkpoint'
        if (not isinstance(publication, dict) or type(publication.get('version')) is not int
                or publication['version'] != 1 or not isinstance(publication.get('token'), str)
                or re.fullmatch(r'[0-9]{1,20}:[1-9][0-9]{0,15}', publication['token']) is None
                or any(not isinstance(publication.get(key), str)
                       or re.fullmatch(r'(?:0|[1-9][0-9]{0,19})', publication[key]) is None
                       or int(publication[key]) > 0xffffffffffffffff
                       for key in ('closed_ticket', 'activity_begin', 'activity_end'))
                or int(publication['closed_ticket']) <= 0 and not sampling
                or publication['token'].split(':', 1)[0] != publication['closed_ticket']
                or int(publication['activity_end']) != int(publication['activity_begin']) + (0 if sampling else 1)
                or any(type(publication.get(key)) is not int or publication[key] < 0
                       for key in ('sequence', 'epoch'))
                or 'sequence' in result and publication['sequence'] != result['sequence']
                or 'epoch' in result and publication['epoch'] != result['epoch']):
            raise RuntimeError('PC 异步采集缺少完整闭合发布前缀')
        if sampling:
            for key in ('sampling_serial', 'sample_request'):
                value = publication.get(key)
                if (not isinstance(value, str) or re.fullmatch(r'[1-9][0-9]{0,19}', value) is None
                        or int(value) > 0xffffffffffffffff):
                    raise RuntimeError('PC 独立采样缺少现场序号或请求身份')
        elif 'kind' in publication:
            raise RuntimeError('PC 发布前缀类型无效')
        return publication['token']

    @property
    def capture_pause_supported(self):
        version = self.probe_modes.get('capture_pause_version')
        native_version = self.probe_modes.get('native_capture_pause_version')
        return (type(version) is int and version == 1
                and type(native_version) is int and native_version == 1)

    def set_capture_paused(self, paused, revision):
        return request_capture_pause(self, paused, revision)

    def read_terminal_mark(self):
        self.last_terminal_response = None
        raw = self._terminal_raw_mark(timeout=self.terminal_mark_timeout, **self._mark_options())
        raw.pop('native_async_capture', None)
        self.last_terminal_response = deepcopy(raw)
        return self.binding.bind_terminal_mark(raw)

    def _terminal_raw_mark(self, *, timeout=None, **options):
        wire_options = self._scheduled_options(options)
        if not self._sampling_scheduler_supported:
            return self._raw_request('mark', timeout=timeout, **wire_options)
        self._sampling_anchor = None
        self._sample_request = None
        arguments = dict(sampling='terminal', native_publication_version=1)
        if self._terminal_sample_request is not None:
            arguments['sample_request'] = self._terminal_sample_request
        raw = self._raw_request('mark', timeout=timeout, **arguments, **wire_options)
        identity = raw.get('native_sample_request')
        if identity is not None and (not isinstance(identity, str)
                or re.fullmatch(r'[1-9][0-9]{0,19}', identity) is None or int(identity) > 2**64-1):
            raise RuntimeError('PC 终局采样请求身份无效')
        self._terminal_sample_request = (identity if raw.get('retry')
            and raw.get('mark_retry_reason') != 'native_publication_token_expired' else None)
        if not any(raw.get(key) for key in ('retry', 'error', 'stopped')):
            self._publication_token = self._validated_publication_token(raw)
        return raw

    def read_terminal_tail(self, after, *, deadline=None):
        def request(operation, **arguments):
            result = (self._terminal_raw_mark(**arguments) if operation == 'mark'
                      else self._read_wire_range(operation, **arguments))
            result.pop('native_async_capture', None)
            return result
        return acquire_native_terminal_tail(self, request, after, deadline=deadline, page_atomic=True)

    def read_through(self, sequence):
        return self._read_range(max(self._committed_sequence, self._native_queue_floor), sequence)

    def read_baseline(self, sequence):
        if self._ack_error:
            raise RuntimeError(self._ack_error)
        return self._request('read', after=sequence, through=sequence, baseline=True)

    def read_round_start_range(self, after, through):
        check_round_start_range(self, after)
        return self._read_range(after, through)

    def _read_range(self, after, through):
        publication = self._atomic_publication
        if publication is not None and publication['token'] == self._publication_token:
            if self._ack_error:
                raise RuntimeError(self._ack_error)
            deadline = time.monotonic() + self.request_timeout
            lifetime = self._cursor_lifetime

            def request(operation, **arguments):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ObserverReadRetry('bounded atomic HP publication read timed out')
                check_cursor_lifetime(self, lifetime)
                page = self._request(operation, timeout=remaining, bind_read=False, **arguments)
                check_cursor_lifetime(self, lifetime)
                return page

            batch = read_atomic_publication_pages(request, 'read', after, through, publication)
            result = self.binding.bind('read', batch)
            check_cursor_lifetime(self, lifetime)
            return result
        return read_probe_range(self, after, through)

    def commit_events(self, sequence):
        if type(sequence) is int and 0 <= sequence <= self._native_queue_floor and self._native_queue_floor:
            return True  # A discard boundary cannot advance either real watermark.
        return commit_probe_prefix(self, sequence, mismatch='native observer acknowledgement mismatch')

    def _release(self):
        errors = {}
        if self._resume_pipe is not None:
            try:
                self._resume_pipe.close()
            except Exception as exc:
                errors['recovery_pipe'] = str(exc)
            else:
                self._resume_pipe = None
        if self._pipe is not None:
            try:
                self._pipe.close()
            except Exception as exc:
                errors['pipe'] = str(exc)
            else:
                self._pipe = None
        if self._loader is not None:
            try:
                self._loader.close()
            except Exception as exc:
                errors['loader'] = str(exc)
            else:
                self._loader = None
        if self._config is not None and self._loader is None:
            try:
                self._config.unlink(missing_ok=True)
            except OSError as exc:
                if not can_contain_feature_failure(exc):
                    raise
                errors['config'] = str(exc)
            else:
                self._config = None
        self.cleanup_errors = errors
        if errors:
            raise RuntimeError('; '.join(f'{key}: {value}' for key, value in errors.items()))

    def _confirmed_owned_process_exit(self):
        if self._loader is None or self._owned_process_instance is None:
            return False
        try:
            confirm = getattr(self._loader, 'confirmed_process_exit', None)
            return callable(confirm) and confirm(self._owned_process_instance) is True
        except Exception:
            return False

    def _audit_stopped_diagnostics(self,reply):
        try:
            if reply.get('native_quiet')is not True or type(reply.get('active'))is not int or reply['active']!=0:
                return
            sink=getattr(self,'_timing_sink',None);enabled=getattr(self,'_timing_enabled',None)
            if sink is None or enabled and not enabled():
                return
            study = unpublished_study_receipt(reply.get('native_study_stop'))
            if study is not None:
                sink('unpublished_native_study', dict(native_quiet=True, active=0, receipt=study))
            tail=retained_atomic_diagnostic_tail(reply.get('atomic_diagnostic_tail'))
            if tail is not None:
                sink('atomic_diagnostic_tail',dict(native_quiet=True,active=0,tail=tail))
            unadmitted=unadmitted_atomic_diagnostic(reply.get('atomic_diagnostic_unadmitted'))
            if unadmitted is not None:
                sink('atomic_diagnostic_unadmitted',dict(native_quiet=True,active=0,unadmitted=unadmitted))
        except Exception:
            pass  # Debug evidence cannot invalidate confirmed hook shutdown.

    @staticmethod
    def _require_quiet_stop(reply):
        if (reply.get('error') or type(reply.get('active')) is not int or reply['active'] != 0
                or reply.get('native_quiet') is not True):
            raise RuntimeError('native hooks stopped with in-flight callbacks; DLL remains mapped')

    def _confirm_stop(self):
        try:
            if self.can_restore_owned_transport():
                self._transport_retry_at = 0.0
                if not self._restore_transport(self._pipe):
                    raise ObserverReadRetry('PC 关闭前无法连回原生服务')
            reply = self._pipe.request('stop', timeout=2)
            self._require_quiet_stop(reply)
            return reply
        except Exception as exc:
            endpoint = self._transport_endpoint or self._startup_cleanup_endpoint
            if (endpoint is None or not can_contain_feature_failure(exc)
                    or not self.owns_live_process()
                    or self.collector.diagnostics.version_actual != endpoint[2]):
                raise
            # Explicit shutdown only needs the verified owner and token. A
            # failed event cursor proof cannot authorize reads on this pipe.
            self._pipe.close()
            for attempt in range(2):
                try:
                    if self._resume_pipe is not None:
                        self._resume_pipe.close()
                        self._resume_pipe = None
                    self._resume_pipe = self.pipe_factory(endpoint[0], self._owned_process_instance[0],
                                                         timeout=self.reconnect_timeout)
                    reply = self._resume_pipe.request('stop', token=endpoint[1], timeout=2)
                    self._require_quiet_stop(reply)
                    return reply
                except Exception as stop_error:
                    if attempt or not self._interrupted_transport(stop_error):
                        raise

    def stop(self):
        stop_error = None
        quiet_reply = None
        cleanup_endpoint = self._transport_endpoint or self._startup_cleanup_endpoint
        terminated = self._confirmed_owned_process_exit()
        if terminated:
            # This is process-lifetime proof, not a fabricated native active=0
            # reply. No resident callbacks remain in this verified old birth.
            self.hook_disable_confirmed = True
        elif ((self._started or cleanup_endpoint is not None)
              and self._pipe is not None and not self.hook_disable_confirmed
              and (self.status == ObserverStatus.READY or cleanup_endpoint is not None)):
            try:
                quiet_reply = self._confirm_stop()
                self.hook_disable_confirmed = True
            except Exception as exc:
                stop_error = exc
                # Exit can race the normal stop protocol. Prove it while the
                # original handle is still held; never suppress local cleanup.
                if self._confirmed_owned_process_exit():
                    self.hook_disable_confirmed = True
                    stop_error = None
        if stop_error is not None and self._listener_gone():
            # No Frida listener remains to stop. This is a lost source,
            # never a quiet receipt or permission to retry its cursor.
            self.error = self.error or str(stop_error)
            stop_error = None
        if stop_error is not None and cleanup_endpoint is not None:
            self.cleanup_errors['hooks'] = str(stop_error)
            raise stop_error
        self._transport_failure = None
        self.binding.reset()
        self.last_terminal_response = None
        self.status = ObserverStatus.STOPPED
        if quiet_reply is not None:
            self._audit_stopped_diagnostics(quiet_reply)
        self._release()
        self._transport_endpoint = None
        self._startup_cleanup_endpoint = None
        if stop_error:
            self.cleanup_errors['hooks'] = str(stop_error)
            raise stop_error
