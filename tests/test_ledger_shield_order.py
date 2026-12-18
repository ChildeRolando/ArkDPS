"""One observed order per root, even for shields outside a payable hit."""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from atomic_resources import ShieldLedger, replay_resources, resource_journal
from event_probe import StreamGap
from test_atomic_accumulator import node
from test_atomic_hp_main_integration import ordinary


@pytest.fixture(scope='module')
def cases():
    return node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const {applyBlocks}=require('./tests/ledger_resource_flow_fixture');
const {installOwnedShield}=require('./tests/event_probe_atomic_shield_layers_fixture');

function trial(owned,order) {
 const {f,enemy,source,explicit}=harness({main:true,hitEvidence:true,shieldExecute:true});
 const targets=[801,802,803].map(id=>enemy('enemy_shield',id));
 for(const target of targets) f.write(target.add(0x40),100n<<32n);
 const npc=enemy('enemy_caster',911);f.write(npc.add(0x10),f.alloc());
 const held=owned&&installOwnedShield(f,[source,explicit,npc,...targets],{finishWitnesses:true});
 const take=f.callback('OnTakeDamage',f.unitClass),apply=f.callback('ApplyModifier',f.entity);
 const setter=f.callback('SetHpInternal',f.entity);
 function spawn(mod,target){
  const call={threadId:1};apply.onEnter.call(call,[target,mod,f.ptr(0)]);return call;
 }
 function writeHp(target,value){
  const call={threadId:1};setter.onEnter.call(call,[target]);f.write(target.add(0x40),BigInt(value)<<32n);setter.onLeave.call(call);
 }
 const rawHook=f.callback;let between=null;
 f.callback=(name,klass,...args)=>{
  const hook=rawHook(name,klass,...args);
  if(name!=='OnTakeDamage'||klass!==f.buffClass)return hook;
  return {...hook,onLeave(...result){hook.onLeave.call(this,...result);if(between)between();}};
 };
 function cast(id,actor,layers,children=[]) {
  const target=targets[id], incoming=10+layers.reduce((a,b)=>a+b,0);
  const mod=f.modifier(actor,target,incoming,0,1),scope=spawn(mod,target);
  function strike(){
   const unit={threadId:1};
   take.onEnter.call(unit,[target,mod,f.ptr(0)]);
   if(layers.length)applyBlocks(f,{source:actor,explicit,target,mod,incoming,layers,keyPrefix:'slot'+id});
   take.onLeave.call(unit);
   writeHp(target,90);f.write(mod.add(0x48),-10n<<32n);
  }
  if(!id){
   const group=kids=>{for(const child of kids)cast(...child);};
   const before=order.indexOf('p'),through=order.indexOf('q')-1;
   group(children.slice(0,before));
   between=()=>{between=null;group(children.slice(before,through));};
   strike();
   if(between)throw Error('missing boundary');
   group(children.slice(through));
  }else strike();
  apply.onLeave.call(scope);
 }
 cast(0,source,[3,4],[[1,source,[5]],[2,npc,[7]]]);
 const replay=held&&held.finish(),mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 const ack=f.context.rpc.exports.ackEvents(mark.sequence).acknowledged;
 return {events:batch.events,ack,replay,mark,batch};
}
const trials={};
for(const owned of [false,true]) for(const order of ['pqxy','pxqy','pxyq','xpqy','xpyq','xypq']) trials[owned+'-'+order]=trial(owned,order);
console.log(JSON.stringify(trials));
""")


def layers(events):
    body = events[-1]['proof']['atomic_hp_commit']
    parent, child = body['components']
    extra, = body['observations']
    return parent['shield_layers'] + child['shield_layers'] + extra['shield_layers']


def set_order(events, word, *, scale=1):
    for symbol, layer in zip('pqxy', layers(events)):
        layer.update(entry_order=(word.index(symbol)+1)*scale, exit_order=(word.index(symbol.upper())+1)*scale)


def project(events):
    return replay_resources(resource_journal(events[-1]['proof']['atomic_hp_commit']))


def amounts(events):
    result = preflight_settlements(events, 8, 8)
    return result.hp, {n: item.shield for n, item in result.components.items()}


@pytest.mark.parametrize('order', ['pqxy', 'pxqy', 'pxyq', 'xpqy', 'xpyq', 'xypq'])
def test_actual_callback_orders_and_owned_snapshots_agree(cases, order):
    direct, replay = [cases[x + '-' + order] for x in ('false', 'true')]
    assert len(direct['events']) == direct['ack'] == replay['ack']
    events = direct['events']
    assert replay['events'] == events
    assert not direct['batch']['atomic_shield_copy_diagnostics']['reasons']
    timeline = sorted((layer['entry_order'], symbol) for symbol, layer in zip('pqxy', layers(events)))
    assert ''.join(symbol for _, symbol in timeline) == order
    assert amounts(events) == ({1: 10, 2: 10}, {1: 5, 2: 7})
    assert project(events).absorption == {1: 7, 2: 5, 3: 7}


@pytest.mark.parametrize('word', ['pPqQxXyY', 'xXyYpPqQ', 'pPxXqQyY', 'pPxXyYqQ', 'xXpPyYqQ'])
@pytest.mark.parametrize('scale', [1, 2048])
def test_order_allows_gaps_nested_calls_and_parent_resumption(cases, word, scale):
    events = deepcopy(cases['true-pqxy']['events'])
    set_order(events, word, scale=scale)
    # The transport groups by frame. List order is not callback order.
    events[-1]['proof']['atomic_hp_commit']['components'][0]['shield_layers'].reverse()
    assert amounts(events) == ({1: 10, 2: 10}, {1: 5, 2: 7})
    assert project(events).absorption == {1: 7, 2: 5, 3: 7}


@pytest.mark.parametrize('word', [
    'pqPQxXyY',  # overlapping callbacks return out of stack order
    'pPqQyYxX',  # the second child is observed before the first
    'pPqQxyYX',  # one sibling cannot contain the other
    'xpPXqQyY',  # a copied parent callback cannot run on top of its child
    'pPxqQXyY',  # a second assignment cannot resume a child that has closed
    'pxXyYPqQ',  # a new Apply invalidates an active copy
    'pqQPxXyY',  # two copies on the same owner cannot nest either
    'pPqxXQyY',
])
def test_per_layer_arithmetic_cannot_certify_an_impossible_order(cases, word):
    events = deepcopy(cases['false-pqxy']['events'])
    set_order(events, word)
    for verify in (amounts, project):
        with pytest.raises(ValueError, match='shield'):
            verify(events)


@pytest.mark.parametrize('layer,field,position', [
    (1, 'entry_order', 1), (0, 'exit_order', 4), (1, 'entry_order', 2),
    (2, 'entry_order', 4), (3, 'entry_order', 5), (3, 'exit_order', 16385),
])
def test_global_positions_cannot_be_reused_or_exceed_the_call_budget(cases, layer, field, position):
    events = deepcopy(cases['false-pqxy']['events'])
    layers(events)[layer][field] = position
    for verify in (amounts, project):
        with pytest.raises(ValueError, match='shield'):
            verify(events)


def test_bad_unclaimed_layer_prevents_credit_and_ack_of_the_entire_root(cases):
    _, observer, capture, events = ordinary(deepcopy(cases['true-xypq']), 'native_pc', capability=8)
    layers(events)[3]['entry_order'] = 1
    with pytest.raises(StreamGap, match='shield'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == observer.acknowledged == 0


def test_pre_c8_layer_reader_does_not_assume_a_new_contract(cases):
    events = deepcopy(cases['false-pqxy']['events'])
    first, second = layers(events)[:2]
    second['entry_order'] = first['entry_order']
    old = ShieldLedger()
    assert old.observe({'target_uid': '801'}, [first, second]) == 7
    old.close()


def test_a_direct_reference_can_still_belong_to_an_active_ancestor(cases):
    events = deepcopy(cases['false-pqxy']['events'])
    set_order(events, 'xpPXqQyY')
    body = events[-1]['proof']['atomic_hp_commit']
    for item in body['components'] + body['observations']:
        item['hit_accumulator'] = None
        for layer in item['shield_layers']:
            for key in ('source_mode', 'debit_mode', 'assignment_input'):
                del layer[key]
            layer.update(version=1, after=layer['before'] - layer['absorbed'])
    journal = project(events)
    assert journal.absorption == {1: 7, 2: 5, 3: 7}
    assert not journal.complete_shields
    set_order(events, 'xpXPqQyY')
    with pytest.raises(ValueError, match='crossed shield'):
        project(events)
