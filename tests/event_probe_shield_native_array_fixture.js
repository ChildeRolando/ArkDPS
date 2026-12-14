'use strict';
// Extend independently derived native inputs. No certificate or expected
// producer state is inserted. Default false predicates use native negative
// debit, not an authored predicate result.
const assert=require('node:assert/strict');
const native=require('./event_probe_shield_native_chain_fixture');
const metadata=require('./fixtures/atomic/shield-native-chain-metadata.json');
function run(mode='mixed',options={}){
 let api,firstAction=true,mainArray=null,suffix=[],savedExtra=null,injected=false;
 const fault=options.arrayFault??null;
 const kind=options.arrayKind??'finish';
 const names=options.singleSuffix?[options.singleSuffix]:kind==='block_only'?[]:
  ['FinishBuff',...(kind==='switch_effect'?['SwitchMode','CreateEffect']:kind==='finishbyid_effect'?['FinishBuffsById','CreateEffect']:[])];
 const truth=options.predicateOutcome===true;
 const negative=mode!=='pure'&&!truth;
 const baseMode=mode==='multilayer'?'mixed':mode==='zero_lethal'?'zero_resource':mode==='pure'?'pure':'mixed';
 const omitHooks=[...(options.omitHooks??[])];
 if(fault==='missing_predicate')omitHooks.push('predicate_dispatch');
 if(fault==='missing_action_return')omitHooks.push('action_util');
 const coldField=(klass,name)=>{const row=metadata.classes.find(row=>row.key===klass),field=row.fields.find(row=>row.name===name);assert(field,name);return Number(field.offset);};
 const mutateSuffix=phase=>{
  const key=options.faultClass??names.at(-1),klass=api.f.totalClasses[key];
  if(fault==='suffix_allowed_'+phase)api.f.write(klass.add(0xb8).readPointer().add(coldField(key,'__Hotfix0_get_allowedSource')),api.f.ptr(0x1234));
  for(const slot of [4,5,6])if(fault==='suffix_slot'+slot+'_'+phase)api.f.write(klass.add(0x140+slot*16),api.f.ptr(0xdead000));
 };
 const dispatcher=(label,node,result=0)=>api.call(0x4bc60,label,[api.f.ptr(6),node,api.bb,api.f.ptr(1),mainArray.snapshot],()=>{},api.f.ptr(result));
 const report=native.run(baseMode,{
  ...options,owned:true,node:{...options.node,negative},withSuffix:kind!=='block_only',omitHooks,
  ...(mode==='multilayer'?{resources:[10,20]}:{}),...(mode==='zero_lethal'?{lethal:true}:{}),
  configureActions(value){
   api=value;const {f,actions,node,predicateNode,finishNode}=api;
   suffix=names.map(name=>{if(name==='FinishBuff')return finishNode;const p=f.alloc();for(let i=0;i<0x40;i+=4)f.write(p.add(i),0);f.write(p,f.totalClasses[name]);return p;});
   const nodes=kind==='block_only'?[node]:[node,predicateNode,...suffix];
   f.write(actions.add(0x18),nodes.length);nodes.forEach((p,i)=>f.write(actions.add(0x20+i*8),p));
   options.configureActions?.(value);
  },
  beforeCall(value){
   options.beforeCall?.(value);if(!api)return;
   const {label,args,f}=value;
   if(label==='action_util'&&args[0].equals(api.actions)){
    mainArray={snapshot:args[3]};mutateSuffix('enter');
    if(fault==='prior_failure'&&firstAction){api.role('lua',[f.ptr(1234)]);firstAction=false;}
   }
   if(label==='block_dispatch'&&fault==='dispatch_order'&&!injected){injected=true;dispatcher('predicate_early',api.predicateNode);}
   if(label==='predicate_dispatch'){
    if(fault==='node_substitution'){const node=f.alloc();f.write(node,f.totalClasses.IsBlackboardZero);f.write(node.add(0x10),f.text('dynamic'));f.write(node.add(0x18),0);args[1]=node;}
    if(fault==='wrong_bb'){const bb=f.alloc(),entries=f.alloc();f.write(bb,f.totalClasses.Blackboard);f.write(bb.add(0x10),entries);f.write(bb.add(0x18),1);f.write(entries.add(0x20),f.text('dynamic'));f.write(entries.add(0x28),-30);f.write(entries.add(0x30),f.ptr(0));args[2]=bb;}
    if(fault==='wrong_source')args[3]=f.ptr(0);
   }
   if(label==='finish_dispatch'&&options.singleSuffix&&options.singleSuffix!=='FinishBuff')args[1]=suffix[0];
  },
  afterBody(value){
   const external=options.afterBody?.(value);if(!api)return external;
   const {label,args,f}=value;
   if(label==='predicate_dispatch'){
    if(fault==='snapshot_changed'){savedExtra=args[4].add(0x70).readS64().toString();f.write(args[4].add(0x70),BigInt(savedExtra)+1n);}
    if(fault==='predicate_nonbool')return {result:f.ptr(2)};
   }
   if(label==='action_util'&&args[0].equals(api.actions)){
    mutateSuffix('exit');
    if(fault==='header_changed')f.write(api.actions.add(8),f.ptr(0x1234));
    if(fault==='count_changed')f.write(api.actions.add(0x18),1);
    if(fault==='array_reordered')f.write(api.actions.add(0x20),api.predicateNode);
    if(fault==='node_changed'){const node=f.alloc();f.write(node,f.totalClasses[names.at(-1)]);f.write(api.actions.add(0x20+(names.length+1)*8),node);}
    if(fault==='return_nonbool')return {result:f.ptr(2)};
    if(fault==='return_true')return {result:f.ptr(1)};
   }
   return external;
  },
  afterCall(value){
   options.afterCall?.(value);if(!api)return;
   const {label,args,f}=value;
   if(label==='predicate_dispatch'){
    if(fault==='snapshot_changed')f.write(args[4].add(0x70),BigInt(savedExtra));
    if(fault==='duplicate_predicate'&&!injected){injected=true;dispatcher('predicate_duplicate',api.predicateNode);}
    if(fault==='false_then_dispatch'&&!injected){injected=true;dispatcher('suffix_dispatch',suffix[0],1);}
   }
  },
 });
 report.array_contract={kind,mode,truth,negative_debit:negative,fault,
  domain:truth&&names.length>1||options.singleSuffix&&options.singleSuffix!=='FinishBuff'
   ?'unknown_executed_suffix_body_not_stock_positive':'independent_stock_numeric_array_control'};
 return report;
}
module.exports={run};
module.exports.runBlockGuard=(phase,options={})=>{
 let api;
 const change=()=>{const row=metadata.classes.find(row=>row.key==='BlockDamage'),field=row.fields.find(row=>row.name==='__Hotfix0_get_allowedSource');
  api.f.write(api.f.blockDamage.add(0xb8).readPointer().add(Number(field.offset)),api.f.ptr(0x1234));};
 return native.run('pure',{...options,owned:true,node:{filter_damage:true,damage_mask:4},
  configureActions(value){api=value;},
  beforeCall({label,args}){if(phase==='enter'&&label==='action_util'&&args[0].equals(api.actions))change();},
  afterBody({label,args}){if(phase==='exit'&&label==='action_util'&&args[0].equals(api.actions))change();},
 });
};
