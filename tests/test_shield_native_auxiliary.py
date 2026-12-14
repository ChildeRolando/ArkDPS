"""Independently owned neutral copies cannot become shield components."""
import json
import subprocess

import pytest

from test_shield_native_chain import ROOT,CID,ordinary,resolve


@pytest.fixture(scope='module')
def reports():
    cases={'flag':{},'empty':{'kind':'empty'},'index0':{'index':0},'index32':{'index':32},
           'index65535':{'index':65535},'source0':{'source':0},
           **{fault:{'fault':fault}for fault in ('missing_own','changed_extra','wrong_or','missing_close')}}
    script="""
const{run}=require('./tests/shield_native_auxiliary_fixture'),out={};
for(const[key,options]of Object.entries(JSON.parse(process.argv[1])))out[key]=run(options);
process.stdout.write(JSON.stringify(out));
"""
    result=subprocess.run(['node','-e',script,json.dumps(cases)],cwd=ROOT,capture_output=True,
                          encoding='utf-8',check=True,timeout=30)
    return json.loads(result.stdout)


@pytest.mark.parametrize('name',('flag','empty','index0','index32','index65535','source0'))
def test_neutral_copy_closes_its_own_or_and_never_changes_damage_total(reports,name):
    report=reports[name];_,_,fact,hp,decision=resolve(report)
    assert hp==30 and fact['version']==3 and decision.shield_total_authority=='modifier_extra_data'
    assert decision.shield==10 and fact['shield_total']['block_count']==1
    helper,=report['neutral']
    assert helper['carry']==helper['after']==('0'if name=='empty'else str(7*2**32))
    if name!='empty':assert helper['flags']==0x80000000|(1<<(helper['index']&31))
    assert all(report['replay']['complete'])and report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]


@pytest.mark.parametrize('fault',('missing_own','changed_extra','wrong_or','missing_close'))
def test_missing_or_changed_neutral_interval_withholds_total_without_erasing_stats(reports,fault):
    _,_,_,_,control=resolve(reports['flag']);assert control.shield_total_known and control.shield==10
    report=reports[fault];_,_,fact,hp,decision=resolve(report)
    assert hp==30 and 'shield_total'not in fact and decision.shield_total_authority is None
    replay=report['replay'];assert all(replay['complete'])and replay['late_live_reads']==0
    assert replay['owned_read_failures']==replay['projection_failures']==[]
    observer,capture,_=ordinary(report);lane=capture.sample()['rows'][CID]['settled_damage']
    assert lane['known_hp_damage']==30 and lane['known_shield_damage']==10
    assert lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']
