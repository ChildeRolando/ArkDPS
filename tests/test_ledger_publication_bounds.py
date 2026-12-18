"""A C8 resource journal must close before publication, including without an original."""
import pytest

from atomic_hp import preflight_settlements
from test_atomic_accumulator import node


@pytest.fixture(scope='module')
def publication():
    return node("""
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const {installOwnedShield}=require('./tests/event_probe_atomic_shield_layers_fixture');
const {applyBlocks}=require('./tests/ledger_resource_flow_fixture');
const journal=fs.readFileSync('./native_pc/native_event_runtime/publication.js','utf8');
const fixed=n=>BigInt(n)<<32n;
function trial(kind, edge, held){
  const {f,source,explicit,enemy}=harness({main:true,hitEvidence:true,shieldExecute:true});
  const run=code=>vm.runInContext(code,f.context);
  if(edge==='discard')run(journal+'\\n__arkdpsPublicationJournal.bindStore(eventStore.view());');
  const npc=enemy('enemy_actor',803),next=enemy('enemy_later',805),other=enemy('enemy_other',806);
  const target=kind==='ally'?explicit:enemy('enemy_first',801);
  f.write(npc.add(0x10),f.alloc());
  for(const t of [target,next,other])f.write(t.add(0x40),fixed(100));
  const snapshot=held&&installOwnedShield(f,[...new Set([source,explicit,npc,target,next,other])],{finishWitnesses:true});
  const unit=f.callback('OnTakeDamage',f.unitClass);
  const apply=f.callback('ApplyModifier',f.entity),setter=f.callback('SetHpInternal',f.entity);
  function begin(who,t,amount,layers,type=1){
    const incoming=Math.abs(amount)+layers.reduce((sum,x)=>sum+x,0);
    const mod=f.modifier(who,t,incoming,0,type),c={threadId:1};
    apply.onEnter.call(c,[t,mod,f.ptr(0)]);
    if(kind!=='empty'||t===next){
      const call={threadId:1};unit.onEnter.call(call,[t,mod,f.ptr(0)]);
      if(layers.length)applyBlocks(f,{source:who,explicit:source,target:t,mod,incoming,layers,type});
      unit.onLeave.call(call);
      if(!layers.length){
        const write={threadId:1};
        setter.onEnter.call(write,[t]);f.write(t.add(0x40),fixed(100-amount));setter.onLeave.call(write);
      }
      f.write(mod.add(0x48),fixed(-amount));
    }
    return c;
  }
  const close=c=>apply.onLeave.call(c);
  const rpc=f.context.rpc.exports;
  if(edge==='confirmed'){
    close(begin(source,other,7,[]));
    assert.equal(rpc.readEvents(0,2).events.length,2);
    assert.equal(rpc.ackEvents(2).acknowledged,2);
  }
  const parent=edge==='nested'?begin(source,other,7,[]):null;
  const owner=begin(kind==='player'?source:npc,target,
                    kind==='heal'?-25:kind==='zero'||kind==='shield'?0:25,
                    kind==='shield'?[8]:[],kind==='unknown'?127:1);
  if(edge==='scope')run('resetDamageSettlementScope()');
  if(edge==='discard'){
    run('globalThis.arkdpsNativeAsyncCapture=true;__arkdpsResetCaptureQueue();globalThis.arkdpsNativeAsyncCapture=false;');
  }
  if(edge==='frame'||edge==='confirmed')f.clock(31,fixed(1));
  if(edge==='time')f.clock(30,fixed(2));
  // Same clock, but the closing stamp cannot attest the opening round.
  if(edge==='round'||edge==='nested')owner.nativeScopeKey='another-round';
  if(edge!=='stale')close(owner);
  if(parent)close(parent);
  f.clock(240,fixed(8));
  close(begin(source,next,10,[]));
  const heldResult=snapshot?snapshot.finish():null;
  if(heldResult)assert.equal(heldResult.late_live_reads,0);
  const mark=f.mark(),batch=rpc.readEvents(edge==='confirmed'?2:0,mark.sequence);
  const ack=rpc.ackEvents(mark.sequence);
  return {mark:mark.error,read:batch.error,ack:ack.acknowledged,ackError:ack.error??null,
          events:batch.events,open:batch.transactions_open};
}
const matrix={};
for(const kind of ['player','npc','unknown','zero','heal','shield','ally','empty']){
  const edges=['normal','frame','time','round','stale','scope','discard'];
  if(!['empty','ally'].includes(kind))edges.push('nested','confirmed');
  for(const edge of edges){
    const key=kind+'/'+edge;
    const sample=trial(kind,edge,true);
    assert.equal(JSON.stringify(sample),JSON.stringify(trial(kind,edge,false)),key);
    matrix[key]=sample;
  }
}
console.log(JSON.stringify(matrix));
""")


@pytest.mark.parametrize('kind', ['player', 'npc', 'unknown', 'zero', 'heal', 'shield'])
@pytest.mark.parametrize(('edge', 'reason'), [
    ('frame', 'atomic HP root crossed its clock or scope'),
    ('time', 'atomic HP root crossed its clock or scope'),
    ('round', 'atomic HP root crossed its clock or scope'),
    ('nested', 'atomic HP root crossed its clock or scope'),
    ('stale', 'atomic HP root did not close'),
    ('scope', 'atomic HP scope reset before root commit'),
])
def test_an_abandoned_observation_cannot_be_skipped_by_later_ack(publication, kind, edge, reason):
    sample = publication[kind + '/' + edge]
    assert sample['mark'] == sample['read'] == sample['ackError'] == reason
    assert sample['events'] == [] and sample['ack'] == 0


@pytest.mark.parametrize('kind', ['player', 'npc', 'unknown', 'zero', 'heal', 'shield'])
def test_failed_root_cannot_advance_or_rewind_previous_ack(publication, kind):
    sample = publication[kind + '/confirmed']
    assert sample['mark'] == sample['read'] == sample['ackError'] == 'atomic HP root crossed its clock or scope'
    assert sample['events'] == [] and sample['ack'] == 2


@pytest.mark.parametrize('kind', ['player', 'npc', 'unknown', 'zero', 'heal', 'shield'])
def test_same_clock_commits_keep_resource_and_subsequent_original_separate(publication, kind):
    sample = publication[kind + '/normal']
    assert sample['mark'] is sample['read'] is sample['ackError'] is None
    assert sample['ack'] == len(sample['events']) and not sample['open']
    batch = preflight_settlements(sample['events'], 8, 8)
    assert batch.hp == ({1: 25, 3: 10} if kind == 'player' else {2: 10})


@pytest.mark.parametrize('kind', ['ally', 'empty'])
@pytest.mark.parametrize('edge', ['normal', 'frame', 'time', 'round', 'stale', 'scope'])
def test_no_debt_for_unrelated_target_or_empty_call(publication, kind, edge):
    sample = publication[kind + '/' + edge]
    assert sample['mark'] is sample['read'] is sample['ackError'] is None
    assert sample['ack'] == 2
    assert preflight_settlements(sample['events'], 8, 8).hp == {1: 10}


@pytest.mark.parametrize('kind', ['player', 'npc', 'unknown', 'zero', 'heal', 'shield'])
def test_native_queue_discard_abandons_old_generation_without_ack(publication, kind):
    sample = publication[kind + '/discard']
    assert sample['mark'] is sample['read'] is sample['ackError'] is None
    assert sample['ack'] == 2 and not sample['open']
    assert preflight_settlements(sample['events'], 8, 8).hp == {1: 10}
