'use strict';
// Real same-thread recursive Apply/Unit callbacks over one self-owned world.
// Expected HP intervals are assigned by the fixture, never by the reducer.
const {world}=require('./native_pc_autochess_context_fixture.js');
const fixed=n=>BigInt(n)*4294967296n;
const parentCid='char_4082_qiubai',childCid='char_1040_blaze2';
function scenario(platform,depth=3,fault=null,sameActor=false,leafType=2){
 const f=world({platform:platform==='android'?'mumu':'native_pc',fixtureOptions:{settlement:true,researchHpReference:false}});
 f.players.forEach(([,p],i)=>f.write(p.add(0x18),f.text(String(i+1))));
 f.write(f.roleData[0].add(0x50),f.text(childCid));f.write(f.roleData[2].add(0x50),f.text(parentCid));
 f.clock(30,fixed(1));f.mark();
 const actors=[f.unit(parentCid,10),f.unit(childCid,11)];
 f.write(actors[0].add(0x538).readPointer().add(0x6c),301);f.write(actors[1].add(0x538).readPointer().add(0x6c),101);
 const target=f.unit('enemy_9021_acduml',501);f.write(target,f.enemyClass);f.write(target.add(0x25),1);f.write(target.add(0x26),0);
 const apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass);
 const charges=Array.from({length:depth},(_,i)=>i===0?20:i===1?10:1),calls=[];
 let hp=200;f.write(target.add(0x40),fixed(hp));
 function invoke(level){
  const leaf=level===depth-1,source=actors[sameActor?0:level%2],tid=fault==='cross_thread'&&leaf?2:1;
  const modifier=fault==='modifier_alias'&&leaf?calls[level-1].modifier:f.modifier(source,target,charges[level],0,leaf?leafType:2);
  const call={threadId:tid},hit={threadId:tid};calls[level]={call,modifier};
  apply.onEnter.call(call,[target,modifier,f.ptr(0)]);take.onEnter.call(hit,[target,modifier,f.ptr(0)]);
  const childrenFirst=fault==='children_first_subtree'&&level===1;
  function debit(){f.write(modifier.add(0x48),fixed(-charges[level]));hp-=charges[level];f.write(target.add(0x40),fixed(hp));take.onLeave.call(hit);}
  if(!childrenFirst)debit();
  if(!leaf)invoke(level+1);
  if(childrenFirst)debit();
  if(leaf){
   if(fault==='late_uid')f.write(source.add(0x18),99);
   if(fault==='late_target_uid')f.write(target.add(0x18),99);
   if(fault==='late_type')f.write(modifier.add(0x68),3);
   if(fault==='late_class')f.write(source,f.enemyClass);
   if(fault==='late_clock')f.clock(31,fixed(1));
   if(fault==='late_scope')f.write(f.machine.add(0x5c),5);
   if(fault==='shield_unknown')call.numericShieldUnknown=true;
   if(fault==='late_cancel')f.write(modifier.add(0x70),2);
   if(fault==='hp_gap'){hp--;f.write(target.add(0x40),fixed(hp));}
   if(fault==='unreadable_delta')f.write(modifier.add(0x48),'unreadable owned scalar');
  }
  apply.onLeave.call(call);
  if(leaf&&fault==='missing_receipt')call.settlementRecord=null;
  if(call.settlementRecord&&((leaf&&['record_ref','record_type','record_uid','record_source','record_hp'].includes(fault))||
     level===1&&fault==='parent_link')){
   let change;
   if(fault==='record_ref')change={sequence:999};
   if(fault==='record_type')change={damage_type:3};
   if(fault==='record_uid')change={source_character_uid:999};
   if(fault==='record_source')change={source:'char_forged'};
   if(fault==='record_hp')change={hp_after:call.settlementRecord.hp_after-1};
   if(fault==='parent_link'){
    const proof=JSON.parse(JSON.stringify(call.settlementRecord.proof));
    if(!proof.nested_elemental_chain||proof.nested_elemental_chain.version!==3)throw Error('tree link fault was not reached');
    proof.nested_elemental_chain.children.at(-1).parent_settlement_sequence=999;
    change={proof};
   }
   call.settlementRecord=f.context.corruptQueuedEvent(call.settlementRecord,change);
  }
 }
 invoke(0);
 const mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 const rootRecord=calls[0].call.settlementRecord;
 return {depth,fault,expected:{before:200,after:200-charges.reduce((a,b)=>a+b,0),charges,total:charges.reduce((a,b)=>a+b,0)},
  mark,batch,root_sequence:rootRecord?.sequence??null,root_complete:rootRecord?.settlement_complete===true,
  root_amount:rootRecord?.amount??null};
}
const output={};
for(const platform of ['native_pc','android'])output[platform]={
 valid:{three:scenario(platform),four:scenario(platform,4),same_actor:scenario(platform,4,null,true),
  mixed_tree:scenario(platform,3,null,false,5),limit:scenario(platform,17)},
 invalid:Object.fromEntries(['cross_thread','modifier_alias','late_uid','late_target_uid','late_type','late_class',
  'late_clock','late_scope','shield_unknown','late_cancel','hp_gap','unreadable_delta','missing_receipt',
  'record_ref','record_type','record_uid','record_source','record_hp','children_first_subtree']
  .map(fault=>[fault,scenario(platform,3,fault)]).concat([
   ['parent_link',scenario(platform,4,'parent_link')],['over_limit',scenario(platform,18)],
   ['elemental_record_ref',scenario(platform,3,'record_ref',false,5)]]))};
console.log(JSON.stringify(output));
