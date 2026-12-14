from copy import deepcopy

import pytest

from event_stream import BarrierBusy, EventStream, StreamGap, baseline_barrier, copy_event_record
from stats_core import Statistics


def test_receipt_copy_detaches_a_shared_history_without_splitting_its_proofs():
    proof = {'amounts': [75]}
    record = {'proof': proof}
    world, player = {1: record}, {1: record}
    memo = {}
    copy_event_record(world, memo)
    copy_event_record(player, memo)
    staged_world, staged_player, staged_proof = deepcopy((world, player, proof), memo)

    assert staged_world is not world and staged_player is not player
    assert staged_world[1] is staged_player[1] and staged_world[1] is not record
    assert staged_player[1]['proof'] is staged_proof and staged_proof is not proof
    staged_proof['amounts'].append(2)
    assert proof['amounts'] == [75]


def test_list_receipts_keep_aliases_cycles_types_and_custom_copy_policy():
    class OwnedList(list):
        def __deepcopy__(self, memo):
            return OwnedList(['custom'])

    shared = [{'flags': [False, 0, 0.0, None, '0']}, OwnedList(['input'])]
    record = {'left': shared, 'right': shared, 'tuple': (shared,)}
    shared.append(record)
    memo = {}
    detached = copy_event_record(record, memo)
    assert detached is not record
    assert detached['left'] is detached['right'] is detached['tuple'][0] is deepcopy(shared, memo)
    assert detached['left'] is not shared and detached['left'][2] is detached
    assert type(detached['left'][1]) is OwnedList and detached['left'][1] == ['custom']
    flags = detached['left'][0]['flags']
    assert list(map(type, flags)) == [bool, int, float, type(None), str]
    flags[0] = True
    assert shared[0]['flags'][0] is False


def stream():
    stats = Statistics('battle', 30, event_coverage=True)
    stats.register_source('a', 'host')
    stats.register_source('token', 'host')
    stats.snapshot(30, {'a': {'damage': 1000, 'healing': 500},
                        'token': {'damage': 0, 'healing': 0}})
    return stats, EventStream(stats, session='battle', baseline_frame=900,
                              baseline_sequence=10)


def test_same_frame_after_barrier_and_replay_do_not_change_snapshot():
    stats, receiver = stream()
    event = dict(session='battle', sequence=11, frame=900, game_time=30,
                 source='a', kind='damage', amount=20)
    receiver.accept(**event)
    receiver.accept(**event)
    assert stats.result()['rows']['host']['damage'] == 1000
    assert stats.result()['rows']['host']['observed_damage'] == 20


def test_nested_receipt_is_detached_without_changing_shared_proofs():
    _, receiver = stream()
    proof = {'values': [21, None]}
    raw = {'proof': proof, 'references': [proof]}
    receiver.accept(session='battle', sequence=11, frame=900, game_time=30,
                    source='a', kind='damage', amount=20, replay_record=raw)
    stored = receiver.received[11]
    proof['values'].append(99)
    assert stored['proof']['values'] == [21, None]
    assert stored['references'][0] is stored['proof']


def test_staged_history_reuses_owned_proofs_without_leaking_mutable_records(monkeypatch):
    import event_stream
    _, owner = stream()
    fields = dict(session='battle', sequence=11, frame=900, game_time=30,
                  source='a', kind='damage', amount=20)
    record = {'proof': {'layers': [1, 2]}}
    owner.accept(**fields, replay_record=record)
    with monkeypatch.context() as guard:
        guard.setattr(event_stream, 'copy_event_record', lambda *a: pytest.fail('old receipt copied'))
        staged = deepcopy(owner)
        assert staged.received is not owner.received
        assert staged.received._records[11] is owner.received._records[11]
        staged.accept(**fields, replay_record=record)
    record['proof']['layers'].clear()
    for stream_copy in (staged, owner):
        stream_copy.received[11]['proof']['layers'].append(99)
        assert stream_copy.received[11]['proof']['layers'] == [1, 2]
    staged.accept(**dict(fields, sequence=12), replay_record=record)
    assert list(owner.received) == [11] and list(staged.received) == [11, 12]
    with pytest.raises(StreamGap, match='conflicts'):
        staged.accept(**fields, replay_record=record)
    assert not owner.closed and owner.sequence == 11


def test_staged_receipts_preserve_strict_atomic_replay_types():
    from test_atomic_hp_protocol import prefix
    from event_stream import EventReceipts
    receipts = EventReceipts()
    for event in prefix():
        receipts._append_owned(event['sequence'], event)
    staged = deepcopy(receipts)
    event = staged[1]
    assert staged.resolve_settlements([event], 8, 1, accepted_sequence=3) == ({}, {})
    event['proof']['atomic_hp_pending']['version'] = True
    assert event == receipts[1]
    with pytest.raises(ValueError, match='accepted raw replay changed'):
        staged.resolve_settlements([event], 8, 1, accepted_sequence=3)


def test_barrier_retries_when_the_native_battle_changes_without_a_clock_change():
    before = dict(sequence=10, epoch=4, active=0, frame=1, game_time=0,
                  damage_settlement_scope=3)
    after = dict(before, damage_settlement_scope=4)
    with pytest.raises(BarrierBusy, match='damage_settlement_scope'):
        baseline_barrier(before, dict(frame=1, game_time=0), after)


def test_barrier_diagnostic_separates_event_sequence_and_snapshot_clock_changes():
    mark = dict(sequence=10, epoch=4, active=0, frame=2, game_time=0)
    with pytest.raises(BarrierBusy, match=r'\(sequence, snapshot_frame\)$'):
        baseline_barrier(mark, dict(frame=1, game_time=0), dict(mark, sequence=11))


@pytest.mark.parametrize('change', [dict(sequence=12), dict(frame=899),
                                    dict(session='other'), dict(source='unknown')])
def test_invalid_or_missing_event_closes_coverage(change):
    stats, receiver = stream()
    event = dict(session='battle', sequence=11, frame=900, game_time=30,
                 source='a', kind='damage', amount=20)
    event.update(change)
    with pytest.raises(StreamGap):
        receiver.accept(**event)
    assert stats.result()['rows']['host']['event_coverage_complete'] is False
    assert stats.result()['rows']['host']['damage'] == 1000


def test_conflicting_replay_and_out_of_order_frame_close_coverage():
    stats, receiver = stream()
    event = dict(session='battle', sequence=11, frame=900, game_time=30,
                 source='token', kind='shield_absorbed', amount=2)
    receiver.accept(**event)
    with pytest.raises(StreamGap):
        receiver.accept(**{**event, 'amount': 3})
    assert stats.result()['rows']['host']['shield_absorbed'] == 2
    assert stats.result()['rows']['host']['event_coverage_complete'] is False


def test_watermark_detects_missing_tail_and_stop_closes_coverage():
    stats, receiver = stream()
    with pytest.raises(StreamGap):
        receiver.watermark(session='battle', sequence=11, frame=901, game_time=30)
    assert stats.result()['rows']['host']['event_coverage_end'] == 30


def test_prebaseline_event_never_counted():
    stats, receiver = stream()
    with pytest.raises(StreamGap):
        receiver.accept(session='battle', sequence=10, frame=900, game_time=30,
                        source='a', kind='damage', amount=20)
    assert stats.result()['rows']['host']['observed_damage'] == 0


def test_gap_ends_at_last_event_not_a_later_snapshot():
    stats, receiver = stream()
    stats.snapshot(32, {'a': {'damage': 1200, 'healing': 500},
                        'token': {'damage': 0, 'healing': 0}})
    receiver.accept(session='battle', sequence=11, frame=930, game_time=31,
                    source='a', kind='damage', amount=100)
    with pytest.raises(StreamGap):
        receiver.accept(session='battle', sequence=13, frame=960, game_time=32,
                        source='a', kind='damage', amount=100)
    result = stats.result()['rows']['host']
    assert result['event_coverage_end'] == 31
    assert result['damage'] == 1200


def test_watermark_advances_reliable_coverage_and_rejects_older_events():
    stats, receiver = stream()
    stats.snapshot(32, {'a': {'damage': 1000, 'healing': 500},
                        'token': {'damage': 0, 'healing': 0}})
    receiver.watermark(session='battle', sequence=10, frame=930, game_time=31)
    with pytest.raises(StreamGap):
        receiver.accept(session='battle', sequence=11, frame=920, game_time=30.5,
                        source='a', kind='damage', amount=1)
    assert stats.result()['rows']['host']['event_coverage_end'] == 31


@pytest.mark.parametrize('frame,game_time', [(899, 30), (900, 31), (930, float('nan')), (930, 33)])
def test_invalid_watermark_closes_coverage(frame, game_time):
    stats, receiver = stream()
    stats.snapshot(32, {'a': {'damage': 1000, 'healing': 500},
                        'token': {'damage': 0, 'healing': 0}})
    with pytest.raises(StreamGap):
        receiver.watermark(session='battle', sequence=10, frame=frame, game_time=game_time)
    assert stats.result()['rows']['host']['event_coverage_end'] == 30


def test_overkill_evidence_crosses_the_ordered_receiver_and_is_compared_on_replay():
    stats, receiver = stream()
    event = dict(session='battle', sequence=11, frame=900, game_time=30,
                 source='token', kind='damage', amount=200,
                 target='enemy_1', real_delta=-44, hp_before=44, hp_after=0,
                 killed=True, target_type=0, damage_type=1, shield_absorbed=0)
    receiver.accept(**event)
    row = stats.result()['rows']['host']
    assert row['overkill_damage'] == 156
    assert row['overkill_coverage_complete'] is True
    receiver.accept(**event)
    with pytest.raises(StreamGap):
        receiver.accept(**{**event, 'hp_before': 45})
    assert stats.result()['rows']['host']['overkill_coverage_complete'] is False


def test_invalid_supplemental_hp_evidence_never_closes_the_damage_stream():
    stats, receiver = stream()
    receiver.accept(session='battle', sequence=11, frame=900, game_time=30,
                    source='a', kind='hp_damage', amount=float('nan'))
    receiver.accept(session='battle', sequence=12, frame=900, game_time=30,
                    source='a', kind='damage', amount=20)
    row = stats.result()['rows']['host']
    assert row['observed_damage'] == 20
    assert row['event_coverage_complete'] is True


def test_skill_window_events_cross_the_ordered_receiver():
    stats, receiver = stream()
    receiver.accept(session='battle', sequence=11, frame=900, game_time=30,
                    source='a', kind='skill_start', amount=1,
                    target_instance='Character.OnSkillStart', skill_key='k',
                    skill_name='技能A')
    receiver.accept(session='battle', sequence=12, frame=900, game_time=30,
                    source='a', kind='damage', amount=20, target='enemy_1')
    receiver.accept(session='battle', sequence=13, frame=900, game_time=30,
                    source='a', kind='skill_end', amount=1,
                    target_instance='Character.OnSkillFinish', skill_key='k')
    row = stats.result()['rows']['host']
    assert row['skill_damage'] == 20
    assert row['non_skill_damage'] == 0
    assert row['skill_split_complete'] is True
    assert row['event_coverage_complete'] is True


def test_character_finish_ends_an_unfinished_skill_window_at_the_event_frame():
    stats, receiver = stream()
    stats.advance(35)
    receiver.accept(session='battle', sequence=11, frame=900, game_time=30,
                    source='a', kind='skill_start', amount=1, skill_key='skill')
    receiver.accept(session='battle', sequence=12, frame=930, game_time=31,
                    source='a', kind='damage', amount=20)
    receiver.accept(session='battle', sequence=13, frame=960, game_time=32,
                    source='a', kind='skill_end', amount=1,
                    target_instance='BattleController.OnCharacterFinished')
    receiver.accept(session='battle', sequence=14, frame=990, game_time=33,
                    source='a', kind='damage', amount=5)
    row = stats.result()['rows']['host']
    assert row['skill_active_seconds'] == 2
    assert row['skill_damage'] == 20
    assert row['non_skill_damage'] == 5
    assert row['skill_split_complete'] is True


@pytest.mark.parametrize('repeat', [{}, {'target': 'enemy_b'}, {'frame': 901}])
def test_duplicate_enemy_entry_does_not_break_the_damage_stream(repeat):
    stats, receiver = stream()
    stats.observe_enemy_entry(900, complete=True)
    spawn = dict(session='battle', sequence=11, frame=900, game_time=30,
                 source=None, kind='enemy_enter', amount=0, target='enemy_a',
                 target_instance='7')
    receiver.accept(**spawn)
    receiver.accept(**{**spawn, 'sequence': 12, **repeat})
    receiver.accept(session='battle', sequence=13, frame=repeat.get('frame', 900), game_time=30,
                    source='a', kind='damage', amount=20)
    result = stats.result()
    assert result['enemy_entry'] == {
        'complete': False,
        'start_frame': 900,
        'events': [{'instance_uid': '7', 'eid': 'enemy_a', 'frame': 900, 'game_time': 30}],
    }
    assert result['rows']['host']['observed_damage'] == 20
    assert result['rows']['host']['event_coverage_complete']
    assert receiver.sequence == 13


def _reborn_event(**overrides):
    return dict(session='battle', sequence=11, frame=900, game_time=30,
                source=None, kind='enemy_reborn', amount=60_000,
                target='enemy_1506_patrt', target_instance='7',
                hp_before=0, hp_after=60_000, phase_total_hp=120_000,
                phase_count=2, phase_from_birth=True) | overrides


def test_rebirth_life_pool_is_not_outgoing_damage_or_another_enemy():
    stats, receiver = stream()
    reborn = _reborn_event()
    receiver.accept(**reborn)
    receiver.accept(**reborn)
    receiver.accept(**_reborn_event(sequence=12, hp_before=20, hp_after=1_000,
                                    amount=1_000, phase_total_hp=121_000, phase_count=3))
    receiver.accept(session='battle', sequence=13, frame=900, game_time=30,
                    source='a', kind='damage', amount=20)
    result = stats.result()
    assert result['enemy_phases'] == {
        'complete': True,
        'instances': {'7': {'eid': 'enemy_1506_patrt', 'frame': 900, 'game_time': 30,
                            'phase_total_hp': 121_000, 'phase_count': 3,
                            'phase_from_birth': True}},
    }
    assert 'enemy_entry' not in result
    assert result['rows']['host']['observed_damage'] == 20


@pytest.mark.parametrize('overrides', [
    {}, {'phase_count': 3}, {'phase_count': 3, 'phase_total_hp': 180_000, 'hp_before': True},
    {'phase_count': 3, 'phase_total_hp': 180_000, 'phase_from_birth': False},
])
def test_invalid_rebirth_keeps_the_first_phase_total_and_damage(overrides):
    stats, receiver = stream()
    receiver.accept(**_reborn_event())
    receiver.accept(**_reborn_event(sequence=12, **overrides))
    receiver.accept(session='battle', sequence=13, frame=900, game_time=30,
                    source='a', kind='damage', amount=20)
    result = stats.result()
    assert not result['enemy_phases']['complete']
    assert result['enemy_phases']['instances']['7']['phase_total_hp'] == 120_000
    assert result['rows']['host']['observed_damage'] == 20
    assert result['rows']['host']['event_coverage_complete']


def test_rebirth_coverage_reports_a_shared_gap_without_discarding_accepted_phases():
    stats, receiver = stream()
    receiver.accept(**_reborn_event(phase_count=1, phase_total_hp=60_000, phase_from_birth=False))
    assert stats.result()['enemy_phases']['complete']
    with pytest.raises(StreamGap, match='sequence gap'):
        receiver.accept(**_reborn_event(sequence=13))
    phases = stats.result()['enemy_phases']
    assert not phases['complete']
    assert not phases['instances']['7']['phase_from_birth']
    assert phases['instances']['7']['phase_total_hp'] == 60_000
    assert receiver.sequence == 11


@pytest.mark.parametrize('target,ticks,valid', [
    ('enemy_1061_zomshd', 7, True), ('enemy_1061_zomshd_2', 7, True),
    ('enemy_a', 7, False), ('enemy_1061_zomshd', 6, False), ('enemy_1061_zomshd', True, False),
])
def test_compact_shieldguard_hp_is_validated_before_telemetry(target, ticks, valid):
    stats, receiver = stream()
    stats.observe_enemy_state(900, complete=True)
    record = dict(session='battle', sequence=11, frame=900, game_time=30, source=None,
                  kind='enemy_hp', amount=0, target=target, target_instance='10',
                  hp_before=20, hp_after=27, enemy_max_hp=100, enemy_regen_ticks=ticks)
    receiver.accept(**record)
    receiver.accept(**record)
    if valid:
        assert [e['enemy_regen_ticks'] for e in stats.enemy_state_events] == [7]
    else:
        assert stats.enemy_state_incomplete and not stats.enemy_state_events
