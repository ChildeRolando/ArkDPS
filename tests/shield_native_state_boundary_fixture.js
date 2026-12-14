'use strict';
// Standard int Dictionary inputs and owned-call faults from the pinned audit.
const {run}=require('./event_probe_shield_native_chain_fixture');
const controls={one:{},many:{stateKeys:Array.from({length:257},(_,i)=>i+1)},
 collision:{stateKeys:Array.from({length:600},(_,i)=>i+1),stateBucketCount:1},
 large:{stateKeys:Array.from({length:2000},(_,i)=>i+1)}};
function report(name='one'){
 const options={owned:true,...(controls[name]??controls.many)};let changed=false;
 if(name==='missing_contains')options.omitHooks=['state_contains'];
 else if(name==='custom_comparer')options.configureActions=({f,stateDict})=>{f.write(stateDict.add(0x30),f.controller);};
 else if(name==='default_wrong_equality')options.configureActions=({f})=>{f.write(f.totalClasses.IntEqualityComparer.add(0x140+8*16),f.ptr(0xdead000));};
 else if(name==='default_wrong_hash')options.configureActions=({f})=>{f.write(f.totalClasses.IntEqualityComparer.add(0x140+9*16),f.ptr(0xdead000));};
 else if(name==='default_missing')options.configureActions=({f})=>{f.write(f.totalClasses.IntEqualityBase.add(0xb8).readPointer(),f.ptr(0));};
 else if(name==='lazy_rgctx_missing')options.configureActions=({f})=>{f.write(f.totalClasses.StateDictionary.add(0xc0),f.ptr(0));};
 else if(name==='derived_comparer')options.configureActions=({f,copyBytes})=>{
  const derived=f.alloc(),base=f.totalClasses.IntEqualityComparer,instance=f.totalClasses.IntEqualityBase.add(0xb8).readPointer().readPointer();
  copyBytes(base,derived,0x1e0);f.write(derived.add(0x10),f.text('ReviewDerivedIntComparer'));f.write(derived.add(0x58),base);f.write(instance,derived);
 };
 else if(['wrong_primitive_owner','wrong_primitive_code','wrong_method_owner','wrong_method_argc'].includes(name))options.configureActions=({f})=>{
  const klass=f.totalClasses.IntEqualityComparer,equality=klass.add(0x1c8).readPointer(),primitive=klass.add(0xc0).readPointer().add(0x10).readPointer();
  if(name==='wrong_primitive_owner')f.write(primitive.add(0x20),f.totalClasses.Unit);
  if(name==='wrong_primitive_code')f.write(primitive,f.ptr(0xdead000));
  if(name==='wrong_method_owner')f.write(equality.add(0x20),f.totalClasses.IntEqualityBase);
  if(name==='wrong_method_argc')f.write(equality.add(0x52),1);
 };
 else if(name==='wrong_methodinfo')options.beforeCall=({label,args,f})=>{if(label==='state_contains')args[2]=f.totalClasses.StateDictionary.add(0xc0).readPointer().add(0xa8).readPointer();};
 else if(name==='wrong_key')options.beforeCall=({label,args,f})=>{if(label==='state_contains')args[1]=f.ptr(2);};
 else if(name==='state_id_changed')options.afterBody=({label,f})=>{if(!changed&&label==='state_contains'){
  // Only the receiver id changes; this is independent of the amount fields.
  if(receiver){f.write(receiver.add(0x48),2);changed=true;}
 }};
 else if(!(name in controls))throw Error('Unknown state-boundary case '+name);
 let receiver=null;const previous=options.beforeCall;
 options.beforeCall=data=>{if(data.label==='state_running')receiver=data.args[0];previous?.(data);};
 const result=run('mixed',options);result.stateBoundaryCase=name;
 if(!(name in controls))result.scope='Adversarial owned callback or metadata fault against a valid standard-int control. Unsupported comparer/lazy-initialization bodies are not executed and this is not a stock-native positive or live-game occurrence.';
 return result;
}
module.exports={report,controls};
if(require.main===module)process.stdout.write(JSON.stringify(report(process.argv[2]??'one')));
