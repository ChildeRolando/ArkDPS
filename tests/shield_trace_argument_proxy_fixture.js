'use strict';
// ABI boundary only: real Bridge argument proxy and production trace functions.
// Pointer values and unavailable body fields are inert owned stand-ins. This
// does not validate game callbacks, money or a complete native shield chain.
const fs=require('node:fs'),vm=require('node:vm');
const runtime=require('./legacy_probe_inputs').archivedProbe('event_probe_runtime.js');
const bridge=fs.readFileSync('native_pc/native_event_runtime/bridge.js','utf8');
const proxy=bridge.slice(bridge.indexOf('const __deferredArgument='),bridge.indexOf('const Memory='));
const gap=bridge.slice(bridge.indexOf('function __arkdpsMarkReplayStructural('),bridge.indexOf('function __arkdpsNativeStructuralStatus('));
const trace=runtime.slice(runtime.indexOf('const ATOMIC_SHIELD_TRACE_HOTFIX='),runtime.indexOf('function atomicShieldTraceLeave('));
if(!proxy||!gap||!trace)throw Error('Missing production argument/trace source');

function run(available,mask,unsafe=false){
 const c=vm.createContext({});
 vm.runInContext(`
 class NativePointer{
  constructor(value){this.value=BigInt(value);}
  add(offset){return new NativePointer(this.value+BigInt(offset));}
  isNull(){return this.value===0n;}
  toString(){return '0x'+this.value.toString(16);}
  toInt32(){return Number(BigInt.asIntN(32,this.value));}
 }
 const gaps=[],faults=[],__arkdpsReplay={structural:gaps,structuralFailed:false,role:null,checkpoint:0,fieldId:0};
 function __nativeMarkReplayStructural(...args){faults.push(args);}
 const atomicShieldTotal=true,atomicDiagnostics=true,atomicShieldTraceSourceAvailable=${JSON.stringify(available)};
 const state={edges:[],aliases:new Map(),invocations:new Map(),cost:0,directInvocation:0,
  truncated:false,unavailable:false,positive:false,nodeClasses:null,modeMask:0,closeMask:0};
 const activeApplyScopes=new Map([[1,[{shieldTraceRoot:state,atomicFrameId:7}]]]);
 const atomicShieldTotalMethods={classes:{}},atomicShieldTotalClassIndices=new Map();
 const probeAdapter={captureTraceRead(){return {available:false,value:null};}};
 function __arkdpsReplayActive(){return true;}
 function __arkdpsReplayRecord(){return {invocation_id:'1',parent_invocation_id:'0'};}
 `+gap+proxy,c);
 let body=trace;
 if(unsafe){
  const guarded="role==='block'&&i===2&&!atomicShieldTraceSourceAvailable?null:args[i]";
  if(body.split(guarded).length!==2)throw Error('Missing unique production slot guard');
  body=body.replace(guarded,'args[i]');
 }
 vm.runInContext(body,c);
 vm.runInContext(`
 const bytes=new ArrayBuffer(32),view=new DataView(bytes);
 for(const [i,value]of [0x1000n,0x2000n,3n,0x3000n].entries())view.setBigUint64(i*8,value,true);
 const args=__arkdpsArguments(bytes,${mask});
 const call={threadId:1,atomicFrameId:7};
 atomicShieldTraceEnter(call,args,'block');
 globalThis.result={gaps:[...gaps],structural_failed:__arkdpsReplay.structuralFailed,
  native_faults:faults,returned:true,unavailable:state.unavailable,
  stored_args:call.shieldTraceArgs?.map(p=>p===null?null:p.toString())??null,
  edges:state.edges};
 `,c);
 return JSON.parse(JSON.stringify(c.result));
}
const result={legacy:run(false,11),current:run(true,15),unsafe_counterfactual:run(false,11,true)};
process.stdout.write(JSON.stringify(result));
