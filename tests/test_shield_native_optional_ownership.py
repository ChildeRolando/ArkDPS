"""Missing optional authority points withdraw total without poisoning business."""
import json
import subprocess

import pytest

from test_shield_native_chain import ROOT, CID, ordinary, resolve


@pytest.mark.parametrize('field',[
    'total.chain_modifier','total.chain_snapshot','total.chain_node','total.sp_modifier',
    'total.hotfix.Modifier','total.hotfix.Blackboard',
])
def test_missing_raw_or_nil_point_is_not_read_and_keeps_independent_axes(field):
    script="""
const{run}=require('./tests/event_probe_shield_native_chain_fixture');
process.stdout.write(JSON.stringify({control:run('mixed',{owned:true}),fault:run('mixed',{owned:true,missingField:process.argv[1]})}));
"""
    result=subprocess.run(['node','-e',script,field],cwd=ROOT,capture_output=True,
                          encoding='utf-8',check=True,timeout=30)
    pair=json.loads(result.stdout)
    *_,control=resolve(pair['control'])
    assert control.shield_total_authority=='modifier_extra_data'and control.shield==10
    report=pair['fault'];_,_,fact,hp,decision=resolve(report)
    assert hp==30 and fact and 'shield_total'not in fact
    assert decision.shield_total_authority is None and decision.nominal==40
    replay=report['replay']
    assert all(replay['complete'])and replay['late_live_reads']==0
    assert replay['owned_read_failures']==replay['projection_failures']==[]
    observer,capture,_=ordinary(report);row=capture.sample()['rows'][CID]['settled_damage']
    assert row['known_hp_damage']==30 and row['known_shield_damage']==10
    assert row['observed_damage']==row['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']
