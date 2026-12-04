'use strict';
// Exercise the actual auxiliary callbacks between two unchanged game marks.
// Optional source substitution is only for the frozen pre-fix witness.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
if(process.argv[2]){
 const production=path.resolve(__dirname,'../event_probe_runtime.js');
 const replacement=fs.readFileSync(process.argv[2],'utf8'),read=fs.readFileSync;
 fs.readFileSync=function(name,options){
  if(typeof name==='string'&&path.resolve(name)===production)return options?replacement:Buffer.from(replacement);
  return read.call(this,name,options);
 };
}
const {setup,SPECS}=require('./event_probe_shield_total_fixture.js');
const {f,source,target}=setup(),rows=[];
// The temporal barrier fixture owns a 0x98 Modifier allocation. Its inherited
// scalar helper limits each bulk read to 128 bytes, so read the two physical
// pieces without inventing a value or changing the declared legacy schedule.
const P=f.ptr(0).constructor,readBytes=P.prototype.readByteArray;
P.prototype.readByteArray=function(size){
 if(size!==0x98)return readBytes.call(this,size);
 const bytes=new Uint8Array(size);
 bytes.set(new Uint8Array(readBytes.call(this,128)));
 bytes.set(new Uint8Array(readBytes.call(this.add(128),size-128)),128);
 return bytes.buffer;
};
const mark=()=>{const m=f.mark();return {sequence:m.sequence,epoch:m.epoch,active:m.active,
 frame:m.frame,game_time:m.game_time,damage_settlement_scope:m.damage_settlement_scope,error:m.error,stopped:m.stopped};};
for(const spec of SPECS.filter(spec=>!['unit','entity'].includes(spec.role))){
 const hook=f.hookAt(f.ptr(0x1000+spec.rva)),args=Array.from({length:8},()=>f.ptr(0));
 const before=mark(),call={threadId:1};
 hook.onEnter.call(call,args);const during=mark();hook.onLeave.call(call,f.ptr(0));
 rows.push({role:spec.role,key:spec.key,before,during,after:mark()});
}
// A foreign-thread writer must still invalidate the real open parent. The
// parent owns its original fence throughout; no child helper invents a fence.
const apply=f.callback('ApplyModifier',f.entity),modifier=f.modifier(source,target,40,0,1),parent={threadId:1};
f.write(modifier.add(0x50),0n);
for(const offset of [0x38,0x3c,0x40,0x44])f.write(modifier.add(offset),0);
const beforeParent=mark();apply.onEnter.call(parent,[target,modifier,f.ptr(0)]);
const openingCapture=vm.runInContext('JSON.parse(JSON.stringify(activeApplyScopes.get(1).at(-1).atomicShieldTotalFrame.shieldTotalCapture))',f.context);
const parentOpen=mark(),spec=SPECS.find(spec=>spec.role==='constructor');
const hook=f.hookAt(f.ptr(0x1000+spec.rva)),args=Array.from({length:8},()=>f.ptr(0));
args[spec.modifierArg]=modifier;
const writer={threadId:2};hook.onEnter.call(writer,args);const writerOpen=mark();hook.onLeave.call(writer,f.ptr(0));
const afterWriter=mark();
const capture=vm.runInContext('JSON.parse(JSON.stringify(activeApplyScopes.get(1).at(-1).atomicShieldTotalFrame.shieldTotalCapture))',f.context);
apply.onLeave.call(parent,f.ptr(0));
process.stdout.write(JSON.stringify({idle:rows,parent:{before:beforeParent,openingCapture,open:parentOpen,
 writerOpen,afterWriter,capture,after:mark()}}));
