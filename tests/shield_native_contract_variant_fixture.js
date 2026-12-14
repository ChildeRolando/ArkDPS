'use strict';
// Declared owned-call adversaries over the independent native-chain fixture.
// Mutations alter captured inputs/callback scheduling, never producer state,
// capability, certificates or expected absorbed/HP values.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'event_probe_shield_native_chain_fixture.js');
// Template literals use LF even when Git checks the fixture out as CRLF.
let source=fs.readFileSync(filename,'utf8').replace(/\r\n?/g,'\n');
const once=(before,after)=>{assert.equal(source.split(before).length,2,'Native variant anchor: '+before);source=source.replace(before,after);};
once(' const call=(rva,label,args,body=()=>{},result=ptr(0))=>{',`
 function variantMutation(label,args,phase,held){
  const predicate=options.predicateFault,empty=options.emptyActionFault;
  const isPredicate=label==='predicate_dispatch';
  const isEmpty=label==='action_util'&&!args[0].isNull()&&args[0].add(0x18).readS32()===0;
  if(phase==='entry')held={resets:[],predicate:isPredicate,empty:isEmpty};
  const fault=isPredicate?predicate:isEmpty?empty:null;if(!fault)return held;
  const set=(p,value)=>{const old=p.readPointer();held.resets.push(()=>write(p,old));write(p,value);};
  const snapshot=args[isPredicate?4:3],array=isEmpty?args[0]:null;
  if(phase==='entry'&&fault==='prior_failure')role('lua',[ptr(1234)]);
  if(phase==='entry'&&fault==='hotfix')set(f.totalClasses.ActionUtil.add(0xb8).readPointer().add(8),ptr(1234));
  if(phase==='entry'&&(fault==='opening_snapshot_mismatch'||fault==='snapshot_enter')||phase==='exit'&&(fault==='snapshot_changed'||fault==='snapshot_exit')){
   const p=snapshot.add(0x70),old=p.readS64();held.resets.push(()=>write(p,old));write(p,BigInt(old)+1n);
  }
  if(phase==='entry'&&fault==='class_changed'||phase==='exit'&&fault==='closing_class_changed')set(array,f.totalClasses.ActionNode);
  if(phase==='exit'&&fault==='header_changed')set(array.add(8),ptr(1234));
  if(isEmpty&&phase==='entry'&&(fault==='count_changed'||fault==='nonempty_outside_buff')){
   // Seed the otherwise unused slot before its leave capture; changing the
   // count does not invent an unreadable node or a dispatch.
   write(array.add(0x20),node);
   if(fault==='nonempty_outside_buff')write(array.add(0x18),1);
  }
  if(isEmpty&&phase==='exit'&&fault==='count_changed')write(array.add(0x18),1);
  if(phase==='exit'&&fault==='temporary_scope'){write(f.center.add(0x3c),2);held.resets.push(()=>write(f.center.add(0x3c),1));}
  if(isPredicate){
   const hotfixes={predicate_allowed:['IsBlackboardZero',0],predicate_execute:['IsBlackboardZero',8],bb_fp:['Blackboard',0xf0],bb_tryfp:['Blackboard',0xb0],bb_number:['Blackboard',0x160]};
   const suffix=phase==='entry'?'enter':'exit';
   if(fault.endsWith('_'+suffix)){
    const key=fault.slice(0,-suffix.length-1);
    if(hotfixes[key]){const[owner,offset]=hotfixes[key];set(f.totalClasses[owner].add(0xb8).readPointer().add(offset),ptr(1234));}
    if(/^slot[456]$/.test(key))set(f.totalClasses.IsBlackboardZero.add(0x140+Number(key.at(-1))*16),ptr(0xdead000));
   }
   if(phase==='exit'&&fault==='block_during')call(0x116dba0,'unexpected_block',[node,args[2],ptr(1),snapshot],()=>{},ptr(1));
  }
  return held;
 }
 const call=(rva,label,args,body=()=>{},result=ptr(0))=>{`);
once('  const invocation={threadId:1};physical.push(label);',`
  let variant=variantMutation(label,args,'entry');
  const skipClose=(variant.predicate&&options.predicateFault==='missing_return')||(variant.empty&&options.emptyActionFault==='missing_close');
  if(skipClose)hook={...hook,onLeave(){}};
  const invocation={threadId:1};physical.push(label);`);
once('  body();\n  if(typeof result===\'function\')result=result();',`
  body();variant=variantMutation(label,args,'exit',variant);
  if(typeof result==='function')result=result();
  if(variant.predicate&&options.predicateFault==='bad_return'||variant.empty&&options.emptyActionFault==='bad_return')result=ptr(2);`);
once('  physical.pop();calls.push({edge:\'leave\',label});',`
  for(const reset of variant.resets.reverse())reset();
  physical.pop();calls.push({edge:'leave',label,result:String(result)});`);
once("  role('unit',[target,original,ptr(0)],()=>{",`
  if(options.scheduleFault==='pre_before_unit')role('mode_pre',[h.mode,target,original],()=>{},ptr(1));
  role('unit',[target,original,ptr(0)],()=>{`);
once("   role('mode_pre',[h.mode,target,original],()=>{},ptr(1));",`
   if(!['pre_before_unit','missing_post_mode'].includes(options.scheduleFault)){
    role('mode_pre',[h.mode,target,original],()=>{},ptr(1));
    if(options.scheduleFault==='duplicate_post_mode')role('mode_pre',[h.mode,target,original],()=>{},ptr(1));
   }`);
once("  if(!cancelled){\n",`  if(cancelled&&options.scheduleFault==='post_on_pure')role('mode_pre',[h.mode,target,original],()=>{},ptr(1));
  if(!cancelled){
`);
const loaded=new Module(filename,module);loaded.filename=filename;loaded.paths=module.paths;loaded._compile(source,filename);
function run(mode='mixed',options={}){
 const mapped=mode==='zero_block'?'zero_resource':mode==='multilayer'?'mixed':mode;
 let runner=loaded;
 if(options.predicateMetadataFault){
  const metadata=structuredClone(require('./fixtures/atomic/shield-native-chain-metadata.json'));
  const row=metadata.classes.find(row=>row.key==='IsBlackboardZero');assert(row);
  if(options.predicateMetadataFault==='missing')row.full+='Unavailable';
  else{assert.equal(options.predicateMetadataFault,'method');row.methods.find(method=>method.name==='Execute').rva++;}
  const old="machinery=machinery.replace(old,\"const oracle=require('./fixtures/atomic/shield-native-chain-metadata.json');\");";
  assert.equal(source.split(old).length,2,'Exact independent cold-metadata injection');
  const modified=source.replace(old,'machinery=machinery.replace(old,'+JSON.stringify('const oracle='+JSON.stringify(metadata)+';')+');');
  runner=new Module(filename,module);runner.filename=filename;runner.paths=module.paths;runner._compile(modified,filename);
 }
 const settings={...options,...(mode==='multilayer'?{resources:[10,20]}:{}),...(options.includePredicate===false?{withSuffix:false,event54Kind:'none'}:{})};
 const report=runner.exports.run(mapped,settings);
 report.predicate_supported=!options.predicateMetadataFault;
 report.trace=report.calls.map(row=>({...row,event:row.edge,label:row.label==='block'?'execute':row.label}));
 report.fixture_domain='independent_native_chain_variants';
 return report;
}
module.exports={run};
