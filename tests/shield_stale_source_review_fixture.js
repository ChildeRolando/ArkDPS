'use strict';
const {run}=require('./event_probe_shield_native_chain_fixture');
const Q=4294967296n;
function nestedChild(api,valid=false){
 const {f,call,role,target,actor,sp,container,animator,mode,containerValid}=api;
 const child=f.unit('char_1040_blaze2',valid?20:21),modifier=f.alloc();
 if(valid)f.write(child.add(0x10),f.ptr(0xc003000));
 f.write(child.add(0x148).readPointer(),actor.add(0x148).readPointer().readPointer());
 f.write(child.add(0x538).readPointer().add(0x6c),101);
 for(let i=0;i<0x98;i+=4)f.write(modifier.add(i),0);
 f.write(modifier,child);f.write(modifier.add(8),20);f.write(modifier.add(0x10),target);f.write(modifier.add(0x18),501);
 f.write(modifier.add(0x20),child);f.write(modifier.add(0x28),20);f.write(modifier.add(0x30),5n*Q);f.write(modifier.add(0x64),1);f.write(modifier.add(0x68),1);
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity),rva=h=>Number(BigInt(h.totalFixtureAddress.toString())-0x1000n);
 call(rva(apply),'unknown_child_apply',[target,modifier,f.ptr(1)],()=>{
  role('cancel',[modifier],()=>{},f.ptr(0));
  role('unit',[target,modifier,f.ptr(1)],()=>{
   role('entity',[target,modifier,f.ptr(1)],()=>{
    role('sp',[sp,modifier]);role('container_getter',[target],()=>{},container);
    role('buff_container',[container,modifier],()=>{if(containerValid(10,'unknown_child_container_valid'))throw Error('Declared removed Buff list must be empty');});
    role('mode_finalize',[mode,target,modifier]);
   });
   role('cancel',[modifier],()=>{},f.ptr(0));role('getter',[target],()=>{},animator);role('animator',[animator,modifier]);
  });
  role('cancel',[modifier],()=>{},f.ptr(0));role('mode_pre',[mode,target,modifier],()=>{},f.ptr(1));
  call(rva(hp),'unknown_child_hp',[target],()=>{f.write(target.add(0x40),BigInt(target.add(0x40).readS64().toString())-5n*Q);f.write(modifier.add(0x48),-5n*Q);});
 });
}
function report(name){
 if(name==='valid_control')return run('mixed',{owned:true,inspectStop:true});
 if(name==='source_getter_hotfix')return run('mixed',{owned:true,inspectStop:true,hotfix:{key:'Modifier',field:'__Hotfix0_get_source'}});
 if(name==='known_root_unknown_child')return run('mixed',{owned:true,skill:false,inspectStop:true,afterBuffs:api=>nestedChild(api)});
 if(name==='stale_skill')return run('mixed',{owned:true,staleSource:true,inspectStop:true});
 return run('mixed',{owned:true,staleSource:true,skill:false,inspectStop:true});
}
module.exports={report,nestedChild};
if(require.main===module)process.stdout.write(JSON.stringify(report(process.argv[2]??'stale')));
