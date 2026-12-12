"""Identify low-frame-rate intervals from consecutive product FPS windows."""
from __future__ import annotations

import math
from datetime import datetime

RULE_ID = 'low-fps'
LOW_FPS = 45
SEVERE_FPS = 30
LOW_WINDOWS = 3
RECOVERY_WINDOWS = 3
CONTEXT_SECONDS = 15
CONTEXT_ROWS = 15


def utc_timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.utcoffset() is not None:
            return parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _integer(value, *, minimum=1):
    return type(value) is int and minimum <= value < 2**64


def present_window(data):
    value = data.get('fps')
    duration = data.get('duration_ms')
    count = data.get('frame_count')
    if (data.get('status') != 'ok' or type(value) not in (int, float)
            or not 0 <= value <= 10000 or not math.isfinite(value)
            or not _integer(count, minimum=0) or count != value
            or type(duration) is not int or not 900 <= duration <= 1100):
        return None
    source = data.get('source')
    if source == 'dxgi_present':
        pid, birth = data.get('pid'), data.get('process_created_filetime')
        start = utc_timestamp(data.get('window_start_utc'))
        end = utc_timestamp(data.get('window_end_utc'))
        if not (_integer(pid) and pid < 2**32 and _integer(birth)
                and data.get('clock_source', 'windows_qpc') == 'windows_qpc'
                and start is not None and end is not None
                and 900 <= round((end - start) * 1000) <= 1100
                and abs((end - start) * 1000 - duration) <= 2):
            return None
        return [source, pid, birth], start, end, value
    if source == 'surfaceflinger':
        serial, pid = data.get('serial'), data.get('guest_pid')
        start, end = data.get('bucket_start_ns'), data.get('bucket_end_ns')
        observed = utc_timestamp(data.get('observed_at_utc'))
        if (isinstance(serial, str) and len(serial) <= 128 and serial.strip()
                and data.get('clock_source', 'android_monotonic') == 'android_monotonic'
                and _integer(pid) and pid < 2**32
                and _integer(start, minimum=0) and _integer(end) and observed is not None
                and 900_000_000 <= end - start <= 1_100_000_000
                and abs(end - start - duration * 1_000_000) <= 2_000_000):
            return [source, serial, pid], start / 10**9, end / 10**9, value
    return None


def advance(state, data, *, part=None, line_no=None):
    """Update a persisted per-stream cursor and return a reason only on a hit."""
    # A repeated delivery and a new part header both consume retained lines.
    # A rescan of the exact same source position does not.
    elapsed_rows = 1
    if part is not None:
        position = [len(part), part, line_no]
        previous = state.get('position')
        if previous is not None:
            if position <= previous:
                return None
            # Tailer positions are zero-based. On rotation include the header at 0.
            elapsed_rows = line_no - previous[2] if part == previous[1] else line_no + 1
    if 'hit_at' in state:
        state['hit_rows'] = state.get('hit_rows', 0) + elapsed_rows
    reason = _advance_window(state, data)
    if part is not None:
        state['position'] = position
    return reason


def _advance_window(state, data):
    seq = data.get('sample_seq')
    event = present_window(data) if _integer(seq) else None
    if event is None:
        state.clear()
        return None
    identity, start, end, fps = event
    if identity == state.get('identity') and (end <= state['end'] or seq == state['seq']):
        # The monitor may publish a previously observed window again. New
        # delivery sequence numbers do not prove a new present observation.
        state['seq'] = max(state['seq'], seq)
        return None
    if (seq != state.get('seq', 0) + 1 or identity != state.get('identity')
            or abs(start - state.get('end', 0)) > .15):
        state.clear()
    state.update(seq=seq, identity=identity, end=end)
    if fps >= LOW_FPS:
        state['below'] = 0
        state['healthy'] = min(state.get('healthy', 0) + 1, RECOVERY_WINDOWS)
        if state['healthy'] == RECOVERY_WINDOWS:
            state.pop('hit_at', None)
            state.pop('hit_rows', None)
            state.pop('severe', None)
        return None
    state['healthy'] = 0
    state['below'] = min(state.get('below', 0) + 1, LOW_WINDOWS)

    hit_at = state.get('hit_at')
    outside = (hit_at is None or end - hit_at > CONTEXT_SECONDS
               or state.get('hit_rows', 0) > CONTEXT_ROWS)
    severe_hit = fps < SEVERE_FPS and (not state.get('severe') or outside)
    sustained_hit = state['below'] == LOW_WINDOWS and outside
    if severe_hit or sustained_hit:
        state['hit_at'] = end
        state['hit_rows'] = 0
        state['severe'] = state.get('severe', False) or fps < SEVERE_FPS
        return 'severe' if severe_hit else 'sustained'
    return None
