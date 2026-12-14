'use strict';
// Execute the real producer with own receiver-local observations. This loader
// extends only test memory/protocol facts; it never inserts an authority result.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const read=fs.readFileSync;
fs.readFileSync=function(filename,...args){
 let text=read.call(this,filename,...args);
 if(typeof filename==='string'&&filename.endsWith('event_probe_shield_total_trace_fixture.js')){
  const before='const fixture=new Module(filename,module);';assert.equal(text.split(before).length,2);
  return text.replace(before,'source=globalThis.__supportLocalTransform(source);\n'+before);
 }
 if(typeof filename!=='string'||!filename.endsWith('event_probe_shield_total_fixture.js'))return text;
 const replace=(before,after)=>{assert.equal(text.split(before).length,2,before);text=text.replace(before,after);};
 replace(" const leafCapability=Object.hasOwn(arguments[0]??{},'projectionLeafByteArrayCapability')?arguments[0].projectionLeafByteArrayCapability:1;",
  " const supportLocalCapability=globalThis.__supportLocalTestCapability;\n const leafCapability=Object.hasOwn(arguments[0]??{},'projectionLeafByteArrayCapability')?arguments[0].projectionLeafByteArrayCapability:1;");
 replace('return leafCapability===\'missing\'?{}:{projection_leaf_byte_array_version:leafCapability};',
  "return leafCapability==='missing'?{}:{projection_leaf_byte_array_version:leafCapability,...(supportLocalCapability==='missing'?{}:supportLocalCapability==='throws'?{get support_local_scope_version(){throw Error('Unavailable local capability');}}:{support_local_scope_version:supportLocalCapability})};");
 replace(' if(newFlag){',` for(const rva of [0x90edd24,0x90edd4d,0x90edd4f,0x90edd29,0x90ede23])f.write(f.ptr(0x1000+rva),1);
 f.write(f.ptr(0x1000+0x8ca90d0),f.totalClasses.Buff);f.write(f.totalClasses.Buff.add(0xe0),1);
 f.write(f.ptr(0x1000+0x8c60f90),f.totalClasses.BuffContainer);
 if(newFlag){`);
 replace('facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:700,parent_checkpoints:[]}',
  "facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:plan.scope_policy==='receiver_only'?0:700,...(plan.scope_policy==='receiver_only'?{support_local_scope:true,scope_unavailable:true}:{}),parent_checkpoints:[]}");
 replace('  held.replay(record,()=>hook[which===\'entry\'?\'onEnter\':\'onLeave\'].call(invocation,which===\'entry\'?args:result));',
  `  globalThis.__supportLocalTestRecord?.({record,plan,label,which,f});
  const localPrototype=f.ptr(0).constructor.prototype,localCell=localPrototype.cell;
  if(globalThis.__supportLocalPoisonLive)localPrototype.cell=function(){throw Error('Poisoned live fixture memory');};
  try{held.replay(record,()=>hook[which==='entry'?'onEnter':'onLeave'].call(invocation,which==='entry'?args:result));}
  finally{localPrototype.cell=localCell;}`);
 return text;
};
globalThis.__supportLocalTransform=source=>{
 const before='  const guards=held.captureFields(graph.fields.map((field,i)=>({...field,field_id:50000+i})),[],[],[]);';
 assert.equal(source.split(before).length,2);
 return source.replace(before,"  const guards=plan.scope_policy==='receiver_only'?{fields:[],segments:[]}:held.captureFields(graph.fields.map((field,i)=>({...field,field_id:50000+i})),[],[],[]);");
};
const {run}=require('./event_probe_shield_native_chain_fixture');
delete globalThis.__supportLocalTransform;
fs.readFileSync=read;
function report({capability=1,fault=null,faultRole='buff_uid',scenario='mixed',diagnostics=true,resources,poisonLive=false,derivedReceiver=false}={}){
 globalThis.__supportLocalTestCapability=capability;
 globalThis.__supportLocalPoisonLive=poisonLive;
 let changed=false,restored=false,restore=null,shared,uidBefore=null,uidAfter=null,derivedClass=null,derivedApplied=false;
 const localPlans=new Map(),counts={localEdges:0,fullEdges:0,localScopeFields:0,fullScopeFields:0,localOwnFields:0,localOwnBytes:0,localTraceFields:0},records=[];
 globalThis.__supportLocalTestRecord=({record,plan,label,which,f})=>{
  const local=plan.scope_policy==='receiver_only';counts[local?'localEdges':'fullEdges']++;
  const scopeFields=record.fields.filter(field=>field.field_id>=50000).length;
  counts[local?'localScopeFields':'fullScopeFields']+=scopeFields;
  if(local){localPlans.set(plan.name,plan);counts.localOwnFields+=record.fields.length;counts.localOwnBytes+=record.segments.reduce((n,s)=>n+s.bytes.byteLength,0);
   counts.localTraceFields+=record.fields.filter(field=>field.role.startsWith('trace.')).length;
   assert.equal(scopeFields,0);assert.equal(record.facts.scope_revision,0);assert.equal(record.facts.scope_unavailable,true);}
  if(label===faultRole){records.push({edge:which,mode:record.facts.mode_epoch,parent:record.parent_invocation_id,local});
   if(!changed&&fault&&['missing_fact','false_fact','concurrent','mode','parent','missing_init','unreadable_init','clock_frame','clock_fixed'].includes(fault)){
    changed=true;
    if(fault==='missing_fact')delete record.facts.support_local_scope;
    else if(fault==='false_fact')record.facts.support_local_scope=false;
    else if(fault==='concurrent')record.facts.capture_concurrent=true;
    else if(fault==='mode')record.facts.scope_mode_epoch=1;
    else if(fault==='parent')record.parent_invocation_id='123456789';
    else if(['missing_init','unreadable_init'].includes(fault)){
     if(fault==='missing_init'){record.fields=record.fields.filter(field=>field.role!=='support.local.init');record.segments=record.segments.filter(field=>field.role!=='support.local.init');}
     else{record.fields.filter(field=>field.role==='support.local.init').forEach(field=>field.status='field_unreadable');record.segments.filter(field=>field.role==='support.local.init').forEach(field=>field.status='unreadable');}
    }else{
     const segment=record.segments.find(s=>s.role==='clock_close'),bytes=segment.bytes.slice(0),v=new DataView(bytes);
     if(fault==='clock_frame')v.setUint32(0,v.getUint32(0,true)+1,true);else v.setBigInt64(4,v.getBigInt64(4,true)+1n,true);
     segment.bytes=bytes;
    }
   }
  }
 };
 let result;
 try{result=run(scenario,{owned:true,skill:false,diagnostics,...(resources?{resources}:{}),
  onSharedReady(value){shared=value;
   if(derivedReceiver){const {f}=value.handle;derivedClass=f.alloc();f.write(derivedClass.add(0x58),f.totalClasses.Buff);
    f.write(derivedClass.add(0x10),f.text('DerivedBuff'));f.write(derivedClass.add(0x18),f.text('Torappu.Battle'));}
  },
  beforeCall({label,args,f}){
   if(derivedReceiver&&label==='buff_finished_or_disabled'){f.write(args[0],derivedClass);derivedApplied=true;}
   if(changed||!fault||label!==faultRole)return;
   const at=offset=>args[0].add(offset),set=(p,value)=>{const old=p.readU8(),packed=f.ptr(0).constructor.__nativePackedBytes,previous=packed?.get(p.toString());
    f.write(p,value);packed?.set(p.toString(),value);restore=()=>{f.write(p,old);if(previous===undefined)packed?.delete(p.toString());else packed?.set(p.toString(),previous);};};
   if(fault==='ambient_aba'){
    const slot=f.controller.add(0x10),old=slot.readPointer(),other=f.alloc();f.write(other.add(0x28),f.controller);f.write(slot,other);
    if(faultRole==='buff_uid')uidBefore=args[0].add(0x218).readU32();
    restore=()=>{if(faultRole==='buff_uid')uidAfter=args[0].add(0x218).readU32();f.write(slot,old);};
   }else if(fault==='init_zero'||fault==='init_two')set(f.ptr(0x1000+({buff_uid:0x90edd24,buff_owner:0x90edd29,container_owner:0x90ede23,buff_is_finished:0x90edd4f,buff_is_enabled:0x90edd4d}[faultRole])),fault==='init_zero'?0:2);
   else if(fault==='cctor_zero'){const p=f.totalClasses.Buff.add(0xe0),old=p.readU32();f.write(p,0);restore=()=>f.write(p,old);}
   else if(fault==='class_slot'){const p=f.ptr(0x1000+0x8ca90d0),old=p.readPointer();f.write(p,f.totalClasses.Entity);restore=()=>f.write(p,old);}
   else if(fault==='executing')set(at(0x1f9),1);
   else if(fault==='key_content_empty'){
    const key=at(0x208).readPointer(),n=key.add(0x10).readS32(),text=key.add(0x14).readUtf16String(n);
    f.write(key.add(0x10),0);f.write(key.add(0x14),'');restore=()=>{f.write(key.add(0x10),n);f.write(key.add(0x14),text);};
   }
   else if(fault==='receiver_class'){const p=args[0],old=p.readPointer();f.write(p,f.totalClasses.Entity);restore=()=>f.write(p,old);}
   else if(fault==='container_child'){const p=args[0],original=p;args[0]=f.alloc();f.write(args[0],f.totalClasses.BuffContainer);f.write(args[0].add(0x10),shared.handle.target);
    restore=()=>{args[0]=original;};}
   else if(fault==='hotfix'){const p=f.totalClasses.Buff.add(0xb8).readPointer().add(0x60),old=p.readPointer();f.write(p,f.ptr(0x1234));restore=()=>f.write(p,old);}
   else return;
   changed=true;
  },
  afterBody({label,args,result,f}){
   if(changed||label!==faultRole)return;
   if(fault==='return'){changed=true;return {result:f.ptr(result.toInt32()+1)};}
   if(fault==='receiver_mutation'){const p=args[0],old=p.readPointer();f.write(p,f.totalClasses.Entity);restore=()=>f.write(p,old);changed=true;}
   if(fault==='uid_mutation'){const p=args[0].add(0x218),old=p.readU32();f.write(p,old+1);restore=()=>f.write(p,old);changed=true;}
   if(fault==='key_pointer'){
    const p=args[0].add(0x208),old=p.readPointer(),next=f.managedString(old.add(0x14).readUtf16String(old.add(0x10).readS32()));
    f.write(next,old.readPointer());f.write(p,next);restore=()=>f.write(p,old);changed=true;
   }
   if(fault==='container_mutation'){const p=args[0].add(0x10),old=p.readPointer();f.write(p,f.ptr(0x1234));restore=()=>f.write(p,old);changed=true;}
  },
  afterCall({label}){if(label===faultRole&&restore){restore();restore=null;restored=true;}}
 });}finally{delete globalThis.__supportLocalTestRecord;delete globalThis.__supportLocalTestCapability;delete globalThis.__supportLocalPoisonLive;}
 const capture=result.batch.hp_context.filter(row=>row.shield_total_capture).at(-1)?.shield_total_capture;
 return {result,capture,counts,records,plans:[...localPlans.values()],fault:{name:fault,changed,restored,uidBefore,uidAfter},derivedApplied};
}
module.exports={report};
if(require.main===module){
 const output={};
 for(const [key,capability]of Object.entries({modern:1,zero:0,missing:'missing',boolean:true,text:'1',nil:null,throws:'throws'}))output[key]=report({capability});
 for(const fault of ['init_zero','init_two','cctor_zero','class_slot','hotfix','missing_fact','false_fact','concurrent','mode','parent','missing_init','unreadable_init','clock_frame','clock_fixed','return','receiver_mutation','uid_mutation','key_pointer'])output[fault]=report({fault});
 output.executing=report({fault:'executing',faultRole:'buff_is_finished'});
 output.owner_init=report({fault:'init_zero',faultRole:'buff_owner'});
 output.container_init=report({fault:'init_zero',faultRole:'container_owner'});
 output.container_child=report({fault:'container_child',faultRole:'container_owner'});
 output.container_mutation=report({fault:'container_mutation',faultRole:'buff_owner'});
 output.owner_ambient=report({fault:'ambient_aba',faultRole:'buff_owner'});
 output.key_content=report({fault:'key_content_empty'});output.key_content_legacy=report({capability:0,fault:'key_content_empty'});
 output.modern_off=report({diagnostics:false});output.legacy_off=report({capability:0,diagnostics:false});
 output.poison_local=report({poisonLive:true});output.poison_local_off=report({poisonLive:true,diagnostics:false});
 output.derived_local=report({derivedReceiver:true});output.derived_full=report({capability:0,derivedReceiver:true});
 output.class_interval_local=report({fault:'receiver_class'});output.class_interval_full=report({capability:0,fault:'receiver_class'});
 output.ambient_local=report({fault:'ambient_aba'});output.ambient_legacy=report({capability:0,fault:'ambient_aba'});
 output.ambient_full=report({fault:'ambient_aba',faultRole:'container_context'});
 for(const scenario of ['pure','zero_resource','negative'])output[scenario]=report({scenario});
 output.layers=report({resources:[10,20,30]});
 process.stdout.write(JSON.stringify(output));
}
