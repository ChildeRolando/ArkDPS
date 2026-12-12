'use strict';
// Observe the real fixture's builder and real pre-replay captured memory.
// Supplementary contracts are explicit mechanical layout walks, not stock
// call reachability, damage expectations or certificates authored by a test.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),vm=require('node:vm'),assert=require('node:assert/strict');
const capabilities=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
// Optional comparison profiles use the same native action schedule and
// projection reader. The default keeps the diagnostic coverage fixture.
const profile=process.argv[4]??'diagnostic';
assert(['diagnostic','full','hp','full-sources'].includes(profile));
const core=profile==='hp';
const fullSources=profile==='full-sources';
const checkSources=core||fullSources;
const group=process.argv.find(s=>s.startsWith('--edges='))?.slice('--edges='.length)??'all';
assert(['all','apply','unit','output','unit_entry','unit_leave','output_entry','output_leave'].includes(group));
const controls=group==='all'||group==='apply';
const audit={plans:new Map(),observations:[],inventory:[],capture_failures:[]};globalThis.__supportPlanAudit=audit;
const compiled=Module.prototype._compile,target=path.resolve(__dirname,'event_probe_shield_total_fixture.js');
Module.prototype._compile=function(source,filename){
 if(path.resolve(filename)===path.resolve(__dirname,'native_pc_frida_probe_fixture.js')){
  if(checkSources){
   // Cold metadata and sampler registration belong to the real DLL. The
   // owned driver below generates and compiles every attached hook plan.
   const launch='  vm.runInContext(source, context);';
   assert.equal(source.split(launch).length,2);
   // Register the actual owned replay API before the v6 readiness check.
   // Loading it later would exercise only 43 plans without the support graph.
   const bridge=fullSources?`
    const replayBridge=fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8');
    vm.runInContext(replayBridge.slice(replayBridge.indexOf('function __integer('),replayBridge.indexOf('class NativeInteger')),context);
    vm.runInContext(fs.readFileSync('native_pc/native_event_runtime/cold_plan.js','utf8'),context);
   `:'';
   source=source.replace(launch,bridge+`
    context.arkdpsNativeAsyncCapture=true;
    context.__publishCaptureScope=()=>{};
    context.__publishCapturePublication=()=>{};
    const before='const atomicHpMain=';
    assert.equal(source.split(before).length,2);
    vm.runInContext(source.replace(before,'probeAdapter.prepareCaptureHook=()=>{};probeAdapter.prepareCaptureMetadata=()=>{};'+before),context);`);
  }
  const marker='return {totalGenericDefinitions,totalClasses,totalArrayClass,totalSpecs,context,';
  assert.equal(source.split(marker).length,2);
  source=source.replace(marker,'return {nativeInstalledHooks:()=>[...hooks.values()],totalGenericDefinitions,totalClasses,totalArrayClass,totalSpecs,context,');
 }
 if(path.resolve(filename)===path.resolve(__dirname,'event_probe_shield_native_chain_fixture.js')){
  const marker=' const replay=options.sharedDriver||options.keepOwned?null:owned?.finish()??null,mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);';
  assert.equal(source.split(marker).length,2);
  source=source.replace(marker,`
 if(options.planAuditSupplement){
  // These three ABI/layout examples intentionally occur after the stock
  // root's close. They establish complete mechanical plan coverage only;
  // they are not a claim about reachable stock calls or positive totals.
  const text=f.text('owned_layout_only');
  call(0xb4a040,'layout_only_unit_ignore',[target,text],()=>{},ptr(0));
  const unitAnimator=alloc();clear(unitAnimator,0x80);write(unitAnimator,f.totalClasses.UnitAnimator);
  call(0x6968c0,'layout_only_unit_animator',[unitAnimator,text],()=>{},ptr(0));
  const create=alloc();clear(create,0x28);write(create,f.totalClasses.CreateBuff);
  const actionSnapshot=makeSnapshot(original,buff);
  call(0x10fdeb0,'layout_only_unknown_createbuff',[create,bb,ptr(1),actionSnapshot],()=>{},ptr(1));
 }
 `+marker);
 }
 if(path.resolve(filename)===target){
  const once=(before,after)=>{assert.equal(source.split(before).length,2,before);source=source.replace(before,after);};
  if(fullSources){
   assert.equal(capabilities.support_observer_version,1);
   once('{projection_leaf_byte_array_version:leafCapability};',
    `{projection_leaf_byte_array_version:leafCapability,support_observer_version:${capabilities.support_observer_version}};`);
   once('ownedFields(f,metadata);','ownedFields(f,metadata,{reuseBridge:true});');
  }
  once(' const entries=new WeakMap(),buffs=[],complete=[],plans=new Map(),physical=[];let serial=800000;',`
 c.fixtureSupportPlanCaps=${JSON.stringify(capabilities)};
 vm.runInContext('nativeCaptureMetadata.skill_wait=skillCastStateMethods?.wait??null;nativeCaptureMetadata.cold_metadata_ready=true;nativeCaptureMetadata.cold_plan=__arkdpsBuildColdCapturePlan(nativeCaptureMetadata);',c);
 const descriptors=f.nativeInstalledHooks().map(hook=>({name:hook.arkdpsName,address:hook.totalFixtureAddress}));
 assert(descriptors.every(d=>typeof d.name==='string'&&d.name.length>0),'Every installed hook has a named contract');
 globalThis.__supportPlanAudit.inventory=descriptors.map(d=>({name:d.name,role:d.role,address:String(d.address)}));
 for(const d of descriptors){c.fixtureSupportDescriptor=d;
  const contract=vm.runInContext('finalizeNativeCapturePlan(nativeCapturePlan(fixtureSupportDescriptor.name,fixtureSupportDescriptor.address,nativeCaptureMetadata),nativeCaptureMetadata,fixtureSupportPlanCaps)',c);
  assert(contract.complete,'Actual production finalizer refused an installed hook');
  globalThis.__supportPlanAudit.plans.set(d.name,JSON.parse(JSON.stringify(contract)));
 }
 const entries=new WeakMap(),buffs=[],complete=[],plans=new Map(),physical=[];let serial=800000;`);
  once("  const body=capture(plan.fields.filter(field=>field.phase===which),args,args,[buffs.at(-1)],plan,result);",`
  const body=capture(plan.fields.filter(field=>field.phase===which),args,args,[buffs.at(-1)],plan,result);
  if(globalThis.__supportPlanAudit.plans.has(name)){
   const failures=body.fields.filter(f=>f.status!=='ok');
   if(failures.length)globalThis.__supportPlanAudit.capture_failures.push({name,label,which,failures});
   globalThis.__supportPlanAudit.observations.push({name,label,phase:which,args:args.map(String),
    parent_refs:[buffs.at(-1)].map(p=>p===undefined?null:String(p)),
    returned:result===undefined?null:String(result),
    fixture_missing_fields:failures.map(field=>field.field_id),
    memory:body.segments.filter(s=>s.status==='ok').map(s=>({address:s.address,bytes:[...new Uint8Array(s.bytes)]}))});
  }`);
 }
 return compiled.call(this,source,filename);
};
let fixture;try{fixture=require('./event_probe_shield_native_chain_fixture');}finally{Module.prototype._compile=compiled;}
const reports=[];
if(controls)for(const[name,options]of [['pure',{planAuditSupplement:true}],['mixed',{}],['negative',{}]]){
 const report=fixture.run(name,{owned:true,newFlag:!core,diagnostics:profile==='diagnostic',...(profile==='diagnostic'?options:{})});
 assert(report.replay.complete.every(Boolean)&&report.replay.late_live_reads===0);
 reports.push({name,replay:report.replay,inputs:report.inputs,...(profile!=='diagnostic'?{mark:report.mark,batch:report.batch,events:report.events}:{})});
}
// Adversarial roots must not contaminate positive walk counts or costs.
const faults={};
const nested={};
let outputControl;
if(checkSources){
 const {nestedChild}=require('./shield_stale_source_review_fixture');
 if(controls)for(const edge of ['none','apply','unknown_child_apply']){
  globalThis.__supportPlanAudit={plans:new Map(),observations:[],inventory:[],capture_failures:[]};
  const {mark,events,replay,batch}=fixture.run('mixed',{owned:true,newFlag:fullSources,diagnostics:false,skill:false,
   afterBuffs:api=>nestedChild(api,true),
   afterBody({label,args,f}){if(label===edge)f.write(args[1].add(8),args[1].add(8).readU32()+1);}
  });
  nested[edge]={mark,events,replay,batch};
 }
 function fault(name,options,withOutput=false){
  globalThis.__supportPlanAudit={plans:new Map(),observations:[],inventory:[],capture_failures:[]};
  if(withOutput){
   let output;
   const {afterCall}=options;
   options={...options,beforeApply({actor,f,call,original}){
    const hook=f.callback('OnAfterOutputDamage',f.entity);
    output=()=>call(Number(BigInt(hook.totalFixtureAddress.toString())-0x1000n),'output',[actor,original]);
   },afterCall(call){afterCall?.(call);if(call.label==='hp')output();}};
  }
  const {mark,events,replay,batch}=fixture.run('mixed',{owned:true,newFlag:fullSources,diagnostics:false,...options});
  if(name===null)outputControl={mark,events,replay,batch};
  else faults[name]={mark,events,replay,batch};
  return globalThis.__supportPlanAudit.observations;
 }
 if(controls)for(const [name,options] of Object.entries({
  stale:{staleSource:true},
  replaced:{hotfix:{key:'Modifier',field:'__Hotfix0_get_source'}},
  invalid:{beforeCall({label,args,f}){if(label==='apply')f.write(args[1].readPointer().add(0x10),f.ptr(0));}}
 }))fault(name,options);
 // A single contradictory observation on this same Modifier must survive
 // restoration before the next callback. Check the captured bytes directly.
 if(controls)fault(null,{},true);
 const actorFields=['character_uid','entity_id','identity'];
 for(const edge of ['unit_entry','unit_leave','output_entry','output_leave','apply_leave']){
  if(group!=='all'&&edge!==group&&!edge.startsWith(group+'_'))continue;
  const withOutput=edge.startsWith('output_');
  // Unit leave owns the instance reference, without the CID and roster data.
  const fields=['cached_uid','fresh_uid','both_uids','candidate','unity','getter','unity_change','class_change'];
  if(edge!=='unit_leave')fields.push(...actorFields);
  for(const field of fields){
   let restore;
   const changes=[];
   function change({args,f}){
    assert.equal(changes.length,0);
    const mod=args[1],actor=mod.readPointer(),uid=actor.add(0x18).readU32();
    assert.equal(uid,mod.add(8).readU32());
    function set(address,replacement,size=8){
     const original=size===4?address.readU32():address.readPointer();
     assert.notEqual(String(original),String(replacement));
     changes.push({address,original,replacement,size});
     f.write(address,replacement);
    }
    if(field==='candidate'){
     // The replacement is independently readable and keeps the cached UID.
     const other=f.unit('char_1040_blaze2',uid);
     f.write(other.add(0x10),f.ptr(0xc003000));
     f.write(other.add(0x148).readPointer(),actor.add(0x148).readPointer().readPointer());
     f.write(other.add(0x538).readPointer().add(0x6c),101);
     set(mod,other);
    }
    if(field==='cached_uid'||field==='both_uids')set(mod.add(8),uid+1,4);
    if(field==='fresh_uid'||field==='both_uids')set(actor.add(0x18),uid+1,4);
    if(field==='unity')set(actor.add(0x10),f.ptr(0));
    if(field==='unity_change')set(actor.add(0x10),f.ptr(0xc009000));
    if(field==='class_change')set(actor,f.totalClasses.Entity);
    if(field==='character_uid'||field==='identity')set(actor.add(0x538).readPointer().add(0x6c),101,4);
    if(field==='entity_id'||field==='identity'){
     const other=f.text('char_1040_blaze2');
     f.write(other,actor.add(0x148).readPointer().readPointer());
     set(actor.add(0x148),other);
    }
    if(field==='getter')set(f.totalClasses.Modifier.add(0xb8).readPointer().add(0xe8),f.ptr(1));
    restore=()=>{for(const {address,original} of changes)f.write(address,original);restore=null;};
   }
   const rows=fault(edge+'_'+field,{
    beforeCall(call){restore?.();if(edge===call.label+'_entry')change(call);},
    afterBody(call){restore?.();if(edge===call.label+'_leave')change(call);},
    afterCall(){restore?.();}
   },withOutput).filter(row=>['apply','unit','output'].includes(row.label));
   assert(changes.length>0);
   assert.deepEqual(rows.map(r=>r.label+'_'+r.phase),
    ['apply_entry','unit_entry','unit_leave',...(withOutput?['output_entry','output_leave']:[]),'apply_leave']);
   assert.equal(new Set(rows.map(r=>r.args[1])).size,1);
   for(const row of rows){
    if(row.label==='unit'&&row.phase==='leave'&&actorFields.includes(field))continue;
    const bytes=new Map();
    for(const block of row.memory)block.bytes.forEach((b,i)=>bytes.set(BigInt(block.address)+BigInt(i),b));
    for(const {address,size,replacement,original} of changes){
     let actual=0n;
     for(let i=size-1;i>=0;i--)actual=(actual<<8n)|BigInt(bytes.get(BigInt(String(address))+BigInt(i)));
     assert.equal(actual,BigInt(String(edge===row.label+'_'+row.phase?replacement:original)),[edge,field,row.label,row.phase].join('/'));
    }
   }
  }
 }
}
const observed=new Set(audit.observations.map(row=>row.name));
fs.writeFileSync(process.argv[3],JSON.stringify({...(checkSources?{faults,outputControl,nested}:{}),inventory:audit.inventory,installed_names:Object.fromEntries([...audit.plans].map(([name,contract])=>[name,contract.name])),plans:[...audit.plans.values()],
 observations:audit.observations,reports,capture_failures:audit.capture_failures,
 missing_walks:audit.inventory.filter(row=>!observed.has(row.name)),
 scope:'Real production builder/finalizer; actual fixture pre-replay owned bytes. No missing bytes or native success facts are invented.'})+'\n');
console.log(JSON.stringify({plans:audit.plans.size,observations:audit.observations.length,failures:audit.capture_failures,
 missing:audit.inventory.filter(row=>!observed.has(row.name))}));
