'use strict';
// A bar and the subsequent HP settlement have different source contracts.
// Exercise the real factory, Unit and setter callbacks independently.
const {harness} = require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield} = require('./event_probe_atomic_shield_layers_fixture');
const {applyBlocks} = require('./ledger_resource_flow_fixture');
const fixed = n => BigInt(Math.round(n * 4294967296));

function run({type=5,base=40, incoming=base, hp=100, layers=[], outer=null, pre=80, actor=false, owned=true, fault=''}={}) {
  const {f, source, explicit, enemy} = harness({main:true, hitEvidence:true, shieldExecute:true});
  f.installSyntheticMitigation({factories:2});
  const target=enemy('enemy_burst',501), other=enemy('enemy_burst',502);
  f.write(target.add(0x40),fixed(hp));f.write(other.add(0x40),fixed(hp));
  const held=owned && installOwnedShield(f,[source, explicit, target, other],{finishWitnesses:true});
  const apply=f.callback('ApplyModifier',f.entity), take=f.callback('OnTakeDamage',f.unitClass);
  const call=()=>({threadId:1}), nil=f.ptr(0), owner=actor?source:nil;
  const context=call(), primary=outer==='same'?target:other;
  if(outer)apply.onEnter.call(context,[primary,f.modifier(explicit,primary,14,0,1),nil]);
  const barTarget=fault==='other_target'?other:target;
  const bar=f.modifier(source,barTarget,8,0,0), parent=call();
  f.write(bar.add(0x60),5);
  if(fault!=='no_bar')apply.onEnter.call(parent,[barTarget,bar,nil]);
  const m=f.modifier(source,target,base,0,type), root=call(), unit=call();
  if(!actor){f.write(m,nil);f.write(m.add(8),fault==='cached'?777:0);}
  f.write(m.add(0x80),fixed(pre));f.write(m.add(0x88),fixed(base));
  const plan=f.context.syntheticMitigationPlan;
  function calculate(){
    const attack=f.alloc(), a=call(), b=call();
    f.write(attack.add(plan.damageType),type);
    const outer=f.hookAt(plan.outer), final=f.hookAt(plan.final);
    outer.onEnter.call(a,[target,owner,f.ptr(1),nil,attack]);
    outer.onLeave.call(a,f.ptr(fixed(base)));
    final.onEnter.call(b,[attack]);final.onLeave.call(b,f.ptr(fixed(pre)));
  }
  if(fault!=='no_formula')calculate();
  if(fault==='ambiguous')calculate();
  if(fault!=='no_factory'){
    const factory=f.hookAt(plan.factories[0]), fc={threadId:1,context:{x8:m}};
    factory.onEnter.call(fc,[m,f.ptr(fixed(base)),f.ptr(type),nil,owner,target,nil,f.ptr(fixed(pre))]);
    factory.onLeave.call(fc);
  }
  apply.onEnter.call(root,[target,m,nil]);
  let loss=Math.min(hp,incoming);
  function debit(){
    if(!loss)return;
    const setter=f.callback('SetHpInternal',f.entity), w=call();
    setter.onEnter.call(w,[target]);
    f.write(target.add(0x40),fixed(hp-loss));
    if(loss===hp){
      const finish=f.callback('OnFinish',f.enemyClass), end=call();
      f.write(target.add(0x158),2);
      finish.onEnter.call(end,[target,f.ptr(2)]);finish.onLeave.call(end);
    }
    setter.onLeave.call(w);
    f.write(m.add(0x48),fixed(-loss));
  }
  if(fault==='unit_source')f.write(m,source);
  if(fault!=='no_unit')take.onEnter.call(unit,[target,m,nil]);
  if(fault==='early_debit')debit();
  if(fault==='unit_uid')f.write(m.add(8),303);
  if (layers.length){
    const {state}=applyBlocks(f,{source:owner,explicit,target,mod:m,incoming,layers,fault,type});
    loss=Math.min(hp,Number(BigInt(state.value))/4294967296);
  }else f.write(m.add(0x30),fixed(incoming));
  if(fault==='unit_exit')f.write(m,source);
  if(fault!=='no_unit')take.onLeave.call(unit);
  if(fault==='unit_uid')f.write(m.add(8),0);
  if(fault==='unit_source'||fault==='unit_exit')f.write(m,nil);
  if(fault!=='early_debit')debit();
  if(fault==='apply_exit')f.write(m,source);
  if(fault==='late_extra')f.write(m.add(0x50),1n);
  apply.onLeave.call(root);
  function write(unit,hpAfter){
    const setter=f.callback('SetHpInternal',f.entity), ctx=call();
    setter.onEnter.call(ctx,[unit]);
    f.write(unit.add(0x40),fixed(hpAfter));
    setter.onLeave.call(ctx);
  }
  if(fault==='own_write')write(target,hp-loss);
  if(fault==='changed_scope')f.write(bar.add(0x60),0);
  if(fault!=='no_bar')apply.onLeave.call(parent);
  if(fault==='retry')write(target,0);
  if(outer){
    if(primary===other)write(other,hp-3);
    apply.onLeave.call(context);
  }
  const replay=held?held.finish():null, mark=f.mark();
  const batch=f.context.rpc.exports.readEvents(0,mark.sequence),events=batch.events;
  const ack=f.context.rpc.exports.ackEvents(mark.sequence);
  return {events,mark,batch,ack,replay};
}
module.exports = {run};
