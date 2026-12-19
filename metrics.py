"""DPS is measured in game seconds, never wall-clock seconds."""
import time
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps


_timing_window = ContextVar('arkdps_timing_window', default=None)


def diagnostic_enabled(predicate):
    """An unavailable diagnostic switch disables only this diagnostic read."""
    try:
        return bool(predicate())
    except Exception as error:
        from collection_failures import can_contain_feature_failure
        if not can_contain_feature_failure(error):
            raise
        return False


class TimingWindow:
    """Bounded, opt-in wall-time accounting; never called per damage event.

    A window belongs to one host thread. Nested phases retain both inclusive
    and exclusive time. Empty/missing phases are unknown, not measured zeroes.
    Emission happens at batch boundaries, at most once per second.
    """
    def __init__(self, enabled, sink, *, source, clock=time.perf_counter_ns):
        self.enabled, self.sink, self.source, self.clock = enabled, sink, source, clock
        self.rows, self.stack = {}, []
        self.started = None
        self.failures = 0

    def add(self, phase, elapsed, exclusive=None):
        if phase not in self.rows and len(self.rows) >= 32:
            phase = 'other'
        row = self.rows.setdefault(phase, [0, 0, 0, 0])
        row[0] += 1
        row[1] += max(0, elapsed)
        row[2] += max(0, elapsed if exclusive is None else exclusive)
        row[3] = max(row[3], elapsed)

    def clear(self):
        self.rows.clear()
        self.started = None

    @contextmanager
    def batch(self):
        if not diagnostic_enabled(self.enabled):
            self.clear()
            yield
            return
        if self.started is None:
            self.started = self.clock()
        token = _timing_window.set(self)
        try:
            yield
        finally:
            _timing_window.reset(token)
            self.flush()

    @contextmanager
    def phase(self, name):
        start = self.clock()
        frame = [0]
        self.stack.append(frame)
        try:
            yield
        finally:
            elapsed = self.clock() - start
            self.stack.pop()
            if self.stack:
                self.stack[-1][0] += elapsed
            self.add(name, elapsed, elapsed - frame[0])

    def flush(self):
        now = self.clock()
        if self.started is None:
            self.started = now
        if now - self.started < 1_000_000_000:
            return
        data = dict(schema=1, source=self.source, pid=os.getpid(),
                    utc=datetime.now(timezone.utc).isoformat(),
                    monotonic_ns=now, window_ns=now-self.started,
                    clock='perf_counter_ns', sampling='all_batches',
                    emission_failures=self.failures,
                    phases={name: dict(calls=v[0], inclusive_ns=v[1], exclusive_ns=v[2], max_ns=v[3])
                            for name, v in self.rows.items()})
        self.rows.clear()
        self.started = now
        try:
            self.sink('performance_timing', data)
        except Exception:
            self.failures += 1  # Diagnostics must not change delivery/ACK behavior.


def timed(name):
    """No clock reads when there is no explicitly enabled batch."""
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            window = _timing_window.get()
            if window is None:
                return function(*args, **kwargs)
            with window.phase(name):
                return function(*args, **kwargs)
        return wrapped
    return decorate


def timing_batch(function):
    with_phase = timed(function.__qualname__)(function)
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        with self._performance_timings.batch():
            return with_phase(self, *args, **kwargs)
    return wrapped


def observation_age(sample, now=None):
    if sample is None or 'captured_monotonic' not in sample:
        return float('inf')
    return max(0.0,(time.monotonic() if now is None else now)-sample['captured_monotonic'])

NATIVE_CAPTURE_RETRY_REASONS = frozenset((
    'native_fresh_publication_not_ready', 'native_publication_not_ready',
    'native_publication_token_expired', 'native_publication_range_unavailable',
    'native_publication_unserved_prefix', 'native_terminal_publication_not_ready',
    'other', 'none'))

# Native async profiling is a separate log lane, never an input to statistics.
# Keep this dependency-free allowlist shared by acquisition and journal output.
_ASYNC_HOOK_LABELS = frozenset((
    'Entity.ApplyModifier', 'Entity.OnAfterOutputDamage', 'Unit.OnAfterOutputDamage',
    'Unit.OnTakeDamage', 'Entity.OnTakeDamage', 'Entity.SetHpInternal',
    'Entity.SetHpInternalDirectly', 'Entity.OnAttributeDirty', 'hp.Entity.SetHpInternal',
    'hp.Entity.SetHpInternalDirectly', 'hp.Entity.OnAttributeDirty', 'enemy entry Born',
    'enemy entry _UpdatePlayerSideAndMapLayer', 'Enemy.Born', 'Enemy._UpdatePlayerSideAndMapLayer',
    'Enemy.DoFakeDeath', 'Enemy.DoReborn', 'Enemy.OnFinish', 'Entity.OnFinish',
    'BObject.OnRecycle', 'Character.Born', 'BasicSkill.OnCastFinish', 'Character.OnSkillStart',
    'Character.SwitchToSkillState', 'Character.OnSkillCastSucceed', 'Character.OnToggleSkillStart',
    'Character.OnSkillRetriggered', 'Character.OnSkillFinish', 'Character.SwitchOutFromSkillState',
    'Character.OnAfterSkill', 'BattleController.OnCharacterFinished', 'Buff.OnTakeDamage',
    'BlockDamage.Execute', 'BlockDamage._AssignDynamicVar',
    'Entity.DoApplyModifier', 'BattleLogger.LogModifier', 'EPController.OnElementBreak',
    'BattleLogger.LogEpBreakModifier', 'EPController._CreateBrokenBuff', 'Entity.AddBuffById',
    'NoSourceDamage.Execute', 'NoSourceDamageNew.Execute', 'FixedValueDamage.Execute',
    'Buff.AddDerivedBuff', 'DamageScale.Execute',
    'BattleFormula.CalculateDamage', 'BattleFormula.CalculateDamageNoEvent',
    'BattleFormula.CalculateDamageInternal', 'AttackInfo.GetFinalAtk',
    'Modifier.NewDamageModifierAfterCalculate', 'BattleController.set_state',
    'BattleController.Destroy', 'BattleController.ClearRunTimeData'))
_ASYNC_UNAVAILABLE = frozenset(('missing', 'invalid_schema', 'identity_unavailable', 'identity_mismatch',
    'invalid_numbers', 'invalid_lanes', 'capacity_exceeded', 'invalid_lane_row', 'invalid_samples',
    'invalid_sample_row', 'unsupported_semantics'))


def sanitize_native_queue_memory(data):
    """Validate the native queue's own bounded memory accounting, never RSS."""
    numbers = ('requested_budget_mib', 'budget_bytes', 'maximum_storage_bytes',
        'prepared_storage_bytes', 'fixed_capture_working_bytes', 'slot_capacity',
        'arena_capacity', 'prepared_slot_capacity', 'prepared_arena_capacity',
        'maximum_banks', 'prepared_banks', 'free_banks', 'trimmed', 'prepare_failures')
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or data.get('enabled') is not True
            or any(type(data.get(key)) is not int or not 0 <= data[key] <= 2**64-1 for key in numbers)):
        return None
    mib = data['requested_budget_mib']
    if (not 512 <= mib <= 2048 or data['budget_bytes'] != mib * 1024**2
            or not data['prepared_storage_bytes'] <= data['maximum_storage_bytes'] <= data['budget_bytes']
            or data['arena_capacity'] + 24 * data['slot_capacity'] > data['maximum_storage_bytes']
            or data['prepared_arena_capacity'] + 24 * data['prepared_slot_capacity'] > data['prepared_storage_bytes']
            or data['prepared_arena_capacity'] > data['arena_capacity']
            or data['prepared_slot_capacity'] > data['slot_capacity']
            or not 1 <= data['maximum_banks'] <= 128
            or not data['free_banks'] <= data['prepared_banks'] <= data['maximum_banks']):
        return None
    return dict(version=1, enabled=True, **{key: data[key] for key in numbers})


def sanitize_native_queue_failure(data):
    """Only the fixed first-overflow snapshot may cross the failure boundary."""
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('failure_code')) is not int or data['failure_code'] != 4
            or type(data.get('lane')) is not int or not 0 <= data['lane'] < 16
            or type(data.get('attempted_bytes')) is not int or not 0 < data['attempted_bytes'] <= 4 * 1024**2):
        return None
    ticket = data.get('ticket')
    if (type(ticket) is not str or not 1 <= len(ticket) <= 20 or not ticket.isascii()
            or not ticket.isdecimal() or len(ticket) > 1 and ticket[0] == '0' or int(ticket) > 2**64-1):
        return None
    private = data.get('private_queue')
    private_keys = ('slot_capacity', 'arena_capacity', 'used_slots', 'used_bytes')
    if (type(private) is not dict
            or any(type(private.get(key)) is not int or not 0 <= private[key] <= 2048 * 1024**2 for key in private_keys)
            or not private['used_slots'] <= private['slot_capacity']
            or not private['used_bytes'] <= private['arena_capacity']):
        return None
    spill = data.get('spill')
    spill_keys = ('configured_banks', 'prepared_banks', 'free_banks', 'owned_banks',
        'foreign_owned_banks', 'busy_banks', 'unprepared_banks', 'slot_rejections',
        'byte_rejections', 'oversize_rejections')
    if (type(spill) is not dict
            or any(type(spill.get(key)) is not int or not 0 <= spill[key] <= 256 for key in spill_keys)
            or not 1 <= spill['configured_banks'] <= 128
            or any(spill[key] > spill['configured_banks'] for key in spill_keys[:7])
            or spill['free_banks'] > spill['prepared_banks']):
        return None
    return dict(version=1, failure_code=4, ticket=ticket, lane=data['lane'], attempted_bytes=data['attempted_bytes'],
                private_queue={key: private[key] for key in private_keys}, spill={key: spill[key] for key in spill_keys})


NATIVE_PIPE_FAILURE_REASONS = frozenset((
    'unavailable', 'write_no_progress', 'response_too_large', 'response_closed',
    'unsolicited_data', 'invalid_json', 'envelope_mismatch', 'runtime_error',
    'result_not_object', 'io_error', 'io_timeout', 'unexpected_error'))
NATIVE_PIPE_FAILURE_STAGES = frozenset((
    'admission', 'write', 'read', 'decode', 'envelope', 'server', 'result'))


def sanitize_native_pipe_failure(data):
    """Only complete finite pipe categories and bounded counters may be logged."""
    limits = dict(request_id=2**64-1, request_bytes=8388608, response_bytes=16777216)
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('reason')) is not str or data['reason'] not in NATIVE_PIPE_FAILURE_REASONS
            or type(data.get('stage')) is not str or data['stage'] not in NATIVE_PIPE_FAILURE_STAGES
            or any(type(data.get(key)) is not int or not 0 <= data[key] <= maximum
                   for key, maximum in limits.items())):
        return None
    return {key: data[key] for key in ('version', 'reason', 'stage', *limits)}


def _sanitize_native_runtime_gap(data, record):
    """Keep a complete numeric replay ledger tied to the failed record."""
    limits = dict(version=(1, 1), hook_id=(0, 511), edge=(0, 1), role=(0, 65535),
                  checkpoint=(0, 65535), field_id=(-1, 65535), gap_count=(1, 16),
                  metadata_read_size=(0, 1048576))
    if (type(data) is not dict or record is None
            or any(type(data.get(key)) is not int or not lower <= data[key] <= upper
                   for key, (lower, upper) in limits.items())
            or any(data.get(key) != record[key] for key in ('ticket', 'hook_id', 'edge'))
            or type(data.get('codes')) is not list or not 1 <= len(data['codes']) <= 16
            or any(type(code) is not int or not 0 <= code <= 31 for code in data['codes'])
            or type(data.get('frames')) is not list or len(data['frames']) > 3):
        return None
    frames = []
    for frame in data['frames']:
        if (type(frame) is not list or len(frame) != 2
                or type(frame[0]) is not int or not 1 <= frame[0] <= 2
                or type(frame[1]) is not int or not 1 <= frame[1] <= 999999):
            return None
        frames.append(list(frame))
    return dict(**{key: data[key] for key in limits}, ticket=record['ticket'],
                codes=list(data['codes']), frames=frames)


def sanitize_native_runtime_failure(data):
    """Finite runtime failure location, without script text or record contents."""
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('stage')) is not int or not 1 <= data['stage'] <= 11
            or type(data.get('cause')) is not int or not 1 <= data['cause'] <= 4
            or type(data.get('json_exception_id')) is not int
            or not (data['json_exception_id'] == 0 or 100 <= data['json_exception_id'] <= 599)
            or 'record' not in data or type(data.get('script_lines')) is not list
            or len(data['script_lines']) > 3):
        return None
    record = data['record']
    if record is not None:
        if type(record) is not dict:
            return None
        ticket = record.get('ticket')
        if (type(ticket) is not str or not 1 <= len(ticket) <= 20 or not ticket.isascii()
                or not ticket.isdecimal() or len(ticket) > 1 and ticket[0] == '0'
                or int(ticket) > 2**64-1
                or type(record.get('hook_id')) is not int or not 0 <= record['hook_id'] <= 511
                or type(record.get('edge')) is not int or record['edge'] not in (0, 1)):
            return None
        label = record.get('hook')
        record = {key: record[key] for key in ('ticket', 'hook_id', 'edge')}
        if type(label) is str and label in _ASYNC_HOOK_LABELS:
            record['hook'] = label
    lines = []
    for item in data['script_lines']:
        if (type(item) is not dict or type(item.get('source')) is not int
                or not 1 <= item['source'] <= 3 or type(item.get('line')) is not int
                or not 1 <= item['line'] <= 1000000):
            return None
        lines.append({key: item[key] for key in ('source', 'line')})
    result = dict(version=1, stage=data['stage'], cause=data['cause'],
                  json_exception_id=data['json_exception_id'], record=record, script_lines=lines)
    reset = data.get('reset_failure')
    if (type(reset) is dict and type(reset.get('version')) is int and reset['version'] == 1
            and type(reset.get('stage')) is int and reset['stage'] in (1, 2)
            and type(reset.get('reason')) is int and reset['reason'] in (1, 2)
            and type(reset.get('exception_kind')) is int and reset['exception_kind'] in (0, 1, 2)
            and (reset['reason'] == 1 or reset['exception_kind'] == 0)):
        # A later recovery failure supplements the original record failure.
        # These labels are evidence only; none grants recovery or ACK authority.
        result['reset_failure'] = {key: reset[key] for key in
                                   ('version', 'stage', 'reason', 'exception_kind')}
    if type(data.get('replay_step')) is int and 1 <= data['replay_step'] <= 4:
        result['replay_step'] = data['replay_step']
    if data.get('vm_failure') is True:
        result['vm_failure'] = True
    vm_kind = data.get('vm_exception_kind')
    if type(vm_kind) is int and vm_kind in (1, 2):
        result['vm_exception_kind'] = vm_kind
        vm_memory = data.get('vm_memory_bytes')
        if type(vm_memory) is int and 0 <= vm_memory <= 2**64 - 1:
            result['vm_memory_bytes'] = vm_memory
    provider = data.get('provider_failure')
    if (type(provider) is dict and type(provider.get('version')) is int and provider['version'] == 1
            and type(provider.get('exception_kind')) is int and provider['exception_kind'] in (0, 1, 2)
            and type(provider.get('operation')) is int and 1 <= provider['operation'] <= 13):
        ticket, nonce = provider.get('ticket'), provider.get('lease_nonce')
        def uint64_string(value, minimum=0):
            return (type(value) is str and 1 <= len(value) <= 20 and value.isascii()
                    and value.isdecimal() and (len(value) == 1 or value[0] != '0')
                    and minimum <= int(value) <= 2**64 - 1)
        if (uint64_string(ticket) and uint64_string(nonce, 1)
                and (record is None or ticket == record['ticket'])):
            result['provider_failure'] = {key: provider[key] for key in
                ('version', 'exception_kind', 'operation', 'ticket', 'lease_nonce')}
            memory = provider.get('malloc_size')
            if (provider['exception_kind'] in (1, 2) and type(memory) is int
                    and 0 <= memory <= 2**53 - 1):
                result['provider_failure']['malloc_size'] = memory
    fault = data.get('first_fault')
    if (type(fault) is dict and type(fault.get('site')) is int and 1 <= fault['site'] <= 3
            and type(fault.get('reason')) is int and 0 <= fault['reason'] <= 31
            and type(fault.get('checkpoint')) is int and 0 <= fault['checkpoint'] <= 65535
            and type(fault.get('field_id')) is int and -1 <= fault['field_id'] <= 65535
            and type(fault.get('owned_status')) is int and 0 <= fault['owned_status'] <= 10
            and type(fault.get('vm_failure')) is bool):
        result['first_fault'] = {key: fault[key] for key in
            ('site', 'reason', 'checkpoint', 'field_id', 'owned_status', 'vm_failure')}
    kind = data.get('exception_kind')
    if (type(kind) is int and kind in (0, 1, 2)
            and (kind != 1 or data['cause'] == 1)
            and (kind != 2 or data['cause'] == 3)):
        result['exception_kind'] = kind
    code = data.get('native_failure_code')
    if type(code) is int and 1 <= code <= 14:
        result['native_failure_code'] = code
    terminal = data.get('terminal_failure_code')
    if type(terminal) is int and terminal in (1, 5, 6, 7, 8, 9, 14):
        result['terminal_failure_code'] = terminal
    gap = _sanitize_native_runtime_gap(data.get('replay_gap'), record)
    if gap is not None:
        result['replay_gap'] = gap
    return result


def sanitize_native_publication_failure(data):
    """Finite first-failure branch and existing owner counters, never values/text."""
    counts = ('acknowledged', 'read_through', 'store_sequence', 'store_event_count',
        'store_retained_bytes', 'published_through', 'marks_count', 'metadata_bytes',
        'max_events', 'max_bytes', 'max_marks')
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('failure_code')) is not int or data['failure_code'] != 9
            or type(data.get('reason_code')) is not int or data['reason_code'] not in (*range(23), 255)
            or type(data.get('origin')) is not int or data['origin'] not in (1, 2, 3, 4)
            or type(data.get('sampling_stage')) is not int or not 0 <= data['sampling_stage'] <= 7
            or type(data.get('store_state_available')) is not bool
            or any(type(data.get(key)) is not int or not 0 <= data[key] <= 2**53-1 for key in counts)):
        return None
    if data['store_state_available']:
        if (not data['acknowledged'] <= data['read_through'] <= data['store_sequence']
                or data['store_event_count'] != data['store_sequence'] - data['acknowledged']):
            return None
    elif any(data[key] for key in counts[:5]):
        return None
    return {key: data[key] for key in ('version', 'failure_code', 'reason_code', 'origin',
        'sampling_stage', 'store_state_available', *counts)}


def sanitize_native_vm_memory(data):
    """A cached worker measurement, never a resource-recovery certificate."""
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('available')) is not bool):
        return None
    # Legacy readers treat available=False as no heap survey. New readers
    # can also keep an explicitly measured, bounded allocator observation.
    allocator_only = data.get('allocator_only', False)
    if type(allocator_only) is not bool or (allocator_only and data['available']):
        return None
    if not data['available'] and not allocator_only:
        return dict(version=1, available=False)
    fields = ('sample_id', 'queue_epoch', 'sampled_at_qpc', 'qpc_frequency', 'duration_us',
        'malloc_size', 'malloc_limit')
    heap = ('memory_used_size', 'object_count', 'atom_count',
        'shape_count', 'array_count', 'binary_object_count', 'binary_object_size')
    if allocator_only:
        if any(key in data for key in heap):
            return None
    else:
        fields += heap
    if (any(type(data.get(key)) is not int or not 0 <= data[key] <= 2**53 - 1 for key in fields)
            or any(data[key] == 0 for key in ('sample_id', 'queue_epoch', 'qpc_frequency'))):
        return None
    result = dict(version=1, available=data['available'], **{key: data[key] for key in fields})
    if allocator_only:
        result['allocator_only'] = True
    return result


def sanitize_native_retained_state(data):
    native = ('sample_id', 'queue_epoch', 'configuration_count', 'role_count', 'receiver_count', 'replay_depth')
    js = ('event_count', 'context_count', 'event_bytes', 'journal_marks', 'journal_metadata_bytes',
        'formula_threads', 'formula_candidates', 'shield_frames', 'shield_targets',
        'shield_unknown_frames', 'shield_unknown_targets', 'scope_graphs', 'publication_graphs', 'mode_entries',
        'unknown_sources', 'engagement_unknown_sources', 'active_modifier_threads', 'active_apply_threads',
        'enemy_class_entries', 'source_lineage_entries', 'class_name_entries', 'class_namespace_entries',
        'class_lineage_entries', 'terminal_class_entries', 'auto_layout_entries')
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('pending_retirement')) is not bool or type(data.get('js_available')) is not bool
            or any(type(data.get(key)) is not int or not 0 <= data[key] <= 2**53 - 1 for key in native)
            or data['sample_id'] == 0 or data['queue_epoch'] == 0):
        return None
    result = dict(version=1, pending_retirement=data['pending_retirement'], js_available=data['js_available'],
                  **{key: data[key] for key in native})
    if data['js_available']:
        known = [key for key in js if key in data]
        if any(type(data[key]) is not int or not 0 <= data[key] <= 2**53 - 1 for key in known):
            result['js_available'] = False
        else:
            result.update((key, data[key]) for key in known)
    return result


NATIVE_RECOVERY_COUNTERS = tuple(f'{family}_{outcome}' for family in ('transport', 'queue')
                               for outcome in ('attempts', 'successes', 'failures', 'retries'))


def sanitize_native_source_diagnostics(data):
    """One finite, source-bound checkpoint suitable for normal-mode rotation."""
    def observation_utc(value):
        if type(value) is str and len(value) <= 35 and 'T' in value and value.endswith(('Z', '+00:00')):
            try:
                stamp = datetime.fromisoformat(value)
                if stamp.utcoffset() is not None and stamp.utcoffset().total_seconds() == 0:
                    return value
            except ValueError:
                pass
        return None
    if (type(data) is not dict or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('pid')) is not int or not 1 <= data['pid'] <= 0xffffffff
            or type(data.get('process_created_filetime')) is not int
            or not 1 <= data['process_created_filetime'] <= 2**64 - 1
            or type(data.get('queue_epoch')) is not int or not 1 <= data['queue_epoch'] <= 2**53 - 1):
        return None
    counters = data.get('recovery')
    if (type(counters) is not dict or any(type(counters.get(key)) is not int
            or not 0 <= counters[key] <= 2**53 - 1 for key in NATIVE_RECOVERY_COUNTERS)):
        return None
    if any(counters[f'{family}_successes'] + counters[f'{family}_failures'] > counters[f'{family}_attempts']
           for family in ('transport', 'queue')):
        return None
    result = {key: data[key] for key in ('version', 'pid', 'process_created_filetime', 'queue_epoch')}
    utc = observation_utc(data.get('utc'))
    if utc is not None:
        result['utc'] = utc
    result['recovery'] = {key: counters[key] for key in NATIVE_RECOVERY_COUNTERS}
    # Only the recovery reply observes this code before the old queue is reset.
    code = data.get('queue_recovery_code')
    if type(code) is int and 1 <= code <= 255:
        result['queue_recovery_code'] = code
    for key, sanitize in (('vm_memory', sanitize_native_vm_memory),
                          ('retained_state', sanitize_native_retained_state),
                          ('last_runtime_failure', sanitize_native_runtime_failure),
                          ('last_pipe_failure', sanitize_native_pipe_failure)):
        clean = sanitize(data.get(key))
        if key in ('vm_memory', 'retained_state') and clean is not None:
            if clean.get('queue_epoch', data['queue_epoch']) > data['queue_epoch']:
                continue
        if clean is not None:
            result[key] = clean
            if key in ('last_runtime_failure', 'last_pipe_failure'):
                epoch = data.get(key + '_epoch')
                if type(epoch) is int and 1 <= epoch <= data['queue_epoch']:
                    result[key + '_epoch'] = epoch
                utc = observation_utc(data.get(key + '_utc'))
                if utc is not None:
                    result[key + '_utc'] = utc
    return result


def sanitize_native_async_capture(data, *, native=None, identity=None):
    """Only fixed-schema bounded diagnostics; invalid evidence stays unavailable.

    identity is the observer's already verified (PID, process FILETIME) pair.
    Journal callers may supply the same pair from the already sanitized record.
    No process, wall-clock, native, or gameplay operation happens here.
    """
    def integer(value, maximum=2**64-1, minimum=0):
        return type(value) is int and minimum <= value <= maximum

    def pair(value):
        return (type(value) in (tuple, list) and len(value) == 2
                and integer(value[0], 0xffffffff, 1) and integer(value[1], minimum=1))

    bound = tuple(identity) if pair(identity) else None
    def unavailable(reason):
        result = dict(schema=1, available=False, reason=reason)
        if bound:
            result.update(pid=bound[0], process_created_filetime=bound[1])
        return result

    if data is None:
        return unavailable('missing')
    if type(data) is not dict:
        return unavailable('invalid_schema')
    if data.get('schema') == 1 and data.get('available') is False:
        reason = data.get('reason')
        return unavailable(reason if type(reason) is str and reason in _ASYNC_UNAVAILABLE else 'invalid_schema')
    if type(data.get('version')) is not int or data['version'] != 1:
        return unavailable('invalid_schema')
    if type(native) is dict:
        native_pair = (native.get('pid'), native.get('process_created_filetime'))
        if type(native.get('schema')) is not int or native['schema'] != 1 or not pair(native_pair):
            return unavailable('identity_unavailable')
        if bound and bound != native_pair:
            return unavailable('identity_mismatch')
        bound = native_pair
    if not bound:
        return unavailable('identity_unavailable')
    # On journal re-sanitization, do not relabel a record from another birth.
    if 'pid' in data or 'process_created_filetime' in data:
        if (data.get('pid'), data.get('process_created_filetime')) != bound:
            return unavailable('identity_mismatch')
    numbers = ('reserved_ticket', 'processed_ticket', 'closed_ticket', 'published_ticket',
        'desired_mode_epoch', 'published_mode_epoch', 'activity_generation', 'active', 'failure_code',
        'captured_prefix_lag_records', 'publication_lag_records', 'published_event_sequence',
        'delivered_event_sequence', 'read_prefix_lag_events', 'queue_age_qpc_frequency')
    booleans = ('publication_ready', 'queue_age_available')
    if (any(not integer(data.get(key)) for key in numbers)
            or any(type(data.get(key)) is not bool for key in booleans)
            or not integer(data['failure_code'], 14) or data['queue_age_qpc_frequency'] == 0
            or not max(data['published_ticket'], data['closed_ticket']) <= data['processed_ticket'] <= data['reserved_ticket']
            or data['delivered_event_sequence'] > data['published_event_sequence']
            or data['captured_prefix_lag_records'] != data['reserved_ticket'] - data['processed_ticket']
            or data['publication_lag_records'] != data['processed_ticket'] - data['published_ticket']
            or data['read_prefix_lag_events'] != data['published_event_sequence'] - data['delivered_event_sequence']):
        return unavailable('invalid_numbers')
    result = dict(schema=1, version=1, available=True, pid=bound[0], process_created_filetime=bound[1])
    result.update((key, data[key]) for key in numbers + booleans)
    if type(data.get('thread_birth_cache_slot_available')) is bool:
        result['thread_birth_cache_slot_available'] = data['thread_birth_cache_slot_available']
    if data.get('thread_birth_cache_kind') in ('static_tls', 'low_tls_slot', 'per_entry_query'):
        result['thread_birth_cache_kind'] = data['thread_birth_cache_kind']
    epoch = data.get('queue_epoch')
    if type(epoch) is int and 1 <= epoch <= 2**53 - 1:
        result['queue_epoch'] = epoch
    for key, sanitize in (('vm_memory', sanitize_native_vm_memory),
                          ('retained_state', sanitize_native_retained_state)):
        clean = sanitize(data.get(key))
        if clean is not None:
            result[key] = clean
    if 'event_queue_memory' in data:
        result['event_queue_memory'] = (sanitize_native_queue_memory(data['event_queue_memory'])
            or dict(available=False, reason='invalid_schema'))
    if data.get('queue_failure') is not None:
        failure = sanitize_native_queue_failure(data['queue_failure'])
        if failure is not None:
            result['queue_failure'] = failure
    if 'sampling' in data:
        sampling = data['sampling']
        reasons = ('', 'sampling_plan_unavailable', 'sampling_callback_active', 'sampling_raw_prefix_open',
                   'sampling_native_activity_changed', 'sampling_terminal_activity_changed',
                   'sampling_projection_not_ready', 'sampling_terminal_not_current', 'sampling_journal_not_ready',
                   'sampling_owned_vm_unavailable', 'sampling_publication_resource_unavailable',
                   'native_publication_projection_unavailable', 'native_publication_resource_unavailable',
                   'native_queue_recovery_required')
        def raw_decimal(value):
            return (type(value) is str and 1 <= len(value) <= 20 and value.isascii()
                    and value.isdecimal() and (value == '0' or value[0] != '0')
                    and int(value) <= 2**64-1)
        valid = (type(sampling) is dict and type(sampling.get('version')) is int and sampling['version'] == 1
                 and type(sampling.get('plan_available')) is bool and integer(sampling.get('attempts'))
                 and all(raw_decimal(sampling.get(key)) for key in ('serial', 'request', 'completed_request'))
                 and (sampling.get('retry_reason') in reasons
                      or sampling.get('retry_reason') in tuple('sampling_capture_error_'+str(n) for n in range(32))))
        if not valid:
            return unavailable('invalid_schema')
        result['sampling'] = {key: sampling[key] for key in
                              ('version', 'plan_available', 'attempts', 'serial', 'request', 'completed_request', 'retry_reason')}
        # Retry replies can lack a native_timing summary. Preserve the worker's
        # optional cumulative attempt cost separately from callback profiling.
        work = sampling.get('attempt_timing')
        if (type(work) is dict and data['queue_age_available']
                and type(work.get('version')) is int and work['version'] == 1
                and integer(work.get('qpc_frequency'), minimum=1)
                and work['qpc_frequency'] == data['queue_age_qpc_frequency']):
            groups = ('cold', 'non_cold')
            fields = ('attempts', 'total_qpc', 'max_qpc')
            if (all(type(work.get(k)) is dict and all(integer(work[k].get(f)) for f in fields)
                    and work[k]['max_qpc'] <= work[k]['total_qpc'] <= work[k]['attempts'] * work[k]['max_qpc']
                    for k in groups)
                    and sum(work[k]['attempts'] for k in groups) <= sampling['attempts']):
                result['sampling']['attempt_timing'] = dict(version=1, qpc_frequency=work['qpc_frequency'],
                    **{k: {f: work[k][f] for f in fields} for k in groups})
        publication = sampling.get('publication_work')
        counts = ('worker_first', 'grants', 'records', 'cold', 'graph_installs')
        if (type(publication) is dict and data['queue_age_available']
                and type(publication.get('version')) is int and publication['version'] == 1
                and all(integer(publication.get(k)) for k in counts)
                and publication['cold'] <= publication['records']):
            result['sampling']['publication_work'] = dict(version=1, **{k: publication[k] for k in counts})
            if integer(publication.get('graph_updates'), publication['graph_installs']):
                result['sampling']['publication_work']['graph_updates'] = publication['graph_updates']
        cutoff_keys = {'kind', 'cutoff_pending', 'cutoff_ticket', 'cutoff_ready'}
        if cutoff_keys & sampling.keys():
            if (not cutoff_keys <= sampling.keys()
                    or sampling['kind'] not in ('none', 'fresh', 'confirm', 'terminal')
                    or type(sampling['cutoff_pending']) is not bool or type(sampling['cutoff_ready']) is not bool
                    or (not raw_decimal(sampling['cutoff_ticket']) if sampling['cutoff_pending']
                        else sampling['cutoff_ticket'] is not None)
                    or sampling['cutoff_ready'] and not sampling['cutoff_pending']):
                return unavailable('invalid_schema')
            if sampling['cutoff_pending']:
                cut = int(sampling['cutoff_ticket'])
                if cut > data['reserved_ticket']:
                    return unavailable('invalid_schema')
                if sampling['cutoff_ready']:
                    # The native ready flag attests the held point's independent
                    # quiet bracket and empty replay stacks, never a terminal close.
                    ordinary = (sampling['kind'] in ('fresh', 'confirm') and sampling['plan_available']
                                and sampling['attempts'] > 0 and 'queue_epoch' in result
                                and int(sampling['request']) > int(sampling['completed_request']))
                    if data['processed_ticket'] != cut or (data['closed_ticket'] != cut and not ordinary):
                        return unavailable('invalid_schema')
            result['sampling'].update({key: sampling[key] for key in cutoff_keys})
        if 'published_checkpoint' in sampling:
            # A pending request (even a terminal one) can follow a completed
            # ordinary sample. Only the last committed receipt can vouch for
            # its publication, not the new request or its cutoff_ready flag.
            point = sampling['published_checkpoint']
            valid_point = (
                type(point) is dict and sampling.get('kind') in ('fresh', 'confirm', 'terminal')
                and sampling['plan_available'] and point.get('kind') in ('fresh', 'confirm')
                and all(raw_decimal(point.get(key)) for key in ('ticket', 'serial', 'request'))
                and int(point['ticket']) == data['published_ticket'] > data['closed_ticket']
                and 0 < int(point['serial']) <= int(sampling['serial']) <= sampling['attempts']
                and 0 < int(point['request']) == int(sampling['completed_request']) <= int(sampling['request'])
                and (point['request'] != sampling['request'] or point['kind'] == sampling['kind'])
                and integer(point.get('queue_epoch')) and point['queue_epoch'] == result.get('queue_epoch')
                and integer(point.get('mode_epoch')) and point['mode_epoch'] == data['published_mode_epoch']
                and data['publication_ready'] == (data['published_mode_epoch'] == data['desired_mode_epoch']))
            if not valid_point:
                return unavailable('invalid_schema')
            result['sampling']['published_checkpoint'] = {key: point[key] for key in
                ('kind', 'ticket', 'serial', 'request', 'mode_epoch', 'queue_epoch')}
    if (data['published_ticket'] > data['closed_ticket']
            and 'published_checkpoint' not in result.get('sampling', {})):
        return unavailable('invalid_numbers')
    if 'planned_hp_boundary_edges' in data:
        if not integer(data['planned_hp_boundary_edges'], data['processed_ticket']):
            return unavailable('invalid_numbers')
        result['planned_hp_boundary_edges'] = data['planned_hp_boundary_edges']
    if 'buff_identity_entries' in data or 'buff_leaf_pairs' in data:
        entries, pairs = data.get('buff_identity_entries'), data.get('buff_leaf_pairs')
        if (not integer(entries, data['processed_ticket']) or not integer(pairs, entries)
                or entries + pairs + result.get('planned_hp_boundary_edges', 0) > data['processed_ticket']):
            return unavailable('invalid_numbers')
        result.update(buff_identity_entries=entries, buff_leaf_pairs=pairs)
    # Auxiliary work counters are optional. Drop an invalid group as a unit.
    # Never let it hide the queue state or count missing timings as zero.
    work = data.get('replay_work')
    groups = ('empty_hp', 'hp', 'paired_buff', 'other_buff', 'apply', 'unit', 'other')
    if (type(work) is dict and type(work.get('version')) is int and work['version'] == 1
            and all(type(work.get(k)) is dict and integer(work[k].get('edges'))
                    and integer(work[k].get('ns')) and (work[k]['edges'] or not work[k]['ns']) for k in groups)
            and sum(work[k]['edges'] for k in groups) <= data['processed_ticket']
            and work['paired_buff']['edges'] % 2 == 0):
        result['replay_work'] = dict(version=1, **{
            k: dict(edges=work[k]['edges'], ns=work[k]['ns']) for k in groups})
    lanes = data.get('lane_metrics')
    if type(lanes) is not list:
        return unavailable('invalid_lanes')
    if len(lanes) > 16:
        return unavailable('capacity_exceeded')
    lane_numbers = ('captured_records', 'consumed_records', 'capture_uncertain_records', 'captured_bytes', 'consumed_bytes', 'thread_id', 'lane_generation',
                    'peak_resident_records', 'peak_resident_bytes', 'age_sample_count')
    nullable = ('resident_records_approx', 'resident_bytes_approx', 'last_capture_to_replay_qpc',
                'maximum_capture_to_replay_qpc', 'observed_pending_age_lower_bound_qpc')
    lane_ids = [row.get('lane') for row in lanes if type(row) is dict and integer(row.get('lane'), 15)]
    if len(set(lane_ids)) != len(lane_ids):
        return unavailable('invalid_lanes')
    by_lane = {}
    result['lane_metrics'] = []
    for row in lanes:
        valid = (type(row) is dict and integer(row.get('lane'), 15)
            and all(integer(row.get(key)) for key in lane_numbers)
            and integer(row.get('thread_id'), 0xffffffff, 1) and integer(row.get('lane_generation'), 0xffffffff)
            and all(key in row and (row[key] is None or integer(row[key])) for key in nullable)
            and type(row.get('counter_snapshot_consistent')) is bool and type(row.get('queue_age_available')) is bool)
        birth = row.get('thread_birth') if type(row) is dict else None
        valid = (valid and type(birth) is str and 1 <= len(birth) <= 20 and birth.isascii()
            and birth.isdecimal() and birth[0] != '0' and int(birth) <= 2**64-1)
        if valid:
            valid = (row['lane'] not in by_lane
                and (not row['counter_snapshot_consistent'] or row['captured_records'] >= row['consumed_records']
                     and row['resident_records_approx'] == row['captured_records'] - row['consumed_records']
                     and row['captured_bytes'] >= row['consumed_bytes']
                     and row['resident_bytes_approx'] == row['captured_bytes'] - row['consumed_bytes'])
                and (row['counter_snapshot_consistent'] or all(row[key] is None for key in nullable[:2]))
                and (row['queue_age_available'] and row['age_sample_count'] > 0
                     and all(row[key] is not None for key in nullable[2:4])
                     or not row['queue_age_available'] and all(row[key] is None for key in nullable[2:4])))
        if not valid:
            result['lane_metrics'].append(dict(available=False, reason='invalid_lane_row'))
            continue
        clean = dict(available=True, lane=row['lane'], thread_birth=birth,
                     counter_snapshot_consistent=row['counter_snapshot_consistent'], queue_age_available=row['queue_age_available'])
        clean.update((key, row[key]) for key in lane_numbers + nullable)
        # Older producers have no cold-path count. With split counter reads,
        # retain the other lane metrics even if this individual count is unusable.
        if integer(row.get('ordinary_cold_edges'), row['captured_records']):
            clean['ordinary_cold_edges'] = row['ordinary_cold_edges']
        pub = row.get('publication_snapshots')
        fields = ('count', 'total_qpc', 'max_qpc', 'draws', 'draw_qpc')
        if (data['queue_age_available'] and type(pub) is dict and all(integer(pub.get(k)) for k in fields)
                and 0 < pub['count'] and pub['draws'] <= pub['count']
                and pub['max_qpc'] <= pub['total_qpc'] <= pub['count'] * pub['max_qpc']
                and pub['draw_qpc'] <= min(pub['total_qpc'], pub['draws'] * pub['max_qpc'])
                and pub['total_qpc'] - pub['draw_qpc'] <= (pub['count'] - pub['draws']) * pub['max_qpc']):
            clean['publication_snapshots'] = {k: pub[k] for k in fields}
        span_fields = ('planned_span_edges', 'planned_span_records', 'planned_timing_samples')
        if (all(integer(row.get(key), row['captured_records']) for key in span_fields)
                and row['planned_span_records'] <= row['planned_span_edges']
                and row['planned_timing_samples'] <= row['captured_records'] - row['planned_span_edges']):
            clean.update((key, row[key]) for key in span_fields)
        result['lane_metrics'].append(clean); by_lane[row['lane']] = clean
    timing = data.get('callback_timing')
    if type(timing) is dict and timing.get('available') is False and timing.get('reason') in (
            'unsupported_semantics', 'invalid_samples', 'not_requested'):
        result['callback_timing'] = dict(available=False, reason=timing['reason'])
        return result
    selection = timing.get('selection') if type(timing) is dict else None
    block = selection == 'xorshift_block_1_in_128'
    semantics = dict(selection='xorshift_block_1_in_128' if block else 'xorshift_approximately_1_in_128',
        scope='after_sampling_decision_through_capture_enqueue',
        includes_first_touch=False, includes_original_function=False, includes_identity_lookup=True,
        includes_metrics_recording=False, sample_sums_are_not_extrapolated=True)
    if (type(timing) is not dict or type(timing.get('enabled')) is not bool
            or any(type(timing.get(key)) is not type(value) or timing[key] != value for key, value in semantics.items())
            or not integer(timing.get('qpc_frequency'), minimum=1)
            or timing['qpc_frequency'] != data['queue_age_qpc_frequency']):
        result['callback_timing'] = dict(available=False, reason='unsupported_semantics')
        return result
    samples = timing.get('samples')
    if type(samples) is not list or len(samples) > 16*128*2:
        result['callback_timing'] = dict(available=False, reason='invalid_samples')
        return result
    clean_timing = dict(available=True, enabled=timing['enabled'], qpc_frequency=timing['qpc_frequency'],
                        **semantics, samples=[])
    keys = ('sample_count', 'sample_sum_qpc', 'sample_max_qpc', 'sample_native_reads',
            'sample_native_read_bytes', 'sample_enqueued_bytes', 'sample_drops')
    seen = set()
    for row in samples:
        valid = (type(row) is dict and integer(row.get('lane'), 15) and integer(row.get('lane_generation'), 0xffffffff)
            and integer(row.get('hook_id'), 127) and type(row.get('hook')) is str and row['hook'] in _ASYNC_HOOK_LABELS
            and type(row.get('edge')) is str and row['edge'] in ('entry', 'leave')
            and all(integer(row.get(key)) for key in keys) and row['sample_count'] > 0
            and row['sample_max_qpc'] <= row['sample_sum_qpc'] and row['sample_drops'] <= row['sample_count'])
        lane = by_lane.get(row['lane']) if valid else None
        tag = (row.get('lane'), row.get('lane_generation'), row.get('hook_id'), row.get('edge')) if type(row) is dict else None
        if not valid or not lane or row['lane_generation'] != lane['lane_generation'] or tag in seen:
            clean_timing['samples'].append(dict(available=False, reason='invalid_sample_row'))
            continue
        seen.add(tag)
        clean = dict(available=True, **{key: row[key] for key in ('lane', 'lane_generation', 'hook_id', 'hook', 'edge') + keys})
        n, ticks = row.get('sample_snapshot_count'), row.get('sample_snapshot_sum_qpc')
        if integer(n, row['sample_count']) and integer(ticks, row['sample_sum_qpc']) and (n or not ticks):
            clean.update(sample_snapshot_count=n, sample_snapshot_sum_qpc=ticks)
        clean.update(thread_id=lane['thread_id'], thread_birth=lane['thread_birth'])
        clean_timing['samples'].append(clean)
    # System calls use a separate xorshift stratum. Never substitute these
    # clock-instrumented observations for the ordinary callback budget draws.
    system = timing.get('system_reads')
    if (timing['enabled'] and data['queue_age_available'] and type(system) is dict
            and type(system.get('version')) is int and system['version'] in (1, 2)
            and (not block or system['version'] == 2)
            and system.get('selection') == ('xorshift_block_disjoint_1_in_64' if block else 'xorshift_disjoint_1_in_64')
            and type(system.get('samples')) is list and 0 < len(system['samples']) <= 16*128*2):
        rows, seen = [], set()
        for row in system['samples']:
            if not (type(row) is dict and integer(row.get('lane'), 15)
                    and integer(row.get('lane_generation'), 0xffffffff)
                    and integer(row.get('hook_id'), 127) and type(row.get('hook')) is str
                    and row['hook'] in _ASYNC_HOOK_LABELS and not row['hook'].startswith('hp.')
                    and row['hook'] not in ('Entity.SetHpInternal', 'Entity.SetHpInternalDirectly', 'Entity.OnAttributeDirty')
                    and type(row.get('edge')) is str and row['edge'] in ('entry', 'leave')
                    and integer(row.get('callback_count'), minimum=1)
                    and integer(row.get('read_count'))
                    and row['read_count'] <= row['callback_count'] * 65536
                    and integer(row.get('snapshot_qpc'))
                    and integer(row.get('read_qpc'), row['snapshot_qpc'])
                    and (row['read_count'] or not row['read_qpc'])):
                break
            query = {}
            if system['version'] == 2:
                if not (integer(row.get('query_count'), row['callback_count'])
                        and integer(row.get('query_pages'))
                        and 2*row['query_count'] <= row['query_pages'] <= 51*row['query_count']
                        and integer(row.get('query_accepted'), row['query_pages'])
                        and integer(row.get('query_qpc'), row['snapshot_qpc'] - row['read_qpc'])
                        and (row['query_count'] or not row['query_qpc'])):
                    break
                query = {k: row[k] for k in ('query_count', 'query_pages', 'query_accepted', 'query_qpc')}
            if row['read_count'] + query.get('query_count', 0) < row['callback_count']:
                break
            lane = by_lane.get(row['lane'])
            tag = row['lane'], row['hook_id'], row['edge']
            if not lane or lane['lane_generation'] != row['lane_generation'] or tag in seen:
                break
            seen.add(tag)
            rows.append(dict(thread_id=lane['thread_id'], thread_birth=lane['thread_birth'],
                **{k: row[k] for k in ('lane', 'lane_generation', 'hook_id', 'hook', 'edge',
                                      'callback_count', 'read_count', 'read_qpc', 'snapshot_qpc')}, **query))
        else:
            clean_timing['system_reads'] = dict(version=system['version'], selection=system['selection'], samples=rows)
    result['callback_timing'] = clean_timing
    return result
