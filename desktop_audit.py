"""Bound the desktop capture journal and encode cumulative enemy state as deltas."""

from collections import deque
from datetime import datetime, timezone
from enum import Enum
import json
import math
import re
import stat
import time
from threading import Condition, Thread
from time import perf_counter_ns
from uuid import uuid4

from log_context import LogContext
from snapshot_adapter import PairMismatch
from collection_failures import can_contain_feature_failure
from event_probe import native_queue_reset_receipt, sanitize_stream_gap_failure
from metrics import (sanitize_native_async_capture, sanitize_native_queue_failure, sanitize_native_pipe_failure,
                     sanitize_native_runtime_failure,
                     sanitize_native_publication_failure, sanitize_native_source_diagnostics,
                     NATIVE_CAPTURE_RETRY_REASONS, timed)


ENEMY_STATE_DELTA = 'desktop_enemy_state_delta_v1'


def _performance_fields(kind, data):
    """Normal-mode profiling accepts only bounded numeric summaries, never events."""
    if type(data) is not dict or data.get('schema') != 1:
        return None
    def numeric(source, names):
        return {key: source[key] for key in names if type(source.get(key)) is int
                and 0 <= source[key] <= 2**64-1}
    source = data.get('source')
    if source not in ('collector', 'native_runtime', 'presentation', 'worker_stdio'):
        return None
    result = dict(schema=1, source=source)
    result.update(numeric(data, ('pid', 'monotonic_ns', 'window_ns', 'emission_failures', 'queue_dropped')))
    if type(data.get('utc')) is str:
        result['utc'] = data['utc'][:64]
    if kind == 'performance_timing':
        phases = data.get('phases')
        if type(phases) is not dict:
            return None
        result.update(clock='perf_counter_ns', sampling='all_batches', phases={})
        for name, row in list(phases.items())[:33]:
            if type(name) is str and re.fullmatch(r'[A-Za-z_.]{1,64}', name) and type(row) is dict:
                result['phases'][name] = numeric(row, ('calls', 'inclusive_ns', 'exclusive_ns', 'max_ns'))
        return result
    native = data.get('native')
    if 'async_capture' in data:
        async_data = data['async_capture']
        identity = ((async_data.get('pid'), async_data.get('process_created_filetime'))
                    if type(async_data) is dict else None)
        result['async_capture'] = sanitize_native_async_capture(async_data, native=native, identity=identity)
    if kind == 'native_capture_pressure':
        if (source != 'native_runtime' or data.get('phase') not in ('pending', 'recovered', 'steady', 'waiting')
                or type(data.get('reason')) is not str or data['reason'] not in NATIVE_CAPTURE_RETRY_REASONS):
            return None
        result.update(phase=data['phase'], reason=data['reason'])
        if data['phase'] in ('waiting', 'recovered'):
            result.update(numeric(data, ('waiting_retry_count', 'waiting_duration_ms')))
        if 'async_capture' in result:
            result['async_capture'].pop('callback_timing', None)
        return result
    result['available'] = data.get('available') is True and type(native) is dict
    if not result['available']:
        return result
    values = numeric(native, ('schema', 'pid', 'qpc', 'qpc_frequency', 'thread_capacity', 'process_created_filetime', 'summary_build_ticks',
                              'skipped_busy_cells', 'omitted_cells'))
    values.update(enabled=native.get('enabled') is True, cumulative=True,
                  thread_overflow=native.get('thread_overflow') is True,
                  sampling='hooks_random_1_in_128_nested_inherited_requests_all_reads_detail_1_in_128', rows=[])
    rows = native.get('rows')
    if type(rows) is not list:
        return None
    for row in rows[:128]:
        if type(row) is not dict:
            continue
        clean = numeric(row, ('thread_id', 'cell', 'calls', 'samples', 'ticks', 'exclusive_ticks',
                              'max_ticks', 'vm_wait_ticks', 'vm_wait_max_ticks', 'vm_hold_ticks',
                              'vm_hold_max_ticks', 'js_ticks', 'read_calls', 'read_bytes', 'read_ticks', 'read_detail_spans', 'address'))
        for key in ('kind', 'hook'):
            if type(row.get(key)) is str:
                clean[key] = row[key][:96]
        values['rows'].append(clean)
    result['native'] = values
    return result
ENEMY_STATE_RECORDS = frozenset(('published', 'lifecycle_summary', 'coverage_closed'))
CAPTURE_SEGMENT_BYTES = 64 * 1024 ** 2
CAPTURE_TOTAL_BYTES = 512 * 1024 ** 2
CAPTURE_NAME = re.compile(
    r'(?P<run>wpf-\d{8}-\d{6}-\d{6}-[0-9a-f]{32})(?:-part-(?P<part>\d{6,}))?\.jsonl',
    re.ASCII)

NATIVE_HOOK_STARTUP_EVENTS = frozenset((
    'native_prepare_started', 'native_prepare_failed', 'native_prepare_completed', 'native_prepare_closed'))
NATIVE_HOOK_STARTUP_OVERFLOW = 'native_prepare_trace_overflow'
NATIVE_HOOK_STARTUP_FIELDS = (
    'utc', 'event', 'provider', 'frida_required', 'status', 'code', 'pid', 'created_filetime',
    'game_client_version', 'source_build', 'ready_generation', 'process_age_seconds',
    'preparation_age_seconds', 'source_sha256', 'dll_sha256', 'error_type', 'cleanup_ok',
    'preparation_snapshot_phase', 'preparation', 'loader',
    'armed_filetime', 'watch_generation', 'material_ready')
_NATIVE_STATUSES = frozenset(('stopped', 'starting', 'waiting_for_process', 'loading', 'ready',
                             'process_failed', 'failed', 'stopping', 'cleanup_pending', 'closed'))
_NATIVE_CODES = frozenset((
    'native_permission_denied', 'native_unsupported_build', 'native_build_changed', 'native_material_not_ready', 'process_identity_invalid',
    'process_query_pending', 'process_changed', 'native_not_ready', 'cleanup_pending', 'restart_required',
    'ambiguous_process', 'preparation_expired', 'observer_cleanup_pending', 'startup_failed',
    'unsupported_environment', 'module_query_failed', 'loader_not_ready', 'existing_component',
    'loader_already_submitted', 'loader_failed', 'loader_preparation_timeout', 'loader_verification_timeout',
    'loader_verification_failed', 'loader_result_mismatch', 'loader_process_exited', 'watcher_start_failed'))
_NATIVE_ERROR_TYPES = frozenset(('Exception', 'RuntimeFailure', 'RuntimeError', 'OSError', 'ValueError',
    'TypeError', 'TimeoutError', 'InterruptedError', 'PermissionError', 'ProcessLookupError', 'FileNotFoundError',
    'KeyboardInterrupt', 'SystemExit', 'MemoryError'))
_LOADER_STAGES = frozenset(('initializing', 'initialized', 'preparing', 'allocating', 'writing_path',
                           'submitted', 'verifying', 'complete', 'closed'))
_LOADER_OPERATIONS = frozenset((
    'EnumProcessModulesEx', 'GetModuleFileNameExW', 'GetModuleInformation', 'GetModuleInformation(local)',
    'GetProcAddress/GetModuleHandleExW', 'GetModuleFileNameW', 'find_module', 'VirtualAllocEx',
    'WriteProcessMemory', 'CreateRemoteThread', 'WaitForSingleObject', 'GetExitCodeThread', 'VirtualFreeEx',
    'GetProcessTimes', 'GetExitCodeProcess', 'OpenProcess', 'IsWow64Process2', 'GetModuleHandleW',
    'GetProcAddress', 'GetModuleHandleExW', 'CloseHandle'))
_LOADER_CHECKS = frozenset(('existing_component', 'loader_export', 'loaded_component'))
_LOADER_TIMINGS = ('load_started', 'submitted', 'thread_completed', 'verification_started',
                   'verification_completed', 'closed')


def sanitize_native_hook_startup(record, *, event=None):
    """One deep allowlist for both native startup stderr and journal records.

    These facts explain a local startup attempt; they do not authenticate a
    source or prove event coverage. Never stringify unknown objects, exception
    messages, credentials, configuration, program text or full file paths.
    """
    if (type(record) is not dict or type(record.get('event')) is not str
            or record.get('event') not in NATIVE_HOOK_STARTUP_EVENTS | {NATIVE_HOOK_STARTUP_OVERFLOW}
            or event is not None and record.get('event') != event
            or type(record.get('provider')) is not str or record['provider'] != 'arkdps-native-hooks'):
        return None

    def integer(value, maximum=0xffffffffffffffff, minimum=0):
        return type(value) is int and minimum <= value <= maximum

    def seconds(value):
        try:
            return type(value) in (int, float) and math.isfinite(value) and value >= 0
        except (ValueError, TypeError, OverflowError):
            return False

    def member(choices):
        return lambda value: type(value) is str and value in choices

    def digest(value):
        return type(value) is str and re.fullmatch(r'[0-9a-f]{64}', value) is not None

    def build(value):
        return type(value) is str and re.fullmatch(r'win-x64:[0-9a-f]{64}', value) is not None

    def boolean(value):
        return type(value) is bool

    def utc(value):
        if (type(value) is not str or re.fullmatch(
                r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:\+00:00|Z)', value) is None):
            return False
        try:
            return datetime.fromisoformat(value).utcoffset().total_seconds() == 0
        except (ValueError, AttributeError, OverflowError):
            return False

    if record['event'] == NATIVE_HOOK_STARTUP_OVERFLOW:
        if (not integer(record.get('dropped_records'), minimum=1)
                or not integer(record.get('total_dropped_records'), minimum=1)
                or record['total_dropped_records'] < record['dropped_records']
                or record.get('diagnostic_records_complete') is not False):
            return None
        result = {key: record[key] for key in ('event', 'provider', 'dropped_records',
                                               'total_dropped_records', 'diagnostic_records_complete')}
        if utc(record.get('utc')):
            result['utc'] = record['utc']
        return result

    def project(source, rules):
        if type(source) is not dict:
            return None
        return {name: source[name] for name, valid in rules.items() if name in source
                and (source[name] is None or valid(source[name]))}

    identity = dict(pid=lambda v: integer(v, 0xffffffff, 1),
                    created_filetime=lambda v: integer(v, minimum=1))
    top = dict(utc=utc, event=member(NATIVE_HOOK_STARTUP_EVENTS), provider=member(('arkdps-native-hooks',)),
        frida_required=lambda v: v is False, status=member(_NATIVE_STATUSES), code=member(_NATIVE_CODES),
        **identity, game_client_version=build, source_build=build, ready_generation=integer,
        armed_filetime=lambda v: integer(v, minimum=1), watch_generation=integer, material_ready=boolean,
        process_age_seconds=seconds, preparation_age_seconds=seconds, source_sha256=digest, dll_sha256=digest,
        error_type=member(_NATIVE_ERROR_TYPES), cleanup_ok=boolean,
        preparation_snapshot_phase=member(('before_prepare', 'after_prepare', 'last_safe_read')))
    result = project(record, top)
    if 'preparation' in record:
        rules = dict(prepared=boolean, claimed=boolean, closed=boolean, hook_disable_confirmed=boolean,
            process_instance=lambda v: type(v) in (list, tuple) and len(v) == 2
                and integer(v[0], 0xffffffff, 1) and integer(v[1], minimum=1),
            prepared_at=seconds, prepared_wall_time=seconds,
            expires_at=seconds, valid_seconds=seconds, source_build=build, source_sha256=digest, dll_sha256=digest)
        preparation = project(record['preparation'], rules)
        if preparation is not None:
            if 'process_instance' in preparation and preparation['process_instance'] is not None:
                preparation['process_instance'] = list(preparation['process_instance'])
            result['preparation'] = preparation
        elif record['preparation'] is None:
            result['preparation'] = None
    if 'loader' in record:
        rules = dict(**identity, stage=member(_LOADER_STAGES), operation=member(_LOADER_OPERATIONS),
            check=member(_LOADER_CHECKS), submitted=boolean, verification_complete=boolean,
            thread_exit_code=lambda v: integer(v, 0xffffffff), preparation_retries=lambda v: integer(v, 1000000),
            verification_retries=lambda v: integer(v, 1000000), handle_closed=boolean, verification_alive=boolean,
            process_exit_code=lambda v: integer(v, 0xffffffff), module_query_attempted=boolean,
            module_query_succeeded=boolean, module_found=boolean, module_base_low32=lambda v: integer(v, 0xffffffff),
            return_matches=boolean, path_utf16_units=lambda v: integer(v, 32768),
            path_utf16_bytes=lambda v: integer(v, 65536), path_buffer_bytes=lambda v: integer(v, 65538),
            loader_module_basename=lambda v: type(v) is str and v.casefold() in ('kernelbase.dll', 'kernel32.dll', 'ntdll.dll'),
            loader_export_rva=lambda v: integer(v, 0xffffffff))
        loader = project(record['loader'], rules)
        if loader is not None:
            raw = record['loader']
            if type(raw.get('last_error')) is dict:
                loader['last_error'] = project(raw['last_error'], dict(stage=member(_LOADER_STAGES),
                    operation=member(_LOADER_OPERATIONS), check=member(_LOADER_CHECKS),
                    win32_error=lambda v: integer(v, 0xffffffff)))
            elif raw.get('last_error', False) is None:
                loader['last_error'] = None
            if type(raw.get('timing_seconds')) is dict:
                loader['timing_seconds'] = project(raw['timing_seconds'], {key: seconds for key in _LOADER_TIMINGS})
            elif raw.get('timing_seconds', False) is None:
                loader['timing_seconds'] = None
            result['loader'] = loader
        elif record['loader'] is None:
            result['loader'] = None
    return result


KEY_EVENTS = {
    'performance_timing': None,
    'native_performance_timing': None,
    'native_capture_pressure': None,
    'worker_started': ('platform', 'event_observation', 'connection_outcomes'),
    'worker_stopped': ('pending_history_count', 'cleanup_ok'),
    'connection_attempt': ('revision', 'platform', 'event_observation', 'connection_outcomes'),
    'connection_failed': ('revision', 'platform', 'code', 'error_type', 'win32_error'),
    'capture_connected': (),
    'first_sample': (),
    'connected': ('pid',),
    'environment': None,  # LogContext owns and allowlists these fields.
    'native_pc_bootstrap': ('status', 'code', 'ready_generation'),
    'frida_endpoint': ('ok',),
    'frida_keepalive': ('ok',),
    'observer_waiting_game_init': ('pid',),
    'observer_game_init_ready': ('pid', 'source'),
    'observer_attach_blocked': ('code', 'pid'),
    'observer_starting': ('agent',),
    'observer_waiting': ('code',),
    'observer_ready': ('iteration', 'mumu_attach_step'),
    'observer_disconnected': ('iteration', 'generation', 'code'),
    'observer_recovered': ('iteration', 'frame', 'sequence'),
    'observer_recovery_failed': ('iteration', 'code'),
    'observer_error': ('error_type', 'code', 'mumu_attach_step'),
    'observer_cleanup_error': ('error_type', 'code'),
    'observer_retry': ('generation', 'previous_status', 'status'),
    'observer_recovery_deferred': ('generation', 'observer_status', 'code', 'can_restart_in_process'),
    'observer_snapshot_fallback': ('code', 'event_status', 'pid', 'process_created_filetime'),
    'event_capture_segment': ('reason', 'revision', 'previous_feed', 'feed', 'queue_reset'),
    'event_capture_control': ('supported', 'requested_paused', 'paused', 'state', 'revision'),
    'native_hook_transport_recovery': ('op', 'outcome', 'native_pipe_failure'),
    'native_replay_recovery_required': ('generation', 'runtime_failure'),
    'native_source_diagnostics': None,  # Source-bound finite counters, including normal-mode VM samples.
    'native_hook_request_failed': ('op', 'error_type', 'win32_error', 'code', 'response_bytes',
                                   'response_limit', 'requested_event_count', 'replay_hook_id', 'replay_edge',
                                   'replay_ticket', 'replay_role_id', 'replay_checkpoint', 'replay_field_id',
                                   'replay_gap_count', 'metadata_read_size', 'replay_reason_codes', 'replay_script_lines',
                                   'native_failure_code', 'sampling_failure_reason', 'sampling_capture_error_code',
                                   'sampling_stage', 'sampling_lane_fault', 'sampling_json_exception_id', 'queue_failure', 'native_pipe_failure', 'runtime_failure',
                                   'publication_failure'),
    'lifecycle_state': ('previous', 'state'),
    'capture_health': None,  # Sanitized before the journal mode is applied.
    'mumu_incident': None,
    'event_gap': ('error_type', 'code'),
    'capture_retry': ('error_type', 'code', 'before_first_sample', 'pair_mismatch', 'window_failure', 'native_window'),
    'capture_error': ('error_type', 'code', 'cursor_failure', 'window_failure', 'stream_gap_failure'),
    'history_error': ('code',),
    'history_notice_error': ('code',),
    'history_saved': ('written',),
    'stopped': (),
}
KEY_EVENTS['atomic_hp_contact'] = ('generation', 'frame', 'observed_at_ms', 'capability', 'source_reference_ready')
KEY_EVENTS['atomic_support_batch'] = ('version', 'status', 'universe_sha256', 'selection_sha256',
    'selected_count', 'full_count', 'complete_shield_authority')
KEY_EVENTS.update({event: NATIVE_HOOK_STARTUP_FIELDS for event in NATIVE_HOOK_STARTUP_EVENTS})
KEY_EVENTS[NATIVE_HOOK_STARTUP_OVERFLOW] = ('utc', 'event', 'provider', 'dropped_records',
                                           'total_dropped_records', 'diagnostic_records_complete')
REPEATED_KEY_EVENTS = frozenset(('connection_failed', 'frida_keepalive', 'native_pc_bootstrap',
                                'capture_retry', 'capture_error', 'history_error', 'observer_error'))
CAPTURE_ERROR_REPEAT_SECONDS = 10.
CAPTURE_STALE_REPORT_PERIOD = 30.
_CAPTURE_HEALTH_PHASES = frozenset(('stale', 'still_stale', 'recovered'))
_CAPTURE_HEALTH_CODES = frozenset((
    'sample_gap', 'publication_delay', 'callback_busy', 'native_clock_busy', 'event_barrier_busy',
    'observer_retry', 'mapping_unavailable', 'autochess_scope_unverified', 'lifecycle_transition',
    'sample_unavailable', 'read_failed', 'capture_retry'))
_CAPTURE_HEALTH_CONTEXT = {
    'platform': frozenset(('mumu', 'native_pc')),
    'event_backend': frozenset(('disabled', 'frida', 'native', 'cooperative')),
    'observer_status': frozenset(('disabled', 'waiting_game_init', 'snapshot_only', 'attaching',
                                  'ready', 'recording', 'gap', 'finished', 'failed',
                                  'incompatible', 'stopped', 'unavailable')),
    'lifecycle': frozenset(('waiting', 'playing', 'preparing', 'frozen', 'finalizing', 'ended')),
}


_NATIVE_WINDOW_FAILURES = ('idle_binding', 'clock', 'binding', 'roots', 'state',
                           'metadata', 'logger', 'stats', 'counters')
_NATIVE_WINDOW_OPTIONS = ('with_actor_rows', 'with_presence', 'with_enemies', 'with_game_flow',
                          'with_stage_spawns', 'with_actions', 'skipped_enrichment', 'skipped_presence')


def sanitize_native_window(data):
    """Rejected independent PC reads only. Multiple predicates may fail per read."""
    if type(data) is not dict:
        return None
    attempts = data.get('attempts')
    if type(attempts) is not int or not 1 <= attempts <= 2**31 - 1:
        return None
    result = dict(attempts=attempts)
    for name in _NATIVE_WINDOW_FAILURES + _NATIVE_WINDOW_OPTIONS:
        value = data.get(name, 0)
        if type(value) is not int or not 0 <= value <= attempts:
            return None
        if value:
            result[name] = value
    if sum(result.get(k, 0) for k in _NATIVE_WINDOW_FAILURES) < attempts:
        return None
    for name, part, limit in (('window_us', 'optional_us', 2**53 - 1),
                              ('reads', 'optional_reads', attempts * 1024)):
        if name in data or part in data:
            total, subset = data.get(name), data.get(part)
            if type(total) is not int or type(subset) is not int or not 0 <= subset <= total <= limit:
                return None
            result[name], result[part] = total, subset
    return result


def _capture_health_fields(data):
    if type(data) is not dict:
        return None
    phase, code = data.get('phase'), data.get('code')
    if (type(phase) is not str or phase not in _CAPTURE_HEALTH_PHASES
            or type(code) is not str or code not in _CAPTURE_HEALTH_CODES):
        return None
    result = {'phase': phase, 'code': code}
    for name, allowed in _CAPTURE_HEALTH_CONTEXT.items():
        value = data.get(name)
        if isinstance(value, Enum):
            value = value.value
        if type(value) is str and value in allowed:
            result[name] = value
    for name in ('age_ms', 'gap_ms', 'attempt_ms', 'retry_count', 'generation'):
        value = data.get(name)
        if type(value) is int and value >= 0:
            result[name] = min(value, 2**31 - 1)
    counts = data.get('pair_mismatches')
    if type(counts) is dict:
        known = {key: counts[key] for key in PairMismatch.MESSAGES if key in counts}
        if (known and all(type(n) is int and n > 0 for n in known.values())
                and sum(known.values()) <= result.get('retry_count', 0)):
            result['pair_mismatches'] = known
    window = sanitize_native_window(data.get('native_window'))
    if window is not None and window['attempts'] <= result.get('retry_count', 0):
        result['native_window'] = window
    result['utc'] = datetime.now(timezone.utc).isoformat()
    return result


SAMPLING_FAILURE_REASONS = frozenset(('plan_contract', 'clock_contract', 'invalid_plan', 'serial_exhausted', 'owned_view_structure', 'owned_boundary', 'publication_failed', 'publication_certificate_mismatch', 'invalid_transaction', 'invalid_request_identity', 'request_inactive', 'transaction_binding_changed', 'request_identity_exhausted', 'structural_capture_error', 'plan_changed_during_setup', 'checkpoint_authority', 'invalid_checkpoint', 'publication_authority', 'native_stage_failure'))


def sanitize_sampling_failure(data):
    """Only finite sampler categories cross the normal or detailed journal."""
    result = dict(data)
    runtime_failure = sanitize_native_runtime_failure(result.pop('runtime_failure', None))
    if runtime_failure is not None:
        result['runtime_failure'] = runtime_failure
    pipe_failure = sanitize_native_pipe_failure(result.pop('native_pipe_failure', None))
    if pipe_failure is not None:
        result['native_pipe_failure'] = pipe_failure
    queue_failure = sanitize_native_queue_failure(result.pop('queue_failure', None))
    if queue_failure is not None:
        result['queue_failure'] = queue_failure
    publication_failure = sanitize_native_publication_failure(result.pop('publication_failure', None))
    if publication_failure is not None:
        result['publication_failure'] = publication_failure
    reason = result.pop('sampling_failure_reason', None)
    code = result.pop('sampling_capture_error_code', None)
    stage = result.pop('sampling_stage', None)
    lane = result.pop('sampling_lane_fault', None)
    json_id = result.pop('sampling_json_exception_id', None)
    if type(reason) is str and reason in SAMPLING_FAILURE_REASONS:
        if reason == 'native_stage_failure' and not (type(stage) is int and 1 <= stage <= 7
                and type(lane) is int and 0 <= lane <= 32
                and type(json_id) is int and (json_id == 0 or 100 <= json_id <= 599)):
            reason = None
        if reason is not None:
            result['sampling_failure_reason'] = reason
        if reason == 'native_stage_failure':
            result.update(sampling_stage=stage, sampling_lane_fault=lane, sampling_json_exception_id=json_id)
        if reason == 'structural_capture_error' and type(code) is int and 0 <= code <= 10:
            result['sampling_capture_error_code'] = code
    if result.get('code') == 'native_sampling_gap':
        result.pop('replay_hook_id', None)
        result.pop('replay_edge', None)
        bounds = dict(replay_ticket=(0, 2**64-1), replay_role_id=(0, 65535), replay_checkpoint=(0, 65535),
                      replay_field_id=(-1, 65535), replay_gap_count=(1, 16), metadata_read_size=(0, 1048576))
        codes, lines = result.get('replay_reason_codes'), result.get('replay_script_lines')
        valid = all(type(result.get(key)) is int and low <= result[key] <= high
                    for key, (low, high) in bounds.items())
        valid = valid and type(codes) is str and re.fullmatch(r'(?:0|[1-9]|[12][0-9]|3[01])(?:\.(?:0|[1-9]|[12][0-9]|3[01])){0,15}', codes)
        valid = valid and type(lines) is str and re.fullmatch(r'(?:0|[12]:[0-9]{1,6}(?:\.[12]:[0-9]{1,6}){0,2})', lines)
        if not valid:
            result.pop('code')
            for key in (*bounds, 'replay_reason_codes', 'replay_script_lines'):
                result.pop(key, None)
    return result


def sanitize_cursor_failure(value):
    """Failure-only state identity, without tokens, addresses or arbitrary text."""
    flags = ('owner_matches', 'observer_present', 'expected_present', 'actual_present')
    if (type(value) is not dict or set(value) != {'version', 'reason', 'phase', *flags}
            or type(value.get('version')) is not int or value['version'] != 1
            or value.get('reason') != 'cursor_lifetime_changed'
            or value.get('phase') not in ('acquisition', 'pending_prefix', 'accepted_before_acquisition')
            or any(type(value.get(key)) is not bool for key in flags)):
        return None
    return dict(value)


def sanitize_window_failure(value):
    """Bounded host-only frame diagnostics, never original events or account lists."""
    if not isinstance(value, dict) or set(value) - {'stage', 'stages', 'before', 'snapshot', 'anchor', 'after', 'guard', 'cursor'}:
        return None
    stage = value.get('stage')
    stages = value.get('stages', [])
    valid_stage = lambda item: isinstance(item, str) and re.fullmatch(r'[a-z_]{1,64}', item) is not None
    if not valid_stage(stage) or not isinstance(stages, list) or len(stages) > 6 or not all(map(valid_stage, stages)):
        return None
    result = dict(stage=stage, stages=list(stages))
    integer_keys = {'frame', 'native_frame', 'native_fixed_time', 'sequence', 'epoch',
                    'native_generation', 'damage_settlement_scope', 'phase', 'round'}
    point_keys = integer_keys | {'game_time', 'collection_mode'}
    def point(raw):
        if not isinstance(raw, dict) or set(raw) - point_keys:
            return None
        clean = {}
        for key, item in raw.items():
            if key in integer_keys:
                valid = type(item) is int and 0 <= item <= (1 << 64) - 1
            elif key == 'game_time':
                valid = type(item) in (int, float) and math.isfinite(item) and 0 <= item <= 864000
            else:
                valid = type(item) is str and item in ('local', 'all')
            if not valid:
                return None
            clean[key] = item
        return clean
    for key in ('before', 'snapshot', 'anchor', 'after'):
        if key in value:
            clean = point(value[key])
            if clean is None:
                return None
            result[key] = clean
    if 'guard' in value:
        guard = value['guard']
        if not isinstance(guard, dict) or set(guard) - {'version', 'before', 'after', 'start', 'end', 'complete'}:
            return None
        clean = {}
        for key, item in guard.items():
            if key in ('before', 'after'):
                item = point(item)
                if item is None:
                    return None
            elif type(item) not in (int, bool) or type(item) is int and not 0 <= item <= (1 << 64) - 1:
                return None
            clean[key] = item
        result['guard'] = clean
    if 'cursor' in value:
        if type(value['cursor']) is not int or not 0 <= value['cursor'] <= (1 << 64) - 1:
            return None
        result['cursor'] = value['cursor']
    return result


def _event_fields(data, fields):
    if not isinstance(data, dict):
        return {}
    result = {}
    for name in fields:
        if name not in data:
            continue
        value = data[name]
        if name == 'connection_outcomes' and value is not True:
            continue
        if name == 'queue_reset':
            if native_queue_reset_receipt(value):
                result[name] = dict(value)
            continue
        if name == 'runtime_failure':
            clean = sanitize_native_runtime_failure(value)
            if clean is not None:
                result[name] = clean
            continue
        if name == 'native_pipe_failure':
            clean = sanitize_native_pipe_failure(value)
            if clean is not None:
                result[name] = clean
            continue
        if name == 'queue_failure':
            clean = sanitize_native_queue_failure(value)
            if clean is not None:
                result[name] = clean
            continue
        if name == 'publication_failure':
            clean = sanitize_native_publication_failure(value)
            if clean is not None:
                result[name] = clean
            continue
        if name == 'stream_gap_failure':
            clean = sanitize_stream_gap_failure(value)
            if clean is not None:
                result[name] = clean
            continue
        if name == 'window_failure':
            clean = sanitize_window_failure(value)
            if clean is not None:
                result[name] = clean
            continue
        if name == 'native_window':
            clean = sanitize_native_window(value)
            if clean is not None:
                result[name] = clean
            continue
        if name == 'cursor_failure':
            clean = sanitize_cursor_failure(value)
            if clean is not None:
                result[name] = clean
            continue
        if isinstance(value, Enum):
            value = value.value
        if value is None or type(value) in (bool, int) or (
                isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}', value)):
            result[name] = value
    return result


class _JournalCloseTimeout(TimeoutError):
    """The writer still owns its file when the protocol needs a reply."""


class _JournalQueue:
    """One writer owns disk I/O. Accepted bytes include the write in flight."""

    def __init__(self, persist, close, *, max_bytes, max_records):
        self._persist, self._close = persist, close
        self._limits = max_bytes, max_records
        self._gate = Condition()
        self._queue = deque()
        self._closing = False
        self._error = None
        self._lost_on_error = 0
        self._bytes = self._count = 0
        self._peaks = dict(peak_records=0, peak_bytes=0, max_queue_ns=0, max_write_ns=0)
        self._written = self._abandoned = self._rejected = 0
        self._thread = Thread(target=self._run, name='desktop-journal', daemon=True)

    def start(self):
        if self._thread.ident is None:
            self._thread.start()

    def _check(self):
        if self._error is not None:
            error, self._error = self._error, None
            self._lost_on_error = 0
            raise error

    def check(self):
        with self._gate:
            self._check()

    @timed('journal_enqueue')
    def submit(self, part, payload):
        with self._gate:
            self._check()
            if self._closing:
                raise RuntimeError('journal already closed')
            if self._bytes + len(payload) > self._limits[0] or self._count >= self._limits[1]:
                self._rejected += 1
                raise OSError('采集日志写入队列已满，记录存在缺口')
            self._queue.append((part, payload, perf_counter_ns()))
            self._count += 1
            self._bytes += len(payload)
            self._peaks['peak_bytes'] = max(self._peaks['peak_bytes'], self._bytes)
            self._peaks['peak_records'] = max(self._peaks['peak_records'], self._count)
            self._gate.notify()

    def snapshot(self):
        with self._gate:
            return dict(version=1, pending_records=self._count, pending_bytes=self._bytes,
                        written=self._written, abandoned=self._abandoned, rejected=self._rejected,
                        **self._peaks)

    def _failed(self, exc):
        # A missing delta invalidates every submitted successor. Publish the
        # error under the admission lock before accepting another baseline.
        with self._gate:
            self._abandoned += self._count
            if self._error is None or not can_contain_feature_failure(exc):
                self._error = exc.with_traceback(None)
                self._lost_on_error = self._count
            self._queue.clear()
            self._bytes = self._count = 0
            if not can_contain_feature_failure(exc):
                self._closing = True

    def _run(self):
        try:
            while True:
                with self._gate:
                    while not self._queue and not self._closing:
                        self._gate.wait()
                    if not self._queue:
                        return
                    part, payload, accepted = self._queue.popleft()
                try:
                    started = perf_counter_ns()
                    self._persist(part, payload)
                    finished = perf_counter_ns()
                    with self._gate:
                        self._peaks['max_queue_ns'] = max(self._peaks['max_queue_ns'], started - accepted)
                        self._peaks['max_write_ns'] = max(self._peaks['max_write_ns'], finished - started)
                        self._bytes -= len(payload)
                        self._count -= 1
                        self._written += 1
                        if not self._count:
                            self._gate.notify_all()
                except BaseException as exc:
                    self._failed(exc)
                finally:
                    del payload
        except BaseException as exc:
            self._failed(exc)
        finally:
            try:
                self._close()
            except BaseException as exc:
                self._failed(exc)

    def finish(self, *, deadline=None):
        if self._thread.ident is None:
            return 0
        with self._gate:
            self._closing = True
            self._gate.notify()
        # Never take ownership of a stream still in a filesystem call.
        remaining = 4. if deadline is None else max(0., deadline - time.perf_counter())
        self._thread.join(timeout=remaining)
        with self._gate:
            # A final write can fail after the producer's last opportunity
            # to check(). Keep it distinct from closing a fully written file.
            if self._lost_on_error and can_contain_feature_failure(self._error):
                return self._lost_on_error
            self._check()
        if self._thread.is_alive():
            raise _JournalCloseTimeout('采集日志关闭超时')
        return 0


def _capture_failure_identity(data):
    """Compare only sanitized fault facts, never the advancing observation clock."""
    def without_progress(point):
        # These are producer watermarks. Keep the accepted cursor, scope,
        # generation and guard state, including on nested window guards.
        return {k: without_progress(v) if isinstance(v, dict) else v for k, v in point.items()
                if k not in ('frame', 'native_frame', 'native_fixed_time', 'game_time',
                             'sequence', 'epoch', 'start', 'end')}

    key = data.copy()
    if 'window_failure' in data:
        key['window_failure'] = without_progress(data['window_failure'])
    if 'stream_gap_failure' in data:
        gap = key['stream_gap_failure'] = data['stream_gap_failure'].copy()
        if 'handoff' in gap:
            handoff = gap['handoff']
            gap['handoff'] = dict(handoff, points={
                name: without_progress(point) if name.startswith('successor_') else point
                for name, point in handoff['points'].items()})
        if 'partial_prefix' in gap:
            # The same rejected record can recur via different validation
            # branches after the old owner closes, with a growing unread tail.
            partial = gap['partial_prefix'].copy()
            partial.pop('through')
            partial.pop('record_count')
            partial['points'] = {k: partial['points'][k] for k in ('record', 'previous')}
            gap['partial_prefix'] = partial
            gap['frames'] = [(f['module'], f['function']) for f in gap['frames']]
    return key


class DesktopCaptureJournal:
    """Best-effort disk audit for the single live desktop worker."""

    def __init__(self, directory, *, encoder, warn, segment_bytes=CAPTURE_SEGMENT_BYTES,
                 total_bytes=CAPTURE_TOTAL_BYTES, header=None, debug_mode=False,
                 background=False, queue_bytes=32 * 1024**2, queue_records=4096):
        self.directory, self.encoder, self.warn = directory, encoder, warn
        self.segment_bytes, self.total_bytes = segment_bytes, total_bytes
        self.run = f'wpf-{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}-{uuid4().hex}'
        # The producer owns numbering, rotation and deltas. Only the disk
        # owner touches the stream, physical offset and retention budget.
        self.segment = self.size = 0
        self.stream = None
        self._disk_segment = self._disk_size = self.available = 0
        self._output = (_JournalQueue(self._persist, self._close_file, max_bytes=queue_bytes,
                                      max_records=queue_records) if background else None)
        self.retry_at = 0.
        self.close_deadline = None
        self.deferred_close = None
        self.header = header if header is not None else LogContext(directory.parent).header
        self.debug_enabled = debug_mode if callable(debug_mode) else lambda: debug_mode
        self._detailed = None
        self._last_key_events = {}
        self._native_diagnostic_checkpoint = None
        self.writer = DesktopAuditWriter(self._emit)

    def __enter__(self):
        try:
            if self._output is not None:
                self._output.start()
            else:
                self._make_room(0)
        except Exception as exc:
            if not can_contain_feature_failure(exc):
                raise
            self._on_error(exc)
        return self

    def __exit__(self, *_exc):
        try:
            if self._output is None:
                self._close_segment()
                return
            else:
                lost = self._output.finish(deadline=self.close_deadline)
                if not lost:
                    return
                message = f'采集日志暂不可写，关闭时有 {lost} 条记录未保存。'
        except Exception as exc:
            if not can_contain_feature_failure(exc):
                raise
            message = '采集日志关闭失败，部分诊断日志可能未完整保存。'
            if isinstance(exc, _JournalCloseTimeout):
                self.deferred_close = self._finish_after_reply
                pending = self._output.snapshot()['pending_records']
                if pending:
                    message = f'采集日志关闭超时，仍有 {pending} 条记录未确认写入。'
        try:
            self.warn(message)
        except Exception as notice_error:
            if not can_contain_feature_failure(notice_error):
                raise

    def _finish_after_reply(self, deadline):
        # Join the same owner. Never retry or duplicate the in-flight payload.
        try:
            return 'lost' if self._output.finish(deadline=deadline) else 'finished'
        except _JournalCloseTimeout:
            return 'unconfirmed'
        except Exception as exc:
            if not can_contain_feature_failure(exc):
                raise
            return 'failed'

    def _close_file(self):
        stream = self.stream
        if stream is not None:
            stream.close()
        # A failed close retains the owner so a later retry can release it.
        self.stream = None
        self._disk_size = 0

    def _close_segment(self):
        if self._output is None:
            self._close_file()
        self.size = 0
        self.writer = DesktopAuditWriter(self._emit)

    def _make_room(self, required):
        self.directory.mkdir(parents=True, exist_ok=True)
        files = []
        for path in self.directory.iterdir():
            if not CAPTURE_NAME.fullmatch(path.name):
                continue
            try:
                metadata = path.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(metadata.st_mode):
                files.append((metadata.st_mtime_ns, path, metadata.st_size))
        available = self.total_bytes - sum(size for _, _, size in files)
        for _, path, size in sorted(files, key=lambda item: (item[0], item[1].name)):
            if available >= required:
                break
            if self.stream is not None and str(path) == self.stream.name:
                continue
            try:
                path.unlink(missing_ok=True)
            except OSError:
                # Windows can hold a log open while it is being inspected.
                continue
            available += size
        if available < required:
            raise OSError(f'采集日志目录无法腾出 {required} 字节（上限 {self.total_bytes} 字节）')
        self.available = available

    @timed('journal_encode')
    def _encode(self, record):
        return (json.dumps(record, ensure_ascii=False, default=self.encoder,
                           separators=(',', ':')) + '\n').encode('utf-8')

    @timed('journal_header')
    def _header(self):
        # Freeze the current connection, settings and timestamp with the
        # first record, even across a delayed rotation or a debug toggle.
        return self._encode(self.header('desktop_capture', debug_mode=self._detailed))

    def _emit(self, record):
        payload = self._encode(record)
        if not self.size:
            if self._native_diagnostic_checkpoint is not None and record['kind'] != 'native_source_diagnostics':
                try:
                    checkpoint = self._encode(dict(kind='native_source_diagnostics_checkpoint',
                                                   data=self._native_diagnostic_checkpoint))
                    payload = checkpoint + payload
                except Exception:
                    pass  # Optional rotation evidence cannot break a gameplay record.
            payload = self._header() + payload
            self.segment += 1
        if self._output is None:
            self._persist(self.segment, payload)
        else:
            self._output.submit(self.segment, payload)
        self.size += len(payload)

    @timed('journal_persist')
    def _persist(self, part, payload):
        """Include rotation and file writes, separately from serialization."""
        if len(payload) > self.total_bytes:
            raise OSError('单条采集记录超出目录容量上限')
        if self._disk_segment != part:
            self._close_file()
        if self.stream is None or self.available < len(payload):
            self._make_room(len(payload))
        if self.stream is None:
            path = self.directory / f'{self.run}-part-{part:06d}.jsonl'
            self.stream = path.open('xb', buffering=0)
            self._disk_segment = part
        try:
            if self.stream.write(payload) != len(payload):
                raise OSError('采集日志写入不完整')
        except OSError:
            try:
                self.stream.truncate(self._disk_size)
            except OSError:
                pass
            raise
        self._disk_size += len(payload)
        self.available -= len(payload)

    def _on_error(self, exc):
        # Leave a missing segment number so the replayer can detect lost records.
        self.segment += 1
        self.retry_at = time.monotonic() + 10.
        self._last_key_events.clear()
        try:
            self._close_segment()
        except Exception as close_error:
            if not can_contain_feature_failure(close_error):
                raise
        diagnostic = (exc if isinstance(exc, OSError) or type(exc) in (TypeError, ValueError)
                      else RuntimeError('采集日志编码或格式处理失败'))
        try:
            self.warn(f'采集日志暂不可写，稍后重试：{diagnostic}')
        except Exception as notice_error:
            if not can_contain_feature_failure(notice_error):
                raise

    def write(self, kind, data):
        if self.retry_at and time.monotonic() < self.retry_at:
            return
        try:
            if self._output is not None:
                self._output.check()
            if self.retry_at:
                if self._output is not None:
                    self._output.start()
                # Close any retained failed writer before starting a fresh delta
                # baseline. Never append through an uncertain stream owner.
                self._close_segment()
            native_startup = kind in NATIVE_HOOK_STARTUP_EVENTS or kind == NATIVE_HOOK_STARTUP_OVERFLOW
            if native_startup:
                data = sanitize_native_hook_startup(data, event=kind)
                if data is None:
                    return
            elif kind == 'native_source_diagnostics':
                data = sanitize_native_source_diagnostics(data)
                if data is None:
                    return
                self._native_diagnostic_checkpoint = data
            elif kind in ('performance_timing', 'native_performance_timing', 'native_capture_pressure'):
                data = _performance_fields(kind, data)
                if data is None:
                    return
                if kind == 'performance_timing' and self._output is not None:
                    data['journal_io'] = self._output.snapshot()
            elif kind == 'mumu_incident':
                from mumu_diagnostics import clean_details
                safe = clean_details(data.get('details'))
                if not safe:
                    return
                stamp = datetime.fromisoformat(data['utc'])
                if stamp.tzinfo is None:
                    return
                data = dict(utc=stamp.astimezone(timezone.utc).isoformat(), details=safe)
            elif kind == 'capture_health':
                data = _capture_health_fields(data)
                if data is None:
                    return
            elif kind == 'history_notice_error':
                if type(data) is not dict or data.get('code') != 'saved_notice_failed':
                    return
                data = dict(code='saved_notice_failed')
            if kind == 'native_hook_request_failed':
                data = sanitize_sampling_failure(data)
            if kind == 'native_replay_recovery_required':
                if (type(data) is not dict or type(data.get('generation')) is not int
                        or not 1 <= data['generation'] <= 2**53 - 1):
                    return
                data = _event_fields(data, KEY_EVENTS[kind])
            if kind == 'native_hook_transport_recovery':
                if (not isinstance(data, dict) or data.get('outcome') not in
                        ('attempting', 'recovered', 'retry', 'rejected')):
                    return
                op = data.get('op')
                data = dict(outcome=data['outcome'], op=op if op in (
                    'mark', 'read', 'ack', 'terminal_read', 'stop', 'capture_control',
                    'capture_status', 'configure_mode', 'queue_reset') else 'other',
                    native_pipe_failure=data.get('native_pipe_failure'))
                data = _event_fields(data, KEY_EVENTS[kind])
            if kind == 'event_capture_segment' and isinstance(data, dict) and 'queue_reset' in data:
                data = dict(data)
                if not native_queue_reset_receipt(data['queue_reset']):
                    data.pop('queue_reset')
            if kind in ('capture_retry', 'capture_error') and isinstance(data, dict):
                data = dict(data)
                if kind != 'capture_retry' or data.get('before_first_sample') is not True:
                    data.pop('before_first_sample', None)
                mismatch = data.pop('pair_mismatch', None)
                if (kind == 'capture_retry' and data.get('code') == 'read_failed'
                        and type(mismatch) is str and mismatch in PairMismatch.MESSAGES):
                    data['pair_mismatch'] = mismatch
                    if 'reason' in data:
                        data['reason'] = PairMismatch.MESSAGES[mismatch]
                native = sanitize_native_window(data.pop('native_window', None))
                if kind == 'capture_retry' and native is not None:
                    data['native_window'] = native
                window = sanitize_window_failure(data.pop('window_failure', None))
                if window is not None:
                    data['window_failure'] = window
                gap = sanitize_stream_gap_failure(data.pop('stream_gap_failure', None))
                if gap is not None:
                    data['stream_gap_failure'] = gap
            detailed = bool(self.debug_enabled())
            if detailed != self._detailed:
                previous = self._detailed
                self._detailed = detailed
                if previous is not None:
                    # A resumed recording needs its own delta baseline.
                    self.writer = DesktopAuditWriter(self._emit)
                    self._last_key_events.clear()
                    self.writer.write('debug_mode', {'enabled': detailed,
                        'utc': datetime.now(timezone.utc).isoformat()})
            if not detailed:
                if kind not in KEY_EVENTS:
                    return
                if kind == 'frida_keepalive' and data.get('ok') and kind not in self._last_key_events:
                    return
                cleanup_ok = kind == 'stopped' and not bool(data.get('cleanup_errors'))
                fields = KEY_EVENTS[kind]
                data = ({name: data[name] for name in fields if name in data} if native_startup else
                        dict(data) if fields is None else _event_fields(data, fields))
                if kind == 'stopped':
                    data['cleanup_ok'] = cleanup_ok
                if kind == 'connected' or (kind == 'connection_attempt' and data.get('connection_outcomes')):
                    self._last_key_events.pop('connection_failed', None)
                if kind in ('connected', 'event_capture_segment', 'observer_ready'):
                    self._last_key_events.pop('capture_error', None)
                    self._last_key_events.pop('capture_retry', None)
                if kind == 'history_saved':
                    self._last_key_events.pop('history_error', None)
                if kind in ('capture_error', 'capture_retry'):
                    now = time.monotonic()
                    # Once sampling has started, capture_health supplies periodic
                    # evidence. A blocked first sample has no accepted clock yet.
                    if kind == 'capture_error':
                        period = CAPTURE_ERROR_REPEAT_SECONDS
                    elif data.get('before_first_sample'):
                        period = CAPTURE_STALE_REPORT_PERIOD
                    else:
                        period = None
                    identity = _capture_failure_identity(data) if period else data.copy()
                    previous = self._last_key_events.get(kind)
                    if (previous is not None and previous[0] == identity
                            and (period is None or now - previous[1] < period)):
                        return
                    self._last_key_events[kind] = (identity, now)
                elif kind in REPEATED_KEY_EVENTS:
                    if self._last_key_events.get(kind) == data:
                        return
                    self._last_key_events[kind] = data.copy()
                if (not native_startup and kind not in ('capture_health', 'mumu_incident')
                        and not (kind == 'native_source_diagnostics' and 'utc' in data)):
                    data['utc'] = datetime.now(timezone.utc).isoformat()
            if self.size >= self.segment_bytes:
                self._close_segment()
            self.writer.write(kind, data)
        except Exception as exc:
            if not can_contain_feature_failure(exc):
                raise
            self._on_error(exc)
        else:
            self.retry_at = 0.


def _statistics(kind, data):
    return data if kind == 'coverage_closed' else data.get('statistics')


def _replace_events(kind, data, events):
    statistics = _statistics(kind, data)
    statistics = dict(statistics, enemy_state=dict(statistics['enemy_state'], events=events))
    return statistics if kind == 'coverage_closed' else dict(data, statistics=statistics)


class DesktopAuditWriter:
    def __init__(self, emit):
        self.emit = emit
        self.key = None
        self.length = 0
        self.first = self.last = None

    def write(self, kind, data):
        if kind not in ENEMY_STATE_RECORDS:
            self.emit(dict(kind=kind, data=data))
            return
        statistics = _statistics(kind, data)
        state = (statistics or {}).get('enemy_state')
        if state is None:
            self.emit(dict(kind=kind, data=data))
            return
        key = statistics['session'], state['start_frame']
        events = state['events']
        # Statistics appends validated events without revising the prefix.
        # A smaller or different prefix starts a new series.
        offset = self.length
        if (key != self.key or len(events) < offset
                or offset and (events[0] != self.first or events[offset - 1] != self.last)):
            offset = 0
        self.emit(dict(kind=ENEMY_STATE_DELTA, data=dict(
            kind=kind, offset=offset, value=_replace_events(kind, data, events[offset:]))))
        self.key, self.length = key, len(events)
        self.first, self.last = (events[0], events[-1]) if events else (None, None)


class DesktopAuditReader:
    def __init__(self):
        self.key = None
        self.events = []

    def restore(self, record):
        if record['kind'] != ENEMY_STATE_DELTA:
            return record
        try:
            kind, offset, value = (record['data'][field] for field in ('kind', 'offset', 'value'))
            if kind not in ENEMY_STATE_RECORDS or type(offset) is not int or offset < 0:
                raise ValueError('invalid enemy state delta')
            statistics = _statistics(kind, value)
            state = statistics['enemy_state']
            key = statistics['session'], state['start_frame']
            tail = state['events']
            if not isinstance(tail, list):
                raise ValueError('invalid enemy state delta events')
            if offset and (key != self.key or offset != len(self.events)):
                raise ValueError('missing enemy state delta prefix')
        except (AttributeError, KeyError, TypeError) as exc:
            raise ValueError('invalid enemy state delta') from exc
        self.events = self.events + tail if offset else tail
        self.key = key
        return dict(kind=kind, data=_replace_events(kind, value, self.events))
