"""Trusted cap4 components reach business amounts without promoting coverage."""
from copy import deepcopy

import pytest

from atomic_components import ComponentResolution
from damage_settlement import DamageSettlement
from test_hp_evidence_ledger import statistics as hp_statistics


def statistics(**options):
    stats = hp_statistics(**options)
    stats.partial_watermark = stats.now
    return stats


def record(stats, components, *, hp=30, shield=None, nominal=None, complete=False,
           killed=None, state='local', world=False):
    stats.record_damage_settlement(1, state, 'char_a', 7, 'char_a', 'enemy_1506_patrt', '77', 'target',
        hp, shield, complete, 1, nominal, None, None, killed=killed, hp_evidence=True,
        world_only=world, damage_components=components)


def test_nominal_layer_formula_and_alive_overkill_are_independent_of_whole_hit_complete():
    stats = statistics(capability=4)
    record(stats, ComponentResolution(40, 10, (80, 40), 'alive', False))
    normal = stats._settlement_row('char_a')
    boss = stats._settlement_row('char_a', boss=True)
    assert normal == {**boss, 'observed_boss_damage': None, 'observed_boss_damage_complete': False,
                      'observed_boss_recent_damage': None, 'observed_boss_recent_damage_complete': False,
                      'observed_boss_recent_window': None, 'damage_by_type': {}}
    assert normal['known_hp_damage'] == 30 and normal['known_shield_damage'] == 10
    assert normal['observed_damage'] == 40 and normal['observed_mitigation_before'] == 80
    assert normal['observed_mitigation_after'] == 40 and normal['mitigation_matched_hits'] == 1
    assert normal['overkill_damage'] == normal['observed_overkill_damage'] == 0
    assert normal['overkill_coverage_complete'] is True
    assert normal['complete'] is False and normal['unverified_hits'] == 1


def test_independent_formula_subset_survives_global_formula_unknown_without_clearing_it():
    stats = statistics(capability=4)
    stats.mitigation_probe_incomplete = True
    record(stats, ComponentResolution(40, None, (80, 40), 'alive', False))
    lane = stats._settlement_row('char_a')
    assert stats.mitigation_probe_incomplete is True
    assert lane['observed_mitigation_before'] == 80 and lane['mitigation_matched_hits'] == 1
    assert lane['mitigation_complete'] is False and lane['mitigation_reason'] == '伤害公式回调覆盖不足'


@pytest.mark.parametrize('missing', ['stream', 'source', 'hit'])
def test_alive_fact_never_clears_stream_source_or_missing_hit_unknown(missing):
    stats = statistics(capability=4)
    if missing == 'stream':
        stats.settlement_stream_incomplete = True
    elif missing == 'source':
        stats.settlement_source_incomplete.add('char_a')
    else:
        stats.settlement_missing['char_a'] = 1
    record(stats, ComponentResolution(40, None, (80, 40), 'alive', False))
    lane = stats._settlement_row('char_a')
    assert lane['observed_overkill_damage'] == 0 and lane['overkill_matched_hits'] == 1
    assert lane['overkill_damage'] is None and lane['overkill_coverage_complete'] is False


@pytest.mark.parametrize('shield_total, expected', [(False, None), (True, 10)])
def test_lethal_overkill_requires_complete_shield_not_a_positive_observed_lower_bound(shield_total, expected):
    stats = statistics(capability=4)
    record(stats, ComponentResolution(50, 10, (80, 50), 'finished', shield_total))
    lane = stats._settlement_row('char_a')
    assert lane['observed_damage'] == 50 and lane['known_shield_damage'] == 10
    assert lane['observed_overkill_damage'] == expected
    assert lane['overkill_coverage_complete'] is shield_total
    assert lane['complete'] is False


def test_a_new_layer_lower_bound_above_legacy_shield_cannot_retain_old_whole_complete():
    stats = statistics(capability=4)
    record(stats, ComponentResolution(60, 15, None, None, False), shield=10, complete=True)
    lane = stats._settlement_row('char_a')
    assert lane['known_shield_damage'] == 15 and lane['complete'] is False


@pytest.mark.parametrize('capability', [1, 2, 3])
def test_older_capabilities_keep_the_original_overkill_coverage_semantics(capability):
    stats = statistics(capability=capability)
    record(stats, None, shield=0, nominal=40, complete=True, killed=False)
    record(stats, None, shield=None, nominal=None)
    lane = stats._settlement_row('char_a')
    assert lane['observed_overkill_damage'] == 0
    assert lane['overkill_coverage_complete'] is False and lane['overkill_damage'] is None
    before = deepcopy(stats.settled['char_a'].__dict__)
    with pytest.raises(ValueError, match='component decision'):
        record(stats, ComponentResolution(40, 10, (80, 40), 'alive', False))
    assert stats.settled['char_a'].__dict__ == before


def test_world_and_unassigned_paths_keep_independent_components_out_of_player_meters():
    for state, world in [('unknown', False), ('local', True)]:
        stats = statistics(capability=4)
        record(stats, ComponentResolution(40, 10, (80, 40), 'alive', False), state=state, world=world)
        assert not stats.settled and not stats.settled_boss


def test_independent_overkill_is_opt_in_and_does_not_change_existing_meter_results():
    meter = DamageSettlement()
    meter.hit(1, 30, None, 'physical', False, None, 40, None, None, overkill=0)
    old = meter.result(0, 2, 2, stream_complete=True, include_overkill=True)
    new = meter.result(0, 2, 2, stream_complete=True, include_overkill=True, independent_overkill=True)
    assert old['complete'] is new['complete'] is False
    assert old['overkill_damage'] is None and old['overkill_coverage_complete'] is False
    assert new['overkill_damage'] == 0 and new['overkill_coverage_complete'] is True
