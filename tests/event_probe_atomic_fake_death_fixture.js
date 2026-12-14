'use strict';
// The dev.7 residual's numeric shape: physical parent, lethal true child,
// DoFakeDeath while the child's real HP setter is still active.
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const vm=require('node:vm');
const fixed=x=>BigInt(Math.round(x*4294967296));
function run({platform='native_pc',wire=true,owned=false,fault=null,repeat=false,reborn=false,direct=false}={}){
 const {f,source,enemy}=harness({platform,wire});
 const target=enemy('enemy_9010_acpupp',342),before=676.1103882824536,remaining=223.03538546315394;
 f.write(target.add(0x40),fixed(before));
 const held=owned?require('./interleaved_parent_owned_callbacks.js').install(f,[source,target],{hpWriters:true,finishWitnesses:true}):null;
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback(direct?'SetHpInternalDirectly':'SetHpInternal',f.entity),
  fake=f.callback('DoFakeDeath',f.enemyClass);
 const parent=f.modifier(source,target,before-remaining,0,1),child=f.modifier(source,target,783.9974749081302,0,3);
 const outer={threadId:1},nested={threadId:1},first={threadId:1},last={threadId:1},death={threadId:1};
 apply.onEnter.call(outer,[target,parent]);hp.onEnter.call(first,[target]);
 f.write(target.add(0x40),fixed(remaining));f.write(parent.add(0x48),fixed(remaining-before));hp.onLeave.call(first);
 apply.onEnter.call(nested,[target,child]);
 const attribute={threadId:1},dirty=fault==='attribute'?f.callback('OnAttributeDirty',f.entity):null;
 if(dirty)dirty.onEnter.call(attribute,[target,f.ptr(0),f.ptr(fixed(1500))]);
 if(fault!=='no_writer')hp.onEnter.call(last,[target]);
 f.write(target.add(0x40),fixed(0));f.write(child.add(0x48),fixed(-remaining));
 if(fault==='uid')f.write(target.add(0x18),343);
 if(fault==='target_id')f.write(target.add(0x148),f.managedString('enemy_changed'));
 if(fault==='clock')f.clock(31,fixed(1));
 if(fault==='thread')death.threadId=2;
 if(fault==='prior_superseded')vm.runInContext('enemyHpWrites.values().next().value.superseded=true',f.context);
 if(fault==='nonzero')f.write(target.add(0x40),fixed(10));
 if(fault==='missing_hp')f.write(target.add(0x40),fixed(-1));
 const intervening={threadId:1};
 if(fault==='owner')apply.onEnter.call(intervening,[target,f.modifier(source,target,1,0,3)]);
 fake.onEnter.call(death,[target,f.ptr(0)]);fake.onLeave.call(death);
 if(repeat){const again={threadId:1};fake.onEnter.call(again,[target,f.ptr(0)]);fake.onLeave.call(again);}
 if(fault==='uid')f.write(target.add(0x18),342);
 if(fault==='target_id')f.write(target.add(0x148),f.managedString('enemy_9010_acpupp'));
 if(fault==='clock')f.clock(30,fixed(1));
 if(['nonzero','missing_hp'].includes(fault))f.write(target.add(0x40),fixed(0));
 if(fault==='owner')apply.onLeave.call(intervening);
 if(fault!=='no_writer')hp.onLeave.call(last);
 if(dirty)dirty.onLeave.call(attribute);
 if(reborn){
  const restore=f.callback('DoReborn',f.enemyClass),call={threadId:1};
  restore.onEnter.call(call,[target,f.ptr(0)]);f.write(target.add(0x40),fixed(900));restore.onLeave.call(call);
 }
 apply.onLeave.call(nested);apply.onLeave.call(outer);
 const replay=held?.finish();
 const mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {events:batch.events,notes:batch.hp_context.filter(n=>n.kind==='atomic_settlement_shadow'),replay};
}
module.exports={run};
if(require.main===module){
 const reports={};
 for(const platform of ['native_pc','mumu'])reports[platform]={
  valid:run({platform}),off:run({platform,wire:false}),repeated:run({platform,repeat:true}),
  direct:run({platform,direct:true}),reborn:run({platform,reborn:true}),rebornOff:run({platform,reborn:true,wire:false}),
  invalid:Object.fromEntries(['uid','target_id','clock','thread','prior_superseded','nonzero','missing_hp','no_writer','owner','attribute']
   .map(fault=>[fault,run({platform,fault})]))};
 reports.owned=run({owned:true});reports.ownedReborn=run({owned:true,reborn:true});
 console.log(JSON.stringify(reports));
}
