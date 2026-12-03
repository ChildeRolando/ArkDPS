"""The audited native Apply order, including its cancelled early return."""
import json
import subprocess

import pytest

from test_atomic_shield_total_integration import ROOT, ROOT_CID, ordinary, resolve


@pytest.fixture(scope='module')
def reports():
    script = """
const {run}=require('./tests/event_probe_shield_total_order_fixture');
const result={};
for(const owned of [false,true]){
 for(const mode of ['mixed','pure','multilayer','zero_block','zero_lethal'])
  result[owned+':'+mode]=run(mode,{owned});
 for(const [mode,scheduleFault]of [['mixed','pre_before_unit'],['mixed','missing_post_mode'],
  ['mixed','duplicate_post_mode'],['pure','post_on_pure']])
  result[owned+':'+mode+':'+scheduleFault]=run(mode,{owned,scheduleFault});
}
process.stdout.write(JSON.stringify(result));
"""
    response = subprocess.run(['node','-e',script],cwd=ROOT,check=True,capture_output=True,
                              text=True,encoding='utf-8',timeout=60)
    return json.loads(response.stdout)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('mode,amount', [('mixed',10),('pure',40),('multilayer',30),
                                        ('zero_block',0),('zero_lethal',0)])
def test_native_unit_closes_before_mode_and_cancelled_apply_skips_mode(reports, owned, mode, amount):
    report = reports[f'{str(owned).lower()}:{mode}']
    _, _, fact, hp, decision = resolve(report)
    assert fact['version'] == 3 and fact['shield_total']['amount'] == amount
    assert decision.shield_total_authority == 'modifier_extra_data'
    assert decision.shield == amount and decision.shield_total_known
    trace = report['trace']
    unit_end = next(i for i,row in enumerate(trace) if row['label']=='unit' and row['event']=='leave')
    mode_entries = [i for i,row in enumerate(trace) if row['label']=='mode_pre' and row['event']=='entry']
    if mode == 'pure':
        assert not mode_entries
    else:
        assert len(mode_entries) == 1 and mode_entries[0] > unit_end
    if owned:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        assert not report['replay']['owned_read_failures'] and not report['replay']['projection_failures']
    observer, capture, _ = ordinary(report)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert observer.acknowledged == report['mark']['sequence']
    assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == amount


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('mode,fault', [('mixed','pre_before_unit'),('mixed','missing_post_mode'),
                                       ('mixed','duplicate_post_mode'),('pure','post_on_pure')])
def test_wrong_native_order_withholds_only_new_total(reports, owned, mode, fault):
    report = reports[f'{str(owned).lower()}:{mode}:{fault}']
    _, _, fact, hp, decision = resolve(report)
    assert fact and 'shield_total' not in fact
    assert decision.shield_total_authority is None
    assert hp == (0 if mode=='pure' else 30)
    assert fact['shield_layers'] and fact['nominal'] and fact['terminal']['state'] == 'alive'
    notes = [row['shield_total_capture'] for row in report['batch']['hp_context']]
    assert len(notes) == 1 and notes[0]['status'] == 'unverified'
    assert notes[0]['reason'] == ('tail_missing' if fault=='missing_post_mode' else 'tail_order')
    if owned:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
    observer, capture, _ = ordinary(report)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert observer.acknowledged == report['mark']['sequence']
    assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == (40 if mode=='pure' else 10)
