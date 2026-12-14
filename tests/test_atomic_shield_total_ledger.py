"""Exact native shield totals replace amounts without clearing other unknowns."""
from copy import deepcopy

import pytest

from atomic_components import ComponentResolution
from test_atomic_component_ledger import statistics


def record(stats, component, *, old_shield=20, old_nominal=60, complete=True):
    stats.record_damage_settlement(1,'local','char_a',7,'char_a','enemy_1506_patrt','77','target',
        30,old_shield,complete,1,old_nominal,80,old_nominal,killed=True,hp_evidence=True,
        damage_components=component)


@pytest.mark.parametrize('old_shield',[0,20])
def test_replacing_an_old_known_amount_cannot_reuse_its_whole_nominal_or_pair(old_shield):
    stats = statistics(capability=6)
    record(stats,ComponentResolution(None,10,None,'finished',True,'modifier_extra_data'),old_shield=old_shield)
    lane = stats._settlement_row('char_a')
    assert lane['known_hp_damage'] == 30 and lane['known_shield_damage'] == 10
    assert lane['observed_damage'] is None and lane['mitigation_matched_hits'] == 0
    assert lane['observed_overkill_damage'] is None
    assert lane['complete'] is False and lane['unverified_hits'] == 1


@pytest.mark.parametrize('old_shield',[0,20])
def test_independent_axes_are_readopted_after_old_derived_facts_are_withdrawn(old_shield):
    stats = statistics(capability=6)
    record(stats,ComponentResolution(50,10,(80,50),'finished',True,'modifier_extra_data'),old_shield=old_shield)
    lane = stats._settlement_row('char_a')
    assert lane['known_shield_damage'] == 10 and lane['observed_damage'] == 50
    assert lane['observed_mitigation_before'] == 80 and lane['observed_mitigation_after'] == 50
    assert lane['observed_overkill_damage'] == 10
    assert lane['complete'] is False


def test_native_zero_overrides_an_old_positive_amount_and_authorizes_proven_lethal_excess():
    stats = statistics(capability=6)
    record(stats,ComponentResolution(40,0,None,'finished',True,'modifier_extra_data'),old_shield=10)
    lane = stats._settlement_row('char_a')
    assert lane['known_shield_damage'] == 0 and lane['observed_damage'] == 40
    assert lane['observed_overkill_damage'] == 10 and lane['overkill_matched_hits'] == 1
    assert lane['complete'] is False and lane['unverified_hits'] == 1


def test_filling_an_unknown_shield_does_not_withdraw_an_otherwise_valid_old_nominal():
    stats = statistics(capability=6)
    record(stats,ComponentResolution(None,0,None,'finished',True,'modifier_extra_data'),
           old_shield=None,old_nominal=40,complete=False)
    lane = stats._settlement_row('char_a')
    assert lane['known_shield_damage'] == 0 and lane['observed_damage'] == 40
    assert lane['observed_overkill_damage'] == 10
    assert lane['complete'] is False


def test_a_positive_lower_bound_still_cannot_authorize_positive_lethal_overkill():
    stats = statistics(capability=6)
    record(stats,ComponentResolution(50,10,None,'finished',False),old_shield=None,complete=False)
    lane = stats._settlement_row('char_a')
    assert lane['known_shield_damage'] == 10 and lane['observed_overkill_damage'] is None


@pytest.mark.parametrize('missing',['stream','source','hit'])
def test_a_native_total_never_clears_independent_stream_or_source_unknown(missing):
    stats = statistics(capability=6)
    if missing=='stream':
        stats.settlement_stream_incomplete = True
    elif missing=='source':
        stats.settlement_source_incomplete.add('char_a')
    else:
        stats.settlement_missing['char_a'] = 1
    record(stats,ComponentResolution(50,10,None,'finished',True,'modifier_extra_data'),complete=False)
    lane = stats._settlement_row('char_a')
    assert lane['observed_overkill_damage'] == 10
    assert lane['overkill_damage'] is None and lane['overkill_coverage_complete'] is False


@pytest.mark.parametrize('capability,authority,known',[(5,'modifier_extra_data',True),
    (6,'layer_sum',True),(6,'modifier_extra_data',False)])
def test_native_authority_cannot_enter_an_old_capability_or_be_replaced_by_a_label(capability,authority,known):
    stats = statistics(capability=capability)
    before = deepcopy(stats.settled)
    with pytest.raises(ValueError,match='component decision'):
        record(stats,ComponentResolution(50,10,None,'finished',known,authority))
    assert stats.settled == before
