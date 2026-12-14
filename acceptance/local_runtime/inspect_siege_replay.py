"""Inspect private fixed replay framing/timing without granting gameplay capability.

No payload, identity, endpoint or local path is emitted. STEP (302) is deliberately
opaque: its presence/count does not prove preparation/combat or client logic time.
The timing sidecar uses the recorder's logical-byte reconstruction provenance.
"""
import argparse
from collections import Counter
import hashlib
import heapq
import json
from pathlib import Path
import struct

MAX_BYTES = 64 << 20
MAX_FRAMES = 100_000
FILTERED = {2, 6, 320, 328}
# The ARK-46 four-player sample has a frozen companion. Structural checks alone
# cannot distinguish a consistently retimed copy from the original sidecar.
PINNED_TIMINGS = {
    '06991c01a0442491327ccc3e3d92ea63a200f5339cea34f4b4c8b4ab0423abcd':
        'f6aa4901b3c4f41db83488d5b550d9dac2cb7f094becfbd8fc5f133d28d6b31d',
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def decode(data):
    require(0 < len(data) <= MAX_BYTES, 'recording_size_limit')
    frames = []
    offset = 0
    initialized = False
    while offset < len(data):
        require(len(frames) < MAX_FRAMES, 'frame_count_limit')
        require(offset + 8 <= len(data), 'truncated_header')
        op, size = struct.unpack_from('!II', data, offset)
        require(0 < op <= 65535 and size <= 1 << 20, 'invalid_header')
        require(offset + 8 + size <= len(data), 'truncated_payload')
        require(initialized or op in (2, 6, 300), 'initialization_not_at_start')
        initialized |= op == 300
        frames.append((offset, op, size))
        offset += 8 + size
    require(sum(op == 300 for _, op, _ in frames) == 1, 'initialization_count')
    return frames


def completion_times(sidecar, frames, byte_count):
    """Validate the recorder's byte provenance, then measure first availability.

    A wider retransmission can win the recorder's offset-first reconstruction
    even though all its bytes were already available from earlier segments.
    """
    require(sidecar.get('schema') == 1, 'timing_schema')
    require(isinstance(sidecar.get('frames'), list)
            and len(sidecar['frames']) == len(frames), 'timing_frame_count')
    segments = sidecar.get('segments')
    require(isinstance(segments, list) and 0 < len(segments) <= 1_000_000,
            'timing_segment_count')
    for row in segments:
        require(isinstance(row, dict) and all(type(row.get(k)) is int for k in
                ('tcp_sequence', 'flags', 'payload_bytes', 'capture_ns')), 'timing_segment_fields')
        require(0 <= row['tcp_sequence'] < 2**32 and 0 <= row['flags'] <= 255
                and 0 <= row['payload_bytes'] <= MAX_BYTES and row['capture_ns'] > 0,
                'timing_segment_range')
    syn = {r['tcp_sequence'] for r in segments if r['flags'] & 2}
    require(len(syn) == 1, 'timing_syn_missing_or_ambiguous')
    origin = (syn.pop() + 1) % 2**32
    spans = []
    for r in segments:
        if r['payload_bytes']:
            offset = (r['tcp_sequence'] + bool(r['flags'] & 2) - origin) % 2**32
            require(offset + r['payload_bytes'] <= byte_count, 'timing_segment_outside_stream')
            spans.append((offset, r['capture_ns'], r['payload_bytes']))
    timeline = []
    through = 0
    for offset, stamp, length in sorted(spans):
        require(offset <= through, 'timing_tcp_gap')
        if offset + length > through:
            timeline.append((through, offset + length, stamp))
            through = offset + length
    require(through == byte_count, 'timing_stream_length')
    index = 0
    for (offset, op, size), row in zip(frames, sidecar['frames']):
        require(isinstance(row, dict) and all(type(row.get(k)) is int for k in
                ('wire_offset', 'opcode', 'payload_bytes', 'first_byte_capture_ns', 'last_byte_capture_ns')),
                'timing_frame_fields')
        require((row['wire_offset'], row['opcode'], row['payload_bytes']) == (offset, op, size),
                'timing_frame_mismatch')
        while timeline[index][1] <= offset:
            index += 1
        first = timeline[index][2]
        while timeline[index][1] < offset + 8 + size:
            index += 1
        last = timeline[index][2]
        require((row['first_byte_capture_ns'], row['last_byte_capture_ns']) == (first, last),
                'timing_provenance_mismatch')
    return _first_complete_prefixes(spans, frames)


def _first_complete_prefixes(spans, frames):
    """Replay coverage in capture order. Pending segments wait for earlier holes."""
    spans.sort(key=lambda span: span[1])
    pending = []
    through = 0
    result = []
    for segment in spans:
        offset, stamp, length = segment
        if offset > through:
            heapq.heappush(pending, segment)
            continue
        if offset + length <= through:
            continue
        through = offset + length
        while pending and pending[0][0] <= through:
            start, _, size = heapq.heappop(pending)
            through = max(through, start + size)
        while len(result) < len(frames):
            start, _, size = frames[len(result)]
            if start + 8 + size > through:
                break
            result.append(stamp)
    require(len(result) == len(frames), 'timing_stream_length')
    return result


def fixed_schedule(kept_frames):
    return [(index * 100_000_000, frame) for index, frame in enumerate(kept_frames)]


def replay_schedules(frames, times):
    """Keep the pinned filter/order; change only the clock. No wall-clock sleeps."""
    require(len(frames) == len(times), 'clock_frame_count')
    require(all(type(t) is int and t >= 0 for t in times), 'clock_timestamp')
    require(all(a <= b for a, b in zip(times, times[1:])), 'clock_time_regression')
    kept = [(frame, stamp) for frame, stamp in zip(frames, times) if frame[1] not in FILTERED]
    require(bool(kept), 'empty_replay_queue')
    origin = kept[0][1]
    messages = [frame for frame, _ in kept]
    return messages, [(stamp - origin, frame) for frame, stamp in kept], fixed_schedule(messages)


def replay_clock(frames, schedule):
    """Drain a complete ordered schedule with a virtual monotonic clock.

    Equal deadlines preserve stream order. TCP capture reordering was handled by
    completion_times; removing/reordering a replay message is a different error.
    This consumes headers only, never payloads or client callbacks.
    """
    require(bool(frames) and len(schedule) == len(frames), 'replay_frame_count')
    now = 0
    digest = hashlib.sha256()
    for expected, (due, actual) in zip(frames, schedule):
        require(type(due) is int and due >= now, 'replay_clock_regression')
        require(actual == expected, 'replay_frame_order')
        now = due
        digest.update(struct.pack('!III', *actual))
    return {'delivered_frames': len(frames), 'final_time_ns': now,
            'ordered_headers_sha256': digest.hexdigest()}


def compare_clocks(frames, times):
    kept, captured, fixed = replay_schedules(frames, times)
    capture_run, fixed_run = replay_clock(kept, captured), replay_clock(kept, fixed)
    gaps = [b[0] - a[0] for a, b in zip(captured, captured[1:])]
    max_gap_index = max(range(len(gaps)), key=gaps.__getitem__) if gaps else None
    step = next((i for i, frame in enumerate(kept) if frame[1] == 302), None)
    return {
        'capture_completion_clock': capture_run, 'fixed_100ms_clock': fixed_run,
        'same_order_and_count': capture_run['ordered_headers_sha256'] == fixed_run['ordered_headers_sha256'],
        'fixed_early_messages': sum(b[0] < a[0] for a, b in zip(captured, fixed)),
        'fixed_late_messages': sum(b[0] > a[0] for a, b in zip(captured, fixed)),
        'equal_capture_deadline_pairs': sum(gap == 0 for gap in gaps),
        'largest_capture_gap': None if max_gap_index is None else {
            'from_replay_index': max_gap_index, 'to_replay_index': max_gap_index + 1,
            'capture_ns': gaps[max_gap_index], 'fixed_ns': 100_000_000},
        'first_step': None if step is None else {'replay_index': step,
            'capture_ns': captured[step][0], 'fixed_ns': fixed[step][0]},
        'scope': 'Offline header delivery clock only; STEP semantics, requests and client consumption unverified',
    }


def wire_chunks(data, schedule):
    """Model AutoChessBattleServer.Encoder without rewriting any identities."""
    source = memoryview(data)
    for due, (offset, op, size) in schedule:
        # Recording stores opcode then payload length. Netty sends length then opcode.
        header = struct.pack('!II', size, op)
        end = offset + 8 + size
        # Split the header as well as large opaque payloads at the same deadline.
        yield due, header[:3]
        yield due, header[3:]
        for pos in range(offset + 8, end, 4096):
            yield due, source[pos:min(pos + 4096, end)]


def verify_wire(data, schedule, chunks):
    """Reassemble without assuming write boundaries. Errors use one-based indices."""
    source = memoryview(data)
    pending = bytearray()
    digest = hashlib.sha256()
    count = total = now = 0
    for stamp, chunk in chunks:
        require(type(stamp) is int and stamp >= now, f'wire_time:{count + 1}')
        if not chunk:
            continue
        now = stamp
        pending.extend(chunk)
        pos = 0
        while pos < len(pending):
            index = count + 1
            require(count < len(schedule), f'wire_extra:{index}')
            if len(pending) - pos < 8:
                break
            due, (offset, expected_op, expected_size) = schedule[count]
            require(0 <= offset <= len(source) - 8
                    and struct.unpack_from('!II', source, offset) == (expected_op, expected_size)
                    and offset + 8 + expected_size <= len(source), f'wire_source:{index}')
            size, op = struct.unpack_from('!II', pending, pos)
            require((op, size) == (expected_op, expected_size), f'wire_header:{index}')
            end = pos + 8 + size
            if end > len(pending):
                break
            require(now == due, f'wire_time:{index}')
            actual = pending[pos:end]
            require(actual[8:] == source[offset + 8:offset + 8 + size], f'wire_content:{index}')
            digest.update(actual)
            total += len(actual)
            count += 1
            pos = end
        if pos:
            del pending[:pos]
    require(not pending, f'wire_truncated:{count + 1}')
    require(count == len(schedule) and count > 0, f'wire_missing:{count + 1}')
    return {'verified_frames': count, 'verified_bytes': total, 'final_time_ns': now,
            'ordered_wire_sha256': digest.hexdigest()}


def check_wire_delivery(data, frames, times):
    """Exercise both virtual clocks against the original validated recording."""
    _, captured, fixed = replay_schedules(frames, times)
    report = {'scope': 'offline_in_memory', 'recording_header': 'be32_opcode_then_payload_size',
              'wire_header': 'be32_payload_size_then_opcode', 'identity_rewrite': False}
    for name, schedule in [('capture_completion_clock', captured), ('fixed_100ms_clock', fixed)]:
        report[name] = verify_wire(data, schedule, wire_chunks(data, schedule))
    require(report['capture_completion_clock']['ordered_wire_sha256']
            == report['fixed_100ms_clock']['ordered_wire_sha256'], 'wire_clocks_disagree')
    return report


def inspect(data, expected_sha, sidecar):
    digest = hashlib.sha256(data).hexdigest()
    require(digest == expected_sha.lower(), 'recording_sha256_mismatch')
    expected_timing = PINNED_TIMINGS.get(digest)
    require(expected_timing is None or isinstance(sidecar, bytes), 'timing_raw_bytes_required')
    if isinstance(sidecar, bytes):
        require(len(sidecar) <= MAX_BYTES, 'timing_size_limit')
        if expected_timing is not None:
            require(hashlib.sha256(sidecar).hexdigest() == expected_timing, 'timings_sha256_mismatch')
        sidecar = json.loads(sidecar.decode('utf-8-sig'))
    frames = decode(data)
    times = completion_times(sidecar, frames, len(data))
    clocks = compare_clocks(frames, times)
    kept = [(frame, stamp) for frame, stamp in zip(frames, times) if frame[1] not in FILTERED]
    require(bool(kept), 'empty_replay_queue')
    captured = [(stamp - kept[0][1]) / 1e6 for _, stamp in kept]
    scheduled = [i * 100 for i in range(len(kept))]
    return {
        'schema': 1, 'kind': 'offline_fixed_replay_timing',
        'recording_sha256': digest, 'bytes': len(data), 'frames': len(frames),
        'opcode_counts': dict(sorted(Counter(op for _, op, _ in frames).items())),
        'framing_and_timing_sidecar_consistent': True,
        'tcp_fin_reported': sidecar.get('tcp_fin_seen') is True,
        'clock_comparison': clocks,
        'wire_delivery': check_wire_delivery(data, frames, times),
        'timing': {'replayed_frames': len(kept), 'filtered_opcodes': sorted(FILTERED),
                   'capture_complete_frame_span_ms': captured[-1],
                   'pinned_schedule_span_ms': scheduled[-1],
                   'max_absolute_schedule_error_ms': max(abs(a-b) for a, b in zip(captured, scheduled)),
                   'clock_meaning': 'TCP capture completion; not client logic frames'},
        'step_messages': sum(op == 302 for _, op, _ in frames),
        'round_semantics': 'unverified', 'prepare_combat_prepare_combat': 'not_verified',
        'client_replay_executed': False, 'production_hooks_verified': False,
        'go_configurations': [],
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--recording', type=Path, required=True)
    cli.add_argument('--sha256', required=True)
    cli.add_argument('--timings', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    args = cli.parse_args()
    if args.output.exists():
        require(not any(args.output.samefile(path) for path in (args.recording, args.timings)),
                'output_aliases_input')
    require(args.recording.stat().st_size <= MAX_BYTES, 'recording_size_limit')
    require(args.timings.stat().st_size <= MAX_BYTES, 'timing_size_limit')
    timing_bytes = args.timings.read_bytes()
    result = inspect(args.recording.read_bytes(), args.sha256, timing_bytes)
    result['timings_sha256'] = hashlib.sha256(timing_bytes).hexdigest()
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
