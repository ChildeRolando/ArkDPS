'use strict';
// Each mutation touches one native-typed lane omitted by the old summary.
// The amount/HP business still executes; no alternate native body is claimed.
const {run}=require('./event_probe_shield_native_chain_fixture');
function report(name='control'){
 if(name==='same_vm_two_causes')return sameVmTwoCauses();
 if(name==='same_vm_same_field')return sameVmSameField();
 let changed=false;
 const options={owned:true,inspectStop:true};
 if(name==='modifier_origin_value')options.afterBody=({label,args,f})=>{
  if(!changed&&label==='sp'){f.write(args[1].add(0x88),1n);changed=true;}
 };
 else if(name==='block_monitor')options.afterBody=({label,args,f})=>{
  if(!changed&&label==='block'){f.write(args[0].add(8),f.alloc());changed=true;}
 };
 else if(name==='snapshot_atk_scale'||name==='snapshot_ability')options.beforeCall=({label,args,f})=>{
  if(!changed&&label==='action_util'){
   f.write(args[3].add(name==='snapshot_atk_scale'?0xe8:0x18),name==='snapshot_atk_scale'?1n:f.alloc());changed=true;
  }
 };
 else if(name!=='control')throw Error('Unknown independent witness mutation '+name);
 const result=run('mixed',options);result.witnessMutation={name,changed};
 if(name!=='control')result.scope='Adversarial single native-typed lane mutation against an owned stock control; no execution of an alternate native body or live-game occurrence is claimed.';
 return result;
}
function sameVmScalarCauses(offsets,values){
 let shared,firstChanged=false,secondChanged=false;
 const first=run('mixed',{owned:true,skill:false,keepOwned:true,onSharedReady:value=>{shared=value;},afterBody({label,args,f}){
  if(!firstChanged&&label==='sp'){f.write(args[1].add(offsets[0]),values[0]);firstChanged=true;}
 }});
 const firstHp=Number(BigInt(shared.handle.target.add(0x40).readS64().toString()))/4294967296;
 const second=run('mixed',{owned:true,skill:false,sharedHandle:shared.handle,sharedDriver:shared.driver,startingHp:70,inspectStop:true,afterBody({label,args,f}){
  if(!secondChanged&&label==='sp'){f.write(args[1].add(offsets[1]),values[1]);secondChanged=true;}
 }});
 second.replay=shared.driver.finish();
 second.sameVmWitness={oneVm:true,oneStore:true,firstSequence:first.mark.sequence,secondSequence:second.mark.sequence,
  targetHpAfterFirst:firstHp,targetHpAfterSecond:Number(BigInt(shared.handle.target.add(0x40).readS64().toString()))/4294967296,
  hpEndpoints:[[100,70],[70,40]],offsets,values:values.map(String),changed:[firstChanged,secondChanged]};
 second.witnessMutation={name:'same_vm_scalar_causes',changed:firstChanged&&secondChanged};
 second.scope='Two adversarial raw scalar faults in two complete roots sharing one VM/Probe/Store/owned driver; target HP continues100→70→40. This is an offline observation fault, not alternate DLL execution.';
 return second;
}
function sameVmTwoCauses(){const result=sameVmScalarCauses([0x80,0x88],[1n,1n]);result.witnessMutation.name='same_vm_two_causes';return result;}
function sameVmSameField(){const result=sameVmScalarCauses([0x80,0x80],[1n,256n]);result.witnessMutation.name='same_vm_same_field';return result;}
module.exports={report,sameVmTwoCauses,sameVmSameField};
if(require.main===module)process.stdout.write(JSON.stringify(report(process.argv[2]??'control')));
