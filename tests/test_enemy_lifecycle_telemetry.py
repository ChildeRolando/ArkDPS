from types import SimpleNamespace

import pytest

from collector import EnemyTelemetry


def enemy(uid, *, eid='enemy_a', hp=75, max_hp=100, roster_id=1,
          lifecycle='active', alive=True):
    return SimpleNamespace(
        instance_uid=uid, roster_id=roster_id, spawn_order=roster_id, eid=eid,
        lifecycle=lifecycle, alive=alive, hp=hp, max_hp=max_hp,
        atk=1, def_=2, res=3, mspd=4, aspd=5,
    )


def event(sequence, frame, kind, *, uid='10', eid='enemy_a', **details):
    return dict(sequence=sequence, frame=frame, game_time=frame / 30,
                kind=kind, instance_uid=uid, eid=eid, **details)


class Battle:
    def __init__(self, *snapshots):
        self.now = 0
        self.polls = 0
        self.events = []
        self.snapshots = iter(snapshots)
        self.telemetry = EnemyTelemetry(self, clock=lambda: self.now, bootstrap=lambda _: True)

    def poll_fast(self):
        self.polls += 1
        frame, rows = next(self.snapshots)
        return dict(ok=True, fixed_frame=frame, enemies=rows)

    def sample(self, frame, *new_events, complete=True, damage=0, phases=None, start_frame=10):
        self.events.extend(new_events)
        return self.telemetry.sample(
            game_time=frame / 30, frame=frame, our_damage=damage,
            enemy_state=dict(start_frame=start_frame, complete=complete, events=self.events),
            enemy_phases=phases,
        )


def test_device_rows_use_current_assets_for_exact_ids_and_native_id_fallback():
    shrine = enemy('1', eid='trap_011_ore')
    shrine.name = shrine.eid
    native = enemy('2', eid='trap_1112_acblzd')
    native.name = '场内名称'
    unknown = enemy('5', eid='trap_unknown_snapshot')
    unknown.name = '场内未知名称'
    battle = Battle((10, [shrine, native, unknown]))
    seed = battle.sample(10)
    expected = {
        '1': ('trap_011_ore', '源石祭坛'),
        '2': ('trap_1112_acblzd', '盟约寒风'),
        '5': ('trap_unknown_snapshot', 'trap_unknown_snapshot'),
    }
    assert {row['instance_uid']: (row['eid'], row['name']) for row in seed['rows']} == expected
    assert {(row['hp'], row['max_hp']) for row in seed['rows']} == {(75, 100)}
    assert (native.name, unknown.name) == ('场内名称', '场内未知名称')

    result = battle.sample(
        11,
        event(1, 11, 'enemy_enter', uid='3', eid='trap_086_larva', hp_after=100),
        event(2, 11, 'enemy_enter', uid='4', eid='trap_future_unknown', hp_after=100),
    )
    assert {row['instance_uid']: (row['eid'], row['name']) for row in result['rows']} == {
        **expected,
        '3': ('trap_086_larva', '“汲营枯枝”'),
        '4': ('trap_future_unknown', 'trap_future_unknown'),
    }
    assert battle.polls == 1


def test_enemy_events_update_health_exit_and_same_frame_curve_without_polling():
    battle = Battle((10, [enemy('10')]))
    seeded = battle.sample(10, damage=12)
    assert seeded['enemy_state_complete'] is True
    battle.now = 2
    hurt = battle.sample(11, event(1, 11, 'enemy_hp', hp_before=75, hp_after=12), damage=23)
    assert hurt['rows'][0]['hp'] == hurt['last_point']['remaining_hp'] == 12
    assert hurt['last_point']['our_effective_damage'] == 11
    healed = battle.sample(11, event(2, 11, 'enemy_hp', hp_before=12, hp_after=33,
                                     enemy_max_hp=100), damage=24)
    assert healed['rows'][0]['hp'] == healed['last_point']['remaining_hp'] == 33
    assert healed['totals']['entered_total_hp'] == 100
    assert healed['totals']['recovered_hp'] == healed['last_point']['recovered_hp'] == 21
    assert healed['totals']['damage_capacity_with_recovery'] == 121
    assert healed['last_point']['damage_capacity_with_recovery'] == 121
    assert healed['last_point']['our_effective_damage'] == 12
    assert len(healed['series']) == 2
    battle.now = 6
    exited = battle.sample(12, event(3, 12, 'enemy_finish', hp_after=33, finish_reason=1))
    row, = exited['rows']
    assert row['lifecycle'] == 'departed' and row['alive'] is False
    assert row['hp'] == 33 and row['finish_reason'] == 1 and row['end_frame'] == 12
    assert row['end_reason'] == 'reach_exit'
    assert exited['last_point']['remaining_hp'] == 0
    assert exited['totals']['recovered_hp'] == 21
    later = battle.sample(13, event(4, 13, 'enemy_hp', hp_before=33, hp_after=50, enemy_max_hp=100))
    assert later['rows'][0] == row
    assert battle.polls == 1


def test_between_sample_entry_seeds_actual_hp_and_updates_pending_plan():
    pending = enemy(None, eid='enemy_b', max_hp=0, roster_id=2,
                    lifecycle='pending', alive=False)
    battle = Battle((10, [enemy('10'), pending]))
    initial = battle.sample(10)
    assert initial['totals']['planned_known_count'] == 1
    birth = event(1, 11, 'enemy_enter', uid='20', eid='enemy_b', hp_after=31,
                  enemy_entry_attributes={'max_hp': 200, 'atk': 23})
    entered = battle.sample(11, birth)
    new_row = next(row for row in entered['rows'] if row['instance_uid'] == '20')
    assert (new_row['hp'], new_row['max_hp'], new_row['alive']) == (31, 200, True)
    assert new_row['spawn_frame'] == 11 and new_row['atk'] == 23
    assert entered['totals']['planned_known_count'] == 2
    assert initial['totals']['entered_total_hp'] == 100
    assert entered['totals']['entered_total_hp'] == 300
    assert entered['last_point']['entered_total_hp'] == 300
    assert entered['totals']['remaining_hp'] == 106
    assert battle.polls == 1


def test_fake_death_survives_calibration_and_rebirth_adds_phase_pool():
    battle = Battle(
        (10, [enemy('10', hp=60, max_hp=0)]),
        (13, [enemy('10', hp=60, lifecycle='departed', alive=False)]),
    )
    battle.sample(10)
    battle.now = 6
    waiting = battle.sample(12, event(1, 12, 'enemy_fake_death', hp_after=0))
    row, = waiting['rows']
    assert (row['lifecycle'], row['alive'], row['hp']) == ('rebirthing', True, 0)
    assert row['end_frame'] is None
    assert waiting['totals']['entered_count'] == waiting['totals']['alive_count'] == 1
    assert waiting['totals']['remaining_hp'] == 0
    reborn = battle.sample(
        13, event(2, 13, 'enemy_reborn', hp_after=60),
        phases={'complete': True, 'instances': {'10': {
            'eid': 'enemy_a', 'phase_total_hp': 160, 'phase_count': 2, 'phase_from_birth': True,
        }}},
    )
    row, = reborn['rows']
    assert (row['lifecycle'], row['hp'], row['phase_total_hp']) == ('active', 60, 160)
    assert reborn['totals']['entered_count'] == 1
    assert reborn['last_point']['entered_total_hp'] == 160
    assert battle.polls == 2


def test_gap_reconciles_newer_native_hp_without_resurrecting_finished_uid():
    battle = Battle(
        (10, [enemy('10'), enemy('20', roster_id=2)]),
        (11, [enemy('10', hp=5), enemy('20', hp=5, roster_id=2)]),
        (15, [enemy('10', hp=50), enemy('20', hp=50, roster_id=2)]),
    )
    battle.sample(10)
    battle.now = 2
    earlier = battle.sample(
        13, event(1, 12, 'enemy_hp', uid='20', hp_after=45),
        event(2, 13, 'enemy_finish', hp_after=0, finish_reason=2),
        complete=False,
    )
    assert earlier['enemy_state_complete'] is False
    assert [row['hp'] for row in earlier['rows']] == [0, 45]
    assert earlier['totals']['total_hp_complete'] is False
    assert earlier['last_point']['total_hp_complete'] is False
    battle.now = 3
    fallback = battle.sample(15, complete=False)
    assert [row['hp'] for row in fallback['rows']] == [0, 50]
    assert fallback['rows'][0]['lifecycle'] == 'departed'
    assert fallback['totals']['remaining_hp'] == 50


def test_seed_newer_than_event_watermark_does_not_publish_mixed_frame_curve():
    battle = Battle((13, [enemy('10', hp=30)]))
    ahead = battle.sample(10)
    assert ahead['enemy_state_complete'] is False
    assert ahead['totals']['entered_total_hp'] == 0
    assert ahead['totals']['total_hp_complete'] is False
    assert ahead['totals']['remaining_hp_complete'] is False
    assert ahead['last_point'] is None
    late_event = battle.sample(11, event(1, 11, 'enemy_hp', hp_after=60))
    assert late_event['rows'] == []
    aligned = battle.sample(13, event(2, 13, 'enemy_hp', hp_after=20))
    assert aligned['enemy_state_complete'] is True
    assert aligned['totals']['total_hp_complete'] is True
    assert aligned['last_point']['remaining_hp'] == 20
    assert battle.polls == 1


def test_state_events_do_not_admit_an_unconfirmed_enemy():
    battle = Battle((10, [enemy('10')]))
    battle.sample(10)
    staged = battle.sample(
        11, event(1, 11, 'enemy_hp', uid='20', hp_after=8),
        event(2, 11, 'enemy_finish', uid='30', hp_after=0, finish_reason=2),
    )
    assert [row['instance_uid'] for row in staged['rows']] == ['10']
    confirmed = battle.sample(11, event(3, 11, 'enemy_enter', uid='20'))
    assert [row['instance_uid'] for row in confirmed['rows']] == ['10', '20']
    assert confirmed['rows'][1]['hp'] == 8
    assert battle.polls == 1


def test_late_fake_death_corrects_newer_native_departure_until_reborn_event():
    battle = Battle((13, [enemy('10', hp=0, lifecycle='departed', alive=False)]))
    battle.sample(10)
    battle.sample(11, event(1, 11, 'enemy_fake_death', hp_after=0))
    waiting = battle.sample(13)
    assert waiting['rows'][0]['lifecycle'] == 'rebirthing'
    reborn = battle.sample(13, event(2, 12, 'enemy_reborn', hp_after=60))
    assert reborn['rows'][0]['lifecycle'] == 'active'
    aligned = battle.sample(13)
    assert aligned['last_point']['remaining_hp'] == 60
    assert battle.polls == 1


def test_six_rogue_transforms_expand_each_same_instance_once():
    eid = 'enemy_10081_mpplai'
    initial_hp, transformed_hp = 4062.499850988388, 8124.999701976776
    battle = Battle((10, [
        enemy(str(uid), eid=eid, hp=initial_hp, max_hp=initial_hp if uid != 10 else 0,
              roster_id=uid)
        for uid in (10, 11, 12)
    ]))
    battle.sample(10)
    started = battle.sample(11, *[
        event(uid - 12, 11, 'enemy_enter', uid=str(uid), eid=eid, hp_after=initial_hp,
              enemy_entry_attributes={'max_hp': initial_hp})
        for uid in (13, 14, 15)
    ])
    assert started['totals']['entered_count'] == 6
    assert started['totals']['entered_total_hp'] == pytest.approx(initial_hp * 6)
    assert started['totals']['total_hp_complete'] is False
    for uid in (10, 11, 12, 13, 14, 15):
        frame = uid + 20
        transformed = battle.sample(
            frame, event(uid - 6, frame, 'enemy_hp', uid=str(uid), eid=eid,
                         hp_before=initial_hp, hp_after=transformed_hp,
                         enemy_max_hp=transformed_hp),
        )
        row = next(row for row in transformed['rows'] if row['instance_uid'] == str(uid))
        assert row['max_hp'] == row['hp'] == transformed_hp
    assert transformed['totals']['entered_count'] == 6
    assert transformed['totals']['entered_total_hp'] == transformed_hp * 6
    assert transformed['last_point']['entered_total_hp'] == transformed_hp * 6
    assert transformed['totals']['total_hp_complete'] is True
    assert battle.polls == 1


def test_heal_within_known_max_and_returning_to_old_max_do_not_add_to_the_pool():
    battle = Battle((10, [enemy('10', hp=20)]))
    battle.sample(10)
    healed = battle.sample(11, event(1, 11, 'enemy_hp', hp_before=20, hp_after=100))
    assert healed['totals']['entered_total_hp'] == 100
    increased = battle.sample(12, event(2, 12, 'enemy_hp', hp_before=100, hp_after=100,
                                         enemy_max_hp=150))
    assert increased['rows'][0]['max_hp'] == increased['totals']['entered_total_hp'] == 150
    reduced = battle.sample(13, event(3, 13, 'enemy_hp', hp_before=100, hp_after=100,
                                       enemy_max_hp=100))
    assert reduced['rows'][0]['max_hp'] == 100
    assert reduced['totals']['entered_total_hp'] == 150
    unverified = battle.sample(14, event(4, 14, 'enemy_hp', hp_before=100, hp_after=120))
    assert unverified['rows'][0]['max_hp_lower_bound'] == 120
    assert unverified['rows'][0]['hp_ratio'] is None
    assert unverified['totals']['entered_total_hp'] == 150
    assert unverified['totals']['total_hp_complete'] is True
    restored = battle.sample(15, event(5, 15, 'enemy_hp', hp_before=120, hp_after=150,
                                        enemy_max_hp=150))
    assert restored['totals']['entered_total_hp'] == 150
    assert restored['totals']['recovered_hp'] == 0


def test_same_frame_recoveries_are_distinct_but_a_replayed_prefix_is_not_counted_again():
    battle = Battle((10, [enemy('10', hp=20)]))
    battle.sample(10)
    events = (
        event(1, 12, 'enemy_hp', hp_before=20, hp_after=100, enemy_max_hp=100),
        event(2, 12, 'enemy_hp', hp_before=100, hp_after=20, enemy_max_hp=100),
        event(3, 12, 'enemy_hp', hp_before=20, hp_after=100, enemy_max_hp=100),
        event(4, 12, 'enemy_hp', hp_before=100, hp_after=20, enemy_max_hp=100),
    )
    healed = battle.sample(12, *events)
    assert healed['totals']['recovered_hp'] == 160
    assert battle.sample(12)['totals']['recovered_hp'] == 160
    assert battle.sample(12, start_frame=11)['totals']['recovered_hp'] == 160


def test_recovery_requires_continuous_active_hp_after_spawn_initialization():
    battle = Battle((10, []))
    battle.sample(10)
    initialized = battle.sample(
        12, event(1, 11, 'enemy_enter', hp_after=30, enemy_entry_attributes={'max_hp': 100}),
        event(2, 12, 'enemy_hp', hp_before=30, hp_after=100, enemy_max_hp=100),
    )
    assert initialized['totals']['recovered_hp'] == 0
    not_continuous = battle.sample(
        14, event(3, 13, 'enemy_hp', hp_before=35, hp_after=60, enemy_max_hp=100),
        event(4, 14, 'enemy_hp', hp_before=60, hp_after=75),
    )
    assert not_continuous['totals']['recovered_hp'] == 0
    healed = battle.sample(15, event(5, 15, 'enemy_hp', hp_before=75, hp_after=100,
                                     enemy_max_hp=100))
    assert healed['totals']['recovered_hp'] == 25
    assert healed['totals']['entered_total_hp'] == 100


def test_legacy_hp_above_known_max_is_a_lower_bound_until_native_confirmation():
    battle = Battle((10, [enemy('10', hp=90)]))
    battle.sample(10)
    exceeded = battle.sample(11, event(1, 11, 'enemy_hp', hp_before=90, hp_after=130))
    row, = exceeded['rows']
    assert (row['hp'], row['max_hp'], row['max_hp_lower_bound']) == (130, 100, 130)
    assert row['hp_ratio'] is None
    assert exceeded['totals']['entered_total_hp'] == 130
    assert exceeded['totals']['total_hp_complete'] is False
    assert exceeded['last_point']['total_hp_complete'] is False
    confirmed = battle.sample(12, event(2, 12, 'enemy_hp', hp_before=130, hp_after=120,
                                        enemy_max_hp=150))
    assert confirmed['rows'][0]['max_hp'] == 150
    assert confirmed['rows'][0]['max_hp_lower_bound'] is None
    assert confirmed['totals']['entered_total_hp'] == 150
    assert confirmed['totals']['total_hp_complete'] is True


def test_reborn_hp_is_a_new_stage_baseline_and_only_form_expansion_adds_more():
    battle = Battle((10, [enemy('10', hp=60000, max_hp=60000)]))
    battle.sample(10)
    battle.sample(11, event(1, 11, 'enemy_hp', hp_before=60000, hp_after=65000,
                            enemy_max_hp=65000))
    battle.sample(12, event(2, 12, 'enemy_fake_death', hp_after=0))
    phases = {'complete': True, 'instances': {'10': {
        'eid': 'enemy_a', 'phase_total_hp': 120000, 'phase_count': 2, 'phase_from_birth': True,
    }}}
    reborn = battle.sample(13, event(3, 13, 'enemy_reborn', hp_after=60000), phases=phases)
    assert reborn['totals']['entered_total_hp'] == 125000
    second = battle.sample(14, event(4, 14, 'enemy_hp', hp_before=60000, hp_after=60000,
                                     enemy_max_hp=60000))
    assert second['rows'][0]['max_hp'] == 60000
    assert second['totals']['entered_total_hp'] == 125000
    expanded = battle.sample(15, event(5, 15, 'enemy_hp', hp_before=60000, hp_after=63000,
                                       enemy_max_hp=63000))
    assert expanded['totals']['entered_total_hp'] == 128000
    assert expanded['totals']['entered_count'] == 1
    assert expanded['totals']['total_hp_complete'] is True
    assert expanded['totals']['recovered_hp'] == 0


def test_missing_max_hp_uses_confirmed_current_and_departure_hp_as_a_floor():
    battle = Battle((10, [
        enemy('10', hp=75, max_hp=0),
        enemy('20', hp=0, max_hp=0, roster_id=2),
        enemy('30', hp=100, max_hp=0, roster_id=3, lifecycle='departed', alive=False),
    ]))
    initial = battle.sample(10)
    assert initial['totals']['entered_total_hp'] == 75
    assert not initial['totals']['total_hp_complete']
    result = battle.sample(
        12, event(1, 11, 'enemy_hp', hp_before=75, hp_after=40),
        event(2, 12, 'enemy_finish', uid='20', hp_after=90, finish_reason=7),
        event(3, 12, 'enemy_hp', uid='20', hp_before=90, hp_after=90, enemy_max_hp=25),
    )
    assert result['totals']['entered_total_hp'] == 165
    assert result['last_point']['entered_total_hp'] == 165
    assert result['totals']['departed_hp'] == 90
    assert result['totals']['remaining_hp'] == 40
    assert result['totals']['recovered_hp'] == 0
    assert not result['totals']['total_hp_complete']
    assert not result['last_point']['total_hp_complete']


def test_confirmed_stage_object_uses_uid_for_hp_and_finish_without_admitting_another():
    eid = 'trap_322_shrbox'
    battle = Battle((10, [enemy('10', eid=eid, hp=6250, max_hp=6250)]))
    battle.sample(10)
    damaged = battle.sample(
        11, event(1, 11, 'enemy_hp', eid=eid, hp_before=6250, hp_after=300),
        event(2, 11, 'enemy_hp', uid='20', eid=eid, hp_before=6250, hp_after=400),
    )
    assert damaged['totals']['entered_count'] == 1
    assert damaged['totals']['remaining_hp'] == 300
    finished = battle.sample(
        12, event(3, 12, 'enemy_hp', eid=eid, hp_before=300, hp_after=0),
        event(4, 12, 'enemy_finish', eid=eid, hp_after=0, finish_reason=2),
        event(5, 12, 'enemy_finish', uid='20', eid=eid, hp_after=0, finish_reason=2),
    )
    row, = finished['rows']
    assert (row['instance_uid'], row['hp'], row['lifecycle']) == ('10', 0, 'departed')
    assert finished['totals']['entered_count'] == 1
    assert finished['totals']['remaining_hp'] == 0


@pytest.mark.parametrize('adjustment_delay', [0, 1, 2])
def test_full_health_spawn_clamp_corrects_only_the_initial_frames(adjustment_delay):
    battle = Battle((10, []))
    battle.sample(10)
    eid = 'enemy_1266_nhapos'
    birth_max, effective_max = 81249.99701976776, 16249.998435378075
    entered = battle.sample(11, event(
        1, 11, 'enemy_enter', eid=eid, hp_after=birth_max,
        enemy_entry_attributes={'max_hp': birth_max},
    ))
    assert entered['totals']['entered_total_hp'] == birth_max
    frame = 11 + adjustment_delay
    clamped = battle.sample(frame, event(
        2, frame, 'enemy_hp', eid=eid, hp_before=birth_max,
        hp_after=effective_max, enemy_max_hp=effective_max,
    ))
    row, = clamped['rows']
    assert row['max_hp'] == effective_max
    assert row['hp'] == effective_max
    assert row['hp_ratio'] == 1
    assert clamped['totals']['entered_count'] == 1
    expected_capacity = effective_max if adjustment_delay <= 1 else birth_max
    assert clamped['totals']['entered_total_hp'] == expected_capacity
    assert clamped['last_point']['entered_total_hp'] == expected_capacity


def test_spawn_clamp_does_not_erase_hp_capacity_after_damage_and_healing():
    battle = Battle((10, []))
    battle.sample(10)
    result = battle.sample(
        12, event(1, 11, 'enemy_enter', hp_after=100,
                  enemy_entry_attributes={'max_hp': 100}),
        event(2, 11, 'enemy_hp', hp_before=100, hp_after=80, enemy_max_hp=100),
        event(3, 11, 'enemy_hp', hp_before=80, hp_after=100),
        event(4, 12, 'enemy_hp', hp_before=100, hp_after=20, enemy_max_hp=20),
    )
    assert result['rows'][0]['max_hp'] == 20
    assert result['totals']['entered_total_hp'] == 100


def test_snapshot_first_seen_frame_does_not_open_the_spawn_clamp_window():
    seeded = enemy('10', hp=100)
    seeded.spawn_frame = 10
    battle = Battle((10, [seeded]))
    battle.sample(10)
    result = battle.sample(
        11, event(1, 11, 'enemy_hp', hp_before=100, hp_after=20, enemy_max_hp=20),
    )
    assert result['rows'][0]['max_hp'] == 20
    assert result['totals']['entered_total_hp'] == 100


@pytest.mark.parametrize('from_birth', [True, False])
def test_phase_summary_replaces_only_its_recorded_initial_birth_hp(from_birth):
    battle = Battle((10, []))
    battle.sample(10)
    battle.sample(
        13, event(1, 11, 'enemy_enter', hp_after=100, enemy_entry_attributes={'max_hp': 100}),
        event(2, 12, 'enemy_hp', hp_before=100, hp_after=20, enemy_max_hp=20),
        event(3, 13, 'enemy_fake_death', hp_after=0),
    )
    raw_total = 140 if from_birth else 40
    phase = {'eid': 'enemy_a', 'phase_total_hp': raw_total,
             'phase_count': 2 if from_birth else 1, 'phase_from_birth': from_birth}
    phases = {'complete': True, 'instances': {'10': phase}}
    result = battle.sample(14, event(4, 14, 'enemy_reborn', hp_after=40), phases=phases)
    row, = result['rows']
    total = 60 if from_birth else 40
    assert row['phase_total_hp'] == total
    assert row['phase_count'] == phase['phase_count']
    assert row['hp'] == result['totals']['remaining_hp'] == 40
    assert result['totals']['entered_count'] == 1
    assert result['totals']['entered_total_hp'] == total
    assert result['last_point']['entered_total_hp'] == total
    assert result['totals']['total_hp_complete'] is from_birth
    assert phase['phase_total_hp'] == raw_total
    assert battle.sample(15)['totals']['entered_total_hp'] == total


def test_departed_hp_counts_only_positive_hp_confirmed_by_finish_events():
    battle = Battle((10, [
        enemy('10', roster_id=1), enemy('20', roster_id=2),
        enemy('30', roster_id=3), enemy('40', roster_id=4),
        enemy('50', hp=35, roster_id=5, lifecycle='departed', alive=False),
        enemy('60', roster_id=6),
    ]))
    seeded = battle.sample(10)
    assert seeded['totals']['departed_hp'] == seeded['totals']['departed_hp_count'] == 0
    result = battle.sample(
        11, event(1, 11, 'enemy_finish', uid='10', hp_after=0, finish_reason=2),
        event(2, 11, 'enemy_finish', uid='20', hp_after=27, finish_reason=3),
        event(3, 11, 'enemy_finish', uid='30', hp_after=75, finish_reason=7),
        event(4, 11, 'enemy_fake_death', uid='40', hp_after=0),
        event(5, 11, 'enemy_finish', uid='60', finish_reason=7),
    )
    totals = result['totals']
    assert totals['departed_hp'] == 102
    assert totals['departed_hp_count'] == 2
    assert totals['entered_total_hp'] == 600
    assert totals['remaining_hp'] == 0
    assert totals['alive_count'] == 1  # waiting to revive
    assert totals['total_hp_complete'] is True
    assert totals['remaining_hp_complete'] is True

    phase = {'eid': 'enemy_a', 'phase_total_hp': 200, 'phase_count': 2, 'phase_from_birth': True}
    reborn = battle.sample(
        12, event(6, 12, 'enemy_reborn', uid='40', hp_after=100),
        phases={'complete': True, 'instances': {'40': phase}},
    )
    assert reborn['totals']['departed_hp'] == 102
    assert reborn['totals']['departed_hp_count'] == 2
    assert reborn['totals']['entered_total_hp'] == 700
    assert reborn['totals']['remaining_hp'] == 100


@pytest.mark.parametrize('starting_hp,starting_max,expected', [(20, 100, 7), (18, 100, 6), (20, 99, 6)])
def test_shieldguard_tick_run_matches_individual_ticks_and_replay(starting_hp, starting_max, expected):
    eid = 'enemy_1061_zomshd'
    def replay(changes):
        battle = Battle((10, [enemy('10', eid=eid, hp=starting_hp, max_hp=starting_max)]))
        battle.sample(10)
        events = [event(i, 12, 'enemy_hp', eid=eid, enemy_max_hp=100, **change)
                  for i, change in enumerate(changes, 1)]
        result = battle.sample(12, *events, damage=11)
        assert result['totals']['recovered_hp'] == expected
        assert battle.sample(12, damage=11)['totals'] == result['totals']
        return result['rows'], result['totals'], result['last_point']
    raw = [dict(hp_before=hp, hp_after=hp + 1) for hp in range(20, 27)]
    assert replay(raw) == replay([dict(hp_before=20, hp_after=27, enemy_regen_ticks=7)])
