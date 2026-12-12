'use strict';
// Observe the real fixture's builder and real pre-replay captured memory.
// Supplementary contracts are explicit mechanical layout walks, not stock
// call reachability, damage expectations or certificates authored by a test.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),vm=require('node:vm'),assert=require('node:assert/strict');
const capabilities=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
// Optional comparison profiles use the same native action schedule and
// projection reader. The default keeps the diagnostic coverage fixture.
const profile=process.argv[4]??'diagnostic';
assert(['diagnostic','full','hp'].includes(profile));
const core=profile==='hp';
const audit={plans:new Map(),observations:[],inventory:[],capture_failures:[]};globalThis.__supportPlanAudit=audit;
const compiled=Module.prototype._compile,target=path.resolve(__dirname,'event_probe_shield_total_fixture.js');
Module.prototype._compile=function(source,filename){
 if(path.resolve(filename)===path.resolve(__dirname,'native_pc_frida_probe_fixture.js')){
  if(core){
   // Cold metadata and sampler registration belong to the real DLL. The
   // owned driver below generates and compiles every attached hook plan.
   const launch='  vm.runInContext(source, context);';
   assert.equal(source.split(launch).length,2);
   source=source.replace(launch,`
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
for(const[name,options]of [['pure',{planAuditSupplement:true}],['mixed',{}],['negative',{}]]){
 const report=fixture.run(name,{owned:true,newFlag:!core,diagnostics:profile==='diagnostic',...(profile==='diagnostic'?options:{})});
 assert(report.replay.complete.every(Boolean)&&report.replay.late_live_reads===0);
 reports.push({name,replay:report.replay,inputs:report.inputs,...(profile!=='diagnostic'?{mark:report.mark,batch:report.batch,events:report.events}:{})});
}
// Adversarial roots must not contaminate positive walk counts or costs.
const faults={};
if(core){
 globalThis.__supportPlanAudit={plans:new Map(),observations:[],inventory:[],capture_failures:[]};
 for(const [name,options] of Object.entries({
  stale:{staleSource:true},
  replaced:{hotfix:{key:'Modifier',field:'__Hotfix0_get_source'}},
  invalid:{beforeCall({label,args,f}){if(label==='apply')f.write(args[1].readPointer().add(0x10),f.ptr(0));}}
 })){
  const result=fixture.run('mixed',{owned:true,newFlag:false,diagnostics:false,...options});
  faults[name]={mark:result.mark,events:result.events,replay:result.replay};
 }
}
const observed=new Set(audit.observations.map(row=>row.name));
fs.writeFileSync(process.argv[3],JSON.stringify({...(core?{faults}:{}),inventory:audit.inventory,installed_names:Object.fromEntries([...audit.plans].map(([name,contract])=>[name,contract.name])),plans:[...audit.plans.values()],
 observations:audit.observations,reports,capture_failures:audit.capture_failures,
 missing_walks:audit.inventory.filter(row=>!observed.has(row.name)),
 scope:'Real production builder/finalizer; actual fixture pre-replay owned bytes. No missing bytes or native success facts are invented.'})+'\n');
console.log(JSON.stringify({plans:audit.plans.size,observations:audit.observations.length,failures:audit.capture_failures,
 missing:audit.inventory.filter(row=>!observed.has(row.name))}));
