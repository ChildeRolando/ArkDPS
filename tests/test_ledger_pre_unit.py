"""Isolate the order of a value adjustment from school, survival and UI."""
from copy import deepcopy

import pytest

from test_atomic_accumulator import node
from test_atomic_hp_main_integration import ordinary
from test_ledger_resource_flow import receipt, resolve


@pytest.fixture(scope='module')
def adjusted():
    return node("""
const assert = require('node:assert/strict');
const {run} = require('./tests/ledger_resource_flow_fixture');
const all={};
for(const type of [1,2,3])for(const hp of [7,40,200])for(const value of [16,40,55.125]){
 const opts={type,hp,unitValue:value,pre:60};
 const a=run(opts), b=run({...opts,owned:false});
 assert.equal(a.replay.late_live_reads,0);
 assert.equal(JSON.stringify(a.events),JSON.stringify(b.events));
 all[[type,hp,value].join('/')]=a;
}
for(const fault of ['no_formula','ambiguous','late_change','early_debit','late_extra']){
 all[fault]=run({type:2,hp:7,unitValue:48,fault});
}
all.twice=run({type:2,hp:7,unitValue:48,incoming:49});
all.shield=run({type:2,hp:7,unitValue:48,layers:[2]});
all.stationary=run({type:2,hp:7,unitValue:48,layers:[null]});
console.log(JSON.stringify(all));
""")


@pytest.mark.parametrize('kind,school', [(1,'physical'), (2,'arts'), (3,'true')])
@pytest.mark.parametrize('hp', [7,40,200])
@pytest.mark.parametrize('value', [16,40,55.125])
@pytest.mark.parametrize('platform', ['mumu','native_pc'])
def test_ordered_adjustment_does_not_change_the_payment(adjusted,kind,school,hp,value,platform):
    subject=adjusted[f'{kind}/{hp}/{value}']
    loss, decision=resolve(subject)
    assert loss==min(hp,value)
    assert decision.nominal==value and decision.mitigation==(60,value)
    match=receipt(subject)['nominal']['match']
    assert match['entry_bits']==match['formula_bits']==str(40<<32)
    assert ('unit_value_bits' in match)==(value!=40)
    _,_,capture,_=ordinary(subject,platform,capability=8)
    stats=capture.sample()
    lane,=[r['settled_damage'] for r in stats['rows'].values()]
    assert lane['effective_damage_by_type']=={school:loss}
    assert lane['observed_damage']==value and lane['overkill_damage']==value-loss


@pytest.mark.parametrize('fault', ['no_formula','ambiguous','late_change','early_debit',
                                   'late_extra','twice','stationary','shield'])
def test_incomplete_chain_never_promotes_a_final_value(adjusted,fault):
    loss,decision=resolve(adjusted[fault])
    assert loss==7 and decision.mitigation is None
    assert decision.nominal==(48 if fault=='shield' else None)


@pytest.mark.parametrize('field', ['unit_value_bits','missing','unit_input','unit_output',
                                   'unit_return_at','formula_bits','target_uid','legacy'])
def test_old_or_contradictory_receipts_are_not_reinterpreted(adjusted,field):
    subject=deepcopy(adjusted['2/7/55.125'])
    fact=receipt(subject)
    match=fact['nominal']['match']
    if field=='missing':
        del match['unit_value_bits']
    elif field in ('unit_input','unit_output'):
        fact['hit_accumulator'][field]=40.
    elif field=='legacy':
        fact['version']=8
    elif field=='unit_return_at':
        match[field]=1
    else:
        match[field]='1'
    with pytest.raises(ValueError,match='atomic HP'):
        resolve(subject)
