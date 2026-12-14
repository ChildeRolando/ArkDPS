'use strict';
// These are explicit owned-observation faults over a reachable stock control.
// A changed return/header is not a claim that an alternate native body ran.
const {run}=require('./event_probe_shield_native_chain_fixture');
const variant=require('./shield_native_contract_variant_fixture');
function report(name='control'){
 if(name==='same_vm_headers')return sameVmHeaders([8,0x10]);
 if(name==='same_vm_same_header')return sameVmHeaders([8,8]);
 if(name==='array_header')return variant.run('mixed',{owned:true,inspectStop:true,emptyActionFault:'header_changed'});
 let changed=false,restore=null;
 const options={owned:true,inspectStop:true,
  beforeCall({label,args,f}){
   if(changed)return;
   if(name==='duplicate_key'&&label==='block'){
    const bb=args[1],keys=bb.add(0x10).readPointer(),key=keys.add(0x20).readPointer();
    f.write(keys.add(0x38),key);f.write(keys.add(0x40),10);f.write(keys.add(0x48),f.ptr(0));f.write(bb.add(0x18),2);changed=true;
   }else if(name==='resource_argument'&&label==='assign'){
    args[3]=f.ptr(11n<<32n);changed=true;
   }
  },
  afterBody({label,args,f,result}){
   if(changed)return;
   if(name==='helper_result'&&label==='buff_is_enabled'){changed=true;return{result:f.ptr(2)};}
   if(name==='reentry_count'&&label==='buff_run_actions'){
    const array=args[1].add(0x280).readPointer(),old=array.add(0x18).readS32();
    f.write(array.add(0x18),-1);restore=()=>f.write(array.add(0x18),old);changed=true;
   }
  },
  afterCall({label}){if(name==='reentry_count'&&label==='buff_run_actions'&&restore){restore();restore=null;}}
 };
 if(!['control','duplicate_key','resource_argument','helper_result','reentry_count'].includes(name))throw Error('Unknown finite failure-facts input '+name);
 const result=run('mixed',options);result.failureFactsInput={name,changed};
 if(name!=='control')result.scope='Adversarial owned observation/input against the independently reachable mixed control; no PE execution or stock reachability is claimed for the perturbed observation.';
 return result;
}
function sameVmHeaders(offsets){
 let shared;
 const mutate=offset=>{let changed=false;return({label,args,f})=>{
  if(!changed&&label==='action_util'&&!args[0].isNull()&&args[0].add(0x18).readS32()===0){f.write(args[0].add(offset),f.alloc());changed=true;}
 };};
 const first=run('mixed',{owned:true,skill:false,keepOwned:true,onSharedReady:value=>{shared=value;},afterBody:mutate(offsets[0])});
 const second=run('mixed',{owned:true,skill:false,sharedHandle:shared.handle,sharedDriver:shared.driver,startingHp:70,
  inspectStop:true,afterBody:mutate(offsets[1])});
 second.replay=shared.driver.finish();second.headerPatternInput={offsets,firstSequence:first.mark.sequence};
 second.scope='Two declared header-observation faults in one Probe/Store with continuous targetHP100→70→40; pointer values are not pattern identities.';
 return second;
}
module.exports={report,sameVmHeaders};
if(require.main===module)process.stdout.write(JSON.stringify(report(process.argv[2]??'control')));
