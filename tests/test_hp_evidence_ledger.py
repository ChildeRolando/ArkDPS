"""HP evidence follows admitted hits without upgrading other damage facts."""
from copy import deepcopy
from math import isclose

import pytest

from damage_settlement import DamageSettlement
from stats_core import Statistics


def add_hit(meter, hp=40, *, complete=False, proof=None, skill=True, when=1, **kwargs):
    meter.hit(when, hp, 0, 'physical', complete, skill, hp + 10, None, None,
              hp_evidence=proof, **kwargs)


def result(meter, *, missing=0, evidence=True):
    return meter.result(0, 5, 5, stream_complete=True, missing_hits=missing,
                        include_overkill=True, include_hp_evidence=evidence)


def statistics(version=8, capability=3):
    stats = Statistics('hp-evidence', 0, event_coverage=True)
    stats.settlement_enabled = stats.settlement_sides_known = stats.partial_damage_enabled = True
    stats.damage_settlement_version = version
    stats.atomic_hp_settlement_version = capability
    stats.register_source('char_a', 'char_a')
    stats.snapshot(0, {'char_a': {'damage': 0, 'healing': 0}})
    stats.snapshot(2, {'char_a': {'damage': 100, 'healing': 0}})
    return stats


def record(stats, *, hp=40, complete=True, proof=None, target='enemy_1007_slime_2',
           state='local', owner='char_a', world_only=False, **kwargs):
    stats.record_damage_settlement(1, state, owner, 7, 'char_a', target, '77', 'target',
                                   hp, 0, complete, 1, 100, None, None,
                                   hp_evidence=proof, world_only=world_only, **kwargs)


def test_same_amount_keeps_distinct_canonical_and_legacy_sources():
    meter = DamageSettlement()
    add_hit(meter, complete=True, proof=True)
    add_hit(meter, complete=True, proof=False)
    add_hit(meter, complete=True, proof=None)
    lane = result(meter)
    assert lane['known_hp_damage'] == 120 and lane['observed_hits'] == 3
    assert lane['hp_evidence'] == dict(
        version=1, observed_hits=3, canonical_hits=1, canonical_hp_damage=40,
        legacy_complete_hits=2, legacy_complete_hp_damage=80,
        unverified_hits=0, unverified_hp_damage=0, missing_hits=0,
    )
    assert 'complete' not in lane['hp_evidence']
    assert 'hp_evidence' not in result(meter, evidence=False)


def test_canonical_hp_preserves_overall_unknown_and_existing_skill_money():
    meter, baseline = DamageSettlement(), DamageSettlement()
    for when, hp, proof, complete, skill in (
            (1, 80, True, False, True), (2, 10, False, True, False),
            (3, 5, None, False, None)):
        add_hit(meter, hp, complete=complete, proof=proof, skill=skill, when=when)
        baseline.hit(when, hp, 0, 'physical', complete, skill, hp + 10, None, None)
    lane = result(meter)
    assert {key:value for key,value in lane.items() if key != 'hp_evidence'} == result(baseline, evidence=False)
    proof = lane['hp_evidence']
    assert (proof['canonical_hits'], proof['canonical_hp_damage']) == (1, 80)
    assert (proof['legacy_complete_hits'], proof['legacy_complete_hp_damage']) == (1, 10)
    assert (proof['unverified_hits'], proof['unverified_hp_damage']) == (1, 5)
    assert lane['complete'] is False and lane['unverified_hits'] == 2
    assert lane['observed_skill_damage_effective'] == 80
    assert lane['observed_non_skill_damage_effective'] == 10
    assert lane['overkill_coverage_complete'] is False


def test_zero_no_hit_and_unverified_zero_keep_original_hit_rules():
    meter = DamageSettlement()
    meter.hit(1, 0, 0, 'physical', True, True, None, None, None, hp_evidence=True)
    assert result(meter)['hp_evidence']['observed_hits'] == 0
    meter.hit(2, 0, 0, 'physical', False, None, None, None, None, hp_evidence=None)
    lane = result(meter)
    assert lane['observed_hits'] == lane['hp_evidence']['observed_hits'] == 1
    assert lane['hp_evidence']['unverified_hits'] == 1
    assert lane['hp_evidence']['canonical_hits'] == lane['hp_evidence']['legacy_complete_hits'] == 0


def test_missing_hits_stay_separate_from_the_observed_hp_categories():
    meter = DamageSettlement()
    add_hit(meter, proof=True)
    lane = result(meter, missing=2)
    proof = lane['hp_evidence']
    assert lane['observed_hits'] == 3
    assert proof['observed_hits'] == proof['canonical_hits'] == 1
    assert proof['missing_hits'] == 2
    assert proof['legacy_complete_hits'] == proof['unverified_hits'] == 0
    assert lane['complete'] is False


def test_fractional_hp_categories_conserve_the_existing_hp_and_return_detached_values():
    meter = DamageSettlement()
    for index in range(1000):
        add_hit(meter, hp=(index % 17 + 1) / 10, proof=(True if index % 3 == 0 else None),
                complete=index % 3 == 1, when=index / 1000)
    lane = result(meter)
    proof = lane['hp_evidence']
    assert proof['canonical_hits'] + proof['legacy_complete_hits'] + proof['unverified_hits'] == meter.hits
    assert isclose(sum(proof[key] for key in ('canonical_hp_damage', 'legacy_complete_hp_damage',
                                             'unverified_hp_damage')),
                   lane['known_hp_damage'], rel_tol=1e-12, abs_tol=1e-7)
    proof['canonical_hits'] = 100000
    assert result(meter)['hp_evidence']['canonical_hits'] == 334


@pytest.mark.parametrize('proof', [0, 1, 'canonical', {}, []])
def test_bad_proof_flag_rejects_before_any_meter_mutation(proof):
    meter = DamageSettlement()
    before = deepcopy(meter.__dict__)
    with pytest.raises(ValueError, match='HP evidence'):
        meter.hit(1, 5, 0, 'elemental', False, True, 10, None, None,
                  hp_evidence=proof, known_effective=7, evidence_reason='would mutate')
    assert meter.__dict__ == before


@pytest.mark.parametrize('proof', [0, 1, 'canonical', {}, []])
def test_bad_proof_flag_rejects_before_statistics_money_or_world_mutation(proof):
    stats = statistics()
    lifecycle = stats.deployment_lifecycle
    before = deepcopy({key:value for key,value in stats.__dict__.items() if key != 'deployment_lifecycle'})
    lifecycle_before = deepcopy(lifecycle.__dict__)
    with pytest.raises(ValueError, match='HP evidence'):
        record(stats, proof=proof)
    assert {key:value for key,value in stats.__dict__.items() if key != 'deployment_lifecycle'} == before
    assert stats.deployment_lifecycle is lifecycle and lifecycle.__dict__ == lifecycle_before


@pytest.mark.parametrize('hp', [None, True, -1, float('inf')])
def test_invalid_hp_cannot_be_classified_as_canonical(hp):
    stats = statistics()
    record(stats, hp=hp, proof=True)
    lane = stats._settlement_row('char_a')
    assert lane['hp_evidence']['canonical_hits'] == 0
    assert lane['hp_evidence']['unverified_hits'] == 1
    assert lane['known_hp_damage'] == 0


@pytest.mark.parametrize('version, capability', [(7, 0), (8, 1), (8, 2), (8, 3), (8, 4)])
def test_capability_three_and_four_export_hp_evidence_for_normal_and_boss_rows(version, capability):
    stats = statistics(version, capability)
    record(stats, proof=True, complete=False, target='enemy_1506_patrt')
    normal = stats._settlement_row('char_a')
    boss = stats._settlement_row('char_a', boss=True)
    assert normal['known_hp_damage'] == boss['known_hp_damage'] == 40
    assert ('hp_evidence' in normal) is (version == 8 and capability in (3, 4))
    assert ('hp_evidence' in boss) is (version == 8 and capability in (3, 4))
    if version == 8 and capability in (3, 4):
        assert normal['hp_evidence'] == boss['hp_evidence']
        assert normal['hp_evidence']['canonical_hp_damage'] == 40
        assert normal['complete'] is boss['complete'] is False


def test_unassigned_and_world_only_keep_the_existing_owner_boundaries():
    unassigned = statistics()
    record(unassigned, proof=True, state='unknown', owner=None)
    assert unassigned.settlement_unassigned['hp'] == 40 and not unassigned.settled
    assert unassigned._settlement_row('char_a')['hp_evidence']['observed_hits'] == 0
    world = statistics()
    record(world, proof=True, world_only=True)
    assert not world.settled and not world.settled_boss
    assert world._settlement_row('char_a')['hp_evidence']['observed_hits'] == 0


def test_unknown_attribution_remains_missing_in_normal_and_boss_evidence():
    stats = statistics()
    record(stats, proof=True, state='unknown', target='enemy_1506_patrt')
    assert stats.settlement_unassigned['hp'] == 40
    assert not stats.settled and not stats.settled_boss
    for boss in (False, True):
        lane = stats._settlement_row('char_a', boss=boss)
        proof = lane['hp_evidence']
        assert lane['observed_hits'] == 1 and lane['complete'] is False
        assert proof['observed_hits'] == proof['canonical_hits'] == 0
        assert proof['canonical_hp_damage'] == 0 and proof['missing_hits'] == 1
