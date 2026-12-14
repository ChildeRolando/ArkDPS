'use strict';
// Build one real production recipe, never a stored successful plan. The owned
// metadata supports compiler setup only; missing parent links remain absent.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {setup}=require('./event_probe_shield_total_trace_fixture');
const {f}=setup(),c=f.context;
const classes={...Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()])),
 ...Object.fromEntries(Object.entries(f.totalClasses).map(([key,k])=>[key,k.toString()])),
 Character:f.character.toString(),Enemy:f.enemyClass.toString(),BObject:f.bObject.toString(),BattleController:f.controllerClass.toString()};
const metadata={clock:vm.runInContext('clock',c),string_class:classes.String,classes,
 immutable_class_parents:true,cold_metadata_ready:true,atomic_shield_copy:true,atomic_nominal_result:true,
 atomic_shield_total:vm.runInContext('atomicShieldTotalMethods',c),character_data_offset:0x538,
 enemy_tile_offset:0x360,attack_type_offset:0x18,skill_offsets:vm.runInContext('({...skillF})',c),factory_addresses:[]};
const bridge=fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8');
c.NativePointer=f.ptr(0).constructor;c.NativeInteger=class{};
vm.runInContext(bridge.slice(bridge.indexOf('function __integer('),bridge.indexOf('class NativeInteger')),c);
vm.runInContext(fs.readFileSync('native_pc/native_event_runtime/cold_plan.js','utf8'),c);
const parents=new Map(),unavailableHierarchy=[];
for(const value of Object.values(classes)){
 let k=f.ptr(value),chain=[];const seen=new Set();let available=true;
 while(!k.isNull()&&!parents.has(k.toString())){
  assert(!seen.has(k.toString()),'Owned metadata cycle');seen.add(k.toString());
  let parent;
  try{parent=k.add(0x58).readPointer();}
  catch(error){unavailableHierarchy.push({class:k.toString(),error:String(error)});available=false;break;}
  chain.push([k.toString(),parent.toString()]);k=parent;
 }
 if(available)for(const [child,parent]of chain)parents.set(child,parent);
}
c.fixtureTracePlanParents=parents;c.fixtureTracePlanMetadata=metadata;
vm.runInContext('__arkdpsSealClassHierarchy(fixtureTracePlanParents);fixtureTracePlanMetadata.cold_plan=__arkdpsBuildColdCapturePlan(fixtureTracePlanMetadata);',c);
const capabilities=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
const descriptor=metadata.atomic_shield_total.dispatchDescriptor;
assert.equal(descriptor.name,'Total.action_dispatch');
const original=c.nativeCapturePlan(descriptor.name,descriptor.address,metadata);
const contract=c.finalizeNativeCapturePlan(original,metadata,capabilities);
assert.equal(contract.complete,true);
assert.equal(contract.profile,'formula','Do not bypass production requirements with an owned profile');
assert.deepEqual([...contract.required_projections],[...original.required_projections]);
fs.writeFileSync(process.argv[3],JSON.stringify({name:descriptor.name,address:descriptor.address.toString(),contract,
 compiler_fixture_limits:{unavailableHierarchy,
  scope:'Only existing complete owned class chains are sealed; no missing ancestry, body fields or memory are invented. This is not native initialization or gameplay proof.'}},null,2)+'\n');
