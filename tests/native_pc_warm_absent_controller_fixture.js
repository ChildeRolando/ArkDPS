'use strict';
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const file=path.join(__dirname,'native_pc_captured_publication_fixture.js');
let source=fs.readFileSync(file,'utf8').replace('nativeCaptureModeEpoch=0;','const nativeCaptureModeHistory=new Map([[0,"all"]]);nativeCaptureModeEpoch=0;');
const body=String.raw`
nativeCaptureMetadata={...nativeCaptureMetadata,clock:ptr(0xb000)};
const cases=[];let previousWhen,previousRecord;
for(const test of [{name:'absent',allow:true},{name:'non_null_changed',value:0x9999n},{name:'null_to_present',end:0x1000n},
 {name:'parent_null',parentNull:true},{name:'statics_null',staticsNull:true},{name:'parent_changed',parentChanged:true},
 {name:'statics_changed',staticsChanged:true},{name:'singleton_unreadable',missing:true},
 {name:'clock_missing',missingClock:true},{name:'clock_changed',clock:true},{name:'stale_when',stale:true},
 {name:'missing_role',missingRole:true},{name:'wrong_metadata',wrongMetadata:true},{name:'wrong_path',wrongPath:true},
 {name:'unsealed_graph',unsealed:true},{name:'unknown_mode',mode:true},
 {name:'state0_roster_bad',present:true,state:0,memberBad:true,allow:true},
 {name:'state1_roster_bad',present:true,state:1,memberBad:true,allow:true},
 {name:'active2_roster_bad',present:true,state:2,memberBad:true},
 {name:'state1_crossed',present:true,state:1,endState:2,memberBad:true},
 {name:'state1_class_changed',present:true,state:1,badClass:true,memberBad:true},
 {name:'state1_class_missing',present:true,state:1,missingClass:true,memberBad:true},
 {name:'state1_state_missing',present:true,state:1,missingState:true,memberBad:true},
 {name:'present_combat',present:true}]){
 const r=checkRecordView(autoRecord());
 for(const s of r.segments){if(s.role==='scope.singleton.before'||s.role==='scope.singleton.after'){
  if(BigInt(s.address)===0x12000n)new DataView(s.bytes).setBigUint64(0,test.present?0x1000n:test.value??(s.role==='scope.singleton.after'?test.end??0n:0n),true);
  if(test.parentNull&&BigInt(s.address)===0x10058n)new DataView(s.bytes).setBigUint64(0,0n,true);
  if(test.staticsNull&&BigInt(s.address)===0x110b8n)new DataView(s.bytes).setBigUint64(0,0n,true);
  if(test.parentChanged&&s.role==='scope.singleton.after'&&BigInt(s.address)===0x10058n)new DataView(s.bytes).setBigUint64(0,0x9999n,true);
  if(test.staticsChanged&&s.role==='scope.singleton.after'&&BigInt(s.address)===0x110b8n)new DataView(s.bytes).setBigUint64(0,0x9999n,true);
 }if(test.clock&&s.role==='scope.clock_close')new DataView(s.bytes).setUint32(0,11,true);
 if(test.state!==undefined&&s.role==='scope.controller.state.open')new DataView(s.bytes).setInt32(0,test.state,true);
 if(test.state!==undefined&&s.role==='scope.controller.state.close')new DataView(s.bytes).setInt32(0,test.endState??test.state,true);
 if(test.badClass&&s.role==='scope.controller.class.close')new DataView(s.bytes).setBigUint64(0,0x9999n,true);
 }
 if(test.missing)r.segments=r.segments.filter(s=>!(s.role==='scope.singleton.after'&&BigInt(s.address)===0x12000n));
 if(test.missingClock)r.segments=r.segments.filter(s=>s.role!=='scope.clock_close');
 if(test.missingClass)r.segments=r.segments.filter(s=>s.role!=='scope.controller.class.close');
 if(test.missingState)r.segments=r.segments.filter(s=>s.role!=='scope.controller.state.close');
 if(test.mode)r.facts.mode_epoch=99;
 const originalGraph=nativeCaptureScopes.get(2),originalMetadata=nativeCaptureMetadata;
 if(test.memberBad){
  // A failed, independently declared roster integer comparison. It is not an
  // activity witness; the real sealed graph retains every root/class/state role.
  const extras=['open','close'].map((side,index)=>({field_id:310+index,phase:'checkpoint',role:'scope.test_member.'+side,root:'absolute',root_index:0,absolute_address:'0x17000',pointer_offsets:[],offset:0,bytes:4,kind:'bytes',required:true,guard_id:99,guard_side:index?'after':'before',expected:9}));
  for(const field of extras){const bytes=new ArrayBuffer(4);new DataView(bytes).setInt32(0,10,true);r.segments.push({field_id:field.field_id,role:field.role,checkpoint:0,address:'0x17000',bytes,status:'ok',guard_id:99});}
  nativeCaptureScopes.set(2,sealNativeScopeGraph({...originalGraph,fields:[...originalGraph.fields,...extras]}));
 }
 if(test.missingRole||test.wrongPath||test.unsealed){const fields=originalGraph.fields.filter(f=>!test.missingRole||f.role!=='scope.singleton.after').map(f=>test.wrongPath&&f.role.startsWith('scope.singleton.')?{...f,pointer_offsets:[0x58]}:f);const replacement={...originalGraph,fields};nativeCaptureScopes.set(2,test.unsealed?replacement:sealNativeScopeGraph(replacement));}
 if(test.wrongMetadata)nativeCaptureMetadata={...nativeCaptureMetadata,classes:{...nativeCaptureMetadata.classes,BattleController:'0x9999'}};
 __arkdpsReplayBegin(r);const when={frame:test.stale?11:10,game_time:5};let value,error=null;
 try{value=capturedNativeScopePoint(when);}catch(e){error=e;}
 const allowed=omitNativeInactiveEvent(when);if(test.allow){previousWhen=when;previousRecord=r;}
 if(omitNativeInactiveEvent({...when,controller_absent:true,status:'inactive'}))throw Error('forged caller absence');
 const summary=__arkdpsReplayEnd();nativeCaptureScopes.set(2,originalGraph);nativeCaptureMetadata=originalMetadata;
 if(allowed!==!!test.allow)throw Error('warm absence '+test.name+' allowed='+allowed+' '+error);
 if(test.allow&&(value!==null||!summary.complete))throw Error('absence must be complete null scope');
 if(test.present&&!test.state&&!test.memberBad&&value?.phase!==4)throw Error('present combat scope lost');
 if(test.missing||test.missingClock||test.missingClass||test.missingState){if(summary.complete||!summary.structural_gaps.length)throw Error('real missing field swallowed');}
 if(omitNativeInactiveEvent(when))throw Error('absence survived replay end');
 cases.push({case:test.name,allowed,threw:!!error,complete:summary.complete});
}
__arkdpsReplayBegin(previousRecord);if(omitNativeInactiveEvent(previousWhen))throw Error('old when reused in new lease');__arkdpsReplayEnd();
globalThis.warmAbsentResults=cases;
`;
source+='\nvm.runInContext('+JSON.stringify(body)+',context);assert.equal(live,0);console.log("PASS_WARM_ABSENT_CONTROLLER",JSON.stringify(context.warmAbsentResults));';
const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(__dirname);m._compile(source,file);
