'use strict';
// Only the callbacks and setter endpoints drive the ledger. The tests compare
// the live fixture and the same operations replayed from their own snapshots.
const {harness}=require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield}=require('./event_probe_atomic_shield_layers_fixture');
const {applyBlocks}=require('./ledger_resource_flow_fixture');
const fixed=x=>BigInt(x)*(1n<<32n);

function run({study=false,returnCode,actor='npc',type=1,move=25,outer='none',layers=[],fault='',owned=true,output=false,missingOperation,missing,
              early=false,during=false,unit=true,write=true,friendly=false,keyPrefix}={}){
  const {f,source,explicit,enemy}=harness({main:true,hitEvidence:true,shieldExecute:true,markHooks:{arkdpsStudyApplyResults:study}});
  if(['omit_observation','omit_hit','omit_all'].includes(fault)){
    f.context.dropPart=fault;
    require('node:vm').runInContext(`
      const normalCost=atomicComponentBudgetAfter;
      atomicComponentBudgetAfter=(fact,used,sole)=>
        dropPart==='omit_all'||('source_status' in fact)===(dropPart==='omit_observation')
          ?atomicComponentLimit+1:normalCost(fact,used,sole);`,f.context);
  }
  const npc=enemy('enemy_attacker',803), target=friendly?explicit:enemy('enemy_target',801);
  const parentTarget=outer==='cross'?enemy('enemy_other',802):target;
  const nil=f.ptr(0), who=actor==='npc'?npc:explicit;
  f.write(npc.add(0x10),f.alloc());
  for(const t of [target,parentTarget])f.write(t.add(0x40),fixed(100));
  const held=owned&&installOwnedShield(f,[...new Set([source,explicit,npc,target,parentTarget])],{finishWitnesses:true});
  const apply=f.callback('ApplyModifier',f.entity), take=f.callback('OnTakeDamage',f.unitClass);
  const setter=f.callback('SetHpInternal',f.entity), after=f.callback('OnAfterOutputDamage',f.entity);
  const call=()=>({threadId:1});
  function enter(target,mod){
    const c=call();apply.onEnter.call(c,[target,mod,nil]);return c;
  }
  function store(target,amount){
    const c=call();setter.onEnter.call(c,[target]);f.write(target.add(0x40),fixed(amount));setter.onLeave.call(c);
  }
  const own=f.modifier(source,parentTarget,10,0,1);
  let parent;
  function parentWrite(){
    store(parentTarget,90-(early||outer==='cross'||!write?0:move));
    f.write(own.add(0x48),fixed(-10));
  }
  if(outer!=='none'){
    parent=enter(parentTarget,own);
    const c=call();take.onEnter.call(c,[parentTarget,own,nil]);take.onLeave.call(c);
    if(early)parentWrite();
  }
  const incoming=Math.abs(move)+layers.reduce((x,y)=>x+y,0);
  const mod=f.modifier(who,target,incoming,0,type);
  if(actor==='empty'||actor==='stale'){
    f.write(mod,nil);f.write(mod.add(8),actor==='stale'?71:0);
  }
  if(fault==='interpreter'){
    f.context.captureSettlementAnchor=()=>{throw new Error('unavailable interpretation');};
  }
  // Omit one field only on the requested edge. The target, owner and HP
  // callbacks remain readable in both direct and held-record executions.
  const operationField=missingOperation&&mod.add(missingOperation.field==='type'?0x68:0x60);
  const unreadable=owned?undefined:{valueOf(){throw Error('unavailable operation');}};
  const opening=100-(early&&outer==='same'?10:0);
  function mask(edge,restore=false){
    if(missing?.edge!==edge)return;
    if(missing.field==='hp')f.write(target.add(0x40),restore?fixed(opening):undefined);
    else if(missing.field==='target')f.write(mod.add(0x10),restore?target:nil);
    else throw Error('unknown input field');
  }
  if(missingOperation?.entry)f.write(operationField,unreadable);
  mask('apply');
  const child=enter(target,mod);
  mask('apply',true);
  if(missingOperation?.entry)f.write(operationField,missingOperation.field==='type'?type:0);
  if(during)parentWrite();
  if(unit){
    mask('unit');
    const c=call();take.onEnter.call(c,[target,mod,nil]);
    mask('unit',true);
    if(layers.length)applyBlocks(f,{source:who,explicit:source,target,mod,incoming,layers,type,keyPrefix});
    if(fault==='unit')f.write(mod,source);
    take.onLeave.call(c);
    if(fault==='unit')f.write(mod,who);
  }
  const end=opening-move;
  if(write)store(target,end);
  f.write(mod.add(0x48),fixed(-move));
  if(output){
    const c=call();after.onEnter.call(c,[who,mod,nil]);after.onLeave.call(c);
  }
  if(fault==='source')f.write(mod,source);
  if(fault==='uid')f.write(target.add(0x18),806);
  if(fault==='balance')f.write(target.add(0x40),fixed(end+1));
  if(missingOperation?.exit)f.write(operationField,unreadable);
  apply.onLeave.call(child,returnCode===undefined?undefined:f.ptr(returnCode));
  if(parent){
    if(!early&&!during)parentWrite();
    apply.onLeave.call(parent);
  }
  const replay=held?held.finish():null,mark=f.mark();
  const batch=f.context.rpc.exports.readEvents(0,mark.sequence);
  const ack=f.context.rpc.exports.ackEvents(mark.sequence);
  return {events:batch.events,batch,mark,ack,replay};
}

// A plan element [target index, player flag, operation, ...actions] holds
// signed HP costs and nested elements in their actual setter order.
function tree(plan,owned=true,atReturn=null,before=null,resultAtExit=null){
  const {f,source,enemy}=harness({main:true,hitEvidence:true,shieldExecute:true});
  const npc=enemy('enemy_attacker',803),nil=f.ptr(0);
  f.write(npc.add(0x10),f.alloc());
  const targets=[enemy('enemy_unit',801),enemy('enemy_unit',802)],hp=[100,100];
  for(const t of targets)f.write(t.add(0x40),fixed(100));
  const held=owned&&installOwnedShield(f,[source,npc,...targets],{finishWitnesses:true});
  const apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass);
  const setter=f.callback('SetHpInternal',f.entity);
  function visit([i,player,type,...steps]){
    const real=steps.reduce((sum,step)=>Array.isArray(step)?sum:sum+step,0);
    const t=targets[i],m=f.modifier(player?source:npc,t,Math.abs(real),0,type);
    const a={threadId:1},u={threadId:1};
    const edge=phase=>before?.({phase,f,m,t,targets,player,type});
    const restoreEntry=edge('entry');
    apply.onEnter.call(a,[t,m,nil]);
    restoreEntry?.();
    if(type!==4){
      const restoreUnit=edge('unit');
      take.onEnter.call(u,[t,m,nil]);take.onLeave.call(u);
      restoreUnit?.();
    }
    for(const step of steps){
      if(Array.isArray(step)){visit(step);continue;}
      const w={threadId:1};
      setter.onEnter.call(w,[t]);
      hp[i]-=step;
      f.write(t.add(0x40),fixed(hp[i]));
      setter.onLeave.call(w);
    }
    f.write(m.add(0x48),fixed(-real));
    if(atReturn)atReturn({f,m,t,targets,player});
    const restoreExit=edge('exit');
    apply.onLeave.call(a,resultAtExit===null?undefined:f.ptr(resultAtExit));
    restoreExit?.();
  }
  visit(plan);
  const replay=held?held.finish():null,mark=f.mark();
  const batch=f.context.rpc.exports.readEvents(0,mark.sequence);
  const ack=f.context.rpc.exports.ackEvents(mark.sequence);
  return {events:batch.events,batch,mark,ack,replay};
}
module.exports={run,tree};
