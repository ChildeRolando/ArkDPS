"""Optional native totals captured at one owned Destroy return.

This snapshot proof reader never derives counters from event amounts, retains
raw records, changes source ownership, or acknowledges a prefix.
"""
from dataclasses import dataclass
from math import isfinite
import re
import struct

ROW_FIELDS = ('id', 'physical', 'arts', 'true', 'healing', 'elemental', 'damage', 'raw_output')
SCOPE_FIELDS = ('frame', 'game_time', 'sequence', 'epoch', 'active', 'damage_settlement_scope',
                'native_frame', 'native_fixed_time', 'native_generation', 'native_process_pid',
                'native_identity', 'native_stage_id')


@dataclass(frozen=True)
class TerminalCounterResolution:
    rows: tuple
    global_total: float
    global_heal: float
    frame: int
    game_time: float
    sequence: int
    epoch: int


def _require(value, reason):
    if not value:
        raise ValueError('terminal counters: ' + reason)


def _number(value, limit=1e15):
    return type(value) in (int, float) and isfinite(value) and abs(value) <= limit


def _float32(value):
    try:
        return _number(value) and struct.unpack('<f', struct.pack('<f', value))[0] == value
    except (OverflowError, struct.error):
        return False


def _same(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same(value, right[key]) for key, value in left.items())
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


def terminal_counter_resolution(sample, fence, raw, drained):
    """Read only the certificate bound by the validated terminal envelope."""
    if fence.get('terminal_counter_snapshot') is None:
        return None
    _require_counter_scope(sample, fence)
    if sample['battle_metadata']['platform'] == 'android':
        _require(raw.get('atomic_hp_settlement_version') == drained.get('atomic_hp_settlement_version') == 8,
                 'Android Destroy counters require the C8 journal')
    return closed_counter_packet(fence, raw, drained)


def closed_counter_packet(fence, raw, drained):
    """Validate a sealed pair of mirrors. Only a bound sample can accept the result."""
    packet = fence.get('terminal_counter_snapshot')
    _require(all(type(envelope.get('partial_damage_version')) is int
                 and envelope['partial_damage_version'] == 8
                 and type(envelope.get('atomic_hp_settlement_version')) is int
                 and envelope['atomic_hp_settlement_version'] in (4, 5, 6, 7, 8)
                 and type(envelope.get('terminal_counter_snapshot_version')) is int
                 and envelope['terminal_counter_snapshot_version'] == 1 for envelope in (raw, drained)),
             'undeclared controlled counter capability')
    _require(raw['atomic_hp_settlement_version'] == drained['atomic_hp_settlement_version'],
             'controlled counter capability changed')
    result = _read_counter_packet(fence, packet)
    # Bound and validate the authoritative packet before comparing mirrors.
    # A malformed large list/string must not drive unbounded recursive work.
    for envelope in (raw, drained):
        boundary = envelope.get('terminal_boundary')
        _require(type(boundary) is dict
                 and _same(boundary.get('terminal_counter_snapshot'), packet), 'certificate publication changed')
    return result


def archived_terminal_counters(sample, metadata, *, publication=None):
    """Check the optional Destroy snapshot with the evidence preserved in the archive.

    The watermarks are copies, not independent observations. The cached
    sample can predate the Destroy counter revision.
    """
    if metadata.get('final_counter_status') != 'verified_at_final_watermark':
        return None
    fence = metadata.get('event_source_final_watermark')
    mirror = metadata.get('native_counter_watermark')
    _require(type(fence) is dict, 'missing event watermark')
    packet = fence.get('terminal_counter_snapshot')
    release = (publication or {}).get('terminal_boundary')
    if (packet is None and 'terminal_counter_source' not in metadata
            and not any(type(mark) is dict and mark.get('terminal_counter_snapshot') is not None
                        for mark in (mirror, release))):
        # An unchanged final sample can be verified without a Destroy packet.
        return None
    _require(metadata.get('terminal_counter_source') == 'BattleController.Destroy.leave'
             and not metadata.get('terminal_counter_error'), 'unconfirmed archive counter source')
    _require(type(sample) is dict and type(sample.get('battle_metadata')) is dict, 'missing source stage')
    if publication is None:
        _require_counter_scope(sample, fence)
        result = _read_counter_packet(fence, packet)
    else:
        # A full capture also has the original mark and the delivered tail.
        # Never construct either view from the saved battle record.
        raw, drain = publication.get('terminal_raw_mark'), publication.get('drain')
        _require(type(publication.get('terminal_tail_version')) is int
                 and publication['terminal_tail_version'] == 1
                 and type(raw) is dict and type(drain) is dict,
                 'missing or ambiguous terminal counter publication')
        result = terminal_counter_resolution(sample, fence, raw, drain)
        _require(result is not None and _same(publication.get('sequence'), result.sequence)
                 and _same(drain.get('through'), result.sequence)
                 and all(_same(publication.get(k), fence) for k in ('before', 'after', 'terminal_boundary'))
                 and _same(drain.get('terminal_boundary'), fence),
                 'terminal counter publication does not match archive')
    _require(type(mirror) is dict and _same(mirror, fence), 'archive counter watermark changed')
    return result


def _require_counter_scope(sample, fence):
    _require(not sample.get('autochess_context') and sample.get('native_counter_scope') != 'events_only',
             'CID counters cannot certify player totals')
    metadata = sample.get('battle_metadata') or {}
    if metadata.get('platform') == 'android':
        from event_probe import android_journal_identity
        _require(android_journal_identity(sample, fence), 'unbound Android counter source')
    else:
        _require(metadata.get('platform') == 'native_pc' and metadata.get('stage_id') == fence.get('native_stage_id'),
                 'counter snapshot is not an independently bound ordinary PC stage')


def _read_counter_packet(fence, packet):
    _require(type(fence.get('native_stage_id')) is str and bool(fence['native_stage_id'])
             and 'AUTOCHESS' not in fence['native_stage_id'].upper(), 'expected ordinary battle counters')
    _require(type(packet) is dict and packet.keys() == {
        'version', 'method', *SCOPE_FIELDS, 'rows', 'global_total', 'global_heal'}, 'invalid certificate shape')
    _require(type(packet['version']) is int and packet['version'] == 1
             and packet['method'] == 'BattleController.Destroy.leave', 'unsupported certificate')
    _require(type(fence.get('active')) is int and fence['active'] == 0
             and fence.get('native_frame') == fence.get('frame'), 'not a closed counter point')
    for key in SCOPE_FIELDS:
        _require(key in fence and _same(packet[key], fence[key]), 'certificate changed its ' + key)
    _require(_float32(packet['global_total']) and _float32(packet['global_heal']), 'invalid native aggregate')
    rows = packet['rows']
    _require(type(rows) is list and len(rows) <= 128, 'invalid row bound')
    converted, keys = [], set()
    for row in rows:
        _require(type(row) is dict and row.keys() == set(ROW_FIELDS), 'invalid native row shape')
        key = row['id']
        _require(type(key) is str and 0 < len(key) <= 110
                 and re.fullmatch(r'[A-Za-z0-9_#.-]+', key) is not None and key not in keys,
                 'invalid or repeated source key')
        keys.add(key)
        _require(all(_float32(row[field]) and row[field] >= 0
                     for field in ('physical', 'arts', 'true', 'healing', 'elemental'))
                 and _float32(row['raw_output']), 'invalid native typed counter')
        # Same order as probe_native_pc_rows. Do not turn signed raw output
        # into damage with abs(), or clamp an invalid typed value.
        _require(_number(row['damage'], 4e15)
                 and row['damage'] == sum(row[field] for field in ('physical', 'arts', 'true', 'elemental')),
                 'typed counter sum changed')
        converted.append(tuple(row[field] for field in ROW_FIELDS))
    return TerminalCounterResolution(tuple(converted), packet['global_total'], packet['global_heal'],
                                     packet['frame'], packet['game_time'], packet['sequence'], packet['epoch'])
