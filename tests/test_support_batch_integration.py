"""Real subset producer -> canonical consumer -> persisted/replayed history."""
from copy import deepcopy

import pytest

from test_support_batch import cases
from test_atomic_shield_total_integration import ordinary, history_roundtrip, resolve, ROOT_CID


@pytest.mark.parametrize('group',['half_a','half_b'])
@pytest.mark.parametrize('scenario,hp',[('pure',0),('mixed',30)])
def test_subset_preserves_canonical_hp_and_independent_facts_in_live_capture_and_history(cases,tmp_path,group,scenario,hp):
    report=cases['batches'][group][scenario]['result']
    original=deepcopy(report)
    *_,known_hp,decision=resolve(report)
    assert known_hp==hp
    assert decision.shield_total_authority is None
    if scenario=='mixed':
        assert decision.shield_total_known is False
    else:
        # The existing independently observed layer absorbed the entire
        # nominal cap. This established consumer proof remains valid without
        # a new native modifier_extra_data total certificate.
        assert decision.shield_total_known is True and decision.shield==40
    _,capture,_=ordinary(report)
    result=capture.sample()
    lane=result['rows'][ROOT_CID]['settled_damage']
    assert lane['known_hp_damage']==hp
    assert lane['hp_evidence']['canonical_hits']==1
    assert lane['hp_evidence']['canonical_hp_damage']==hp
    if scenario=='mixed':
        assert lane['complete']is False and lane['unverified_hits']==1
    persisted=history_roundtrip(report,tmp_path)
    saved=persisted['rows'][ROOT_CID]['settled_damage']
    for key in ('known_hp_damage','known_shield_damage','observed_damage','hp_evidence','complete','unverified_hits'):
        assert saved[key]==lane[key],(key,saved[key],lane[key])
    assert report==original
