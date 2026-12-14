'use strict';
// Run the real producer/owned-capture machinery; only configure the selected
// registration set and expose the existing Interceptor registry for checks.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const compile=Module.prototype._compile;
Module.prototype._compile=function(source,filename){
 const name=path.basename(filename);
 const once=(a,b)=>{assert.equal(source.split(a).length,2,a);source=source.replace(a,b);};
 if(name==='native_pc_frida_probe_fixture.js'){
  once('  Object.assign(context,globals);',`  Object.assign(context,globals);
  if(Object.hasOwn(globalThis,'__supportBatchTestInput')){
   context.arkdpsAtomicSupportBatch=globalThis.__supportBatchTestInput;
   context.__supportBatchTestAsync=globalThis.__supportBatchTestAsync;
   const capability=context.__nativeCaptureCapabilities;
   context.__nativeCaptureCapabilities=()=>({...capability(),support_observer_version:1});
   context.__arkdpsNativeGroupStatus=()=>{throw Error('Compatibility reader must not call native group status');};
   context.__publishCaptureScope=()=>{};
   context.__publishCapturePublication=()=>{};
  }`);
  once('  vm.runInContext(source, context);',`  if(Object.hasOwn(globalThis,'__supportBatchTestInput')){
   const marker='const atomicSupportBatch=atomicShieldSupportBatchConfig();';
   assert.equal(source.split(marker).length,2);
   // This JS registration test reuses the existing owned-capture recorder;
   // actual native contract preparation is covered separately in C++.
   source=source.replace(marker,'globalThis.arkdpsNativeAsyncCapture=__supportBatchTestAsync;probeAdapter.prepareCaptureHook=()=>{};probeAdapter.prepareCaptureMetadata=()=>{};\\n'+marker);
  }
  vm.runInContext(source, context);`);
  const marker=source.includes('return {totalGenericDefinitions,totalClasses,totalArrayClass,totalSpecs,context,')?
   'return {totalGenericDefinitions,totalClasses,totalArrayClass,totalSpecs,context,':
   source.includes('return {totalClasses,totalArrayClass,totalSpecs,context,')?
   'return {totalClasses,totalArrayClass,totalSpecs,context,':'return {context, messages';
  once(marker,marker.replace('return {','return {nativeInstalledHooks:()=>[...hooks.values()],'));
  once("      hookTrace.push({operation: 'attach', address: address.toString()});",
   "      globalThis.__supportBatchHookCalls?.push(address.toString());\n      hookTrace.push({operation: 'attach', address: address.toString()});");
 }
 if(name==='support_local_scope_fixture.js')once('onSharedReady(value){shared=value;',
  'onSharedReady(value){shared=value;globalThis.__supportBatchTestFixture?.(value);');
 if(name==='event_probe_shield_total_fixture.js')once("if(main&&newFlag&&platform==='native_pc'){",
  "if(main&&newFlag&&platform==='native_pc'&&!Object.hasOwn(globalThis,'__supportBatchTestInput')){");
 if(name==='event_probe_shield_native_chain_fixture.js'){
  once(' put(original,entries[0].expected.initial);',
   ' if(globalThis.__supportBatchNoBlock)entries.length=0;\n put(original,entries[0]?.expected.initial??expected.initial);');
  once(' const final=entries.at(-1).expected.final;',
   ' const final=entries.at(-1)?.expected.final??expected.initial;');
  once("     assert(containerValid(10,'container_valid10'));","     if(containerValid(10,'container_valid10')){");
  once('     });checkFinished(lease);','     });checkFinished(lease);\n     }');
 }
 return compile.call(this,source,filename);
};
const {report}=require('./support_local_scope_fixture');
Module.prototype._compile=compile;
const catalog=require('../native_pc/atomic_support_catalog.json');
const canonical=JSON.stringify(catalog.map(row=>Object.fromEntries(Object.entries(row).sort(([a],[b])=>a<b?-1:a>b?1:0))));
const universe=crypto.createHash('sha256').update(canonical).digest('hex');
assert.equal(universe,'c0381daa9d685c913c4a30131ffd70cda35b87d5903e559f1f901d78b39eee22');
const names=catalog.map(row=>row.name),absent=Symbol('no support batch prefix');
const batch=selected_names=>({version:1,universe_sha256:universe,selected_names});
function run(options={}){
 const {scenario='mixed',diagnostics=false,resources,noBlock=false}=options;
 const nativeAsync=Object.hasOwn(options,'nativeAsync')?options.nativeAsync:true;
 const config=Object.hasOwn(options,'config')?options.config:absent;
 const attached=[];let installed=[],selection=null;
 if(config!==absent)globalThis.__supportBatchTestInput=config;
 globalThis.__supportBatchTestAsync=nativeAsync;
 globalThis.__supportBatchNoBlock=noBlock;
 globalThis.__supportBatchHookCalls=attached;
 globalThis.__supportBatchTestFixture=({handle})=>{
  installed=handle.f.nativeInstalledHooks().map(hook=>({name:hook.arkdpsName.replace(/^hp\./,''),address:hook.totalFixtureAddress.toString()}));
  selection=handle.f.vm.runInContext('atomicSupportBatch===null?null:JSON.parse(JSON.stringify(atomicSupportBatch))',handle.f.context);
 };
 try{
  const value=report({diagnostics,scenario,...(resources===undefined?{}:{resources})});
  return {ok:true,...value,installed,attached,selection,
   result_sha256:crypto.createHash('sha256').update(JSON.stringify(value.result)).digest('hex')};
 }catch(error){return {ok:false,error:String(error?.message??error),stack:String(error?.stack??''),attached};}
 finally{delete globalThis.__supportBatchTestInput;delete globalThis.__supportBatchHookCalls;delete globalThis.__supportBatchTestFixture;delete globalThis.__supportBatchTestAsync;delete globalThis.__supportBatchNoBlock;}
}
module.exports={run,batch,names};
if(require.main===module){
 const result={catalog,universe,full:{},batches:{},invalid:{}};
 for(const scenario of ['pure','mixed'])result.full[scenario]=run({scenario});
 result.full.no_block=run({noBlock:true});
 for(const [key,selected]of Object.entries({base43:[],half_a:names.slice(0,28),half_b:names.slice(28),capture_all:names})){
  result.batches[key]={};
  for(const scenario of ['pure','mixed','negative','zero_resource'])result.batches[key][scenario]=run({scenario,config:batch(selected)});
  result.batches[key].no_block=run({config:batch(selected),noBlock:true});
 }
 const sparse=Array(1),extra=[];extra.other='unknown';
 const getter=batch([]);Object.defineProperty(getter,'version',{get(){return 1;},enumerable:true});
 const symbol=batch([]);symbol[Symbol('extra')]=1;
 const faults={nil:null,bool:true,array:[],number:1,text:'batch',undefined:undefined,
  wrong_version:{...batch([]),version:2},bool_version:{...batch([]),version:true},
  unknown_universe:{...batch([]),universe_sha256:'0'.repeat(64)},
  extra:{...batch([]),other:1},missing:{version:1,selected_names:[]},
  non_array:batch({}),unknown:batch(['Chain.unknown.1']),duplicate:batch([names[0],names[0]]),
  reverse:batch([names[1],names[0]]),sparse:batch(sparse),array_extra:batch(extra),getter,symbol,
  too_many:batch(Array(57).fill(names[0]))};
 for(const [key,config]of Object.entries(faults))result.invalid[key]=run({config});
 result.invalid.diagnostics=run({config:batch(names.slice(0,28)),diagnostics:true});
 result.invalid.sync_frida=run({config:batch(names.slice(0,28)),nativeAsync:false});
 result.invalid.missing_async=run({config:batch(names.slice(0,28)),nativeAsync:undefined});
 process.stdout.write(JSON.stringify(result));
}
