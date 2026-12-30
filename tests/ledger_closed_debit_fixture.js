'use strict';
// Real callbacks over owned memory. Each call owns the transfer(s) it performs.
const {harness}=require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield}=require('./event_probe_atomic_shield_layers_fixture');
const fixed=x=>BigInt(x)*4294967296n;

function run({owned=false,mode='late',secondary=false,directFrida=false}={}){
 const {f,source,explicit,enemy}=harness({main:true,hitEvidence:true,shieldExecute:true,directFrida});
 const target=enemy('enemy_flow',501),other=enemy('enemy_other',502);
 const address=target.add(0x40);
 let hp=1000;
 f.write(address,fixed(hp));f.write(other.add(0x40),fixed(200));
 const held=owned&&installOwnedShield(f,[source,explicit,target,other],{finishWitnesses:true});
 const apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass);
 const writer=f.callback('SetHpInternal',f.entity),finish=f.callback('OnFinish',f.enemyClass);
 const ctx=()=>({threadId:1});
 function open(who,amount,subject=target){
  const call=ctx(),mod=f.modifier(who,subject,amount,0,1),unit=ctx();
  apply.onEnter.call(call,[subject,mod]);take.onEnter.call(unit,[subject,mod,f.ptr(0)]);take.onLeave.call(unit);
  return x=>{f.write(mod.add(0x48),fixed(-x));apply.onLeave.call(call);};
 }
 function pay(amount){
  const w=ctx();writer.onEnter.call(w,[target]);hp-=amount;f.write(address,fixed(hp));
  if(!hp){
   f.write(target.add(0x158),2);const end=ctx();
   finish.onEnter.call(end,[target,f.ptr(2)]);finish.onLeave.call(end);
  }
  writer.onLeave.call(w);
 }
 const parent=open(source,500,secondary?other:target);
 const first=open(explicit,200);
 if(mode==='lost'){f.write(address,fixed(900));}
 pay(200);
 if(mode!=='nested')first(200);
 const second=open(source,300);
 if(mode==='recover'){pay(310);pay(-10);}else pay(300);
 second(mode==='recover'?310:300);
 if(mode==='nested')first(200);
 const kill=secondary?open(explicit,500):null;
 pay(500);
 if(mode!=='control'){
  const w={threadId:mode==='foreign'?2:1};
  writer.onEnter.call(w,[target]);writer.onLeave.call(w);
 }
 if(kill)kill(500);
 parent(secondary?0:500);
 const replay=held?held.finish():null,mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {events:batch.events,error:mark.error,ack:f.context.rpc.exports.ackEvents(mark.sequence),replay};
}

module.exports={run};
