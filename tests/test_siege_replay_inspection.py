import hashlib
import json
from pathlib import Path
import struct
import sys

import pytest

from acceptance.local_runtime import inspect_siege_replay as inspector
from acceptance.local_runtime.inspect_siege_replay import (
    compare_clocks, completion_times, decode, inspect, replay_clock, replay_schedules,
)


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


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('mode,expected_ns', [
    ('wider_duplicate', 7_000_000),
    ('same_start_longer', 9_000_000),
    ('earlier_gap', 12_000_000),
])
def test_late_retransmit_does_not_delay_already_complete_bytes(mode, expected_ns, reverse):
    data, timing = sample()
    segments, rows = timing['segments'], timing['frames']
    final = segments[-1]
    stamp = 107_000_000
    if mode == 'same_start_longer':
        # A shorter first segment and its suffix both arrived before a full duplicate.
        length = final['payload_bytes']
        segments.append(dict(final, capture_ns=stamp))
        final['payload_bytes'] = 3
        segments.append(dict(final, tcp_sequence=final['tcp_sequence'] + 3,
                             payload_bytes=length - 3, capture_ns=9_000_000))
        rows[-1]['last_byte_capture_ns'] = stamp
    else:
        if mode == 'earlier_gap':
            segments[-2]['capture_ns'] = 12_000_000
            rows[-2].update(first_byte_capture_ns=12_000_000, last_byte_capture_ns=12_000_000)
        # A late copy starting one byte earlier wins in the recorder's offset
        # reconstruction. That timestamp describes provenance, not availability.
        segments.append(dict(final, tcp_sequence=final['tcp_sequence'] - 1,
                             payload_bytes=final['payload_bytes'] + 1, capture_ns=stamp))
        rows[-1].update(first_byte_capture_ns=stamp, last_byte_capture_ns=stamp)
    if reverse:
        segments.reverse()
    assert completion_times(timing, decode(data), len(data))[-1] == expected_ns
    assert analyze(data, timing)['timing']['capture_complete_frame_span_ms'] == (
        expected_ns - 2_000_000) / 1e6
    rows[-1]['last_byte_capture_ns'] = expected_ns
    with pytest.raises(ValueError, match='timing_provenance_mismatch'):
        analyze(data, timing)


def test_missing_tcp_bytes_are_rejected():
    data, timing = sample()
    del timing['segments'][2]
    with pytest.raises(ValueError, match='timing_tcp_gap'):
        analyze(data, timing)


def test_extra_initialization_is_rejected():
    data, _ = sample()
    with pytest.raises(ValueError, match='initialization_count'):
        decode(data + struct.pack('!II', 300, 0))


def test_virtual_clocks_deliver_identical_messages_at_different_times():
    data, timing = sample()
    result = analyze(data, timing)['clock_comparison']
    assert result['same_order_and_count'] is True
    assert result['capture_completion_clock']['delivered_frames'] == 3
    assert result['capture_completion_clock']['final_time_ns'] == 5_000_000
    assert result['fixed_100ms_clock']['final_time_ns'] == 200_000_000
    assert result['fixed_late_messages'] == 2
    assert result['first_step'] == {'replay_index': 1, 'capture_ns': 2_000_000, 'fixed_ns': 100_000_000}


@pytest.mark.parametrize('mode', [1, 2])
@pytest.mark.parametrize('mutation,reason', [
    ('drop', 'replay_frame_count'), ('duplicate', 'replay_frame_order'),
    ('swap_at_equal_deadline', 'replay_frame_order'), ('reverse_clock', 'replay_clock_regression'),
])
def test_virtual_replay_rejects_incomplete_or_out_of_order_delivery(mode, mutation, reason):
    data, timing = sample()
    frames = decode(data)
    schedules = replay_schedules(frames, completion_times(timing, frames, len(data)))
    kept, schedule = schedules[0], list(schedules[mode])
    if mutation == 'drop':
        schedule.pop()
    elif mutation == 'duplicate':
        schedule[2] = (schedule[2][0], schedule[1][1])
    elif mutation == 'swap_at_equal_deadline':
        schedule[1], schedule[2] = (0, schedule[2][1]), (0, schedule[1][1])
    else:
        schedule[2] = (-1, schedule[2][1])
    with pytest.raises(ValueError, match=reason):
        replay_clock(kept, schedule)


def test_tcp_segment_capture_order_is_distinct_from_replay_order():
    data, timing = sample()
    expected = analyze(data, timing)
    timing['segments'].reverse()
    assert analyze(data, timing) == expected


def test_truncation_on_frame_boundary_rejected_even_with_new_recording_hash():
    data, timing = sample()
    last_offset = decode(data)[-1][0]
    with pytest.raises(ValueError, match='timing_frame_count'):
        analyze(data[:last_offset], timing)


def test_reordered_timing_frame_rows_are_rejected():
    data, timing = sample()
    timing['frames'][2], timing['frames'][3] = timing['frames'][3], timing['frames'][2]
    with pytest.raises(ValueError, match='timing_frame_mismatch'):
        analyze(data, timing)


def test_capture_ties_preserve_message_order_and_virtual_clock_does_not_regress():
    frames = [(0, 300, 0), (8, 302, 0), (16, 302, 0)]
    result = compare_clocks(frames, [100, 100, 100])
    assert result['same_order_and_count'] is True
    assert result['capture_completion_clock']['final_time_ns'] == 0
    assert result['equal_capture_deadline_pairs'] == 2
    assert result['fixed_100ms_clock']['final_time_ns'] == 200_000_000
    with pytest.raises(ValueError, match='clock_time_regression'):
        compare_clocks(frames, [100, 99, 101])


def test_four_player_timing_pin_matches_both_public_receipts():
    evidence = Path(inspector.__file__).parent / 'evidence'
    original = json.loads((evidence / 'ark46-4p-probe-20261212.json').read_text(encoding='utf-8'))
    comparison = json.loads((evidence / 'ark46-offline-comparison-20261213.json').read_text(
        encoding='utf-8'))['replay_clock']
    for receipt in (original, comparison):
        assert inspector.PINNED_TIMINGS[receipt['recording_sha256']] == receipt['timings_sha256']


@pytest.fixture
def fixed_pair(tmp_path, monkeypatch):
    data, sidecar = sample()
    recording, timing = tmp_path / 'sample.bin', tmp_path / 'timing.json'
    recording.write_bytes(data)
    timing.write_bytes(json.dumps(sidecar).encode('utf-8'))
    digest = hashlib.sha256(data).hexdigest()
    pin = hashlib.sha256(timing.read_bytes()).hexdigest()
    monkeypatch.setattr(inspector, 'PINNED_TIMINGS', {digest: pin}, raising=False)

    def run(output):
        monkeypatch.setattr(sys, 'argv', ['inspect', '--recording', str(recording),
            '--sha256', digest.upper(), '--timings', str(timing), '--output', str(output)])
        inspector.main()

    return recording, timing, tmp_path / 'summary.json', run


def test_exact_timing_pair_preserves_report_and_rejects_unverifiable_mapping(fixed_pair):
    recording, timing, output, run = fixed_pair
    run(output)
    data, raw = recording.read_bytes(), timing.read_bytes()
    result = json.loads(output.read_bytes())
    assert result['timings_sha256'] == hashlib.sha256(raw).hexdigest()
    assert result['timing']['capture_complete_frame_span_ms'] == 5
    assert result['go_configurations'] == []
    with pytest.raises(ValueError, match='timing_raw_bytes_required'):
        analyze(data, json.loads(raw))


@pytest.mark.parametrize('change', ['consistent_clock_edit', 'bom', 'metadata'])
def test_fixed_pair_rejects_swapped_timing_bytes_before_writing(fixed_pair, change):
    _, timing, output, run = fixed_pair
    raw = timing.read_bytes()
    sidecar = json.loads(raw)
    if change == 'consistent_clock_edit':
        # All structural checks still match, but 5 ms has become 105 ms.
        sidecar['segments'][-1]['capture_ns'] += 100_000_000
        for key in ('first_byte_capture_ns', 'last_byte_capture_ns'):
            sidecar['frames'][-1][key] += 100_000_000
    elif change == 'metadata':
        sidecar['tcp_fin_seen'] = False
    timing.write_bytes(b'\xef\xbb\xbf' + raw if change == 'bom' else json.dumps(sidecar).encode())
    with pytest.raises(ValueError, match='timings_sha256_mismatch'):
        run(output)
    assert not output.exists()


@pytest.mark.parametrize('source', ['recording', 'timing'])
@pytest.mark.parametrize('alias', ['same', 'hardlink'])
def test_output_cannot_replace_either_input(fixed_pair, source, alias):
    recording, timing, output, run = fixed_pair
    target = recording if source == 'recording' else timing
    before = target.read_bytes()
    if alias == 'hardlink':
        output.hardlink_to(target)
    else:
        output = target
    with pytest.raises(ValueError, match='output_aliases_input'):
        run(output)
    assert target.read_bytes() == before


def test_wire_delivery_covers_both_clocks_and_excludes_private_fields():
    data, sidecar = sample()
    result = analyze(data, sidecar)
    wire = result['wire_delivery']
    expected = b''.join(struct.pack('!II', len(p), op) + p for op, p in
                        [(300, b'private-account'), (302, b'opaque-step-a'), (302, b'opaque-step-b')])
    for name, end in [('capture_completion_clock', 5_000_000), ('fixed_100ms_clock', 200_000_000)]:
        row = wire[name]
        assert row == dict(verified_frames=3, verified_bytes=len(expected), final_time_ns=end,
                           ordered_wire_sha256=hashlib.sha256(expected).hexdigest())
    assert wire['scope'] == 'offline_in_memory' and 'opaque' not in json.dumps(result)
    assert result['client_replay_executed'] is False and result['go_configurations'] == []


def test_encoder_matches_length_first_netty_header_and_rejects_storage_bytes():
    # Storage has opcode=300, length=3. AutoChessBattleServer.Encoder emits length=3 first.
    data = bytes.fromhex('0000012c 00000003 ff0080')
    expected = bytes.fromhex('00000003 0000012c ff0080')
    _, schedule, _ = replay_schedules(decode(data), [77])
    assert b''.join(chunk for _, chunk in inspector.wire_chunks(data, schedule)) == expected
    report = inspector.verify_wire(data, schedule, [(0, expected)])
    assert report['ordered_wire_sha256'] == hashlib.sha256(expected).hexdigest()
    with pytest.raises(ValueError, match='^wire_header:1$'):
        inspector.verify_wire(data, schedule, [(0, data)])


def test_wire_receiver_binds_header_to_frozen_record_even_if_schedule_is_wrong():
    data = bytes.fromhex('0000012c 00000003 ff0080')
    # A schedule and wire message that agree with each other but disagree with the file.
    schedule = [(0, (0, 302, 3))]
    with pytest.raises(ValueError, match='^wire_source:1$'):
        inspector.verify_wire(data, schedule, [(0, bytes.fromhex('00000003 0000012e ff0080'))])


def as_wire(data, schedule):
    return [(t, struct.pack('!II', n, op) + data[o+8:o+8+n]) for t, (o, op, n) in schedule]


def test_loader_requires_encoded_bytes_even_when_frame_and_byte_counts_match():
    from acceptance.local_runtime.probe_siege_loader import matches_encoder

    data, timing = sample()
    encoded = analyze(data, timing)['wire_delivery']['fixed_100ms_clock']
    loader = dict(loader_pass=True, players=4, frames=5, identity_rewrite=False, fixed_100ms_clock=encoded)
    assert matches_encoder(data, loader)
    assert not matches_encoder(data, dict(loader, identity_rewrite=True))
    assert not matches_encoder(data, dict(loader, players=1))
    assert not matches_encoder(data, dict(loader, fixed_100ms_clock=None))
    stored = b''.join(data[o:o+8+n] for o, op, n in decode(data) if op in (300, 302))
    assert len(stored) == encoded['verified_bytes']
    wrong = dict(encoded, ordered_wire_sha256=hashlib.sha256(stored).hexdigest())
    assert not matches_encoder(data, dict(loader, fixed_100ms_clock=wrong))


def _streams():
    data, sidecar = sample()
    frames = decode(data)
    kept, schedule, _ = replay_schedules(frames, completion_times(sidecar, frames, len(data)))
    return data, kept, schedule, as_wire(data, schedule)


@pytest.mark.parametrize('change,reason', [
    ('swap', 'wire_content:2'), ('duplicate', 'wire_content:3'),
    ('drop', 'wire_missing:3'), ('cut', 'wire_truncated:3'),
    ('extra', 'wire_extra:4'), ('time', 'wire_time:2'), ('header', 'wire_header:2'),
])
def test_receiver_rejects_damage_after_source_check(change, reason):
    data, _, schedule, stream = _streams()
    (t1, a), (t2, b), (t3, c) = stream
    assert len(b) == len(c) and b[:8] == c[:8] and b != c
    altered = {
        'swap': [(t1, a), (t2, c), (t3, b)],
        'duplicate': [(t1, a), (t2, b), (t3, b)],
        'drop': stream[:-1], 'cut': stream[:-1] + [(t3, c[:-1])],
        'extra': stream + [(t3, b'x')],
        'time': [(t1, a), (t2 + 1, b), (t3, c)],
        'header': [(t1, a), (t2, b[:4] + b'\xff'*4 + b[8:]), (t3, c)]
    }[change]
    with pytest.raises(ValueError, match='^' + reason + '$'):
        inspector.verify_wire(data, schedule, iter(altered))


def test_receiver_accepts_every_split_coalescing_and_short_empty_frames():
    data = b''.join(struct.pack('!II', op, 0) for op in (300, 302, 302))
    frames = decode(data)
    _, schedule, _ = replay_schedules(frames, [1, 1, 1])
    wire = b''.join(frame for _, frame in as_wire(data, schedule))
    for index in range(len(wire)+1):
        result = inspector.verify_wire(data, schedule, [(0, wire[:index]), (0, wire[index:])])
        assert result['verified_bytes'] == 24 and result['verified_frames'] == 3
    chunks = ((0, wire[i:i+1]) for i in range(len(wire)))
    assert inspector.verify_wire(data, schedule, chunks)['verified_frames'] == 3


def test_inspect_rejects_swapped_equal_length_payloads_in_second_clock(monkeypatch):
    data, sidecar = sample()
    original = inspector.wire_chunks
    calls = []

    def corrupt(source, schedule):
        calls.append(True)
        if len(calls) == 2:
            a, b, c = as_wire(source, schedule)
            return iter([a, (b[0], c[1]), (c[0], b[1])])
        return original(source, schedule)

    monkeypatch.setattr(inspector, 'wire_chunks', corrupt)
    with pytest.raises(ValueError, match='^wire_content:2$'):
        analyze(data, sidecar)
