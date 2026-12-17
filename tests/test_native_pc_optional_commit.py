"""Optional read scheduling commits with the guarded pair, never a failed try."""
from copy import deepcopy

import pytest

import native_pc_collector as native
from collector import NativeClockBusy, SnapshotGap
from test_native_pc_battle_probe import runtime as memory_runtime, battle


def fields(_read, _context):
    return dict(actor_rows_status='available', actor_rows=[], roster_status='available',
                roster=dict(local_side=1, entries=[]), presence_status='unavailable', presence=None)


def collector(memory_runtime, monkeypatch):
    root, api, addresses = memory_runtime
    monkeypatch.setattr(native, '_capture_fields', fields)
    monkeypatch.setattr(native, 'capture_game_flow', lambda *_: dict(game_flow_status='unavailable'))
    monkeypatch.setattr(native, 'capture_stage_spawns', lambda *_: dict(stage_spawns_status='unavailable'))
    monkeypatch.setattr(native.time, 'monotonic', lambda: 10.)
    probe = battle.NativePcBattleProbe(root, api)
    value = native.NativePcCollector(root, probe_factory=lambda _: probe)
    value.connect()
    return value, probe, api, addresses


def test_failed_optional_outer_guard_rolls_back_then_gives_core_one_recovery_slot(memory_runtime, monkeypatch):
    value, probe, api, p = collector(memory_runtime, monkeypatch)
    calls = []

    def enemies(_read, context):
        calls.append(context['frame'])
        if len(calls) == 1:
            api.put(p['clock'] + battle.CLOCK_FRAME, '<I', context['frame'] + 1)
        return dict(enemies_status='available', enemies=dict(entities=[]))

    monkeypatch.setattr(native, 'capture_enemies', enemies)
    with pytest.raises(NativeClockBusy):
        value.read_lifecycle()
    assert value._next_enemy == float('-inf') and value._enemy_snapshot is None
    lifecycle = value.read_lifecycle()
    value.read_guarded_pair(lifecycle)
    assert calls == [30] and value._enemy_snapshot is None
    assert value._next_enemy == float('-inf')
    lifecycle = value.read_lifecycle()
    value.read_guarded_pair(lifecycle)
    assert calls == [30, 31] and value._next_enemy == 11.
    assert value._enemy_snapshot[1] == 31
    value.close()


@pytest.mark.parametrize('discard', ['unused', 'wrong_lifecycle', 'missing_roster'])
def test_uncommitted_pair_cannot_consume_optional_due_time(memory_runtime, monkeypatch, discard):
    value, probe, api, p = collector(memory_runtime, monkeypatch)
    calls = []
    monkeypatch.setattr(native, 'capture_enemies', lambda *_: calls.append(True) or
                        dict(enemies_status='available', enemies=dict(entities=[])))
    if discard == 'missing_roster':
        def incomplete(*args):
            return dict(fields(*args), roster_status='unavailable', roster=None)
        monkeypatch.setattr(native, '_capture_fields', incomplete)
    lifecycle = value.read_lifecycle()
    if discard != 'unused':
        with pytest.raises(SnapshotGap):
            value.read_guarded_pair(deepcopy(lifecycle) if discard == 'wrong_lifecycle' else lifecycle)
        assert value._next_enemy == float('-inf')
    monkeypatch.setattr(native, '_capture_fields', fields)
    value.read_guarded_pair(value.read_lifecycle())
    assert calls == [True] and value._enemy_snapshot is None
    value.read_guarded_pair(value.read_lifecycle())
    assert calls == [True, True] and value._enemy_snapshot is not None
    value.close()


@pytest.mark.parametrize('change', ['clock_reset', 'roots'])
def test_recovery_slot_is_not_inherited_by_new_native_identity(memory_runtime, monkeypatch, change):
    value, probe, api, p = collector(memory_runtime, monkeypatch)
    calls = []

    def enemies(_read, context):
        calls.append(context['frame'])
        if len(calls) == 1:
            api.put(p['clock'] + battle.CLOCK_FRAME, '<I', context['frame'] + 1)
        return dict(enemies_status='available', enemies=dict(entities=[]))

    monkeypatch.setattr(native, 'capture_enemies', enemies)
    with pytest.raises(NativeClockBusy):
        value.read_lifecycle()
    if change == 'clock_reset':
        api.put(p['clock'] + battle.CLOCK_FRAME, '<Iq', 0, 0)
    else:
        replacement = api.allocate()
        api.put(replacement, '<Q', p['stats_class'])
        api.put(replacement + battle.STATS_TOTAL_HEAL, '<ff', 0., 0.)
        api.put(p['logger'] + battle.LOGGER_STATS, '<Q', replacement)
    value.read_guarded_pair(value.read_lifecycle())
    assert len(calls) == 2 and value._enemy_snapshot is not None
    value.close()


@pytest.mark.parametrize('due', ['enemy', 'plan', 'actions'])
@pytest.mark.parametrize('restore', [False, True])
def test_stale_core_vetoes_due_enrichment_even_if_clock_returns(memory_runtime, monkeypatch, due, restore):
    from desktop_audit import sanitize_native_window
    value, probe, api, p = collector(memory_runtime, monkeypatch)
    clock = p['clock'] + battle.CLOCK_FRAME
    # Establish battle and plan scopes before checking deadline rollback.
    value._next_enemy = value._next_stage_plan = value._next_action_journal = 20
    value.read_guarded_pair(value.read_lifecycle())
    api.reads.clear()
    previous = probe._last_clock
    calls = []
    for field in ('enemies', 'stage_spawns', 'actions'):
        def capture(_read, context, name=field):
            calls.append(name)
            return {name + '_status': 'unavailable'}
        monkeypatch.setattr(native, 'capture_' + field, capture)
    value._next_enemy = 0 if due == 'enemy' else 20
    value._next_stage_plan = 0 if due == 'plan' else 20
    value._next_action_journal = 0 if due == 'actions' else 20
    initial = value._next_enemy, value._next_stage_plan, value._next_action_journal

    def cross(*args):
        # Change fixed time alone. Also change a counter so the full closing
        # validation must still run and must report both failures.
        api.put(clock, '<Iq', 30, (1 << 32) + 1)
        api.put(p['stats'] + battle.STATS_TOTAL_HEAL, '<f', 60.)
        return fields(*args)

    def restore_on_close(address, size):
        if restore and address == clock and api.reads.count((clock, 12)) == 3:
            api.put(clock, '<Iq', 30, 1 << 32)

    api.on_read = restore_on_close
    monkeypatch.setattr(native, '_capture_fields', cross)
    with pytest.raises(NativeClockBusy) as err:
        value.read_lifecycle()
    info = sanitize_native_window(err.value.native_window)
    assert info['skipped_enrichment'] == info['clock'] == info['counters'] == 1
    assert api.reads.count((clock, 12)) == 3
    assert not calls and value._pending is None and probe._last_clock == previous
    assert initial == (value._next_enemy, value._next_stage_plan, value._next_action_journal)
    assert not any(k in info for k in ('with_enemies', 'with_stage_spawns', 'with_actions'))
    monkeypatch.setattr(native, '_capture_fields', fields)
    api.on_read = None
    value.read_guarded_pair(value.read_lifecycle())
    assert not calls and api.reads.count((clock, 12)) == 5
    value.read_guarded_pair(value.read_lifecycle())
    assert calls == [{'enemy': 'enemies', 'plan': 'stage_spawns', 'actions': 'actions'}[due]]
    value.close()


def test_no_enrichment_no_intermediate_read(memory_runtime, monkeypatch):
    value, _, api, p = collector(memory_runtime, monkeypatch)
    value._next_enemy = value._next_stage_plan = value._next_action_journal = 20
    value.read_guarded_pair(value.read_lifecycle())
    assert api.reads.count((p['clock'] + battle.CLOCK_FRAME, 12)) == 2
    value.close()


@pytest.mark.parametrize('limit', ['calls', 'bytes'])
def test_checkpoint_never_spends_the_closing_reserve(memory_runtime, monkeypatch, limit):
    value, probe, api, p = collector(memory_runtime, monkeypatch)

    def consume_optional_budget(*args):
        if limit == 'calls':
            probe.reader.calls = battle.MAX_READ_CALLS - battle.GUARD_READ_RESERVE
        else:
            probe.reader.bytes_requested = battle.MAX_READ_BYTES - battle.GUARD_BYTE_RESERVE
        return fields(*args)

    monkeypatch.setattr(native, '_capture_fields', consume_optional_budget)
    monkeypatch.setattr(native, 'capture_enemies', lambda *_: dict(enemies_status='unavailable'))
    value.read_guarded_pair(value.read_lifecycle())
    assert api.reads.count((p['clock'] + battle.CLOCK_FRAME, 12)) == 2
    assert probe.reader.calls <= battle.MAX_READ_CALLS
    assert probe.reader.bytes_requested <= battle.MAX_READ_BYTES
    value.close()
