'use strict';
// Real producer schedules and owned observations. The old-JS/new-layout case
// changes only the mechanical read strategy, never an authority or amount.
const {run}=require('./event_probe_shield_native_chain_fixture');
const vm=require('node:vm');
const capabilities={modern:1,legacy:0,missing:'missing',boolean:true,text:'1',nil:null,throws:'throws'};
function report(mode='modern',fault='none',options={}){
 if(!Object.hasOwn(capabilities,mode)&&mode!=='old_js_new_layout')throw Error('Unknown capability '+mode);
 let shared,changed=false,restore=null;
 const counts={calls:0,ownedReads:0,readSizes:{},milliseconds:0};
 const setup={owned:true,skill:false,keepOwned:options.keepOwned===true,
  projectionLeafByteArrayCapability:mode==='old_js_new_layout'?1:capabilities[mode],
  onSharedReady(value){
   shared=value;const c=value.handle.f.context;
   c.reentryClock=()=>Number(process.hrtime.bigint())/1e6;c.reentryCounts=counts;
   vm.runInContext(`{
    const reentry=atomicShieldChainReentry,read=__arkdpsOwnedRead;let inside=0;
    atomicShieldChainReentry=function(...args){const started=reentryClock();inside++;try{return reentry(...args);}
     finally{inside--;reentryCounts.calls++;reentryCounts.milliseconds+=reentryClock()-started;}};
    __arkdpsOwnedRead=function(address,size){if(inside){reentryCounts.ownedReads++;reentryCounts.readSizes[size]=(reentryCounts.readSizes[size]??0)+1;}return read(address,size);};
   }`,c);
   if(mode==='old_js_new_layout')vm.runInContext('atomicShieldLeafByteArrayAvailable=false;',c);
   options.onSharedReady?.(value);
  },
  afterBody({label,args,f}){
   if(changed||fault==='none'||label!=='buff_run_actions')return;
   const buff=args[1],array=buff.add(0x280).readPointer();
   const setByte=(p,value)=>{f.write(p,value);f.ptr(0).constructor.__nativePackedBytes.set(p.toString(),value);};
   if(fault==='negative_count'||fault==='large_count'){
    const before=array.add(0x18).readS32();f.write(array.add(0x18),fault==='negative_count'?-1:129);
    restore=()=>f.write(array.add(0x18),before);
   }else if(fault==='content'){
    const at=array.add(0x20),before=at.readU8();setByte(at,before+1);restore=()=>setByte(at,before);
   }else if(fault==='unreadable'){
    f.write(buff.add(0x280),f.ptr(1));restore=()=>f.write(buff.add(0x280),array);
   }else throw Error('Unknown reentry fault '+fault);
   changed=true;
  },
  afterCall({label}){if(label==='buff_run_actions'&&restore){restore();restore=null;}}
 };
 if(options.shared){
  setup.sharedHandle=options.shared.handle;setup.sharedDriver=options.shared.driver;
  setup.startingHp=options.startingHp??70;delete setup.onSharedReady;
 }
 const result=run('mixed',setup);
 result.reentryBulkInput={mode,fault,changed};result.reentryReads=counts;
 if(options.keepOwned)result.shared=shared;
 return result;
}
function sameVm(mode='modern'){
 const first=report(mode,'negative_count',{keepOwned:true}),shared=first.shared;delete first.shared;
 const second=report(mode,'content',{shared,startingHp:70});second.replay=shared.driver.finish();
 return {first,second};
}
module.exports={report,sameVm};
if(require.main===module){
 const reports={};
 for(const mode of [...Object.keys(capabilities),'old_js_new_layout'])reports[mode]=report(mode);
 for(const fault of ['negative_count','large_count','content','unreadable']){
  reports['modern:'+fault]=report('modern',fault);reports['legacy:'+fault]=report('legacy',fault);
 }
 reports.sameVmModern=sameVm('modern');reports.sameVmLegacy=sameVm('legacy');
 process.stdout.write(JSON.stringify(reports));
}
