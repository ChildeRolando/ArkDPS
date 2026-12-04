'use strict';
// A neutral helper has its own fully initialized Snapshot. It deliberately
// differs from the damage holder, and is never a component or sum input.
const native=require('./event_probe_shield_native_chain_fixture');
function run(options={}){
 let api,done=false;const evidence=[];
 const report=native.run('mixed',{...options,owned:true,
  ...(options.fault==='missing_own'?{missingField:'total.chain_snapshot'}:{}),
  ...(options.fault==='missing_close'?{omitHooks:['aux_dispatch']}:{}),
  configureActions(value){api=value;},
  beforeCall({label}){
   if(done||label!=='unit')return;done=true;
   const {f,call,role,makeArray,writeByte}=api,ptr=f.ptr,write=f.write,snapshot=f.alloc(),node=f.alloc();
   for(let i=0;i<0x100;i+=4)write(snapshot.add(i),0);
   const empty=options.kind==='empty',carry=empty?0n:7n*(1n<<32n),index=options.index??31;
   write(snapshot.add(0x70),carry);write(snapshot.add(0x5c),empty?0:0x80000000);
   write(node,f.totalClasses.SetSharedFlag);writeByte(node.add(0x10),index&255);writeByte(node.add(0x11),index>>>8);
   const array=makeArray(empty?[]:[node]),source=options.source??1;
   role('action_util',[array,ptr(source),ptr(0),snapshot],()=>{
    if(empty)return;
    call(0x4bc60,'aux_dispatch',[ptr(6),node,ptr(0),ptr(source),snapshot],()=>{
     write(snapshot.add(0x5c),options.fault==='wrong_or'?0:((0x80000000|(1<<(index&31)))>>>0));
     if(options.fault==='changed_extra')write(snapshot.add(0x70),carry+1n);
    },ptr(1));
   },ptr(1));
   evidence.push({kind:empty?'empty':'singleton_set_flag',carry:String(carry),after:String(snapshot.add(0x70).readS64()),flags:snapshot.add(0x5c).readU32(),source,index});
  }});
 report.neutral=evidence;return report;
}
module.exports={run};
