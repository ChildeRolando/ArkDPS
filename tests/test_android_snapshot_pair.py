"""Offline Android totals with a clock that ticks between guarded requests."""
from types import SimpleNamespace
import struct

import pytest

from battle_lifecycle import BattleRuntime
from collector import (CERTIFIED_ANDROID_BUILDS, Collector, EnemyReader, LOGGER_CONTROLLER,
                       TcpChannel, gs)
from event_capture import CaptureRetry, LiveEventCapture
from roster import build_operations
from snapshot_adapter import PairMismatch
from test_meter import blocks
from test_roster import data_bytes, populated_player, string_bytes


class FrameChannel:
    controller, native, static = 100, 200, 300
    frame = 10
    state = 2
    paused = False
    fault = None

    def __init__(self, build):
        self.calls = []
        self.ops, self.layout = build_operations(
            self.controller, character_data_offset=build.character_data_offset)

    def transaction_read(self, operations):
        controller, logger, stats, entries = [bytearray(op[-1]) for op in operations]
        struct.pack_into('<Q', controller, gs.BattleControllerFields.UNITY_CACHED_PTR, self.native)
        struct.pack_into('<i', controller, gs.BattleControllerFields.M_STATE, self.state)
        struct.pack_into('<Q', logger, LOGGER_CONTROLLER, self.controller)
        struct.pack_into('<f', stats, gs.BattleStatsFields.TOTAL_DAMAGE, self.frame * 10)
        struct.pack_into('<i', entries, gs.ListInternal.SIZE, 1)
        return [controller, logger, stats, entries]

    def guarded_transaction_read(self, operations, guard_addr, guard_size=4, max_attempts=8):
        assert guard_addr == self.static + gs.BattleControllerStaticFields.FIXED_FRAME_COUNT
        assert guard_size == 4
        TcpChannel._encode_operations(operations)  # Validate references and transport limits.
        frame = self.frame
        values = []
        counters = any(op[:2] == ('direct', guard_addr) for op in operations)
        roster = self.ops[0] in operations
        self.calls.append((frame, counters, roster))
        if counters:
            headers = self.transaction_read(operations[:4])
            clock_frame = frame + int(self.fault == 'wrong_clock')
            clock = struct.pack('<IQ', clock_frame, frame * gs.FP_ONE // 30).ljust(operations[4][-1], b'\0')
            key, summary, head, types = blocks([0, frame * 10, 0, 0, 0, 0])
            if self.fault == 'unread_counter':
                key = None
            managed = self.controller + int(self.fault == 'rebound')
            values = [*headers, clock, bytes(16), key, summary, head, types,
                      struct.pack('<Q', managed), *headers]
        if roster:
            offset = len(values)
            assert operations[offset:] == [
                op if op[0] == 'direct' else (op[0], op[1] + offset, *op[2:])
                for op in self.ops]
            results = [None] * len(self.ops)
            controller = bytearray(self.ops[0][-1])
            fields = gs.BattleControllerFields
            struct.pack_into('<Q', controller, fields.UNITY_CACHED_PTR, self.native + int(self.fault == 'owner'))
            struct.pack_into('<i', controller, fields.M_STATE, 3 if self.fault == 'state' else self.state)
            results[self.layout['controller']] = controller
            player = populated_player(results, self.layout, (1,))
            data, key, _ = player['characters'][0]
            results[data] = data_bytes('char_a', 1)
            results[key] = None if self.fault == 'unread_roster' else string_bytes('char_a')
            values.extend(results)
        assert len(values) == len(operations)
        if not self.paused:
            self.frame += 1
        end = frame + int(self.fault == 'torn')
        return values, TcpChannel._make_guard_result(1, frame, end, guarded=True)


@pytest.fixture(params=CERTIFIED_ANDROID_BUILDS, ids=lambda build: build.reference_version)
def android(monkeypatch, request):
    collector = Collector.__new__(Collector)
    collector.android_build = request.param
    channel = FrameChannel(collector.android_build)
    mc = SimpleNamespace(process_instance=('boot', 1), pid=10, channel=lambda: channel)
    collector.core = SimpleNamespace(mc=mc, _chan=channel, bc_addr=channel.controller,
        _bc_static_fields=channel.static, _decode_battle_clock_snapshot=EnemyReader._decode_battle_clock_snapshot)
    collector.names, collector.log = {}, None
    collector.last_pid_check = float('inf')
    collector._check_process_identity = lambda: None
    collector._lifecycle_reader = SimpleNamespace(sample=lambda: dict(
        battle=(channel.controller, channel.native), ready=True, transiting=False,
        source='level_main_01-07', target='', state=channel.state,
        metadata=dict(platform='android', stage_id='level_main_01-07', evidence='fixture')))
    monkeypatch.setattr('roster.check_battle_layout', lambda *_: None)
    return collector, channel


def test_android_totals_and_roster_share_a_guard_while_playing_and_paused(android):
    collector, channel = android
    runtime = BattleRuntime()
    frames = (10, 11, 12, 12, 12, 13)
    for frame, paused in zip(frames, (False, False, True, True, False, False)):
        channel.paused = paused
        observation = runtime.poll(collector)
        assert observation.generation == 1
        assert observation.roster.frame == observation.sample['frame'] == frame
        assert observation.roster.entries[0].cid == 'char_a'
        assert runtime.display_sample()['sum_damage'] == frame * 10
    assert channel.calls == [(frame, True, True) for frame in frames]


@pytest.mark.parametrize('fault', ['unread_counter', 'unread_roster', 'torn', 'wrong_clock', 'owner', 'state'])
def test_android_bad_pair_preserves_last_accepted_sample(android, fault):
    collector, channel = android
    runtime = BattleRuntime()
    channel.paused = True
    baseline = runtime.poll(collector)
    channel.frame, channel.fault = 11, fault
    with pytest.raises(CaptureRetry) as retry:
        runtime.poll(collector)
    if fault == 'torn':
        assert isinstance(retry.value.__cause__, PairMismatch)
        assert retry.value.__cause__.reason == 'guard_changed'
    else:
        assert not isinstance(retry.value.__cause__, PairMismatch)
    assert runtime.sessions.latest_sample == baseline.sample
    assert runtime.display_sample()['sum_damage'] == 100
    channel.fault = None
    assert runtime.poll(collector).generation == baseline.generation
    assert runtime.display_sample()['sum_damage'] == 110


def test_android_common_guard_still_checks_closing_lifecycle(android):
    collector, channel = android
    runtime = BattleRuntime()
    baseline = runtime.poll(collector)
    before = collector.read_lifecycle()
    bracket = iter((before, dict(before, battle=(999, 888))))
    collector._lifecycle_reader.sample = lambda: next(bracket)
    with pytest.raises(CaptureRetry) as retry:
        runtime.poll(collector)
    assert retry.value.__cause__.reason == 'lifecycle_changed'
    assert channel.calls == [(10, True, True), (11, True, True)]
    assert runtime.sessions.latest_sample == baseline.sample


@pytest.mark.parametrize('fault', ['rebound', 'torn', 'wrong_clock', 'owner', 'state', 'unread_counter', 'unread_roster'])
def test_rejected_transaction_checks_for_departure_before_address_reuse(android, fault):
    collector, channel = android
    runtime = BattleRuntime()
    first = runtime.poll(collector)
    lifecycle = collector._lifecycle_reader.sample
    opening = lifecycle()
    bracket = iter((opening, dict(opening, battle=None, state=None, ready=False)))
    collector._lifecycle_reader.sample = lambda: next(bracket)
    channel.fault = fault
    ended = runtime.poll(collector)
    assert ended.kind == 'end' and ended.reason == 'battle_absent'
    assert runtime.display_sample()['sum_damage'] == 100
    collector._lifecycle_reader.sample = lifecycle
    resolved = []
    collector.core._resolve_battle_clock = lambda: resolved.append(1) or True
    channel.fault = None
    next_battle = runtime.poll(collector)
    assert next_battle.generation == first.generation + 1
    assert next_battle.sample['sum_damage'] == 120
    if fault == 'rebound':
        assert resolved == [1]


def test_android_observer_keeps_its_original_barriers(android):
    collector, channel = android
    mark = dict(sequence=0, epoch=0, active=0, frame=10,
                game_time=(10 * gs.FP_ONE // 30) / gs.FP_ONE)
    marks, acks = [], []
    observer = SimpleNamespace(mark=lambda: marks.append(len(channel.calls)) or mark,
                               read_through=lambda _: dict(events=[]), commit_events=acks.append)
    observation = BattleRuntime().poll(collector, observer)
    assert observation.events['before'] == observation.events['after'] == mark
    assert marks == [0, 1] and acks == [0]
    assert channel.calls == [(10, True, True)]


def test_incomplete_joint_read_cannot_borrow_an_independent_roster(android):
    collector, channel = android
    channel.paused = True
    runtime = BattleRuntime()
    baseline = runtime.poll(collector)
    channel.frame = 11
    collector.read_snapshot_pair = lambda: (collector.read(), None)
    with pytest.raises(CaptureRetry):
        runtime.poll(collector)
    assert runtime.sessions.latest_sample == baseline.sample
    assert channel.calls == [(10, True, True), (11, True, False)]


def test_android_observer_cannot_commit_a_pair_if_the_closing_mark_changed(android):
    collector, channel = android
    channel.paused = True
    marks, consumed = [], []

    def mark():
        marks.append(len(channel.calls))
        return dict(sequence=0, epoch=len(marks), active=0, frame=10,
                    game_time=(10 * gs.FP_ONE // 30) / gs.FP_ONE)

    observer = SimpleNamespace(mark=mark, read_through=consumed.append, commit_events=consumed.append)
    runtime = BattleRuntime()
    with pytest.raises(CaptureRetry, match='epoch'):
        runtime.poll(collector, observer)
    assert consumed == [] and runtime.sessions.latest_sample is None
    assert 1 <= len(channel.calls) <= 3
    assert marks == [n for i in range(len(channel.calls)) for n in (i, i + 1)]
    assert all(counters and roster for _, counters, roster in channel.calls)


def test_unscoped_totals_and_terminal_pair_use_the_same_guard(android):
    collector, channel = android
    lifecycle = collector._lifecycle_reader.sample

    def scoped_stage():
        before = lifecycle()
        before['metadata']['stage_id'] = 'Activities/ACT3AUTOCHESS/level_act3autochess_m01'
        return before

    collector._lifecycle_reader.sample = scoped_stage
    runtime = BattleRuntime()
    first = runtime.poll(collector)
    assert first.kind == 'sample' and first.sample['sum_damage'] == 100
    assert 'autochess_context' not in first.sample
    channel.state = 3
    final = runtime.poll(collector)
    assert final.kind == 'terminal' and final.sample['sum_damage'] == 110
    assert channel.calls == [(10, True, True), (11, True, True)]


@pytest.mark.parametrize('observe', [False, True])
def test_standalone_capture_retries_a_torn_pair_without_losing_coverage(android, observe):
    collector, channel = android
    marks, acks = [], []

    def mark():
        frame = channel.frame if len(marks) % 2 == 0 else marks[-1]
        marks.append(frame)
        return dict(sequence=0, epoch=0, active=0, frame=frame,
                    game_time=(frame * gs.FP_ONE // 30) / gs.FP_ONE)

    observer = SimpleNamespace(mark=mark, read_through=lambda _: dict(events=[]), commit_events=acks.append)
    capture = LiveEventCapture(collector, observer if observe else None)
    assert capture.sample()['rows']['char_a']['damage'] == 100
    channel.fault = 'torn'
    with pytest.raises(CaptureRetry) as retry:
        capture.sample()
    assert isinstance(retry.value.__cause__, PairMismatch)
    assert not capture.closed and capture.last_sample['frame'] == 10
    assert acks == ([0] if observe else [])
    channel.fault = None
    marks.clear()
    assert capture.sample()['rows']['char_a']['damage'] == 120
    assert acks == ([0, 0] if observe else [])
    assert channel.calls == [(frame, True, True) for frame in (10, 11, 12)]
