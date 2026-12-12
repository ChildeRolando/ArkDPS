import hashlib
import json
import struct

import pytest

from acceptance.local_runtime.inspect_siege_replay import decode, inspect


def sample():
    data = b''
    frames = []
    segments = [dict(tcp_sequence=100, flags=2, payload_bytes=0, capture_ns=1)]
    # The two STEP payloads represent opaque messages, not asserted round changes.
    for op, payload, ns in [(2, b'', 1_000_000), (300, b'private-account', 2_000_000),
                            (302, b'opaque-step-a', 4_000_000), (328, b'private-reply', 5_000_000),
                            (302, b'opaque-step-b', 7_000_000)]:
        offset = len(data)
        frame = struct.pack('!II', op, len(payload)) + payload
        frames.append(dict(wire_offset=offset, opcode=op, payload_bytes=len(payload),
                           first_byte_capture_ns=ns, last_byte_capture_ns=ns))
        segments.append(dict(tcp_sequence=101 + offset, flags=16, payload_bytes=len(frame), capture_ns=ns))
        data += frame
    return data, dict(schema=1, frames=frames, segments=segments, tcp_fin_seen=True)


def analyze(data, timing):
    return inspect(data, hashlib.sha256(data).hexdigest(), timing)


def test_timing_difference_never_grants_rounds_or_gameplay():
    data, timing = sample()
    result = analyze(data, timing)
    assert result['timing']['capture_complete_frame_span_ms'] == 5
    assert result['timing']['pinned_schedule_span_ms'] == 200
    assert result['timing']['max_absolute_schedule_error_ms'] == 195
    assert result['timing']['replayed_frames'] == 3
    assert result['step_messages'] == 2
    assert result['round_semantics'] == 'unverified'
    assert result['prepare_combat_prepare_combat'] == 'not_verified'
    assert result['go_configurations'] == []
    assert result['client_replay_executed'] is False
    assert result['production_hooks_verified'] is False
    assert 'private' not in json.dumps(result)


@pytest.mark.parametrize('suffix', [b'x', struct.pack('!II', 348, 2) + b'x'])
def test_truncated_replay_is_rejected(suffix):
    data, _ = sample()
    with pytest.raises(ValueError, match='truncated'):
        decode(data + suffix)


def test_wrong_recording_hash_is_rejected():
    data, timing = sample()
    with pytest.raises(ValueError, match='recording_sha256_mismatch'):
        inspect(data, '0' * 64, timing)


@pytest.mark.parametrize('field,value,reason', [
    ('opcode', 348, 'timing_frame_mismatch'),
    ('wire_offset', 3, 'timing_frame_mismatch'),
    ('last_byte_capture_ns', 999, 'timing_provenance_mismatch'),
])
def test_unbound_timing_sidecar_is_rejected(field, value, reason):
    data, timing = sample()
    timing['frames'][2][field] = value
    with pytest.raises(ValueError, match=reason):
        analyze(data, timing)


def test_capture_reordering_uses_prefix_completion_time():
    data, timing = sample()
    # A preceding frame arrived later than a subsequent one in TCP byte order.
    timing['segments'][3]['capture_ns'] = 20_000_000
    timing['frames'][2].update(first_byte_capture_ns=20_000_000, last_byte_capture_ns=20_000_000)
    result = analyze(data, timing)
    assert result['timing']['capture_complete_frame_span_ms'] == 18


def test_missing_tcp_bytes_are_rejected():
    data, timing = sample()
    del timing['segments'][2]
    with pytest.raises(ValueError, match='timing_tcp_gap'):
        analyze(data, timing)


def test_extra_initialization_is_rejected():
    data, _ = sample()
    with pytest.raises(ValueError, match='initialization_count'):
        decode(data + struct.pack('!II', 300, 0))
