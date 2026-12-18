'use strict';
// Exercise both the synthetic callbacks and their owned replay. The source key
// is an input to the held unit, never an edit to a published observation.
const {harness}=require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield}=require('./event_probe_atomic_shield_layers_fixture');
const {applyBlocks}=require('./ledger_resource_flow_fixture');
const fixed=x=>BigInt(x)*(1n<<32n);

function run(actorKey,{type=1,move=25,layers=[],owned=true,unit=true,write=true,outer='none',
                       actor='named',fault='',study=false}={}){
  const {f,source,explicit,enemy}=harness({main:true,hitEvidence:true,shieldExecute:true,
    explicitCid:actorKey??'char_fixture',markHooks:{arkdpsStudyApplyResults:study}});
  const target=enemy('enemy_target',801);
  const parent=outer==='cross'?enemy('enemy_other',802):target;
  for(const t of [target,parent])f.write(t.add(0x40),fixed(100));
  if(fault==='interpreter')f.context.captureSettlementAnchor=()=>{throw Error('no settlement anchor');};
  if(fault==='identity_export')f.context.observedSourceIdentity=()=>{throw Error('no identity');};
  if(fault==='omit_identity'||fault==='omit_observation'){
    // Simulate one size limit at a time without changing the held resource.
    f.context.omitField=fault==='omit_identity'?'instance_uid':'source_status';
    require('node:vm').runInContext(`
      const normalBudget=atomicComponentBudgetAfter;
      atomicComponentBudgetAfter=(fact,used,sole)=>omitField in fact
        ?atomicComponentLimit+1:normalBudget(fact,used,sole);
    `,f.context);
  }
  const held=owned&&installOwnedShield(f,[...new Set([source,explicit,target,parent])],{finishWitnesses:true});
  const apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass);
  const setter=f.callback('SetHpInternal',f.entity),nil=f.ptr(0);
  function enter(cb,t,m){
    const call={threadId:1};
    cb.onEnter.call(call,[t,m,nil]);
    return call;
  }
  function store(t,amount){
    const call={threadId:1};
    setter.onEnter.call(call,[t]);f.write(t.add(0x40),fixed(amount));setter.onLeave.call(call);
  }
  let root,owner;
  if(outer!=='none'){
    owner=f.modifier(source,parent,10,0,1);
    root=enter(apply,parent,owner);
    take.onLeave.call(enter(take,parent,owner));
  }
  const incoming=Math.abs(move)+layers.reduce((a,b)=>a+b,0);
  const mod=f.modifier(explicit,target,incoming,0,type);
  if(actorKey===null||actor==='empty'||actor==='stale'){
    f.write(mod,nil);f.write(mod.add(8),actor==='stale'?71:0);
  }
  const child=enter(apply,target,mod);
  if(unit){
    const leaf=enter(take,target,mod);
    if(layers.length)applyBlocks(f,{source:explicit,explicit:source,target,mod,incoming,layers,type});
    if(fault==='unit')f.write(mod,source);
    take.onLeave.call(leaf);
    if(fault==='unit')f.write(mod,explicit);
  }
  if(write)store(target,100-move);
  f.write(mod.add(0x48),fixed(-move));
  if(fault==='source')f.write(mod,source);
  if(fault==='uid')f.write(target.add(0x18),806);
  if(fault==='operation')f.write(mod.add(0x68),type+1);
  if(fault==='balance')f.write(target.add(0x40),fixed(101-move));
  apply.onLeave.call(child);
  if(root){
    store(parent,90-(outer==='cross'||!write?0:move));
    f.write(owner.add(0x48),fixed(-10));
    apply.onLeave.call(root);
  }
  const replay=held?held.finish():null,mark=f.mark();
  const batch=f.context.rpc.exports.readEvents(0,mark.sequence);
  const ack=f.context.rpc.exports.ackEvents(mark.sequence);
  return {events:batch.events,batch,mark,ack,replay};
}
module.exports={run};

if(require.main===module){
  const assert=require('node:assert/strict');
  function compare(key,options={}){
    const r=run(key,options),direct=run(key,{...options,owned:false});
    assert.equal(r.mark.error,null);
    assert.equal(r.replay.late_live_reads,0);
    assert.equal(r.ack.acknowledged,r.events.length);
    assert.equal(JSON.stringify(r.events),JSON.stringify(direct.events));
    assert.equal(r.batch.enemy_damage_unknown,direct.batch.enemy_damage_unknown);
    const body=r.events.at(-1).proof.atomic_hp_commit;
    return {batch:r.batch,body,item:body.observations?.[0]};
  }
  for(const [key,options] of [['device_fixture',{}],['trap_fixture',{type:71}],
    ['char_fixture',{type:71}],['token_fixture',{type:71}],['device_fixture',{unit:false}],
    ['trap_fixture',{type:4,move:-25,unit:false}],['device_fixture',{fault:'interpreter'}],
    ['trap_fixture',{move:0,layers:[3,4]}],['trap_fixture',{outer:'same'}]]){
    const {item,batch}=compare(key,options);
    assert.equal(item.source_identity.key,key);
    assert.equal(item.source_identity.instance_uid,11);
    assert.equal(batch.enemy_damage_unknown,false);
    assert.equal(batch.ledger_coverage.orphan_hp,Math.max(0,options.move??25));
  }
  const noInterpreter=compare('char_fixture',{fault:'interpreter'});
  assert.equal(compare('trap_').item.source_identity,undefined);
  assert.equal(noInterpreter.item.source_identity.character_uid,101);
  assert.equal(noInterpreter.batch.enemy_damage_unknown,true);
  for(const options of [{fault:'source'},{fault:'unit'},{fault:'operation'},
                         {fault:'uid'},{actor:'stale'},{actor:'empty'}]){
    const {item,batch}=compare('trap_fixture',options);
    assert.equal(item.source_identity,undefined);
    assert.equal(batch.enemy_damage_unknown,true);
  }
  const accepted=compare('device_fixture',{layers:[5]});
  assert.equal(accepted.batch.enemy_damage_unknown,false);
  for(const fault of ['omit_observation','omit_identity','identity_export']){
    const limited=compare('device_fixture',{layers:[5],fault});
    assert.equal(limited.batch.enemy_damage_unknown,true);
    assert.equal(limited.batch.ledger_coverage.orphan_hp,25);
    assert.equal(JSON.stringify(limited.body.transfers),JSON.stringify(accepted.body.transfers));
    assert.equal(JSON.stringify(limited.body.targets),JSON.stringify(accepted.body.targets));
    if(fault!=='omit_observation'){
      const {source_identity,...original}=accepted.item;
      assert.equal(JSON.stringify(limited.item),JSON.stringify(original));
      assert.equal(limited.body.component_omitted,0);
    }else assert.equal(limited.body.component_omitted,1);
  }
  assert.equal(compare('device_fixture',{fault:'balance'}).batch.enemy_damage_unknown,true);
  console.log('PASS resource identity and coverage handoff');
}
