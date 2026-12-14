'use strict';
// Faults are selected from independent disk contracts, never producer SPECS.
const {run}=require('./event_probe_shield_native_chain_fixture');
const contract=require('./fixtures/atomic/shield-native-chain-metadata.json').finite_closure_contract;
const nilFaults=Object.entries(contract.required_ordinary_nil).flatMap(([key,fields])=>fields.map(({field})=>({name:`nil:${key}:${field}`,key,field})));
const missing=['buff_context','container_context','controller_context','buff_owner','container_owner','buff_source','buff_uid',
 'context_begin','container_context_begin','context_set_buff','context_set_source','context_set_target','context_set_tile','target_alive','target_root_tile',
 'core_context_dispose','context_dispose','list_get_enumerator','forward_move_next','list_get_current','forward_dispose','list_forward_dispose'];
const names=[...nilFaults.map(v=>v.name),'nil:DoubleBufferedList:__Hotfix0_GetEnumerator','nil:DoubleBufferedList:__Hotfix0__ForwardEnumeratorOnDispose',
 'virtual:target_alive','virtual:target_root_tile','virtual:enum_current','virtual:enum_move','virtual:enum_dispose','delegate:code','delegate:target','delegate:methodinfo'];
names.push(...missing.map(name=>'missing:'+name));
const missingOnce=['buff_owner','buff_source','controller_context','buff_uid','forward_move_next','list_get_current','forward_dispose','list_forward_dispose'];
names.push(...missingOnce.map(name=>'missing_once:'+name+':2'));
function fault(name){
 if(name.startsWith('missing:'))return {omitHooks:[name.slice(8)]};
 if(name.startsWith('missing_once:')){const[,target,occurrence]=name.split(':'),omitHooks=[];let count=0;
  return {omitHooks,beforeCall({label}){if(label===target&&++count===Number(occurrence))omitHooks.push(target);},
   afterCall({label}){if(label===target&&count===Number(occurrence)){const at=omitHooks.indexOf(target);if(at>=0)omitHooks.splice(at,1);}}};}
 const nil=nilFaults.find(v=>v.name===name);
 if(nil)return {hotfix:{key:nil.key,field:nil.field}};
 if(name.startsWith('nil:DoubleBufferedList:'))return {hotfix:{key:'DoubleBufferedList',field:name.split(':')[2]}};
 let changed=false;
 return {
  beforeCall({label,f}){
   if(changed)return;
   const targetSlot=name==='virtual:target_alive'?40:name==='virtual:target_root_tile'?52:null;
   if(targetSlot!==null&&label==='buff_run_actions_core'){
    f.write(f.enemyClass.add(0x140+targetSlot*16),f.ptr(0xdead000));changed=true;
   }
  },
  afterBody({label,result,f}){
   if(changed||label!=='list_get_enumerator')return;
   const slots={'virtual:enum_current':4,'virtual:enum_move':6,'virtual:enum_dispose':5};
   if(name in slots){f.write(f.totalClasses.ForwardEnumerator.add(0x140+slots[name]*16),f.ptr(0xdead000));changed=true;}
   if(name.startsWith('delegate:')){
    const p=result.add(0x20).readPointer(),kind=name.split(':')[1];
    f.write(p.add(kind==='code'?0x18:kind==='target'?0x40:0x28),kind==='target'?f.controller:kind==='methodinfo'?f.ptr(0):f.ptr(0xdead000));changed=true;
   }
  }
 };
}
function caseFor(name){return name==='control:pure'||name.endsWith(':__Hotfix0_OnBlockDamage')?'pure':'mixed';}
function report(name){const result=run(caseFor(name),{owned:true,...(name.startsWith('control')?{}:fault(name))});
 result.closureFault=name;result.scope=name.startsWith('control')?result.scope:'Adversarial owned observation/field mutation against independently reachable control; alternate code is not simulated.';return result;}
module.exports={names,report,caseFor};
if(require.main===module)process.stdout.write(JSON.stringify(report(process.argv[2]??'control')));
