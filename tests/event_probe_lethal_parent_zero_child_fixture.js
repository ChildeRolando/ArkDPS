'use strict';
const path=require('path'),assert=require('assert/strict');
const {fixture}=require(path.resolve('tests/native_pc_frida_probe_fixture.js'));
function run(platform,fault=null){
 const f=fixture({platform,settlement:true,researchHpReference:false,sourcePath:path.resolve(platform==='native_pc'?'event_probe_native_pc.js':'event_probe_android2791.js')});
 const fixed=x=>BigInt(x)*(1n<<32n);f.clock(30,1n<<32n);
 const actor=f.unit('char_owned_parent',10),target=f.unit('enemy_owned',12);f.write(target,f.enemyClass);f.write(target.add(0x40),fixed(fault==='nonlethal_child'?40:20));
 const parent=f.modifier(actor,target,30,0,2),child=f.modifier(actor,target,1,0,2);
 const apply=f.callback('ApplyModifier',f.entity),take=f.callback('OnTakeDamage',f.unitClass),output=f.callback('OnAfterOutputDamage',f.entity);
 const outer={threadId:1},hit={threadId:1};apply.onEnter.call(outer,[target,parent]);take.onEnter.call(hit,[target,parent]);take.onLeave.call(hit);
 f.write(parent.add(0x48),fixed(fault==='raw_overkill'?-30:-20));f.write(target.add(0x40),fixed(fault==='nonlethal_child'?20:0));
 if(fault==='parent_cancel')f.write(parent.add(0x70),1);
 if(fault!=='no_child'){const inner={threadId:1},childHit={threadId:1},childOut={threadId:1};apply.onEnter.call(inner,[target,child]);take.onEnter.call(childHit,[target,child]);take.onLeave.call(childHit);if(fault==='nonlethal_child'){f.write(child.add(0x48),fixed(-1));f.write(target.add(0x40),fixed(19));}if(fault==='child_fake_delta')f.write(child.add(0x48),fixed(-1));if(fault==='shield_unknown')inner.numericShieldUnknown=true;if(fault==='source_uid')f.write(actor.add(0x18),99);if(fault==='target_uid')f.write(target.add(0x18),99);if(fault==='clock')f.clock(31,2n<<32n);if(fault==='multiwriter')inner.nestedModifierConflict=true;if(fault==='cross_thread')inner.nestedCrossThreadActivity=true;if(fault==='revival')f.write(target.add(0x40),fixed(5));output.onEnter.call(childOut,[actor,child]);output.onLeave.call(childOut);apply.onLeave.call(inner);}
 const parentOut={threadId:1};output.onEnter.call(parentOut,[actor,parent]);output.onLeave.call(parentOut);apply.onLeave.call(outer);
 const m=f.context.rpc.exports.mark(),b=f.context.rpc.exports.readEvents(0,m.sequence),events=b.events.filter(e=>e.kind==='damage_settlement');
 return {fault,independent_memory_hp:{before:fault==='nonlethal_child'?40:20,after:fault==='nonlethal_child'?19:fault==='revival'?5:0,parent_signed_delta:fault==='raw_overkill'?-30:-20,child_signed_delta:['nonlethal_child','child_fake_delta'].includes(fault)?-1:0},events,known:events.reduce((s,e)=>s+e.amount,0),failures:m.damage_settlement_failure_samples};
}
const result=Object.fromEntries(['native_pc','android'].map(p=>[p,Object.fromEntries([null,'no_child','nonlethal_child','raw_overkill','child_fake_delta','shield_unknown','parent_cancel','source_uid','target_uid','clock','multiwriter','cross_thread','revival'].map(f=>[f??'lethal_zero_child',run(p,f)]))]));
console.log(JSON.stringify(result,null,2));
if(process.env.EXPECT_PARENT20==='1')for(const cases of Object.values(result))assert.equal(cases.lethal_zero_child.known,20);
