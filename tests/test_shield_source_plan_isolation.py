"""Basic source authority does not depend on optional total-plan readiness."""
import json
import subprocess
import pytest
from test_shield_native_chain import ROOT,CID,ordinary,resolve

@pytest.mark.parametrize('kind',['full_plan','helper'])
def test_independent_source_recipe_survives_optional_plan_failure(kind):
    result=subprocess.run(['node','tests/shield_source_plan_isolation_fixture.js',kind],cwd=ROOT,
                          capture_output=True,encoding='utf-8',check=True,timeout=30)
    report=json.loads(result.stdout);state=report['isolation']
    assert state['source_ready']is True and state['chain_ready']is False
    assert state['money_plan']is(kind!='full_plan')
    assert report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]
    hit,_,fact,hp,decision=resolve(report)
    assert hit['source']==CID and hit['source_character_uid']==301 and hp==30
    assert fact and'shield_total'not in fact and decision.shield_total_authority is None
    observer,capture,_=ordinary(report);row=capture.sample()['rows'][CID]['settled_damage']
    assert row['known_hp_damage']==30 and row['known_shield_damage']==10
    assert row['observed_damage']==row['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']
