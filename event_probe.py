"""Platform-specific writer assembly and shared event contracts."""
from enum import Enum
from dataclasses import dataclass
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from math import isfinite
import re
import struct
import time
from typing import Any, Protocol


class ObserverStatus(str, Enum):
    ATTACHING = 'attaching'
    READY = 'ready'
    INCOMPATIBLE = 'incompatible'
    STOPPED = 'stopped'
    FAILED = 'failed'


class ObserverPending(RuntimeError):
    """Endpoint ownership is still being verified. Keep the attempt retryable."""

    def __init__(self, code, message='暂时无法核实事件服务的归属。'):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AssembledProbeSource:
    """Host-owned source bytes and provenance, before transport."""
    source: str
    adapter_file: str
    runtime_file: str
    adapter_sha256: str
    runtime_sha256: str
    adapter_source_sha256: str
    runtime_source_sha256: str
    assembled_sha256: str
    context_file: str
    context_sha256: str
    context_source_sha256: str
    store_file: str
    store_sha256: str
    store_source_sha256: str
    assembly_version: int

    def audit(self):
        result = dict(assembly_version=self.assembly_version, adapter_file=self.adapter_file,
                      runtime_file=self.runtime_file, adapter_sha256=self.adapter_sha256,
                      runtime_sha256=self.runtime_sha256,
                      adapter_source_sha256=self.adapter_source_sha256,
                      runtime_source_sha256=self.runtime_source_sha256,
                      assembled_sha256=self.assembled_sha256, context_file=self.context_file,
                      context_sha256=self.context_sha256,
                      context_source_sha256=self.context_source_sha256,
                      store_file=self.store_file, store_sha256=self.store_sha256,
                      store_source_sha256=self.store_source_sha256)
        if self.assembly_version in (5, 6):
            result['settlement_writer'] = 'ledger'
        return result


def assemble_probe_source(platform, *, directory=None, read_file=None):
    """Pick the writer by platform before reading any module. Never try a second writer."""
    directory = Path(__file__).resolve().parent if directory is None else Path(directory)
    if platform in ('native_pc', 'mumu'):
        version, adapter_name = (6 if platform == 'mumu' else 5), 'event_probe_native_pc.js'
        store_name, runtime_name = 'event_probe_store.js', 'event_probe_runtime.js'
    elif platform == 'mumu_v7_archive':
        # Offline evidence only. Neither live observer can select this writer.
        if not (directory / 'mumu').is_dir():
            raise ValueError('missing isolated MuMu writer')
        version, adapter_name = 3, 'event_probe_android2791.js'
        store_name, runtime_name = 'mumu/event_probe_store.js', 'mumu/event_probe_runtime.js'
    else:
        raise ValueError('unsupported event probe source platform')
    adapter_path, runtime_path = directory / adapter_name, directory / runtime_name
    def read(path):
        raw = path.read_bytes() if read_file is None else read_file(path)
        if type(raw) is not bytes:
            raise TypeError('event probe source reader must return immutable bytes')
        return raw

    adapter_bytes, runtime_bytes = read(adapter_path), read(runtime_path)
    # Hash and compile the same single read, even if files change concurrently.
    normalize = lambda raw: raw.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
    adapter, runtime = normalize(adapter_bytes), normalize(runtime_bytes)
    if not adapter.startswith('// ArkDPS event probe adapter v1; loaded with event_probe_runtime.js.\n'):
        raise ValueError('unsupported event probe adapter source format')
    context_name = 'mumu/event_probe_autochess.js' if version == 3 else 'event_probe_autochess.js'
    context_bytes = read(directory / context_name)
    context = normalize(context_bytes)
    store_bytes = read(directory / store_name)
    store = normalize(store_bytes)
    source = '\n'.join((store, context, adapter, runtime))
    digest = lambda text: sha256(text.encode('utf-8')).hexdigest()
    return AssembledProbeSource(source, adapter_name, runtime_name,
                                sha256(adapter_bytes).hexdigest(), sha256(runtime_bytes).hexdigest(),
                                digest(adapter), digest(runtime), digest(source),
                                context_name, sha256(context_bytes).hexdigest(), digest(context),
                                store_name, sha256(store_bytes).hexdigest(), digest(store), version)


def native_pc_event_source(source, source_build):
    """Bind the submitted program to the event geometry of its verified PC build."""
    from native_pc.pc_runtime_layout import LEGACY_PC_LAYOUT, layout_for_build

    profile = layout_for_build(source_build)
    if profile is None:
        raise RuntimeError('PC 事件探针缺少已验证的客户端布局')
    layout = profile.event_layout()
    if layout == LEGACY_PC_LAYOUT.event_layout():
        return source
    return 'globalThis.arkdpsNativePcEventLayout = ' + json.dumps(layout, separators=(',', ':')) + ';\n' + source


class ReceiptAckOwner:
    """Only receipt-owning transports can retry a committed prefix after losing a reply."""


class ObserverReadRetry(RuntimeError):
    """An available probe needs another guarded read without advancing a cursor."""


def native_queue_reset_receipt(value):
    return (isinstance(value, dict) and set(value) == {'version', 'generation', 'sequence'}
            and type(value['version']) is int and value['version'] == 1
            and type(value['generation']) is int and 2 <= value['generation'] <= 2**53 - 1
            and type(value['sequence']) is int and 0 <= value['sequence'] <= 2**53 - 1)


def reset_probe_cursor(probe):
    """Begin a new observer stream lifetime, never a new battle mark.

    A delayed ACK from the previous script must not mutate these cursors.
    Battle resets keep the producer sequence and do not call this function.
    """
    probe._committed_sequence = probe._acknowledged_sequence = 0
    probe._ack_error = None
    probe._cursor_lifetime = object()


def probe_cursor_lifetime(probe):
    return getattr(probe, '_cursor_lifetime', None)


def check_cursor_lifetime(probe, lifetime, *, phase='acquisition'):
    actual = probe_cursor_lifetime(probe)
    if actual is not lifetime:
        # Failure-only metadata contains no token values or object addresses.
        if phase not in ('acquisition', 'pending_prefix', 'accepted_before_acquisition'):
            phase = 'acquisition'
        detail = dict(version=1, reason='cursor_lifetime_changed', phase=phase,
                      owner_matches=True, observer_present=probe is not None,
                      expected_present=lifetime is not None, actual_present=actual is not None)
        # The phase travels in cursor_failure; keep the classification key stable.
        error = StreamGap('event probe cursor lifetime changed during acquisition')
        error.cursor_failure = detail
        raise error


def cursor_reply_succeeded(reply):
    """Failure flags take precedence over echoed sequence or reset fields."""
    return (isinstance(reply, dict) and not reply.get('error') and not reply.get('retry')
            and not reply.get('stopped') and not reply.get('fatal')
            and 'native_request_error' not in reply)


def acknowledgement_matches(reply, sequence, *, exact_fields=False):
    """Interpret the common ACK value without weakening a transport envelope."""
    return (cursor_reply_succeeded(reply)
            and type(reply.get('acknowledged')) is int
            and reply['acknowledged'] == sequence
            and (not exact_fields or set(reply) == {'acknowledged'}))


def reject_message_constant(value):
    raise ValueError(f'non-JSON numeric constant {value}')


def finite_message_number(value):
    number = float(value)
    if not isfinite(number):
        raise ValueError('non-finite JSON number')
    return number


def unique_message_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate JSON field')
    return result


def commit_probe_prefix(probe, sequence, *, mismatch):
    """Consume once locally; retry cumulative ACKs on this same stream owner.

    This deliberately retains the observer's existing cursor attributes: the
    bounded-prefix reader and diagnostics inspect the actual committed cursor.
    Transport I/O, binding and locking remain with that observer.
    """
    if type(sequence) is not int or sequence < 0:
        raise ValueError('event acknowledgement sequence must be a nonnegative integer')
    probe._committed_sequence = max(sequence, probe._committed_sequence)
    if probe._committed_sequence <= probe._acknowledged_sequence:
        return True
    if probe._ack_error:
        return False
    lifetime = probe._cursor_lifetime
    committed = probe._committed_sequence
    try:
        reply = probe._request('ack', sequence=committed)
    except ObserverReadRetry:
        # The producer may have applied a request whose response was lost.
        return False
    except RuntimeError as exc:
        if probe._cursor_lifetime is lifetime:
            probe._ack_error = str(exc)
        return False
    if probe._cursor_lifetime is not lifetime:
        return False
    if not acknowledgement_matches(reply, committed):
        probe._ack_error = (reply.get('error') if isinstance(reply, dict) else None) or mismatch
        return False
    probe._acknowledged_sequence = committed
    return True


def check_round_start_range(probe, after):
    if after < max(probe._committed_sequence, probe._acknowledged_sequence):
        raise RuntimeError('round-start event range has already been committed')


def read_probe_range(probe, after, through):
    if probe._ack_error:
        raise RuntimeError(probe._ack_error)
    return probe._request('read', after=after, through=through)


class CallbackBusyMark(ObserverReadRetry):
    """A decoded live mark found an in-flight callback before it could commit."""


class PublicationPending(ObserverReadRetry):
    """The native sampling protocol returned an explicit unready publication."""


class TerminalReadRetry(ObserverReadRetry):
    """A decoded, available final source needs quiet/OnDestroy completion.

    Transport timeouts remain ordinary ObserverReadRetry and are not admitted
    to the bounded terminal-source retry loop.
    """


class StreamGap(ValueError):
    """The stream can no longer prove continuous event coverage."""


class BarrierBusy(StreamGap):
    """Valid producer marks surround a changing frame; retry without draining."""


class EventProbe(Protocol):
    contract: 'ProbeContract'
    status: Any
    error: str | None
    probe_modes: dict
    cleanup_errors: dict
    capture_pause_supported: bool
    capture_paused: bool

    def start(self): ...
    def mark(self) -> dict: ...
    def read_terminal_mark(self) -> dict: ...
    def read_through(self, sequence: int) -> dict: ...
    def commit_events(self, sequence: int) -> bool | None: ...
    def set_capture_paused(self, paused: bool, revision: int) -> dict: ...
    def stop(self): ...


def request_capture_pause(observer, paused, revision):
    """Confirm control independently of battle marks; never advance an ACK."""
    if type(paused) is not bool or type(revision) is not int or not 1 <= revision <= 2147483647:
        raise ValueError('invalid capture pause request')
    if not observer.capture_pause_supported:
        raise RuntimeError('当前事件组件不支持临时暂停，请更新后重启游戏')
    result = observer._request('capture_control', paused=paused, revision=revision)
    if not isinstance(result, dict) or result.get('error') or result.get('stopped'):
        raise RuntimeError((result.get('error') if isinstance(result, dict) else None)
                           or '事件暂停控制未确认')
    if (type(result.get('capture_pause_version')) is not int or result['capture_pause_version'] != 1
            or type(result.get('revision')) is not int or result['revision'] != revision
            or type(result.get('paused')) is not bool
            or type(result.get('capture_generation')) is not int or result['capture_generation'] < 0
            or type(result.get('sequence')) is not int or result['sequence'] < 0
            or type(result.get('epoch')) is not int or result['epoch'] < 0
            or any(result[key] > 9007199254740991 for key in ('sequence', 'epoch', 'capture_generation'))
            or type(result.get('retry')) is not bool):
        raise RuntimeError('事件暂停控制回复不匹配')
    if result['retry']:
        raise ObserverReadRetry('事件回调正在结束，等待暂停控制确认')
    previous_revision = getattr(observer, '_capture_control_revision', 0)
    previous_generation = getattr(observer, '_capture_control_generation', 0)
    if (result['paused'] is not paused or revision < previous_revision
            or result['capture_generation'] < previous_generation
            or (paused is not observer.capture_paused and result['capture_generation'] <= previous_generation)
            or (paused and (type(result.get('active')) is not int or result['active'] != 0
                            or result.get('active_hooks') != []))
            or ('native_paused' in result and result['native_paused'] is not paused)
            or (paused and 'native_quiet' in result and result['native_quiet'] is not True)):
        raise RuntimeError('事件采集尚未达到请求的暂停状态')
    observer.capture_paused = paused
    observer._capture_control_revision = revision
    observer._capture_control_generation = result['capture_generation']
    return result


def _replace_legacy_hp(payload, hp):
    old = payload.get('amount')
    payload['amount'] = hp
    if type(old) in (int, float) and isfinite(old) and abs(old - hp) <= 1e-7:
        return
    # C1-C7 only. A changed amount invalidates the old HP interval.
    payload['settlement_complete'] = False
    for key in ('real_delta', 'hp_before', 'hp_after', 'killed', 'settled_after_nested_kill'):
        payload.pop(key, None)


def event_processing_payload(record, *, atomic_hp=None, capability=None):
    """Remove transport evidence while retaining the untouched replay record.

    Native AutoChess scope is checked by the acquisition/attribution boundary;
    it is not a Statistics event argument and cannot supply an event amount.
    """
    payload = dict(record)
    proof = payload.pop('proof', None)
    if isinstance(proof, dict) and 'atomic_hp_pending' in proof:
        if not isinstance(atomic_hp, dict) or record.get('sequence') not in atomic_hp:
            raise StreamGap('atomic HP hit has no validated canonical root receipt')
        hp = atomic_hp[record['sequence']]
        if hp is not None:
            if type(hp) not in (int, float) or not isfinite(hp) or hp < 0:
                raise StreamGap('invalid resolved atomic HP component')
            # C8 is an original registration only. Its zero placeholder must
            # never double as the payment or as an indication of known HP.
            if capability != 8:
                _replace_legacy_hp(payload, hp)
    payload.pop('native_autochess_scope', None)
    payload.pop('enemy_birth_proof', None)
    payload.pop('elemental_bar_birth', None)
    if payload.get('kind') in ('skill_start', 'skill_end'):
        if isinstance(proof, dict) and isinstance(proof.get('method'), str):
            payload['skill_method'] = proof['method']
    # Old dev journals put diagnostics on the event body. Keep their raw
    # replay record, but never forward diagnostics to the statistics API.
    payload.pop('atomic_settlement', None)
    payload.pop('hp_evidence', None)
    payload.pop('damage_components', None)
    if payload.get('kind') == 'elemental_bar':
        marker = proof.get('native_enemy_bar_birth') if isinstance(proof, dict) else None
        if (isinstance(marker, dict) and marker.keys() == {'version', 'sequence_after_born', 'epoch_after_born', 'modifier_enter_epoch'}
                and type(marker['version']) is int and marker['version'] == 1
                and all(type(marker[k]) is int and 0 <= marker[k] <= 9007199254740991
                        for k in ('sequence_after_born', 'epoch_after_born', 'modifier_enter_epoch'))
                and marker['modifier_enter_epoch'] > marker['epoch_after_born']
                and type(record.get('sequence')) is int and marker['sequence_after_born'] < record['sequence']):
            payload['elemental_bar_birth'] = dict(marker)
    if payload.get('kind') == 'enemy_enter':
        payload['enemy_birth_proof'] = validated_enemy_birth_proof(record)
    return payload


def validated_enemy_birth_proof(record):
    """Optional original Born boundary; never manufacture one from admission."""
    raw = record.get('proof')
    birth = raw.get('native_enemy_birth') if isinstance(raw, dict) else None
    if not isinstance(birth, dict):
        return None
    if (type(record.get('frame')) is not int or not 0 <= record['frame'] <= 0xffffffff
            or type(record.get('sequence')) is not int or not 0 < record['sequence'] <= 9007199254740991
            or type(record.get('game_time')) not in (int, float) or not 0 <= record['game_time'] <= 2147483648):
        return None
    required = {'version', 'source_method', 'target', 'target_uid', 'target_instance', 'frame',
                'game_time', 'fixed', 'sequence_before_born', 'sequence_after_born', 'epoch_after_born'}
    if birth.keys() not in (required, required | {'native_autochess_scope'}):
        return None
    if (type(birth['version']) is not int or birth['version'] != 1 or birth['source_method'] != 'BObject.Born'
            or not isinstance(birth['target'], str) or not birth['target'].startswith('enemy_')
            or birth['target'] != record.get('target') or birth['target_uid'] != record.get('target_instance')
            or not isinstance(birth['target_uid'], str) or not re.fullmatch(r'[1-9][0-9]{0,9}', birth['target_uid'])
            or int(birth['target_uid']) > 0xffffffff
            or not isinstance(birth['target_instance'], str)
            or not re.fullmatch(r'0x[1-9a-f][0-9a-f]{0,15}', birth['target_instance'])
            or not 0x10000 <= int(birth['target_instance'], 16) <= 0x7fffffffffff
            or int(birth['target_instance'], 16) % 8
            or type(birth['frame']) is not int or not 0 <= birth['frame'] <= record.get('frame', -1)
            or type(birth['game_time']) not in (int, float) or not 0 <= birth['game_time'] <= record.get('game_time', -1)
            or not isinstance(birth['fixed'], str) or not re.fullmatch(r'0|[1-9][0-9]{0,18}', birth['fixed'])
            or int(birth['fixed']) > (1 << 63) - 1 or int(birth['fixed']) / 4294967296 != birth['game_time']
            or birth['frame'] == record['frame'] and birth['game_time'] != record['game_time']
            or type(birth['sequence_before_born']) is not int
            or type(birth['sequence_after_born']) is not int or type(birth['epoch_after_born']) is not int
            or not 0 <= birth['epoch_after_born'] <= 9007199254740991
            or not 0 <= birth['sequence_before_born'] <= birth['sequence_after_born'] < record.get('sequence', -1)):
        return None
    opening, closing = birth.get('native_autochess_scope'), record.get('native_autochess_scope')
    if ('native_autochess_scope' in birth) != ('native_autochess_scope' in record):
        return None
    if opening is not None or closing is not None:
        if (not isinstance(opening, dict) or not isinstance(closing, dict)
                or type(opening.get('protocol_version')) is not int or opening['protocol_version'] != 1
                or type(closing.get('protocol_version')) is not int or closing['protocol_version'] != 1
                or not isinstance(opening.get('scope_key'), str) or not opening['scope_key']
                or type(opening.get('phase')) is not int or opening['phase'] not in (4, 5, 6)
                or type(opening.get('round')) is not int or opening['round'] < 0
                or opening.get('collection_mode') not in ('all', 'local')
                or opening.get('status') != 'available' or opening.get('verified_same_frame') is not True
                or opening.get('frame') != birth['frame'] or opening.get('game_time') != birth['game_time']
                or closing.get('status') != 'available' or closing.get('verified_same_frame') is not True
                or any(opening.get(key) != closing.get(key) for key in ('scope_key', 'phase', 'round', 'collection_mode'))):
            return None
    return {**{key: birth[key] for key in required}, 'entry_sequence': record['sequence']}


def _autochess_scope_key(payload):
    """Check the root part against the mark already bound to the native sample."""
    if not isinstance(payload, dict):
        return None
    raw = payload.get('native_autochess_context')
    roots = payload.get('native_identity')
    if not isinstance(raw, dict) or not isinstance(roots, dict):
        return None
    try:
        values = []
        for name in ('controller', 'native', 'logger', 'stats', 'level'):
            value = roots[name]
            if not isinstance(value, str) or not re.fullmatch(r'0x[0-9a-fA-F]{1,16}', value):
                return None
            number = int(value, 16)
            if not 0x10000 <= number <= 0x7FFFFFFFFFFF or number % 8:
                return None
            values.append(hex(number))
        prefix = ':'.join(values) + ':autochess:'
        key = raw.get('scope_key')
        if not isinstance(key, str) or not key.startswith(prefix):
            return None
        epoch = key[len(prefix):]
        if not re.fullmatch(r'0|[1-9][0-9]{0,15}', epoch) or int(epoch) > 9007199254740991:
            return None
        return key
    except (KeyError, TypeError, ValueError):
        return None


def native_identity_sampling_mark(observer, mark):
    """Require a host-admitted capability and a bound opening mark."""
    if (getattr(observer, 'native_autochess_identity_sampling', False) is not True
            or not isinstance(mark, dict) or _autochess_scope_key(mark) is None):
        return None
    try:
        if not isinstance(contract_for(observer), NativePcProbeContract):
            return None
    except StreamGap:
        return None
    context = mark['native_autochess_context']
    if (type(context.get('protocol_version')) is int and context['protocol_version'] == 1
            and context.get('status') == 'available' and context.get('verified_same_frame') is True
            and context.get('phase') in (4, 5, 6)
            and context.get('frame') == mark.get('frame') and context.get('game_time') == mark.get('game_time')):
        return mark
    return None


def _android_autochess_scope_key(sample, payload):
    """Bind the producer's Android roots to the collector's guarded snapshot."""
    scope = _autochess_scope_key(payload)
    metadata = sample.get('battle_metadata') or {}
    if scope is None or payload.get('native_stage_id') != metadata.get('stage_id'):
        return None
    context = payload['native_autochess_context']
    fixed = payload.get('native_fixed_time')
    if (not isinstance(fixed, str) or not fixed.isascii() or not fixed.isdecimal()
            or len(fixed) > 20 or int(fixed) > 0x7FFFFFFFFFFFFFFF
            or type(payload.get('native_frame')) is not int or payload['native_frame'] < 0
            or payload['native_frame'] != context.get('frame')
            or int(fixed) / (1 << 32) != context.get('game_time')):
        return None
    try:
        controller, native = sample['battle_identity']
        session = sample.get('native_session', sample.get('session'))
        pid, session_controller, stats, level = map(int, session.rsplit(':', 4)[-4:])
        roots = payload['native_identity']
        if (pid > 0 and type(payload.get('native_process_pid')) is int
                and payload['native_process_pid'] == pid and session_controller == controller and
                all(type(expected) is int and expected > 0 and int(roots[key], 16) == expected
                    for key, expected in (('controller', controller), ('native', native),
                                          ('logger', sample.get('observer_logger')),
                                          ('stats', stats), ('level', level)))):
            return scope
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return None


def android_autochess_mark_context(sample, mark):
    """Normalize a mark at its own clock against the Android collector roots."""
    from autochess_context import normalize_native_autochess

    if not isinstance(mark, dict) or mark.get('retry'):
        return None
    scope = _android_autochess_scope_key(sample, mark)
    if scope is None:
        return None
    context = normalize_native_autochess(mark.get('native_autochess_context'),
                expected_frame=mark.get('frame'), expected_game_time=mark.get('game_time'),
                expected_scope_key=scope)
    if context.get('status') in ('available', 'partial') and context.get('match_key'):
        return context
    return None


def _native_pc_mark_binding_valid(sample, mark):
    """Parse only same-read PC binding facts; do not reinterpret a game window."""
    witness = sample.get('native_window_guard')
    metadata = sample.get('battle_metadata') or {}
    anchor = sample.get('autochess_snapshot_anchor', sample)
    names = ('controller', 'native', 'logger', 'stats', 'level')
    try:
        if (not isinstance(witness, dict) or type(witness.get('version')) is not int or witness['version'] != 1
                or witness.get('source') != 'native_pc_guarded_read'
                or not NativePcBinding._same(witness['before'], witness['after'])):
            return None
        birth = witness['process_instance_before']
        if (not isinstance(birth, list) or len(birth) != 2
                or any(type(value) is not int or value <= 0 for value in birth)
                or not NativePcBinding._same(witness['process_instance_after'], birth)):
            return None
        stamp = witness['before']
        roots = stamp['native_identity']
        if (not isinstance(roots, dict) or set(roots) != set(names)
                or any(not isinstance(roots[key], str) or re.fullmatch(r'0x[0-9a-fA-F]{1,16}', roots[key]) is None
                       or not 0x10000 <= int(roots[key], 16) <= 0x7FFFFFFFFFFF or int(roots[key], 16) % 8
                       for key in names)):
            return None
        serial, fixed = witness['battle_serial'], stamp['native_fixed_time']
        if (type(serial) is not int or not 0 < serial <= 9007199254740991
                or type(stamp['frame']) is not int or stamp['frame'] < 0
                or not isinstance(fixed, str) or re.fullmatch(r'[0-9]{1,20}', fixed) is None
                or int(fixed) > 0x7FFFFFFFFFFFFFFF or type(anchor.get('game_time')) not in (int, float)
                or not isfinite(anchor['game_time']) or not 0 <= anchor['game_time'] <= 864000
                or stamp['frame'] != anchor.get('frame') or int(fixed) / (1 << 32) != anchor['game_time']):
            return None
        digest = sha256(struct.pack('<6Q', *[int(roots[key], 16) for key in names], serial)).hexdigest()
        session = f'{birth[0]}:{birth[1]}:{digest}'
        if (sample.get('native_session', sample.get('session')) != session
                or tuple(sample.get('battle_identity', ())) != (digest,)
                or not isinstance(metadata.get('source_build'), str) or not metadata['source_build']
                or witness['source_build'] != metadata['source_build']
                or stamp['stage_id'] != metadata.get('stage_id')
                or mark.get('native_session') != session or mark.get('source_build') != metadata['source_build']
                or mark.get('native_identity') != roots or mark.get('native_stage_id') != stamp['stage_id']
                or type(mark.get('native_process_pid')) is not int or mark['native_process_pid'] != birth[0]
                or type(mark.get('native_generation')) is not int or not 0 <= mark['native_generation'] <= 9007199254740991
                or mark.get('active_hooks') != []):
            return None
        if ('native_process_created_filetime' in mark
                and (type(mark['native_process_created_filetime']) is not int
                     or mark['native_process_created_filetime'] != birth[1])):
            return None
        raw_time = mark.get('native_fixed_time')
        if (type(mark.get('native_frame')) is not int or mark['native_frame'] != mark.get('frame')
                or not isinstance(raw_time, str) or re.fullmatch(r'[0-9]{1,20}', raw_time) is None
                or int(raw_time) > 0x7FFFFFFFFFFFFFFF or type(mark.get('game_time')) not in (int, float)
                or not isfinite(mark['game_time']) or int(raw_time) / (1 << 32) != mark['game_time']):
            return None
        return True
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _native_pc_autochess_scope_key(sample, mark):
    return _autochess_scope_key(mark) if _native_pc_mark_binding_valid(sample, mark) else None


def autochess_event_mark_context(sample, mark):
    """Normalize a raw platform binding at its own clock, without changing it."""
    from autochess_context import normalize_native_autochess
    if not isinstance(mark, dict) or mark.get('retry') or mark.get('error') or mark.get('fatal') or mark.get('stopped'):
        return None
    platform = (sample.get('battle_metadata') or {}).get('platform')
    if platform == 'android':
        return android_autochess_mark_context(sample, mark)
    if platform != 'native_pc':
        return None
    scope = _native_pc_autochess_scope_key(sample, mark)
    if scope is None:
        return None
    context = normalize_native_autochess(mark.get('native_autochess_context'),
        expected_frame=mark.get('frame'), expected_game_time=mark.get('game_time'), expected_scope_key=scope)
    if context.get('status') in ('available', 'partial'):
        return context
    return None


def annotate_barrier_busy(error, stage, *, sample=None, before=None, after=None, anchor=None, cursor=None):
    """Attach bounded already-read diagnostics; this never reads an observer."""
    if not isinstance(error, BarrierBusy):
        return error
    def point(value):
        if not isinstance(value, dict):
            return None
        result = {}
        for key in ('frame', 'native_frame', 'native_fixed_time', 'sequence', 'epoch',
                    'native_generation', 'damage_settlement_scope'):
            item = value.get(key)
            if (key == 'native_fixed_time' and type(item) is str and item.isascii()
                    and item.isdecimal() and 1 <= len(item) <= 20):
                item = int(item)
            if type(item) is int and 0 <= item <= (1 << 64) - 1:
                result[key] = item
        item = value.get('game_time')
        if type(item) in (int, float) and isfinite(item) and 0 <= item <= 864000:
            result['game_time'] = item
        context = value.get('native_autochess_context') or value.get('autochess_context') or {}
        identity = context.get('identity') or {} if isinstance(context, dict) else {}
        if not isinstance(identity, dict):
            identity = {}
        for key in ('phase', 'round', 'collection_mode'):
            item = context.get(key, identity.get(key)) if isinstance(context, dict) else None
            if key == 'collection_mode':
                if item in ('local', 'all'):
                    result[key] = item
            elif type(item) is int and 0 <= item <= (1 << 64) - 1:
                result[key] = item
        return result
    context = dict(getattr(error, 'window_failure', {}))
    context['stage'] = stage[:64]
    context['stages'] = [*context.get('stages', ()), stage[:64]][-6:]
    for key, value in (('before', before), ('snapshot', sample), ('anchor', anchor), ('after', after)):
        bounded = point(value)
        if bounded is not None:
            context[key] = bounded
    if isinstance(sample, dict):
        guard = sample.get('guard')
        if isinstance(guard, dict):
            context['guard'] = {k: guard[k] for k in ('start', 'end', 'complete')
                                if type(guard.get(k)) in (int, bool)}
        raw = sample.get('native_window_guard')
        if isinstance(raw, dict):
            context['guard'] = {k: v for k, v in dict(version=raw.get('version'),
                before=point(raw.get('before')), after=point(raw.get('after'))).items() if v is not None}
    if type(cursor) is int and 0 <= cursor <= (1 << 64) - 1:
        context['cursor'] = cursor
    error.window_failure = context
    return error


def barrier_failure_context(error):
    """Find only a typed busy diagnostic in the bounded causal chain."""
    seen = set()
    while error is not None and id(error) not in seen and len(seen) < 16:
        seen.add(id(error))
        if isinstance(error, BarrierBusy) and isinstance(getattr(error, 'window_failure', None), dict):
            return deepcopy(error.window_failure)
        error = error.__cause__
    return None


_STREAM_GAP_REASONS = {
    'PC 实时账本缺少 C8 版本声明，已拒绝本次采样。': 'pc_ledger_version',
    'pending scope transaction cannot reinitialize an established generation': 'pending_reinitialize',
    'conflicting pending scope handoff transactions': 'pending_conflict',
    'pending scope anchor does not match the accepted source cursor': 'pending_cursor_binding',
    'pending scope release changed its source/generation': 'pending_source_binding',
    'pending scope release clock or cursor regressed': 'pending_clock_regression',
    'pending scope prefix exceeds byte budget': 'pending_byte_budget',
    'incomplete pending scope prefix reply': 'pending_prefix_incomplete',
    'pending scope prefix cursor is outside its budget': 'pending_cursor_budget',
    'pending scope release changed its scope/accounts': 'pending_scope_binding',
    'observer cursor lifetime changed': 'cursor_lifetime',
    'event probe must support commit acknowledgements': 'ack_capability',
    'event sequence gap': 'event_sequence_gap',
    'AutoChess event mark has an invalid native source binding': 'event_source_binding',
    'AutoChess producer mark failed or stopped': 'event_mark_unavailable',
    'AutoChess event mark contains an invalid available scope': 'event_scope_binding',
    'event observation barrier was altered': 'event_barrier_changed',
    'pending empty scope handoff changed its process/match/accounts': 'pending_handoff_binding',
    'pending empty scope handoff has an unread tail or nonquiet source': 'pending_handoff_tail',
    'pending empty reset lacks a strict source-generation fence': 'pending_reset_fence',
    'invalid retained partial scope prefix': 'partial_prefix_shape',
    'invalid retained partial prefix range': 'partial_prefix_cursor',
    'retained partial prefix does not start at the accepted cursor': 'partial_prefix_cursor',
    'retained partial prefix changed its independent window': 'partial_prefix_window',
    'retained partial prefix requires its platform AutoChess replay contract': 'partial_prefix_contract',
    'invalid retained partial prefix page range': 'partial_prefix_page',
    'incomplete retained partial prefix': 'partial_prefix_incomplete',
    'retained partial prefix does not reach its watermark': 'partial_prefix_incomplete',
    'retained partial prefix page changed source or scope': 'partial_prefix_binding',
    'retained partial event has a different sequence/scope/clock': 'partial_prefix_event',
    'retained partial drain differs from its raw pages': 'partial_prefix_drain',
    'invalid retained combat successor tail': 'successor_tail',
    'invalid retained reset combat tail': 'reset_tail',
    'combat successor tail changed its accepted owner': 'successor_tail',
    'combat successor tail has no accepted owner': 'successor_tail',
    'combat successor tail has no verified bounded read': 'successor_tail',
    'retained partial prefix exceeds page budget': 'partial_prefix_budget',
    'retained partial prefix exceeds byte budget': 'partial_prefix_budget',
    'invalid retained partial prefix JSON': 'partial_prefix_shape',
    'invalid retained partial prefix reply': 'partial_prefix_shape',
    'retained partial prefix page is unavailable': 'partial_prefix_unavailable',
    'invalid retained partial prefix previous owner': 'partial_prefix_owner',
    # Long-tail messages that used to surface as 'unclassified'. Each is a
    # distinct rejection site worth telling apart in the field; none of them
    # carries source identities or event payloads.
    'invalid AutoChess read scope or account table': 'event_scope_accounts',
    'invalid AutoChess read clock or roots': 'event_scope_clock',
    'pending scope read requires a raw native frame': 'pending_raw_frame',
    'invalid pending scope anchor shape': 'pending_anchor_shape',
    'invalid pending scope successor shape': 'pending_successor_shape',
    'invalid pending scope successor raw sample': 'pending_successor_sample',
    'invalid pending scope transaction': 'pending_transaction',
    'invalid pending scope transaction JSON': 'pending_transaction_json',
    'invalid pending scope raw JSON': 'pending_json',
    'invalid positive-time empty scope witness': 'pending_empty_witness',
    'pending scope anchor consumer fields disagree with raw source': 'pending_anchor_source',
    'pending scope baseline source/accounts changed': 'pending_baseline_changed',
    'pending scope successor disagrees with its independent raw window': 'pending_successor_window',
    'pending scope prefix page range is invalid': 'pending_page_range',
    'pending scope prefix page is unavailable or busy': 'pending_page_unavailable',
    'pending scope prefix page changed source/scope/accounts': 'pending_page_binding',
    'pending scope page epoch regressed or lacks callback entry': 'pending_page_epoch',
    'pending scope prefix does not reach release watermark': 'pending_release_incomplete',
    'pending scope prefix exceeds page budget': 'pending_page_budget',
    'pending scope recorded transaction exceeds byte budget': 'pending_recorded_budget',
    'pending scope published drain differs from its raw pages': 'pending_drain_differs',
    'pending scope release drain is unavailable': 'pending_release_unavailable',
    'pending scope release drain has an invalid callback epoch': 'pending_release_epoch',
    'pending scope release drain changed its source/scope': 'pending_release_changed',
    'pending scope release lacks an event-only sample': 'pending_release_sample',
    'pending scope event has a different sequence/scope/capture clock': 'pending_event_identity',
    'incomplete pending scope event prefix': 'pending_prefix_incomplete',
    'atomic HP hit has no validated canonical root receipt': 'atomic_hp_missing_commit',
    'invalid resolved atomic HP component': 'atomic_hp_component',
    'atomic HP capability changed within a capture': 'atomic_hp_capability',
    'atomic HP requires a complete declared bounded window': 'atomic_hp_window',
    'invalid bounded atomic HP publication range': 'atomic_page_range',
    'bounded atomic HP publication page changed its source or range': 'atomic_page_binding',
    'bounded atomic HP publication page changed its watermark or quality': 'atomic_page_quality',
    'bounded atomic HP publication page is not contiguous': 'atomic_page_sequence',
    'bounded atomic HP publication exceeds the prefix byte budget': 'atomic_page_bytes',
    'bounded atomic HP publication exceeds the page limit': 'atomic_page_limit',
    'invalid AutoChess round-start drain capability': 'round_start_capability',
    'terminal tail changed its atomic HP capability': 'atomic_terminal_capability',
    'terminal tail atomic HP declaration belongs to an unverified process birth': 'atomic_terminal_process',
    'terminal tail atomic HP declaration has no matching final fence': 'atomic_terminal_fence',
    'fresh terminal counter tail changed its independently bound endpoint': 'atomic_terminal_endpoint',
    'event batch clock is out of order': 'bounded_batch_clock',
    'invalid bounded event batch': 'bounded_batch_shape',
    'invalid bounded event record': 'bounded_record_shape',
    'event record does not match the bounded watermark': 'bounded_record_watermark',
    'event batch is out of order or has a conflicting replay': 'bounded_batch_order',
    'event replay conflicts with the accepted record': 'bounded_replay_conflict',
    'event sequence does not reach the bounded watermark': 'bounded_watermark_short',
    'unsupported event probe quality contract': 'quality_contract',
    'missing native PC battle or build identity': 'native_identity_missing',
    'observer data belongs to a different or unverified native PC battle or build': 'native_binding_mismatch',
    'cooperative PC event data belongs to a different or unverified stage': 'native_stage_mismatch',
    'missing bound MuMu AutoChess identity': 'android_identity_missing',
    'MuMu 原生采集缺少 Android 身份': 'android_identity_missing',
    'MuMu 原生事件与独立读取的战局、构建或时钟不匹配': 'android_binding_mismatch',
    'MuMu 采集进程或客户端版本未通过校验': 'android_build_mismatch',
    'MuMu 采集进程、关卡或战局对象不完整': 'android_identity_missing',
    'MuMu 原生事件世代的进程、关卡或对象已变化': 'android_generation_changed',
    'MuMu 终局凭据与已确认的采样不匹配': 'android_terminal_mismatch',
    'MuMu 回复不属于当前事件队列世代': 'android_queue_generation',
    'MuMu 原生队列恢复缺少世代身份': 'android_queue_generation',
    'MuMu 事件窗口早于当前可读前缀': 'android_window_floor',
    '队列恢复回执与当前游标不一致': 'queue_reset_mismatch',
    '事件分页缺少发布凭证': 'publication_missing',
    '事件分页改变了发布身份或事件范围': 'publication_range_mismatch',
    '单条事件或发布元数据超过回复上限': 'publication_size_limit',
    '事件分页改变了发布凭证': 'publication_changed',
    '事件分页改变了开场边界': 'publication_origin_changed',
    '事件分页改变了战局归属': 'publication_owner_changed',
    '采样重试返回了不同的请求身份': 'sampling_request_changed',
    'unregistered host event probe contract': 'contract_unregistered',
    'unsupported event probe contract': 'contract_unsupported',
    'native PC probe contract cannot weaken verified proof': 'contract_weakened',
    'event probe cursor lifetime changed during acquisition': 'cursor_lifetime',
    'invalid native battle-start producer fence': 'battle_start_fence',
    'missing native battle-start acknowledgement': 'battle_start_ack',
    'incomplete native battle-start prefix': 'battle_start_incomplete',
    'native battle-start prefix has a different scope, sequence or clock': 'battle_start_identity',
    'ordinary native prefix contains a conflicting AutoChess scope': 'battle_start_scope_conflict',
    'native battle-start event transport binding changed': 'battle_start_binding',
    'native battle-start event raw frame changed': 'battle_start_frame',
    'native battle-start event raw clock changed': 'battle_start_clock',
    'invalid AutoChess round-start producer fence': 'round_start_fence',
    'AutoChess round start lacks the current independently bound battle': 'round_start_binding',
    'AutoChess round-start scope or account table changed': 'round_start_scope',
    'incomplete AutoChess round-start event prefix': 'round_start_incomplete',
    'nonconsecutive AutoChess round-start event prefix': 'round_start_sequence',
    'AutoChess round-start event has a different scope or clock': 'round_start_identity',
    'invalid AutoChess round-start quality declaration': 'round_start_quality',
    'invalid AutoChess round-start source quality': 'round_start_source_quality',
    'invalid settlement failure sample': 'settlement_sample',
    'invalid settlement failure sample scope': 'settlement_sample_scope',
    'invalid settlement failure sample scope proof': 'settlement_sample_proof',
    'invalid settlement failure samples declaration': 'settlement_samples',
}
_STREAM_GAP_FRAMES = {
    'battle_lifecycle': frozenset(('poll', '_acquire', 'acquire', '_consume', 'consume',
        '_acknowledge_observation', 'settle_event_ack', '_read_pair', '_read_marked_snapshot',
        '_guarded_events', '_pending_scope_drain', '_events', '_drain', '_event_barrier',
        '_event_barrier_checked', '_verified_pending_empty_handoff', '_source_attribution')),
    'event_probe': frozenset(('contract_for', 'validate_binding', 'validate_batch', 'ack_scope',
        'validate_ack_mark', 'verified_pending_scope_start', '_verified_pending_scope_anchor',
        'pending_scope_anchor', 'pending_scope_successor', '_verified_autochess_event_window',
        'verified_autochess_event_window', 'bind_native_autochess_pair', 'check_cursor_lifetime',
        'verified_partial_scope_prefix', 'verified_scope_successor_tail', 'verified_scope_reset_tail_origin',
        'read_atomic_publication_pages', 'event_processing_payload', 'verified_autochess_round_start',
        'fresh_terminal_counter_tail', '_terminal_atomic_hp_declaration', 'terminal_tail_ingest_mark',
        '_retained_partial_scope_owner', '_retained_scope_split', '_retained_event_identity')),
    'event_capture': frozenset(('read_pending_scope_prefix', 'acknowledge_event_batch',
        'read_event_batch', 'ingest', 'baseline', '_read_long_round_start_prefix', 'read_partial_scope_prefix')),
    'event_stream': frozenset(('baseline_barrier', 'ingest', 'consume')),
    'mumu.binding': frozenset(('_identity', '_propose', '_verified_birth')),
    'event_observer': frozenset(('_raw_request', 'read_event_window')),
    'native_publication': frozenset(('_read_wire_range', '_request', 'verify_page', 'bind')),
}

_PENDING_HANDOFF_FENCES = frozenset(('none', 'anchor_after', 'latest_after', 'successor_before', 'successor_after'))
_PENDING_HANDOFF_CONDITIONS = frozenset((
    'unknown', 'old_scene_missing', 'new_scene_missing', 'match_changed', 'collection_changed', 'scope_unchanged',
    'sequence_type', 'sequence_changed', 'epoch_type', 'epoch_changed', 'active_type', 'active_nonzero',
    'active_hooks', 'stopped', 'error', 'retry', 'terminal', 'native_state_type', 'native_state',
    'quiet_boundary', 'deferred_callbacks', 'frame_changed', 'game_time_changed', 'native_generation_type',
    'reset_anchor_epoch', 'reset_generation_type', 'reset_generation_changed', 'reset_identity_changed', 'reset_pid_changed',
    'enemy_damage_unknown', 'damage_unknown', 'unlocalized_unknown', 'source_issues',
    'successor_round', 'session_changed', 'battle_identity_changed', 'frame_not_advanced', 'time_not_advanced',
    'source_generation_changed', 'source_identity_changed', 'settlement_scope_type', 'settlement_scope_changed', 'boundary_quality'))
_PENDING_HANDOFF_INTS = ('sequence', 'epoch', 'frame', 'native_generation', 'active', 'active_hook_count',
                         'native_battle_state', 'source_issues_count')
_PENDING_HANDOFF_BOOLS = ('stopped', 'has_error', 'retry', 'terminal', 'quiet_boundary_present',
    'deferred_callbacks_present', 'enemy_damage_unknown', 'damage_unknown', 'unlocalized_unknown')


def sanitize_pending_handoff_failure(value):
    """A fixed four-point numeric/flag summary, never source identities or text."""
    if (type(value) is not dict or set(value) != {'version', 'condition', 'fence', 'points'}
            or type(value.get('version')) is not int or value['version'] != 1
            or type(value.get('condition')) is not str or value['condition'] not in _PENDING_HANDOFF_CONDITIONS
            or type(value.get('fence')) is not str or value['fence'] not in _PENDING_HANDOFF_FENCES
            or type(value.get('points')) is not dict
            or set(value['points']) != _PENDING_HANDOFF_FENCES - {'none'}):
        return None
    points = {}
    for name, point in value['points'].items():
        if (type(point) is not dict or set(point) != set(_PENDING_HANDOFF_INTS + _PENDING_HANDOFF_BOOLS)
                or any(point[key] is not None and (type(point[key]) is not int
                    or not 0 <= point[key] <= 2**64-1) for key in _PENDING_HANDOFF_INTS)
                or any(point[key] is not None and type(point[key]) is not bool for key in _PENDING_HANDOFF_BOOLS)):
            return None
        points[name] = dict(point)
    return dict(version=1, condition=value['condition'], fence=value['fence'], points=points)


def annotate_pending_handoff_failure(error, condition, fence, anchor, latest, successor):
    """Failure-only reads of already-owned dictionaries; unknown stays null."""
    if not isinstance(error, StreamGap) or isinstance(error, BarrierBusy):
        return error
    def point(raw):
        present = type(raw) is dict
        raw = raw if type(raw) is dict else {}
        def integer(key):
            value = raw.get(key)
            return value if type(value) is int and 0 <= value <= 2**64-1 else None
        def boolean(key):
            value = raw.get(key)
            return value if type(value) is bool else None
        hooks, issues = raw.get('active_hooks'), raw.get('damage_settlement_source_issues')
        return dict(**{key: integer(key) for key in _PENDING_HANDOFF_INTS if key not in ('active_hook_count', 'source_issues_count')},
            active_hook_count=len(hooks) if type(hooks) is list else None,
            source_issues_count=len(issues) if type(issues) is list else None,
            stopped=boolean('stopped'), has_error=raw['error'] is not None if 'error' in raw else None,
            retry=boolean('retry'), terminal=raw['terminal_boundary'] is not None if 'terminal_boundary' in raw else None,
            quiet_boundary_present='native_quiet_boundary_version' in raw if present else None,
            deferred_callbacks_present='native_deferred_callbacks' in raw if present else None,
            enemy_damage_unknown=boolean('enemy_damage_unknown'), damage_unknown=boolean('damage_unknown'),
            unlocalized_unknown=boolean('damage_settlement_unlocalized_unknown'))
    def edge(raw, key):
        return raw.get(key) if type(raw) is dict else None
    detail = dict(version=1, condition=condition, fence=fence, points=dict(
        anchor_after=point(edge(anchor, 'after')), latest_after=point(edge(latest, 'after')),
        successor_before=point(edge(successor, 'before')), successor_after=point(edge(successor, 'after'))))
    clean = sanitize_pending_handoff_failure(detail)
    if clean is not None:
        error.handoff_failure = clean
    return error

_PARTIAL_PREFIX_CONDITIONS = frozenset((
    'record_shape', 'sequence', 'frame_type', 'frame_before_previous', 'frame_after_window',
    'time_type', 'time_before_previous', 'time_after_window', 'same_frame_previous_time',
    'same_frame_window_time', 'scope_stamp_invalid', 'scope_identity', 'collection_mode'))
_PARTIAL_PREFIX_EVENT_KINDS = frozenset((
    'damage', 'damage_settlement', 'hp_damage', 'healing', 'shield_absorbed', 'skill_start', 'skill_end',
    'elemental_burst', 'elemental_bar', 'enemy_enter', 'enemy_hp', 'enemy_damage',
    'enemy_fake_death', 'enemy_reborn', 'enemy_finish', 'character_born', 'unknown'))
_PARTIAL_PREFIX_POINTS = frozenset((
    'record', 'previous', 'sample_projected', 'independent_anchor', 'before', 'after'))
_PARTIAL_PREFIX_SCOPE_INTS = ('event_phase', 'event_round', 'window_phase', 'window_round')
_PARTIAL_PREFIX_SCOPE_BOOLS = ('scope_valid', 'scope_key_matches', 'phase_matches', 'round_matches',
                             'mode_matches', 'stamp_frame_matches', 'stamp_time_matches')


def sanitize_scope_rejection(value):
    """Finite owned-graph failure labels; these grant no event admission."""
    if (type(value) is not dict or set(value) != {
            'version', 'stage', 'revision', 'mode_epoch', 'graph_status', 'graph_index'}
            or type(value.get('version')) is not int or value['version'] != 1
            or type(value.get('stage')) is not int or not 1 <= value['stage'] <= 6
            or any(type(value.get(key)) is not int or not 0 <= value[key] <= 9007199254740991
                   for key in ('revision', 'mode_epoch'))
            or type(value.get('graph_status')) is not int or not 0 <= value['graph_status'] <= 10
            or type(value.get('graph_index')) is not int or not -1 <= value['graph_index'] < 4096):
        return None
    return dict(value)


def sanitize_partial_prefix_failure(value):
    """A finite failed-record summary; never event payloads or source identities."""
    scalars = ('record_index', 'expected_sequence', 'actual_sequence', 'after', 'through', 'record_count')
    if (type(value) is not dict or set(value) - {'scope_rejection'} != {
            'version', 'condition', *scalars, 'event_kind', 'points', 'scope'}
            or type(value.get('version')) is not int or value['version'] != 1
            or type(value.get('condition')) is not str or value['condition'] not in _PARTIAL_PREFIX_CONDITIONS
            or type(value.get('event_kind')) is not str or value['event_kind'] not in _PARTIAL_PREFIX_EVENT_KINDS
            or any(value[key] is not None and (type(value[key]) is not int
                or not 0 <= value[key] <= 9007199254740991) for key in scalars)
            or type(value['record_index']) is not int or not 0 <= value['record_index'] < _ROUND_START_PREFIX_LIMIT
            or type(value['record_count']) is not int or not 1 <= value['record_count'] <= _ROUND_START_PREFIX_LIMIT
            or type(value['points']) is not dict or set(value['points']) != _PARTIAL_PREFIX_POINTS
            or type(value['scope']) is not dict or set(value['scope']) != {
                'stamp_status', *_PARTIAL_PREFIX_SCOPE_INTS, *_PARTIAL_PREFIX_SCOPE_BOOLS}):
        return None
    for point in value['points'].values():
        if (type(point) is not dict or set(point) != {'frame', 'game_time'}
                or point['frame'] is not None and (type(point['frame']) is not int
                    or not 0 <= point['frame'] <= 9007199254740991)
                or point['game_time'] is not None and not _round_start_time(point['game_time'])):
            return None
    scope = value['scope']
    if (type(scope['stamp_status']) is not str
            or scope['stamp_status'] not in ('missing', 'invalid', 'unknown', 'available')
            or any(scope[key] is not None and (type(scope[key]) is not int
                or not 0 <= scope[key] <= 2**31-1) for key in _PARTIAL_PREFIX_SCOPE_INTS)
            or any(scope[key] is not None and type(scope[key]) is not bool for key in _PARTIAL_PREFIX_SCOPE_BOOLS)):
        return None
    if 'scope_rejection' in value and sanitize_scope_rejection(value['scope_rejection']) is None:
        return None
    result = dict(value, points={key: dict(point) for key, point in value['points'].items()}, scope=dict(scope))
    if 'scope_rejection' in result:
        result['scope_rejection'] = sanitize_scope_rejection(result['scope_rejection'])
    return result


def _annotate_partial_prefix_failure(error, record, *, number, after, through, records,
        frame, when, sample, evidence, identity, scope, scope_mismatch=False):
    """Only called after the original guard fails, from already-owned values."""
    from autochess_context import native_autochess_event_identity
    if not isinstance(record, dict):
        condition = 'record_shape'
    elif scope_mismatch:
        condition = 'scope_stamp_invalid' if native_autochess_event_identity(record) is None else 'scope_identity'
    elif type(record.get('sequence')) is not int or record['sequence'] != number:
        condition = 'sequence'
    elif type(record.get('frame')) is not int:
        condition = 'frame_type'
    elif record['frame'] < max(frame, 0):
        condition = 'frame_before_previous'
    elif record['frame'] > sample['frame']:
        condition = 'frame_after_window'
    elif not _round_start_time(record.get('game_time')):
        condition = 'time_type'
    elif record['game_time'] < max(when, 0):
        condition = 'time_before_previous'
    elif record['game_time'] > sample['game_time']:
        condition = 'time_after_window'
    elif record['frame'] == frame and record['game_time'] != when:
        condition = 'same_frame_previous_time'
    elif record['frame'] == sample['frame'] and record['game_time'] != sample['game_time']:
        condition = 'same_frame_window_time'
    elif native_autochess_event_identity(record) is None:
        condition = 'scope_stamp_invalid'
    elif native_autochess_event_identity(record) != scope:
        condition = 'scope_identity'
    else:
        condition = 'collection_mode'
    raw = record if isinstance(record, dict) else {}
    stamp = raw.get('native_autochess_scope')
    stamp_present = isinstance(stamp, dict)
    stamp = stamp if stamp_present else {}
    def integer(value, maximum=9007199254740991):
        return value if type(value) is int and 0 <= value <= maximum else None
    def point(raw):
        raw = raw if isinstance(raw, dict) else {}
        value = raw.get('game_time')
        return dict(frame=integer(raw.get('frame')), game_time=value if _round_start_time(value) else None)
    def matches(key, expected):
        value = stamp.get(key)
        if key in ('phase', 'round'):
            valid = integer(value, 2**31-1) is not None
        elif key == 'collection_mode':
            valid = value in ('all', 'local') and expected in ('all', 'local')
        else:
            valid = isinstance(value, str) and bool(value)
        return value == expected if valid else None
    status = ('missing' if 'native_autochess_scope' not in raw else
              'invalid' if not stamp_present else 'unknown' if stamp.get('status') == 'unknown' else
              'available' if native_autochess_event_identity(raw) is not None else 'invalid')
    stamp_frame, record_frame = integer(stamp.get('frame')), integer(raw.get('frame'))
    stamp_time, record_time = stamp.get('game_time'), raw.get('game_time')
    detail = dict(version=1, condition=condition, record_index=number-after-1,
        expected_sequence=integer(number), actual_sequence=integer(raw.get('sequence')),
        after=integer(after), through=integer(through), record_count=len(records),
        event_kind=raw.get('kind') if type(raw.get('kind')) is str and raw['kind'] in _PARTIAL_PREFIX_EVENT_KINDS else 'unknown',
        points=dict(record=point(raw), previous=point(dict(frame=frame, game_time=when)),
            sample_projected=point(sample), independent_anchor=point(sample.get('autochess_snapshot_anchor')),
            before=point(evidence.get('before')), after=point(evidence.get('after'))),
        scope=dict(stamp_status=status, scope_valid=native_autochess_event_identity(raw) is not None,
            scope_key_matches=matches('scope_key', scope[0]),
            phase_matches=matches('phase', scope[1]), round_matches=matches('round', scope[2]),
            mode_matches=matches('collection_mode', identity[4]),
            stamp_frame_matches=(stamp_frame == record_frame
                if stamp_frame is not None and record_frame is not None else None),
            stamp_time_matches=(stamp_time == record_time
                if _round_start_time(stamp_time) and _round_start_time(record_time) else None),
            event_phase=integer(stamp.get('phase'), 2**31-1), event_round=integer(stamp.get('round'), 2**31-1),
            window_phase=integer(scope[1], 2**31-1), window_round=integer(scope[2], 2**31-1)))
    rejection = sanitize_scope_rejection(stamp.get('rejection'))
    if rejection is not None:
        detail['scope_rejection'] = rejection
    clean = sanitize_partial_prefix_failure(detail)
    if clean is not None:
        error.partial_prefix_failure = clean
    return error


def sanitize_stream_gap_failure(value):
    if (type(value) is not dict or not {'version', 'reason', 'stage', 'frames'} <= set(value)
            or set(value) - {'version', 'reason', 'stage', 'frames', 'handoff', 'partial_prefix'}
            or type(value.get('version')) is not int or value['version'] != 1
            or type(value.get('reason')) is not str
            or value['reason'] not in {*_STREAM_GAP_REASONS.values(), 'unclassified'}
            or value.get('stage') not in ('acquire', 'prepare_observer', 'consume', 'acknowledge')
            or type(value.get('frames')) is not list or len(value['frames']) > 8):
        return None
    frames = []
    for frame in value['frames']:
        if (type(frame) is not dict or set(frame) != {'module', 'function', 'line'}
                or type(frame.get('module')) is not str or frame['module'] not in _STREAM_GAP_FRAMES
                or type(frame.get('function')) is not str or frame['function'] not in _STREAM_GAP_FRAMES[frame['module']]
                or type(frame.get('line')) is not int or not 1 <= frame['line'] <= 100000):
            return None
        frames.append(dict(frame))
    result = dict(version=1, reason=value['reason'], stage=value['stage'], frames=frames)
    handoff = sanitize_pending_handoff_failure(value.get('handoff'))
    if handoff is not None:
        result['handoff'] = handoff
    partial = sanitize_partial_prefix_failure(value.get('partial_prefix'))
    if partial is not None:
        result['partial_prefix'] = partial
    return result


def stream_gap_failure_context(error, stage):
    """Classify only known errors/sites; never log exception text, paths or locals."""
    if not isinstance(error, StreamGap) or isinstance(error, BarrierBusy):
        return None
    if stage not in ('acquire', 'prepare_observer', 'consume', 'acknowledge'):
        return None
    frames = []
    trace = error.__traceback__
    while trace is not None:
        frame = trace.tb_frame
        module = frame.f_globals.get('__name__')
        function = frame.f_code.co_name
        if module in _STREAM_GAP_FRAMES and function in _STREAM_GAP_FRAMES[module]:
            frames.append(dict(module=module, function=function, line=trace.tb_lineno))
        trace = trace.tb_next
    result = dict(version=1, reason=_STREAM_GAP_REASONS.get(str(error), 'unclassified'),
                  stage=stage, frames=frames[-8:])
    handoff = sanitize_pending_handoff_failure(getattr(error, 'handoff_failure', None))
    if handoff is not None:
        result['handoff'] = handoff
    partial = sanitize_partial_prefix_failure(getattr(error, 'partial_prefix_failure', None))
    if partial is not None:
        result['partial_prefix'] = partial
    return result


def verified_autochess_event_window(sample, before, after, *, anchor=None):
    try:
        return _verified_autochess_event_window(sample, before, after, anchor=anchor)
    except BarrierBusy as error:
        annotate_barrier_busy(error, 'autochess_event_window', sample=sample, before=before,
                              after=after, anchor=anchor)
        raise


def _verified_autochess_event_window(sample, before, after, *, anchor=None):
    """Prove an event-only watermark around one independent guarded snapshot.

    Each mark attests its own frame. The counter snapshot attests the battle
    roots and an intervening clock, but contributes no cumulative amounts.
    """
    from event_stream import baseline_barrier

    metadata = sample.get('battle_metadata') or {}
    platform = metadata.get('platform')
    if (sample.get('state') != 2 or platform not in ('android', 'native_pc')
            or 'AUTOCHESS' not in str(metadata.get('stage_id', '')).upper()):
        raise BarrierBusy('an AutoChess event window requires a playing battle')
    contexts = []
    for mark in (before, after):
        if not isinstance(mark, dict) or mark.get('error') or mark.get('stopped'):
            raise StreamGap('AutoChess producer mark failed or stopped')
        if platform == 'native_pc':
            if (mark.get('native_session') != sample.get('native_session', sample.get('session'))
                    or mark.get('source_build') != metadata.get('source_build')
                    or not _native_pc_mark_binding_valid(sample, mark)):
                raise StreamGap('AutoChess event mark has an invalid native source binding')
        context = autochess_event_mark_context(sample, mark)
        if context is None:
            raw_context = mark.get('native_autochess_context')
            if isinstance(raw_context, dict) and raw_context.get('status') == 'available':
                raise StreamGap('AutoChess event mark contains an invalid available scope')
            raise BarrierBusy('AutoChess event mark failed independent binding')
        check = dict(sample, frame=context['frame'], game_time=context['game_time'],
                     autochess_context=context, native_counter_scope='events_only')
        baseline_barrier(mark, check, mark, contract=(MUMU_AUTOCHESS_CONTRACT if platform == 'android' else NATIVE_PC_CONTRACT))
        contexts.append(context)
    opening, closing = contexts
    clock_fields = ('frame', 'game_time')
    if ({k: v for k, v in opening.items() if k not in clock_fields}
            != {k: v for k, v in closing.items() if k not in clock_fields}):
        raise BarrierBusy('AutoChess identity changed across the event window')

    original = sample if anchor is None else anchor
    frame, game_time = original.get('frame'), original.get('game_time')
    guard = sample.get('guard')
    if platform == 'native_pc':
        raw_guard = sample.get('native_window_guard') or {}
        start, end = raw_guard.get('before') or {}, raw_guard.get('after') or {}
        guard = dict(start=start.get('frame'), end=end.get('frame'), complete=start == end)
    if (type(frame) is not int or type(game_time) not in (int, float) or not isfinite(game_time)
            or not isinstance(guard, dict) or guard.get('complete') is not True
            or not guard.get('start') == guard.get('end') == frame
            or not opening['frame'] <= frame <= closing['frame']
            or not opening['game_time'] <= game_time <= closing['game_time']
            or any(context['frame'] == frame and context['game_time'] != game_time
                   for context in contexts)):
        raise BarrierBusy('AutoChess counter clock is outside the event window')
    settlement_scope = before.get('damage_settlement_scope')
    if (after['sequence'] < before['sequence'] or after['epoch'] < before['epoch']
            or (after['sequence'] > before['sequence'] and after['epoch'] == before['epoch'])
            or type(settlement_scope) is not int or settlement_scope < 0
            or type(after.get('damage_settlement_scope')) is not int
            or after['damage_settlement_scope'] != settlement_scope
            or (platform == 'native_pc' and before['native_generation'] != after['native_generation'])):
        raise BarrierBusy('AutoChess event window regressed or changed settlement scope')
    return closing, after['sequence']


def android_autochess_event_window(sample, before, after, *, anchor=None):
    """Compatibility entry: Android retains the same queue/window rules."""
    if (sample.get('battle_metadata') or {}).get('platform') != 'android':
        raise BarrierBusy('an Android AutoChess event window requires a playing battle')
    return verified_autochess_event_window(sample, before, after, anchor=anchor)


def bind_native_autochess_pair(sample, before, after):
    """Attach identity evidence only after the ordinary paired barrier accepted.

    Older recordings remain on their existing contract. New native envelopes
    must prove one complete identity frame; research pages are never merged.
    """
    metadata = sample.get('battle_metadata') or {}
    platform = metadata.get('platform')
    if (platform not in ('native_pc', 'android')
            or 'AUTOCHESS' not in str(metadata.get('stage_id', '')).upper()
            or not any('native_autochess_context' in mark for mark in (before, after))):
        return
    from autochess_context import normalize_native_autochess
    contexts = [normalize_native_autochess(mark.get('native_autochess_context'),
                    expected_frame=sample['frame'], expected_game_time=sample['game_time'],
                    expected_scope_key=(_android_autochess_scope_key(sample, mark) if platform == 'android'
                                        else _autochess_scope_key(mark)))
                for mark in (before, after)]
    known = [item.get('status') in ('available', 'partial')
             and (platform != 'android' or item.get('match_key') is not None) for item in contexts]
    controlled_scope = sample.get('controlled_autochess_scope')
    if controlled_scope is not None and any(
            not accepted or context.get('identity') != controlled_scope
            for accepted, context in zip(known, contexts)):
        raise BarrierBusy('controlled AutoChess event scope differs from the independent snapshot')
    if any(known) and (not all(known) or contexts[0] != contexts[1]):
        raise BarrierBusy('AutoChess identity changed across the snapshot')
    if platform == 'android' and not all(known):
        return  # Unproved Android observations keep their legacy contract.
    sample['autochess_context'] = contexts[0]
    # These CID-keyed counters cannot be split into per-player cumulative
    # amounts, even when the native damage rows themselves are nonempty.
    sample['native_counter_scope'] = 'events_only'


def native_autochess_context_bound(sample):
    """Whether this accepted frame carries independently bound AutoChess identity."""
    context = sample.get('autochess_context') or {}
    metadata = sample.get('battle_metadata') or {}
    identity = context.get('identity') or {}
    return bool(sample.get('native_counter_scope') == 'events_only'
                and (metadata.get('platform') == 'native_pc'
                     or metadata.get('platform') == 'android' and isinstance(context.get('match_key'), str))
                and 'AUTOCHESS' in str(metadata.get('stage_id', '')).upper()
                and context.get('status') in ('available', 'partial')
                and context.get('verified_same_frame') is True
                and context.get('frame') == sample.get('frame')
                and context.get('game_time') == sample.get('game_time')
                and isinstance(identity.get('scope_key'), str) and identity['scope_key']
                and identity.get('phase') == context.get('phase')
                and identity.get('round') == context.get('round'))


def native_autochess_event_baseline(sample):
    """Whether this accepted PC frame supplies a combat identity baseline."""
    return (native_autochess_context_bound(sample)
            and sample['autochess_context']['phase'] in (4, 5, 6))


_ROUND_START_PREFIX_LIMIT = 100000  # Full retained source queue, including paged reads.
_ROUND_START_FIELDS = ('autochess_round_start', 'autochess_round_start_events',
                       'autochess_round_start_events_complete')
_ROUND_START_BINDING = ('native_process_pid', 'native_generation', 'native_stage_id', 'native_identity')
_ROUND_START_POINT_KEYS = {*_ROUND_START_BINDING, 'version', 'source_method', 'frame', 'game_time',
    'native_fixed_time', 'sequence', 'epoch', 'active', 'native_autochess_context', 'quality',
    'live_character_collection_empty'}
_ROUND_START_POINT_V2_KEYS = {*_ROUND_START_POINT_KEYS, 'live_character_data_uids'}
_ROUND_START_POINT_V3_KEYS = {*_ROUND_START_POINT_V2_KEYS, 'previous_clock'}
_ROUND_START_QUALITY_FLAGS = ('damage_unknown', 'engagement_unknown', 'shield_unknown',
    'skill_unknown', 'skill_ready', 'mitigation_unknown', 'mitigation_ready',
    'enemy_damage_ready', 'enemy_damage_unknown', 'source_character_uid_ready')
_SETTLEMENT_SOURCE_QUALITY_FIELDS = ('damage_settlement_source_quality_version',
    'damage_settlement_unlocalized_unknown', 'damage_settlement_source_issues')
_ROUND_START_QUALITY_OPTIONAL = ('boss_damage_ready', 'boss_damage_unknown', 'damage_settlement_ready',
    'damage_settlement_unknown', 'damage_settlement_first_issue', *_SETTLEMENT_SOURCE_QUALITY_FIELDS,
    'damage_settlement_failure_samples_version', 'damage_settlement_failure_samples',
    'mitigation_error',
    'mitigation_diagnostics', 'enemy_entry_ready', 'enemy_entry_unknown', 'enemy_phase_ready',
    'enemy_phase_unknown', 'enemy_state_ready', 'enemy_state_unknown', 'enemy_state_error',
    'enemy_max_hp_ready', 'enemy_max_hp_error', 'stage_object_finish_error', 'character_lifecycle_ready', 'enemy_hp_mode')


def _round_start_integer(value):
    return type(value) is int and 0 <= value <= 9007199254740991


def _round_start_time(value):
    if type(value) not in (int, float) or value < 0:
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def _valid_previous_clock(clock):
    return (isinstance(clock, dict) and set(clock) == {'frame', 'game_time', 'native_fixed_time'}
            and type(clock['frame']) is int and 0 <= clock['frame'] <= 0xffffffff
            and _round_start_time(clock['game_time'])
            and isinstance(clock['native_fixed_time'], str)
            and re.fullmatch(r'[0-9]{1,19}', clock['native_fixed_time']) is not None
            and int(clock['native_fixed_time']) <= 0x7fffffffffffffff
            and int(clock['native_fixed_time']) / (1 << 32) == clock['game_time'])


def _valid_round_start_point(point):
    if not isinstance(point, dict) or type(point.get('version')) is not int:
        return False
    if point['version'] == 1:
        if point.keys() != _ROUND_START_POINT_KEYS:
            return False
    elif point['version'] in (2, 3):
        keys = _ROUND_START_POINT_V3_KEYS if point['version'] == 3 else _ROUND_START_POINT_V2_KEYS
        if point.keys() not in (keys, keys | {'lifecycle_baseline'}):
            return False
        if point['version'] == 3 and not _valid_previous_clock(point['previous_clock']):
            return False
        live = point['live_character_data_uids']
        if live is not None and (not isinstance(live, list) or len(live) > 128
                or any(type(uid) is not int or not 0 < uid <= 0xffffffff for uid in live)
                or live != sorted(set(live))
                or point['live_character_collection_empty'] is not (not live)):
            return False
    else:
        return False
    return (point['source_method'] == 'BattleController.ClearRunTimeData'
            and type(point['frame']) is int and point['frame'] == 0
            and _round_start_time(point['game_time']) and point['game_time'] == 0
            and point['native_fixed_time'] == '0'
            and _round_start_integer(point['sequence']) and _round_start_integer(point['epoch'])
            and type(point['active']) is int and point['active'] == 0
            and _round_start_integer(point['native_process_pid']) and point['native_process_pid'] > 0
            and _round_start_integer(point['native_generation'])
            and (point['live_character_collection_empty'] is None
                 or type(point['live_character_collection_empty']) is bool))


def _round_start_mark(sample, point):
    binding = {key: point[key] for key in _ROUND_START_BINDING}
    native_session = sample.get('native_session', sample.get('session'))
    return dict(binding, native_session=native_session,
                source_build=sample['battle_metadata'].get('source_build'),
                native_frame=0, native_fixed_time='0', frame=0, game_time=point['game_time'],
                sequence=point['sequence'], epoch=point['epoch'], active=0, active_hooks=[],
                native_autochess_context=point['native_autochess_context'], error=None, stopped=False)


def atomic_hp_declared(*sources):
    return any(isinstance(source, dict) and (source.get('partial_damage_version') == 8
               or 'atomic_hp_settlement_version' in source) for source in sources)


def atomic_hp_settlement_capability(source):
    if not isinstance(source, dict):
        return None
    wire = source.get('partial_damage_version')
    capability = source.get('atomic_hp_settlement_version')
    if type(wire) is int and wire == 8 and type(capability) is int and capability in (1, 2, 3, 4, 5, 6, 7, 8):
        return capability
    return None


def require_pc_ledger_reply(operation, result):
    return require_ledger_reply(operation, result, 'PC')


def require_ledger_reply(operation, result, platform):
    """Live data is C8 only. Controls and historical reads do not mint payments."""
    if operation in ('mark', 'read', 'terminal_read'):
        control_only = (isinstance(result, dict) and not result.get('events')
                        and result.get('terminal_boundary') is None
                        and (result.get('retry') is True or result.get('stopped') is True or result.get('error')))
        if not control_only and atomic_hp_settlement_capability(result) != 8:
            raise StreamGap(f'{platform} 实时账本缺少 C8 版本声明，已拒绝本次采样。')
    return result


def _retained_capability_matches(*sources):
    if not atomic_hp_declared(*sources):
        return True
    capability = atomic_hp_settlement_capability(sources[0])
    return capability is not None and all(
        atomic_hp_settlement_capability(source) == capability for source in sources[1:])


def _retained_match(reference, left, right):
    # Strict scalar types are part of the v8 receipt. Retain legacy comparisons.
    return NativePcBinding._same(left, right) if atomic_hp_declared(reference) else left == right


def _round_start_quality(quality, current_mark):
    capability = atomic_hp_settlement_capability(quality)
    versions = {'quality_contract_version': 1, 'source_attribution_version': 1,
                'partial_damage_version': quality.get('partial_damage_version') if isinstance(quality, dict) else None,
                'damage_settlement_quality_version': 1}
    if (not isinstance(quality, dict)
            or versions['partial_damage_version'] not in (7, 8)
            or atomic_hp_declared(quality, current_mark) and (
                capability is None or capability != atomic_hp_settlement_capability(current_mark))
            or any(type(quality.get(key)) is not int or quality[key] != value for key, value in versions.items())
            or any(type(quality.get(key)) is not bool for key in _ROUND_START_QUALITY_FLAGS)
            or not _round_start_integer(quality.get('damage_settlement_scope'))
            or not _round_start_integer(current_mark.get('damage_settlement_scope'))
            or quality['damage_settlement_scope'] != current_mark.get('damage_settlement_scope')):
        raise StreamGap('invalid AutoChess round-start quality declaration')
    lists = ('unknown_sources', 'engagement_unknown_sources')
    for key in lists:
        values = quality.get(key)
        if (not isinstance(values, list) or len(values) > 2048
                or any(not isinstance(value, str) or not 0 < len(value) <= 200 for value in values)):
            raise StreamGap('invalid AutoChess round-start source quality')
    fields = (*versions, 'atomic_hp_settlement_version', 'damage_settlement_scope', *_ROUND_START_QUALITY_FLAGS,
              *lists, *_ROUND_START_QUALITY_OPTIONAL)
    return {key: deepcopy(quality[key]) for key in fields if key in quality}


def native_battle_start_boundary(payload):
    """A real native playing transition, never an inferred zero clock."""
    point = payload.get('initial_boundary') if isinstance(payload, dict) else None
    if not isinstance(point, dict):
        return None
    version = point.get('version')
    fields = {'version', 'source', 'method', 'phase', 'state', 'hooks_ready',
            'native_identity', 'native_stage_id', 'native_generation', 'native_process_pid',
            'native_frame', 'native_fixed_time', 'frame', 'game_time', 'sequence', 'epoch',
            'active', 'damage_settlement_scope'}
    # Both protocols call the origin v2. Never combine their evidence.
    prior_terminal = 'previous_terminal' in point
    if type(version) is int and version == 2:
        if prior_terminal:
            fields.add('previous_terminal')
        else:
            fields |= {'acknowledged_sequence', 'previous_native_generation', 'previous_damage_settlement_scope'}
    if (set(point) != fields
            or type(version) is not int or version not in (1, 2)
            or point.get('source') not in ('native-pc-producer', 'native-android-producer')
            or point.get('method') != 'BattleController.set_state' or point.get('phase') != 'leave'
            or type(point.get('state')) is not int or point['state'] != 2 or point.get('hooks_ready') is not True
            or any(type(point.get(key)) is not int or point[key] != 0
                   for key in ('native_frame', 'frame', 'active'))
            or type(point.get('sequence')) is not int or not 0 <= point['sequence'] <= 9007199254740991
            or (version == 1 and point['sequence'] != 0)
            or (version == 2 and not prior_terminal and (point['sequence'] <= 0
                or type(point.get('acknowledged_sequence')) is not int
                or point['acknowledged_sequence'] != point['sequence']
                or any(type(point.get(previous)) is not int or type(point.get(current)) is not int
                       or not 0 <= point[previous] < point[current]
                       for previous, current in (('previous_native_generation', 'native_generation'),
                                                ('previous_damage_settlement_scope', 'damage_settlement_scope')))))
            or type(point.get('game_time')) not in (int, float) or point['game_time'] != 0
            or point.get('native_fixed_time') != '0'
            or any(type(point.get(key)) is not int or point[key] < 0
                   for key in ('epoch', 'native_generation', 'damage_settlement_scope'))
            or type(point.get('native_process_pid')) is not int or point['native_process_pid'] <= 0
            or not isinstance(point.get('native_stage_id'), str) or not point['native_stage_id']
            or 'AUTOCHESS' in point['native_stage_id'].upper()
            or not isinstance(point.get('native_identity'), dict)
            or set(point['native_identity']) != set(NativePcBinding._roots)):
        return None
    for root in point['native_identity'].values():
        if (not isinstance(root, str) or re.fullmatch(r'0x[0-9a-fA-F]{1,16}', root) is None
                or not 0x10000 <= int(root, 16) <= 0x7FFFFFFFFFFF or int(root, 16) % 8):
            return None
    if not prior_terminal:
        return point
    prior = point['previous_terminal']
    if (not isinstance(prior, dict)
            or set(prior) != {'sequence', 'acknowledged', 'epoch', 'native_generation',
                              'native_stage_id', 'native_process_pid', 'damage_settlement_scope'}
            or any(type(prior[k]) is not int or prior[k] < 0 for k in prior if k != 'native_stage_id')
            or not 0 < point['sequence'] == prior['sequence'] == prior['acknowledged'] < 2 ** 53
            or prior['native_stage_id'] != point['native_stage_id']
            or prior['native_process_pid'] != point['native_process_pid']
            or prior['native_generation'] + 1 != point['native_generation']
            or prior['epoch'] >= point['epoch']
            or prior['damage_settlement_scope'] >= point['damage_settlement_scope']):
        return None
    return point


def _native_start_mode_matches(point, drained, mark):
    """The v7 same-stage terminal and the v8 settlement transition are disjoint."""
    if point['version'] == 1:
        return True
    wires = (drained, mark)
    if 'previous_terminal' in point:
        return all(type(w.get('partial_damage_version')) is int and w['partial_damage_version'] == 7
                   and 'atomic_hp_settlement_version' not in w for w in wires)
    return (all(type(w.get('partial_damage_version')) is int and w['partial_damage_version'] == 8
                and atomic_hp_settlement_capability(w) in (4, 5, 6, 7, 8) for w in wires)
            and atomic_hp_settlement_capability(drained) == atomic_hp_settlement_capability(mark))


def _opening_cut(sample, mark, window, contract, point):
    """Resolve the event prefix owned by the snapshot, not by the closing clock."""
    from event_stream import snapshot_cut
    if window is None or 'ordinary_event_window' not in window:
        return snapshot_cut(sample, mark, contract)
    before = window.get('before')
    if (contract is not MUMU_C8_CONTRACT or not isinstance(before, dict)
            or native_battle_start_boundary(before) != point
            or type(before.get('sequence')) is not int or before['sequence'] < point['sequence']):
        raise StreamGap('ordinary opening is not bound to the retained origin')
    return snapshot_cut(sample, mark, contract, window)


def verified_native_battle_start(sample, drained, mark, *, window=None):
    """Validate a retained native prefix without changing native snapshots."""
    fields = ('native_battle_start_events', 'native_battle_start_events_complete')
    if not isinstance(drained, dict) or not any(key in drained for key in fields):
        return None
    point = native_battle_start_boundary(drained)
    if point is None:
        raise StreamGap('invalid native battle-start producer fence')
    start = point['sequence']
    if 'previous_terminal' in point:
        ack = drained.get('native_battle_start_acknowledged_sequence')
        if type(ack) is not int or ack != start:
            raise StreamGap('missing native battle-start acknowledgement')
    metadata = sample.get('battle_metadata') or {}
    contract = contract_for(sample=sample, descriptor=drained.get('probe_contract'))
    android = contract is MUMU_C8_CONTRACT
    through = drained.get('native_battle_start_read_through')
    if (metadata.get('platform') != ('android' if android else 'native_pc')
            or point['source'] != ('native-android-producer' if android else 'native-pc-producer')
            or type(sample.get('state')) is not int or sample['state'] != 2
            or not (android or isinstance(contract, NativePcProbeContract)) or sample.get('autochess_context')
            or not isinstance(mark, dict) or native_battle_start_boundary(mark) != point
            or not _native_start_mode_matches(point, drained, mark)
            or drained.get('events') != [] or drained.get('error') or drained.get('retry') or drained.get('stopped')
            or mark.get('error') or mark.get('retry') or mark.get('stopped')
            or type(mark.get('active')) is not int or mark['active'] != 0 or mark.get('active_hooks') != []
            or any(not NativePcBinding._same(point[key], mark.get(key))
                   or not NativePcBinding._same(point[key], drained.get(key))
                   for key in (*_ROUND_START_BINDING, 'damage_settlement_scope'))
            or point['native_stage_id'] != metadata.get('stage_id')
            or type(mark.get('epoch')) is not int or mark['epoch'] < point['epoch']
            or not _round_start_integer(mark.get('sequence')) or not _round_start_integer(through)
            or not start <= through <= mark['sequence'] or through - start > _ROUND_START_PREFIX_LIMIT
            or not (android_journal_identity(sample, mark) if android else _native_pc_mark_binding_valid(sample, mark))
            or any(type(drained.get(key)) is not int or drained[key] != expected for key, expected in (
                ('native_battle_start_read_after', start),
                ('native_battle_start_committed_sequence', start)))
            or drained.get('native_battle_start_events_complete') is not True):
        raise StreamGap('invalid native battle-start producer fence')
    contract.validate_binding(sample, mark, drained)
    if _opening_cut(sample, mark, window, contract, point) != through:
        raise StreamGap('native battle-start producer fence does not match the snapshot cut')
    records = drained.get('native_battle_start_events')
    if not isinstance(records, list) or len(records) != through - start:
        raise StreamGap('incomplete native battle-start prefix')
    if window is not None and 'ordinary_event_window' in window:
        if any(type(drained.get(k)) is not int or drained[k] != through for k in ('after', 'through')):
            raise StreamGap('ordinary baseline read does not end at the snapshot cut')
        # Prefix and window were read independently. Their overlap must agree.
        for seq, frame, when in window['ordinary_event_window']['events']:
            if seq > through:
                break
            record = records[seq - start - 1]
            if not isinstance(record, dict) or record.get('frame') != frame or record.get('game_time') != when:
                raise StreamGap('ordinary opening prefix disagrees with the event window')
    previous_frame, previous_time = 0, 0
    for number, record in enumerate(records, start + 1):
        if (not isinstance(record, dict) or type(record.get('sequence')) is not int or record['sequence'] != number
                or type(record.get('frame')) is not int or not previous_frame <= record['frame'] <= sample['frame']
                or type(record.get('game_time')) not in (int, float) or not isfinite(record['game_time'])
                or not previous_time <= record['game_time'] <= sample['game_time']
                or record['frame'] == previous_frame and record['game_time'] != previous_time
                or record['frame'] == sample['frame'] and record['game_time'] != sample['game_time']):
            raise StreamGap('native battle-start prefix has a different scope, sequence or clock')
        scope = record.get('native_autochess_scope')
        if 'native_autochess_scope' in record and (not isinstance(scope, dict)
                or type(scope.get('protocol_version')) is not int or scope['protocol_version'] != 1
                or scope.get('status') != 'unknown' or scope.get('verified_same_frame') is not False
                or scope.get('frame') != record['frame'] or scope.get('game_time') != record['game_time']
                or any(key in scope for key in ('scope_key', 'phase', 'round', 'collection_mode'))):
            raise StreamGap('ordinary native prefix contains a conflicting AutoChess scope')
        if any(key in record and not NativePcBinding._same(record[key], mark.get(key))
               for key in (*_ROUND_START_BINDING, 'native_session', 'source_build', 'damage_settlement_scope')):
            raise StreamGap('native battle-start event transport binding changed')
        if ('native_frame' in record and (type(record['native_frame']) is not int
                or record['native_frame'] != record['frame'])):
            raise StreamGap('native battle-start event raw frame changed')
        if 'native_fixed_time' in record:
            fixed = record['native_fixed_time']
            if (not isinstance(fixed, str) or re.fullmatch(r'[0-9]{1,19}', fixed) is None
                    or int(fixed) > (1 << 63) - 1 or int(fixed) / (1 << 32) != record['game_time']):
                raise StreamGap('native battle-start event raw clock changed')
        previous_frame, previous_time = record['frame'], record['game_time']
    return point, records


def verified_autochess_round_start(sample, drained, mark):
    """Verify a retained zero origin and construct the two internal read fences."""
    if not isinstance(drained, dict) or not any(key in drained for key in _ROUND_START_FIELDS):
        return None
    from autochess_context import native_autochess_event_identity

    point, events, complete = (drained.get(key) for key in _ROUND_START_FIELDS)
    if (not isinstance(sample, dict) or not isinstance(mark, dict)
            or not isinstance(sample.get('autochess_context'), dict)
            or not isinstance(sample.get('battle_metadata'), dict)
            or not native_autochess_event_baseline(sample) or sample.get('state') != 2
            or drained.get('events') != [] or drained.get('error') or drained.get('stopped') or drained.get('retry')
            or not _valid_round_start_point(point)
            or type(mark.get('active')) is not int or mark['active'] != 0 or mark.get('active_hooks') != []
            or not _round_start_integer(mark.get('sequence')) or not _round_start_integer(mark.get('epoch'))
            or point['sequence'] > mark['sequence'] or point['epoch'] > mark['epoch']
            or any(not NativePcBinding._same(point[key], mark.get(key)) for key in _ROUND_START_BINDING)):
        raise StreamGap('invalid AutoChess round-start producer fence')
    current = autochess_event_mark_context(sample, mark)
    if current is None or current != sample['autochess_context']:
        raise StreamGap('AutoChess round start lacks the current independently bound battle')
    contract = contract_for(sample=sample, descriptor=drained.get('probe_contract'))
    contract.validate_binding(sample, mark, drained)
    zero_mark = _round_start_mark(sample, point)
    origin = autochess_event_mark_context(sample, zero_mark)
    if (origin is None or any(origin.get(key) != current.get(key) for key in (
            'identity', 'match_key', 'self_player_index', 'self_player_uid', 'collection_mode'))
            or origin.get('collection_mode') not in ('all', 'local')
            or origin.get('self_player_uid') is None
            or sorted((row['index'], row['uid']) for row in origin['players'])
               != sorted((row['index'], row['uid']) for row in current['players'])):
        raise StreamGap('AutoChess round-start scope or account table changed')

    end = mark['sequence']
    count = end - point['sequence']
    if (complete is not True or not isinstance(events, list) or len(events) != count
            or count > _ROUND_START_PREFIX_LIMIT):
        raise StreamGap('incomplete AutoChess round-start event prefix')
    start_identity = tuple(origin['identity'][key] for key in ('scope_key', 'phase', 'round'))
    previous_frame, previous_time = 0, 0
    for sequence, event in enumerate(events, point['sequence'] + 1):
        if not isinstance(event, dict) or type(event.get('sequence')) is not int or event['sequence'] != sequence:
            raise StreamGap('nonconsecutive AutoChess round-start event prefix')
        frame, when = event.get('frame'), event.get('game_time')
        if (type(frame) is not int or not previous_frame <= frame <= current['frame']
                or not _round_start_time(when) or not previous_time <= when <= current['game_time']
                or (frame == previous_frame and when != previous_time)
                or (frame == current['frame'] and when != current['game_time'])
                or native_autochess_event_identity(event) != start_identity
                or event['native_autochess_scope'].get('collection_mode') != origin['collection_mode']):
            raise StreamGap('AutoChess round-start event has a different scope or clock')
        previous_frame, previous_time = frame, when

    quality = contract.normalize_quality(_round_start_quality(point['quality'], mark))
    capability = atomic_hp_settlement_capability(quality)
    if atomic_hp_declared(quality, drained) and (
            capability is None or capability != atomic_hp_settlement_capability(drained)):
        raise StreamGap('invalid AutoChess round-start drain capability')
    zero_mark.update(quality, probe_contract=contract.describe())
    zero_sample = {key: sample[key] for key in ('session', 'native_session', 'battle_identity',
        'observer_logger', 'native_window_guard', 'guard') if key in sample}
    # The counter reader observed the original publication clock. Keep that
    # independent physical-read witness unchanged when checking zero's roots.
    zero_sample['autochess_snapshot_anchor'] = sample.get('autochess_snapshot_anchor',
        {'frame': sample['frame'], 'game_time': sample['game_time']})
    zero_sample['battle_metadata'] = {key: sample['battle_metadata'][key] for key in (
        'platform', 'source_build', 'stage_id') if key in sample['battle_metadata']}
    zero_sample.update(frame=0, game_time=point['game_time'], state=2, rows=[], global_total=None,
        global_heal=None, sum_damage=None, native_counter_scope='events_only', autochess_context=origin,
        autochess_round_start=point, autochess_round_start_sequence=point['sequence'],
        autochess_lifecycle_baseline_ready=point['quality'].get('character_lifecycle_ready') is True
            and mark.get('character_lifecycle_ready') is True and drained.get('character_lifecycle_ready') is True)
    zero_drain = dict(zero_mark, events=[], hp_context=[], hp_context_dropped=0,
                      baseline_discarded_skill_events=[], baseline_discarded_skill_events_complete=True)
    replay_drain = {key: value for key, value in drained.items() if key not in _ROUND_START_FIELDS}
    replay_drain['events'] = events
    return deepcopy(zero_sample), deepcopy(zero_mark), deepcopy(zero_drain), deepcopy(replay_drain)



# A positive-time witness is deliberately separate from the producer zero origin.
_PENDING_SCOPE_SAMPLE_FIELDS = frozenset({
    'session', 'native_session', 'battle_identity', 'observer_logger', 'native_window_guard',
    'guard', 'autochess_snapshot_anchor', 'battle_metadata', 'frame', 'game_time', 'state',
    'native_counter_scope', 'autochess_context', 'rows', 'global_total', 'global_heal', 'sum_damage',
})
_PENDING_SCOPE_PAGE_SIZE = 2048
_PENDING_SCOPE_BYTES = 32 * 1024 * 1024


def pending_scope_anchor(sample, evidence, roster_frame, *, allow_epoch_advance=False):
    """Freeze an independently guarded empty positive-time window."""
    native = sample.get('native_session', sample.get('session'))
    point = {key: deepcopy(value) for key, value in sample.items() if key in _PENDING_SCOPE_SAMPLE_FIELDS}
    point.update(session=native, native_session=native)
    point['battle_metadata'] = {key: sample['battle_metadata'][key] for key in (
        'platform', 'source_build', 'stage_id') if key in sample['battle_metadata']}
    anchor = dict(sample=point, roster_frame=roster_frame,
                  **{key: deepcopy(evidence[key]) for key in ('before', 'after', 'sequence', 'drain')})
    _verified_pending_scope_anchor(anchor, allow_epoch_advance=allow_epoch_advance)
    return anchor



def pending_scope_successor(sample, evidence):
    """Record raw successor fences without granting a start/zero interpretation."""
    native = sample.get('native_session', sample.get('session'))
    point = {key: deepcopy(value) for key, value in sample.items() if key in _PENDING_SCOPE_SAMPLE_FIELDS}
    point.update(session=native, native_session=native)
    point['battle_metadata'] = {key: sample['battle_metadata'][key] for key in (
        'platform', 'source_build', 'stage_id') if key in sample['battle_metadata']}
    result = dict(sample=point, **{key: deepcopy(evidence[key]) for key in ('before', 'after', 'sequence')})
    verified_pending_scope_successor(result)
    return result


def verified_pending_scope_successor(raw):
    if not isinstance(raw, dict) or set(raw) != {'sample', 'before', 'after', 'sequence'}:
        raise StreamGap('invalid pending scope successor shape')
    point = raw['sample']
    if (not isinstance(point, dict) or not set(point) <= _PENDING_SCOPE_SAMPLE_FIELDS
            or point.get('session') != point.get('native_session') or point.get('state') != 2):
        raise StreamGap('invalid pending scope successor raw sample')
    context, sequence = verified_autochess_event_window(point, raw['before'], raw['after'],
        anchor=point.get('autochess_snapshot_anchor', point))
    if context != point.get('autochess_context') or sequence != raw['sequence']:
        raise StreamGap('pending scope successor disagrees with its independent raw window')
    return point, context


# Phases that carry a real combat window. A normalized context in any other
# phase is a transition (preparation, settlement, pause) and proves no combat
# identity; the battle state machine separately treats 7 and 3 as legitimate
# round endings, so the two must not be confused.
_COMBAT_PHASES = (4, 5, 6)


def _autochess_scope_accounts(context, *, require_match=True, phases=_COMBAT_PHASES):
    """Identity of a normalized combat scope, without borrowing live membership.

    ``phases`` is explicit because proving an *owner* and proving the *current*
    window are different questions. An owner is any previously accepted combat
    identity, including the settlement/preparation frames a round ends on; the
    current window must still be a live combat phase.
    """
    if (context is None or context.get('status') not in ('available', 'partial')
            or (phases is not None and context.get('phase') not in phases)
            or require_match and (not context.get('match_key') or context.get('self_player_uid') is None
                                  or context.get('collection_mode') not in ('all', 'local'))):
        raise StreamGap('invalid AutoChess read scope or account table')
    return (context['identity'], context.get('match_key'), context['self_player_index'],
            context['self_player_uid'], context.get('collection_mode'),
            tuple(sorted((row['index'], row['uid']) for row in context['players'])))


def autochess_raw_read_scope(payload, *, require_native_frame=False, require_match_accounts=True,
                             phases=_COMBAT_PHASES):
    """Interpret the one raw read envelope used by zero and late-start origins.

    Existing zero-origin reads permit their historical frame fallback. The new
    pending contract requires native_frame explicitly; neither origin gains the
    other's start/quality/completeness rights from this shared identity parser.
    """
    from autochess_context import normalize_native_autochess
    scope = _autochess_scope_key(payload)
    fixed = payload.get('native_fixed_time')
    if (scope is None or not isinstance(fixed, str) or not 0 < len(fixed) <= 19
            or not fixed.isascii() or not fixed.isdecimal() or int(fixed) > 0x7fffffffffffffff):
        raise StreamGap('invalid AutoChess read clock or roots')
    frame = payload.get('native_frame', payload.get('frame'))
    if require_native_frame and (type(payload.get('native_frame')) is not int or frame < 0):
        raise StreamGap('pending scope read requires a raw native frame')
    context = normalize_native_autochess(payload.get('native_autochess_context'), expected_frame=frame,
        expected_game_time=int(fixed) / (1 << 32), expected_scope_key=scope)
    return context, _autochess_scope_accounts(context, require_match=require_match_accounts, phases=phases)


def _pending_scope_identity(sample, mark, *, read=False, require_match=True, phases=_COMBAT_PHASES):
    if read:
        return autochess_raw_read_scope(mark, require_native_frame=True,
                                        require_match_accounts=require_match, phases=phases)
    context = autochess_event_mark_context(sample, mark)
    return context, _autochess_scope_accounts(context, require_match=require_match, phases=phases)


def _verified_pending_scope_anchor(anchor, *, allow_epoch_advance=False):
    if not isinstance(anchor, dict) or set(anchor) != {'sample', 'roster_frame', 'before', 'after', 'sequence', 'drain'}:
        raise StreamGap('invalid pending scope anchor shape')
    point, before, after, drained = (anchor[key] for key in ('sample', 'before', 'after', 'drain'))
    if (not isinstance(point, dict) or not set(point) <= _PENDING_SCOPE_SAMPLE_FIELDS
            or point.get('state') != 2 or type(point.get('frame')) is not int or point['frame'] <= 0
            or not _round_start_time(point.get('game_time')) or point['game_time'] <= 0
            or point.get('native_counter_scope') != 'events_only' or point.get('rows') != []
            or point.get('session') != point.get('native_session')
            or type(anchor['roster_frame']) is not int or anchor['roster_frame'] != point['frame']
            or not isinstance(before, dict) or not isinstance(after, dict) or not isinstance(drained, dict)
            or not _round_start_integer(anchor['sequence'])
            or any(mark.get('sequence') != anchor['sequence'] for mark in (before, after))
            or (not allow_epoch_advance and before.get('epoch') != after.get('epoch'))
            or drained.get('events') != [] or drained.get('error') or drained.get('stopped') or drained.get('retry')):
        raise StreamGap('invalid positive-time empty scope witness')
    # A later endpoint can span callbacks with no new events. The guarded event
    # window still requires monotone epochs and independently verifies both marks.
    raw_anchor = point.get('autochess_snapshot_anchor', point)
    context, sequence = verified_autochess_event_window(point, before, after, anchor=raw_anchor)
    if context != point.get('autochess_context') or sequence != anchor['sequence']:
        raise StreamGap('pending scope anchor consumer fields disagree with raw source')
    contract = contract_for(sample=point, descriptor=drained.get('probe_contract'))
    contract.validate_binding(point, before, after, drained)
    _, identity = _pending_scope_identity(point, after)
    _, read_identity = _pending_scope_identity(point, drained, read=True)
    if identity != read_identity:
        raise StreamGap('pending scope baseline source/accounts changed')
    contract.normalize_quality(drained)
    return point, identity, contract


def _retained_partial_scope_owner(previous, sample):
    """Bind the published capture's own last accepted sample as a tail owner."""
    if not isinstance(previous, dict) or set(previous) != {'sample', 'mark'}:
        raise StreamGap('invalid retained partial prefix previous owner')
    owner, mark = previous['sample'], previous['mark']
    context = owner.get('autochess_context') if isinstance(owner, dict) else None
    if (not isinstance(owner, dict) or not isinstance(context, dict)
            or context.get('status') not in ('available', 'partial')
            or type(owner.get('frame')) is not int or owner['frame'] < 0
            or not _round_start_time(owner.get('game_time'))
            or owner.get('state') != 2 or owner.get('native_counter_scope') != 'events_only'
            or owner.get('native_session', owner.get('session'))
               != sample.get('native_session', sample.get('session'))
            or (owner.get('battle_metadata') or {}).get('platform')
               != (sample.get('battle_metadata') or {}).get('platform')):
        return None
    try:
        # Mirror the current window's own admission: optional match/mode fields
        # must neither be required of, nor introduced by, this older owner. The
        # owner may have been accepted in the settlement or preparation frame
        # the round ended on, so any bound phase is admissible here; the current
        # head is still proven strictly against the live combat window.
        accounts = _autochess_scope_accounts(context, require_match=False, phases=None)
    except StreamGap:
        return None
    if mark is not None and (not isinstance(mark, dict)
                             or autochess_event_mark_context(owner, mark) != context):
        # A capture can hold a successor-style tail whose last mark already
        # belongs to a later window. Its sample proves no old-scope tail, so
        # fall back to the strict current-window proof instead of rejecting.
        return None
    return accounts


def _retained_event_identity(record):
    from autochess_context import native_autochess_event_identity
    return native_autochess_event_identity(record) if isinstance(record, dict) else None


def _retained_scope_split(records, identity, owner):
    """Index of the first current-scope record, -1 if some record has no owner."""
    current = tuple(identity[0][key] for key in ('scope_key', 'phase', 'round'))
    if owner is None:
        return 0
    previous = tuple(owner[0][key] for key in ('scope_key', 'phase', 'round'))
    split = None
    for number, record in enumerate(records):
        target = _retained_event_identity(record)
        if split is None and target == current:
            split = number
        elif split is None and target != previous:
            return -1
    return len(records) if split is None else split


def verified_partial_scope_prefix(sample, evidence, *, previous_sequence=None, accepted_owner=None):
    """Verify retained facts after the accepted cursor, without inventing a snapshot.

    Version 1 facts all belong to the current window. Version 2 also names the
    published capture's own last accepted sample and mark. A retained prefix
    can cross a round or sub-phase boundary and begin with that owner's
    delayed tail: those records keep the capture-time scope and clock they
    were stamped with, so a strict current-window proof would reject a real
    transition. Only the owner's accepted identity can prove that tail, and
    the new generation consumes those records as ordered receipts without
    reducing them under its own scope. An unadmitted middle scope stays
    unprovable, so a new baseline can never acknowledge it away.
    """
    if not isinstance(evidence, dict) or 'partial_scope_prefix' not in evidence:
        return None
    tx = evidence['partial_scope_prefix']
    if (not isinstance(tx, dict) or type(tx.get('version')) is not int
            or tx['version'] not in (1, 2) or not isinstance(tx.get('pages'), list)):
        raise StreamGap('invalid retained partial scope prefix')
    if (tx['version'] == 1 and set(tx) != {'version', 'after', 'pages'}
            or tx['version'] == 2 and set(tx) != {'version', 'after', 'pages', 'previous'}):
        raise StreamGap('invalid retained partial scope prefix')
    if tx['version'] == 2 and accepted_owner is not None:
        if (accepted_owner['sample'] is None or accepted_owner['mark'] is None
                or not NativePcBinding._same(accepted_owner, tx['previous'])):
            raise StreamGap('invalid retained partial prefix previous owner')
    if (not _round_start_integer(tx['after'])
            or not isinstance(sample, dict)
            or any(not isinstance(evidence.get(key), dict) for key in ('before', 'after', 'drain'))
            or not isinstance(sample.get('battle_metadata'), dict)
            or (sample.get('battle_metadata') or {}).get('platform') not in ('native_pc', 'android')
            or sample.get('native_counter_scope') != 'events_only' or sample.get('state') != 2):
        raise StreamGap('invalid retained partial scope prefix')
    after, through = tx['after'], evidence.get('sequence')
    if (previous_sequence is not None and after != previous_sequence
            or not _round_start_integer(through) or not after < through <= after + _ROUND_START_PREFIX_LIMIT):
        raise StreamGap('retained partial prefix does not start at the accepted cursor')
    context, sequence = verified_autochess_event_window(sample, evidence['before'], evidence['after'],
        anchor=sample.get('autochess_snapshot_anchor', sample))
    if sequence != through or context != sample.get('autochess_context'):
        raise StreamGap('retained partial prefix changed its independent window')
    # Reading the retained prefix is only meaningful inside a live combat
    # window. A sample taken in the settlement or preparation frame cannot
    # prove the current scope's accounts, and the same frame legitimately ends
    # a round for the state machine. Retry instead of raising a StreamGap:
    # closing the capture here destroys the owner reference the next attempt
    # needs, which turned a one-frame transition into a multi-minute outage.
    window_context = autochess_event_mark_context(sample, evidence['after'])
    if (isinstance(window_context, dict)
            and window_context.get('phase') not in _COMBAT_PHASES):
        raise ObserverReadRetry('retained prefix awaits its current combat window')
    _, identity = _pending_scope_identity(sample, evidence['after'], require_match=False)
    contract = contract_for(sample=sample, descriptor=evidence['drain'].get('probe_contract'))
    platform = (sample.get('battle_metadata') or {}).get('platform')
    if not (platform == 'native_pc' and isinstance(contract, NativePcProbeContract)
            or platform == 'android' and isinstance(contract, MuMuAutoChessProbeContract)):
        raise StreamGap('retained partial prefix requires its platform AutoChess replay contract')
    reference = evidence['after']
    if not _retained_capability_matches(reference, evidence['before'], evidence['drain']):
        raise StreamGap('retained partial prefix page changed source or scope')
    binding = (*_ROUND_START_BINDING, 'native_session', 'native_process_created_filetime',
               'source_build', 'damage_settlement_scope')
    optional_binding = ()
    if platform == 'android':
        # Android admission derives process/root ownership from its independent
        # guard, not Windows-only fields a host may have decorated onto marks.
        optional_binding = ('native_generation', 'native_session', 'native_process_created_filetime', 'source_build')
        binding = tuple(key for key in binding if key not in optional_binding)
    records, cursor, size = [], after, 0
    import json
    if len(tx['pages']) > (_ROUND_START_PREFIX_LIMIT + _PENDING_SCOPE_PAGE_SIZE - 1) // _PENDING_SCOPE_PAGE_SIZE:
        raise StreamGap('retained partial prefix exceeds page budget')
    for page in tx['pages']:
        if (not isinstance(page, dict) or set(page) != {'after', 'through', 'batch'}
                or type(page['after']) is not int or type(page['through']) is not int
                or page['after'] != cursor or not cursor < page['through'] <= min(cursor + _PENDING_SCOPE_PAGE_SIZE, through)):
            raise StreamGap('invalid retained partial prefix page range')
        batch = page['batch']
        if (not isinstance(batch, dict) or batch.get('error') or batch.get('stopped') or batch.get('retry')
                or 'active' in batch and (type(batch['active']) is not int or batch['active'] != 0)
                or 'active_hooks' in batch and batch['active_hooks'] != []):
            raise StreamGap('retained partial prefix page is unavailable')
        contract.validate_binding(sample, batch)
        _, page_identity = _pending_scope_identity(sample, batch, read=True, require_match=False)
        if (page_identity != identity or not _retained_capability_matches(reference, batch)
                or any((key in batch) != (key in reference)
                or not NativePcBinding._same(batch.get(key), reference.get(key)) for key in binding)):
            raise StreamGap('retained partial prefix page changed source or scope')
        if any(key in batch and key in reference and not NativePcBinding._same(batch[key], reference[key])
               for key in optional_binding):
            raise StreamGap('retained partial prefix page changed source or scope')
        events = batch.get('events')
        if not isinstance(events, list) or len(events) != page['through'] - cursor:
            raise StreamGap('incomplete retained partial prefix')
        records.extend(events)
        cursor = page['through']
    try:
        # The raw pages already contain every record; serializing both the
        # pages and drain.events counted the same evidence twice and rejected
        # real 5k-20k record prefixes at the byte budget.
        size = len(json.dumps(tx['pages'], ensure_ascii=True, allow_nan=False).encode('utf-8'))
    except (TypeError, ValueError, OverflowError) as exc:
        raise StreamGap('invalid retained partial prefix JSON') from exc
    if cursor != through or size > _PENDING_SCOPE_BYTES or not records:
        raise StreamGap('retained partial prefix does not reach its watermark')
    scope = tuple(identity[0][key] for key in ('scope_key', 'phase', 'round'))
    mode = identity[4]
    owner = _retained_partial_scope_owner(tx['previous'], sample) if tx['version'] == 2 else None
    old_scope = tuple(owner[0][key] for key in ('scope_key', 'phase', 'round')) if owner is not None else None
    old_mode = owner[4] if owner is not None else None
    split = _retained_scope_split(records, identity, owner)
    if split == -1:
        allowed = {scope} | ({old_scope} if old_scope is not None else set())
        failed = next((number, record) for number, record in enumerate(records, after + 1)
                      if _retained_event_identity(record) not in allowed)
        raise _annotate_partial_prefix_failure(
            StreamGap('retained partial event has a different sequence/scope/clock'), failed[1],
            number=failed[0], after=after, through=through, records=records, frame=-1, when=-1,
            sample=sample, evidence=evidence, identity=identity, scope=scope)
    if split == len(records):
        # Only the accepted owner's delayed tail is retained. Its clock cannot
        # bound a new window that has not produced its first record yet, so
        # keep the owner open and retry instead of installing an empty window
        # whose clock would reject the new round's first hit.
        raise ObserverReadRetry('retained prefix awaits its current-scope head')
    old_frame = old_when = frame = when = -1
    for number, record in enumerate(records, after + 1):
        in_old = number - after - 1 < split
        if in_old:
            expected, expected_mode = old_scope, old_mode
            accounts, expected_scope = owner, old_scope
            lower_frame, lower_time = old_frame, old_when
        else:
            expected, expected_mode = scope, mode
            accounts, expected_scope = identity, scope
            lower_frame, lower_time = frame, when
        stamp = record.get('native_autochess_scope') if isinstance(record, dict) else None
        if (not isinstance(record, dict) or type(record.get('sequence')) is not int or record['sequence'] != number
                or type(record.get('frame')) is not int or record['frame'] < max(lower_frame, 0)
                or not _round_start_time(record.get('game_time')) or record['game_time'] < max(lower_time, 0)
                or record['frame'] == lower_frame and record['game_time'] != lower_time
                # The owner's delayed tail keeps its own capture-time clock; a
                # later scope may even run a smaller clock. Only the current
                # head is bounded by this independent window.
                or not in_old and (record['frame'] > sample['frame'] or record['game_time'] > sample['game_time']
                    or record['frame'] == sample['frame'] and record['game_time'] != sample['game_time'])):
            raise _annotate_partial_prefix_failure(
                StreamGap('retained partial event has a different sequence/scope/clock'), record,
                number=number, after=after, through=through, records=records,
                frame=lower_frame, when=lower_time,
                sample=sample, evidence=evidence, identity=accounts, scope=expected_scope)
        if (_retained_event_identity(record) != expected
                or (stamp or {}).get('collection_mode') != expected_mode):
            raise _annotate_partial_prefix_failure(
                StreamGap('retained partial event has a different sequence/scope/clock'), record,
                number=number, after=after, through=through, records=records,
                frame=lower_frame, when=lower_time,
                sample=sample, evidence=evidence, identity=accounts, scope=expected_scope)
        if in_old:
            old_frame, old_when = record['frame'], record['game_time']
        else:
            frame, when = record['frame'], record['game_time']
    if not _retained_match(reference, evidence['drain'].get('events'), records):
        raise StreamGap('retained partial drain differs from its raw pages')
    head = records[split]
    # The new stream skips every retained tail record as an ordered receipt and
    # starts reducing at the head, so its baseline is the last skipped sequence
    # (``records[split - 1]``, whose sequence is ``after + split``).
    baseline = after + split
    return dict(after=baseline, frame=head['frame'], game_time=head['game_time'],
                events=deepcopy(records), old_through=baseline if split else None,
                retained_after=after if split else None)


def _prepare_reset_point(previous, accepted_mark, sample, evidence):
    """Only close an old PC tail. PREPARE is not an origin for the next fight."""
    before, mark = evidence['before'], evidence['after']
    point = mark['autochess_prepare_reset']
    keys = {*_ROUND_START_BINDING, 'version', 'source_method', 'frame', 'game_time',
            'native_fixed_time', 'sequence', 'epoch', 'active', 'previous_clock',
            'phase', 'round', 'match_key', 'scope_key', 'collection_mode'}
    old = _autochess_scope_accounts(previous['autochess_context'])
    current = _autochess_scope_accounts(sample['autochess_context'], phases=(3,))
    if (set(evidence) != {'before', 'after', 'sequence'}
            or sample['battle_metadata']['platform'] != 'native_pc'
            or old[1:] != current[1:] or current[0]['round'] != old[0]['round'] + 1
            or not isinstance(point, dict) or set(point) != keys
            or type(point['version']) is not int or point['version'] != 1
            or point['source_method'] != 'BattleController.ClearRunTimeData'
            or type(point['frame']) is not int or point['frame'] != 0
            or not _round_start_time(point['game_time']) or point['game_time'] != 0
            or point['native_fixed_time'] != '0' or not _valid_previous_clock(point['previous_clock'])
            or type(point['active']) is not int or point['active'] != 0
            or not _round_start_integer(point['epoch']) or not _round_start_integer(point['sequence'])
            or point['epoch'] <= accepted_mark['epoch'] or point['sequence'] != evidence['sequence']
            or not NativePcBinding._same(before.get('autochess_prepare_reset'), point)
            or any(not NativePcBinding._same(point[k], current[0][k]) for k in ('scope_key','phase','round'))
            or point['match_key'] != current[1] or point['collection_mode'] != current[4]
            or any(fence['sequence'] != point['sequence'] or fence['epoch'] < point['epoch']
                   or any(not NativePcBinding._same(point[k], fence[k]) for k in _ROUND_START_BINDING)
                   for fence in (before, mark))):
        raise ValueError('invalid PREPARE closing fence')
    return point


def verified_scope_reset_tail_origin(previous, accepted_mark, sample, origin_evidence, *, after, previous_cursor=None):
    """Validate the old-clock closing side of a retained producer zero fence."""
    try:
        mark = origin_evidence['after']
        if 'autochess_prepare_reset' in mark:
            point = _prepare_reset_point(previous, accepted_mark, sample, origin_evidence)
        else:
            drained = origin_evidence['drain']
            point = drained['autochess_round_start']
            if (point.get('version') != 3 or not _valid_round_start_point(point)
                    or verified_autochess_round_start(sample, drained, mark) is None):
                raise ValueError('invalid reset origin')
        if (not _round_start_integer(after) or not after < point['sequence'] <= origin_evidence['sequence']
                or previous['state'] != 2 or sample['state'] != 2):
            raise ValueError('invalid reset origin')
        origin = accepted_mark if previous_cursor is None else previous_cursor['origin_mark']
        old_contract, new_contract = contract_for(sample=previous), contract_for(sample=sample)
        old_contract.validate_binding(previous, origin)
        new_contract.validate_binding(sample, mark)
        if type(old_contract) is not type(new_contract):
            raise ValueError('reset changed transport contract')
        keys = ('native_process_pid', 'native_stage_id', 'native_identity', 'source_build')
        if (any(origin.get(key) != mark.get(key) for key in keys)
                or type(origin.get('native_generation')) is not int
                or point['native_generation'] != origin['native_generation'] + 1
                or point['epoch'] < accepted_mark['epoch']
                or previous['battle_metadata']['platform'] != sample['battle_metadata']['platform']):
            raise ValueError('reset changed source ownership')
        if isinstance(new_contract, NativePcProbeContract):
            old_guard, new_guard = previous['native_window_guard'], sample['native_window_guard']
            if (_native_pc_mark_binding_valid(previous, origin) is not True
                    or _native_pc_mark_binding_valid(sample, mark) is not True
                    or new_guard['battle_serial'] != old_guard['battle_serial'] + 1
                    or new_guard['process_instance_before'] != old_guard['process_instance_before']
                    or new_guard['after']['native_identity'] != old_guard['after']['native_identity']):
                raise ValueError('reset lacks an independent serial transition')
        else:
            # Android's independent root/window guard has no Windows serial.
            # Its boot/PID/root session remains the same across a clock reset.
            if (not isinstance(new_contract, MuMuAutoChessProbeContract)
                    or previous.get('native_session', previous.get('session'))
                       != sample.get('native_session', sample.get('session'))):
                raise ValueError('reset changed Android process/root identity')
        lower = previous if previous_cursor is None else previous_cursor
        closing = point['previous_clock']
        if (closing['frame'] < lower['frame'] or closing['game_time'] < lower['game_time']
                or closing['frame'] == lower['frame'] and closing['game_time'] != lower['game_time']):
            raise ValueError('reset closing clock precedes accepted records')
        return point
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise StreamGap('invalid retained reset combat tail') from error


def _tail_page_digest(records):
    return sha256(json.dumps(records, sort_keys=True, ensure_ascii=True, allow_nan=False,
                             separators=(',', ':')).encode('ascii')).hexdigest()


class ScopeTailBudgetExceeded(StreamGap):
    """The complete successor-tail envelope exceeds the journal byte budget."""


def compact_scope_tail_pages(pages, through):
    """Keep each source page's own digest where the drain already carries its records."""
    compact = []
    for page in pages:
        overlap = max(0, min(page['through'], through) - page['after'])
        batch = page['batch']
        events = batch['events']
        compact.append(dict(page, prefix_sha256=_tail_page_digest(events[:overlap]),
                            batch=dict(batch, events=events[overlap:])))
    return compact


def retained_successor_head(sample, evidence):
    """Recover a current combat suffix from the actual pages of an admitted split."""
    try:
        return _retained_successor_head(sample, evidence)
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OverflowError):
        # Only the optional continuation failed. The old reducer already
        # proved its independent short read and still owns that ACK.
        return None


def _retained_successor_head(sample, evidence):
    tx = evidence['scope_successor_tail']
    closing = evidence['after']
    publication = closing.get('native_publication')
    split = evidence['sequence']
    if ('window_pages' not in tx or 'reset_origin' in tx
            or (sample.get('battle_metadata') or {}).get('platform') != 'native_pc'
            or not isinstance(publication, dict) or publication.get('kind') != 'sampling_checkpoint'
            or publication.get('sequence') != closing['sequence']
            or not all(isinstance(publication.get(key), str) and publication[key]
                       for key in ('token', 'sample_request', 'sampling_serial'))
            or not tx['after'] < split < closing['sequence']):
        return None
    from native_pc.native_hook_source import NativeHookEventProbe
    NativeHookEventProbe._validated_publication_token(closing)
    for page in (*tx['pages'], *tx['window_pages']):
        start, end, batch = page['after'], page['through'], page['batch']
        if (any(type(batch.get(key)) is not int or batch[key] != expected for key, expected in
                (('after', start), ('through', end), ('sequence', closing['sequence'])))
                or not NativePcBinding._same(batch.get('native_publication'), publication)):
            return None
    pages, records = [], []
    for page in tx['window_pages']:
        start, end, batch = page['after'], page['through'], page['batch']
        if tx['version'] == 2:
            offset = max(0, min(end, split) - start)
            prefix = evidence['drain']['events'][start - tx['after']:start - tx['after'] + offset]
            if page['prefix_sha256'] != _tail_page_digest(prefix):
                return None
            batch = dict(batch, events=prefix + batch['events'])
        pages.append(dict(after=start, through=end, batch=batch))
        records.extend(batch['events'])
    # A prior short read can end only the old owner's stream. Keep the full
    # pages' original request bounds, including all records below the split.
    old = dict(sample=tx['previous_sample'],
               mark=(tx.get('previous_cursor') or {}).get('origin_mark', tx['accepted_mark']))
    contract = contract_for(sample=sample)
    prefix = dict(version=2, after=tx['after'], previous=old, pages=pages)
    if len(json.dumps(prefix, ensure_ascii=True, allow_nan=False)) > _PENDING_SCOPE_BYTES:
        return None
    head = dict(before=evidence['before'], after=closing, sequence=closing['sequence'],
                drain=dict(pages[-1]['batch'], events=records, probe_contract=contract.describe()),
                partial_scope_prefix=prefix, scope_successor_head=split)
    checked = verified_partial_scope_prefix(sample, head, previous_sequence=tx['after'], accepted_owner=old)
    return head if checked['old_through'] == split else None


def verified_scope_successor_tail(previous, accepted_mark, sample, evidence, *, previous_sequence=None,
                                  previous_cursor=None, closed_reset=False, _partition=False):
    """Prove a retained old-combat prefix under a real later scope window.

    The successor sample is an upper bound, never an old-scope snapshot.
    """
    from types import SimpleNamespace
    from event_stream import baseline_barrier
    import json
    try:
        if closed_reset:
            # The pages span both clock domains. The old owner comes exclusively
            # from the consumer; the outer zero fence supplies the new origin.
            prefix = evidence['closed_reset_prefix']
            if not isinstance(prefix, dict) or set(prefix) != {'version', 'after', 'pages'}:
                raise ValueError('invalid closed reset prefix')
            tx = dict(prefix, previous_sample=previous, accepted_mark=accepted_mark, reset_origin=evidence)
            if previous_cursor is not None:
                tx['previous_cursor'] = previous_cursor
        else:
            tx = evidence['scope_successor_tail']
        required = {'version', 'after', 'pages', 'previous_sample', 'accepted_mark'}
        if (not isinstance(tx, dict) or not required <= set(tx)
                or set(tx) - required - {'window_pages', 'previous_cursor', 'reset_origin'}
                or type(tx['version']) is not int or tx['version'] not in (1, 2)
                or closed_reset and tx['version'] != 1 or tx['previous_sample'] != previous
                or tx['accepted_mark'] != accepted_mark or not isinstance(tx['pages'], list)):
            raise ValueError('invalid successor tail transaction')
        after, through = tx['after'], evidence['sequence']
        compact = tx['version'] == 2
        resetting = 'reset_origin' in tx
        if (not _round_start_integer(after) or not _round_start_integer(through)
                or not after < through <= after + _ROUND_START_PREFIX_LIMIT
                or previous_sequence is not None and previous_sequence != after
                or previous['state'] != 2 or sample['state'] != 2
                or not resetting and (previous['native_session'] != sample['native_session']
                    or tuple(previous['battle_identity']) != tuple(sample['battle_identity']))
                or previous['autochess_context']['identity'] == sample['autochess_context']['identity']
                or not resetting and (sample['frame'] < previous['frame'] or sample['game_time'] < previous['game_time']
                    or sample['frame'] == previous['frame'] and sample['game_time'] != previous['game_time'])):
            raise ValueError('successor tail changed accepted battle or clock')
        contract = contract_for(sample=sample, descriptor=evidence['drain'].get('probe_contract'))
        if not isinstance(contract, (NativePcProbeContract, MuMuAutoChessProbeContract)):
            raise ValueError('unsupported successor tail contract')
        origin_mark = accepted_mark
        lower_frame, lower_time = previous['frame'], previous['game_time']
        if previous_cursor is not None:
            if (not isinstance(previous_cursor, dict)
                    or set(previous_cursor) != {'sequence', 'frame', 'game_time', 'origin_mark'}
                    or tx.get('previous_cursor') != previous_cursor
                    or type(previous_cursor['sequence']) is not int or previous_cursor['sequence'] != after
                    or type(previous_cursor['frame']) is not int or previous_cursor['frame'] < lower_frame
                    or not _round_start_time(previous_cursor['game_time']) or previous_cursor['game_time'] < lower_time
                    or previous_cursor['frame'] == lower_frame and previous_cursor['game_time'] != lower_time
                    or type(accepted_mark.get('sequence')) is not int or accepted_mark['sequence'] < after):
                raise ValueError('successor tail changed the accepted event cursor')
            origin_mark = previous_cursor['origin_mark']
            lower_frame, lower_time = previous_cursor['frame'], previous_cursor['game_time']
            contract.validate_binding(sample, accepted_mark)
        elif 'previous_cursor' in tx:
            raise ValueError('successor tail cursor has no accepted owner')
        origin_sequence = baseline_barrier(origin_mark, previous, origin_mark, contract=contract)
        if (origin_sequence > after or previous_cursor is None and origin_sequence != after):
            raise ValueError('successor tail lost accepted origin')
        reset_point = None
        if resetting:
            reset = tx['reset_origin']
            if reset['before'] != evidence['before'] or reset['after'] != evidence['after']:
                raise ValueError('reset origin changed the current independent window')
            reset_point = verified_scope_reset_tail_origin(previous, accepted_mark, sample, reset,
                after=after, previous_cursor=previous_cursor)
        context, sequence = verified_autochess_event_window(sample, evidence['before'], evidence['after'],
            anchor=sample.get('autochess_snapshot_anchor', sample))
        window_through = sequence
        if context != sample['autochess_context'] or through > window_through:
            raise ValueError('successor tail changed current window')
        keys = ('native_session', 'source_build', 'native_generation', 'native_process_pid',
                'native_process_created_filetime', 'native_identity', 'native_stage_id', 'damage_settlement_scope')
        def different_binding(reference, payload):
            if not _retained_capability_matches(reference, payload):
                return True
            optional = () if isinstance(contract, NativePcProbeContract) else (
                'native_session', 'source_build', 'native_generation', 'native_process_created_filetime')
            return any((key in reference) != (key in payload)
                       or key in reference and payload[key] != reference[key]
                       for key in keys if key not in optional) or any(
                           key in reference and key in payload and reference[key] != payload[key]
                           for key in optional)
        reference = evidence['after'] if resetting else accepted_mark
        old_quality = accepted_mark.get('damage_settlement_scope')
        new_quality = evidence['after'].get('damage_settlement_scope')
        # The producer can reset per-round quality on a continuous clock. A
        # one-step reset does not change the retained events' admission owner.
        # The producer identity, both quiet fences, every page and the actual
        # old-then-current event stamps are still checked below.
        if (not resetting and _round_start_integer(old_quality) and _round_start_integer(new_quality)
                and new_quality == old_quality + 1
                and context['round'] == previous['autochess_context']['round'] + 1):
            reference = dict(accepted_mark, damage_settlement_scope=new_quality)
        for fence in (evidence['before'], evidence['after']):
            if (type(fence.get('active')) is not int or fence.get('active') != 0 or fence.get('active_hooks') != []
                    or fence.get('terminal_boundary') is not None
                    or 'native_battle_state' in fence and (type(fence['native_battle_state']) is not int or fence['native_battle_state'] != 2)
                    or type(fence.get('epoch')) is not int or fence['epoch'] <= accepted_mark['epoch']
                    or different_binding(reference, fence)):
                raise ValueError('successor tail changed source boundary')
        if len(json.dumps(evidence, ensure_ascii=True, allow_nan=False)) > _PENDING_SCOPE_BYTES:
            raise ScopeTailBudgetExceeded('successor tail exceeds byte budget')
        if compact:
            drain_records = evidence['drain']['events']
            if not isinstance(drain_records, list) or len(drain_records) != through - after:
                raise ValueError('successor tail drain does not cover its cursor range')
        page_fields = {'after', 'through', 'batch', 'prefix_sha256'} if compact else {'after', 'through', 'batch'}
        def read_pages(pages, end):
            records, cursor = [], after
            if not isinstance(pages, list) or not pages or len(pages) > (_ROUND_START_PREFIX_LIMIT + _PENDING_SCOPE_PAGE_SIZE - 1) // _PENDING_SCOPE_PAGE_SIZE:
                raise ValueError('successor tail page budget')
            for page in pages:
                if (not isinstance(page, dict) or set(page) != page_fields
                        or type(page['after']) is not int or page['after'] != cursor
                        or type(page['through']) is not int
                        or not cursor < page['through'] <= min(cursor + _PENDING_SCOPE_PAGE_SIZE, end)):
                    raise ValueError('successor tail page gap')
                batch = page['batch']
                if compact:
                    stop = max(cursor, min(page['through'], through))
                    prefix = drain_records[cursor - after:stop - after]
                    if (page['prefix_sha256'] != _tail_page_digest(prefix)
                            or not isinstance(batch['events'], list)):
                        raise ValueError('successor tail differs from its acquired page')
                    batch = dict(batch, events=prefix + batch['events'])
                if (not isinstance(batch, dict) or not isinstance(batch.get('events'), list)
                        or batch.get('error') or batch.get('stopped') or batch.get('retry')
                        or 'active' in batch and (type(batch['active']) is not int or batch['active'] != 0)
                        or batch.get('active_hooks', []) != []
                        or len(batch['events']) != page['through'] - cursor
                        or different_binding(evidence['after'], batch)):
                    raise ValueError('successor tail unavailable or changed page')
                if resetting:
                    if ('autochess_prepare_reset' in reference and not NativePcBinding._same(
                            batch.get('autochess_prepare_reset'), reset_point)):
                        raise ValueError('PREPARE closing fence changed between pages')
                    contract.validate_binding(sample, batch)
                else:
                    contract.validate_batch(sample, page['through'], batch,
                        stream=SimpleNamespace(sequence=cursor, baseline_sequence=cursor, received={}))
                records.extend(batch['events'])
                cursor = page['through']
            if cursor != end:
                raise ValueError('successor tail incomplete prefix')
            return records
        records = read_pages(tx['pages'], through)
        window_records = read_pages(tx['window_pages'], window_through) if 'window_pages' in tx else records
        if ('window_pages' not in tx and through != window_through
                or not closed_reset and not _retained_match(reference, evidence['drain'],
                    dict(tx['pages'][-1]['batch'], events=records, probe_contract=contract.describe()))):
            raise ValueError('successor tail incomplete window')
        from autochess_context import native_autochess_event_identity
        old = previous['autochess_context']
        identity = old['identity']
        scope = tuple(identity[key] for key in ('scope_key', 'phase', 'round'))
        current_identity = sample['autochess_context']['identity']
        current_scope = tuple(current_identity[key] for key in ('scope_key', 'phase', 'round'))
        frame, when, old_through, suffix = lower_frame, lower_time, after, False
        for number, record in enumerate(window_records, after + 1):
            if resetting and number == reset_point['sequence'] + 1:
                frame, when = 0, 0
            identity_at_record = native_autochess_event_identity(record)
            if resetting:
                before_zero = number <= reset_point['sequence']
                expected_scope = scope if before_zero else current_scope
                if identity_at_record != expected_scope:
                    if closed_reset:
                        owner = old if before_zero else sample['autochess_context']
                        raise _annotate_partial_prefix_failure(
                            StreamGap('retained partial event has a different sequence/scope/clock'), record,
                            number=number, after=after, through=window_through, records=window_records,
                            frame=frame, when=when, sample=sample, evidence=evidence,
                            identity=_autochess_scope_accounts(owner, require_match=False, phases=None),
                            scope=expected_scope, scope_mismatch=True)
                    raise ValueError('reset prefix crosses an unproved clock/scope boundary')
            if identity_at_record == current_scope:
                suffix = True
            elif identity_at_record != scope or suffix:
                raise ValueError('successor tail is not an old-then-current prefix')
            else:
                old_through = number
            upper = reset_point['previous_clock'] if resetting and not suffix else sample
            if (type(record.get('sequence')) is not int or record['sequence'] != number
                    or record['native_autochess_scope'].get('collection_mode') != (
                        sample['autochess_context']['collection_mode'] if suffix else old['collection_mode'])
                    or type(record.get('frame')) is not int or not frame <= record['frame'] <= upper['frame']
                    or not _round_start_time(record.get('game_time')) or not when <= record['game_time'] <= upper['game_time']
                    or record['frame'] == frame and record['game_time'] != when
                    or record['frame'] == upper['frame'] and record['game_time'] != upper['game_time']):
                raise ValueError('successor tail record is not the accepted old scope')
            frame, when = record['frame'], record['game_time']
        if resetting and old_through != reset_point['sequence']:
            raise ValueError('reset tail does not reach the physical old-clock boundary')
        if not after < old_through:
            raise ValueError('successor tail has no old record')
        if closed_reset and not NativePcBinding._same(
                records[old_through - after:], evidence['drain']['autochess_round_start_events']):
            raise ValueError('reset replay differs from independently read suffix')
        if not closed_reset and not _partition and (
                through != old_through or not _retained_match(reference, records, window_records[:through - after])):
            raise ValueError('successor tail must consume exactly the proved old prefix')
        return dict(after=after, through=old_through, records=window_records[:old_through - after],
                    previous_sample=previous, accepted_mark=accepted_mark, origin_mark=origin_mark,
                    upper_clock=reset_point['previous_clock'] if resetting else sample, resetting=resetting)
    except ScopeTailBudgetExceeded:
        raise
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        if closed_reset and isinstance(error, StreamGap):
            raise
        raise StreamGap('invalid retained combat successor tail') from error


def verified_pending_scope_start(sample, evidence, *, previous_sequence=None):
    """Validate a recorded positive-time anchor and every retained prefix page.

    Raw source and independent snapshot fences are rechecked during replay; no
    consumer-only start/complete/initial-skill field is accepted as evidence.
    """
    transaction = evidence.get('pending_scope_start') if isinstance(evidence, dict) else None
    if transaction is None:
        return None
    if (not isinstance(transaction, dict) or set(transaction) != {'version', 'anchor', 'pages'}
            or type(transaction.get('version')) is not int or transaction['version'] != 1
            or not isinstance(transaction['pages'], list)):
        raise StreamGap('invalid pending scope transaction')
    point, identity, contract = _verified_pending_scope_anchor(transaction['anchor'])
    anchor = transaction['anchor']
    expected = 0 if previous_sequence is None else previous_sequence
    if type(expected) is not int or anchor['sequence'] != expected:
        raise StreamGap('pending scope anchor does not match the accepted source cursor')
    if (not isinstance(sample, dict) or sample.get('state') != 2
            or sample.get('native_counter_scope') != 'events_only'):
        raise StreamGap('pending scope release lacks an event-only sample')
    current, through = verified_autochess_event_window(sample, evidence['before'], evidence['after'],
        anchor=sample.get('autochess_snapshot_anchor', sample))
    _, end_identity = _pending_scope_identity(sample, evidence['after'])
    if current != sample.get('autochess_context') or identity != end_identity or through != evidence['sequence']:
        raise StreamGap('pending scope release changed its scope/accounts')
    binding = (*_ROUND_START_BINDING, 'native_session', 'native_process_created_filetime',
               'source_build', 'damage_settlement_scope')
    origin = anchor['after']
    for mark in (evidence['before'], evidence['after']):
        if any((key in origin) != (key in mark) or not NativePcBinding._same(origin.get(key), mark.get(key)) for key in binding):
            raise StreamGap('pending scope release changed its source/generation')
    if (not anchor['sequence'] <= through <= anchor['sequence'] + _ROUND_START_PREFIX_LIMIT
            or evidence['after']['epoch'] < origin['epoch']
            or through > anchor['sequence'] and evidence['after']['epoch'] <= origin['epoch']
            or evidence['before']['epoch'] < origin['epoch']
            or evidence['before']['sequence'] > anchor['sequence'] and evidence['before']['epoch'] <= origin['epoch']
            or sample['frame'] < point['frame'] or sample['game_time'] < point['game_time']):
        raise StreamGap('pending scope release clock or cursor regressed')
    pages, records, cursor, size = transaction['pages'], [], anchor['sequence'], 0
    import json
    try:
        size = len(json.dumps(anchor, ensure_ascii=True, allow_nan=False).encode('utf-8'))
    except (ValueError, TypeError, OverflowError) as exc:
        raise StreamGap('invalid pending scope raw JSON') from exc
    if len(pages) > (_ROUND_START_PREFIX_LIMIT + _PENDING_SCOPE_PAGE_SIZE - 1) // _PENDING_SCOPE_PAGE_SIZE:
        raise StreamGap('pending scope prefix exceeds page budget')
    page_epoch = origin['epoch']
    for page in pages:
        if (not isinstance(page, dict) or set(page) != {'after', 'through', 'batch'}
                or type(page['after']) is not int or type(page['through']) is not int
                or page['after'] != cursor or not cursor < page['through'] <= min(cursor + _PENDING_SCOPE_PAGE_SIZE, through)):
            raise StreamGap('pending scope prefix page range is invalid')
        batch = page['batch']
        if (not isinstance(batch, dict) or batch.get('error') or batch.get('stopped') or batch.get('retry')
                or 'active' in batch and (type(batch['active']) is not int or batch['active'] != 0)
                or 'active_hooks' in batch and batch['active_hooks'] != []):
            raise StreamGap('pending scope prefix page is unavailable or busy')
        contract.validate_binding(sample, batch)
        _, page_identity = _pending_scope_identity(sample, batch, read=True)
        if (page_identity != identity or any((key in batch) != (key in origin)
                or not NativePcBinding._same(batch.get(key), origin.get(key)) for key in binding)):
            raise StreamGap('pending scope prefix page changed source/scope/accounts')
        if 'epoch' in batch:
            epoch = batch['epoch']
            if (not _round_start_integer(epoch) or not page_epoch <= epoch <= evidence['after']['epoch']
                    or epoch <= origin['epoch']):
                raise StreamGap('pending scope page epoch regressed or lacks callback entry')
            page_epoch = epoch
        events = batch.get('events')
        if not isinstance(events, list) or len(events) != page['through'] - cursor:
            raise StreamGap('incomplete pending scope event prefix')
        try:
            size += len(json.dumps(page, ensure_ascii=True, allow_nan=False).encode('utf-8'))
        except (ValueError, TypeError, OverflowError) as exc:
            raise StreamGap('invalid pending scope raw JSON') from exc
        if size > _PENDING_SCOPE_BYTES:
            raise StreamGap('pending scope prefix exceeds byte budget')
        records.extend(events)
        cursor = page['through']
    if cursor != through or size > _PENDING_SCOPE_BYTES:
        raise StreamGap('pending scope prefix does not reach release watermark')
    try:
        wire_size = len(json.dumps(dict(sample=sample, evidence=evidence),
                                   ensure_ascii=True, allow_nan=False).encode('utf-8'))
    except (ValueError, TypeError, OverflowError) as exc:
        raise StreamGap('invalid pending scope transaction JSON') from exc
    if wire_size > _PENDING_SCOPE_BYTES:
        raise StreamGap('pending scope recorded transaction exceeds byte budget')
    from autochess_context import native_autochess_event_identity
    scope = tuple(identity[0][key] for key in ('scope_key', 'phase', 'round'))
    frame, when = point['frame'], point['game_time']
    for number, record in enumerate(records, anchor['sequence'] + 1):
        if (not isinstance(record, dict) or type(record.get('sequence')) is not int or record['sequence'] != number
                or type(record.get('frame')) is not int or not frame <= record['frame'] <= sample['frame']
                or not _round_start_time(record.get('game_time')) or not when <= record['game_time'] <= sample['game_time']
                or record['frame'] == frame and record['game_time'] != when
                or record['frame'] == sample['frame'] and record['game_time'] != sample['game_time']
                or native_autochess_event_identity(record) != scope
                or record['native_autochess_scope'].get('collection_mode') != identity[4]):
            raise StreamGap('pending scope event has a different sequence/scope/capture clock')
        frame, when = record['frame'], record['game_time']
    start_sample = deepcopy(point)
    start_sample['session'] = sample['session']
    start_mark = deepcopy(anchor['after'])
    baseline = deepcopy(anchor['drain'])
    replay = dict(evidence['drain'], events=deepcopy(records))
    if replay.get('events') != evidence['drain'].get('events'):
        raise StreamGap('pending scope published drain differs from its raw pages')
    if replay.get('error') or replay.get('stopped') or replay.get('retry'):
        raise StreamGap('pending scope release drain is unavailable')
    if 'epoch' in replay and (not _round_start_integer(replay['epoch'])
            or not page_epoch <= replay['epoch'] <= evidence['after']['epoch']
            or through > anchor['sequence'] and replay['epoch'] <= origin['epoch']):
        raise StreamGap('pending scope release drain has an invalid callback epoch')
    contract.validate_binding(sample, replay)
    _, read_identity = _pending_scope_identity(sample, replay, read=True)
    if read_identity != identity or any((key in replay) != (key in origin)
            or not NativePcBinding._same(replay.get(key), origin.get(key)) for key in binding):
        raise StreamGap('pending scope release drain changed its source/scope')
    return start_sample, start_mark, baseline, replay


def autochess_round_start_origin(sample):
    """Identify the internal event-only zero clock, regardless of skill proof."""
    if not isinstance(sample, dict):
        return False
    point, context = sample.get('autochess_round_start'), sample.get('autochess_context')
    if (not _valid_round_start_point(point) or not isinstance(context, dict)
            or not isinstance(sample.get('battle_metadata'), dict) or sample.get('state') != 2
            or type(sample.get('frame')) is not int or sample['frame'] != 0
            or not _round_start_time(sample.get('game_time')) or sample['game_time'] != 0
            or sample.get('rows') != [] or sample.get('global_total') is not None or sample.get('global_heal') is not None
            or type(sample.get('autochess_round_start_sequence')) is not int
            or sample['autochess_round_start_sequence'] != point['sequence']
            or not native_autochess_event_baseline(sample)):
        return False
    zero_mark = _round_start_mark(sample, point)
    if autochess_event_mark_context(sample, zero_mark) != context:
        return False
    try:
        _round_start_quality(point['quality'], point['quality'])
        contract_for(sample=sample).validate_binding(sample, zero_mark)
    except StreamGap:
        return False
    return True


def autochess_round_start_live_skill_uids(sample):
    """Return the independently witnessed live data UIDs at zero, or None."""
    if not autochess_round_start_origin(sample):
        return None
    point = sample['autochess_round_start']
    quality = point['quality']
    if quality.get('skill_ready') is not True or quality.get('skill_unknown') is not False:
        return None
    if point['version'] == 1:
        return frozenset() if point['live_character_collection_empty'] is True else None
    live = point['live_character_data_uids']
    return frozenset(live) if live is not None else None


def autochess_round_start_lifecycle_instances(sample):
    """Independent full live-body witness at the original zero boundary."""
    if not autochess_round_start_origin(sample):
        return None
    point = sample['autochess_round_start']
    if sample.get('autochess_lifecycle_baseline_ready') is not True:
        return None
    raw = point.get('lifecycle_baseline')
    if (not isinstance(raw, dict) or raw.keys() != {'version', 'complete', 'frame', 'game_time', 'fixed', 'units', 'character_lifecycle_ready'}
            or type(raw['version']) is not int or raw['version'] != 1 or raw['complete'] is not True
            or raw['character_lifecycle_ready'] is not True or point['quality'].get('character_lifecycle_ready') is not True
            or type(raw['frame']) is not int or raw['frame'] != 0
            or type(raw['game_time']) not in (int, float) or raw['game_time'] != 0 or raw['fixed'] != '0'
            or not isinstance(raw['units'], list) or len(raw['units']) > 128):
        return None
    context = point['native_autochess_context']
    members = {m['data_uid']: m for m in context['memberships']}
    accounts = {p['index']: p['uid'] for p in context['players']}
    uids, instances, result = set(), set(), []
    for row in raw['units']:
        if (not isinstance(row, dict) or row.keys() != {'cid', 'data_uid', 'instance_uid', 'player_index',
                'player_uid', 'player_side', 'inited', 'borned', 'disappeared'}
                or row['inited'] is not True or row['borned'] is not True or row['disappeared'] is not False
                or type(row['data_uid']) is not int or not 0 < row['data_uid'] <= 0xffffffff
                or type(row['instance_uid']) is not int or not 0 < row['instance_uid'] <= 0xffffffff
                or type(row['player_index']) is not int or type(row['player_side']) is not int
                or row['data_uid'] in uids or row['instance_uid'] in instances):
            return None
        member = members.get(row['data_uid'])
        if (not member or member.get('is_token') is not False or member.get('cid') != row['cid']
                or member.get('player_index') != row['player_index'] or member.get('player_side') != row['player_side']
                or accounts.get(row['player_index']) != row['player_uid']):
            return None
        uids.add(row['data_uid']); instances.add(row['instance_uid']); result.append(dict(row))
    return tuple(result)


def autochess_round_start_skill_known(sample):
    """Whether every actor was absent at the independently witnessed zero clock."""
    return autochess_round_start_live_skill_uids(sample) == frozenset()


def settlement_source_quality_clear(payload):
    """Accept legacy absence or a coherent, explicitly empty source declaration."""
    if not any(key in payload for key in _SETTLEMENT_SOURCE_QUALITY_FIELDS):
        return True
    version, unlocalized, issues = (payload.get(key) for key in _SETTLEMENT_SOURCE_QUALITY_FIELDS)
    return type(version) is int and version == 1 and unlocalized is False and type(issues) is list and not issues


def settlement_failure_samples(payload):
    """Validate optional bounded diagnostics without interpreting numeric proof."""
    from autochess_context import native_autochess_event_identity
    version_key, samples_key = 'damage_settlement_failure_samples_version', 'damage_settlement_failure_samples'
    if version_key not in payload and samples_key not in payload:
        return None
    samples = payload.get(samples_key)
    integers = {'sequence', 'frame', 'damage_settlement_scope'}
    numbers = {'game_time', 'hp_before', 'hp_after', 'native_signed_delta', 'native_amount', 'shield_absorbed'}
    strings = {'reason', 'method', 'source', 'target', 'target_uid', 'target_instance', 'nested_detail'}
    booleans = {'shield_unknown', 'nested', 'settlement_ambiguous', 'target_commit_rejected', 'output_ambiguous'}
    fields = integers | numbers | strings | booleans | {'source_character_uid', 'cancel_reason', 'native_autochess_scope'}
    if type(payload.get(version_key)) is not int or payload[version_key] != 1 or type(samples) is not list or len(samples) > 16:
        raise StreamGap('invalid settlement failure samples declaration')
    for point in samples:
        if (not isinstance(point, dict) or not fields <= point.keys() <= fields | {'failure_detail'}
                or any(type(point[key]) is not int or point[key] < 0 for key in integers)
                or any(point[key] is not None and (type(point[key]) not in (int, float)
                        or not isfinite(point[key])) for key in numbers)
                or type(point['game_time']) not in (int, float) or point['game_time'] < 0
                or any(point[key] is not None and (not isinstance(point[key], str) or len(point[key]) > 200)
                       for key in strings)
                or not point['reason'] or any(type(point[key]) is not bool for key in booleans)
                or 'failure_detail' in point and (not isinstance(point['failure_detail'], str)
                                                  or len(point['failure_detail']) > 200)
                or any(point[key] is not None and (type(point[key]) is not int or point[key] < 0)
                       for key in ('source_character_uid', 'cancel_reason'))):
            raise StreamGap('invalid settlement failure sample')
        scope = point['native_autochess_scope']
        if scope is not None:
            if (not isinstance(scope, dict) or type(scope.get('protocol_version')) is not int
                    or scope['protocol_version'] != 1 or scope.get('status') not in ('available', 'unknown')
                    or type(scope.get('verified_same_frame')) is not bool
                    or type(scope.get('frame')) is not int or type(scope.get('game_time')) not in (int, float)
                    or scope.get('frame') != point['frame'] or scope.get('game_time') != point['game_time']):
                raise StreamGap('invalid settlement failure sample scope')
            if (scope['status'] == 'available' and native_autochess_event_identity(point) is None
                    or scope['status'] == 'unknown' and (scope['verified_same_frame'] is not False
                       or not isinstance(scope.get('reason'), str) or not scope['reason'])):
                raise StreamGap('invalid settlement failure sample scope proof')
    return samples


def verified_autochess_settlement_source_issues(sample, payload, *, retired_scopes=None):
    """Validate localized issues against current or receiver-retired scope clocks.

    Retired witnesses are supplied only by the receiver that accepted that
    scope. This does not infer historical identity from a later roster.
    """
    from autochess_context import native_autochess_event_identity

    version, unlocalized, issues = (payload.get(key) for key in _SETTLEMENT_SOURCE_QUALITY_FIELDS)
    if (type(version) is not int or version != 1
            or unlocalized is not False
            or not isinstance(issues, list) or not 0 < len(issues) <= 128
            or not native_autochess_event_baseline(sample)):
        return None
    context = sample['autochess_context']
    mode = context.get('collection_mode')
    if mode not in ('all', 'local'):
        return None
    current = tuple(context['identity'][key] for key in ('scope_key', 'phase', 'round'))
    fields = {'source', 'source_character_uid', 'frame', 'game_time', 'native_autochess_scope'}
    for issue in issues:
        if not isinstance(issue, dict) or issue.keys() != fields:
            return None
        cid, uid, frame, when = (issue[key] for key in ('source', 'source_character_uid', 'frame', 'game_time'))
        identity = native_autochess_event_identity(issue)
        witness = (dict(mode=mode, frame=sample['frame'], game_time=sample['game_time'])
                   if identity == current else (retired_scopes or {}).get(identity))
        if (witness is None
                or not isinstance(cid, str) or len(cid) > 128 or not re.fullmatch(r'(?:char|token)_[A-Za-z0-9_#.-]+', cid)
                or type(uid) is not int or not 0 < uid <= 0xffffffff
                or type(frame) is not int or not 0 <= frame <= witness['frame']
                or not _round_start_time(when) or when > witness['game_time']
                or frame == witness['frame'] and when != witness['game_time']
                or issue['native_autochess_scope'].get('collection_mode') != witness['mode']):
            return None
    return issues


def autochess_root_failure(mark):
    """Preserve the failed native guard when a mark asks the host to retry."""
    diagnostic = mark.get('autochess_binding_diagnostic')
    if not isinstance(diagnostic, dict) or diagnostic.get('status') != 'unavailable':
        return None
    guard, reason = diagnostic.get('guard'), diagnostic.get('reason')
    if not isinstance(guard, str) or not re.fullmatch(r'[a-z_]{1,64}', guard):
        return None
    if not isinstance(reason, str) or not reason.strip():
        return None
    return f'AutoChess {guard}: {reason.strip().splitlines()[0]}'[:200]


_PC_PRODUCER_RETRY_STEPS = (
    'root_identity', 'controller_state', 'stage_metadata', 'closing_guard', 'clock', 'clock_stamp',
)
_PC_PRODUCER_RETRY_GUARDS = (
    'controller_class_unavailable', 'singleton_parent_missing', 'singleton_statics_missing',
    'singleton_empty', 'controller_class_mismatch', 'native_missing', 'native_owner_mismatch',
    'logger_missing', 'logger_class_mismatch', 'logger_owner_mismatch', 'level_missing',
    'level_class_mismatch', 'stats_missing', 'stats_class_mismatch', 'clock_changed',
)


def native_pc_producer_retry_diagnostic(operation, reply):
    """Project a producer retry into fixed labels for the request audit only."""
    if (operation not in ('mark', 'read') or not isinstance(reply, dict)
            or reply.get('error') or reply.get('stopped') or not reply.get('retry')):
        return None
    diagnostic = dict(stage='producer', reason='retry')
    binding = reply.get('autochess_binding_diagnostic')
    if isinstance(binding, dict) and binding.get('status') == 'unavailable':
        step, guard = binding.get('step'), binding.get('guard')
        if type(step) is str and step in _PC_PRODUCER_RETRY_STEPS:
            diagnostic['step'] = step
        if type(guard) is str and guard in _PC_PRODUCER_RETRY_GUARDS:
            diagnostic['guard'] = guard
        if 'step' in diagnostic or 'guard' in diagnostic:
            diagnostic['reason'] = 'binding_unavailable'
            return diagnostic
    if type(reply.get('active')) is int and reply['active'] > 0:
        diagnostic['reason'] = ('callback_pending_at_start'
                                if reply.get('mark_retry_reason') == 'callback_pending_at_start'
                                else 'callback_busy')
    elif operation == 'mark' and type(reply.get('native_frame')) is int:
        diagnostic['reason'] = 'mark_clock_unavailable'
    return diagnostic


def autochess_scope_detail(evidence):
    """Expose failed proof separately from fields that qualify a sample."""
    for name in ('after', 'before'):
        mark = (evidence or {}).get(name) or {}
        context = mark.get('native_autochess_context') or {}
        failure = autochess_root_failure(mark)
        if failure:
            return failure
        diagnostic = mark.get('autochess_binding_diagnostic') or {}
        for report in (context, diagnostic):
            reason = report.get('reason') if isinstance(report, dict) else None
            if isinstance(reason, str) and reason.strip():
                return reason.strip().splitlines()[0][:200]
    return '阶段证据尚未通过采集快照归属校验'


def ready_probe_modes(payload):
    """Retain installation diagnostics, without certifying observed hit coverage."""
    booleans = ('coalesce_enemy_hp', 'trace_hp_context', 'source_character_uid_ready', 'skill_ready',
                'mitigation_ready', 'mitigation_no_event_ready', 'mitigation_factory_ready',
                'enemy_entry_ready', 'enemy_phase_ready', 'enemy_state_ready', 'enemy_max_hp_ready',
                'skill_cast_state_ready', 'autochess_round_start_ready')
    errors = ('source_character_uid_error', 'skill_finish_error', 'mitigation_error',
              'mitigation_no_event_error', 'mitigation_factory_error', 'terminal_error',
              'enemy_entry_error', 'enemy_phase_error', 'enemy_state_error', 'enemy_max_hp_error',
              'stage_object_finish_error', 'skill_cast_state_error', 'autochess_round_start_error')
    result = {key: payload[key] for key in booleans if type(payload.get(key)) is bool}
    if type(payload.get('terminal_read_version')) is int and payload['terminal_read_version'] == 1:
        result['terminal_read_version'] = 1
    if type(payload.get('capture_pause_version')) is int and payload['capture_pause_version'] == 1:
        result['capture_pause_version'] = 1
    result.update({key: payload[key] for key in errors if key in payload
                   and (payload[key] is None or isinstance(payload[key], str))})
    raw = payload.get('mitigation_diagnostics')
    if isinstance(raw, dict):
        numeric = ('formula_scopes', 'formula_candidates', 'formula_missing_pre', 'apply_missing_candidate',
                   'apply_ambiguous_candidate', 'apply_value_mismatch', 'apply_changed_at_leave',
                   'emitted', 'emitted_after_adjustment', 'factory_candidates', 'factory_ambiguous',
                   'factory_emitted', 'unpaired_damage')
        diagnostics = {key: raw[key] for key in numeric if type(raw.get(key)) in (int, float)
                       and 0 <= raw[key] <= 9007199254740991 and isfinite(raw[key])}
        diagnostics.update({key: raw[key] for key in ('no_event_ready', 'factory_ready')
                            if type(raw.get(key)) is bool})
        diagnostics.update({key: raw[key] for key in ('no_event_error', 'factory_error')
                            if key in raw and (raw[key] is None or isinstance(raw[key], str))})
        result['mitigation_diagnostics'] = diagnostics
    return result


@dataclass(frozen=True)
class ProbeContract:
    name: str
    raw_replay: bool = False
    bounded_reads_required: bool = False
    ack_mark_required: bool = False
    strict_quality: bool = False
    strict_batches: bool = False

    def describe(self):
        return {'name': self.name}

    def validate_binding(self, sample, *payloads):
        pass

    def validate_batch(self, sample, through, batch, *, stream=None, require_complete_prefix=False):
        if not (self.strict_batches or require_complete_prefix):
            return
        self.validate_binding(sample, batch)
        if batch.get('error') or batch.get('stopped'):
            return
        events = batch.get('events')
        if not isinstance(events, (list, tuple)):
            raise StreamGap('invalid bounded event batch')
        after = stream.sequence if stream is not None else through
        baseline = stream.baseline_sequence if stream is not None else through
        verified, last_record = after, None
        prior_frame = stream.frame if require_complete_prefix and stream is not None else None
        prior_time = stream.game_time if prior_frame is not None else None
        for event in events:
            if not isinstance(event, dict):
                raise StreamGap('invalid bounded event record')
            number, frame, time = event.get('sequence'), event.get('frame'), event.get('game_time')
            if (type(number) is not int or not 0 <= number <= through
                    or type(frame) is not int or not 0 <= frame <= sample['frame']
                    or type(time) not in (int, float) or not 0 <= time <= sample['game_time']
                    or (frame == sample['frame'] and time != sample['game_time'])):
                raise StreamGap('event record does not match the bounded watermark')
            if last_record is not None:
                previous = last_record['sequence']
                if number < previous or (number == previous and event != last_record):
                    raise StreamGap('event batch is out of order or has a conflicting replay')
            if baseline < number <= after and event != stream.received.get(number):
                raise StreamGap('event replay conflicts with the accepted record')
            if number > verified:
                if number != verified + 1:
                    raise StreamGap('event sequence gap')
                if require_complete_prefix:
                    if prior_frame is not None and (frame < prior_frame or time < prior_time
                            or frame == prior_frame and time != prior_time):
                        raise StreamGap('event batch clock is out of order')
                    prior_frame, prior_time = frame, time
                verified = number
            last_record = event
        if verified != through:
            raise StreamGap('event sequence does not reach the bounded watermark')

    def normalize_quality(self, payload):
        """Normalize declarations only; event records and measured values are untouched."""
        result = dict(payload)
        settlement_failure_samples(payload)
        declared = 'quality_contract_version' in payload
        supported = type(payload.get('quality_contract_version')) is int and payload['quality_contract_version'] == 1
        if declared and not supported:
            raise StreamGap('unsupported event probe quality contract')
        strict = self.strict_quality or declared
        flags = ('damage_unknown', 'engagement_unknown', 'shield_unknown', 'skill_unknown', 'mitigation_unknown')
        for key in flags:
            result[key] = (payload.get(key) is not False if strict else bool(payload.get(key)))
        result['mitigation_ready'] = payload.get('mitigation_ready') is True if strict else payload.get('mitigation_ready') is not False
        return result

    def ack_scope(self, sample, generation):
        metadata = sample.get('battle_metadata') or {}
        return generation, sample.get('native_session', sample.get('session')), metadata.get('source_build')

    def validate_ack_mark(self, sample, mark, sequence):
        self.validate_binding(sample, mark)
        return type(mark.get('sequence')) is int and mark['sequence'] >= sequence

    def terminal_identity_matches(self, sample, boundary):
        try:
            controller, native = sample['battle_identity']
            session_controller, stats, level = map(int, sample['native_session'].rsplit(':', 3)[-3:])
            if session_controller != controller:
                return False
            return (all(expected > 0 and int(boundary[key], 16) == expected for key, expected in
                        (('controller', controller), ('native', native), ('stats', stats), ('level', level)))
                    and int(boundary['logger'], 16) > 0)
        except (KeyError, ValueError, TypeError):
            return False


@dataclass(frozen=True)
class NativePcProbeContract(ProbeContract):
    def validate_binding(self, sample, *payloads):
        metadata = sample.get('battle_metadata') if isinstance(sample, dict) else None
        session = sample.get('native_session', sample.get('session'))
        build = metadata.get('source_build') if isinstance(metadata, dict) else None
        if not isinstance(session, str) or not session or not isinstance(build, str) or not build:
            raise StreamGap('missing native PC battle or build identity')
        if any(not isinstance(payload, dict) or payload.get('native_session') != session
               or payload.get('source_build') != build for payload in payloads):
            raise StreamGap('observer data belongs to a different or unverified native PC battle or build')
        _validate_autochess_scope(sample, payloads, _autochess_scope_key)

    def terminal_identity_matches(self, sample, boundary):
        # Native marks/boundaries must instead carry the checked session/build.
        self.validate_binding(sample, boundary)
        return True


@dataclass(frozen=True)
class NativePcLiveProbeContract(NativePcProbeContract):
    def validate_binding(self, sample, *payloads):
        super().validate_binding(sample, *payloads)
        stage = sample['battle_metadata'].get('stage_id')
        if not isinstance(stage, str) or not stage or any(
                payload.get('native_stage_id') != stage for payload in payloads):
            raise StreamGap('cooperative PC event data belongs to a different or unverified stage')


def _validate_autochess_scope(sample, payloads, scope_key):
    context = sample.get('autochess_context') or {}
    identity = context.get('identity') if context.get('status') in ('available', 'partial') else None
    if identity:
        for payload in payloads:
            raw = (payload.get('native_autochess_context') or {}) if isinstance(payload, dict) else {}
            if (not isinstance(raw, dict) or raw.get('protocol_version') != 1 or raw.get('status') != 'available'
                    or raw.get('verified_same_frame') is not True
                    or scope_key(payload) != identity['scope_key']
                    or raw.get('phase') != identity['phase'] or raw.get('round') != identity['round']
                    or raw.get('match_key') != context.get('match_key')
                    or raw.get('collection_mode') != context.get('collection_mode')):
                raise BarrierBusy('AutoChess identity, phase or round changed before the bounded read')


@dataclass(frozen=True)
class MuMuAutoChessProbeContract(ProbeContract):
    def validate_binding(self, sample, *payloads):
        if not native_autochess_context_bound(sample):
            raise StreamGap('missing bound MuMu AutoChess identity')
        _validate_autochess_scope(sample, payloads, lambda payload: _android_autochess_scope_key(sample, payload))


def android_journal_identity(sample, payload):
    """Independently match the five guarded Android roots, process, stage and clock."""
    if not isinstance(sample, dict) or not isinstance(payload, dict):
        return False
    metadata = sample.get('battle_metadata') or {}
    session = sample.get('native_session', sample.get('session'))
    try:
        controller, native = sample['battle_identity']
        boot, ticks, pid, owner, stats, level = session.rsplit(':', 5)
        roots = payload['native_identity']
        expected = controller, native, sample['observer_logger'], int(stats), int(level)
        fixed = payload['native_fixed_time']
        frame = payload['native_frame']
        return (metadata.get('platform') == 'android' and bool(boot)
                and boot.isascii() and ticks.isdecimal() and int(ticks) > 0
                and type(payload['native_process_pid']) is int and payload['native_process_pid'] == int(pid) > 0
                and 'native_process_created_filetime' not in payload and int(owner) == controller
                and set(roots) == set(NativeJournalBinding._roots)
                and all(type(value) is int and 0x10000 <= value <= 0x7fffffffffff and value % 8 == 0
                        and type(roots[name]) is str and roots[name] == hex(value)
                        for name, value in zip(NativeJournalBinding._roots, expected))
                and payload['native_session'] == session
                and isinstance(metadata['source_build'], str) and metadata['source_build'].startswith('android:')
                and payload['source_build'] == metadata['source_build']
                and type(metadata['stage_id']) is str and bool(metadata['stage_id'])
                and payload['native_stage_id'] == metadata['stage_id']
                and type(payload['native_generation']) is int and 0 <= payload['native_generation'] < 2**53
                and type(frame) is int and 0 <= frame < 2**53
                and type(fixed) is str and re.fullmatch(r'[0-9]{1,19}', fixed) is not None
                and int(fixed) <= 0x7fffffffffffffff
                and ('frame' not in payload or (type(payload['frame']) is int and payload['frame'] == frame))
                and ('game_time' not in payload or (type(payload['game_time']) in (int, float)
                     and payload['game_time'] == int(fixed) / (1 << 32))))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


@dataclass(frozen=True)
class MuMuC8ProbeContract(MuMuAutoChessProbeContract):
    def __deepcopy__(self, memo):
        # Detached capture snapshots must keep the registered immutable profile.
        return self

    def validate_binding(self, sample, *payloads):
        if (any(not android_journal_identity(sample, payload) for payload in payloads)
                or len({payload['native_generation'] for payload in payloads}) > 1):
            raise StreamGap('MuMu 原生事件与独立读取的战局、构建或时钟不匹配')
        if sample.get('autochess_context'):
            super().validate_binding(sample, *payloads)

    def terminal_identity_matches(self, sample, boundary):
        self.validate_binding(sample, boundary)
        return True


MUMU_C8_CONTRACT = MuMuC8ProbeContract('mumu-arm64-c8-v1', True, True, True, True, True)
LEGACY_CONTRACT = ProbeContract('legacy-events')
# Historical MuMu recordings keep their original queue and quality contract.
MUMU_CONTRACT = ProbeContract('frida-events-v1', strict_quality=True)
NATIVE_PC_CONTRACT = NativePcProbeContract('native-pc-frida-v1', True, True, True, True, True)
NATIVE_PC_LIVE_CONTRACT = NativePcLiveProbeContract('native-pc-live-v1', True, True, True, True, True)
MUMU_AUTOCHESS_CONTRACT = MuMuAutoChessProbeContract(
    'mumu-autochess-frida-v1', True, True, True, False, True)
_CONTRACTS = {c.name: c for c in (LEGACY_CONTRACT, MUMU_CONTRACT, NATIVE_PC_CONTRACT,
                                  NATIVE_PC_LIVE_CONTRACT, MUMU_AUTOCHESS_CONTRACT, MUMU_C8_CONTRACT)}


def _validate_contract(contract):
    flags = (contract.raw_replay, contract.strict_batches, contract.bounded_reads_required,
             contract.ack_mark_required, contract.strict_quality)
    if any(type(value) is not bool for value in flags):
        raise ValueError('event probe contract capabilities must be booleans')
    # The base validator compares a replay against EventStream.received. Raw
    # replay storage and strict batch comparison must therefore be selected
    # together: neither silent skipping nor dict-vs-normalized-tuple conflicts.
    if contract.raw_replay != contract.strict_batches:
        raise ValueError('raw replay and strict batches must be enabled together')


def register_contract(contract):
    """Register a host-owned provider profile before acquisition/replay starts.

    New providers can instead reuse a public profile. Wire payloads cannot
    register profiles or replace a built-in profile with weaker validation.
    """
    if not isinstance(contract, ProbeContract) or not isinstance(contract.name, str) or not contract.name:
        raise ValueError('a named ProbeContract is required')
    _validate_contract(contract)
    previous = _CONTRACTS.get(contract.name)
    if previous is not None and previous is not contract:
        raise ValueError('event probe contract name is already registered')
    _CONTRACTS[contract.name] = contract
    return contract


def contract_for(probe=None, sample=None, descriptor=None):
    """Only this boundary knows old source labels; payloads cannot weaken PC proof."""
    contract = getattr(probe, 'contract', None)
    if isinstance(contract, ProbeContract) and _CONTRACTS.get(contract.name) is not contract:
        raise StreamGap('unregistered host event probe contract')
    if not isinstance(contract, ProbeContract):
        if descriptor is not None:
            if not isinstance(descriptor, dict) or set(descriptor) != {'name'} or descriptor.get('name') not in _CONTRACTS:
                raise StreamGap('unsupported event probe contract')
            contract = _CONTRACTS[descriptor['name']]
        else:
            contract = LEGACY_CONTRACT
    try:
        _validate_contract(contract)
    except ValueError as exc:
        raise StreamGap(str(exc)) from exc
    metadata = sample.get('battle_metadata') if isinstance(sample, dict) else None
    if isinstance(metadata, dict) and metadata.get('platform') == 'native_pc':
        # Includes old recordings and test providers without an explicit host
        # contract. No producer field can downgrade the established PC checks.
        if isinstance(contract, NativePcProbeContract):
            if not all((contract.raw_replay, contract.bounded_reads_required, contract.ack_mark_required,
                        contract.strict_quality, contract.strict_batches)):
                raise StreamGap('native PC probe contract cannot weaken verified proof')
            return contract
        return NATIVE_PC_CONTRACT
    if contract is MUMU_C8_CONTRACT:
        if isinstance(metadata, dict) and metadata.get('platform') != 'android':
            raise StreamGap('MuMu 原生采集缺少 Android 身份')
        return contract
    if (isinstance(metadata, dict) and metadata.get('platform') == 'android'
            and native_autochess_context_bound(sample)):
        return MUMU_AUTOCHESS_CONTRACT
    return contract


_ATOMIC_PUBLICATION_PAGE_EVENTS = 512
_ATOMIC_PUBLICATION_PAGES = 256
_ATOMIC_PUBLICATION_BYTES = 32 * 1024 * 1024


def atomic_publication_supports_pages(mark):
    publication = mark.get('native_publication')
    return (atomic_hp_settlement_capability(mark) is not None
            and isinstance(publication, dict) and type(publication.get('bounded_read_version')) is int
            and publication['bounded_read_version'] == 1 and isinstance(publication.get('token'), str))


def read_atomic_publication_pages(request, operation, after, through, publication):
    """Assemble one bounded v8 prefix from the same immutable publication."""
    if (type(after) is not int or type(through) is not int
            or not 0 <= after <= through or through - after > _ROUND_START_PREFIX_LIMIT):
        raise StreamGap('invalid bounded atomic HP publication range')
    cursor = after
    events, contexts = [], []
    envelope = None
    size = 0
    token = publication['token']
    terminal = operation == 'terminal_read'
    for _ in range(_ATOMIC_PUBLICATION_PAGES):
        requested = min(cursor + _ATOMIC_PUBLICATION_PAGE_EVENTS, through)
        options = dict(publication_token=token, bounded_read_version=1)
        if terminal:
            options['terminal_through'] = through
        page = request(operation, after=cursor, through=requested, **options)
        if isinstance(page, dict) and page.get('retry') and not (page.get('error') or page.get('stopped')):
            retry = TerminalReadRetry if terminal else ObserverReadRetry
            raise retry('bounded atomic HP publication page is unavailable')
        if (atomic_hp_settlement_capability(page) is None or page.get('error') or page.get('stopped')
                or not NativePcBinding._same(page.get('bounded_read_version'), 1)
                or not NativePcBinding._same(page.get('native_publication'), publication)
                or not NativePcBinding._same(page.get('after'), cursor)
                or type(page.get('through')) is not int
                or not cursor <= page['through'] <= requested
                or (cursor < through and page['through'] == cursor)
                or not isinstance(page.get('events'), list) or not isinstance(page.get('hp_context'), list)
                or len(page['events']) != page['through'] - cursor):
            raise StreamGap('bounded atomic HP publication page changed its source or range')
        if any(not isinstance(event, dict) or not NativePcBinding._same(event.get('sequence'), sequence)
               for sequence, event in enumerate(page['events'], cursor + 1)):
            raise StreamGap('bounded atomic HP publication page is not contiguous')
        evidence = {key: value for key, value in page.items()
                    if key not in ('after', 'through', 'events', 'hp_context', 'bounded_read_version')}
        if envelope is None:
            envelope = evidence
        elif not NativePcBinding._same(evidence, envelope):
            raise StreamGap('bounded atomic HP publication page changed its watermark or quality')
        size += len(json.dumps(page['events'], ensure_ascii=True, allow_nan=False, separators=(',', ':')))
        size += len(json.dumps(page['hp_context'], ensure_ascii=True, allow_nan=False, separators=(',', ':')))
        if size > _ATOMIC_PUBLICATION_BYTES:
            raise StreamGap('bounded atomic HP publication exceeds the prefix byte budget')
        events.extend(page['events'])
        contexts.extend(page['hp_context'])
        cursor = page['through']
        if cursor == through:
            return dict(envelope, after=after, through=through, events=events, hp_context=contexts)
    raise StreamGap('bounded atomic HP publication exceeds the page limit')


def acquire_native_terminal_tail(observer, raw_request, after, *, deadline=None, page_atomic=False):
    """Read one replayable final prefix under two identical real destroy fences."""
    observer.last_terminal_response = None
    observer.last_terminal_batch = None
    options = observer._mark_options()
    def request(operation, **arguments):
        timeout = observer.terminal_mark_timeout
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TerminalReadRetry('terminal tail read admission budget expired')
            timeout = min(timeout, remaining)
        return raw_request(operation, timeout=timeout, **arguments)
    raw = request('mark', **options)
    observer.last_terminal_response = deepcopy(raw)
    opening = observer.binding.bind_terminal_tail_mark(raw, after)
    through = opening['terminal_boundary']['sequence']
    publication = opening.get('native_publication')
    token = ({'publication_token': publication['token']}
             if isinstance(publication, dict) and isinstance(publication.get('token'), str) else {})
    if page_atomic and atomic_publication_supports_pages(opening):
        raw_batch = read_atomic_publication_pages(request, 'terminal_read', after, through, publication)
    else:
        raw_batch = request('terminal_read', after=after, through=through, **token)
    observer.last_terminal_batch = deepcopy(raw_batch)
    batch = observer.binding.bind_terminal_tail_batch(raw_batch, opening, after)
    raw = request('mark', **options)
    observer.last_terminal_response = deepcopy(raw)
    closing = observer.binding.bind_terminal_tail_mark(raw, after)
    if not observer.binding._same(opening['terminal_boundary'], closing['terminal_boundary']):
        raise TerminalReadRetry('terminal tail destroy fence changed across the read')
    boundary = closing['terminal_boundary']
    return dict(terminal_tail_version=1, sequence=through, read_after=after,
                before=opening['terminal_boundary'], after=boundary, drain=batch,
                terminal_boundary=boundary, terminal_raw_mark=deepcopy(raw),
                terminal_diagnostic=closing['terminal_binding'])


def _terminal_atomic_hp_declaration(*sources):
    """Require unanimous v8 declarations from the accepted and retained envelopes."""
    if not atomic_hp_declared(*sources):
        return {}
    capability = atomic_hp_settlement_capability(sources[0])
    if capability is None or any(atomic_hp_settlement_capability(source) != capability for source in sources[1:]):
        raise StreamGap('terminal tail changed its atomic HP capability')
    return {'partial_damage_version': 8, 'atomic_hp_settlement_version': capability}


def _terminal_tail_rejection_allows_read(source):
    return source.get('terminal_read_rejection') in (
        None, 'producer_not_quiet', 'terminal_boundary_unavailable', 'terminal_fence_changed')


def _fresh_terminal_counter_final(anchor, source):
    """Authorize a later clock only from its own complete Destroy snapshot.

    Identity still comes from the accepted owner. A counter packet supplies its
    own clock and totals, never an inferred extension of the cached snapshot.
    This is read admission; the full final batch must still pass preflight.
    """
    from terminal_counters import closed_counter_packet
    candidate = source.get('terminal_boundary')
    declaration = _terminal_atomic_hp_declaration(anchor, source)
    if (not declaration or declaration['atomic_hp_settlement_version'] not in (4, 5, 6, 7, 8)
            or not isinstance(candidate, dict) or not isinstance(candidate.get('terminal_counter_snapshot'), dict)
            or anchor.get('native_autochess_context') is not None
            or 'AUTOCHESS' in str(anchor.get('native_stage_id', '')).upper()):
        raise RuntimeError('later terminal clock requires an independent ordinary battle counter certificate')
    clock = ('frame', 'game_time', 'native_frame', 'native_fixed_time')
    if (any(key not in candidate or key not in source
            or not NativePcBinding._same(candidate[key], source[key]) for key in clock)
            or type(candidate['frame']) is not int or candidate['frame'] < anchor['frame']
            or type(candidate['game_time']) not in (int, float) or not isfinite(candidate['game_time'])
            or candidate['game_time'] < anchor['game_time']
            or candidate['frame'] == anchor['frame'] and candidate['game_time'] != anchor['game_time']):
        raise RuntimeError('fresh terminal counter clock is not a monotonic owned endpoint')
    final = dict(anchor, **{key: candidate[key] for key in (*clock, 'sequence', 'epoch')})
    # Keep the existing strict parser, including five roots and exact FP clock.
    NativePcBinding._terminal_mark_valid(dict(final, active_hooks=[]))
    boundary = NativePcBinding._bound_terminal(candidate, final)
    # Validate the sealed packet before accepting a later clock. The caller
    # still has to present the real platform sample and the second mirror.
    closed_counter_packet(boundary, source, source)
    return final


def fresh_terminal_counter_tail(sample, anchor, fence, raw, drained):
    """Recheck the new clock and both immutable counter mirrors at ingestion."""
    from terminal_counters import terminal_counter_resolution
    _terminal_atomic_hp_declaration(anchor, raw, drained)
    for source in (raw, drained):
        final = _fresh_terminal_counter_final(anchor, source)
        if not NativePcBinding._same(NativePcBinding._bound_terminal(source['terminal_boundary'], final), fence):
            raise StreamGap('fresh terminal counter tail changed its independently bound endpoint')
    return terminal_counter_resolution(sample, fence, raw, drained)


def terminal_tail_ingest_mark(sample, anchor, fence, raw, drained):
    """Attach verified source capability only to the private ingest mark."""
    capability = _terminal_atomic_hp_declaration(anchor, raw, drained)
    if not capability:
        return fence
    same = NativePcBinding._same
    fields = (*NativePcBinding._terminal_fields, 'native_autochess_context')
    for source in (raw, drained):
        boundary = NativePcBinding._bound_terminal(source.get('terminal_boundary'), fence)
        if (source.get('error') or source.get('fatal') or source.get('stopped')
                or source.get('active_hooks') != [] or not _terminal_tail_rejection_allows_read(source)
                or not same(source.get('terminal_read_version'), 1)
                or any(not same(source.get(key), fence[key]) for key in ('sequence', 'epoch', 'active'))
                or any(key in source and not same(source[key], fence.get(key)) for key in fields)
                or not same(boundary, fence)):
            raise StreamGap('terminal tail atomic HP declaration has no matching final fence')
        for envelope in (source, boundary):
            if 'native_process_created_filetime' in envelope and (
                    not _native_pc_mark_binding_valid(sample, anchor)
                    or not same(envelope['native_process_created_filetime'],
                                sample['native_window_guard']['process_instance_before'][1])):
                raise StreamGap('terminal tail atomic HP declaration belongs to an unverified process birth')
    return dict(fence, **capability)


class NativeJournalBinding:
    """Share generation and terminal fences. Each platform proves its own origin."""
    def __init__(self, collector):
        self.collector = collector
        self.generation_sessions, self.session_generations = {}, {}
        self._generation_bindings = {}
        self._pending_generation_binding = None
        self._terminal_cache = None
        self._accepted_clock = None
        self._admitted_generation_advances = set()
        self.terminal_diagnostic = {'status': 'missing', 'reason': 'no_guarded_watermark'}

    def reset(self):
        self.generation_sessions.clear()
        self.session_generations.clear()
        self._generation_bindings.clear()
        self._pending_generation_binding = None
        self._terminal_cache = None
        self._accepted_clock = None
        self._admitted_generation_advances.clear()
        self.terminal_diagnostic = {'status': 'missing', 'reason': 'binding_reset'}

    def _allow_generation_advance(self, *, generation, session, scope,
                                  previous_generation, frame, fixed):
        """Default: a session is permanently bound to one native generation."""
        return False

    @staticmethod
    def _same(left, right):
        if type(left) is not type(right):
            return False
        if isinstance(left, dict):
            return left.keys() == right.keys() and all(NativePcBinding._same(left[key], right[key]) for key in left)
        if isinstance(left, (list, tuple)):
            return len(left) == len(right) and all(NativePcBinding._same(a, b) for a, b in zip(left, right))
        return left == right

    _terminal_fields = ('frame', 'game_time', 'sequence', 'epoch', 'active', 'damage_settlement_scope',
                        'native_frame', 'native_fixed_time', 'native_generation', 'native_process_pid',
                        'native_identity', 'native_stage_id', 'native_session', 'source_build')
    _roots = ('controller', 'native', 'logger', 'stats', 'level')

    @classmethod
    def _terminal_mark_valid(cls, mark):
        if (not isinstance(mark, dict) or mark.get('error') or mark.get('fatal') or mark.get('stopped')
                or mark.get('retry') or any(type(mark.get(key)) is not int or mark[key] < 0
                    for key in ('frame', 'sequence', 'epoch', 'active', 'native_frame',
                                'native_generation', 'native_process_pid', 'damage_settlement_scope'))
                or mark['active'] != 0 or mark.get('active_hooks') != [] or mark['native_process_pid'] <= 0
                or mark['native_frame'] != mark['frame']):
            raise RuntimeError('terminal watermark is not a complete quiescent mark')
        roots = mark.get('native_identity')
        if (not isinstance(roots, dict) or set(roots) != set(cls._roots)
                or any(not isinstance(roots[key], str) or re.fullmatch(r'0x[0-9a-fA-F]{1,16}', roots[key]) is None
                       or not 0x10000 <= int(roots[key], 16) <= 0x7FFFFFFFFFFF or int(roots[key], 16) % 8
                       for key in cls._roots)):
            raise RuntimeError('terminal watermark has no verified five-root identity')
        fixed = mark.get('native_fixed_time')
        if (not isinstance(fixed, str) or re.fullmatch(r'[0-9]{1,20}', fixed) is None
                or int(fixed) > 0x7FFFFFFFFFFFFFFF or type(mark.get('game_time')) not in (int, float)
                or not isfinite(mark['game_time']) or int(fixed) / (1 << 32) != mark['game_time']
                or any(not isinstance(mark.get(key), str) or not mark[key]
                       for key in ('native_stage_id', 'native_session', 'source_build'))):
            raise RuntimeError('terminal watermark has no exact clock or bound scope')

    def remember_verified_mark(self, sample, mark, *, window=None):
        """Called only after guarded lifecycle ingestion, never by predictive bind()."""
        self._terminal_cache = None
        try:
            self._terminal_mark_valid(mark)
            from event_stream import snapshot_cut
            cut = snapshot_cut(sample, mark, self.contract, window)
            # The cache authorizes a later Destroy read. Never advance the
            # trusted anchor over pending events, nor fabricate a middle mark.
            if cut < mark['sequence']:
                mark = window['before']
                self._terminal_mark_valid(mark)
            accepted_clock = (mark['frame'], int(mark['native_fixed_time']))
            birth = self._verified_birth(sample, mark)
            candidate = self._pending_generation_binding
            if (candidate is not None and candidate['generation'] == mark['native_generation']
                    and candidate['native_session'] == mark['native_session']
                    and self._proposal_matches(candidate, sample, mark, birth)):
                generation = candidate['generation']
                previous_session = self.generation_sessions.get(generation)
                previous_generation = self.session_generations.get(candidate['native_session'])
                if (previous_session is not None and previous_session != candidate['native_session']
                        or previous_generation is not None and previous_generation != generation):
                    allowed = (previous_session is None and previous_generation is not None
                               and self._allow_generation_advance(
                                   generation=generation, session=candidate['native_session'],
                                   scope=candidate, previous_generation=previous_generation,
                                   frame=accepted_clock[0], fixed=accepted_clock[1]))
                    if not allowed:
                        raise RuntimeError('verified generation binding conflicts with its accepted bijection')
                # Independent ingestion proof commits the generation even if
                # optional terminal-cache copying below is unavailable.
                self.generation_sessions[generation] = candidate['native_session']
                self.session_generations[candidate['native_session']] = generation
                self._generation_bindings[generation] = candidate
                self._pending_generation_binding = None
                self._admitted_generation_advances.discard((generation, candidate['native_session']))
            cached = {key: deepcopy(mark[key]) for key in self._terminal_fields}
            if 'native_autochess_context' in mark:
                cached['native_autochess_context'] = deepcopy(mark['native_autochess_context'])
            cached.update(_terminal_atomic_hp_declaration(mark))
            self._terminal_cache = (tuple(birth), cached)
            self._accepted_clock = accepted_clock
            self.terminal_diagnostic = {'status': 'cached', 'reason': 'guarded_ingested_watermark'}
            return True
        except Exception as error:
            self.terminal_diagnostic = {'status': 'cache_rejected', 'error_type': type(error).__name__}
            return False  # Missing optional terminal proof cannot invent or invalidate ordinary samples.

    @classmethod
    def _bound_terminal(cls, boundary, mark):
        if not isinstance(boundary, dict):
            raise RuntimeError('raw terminal boundary is not an object')
        roots = boundary.get('native_identity')
        if roots is None:
            roots = {key: boundary.get(key) for key in cls._roots}
        if not cls._same(roots, mark['native_identity']):
            raise RuntimeError('raw terminal boundary five roots conflict with the verified watermark')
        for key in cls._roots:
            if key in boundary and not cls._same(boundary[key], mark['native_identity'][key]):
                raise RuntimeError('raw terminal boundary flat root conflicts with its nested identity')
        for key in ('frame', 'game_time', 'sequence', 'epoch', 'active', 'damage_settlement_scope'):
            if key not in boundary or not cls._same(boundary[key], mark[key]):
                raise RuntimeError('raw terminal boundary clock, sequence, epoch or scope conflicts with the verified watermark')
        result = deepcopy(boundary)
        for key in (*cls._terminal_fields, 'native_autochess_context'):
            if key not in mark:
                if key in boundary:
                    raise RuntimeError('raw terminal boundary introduces an unverified scope')
                continue
            if key in boundary and not cls._same(boundary[key], mark[key]):
                raise RuntimeError('raw terminal boundary binding conflicts with the verified watermark')
            result.setdefault(key, deepcopy(mark[key]))
        for key in cls._roots:
            result.setdefault(key, mark['native_identity'][key])
        return result

    def bind_terminal_mark(self, result):
        """Bind only a real raw fence at an already ingested watermark.

        A destroyed singleton may legitimately make normal mark() retry. That
        retry remains a retry: only its nested fence gains a cached host binding.
        """
        if not isinstance(result, dict):
            raise RuntimeError('invalid terminal-only response')
        if result.get('error') or result.get('fatal') or result.get('stopped'):
            raise RuntimeError('terminal source is failed or stopped')
        if (type(result.get('active')) is not int or result['active'] != 0
                or result.get('active_hooks') != []):
            raise ObserverReadRetry('terminal-only response has no explicit quiescent outer watermark')
        if not isinstance(result.get('terminal_boundary'), dict):
            if result.get('retry'):
                raise ObserverReadRetry('terminal-only retry has no raw boundary')
            return result
        if self._terminal_cache is None:
            raise RuntimeError('raw terminal boundary has no independently ingested watermark binding')
        birth, mark = self._terminal_cache
        if not self._birth_matches(birth, mark):
            self._terminal_cache = None
            raise RuntimeError('terminal process birth or build changed')
        for key in (*self._terminal_fields, 'native_autochess_context'):
            if key in result and (key not in mark or not self._same(result[key], mark[key])):
                raise RuntimeError('outer terminal response conflicts with the cached clock or scope')
        if ('native_process_created_filetime' in result
                and not self._same(result['native_process_created_filetime'], birth[1])):
            raise RuntimeError('outer terminal response belongs to another process birth')
        boundary = self._bound_terminal(result['terminal_boundary'], mark)
        if ('native_process_created_filetime' in boundary
                and not self._same(boundary['native_process_created_filetime'], birth[1])):
            raise RuntimeError('raw terminal boundary belongs to another process birth')
        self.terminal_diagnostic = {'status': 'verified', 'reason': 'previous_guarded_watermark',
                                    'terminal_only': True}
        return dict(result, terminal_boundary=boundary, terminal_binding=dict(self.terminal_diagnostic))

    def bind_terminal_tail_mark(self, result, after):
        """Authorize a *read*, not sampling success, at a later real destroy fence.

        Only sequence/epoch may advance from an independently ingested mark.
        No singleton is re-named and the trusted counter watermark is unchanged.
        """
        if (not isinstance(result, dict) or result.get('error') or result.get('fatal')
                or result.get('stopped')):
            raise RuntimeError('terminal tail source is failed or stopped')
        if (type(result.get('active')) is not int or result['active'] < 0
                or not isinstance(result.get('active_hooks'), list)):
            raise RuntimeError('terminal tail has no explicit outer quiescence proof')
        if result['active'] != 0 or result['active_hooks'] != []:
            raise TerminalReadRetry('terminal tail requires explicit outer quiescence')
        if not _terminal_tail_rejection_allows_read(result):
            raise RuntimeError('terminal tail producer rejected its retained prefix')
        if type(result.get('terminal_read_version')) is not int or result['terminal_read_version'] != 1:
            raise RuntimeError('terminal tail is not supported by this producer')
        if self._terminal_cache is None:
            raise RuntimeError('terminal tail has no independently ingested watermark binding')
        birth, cached = self._terminal_cache
        if not self._birth_matches(birth, cached):
            self._terminal_cache = None
            raise RuntimeError('terminal tail process birth or build changed')
        candidate = result.get('terminal_boundary')
        if not isinstance(candidate, dict):
            raise TerminalReadRetry('terminal tail has no real destroy boundary')
        sequence, epoch = candidate.get('sequence'), candidate.get('epoch')
        if (type(after) is not int or type(sequence) is not int or type(epoch) is not int
                or not cached['sequence'] <= after <= sequence or epoch < cached['epoch']
                or (sequence > cached['sequence'] and epoch <= cached['epoch'])
                or type(result.get('sequence')) is not int or result['sequence'] != sequence
                or type(result.get('epoch')) is not int or result['epoch'] != epoch):
            raise RuntimeError('terminal tail sequence or epoch is not a bounded continuation')
        final = dict(cached, sequence=sequence, epoch=epoch)
        later_clock = any(candidate.get(key, cached[key]) != cached[key]
                          for key in ('frame', 'game_time', 'native_frame', 'native_fixed_time'))
        if later_clock:
            final = _fresh_terminal_counter_final(cached, result)
        for key in (*self._terminal_fields, 'native_autochess_context'):
            if key in result and (key not in final or not self._same(result[key], final[key])):
                raise RuntimeError('outer terminal tail response conflicts with the cached clock or scope')
        boundary = self._bound_terminal(candidate, final)
        _terminal_atomic_hp_declaration(cached, result)
        for item in (result, boundary):
            if ('native_process_created_filetime' in item
                    and not self._same(item['native_process_created_filetime'], birth[1])):
                raise RuntimeError('terminal tail belongs to another process birth')
        diagnostic = dict(status='verified', reason=('fresh_counter_terminal_tail' if later_clock else 'guarded_clock_terminal_tail'), terminal_only=True,
                          anchor_sequence=cached['sequence'], anchor_epoch=cached['epoch'])
        return dict(result, terminal_boundary=boundary, terminal_binding=diagnostic)

    def bind_terminal_tail_batch(self, result, opening, after):
        bound = self.bind_terminal_tail_mark(result, after)
        boundary = bound['terminal_boundary']
        if (not self._same(boundary, opening['terminal_boundary']) or result.get('retry')
                or result.get('terminal_only') is not True
                or type(result.get('after')) is not int or result['after'] != after
                or type(result.get('through')) is not int or result['through'] != boundary['sequence']
                or not isinstance(result.get('events'), list)):
            raise RuntimeError('terminal tail read changed its bounded final fence')
        for key in (*self._terminal_fields, 'native_autochess_context'):
            if key in boundary:
                bound.setdefault(key, deepcopy(boundary[key]))
        return bound

    def bind(self, operation, result):
        if operation not in ('mark', 'read') or result.get('error') or result.get('stopped'):
            return result
        if result.get('retry'):
            detail = autochess_root_failure(result)
            if not detail and type(result.get('active')) is int and result['active'] > 0:
                detail = ('采样开始时有未完成的战斗回调' if result.get('mark_retry_reason') == 'callback_pending_at_start'
                          else '采样结束时仍有未完成的战斗回调')
                if operation == 'mark':
                    raise CallbackBusyMark(f'{self.platform} 事件来源 {operation} · {detail}')
            if not detail and operation == 'mark' and type(result.get('native_frame')) is int:
                detail = '独立战局时钟与采样标记未能对齐'
            retry = (PublicationPending if operation == 'mark'
                     and result.get('mark_retry_reason') == 'native_fresh_publication_not_ready'
                     else ObserverReadRetry)
            raise retry(f'{self.platform} 事件来源 {operation} · {detail}' if detail else
                        f'{self.platform} 事件来源 {operation} 战局或时钟正在变化，请重试当前采集')
        generation = result.get('native_generation')
        if type(generation) is not int or generation < 0:
            raise RuntimeError(f'{self.platform} 事件来源 缺少事件世代')
        frame = result.get('native_frame', result.get('frame'))
        fixed_time = result.get('native_fixed_time')
        if (not isinstance(fixed_time, str) or not fixed_time.isdecimal()
                or len(fixed_time) > 20 or int(fixed_time) > 0x7FFFFFFFFFFFFFFF):
            raise RuntimeError(f'{self.platform} 事件来源 缺少精确逻辑时钟')
        game_time = int(fixed_time) / (1 << 32)
        if operation == 'mark' and (result.get('frame') != frame or result.get('game_time') != game_time):
            raise RuntimeError(f'{self.platform} 事件来源 标记与原始逻辑时钟不一致')
        from collector import ProcessChanged, SampleUnavailable, UnsupportedVersion
        try:
            values = dict(frame=frame, game_time=game_time, native_identity=result.get('native_identity'),
                          native_stage_id=result.get('native_stage_id'),
                          native_process_pid=result.get('native_process_pid'), native_fixed_time=fixed_time)
            binding, scope = self._propose(values, generation)
        except (ProcessChanged, UnsupportedVersion):
            raise
        except SampleUnavailable as exc:
            raise ObserverReadRetry(str(exc)) from exc
        session = binding['native_session']
        previous = self.generation_sessions.get(generation)
        if previous is not None and previous != session:
            raise RuntimeError(f'{self.platform} 事件来源 事件世代与已确认战局不一致')
        previous_generation = self.session_generations.get(session)
        candidate = self._pending_generation_binding
        if (candidate is not None and candidate['generation'] == generation
                and candidate['native_session'] != session):
            if (generation not in self.generation_sessions and 'serial' in candidate
                    and scope.get('sampler_confirmed') is True
                    and candidate['serial'] != scope['serial']):
                # Only an unaccepted proposal can be retired by an actual
                # independent sampler transition. No committed map or ACK moves.
                self._pending_generation_binding = None
                raise ObserverReadRetry('PC 未确认事件世代候选已被独立战局更新，请重采')
            raise RuntimeError(f'{self.platform} 事件来源 事件世代与已确认战局不一致')
        if (previous_generation is not None and previous_generation != generation
                or candidate is not None and candidate['native_session'] == session
                and candidate['generation'] != generation):
            allowed = (previous_generation is not None and self._allow_generation_advance(
                generation=generation, session=session, scope=scope,
                previous_generation=previous_generation, frame=frame, fixed=int(fixed_time)))
            if not allowed:
                raise RuntimeError(f'{self.platform} 原生战局未能区分已观察到的新事件世代，当前事件覆盖已中断')
        # Binding is only a proposal. Publish the bijection after an independently
        # guarded sample actually ingested this mark (remember_verified_mark).
        proposal = dict(scope, **dict(binding, generation=generation))
        bound = dict(result, **binding)
        if operation == 'mark' and isinstance(result.get('terminal_boundary'), dict):
            self._terminal_mark_valid(bound)
            bound['terminal_boundary'] = self._bound_terminal(result['terminal_boundary'], bound)
        self._pending_generation_binding = proposal
        return bound


class NativePcBinding(NativeJournalBinding):
    """Resolve the Windows process birth and independently guarded serial."""
    platform = 'PC'
    contract = NATIVE_PC_CONTRACT

    def _verified_birth(self, sample, mark):
        process = self.collector.process
        birth = process.process_instance
        if (not isinstance(birth, (tuple, list)) or len(birth) != 2
                or any(type(value) is not int or value <= 0 for value in birth)
                or process.pid != birth[0] or mark['native_process_pid'] != birth[0]
                or not process.process_alive()
                or self.collector.diagnostics.version_actual != mark['source_build']
                or (sample.get('battle_metadata') or {}).get('stage_id') != mark['native_stage_id']):
            raise RuntimeError('terminal cache process, stage or build is not independently bound')
        return birth

    def _birth_matches(self, birth, mark):
        process = self.collector.process
        return (process is not None and tuple(process.process_instance) == birth and process.pid == birth[0]
                and process.process_alive() and self.collector.diagnostics.version_actual == mark['source_build'])

    def _proposal_matches(self, candidate, sample, mark, birth):
        return ('serial' in candidate
                    and candidate['process_instance'] == tuple(birth)
                    and candidate['source_build'] == mark['source_build']
                    and candidate['stage'] == mark['native_stage_id']
                    and candidate['identity'] == tuple(int(mark['native_identity'][key], 16) for key in self._roots)
                    and (sample.get('native_window_guard') or {}).get('battle_serial') == candidate['serial']
                    and _native_pc_mark_binding_valid(sample, mark))

    def _propose(self, values, generation):
        scoped_binding = getattr(self.collector, 'observer_binding_with_scope', None)
        if callable(scoped_binding):
            binding, scope = scoped_binding(**values,
                generation_binding=self._generation_bindings.get(generation),
                allow_reset_prediction=bool(self.generation_sessions
                    and generation > max(self.generation_sessions)))
        else:
            binding, scope = self.collector.observer_binding(**values), {}
        return binding, scope
