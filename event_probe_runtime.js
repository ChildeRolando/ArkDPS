// Shared ArkDPS event runtime; platform adapters own metadata, ABI and binding.
// A DataView bigint is a valid pointer value in QuickJS but not in every
// embedded engine: Frida 17's ptr() rejects bigint with 'expected a pointer'.
// Normalize at each read so both hosts accept the same raw word. The decimal
// string keeps the exact 64-bit value and needs no float rounding.
const il=Process.getModuleByName(probeAdapter.moduleName);
const characterDataOffset=probeAdapter.characterDataOffset??0x538;
const enemyTileOffset=probeAdapter.enemyTileOffset??0x360;
const traceHpContext=globalThis.arkdpsTraceHpContext===true;
const traceNestedParent=globalThis.arkdpsTraceNestedParent===true;
// Independent opt-ins: v7 shadow evidence and the controlled v8 HP path.
// Main-path HP uses canonical root receipts, never the diagnostic journal.
const atomicHpMain=globalThis.arkdpsAtomicHpMain===true;
const atomicNominalResult=atomicHpMain&&globalThis.arkdpsAtomicNominalResult===true;
const atomicShieldTotal=atomicNominalResult&&globalThis.arkdpsAtomicShieldTotal===true;
// The PC worker can prove the source of a v5 hit independently of the v6
// shield graph. Keep the existing protocol and the old shadow-only modes.
const atomicHpCore=atomicNominalResult&&!atomicShieldTotal&&globalThis.arkdpsNativeAsyncCapture===true&&
 probeAdapter.moduleName==='GameAssembly.dll'&&Process.platform==='windows'&&Process.arch==='x64';
const atomicHitEvidence=atomicHpCore&&globalThis.arkdpsAtomicHitEvidence===true;
const atomicCommitVersion=atomicHitEvidence?8:atomicShieldTotal?6:atomicNominalResult?5:4;
// Diagnostic reads and detached witnesses have an independent private-build opt-in.
const atomicDiagnostics=atomicShieldTotal&&globalThis.arkdpsAtomicDiagnostics===true;
// Version1 is the paired observer/extra-argument mechanical capability.
// An older DLL retains its exact mask11 plan and never exposes args[2].
let atomicShieldTraceSourceAvailable=false;
if(atomicDiagnostics)try{atomicShieldTraceSourceAvailable=probeAdapter.diagnosticObserverAvailable?.()===true;}catch(_){}
let atomicShieldLeafByteArrayAvailable=false;
if(atomicShieldTotal)try{atomicShieldLeafByteArrayAvailable=probeAdapter.projectionLeafByteArrayAvailable?.()===true;}catch(_){}
let atomicShieldSupportLocalAvailable=false;
if(atomicShieldTotal)try{atomicShieldSupportLocalAvailable=probeAdapter.supportLocalScopeAvailable?.()===true;}catch(_){}
const atomicLedgerWire=globalThis.arkdpsAtomicLedgerWire===true||atomicHpMain;
// @research-hp:configuration
// Product HP telemetry is snapshot-based; these are fixed capability facts.
const coalesceEnemyHp=false;
const collectEnemyHpChanges=false;
const observeSourceCharacterUid=globalThis.arkdpsSourceCharacterUid!==false;
function api(n,r,a){
 const native=new NativeFunction(il.getExportByName(n),r,a);
 if(n==='il2cpp_class_is_assignable_from'&&typeof __arkdpsCapturedAssignable==='function')
  return function(base,klass){return __arkdpsReplayActive()?__arkdpsCapturedAssignable(base,klass):native(base,klass);};
 return native;
}
function captureRead(role,read){return typeof probeAdapter.captureRead==='function'?probeAdapter.captureRead(role,read):read();}
function immutableClassParent(klass){
 if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()&&typeof probeAdapter.captureImmutableMetadata==='function'){
  const bytes=probeAdapter.captureImmutableMetadata(klass.add(0x58),8);
  if(bytes===null||bytes.byteLength!==8)throw new Error('immutable class parent unavailable');
  return ptr((new DataView(bytes).getBigUint64(0,true)).toString());
 }
 return klass.add(0x58).readPointer();
}
const immutableClassLineages=new Map();
function immutableClassLineage(klass,check=null){
 if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()&&typeof probeAdapter.captureClassLineage==='function')
  return probeAdapter.captureClassLineage(klass);
 const key=klass.toString();
 if(immutableClassLineages.has(key))return immutableClassLineages.get(key);
 const lineage=[],seen=new Set();
 for(let current=klass;!current.isNull();current=immutableClassParent(current)){
  if(check)check(8);
  const address=current.toString();
  if(seen.has(address))throw new Error('class lineage cycle');
  // This is a work budget, never evidence that a class is unrelated.
  if(lineage.length>=4096)throw new Error('class lineage metadata budget');
  seen.add(address);lineage.push(current);
 }
 const complete=Object.freeze(lineage);
 if(immutableClassLineages.size<4096)immutableClassLineages.set(key,complete);
 return complete;
}
function captureInvocationRead(scope,read){return typeof probeAdapter.captureInvocationRead==='function'?probeAdapter.captureInvocationRead(scope,read):read();}
function captureClockFrame(){return captureRead('clock_close',()=>clock.readU32());}
function captureClockFixed(){return captureRead('clock_close',()=>clock.add(4).readS64());}
function registerProbeHook(address,callbacks){
 if(typeof probeAdapter.prepareCaptureHook==='function')probeAdapter.prepareCaptureHook(address,callbacks);
 return attachEventHook(address,callbacks);
}
const immutableClassNames=new Map(),immutableClassNamespaces=new Map();
function className(k){
 const key=k.toString();if(immutableClassNames.has(key))return immutableClassNames.get(key);
 const name=k.add(0x10).readPointer().readCString();immutableClassNames.set(key,name);return name;
}
function classNamespace(k){
 const key=k.toString();if(immutableClassNamespaces.has(key))return immutableClassNamespaces.get(key);
 const value=k.add(0x18).readPointer().readCString();immutableClassNamespaces.set(key,value);return value;
}
function fieldOffsets(k,names){
 const seen=classFieldOffsets(k);
 const out={};for(const name of names){if(!(name in seen))throw new Error('missing field '+className(k)+'.'+name);out[name]=seen[name];}
 return out;
}
function expectFields(k,expected){
 const seen=classFieldOffsets(k);
 for(const [name,offset] of Object.entries(expected))if(seen[name]!==offset)throw new Error('unsupported layout '+className(k)+'.'+name);
}
const domain=api('il2cpp_domain_get','pointer',[])();
if(domain.isNull())throw new Error('IL2CPP domain is not initialized');
const thread=api('il2cpp_thread_attach','pointer',['pointer'])(domain);
if(thread.isNull())throw new Error('IL2CPP thread could not attach');
const cfg={methods:[]};let clock;let skillF=null;
let probeHooksReady=false;
let enemyEntryConfig=null,enemyPhaseMethods=null,enemyStateMethods=null,enemyAttributesReady=false;
let mitigationMethods=null;
let terminalMethods=null;
let autoChessRoundResetMethod=null;
let sourceCharacterClasses=null,settlementCharacterClass=null;
let skillCastStateMethods=null,skillCastStateReady=false;
let characterLifecycleMethods=null,characterLifecycleBornReady=false,characterLifecycleFinishedReady=false;
let atomicShieldCopyMethod=null,atomicShieldCopyClass=null;
let atomicShieldTotalMethods=null,atomicShieldTotalReady=false;
let atomicShieldChainReady=false;
let atomicShieldChainReason=null;
let atomicShieldTraceObserverReady=false;
const atomicShieldTracePatterns=new Set();
const atomicShieldTraceQuota={zero:0,failure:0,positive:0};
const atomicShieldTraceDrafts=new WeakMap();
let atomicShieldTraceRootDropped=0,atomicShieldTraceBudgetNoted=false;
let atomicShieldTraceUnadmitted=null;
let atomicSourceEndpointSamples=0,atomicSourceEndpointDropped=0;
let atomicSourceReferenceClasses=null;
function atomicSourceReferenceEnabled(){return atomicHpCore||atomicShieldTotal&&probeAdapter.moduleName==='GameAssembly.dll'&&Process.platform==='windows'&&Process.arch==='x64';}
function atomicReadSourceReference(modifier,includeHit=false){
 const unavailable={status:'unavailable',reason:'source_evidence_unavailable',check:'unconfigured',candidate:null,cached:null,fresh:null,nativePresent:null};
 if(!atomicSourceReferenceEnabled())return null;
 if(!atomicSourceReferenceClasses)return unavailable;
 const pair=atomicHpCore&&!traceHpContext&&typeof __arkdpsOwnedSourceReference==='function'
  ?__arkdpsOwnedSourceReference(modifier,atomicSourceReferenceClasses.Modifier,includeHit):null;
 if(pair)return __arkdpsReplayPoint('total.source_reference',()=>{
  if(!immutableClassLineage(pair.klass).some(item=>item.equals(atomicSourceReferenceClasses.Entity)))return {...unavailable,check:'lineage_unavailable'};
  const value={status:'valid',reason:null,check:'valid',candidate:pair.candidate,cached:pair.cached,fresh:pair.fresh,
          nativePresent:true,nativeObject:pair.nativeObject,klass:pair.klass};
  if(includeHit)value.hitAccumulator=pair.hitAccumulator;
  return value;
 });
 const gate=probeAdapter.captureAuthorityRead?.('total.source_getter',()=>atomicSourceReferenceClasses.Modifier.add(0xb8).readPointer().add(0xe8).readPointer().isNull());
 if(!gate?.available)return {...unavailable,check:'getter_unavailable'};
 if(gate.value!==true)return {...unavailable,check:'getter_replaced'};
 const held=probeAdapter.captureAuthorityRead?.('total.source_reference',()=>{
  const candidate=modifier.readPointer(),cached=modifier.add(8).readU32();
  if(candidate.isNull())return {status:'invalid',reason:'source_null',check:'source_null',candidate,cached,fresh:null,nativePresent:null};
  const klass=candidate.readPointer();
  if(klass.isNull()||!immutableClassLineage(klass).some(item=>item.equals(atomicSourceReferenceClasses.Entity)))return {...unavailable,check:'lineage_unavailable'};
  const fresh=candidate.add(0x18).readU32(),nativeObject=candidate.add(0x10).readPointer(),nativePresent=!nativeObject.isNull();
  const reason=cached!==fresh||fresh===0?'source_cached_uid':!nativePresent?'source_unity_invalid':null;
  return {status:reason?'invalid':'valid',reason,check:reason??'valid',candidate,cached,fresh,nativePresent,nativeObject,klass};
 });return held?.available?held.value:{...unavailable,check:'reference_unavailable'};
}
function atomicUseSourceReference(call,modifier){
 const reference=atomicReadSourceReference(modifier,atomicHitEvidence&&
  (call.name==='Entity.ApplyModifier'||call.name==='Unit.OnTakeDamage'));
 if(!reference)return false;
 call.atomicSourceReference=reference;call.sourceReferenceUnknown=reference.status!=='valid';
 call.nativeModifierSource=reference.candidate;call.nativeSourceInstanceUid=reference.status==='valid'?reference.fresh:null;
 call.nativeSourceNull=reference.status==='invalid';
 if(reference.reason==='source_null'&&modifier.add(0x68).readS32()===5)call.sourceReferenceUnknown=false;
 if(call.sourceReferenceUnknown){call.source=null;call.sourceCharacterUid=undefined;call.sourceReadFailed=false;}
 else if(reference.status==='valid'){call.source=entityId(reference.candidate);call.sourceCharacterUid=sourceCharacterUid(reference.candidate,call.source);}
 else{call.source=null;call.sourceCharacterUid=undefined;}
 return true;
}
// An Apply may see the original source again on return after a transient
// contradiction. Compare only snapshots owned by this exact Modifier& call.
// Never dereference an escaped callback argument from the parent.
function atomicCheckHpSource(owner,reference){
 const opening=owner.atomicSourceReference;
 if(opening?.status!=='valid')return;
 if(reference?.status!=='valid'||reference.fresh!==opening.fresh||
    reference.cached!==opening.cached||!opening.candidate.equals(reference.candidate)||
    !opening.nativeObject.equals(reference.nativeObject)||!opening.klass.equals(reference.klass))
  owner.atomicSourceConflict=true;
}
function atomicBindHpSource(call,owner){
 if(!owner||!atomicSourceReferenceEnabled())return;
 call.atomicSourceOwner=owner;
 atomicCheckHpSource(owner,call.atomicSourceReference);
 if(owner.atomicSourceReference?.status==='valid'&&
    (owner.source!==call.source||owner.sourceCharacterUid!==call.sourceCharacterUid))
  owner.atomicSourceConflict=true;
 if(owner.atomicSourceConflict||owner.sourceReferenceUnknown)call.source=null;
}
function atomicCloseHpSource(call){
 const owner=call.tracksModifier?call:call.atomicSourceOwner;
 if(!owner||owner.atomicSourceReference?.status!=='valid')return;
 try{
  const hitEdge=atomicHitEvidence&&(call.name==='Entity.ApplyModifier'||call.name==='Unit.OnTakeDamage');
  const closing=atomicReadSourceReference(call.mod,hitEdge);
  if(hitEdge)call.hitAccumulatorClose=closing?.hitAccumulator;
  atomicCheckHpSource(owner,closing);
  // OnTakeDamage owns only the reference on leave. Apply and output
  // also own the entity ID and roster UID, distinct from the instance UID.
  if(!owner.atomicSourceConflict&&!call.name.endsWith('.OnTakeDamage')&&
     (entityId(closing.candidate)!==owner.source||
      sourceCharacterUid(closing.candidate,owner.source)!==owner.sourceCharacterUid))
   owner.atomicSourceConflict=true;
 }
 catch(e){owner.atomicSourceConflict=true;}
}
function atomicSourceEndpoint(call,end){
 if(!atomicDiagnostics||!atomicSourceReferenceEnabled()||!call.sourceReferenceUnknown)return;
 if(atomicSourceEndpointSamples>=32){atomicSourceEndpointDropped++;return;}
 try{
  const closing=atomicReadSourceReference(call.mod),target=call.target;
  const uid=target&&!target.isNull()?damageTargetUid(target):null,id=targetKey(target),current=targetHp(target);
  const verified=uid!==null&&uid===call.sourceEndpointUid&&id===call.sourceEndpointId&&sameMitigationTime(call.when,end);
  const opening=call.atomicSourceReference,row={kind:'source_identity_hp_endpoints',diagnostic_version:1,hook:'Entity.ApplyModifier',point:'leave',
   frame:end.frame,game_time:end.game_time,source:null,reason:opening?.reason??'source_evidence_unavailable',target:id,target_uid:uid??null,
   hp_before:Number.isFinite(call.hpBefore)?call.hpBefore:null,hp_current:Number.isFinite(current)?current:null,
   observed_hp_drop:verified&&Number.isFinite(call.hpBefore)&&Number.isFinite(current)?call.hpBefore-current:null,hp_identity_verified:verified,
   entry_cached_uid:opening?.cached??null,entry_fresh_uid:opening?.fresh??null,entry_native_present:opening?.nativePresent??null,
   return_cached_uid:closing?.cached??null,return_fresh_uid:closing?.fresh??null,return_native_present:closing?.nativePresent??null,
   entry_source_check:opening?.check??'unconfigured',return_source_check:closing?.check??'unconfigured'};
  if(recordHpContext(row,false)){
   atomicSourceEndpointSamples++;
   if(atomicShieldTraceUnadmitted?.pattern==='source_identity_hp_endpoints:'+row.reason)atomicShieldTraceUnadmitted=null;
  }else{
   atomicSourceEndpointDropped++;
   const owned=ownProbeValue(row);
   if(owned.bytes<=256*1024)atomicShieldTraceUnadmitted={pattern:'source_identity_hp_endpoints:'+row.reason,value:Object.freeze({version:1,domain:'unadmitted_trace',
    admission:stopped||fatal?'stopped':hpContext.length>=HP_CONTEXT_BUFFER_LIMIT?'count_budget':'byte_budget',sequence,context:owned.value})};
  }
 }catch(_){atomicSourceEndpointDropped++;}
}
const ATOMIC_SHIELD_TRACE_HOTFIX={
 Modifier:{__Hotfix0_get_targetType:0x98,__Hotfix0_get_deltaType:0xa8,__Hotfix0_set_deltaType:0xb0,__Hotfix0_get_isCancelled:0xb8,__Hotfix0_get_isDamage:0xc8,__Hotfix0_get_target:0xf0,__Hotfix0_get_damageType:0x100,__Hotfix0_get_applyWay:0x110,__Hotfix0_set_cancelReason:0x128,__Hotfix0_get_value:0x178,__Hotfix0_set_value:0x180,__Hotfix0_Cancel:0x198,__Hotfix0_CheckIgnoreCancel:0x1a0,__Hotfix0__CheckIgnoreMiss:0x1a8,__Hotfix0_CheckSharedFlag:0x1f8},
 Blackboard:{__Hotfix2_Assign:0x40,__Hotfix1_Assign:0x30,__Hotfix0_GetFpOrDefault:0xf0,__Hotfix0_TryGetFP:0xb0,__Hotfix0__TryGetNumber:0x160,__Hotfix0_GetStringOrDefault:0x108,__Hotfix0_TryGetString:0xc8},
 BlockDamage:{__Hotfix0_Execute:0x18,__Hotfix0__AssignDynamicVar:0x20,__Hotfix0_get_allowedSource:0,__Hotfix0_get_showShieldUI:8,__Hotfix0_get_damageMask:0x10}
};
// Detached, bounded observations only. No trace value is read by settlement,
// component capture, admission or any money writer.
function atomicShieldTraceCurrent(tid){
 const scopes=activeApplyScopes.get(tid)??[];
 for(let i=scopes.length-1;i>=0;i--)if(scopes[i].shieldTraceRoot)return scopes[i].shieldTraceRoot;
 return null;
}
function atomicShieldTraceAlias(state,p){
 if(!p)return null;if(p.isNull())return 0;
 const key=p.toString();let n=state.aliases.get(key);
 if(n!==undefined)return n;
 if(state.aliases.size>=4096){state.truncated=true;return null;}
 state.aliases.set(key,n=state.aliases.size+1);return n;
}
function atomicShieldTraceInvocation(state,key){
 if(typeof key!=='string'||!/^\d{1,20}$/.test(key)||BigInt(key)<=0n||BigInt(key)>0xffffffffffffffffn)return null;
 let n=state.invocations.get(key);if(n!==undefined)return n;
 if(state.invocations.size>=2048){state.truncated=true;return null;}
 state.invocations.set(key,n=state.invocations.size+1);return n;
}
function atomicShieldTraceRead(edge,role,read){
 try{
  const point=typeof probeAdapter.captureTraceRead==='function'?probeAdapter.captureTraceRead(role,read):{available:true,value:read()};
  if(!point.available){edge.capture='unavailable';return null;}return point.value;
 }catch(_){edge.capture='unavailable';return null;}
}
function atomicShieldTraceBlackboard(edge,bb,prefix,predicateKey){
 if(!bb||bb.isNull())return;
 const count=atomicShieldTraceRead(edge,prefix+'.count',()=>bb.add(0x18).readS32());
 if(count===null||count<0||count>128){edge.capture='unavailable';return;}
 const values=atomicShieldTraceRead(edge,prefix+'.entries',()=>{
  const array=bb.add(0x10).readPointer(),out={dynamic_value:null,fixed_value:null,...(predicateKey!==undefined?{predicate_value:null}:{})},seen=new Set();
  for(let i=0;i<count;i++){
   const slot=array.add(0x20+i*24),key=str(slot.readPointer());
   const names=[...(key==='dynamic'?['dynamic_value']:key==='value'?['fixed_value']:[]),...(predicateKey!==undefined&&key===predicateKey?['predicate_value']:[])];
   for(const name of names){
   // These are actual numeric slots, not a reconstruction of GetFpOrDefault.
   // A string-valued/duplicate slot remains unavailable rather than guessed.
   if(seen.has(name)||!slot.add(0x10).readPointer().isNull()){edge.capture='unavailable';out[name]=null;continue;}
    seen.add(name);const value=slot.add(8).readFloat();if(Number.isFinite(value))out[name]=value;else edge.capture='unavailable';
   }
  }return out;
 });if(values)Object.assign(edge.observed,values);
}
function atomicShieldTraceTrim(state,maxCost=256*1024-8192){
 while(state.edges.length>512||state.cost>maxCost){
  const pinned=new Set([state.rootEntryOrder,state.failureOrder,...state.failureWindow??[],...state.focusClosing??[]]);
  let index=state.edges.findIndex((edge,i)=>i<state.edges.length-1&&!pinned.has(edge.order));
  if(index<0){
   // Even pathological large failure windows stay bounded. The original
   // failure and root entry remain; omitted context is explicitly declared.
   if(state.focusClosing?.length){state.focusClosing.shift();continue;}
   if(state.failureWindow?.length){state.failureWindow.shift();continue;}
   index=state.edges.findIndex((edge,i)=>i<state.edges.length-1&&edge.order!==state.rootEntryOrder&&edge.order!==state.failureOrder);
   if(index<0)index=state.edges.length-1;
  }
  const [removed]=state.edges.splice(index,1);state.cost-=JSON.stringify(removed).length*3+3;state.truncated=true;
 }
}
function atomicShieldTraceEdge(call,side,result){
 const state=call.shieldTraceRoot;if(!state||!call.shieldTraceRole)return;
 const edge={order:++state.edgeOrder,invocation:call.shieldTraceInvocation,parent:call.shieldTraceParent,
  frame_id:call.atomicFrameId??call.shieldTraceFrameId??null,role:call.shieldTraceRole,edge:side,
  capture:call.shieldTraceParentKnown?'complete':'unavailable',observed:{}};
 const o=edge.observed,a=call.shieldTraceArgs,role=call.shieldTraceRole,d=call.totalDescriptor;
 const alias=(key,p)=>{o[key]=atomicShieldTraceAlias(state,p);};
 const classIndex=klass=>{const i=atomicShieldTotalClassIndices.get(klass.toString());return Number.isInteger(i)&&i>=0&&i<65536?i:null;};
 const rva=address=>{const value=BigInt(address.toString())-BigInt(il.base.toString()),size=BigInt(il.size??0x100000000);return value>=0n&&value<size&&value<=0xffffffffn?Number(value):null;};
 const clockPoint=atomicShieldTraceRead(edge,'clock_close',()=>({clock_frame:clock.readU32(),fixed_time_bits:String(fixedBits(clock.add(4).readS64()))}));
 if(clockPoint)Object.assign(o,clockPoint);
 const m=role==='block'?a[3]?.add(0x20):role==='assign'?a[2]:role==='action_util'?a[3]?.add(0x20):
  role==='action_dispatch'?a[4]?.add(0x20):['apply','buff','unit','entity','sp','buff_container','block_damage_observer','block_container','block_buff','context_modifier','animator'].includes(role)?a[1]:
  role==='mode_pre'||role==='mode_finalize'?a[2]:role==='cancel'?a[0]:null;
 if(m){
  alias('modifier',m);
  const v=atomicShieldTraceRead(edge,'trace.modifier',()=>({source:atomicShieldTraceAlias(state,m.readPointer()),
   target:atomicShieldTraceAlias(state,m.add(0x10).readPointer()),cached_source_uid:m.add(8).readU32(),cached_target_uid:m.add(0x18).readU32(),
   value_bits:String(fixedBits(m.add(0x30).readS64())),extra_bits:String(fixedBits(m.add(0x50).readS64())),
   ignore_for_sp:m.add(0x38).readU8(),flags:m.add(0x3c).readU32(),ignore_miss:m.add(0x40).readU32(),ignore_cancel:m.add(0x44).readU32(),
   target_type:m.add(0x60).readS32(),delta_type:m.add(0x64).readS32(),type:m.add(0x68).readS32(),apply_way:m.add(0x6c).readU32(),cancel:m.add(0x70).readS32()}));
  if(v)Object.assign(o,['apply','buff','block','assign','block_damage_observer','block_container','block_buff','context_modifier'].includes(role)?v:
   {value_bits:v.value_bits,extra_bits:v.extra_bits,cancel:v.cancel,delta_type:v.delta_type});
  if(['apply','buff','block','assign','block_damage_observer','block_container','block_buff','context_modifier'].includes(role)){
   o.source_uid=atomicShieldTraceRead(edge,'trace.source_uid',()=>m.readPointer().add(0x18).readU32());
   o.target_uid=atomicShieldTraceRead(edge,'trace.target_uid',()=>m.add(0x10).readPointer().add(0x18).readU32());
   for(const [key,offset]of [['source',0],['target',0x10]]){
    o[key+'_class_index']=atomicShieldTraceRead(edge,'trace.'+key+'_class',()=>classIndex(m.add(offset).readPointer().readPointer()));
    o[key+'_id']=atomicShieldTraceRead(edge,'trace.'+key+'_id',()=>str(m.add(offset).readPointer().add(0x148).readPointer()));
   }
   o.source_character_uid=atomicShieldTraceRead(edge,'trace.source_character_uid',()=>m.readPointer().add(characterDataOffset).readPointer().add(0x6c).readU32());
  }
 }
 if(d?.support){
  o.execute_rva=rva(d.address);
  if(side==='leave'&&result!==undefined){
   if(role==='buff_uid')o.return_u32=result.toInt32()>>>0;
   if(d.maskOffset!==undefined)o.return_bits=String(BigInt.asIntN(64,BigInt(result.toString())));
  }
  if(d.genericGate!==undefined){
   const key='DoubleBufferedList.__Hotfix0_'+d.method;
   const present=atomicShieldTraceRead(edge,'trace.generic_nil',()=>!a[d.methodInfoArg].add(0x20).readPointer().add(0xc0).readPointer().readPointer().add(0xb8).readPointer().add(d.genericGate).readPointer().isNull());
   o.hotfixes={[key]:present};
  }
  if(Object.keys(d.hotfix).length){
   const values=atomicShieldTraceRead(edge,'trace.support_hotfix',()=>{
    const blob=d.klass.add(0xb8).readPointer(),out={};for(const[key,offset]of Object.entries(d.hotfix))out[d.key+'.'+key]=!blob.add(offset).readPointer().isNull();return out;
   });o.hotfixes=values??Object.fromEntries(Object.keys(d.hotfix).map(key=>[d.key+'.'+key,null]));
  }
  if(d.receiverArg!==undefined){
   alias('receiver',a[d.receiverArg]);o.receiver_class_index=atomicShieldTraceRead(edge,'trace.support_receiver',()=>classIndex(a[d.receiverArg].readPointer()));
  }
  if(d.key==='Buff'&&d.receiverArg!==undefined){
   alias('buff',a[d.receiverArg]);o.buff_key=atomicShieldTraceRead(edge,'trace.buff_key',()=>str(a[d.receiverArg].add(0x208).readPointer()));
   o.buff_uid=atomicShieldTraceRead(edge,'trace.buff_uid',()=>a[d.receiverArg].add(0x218).readU32());
  }
  if(d.eventArg!==undefined)o.event_code=a[d.eventArg].toInt32();
  if(d.guardArg!==undefined){const context=atomicShieldTraceRead(edge,'trace.context',()=>a[d.guardArg].readPointer());if(context)alias('context',context);}
  if(role==='context_snapshot')alias('context',a[d.receiverArg]);
  if(d.snapshotOutArg!==undefined||d.snapshotArg!==undefined){
   const snapshot=a[d.snapshotOutArg??d.snapshotArg];alias('snapshot',snapshot);
   if(side==='leave'||d.snapshotOutArg===undefined){
    const output=atomicShieldTraceRead(edge,'trace.chain_snapshot',()=>({buff:atomicShieldTraceAlias(state,snapshot.add(0x10).readPointer()),
     modifier:atomicShieldTraceAlias(state,snapshot.add(0x20)),value_bits:String(fixedBits(snapshot.add(0x50).readS64())),extra_bits:String(fixedBits(snapshot.add(0x70).readS64()))}));
    if(output)Object.assign(o,output);
   }
  }
  if(role==='unknown_action_execute'){
   const node=a[d.receiverArg],fields=atomicShieldTraceRead(edge,'trace.action_fields',()=>({action_data:atomicShieldTraceAlias(state,node.add(0x10).readPointer()),
    action_buff_owner:node.add(0x18).readS32(),action_use_special_source:node.add(0x1c).readU8(),action_special_source:node.add(0x20).readS32(),action_flags:node.add(0x24).readU32()}));
   if(fields)Object.assign(o,fields);
  }
  if(d.slot!==undefined)o.virtual_rva=atomicShieldTraceRead(edge,'trace.virtual',()=>rva(a[d.receiverArg].readPointer().add(0x140+d.slot*16).readPointer()));
 }
 if(['apply','buff','unit','entity','sp','buff_container','block_damage_observer','getter','container_getter','animator','mode_pre','mode_finalize'].includes(role))alias('receiver',a[0]);
 if(['block','assign','action_util','action_dispatch'].includes(role)){
  const bb=role==='action_util'?a[2]:role==='action_dispatch'?a[2]:a[1];alias('blackboard',bb);
 }
 if(role==='block'||role==='action_dispatch'){
  const node=role==='block'?a[0]:a[1],snapshot=role==='block'?a[3]:a[4];alias('node',node);alias('snapshot',snapshot);
  const v=atomicShieldTraceRead(edge,'trace.node',()=>{
   const klass=node.readPointer(),index=atomicShieldTotalClassIndices.get(klass.toString()),value={node_class_index:Number.isInteger(index)&&index>=0&&index<65536?index:null};
   if(role==='block')for(const [key,offset,kind]of [['mode_dynamic',0x18,'b'],['mode_negative',0x19,'b'],['mode_fixed',0x1a,'b'],['filter_damage',0x10,'b'],['damage_mask',0x14,'u'],['show_number',0x1b,'b'],['use_source',0x28,'b'],['action_target_type',0x2c,'i'],['filter_apply',0x30,'b'],['apply_filter',0x34,'u']])
    value[key]=kind==='b'?node.add(offset).readU8():kind==='u'?node.add(offset).readU32():node.add(offset).readS32();
   return value;
  });if(v)Object.assign(o,v);
  if(role==='block'&&v){
   const modes=[v.mode_dynamic,v.mode_negative,v.mode_fixed,v.show_number];
   const key=modes.every(n=>n===0||n===1)?modes.reduce((n,bit,i)=>n+(bit<<i),0):16;
   state.modeMask=(state.modeMask|(1<<key))>>>0;
  }
  if(role==='action_dispatch'){
   o.virtual_rva=atomicShieldTraceRead(edge,'trace.virtual',()=>rva(node.readPointer().add(0x1a0).readPointer()));
   o.slot=a[0].toInt32()&65535;o.source_type=a[3].toInt32()>>>0;
   if(atomicShieldTotalMethods?.predicateClass&&v?.node_class_index===atomicShieldTotalClassIndices.get(atomicShieldTotalMethods.predicateClass.toString())){
    const key=atomicShieldTraceRead(edge,'trace.predicate',()=>str(node.add(0x10).readPointer()));o.predicate_key=key;
   }
  }else if(atomicShieldTraceSourceAvailable)o.source_type=a[2].toInt32()>>>0;
  else{o.source_type=null;edge.capture='unavailable';}
 }
 if(role==='assign'){
  alias('node',a[0]);o.resource_bits=String(fixedBits(a[3]));o.absorbed_bits=String(fixedBits(a[4]));
  if(BigInt(o.absorbed_bits)>0n)state.positive=true;
 }
 if(role==='block'||role==='assign')atomicShieldTraceBlackboard(edge,a[1],'blackboard');
 if(role==='action_dispatch'&&o.predicate_key!==undefined)atomicShieldTraceBlackboard(edge,a[2],'trace.bb',o.predicate_key);
 if(role==='block'){
  const hotfixes={};
  for(const [owner,fields]of Object.entries(ATOMIC_SHIELD_TRACE_HOTFIX)){
   const klass=atomicShieldTotalMethods?.classes[owner];if(!klass){edge.capture='unavailable';continue;}
   const values=atomicShieldTraceRead(edge,'trace.hotfix.'+owner,()=>{
    const blob=klass.add(0xb8).readPointer(),out={};for(const [key,offset]of Object.entries(fields))out[owner+'.'+key]=!blob.add(offset).readPointer().isNull();return out;
   });if(values)Object.assign(hotfixes,values);else for(const key of Object.keys(fields))hotfixes[owner+'.'+key]=null;
  }o.hotfixes=hotfixes;
 }
 const snapshot=role==='block'?a[3]:role==='action_util'?a[3]:role==='action_dispatch'?a[4]:null;
 if(snapshot){alias('snapshot',snapshot);const b=atomicShieldTraceRead(edge,'trace.snapshot',()=>snapshot.add(0x10).readPointer());if(b)alias('buff',b);}
 if(role==='action_util'){
  alias('array',a[0]);alias('snapshot',a[3]);o.source_type=a[1].toInt32()>>>0;
  const v=atomicShieldTraceRead(edge,'trace.actions',()=>{
   const count=atomicShieldTotalActionCount(a[0]);return {array_count:count,node_classes:atomicShieldTotalActionClasses(a[0],count)};
  });if(v){Object.assign(o,v);state.nodeClasses=v.node_classes;}
 }
 if(side==='leave'&&result){
  if(['getter','container_getter'].includes(role))alias('returned',result);
  else if(['block','action_util','action_dispatch','cancel','mode_pre','buff_valid','effect_ignore','effect_animator','finish_execute','buff_finish'].includes(role))o.return_al=result.toInt32()&255;
 }
 if(role==='block'&&side==='leave'&&o.value_bits!==undefined)
  state.closeMask|=BigInt(o.value_bits)===0n?1:2;
 const cost=JSON.stringify(edge).length*3+3;
 state.cost+=cost;state.edges.push(edge);if(edge.capture==='unavailable')state.unavailable=true;
 if(role==='apply'&&side==='entry'&&state.rootEntryOrder===undefined)state.rootEntryOrder=edge.order;
 if(state.failureOrder&&edge.order>state.failureOrder&&edge.order<=state.failureOrder+8)state.failureWindow.push(edge.order);
 if(state.failureFrame===edge.frame_id&&side==='leave'&&['apply','buff','block','assign','action_util','buff_actions','buff_core','context_snapshot','context_dispose','block_damage_observer','block_container','block_buff'].includes(role)){
  state.focusClosing.push(edge.order);if(state.focusClosing.length>16)state.focusClosing.shift();
 }
 atomicShieldTraceTrim(state);
}
function atomicShieldTraceEnter(call,args,role){
 if(!atomicDiagnostics)return;
 try{
  const state=call.shieldTraceRoot??atomicShieldTraceCurrent(call.threadId);if(!state)return;
  call.shieldTraceRoot=state;call.shieldTraceRole=role;
  const counts={apply:2,buff:2,block:4,assign:5,action_util:4,action_dispatch:5,block_damage_observer:2};
  const descriptor=call.totalDescriptor,count=counts[role]??descriptor?.argCount??((descriptor?.argc??1)+(['ActionUtil','ModifierWrap'].includes(descriptor?.key)?0:1));
  call.shieldTraceArgs=Array.from({length:count},(_,i)=>role==='block'&&i===2&&!atomicShieldTraceSourceAvailable?null:args[i]);
  let record=null;try{if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive())record=__arkdpsReplayRecord();}catch(_){}
  const nativeId=record?.invocation_id??call.nativeCaptureInvocation;
  call.shieldTraceInvocation=atomicShieldTraceInvocation(state,nativeId??String(++state.directInvocation));
  call.shieldTraceParentKnown=typeof record?.parent_invocation_id==='string';
  call.shieldTraceParent=atomicShieldTraceInvocation(state,record?.parent_invocation_id);
  if(call.shieldTraceInvocation===null||record?.parent_invocation_id!=='0'&&call.shieldTraceParent===null)call.shieldTraceParentKnown=false;
  call.shieldTraceFrameId=role==='apply'?null:activeApplyScopes.get(call.threadId)?.at(-1)?.atomicFrameId??null;
  atomicShieldTraceEdge(call,'entry');
 }catch(_){if(call.shieldTraceRoot)call.shieldTraceRoot.unavailable=true;}
}
function atomicShieldTraceLeave(call,result){
 if(!atomicDiagnostics||!call.shieldTraceRoot||!call.shieldTraceArgs)return;
 try{atomicShieldTraceEdge(call,'leave',result);}catch(_){call.shieldTraceRoot.unavailable=true;}
 finally{call.shieldTraceArgs=null;}
}
function atomicShieldTraceOpen(frame,tx){
 if(!atomicDiagnostics)return;
 const call=frame.scope,root=tx.stack[0];
 let state=root?.scope.shieldTraceRoot;
 if(!state)state={edges:[],edgeOrder:0,failureWindow:[],focusClosing:[],aliases:new Map(),invocations:new Map(),cost:0,directInvocation:0,truncated:false,unavailable:false,positive:false,nodeClasses:null,modeMask:0,closeMask:0};
 call.shieldTraceRoot=state;
 const firstFailure=!!frame.shieldTotalCapture?.reason&&!state.failure;
 if(firstFailure){state.failure={...frame.shieldTotalCapture};state.failureFrame=frame.frameId;state.failureWitness=frame.shieldFailureWitness;}
 if(!call.shieldTraceArgs&&call.shieldTraceOpeningArgs)atomicShieldTraceEnter(call,call.shieldTraceOpeningArgs,'apply');
 if(firstFailure){state.failureOrder=state.edgeOrder;state.failureWindow=state.edges.slice(-8).map(edge=>edge.order);}
 call.shieldTraceFrameId=frame.frameId;
 const entry=state.edges.findLast(edge=>edge.invocation===call.shieldTraceInvocation&&edge.edge==='entry');if(entry)entry.frame_id=frame.frameId;
}
function atomicShieldWitnessPattern(witness){
 if(!witness)return null;
 const comparison=witness.comparison,changed=[];
 if(comparison){const definition=ATOMIC_SHIELD_WITNESS_LAYOUTS[comparison.layout],logical=offset=>{
   const span=definition.scalars.find(([start,size])=>offset>=start&&offset<start+size);return span?span[0]:offset;};
  for(let offset=0;offset<definition.size;offset++)if(comparison.expected.hex.slice(offset*2,offset*2+2)!==comparison.actual.hex.slice(offset*2,offset*2+2))changed.push(logical(offset));
  definition.lanes.forEach((offset,index)=>{if(comparison.expected.aliases[index]!==comparison.actual.aliases[index])changed.push(offset);});changed.sort((a,b)=>a-b);
 }
 const facts=witness.facts??{};
 return[witness.check,witness.status,comparison?.layout??null,[...new Set(changed)],Object.keys(facts).sort(),facts.requested_role??null,facts.status??null,
  ...[['entry_enabled','return_enabled'],['entry_count','return_count'],['entry_depth','return_depth'],['expected_alias','actual_alias'],['expected_code','actual_code'],['expected_uid','actual_uid'],['expected_key','actual_key'],
   ['entry_class_alias','return_class_alias'],['entry_sync_alias','return_sync_alias'],['entry_bounds_alias','return_bounds_alias'],['expected_length','actual_length']].map(([left,right])=>left in facts&&right in facts?facts[left]===facts[right]:null)];
}
function atomicShieldTracePublish(frame){
 if(!atomicDiagnostics)return null;
 const state=frame.scope.shieldTraceRoot;if(!state)return null;
 const diagnostic=state.failure??frame.shieldTotalCapture??{},classes=state.failure?diagnostic.action_classes:state.nodeClasses;
 const selection={reason:diagnostic.reason??null,stage:diagnostic.stage??null,
  node_class_index:diagnostic.action_class_index??null,positive_block:state.positive,...(classes?{node_classes:[...classes]}:{}),
  ...(diagnostic.identity_cause?{identity_cause:diagnostic.identity_cause}:{})};
 const category=state.positive?'positive':selection.reason?'failure':'zero',limit={positive:22,failure:8,zero:2}[category];
 const availability=state.truncated?'truncated':state.unavailable||!atomicShieldTraceObserverReady?'unavailable':'complete';
 const pattern=JSON.stringify([category,selection.reason,selection.stage,selection.identity_cause??null,selection.node_class_index,selection.node_classes??null,
  state.modeMask,state.closeMask,availability,atomicShieldTraceObserverReady,atomicShieldWitnessPattern(state.failureWitness)]);
 if(atomicShieldTracePatterns.has(pattern))return null;
 const selected=atomicShieldTraceQuota[category]<limit;
 const dropped=Math.min(2147483647,atomicShieldTraceRootDropped+(selected?0:1));
 if(!selected&&atomicShieldTraceBudgetNoted){atomicShieldTraceRootDropped=dropped;return null;}
 const value={version:1,domain:'instrumented_edges_only',status:!selected||state.truncated?'truncated':state.unavailable||!atomicShieldTraceObserverReady?'unavailable':'complete',
  observer_ready:atomicShieldTraceObserverReady,selection,selected,root_dropped:dropped,bytes:0,aliases:selected?state.aliases.size:0,edges:selected?state.edges:[]};
 if(selected&&state.failureWitness)value.failure_witness=state.failureWitness;
 if(selected&&state.edgeOrder>state.edges.length){value.retention='head_failure_tail';value.omitted_edges=state.edgeOrder-state.edges.length;value.status='truncated';}
 value.bytes=JSON.stringify(value).length*3+24;
 while(value.bytes>256*1024&&value.edges.length){atomicShieldTraceTrim(state,Math.max(0,state.cost-4096));value.status='truncated';value.retention='head_failure_tail';value.omitted_edges=state.edgeOrder-state.edges.length;value.bytes=JSON.stringify({...value,bytes:0}).length*3+24;}
 // Selection is provisional until the existing context journal owns the
 // complete payload. Backpressure must not permanently suppress a later
 // observation of the same native pattern.
 atomicShieldTraceDrafts.set(value,{category,pattern,selected,dropped});
 return value;
}
function atomicShieldTraceAdmitted(value){
 const draft=atomicShieldTraceDrafts.get(value);if(!draft)return;
 if(draft.selected){atomicShieldTraceQuota[draft.category]++;atomicShieldTracePatterns.add(draft.pattern);}
 else{atomicShieldTraceBudgetNoted=true;atomicShieldTraceRootDropped=draft.dropped;}
 if(atomicShieldTraceUnadmitted?.pattern===draft.pattern)atomicShieldTraceUnadmitted=null;
 atomicShieldTraceDrafts.delete(value);
}
function atomicShieldTraceNotAdmitted(value,context=null,admission='byte_budget'){
 const draft=atomicShieldTraceDrafts.get(value);if(!draft)return;
 atomicShieldTraceRootDropped=Math.min(2147483647,draft.selected?atomicShieldTraceRootDropped+1:draft.dropped);
 if(context&&(draft.selected||!atomicShieldTraceUnadmitted))try{
  const owned=ownProbeValue(context);
  if(owned.bytes<=256*1024)atomicShieldTraceUnadmitted={pattern:draft.pattern,value:Object.freeze({version:1,domain:'unadmitted_trace',
   admission,sequence,context:owned.value})};
 }catch(_){/* A bounded diagnostic rescue cannot block ordinary shutdown. */}
 atomicShieldTraceDrafts.delete(value);
}
let atomicShieldTotalClasses={};
const atomicShieldTotalClassIndices=new Map();
// This first total authority is the independently disassembled PC 2.8.01
// stock chain. Other builds retain all existing component axes unchanged.
const ATOMIC_SHIELD_TOTAL_SPECS=[
 {key:'Entity',full:'Torappu.Battle.Entity',role:'entity',method:'OnTakeDamage',argc:2,rva:0x73db90,modifierArg:1,receiverArg:0,hotfix:{__Hotfix0_OnTakeDamage:0xad8,__Hotfix0_IsUnhurtableWithModifier:0x970,__Hotfix0__VerifyAbilityDamageMiss:0xad0,__Hotfix0_get_buffContainer:0x1a0}},
 {key:'Unit',full:'Torappu.Battle.Unit',role:'unit',method:'OnTakeDamage',argc:2,rva:0xb47250,modifierArg:1,receiverArg:0,slot:131,hotfix:{__Hotfix0_OnTakeDamage:0x470}},
 {key:'SpController',full:'Torappu.Battle.Entity.SpController',role:'sp',method:'OnTakeDamage',argc:1,rva:0x766220,modifierArg:1,receiverArg:0,hotfix:{__Hotfix0_OnTakeDamage:0x68}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'buff_container',method:'OnTakeDamage',argc:1,rva:0x6ebed0,modifierArg:1,receiverArg:0,hotfix:{__Hotfix0_OnTakeDamage:0x2e8}},
 {key:'Entity',full:'Torappu.Battle.Entity',role:'container_getter',method:'get_buffContainer',argc:0,rva:0x745ab0,receiverArg:0,hotfix:{__Hotfix0_get_buffContainer:0x1a0}},
 {key:'DefaultGameMode',full:'Torappu.Battle.GameMode.GameModeFactory.DefaultGameMode',role:'mode_pre',method:'OnEntityApplyModifier',argc:2,rva:0xce7ae0,modifierArg:2,receiverArg:0,targetArg:1,slot:215,hotfix:{__Hotfix0_OnEntityApplyModifier:0x300}},
 {key:'DefaultGameMode',full:'Torappu.Battle.GameMode.GameModeFactory.DefaultGameMode',role:'mode_finalize',method:'OnFinalizeEntityDamage',argc:2,rva:0xce7b70,modifierArg:2,receiverArg:0,targetArg:1,slot:216,hotfix:{__Hotfix0_OnFinalizeEntityDamage:0x308}},
 {key:'Modifier',full:'Torappu.Battle.Modifier',role:'cancel',method:'get_isCancelled',argc:0,rva:0x954e20,modifierArg:0,hotfix:{__Hotfix0_get_isCancelled:0xb8}},
 {key:'Unit',full:'Torappu.Battle.Unit',role:'getter',method:'get_animator',argc:0,rva:0xb4c9e0,receiverArg:0,slot:162,hotfix:{__Hotfix0_get_animator:0xd8}},
 {key:'EmptyAnimator',full:'Torappu.Battle.EmptyAnimator',role:'animator',method:'OnTakeDamage',argc:1,rva:0x625ab0,modifierArg:1,receiverArg:0,slot:36,hotfix:{__Hotfix0_OnTakeDamage:0x98}},
 {key:'MeshAnimator',full:'Torappu.Battle.MeshAnimator',role:'animator',method:'OnTakeDamage',argc:1,rva:0x62f560,modifierArg:1,receiverArg:0,slot:36,hotfix:{__Hotfix0_OnTakeDamage:0xd8}},
 {key:'SpineAnimator',full:'Torappu.Battle.SpineAnimator',role:'animator',method:'OnTakeDamage',argc:1,rva:0x645370,modifierArg:1,receiverArg:0,slot:36,hotfix:{__Hotfix0_OnTakeDamage:0xd8,__Hotfix0__CheckShowDamageFlash:0x260}},
 {key:'ActionUtil',full:'Torappu.Battle.Action.ActionUtil',role:'action_util',method:'RunActions',argc:4,rva:0x1299800,snapshotArg:3,arrayArg:0,hotfix:{__Hotfix0_RunActions:0x8,__Hotfix0_CheckExecute:0},guards:{ActionNode:{__Hotfix0_get_executeCondition:0}}},
 {key:'ActionUtil',full:'Torappu.Battle.Action.ActionUtil',role:'unknown_action_util',method:'RunActions',argc:3,rva:0x12995c0,hotfix:{}},
 {key:'ModifierWrap',full:'XLua.CSObjectWrap.TorappuBattleModifierWrap',role:'lua',method:'_s_set_extraData',argc:1,rva:0xa4b670,hotfix:{}},
 {key:'Modifier',full:'Torappu.Battle.Modifier',role:'constructor',method:'.ctor',argc:7,rva:0x954390,modifierArg:0,hotfix:{}},
 {key:'Modifier',full:'Torappu.Battle.Modifier',role:'constructor',method:'.ctor',argc:6,rva:0x954200,modifierArg:0,hotfix:{}},
 {key:'Modifier',full:'Torappu.Battle.Modifier',role:'assign_modifier',method:'Assign',argc:1,rva:0x9513c0,modifierArg:0,hotfix:{}},
 {key:'RecalculateDamage',full:'Torappu.Battle.Action.Nodes.RecalculateDamage',role:'reset_action',method:'Execute',argc:3,rva:0x11799f0,snapshotArg:3,hotfix:{}}
];
const ATOMIC_SHIELD_TOTAL_BUFF_GATES={__Hotfix0_OnTakeDamage:0x3f8,__Hotfix0__RunActions:0x680,__Hotfix0__RunActionsCore:0x688,__Hotfix0__IsActionValid:0x210};
const ATOMIC_SHIELD_TOTAL_BLOCK_GATES={__Hotfix0_Execute:0x18,__Hotfix0__AssignDynamicVar:0x20,__Hotfix0_get_allowedSource:0,__Hotfix0_get_showShieldUI:8,__Hotfix0_get_damageMask:0x10};
// These are independently owned support callbacks. Their fields are not read
// from shield_total_trace; a failed support capture withdraws only the total.
const ATOMIC_SHIELD_CHAIN_SPECS=[
 {key:'DoubleBufferedList',full:'Torappu.DoubleBufferedList`1',role:'list_get_enumerator',method:'GetEnumerator',argc:0,argCount:2,rva:0x5d8a470,receiverArg:0,methodInfoArg:1,genericGate:0x40,hotfix:{}},
 {key:'ForwardEnumerator',full:'Torappu.DoubleBufferedList`1.ForwardEnumerator',role:'forward_move_next',method:'MoveNext',argc:0,argCount:2,rva:0x4bef3e0,receiverArg:0,methodInfoArg:1,slot:6,hotfix:{}},
 {key:'ForwardEnumerator',full:'Torappu.DoubleBufferedList`1.ForwardEnumerator',role:'list_get_current',method:'get_Current',argc:0,argCount:3,rva:0x4bef5e0,receiverArg:1,methodInfoArg:2,slot:4,hotfix:{}},
 {key:'ForwardEnumerator',full:'Torappu.DoubleBufferedList`1.ForwardEnumerator',role:'forward_dispose',method:'Dispose',argc:0,argCount:2,rva:0x4bef240,receiverArg:0,methodInfoArg:1,slot:5,hotfix:{}},
 {key:'DoubleBufferedList',full:'Torappu.DoubleBufferedList`1',role:'list_forward_dispose',method:'_ForwardEnumeratorOnDispose',argc:1,argCount:3,rva:0x5d8b720,receiverArg:0,methodInfoArg:2,genericGate:0x60,hotfix:{}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_context',method:'get_context',argc:0,argCount:1,rva:0x6cfa20,receiverArg:0,hotfix:{__Hotfix0_get_context:0xa0}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'container_context',method:'get_context',argc:0,argCount:1,rva:0x6f2e80,receiverArg:0,hotfix:{__Hotfix0_get_context:0x18}},
 {key:'BattleController',full:'Torappu.Battle.BattleController',role:'controller_context',method:'get_context',argc:0,argCount:1,rva:0x678570,receiverArg:0,hotfix:{__Hotfix0_get_context:0x2a8}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_owner',method:'get_owner',argc:0,argCount:1,rva:0x6d0430,receiverArg:0,hotfix:{__Hotfix0_get_owner:0x88}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'container_owner',method:'get_owner',argc:0,argCount:1,rva:0x6f2f00,receiverArg:0,hotfix:{__Hotfix0_get_owner:0}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_source',method:'get_source',argc:0,argCount:1,rva:0x6d08c0,receiverArg:0,hotfix:{__Hotfix0_get_source:0x90}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_uid',method:'get_instanceUid',argc:0,argCount:1,rva:0x6cfdc0,receiverArg:0,hotfix:{__Hotfix0_get_instanceUid:0x60}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_finished_or_disabled',method:'get_isFinishedOrDisabled',argc:0,argCount:1,rva:0x6cfeb0,receiverArg:0,hotfix:{__Hotfix0_get_isFinishedOrDisabled:0x1d0}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_is_finished',method:'get_isFinished',argc:0,argCount:1,rva:0x6cff40,receiverArg:0,hotfix:{__Hotfix0_get_isFinished:0x1b8}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_is_enabled',method:'get_isEnabled',argc:0,argCount:1,rva:0x6cfe30,receiverArg:0,hotfix:{__Hotfix0_get_isEnabled:0x1a8}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'container_valid',method:'_CheckBuffsActionValid',argc:1,argCount:2,rva:0x6f1400,receiverArg:0,eventArg:1,hotfix:{__Hotfix0__CheckBuffsActionValid:0x210}},
 {key:'Entity',full:'Torappu.Battle.Entity',role:'target_alive',method:'get_alive',argc:0,argCount:1,rva:0x745360,receiverArg:0,slot:40,hotfix:{__Hotfix0_get_alive:0x48}},
 {key:'Enemy',full:'Torappu.Battle.Enemy',role:'target_root_tile',method:'get_rootTile',argc:0,argCount:1,rva:0xafa320,receiverArg:0,slot:52,hotfix:{__Hotfix0_get_rootTile:0x1c8}},
 {key:'StateMachine',full:'Torappu.StateMachine',role:'state_running',method:'get_isRunning',argc:0,argCount:1,rva:0x26a3010,receiverArg:0,hotfix:{}},
 {key:'StateDictionary',full:'System.Collections.Generic.Dictionary`2',role:'state_contains',method:'ContainsKey',argc:1,argCount:3,rva:0x5b148c0,receiverArg:0,methodInfoArg:2,hotfix:{}},
 {key:'Context',full:'Torappu.Battle.Context',role:'context_begin',method:'BeginChangeGard',argc:0,argCount:1,rva:0x708f80,receiverArg:0,hotfix:{}},
 {key:'ContextGuard',full:'Torappu.Battle.Context.ChangeGuard',role:'context_set_buff',method:'set_buff',argc:1,argCount:2,rva:0x706720,guardArg:0,hotfix:{}},
 {key:'ContextGuard',full:'Torappu.Battle.Context.ChangeGuard',role:'context_set_source',method:'set_source',argc:1,argCount:2,rva:0x706a80,guardArg:0,hotfix:{}},
 {key:'ContextGuard',full:'Torappu.Battle.Context.ChangeGuard',role:'context_set_target',method:'set_target',argc:1,argCount:2,rva:0x706b10,guardArg:0,hotfix:{}},
 {key:'ContextGuard',full:'Torappu.Battle.Context.ChangeGuard',role:'context_set_tile',method:'set_tile',argc:1,argCount:2,rva:0x706ba0,guardArg:0,hotfix:{}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_update_enabled',method:'_UpdateIsEnabledIfNotFinished',argc:0,argCount:1,rva:0x6cec30,receiverArg:0,hotfix:{__Hotfix0__UpdateIsEnabledIfNotFinished:0x708,__Hotfix0_OnDisable:0x308}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'mark_clear_derived',method:'ClearDerivedBuffsIfNot',argc:1,argCount:2,rva:0x6c0390,receiverArg:0,hotfix:{__Hotfix0_ClearDerivedBuffsIfNot:0x748}},
 {key:'Entity',full:'Torappu.Battle.Entity',role:'target_attributes',method:'get_attributes',argc:0,argCount:1,rva:0x7457d0,receiverArg:0,hotfix:{__Hotfix0_get_attributes:0x90}},
 {key:'Attributes',full:'Torappu.Battle.Attributes',role:'attribute_remove',method:'RemoveModifier',argc:1,argCount:2,rva:0x684700,receiverArg:0,hotfix:{}},
 ...[['attribute_mask','get_attributeMask',0x6cf8a0,0xa8,0x220],['abnormal_flag','get_abnormalFlagMask',0x6cf720,0xb8,0x228],['abnormal_immune','get_abnormalImmuneMask',0x6cf7a0,0xc8,0x230],['abnormal_combo','get_abnormalComboMask',0x6cf6a0,0xe8,0x240],['abnormal_combo_immune','get_abnormalComboImmuneMask',0x6cf620,0xf8,0x248]].map(([role,method,rva,gate,maskOffset])=>({key:'Buff',full:'Torappu.Battle.Buff',role,method,argc:0,argCount:1,rva,receiverArg:0,maskOffset,hotfix:{['__Hotfix0_'+method]:gate}})),
 {key:'Entity',full:'Torappu.Battle.Entity',role:'block_notify',method:'OnBlockDamage',argc:1,argCount:2,rva:0x73b470,modifierArg:1,receiverArg:0,hotfix:{__Hotfix0_OnBlockDamage:0x9f0}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'block_container',method:'OnBlockDamage',argc:1,argCount:2,rva:0x6e1870,modifierArg:1,receiverArg:0,hotfix:{__Hotfix0_OnBlockDamage:0x2e0,__Hotfix0__CheckFinishedBuffs:0x208}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'block_buff',method:'OnBlockDamage',argc:1,argCount:2,rva:0x6c3980,modifierArg:1,receiverArg:0,hotfix:{__Hotfix0_OnBlockDamage:0x428,__Hotfix0__IsActionValid:0x210}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_finish',method:'OnFinish',argc:1,argCount:2,rva:0x6c4a00,receiverArg:0,hotfix:{__Hotfix0_OnFinish:0x318}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_actions',method:'_RunActions',argc:2,argCount:4,rva:0x6ce230,receiverArg:1,snapshotOutArg:0,eventArg:2,hotfix:{__Hotfix0__RunActions:0x680,__Hotfix0_get_enableEventReentryGuard:0x778}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_core',method:'_RunActionsCore',argc:3,argCount:5,rva:0x6cddb0,receiverArg:1,snapshotOutArg:0,eventArg:2,hotfix:{__Hotfix0__RunActionsCore:0x688}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_valid',method:'_IsActionValid',argc:1,argCount:2,rva:0x6cc4c0,receiverArg:0,eventArg:1,hotfix:{__Hotfix0__IsActionValid:0x210}},
 {key:'Context',full:'Torappu.Battle.Context',role:'context_snapshot',method:'TakeSnapshot',argc:0,argCount:2,rva:0x709130,receiverArg:1,snapshotOutArg:0,hotfix:{}},
 {key:'ContextGuard',full:'Torappu.Battle.Context.ChangeGuard',role:'context_modifier',method:'set_modifier',argc:1,argCount:2,rva:0x7068d0,modifierArg:1,guardArg:0,hotfix:{}},
 {key:'ContextGuard',full:'Torappu.Battle.Context.ChangeGuard',role:'context_dispose',method:'Dispose',argc:0,argCount:1,rva:0x706030,guardArg:0,hotfix:{}},
 {key:'BattleController',full:'Torappu.Battle.BattleController',role:'effect',method:'CreateEffect',argc:4,argCount:5,rva:0x655970,receiverArg:0,targetArg:2,sourceArg:3,hotfix:{__Hotfix0_CreateEffect:0x978}},
 {key:'BattleController',full:'Torappu.Battle.BattleController',role:'effect_direction',method:'CreateEffect',argc:5,argCount:6,rva:0x655af0,receiverArg:0,targetArg:2,sourceArg:3,hotfix:{__Hotfix1_CreateEffect:0x980}},
 {key:'Unit',full:'Torappu.Battle.Unit',role:'effect_ignore',method:'TryIgnoreEffect',argc:1,argCount:2,rva:0xb4a040,receiverArg:0,slot:108,hotfix:{__Hotfix0_TryIgnoreEffect:0x2f0}},
 {key:'Enemy',full:'Torappu.Battle.Enemy',role:'effect_ignore',method:'TryIgnoreEffect',argc:1,argCount:2,rva:0xaf06c0,receiverArg:0,slot:108,hotfix:{__Hotfix0_TryIgnoreEffect:0x698}},
 {key:'EmptyAnimator',full:'Torappu.Battle.EmptyAnimator',role:'effect_animator',method:'TryIgnoreEffect',argc:1,argCount:2,rva:0x625d20,receiverArg:0,slot:40,hotfix:{__Hotfix0_TryIgnoreEffect:0xb0,__Hotfix0_get_enableWhiteList:0x18,__Hotfix0_get_effectWhiteList:0x20}},
 {key:'UnitAnimator',full:'Torappu.Battle.UnitAnimator',role:'effect_animator',method:'TryIgnoreEffect',argc:1,argCount:2,rva:0x6968c0,receiverArg:0,slot:40,hotfix:{__Hotfix0_TryIgnoreEffect:0x118}},
 {key:'FinishBuff',full:'Torappu.Battle.Action.Nodes.FinishBuff',role:'finish_execute',method:'Execute',argc:3,argCount:4,rva:0x10fecc0,receiverArg:0,snapshotArg:3,hotfix:{__Hotfix0_Execute:8}},
 {key:'Buff',full:'Torappu.Battle.Buff',role:'buff_mark',method:'MarkFinish',argc:1,argCount:2,rva:0x6c18f0,receiverArg:0,hotfix:{__Hotfix0_MarkFinish:0x260,__Hotfix0_set_isEnabled:0x1b0}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'container_check_finished',method:'_CheckFinishedBuffs',argc:0,argCount:1,rva:0x6f1610,receiverArg:0,hotfix:{__Hotfix0__CheckFinishedBuffs:0x208}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'container_remove_finished',method:'_FinishAndRemoveBuff',argc:1,argCount:2,rva:0x6f2940,receiverArg:0,buffArg:1,hotfix:{__Hotfix0__FinishAndRemoveBuff:0x240}},
 {key:'BuffContainer',full:'Torappu.Battle.Buff.BuffContainer',role:'container_finish',method:'_FinishBuff',argc:4,argCount:5,rva:0x6f2a30,receiverArg:0,buffArg:1,hotfix:{__Hotfix0__FinishBuff:0x248}},
 {key:'CreateBuff',full:'Torappu.Battle.Action.Nodes.CreateBuff',role:'unknown_action_execute',method:'Execute',argc:3,argCount:4,rva:0x10fdeb0,receiverArg:0,snapshotArg:3,diagnosticOnly:true,hotfix:{__Hotfix0_get_allowedSource:0,__Hotfix0_get_data:8,__Hotfix0_Execute:0x10,__Hotfix0_GatherBuffs:0x18,__Hotfix0_TryHookEffect:0x20}}
];
const ATOMIC_SHIELD_TOTAL_PREDICATE_GATES={__Hotfix0_get_allowedSource:0,__Hotfix0_Execute:8};
// Private capture-cost experiments select installed callbacks, never evidence.
// The host admits only a labelled development manifest; repeat shape/roster
// checks here so a malformed prefix cannot silently fall back to all hooks.
const ATOMIC_SHIELD_SUPPORT_UNIVERSE='c0381daa9d685c913c4a30131ffd70cda35b87d5903e559f1f901d78b39eee22';
function atomicShieldSupportBatchConfig(){
 if(!Object.hasOwn(globalThis,'arkdpsAtomicSupportBatch'))return null;
 const batch=globalThis.arkdpsAtomicSupportBatch;
 if(!atomicShieldTotal||atomicDiagnostics||globalThis.arkdpsNativeAsyncCapture!==true||probeAdapter.moduleName!=='GameAssembly.dll'||Process.platform!=='windows'||Process.arch!=='x64')
  throw Error('support batch requires native PC shield development capture without diagnostics');
 const keys=batch&&typeof batch==='object'&&!Array.isArray(batch)?Reflect.ownKeys(batch):[];
 if(keys.length!==3||!['version','universe_sha256','selected_names'].every(key=>keys.includes(key)&&Object.hasOwn(Object.getOwnPropertyDescriptor(batch,key),'value'))||
    batch.version!==1||batch.universe_sha256!==ATOMIC_SHIELD_SUPPORT_UNIVERSE||!Array.isArray(batch.selected_names)||batch.selected_names.length>56)
  throw Error('invalid support batch configuration');
 const universe=ATOMIC_SHIELD_CHAIN_SPECS.map(spec=>({name:'Chain.'+spec.role+'.'+spec.rva.toString(16),rva:spec.rva})).sort((a,b)=>a.rva-b.rva||a.name.localeCompare(b.name));
 if(universe.length!==56||new Set(universe.map(row=>row.name)).size!==56)throw Error('support batch universe changed');
 const names=universe.map(row=>row.name),selected=[];
 if(Reflect.ownKeys(batch.selected_names).length!==batch.selected_names.length+1)throw Error('invalid support batch names');
 let previous=-1;
 for(let i=0;i<batch.selected_names.length;i++){
  const field=Object.getOwnPropertyDescriptor(batch.selected_names,String(i));
  const name=field&&Object.hasOwn(field,'value')?field.value:null,index=typeof name==='string'?names.indexOf(name):-1;
  if(index<=previous)throw Error('support batch names must be known, unique and in RVA order');
  selected.push(name);previous=index;
 }
 return Object.freeze({version:1,status:'support_batch_incomplete',universe_sha256:ATOMIC_SHIELD_SUPPORT_UNIVERSE,
  full_count:56,selected_count:selected.length,selected_names:Object.freeze(selected),
  excluded_names:Object.freeze(names.filter(name=>!selected.includes(name))),complete_shield_authority:false});
}
const atomicSupportBatch=atomicShieldSupportBatchConfig();
function atomicShieldSupportBatchSummary(installed_count){
 return atomicSupportBatch?Object.freeze({version:1,status:'support_batch_incomplete',universe_sha256:atomicSupportBatch.universe_sha256,
  full_count:56,selected_count:atomicSupportBatch.selected_count,installed_count,complete_shield_authority:false}):null;
}
let atomicSupportBatchAudit=atomicShieldSupportBatchSummary(0);
// Pinned PE814b3bc warm, nil-hotfix branches read only this Buff receiver.
// The own init/class/cctor witnesses exclude initialization and delegate calls;
// an unrelated ambient battle-scope change cannot change these local results.
const ATOMIC_SHIELD_RECEIVER_LOCAL={
 buff_uid:{version:1,rva:0x6cfdc0,initByteRva:0x90edd24,classSlotRva:0x8ca90d0,cctorOffset:0xe0,inputOffset:0x218,inputBytes:4},
 buff_owner:{version:1,rva:0x6d0430,initByteRva:0x90edd29,classSlotRva:0x8ca90d0,cctorOffset:0xe0,inputOffset:0x10,inputBytes:8},
 container_owner:{version:1,rva:0x6f2f00,initByteRva:0x90ede23,classSlotRva:0x8c60f90,inputOffset:0x10,inputBytes:8},
 buff_is_finished:{version:1,rva:0x6cff40,initByteRva:0x90edd4f,classSlotRva:0x8ca90d0,cctorOffset:0xe0,inputOffset:0x1f9,inputBytes:2},
 buff_is_enabled:{version:1,rva:0x6cfe30,initByteRva:0x90edd4d,classSlotRva:0x8ca90d0,cctorOffset:0xe0,inputOffset:0x1fe,inputBytes:1}
};
// Additional own reads at the exact helper entry/leave. Layouts and callees
// are pinned by core-closure/finite-closure, rather than inferred from trace.
for(const spec of ATOMIC_SHIELD_CHAIN_SPECS){
 const own={container_valid:[[0x18,8]],block_container:[[0x18,8]],container_context:[[0x10,8]],container_owner:[[0x10,8]],controller_context:[[0x88,8]],
  target_alive:[[0x40,8]],target_root_tile:[[0x398,8]],target_attributes:[[0xb0,8]],
  buff_update_enabled:[[0x220,0x30],[0x270,8]],mark_clear_derived:[[0x270,8]]};
 if(own[spec.role])spec.ownFields=own[spec.role];
 if(spec.maskOffset!==undefined)spec.ownFields=[[spec.maskOffset,8]];
}
const ATOMIC_SHIELD_TOTAL_BLACKBOARD_GATES={__Hotfix0_GetFpOrDefault:0xf0,__Hotfix0_TryGetFP:0xb0,__Hotfix0__TryGetNumber:0x160};
const ATOMIC_SHIELD_TOTAL_SKIPPED_ACTIONS=[
 {key:'FinishBuff',allowed:0x10fedf0,execute:0x10fecc0,mask:1,hotfix:{__Hotfix0_get_allowedSource:0}},
 {key:'SwitchMode',allowed:0x111ab60,execute:0x111a940,mask:63,hotfix:{__Hotfix0_get_allowedSource:0}},
 {key:'CreateEffect',allowed:0x1110ce0,execute:0x1110490,mask:63,hotfix:{__Hotfix0_get_allowedSource:0x18}},
 {key:'FinishBuffsById',allowed:0x10ff980,execute:0x10ff690,mask:63,hotfix:{__Hotfix0_get_allowedSource:0}}
];
const ATOMIC_SHIELD_TOTAL_FLAG_GATES={__Hotfix0_get_allowedSource:0,__Hotfix0_Execute:8};
const ATOMIC_SHIELD_TOTAL_MODIFIER_FLAG_GATES={__Hotfix0_SetSharedFlag:0x1d0,__Hotfix1_SetSharedFlag:0x1d8};
function atomicQualifiedClass(klass){
 const parent=api('il2cpp_class_get_declaring_type','pointer',['pointer'])(klass);
 return parent.isNull()?[classNamespace(klass),className(klass)].filter(Boolean).join('.'):
  atomicQualifiedClass(parent)+'.'+className(klass);
}
function resolveAtomicShieldTotalMethods(classes){
 if(!atomicShieldTotal||probeAdapter.moduleName!=='GameAssembly.dll'||Process.platform!=='windows'||Process.arch!=='x64')
  throw new Error('platform_unverified');
 expectFields(classes.Modifier,{extraData:0x60,realDelta:0x58});
 expectFields(classes.Buff,ATOMIC_SHIELD_TOTAL_BUFF_GATES);
 const hooks=ATOMIC_SHIELD_TOTAL_SPECS.map(spec=>{
  const klass=classes[spec.key];
  if(!klass||atomicQualifiedClass(klass)!==spec.full)throw new Error('readiness_unavailable');
  expectFields(klass,spec.hotfix);
  for(const [key,fields]of Object.entries(spec.guards??{}))expectFields(classes[key],fields);
  const address=uniqueMethod(klass,spec.method,spec.argc);
  if(!address.equals(il.base.add(spec.rva)))throw new Error('platform_unverified');
  return {...spec,klass,address,name:'Total.'+spec.role+'.'+spec.rva.toString(16)};
 });
 const action=classes.ActionNode,block=classes.BlockDamage;
 if(!action||atomicQualifiedClass(action)!=='Torappu.Battle.Action.ActionNode'||!block||!atomicShieldCopyMethod)
  throw new Error('readiness_unavailable');
 expectFields(block,ATOMIC_SHIELD_TOTAL_BLOCK_GATES);
 if(!uniqueMethod(block,'get_allowedSource',0).equals(il.base.add(0x116e760))||
    !uniqueMethod(action,'get_executeCondition',0).equals(il.base.add(0x1095430)))throw new Error('platform_unverified');
 const array=api('il2cpp_array_class_get','pointer',['pointer','uint'])(action,1);
 if(array.isNull())throw new Error('readiness_unavailable');
 // Missing/unsupported predicate metadata removes only that action domain.
 // Existing exact BlockDamage arrays retain their independently proven path.
 let predicateClass=null;
 try{
  const predicate=classes.IsBlackboardZero,blackboard=classes.Blackboard;
  if(predicate&&blackboard&&atomicQualifiedClass(predicate)==='Torappu.Battle.Action.Nodes.IsBlackboardZero'&&
     atomicQualifiedClass(blackboard)==='Torappu.Blackboard'){
   expectFields(predicate,ATOMIC_SHIELD_TOTAL_PREDICATE_GATES);
   expectFields(blackboard,ATOMIC_SHIELD_TOTAL_BLACKBOARD_GATES);
   if(uniqueMethod(predicate,'get_allowedSource',0).equals(il.base.add(0x10ec3b0))&&
      uniqueMethod(predicate,'Execute',3).equals(il.base.add(0x10ec240))&&
      uniqueMethod(blackboard,'GetFpOrDefault',3).equals(il.base.add(0x2379e60))&&
      uniqueMethod(blackboard,'TryGetFP',2).equals(il.base.add(0x237a910))&&
      uniqueMethod(blackboard,'_TryGetNumber',2).equals(il.base.add(0x237b0b0)))predicateClass=predicate;
  }
 }catch(_){/* No predicate authority; unrelated component/Block domains remain. */}
 const skippedActions=[];
 for(const spec of ATOMIC_SHIELD_TOTAL_SKIPPED_ACTIONS)try{
  const klass=classes[spec.key];
  if(!klass||atomicQualifiedClass(klass)!=='Torappu.Battle.Action.Nodes.'+spec.key)continue;
  expectFields(klass,spec.hotfix);
  if(uniqueMethod(klass,'get_allowedSource',0).equals(il.base.add(spec.allowed))&&
     uniqueMethod(klass,'Execute',3).equals(il.base.add(spec.execute)))skippedActions.push({...spec,klass});
 }catch(_){/* Unsupported getter domains remain unknown, never executable. */}
 let setFlagClass=null;
 try{
  const klass=classes.SetSharedFlag;
  if(klass&&atomicQualifiedClass(klass)==='Torappu.Battle.Action.Nodes.SetSharedFlag'){
   expectFields(klass,{_sharedFlagIndex:0x10,...ATOMIC_SHIELD_TOTAL_FLAG_GATES});
   expectFields(classes.Modifier,ATOMIC_SHIELD_TOTAL_MODIFIER_FLAG_GATES);
   const overloads=classMethods(classes.Modifier).filter(m=>m.add(0x20).readPointer().equals(classes.Modifier)&&
    m.add(0x18).readPointer().readCString()==='SetSharedFlag'&&api('il2cpp_method_get_param_count','uint',['pointer'])(m)===1);
   if(uniqueMethod(klass,'get_allowedSource',0).equals(il.base.add(0x11c48e0))&&
      uniqueMethod(klass,'Execute',3).equals(il.base.add(0x11c47c0))&&overloads.length===2&&
      [0x953b20,0x953c30].every(rva=>overloads.some(m=>m.readPointer().equals(il.base.add(rva)))))setFlagClass=klass;
  }
 }catch(_){/* The separate flag-only helper domain is unavailable. */}
 const traceHooks=[];
 try{
  const address=uniqueMethod(classes.Entity,'OnBlockDamage',1);
  if(address.equals(il.base.add(0x73b470)))traceHooks.push({key:'Entity',klass:classes.Entity,role:'block_damage_observer',
   name:'Total.block_damage_observer.73b470',method:'OnBlockDamage',argc:1,argCount:2,modifierArg:1,receiverArg:0,address,hotfix:{}});
 }catch(_){/* Diagnostic observer absence never changes total readiness. */}
 let chainHooks=[],chainReason=null;
 try{
  // The closed generic owner comes from the actual non-generic Buff list's
  // inheritance chain. An open generic static offset is never authority.
  const sorted=classes.SortedDoubleBufferedBuffList;
  if(!sorted||atomicQualifiedClass(sorted)!=='Torappu.Battle.Buff.SortedDoubleBufferedBuffList')throw Error('support list unavailable');
  const direct=sorted.add(0x58).readPointer(),closed=direct.add(0x58).readPointer();
  if(atomicQualifiedClass(direct)!=='Torappu.Battle.Buff.DoubleBufferedBuffList'||atomicQualifiedClass(closed)!=='Torappu.DoubleBufferedList`1')throw Error('support generic owner unavailable');
  classes.DoubleBufferedList=closed;
  expectFields(closed,{m_internalList:0x10,m_cachedBuffer:0x18,m_eCounter:0x20,m_forwardEnumeratorPool:0x28,m_backwardEnumeratorPool:0x30});
  // GetEnumerator's actual allocation uses closed-owner RGCTX+0x90. The
  // image row is the open definition, which is not a runtime instance type.
  classes.ForwardEnumerator=closed.add(0xc0).readPointer().add(0x90).readPointer();
  if(classes.ForwardEnumerator.isNull()||atomicQualifiedClass(classes.ForwardEnumerator)!=='Torappu.DoubleBufferedList`1.ForwardEnumerator')throw Error('support closed iterator unavailable');
  const closedFields=closed.add(0x80).readPointer(),closedCount=closed.add(0x124).readU16(),cachedFields=[];
  for(let index=0;index<closedCount;index++){const field=closedFields.add(index*32);if(field.readPointer().readCString()==='m_cachedBuffer'&&field.add(16).readPointer().equals(closed))cachedFields.push(field);}
  if(cachedFields.length!==1)throw Error('support cached list unavailable');
  classes.NativeBuffList=api('il2cpp_class_from_type','pointer',['pointer'])(api('il2cpp_field_get_type','pointer',['pointer'])(cachedFields[0]));
  if(classes.NativeBuffList.isNull()||atomicQualifiedClass(classes.NativeBuffList)!=='System.Collections.Generic.List`1')throw Error('support standard list unavailable');
  expectFields(classes.StateMachine,{m_states:0x30,'<currentStateId>k__BackingField':0x48});
  const statesTable=classes.StateMachine.add(0x80).readPointer(),statesCount=classes.StateMachine.add(0x124).readU16(),stateFields=[];
  for(let index=0;index<statesCount;index++){const field=statesTable.add(index*32);if(field.readPointer().readCString()==='m_states'&&field.add(16).readPointer().equals(classes.StateMachine))stateFields.push(field);}
  if(stateFields.length!==1)throw Error('support state dictionary unavailable');
  classes.StateDictionary=api('il2cpp_class_from_type','pointer',['pointer'])(api('il2cpp_field_get_type','pointer',['pointer'])(stateFields[0]));
  if(classes.StateDictionary.isNull()||atomicQualifiedClass(classes.StateDictionary)!=='System.Collections.Generic.Dictionary`2')throw Error('support state dictionary unavailable');
  chainHooks=ATOMIC_SHIELD_CHAIN_SPECS.map(spec=>{
   const klass=classes[spec.key];if(!klass||atomicQualifiedClass(klass)!==spec.full)throw Error('support class unavailable');
   expectFields(klass,spec.hotfix);
   const matches=classMethods(klass).filter(method=>method.add(0x20).readPointer().equals(klass)&&
    method.add(0x18).readPointer().readCString()===spec.method&&
    api('il2cpp_method_get_param_count','uint',['pointer'])(method)===spec.argc&&method.readPointer().equals(il.base.add(spec.rva)));
   if(matches.length!==1)throw Error('support method unavailable');
   if(spec.role==='state_contains'){
    classes.Int32=api('il2cpp_class_from_type','pointer',['pointer'])(api('il2cpp_method_get_param','pointer',['pointer','uint'])(matches[0],0));
    if(classes.Int32.isNull()||atomicQualifiedClass(classes.Int32)!=='System.Int32')throw Error('support state key unavailable');
   }
   const local=ATOMIC_SHIELD_RECEIVER_LOCAL[spec.role];
   return {...spec,klass,address:matches[0].readPointer(),name:'Chain.'+spec.role+'.'+spec.rva.toString(16),support:true,
    ...(atomicShieldSupportLocalAvailable&&local?.rva===spec.rva?{localScope:local}:{})};
  });
  expectFields(classes.Context,{m_buff:0x20,m_modifier:0x30});expectFields(classes.ContextGuard,{m_context:0x10});
 }catch(error){chainHooks=[];chainReason=atomicShieldReadinessReason(error);}
 return {hooks,traceHooks,chainHooks,chainReason,ancestorHooks:[il.base.add(0x733590).toString()],traceSourceTypeAvailable:atomicShieldTraceSourceAvailable,classes,actionArrayClass:array,actionClass:action,blockClass:block,blockAddress:atomicShieldCopyMethod,
  predicateClass,predicateAddress:il.base.add(0x10ec240),predicateHotfix:ATOMIC_SHIELD_TOTAL_PREDICATE_GATES,
  blackboardHotfix:ATOMIC_SHIELD_TOTAL_BLACKBOARD_GATES,skippedActions,setFlagClass,
  setFlagHotfix:ATOMIC_SHIELD_TOTAL_FLAG_GATES,modifierFlagHotfix:ATOMIC_SHIELD_TOTAL_MODIFIER_FLAG_GATES,
  dispatchAddress:il.base.add(0x4bc60),blockHotfix:ATOMIC_SHIELD_TOTAL_BLOCK_GATES,buffHotfix:ATOMIC_SHIELD_TOTAL_BUFF_GATES};
}
const ATOMIC_SHIELD_TOTAL_ROOT_GATES={
 Entity:{__Hotfix0_ApplyModifier:0x978,__Hotfix0__OnBeforeApplyingModifier:0x980,__Hotfix0__OnApplyingModifier:0x988,__Hotfix0_OnAppliedModifier:0x998,__Hotfix0_OnAfterOutputDamage:0x9b8,__Hotfix0_DoApplyModifier:0xa08},
 Modifier:{__Hotfix0_get_isCancelled:0xb8,__Hotfix0_get_source:0xe8,__Hotfix0_get_target:0xf0}
};
function atomicShieldTotalFail(frame,reason,stage,gate=null,actionClassIndex=null,witness=null){
 const state=frame?.shieldTotalCapture;if(!state||state.reason)return;
 state.reason=reason;state.stage=stage==='container_getter'?'getter':['unknown_action_util','reset_action'].includes(stage)?'action_util':stage;
 state.gate=gate;state.action_class_index=Number.isSafeInteger(actionClassIndex)&&actionClassIndex>=0&&actionClassIndex<65536?actionClassIndex:null;
 state.status=reason==='platform_unverified'||reason==='readiness_unavailable'?'unavailable':'unverified';
 const action=frame.shieldTotalState?.stack.findLast(call=>call.totalDescriptor.role==='action_util');
 if(action?.totalActionClasses)state.action_classes=[...action.totalActionClasses];
 if(!atomicDiagnostics)return;
 const trace=frame.scope?.shieldTraceRoot;if(!trace?.failure){frame.shieldFailureWitness=witness??atomicShieldFailureWitness(frame,frame.scope,stage==='apply'?'leave':'entry','capture_missing',null,{requested_role:'authority.'+stage,status:'unavailable'});}
 if(trace&&!trace.failure){trace.failureWitness=frame.shieldFailureWitness;trace.failureFrame=frame.frameId;trace.failure={reason:state.reason,stage:state.stage,
  action_class_index:state.action_class_index,...(state.action_classes?{action_classes:[...state.action_classes]}:{})};}
 if(trace&&trace.failureOrder===undefined&&trace.failureFrame===frame.frameId){trace.failureOrder=trace.edgeOrder;trace.failureWindow=trace.edges.slice(-8).map(edge=>edge.order);}
}
function atomicShieldTotalReject(reason,gate=null,actionClassIndex=null,identityCause=null,witness=null){throw {atomicShieldTotalReason:reason,atomicShieldTotalGate:gate,atomicShieldTotalActionClassIndex:actionClassIndex,atomicShieldIdentityCause:identityCause,atomicShieldFailureWitness:witness};}
function atomicShieldTotalCaught(frame,error,stage,fallback='capture_unavailable',call=null,point='entry'){
 const first=atomicDiagnostics&&frame?.shieldTotalCapture&&!frame.shieldTotalCapture.reason;
 if(first&&!error.atomicShieldFailureWitness&&error.atomicShieldCaptureEvidence)
  error.atomicShieldFailureWitness=atomicShieldFailureWitness(frame,call??frame.scope,point,'capture_missing',null,error.atomicShieldCaptureEvidence);
 if(first&&!error.atomicShieldFailureWitness)error.atomicShieldFailureWitness=atomicShieldFailureWitness(frame,call??frame.scope,point,'capture_missing',null,{
  requested_role:'authority.'+stage,status:'unavailable',actual_name:error.atomicShieldTotalReason??fallback,
  ...(error.atomicShieldTotalGate?{expected_name:error.atomicShieldTotalGate}:{})});
 atomicShieldTotalFail(frame,error.atomicShieldTotalReason??fallback,stage,error.atomicShieldTotalGate??null,error.atomicShieldTotalActionClassIndex??null,error.atomicShieldFailureWitness??null);
 if(first&&error.atomicShieldIdentityCause){
  frame.shieldTotalCapture.identity_cause=error.atomicShieldIdentityCause;
  if(frame.scope?.shieldTraceRoot?.failure)frame.scope.shieldTraceRoot.failure.identity_cause=error.atomicShieldIdentityCause;
 }
}
function atomicShieldTotalCurrent(tid){return activeApplyScopes.get(tid)?.at(-1)?.atomicShieldTotalFrame??null;}
function atomicShieldTotalInvalidateOpen(reason,stage,modifier=null,tid=null){
 if(!atomicShieldTotal)return;
 for(const tx of atomicTransactions.values())for(const frame of tx.stack){
  if((tid===null||frame.scope.tid===tid)&&(!modifier||frame.scope.mod.equals(modifier)))atomicShieldTotalFail(frame,reason,stage);
 }
}
function atomicShieldTotalGuard(klass,fields){
 if(!Object.keys(fields).length)return;
 const key=Object.entries(atomicShieldTotalMethods.classes).find(([,value])=>value?.equals(klass))?.[0];
 const held=probeAdapter.captureAuthorityRead?.('total.gates.'+key,()=>{
  let blob;
  try{blob=klass.add(0xb8).readPointer();}
  catch(error){atomicShieldTotalReject('capture_unavailable',key?key+'.'+Object.keys(fields)[0]:null);}
  for(const [field,offset]of Object.entries(fields)){
   const gate=key?key+'.'+field:null;
   if(blob.isNull())atomicShieldTotalReject('hotfix_unverified',gate);
   try{if(!blob.add(offset).readPointer().isNull())atomicShieldTotalReject('hotfix_unverified',gate);}
   catch(error){if(error.atomicShieldTotalReason)throw error;atomicShieldTotalReject('capture_unavailable',gate);}
  }
 });
 if(!held?.available)atomicShieldCaptureReject(held,'total.gates.'+key);
}
function atomicShieldTotalRootGuards(){
 const classes=atomicShieldTotalMethods.classes;
 for(const [key,fields]of Object.entries(ATOMIC_SHIELD_TOTAL_ROOT_GATES))atomicShieldTotalGuard(classes[key],fields);
}
function atomicShieldTotalOriginalShape(frame){
 const mod=frame.scope.mod,raw=atomicShieldChainBytes(mod,0x98,'total.raw_modifier'),anchor=frame.scope.settlementAnchor;
 // This audited domain uses the stock DoApplyModifier implementation and
 // ordinary unflagged damage. Unknown masks never become a zero total.
 if(!frame.scope.target.readPointer().add(0x900).readPointer().equals(il.base.add(0x7353d0)))atomicShieldTotalReject('virtual_unverified',null,null,'apply_virtual');
 if(atomicShieldChainWord(raw,8)!==anchor.sourceUid)atomicShieldTotalReject('identity_changed',null,null,'source_cached_uid');
 if(atomicShieldChainWord(raw,0x18)!==anchor.targetUid)atomicShieldTotalReject('identity_changed',null,null,'target_cached_uid');
 for(const[key,object]of[['source',anchor.source],['target',anchor.target]]){
  const held=probeAdapter.captureAuthorityRead?.('total.unity_'+key,()=>object.add(0x10).readPointer());
  if(!held?.available)atomicShieldTotalReject('capture_unavailable');
  if(held.value.isNull())atomicShieldTotalReject('identity_changed',null,null,key+'_unity_invalid');
 }
 const ignore=raw[0x38];
 if(ignore>1||frame.shieldTotalState.ignoreForSp!==undefined&&ignore!==frame.shieldTotalState.ignoreForSp)atomicShieldTotalReject('identity_changed',null,null,'ignore_for_sp');
 frame.shieldTotalState.ignoreForSp=ignore;
 const mask=atomicShieldChainWord(raw,0x44);
 if(frame.shieldTotalState.ignoreCancel!==undefined&&mask!==frame.shieldTotalState.ignoreCancel)atomicShieldTotalReject('identity_changed',null,null,'ignore_cancel');
 frame.shieldTotalState.ignoreCancel=mask;
 for(const [offset,cause]of [[0x3c,'shared_flags'],[0x40,'ignore_miss']])
  if(atomicShieldChainWord(raw,offset)!==0)atomicShieldTotalReject('identity_changed',null,null,cause);
 return raw;
}
function atomicShieldTotalOpen(frame){
 if(!atomicShieldTotal)return;
 const capture=frame.shieldTotalCapture={version:1,status:'unverified',reason:null,stage:null,entry_zero:null,amount:null,
  blocks_opened:0,blocks_closed:0,layers:0,gate:null,action_class_index:null};
 frame.scope.atomicShieldTotalFrame=frame;
 const state=frame.shieldTotalState={stack:[],counts:{},raw:0n,layerBits:[],buffPending:0,actionPending:0,
  chain:{stack:[],blocks:[],contexts:[],buffOwner:null}};
 if(!atomicShieldTotalReady){atomicShieldTotalFail(frame,cfg.atomicShieldTotalReason??'readiness_unavailable','apply');return;}
 try{
  const scope=frame.scope;
  if(![1,2,3].includes(frame.damageType)||!stableSettlementAnchor(scope,scope.when))atomicShieldTotalReject('identity_changed');
  atomicShieldTotalRootGuards();
  const original=atomicShieldTotalOriginalShape(frame);
  state.originalBytes=original.slice();
  const raw=atomicShieldChainBits(original);capture.entry_zero=raw===0n;
  if(raw!==0n)atomicShieldTotalReject('entry_nonzero');
  state.opening=raw;
 }catch(e){atomicShieldTotalCaught(frame,e,'apply','entry_unavailable',frame.scope,'entry');}
}
function atomicShieldTotalIdentity(frame,mod,when,ownCopy=false){
 const scope=frame.scope,a=scope.settlementAnchor;
 if(!mod||!ownCopy&&!mod.equals(scope.mod))atomicShieldTotalReject('identity_changed',null,null,'modifier_pointer');
 if(!sameMitigationTime(scope.when,when)||!matchesOpeningAutoChessScope(scope,when))atomicShieldTotalReject('identity_changed',null,null,'clock_scope');
 // mod is the CURRENT callback's own native argument. Never borrow a prior
 // Apply/target callback pointer to fill a missing owned capture field.
 const source=mod.readPointer(),target=mod.add(0x10).readPointer();
 if(!a)atomicShieldTotalReject('identity_changed',null,null,'anchor_missing');
 const checks=[
  [()=>!source.isNull()&&source.equals(a.source),'source_pointer'],[()=>!target.isNull()&&target.equals(a.target),'target_pointer'],
  [()=>source.add(0x18).readU32()===a.sourceUid,'source_uid'],[()=>target.add(0x18).readU32()===a.targetUid,'target_uid'],
  [()=>source.readPointer().equals(a.sourceClass),'source_class'],[()=>target.readPointer().equals(a.targetClass),'target_class'],
  [()=>entityId(source)===a.sourceId,'source_id'],[()=>sourceCharacterUid(source,a.sourceId)===a.sourceCharacterUid,'source_character_uid'],
  [()=>targetKey(target)===a.targetId,'target_id'],[()=>mod.add(0x60).readS32()===0,'target_type'],
  [()=>mod.add(0x68).readS32()===frame.damageType,'damage_type']];
 for(const [check,cause]of checks)if(!check())atomicShieldTotalReject('identity_changed',null,null,cause);
}
function atomicShieldChainNative(call){
 if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()){
  const record=__arkdpsReplayRecord();call.chainOwned=true;call.chainNativeId=record.invocation_id;call.chainNativeParent=record.parent_invocation_id;
  if(atomicShieldSupportLocalAvailable)call.chainModeEpoch=record.facts?.mode_epoch;
 }else{call.chainOwned=false;call.chainNativeId=call.nativeCaptureInvocation??null;}
}
function atomicShieldChainParent(call,parent){
 if(call.chainOwned&&(!parent||typeof parent.chainNativeId!=='string'||call.chainNativeParent!==parent.chainNativeId))atomicShieldTotalReject('tail_order');
 if(call.chainDescriptor?.localScope&&(!Number.isSafeInteger(call.chainModeEpoch)||call.chainModeEpoch!==parent?.chainModeEpoch))atomicShieldTotalReject('tail_order');
}
function atomicShieldChainBytes(pointer,size,role=null){
 if(role){
  const held=probeAdapter.captureAuthorityRead?.(role,()=>atomicShieldChainBytes(pointer,size));
  if(!held?.available)atomicShieldCaptureReject(held,role);return held.value;
 }
 const bytes=pointer.readByteArray(size);if(bytes===null||bytes.byteLength!==size)atomicShieldTotalReject('capture_unavailable');
 return Array.from(new Uint8Array(bytes));
}
function atomicShieldCaptureReject(held,role){throw{atomicShieldTotalReason:'capture_unavailable',atomicShieldCaptureEvidence:held?.evidence??{requested_role:role,status:'unavailable'}};}
function atomicShieldChainEqual(left,right){return !!left&&!!right&&left.length===right.length&&left.every((byte,i)=>byte===right[i]);}
const ATOMIC_SHIELD_MODIFIER_SCALARS=[[8,4],[0x18,4],[0x28,4],[0x30,8],[0x38,1],[0x3c,4],[0x40,4],[0x44,4],[0x48,8],[0x50,8],
 [0x60,4],[0x64,4],[0x68,4],[0x6c,4],[0x70,4],[0x74,4],[0x78,4],[0x80,8],[0x88,8],[0x90,4]];
const ATOMIC_SHIELD_WITNESS_LAYOUTS={modifier:{size:0x98,lanes:[0,0x10,0x20,0x58],scalars:ATOMIC_SHIELD_MODIFIER_SCALARS},
 snapshot:{size:0x100,lanes:[0,8,0x10,0x18,0x20,0x30,0x40,0x78,0xb8,0xc0,0xc8,0xf8],
  scalars:[...ATOMIC_SHIELD_MODIFIER_SCALARS.map(([offset,size])=>[offset+0x20,size]),[0xd0,4],[0xd8,8],[0xe0,8],[0xe8,8],[0xf0,8]]},
 block_node:{size:0x38,lanes:[0,8,0x20],scalars:[[0x10,1],[0x14,4],[0x18,1],[0x19,1],[0x1a,1],[0x1b,1],[0x28,1],[0x2c,4],[0x30,1],[0x34,4]]}};
function atomicShieldUtf8Bytes(value){let bytes=0;for(const character of value){const code=character.codePointAt(0);bytes+=code<0x80?1:code<0x800?2:code<0x10000?3:4;}return bytes;}
function atomicShieldFailureWitness(frame,call,point,check,comparison=null,facts=null){
 if(!atomicDiagnostics)return null;
 const trace=frame?.scope?.shieldTraceRoot;
 const witness={version:1,check,frame_id:frame?.frameId??null,invocation:call?.shieldTraceInvocation??null,
  role:call?.shieldTraceRole??call?.chainDescriptor?.role??call?.totalDescriptor?.role??'apply',point,status:'available'};
 if(witness.frame_id===null||witness.invocation===null)witness.status='unavailable';
 if(comparison){
  const {layout,expected,actual}=comparison,definition=ATOMIC_SHIELD_WITNESS_LAYOUTS[layout];
  if(!definition||expected?.length!==definition.size||actual?.length!==definition.size){
   witness.status='unavailable';facts={requested_role:'authority.'+check,status:'unavailable',expected_length:expected?.length??0,actual_length:actual?.length??0,...facts};
  }else{
   const own=bytes=>{const copy=bytes.slice(),aliases=[];
    for(const offset of definition.lanes){let raw=0n;for(let i=7;i>=0;i--)raw=(raw<<8n)|BigInt(copy[offset+i]);
     const alias=raw===0n?0:trace?atomicShieldTraceAlias(trace,ptr(raw.toString())):null;aliases.push(alias);if(alias===null)witness.status='unavailable';copy.fill(0,offset,offset+8);}
    return{hex:copy.map(byte=>byte.toString(16).padStart(2,'0')).join(''),aliases};};
   witness.comparison={layout,expected:own(expected),actual:own(actual)};
  }
 }
 if(facts){witness.facts=facts;
  if(facts.data_truncated||facts.status||Object.entries(facts).some(([key,value])=>key.includes('alias')&&value===null||['entry_items','return_items'].includes(key)&&value.some(alias=>alias===null)))witness.status='unavailable';}
 if(!witness.comparison&&!Object.keys(witness.facts??{}).length){witness.status='unavailable';witness.facts={requested_role:'authority.'+check,status:'unavailable'};}
 if(atomicShieldUtf8Bytes(JSON.stringify(witness))>8192){delete witness.comparison;witness.status='unavailable';witness.facts={requested_role:facts?.requested_role??'authority.'+check,status:'unavailable',data_truncated:true};}
 return witness;
}
function atomicShieldRequireCopy(frame,call,point,check,expected,actual,reason='aggregate_changed',layout='modifier'){
 if(atomicShieldChainEqual(expected,actual))return;
 const witness=frame?.shieldTotalCapture?.reason||frame?.scope?.shieldTraceRoot?.failure?null:atomicShieldFailureWitness(frame,call,point,check,{layout,expected,actual});
 atomicShieldTotalReject(reason,null,null,null,witness);
}
function atomicShieldScalarReject(frame,call,point,check,facts,reason='action_unverified'){
 const witness=frame?.shieldTotalCapture?.reason||frame?.scope?.shieldTraceRoot?.failure?null:atomicShieldFailureWitness(frame,call,point,check,null,facts);
 atomicShieldTotalReject(reason,null,null,null,witness);
}
function atomicShieldWitnessAlias(frame,pointer){const trace=frame.scope?.shieldTraceRoot;return pointer?.isNull()?0:trace&&pointer?atomicShieldTraceAlias(trace,pointer):null;}
function atomicShieldWitnessRva(pointer){const raw=BigInt(pointer.toString())-BigInt(il.base.toString()),size=BigInt(il.size??0x100000000);return raw>=0n&&raw<size&&raw<=0xffffffffn?Number(raw):null;}
function atomicShieldChainBits(bytes,offset=0x50){
 if(!bytes||offset+8>bytes.length)atomicShieldTotalReject('capture_unavailable');
 let bits=0n;for(let i=7;i>=0;i--)bits=(bits<<8n)|BigInt(bytes[offset+i]);return BigInt.asIntN(64,bits);
}
function atomicShieldChainWord(bytes,offset){return(bytes[offset]|bytes[offset+1]<<8|bytes[offset+2]<<16|bytes[offset+3]<<24)>>>0;}
function atomicShieldChainWrite(bytes,offset,value,size=8){
 let bits=BigInt.asUintN(size*8,BigInt(value));for(let i=0;i<size;i++){bytes[offset+i]=Number(bits&255n);bits>>=8n;}return bytes;
}
function atomicShieldTotalInnerGuards(){
 // These are independently named own fields in the authority plan. The
 // detached trace has no path into this decision.
 for(const key of ['Modifier','Blackboard'])atomicShieldTotalGuard(atomicShieldTotalMethods.classes[key],ATOMIC_SHIELD_TRACE_HOTFIX[key]);
}
function atomicShieldTotalEarly(node,modifier,modBytes=null,nodeBytes=null){
 modBytes??=atomicShieldChainBytes(modifier,0x98,'total.raw_modifier');nodeBytes??=atomicShieldChainBytes(node,0x38,'total.raw_node');
 const word=(bytes,offset)=>(bytes[offset]|bytes[offset+1]<<8|bytes[offset+2]<<16|bytes[offset+3]<<24)>>>0;
 const value=atomicShieldChainBits(modBytes,0x30),delta=word(modBytes,0x64),type=word(modBytes,0x68),target=word(modBytes,0x60);
 const bool=offset=>{const v=nodeBytes[offset];if(v!==0&&v!==1)atomicShieldTotalReject('unsupported_block');return v===1;};
 const filterDamage=bool(0x10),filterApply=bool(0x30),show=bool(0x1b),reason=show?4:3;
 if(delta===0||(value<0n?-value:value)<42950n)return 'cancelled_or_zero';
 if(type===0||type===4||target!==0)return 'not_damage';
 if(filterDamage&&((word(nodeBytes,0x14)>>>(type&31))&1)===0)return 'damage_mask_mismatch';
 const way=word(modBytes,0x6c);if(filterApply&&((word(nodeBytes,0x34)&way)>>>0)!==way)return 'apply_way_mismatch';
 if(((word(modBytes,0x44)>>>reason)&1)===1)return 'ignore_block_reason';
 return null;
}
function atomicShieldTotalFromFloat(value){
 const scaled=Math.fround(Math.fround(value)*4294967296);
 if(!Number.isFinite(scaled)||scaled<0||scaled>=9223372036854775808)atomicShieldTotalReject('unsupported_block');
 return BigInt(Math.trunc(scaled));
}
function atomicShieldChainStage(role){return ['block_notify','block_container','block_buff'].includes(role)?'block':role.startsWith('effect')?'getter':'action_util';}
function atomicShieldChainReentry(buff,event,call=null,point='entry'){
 const staticFields=atomicShieldTotalMethods.classes.Buff.add(0xb8).readPointer(),enabled=staticFields.add(0x20).readU8();
 if(enabled!==0&&enabled!==1)atomicShieldScalarReject(call?.chainFrame,call,point,'reentry_state',{requested_role:'support.reentry_enabled',event_code:event,entry_enabled:enabled});
 const read=(array,role)=>{
  if(array.isNull())atomicShieldScalarReject(call?.chainFrame,call,point,'reentry_state',{requested_role:role,event_code:event,actual_alias:0});
  const count=array.add(0x18).readS32();
  if(count<0||count>128||event<0||event>=count)atomicShieldScalarReject(call?.chainFrame,call,point,'reentry_state',{
   requested_role:role,event_code:event,entry_count:count,actual_alias:atomicShieldWitnessAlias(call.chainFrame,array)});
  return {array,count,bytes:atomicShieldLeafByteArrayAvailable?atomicShieldChainBytes(array.add(0x20),count):
   Array.from({length:count},(_,i)=>array.add(0x20+i).readU8())};
 };
 const limits=read(staticFields.add(0x28).readPointer(),'support.reentry_limits'),depths=read(buff.add(0x280).readPointer(),'support.reentry_depth');
 return {enabled,limits,depths,limited:enabled===1&&limits.bytes[event]>0,event};
}
function atomicShieldChainReentryEqual(open,close,increment=0){
 return open.enabled===close.enabled&&open.limits.array.equals(close.limits.array)&&open.depths.array.equals(close.depths.array)&&
  atomicShieldChainEqual(open.limits.bytes,close.limits.bytes)&&open.depths.bytes.length===close.depths.bytes.length&&
  close.depths.bytes.every((byte,index)=>byte===open.depths.bytes[index]+(index===open.event?increment:0));
}
function atomicShieldRequireReentry(frame,call,point,open,close,increment=0){
 if(atomicShieldChainReentryEqual(open,close,increment))return;
 const limitIndex=open.limits.bytes.findIndex((byte,index)=>byte!==close.limits.bytes[index]),
  depthIndex=open.depths.bytes.findIndex((byte,index)=>close.depths.bytes[index]!==byte+(index===open.event?increment:0));
 const role=limitIndex>=0?'support.reentry_limits':depthIndex>=0?'support.reentry_depth':'support.reentry_enabled';
 atomicShieldScalarReject(frame,call,point,'reentry_state',{requested_role:role,event_code:open.event,
  entry_enabled:open.enabled,return_enabled:close.enabled,entry_count:role==='support.reentry_limits'?open.limits.count:open.depths.count,
  return_count:role==='support.reentry_limits'?close.limits.count:close.depths.count,
  expected_key:limitIndex>=0?limitIndex:depthIndex>=0?depthIndex:open.event,actual_key:limitIndex>=0?limitIndex:depthIndex>=0?depthIndex:open.event,
  entry_limit:open.limits.bytes[limitIndex>=0?limitIndex:open.event]??0,return_limit:close.limits.bytes[limitIndex>=0?limitIndex:open.event]??0,
  entry_depth:open.depths.bytes[depthIndex>=0?depthIndex:open.event]??0,return_depth:close.depths.bytes[depthIndex>=0?depthIndex:open.event]??0,
  expected_alias:atomicShieldWitnessAlias(frame,role==='support.reentry_limits'?open.limits.array:open.depths.array),
  actual_alias:atomicShieldWitnessAlias(frame,role==='support.reentry_limits'?close.limits.array:close.depths.array)});
}
function atomicShieldChainCurrent(frame,role){return frame.shieldTotalState.chain.stack.findLast(call=>call.chainDescriptor.role===role);}
function atomicShieldChainLocalGuard(call){
 const d=call.chainDescriptor,local=d.localScope;if(!local)return;
 const own=(role,read)=>{const held=probeAdapter.captureAuthorityRead?.(role,read);
  if(!held?.available)atomicShieldCaptureReject(held,role);return held.value;};
 if(own('support.local.init',()=>il.base.add(local.initByteRva).readU8())!==1||
    !own('support.local.class_slot',()=>il.base.add(local.classSlotRva).readPointer()).equals(d.klass)||
    local.cctorOffset!==undefined&&own('support.local.cctor',()=>d.klass.add(local.cctorOffset).readU32())===0)atomicShieldTotalReject('readiness_unavailable');
 // The other isFinished branch calls an unresolved helper. It is outside
 // this effect certificate even when an ambient scope happens to match.
 if(d.role==='buff_is_finished'&&call.chainReceiver.add(0x1f9).readU8()!==0)atomicShieldTotalReject('action_unverified');
 if(d.role==='buff_owner'){
  const container=call.chainReceiver.add(0x10).readPointer();
  if(container.isNull()||call.chainLocalContainer&&!container.equals(call.chainLocalContainer))atomicShieldTotalReject('receiver_changed');
  call.chainLocalContainer=container;
 }
}
function atomicShieldChainClock(call){
 const local=!!call.chainDescriptor.localScope,capture=probeAdapter.supportCaptureReady?.(true,local?'receiver_only':'full');
 if(capture!==true&&capture?.available!==true)atomicShieldCaptureReject(capture,'body');
 if(local){
  const record=__arkdpsReplayRecord();
  if(record.invocation_id!==call.chainNativeId||record.parent_invocation_id!==call.chainNativeParent||record.thread_id!==call.tid||
     record.facts?.mode_epoch!==call.chainModeEpoch)atomicShieldTotalReject('tail_order');
  const opening=captureRead('clock_open',()=>clock.readByteArray(12)),closing=captureRead('clock_close',()=>clock.readByteArray(12));
  if(opening?.byteLength!==12||closing?.byteLength!==12)atomicShieldTotalReject('capture_unavailable');
  const a=new DataView(opening),b=new DataView(closing),when=validatedClockValues(a.getUint32(0,true),a.getBigInt64(4,true),b.getUint32(0,true),false,false,b.getBigInt64(4,true));
  if(!sameMitigationTime(call.chainFrame.scope.when,when))atomicShieldTotalReject('clock_changed');
  return when;
 }
 const when=time();
 if(!sameMitigationTime(call.chainFrame.scope.when,when)||!matchesOpeningAutoChessScope(call.chainFrame.scope,when))atomicShieldTotalReject('clock_changed');
 return when;
}
const ATOMIC_SHIELD_CHAIN_HELPER_ROLES=new Set(['buff_context','container_context','controller_context','buff_owner','container_owner','buff_source','buff_uid',
 'buff_finished_or_disabled','buff_is_finished','buff_is_enabled','target_alive','state_running','state_contains','target_root_tile','context_begin',
 'context_set_buff','context_set_source','context_set_target','context_set_tile','container_valid','buff_update_enabled','mark_clear_derived',
 'target_attributes','attribute_remove','attribute_mask','abnormal_flag','abnormal_immune','abnormal_combo','abnormal_combo_immune']);
function atomicShieldChainHelperEnter(call,top,chain,state,args){
 const role=call.chainDescriptor.role,frame=call.chainFrame;
 if(!ATOMIC_SHIELD_CHAIN_HELPER_ROLES.has(role))return false;
 const fail=(facts,reason='action_unverified')=>atomicShieldScalarReject(frame,call,'entry','finish_state',{requested_role:'support.'+role,...facts},reason);
 const identity=(expected,actual)=>({expected_alias:atomicShieldWitnessAlias(frame,expected),actual_alias:atomicShieldWitnessAlias(frame,actual)});
 const parent=top??state.stack.at(-1)??chain.buffOwner;
 if(!parent)atomicShieldTotalReject('tail_order');atomicShieldChainParent(call,parent);call.chainHelperParent=parent;
 const parentRole=top?.chainDescriptor.role;
 if(top){top.chainHelperCounts??={};top.chainHelperCounts[role]=(top.chainHelperCounts[role]??0)+1;}
 if(call.chainDescriptor.localScope&&role==='container_owner'&&parentRole==='buff_owner'&&
    !call.chainReceiver.equals(top.chainLocalContainer))atomicShieldTotalReject('receiver_changed');
 if(role.startsWith('context_set_')){
  if(parentRole!=='buff_core'||!top.chainContext||top.chainSetDone?.has(role))atomicShieldTotalReject('tail_order');
  call.chainGuard=args[0];call.chainContext=call.chainGuard.readPointer();
  if(!call.chainContext.equals(top.chainContext))fail(identity(top.chainContext,call.chainContext),'receiver_changed');
  if(top.chainCoreGuard&&!top.chainCoreGuard.equals(call.chainGuard))fail(identity(top.chainCoreGuard,call.chainGuard),'receiver_changed');
  top.chainCoreGuard=call.chainGuard;top.chainSetDone??=new Set();call.chainSetValue=args[1];
  const expected=role==='context_set_buff'?top.chainReceiver:role==='context_set_source'?top.chainSource:
   role==='context_set_target'?top.chainTarget:top.chainTile;
  if(!expected)fail({status:'unavailable'},'receiver_changed');
  if(!args[1].equals(expected))fail(identity(expected,args[1]),'receiver_changed');
 }else if(role==='context_begin'){
  if(parentRole==='buff_core'){
   if(!top.chainContext||!call.chainReceiver.equals(top.chainContext)||top.chainBegin)atomicShieldTotalReject('tail_order');top.chainBegin=call;
  }else{
   if(!(parentRole==='block_container'||parent.totalDescriptor?.role==='buff_container')||parent.chainBegin||!parent.chainChildContext?.equals(call.chainReceiver))atomicShieldTotalReject('tail_order');
   parent.chainBegin=call;
  }
 }else if(role==='container_valid'){
  if(![10,54].includes(args[1].toInt32())||!call.chainReceiver.equals(state.container))atomicShieldTotalReject('receiver_changed');
  chain.projectList=call.chainReceiver.add(0x18).readPointer();
 }else if(role==='buff_update_enabled'){
  if(parentRole!=='buff_mark')fail({expected_name:'buff_mark',actual_name:parentRole??null},'tail_order');
  if(top.chainMarkBefore!==0)fail({entry_finished:top.chainMarkBefore},'tail_order');
  if(!call.chainReceiver.equals(top.chainReceiver))fail(identity(top.chainReceiver,call.chainReceiver),'tail_order');
  const pending=call.chainReceiver.add(0x200).readU8();if(pending!==0)fail({actual_key:0x200,entry_result:0,return_result:pending},'tail_order');
  for(let offset=0x1f2;offset<=0x1f8;offset++){const actual=call.chainReceiver.add(offset).readU8();if(actual!==0)fail({actual_key:offset,entry_result:0,return_result:actual});}
  const enabled=call.chainReceiver.add(0x1fe).readU8();if(enabled!==1)fail({entry_enabled:enabled});
  call.chainDisableActions=0;call.chainAttributesRemoved=0;top.chainUpdate=call;
 }else if(role==='mark_clear_derived'){
  if(!['buff_mark','buff_finish'].includes(parentRole))fail({expected_name:'buff_mark_or_finish',actual_name:parentRole??null});
  if(!call.chainReceiver.equals(top.chainReceiver))fail(identity(top.chainReceiver,call.chainReceiver));
  const derived=call.chainReceiver.add(0x270).readPointer();if(!derived.isNull())fail({actual_key:0x270,actual_alias:atomicShieldWitnessAlias(frame,derived)});
 }else if(role==='target_alive'){
  if(parentRole!=='buff_core'||!call.chainReceiver.equals(top.chainTarget))atomicShieldTotalReject('tail_order');
  call.chainState=call.chainReceiver.add(0x38).readPointer();if(call.chainState.isNull())fail({actual_key:0x38,actual_alias:0});
 }else if(role==='state_running'){
  if(parentRole!=='target_alive'||!call.chainReceiver.equals(top.chainState))atomicShieldTotalReject('tail_order');
  call.chainStateId=call.chainReceiver.add(0x48).readS32();call.chainDictionary=call.chainReceiver.add(0x30).readPointer();call.chainContainsCount=0;
  if(call.chainStateId>0&&call.chainDictionary.isNull())fail({state_id:call.chainStateId,actual_alias:0});
 }else if(role==='state_contains'){
  if(parentRole!=='state_running')fail({expected_name:'state_running',actual_name:parentRole??null},'virtual_unverified');
  if(!call.chainReceiver.equals(top.chainDictionary))fail(identity(top.chainDictionary,call.chainReceiver),'virtual_unverified');
  const key=args[1].toInt32();if(key!==top.chainStateId)fail({expected_key:top.chainStateId,actual_key:key},'virtual_unverified');
  if(top.chainStateId<=0)fail({state_id:top.chainStateId},'virtual_unverified');
  if(!call.chainClass.equals(call.chainDescriptor.klass))fail(identity(call.chainDescriptor.klass,call.chainClass),'virtual_unverified');
  const comparer=call.chainReceiver.add(0x30).readPointer();if(!comparer.isNull())fail({expected_alias:0,actual_alias:atomicShieldWitnessAlias(frame,comparer)},'virtual_unverified');
  call.chainStateId=top.chainStateId;call.chainDefault=atomicShieldStateDefault(args[2],call,'entry');
  if(++top.chainContainsCount!==1)atomicShieldTotalReject('tail_order');
 }else if(role==='target_root_tile'){
  if(parentRole!=='buff_core'||!top.chainAlive||!call.chainReceiver.equals(top.chainTarget))atomicShieldTotalReject('tail_order');
 }else if(role==='target_attributes'){
  if(!call.chainReceiver.equals(frame.scope.target))atomicShieldTotalReject('receiver_changed');
 }else if(role==='attribute_remove'){
  call.chainAttributeBuff=args[1];
  if(parentRole==='buff_update_enabled'){
   if(!args[1].equals(top.chainReceiver)||!top.chainAttributes?.equals(call.chainReceiver))atomicShieldTotalReject('tail_order');
   if(!call.chainReceiver.add(0x10).readPointer().add(0x10).readPointer().isNull())atomicShieldTotalReject('action_unverified');
   for(const off of [0x220,0x228,0x230,0x240,0x248]){const raw=call.chainAttributeBuff.add(off).readU64().toString();if(raw!=='0')fail({actual_key:off,expected_bits:'0',actual_bits:String(BigInt.asIntN(64,BigInt(raw)))});}
   call.chainMaskCount=0;
  }else call.chainFeedback=true;
 }else if(call.chainDescriptor.maskOffset!==undefined){
  const remove=chain.stack.findLast(item=>item.chainDescriptor.role==='attribute_remove');
  if(!remove)fail({status:'unavailable'});
  if(!remove.chainAttributeBuff.equals(call.chainReceiver))fail(identity(remove.chainAttributeBuff,call.chainReceiver));
  const raw=call.chainReceiver.add(call.chainDescriptor.maskOffset).readU64().toString();if(raw!=='0')fail({actual_key:call.chainDescriptor.maskOffset,expected_bits:'0',actual_bits:String(BigInt.asIntN(64,BigInt(raw)))});
  call.chainMaskOwner=remove;
 }
 return true;
}
function atomicShieldStateDefault(method,call,point){
 const frame=call.chainFrame,fail=(role,facts,reason='virtual_unverified')=>atomicShieldScalarReject(frame,call,point,'state_comparer',{requested_role:role,...facts},reason);
 const ascii=(pointer,size)=>{const bytes=Array.from(new Uint8Array(pointer.readByteArray(size))),end=bytes.indexOf(0);
  if(end<0||bytes.slice(0,end).some(byte=>byte<32||byte>126))fail('support.state_metadata',{status:'unavailable',expected_name:'bounded ASCII metadata',actual_name:null});return String.fromCharCode(...bytes.slice(0,end));};
 const classes=atomicShieldTotalMethods.classes,owner=method.add(0x20).readPointer();
 if(!owner.equals(classes.StateDictionary)||!method.readPointer().equals(il.base.add(0x5b148c0)))fail('support.state_contains_method',{
  expected_code:0x5b148c0,actual_code:atomicShieldWitnessRva(method.readPointer()),expected_alias:atomicShieldWitnessAlias(frame,classes.StateDictionary),actual_alias:atomicShieldWitnessAlias(frame,owner)});
 const find=owner.add(0xc0).readPointer().add(0xa8).readPointer();
 if(!find.readPointer().equals(il.base.add(0x5b16750))||!find.add(0x20).readPointer().equals(owner))fail('support.state_find_method',{
  expected_code:0x5b16750,actual_code:atomicShieldWitnessRva(find.readPointer()),expected_alias:atomicShieldWitnessAlias(frame,owner),actual_alias:atomicShieldWitnessAlias(frame,find.add(0x20).readPointer())});
 const getter=find.add(0x20).readPointer().add(0xc0).readPointer().add(0x10).readPointer();
 if(!getter.readPointer().equals(il.base.add(0x4a68a90)))fail('support.state_default_method',{expected_code:0x4a68a90,actual_code:atomicShieldWitnessRva(getter.readPointer())});
 const base=getter.add(0x20).readPointer().add(0xc0).readPointer().readPointer(),instance=base.add(0xb8).readPointer().readPointer();
 if(instance.isNull())fail('support.state_default',{actual_alias:0,status:'unavailable'},'capture_unavailable');
 const klass=instance.readPointer();
 const name=ascii(klass.add(0x10).readPointer(),64),namespace=ascii(klass.add(0x18).readPointer(),64);
 if(name!=='GenericEqualityComparer`1'||namespace!=='System.Collections.Generic')fail('support.state_default_class',{expected_name:'System.Collections.Generic.GenericEqualityComparer`1',actual_name:namespace+'.'+name});
 const equality=klass.add(0x1c8).readPointer(),hash=klass.add(0x1d8).readPointer();
 for(const[slot,mi,rva,name,count]of [[8,equality,0x4c059e0,'Equals',2],[9,hash,0x4c068e0,'GetHashCode',1]]){
  const actualCode=klass.add(0x140+slot*16).readPointer(),actualName=ascii(mi.add(0x18).readPointer(),32),actualCount=mi.add(0x52).readU8(),actualOwner=mi.add(0x20).readPointer();
  if(!actualCode.equals(il.base.add(rva))||!mi.readPointer().equals(il.base.add(rva))||!actualOwner.equals(klass)||actualName!==name||actualCount!==count)
   fail('support.state_default_slot'+slot,{expected_code:rva,actual_code:atomicShieldWitnessRva(actualCode),expected_name:name,actual_name:actualName,
    entry_count:count,return_count:actualCount,expected_alias:atomicShieldWitnessAlias(frame,klass),actual_alias:atomicShieldWitnessAlias(frame,actualOwner)});
 }
 const rgctx=klass.add(0xc0).readPointer(),eqInt=rgctx.add(0x10).readPointer(),hashInt=rgctx.add(0x18).readPointer();
 for(const[mi,rva,kind]of [[eqInt,0x6212cd0,'equals'],[hashInt,0x875bb0,'hash']])if(!mi.readPointer().equals(il.base.add(rva))||!mi.add(0x20).readPointer().equals(classes.Int32))
  fail('support.state_int32_'+kind,{expected_code:rva,actual_code:atomicShieldWitnessRva(mi.readPointer()),expected_alias:atomicShieldWitnessAlias(frame,classes.Int32),actual_alias:atomicShieldWitnessAlias(frame,mi.add(0x20).readPointer())});
 return{instance,klass,equality,hash,eqInt,hashInt,base,getter,find,method};
}
function atomicShieldChainEnumView(iterator,list,call,point){
 const frame=call.chainFrame,fail=(role,facts,reason='virtual_unverified')=>atomicShieldScalarReject(frame,call,point,'enum_state',{requested_role:role,...facts},reason);
 const klass=iterator.readPointer(),owner=atomicShieldTotalMethods.classes.DoubleBufferedList;
 if(!klass.equals(atomicShieldTotalMethods.classes.ForwardEnumerator))fail('support.iterator_class',{expected_alias:atomicShieldWitnessAlias(frame,atomicShieldTotalMethods.classes.ForwardEnumerator),actual_alias:atomicShieldWitnessAlias(frame,klass)});
 for(const[slot,rva]of [[4,0x4bef5e0],[5,0x4bef240],[6,0x4bef3e0]]){const actual=klass.add(0x140+slot*16).readPointer();
  if(!actual.equals(il.base.add(rva)))fail('support.iterator_virtual',{expected_key:slot,actual_key:slot,expected_code:rva,actual_code:atomicShieldWitnessRva(actual)});}
 const items=iterator.add(0x10).readPointer(),callback=iterator.add(0x20).readPointer();
 if(items.isNull()||callback.isNull())fail('support.iterator_inputs',{actual_alias:atomicShieldWitnessAlias(frame,items.isNull()?items:callback)});
 const callbackCode=callback.add(0x18).readPointer(),callbackTarget=callback.add(0x40).readPointer();
 if(!callbackCode.equals(il.base.add(0x5d8b720))||!callbackTarget.equals(list))fail('support.iterator_delegate',{
  expected_code:0x5d8b720,actual_code:atomicShieldWitnessRva(callbackCode),expected_alias:atomicShieldWitnessAlias(frame,list),actual_alias:atomicShieldWitnessAlias(frame,callbackTarget)});
 const mi=callback.add(0x28).readPointer();
 if(mi.isNull()||!mi.add(0x20).readPointer().equals(owner)||!owner.add(0xc0).readPointer().readPointer().equals(owner))fail('support.iterator_method',{
  expected_alias:atomicShieldWitnessAlias(frame,owner),actual_alias:atomicShieldWitnessAlias(frame,mi.isNull()?mi:mi.add(0x20).readPointer())});
 if(!items.readPointer().equals(atomicShieldTotalMethods.classes.NativeBuffList))fail('support.iterator_items',{
  expected_alias:atomicShieldWitnessAlias(frame,atomicShieldTotalMethods.classes.NativeBuffList),actual_alias:atomicShieldWitnessAlias(frame,items.readPointer())});
 const count=items.add(0x18).readS32(),array=items.add(0x10).readPointer();
 if(count<0||count>128||array.isNull()||array.add(0x18).readS32()<count)fail('support.iterator_count',{entry_count:count,actual_alias:atomicShieldWitnessAlias(frame,array)},'capacity');
 const pairs=Array.from({length:count},(_,index)=>({buff:array.add(0x20+16*index).readPointer(),uid:array.add(0x28+16*index).readU32()}));
 return{klass,items,callback,mi,count,pairs,cursor:iterator.add(0x18).readS32(),disposed:iterator.add(0x1c).readU8()};
}
function atomicShieldChainEnumEnter(call,args,top,chain,state){
 const d=call.chainDescriptor;if(d.methodInfoArg===undefined||d.role==='state_contains')return false;
 const frame=call.chainFrame,fail=(facts,reason='tail_order')=>atomicShieldScalarReject(frame,call,'entry','enum_state',facts,reason);
 const mi=args[d.methodInfoArg];if(mi.isNull())fail({requested_role:'support.generic_binding',actual_alias:0},'virtual_unverified');
 const owner=atomicShieldTotalMethods.classes.DoubleBufferedList,role=d.role;
 call.chainMethodInfo=mi;chain.enumerators??=[];
 if(d.genericGate!==undefined){
  const klass=mi.add(0x20).readPointer();
  if(!klass.equals(owner))fail({requested_role:'support.generic_owner',expected_alias:atomicShieldWitnessAlias(frame,owner),actual_alias:atomicShieldWitnessAlias(frame,klass)},'virtual_unverified');
  const closed=klass.add(0xc0).readPointer().readPointer();
  if(!closed.equals(owner))fail({requested_role:'support.generic_owner',expected_alias:atomicShieldWitnessAlias(frame,owner),actual_alias:atomicShieldWitnessAlias(frame,closed)},'virtual_unverified');
  if(!owner.add(0xb8).readPointer().add(d.genericGate).readPointer().isNull())atomicShieldTotalReject('hotfix_unverified');
 }
 if(role==='list_get_enumerator'){
  const parent=top??state.stack.at(-1);
  if(!parent||!['container_valid','block_container'].includes(top?.chainDescriptor.role)&&parent.totalDescriptor?.role!=='buff_container')atomicShieldTotalReject('tail_order');
  atomicShieldChainParent(call,parent);call.chainEnumParent=parent;
  if(!chain.projectList||!call.chainReceiver.equals(chain.projectList)||!call.chainReceiver.readPointer().equals(atomicShieldTotalMethods.classes.SortedDoubleBufferedBuffList))atomicShieldTotalReject('receiver_changed');
  call.chainListDepth=call.chainReceiver.add(0x20).readU16();
 }else if(role==='list_forward_dispose'){
  if(top?.chainDescriptor.role!=='forward_dispose'||!args[1].equals(top.chainReceiver)||!call.chainReceiver.equals(top.chainEnumeration.list)||!mi.equals(top.chainView.mi))atomicShieldTotalReject('tail_order');
  atomicShieldChainParent(call,top);call.chainEnumeration=top.chainEnumeration;call.chainListDepth=call.chainReceiver.add(0x20).readU16();
  if(!call.chainListDepth)fail({requested_role:'support.list_depth',entry_count:call.chainListDepth});
  const disposed=args[1].add(0x1c).readU8();if(disposed!==1)fail({requested_role:'support.iterator_disposed',entry_disposed:disposed});top.chainParentDispose=call;
 }else{
  const enumeration=chain.enumerators.findLast(item=>item.iterator.equals(call.chainReceiver));
  if(!enumeration)atomicShieldTotalReject('tail_order');
  const parent=top??state.stack.at(-1);atomicShieldChainParent(call,parent);call.chainEnumeration=enumeration;
  const klass=mi.add(0x20).readPointer();
  const receiverClass=call.chainReceiver.readPointer();if(!klass.equals(receiverClass))fail({requested_role:'support.generic_receiver',
   expected_alias:atomicShieldWitnessAlias(frame,receiverClass),actual_alias:atomicShieldWitnessAlias(frame,klass)},'virtual_unverified');
  call.chainView=atomicShieldChainEnumView(call.chainReceiver,enumeration.list,call,'entry');
  if(call.chainView.disposed!==0||!call.chainView.items.equals(enumeration.items))fail({requested_role:'support.iterator_state',entry_disposed:call.chainView.disposed,
   expected_alias:atomicShieldWitnessAlias(frame,enumeration.items),actual_alias:atomicShieldWitnessAlias(frame,call.chainView.items)});
  if(['forward_move_next','forward_dispose'].includes(role)&&enumeration.currentReady)fail({requested_role:'support.iterator_current_ready',entry_result:1},'tail_missing');
  if(role==='list_get_current'&&(!enumeration.currentReady||call.chainView.cursor<0||call.chainView.cursor>=call.chainView.count))fail({
   requested_role:'support.iterator_current_ready',entry_result:Number(enumeration.currentReady),entry_cursor:call.chainView.cursor,entry_count:call.chainView.count});
 }
 return true;
}
function atomicShieldChainEnumExit(call,result,chain){
 const d=call.chainDescriptor,role=d.role;if(!call.chainEnum)return false;
 const frame=call.chainFrame,fail=(facts,reason='tail_order')=>atomicShieldScalarReject(frame,call,'leave','enum_state',facts,reason);
 if(d.genericGate!==undefined&&!atomicShieldTotalMethods.classes.DoubleBufferedList.add(0xb8).readPointer().add(d.genericGate).readPointer().isNull())atomicShieldTotalReject('hotfix_unverified');
 if(role==='list_get_enumerator'){
  if(result.isNull())fail({requested_role:'support.iterator_return',actual_alias:0});
  const depth=call.chainReceiver.add(0x20).readU16();if(depth!==call.chainListDepth+1)fail({requested_role:'support.list_depth',entry_count:call.chainListDepth,return_count:depth});
  const view=atomicShieldChainEnumView(result,call.chainReceiver,call,'leave');
  if(view.cursor!==-1||view.disposed!==0)fail({requested_role:'support.iterator_initial',entry_cursor:view.cursor,entry_disposed:view.disposed});
  const items=call.chainReceiver.add(0x18).readPointer();if(!view.items.equals(items))fail({requested_role:'support.iterator_items',
   expected_alias:atomicShieldWitnessAlias(frame,items),actual_alias:atomicShieldWitnessAlias(frame,view.items)});
  if(chain.enumerators.length>=64)atomicShieldTotalReject('capacity');
  chain.enumerators.push({iterator:result,list:call.chainReceiver,items:view.items,owner:call.chainEnumParent,currentReady:false});
  call.chainEnumParent.chainEnumCount=(call.chainEnumParent.chainEnumCount??0)+1;
 }else if(role==='list_forward_dispose'){
  const depth=call.chainReceiver.add(0x20).readU16();if(depth!==call.chainListDepth-1)fail({requested_role:'support.list_depth',entry_count:call.chainListDepth,return_count:depth});
 }else{
  const view=atomicShieldChainEnumView(call.chainReceiver,call.chainEnumeration.list,call,'leave'),before=call.chainView;
  if(!view.items.equals(before.items)||view.count!==before.count)fail({requested_role:'support.iterator_items',entry_count:before.count,return_count:view.count,
   expected_alias:atomicShieldWitnessAlias(frame,before.items),actual_alias:atomicShieldWitnessAlias(frame,view.items)},'receiver_changed');
  const changed=view.pairs.findIndex((pair,index)=>!pair.buff.equals(before.pairs[index].buff)||pair.uid!==before.pairs[index].uid);
  if(changed>=0)fail({requested_role:'support.iterator_pair',expected_key:changed,actual_key:changed,
   expected_uid:before.pairs[changed].uid,actual_uid:view.pairs[changed].uid,
   expected_alias:atomicShieldWitnessAlias(frame,before.pairs[changed].buff),actual_alias:atomicShieldWitnessAlias(frame,view.pairs[changed].buff)},'receiver_changed');
  if(role==='forward_move_next'){
   const b=result.toInt32()&255;
   if(view.cursor!==before.cursor+1||b!==Number(view.cursor<view.count)||view.disposed!==0)
    atomicShieldScalarReject(call.chainFrame,call,'leave','enum_state',{requested_role:'support.iterator_move',entry_count:before.count,return_count:view.count,
     entry_cursor:before.cursor,return_cursor:view.cursor,entry_disposed:before.disposed,return_disposed:view.disposed,return_result:b},'tail_order');
   call.chainEnumeration.currentReady=!!b;
  }else if(role==='list_get_current'){
   const pair=view.pairs[view.cursor],out=call.chainArgs[0];
   if(view.cursor!==before.cursor||view.disposed!==0||!out.readPointer().equals(pair.buff)||out.add(8).readU32()!==pair.uid)
    atomicShieldScalarReject(call.chainFrame,call,'leave','enum_state',{requested_role:'support.iterator_current',entry_cursor:before.cursor,return_cursor:view.cursor,
     entry_disposed:before.disposed,return_disposed:view.disposed,expected_uid:pair.uid,actual_uid:out.add(8).readU32(),expected_alias:atomicShieldWitnessAlias(call.chainFrame,pair.buff),actual_alias:atomicShieldWitnessAlias(call.chainFrame,out.readPointer())},'receiver_changed');
   call.chainEnumeration.current=pair;call.chainEnumeration.currentReady=false;
  }else if(role==='forward_dispose'){
   if(view.disposed!==1||!call.chainParentDispose?.chainClosed)atomicShieldScalarReject(call.chainFrame,call,'leave','enum_state',{
    requested_role:'support.iterator_dispose',entry_disposed:before.disposed,return_disposed:view.disposed,entry_count:Number(!!call.chainParentDispose?.chainClosed)},'tail_order');
   chain.enumerators.splice(chain.enumerators.indexOf(call.chainEnumeration),1);
   call.chainEnumeration.owner.chainEnumClosed=(call.chainEnumeration.owner.chainEnumClosed??0)+1;
  }
 }
 return true;
}
function atomicShieldChainHelperExit(call,result){
 const d=call.chainDescriptor,role=d.role,parent=call.chainHelperParent,p=parent?.chainDescriptor?.role;
 if(!call.chainHelper)return false;
 const r=call.chainReceiver,b=result.toInt32()&255,frame=call.chainFrame;
 const fail=(facts,reason='action_unverified')=>atomicShieldScalarReject(frame,call,'leave','finish_state',{requested_role:'support.'+role,...facts},reason);
 const identity=(expected,actual)=>({expected_alias:atomicShieldWitnessAlias(frame,expected),actual_alias:atomicShieldWitnessAlias(frame,actual)});
 if(role==='buff_context'||role==='container_context'){
  const child=role==='buff_context'?'container_context':'controller_context';
  if(call.chainHelperCounts?.[child]!==1)fail({entry_count:1,return_count:call.chainHelperCounts?.[child]??0},'receiver_changed');
  if(!call.chainChildContext)fail({status:'unavailable'},'receiver_changed');
  if(!result.equals(call.chainChildContext))fail(identity(call.chainChildContext,result),'receiver_changed');
  parent.chainChildContext=result;if(p==='buff_core')parent.chainContext=result;
 }else if(role==='controller_context'){
  if(result.isNull())fail({actual_alias:0},'receiver_changed');
  const expected=r.add(0x88).readPointer();if(!result.equals(expected))fail(identity(expected,result),'receiver_changed');
  const klass=result.readPointer();if(!klass.equals(atomicShieldTotalMethods.classes.Context))fail(identity(atomicShieldTotalMethods.classes.Context,klass),'receiver_changed');
  parent.chainChildContext=result;if(p==='buff_core'&&parent.chainContext&&!parent.chainContext.equals(result))fail(identity(parent.chainContext,result),'receiver_changed');
 }else if(role==='buff_owner'||role==='container_owner'){
  const expected=role==='buff_owner'?call.chainChildOwner:r.add(0x10).readPointer();
  if(role==='buff_owner'&&call.chainHelperCounts?.container_owner!==1)fail({entry_count:1,return_count:call.chainHelperCounts?.container_owner??0},'tail_missing');
  if(!expected)fail({status:'unavailable'},'receiver_changed');
  if(!result.equals(expected))fail(identity(expected,result),'receiver_changed');
  if(!result.equals(frame.scope.target))fail(identity(frame.scope.target,result),'receiver_changed');
  parent.chainChildOwner=result;if(p==='buff_core')parent.chainTarget=result;
 }else if(role==='buff_source'){
  const source=r.add(0x18).readPointer();
  if(source.isNull())fail({actual_alias:0},'identity_changed');
  const native=source.add(0x10).readPointer();if(native.isNull())fail({actual_alias:0,actual_key:0x10},'identity_changed');
  const fresh=source.add(0x18).readU32(),cached=r.add(0x20).readU32();
  if(fresh!==cached)fail({expected_uid:cached,actual_uid:fresh},'identity_changed');
  if(!result.equals(source))fail(identity(source,result),'identity_changed');
  if(p==='buff_core')parent.chainSource=result;
 }else if(role==='buff_uid'){
  const actual=result.toInt32()>>>0,expected=r.add(0x218).readU32();
  if(actual!==expected)fail({expected_uid:expected,actual_uid:actual},'identity_changed');
  if(p==='buff_actions'){parent.chainUidCount=(parent.chainUidCount??0)+1;if(parent.chainUid!==undefined&&parent.chainUid!==actual)fail({expected_uid:parent.chainUid,actual_uid:actual},'identity_changed');parent.chainUid=actual;}
 }else if(role==='buff_is_finished'){
  const executing=r.add(0x1f9).readU8();if(executing!==0)fail({actual_key:0x1f9,entry_result:0,return_result:executing});
  if(![0,1].includes(b))fail({return_result:b});
  const finished=r.add(0x1fa).readU8();if(b!==finished)fail({entry_finished:finished,return_result:b});
  parent.chainFinished=!!b;
 }else if(role==='buff_is_enabled'){
  if(![0,1].includes(b))fail({return_result:b});
  const enabled=r.add(0x1fe).readU8();if(b!==enabled)fail({entry_enabled:enabled,return_result:b});parent.chainEnabled=!!b;
 }else if(role==='buff_finished_or_disabled'){
  if(![0,1].includes(b)||call.chainFinished===undefined||b!==Number(call.chainFinished||!call.chainEnabled)||
    call.chainHelperCounts?.buff_is_finished!==1||(call.chainHelperCounts?.buff_is_enabled??0)!==Number(!call.chainFinished))fail({return_result:b,
     ...(call.chainFinished===undefined?{status:'unavailable'}:{entry_finished:Number(call.chainFinished),entry_count:call.chainHelperCounts?.buff_is_finished??0,
       return_count:call.chainHelperCounts?.buff_is_enabled??0}),...(call.chainEnabled===undefined?{}:{entry_enabled:Number(call.chainEnabled)})});
 }else if(role==='container_valid'){
  if(call.chainEnumCount!==1||call.chainEnumClosed!==1||![0,1].includes(b))fail({entry_count:call.chainEnumCount??0,return_count:call.chainEnumClosed??0,return_result:b},'tail_missing');
 }else if(role==='target_alive'){
  if(call.chainHelperCounts?.state_running!==1||call.chainRunning===undefined)fail({entry_count:1,return_count:call.chainHelperCounts?.state_running??0,status:'unavailable'});
  const expected=Number(call.chainRunning&&r.add(0x40).readS64()>0);
  if(b!==expected||![0,1].includes(b))fail({entry_result:expected,return_result:b});parent.chainAlive=!!b;
 }else if(role==='state_running'){
  if(call.chainReceiver.add(0x48).readS32()!==call.chainStateId||!call.chainReceiver.add(0x30).readPointer().equals(call.chainDictionary)||
    ![0,1].includes(b)||call.chainContainsCount!==Number(call.chainStateId>0)||b!==(call.chainStateId>0?call.chainContainsResult:0))
   atomicShieldScalarReject(call.chainFrame,call,'leave','state_branch',{state_id:call.chainStateId,state_id_after:call.chainReceiver.add(0x48).readS32(),
    entry_count:call.chainContainsCount,return_count:Number(call.chainStateId>0),entry_result:call.chainContainsResult??0,return_result:b,
    expected_alias:atomicShieldWitnessAlias(call.chainFrame,call.chainDictionary),actual_alias:atomicShieldWitnessAlias(call.chainFrame,call.chainReceiver.add(0x30).readPointer())});
  parent.chainRunning=!!b;
 }else if(role==='state_contains'){
  const closing=atomicShieldStateDefault(call.chainArgs[2],call,'leave');
  if(![0,1].includes(b))fail({return_result:b},'virtual_unverified');
  const comparer=r.add(0x30).readPointer();if(!comparer.isNull())fail({expected_alias:0,actual_alias:atomicShieldWitnessAlias(frame,comparer)},'virtual_unverified');
  const changed=Object.keys(closing).find(key=>!closing[key].equals(call.chainDefault[key]));
  if(changed)fail({expected_name:changed,...identity(call.chainDefault[changed],closing[changed])},'virtual_unverified');
  parent.chainContainsResult=b;
 }else if(role==='target_root_tile'){
  const expected=r.add(0x398).readPointer();if(!result.equals(expected))fail(identity(expected,result),'receiver_changed');parent.chainTile=result;
 }else if(role==='context_begin'){
  if(!result.equals(r))fail(identity(r,result),'receiver_changed');
 }else if(role.startsWith('context_set_'))parent.chainSetDone.add(role);
 else if(role==='target_attributes'){
  if(result.isNull())fail({actual_alias:0},'receiver_changed');
  const expected=r.add(0xb0).readPointer();if(!result.equals(expected))fail(identity(expected,result),'receiver_changed');parent.chainAttributes=result;
 }else if(role==='attribute_remove'&&!call.chainFeedback){
  if(call.chainMaskCount!==5)fail({entry_count:5,return_count:call.chainMaskCount??0},'tail_missing');parent.chainAttributesRemoved++;
 }else if(d.maskOffset!==undefined){const raw=BigInt(result.toString());if(raw!==0n)fail({expected_bits:'0',actual_bits:String(BigInt.asIntN(64,raw))});call.chainMaskOwner.chainMaskCount=(call.chainMaskOwner.chainMaskCount??0)+1;
 }else if(role==='buff_update_enabled'){
  const enabled=r.add(0x1fe).readU8();if(enabled!==0)fail({return_enabled:enabled});
  for(const [key,expected,actual]of [['disable_actions',1,call.chainDisableActions],['attributes_removed',1,call.chainAttributesRemoved],
   ['buff_owner',2,call.chainHelperCounts?.buff_owner],['target_attributes',1,call.chainHelperCounts?.target_attributes],['attribute_remove',1,call.chainHelperCounts?.attribute_remove]])
   if(actual!==expected)fail({expected_name:key,entry_count:expected,return_count:actual??0});
 }
 return true;
}
function atomicShieldChainEnter(call,args,descriptor){
 call.chainDescriptor=descriptor;call.tid=call.threadId;
 const frame=atomicShieldTotalCurrent(call.tid);if(!frame)return;
 call.chainFrame=frame;const state=frame.shieldTotalState,chain=state.chain;
 if(descriptor.diagnosticOnly){atomicShieldTotalFail(frame,'action_unverified','action_util',null,atomicShieldTotalClassIndices.get(descriptor.klass.toString()));return;}
 if(!state||frame.shieldTotalCapture.reason)return;
 try{
  if(descriptor.methodInfoArg!==undefined){
   if(descriptor.role==='state_contains'&&chain.stack.at(-1)?.chainDescriptor.role!=='state_running'){call.chainIgnored=true;return;}
   const binding=probeAdapter.captureAuthorityRead?.('support.generic_binding',()=>args[descriptor.methodInfoArg].add(0x20).readPointer());
   if(!binding?.available)atomicShieldTotalReject('capture_unavailable');
   if(!binding.value.equals(descriptor.klass)){call.chainIgnored=true;return;}
   if(descriptor.role==='state_contains'){
    const receiver=probeAdapter.captureAuthorityRead?.('support.generic_receiver',()=>args[0].readPointer());
    if(!receiver?.available)atomicShieldTotalReject('capture_unavailable');
    if(!receiver.value.equals(descriptor.klass)){call.chainIgnored=true;return;}
   }
  }
  atomicShieldChainNative(call);call.chainWhen=atomicShieldChainClock(call);
  atomicShieldTotalGuard(descriptor.klass,descriptor.hotfix);
  call.chainArgs=Array.from({length:descriptor.argCount},(_,i)=>args[i]);
  const role=descriptor.role,top=chain.stack.at(-1),block=chain.blocks.at(-1);
  if(descriptor.receiverArg!==undefined){
   call.chainReceiver=args[descriptor.receiverArg];if(call.chainReceiver.isNull())atomicShieldTotalReject('receiver_changed');
   call.chainClass=call.chainReceiver.readPointer();
   if(descriptor.slot!==undefined){const actual=call.chainClass.add(0x140+descriptor.slot*16).readPointer();
    if(!actual.equals(descriptor.address))atomicShieldScalarReject(frame,call,'entry',descriptor.key==='ForwardEnumerator'?'enum_state':'identity_state',{
     requested_role:'support.receiver_virtual',expected_key:descriptor.slot,actual_key:descriptor.slot,expected_code:descriptor.rva,actual_code:atomicShieldWitnessRva(actual)},'virtual_unverified');}
  }
  atomicShieldChainLocalGuard(call);
  if(descriptor.modifierArg!==undefined){
   call.chainModifier=args[descriptor.modifierArg];atomicShieldTotalIdentity(frame,call.chainModifier,call.chainWhen,true);
   call.chainModifierBytes=atomicShieldChainBytes(call.chainModifier,0x98);
  }
  if(descriptor.key==='Buff'){
   call.chainBuffUid=call.chainReceiver.add(0x218).readU32();
   if(descriptor.localScope){
    // These proven getters do not read key content; full parents still own
    // that label. This local fact retains the key pointer and fresh UID.
    call.chainBuffKeyPointer=call.chainReceiver.add(0x208).readPointer();
    if(!call.chainBuffUid||call.chainBuffKeyPointer.isNull())atomicShieldTotalReject('receiver_changed');
   }else{
    call.chainBuffKey=str(call.chainReceiver.add(0x208).readPointer());
    if(!call.chainBuffUid||!call.chainBuffKey||call.chainBuffKey.length>200)atomicShieldTotalReject('receiver_changed');
   }
  }
  call.chainEnum=atomicShieldChainEnumEnter(call,args,top,chain,state);
  call.chainHelper=!call.chainEnum&&atomicShieldChainHelperEnter(call,top,chain,state,args);
  if(call.chainHelper||call.chainEnum){/* Finite own helper checks above; closure below is shared. */}
  else if(role==='block_notify'){
   if(!block||block.totalExpectedLocal===undefined||!call.chainReceiver.equals(frame.scope.target))atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,block);
   const expected=block.totalBlockEntryBytes.slice(),reason=block.totalBlockNodeBytes[0x1b]?4:3;
   atomicShieldChainWrite(expected,0x50,block.totalExpectedLocal);atomicShieldChainWrite(expected,0x64,0,4);atomicShieldChainWrite(expected,0x70,reason,4);
   atomicShieldRequireCopy(frame,call,'entry','block_notify_copyback',expected,call.chainModifierBytes);
   call.chainBlock=block;call.chainExpectedModifier=call.chainModifierBytes;call.chainContainerCount=0;
   block.totalNotifyCount=(block.totalNotifyCount??0)+1;
  }else if(role==='block_container'){
   if(top?.chainDescriptor.role!=='block_notify'||!call.chainModifier.equals(top.chainModifier))atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,top);call.chainOwner=top;call.chainExpectedModifier=call.chainModifierBytes;top.chainContainerCount++;
   if(state.container&&!call.chainReceiver.equals(state.container))atomicShieldTotalReject('receiver_changed');
  }else if(role==='block_buff'){
   if(top?.chainDescriptor.role!=='block_container'||!call.chainModifier.equals(top.chainModifier))atomicShieldTotalReject('tail_order');
   const enumeration=chain.enumerators?.findLast(item=>item.owner===top);
   if(!enumeration?.current||!enumeration.current.buff.equals(call.chainReceiver)||enumeration.current.uid!==call.chainBuffUid)atomicShieldTotalReject('receiver_changed');
   atomicShieldChainParent(call,top);call.chainOwner=top;call.chainExpectedModifier=call.chainModifierBytes;
   atomicShieldRequireCopy(frame,call,'entry','block_buff_copyback',top.chainExpectedModifier,call.chainModifierBytes);
  }else if(role==='buff_finish'){
   // OnFinish owns no Modifier argument. Its Context/Snapshot domain remains
   // detached even when the callback happens inside this damage root.
   if(top?.chainDescriptor.role!=='container_finish'||!call.chainReceiver.equals(top.chainFinishBuff)||args[1].toInt32()!==top.chainFinishArg)atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,top);call.chainOwner={kind:'detached',buff:call.chainReceiver};
   call.chainFinishBefore=call.chainReceiver.add(0x1fb).readU8();call.chainFinishActions=0;
  }else if(role==='container_check_finished'){
   const owner=top?.chainDescriptor.role==='block_container'?top:state.stack.at(-1);
   if(!(top?.chainDescriptor.role==='block_container'||owner?.totalDescriptor.role==='buff_container')||!call.chainReceiver.equals(state.container))atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,owner);
   if(chain.contexts.some(lease=>lease.owner===owner))atomicShieldTotalReject('tail_order');
   call.chainContainerOwner=owner;
  }else if(role==='container_remove_finished'){
   if(top?.chainDescriptor.role!=='container_check_finished'||!call.chainReceiver.equals(top.chainReceiver))atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,top);call.chainFinishBuff=args[1];
  }else if(role==='container_finish'){
   if(top?.chainDescriptor.role!=='container_remove_finished'||!call.chainReceiver.equals(top.chainReceiver)||!args[1].equals(top.chainFinishBuff)||args[2].toInt32()!==1||args[3].toInt32()!==1||args[4].toInt32()!==0)atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,top);call.chainFinishBuff=args[1];call.chainFinishArg=args[4].toInt32();
  }else if(role==='finish_execute'){
   const dispatch=state.stack.at(-1);
   if(dispatch?.totalDescriptor.role!=='action_dispatch'||dispatch.totalActionKind!=='finish'||!call.chainReceiver.equals(dispatch.totalNode)||!args[3].equals(dispatch.totalSnapshot))atomicShieldTotalReject('action_unverified');
   atomicShieldChainParent(call,dispatch);call.chainOwner=dispatch;call.chainModifierBytes=atomicShieldChainBytes(args[3].add(0x20),0x98);
   call.chainFinishBuff=args[3].add(0x10).readPointer();call.chainMarkCount=0;
   if(call.chainReceiver.add(0x10).readU8()!==0||call.chainReceiver.add(0x11).readU8()!==0)atomicShieldTotalReject('action_unverified');
  }else if(role==='buff_mark'){
   call.chainMarkBefore=call.chainReceiver.add(0x1fa).readU8();call.chainMarkParent=top?.chainDescriptor.role==='finish_execute'?top:null;
   if(call.chainMarkParent){
    atomicShieldChainParent(call,top);if(!call.chainReceiver.equals(top.chainFinishBuff)||args[1].toInt32()!==0)atomicShieldTotalReject('action_unverified');
    top.chainMarkCount++;
   }else if(call.chainMarkBefore!==1||top?.chainDescriptor.role!=='container_finish'||!call.chainReceiver.equals(top.chainFinishBuff))atomicShieldTotalReject('action_unverified');
   else atomicShieldChainParent(call,top);
  }else if(role==='buff_actions'){
   call.chainEvent=args[descriptor.eventArg].toInt32();
   if(args[3].toInt32()!==1)atomicShieldTotalReject('action_unverified');
   call.chainReentry=atomicShieldChainReentry(call.chainReceiver,call.chainEvent,call,'entry');
   if(call.chainReentry.limited&&call.chainReentry.depths.bytes[call.chainEvent]>=call.chainReentry.limits.bytes[call.chainEvent])
    atomicShieldScalarReject(frame,call,'entry','reentry_state',{event_code:call.chainEvent,entry_enabled:call.chainReentry.enabled,entry_limit:call.chainReentry.limits.bytes[call.chainEvent],entry_depth:call.chainReentry.depths.bytes[call.chainEvent]});
   if(top?.chainDescriptor.role==='block_buff'){
    if(call.chainEvent!==54||!call.chainReceiver.equals(top.chainReceiver)||top.chainValidatedEvent!==54)atomicShieldTotalReject('action_unverified');
    atomicShieldChainParent(call,top);call.chainOwner={kind:'event54',buff:top.chainReceiver,modifierBytes:top.chainModifierBytes,callback:top};
   }else if(top?.chainDescriptor.role==='buff_finish'){
    if(call.chainEvent!==1||!call.chainReceiver.equals(top.chainReceiver))atomicShieldTotalReject('action_unverified');
    atomicShieldChainParent(call,top);call.chainOwner=top.chainOwner;top.chainFinishActions++;
   }else if(top?.chainDescriptor.role==='buff_update_enabled'){
    if(call.chainEvent!==25||!call.chainReceiver.equals(top.chainReceiver))atomicShieldTotalReject('action_unverified');
    atomicShieldChainParent(call,top);call.chainOwner={kind:'detached',buff:call.chainReceiver};top.chainDisableActions++;
   }else if(top?.chainDescriptor.role==='buff_mark'){
    if(call.chainEvent!==111||!call.chainReceiver.equals(top.chainReceiver)||top.chainValidatedEvent!==111)atomicShieldTotalReject('action_unverified');
    atomicShieldChainParent(call,top);call.chainOwner={kind:'detached',buff:call.chainReceiver};
   }else{
    const owner=chain.buffOwner;
    if(call.chainEvent!==10||!owner||!call.chainReceiver.equals(owner.totalBuffReceiver)||owner.chainValidatedEvent!==10)atomicShieldTotalReject('action_unverified');
    atomicShieldChainParent(call,owner);call.chainOwner={kind:'root_buff',buff:call.chainReceiver,modifierBytes:owner.totalBuffEntryBytes,callback:owner};
   }
  }else if(role==='buff_core'){
   if(top?.chainDescriptor.role!=='buff_actions'||!call.chainReceiver.equals(top.chainReceiver)||args[descriptor.eventArg].toInt32()!==top.chainEvent||args[4].toInt32()!==top.chainEvent||args[3].toInt32()!==1)atomicShieldTotalReject('action_unverified');
   call.chainReentry=atomicShieldChainReentry(call.chainReceiver,top.chainEvent,call,'entry');
   atomicShieldRequireReentry(frame,call,'entry',top.chainReentry,call.chainReentry,top.chainReentry.limited?1:0);
   atomicShieldChainParent(call,top);call.chainEvent=top.chainEvent;call.chainOwner=top.chainOwner;call.chainCoreParent=top;call.chainSnapshotCount=0;
   if(top.chainCoreCount)atomicShieldTotalReject('action_unverified');top.chainCoreCount=1;
  }else if(role==='context_snapshot'){
   if(top?.chainDescriptor.role!=='buff_core')atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,top);call.chainCore=top;
   if(!top.chainContext?.equals(call.chainReceiver)||!top.chainBegin?.chainClosed||!top.chainSetDone||
     !['context_set_buff','context_set_source','context_set_target',...(top.chainAlive?['context_set_tile']:[])].every(role=>top.chainSetDone.has(role)))atomicShieldTotalReject('tail_missing');
   const lease=chain.contexts.findLast(item=>item.context.equals(call.chainReceiver));
   if(top.chainOwner.kind!=='detached'&&!lease)atomicShieldTotalReject('action_unverified');
   call.chainContextLease=lease??null;
  }else if(role==='context_modifier'){
   call.chainGuard=args[0];call.chainContext=call.chainGuard.readPointer();
   if(call.chainContext.isNull()||!call.chainContext.readPointer().equals(atomicShieldTotalMethods.classes.Context))atomicShieldTotalReject('receiver_changed');
   const parent=top?.chainDescriptor.role==='block_container'?top:state.stack.at(-1);
   if(!(top?.chainDescriptor.role==='block_container'||parent?.totalDescriptor.role==='buff_container'))atomicShieldTotalReject('tail_order');
   if(!parent.chainBegin?.chainClosed||!parent.chainBegin.chainReceiver.equals(call.chainContext))atomicShieldTotalReject('tail_missing');
   atomicShieldChainParent(call,parent);
   call.chainContextOwner=parent;
   const expected=top?.chainDescriptor.role==='block_container'?top.chainExpectedModifier:state.originalBytes;
   atomicShieldRequireCopy(frame,call,'entry','context_modifier_input',expected,call.chainModifierBytes);
  }else if(role==='context_dispose'){
   call.chainGuard=args[0];call.chainContext=call.chainGuard.readPointer();
   if(top?.chainDescriptor.role==='buff_core'){
    if(!top.chainCoreGuard?.equals(call.chainGuard)||!top.chainContext?.equals(call.chainContext))atomicShieldTotalReject('tail_order');
    atomicShieldChainParent(call,top);call.chainCore=top;
   }
   call.chainContextLease=chain.contexts.find(item=>item.guard.equals(call.chainGuard))??null;
   if(call.chainContextLease&&!call.chainContextLease.context.equals(call.chainContext))atomicShieldTotalReject('receiver_changed');
  }else if(role==='effect'){
   if(!block)atomicShieldTotalReject('tail_order');atomicShieldChainParent(call,block);
   call.chainBlock=block;block.totalEffectCount=(block.totalEffectCount??0)+1;
   call.chainTarget=args[descriptor.targetArg];call.chainSource=args[descriptor.sourceArg];
   if(!call.chainTarget.equals(frame.scope.target))atomicShieldTotalReject('receiver_changed');
  }else if(role==='effect_direction'){
   if(top?.chainDescriptor.role!=='effect')atomicShieldTotalReject('tail_order');atomicShieldChainParent(call,top);
   call.chainTarget=args[descriptor.targetArg];call.chainSource=args[descriptor.sourceArg];
   if(!call.chainTarget.equals(top.chainTarget)||!call.chainSource.equals(top.chainSource))atomicShieldTotalReject('receiver_changed');
   call.chainOwner=top;top.chainDirectionCount=(top.chainDirectionCount??0)+1;call.chainIgnoreCount=0;
   // Source effect hooks are a separate virtual domain. They remain unknown
   // until their own exact implementation and input receipt are available.
   if(!call.chainSource.isNull())atomicShieldTotalReject('virtual_unverified');
  }else if(role==='effect_ignore'){
   if(top?.chainDescriptor.role!=='effect_direction'||!call.chainReceiver.equals(top.chainTarget))atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,top);call.chainOwner=top;top.chainIgnoreCount++;call.chainGetterCount=0;call.chainAnimatorCount=0;
  }else if(role==='effect_animator'){
   if(top?.chainDescriptor.role!=='effect_ignore'||!top.chainAnimator?.equals(call.chainReceiver))atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,top);call.chainOwner=top;top.chainAnimatorCount++;
   if(descriptor.key==='EmptyAnimator'&&!call.chainReceiver.add(0x68).readPointer().isNull())atomicShieldTotalReject('virtual_unverified');
  }else if(role==='buff_valid'){
   call.chainEvent=args[descriptor.eventArg].toInt32();
   const parent=top??chain.buffOwner;
   const event=top?.chainDescriptor.role==='container_valid'?top.chainArgs[1].toInt32():top?.chainDescriptor.role==='block_buff'?54:top?.chainDescriptor.role==='buff_mark'?111:10;
   if(!parent||![10,54,111].includes(call.chainEvent)||call.chainEvent!==event||parent.chainReceiver&&!parent.chainReceiver.equals(call.chainReceiver)&&top?.chainDescriptor.role!=='container_valid')atomicShieldTotalReject('tail_order');
   atomicShieldChainParent(call,parent);call.chainValidParent=parent;
  }else atomicShieldTotalReject('action_unverified');
  if(chain.stack.length>=64)atomicShieldTotalReject('capacity');chain.stack.push(call);call.chainEntered=true;
 }catch(error){atomicShieldTotalCaught(frame,error,atomicShieldChainStage(descriptor.role),'capture_unavailable',call,'entry');}
}
function atomicShieldChainExit(call,result){
 const frame=call.chainFrame;if(!frame||!call.chainEntered)return;
 const state=frame.shieldTotalState,chain=state.chain,d=call.chainDescriptor,role=d.role;
 try{
  if(chain.stack.at(-1)!==call)atomicShieldTotalReject('tail_order');
  const end=atomicShieldChainClock(call);atomicShieldTotalGuard(d.klass,d.hotfix);
  atomicShieldChainLocalGuard(call);
  if(!sameMitigationTime(call.chainWhen,end))atomicShieldTotalReject('clock_changed');
  if(call.chainReceiver&&!call.chainReceiver.readPointer().equals(call.chainClass))atomicShieldTotalReject('receiver_changed');
  if(d.key==='Buff'&&(call.chainReceiver.add(0x218).readU32()!==call.chainBuffUid||
     (d.localScope?!call.chainReceiver.add(0x208).readPointer().equals(call.chainBuffKeyPointer):str(call.chainReceiver.add(0x208).readPointer())!==call.chainBuffKey)))atomicShieldTotalReject('receiver_changed');
  if(call.chainModifier)atomicShieldTotalIdentity(frame,call.chainModifier,end,true);
  if(atomicShieldChainEnumExit(call,result,chain)||atomicShieldChainHelperExit(call,result)){/* Owned helper result, never a trace-derived receipt. */}
  else if(role==='context_modifier'){
   if(!call.chainGuard.readPointer().equals(call.chainContext))atomicShieldTotalReject('aggregate_changed');
   atomicShieldRequireCopy(frame,call,'leave','context_modifier_return',call.chainModifierBytes,atomicShieldChainBytes(call.chainModifier,0x98));
   const previous=chain.contexts.find(item=>item.guard.equals(call.chainGuard));
   if(previous){if(previous.owner!==call.chainContextOwner)atomicShieldTotalReject('tail_order');previous.modifierBytes=call.chainModifierBytes;previous.context=call.chainContext;}
   else{if(chain.contexts.length>=64)atomicShieldTotalReject('capacity');chain.contexts.push({guard:call.chainGuard,context:call.chainContext,modifierBytes:call.chainModifierBytes,owner:call.chainContextOwner});}
  }else if(role==='context_dispose'){
   if(!call.chainGuard.readPointer().equals(call.chainContext))atomicShieldTotalReject('receiver_changed');
   if(call.chainContextLease){const index=chain.contexts.indexOf(call.chainContextLease);
    if(chain.contexts.slice(index+1).some(lease=>lease.context.equals(call.chainContext)))atomicShieldTotalReject('tail_order');chain.contexts.splice(index,1);}
   if(call.chainCore)call.chainCore.chainDisposed=true;
  }else if(role==='context_snapshot'){
   const bytes=atomicShieldChainBytes(call.chainArgs[0],0x100),mod=bytes.slice(0x20,0xb8);
   if(call.chainContextLease)atomicShieldRequireCopy(frame,call,'leave','context_snapshot_copy',call.chainContextLease.modifierBytes,mod);
   const core=call.chainCore;if(core.chainSnapshotCount++)atomicShieldTotalReject('action_unverified');
   const out=call.chainArgs[0];
   if(!out.readPointer().equals(core.chainSource)||!out.add(8).readPointer().equals(core.chainTarget)||!out.add(0x10).readPointer().equals(core.chainReceiver))atomicShieldTotalReject('receiver_changed');
   core.chainSeed={bytes,modifierBytes:mod,context:call.chainReceiver};
  }else if(role==='buff_core'){
   atomicShieldRequireReentry(frame,call,'leave',call.chainReentry,atomicShieldChainReentry(call.chainReceiver,call.chainEvent,call,'leave'));
   const output=atomicShieldChainBytes(call.chainArgs[0],0x100);
   const helpers={buff_context:1,context_begin:1,context_set_buff:1,buff_source:2,context_set_source:1,buff_owner:call.chainAlive?4:3,
    context_set_target:1,target_alive:1,controller_context:1,target_root_tile:Number(call.chainAlive),context_set_tile:Number(call.chainAlive)};
   if(Object.entries(helpers).some(([role,count])=>(call.chainHelperCounts?.[role]??0)!==count))atomicShieldTotalReject('tail_missing');
   if(!call.chainDisposed)atomicShieldTotalReject('action_unverified');
   atomicShieldRequireCopy(frame,call,'leave','core_action_output',call.chainActionOutput,output,'action_unverified','snapshot');
   call.chainCoreParent.chainOutput=output;call.chainCoreParent.chainHolder=call.chainActionHolder;
  }else if(role==='buff_actions'){
   atomicShieldRequireReentry(frame,call,'leave',call.chainReentry,atomicShieldChainReentry(call.chainReceiver,call.chainEvent,call,'leave'));
   const output=atomicShieldChainBytes(call.chainArgs[0],0x100);
   if(call.chainCoreCount!==1||call.chainReentry.limited&&call.chainUidCount!==2)atomicShieldTotalReject('action_unverified');
   atomicShieldRequireCopy(frame,call,'leave','action_output',call.chainOutput,output,'action_unverified','snapshot');
   if(call.chainOwner.callback)call.chainOwner.callback.chainActionResult={bytes:output.slice(0x20,0xb8),holder:call.chainHolder};
  }else if(role==='finish_execute'){
   if((result.toInt32()&255)!==1||call.chainMarkCount!==1)atomicShieldTotalReject('action_unverified');
   atomicShieldRequireCopy(frame,call,'leave','finish_snapshot_unchanged',call.chainModifierBytes,atomicShieldChainBytes(call.chainArgs[3].add(0x20),0x98),'action_unverified');
   call.chainOwner.totalFinishCertified=true;
  }else if(role==='buff_mark'){
   if(call.chainReceiver.add(0x1fa).readU8()!==1||call.chainMarkBefore===0&&(call.chainValidatedEvent!==111||!call.chainUpdate?.chainClosed))atomicShieldTotalReject('action_unverified');
  }else if(role==='buff_finish'){
   const after=call.chainReceiver.add(0x1fb).readU8(),returned=result.toInt32()&255;
   if(after!==1||call.chainFinishActions!==(call.chainFinishBefore?0:1)||returned!==(call.chainFinishBefore?0:1))
    atomicShieldScalarReject(frame,call,'leave','finish_state',{entry_finished:call.chainFinishBefore,return_finished:after,entry_count:call.chainFinishActions,return_count:call.chainFinishBefore?0:1,return_result:returned});
  }else if(role==='block_buff'){
   const output=atomicShieldChainBytes(call.chainModifier,0x98),expected=call.chainActionResult?.bytes??call.chainModifierBytes;
   atomicShieldRequireCopy(frame,call,'leave','block_buff_copyback',expected,output);
   call.chainOwner.chainExpectedModifier=output;
  }else if(role==='block_container'){
   const output=atomicShieldChainBytes(call.chainModifier,0x98);
   atomicShieldRequireCopy(frame,call,'leave','block_container_copyback',call.chainExpectedModifier,output);
   call.chainOwner.chainExpectedModifier=output;
  }else if(role==='block_notify'){
   const output=atomicShieldChainBytes(call.chainModifier,0x98);
   if(call.chainContainerCount!==1)atomicShieldTotalReject('aggregate_changed');
   atomicShieldRequireCopy(frame,call,'leave','block_notify_copyback',call.chainExpectedModifier,output);
   call.chainBlock.totalLocalAfterNotify=output;
  }else if(role==='effect'){
   if(call.chainDirectionCount!==1)atomicShieldTotalReject('tail_missing');
  }else if(role==='effect_direction'){
   if(call.chainIgnoreCount!==1)atomicShieldTotalReject('tail_missing');
  }else if(role==='effect_ignore'){
   if((result.toInt32()&255)!==0||call.chainGetterCount!==2||call.chainAnimatorCount!==1)atomicShieldTotalReject('tail_missing');
  }else if(role==='effect_animator'){
   if((result.toInt32()&255)!==0||d.key==='EmptyAnimator'&&!call.chainReceiver.add(0x68).readPointer().isNull())atomicShieldTotalReject('virtual_unverified');
  }else if(role==='buff_valid'){
   if(![0,1].includes(result.toInt32()&255))atomicShieldTotalReject('action_unverified');
   call.chainValidParent.chainValidatedEvent=call.chainEvent;
  }
 }catch(error){atomicShieldTotalCaught(frame,error,atomicShieldChainStage(role),'capture_unavailable',call,'leave');}
 finally{if(chain.stack.at(-1)===call)chain.stack.pop();call.chainClosed=true;}
}
function atomicShieldChainBindActions(frame,call){
 const core=frame.shieldTotalState.chain.stack.at(-1);
 if(core?.chainDescriptor.role!=='buff_core'){
  // These already-supported neutral helpers own no damage holder. Their
  // existing closure separately proves exact OR/empty work, unchanged raw
  // counters and no Block; it never contributes a layer or repairs a gap.
  const count=atomicShieldTotalActionCount(call.totalActions,call);
  if(count===0||count===1&&atomicShieldTotalActionNode(call.totalActions.add(0x20).readPointer()).kind==='set_flag'){
   call.totalNeutralSnapshot=atomicShieldChainBytes(call.totalSnapshot,0x100,'total.raw_snapshot');return null;
  }
 }
 if(core?.chainDescriptor.role!=='buff_core'||!core.chainSeed||core.chainActionHolder)atomicShieldTotalReject('action_unverified');
 atomicShieldChainParent(call,core);
 const bytes=atomicShieldChainBytes(call.totalSnapshot,0x100,'total.raw_snapshot');
 atomicShieldRequireCopy(frame,call,'entry','action_seed',core.chainSeed.bytes,bytes,'aggregate_changed','snapshot');
 if(!call.totalSnapshot.add(0x10).readPointer().equals(core.chainReceiver))atomicShieldTotalReject('aggregate_changed');
 const holder={raw:atomicShieldChainBits(bytes,0x70),bytes,owner:core.chainOwner,core,snapshot:call.totalSnapshot};
 core.chainActionHolder=holder;call.totalHolder=holder;return holder;
}
function atomicShieldTotalRole(call,args,descriptor){
 atomicShieldChainNative(call);
 call.totalDescriptor=descriptor;call.tid=call.threadId;
 if(descriptor.role==='lua')atomicShieldTotalInvalidateOpen('writer_observed','lua');
 if(descriptor.role==='reset_action'||descriptor.role==='unknown_action_util')atomicShieldTotalInvalidateOpen('action_unverified','action_util',null,call.tid);
 if(descriptor.role==='constructor'||descriptor.role==='assign_modifier')
  atomicShieldTotalInvalidateOpen('writer_observed',descriptor.role,args[descriptor.modifierArg]);
 if(descriptor.role==='action_dispatch'&&args[0].toInt32()!==6)return;
 const frame=atomicShieldTotalCurrent(call.tid);if(!frame)return;
 const state=frame.shieldTotalState;call.totalFrame=frame;
 if(!state||frame.shieldTotalCapture.reason)return;
 const role=descriptor.role,scope=frame.scope;
 // Apply and other helpers also call this getter. The observed direct Unit
 // tail owns the cancellation branch; incidental checks add no authority.
 if(role==='cancel'&&state.stack.at(-1)?.totalDescriptor.role!=='unit'){call.totalFrame=null;return;}
 try{
  call.totalWhen=time();
  if(['lua','reset_action','unknown_action_util'].includes(role))atomicShieldTotalReject(role==='lua'?'writer_observed':'action_unverified');
  if(role==='constructor'||role==='assign_modifier'){
   if(args[descriptor.modifierArg]?.equals(scope.mod))atomicShieldTotalReject('writer_observed');
   call.totalFrame=null;return;
  }
  if(descriptor.modifierArg!==undefined){call.totalModifier=args[descriptor.modifierArg];atomicShieldTotalIdentity(frame,call.totalModifier,call.totalWhen);}
  if(descriptor.receiverArg!==undefined){
   call.totalReceiver=args[descriptor.receiverArg];
   if(!call.totalReceiver||call.totalReceiver.isNull())atomicShieldTotalReject('receiver_changed');
   call.totalClass=call.totalReceiver.readPointer();
   if(descriptor.slot!==undefined&&!call.totalClass.add(0x140+descriptor.slot*16).readPointer().equals(descriptor.address))
    atomicShieldTotalReject('virtual_unverified');
  }
  atomicShieldTotalGuard(descriptor.klass,descriptor.hotfix);
  for(const [key,fields]of Object.entries(descriptor.guards??{}))atomicShieldTotalGuard(atomicShieldTotalMethods.classes[key],fields);
  const top=state.stack.at(-1)?.totalDescriptor.role;
  if(role==='mode_pre'){
   // Apply invokes this gate AFTER _OnApplyingModifier/Unit closes and
   // only when its cancellation check is false. Pure block returns early.
   if(state.stack.length||state.counts.unit!==1||state.cancelled!==false||state.counts.mode_pre)atomicShieldTotalReject('tail_order');
   if(!args[descriptor.targetArg].equals(scope.target))atomicShieldTotalReject('receiver_changed');
  }else if(role==='unit'){
   if(state.stack.length||state.counts.mode_pre||state.counts.unit)atomicShieldTotalReject('tail_order');
   if(!call.totalReceiver.equals(scope.target))atomicShieldTotalReject('receiver_changed');
  }else if(role==='entity'){
   if(top!=='unit'||state.counts.entity||!call.totalReceiver.equals(scope.target))atomicShieldTotalReject('tail_order');
   state.sp=call.totalReceiver.add(0xf8).readPointer();
  }else if(role==='sp'){
   if(top!=='entity'||state.counts.sp||!call.totalReceiver.equals(state.sp))atomicShieldTotalReject('tail_order');
   call.totalSpBytes=atomicShieldChainBytes(call.totalModifier,0x98,'total.raw_modifier');
  }else if(role==='container_getter'){
   if(top!=='entity'){call.totalFrame=null;return;}
   if(state.counts.sp!==1||!call.totalReceiver.equals(scope.target))atomicShieldTotalReject('tail_order');
  }else if(role==='buff_container'){
   if(top!=='entity'||state.counts.container_getter!==1||state.counts.buff_container||!call.totalReceiver.equals(state.container))atomicShieldTotalReject('tail_order');
  }else if(role==='mode_finalize'){
   if(top!=='entity'||state.counts.buff_container!==1||state.buffPending||state.actionPending||state.counts.mode_finalize||
      !args[descriptor.targetArg].equals(scope.target))atomicShieldTotalReject('tail_order');
  }else if(role==='cancel'){
   if(top!=='unit'||state.counts.entity!==1||state.counts.cancel)atomicShieldTotalReject('tail_order');
  }else if(role==='getter'){
   const incidental=atomicShieldChainCurrent(frame,'effect_ignore');
   if(incidental){
    atomicShieldChainParent(call,incidental);
    if(!call.totalReceiver.equals(incidental.chainReceiver))atomicShieldTotalReject('receiver_changed');
    if(state.stack.length>=64)atomicShieldTotalReject('capacity');call.totalIncidentalGetter=incidental;call.totalEntryRaw=null;
    state.stack.push(call);call.totalEntered=true;return;
   }
   if(top!=='unit'||state.cancelled!==false||state.counts.getter||!call.totalReceiver.equals(scope.target))atomicShieldTotalReject('tail_order');
  }else if(role==='animator'){
   if(top!=='unit'||state.counts.getter!==1||state.counts.animator||!call.totalReceiver.equals(state.animator))atomicShieldTotalReject('tail_order');
  }else if(role==='action_util'){
   call.totalSnapshot=args[descriptor.snapshotArg];call.totalActions=args[descriptor.arrayArg];
   const holder=atomicShieldChainReady?atomicShieldChainBindActions(frame,call):null;
   call.totalNullActions=!!holder&&call.totalActions.isNull();
   const count=call.totalNullActions?0:atomicShieldTotalActionCount(call.totalActions,call);
   call.totalActionClasses=atomicDiagnostics?(call.totalNullActions?[]:atomicShieldTotalActionClasses(call.totalActions,count)):null;
   call.totalActionHeader=call.totalNullActions?[]:atomicShieldTotalArrayHeader(call.totalActions);
   call.totalActionNodes=call.totalNullActions?[]:atomicShieldTotalActions(call.totalActions,call);
   call.totalBlackboard=args[2];call.totalSourceType=args[1].toInt32()>>>0;
   call.totalActionCursor=-1;call.totalPrevious=true;
   call.totalEmptyActions=count===0;
   if(!sameMitigationTime(scope.when,call.totalWhen)||!matchesOpeningAutoChessScope(scope,call.totalWhen))atomicShieldTotalReject('clock_changed');
   if(call.totalEmptyActions){
    // Stock RunActions returns true without executing a node when this exact
    // array is empty. It can occur in other Buff events outside OnTakeDamage.
    // Its own captured Snapshot/header must remain unchanged; it cannot
    // authorize a layer, repair an earlier gap or borrow original pointers.
    call.totalActionRaw=fixedBits(call.totalSnapshot.add(0x70).readS64());
    call.totalActionBlocks=frame.shieldTotalCapture.blocks_opened;
    if(call.totalActionRaw!==(holder?.raw??state.raw))atomicShieldTotalReject('aggregate_changed');
   }else{
    const bound=!!holder||state.buffPending&&call.totalSnapshot?.add(0x10).readPointer().equals(atomicShieldBuffScopes.get(call.tid)?.at(-1)?.buff);
    call.totalAuxiliaryFlag=!bound&&count===1&&call.totalActionNodes[0].kind==='set_flag';
    if(!bound&&!call.totalAuxiliaryFlag)atomicShieldTotalReject('action_unverified');
    atomicShieldTotalSourceAllowed(call,call.totalActionNodes[0]);
    if(call.totalAuxiliaryFlag){
     call.totalActionRaw=fixedBits(call.totalSnapshot.add(0x70).readS64());
     call.totalActionStateRaw=state.raw;call.totalActionFlags=call.totalSnapshot.add(0x5c).readU32();
     call.totalActionBlocks=frame.shieldTotalCapture.blocks_opened;
     call.totalActionClosed=frame.shieldTotalCapture.blocks_closed;
    }
   }
   state.actionPending++;
  }else if(role==='action_dispatch'){
   if(args[0].toInt32()!==6){call.totalFrame=null;return;}
   const parent=state.stack.at(-1);
   call.totalNode=args[1];call.totalSnapshot=args[4];
   if(parent?.totalDescriptor.role!=='action_util'||!call.totalSnapshot.equals(parent.totalSnapshot)||
      !args[2].equals(parent.totalBlackboard)||(args[3].toInt32()>>>0)!==parent.totalSourceType)atomicShieldTotalReject('action_unverified');
   const expected=parent.totalActionNodes[parent.totalActionCursor+1],actual=atomicShieldTotalActionNode(call.totalNode);
   if(!expected||!expected.node.equals(call.totalNode)||!expected.klass.equals(actual.klass)||
      !parent.totalPrevious||actual.kind==='skipped'||actual.kind==='set_flag'&&!parent.totalAuxiliaryFlag)
    atomicShieldTotalReject('action_unverified',null,atomicShieldTotalClassIndices.get(actual.klass.toString()));
   atomicShieldTotalSourceAllowed(parent,actual);
   call.totalActionKind=actual.kind;call.totalActionParent=parent;parent.totalActionCursor++;
   if(call.totalActionKind==='predicate'){
    atomicShieldTotalPredicateGuards();
    if(!sameMitigationTime(scope.when,call.totalWhen)||!matchesOpeningAutoChessScope(scope,call.totalWhen))atomicShieldTotalReject('clock_changed');
   }
   call.totalDispatchOpened=frame.shieldTotalCapture.blocks_opened;
   call.totalDispatchRaw=fixedBits(call.totalSnapshot.add(0x70).readS64());
   call.totalDispatchStateRaw=parent.totalHolder?.raw??state.raw;
   if(call.totalActionKind==='set_flag'){
    atomicShieldTotalGuard(atomicShieldTotalMethods.setFlagClass,atomicShieldTotalMethods.setFlagHotfix);
    atomicShieldTotalGuard(atomicShieldTotalMethods.classes.Modifier,atomicShieldTotalMethods.modifierFlagHotfix);
    if(!sameMitigationTime(scope.when,call.totalWhen)||!matchesOpeningAutoChessScope(scope,call.totalWhen))atomicShieldTotalReject('clock_changed');
    call.totalFlagIndex=call.totalNode.add(0x10).readU16();
    call.totalFlagBefore=call.totalSnapshot.add(0x5c).readU32();
    call.totalFlagAfter=(call.totalFlagBefore|(1<<(call.totalFlagIndex&31)))>>>0;
   }
   call.totalHolder=parent.totalHolder;
   if(!parent.totalAuxiliaryFlag&&call.totalDispatchRaw!==(call.totalHolder?.raw??state.raw))atomicShieldTotalReject('aggregate_changed');
  }
  if(state.stack.length>=64)atomicShieldTotalReject('capacity');
  call.totalEntryRaw=descriptor.modifierArg!==undefined?fixedBits(call.totalModifier.add(0x50).readS64()):null;
  state.stack.push(call);call.totalEntered=true;
 }catch(e){
  const first=!frame.shieldTotalCapture.reason;
  atomicShieldTotalCaught(frame,e,role,'capture_unavailable',call,'entry');
  if(first&&call.totalActionClasses){
   frame.shieldTotalCapture.action_classes=[...call.totalActionClasses];
   const trace=frame.scope.shieldTraceRoot;
   if(trace?.failureFrame===frame.frameId&&trace.failure&&!trace.failure.action_classes)
    trace.failure.action_classes=[...call.totalActionClasses];
  }
 }
}
function atomicShieldTotalRoleExit(call,result){
 const frame=call.totalFrame;if(!frame||!call.totalEntered)return;
 const state=frame.shieldTotalState,descriptor=call.totalDescriptor,role=descriptor.role;
 try{
  if(state.stack.at(-1)!==call)atomicShieldTotalReject('tail_order');
  const end=time();
  if(!sameMitigationTime(call.totalWhen,end))atomicShieldTotalReject('clock_changed');
  atomicShieldTotalGuard(descriptor.klass,descriptor.hotfix);
  for(const [key,fields]of Object.entries(descriptor.guards??{}))atomicShieldTotalGuard(atomicShieldTotalMethods.classes[key],fields);
  if(call.totalModifier)atomicShieldTotalIdentity(frame,call.totalModifier,end);
  if(call.totalReceiver&&!call.totalReceiver.readPointer().equals(call.totalClass))atomicShieldTotalReject('receiver_changed');
  if(descriptor.slot!==undefined&&!call.totalClass.add(0x140+descriptor.slot*16).readPointer().equals(descriptor.address))atomicShieldTotalReject('virtual_unverified');
  if(role==='mode_pre'&&(result.toInt32()&255)!==1)atomicShieldTotalReject('tail_order');
  if(role==='sp')atomicShieldRequireCopy(frame,call,'leave','sp_unchanged',call.totalSpBytes,atomicShieldChainBytes(call.totalModifier,0x98,'total.raw_modifier'));
  if(role==='container_getter'){
   if(result.isNull()||!result.readPointer().equals(atomicShieldTotalMethods.classes.BuffContainer))atomicShieldTotalReject('receiver_changed');
   state.container=result;
  }else if(role==='getter'){
   if(call.totalIncidentalGetter){
    const parent=call.totalIncidentalGetter;
    if(parent.chainClosed||!call.totalReceiver.equals(parent.chainReceiver))atomicShieldTotalReject('tail_order');
    if(result.isNull())atomicShieldTotalReject('receiver_changed');
    const implementation=result.readPointer().add(0x3c0).readPointer();
    if(!atomicShieldTotalMethods.chainHooks.some(h=>h.role==='effect_animator'&&h.address.equals(implementation)))atomicShieldTotalReject('virtual_unverified');
    if(parent.chainAnimator&&!parent.chainAnimator.equals(result))atomicShieldTotalReject('receiver_changed');parent.chainAnimator=result;
    parent.chainGetterCount++;
    if(parent.chainGetterCount>2)atomicShieldTotalReject('tail_order');
    return;
   }
   if(result.isNull())atomicShieldTotalReject('receiver_changed');
   const implementation=result.readPointer().add(0x140+36*16).readPointer();
   if(!atomicShieldTotalMethods.hooks.some(h=>h.role==='animator'&&h.address.equals(implementation)))atomicShieldTotalReject('virtual_unverified');
   state.animator=result;
  }else if(role==='cancel'){
   const returned=result.toInt32()&255;
   if(![0,1].includes(returned))atomicShieldTotalReject('tail_order');
   const cancel=call.totalModifier.add(0x70).readS32();
   if(!(cancel===0&&returned===0||[3,4].includes(cancel)&&returned===1&&fixedBits(call.totalModifier.add(0x30).readS64())===0n))atomicShieldTotalReject('tail_order');
   state.cancelled=returned===1;
  }else if(role==='entity'){
   if(state.counts.sp!==1||state.counts.buff_container!==1||state.counts.mode_finalize!==1||state.buffPending||state.actionPending)atomicShieldTotalReject('tail_missing');
  }else if(role==='unit'){
   if(state.counts.entity!==1||state.counts.cancel!==1||
      (state.cancelled===true?(state.counts.getter??0)!==0||(state.counts.animator??0)!==0:
       state.cancelled===false?state.counts.getter!==1||state.counts.animator!==1:true))atomicShieldTotalReject('tail_missing');
  }else if(role==='action_util'){
   if(!matchesOpeningAutoChessScope(frame.scope,end))atomicShieldTotalReject('clock_changed');
   const count=call.totalNullActions?0:atomicShieldTotalActionCount(call.totalActions,call,'leave');
   call.totalActionClasses=atomicDiagnostics?(call.totalNullActions?[]:atomicShieldTotalActionClasses(call.totalActions,count)):null;
   const nodes=call.totalNullActions?[]:atomicShieldTotalActions(call.totalActions,call,'leave');
   const header=call.totalNullActions?[]:atomicShieldTotalArrayHeader(call.totalActions);
   if(header.some((byte,i)=>byte!==call.totalActionHeader[i])||
      nodes.length!==call.totalActionNodes.length||nodes.some((spec,i)=>!spec.node.equals(call.totalActionNodes[i].node)||
       !spec.klass.equals(call.totalActionNodes[i].klass)))atomicShieldScalarReject(frame,call,'leave','action_array',{
        requested_role:'total.action_array',...atomicShieldArrayFacts(frame,call.totalActionHeader,header),
        entry_count:call.totalActionNodes.length,return_count:nodes.length,
        entry_items:call.totalActionNodes.map(spec=>atomicShieldWitnessAlias(frame,spec.node)),
        return_items:nodes.map(spec=>atomicShieldWitnessAlias(frame,spec.node))});
   if(call.totalEmptyActions){
    if((result.toInt32()&255)!==1)atomicShieldTotalReject('action_unverified');
    if(fixedBits(call.totalSnapshot.add(0x70).readS64())!==call.totalActionRaw||(call.totalHolder?.raw??state.raw)!==call.totalActionRaw||
       frame.shieldTotalCapture.blocks_opened!==call.totalActionBlocks)atomicShieldTotalReject('aggregate_changed');
   }else{
    const next=nodes[call.totalActionCursor+1];
    if(next){
     atomicShieldTotalSourceAllowed(call,next);
     if(call.totalPrevious)atomicShieldTotalReject('action_unverified');
    }
    if((result.toInt32()&255)!==(next?0:Number(call.totalPrevious)))atomicShieldTotalReject('action_unverified');
    if(call.totalAuxiliaryFlag&&(fixedBits(call.totalSnapshot.add(0x70).readS64())!==call.totalActionRaw||
       state.raw!==call.totalActionStateRaw||call.totalSnapshot.add(0x5c).readU32()!==call.totalActionFlags||
       frame.shieldTotalCapture.blocks_opened!==call.totalActionBlocks||frame.shieldTotalCapture.blocks_closed!==call.totalActionClosed))
     atomicShieldTotalReject('aggregate_changed');
   }
   if(call.totalHolder){
    const output=atomicShieldChainBytes(call.totalSnapshot,0x100,'total.raw_snapshot');
    atomicShieldRequireCopy(frame,call,'leave','action_snapshot_close',call.totalHolder.bytes,output,'aggregate_changed','snapshot');
    if(atomicShieldChainBits(output,0x70)!==call.totalHolder.raw)atomicShieldTotalReject('aggregate_changed');
    call.totalHolder.bytes=output;call.totalHolder.core.chainActionOutput=output;
   }
   if(call.totalNeutralSnapshot){
    const expected=call.totalNeutralSnapshot.slice();
    if(call.totalAuxiliaryFlag)atomicShieldChainWrite(expected,0x5c,call.totalActionFlags,4);
    atomicShieldRequireCopy(frame,call,'leave','neutral_snapshot_close',expected,atomicShieldChainBytes(call.totalSnapshot,0x100,'total.raw_snapshot'),'aggregate_changed','snapshot');
   }
   state.actionPending--;
  }else if(role==='action_dispatch'){
   if(atomicShieldTotalActionNode(call.totalNode).kind!==call.totalActionKind)atomicShieldTotalReject('action_unverified');
   const returned=result.toInt32()&255;
   if(![0,1].includes(returned))atomicShieldTotalReject('action_unverified');
   if(call.totalActionKind==='predicate'||call.totalActionKind==='set_flag'||call.totalActionKind==='finish'){
    // The predicate only reads Blackboard. The singleton flag helper writes
    // its own exact flag OR; neither dispatch may change either raw counter.
    if(call.totalActionKind==='predicate')atomicShieldTotalPredicateGuards();
    else if(call.totalActionKind==='finish'){
     if(returned!==1||!call.totalFinishCertified)atomicShieldTotalReject('action_unverified');
    }else{
     atomicShieldTotalGuard(atomicShieldTotalMethods.setFlagClass,atomicShieldTotalMethods.setFlagHotfix);
     atomicShieldTotalGuard(atomicShieldTotalMethods.classes.Modifier,atomicShieldTotalMethods.modifierFlagHotfix);
     if(returned!==1||call.totalNode.add(0x10).readU16()!==call.totalFlagIndex||
        call.totalSnapshot.add(0x5c).readU32()!==call.totalFlagAfter)atomicShieldTotalReject('action_unverified');
     if(call.totalActionParent.totalAuxiliaryFlag)call.totalActionParent.totalActionFlags=call.totalFlagAfter;
    }
    if(!matchesOpeningAutoChessScope(frame.scope,end))atomicShieldTotalReject('clock_changed');
    if(frame.shieldTotalCapture.blocks_opened!==call.totalDispatchOpened||(call.totalHolder?.raw??state.raw)!==call.totalDispatchStateRaw||
       fixedBits(call.totalSnapshot.add(0x70).readS64())!==call.totalDispatchRaw)atomicShieldTotalReject('aggregate_changed');
   }else if((call.totalHolder?call.totalBlockCall?.totalBlockCertified!==true:frame.shieldTotalCapture.blocks_opened!==call.totalDispatchOpened+1)||
     !call.totalHolder&&frame.shieldTotalCapture.blocks_closed!==frame.shieldTotalCapture.blocks_opened||
     fixedBits(call.totalSnapshot.add(0x70).readS64())!==(call.totalHolder?.raw??state.raw))atomicShieldTotalReject('block_unclosed');
   call.totalActionParent.totalPrevious=returned===1;
  }
  if(call.totalEntryRaw!==null&&!['unit','entity','buff_container'].includes(role)&&
     fixedBits(call.totalModifier.add(0x50).readS64())!==call.totalEntryRaw)atomicShieldTotalReject('aggregate_changed');
  state.counts[role]=(state.counts[role]??0)+1;
 }catch(e){atomicShieldTotalCaught(frame,e,role,'capture_unavailable',call,'leave');}
 finally{if(state.stack.at(-1)===call)state.stack.pop();call.totalClosed=true;}
}
function atomicShieldTotalActionCount(array,call=null,point='entry'){
 const plan=atomicShieldTotalMethods;
 const fail=(facts,reason='action_unverified')=>{if(call)atomicShieldScalarReject(call.totalFrame??call.chainFrame,call,point,'action_array',
  {requested_role:'total.action_array',...facts},reason);atomicShieldTotalReject(reason);};
 if(!array||array.isNull())fail({actual_alias:array?0:null,status:'unavailable'});
 const klass=array.readPointer();if(!klass.equals(plan.actionArrayClass))fail({
  expected_alias:atomicShieldWitnessAlias(call?.totalFrame??call?.chainFrame??{},plan.actionArrayClass),
  actual_alias:atomicShieldWitnessAlias(call?.totalFrame??call?.chainFrame??{},klass)});
 const raw=array.add(0x18).readU64().toString(),count=Number(raw);
 if(!Number.isSafeInteger(count)||count<0||count>64)fail({actual_name:'array_length_u64',actual_bits:String(BigInt.asIntN(64,BigInt(raw)))},'capacity');
 return count;
}
function atomicShieldArrayFacts(frame,entry,returned){
 const alias=(bytes,offset)=>{let raw=0n;for(let i=7;i>=0;i--)raw=(raw<<8n)|BigInt(bytes[offset+i]);return atomicShieldWitnessAlias(frame,ptr(raw.toString()));};
 if(entry.length!==0x20||returned.length!==0x20)return{status:'unavailable',expected_length:entry.length,actual_length:returned.length};
 return{entry_class_alias:alias(entry,0),return_class_alias:alias(returned,0),entry_sync_alias:alias(entry,8),return_sync_alias:alias(returned,8),
  entry_bounds_alias:alias(entry,0x10),return_bounds_alias:alias(returned,0x10),
  expected_length:atomicShieldChainWord(entry,0x18),actual_length:atomicShieldChainWord(returned,0x18)};
}
function atomicShieldTotalArrayHeader(array){
 const view=checkedNativeView(array,0x20);
 return Array.from(new Uint8Array(view.buffer,view.byteOffset,view.byteLength));
}
function atomicShieldTotalActionClasses(array,count){
 // Diagnostic only: use the same owned class slots as the admission gate.
 // Missing class evidence remains null and can never authorize an action.
 return Array.from({length:count},(_,i)=>{
  try{const node=array.add(0x20+i*8).readPointer(),klass=node.isNull()?null:node.readPointer();
   const index=klass?atomicShieldTotalClassIndices.get(klass.toString()):null;
   return Number.isSafeInteger(index)&&index>=0&&index<65536?index:null;
  }catch(_){return null;}
 });
}
function atomicShieldTotalPredicateGuards(){
 const plan=atomicShieldTotalMethods;
 atomicShieldTotalGuard(plan.predicateClass,plan.predicateHotfix);
 atomicShieldTotalGuard(plan.classes.Blackboard,plan.blackboardHotfix);
}
function atomicShieldTotalActionNode(node){
 const plan=atomicShieldTotalMethods,klass=node?.isNull()===false?node.readPointer():null;
 const skipped=plan.skippedActions.find(spec=>klass?.equals(spec.klass));
 const kind=klass?.equals(plan.blockClass)?'block':plan.predicateClass&&klass?.equals(plan.predicateClass)?'predicate':
  plan.setFlagClass&&klass?.equals(plan.setFlagClass)?'set_flag':skipped?.key==='FinishBuff'&&atomicShieldChainReady?'finish':skipped?'skipped':null;
 const allowed=kind==='block'?0x116e760:kind==='predicate'?0x10ec3b0:kind==='set_flag'?0x11c48e0:skipped?.allowed;
 const execute=kind==='block'?plan.blockAddress:il.base.add(kind==='predicate'?0x10ec240:kind==='set_flag'?0x11c47c0:skipped?.execute??0);
 if(!kind||!klass.add(0x1a0).readPointer().equals(execute)||
    !klass.add(0x180).readPointer().equals(il.base.add(allowed))||!klass.add(0x190).readPointer().equals(il.base.add(0x1095430)))
  atomicShieldTotalReject('action_unverified',null,klass?atomicShieldTotalClassIndices.get(klass.toString()):null);
 return {node,klass,kind,mask:skipped?.mask??63,skipped};
}
function atomicShieldTotalActions(array,call=null,point='entry'){
 const plan=atomicShieldTotalMethods,count=atomicShieldTotalActionCount(array,call,point);
 const nodes=[];
 for(let i=0;i<count;i++){
  const spec=atomicShieldTotalActionNode(array.add(0x20+i*8).readPointer());nodes.push(spec);
  if(spec.kind==='block')atomicShieldTotalGuard(plan.blockClass,{__Hotfix0_get_allowedSource:0});
  if(spec.kind==='predicate')atomicShieldTotalPredicateGuards();
  if(spec.kind==='skipped'||spec.kind==='finish')atomicShieldTotalGuard(spec.klass,spec.skipped.hotfix);
  if(spec.kind==='set_flag')atomicShieldTotalGuard(plan.setFlagClass,{__Hotfix0_get_allowedSource:0});
 }
 return nodes;
}
function atomicShieldTotalSourceAllowed(call,spec){
 // A mismatch invokes DLog/ToString, not a no-op; that route has no authority.
 if(((call.totalSourceType&spec.mask)>>>0)!==call.totalSourceType)
  atomicShieldTotalReject('action_unverified',null,atomicShieldTotalClassIndices.get(spec.klass.toString()));
}
function atomicShieldReadinessReason(error){
 const text=String(error?.message??error??'readiness_unavailable').replace(/0x[0-9a-f]+/gi,'[address]').replace(/\b\d{10,20}\b/g,'[address]').trim();
 return (text||'readiness_unavailable').slice(0,200);
}
function installAtomicShieldTotalHooks(plan=atomicShieldTotalMethods){
 if(!atomicShieldTotal||!plan)return;
 atomicShieldTotalMethods=plan;atomicShieldTotalReady=false;atomicShieldChainReady=false;atomicShieldChainReason=plan.chainReason??null;
 const attached=[];let batchInstalled=0;
 try{
  if(typeof probeAdapter.configureAtomicShieldTotal==='function')probeAdapter.configureAtomicShieldTotal(plan);
  const descriptors=[...plan.hooks,{key:'ActionUtil',klass:plan.classes.ActionUtil,role:'action_dispatch',name:'Total.action_dispatch',
   address:plan.dispatchAddress,argCount:5,nodeArg:1,snapshotArg:4,hotfix:{}}];
  plan.dispatchDescriptor=descriptors.at(-1);
  for(const descriptor of descriptors){
   const reused=cfg.methods.find(m=>ptr(m.address).equals(descriptor.address)&&
    shouldObserveCallback(m)&&(m.owner==='Unit'&&m.name==='OnTakeDamage'||m.owner==='Entity'&&m.name==='OnTakeDamage'));
   if(reused){descriptor.existing=reused.owner+'.'+reused.name;continue;}
   attached.push(registerProbeHook(descriptor.address,{arkdpsName:descriptor.name,
    // These helpers cannot publish business events. A held Apply owns the
    // JS fence; native physical callback/activity fences remain independent.
    onEnter(args){
     this.totalDescriptor=descriptor;atomicShieldTraceEnter(this,args,descriptor.role);
     try{atomicShieldTotalRole(this,args,descriptor);}catch(e){atomicShieldTotalFail(atomicShieldTotalCurrent(this.threadId),'capture_unavailable',descriptor.role);}},
    onLeave(result){try{atomicShieldTotalRoleExit(this,result);}finally{atomicShieldTraceLeave(this,result);}}}));
  }
  hooks.push(...attached);atomicShieldTotalReady=true;cfg.atomicShieldTotalReason=null;
  atomicShieldTraceObserverReady=false;
  const support=[];
  try{
   if(!plan.chainHooks?.length||probeAdapter.supportObserverAvailable?.()!==true)throw new Error('support unavailable');
   const selected=atomicSupportBatch?atomicSupportBatch.selected_names.map(name=>plan.chainHooks.find(descriptor=>descriptor.name===name)):plan.chainHooks;
   if(atomicSupportBatch&&(plan.chainHooks.length!==56||new Set(plan.chainHooks.map(descriptor=>descriptor.name)).size!==56||
       plan.chainHooks.some(descriptor=>!atomicSupportBatch.selected_names.includes(descriptor.name)&&!atomicSupportBatch.excluded_names.includes(descriptor.name))||
       selected.some(descriptor=>!descriptor)))throw Error('resolved support batch universe changed');
   for(const descriptor of selected)support.push(registerProbeHook(descriptor.address,{arkdpsName:descriptor.name,
    onEnter(args){this.totalDescriptor=descriptor;atomicShieldTraceEnter(this,args,descriptor.role==='block_notify'?'block_damage_observer':descriptor.role);atomicShieldChainEnter(this,args,descriptor);},
    onLeave(result){try{atomicShieldChainExit(this,result);}finally{atomicShieldTraceLeave(this,result);}}}));
   hooks.push(...support);atomicShieldChainReady=true;atomicShieldChainReason=null;atomicShieldTraceObserverReady=true;
   if(atomicSupportBatch)batchInstalled=selected.length;
  }catch(error){for(const hook of support)hook.detach();atomicShieldChainReason=plan.chainReason??atomicShieldReadinessReason(error);}
  let observerSupported=false;
  if(atomicDiagnostics&&!atomicSupportBatch)try{observerSupported=probeAdapter.diagnosticObserverAvailable?.()===true;}catch(_){}
  for(const descriptor of observerSupported&&!atomicShieldChainReady&&!atomicSupportBatch?plan.traceHooks??[]:[])try{
   hooks.push(registerProbeHook(descriptor.address,{arkdpsName:descriptor.name,
    onEnter(args){this.totalDescriptor=descriptor;atomicShieldTraceEnter(this,args,descriptor.role);},
    onLeave(result){atomicShieldTraceLeave(this,result);}}));
   atomicShieldTraceObserverReady=true;
  }catch(_){/* No authority/admission/count effect from an unavailable observer. */}
 }catch(e){for(const hook of attached)hook.detach();cfg.atomicShieldTotalReason='readiness_unavailable';}
 if(atomicSupportBatch){
  // Even an explicitly selected all56 experiment is collection-only. In
  // particular, the unobserved/no-block path must not certify a zero total.
  atomicShieldTotalReady=false;atomicShieldChainReady=false;atomicShieldTraceObserverReady=false;
  cfg.atomicShieldTotalReason='readiness_unavailable';atomicShieldChainReason='support_batch_incomplete';
  atomicSupportBatchAudit=atomicShieldSupportBatchSummary(batchInstalled);
 }
}
function atomicShieldTotalClose(frame,end){
 const capture=frame.shieldTotalCapture,state=frame.shieldTotalState;if(!capture||!state)return null;
 capture.layers=state.layerBits.length;
 try{
  if(capture.reason)return null;
  const scope=frame.scope;
  const hit=frame.atomicHpEvent;
  if(scope.atomicHpReturn!==end||!stableSettlementAnchor(scope,end)||scope.nestedCrossThreadActivity||
     !matchesOpeningAutoChessScope(scope,end)||!hit||verifiedSourceInstance(scope)!==hit.source_instance_uid)
   atomicShieldTotalReject('identity_changed');
  atomicShieldTotalRootGuards();
  const original=atomicShieldTotalOriginalShape(frame);
  const cancel=scope.mod.add(0x70).readS32();
  const closedBranch=state.cancelled===true?[3,4].includes(cancel)&&fixedBits(scope.mod.add(0x30).readS64())===0n&&
   frame.atomicHpDebit===0&&(state.counts.mode_pre??0)===0:
   state.cancelled===false&&cancel===0&&state.counts.mode_pre===1;
  if(state.stack.length||state.chain.stack.length||state.chain.blocks.length||state.chain.contexts.length||state.chain.enumerators?.length||state.chain.buffOwner||state.buffPending||state.actionPending||state.counts.unit!==1||!closedBranch||
     capture.blocks_opened!==capture.blocks_closed)atomicShieldTotalReject('tail_missing');
  const raw=atomicShieldChainBits(original);
  // DoApplyModifier owns realDelta(+48..4f). Every other byte must remain
  // the last proved callback copyback, including feedback after that break.
  const expected=state.originalBytes?.slice();if(expected)for(let index=0x48;index<0x50;index++)expected[index]=original[index];
  atomicShieldRequireCopy(frame,frame.scope,'leave','root_closing',expected,original);
  if(raw<0n||raw>0x7fffffffffffffffn||state.raw!==raw)atomicShieldTotalReject('aggregate_changed');
  const layers=atomicShieldComponentFacts(frame)??[];
  if(layers.length!==state.layerBits.length||layers.some((layer,i)=>layer.layer_id!==state.layerBits[i].layer_id||
     layer.entry_order!==state.layerBits[i].entry_order||layer.absorbed!==Number(BigInt(state.layerBits[i].absorbed_bits))/4294967296))atomicShieldTotalReject('layer_mismatch');
  capture.amount=Number(raw)/4294967296;capture.status='verified';
  return {method:'modifier_extra_data',entry_bits:'0',return_bits:String(raw),amount:capture.amount,
   block_count:capture.blocks_closed,layer_bits:state.layerBits.map(row=>({...row}))};
 }catch(e){atomicShieldTotalCaught(frame,e,'apply','capture_unavailable',frame.scope,'leave');return null;}
}
function atomicShieldTotalBuffEnter(call,args){
 if(!atomicShieldTotal)return;
 const frame=atomicShieldTotalCurrent(call.tid);if(!frame)return;
 call.totalBuffFrame=frame;
 const state=frame.shieldTotalState;
 try{
  if(frame.shieldTotalCapture.reason)return;
  atomicShieldChainNative(call);
  if(state.stack.at(-1)?.totalDescriptor.role!=='buff_container'||state.buffPending)atomicShieldTotalReject('tail_order');
  call.totalBuffWhen=time();
  atomicShieldTotalIdentity(frame,args[1],call.totalBuffWhen);
  atomicShieldTotalGuard(atomicShieldTotalMethods.classes.Buff,atomicShieldTotalMethods.buffHotfix);
  call.totalBuffModifier=args[1];call.totalBuffOpening=fixedBits(args[1].add(0x50).readS64());
  call.totalBuffReceiver=args[0];
  if(!args[1].equals(frame.scope.mod))atomicShieldTotalReject('receiver_changed');
  if(atomicShieldChainReady){const enumeration=state.chain.enumerators?.findLast(item=>item.owner===state.stack.at(-1));
   if(!enumeration?.current||!enumeration.current.buff.equals(args[0])||enumeration.current.uid!==args[0].add(0x218).readU32())atomicShieldTotalReject('receiver_changed');}
  if(call.totalBuffOpening!==state.raw)atomicShieldTotalReject('aggregate_changed');
  call.totalBuffEntryBytes=atomicShieldChainBytes(args[1],0x98,'total.raw_modifier');
  if(atomicShieldChainReady)state.chain.buffOwner=call;
  state.buffPending++;call.totalBuffEntered=true;
 }catch(e){atomicShieldTotalCaught(frame,e,'buff','capture_unavailable',call,'entry');}
}
function atomicShieldTotalBuffExit(call){
 const frame=call.totalBuffFrame;if(!frame||!call.totalBuffEntered)return;
 try{
  atomicShieldTotalIdentity(frame,call.totalBuffModifier,time());
  atomicShieldTotalGuard(atomicShieldTotalMethods.classes.Buff,atomicShieldTotalMethods.buffHotfix);
  const state=frame.shieldTotalState,bytes=atomicShieldChainBytes(call.totalBuffModifier,0x98,'total.raw_modifier');
  if(atomicShieldChainReady){
   const expected=call.chainActionResult?.bytes??call.totalBuffEntryBytes;
   atomicShieldRequireCopy(frame,call,'leave','buff_copyback',expected,bytes);
   state.raw=atomicShieldChainBits(bytes);
   state.originalBytes=bytes.slice();
  }else if(atomicShieldChainBits(bytes)!==state.raw)atomicShieldTotalReject('aggregate_changed');
 }catch(e){atomicShieldTotalCaught(frame,e,'buff','capture_unavailable',call,'leave');}
 finally{const state=frame.shieldTotalState;state.buffPending--;if(state.chain.buffOwner===call)state.chain.buffOwner=null;call.totalBuffClosed=true;}
}
function atomicShieldTotalExecuteEnter(call,args){
 if(!atomicShieldTotal)return;
 const frame=atomicShieldTotalCurrent(call.tid);
 if(!frame){atomicShieldTotalInvalidateOpen('unbound_block','block');return;}
 call.totalBlockFrame=frame;
 const capture=frame.shieldTotalCapture,state=frame.shieldTotalState;
 if(capture.blocks_opened>=8192){atomicShieldTotalFail(frame,'capacity','block');return;}
 capture.blocks_opened++;
 try{
  if(capture.reason)return;
  atomicShieldChainNative(call);
  if(!atomicShieldChainReady)atomicShieldTotalReject('readiness_unavailable');
  call.totalBlockWhen=time();
  if(!sameMitigationTime(frame.scope.when,call.totalBlockWhen)||!matchesOpeningAutoChessScope(frame.scope,call.totalBlockWhen))atomicShieldTotalReject('clock_changed');
  const action=state.stack.at(-1);
  if((!call.shieldCopyParent&&!call.shieldCopyEarly)||call.ignore||!state.buffPending||!state.actionPending||
     action?.totalDescriptor.role!=='action_dispatch'||!args[0].equals(action.totalNode)||!args[3].equals(action.totalSnapshot))atomicShieldTotalReject('unbound_block');
  atomicShieldTotalGuard(atomicShieldTotalMethods.blockClass,atomicShieldTotalMethods.blockHotfix);
  atomicShieldTotalInnerGuards();
  call.totalBlockEntryBytes=atomicShieldChainBytes(call.shieldModifierRef,0x98,'total.raw_modifier');
  call.totalBlockNodeBytes=atomicShieldChainBytes(args[0],0x38,'total.raw_node');
  call.totalBlockEarly=atomicShieldTotalEarly(args[0],call.shieldModifierRef,call.totalBlockEntryBytes,call.totalBlockNodeBytes);
  if(!call.totalBlockEarly&&!call.shieldCopyModes?.source)atomicShieldTotalReject('unsupported_block');
  call.totalBlockOpening=fixedBits(call.shieldModifierRef.add(0x50).readS64());
  const holder=action.totalHolder;if(!holder)atomicShieldTotalReject('unbound_block');
  atomicShieldChainParent(call,action);call.totalBlockHolder=holder;action.totalBlockCall=call;
  if(call.totalBlockOpening!==holder.raw)atomicShieldTotalReject('aggregate_changed');
  if(holder.owner.kind==='detached'&&!call.totalBlockEarly)atomicShieldTotalReject('action_unverified');
  if(state.chain.blocks.length>=64)atomicShieldTotalReject('capacity');state.chain.blocks.push(call);call.totalChainBlockEntered=true;
  call.totalBlockOrder=call.shieldComponent?.entryOrder??null;
 }catch(e){atomicShieldTotalCaught(frame,e,'block','capture_unavailable',call,'entry');}
}
function atomicShieldTotalExecuteExit(call,end,result){
 const frame=call.totalBlockFrame;if(!frame)return;
 const capture=frame.shieldTotalCapture,state=frame.shieldTotalState;
 call.totalBlockClosed=true;
 try{
  if(capture.reason)return;
  atomicShieldTotalGuard(atomicShieldTotalMethods.blockClass,atomicShieldTotalMethods.blockHotfix);
  atomicShieldTotalInnerGuards();
  atomicShieldRequireCopy(frame,call,'leave','block_node_unchanged',call.totalBlockNodeBytes,atomicShieldChainBytes(call.shieldExecuteNode,0x38,'total.raw_node'),'assignment_changed','block_node');
  const bytes=atomicShieldChainBytes(call.shieldModifierRef,0x98,'total.raw_modifier'),returned=result.toInt32()&255;
  if(call.totalBlockEarly){
   if(returned!==0||call.shieldCopyAssignCount!==0||call.totalNotifyCount||call.totalEffectCount)atomicShieldTotalReject('aggregate_changed');
   atomicShieldRequireCopy(frame,call,'leave','block_early_output',call.totalBlockEntryBytes,bytes);
   call.totalBlockCertified=true;capture.blocks_closed++;return;
  }
  if(returned!==1)atomicShieldTotalReject('block_unclosed');
  if(!sameMitigationTime(call.totalBlockWhen,end)||!matchesOpeningAutoChessScope(frame.scope,end)||call.ignore||call.shieldCopyAssignCount!==1||call.totalAbsorbedBits===undefined||
     frame.shieldComponentIssue)atomicShieldTotalReject('assign_missing');
  const raw=call.totalAbsorbedBits,after=fixedBits(call.shieldModifierRef.add(0x50).readS64());
  const holder=call.totalBlockHolder;
  if(raw<0n||raw>0x7fffffffffffffffn||holder.raw+raw>0x7fffffffffffffffn)atomicShieldTotalReject('raw_overflow');
  if(after!==call.totalBlockOpening+raw||call.totalBlockOpening!==holder.raw)atomicShieldTotalReject('aggregate_changed');
  const remainder=atomicShieldChainBits(call.totalBlockEntryBytes,0x30)-raw,depleted=remainder<42950n;
  const expected=call.totalBlockEntryBytes.slice();atomicShieldChainWrite(expected,0x50,after);atomicShieldChainWrite(expected,0x30,depleted?0n:remainder);
  if(depleted){
   const reason=call.totalBlockNodeBytes[0x1b]?4:3;
   atomicShieldChainWrite(expected,0x64,0,4);atomicShieldChainWrite(expected,0x70,reason,4);
   if(call.totalNotifyCount!==1||!call.totalLocalAfterNotify||atomicShieldChainBits(call.totalLocalAfterNotify)!==after||call.totalEffectCount!==1)atomicShieldTotalReject('tail_missing');
  }else if(call.totalNotifyCount||call.totalEffectCount)atomicShieldTotalReject('tail_order');
  atomicShieldRequireCopy(frame,call,'leave','block_output',expected,bytes);
  if(Number(raw)/4294967296!==call.amount)atomicShieldTotalReject('assignment_changed');
  if(raw>0n){
   const layer=frame.shieldLayers?.find(row=>row.entry_order===call.totalBlockOrder);
   if(!layer||layer.absorbed!==Number(raw)/4294967296)atomicShieldTotalReject('layer_mismatch');
   state.layerBits.push({layer_id:layer.layer_id,entry_order:layer.entry_order,absorbed_bits:String(raw)});
  }
  holder.raw=after;holder.bytes=holder.bytes.slice();holder.bytes.splice(0x20,0x98,...expected);call.totalBlockCertified=true;capture.blocks_closed++;capture.layers=state.layerBits.length;
 }catch(e){atomicShieldTotalCaught(frame,e,'block','capture_unavailable',call,'leave');}
 finally{if(call.totalChainBlockEntered&&state.chain.blocks.at(-1)===call)state.chain.blocks.pop();}
}
function atomicShieldTotalFinalLayers(frame,layers){
 const total=frame.componentFact?.shield_total;if(!total)return false;
 if(frame.shieldTotalCapture.reason)return false;
 if((layers?.length??0)!==total.layer_bits.length||total.layer_bits.some((row,i)=>{
  const layer=layers[i];
  return !layer||row.layer_id!==layer.layer_id||row.entry_order!==layer.entry_order||
   Number(BigInt(row.absorbed_bits))/4294967296!==layer.absorbed;
 })){
  atomicShieldTotalFail(frame,'layer_mismatch','emit');return false;
 }
 return true;
}
function characterLifecycleReady(){return !!characterLifecycleMethods&&characterLifecycleBornReady&&characterLifecycleFinishedReady;}
let nativeSkillCastInvocation=0;const nativeSkillCastCalls=new Map();
function uniqueMethod(klass,name,argCount) {
 const matches=[];
 const parameterCount=api('il2cpp_method_get_param_count','uint',['pointer']);
 for(const method of classMethods(klass,'invalid method metadata')){
  if(method.add(0x20).readPointer().equals(klass)&&method.add(0x18).readPointer().readCString()===name&&parameterCount(method)===argCount)
   matches.push(method.readPointer());
 }
 if(matches.length!==1||matches[0].isNull()||Process.findModuleByAddress(matches[0])?.name!==il.name)
  throw new Error('missing or ambiguous method '+name);
 return matches[0];
}
function resolveAtomicShieldCopyMethod(block,buff,modifier){
 const argc=api('il2cpp_method_get_param_count','uint',['pointer']),
  param=api('il2cpp_method_get_param','pointer',['pointer','uint']),
  from=api('il2cpp_class_from_type','pointer',['pointer']),
  byref=api('il2cpp_type_is_byref','bool',['pointer']),
  declaring=api('il2cpp_class_get_declaring_type','pointer',['pointer']),
  valueType=api('il2cpp_class_is_valuetype','bool',['pointer']),
  valueSize=api('il2cpp_class_value_size','int',['pointer','pointer']),sizeOut=Memory.alloc(4);
 const method=(owner,name,count)=>{
  const rows=classMethods(owner,'invalid shield copy metadata').filter(m=>m.add(0x20).readPointer().equals(owner)&&
   m.add(0x18).readPointer().readCString()===name&&argc(m)===count);
  if(rows.length!==1)throw new Error('ambiguous shield copy method '+name);
  return rows[0];
 };
 const execute=method(block,'Execute',3),assign=method(block,'_AssignDynamicVar',4),take=method(buff,'OnTakeDamage',1);
 const input=param(take,0),copy=param(assign,1),snapshotType=param(execute,2),snapshot=from(snapshotType),owner=declaring(snapshot);
 if(!byref(input)||!from(input).equals(modifier)||byref(copy)||!from(copy).equals(modifier)||
    !byref(snapshotType)||className(snapshot)!=='Snapshot'||className(owner)!=='Context'||classNamespace(owner)!=='Torappu.Battle')
  throw new Error('unsupported shield copy signature');
 for(const index of [2,3]){
  const type=param(assign,index),klass=from(type);
  if(byref(type)||klass.isNull()||className(klass)!=='FP'||classNamespace(klass)!=='Torappu'||!valueType(klass)||valueSize(klass,sizeOut)!==8)
   throw new Error('unsupported shield fixed-point argument');
 }
 // Value-type metadata includes the object header; native payload does not.
 expectFields(snapshot,{source:0x10,target:0x18,buff:0x20,ability:0x28,modifier:0x30});
 expectFields(block,{_useDynamicVar:0x18,_allowNegativeDynamicVar:0x19,_useFixedValue:0x1a});
 const address=execute.readPointer();
 if(address.isNull()||Process.findModuleByAddress(address)?.name!==il.name)throw new Error('unverified shield Execute address');
 return address;
}
function resolveAutoChessRoundReset(controller){
 const name='ClearRunTimeData',argc=api('il2cpp_method_get_param_count','uint',['pointer']);
 const flags=api('il2cpp_method_get_flags','uint',['pointer','pointer']);
 const result=api('il2cpp_method_get_return_type','pointer',['pointer']);
 const classFrom=api('il2cpp_class_from_type','pointer',['pointer']);
 const byRef=api('il2cpp_type_is_byref','bool',['pointer']),out=Memory.alloc(4);
 const matches=[];
 for(const method of classMethods(controller)){
  if(!method.add(0x20).readPointer().equals(controller)||
     method.add(0x18).readPointer().readCString()!==name||argc(method)!==0)continue;
  const type=result(method),klass=classFrom(type),address=method.readPointer();
  if((flags(method,out)&0x10)===0&&!byRef(type)&&!klass.isNull()&&className(klass)==='Void'&&
     klass.add(0x18).readPointer().readCString()==='System'&&!address.isNull()&&
     Process.findModuleByAddress(address)?.name===il.name)matches.push(address);
 }
 if(matches.length!==1)throw new Error('unsupported BattleController.ClearRunTimeData signature');
 return matches[0];
}
function resolveSkillCastState(basicSkill,character,skillData,ability,bObject,entity){
 if(!ability||!bObject||!sourceCharacterClasses)throw new Error('native skill state identity metadata unavailable');
 const classFrom=api('il2cpp_class_from_type','pointer',['pointer']);
 const byRef=api('il2cpp_type_is_byref','bool',['pointer']);
 const namespaceOf=api('il2cpp_class_get_namespace','pointer',['pointer']);
 const fieldType=api('il2cpp_field_get_type','pointer',['pointer']);
 const fieldFlags=api('il2cpp_field_get_flags','uint',['pointer']);
 const isValue=api('il2cpp_class_is_valuetype','bool',['pointer']);
 const isEnum=api('il2cpp_class_is_enum','bool',['pointer']);
 const declaring=api('il2cpp_class_get_declaring_type','pointer',['pointer']);
 const valueSize=api('il2cpp_class_value_size','int',['pointer','pointer']);
 const argc=api('il2cpp_method_get_param_count','uint',['pointer']);
 const param=api('il2cpp_method_get_param','pointer',['pointer','uint']);
 const result=api('il2cpp_method_get_return_type','pointer',['pointer']);
 const flags=api('il2cpp_method_get_flags','uint',['pointer','pointer']);
 const out=Memory.alloc(4);
 function named(t,name,ns){const k=classFrom(t);return !byRef(t)&&!k.isNull()&&className(k)===name&&namespaceOf(k).readCString()===ns;}
 function boolean(t){const k=classFrom(t);return named(t,'Boolean','System')&&isValue(k)&&valueSize(k,out)===1;}
 const fields=fieldOffsets(basicSkill,['m_waitForSkillEnd']);
 const table=basicSkill.add(0x80).readPointer(),fieldCount=basicSkill.add(0x124).readU16();
 const waits=[];
 for(let i=0;i<fieldCount;i++){const f=table.add(i*32);if(f.readPointer().readCString()==='m_waitForSkillEnd'&&f.add(16).readPointer().equals(basicSkill))waits.push(f);}
 if(waits.length!==1||fieldFlags(waits[0])&0x10||!boolean(fieldType(waits[0]))
    ||fields.m_waitForSkillEnd<0x10||fields.m_waitForSkillEnd>0x10000)throw new Error('unsupported BasicSkill.m_waitForSkillEnd Boolean');
 expectFields(bObject,{'<instanceUid>k__BackingField':0x18});
 const matches=[];
 for(const m of classMethods(basicSkill)){
  if(!m.add(0x20).readPointer().equals(basicSkill)||m.add(0x18).readPointer().readCString()!=='OnCastFinish'||argc(m)!==3||flags(m,out)&0x10||!named(result(m),'Void','System'))continue;
  const first=param(m,0),reason=param(m,1),last=param(m,2),reasonClass=classFrom(reason);
  if(byRef(first)||!classFrom(first).equals(ability)||!named(reason,'FinishReason','')||!isEnum(reasonClass)||!declaring(reasonClass).equals(ability)||valueSize(reasonClass,out)!==4||!boolean(last))continue;
  const address=m.readPointer();if(!address.isNull()&&Process.findModuleByAddress(address)?.name===il.name)matches.push({address,reasonClass});
 }
 if(matches.length!==1)throw new Error('unsupported BasicSkill.OnCastFinish signature');
 const afters=[];
 for(const m of classMethods(character)){
  if(!m.add(0x20).readPointer().equals(character)||m.add(0x18).readPointer().readCString()!=='OnAfterSkill'||argc(m)!==2||flags(m,out)&0x10||!named(result(m),'Void','System'))continue;
  const skill=param(m,0),reason=param(m,1);
  if(byRef(skill)||!classFrom(skill).equals(basicSkill)||byRef(reason)||!classFrom(reason).equals(matches[0].reasonClass))continue;
  const address=m.readPointer();if(!address.isNull()&&Process.findModuleByAddress(address)?.name===il.name)afters.push(address);
 }
 if(afters.length!==1)throw new Error('unsupported Character.OnAfterSkill signature');
 return {address:matches[0].address,afterSkill:afters[0],wait:fields.m_waitForSkillEnd,basicSkill,character,skillData,bObject,entity,
  characterData:sourceCharacterClasses.data,assignable:api('il2cpp_class_is_assignable_from','bool',['pointer','pointer'])};
}
// Optional lifecycle capability: verify the enum owner and literal values in live metadata.
function resolveCharacterLifecycle(character,entity,bObject,controller){
 const from=api('il2cpp_class_from_type','pointer',['pointer']);
 const parent=api('il2cpp_class_get_declaring_type','pointer',['pointer']);
 const byref=api('il2cpp_type_is_byref','bool',['pointer']);
 const argc=api('il2cpp_method_get_param_count','uint',['pointer']);
 const param=api('il2cpp_method_get_param','pointer',['pointer','uint']);
 const result=api('il2cpp_method_get_return_type','pointer',['pointer']);
 const flags=api('il2cpp_method_get_flags','uint',['pointer','pointer']);
 const isEnum=api('il2cpp_class_is_enum','bool',['pointer']);
 const size=api('il2cpp_class_value_size','int',['pointer','pointer']);
 const fieldFlags=api('il2cpp_field_get_flags','uint',['pointer']);
 const literal=api('il2cpp_field_static_get_value','void',['pointer','pointer']);
 const scratch=Memory.alloc(8);
 function signature(owner,name,parameters){
  const matches=[];
  for(const m of classMethods(owner)){
   if(!m.add(0x20).readPointer().equals(owner)||m.add(0x18).readPointer().readCString()!==name||argc(m)!==parameters.length||(flags(m,scratch)&0x10))continue;
   const r=result(m),rk=from(r);if(byref(r)||className(rk)!=='Void'||rk.add(0x18).readPointer().readCString()!=='System')continue;
   const types=parameters.map((_,i)=>param(m,i));
   if(types.some((t,i)=>byref(t)||!parameters[i](from(t))))continue;
   const address=m.readPointer();if(!address.isNull()&&Process.findModuleByAddress(address)?.name===il.name)matches.push({address,types});
  }
  if(matches.length!==1)throw new Error('unsupported lifecycle signature '+name);
  return matches[0];
 }
 let reasonClass=null;
 const finish=signature(controller,'OnCharacterFinished',[k=>k.equals(character),k=>{
  if(className(k)!=='FinishReason'||!parent(k).equals(entity)||!isEnum(k)||size(k,scratch)!==4)return false;
  reasonClass=k;return true;
 }]);
 const expected={NONE:0,REACH_EXIT:1,HP_ZERO:2,FALLDOWN:3,WITHDRAW:4,DEADLIKE_WITHDRAW:5,SILENT_WITHDRAW:6,OTHER:7,HP_ZERO_WITH_NO_SOURCE:8,REPLACED:9,RESPAWN_SELF:10,MOVE_LIKE_RESPAWN_SELF:11,MOVE_LIKE_RESPAWN_EXTERNAL:12};
 const table=reasonClass.add(0x80).readPointer(),count=reasonClass.add(0x124).readU16(),seen=new Set();
 if(count>64)throw new Error('unbounded finish enum');
 for(let i=0;i<count;i++){
  const f=table.add(i*32),name=f.readPointer().readCString();if(!(name in expected))continue;
  if(!f.add(16).readPointer().equals(reasonClass)||(fieldFlags(f)&0x40)===0)throw new Error('nonliteral finish enum');
  literal(f,scratch);if(scratch.readS32()!==expected[name])throw new Error('unsupported finish enum value');seen.add(name);
 }
 if(seen.size!==Object.keys(expected).length)throw new Error('incomplete finish enum');
 expectFields(bObject,{'<instanceUid>k__BackingField':0x18,'<borned>k__BackingField':0x25,'<isDisappeared>k__BackingField':0x26});
 const born=signature(character,'Born',[]).address,baseBorn=signature(bObject,'Born',[]).address;
 if(born.equals(baseBorn))throw new Error('Character.Born aliases the BObject entry hook');
 return {character,bObject,finish:finish.address,born,
  assignable:api('il2cpp_class_is_assignable_from','bool',['pointer','pointer']),reasons:expected};
}
function resolveMitigationMethods(formula,entity,modifier,bObject){
 if(!formula)throw new Error('BattleFormula missing');
 const classFrom=api('il2cpp_class_from_type','pointer',['pointer']);
 const declaringClass=api('il2cpp_class_get_declaring_type','pointer',['pointer']);
 const isByRef=api('il2cpp_type_is_byref','bool',['pointer']);
 const isValueType=api('il2cpp_class_is_valuetype','bool',['pointer']);
 const valueSize=api('il2cpp_class_value_size','int',['pointer','pointer']);
 const paramCount=api('il2cpp_method_get_param_count','uint',['pointer']);
 const paramAt=api('il2cpp_method_get_param','pointer',['pointer','uint']);
 const resultOf=api('il2cpp_method_get_return_type','pointer',['pointer']);
 const flagsOf=api('il2cpp_method_get_flags','uint',['pointer','pointer']);
 const metadataOut=Memory.alloc(4);
 function valueTypeSize(klass){
  return !klass.isNull()&&isValueType(klass)?valueSize(klass,metadataOut):0;
 }
 function fixedPoint(klass){return valueTypeSize(klass)===8&&className(klass)==='FP';}
 function signature(klass,name,count,isStatic,match,returnMatches=fixedPoint){
  const matches=[];
  for(const method of classMethods(klass,'invalid mitigation method metadata')){
   if(!method.add(0x20).readPointer().equals(klass)||method.add(0x18).readPointer().readCString()!==name
      ||paramCount(method)!==count||!!(flagsOf(method,metadataOut)&0x10)!==isStatic
      ||isByRef(resultOf(method))||!returnMatches(classFrom(resultOf(method))))continue;
   const params=Array.from({length:count},(_,index)=>paramAt(method,index));
   if(match(params)){
    const address=method.readPointer();
    if(!address.isNull()&&Process.findModuleByAddress(address)?.name===il.name)
     matches.push({address,params});
   }
  }
  if(matches.length!==1)throw new Error('unsupported mitigation signature '+name);
  return matches[0];
 }
 function named(type,name){return !isByRef(type)&&className(classFrom(type))===name;}
 function entityParam(type){return !isByRef(type)&&classFrom(type).equals(entity);}
 const outer=signature(formula,'CalculateDamage',5,true,params=>{
  const attack=classFrom(params[4]);
  return entityParam(params[0])&&entityParam(params[1])&&named(params[2],'Boolean')&&named(params[3],'Boolean')
   &&isByRef(params[4])&&!attack.isNull()&&className(attack)==='AttackInfo'&&declaringClass(attack).equals(formula);
 });
 const attack=classFrom(outer.params[4]);
 const attackSize=valueTypeSize(attack);
 const damageType=fieldOffsets(attack,['damageType']).damageType-0x10;
 if(attackSize<=16||attackSize>256||damageType<0||damageType%4!==0||damageType+4>attackSize||!isValueType(modifier))
  throw new Error('unsupported mitigation value-type ABI');
 const internal=signature(formula,'CalculateDamageInternal',4,true,params=>
  !isByRef(params[0])&&classFrom(params[0]).equals(attack)
  &&params.slice(1,3).every(type=>!isByRef(type)&&fixedPoint(classFrom(type)))&&entityParam(params[3]));
 const final=signature(attack,'GetFinalAtk',0,false,()=>true);
 const resolved={outer:outer.address,internal:internal.address,final:final.address,damageType};
 try{
  resolved.noEvent=signature(formula,'CalculateDamageNoEvent',3,true,params=>
   entityParam(params[0])&&entityParam(params[1])&&!isByRef(params[2])&&classFrom(params[2]).equals(attack)).address;
 }catch(e){cfg.mitigationNoEventError=String(e);}
 try{
  if(!bObject||valueTypeSize(modifier)<0x90)throw new Error('unsupported damage Modifier ABI');
  expectFields(bObject,{'<instanceUid>k__BackingField':0x18});
  expectFields(modifier,{'<originAtk>k__BackingField':0x90,'<originValue>k__BackingField':0x98});
  resolved.factories=[7,8].map(count=>signature(modifier,'NewDamageModifierAfterCalculate',count,true,params=>{
   const index=count-6;
   return params.slice(0,index).every(type=>!isByRef(type)&&fixedPoint(classFrom(type)))&&
    named(params[index],'DamageType')&&named(params[index+1],'SourceApplyWay')&&
    entityParam(params[index+2])&&entityParam(params[index+3])&&
    named(params[index+4],'SourceAttackType')&&declaringClass(classFrom(params[index+4])).equals(modifier)&&
    !isByRef(params[index+5])&&fixedPoint(classFrom(params[index+5]));
  },result=>result.equals(modifier)).address);
  if(resolved.factories[0].equals(resolved.factories[1]))throw new Error('shared damage factory address');
 }catch(e){resolved.factories=null;cfg.mitigationFactoryError=String(e);}
 return resolved;
}
try{
 const size=Memory.alloc(8), assemblies=api('il2cpp_domain_get_assemblies','pointer',['pointer','pointer'])(domain,size);
 const imageOf=api('il2cpp_assembly_get_image','pointer',['pointer']), imageName=api('il2cpp_image_get_name','pointer',['pointer']);
 const classCount=api('il2cpp_image_get_class_count',probeAdapter.imageSizeType,['pointer']),classAt=api('il2cpp_image_get_class','pointer',['pointer',probeAdapter.imageSizeType]);
 let im;
 for(let i=0;i<size.readU64().toNumber();i++){const x=imageOf(assemblies.add(i*8).readPointer());if(imageName(x).readCString()==='Assembly-CSharp.dll'){im=x;break;}}
 if(!im)throw new Error('Assembly-CSharp not found');
 const wanted=new Set(['Entity','Unit','Buff','BuffContainer','BlockDamage','Modifier','BattleController',
  'Character','BasicSkill','SkillData',...probeAdapter.requiredClasses]);const found={};
 const enemyClasses=new Set(['Enemy','BObject','Attributes']);
 const optionalClasses=new Set([...enemyClasses,'BattleFormula','Ability']);
 const totalNames=atomicShieldTotal?new Set([...[...ATOMIC_SHIELD_TOTAL_SPECS,...ATOMIC_SHIELD_CHAIN_SPECS].map(s=>s.full.split('.').at(-1)),
  ...ATOMIC_SHIELD_TOTAL_SKIPPED_ACTIONS.map(s=>s.key),'SetSharedFlag','ActionNode','BlockDamage','IsBlackboardZero','Blackboard','SortedDoubleBufferedBuffList']):null;
 if(observeSourceCharacterUid)optionalClasses.add('BattleCharacterData');
 for(let i=0,n=classCount(im);i<n;i++){
  // A null row cannot be named. Required classes are still checked below;
  // null is neither a readiness signal nor permission to ignore bad metadata.
  const k=classAt(im,i);if(probeAdapter.allowNullClassRows&&k.isNull())continue;
  if(atomicShieldTotal&&i<65536)atomicShieldTotalClassIndices.set(k.toString(),i);
  const name=className(k);
  if(totalNames?.has(name)){
   const full=atomicQualifiedClass(k),spec=[...ATOMIC_SHIELD_TOTAL_SPECS,...ATOMIC_SHIELD_CHAIN_SPECS].find(s=>s.full===full);
   const key=spec?.key??({'Torappu.Battle.Action.ActionNode':'ActionNode','Torappu.Battle.Action.Nodes.BlockDamage':'BlockDamage',
    'Torappu.Battle.Action.Nodes.IsBlackboardZero':'IsBlackboardZero','Torappu.Blackboard':'Blackboard',
    'Torappu.Battle.Buff.SortedDoubleBufferedBuffList':'SortedDoubleBufferedBuffList',
    ...Object.fromEntries([...ATOMIC_SHIELD_TOTAL_SKIPPED_ACTIONS.map(s=>s.key),'SetSharedFlag'].map(key=>['Torappu.Battle.Action.Nodes.'+key,key]))}[full]??null);
   if(key){if(key in atomicShieldTotalClasses)atomicShieldTotalClasses[key]=null;else atomicShieldTotalClasses[key]=k;}
  }
  if(!wanted.has(name)&&!optionalClasses.has(name))continue;
  const ns=classNamespace(k);
  const expectedNs=(['BuffContainer','BlockDamage'].includes(name)?'':
    (name==='SkillData'||name==='LevelData'?'Torappu':'Torappu.Battle'));
  if(ns!==expectedNs)continue;
  if(name in found){
   if(wanted.has(name))throw new Error('ambiguous class '+name);
   found[name]=null;
  }else found[name]=k;
 }
 for(const name of wanted)if(!found[name])throw new Error('class not found '+name);
 if(atomicShieldTotal)atomicShieldTotalClasses.Buff=found.Buff;
 settlementCharacterClass=found.Character;
 expectFields(found.Entity,{'m_hp':0x40,'<id>k__BackingField':0x148});
 expectFields(found.Buff,{'m_source':0x18,'m_blackboard':0xb8,'<key>k__BackingField':0x208,'<instanceUid>k__BackingField':0x218,'<hasShield>k__BackingField':0x27c});
 expectFields(found.Modifier,{'m_source':0x10,'m_target':0x20,'m_originalSource':0x30,'m_value':0x40,'realDelta':0x58,'<targetType>k__BackingField':0x70,'<damageType>k__BackingField':0x78,'<cancelReason>k__BackingField':0x80});
 if(atomicSourceReferenceEnabled())try{
  expectFields(found.Modifier,{__Hotfix0_get_source:0xe8});
  atomicSourceReferenceClasses=Object.freeze({Modifier:found.Modifier,Entity:found.Entity});
  probeAdapter.configureSourceReference?.(atomicSourceReferenceClasses);
 }catch(_){cfg.sourceReferenceReason='source_evidence_unavailable';}
 // FIXED_FRAME_COUNT is verified from the current class metadata, not an old battle object.
 expectFields(found.BattleController,probeAdapter.controllerFields);
 probeAdapter.validateClasses(found);
 if(observeSourceCharacterUid){
  try{
   expectFields(found.Character,{'<data>k__BackingField':characterDataOffset});
   expectFields(found.BattleCharacterData,{uniqueId:0x6c});
   sourceCharacterClasses={character:found.Character,data:found.BattleCharacterData};
  }catch(e){cfg.sourceCharacterUidError=String(e);}
 }
 try{mitigationMethods=resolveMitigationMethods(found.BattleFormula,found.Entity,found.Modifier,found.BObject);}
 catch(e){cfg.mitigationError=String(e);}
 const CF=fieldOffsets(found.Character,['m_skill']);
 const BF=fieldOffsets(found.BasicSkill,['m_owner','m_data']);
 const SF=fieldOffsets(found.SkillData,['prefabKey','skillId','name']);
 skillF={charSkill:CF.m_skill,owner:BF.m_owner,data:BF.m_data,
  prefab:SF.prefabKey,id:SF.skillId,name:SF.name};
 try{characterLifecycleMethods=resolveCharacterLifecycle(found.Character,found.Entity,found.BObject,found.BattleController);}
 catch(e){cfg.characterLifecycleError=String(e);}
 try{skillCastStateMethods=resolveSkillCastState(found.BasicSkill,found.Character,found.SkillData,found.Ability,found.BObject,found.Entity);}
 catch(e){cfg.skillCastStateError=String(e);}
 clock=found.BattleController.add(0xb8).readPointer().add(0x14);
 try{
  probeAdapter.validateTerminalController(found.BattleController);
  terminalMethods={controller:found.BattleController,
   destroy:uniqueMethod(found.BattleController,'OnDestroy',0),
   state:uniqueMethod(found.BattleController,'set_state',1)};
 }catch(e){if(probeAdapter.terminalRequired)throw e;cfg.terminalError=String(e);}
 try{autoChessRoundResetMethod=resolveAutoChessRoundReset(found.BattleController);}
 catch(e){cfg.autoChessRoundResetError=String(e);}
 // Init and movement share the layer update, but Init can find a tile before
 // Born completes. Observe both transitions and emit once both are true.
 try{
  if(!found.Enemy||!found.BObject)throw new Error('enemy entry classes unavailable');
  expectFields(found.Enemy,{'m_currentTile':enemyTileOffset});
  expectFields(found.BObject,{'<instanceUid>k__BackingField':0x18,
   '<borned>k__BackingField':0x25,'<isDisappeared>k__BackingField':0x26});
  enemyEntryConfig={enemy:found.Enemy,bObject:found.BObject,
   assignable:api('il2cpp_class_is_assignable_from','bool',['pointer','pointer']),
   layer:uniqueMethod(found.Enemy,'_UpdatePlayerSideAndMapLayer',0),
   born:uniqueMethod(found.BObject,'Born',0),
   recycle:uniqueMethod(found.BObject,'OnRecycle',0)};
 }catch(e){cfg.enemyEntryError=String(e);}
 if(enemyEntryConfig){
  try{
   if(!found.Attributes)throw new Error('enemy attribute class unavailable');
   expectFields(found.Entity,{'m_attributes':0xb0});
   expectFields(found.Attributes,{'m_cachedData':0x68});
   enemyAttributesReady=true;
  }catch(e){/* Enemy identity is still observable. */}
  try{enemyPhaseMethods={fakeDeath:uniqueMethod(found.Enemy,'DoFakeDeath',1),
    reborn:uniqueMethod(found.Enemy,'DoReborn',1)};}
  catch(e){cfg.enemyPhaseError=String(e);}
  try{
   expectFields(found.Entity,{'<finishReason>k__BackingField':0x158});
   enemyStateMethods={finish:uniqueMethod(found.Enemy,'OnFinish',1),
    hp:uniqueMethod(found.Entity,'SetHpInternal',4),
    directHp:uniqueMethod(found.Entity,'SetHpInternalDirectly',1)};
  }catch(e){cfg.enemyStateError=String(e);}
  if(enemyStateMethods){
   try{enemyStateMethods.attributes=uniqueMethod(found.Entity,'OnAttributeDirty',2);}
   catch(e){cfg.enemyMaxHpError=String(e);}
   try{enemyStateMethods.trapFinish=uniqueMethod(found.Entity,'OnFinish',1);}
   catch(e){cfg.stageObjectFinishError=String(e);}
  }
 }
 for(const [owner,k] of Object.entries(found)){
  if(['Modifier','BattleController'].includes(owner)||optionalClasses.has(owner))continue;
  for(const m of classMethods(k,'method count invalid')){
   if(!m.add(0x20).readPointer().equals(k))continue;
   const name=m.add(0x18).readPointer().readCString();
   const skillStart=['OnSkillStart','SwitchToSkillState','OnSkillCastSucceed','OnToggleSkillStart','OnSkillRetriggered'];
   const skillEnd=['OnSkillFinish','SwitchOutFromSkillState','OnAfterSkill'];
   if(['OnTakeDamage','OnBlockDamage'].includes(name) || owner==='BlockDamage'&&['Execute','_AssignDynamicVar'].includes(name) || (owner==='Entity'||owner==='Unit')&&['ApplyModifier','OnAppliedModifier','OnTakeHeal','OnTakeDamage','OnAfterOutputDamage'].includes(name) || owner==='Character'&&(skillStart.includes(name)||skillEnd.includes(name))) cfg.methods.push({owner,name,address:m.readPointer().toString()});
  }
 }
 for(const key of ['Entity.ApplyModifier','Buff.OnTakeDamage','BlockDamage._AssignDynamicVar'])if(!cfg.methods.some(m=>m.owner+'.'+m.name===key))throw new Error('required method missing '+key);
 if(atomicHpMain&&cfg.methods.some(m=>m.owner==='BlockDamage'&&m.name==='Execute')){
  try{atomicShieldCopyMethod=resolveAtomicShieldCopyMethod(found.BlockDamage,found.Buff,found.Modifier);atomicShieldCopyClass=found.BlockDamage;}
  catch(e){cfg.atomicShieldCopyError=String(e);}
 }
 if(atomicShieldTotal)try{atomicShieldTotalMethods=resolveAtomicShieldTotalMethods(atomicShieldTotalClasses);}
 catch(e){cfg.atomicShieldTotalReason=probeAdapter.moduleName==='GameAssembly.dll'?'readiness_unavailable':'platform_unverified';}
 const skillStarts=cfg.methods.filter(m=>m.owner==='Character'&&['OnSkillStart','SwitchToSkillState','OnSkillCastSucceed','OnToggleSkillStart','OnSkillRetriggered'].includes(m.name));
 const skillEnds=cfg.methods.filter(m=>m.owner==='Character'&&['OnSkillFinish','SwitchOutFromSkillState','OnAfterSkill'].includes(m.name));
 cfg.skillReady=skillStarts.length>0&&skillEnds.length>0;
 try{
  const finished=uniqueMethod(found.BattleController,'OnCharacterFinished',2);
  cfg.methods.push({owner:'BattleController',name:'OnCharacterFinished',address:finished.toString()});
 }catch(e){cfg.skillFinishError=String(e);}
 if(typeof probeAdapter.prepareCaptureMetadata==='function')probeAdapter.prepareCaptureMetadata({found,clock,skillF,mitigationMethods,skillCastStateMethods,characterLifecycleMethods,enemyEntryConfig,enemyStateMethods,terminalMethods,
  atomic_shield_copy:atomicHpMain&&atomicShieldCopyMethod!==null,
  ...(atomicSourceReferenceClasses?{source_reference:atomicSourceReferenceClasses}:{}),
  ...(atomicShieldTotalMethods?{atomic_shield_total:atomicShieldTotalMethods}:{}),
  ...(atomicNominalResult?{atomic_nominal_result:true}:{})});
} finally {api('il2cpp_thread_detach','void',['pointer'])(thread);}
// A callback increments epoch on entry and remains active until its native
// invocation returns. RPC marks are serialized with these JS callbacks.
let sequence=0, hpSequence=0, epoch=0, active=0, fatal=null, stopped=false;
let queueRecoveryPending=false;
const activeHooks=new Map();
let enemyEntryReady=false,enemyEntryUnknown=false,enemyEntryFrame=null;
const awaitingEnemyTile=new Map(),enemyClassCache=new Map(),enemyBirthProofs=new Map();
let enemyPhaseReady=false,enemyPhaseUnknown=false;
const enemyHealthPhases=new Map(),pendingEnemyRebirth=new Map();
let enemyStateReady=false,enemyStateUnknown=false;
let enemyMaxHpReady=false;
// C8 binds originals at Apply, even when the optional output observer is
// unavailable. Outputs still identify conflicts or unowned activity.
const outputObserverAvailable=cfg.methods.filter(m=>m.owner==='Entity'&&m.name==='OnAfterOutputDamage').length===1;
const ledgerCallsObservable=atomicHitEvidence&&['Unit.OnTakeDamage','BlockDamage._AssignDynamicVar'].every(
 key=>cfg.methods.filter(m=>m.owner+'.'+m.name===key).length===1);
const enemyDamageReady=!!enemyEntryConfig&&(atomicHitEvidence?
 cfg.methods.filter(m=>m.owner==='Entity'&&m.name==='ApplyModifier').length===1:outputObserverAvailable);
let enemyDamageUnknown=false;
let damageSettlementClock=null,damageSettlementScope=0,damageSettlementIssue=null,damageSettlementController=null;
let damageSettlementUnlocalizedUnknown=false;
const damageSettlementSourceIssues=new Map(),DAMAGE_SETTLEMENT_SOURCE_ISSUE_LIMIT=128;
const damageSettlementFailureSamples=new Map(),DAMAGE_SETTLEMENT_FAILURE_SAMPLE_LIMIT=16;
let publicationFailureSamples=null;
const enemyHpWrites=new Map();
// Listener setup can observe a new scope before the helpers below are defined.
// These owners must already exist when resetDamageSettlementScope runs.
// Root transactions keyed by settlement scope so a per-frame certificate can
// be attached to its hit when it is finally published. Bounded by age/scope.
const atomicTransactions=new Map();
let atomicHpPendingFrames=0;
const shieldByFrame=new Map(),shieldUnknownByFrame=new Map();
const formulaScopes=new Map(),pendingFormulaDamage=new Map(),activeDamageFactories=new Set();
// Recoverable per-event gaps do not close the whole event stream.
const unknownSources=new Set();
const engagementUnknownSources=new Set();
let shieldUnknown=false;
let damageUnknown=false;
let bossDamageUnknown=false;
let engagementUnknown=false;
let skillUnknown=false;
// Recoverable unattributable callbacks are counted, not escalated globally.
let skippedUnattributed=0;
const EVENT_BUFFER_LIMIT=100000,HP_CONTEXT_BUFFER_LIMIT=10000;
const eventStore=new ArkdpsEventStore({maxEvents:EVENT_BUFFER_LIMIT});
const queue=eventStore.events,hpContext=eventStore.contexts;
// Internal provenance only; never a new or rewritten field on the wire event.
const queueSettlementScopes=new WeakMap();
let hpContextDropped=0;
let autoChessRoundStart=null,autoChessUnclaimedZero=null;
const AUTOCHESS_ROUND_START_EVENT_LIMIT=2048;
const stacks=new Map(), hooks=[];
// Temporary capture control owns listeners, never the event queue or ACK cursor.
const captureHooks=[];
let capturePaused=false,captureBlocked=false,captureInterrupted=false;
let captureRevision=0,captureGeneration=0,captureCallbacks=0;
function attachCaptureListener(entry){
 entry.listener=Interceptor.attach(entry.address,entry.callbacks);
}
function attachEventHook(address,callbacks){
 const entry={address,callbacks:null,listener:null,detached:false};
 function enter(receiver,callback,first,second){
  receiver.arkdpsCaptureAdmitted=!captureBlocked&&!stopped;
  if(!receiver.arkdpsCaptureAdmitted)return;
  captureCallbacks++;
  try{return callback?.call(receiver,first,second);}
  catch(e){receiver.arkdpsCaptureAdmitted=false;captureCallbacks--;throw e;}
 }
 function leave(receiver,callback,value){
  if(!receiver.arkdpsCaptureAdmitted)return;
  try{return callback?.call(receiver,value);}
  finally{receiver.arkdpsCaptureAdmitted=false;captureCallbacks--;}
 }
 // Keep the prepared contract, labels and private direct-HP entry points.
 // Both transports participate in the same pause admission/lifetime gate.
 entry.callbacks={...callbacks,
  onEnter(args){return enter(this,callbacks.onEnter,args);},
  onLeave(result){return leave(this,callbacks.onLeave,result);}
 };
 if(typeof callbacks.arkdpsDirectHpEntry==='function'){
  entry.callbacks.arkdpsDirectHpEntry=function(enemy,io){return enter(this,callbacks.arkdpsDirectHpEntry,enemy,io);};
  entry.callbacks.arkdpsDirectHpLeave=function(io){return leave(this,callbacks.arkdpsDirectHpLeave,io);};
 }
 if(!captureBlocked||globalThis.__arkdpsNativeCaptureControl===true)
  attachCaptureListener(entry);
 captureHooks.push(entry);
 return {detach(){entry.detached=true;if(entry.listener){entry.listener.detach();entry.listener=null;}}};
}
function str(p){if(p.isNull())return null;const n=p.add(0x10).readS32();if(n<0||n>200)throw new Error('bad string');return p.add(0x14).readUtf16String(n);}
function fp(p){return p.readS64().toNumber()/4294967296;}
// Several independent settlement checks need the same decoded identity.
// Retain successful primitives only, never a pointer or an attribution verdict.
const entityReadsByPoint=new WeakMap();
function entityReadSlot(p){
 const point=typeof __arkdpsOwnedIdentityPoint==='function'?__arkdpsOwnedIdentityPoint(p):null;
 if(!point)return null;
 let entities=entityReadsByPoint.get(point);
 if(!entities){entities=new Map();entityReadsByPoint.set(point,entities);}
 let slot=entities.get(p.value);
 if(!slot&&entities.size<8){slot={};entities.set(p.value,slot);}
 return slot;
}
function readEntityCid(p){
 const slot=entityReadSlot(p);
 if(slot?.cid)return slot.cid;
 const cid=(typeof __arkdpsOwnedEntityCid==='function'?__arkdpsOwnedEntityCid(p):null)??str(p.add(0x148).readPointer());
 if(slot&&cid)slot.cid=cid;
 return cid;
}
function entityId(p){if(p.isNull())throw new Error('missing source entity');const id=readEntityCid(p);if(!id)throw new Error('missing source identity');return id;}
const sourceCharacterLineage=new Map();
function isCharacterSourceClass(klass){
 const base=sourceCharacterClasses.character;
 const captured=typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()&&typeof probeAdapter.captureClassLineage==='function'
  ?immutableClassLineage(klass):null;
 if(klass.equals(base))return true;
 const key=klass.toString();
 if(sourceCharacterLineage.has(key))return sourceCharacterLineage.get(key);
 for(const current of captured??immutableClassLineage(klass)){
  if(current.equals(base)){
   sourceCharacterLineage.set(key,true);
   return true;
  }
 }
 // Only a complete, closed lineage can certify a negative result.
 sourceCharacterLineage.set(key,false);
 return false;
}
function sourceCharacterUid(source,sourceId){
 if(!sourceCharacterClasses||!sourceId||!own(sourceId))return;
 try{
  // The verified Character.data field is inherited by Token, including
  // enemy-side tokens. Its data UID belongs to the roster identity domain.
  if(source.isNull())return;
  const slot=entityReadSlot(source);
  if(slot?.uidSource===sourceId)return slot.uid;
  if(!isCharacterSourceClass(source.readPointer()))return;
  const data=source.add(characterDataOffset).readPointer();
  if(data.isNull()||!data.readPointer().equals(sourceCharacterClasses.data))return;
  const uid=data.add(0x6c).readU32();
  if(uid>0){
   if(slot){slot.uid=uid;slot.uidSource=sourceId;}
   return uid;
  }
 }catch(e){/* Native identity unavailable; keep the original event. */}
}
function resetDamageSettlementScope(){
 if(typeof probeAdapter.discardInitialBoundary==='function')probeAdapter.discardInitialBoundary('settlement_scope_changed');
 damageSettlementClock=null;
 damageSettlementScope++;
 if(atomicHitEvidence)hitReferenceSamples=newHitReferenceSamples();
 // Atomic root transactions are keyed by the settlement scope; a new round
 // must not inherit an open ledger from the previous one.
 if(atomicHpMain&&atomicHpPendingFrames>0)fatal='atomic HP scope reset before root commit';
 atomicTransactions.clear();
 // A new battle begins here. Ambiguous source ids named by the previous battle
 // are not evidence about this one, whose ids are renumbered from scratch.
 unknownSources.clear();engagementUnknownSources.clear();
 enemyDamageUnknown=false;
 damageSettlementIssue=null;
 damageSettlementUnlocalizedUnknown=false;
 damageSettlementSourceIssues.clear();
 damageSettlementFailureSamples.clear();publicationFailureSamples=null;
 damageSettlementController=null;
 shieldByFrame.clear();shieldUnknownByFrame.clear();
 // Receivers can still own an old batch. Retire only the lookup references,
 // never its contents, so their normal return cleanup remains valid.
 pendingFormulaDamage.clear();
}
function damageSettlementStamp(frame,game_time,withEventScope=true){
 // A Defense Protocol round can reuse the whole Unity battle object. Check
 // both clock readings before any callback can report uncertainty for it.
 if(damageSettlementClock&&probeAdapter.clockRegressed(damageSettlementClock,frame,game_time)){
  probeAdapter.onClockRegression();
  resetDamageSettlementScope();
 }
 const sample={frame,game_time,settlementScope:damageSettlementScope};
 if(damageSettlementClock&&!sameMitigationTime(damageSettlementClock,sample))
  for(const thread of pendingFormulaDamage.keys())retireFormulaThread(thread,sample);
 damageSettlementClock=sample;
 return withEventScope?stampEventScope(sample):sample;
}
function stampEventScope(sample){
 if(typeof probeAdapter.stampClock==='function'){
  try{
   probeAdapter.stampClock(sample);
   if(sample.native_autochess_scope&&typeof sample.native_autochess_scope==='object')
    sample.native_autochess_scope={...sample.native_autochess_scope};
  }catch(e){
   sample.native_autochess_scope={protocol_version:1,status:'unknown',verified_same_frame:false,
    frame:sample.frame,game_time:sample.game_time,reason:'native scope observation failed'};
  }
  if(sample.native_autochess_scope?.status==='unknown'&&sample.native_scope_rejection)
   sample.native_autochess_scope.rejection=sample.native_scope_rejection;
  delete sample.native_scope_rejection;
 }
 return sample;
}
function observeDamageSettlementController(identity,{starting=false}={}){
 const key=[identity.controller,identity.native,identity.stats,identity.level].join(':');
 if(starting&&damageSettlementController!==null&&damageSettlementController!==key)
  resetDamageSettlementScope();
 damageSettlementController??=key;
}
function markDamageSettlementUnknown(when,reason,scope){
 if(!enemyDamageReady)return;
 if(when?.settlementScope!==damageSettlementScope)return;
 enemyDamageUnknown=true;
 damageSettlementIssue??={frame:when.frame,game_time:when.game_time,sequence,reason};
 if(damageSettlementUnlocalizedUnknown)return;
 const issue=verifiedSettlementIssueSource(scope,when);
 if(!issue){damageSettlementUnlocalizedUnknown=true;return;}
 const key=JSON.stringify([issue.native_autochess_scope.scope_key,issue.source,issue.source_character_uid]);
 if(damageSettlementSourceIssues.has(key))return;
 if(damageSettlementSourceIssues.size>=DAMAGE_SETTLEMENT_SOURCE_ISSUE_LIMIT){
  damageSettlementUnlocalizedUnknown=true;return;
 }
 damageSettlementSourceIssues.set(key,issue);
}
// An actor-local proof gap needs more than a cached character id. Preserve
// the exact ApplyModifier/owner/target scope; this anchor never supplies HP.
// Qualify the enemy-HP ledger independently from proving a hit's HP amount.
// Character/token targets may legitimately have BObject UID zero before Born;
// their stable native class/identity excludes them without an enemy certificate.
function readSettlementDomain(target,modifier,when){
 if(!enemyDamageReady)return {kind:'disabled'};
 const point={kind:'unknown',target,modifier,when};
 try{
  const raw=typeof __arkdpsOwnedModifierFacts==='function'?__arkdpsOwnedModifierFacts(modifier,null,target):null;
  point.type=raw?raw.type:modifier.add(0x68).readS32();point.targetType=raw?raw.targetType:modifier.add(0x60).readS32();
  if(!target||target.isNull())return point;
  point.id=targetKey(target);point.klass=raw?ptr(raw.targetClass):target.readPointer();
  point.uid=raw?raw.targetUid:target.add(0x18).readU32();
  if(!point.id||point.klass.isNull()||!Number.isInteger(point.uid)||point.uid<0||point.uid>0xffffffff||
     !enemyEntryConfig?.assignable(enemyEntryConfig.bObject,point.klass))return point;
  if(point.id.startsWith('enemy_')||point.id.startsWith('trap_'))point.kind='potential';
  else if(!enemyEntryConfig.assignable(enemyEntryConfig.enemy,point.klass)){
   if(point.id.startsWith('token_'))point.kind='unrelated';
   else if(point.id.startsWith('char_')&&settlementCharacterClass&&
           enemyEntryConfig.assignable(settlementCharacterClass,point.klass)){
    point.kind='unrelated';point.nonEnemyCharacter=true;
   }
  }
 }catch(e){/* Unreadable or unknown identity is never proof of an unrelated target. */}
 return point;
}
function settlementDamageOperation(point){
 return !!point&&point.targetType===0&&[1,2,3,5].includes(point.type);
}
function sameSettlementDomain(a,b,ignoreUid=false){
 return !!a&&!!b&&a.kind!=='unknown'&&b.kind!=='unknown'&&
  a.modifier.equals(b.modifier)&&a.target.equals(b.target)&&a.klass.equals(b.klass)&&
  a.id===b.id&&(ignoreUid||a.uid===b.uid)&&a.type===b.type&&a.targetType===b.targetType&&
  !!a.when&&!!b.when&&sameMitigationTime(a.when,b.when);
}
function sameNonEnemyCharacterTarget(entry,current){
 return entry?.nonEnemyCharacter===true&&current?.nonEnemyCharacter===true&&
  entry.kind==='unrelated'&&current.kind==='unrelated'&&entry.target.equals(current.target)&&
  entry.klass.equals(current.klass)&&entry.id===current.id&&entry.when&&current.when&&
  sameMitigationTime(entry.when,current.when);
}
function sameNonEnemyCharacterDomain(entry,current){
 // Instance UID belongs to a character's own lifecycle, not to the enemy HP
 // ledger. This exclusion supplies no source identity or numeric certificate.
 return sameNonEnemyCharacterTarget(entry,current)&&sameSettlementDomain(entry,current,true);
}
function ambiguousNonEnemyDomain(scope){
 return scope&&(scope.settlementDomainPotential||scope.mitigationModifierReused||
  scope.nestedModifierConflict||scope.nestedCrossThreadActivity);
}
function retiredFriendlyToken(scope,entry,current){
 // Only the controlled PC path holds a verified source across the callbacks.
 // A UID reset can exclude a dying friendly target, never certify enemy HP.
 if(!entry?.id?.startsWith('token_')||entry.kind!=='unrelated'||current.kind!=='unrelated'||
    !entry.uid||current.uid!==0||!sameSettlementDomain(entry,current,true)||
    !settlementDamageOperation(entry)||scope.atomicSourceReference?.status!=='valid'||
    scope.atomicSourceConflict||scope.settlementDomainUncertain||ambiguousNonEnemyDomain(scope)||
    scope.targetHpWriterOverlap||scope.targetHitAmbiguous||scope.hpWriterCrossThread||
    scope.hpWriterCount!==1||scope.maxHpWriterCount||scope.targetHit?.uid!==entry.uid||
    !(scope.hpBefore>0)||scope.targetHit.hpBefore!==scope.hpBefore)return false;
 try{
  return !!settlementCharacterClass&&enemyEntryConfig.assignable(settlementCharacterClass,current.klass)&&
   targetHp(current.target)===0;
 }catch(e){return false;}
}
function observeNestedNonEnemyDomain(scope,current){
 const entry=scope.settlementDomainEntry;
 if(entry?.id?.startsWith('token_')&&scope.atomicSourceReference?.status==='valid'&&
    (!current?.target||entry.target.equals(current.target)))scope.tokenNestedTarget=true;
 if(!entry?.nonEnemyCharacter||current?.target&&!current.target.equals(entry.target))return;
 // A nested callback on the same object is another held target observation.
 // Its Modifier/operation is independent, but a potential or missing target
 // cannot disappear merely because the outer endpoints are friendly again.
 if(current?.kind==='potential')scope.settlementDomainPotential=true;
 if(!sameNonEnemyCharacterTarget(entry,current)){
  scope.settlementDomainUncertain=true;retainSettlementDomainFailure(scope,entry,current);
 }
}
function retainSettlementDomainFailure(scope,entry,current){
 // Failed-domain diagnostics use only the values already held by this scope.
 // No pointer dereference, new witness, or numeric acceptance is performed.
 if(scope.settlementDomainFailure)return;
 const equal=(a,b)=>a&&b? a.equals(b):a===b;
 const domain=!current?.target||current.target.isNull()?'target_absent':
  !Number.isInteger(current.type)||!Number.isInteger(current.targetType)?'operation_unreadable':
  !current.id?'id_unreadable':!current.klass||current.klass.isNull()?'class_unreadable':
  !Number.isInteger(current.uid)?'uid_unreadable':
  entry&&!equal(entry.target,current.target)?'target_changed':
  entry&&!equal(entry.klass,current.klass)?'class_changed':
  entry&&entry.id!==current.id?'id_changed':entry&&entry.uid!==current.uid?'uid_changed':
  entry&&(entry.type!==current.type||entry.targetType!==current.targetType)?'operation_changed':
  entry&&(!entry.when||!current.when)?'clock_unreadable':
  entry&&!sameMitigationTime(entry.when,current.when)?'clock_changed':'identity_unclassified';
 scope.settlementDomainFailure={domain,entry:entry?.kind??'missing',current:current?.kind??'missing',
  self:current?.target&&!current.target.isNull()&&scope.nativeModifierSource&&!scope.nativeModifierSource.isNull()
   ?equal(current.target,scope.nativeModifierSource):null};
}
function observeSettlementDomain(scope,point){
 if(!enemyDamageReady)return;
 if(!scope)return;
 const entry=scope.settlementDomainEntry;
 if(settlementDamageOperation(point)&&point.kind==='potential')scope.settlementDomainPotential=true;
 // Keep unknown/cross-domain history sticky. A proved non-enemy Character
 // may change UID during its own lifecycle without entering the enemy ledger.
 if(point.kind==='unknown'){
  scope.settlementDomainUncertain=true;retainSettlementDomainFailure(scope,entry,point);
 }
 else if(entry&&(scope.tokenRetired||!sameSettlementDomain(entry,point))&&!sameNonEnemyCharacterDomain(entry,point)){
  if(!scope.tokenNestedTarget&&retiredFriendlyToken(scope,entry,point))scope.tokenRetired=true;
  else{scope.settlementDomainUncertain=true;retainSettlementDomainFailure(scope,entry,point);}
 }
 if(scope.tracksModifier&&scope.source&&own(scope.source)&&
    (settlementDamageOperation(entry)||settlementDamageOperation(point))&&
    (scope.settlementDomainPotential||scope.settlementDomainUncertain))scope.settlementCandidate=true;
}
function captureSettlementDomain(scope){
 if(!enemyDamageReady)return;
 scope.settlementDomainEntry=readSettlementDomain(scope.target,scope.mod,scope.when);
 observeSettlementDomain(scope,scope.settlementDomainEntry);
}
function captureSettlementIssueSource(scope){
  // Actor-local quality does not depend on proving the target HP domain.
  // Preserve the same independent source certificate for ordinary enemy hits
  // so a target-side failure cannot erase an otherwise stable actor binding.
 if(!nativeAutoStage?.enabled||!scope.sourceCharacterUid||
     !settlementDamageOperation(scope.settlementDomainEntry))return;
 try{
  const entry=scope.when.native_autochess_scope?scope.when:stampEventScope({...scope.when});
  const stamp=entry.native_autochess_scope;
  if(stamp?.status!=='available'||![4,5,6].includes(stamp.phase)||
     !['all','local'].includes(stamp.collection_mode))return;
  const source=scope.nativeModifierSource,instance=source.add(0x18).readU32();
  if(!instance)return;
  scope.settlementIssueSource={entry,source,instance,klass:source.readPointer(),
   data:source.add(characterDataOffset).readPointer(),cid:scope.source,uid:scope.sourceCharacterUid};
 }catch(e){/* Without an actor certificate a gap still belongs to the world. */}
}
function verifiedSettlementIssueSource(scope,when){
 const a=scope?.settlementIssueSource;
 if(!a||scope.mitigationModifierReused||damageModifier(scope.tid,scope.mod)!==scope||
    !sameMitigationTime(a.entry,when))return null;
 try{
  const source=scope.mod.readPointer();
  if(!source.equals(a.source)||source.add(0x18).readU32()!==a.instance||
     !source.readPointer().equals(a.klass)||!source.add(characterDataOffset).readPointer().equals(a.data)||
     entityId(source)!==a.cid||sourceCharacterUid(source,a.cid)!==a.uid)return null;
  const closing=stampEventScope({...when});
  if(!sameNativeEventScope(a.entry,closing))return null;
  const stamp=closing.native_autochess_scope;
  if(captureClockFrame()!==when.frame||captureClockFixed().toNumber()/4294967296!==when.game_time)return null;
  return {source:a.cid,source_character_uid:a.uid,frame:when.frame,game_time:when.game_time,
   native_autochess_scope:{...stamp}};
 }catch(e){return null;}
}
function settlementScopeQualification(scope,when,target=scope.target){
 if(!enemyDamageReady)return 'disabled';
 let current;
 try{current=readSettlementDomain(scope.mod.add(0x10).readPointer(),scope.mod,when);}
 catch(e){current={kind:'unknown'};}
 observeSettlementDomain(scope,current);
 if(target&&(!current.target||!target.equals(current.target)))
  observeSettlementDomain(scope,readSettlementDomain(target,scope.mod,when));
 const parent=scope.modifierScope;
 if(parent&&parent!==scope)observeSettlementDomain(parent,current);
 if(scope.settlementDomainUncertain||parent?.settlementDomainUncertain)return 'unknown';
 if(scope.settlementDomainPotential||parent?.settlementDomainPotential)return 'potential';
 const entry=scope.settlementDomainEntry;
 if(scope.tokenRetired)return 'outside';
 if(sameNonEnemyCharacterDomain(entry,current))
  return !ambiguousNonEnemyDomain(scope)&&!ambiguousNonEnemyDomain(parent)?'outside':'unknown';
 if(!sameSettlementDomain(entry,current))return 'unknown';
 if(current.kind==='unrelated')return 'outside';
 // Known non-HP operations do not require enemy damage certificates.
 if(current.type===4&&current.targetType===0||current.type===0&&current.targetType===5)return 'outside';
 return 'unknown';
}
function captureSettlementAnchor(scope,type){
 if(!enemyDamageReady||!([1,2,3].includes(type)||atomicHitEvidence&&type===5)||!scope.source||!own(scope.source)||
    scope.mod.add(0x60).readS32()!==0||settlementScopeQualification(scope,scope.when)==='outside')return;
 scope.settlementCandidate=true;
 try{
  const source=scope.nativeModifierSource,target=scope.target;
  scope.settlementAnchor={source,sourceClass:source.readPointer(),sourceUid:source.add(0x18).readU32(),
   sourceId:scope.source,sourceCharacterUid:scope.sourceCharacterUid,
   target,targetClass:target.readPointer(),targetId:targetKey(target),
   targetUid:damageTargetUid(target),modifier:scope.mod,type,when:scope.when,
   identity:enemyDamageIdentity(target),
   ...(!atomicHitEvidence?{entryAmount:fp(scope.mod.add(0x30)),entryReal:fp(scope.mod.add(0x48))}:{})};
 }catch(e){/* An unreadable identity cannot authorize actor-local coverage. */}
}
function stableSettlementAnchor(scope,when,requireActor=true){
 const a=scope.settlementAnchor;
 try{return captureInvocationRead(scope,()=>{
  const raw=a?.source&&typeof __arkdpsOwnedModifierFacts==='function'?__arkdpsOwnedModifierFacts(scope.mod,a.source,a.target):null;
  return !!a&&scope.tracksModifier&&!scope.mitigationModifierReused&&
   sameMitigationTime(scope.when,when)&&sameMitigationTime(a.when,when)&&
   damageModifier(scope.tid,scope.mod)===scope&&scope.mod.equals(a.modifier)&&
   (!requireActor||Number.isSafeInteger(a.sourceCharacterUid)&&a.sourceCharacterUid>0)&&a.sourceUid>0&&a.targetUid>0&&
   scope.source===a.sourceId&&scope.sourceCharacterUid===a.sourceCharacterUid&&
   scope.nativeModifierSource.equals(a.source)&&
   (raw?raw.sourceClass===a.sourceClass.value&&raw.sourceUid===a.sourceUid:
    scope.mod.readPointer().equals(a.source)&&a.source.readPointer().equals(a.sourceClass)&&a.source.add(0x18).readU32()===a.sourceUid)&&
   entityId(a.source)===a.sourceId&&sourceCharacterUid(a.source,a.sourceId)===a.sourceCharacterUid&&
   scope.target.equals(a.target)&&(raw?raw.targetClass===a.targetClass.value:
    scope.mod.add(0x10).readPointer().equals(a.target)&&a.target.readPointer().equals(a.targetClass))&&targetKey(a.target)===a.targetId&&
   damageTargetUid(a.target,raw)===a.targetUid&&scope.settlementTargetUid===a.targetUid&&
   (raw?raw.targetType===0&&raw.type===a.type:scope.mod.add(0x60).readS32()===0&&scope.mod.add(0x68).readS32()===a.type)&&!!a.identity&&
   a.identity.target===a.targetId&&a.identity.target_uid===String(a.targetUid)&&
   a.identity.target_instance===a.target.toString();
 });}catch(e){return false;}
}
function noteSettlementProofGap(scope,when,reason){
 if(!enemyDamageReady)return;
 const qualification=settlementScopeQualification(scope,when);
 if(qualification==='outside')return;
 scope.settlementFailureReason??=reason;
 if(qualification==='unknown'||!stableSettlementAnchor(scope,when))
  markDamageSettlementUnknown(when||scope.when,reason,scope);
}
function captureSettlementFailureSample(scope,when,reason,evidence={}){
 // Diagnostic copies only: never read native memory or authorize a settlement.
 if(!scope||!when||when.settlementScope!==damageSettlementScope)return;
 const anchor=scope.settlementAnchor,point=scope.settlementFailureCheckpoint??{},
  hp=scope.settlementObservedHp??scope.targetSettlementEvidence??scope.settlement?.evidence??{},
  identity=anchor?.identity??evidence,stamp=when.native_autochess_scope;
 const source=typeof scope.source==='string'?scope.source:null,
  sourceUid=Number.isSafeInteger(scope.sourceCharacterUid)?scope.sourceCharacterUid:null,
  target=typeof identity?.target==='string'?identity.target:null,
  targetUid=typeof identity?.target_uid==='string'?identity.target_uid:null,
  targetInstance=typeof identity?.target_instance==='string'?identity.target_instance:null;
 const text=value=>typeof value==='string'?value.slice(0,200):null,
  number=value=>Number.isFinite(value)?value:null;
 const key=JSON.stringify([damageSettlementScope,stamp?.scope_key??null,source,sourceUid,target,targetUid,reason]);
 if(damageSettlementFailureSamples.has(key)||damageSettlementFailureSamples.size>=DAMAGE_SETTLEMENT_FAILURE_SAMPLE_LIMIT)return;
 damageSettlementFailureSamples.set(key,{sequence,frame:when.frame,game_time:when.game_time,
  damage_settlement_scope:damageSettlementScope,reason:text(reason),method:text(scope.name),
  source,source_character_uid:sourceUid,target,target_uid:targetUid,target_instance:targetInstance,
  native_autochess_scope:stamp?{...stamp}:null,
  hp_before:number(point.hpBefore??hp.hp_before??scope.targetHit?.hpBefore??scope.hpBefore),
  hp_after:number(point.hpAfter??hp.hp_after),
  native_signed_delta:number(hp.real_delta??point.real??scope.outputSettlement?.real??scope.real),
  native_amount:number(point.nativeAmount??scope.outputSettlement?.amount??scope.amount),
  shield_absorbed:number(point.absorbed??scope.numericShield),shield_unknown:scope.numericShieldUnknown===true,
  cancel_reason:Number.isSafeInteger(point.cancel)?point.cancel:null,
  nested:point.nested===true||scope.targetSettlementNested===true||!!scope.nestedParentSettlementProof||!!scope.nestedElementalChainProof,
  settlement_ambiguous:scope.settlementAmbiguous===true,target_commit_rejected:scope.targetCommitRejected===true,
  output_ambiguous:scope.outputAmbiguous===true,
  nested_detail:scope.nestedSettlementFailure?text(JSON.stringify(scope.nestedSettlementFailure)):null,
  failure_detail:text(JSON.stringify({v:1,...(scope.settlementDomainFailure??scope.modifierScope?.settlementDomainFailure??{}),
   hp_writer:scope.hpWriterCount>1?'multiple':scope.hpWriterCount===1?'one':'none',
   hp_writer_count:scope.hpWriterCount===undefined?0:
    Number.isSafeInteger(scope.hpWriterCount)&&scope.hpWriterCount>=0&&scope.hpWriterCount<=65535?scope.hpWriterCount:null,
   hp_proof:!!scope.hpWriterEvidence,target_return:scope.targetHit?.commit?.returned===true,
   output:!!scope.outputSettlement}))});
 publicationFailureSamples=null;
}
function finalizeUnverifiedSettlement(scope,when){
 if(!enemyDamageReady)return;
 if(scope.settlementDomainEntry){
  scope.settlementOutsideDomain=settlementScopeQualification(scope,when)==='outside';
  if(scope.settlementOutsideDomain)return;
 }
 if(!scope.settlementCandidate||scope.settlementRecordEmitted||scope.settlementNoConsumption)return;
 let amount=null;
 try{amount=fp(scope.mod.add(0x30));}catch(e){/* Entry evidence still requires an explicit gap. */}
 const a=scope.settlementAnchor;
 if(!scope.settlementFailureReason&&!(amount>0)&&!(a?.entryAmount>0))return;
 const reason=scope.settlementFailureReason||'missing same-hit target or output settlement proof';
 noteSettlementProofGap(scope,when,reason);
 if(settlementScopeQualification(scope,when)!=='potential'||!stableSettlementAnchor(scope,when)){
  captureSettlementFailureSample(scope,when,reason);return;
 }
 // Required amount zero is the pre-existing incomplete-record placeholder,
 // never a certificate of zero HP consumption. Actual and nominal stay absent.
 damageSettlement(scope,a.target,0,when,{identity:a.identity,type:a.type,unverified:true,nativeModifierAmount:amount});
}
// C8 binds the observation while its owner and clock are still live. No
// settlement, output callback or later child can synthesize a second original.
// The amount on the transport envelope is a placeholder, never an HP fact.
function registerLedgerHit(scope,when){
 if(!enemyDamageReady||!scope.tracksModifier)return;
 const domain=scope.settlementDomainEntry;
 if(!settlementDamageOperation(domain)&&!scope.settlementCandidate)return;
 const issue=reason=>markDamageSettlementUnknown(when??scope.when,reason,scope);
 try{
  const qualification=settlementScopeQualification(scope,when);
  if(qualification==='outside'){scope.settlementOutsideDomain=true;return;}
  const pending=atomicHpPendingFrame(scope);
  if(!pending||!when||qualification!=='potential'||scope.sourceReadFailed||
     scope.atomicHpReturn!==when||scope.nestedModifierConflict||scope.mitigationModifierReused||
     !sameMitigationTime(scope.when,when)||!matchesOpeningAutoChessScope(scope,when)){
   issue('ledger original lacks a stable owner or scope');return;
  }
  const {frame,tx}=pending,type=frame.damageType;
  if(frame.atomicHpEvent){fatal='ledger frame already has an original';return;}
  const burst=type===5&&scope.nativeSourceNull;
  const identity=burst?scope.burstTarget:scope.settlementAnchor?.identity;
  if(!identity||identity.target_instance!==frame.targetId||identity.target_uid!==String(frame.uid)||
     identity.target!==domain?.id||frame.source!==(scope.source??null)||
     frame.sourceCharacterUid!==(scope.sourceCharacterUid??null)||
     !(burst?scope.mod.readPointer().isNull()&&scope.mod.add(0x10).readPointer().equals(scope.target)&&
        scope.mod.add(0x68).readS32()===type&&scope.mod.add(0x60).readS32()===0&&
        damageTargetUid(scope.target)===frame.uid&&targetKey(scope.target)===identity.target:
        stableSettlementAnchor(scope,when,false))){
   issue('ledger original identity changed');return;
  }
  if(burst)recordTriggeringElementalBar(scope,when);
  const proof={method:scope.name,settlement_wire_version:2,
   atomic_hp_pending:{version:1,root_frame_id:tx.frames.values().next().value.frameId,frame_id:frame.frameId}};
  const evidence={...identity,damage_type:type};
  const instance=verifiedSourceInstance(scope);if(instance)evidence.source_instance_uid=instance;
  const token=autoTokenHostEvidence(scope,when);if(token)proof.native_autochess_token_host=token;
  const form=autoCharacterFormEvidence(scope,when);if(form)proof.native_autochess_character_form=form;
  const event=record(frame.source,'damage_settlement',0,when,proof,evidence,frame.sourceCharacterUid);
  if(Number.isSafeInteger(event?.sequence)){
   frame.atomicHpEvent=event;atomicHpPendingFrames++;
  }
 }catch(e){issue('ledger original unavailable');}
}
function finalizeModifierSettlement(scope,when){
 if(scope.settlementFinalizationAttempted)return;
 scope.settlementFinalizationAttempted=true;
 if(scope.atomicSourceConflict){
  // Neither a deferred output nor a zero placeholder can certify an actor.
  scope.settlementOutsideDomain=settlementScopeQualification(scope,when)==='outside';
  if(!scope.settlementOutsideDomain)markDamageSettlementUnknown(when??scope.when,'modifier source changed during settlement');
  return;
 }
 if(atomicHitEvidence){registerLedgerHit(scope,when);return;}
 if(scope.outputSettlement){
  if(when&&sameMitigationTime(when,scope.when)&&!scope.mitigationModifierReused)
   flushOutputSettlement(scope,when);
  else noteSettlementProofGap(scope,when,'output did not share the modifier clock');
 }
 finalizeUnverifiedSettlement(scope,when);
}
function settlementFailureList(){
 if(publicationFailureSamples)return publicationFailureSamples;
 const entries=[...damageSettlementFailureSamples.values()];
 if(entries.length&&typeof __arkdpsPublicationJournal==='object'
    &&typeof __arkdpsPublicationJournal?.ownFailureSamples==='function')
  publicationFailureSamples=__arkdpsPublicationJournal.ownFailureSamples(entries);
 return publicationFailureSamples??entries;
}
function damageSettlementQuality(){
 return {damage_settlement_quality_version:1,enemy_damage_ready:enemyDamageReady,
  damage_settlement_scope:damageSettlementScope,enemy_damage_unknown:enemyDamageUnknown,
  damage_settlement_first_issue:damageSettlementIssue,damage_settlement_source_quality_version:1,
  damage_settlement_unlocalized_unknown:damageSettlementUnlocalizedUnknown,
  damage_settlement_source_issues:[...damageSettlementSourceIssues.values()],
  damage_settlement_failure_samples_version:1,
  damage_settlement_failure_samples:settlementFailureList()};
}
function checkedNativeView(address,size){
 const bytes=address.readByteArray(size);
 if(bytes===null||bytes.byteLength!==size)throw new Error('native block read unavailable');
 return new DataView(bytes);
}
function validatedClockValues(frame,fixed,closingFrame,allowRetry,withEventScope,closedFixed){
 const game_time=Number(fixed)/4294967296;
 if(closingFrame!==frame||(closedFixed!==undefined&&(typeof closedFixed!=='bigint'||closedFixed!==fixed))){if(allowRetry)return null;throw new Error('unstable callback clock');}
 if(!Number.isFinite(game_time)||game_time<0)throw new Error('invalid clock');
 return damageSettlementStamp(frame,game_time,withEventScope);
}
function validatedClockStamp(view,closingFrame,allowRetry,withEventScope){
 return validatedClockValues(view.getUint32(0,true),view.getBigInt64(4,true),closingFrame,allowRetry,withEventScope);
}
function time(allowRetry = false, withEventScope = true) {
 // Only a byte-identical, independently observed pair can use one VM transfer.
 const pair=probeAdapter.captureClockPair?.(clock);
 if(pair){
  const frame=pair.getUint32(0,true),fixed=pair.getBigInt64(4,true);
  return validatedClockValues(frame,fixed,pair.getUint32(12,true),allowRetry,withEventScope,pair.getBigInt64(16,true));
 }
 // The closing frame remains a separate, independently captured witness.
 const bytes=captureRead('clock_open',()=>clock.readByteArray(12));
 if(bytes===null||bytes.byteLength!==12)throw new Error('callback clock unavailable');
 return validatedClockStamp(new DataView(bytes),captureClockFrame(),allowRetry,withEventScope);
}
function capturedUtf16(view){
 if(view.byteLength<12)throw new Error('bad string');
 const n=view.getInt32(8,true);
 if(n<0||n>200||view.byteLength!==12+2*n)throw new Error('bad string');
 let text='';for(let i=0;i<n;i++)text+=String.fromCharCode(view.getUint16(12+2*i,true));
 return text;
}

function buff(p){return {key:str(p.add(0x208).readPointer()),source:p.add(0x18).readPointer(),hasShield:p.add(0x27c).readU8()};}
// Modifier callbacks receive a pointer to m_source; the remaining fields follow
// the verified class metadata shifted by that header (value, realDelta, ...).
function targetHp(p){if(!p||p.isNull())return null;const value=fp(p.add(0x40));return Number.isFinite(value)&&value>=0&&value<1e9?value:null;}
function targetKey(p){if(!p||p.isNull())return null;try{return readEntityCid(p)||null;}catch(e){return null;}}
function directHealingProof(scope,amount){
 const result={amount,modifier_actual_delta:null,hp_before:null,hp_after:null,
  target:null,target_instance:null,target_uid:null};
 try{
  const delta=fp(scope.mod.add(0x48));
  if(Number.isFinite(delta))result.modifier_actual_delta=delta;
  const before=scope.healingTarget;
  const target=scope.mod.add(0x10).readPointer();
  if(!before||!before.id||!scope.target||target.isNull()||!scope.target.equals(target)
     ||targetKey(target)!==before.id
     ||before.uid!==null&&damageTargetUid(target)!==before.uid)return result;
  result.target=before.id;
  result.target_instance=target.toString();
  result.target_uid=before.uid===null?null:String(before.uid);
  if(Number.isFinite(scope.hpBefore))result.hp_before=scope.hpBefore;
  result.hp_after=targetHp(target);
 }catch(e){/* Raw settlement proof can retain partial observations. */}
 return result;
}
// Modifier& is borrowed only during the same-thread ApplyModifier invocation.
// The pointer may be reused later, so retain no target evidence after return.
const activeModifiers=new Map();
const activeApplyScopes=new Map();
// Shadow facts share the bounded HP-context journal, not the statistics wire.
// The modifier capture plan already owns the target HP and identity on both
// edges. A target without an independent root-close observation is diagnostic only.
const ATOMIC_MAX_STACK=32,ATOMIC_TX_LIMIT=8;
const ATOMIC_MAX_FRAMES=atomicHpMain?8192:64,ATOMIC_MAX_TARGETS=atomicHpMain?2048:16;
const ATOMIC_MAX_SHADOW_NOTES=256;
const ATOMIC_EPSILON=0.05;
let atomicFrameSequence=0;
function sameAtomicScope(when){return !!when&&when.settlementScope===damageSettlementScope;}
function atomicTargetKey(target){return target&&!target.isNull()?target.toString():null;}
function atomicFindTarget(tx,targetId){
 return tx?.targets.get(targetId)??null;
}
function atomicTouchTarget(tx,targetId,hp,shield){
 if(!targetId)return null;
 const existing=atomicFindTarget(tx,targetId);
 if(existing)return existing;
 if(tx.targets.size>=ATOMIC_MAX_TARGETS){tx.incompleteCause??='target_capacity';return null;}
 const ledger={targetId,index:tx.targets.size,uid:null,consistentUid:true,
  hpBefore:Number.isFinite(hp)?hp:null,hpAfter:Number.isFinite(hp)?hp:null,
  shieldBefore:Number.isFinite(shield)?shield:null,shieldAfter:Number.isFinite(shield)?shield:null,
  totalHpDebit:0,totalHpHeal:0,totalMaxHpRebase:0,totalShieldDebit:0,totalShieldGain:0,
  unattributedHpDebit:0,attributedHpDebit:0,eventBoundHpDebit:0,unboundHpDebit:0,
  frameCount:0,outsideFrames:0,outsideEnemyDomain:false,
  hasUnclockedShield:false,crossThreadDirty:false,completedHpWriters:0,terminalHpWriters:0,fakeDeathHpWriters:0,
  postFinishZeroFrames:0,postFinishZeroExits:0,
  // Keep the first continuity failure for diagnostics and certification.
  hpDiscontinuity:null,
  lastHpAfter:Number.isFinite(hp)?hp:null};
 tx.targets.set(targetId,ledger);return ledger;
}
function atomicTopFrameForTarget(tx,targetId){
 const raw=activeApplyScopes.get(tx.thread);
 if(!raw)return null;
 if(raw.length>ATOMIC_MAX_STACK){tx.incompleteCause??='stack_capacity';return null;}
 for(let i=raw.length-1;i>=0;i--){
  const call=raw[i];
  // A foreign or untracked frame shields its ancestor from misattribution.
  if(atomicTargetKey(call.target)===targetId)return tx.frames.get(call.atomicFrameId)??null;
 }
 return null;
}
function atomicTxKey(when,thread){return damageSettlementScope+':'+(thread??'x');}
// Flag every competing ledger, even if the writing thread has its own root.
function atomicMarkForeignWrites(targetId,thread){
 let competing=false;
 for(const tx of atomicTransactions.values()){
  if(tx.thread===thread)continue;
  const ledger=atomicFindTarget(tx,targetId);
  if(ledger){ledger.crossThreadDirty=true;competing=true;}
 }
 return competing;
}
function atomicOpenTransactionForWrite(targetId,thread){
 const cross=atomicMarkForeignWrites(targetId,thread);
 const tx=atomicTransactions.get(atomicTxKey(null,thread));
 return tx?{tx,cross}:null;
}
function atomicRootTransactionFor(when,thread){
 const key=atomicTxKey(when,thread);
 let tx=atomicTransactions.get(key);
 if(!tx){
  if(atomicTransactions.size>=ATOMIC_TX_LIMIT){atomicLedgerOverflowed++;return null;}
  tx={scope:damageSettlementScope,thread,frames:new Map(),stack:[],targets:new Map(),
   enteredAt:when.game_time,incompleteCause:null};atomicTransactions.set(key,tx);
  if(atomicHitEvidence)tx.transfers=[];
 }
 return tx;
}
// A frame enters at game time T. If an open transaction has already run far
// past that (a skipped onLeave cannot keep a real call tree alive for long),
// the slot is stranded: close it conservatively and start a fresh one. This
// bounds resource use without ever certifying the stranded transaction.
const ATOMIC_TX_STALE_SECONDS=5;
function atomicReclaimStaleTransaction(when,thread){
 const tx=atomicTransactions.get(atomicTxKey(when,thread));
 if(!tx)return;
 const started=tx.enteredAt;
 if(!Number.isFinite(started)||!Number.isFinite(when?.game_time))return;
 if(when.game_time-started<=ATOMIC_TX_STALE_SECONDS)return;
 if(atomicHpMain&&Array.from(tx.frames.values()).some(frame=>frame.atomicHpEvent))
  fatal='atomic HP root did not close';
 atomicLedgerOverflowed++;
 atomicTransactions.delete(atomicTxKey(when,thread));
}
// Hook B: genuine HP change; credit the nearest active same-target frame.
// Unattributed changes still move the target ledger so conservation stays
// honest: the total must cover every real debit, attributability or not.
function atomicHpWrite(targetId,hpBefore,hpAfter,threadId){
 if(!atomicLedgerWire||stopped||fatal||!enemyDamageReady||!targetId)return;
 if(!Number.isFinite(hpBefore)||!Number.isFinite(hpAfter))return;
 try{
  // A setter can bracket a whole attack; only writes inside an open frame
  // participate. Outside any transaction this is an ordinary HP change.
  if(!atomicTransactions.size)return;
  const open=atomicOpenTransactionForWrite(targetId,threadId);
  if(!open)return;
  const tx=open.tx;
  const ledger=atomicTouchTarget(tx,targetId,hpBefore,NaN);
  if(!ledger)return;
  if(open.cross)ledger.crossThreadDirty=true;
  // Continuity: this setter's HP-before must equal the last HP this ledger saw
  // after a write. If it does not, a real write happened with no setter call in
  // between — an unhooked path — so this target can never certify conservation.
  if(ledger.lastHpAfter!==null&&Number.isFinite(hpBefore)&&
     Math.abs(ledger.lastHpAfter-hpBefore)>Math.max(ATOMIC_EPSILON,Math.abs(ledger.lastHpAfter)*1e-6))
   ledger.hpDiscontinuity??='hp_before_mismatch';
  const delta=hpAfter-hpBefore,owner=atomicTopFrameForTarget(tx,targetId);
  if(delta<0){
   ledger.totalHpDebit+=-delta;
   if(owner&&!owner.scope.sourceReferenceUnknown){
    if(atomicHpMain&&!atomicHitEvidence&&owner.atomicHpDebit===0)for(const ancestor of tx.stack)
     if(ancestor!==owner&&ancestor.targetId===targetId)ancestor.componentPositiveChild=true;
    owner.atomicHpDebit+=-delta;
   }else ledger.unattributedHpDebit+=-delta;
  }
  else if(delta>0){
   ledger.totalHpHeal+=delta;
   if(atomicHpMain&&!atomicHitEvidence)ledger.componentActivityEpoch=(ledger.componentActivityEpoch??0)+1;
  }
  ledger.hpAfter=hpAfter;ledger.lastHpAfter=hpAfter;
 }catch(e){/* Atomic accounting never blocks the ordinary HP path. */}
}
// Hook C: genuine shield absorption; booked separately from damage frames.
function atomicShieldWrite(targetId,shieldBefore,shieldAfter,threadId,exactScope=null){
 if(!atomicLedgerWire||stopped||fatal||!enemyDamageReady||!targetId)return;
 if(!Number.isFinite(shieldBefore)||!Number.isFinite(shieldAfter))return;
 try{
  if(!atomicTransactions.size)return;
  const open=atomicOpenTransactionForWrite(targetId,threadId);
  if(!open)return;
  const tx=open.tx,ledger=atomicTouchTarget(tx,targetId,NaN,shieldBefore);
  if(!ledger)return;
  if(open.cross)ledger.crossThreadDirty=true;
  // Absorbed shield uses the blackboard's absolute value, so the first
  // observed write fixes both endpoints for this root transaction.
  if(ledger.shieldBefore===null)ledger.shieldBefore=shieldBefore;
  const delta=shieldAfter-shieldBefore,owner=atomicHpMain?
   (exactScope?.atomicFrameId!==undefined?tx.frames.get(exactScope.atomicFrameId):null):atomicTopFrameForTarget(tx,targetId);
  if(delta<0){ledger.totalShieldDebit+=-delta;if(owner)owner.atomicShieldDebit+=-delta;}
  else if(delta>0)ledger.totalShieldGain+=delta;
  ledger.shieldAfter=shieldAfter;
 }catch(e){/* Shield accounting is diagnostic until accepted. */}
}
// These receipts prove only positive decrements of individually observed
// shield layers. Missing callbacks cannot certify zero or a target total.
function atomicShieldComponentIssue(layer,reason){
 if(!layer)return;
 layer.issue??=reason;
 for(const frame of layer.frames)frame.shieldComponentIssue??=reason;
}
function atomicShieldComponentIdentity(call,buffOpening=false){
 if(buffOpening&&!atomicShieldTotal){
  const owned=probeAdapter.captureBuffIdentity?.(call.shieldBuffRef,call.shieldModifierRef);
  if(owned)return atomicShieldCheckIdentity(call,owned,owned.buffSource==='0x0');
 }
 const b=call.shieldBuffRef,m=call.shieldModifierRef,s=m.readPointer(),t=m.add(0x10).readPointer();
 if(!b||b.isNull()||s.isNull()||t.isNull())throw new Error('shield identity unavailable');
 const value={buff:b.toString(),buffClass:b.readPointer().toString(),buffUid:b.add(0x218).readU32(),
  buffKey:str(b.add(0x208).readPointer()),buffSource:b.add(0x18).readPointer().toString(),
  blackboard:b.add(0xb8).readPointer().toString(),hasShield:b.add(0x27c).readU8(),
  source:s.toString(),sourceClass:s.readPointer().toString(),sourceUid:s.add(0x18).readU32(),
  target:t.toString(),targetClass:t.readPointer().toString(),targetUid:t.add(0x18).readU32(),
  targetType:m.add(0x60).readS32(),type:m.add(0x68).readS32(),cancel:m.add(0x70).readS32(),amount:fp(m.add(0x30))};
 const bs=b.add(0x18).readPointer();
 value.buffSourceClass=bs.isNull()?null:bs.readPointer().toString();value.buffSourceUid=bs.isNull()?null:bs.add(0x18).readU32();
 return atomicShieldCheckIdentity(call,value,bs.isNull());
}
function atomicShieldCheckIdentity(call,value,nullSource){
 if(!atomicShieldIdentityValid(call,value,nullSource))throw new Error('shield identity changed');
 return value;
}
// A closed leaf and a full window enforce the same identity rules. Only
// a closed leaf can keep the addresses wide without formatting strings.
function atomicShieldBuffFields(copy,units,validClass,uid,hasShield,missing,validActor,actorUid){
 return !!(validClass&&uid&&units&&units<=200&&(hasShield===1||copy&&hasShield===0)&&
           (missing||validActor&&actorUid));
}
function atomicShieldModifierFields(scope,leaf,source,sourceClass,sourceUid,target,targetClass,targetUid,targetType,type){
 const anchor=scope?.settlementAnchor,zero=leaf?0n:'0x0';
 if(!sourceUid||!targetUid||sourceClass===zero||targetClass===zero||targetType!==0||
    (type!==1&&type!==2&&type!==3&&type!==5)||targetUid!==scope?.settlementTargetUid||
    source!==(leaf?scope?.nativeModifierSource?.value:scope?.nativeModifierSource?.toString())||
    target!==(leaf?scope?.target?.value:scope?.target?.toString()))return false;
 return !anchor||(sourceUid===anchor.sourceUid&&targetUid===anchor.targetUid&&type===anchor.type&&
    sourceClass===(leaf?anchor.sourceClass?.value:anchor.sourceClass?.toString())&&
    targetClass===(leaf?anchor.targetClass?.value:anchor.targetClass?.toString()));
}
function atomicShieldIdentityValid(call,value,nullSource){
 const copy=call.shieldCopyContext===true;
 return atomicShieldBuffFields(copy,value.buffKey?.length,value.buffClass!=='0x0',value.buffUid,
    value.hasShield,nullSource,value.buffSourceClass!=='0x0',value.buffSourceUid)&&
    value.blackboard===call.bb.toString()&&
    (value.cancel===0||value.cancel===3||copy&&value.cancel===4)&&
    Number.isFinite(value.amount)&&value.amount>=0&&
    atomicShieldModifierFields(call.shieldScope,false,value.source,value.sourceClass,value.sourceUid,
                               value.target,value.targetClass,value.targetUid,value.targetType,value.type);
}
function atomicShieldComponentBegin(call,buffRef){
 if(!atomicHpMain||!call.settlementShield||call.shieldScope?.atomicFrameId===undefined)return;
 const scope=call.shieldScope,tx=atomicTransactions.get(atomicTxKey(scope.when,scope.tid)),frame=tx?.frames.get(scope.atomicFrameId);
 if(!frame||tx.thread!==call.tid||frame.targetId!==call.damageTarget?.toString())return;
 if((tx.shieldComponentAttempts??0)>=8192){
  frame.shieldComponentIssue??='shield_component_capacity';
  // Keep all auxiliary state bounded too. An unexamined later reuse cannot
  // leave an earlier receipt for the same layer certified.
  for(const other of atomicTransactions.values())
   atomicShieldComponentIssue(other.shieldComponentLayers?.get(call.bb.toString()),'shield_component_capacity');
  return;
 }
 tx.shieldComponentAttempts=(tx.shieldComponentAttempts??0)+1;
 call.shieldBuffRef=buffRef;
 try{
  const identity=atomicShieldComponentIdentity(call),id=call.bb.toString();
  if(identity.cancel!==0)throw new Error('shield incoming already cancelled');
  tx.shieldComponentLayers??=new Map();
  let layer=tx.shieldComponentLayers.get(id);
  if(!layer){
   if(tx.shieldComponentLayers.size>=8192){frame.shieldComponentIssue??='shield_layer_capacity';return;}
   layer={identity,frames:new Set(),pending:null,after:null,issue:null};tx.shieldComponentLayers.set(id,layer);
  }
  layer.frames.add(frame);
  if(layer.identity.buff!==identity.buff||layer.identity.buffUid!==identity.buffUid||layer.identity.buffClass!==identity.buffClass||
     layer.identity.buffKey!==identity.buffKey||layer.identity.buffSource!==identity.buffSource||
     layer.identity.buffSourceUid!==identity.buffSourceUid||layer.identity.buffSourceClass!==identity.buffSourceClass||
     layer.identity.target!==identity.target||layer.identity.targetUid!==identity.targetUid||layer.identity.targetClass!==identity.targetClass)
   atomicShieldComponentIssue(layer,'shield_layer_reused');
  if(layer.pending)atomicShieldComponentIssue(layer,'shield_layer_overlap');
  // Both copied dynamic endpoints are the same physical F32 slot. Only FP
  // args3 conversion uses a tolerance; it cannot hide a resource reset.
  if(layer.after!==null&&call.shieldCopyModes?.source!=='fixed'&&
     (call.shieldCopyModes?.source==='dynamic'?layer.after!==call.before:Math.abs(layer.after-call.before)>0.01))
   atomicShieldComponentIssue(layer,call.before>layer.after?'shield_layer_gain':'shield_layer_discontinuity');
  // The same layer cannot be owned by concurrent roots on different threads.
  for(const other of atomicTransactions.values()){
   if(other===tx)continue;
   const foreign=other.shieldComponentLayers?.get(id);
   if(foreign){atomicShieldComponentIssue(foreign,'shield_layer_cross_thread');atomicShieldComponentIssue(layer,'shield_layer_cross_thread');}
  }
  const hold={tx,frame,layer,identity,entryOrder:tx.componentOrder=(tx.componentOrder??0)+1};
  call.shieldComponent=hold;
  if(!layer.pending)layer.pending=hold;
 }catch(e){frame.shieldComponentIssue??='shield_component_entry_unavailable';}
}
function atomicShieldComponentEnd(call,after,end){
 const hold=call.shieldComponent;if(!hold)return;
 const {tx,frame,layer,identity:before}=hold;
 try{
  const afterIdentity=atomicShieldComponentIdentity(call);
  const exitOrder=tx.componentOrder=(tx.componentOrder??0)+1;
  if(atomicTransactions.get(atomicTxKey(call.shieldScope.when,call.tid))!==tx||
     tx.frames.get(call.shieldScope.atomicFrameId)!==frame||!sameMitigationTime(call.when,end)||layer.pending!==hold)
   throw new Error('shield callback owner changed');
  for(const key of Object.keys(before))if(!['amount','cancel'].includes(key)&&before[key]!==afterIdentity[key])
   throw new Error('shield callback identity changed');
  const absorbed=call.before-after,tolerance=0.01,modes=call.shieldCopyModes;
  const v2=call.shieldCopyAssignCount===1;
  const debit=v2?(modes.debit==='incoming'?before.amount:call.amount):call.amount;
  if(!Number.isFinite(after)||!v2&&after<0||!Number.isFinite(call.amount)||call.amount<=0||
     !v2&&(!Number.isFinite(absorbed)||absorbed<=0||Math.abs(absorbed-call.amount)>tolerance)||
     v2&&(!Number.isFinite(call.shieldCopyAssignmentInput)||call.shieldCopyAssignmentInput<=0||
       call.amount>call.shieldCopyAssignmentInput||Math.fround(call.before)!==call.before||Math.fround(after)!==after||
       modes.debit==='absorbed'&&after<0||Math.abs(call.shieldCopyAssignmentInput-call.before)>tolerance||
       after!==Math.fround(call.shieldCopyAssignmentInput-debit))||
     !(call.amount>0)||call.amount>call.before||call.amount>before.amount||
     afterIdentity.amount>before.amount+tolerance||
     Math.min(Math.abs(afterIdentity.amount-before.amount),Math.abs(afterIdentity.amount-(before.amount-call.amount)))>tolerance||
     afterIdentity.cancel!==before.cancel&&!(before.cancel===0&&afterIdentity.amount<=tolerance&&
       (afterIdentity.cancel===3||call.shieldCopyContext===true&&afterIdentity.cancel===4&&afterIdentity.amount===0)))
   throw new Error('shield callback decrement changed');
  layer.after=after;
  if(layer.issue){frame.shieldComponentIssue??=layer.issue;return;}
  if((tx.shieldComponentCount??0)>=8192){frame.shieldComponentIssue??='shield_component_capacity';return;}
  (frame.shieldLayers??=[]).push({version:v2?2:1,layer_id:call.bb.toString(),buff_uid:before.buffUid,buff_key:before.buffKey,
   entry_order:hold.entryOrder,exit_order:exitOrder,before:call.before,after,absorbed:call.amount,incoming:before.amount,
   ...(v2?{source_mode:modes.source,debit_mode:modes.debit,assignment_input:call.shieldCopyAssignmentInput}:{})});
  tx.shieldComponentCount=(tx.shieldComponentCount??0)+1;
 }catch(e){atomicShieldComponentIssue(layer,'shield_component_close_unavailable');}
 finally{if(layer.pending===hold)layer.pending=null;call.shieldComponent=null;}
}
function atomicShieldComponentAbort(call){
 const hold=call.shieldComponent;if(!hold)return;
 atomicShieldComponentIssue(hold.layer,'shield_component_unclosed');
 if(hold.layer.pending===hold)hold.layer.pending=null;
 call.shieldComponent=null;
}
function atomicShieldComponentFacts(frame){
 if(!atomicHpMain||!frame||frame.shieldComponentIssue||frame.shieldCopyPending>0||!frame.shieldLayers?.length)return null;
 return frame.shieldLayers.map(layer=>({...layer}));
}
// A by-value Action Snapshot is linked by its enclosing Buff's exact borrowed
// Modifier and verified writeback. Matching a target alone never creates it.
const atomicShieldBuffScopes=new Map();
const atomicShieldCopyDiagnostics={buff_windows:0,buff_windows_closed:0,execute_windows:0,assign_windows:0,positive_layers:0,linked_layers:0,rejections:0,source_unknown:0,skipped_unowned:0,reasons:{},samples:[]};
function atomicShieldCopyCount(key){atomicShieldCopyDiagnostics[key]=Math.min(1000000,atomicShieldCopyDiagnostics[key]+1);}
function atomicShieldCopyQuality(){return {atomic_shield_copy_ready:atomicShieldCopyMethod!==null,
 atomic_shield_copy_error:cfg.atomicShieldCopyError??null,atomic_shield_copy_diagnostics:{...atomicShieldCopyDiagnostics,
  pending_buff_windows:Array.from(atomicShieldBuffScopes.values()).reduce((sum,stack)=>sum+stack.length,0),
  reasons:{...atomicShieldCopyDiagnostics.reasons},samples:atomicShieldCopyDiagnostics.samples.map(sample=>({...sample}))}};}
function atomicShieldCopyReject(parent,reason,call=null){
 if(parent){parent.issue??=reason;parent.scope.numericShieldUnknown=true;parent.frame.shieldComponentIssue??='shield_copy_unverified';}
 atomicShieldCopyCount('rejections');
 const reasons=atomicShieldCopyDiagnostics.reasons;reasons[reason]=Math.min(1000000,(reasons[reason]??0)+1);
 if(atomicShieldCopyDiagnostics.samples.length<16)atomicShieldCopyDiagnostics.samples.push({reason,
  frame:call?.when?.frame??parent?.when.frame??null,game_time:call?.when?.game_time??parent?.when.game_time??null,
  target_uid:parent?.before?.targetUid??null,frame_id:parent?.frame?.frameId??null,
  incoming:call?.incoming??parent?.before?.amount??null,before:call?.before??null,after:call?.shieldCopyAfter??null});
}
function atomicShieldCopySame(left,right){
 return Object.keys(left).every(key=>['amount','cancel'].includes(key)||left[key]===right[key]);
}
function atomicShieldResource(bb,key,call=null,point='entry'){
 const fail=(message,facts)=>{
  const frame=atomicShieldTotal&&call?(call.shieldCopyParent?.frame??atomicShieldTotalCurrent(call.tid)):null;
  if(frame&&!frame.shieldTotalCapture.reason){
   const witness=atomicShieldFailureWitness(frame,call,point,'blackboard_state',null,{requested_role:'blackboard.entries',entry_keys:[key],...facts});
   atomicShieldTotalCaught(frame,{atomicShieldTotalReason:'assignment_changed',atomicShieldFailureWitness:witness},'block','capture_unavailable',call,point);
  }
  throw new Error(message);
 };
 const count=captureRead('blackboard.count',()=>bb.add(0x18).readS32());
 if(count<0||count>128)fail('shield resource table unavailable',{entry_count:count});
 return captureRead('blackboard.entries',()=>{
  const array=bb.add(0x10).readPointer();if(array.isNull())fail('shield resource table unavailable',{entry_count:count,actual_alias:0});
  let value=null,firstIndex=null;
  for(let index=0;index<count;index++){
   const slot=array.add(0x20+index*24);
   if(str(slot.readPointer())!==key)continue;
   if(value!==null)fail('ambiguous shield resource key',{entry_count:count,expected_key:firstIndex,actual_key:index});
   value=slot.add(8).readFloat();firstIndex=index;
   if(!Number.isFinite(value))fail('invalid shield resource value',{entry_count:count,actual_key:index,actual_name:String(value)});
  }
  return value;
 });
}
function atomicShieldResourceModes(node){
 const dynamic=node.add(0x18).readU8(),negative=node.add(0x19).readU8(),fixed=node.add(0x1a).readU8();
 if(![dynamic,negative,fixed].every(value=>value===0||value===1))throw new Error('invalid shield resource modes');
 return {source:dynamic?'dynamic':fixed?'fixed':null,debit:negative?'incoming':'absorbed',dynamic,negative,fixed};
}
// The native worker has compared both clock brackets and proved there was
// no intervening ticket. In particular Execute, Assign and nested Buffs
// always take the ordinary path. Refusal must have no observable effects.
function atomicShieldBuffLeaf(buff,modifier,tid,mode,clockAddress,clocks,identity){
 if(captureBlocked||stopped||fatal||!active||!captureCallbacks||!atomicHpMain||atomicShieldTotal||
    atomicShieldCopyMethod===null||!probeAdapter.buffLeafMode(mode)||clock.value!==clockAddress||
    stacks.get(tid)?.length||atomicShieldBuffScopes.get(tid)?.length)return false;
 const view=new DataView(clocks),frame=view.getUint32(0,true),fixed=view.getBigInt64(4,true);
 const game_time=Number(fixed)/4294967296;
 if(!damageSettlementClock||fixed<0n||frame!==damageSettlementClock.frame||
    game_time!==damageSettlementClock.game_time||damageSettlementClock.settlementScope!==damageSettlementScope)return false;
 const scope=activeModifiers.get(tid)?.at(-1);
 if(!scope||scope.mod?.value!==modifier||scope.settlementDomainEntry?.kind!=='potential'||scope.mitigationModifierReused||
    activeApplyScopes.get(tid)?.at(-1)!==scope||!sameMitigationTime(scope.when,damageSettlementClock)||
    !atomicTransactions.get(atomicTxKey(scope.when,tid))?.frames.has(scope.atomicFrameId))return false;
 const packet=new DataView(identity),units=packet.getUint32(4,true);
 if(packet.getUint32(0,true)!==1||112+units*2!==packet.byteLength)return false;
 // No children or layer output. The native reader proved the complete key
 // and blackboard reads. Keep all identifier and amount checks on this edge.
 const missing=packet.getBigUint64(16,true)===0n;
 if(!probeAdapter.buffLeafIdentityValid(scope,packet,units,missing))return false;
 // An empty window leaves no stack, modifier, shield debit or child. The
 // clock already has this exact value, so neither stamp can retire a formula.
 epoch++;
 atomicShieldCopyCount('buff_windows');
 if(missing)atomicShieldCopyCount('source_unknown');
 atomicShieldCopyCount('buff_windows_closed');
 return true;
}
function atomicShieldBuffEnter(call,args){
 if(!atomicHpMain||atomicShieldCopyMethod===null)return;
 atomicShieldCopyCount('buff_windows');
 if(!args[1]||args[1].isNull())return;
 const scope=damageModifier(call.tid,args[1]);
 // This bridge belongs to the enemy-damage ledger. Other attack domains keep
 // the independent legacy player-shield callback and its original amount.
 if(!scope||scope.settlementDomainEntry?.kind!=='potential'||scope.mitigationModifierReused)return;
 let overlapping=false;
 for(const parent of atomicShieldBuffScopes.get(call.tid)??[])if(parent.active){
  atomicShieldCopyReject(parent,'nested_buff_execute',call);overlapping=true;
 }
 if(overlapping)return;
 try{
  const tx=atomicTransactions.get(atomicTxKey(scope.when,scope.tid)),frame=tx?.frames.get(scope.atomicFrameId);
  if(!frame||activeApplyScopes.get(call.tid)?.at(-1)!==scope)return;
  const before=atomicShieldComponentIdentity({shieldBuffRef:args[0],shieldModifierRef:args[1],
   bb:args[0].add(0xb8).readPointer(),shieldScope:scope,shieldCopyContext:true},true);
  if(!sameMitigationTime(scope.when,call.when)||!atomicHitEvidence&&(before.cancel!==0||!(before.amount>0)))return;
  const stack=atomicShieldBuffScopes.get(call.tid)??[];
  if(stack.length>=32){frame.shieldComponentIssue??='shield_copy_capacity';atomicShieldCopyReject(null,'buff_capacity',call);return;}
  const parent={scope,frame,tx,buff:args[0],modifier:args[1],before,when:call.when,remaining:before.amount,
   absorbed:0,children:[],active:null,issue:null};
  stack.push(parent);atomicShieldBuffScopes.set(call.tid,stack);call.atomicShieldBuff=parent;
  if(before.buffSourceClass===null)atomicShieldCopyCount('source_unknown');
 }catch(e){atomicShieldCopyReject(null,'buff_open_unavailable',call);}
}
function atomicShieldExecuteEnter(call,args){
 atomicShieldCopyCount('execute_windows');
 if(atomicShieldTotal&&atomicShieldChainReady){
  const frame=atomicShieldTotalCurrent(call.tid),action=frame?.shieldTotalState?.stack.at(-1);
  if(action?.totalDescriptor.role==='action_dispatch'&&action.totalSnapshot?.equals(args[3]))try{
   if(atomicShieldTotalEarly(args[0],args[3].add(0x20))){
    call.shieldCopyEarly=true;call.shieldCopyAssignCount=0;call.shieldModifierRef=args[3].add(0x20);
    call.shieldExecuteNode=args[0];call.shieldExecuteSnapshot=args[3];call.bb=args[1];return;
   }
  }catch(_){/* The authority gate reports the exact own-field failure. */}
 }
 const parent=atomicShieldBuffScopes.get(call.tid)?.at(-1);
 const buff=stacks.get(call.tid)?.at(-1);
 if(!parent||!buff?.equals(parent.buff)||activeApplyScopes.get(call.tid)?.at(-1)!==parent.scope){
  const scope=activeApplyScopes.get(call.tid)?.at(-1),tx=scope&&atomicTransactions.get(atomicTxKey(scope.when,scope.tid));
  if(tx?.frames.has(scope?.atomicFrameId)&&scope.settlementDomainEntry?.kind==='potential')
   atomicShieldCopyReject(null,'execute_owner_unavailable',call);
  else atomicShieldCopyCount('skipped_unowned');
  call.ignore=true;return;
 }
 call.shieldCopyParent=parent;call.shieldScope=parent.scope;call.shieldBuffRef=parent.buff;
 call.bb=args[1];call.shieldModifierRef=args[3].add(0x20);call.damageTarget=parent.scope.target;call.shieldCopyContext=true;
 call.shieldExecuteNode=args[0];
 call.shieldExecuteSnapshot=args[3];
 try{
  if(parent.issue||parent.active||parent.children.length>=8192)throw new Error('copy overlap or capacity');
  if(!call.shieldExecuteNode.readPointer().equals(atomicShieldCopyClass))throw new Error('unverified BlockDamage node');
  // Context source/target are not attacker authority. Its Buff reference must
  // identify this lexical owner; the embedded Modifier proves damage identity.
  if(!call.shieldExecuteSnapshot.add(0x10).readPointer().equals(parent.buff))throw new Error('foreign Snapshot Buff');
  const identity=atomicShieldComponentIdentity(call);
  if(!atomicShieldCopySame(parent.before,identity)||identity.amount!==parent.remaining||
     (atomicHitEvidence?identity.cancel!==(parent.cancel??parent.before.cancel):identity.cancel!==0))
   throw new Error('copy identity or incoming changed');
  call.shieldCopyModes=atomicShieldResourceModes(call.shieldExecuteNode);
  call.before=call.shieldCopyModes.source?atomicShieldResource(call.bb,call.shieldCopyModes.source==='fixed'?'value':'dynamic',call):null;
  call.incoming=identity.amount;call.shieldCopyOpening=identity;
  call.settlementShield=true;call.shieldCopyAssignCount=0;call.shieldCopyAssignAmount=0;
  if(atomicHitEvidence&&(identity.cancel!==0||identity.amount===0)){
   // A read-only callback still owns its entry and return. Never open a
   // positive layer on a cancelled input.
   call.shieldCopyReadOnly=true;
  }else if(call.before!==null&&call.before>=0){
   atomicShieldComponentBegin(call,parent.buff);
   if(!call.shieldComponent)throw new Error('copy component unavailable');
  }
  parent.active=call;
 }catch(e){atomicShieldCopyReject(parent,'execute_open_unavailable',call);call.ignore=true;}
}
function atomicShieldCopyAssignEnter(call,args){
 const parent=atomicShieldBuffScopes.get(call.tid)?.at(-1),execute=parent?.active;
 if(!execute||activeApplyScopes.get(call.tid)?.at(-1)!==parent.scope||!stacks.get(call.tid)?.at(-1)?.equals(parent.buff))return false;
 call.shieldCopyAssign=execute;call.shieldScope=parent.scope;call.shieldBuffRef=parent.buff;
 call.bb=args[1];call.shieldModifierRef=args[2];call.damageTarget=parent.scope.target;call.shieldCopyContext=true;
 atomicShieldCopyCount('assign_windows');
 try{
  const identity=atomicShieldComponentIdentity(call);
  call.before=execute.before;call.amount=fixedArg(args[4]);call.incoming=identity.amount;
  if(atomicShieldTotal&&execute.totalBlockFrame)try{
   atomicShieldChainNative(call);atomicShieldChainParent(call,execute);
   atomicShieldTotalInnerGuards();
   call.totalAbsorbedBits=fixedBits(args[4]);
   if(call.totalAbsorbedBits<0n||Number(call.totalAbsorbedBits)/4294967296!==call.amount)atomicShieldTotalReject('assignment_changed');
   call.totalAssignmentExtra=fixedBits(args[2].add(0x50).readS64());
   if(execute.totalBlockOpening===undefined||call.totalAssignmentExtra!==execute.totalBlockOpening)
    atomicShieldTotalReject('aggregate_changed');
   execute.totalExpectedLocal=execute.totalBlockOpening+call.totalAbsorbedBits;
   call.totalAssignmentBytes=atomicShieldChainBytes(args[2],0x98,'total.raw_modifier');
   atomicShieldRequireCopy(execute.totalBlockFrame,call,'entry','assign_opening',execute.totalBlockEntryBytes,call.totalAssignmentBytes,'assignment_changed');
   const incoming=atomicShieldChainBits(call.totalAssignmentBytes,0x30),resource=fixedBits(args[3]),expectedResource=atomicShieldTotalFromFloat(execute.before);
   if(resource!==expectedResource)atomicShieldScalarReject(execute.totalBlockFrame,call,'entry','blackboard_state',{
    requested_role:'blackboard.resource_argument',expected_bits:String(expectedResource),actual_bits:String(resource)},'assignment_changed');
   const expectedAbsorbed=incoming<resource?incoming:resource;
   if(call.totalAbsorbedBits!==expectedAbsorbed)atomicShieldScalarReject(execute.totalBlockFrame,call,'entry','blackboard_state',{
    requested_role:'blackboard.absorbed_argument',expected_bits:String(expectedAbsorbed),actual_bits:String(call.totalAbsorbedBits)},'assignment_changed');
   atomicShieldTotalGuard(atomicShieldTotalMethods.blockClass,atomicShieldTotalMethods.blockHotfix);
  }catch(e){atomicShieldTotalCaught(execute.totalBlockFrame,e,'assign','capture_unavailable',call,'entry');}
  call.shieldCopyAssignmentInput=fixedArg(args[3]);
  if(!args[0].equals(execute.shieldExecuteNode)||!call.bb.equals(execute.bb)||!atomicShieldCopySame(execute.shieldCopyOpening,identity)||
     identity.amount!==execute.incoming||identity.cancel!==0||!Number.isFinite(call.amount)||call.amount<0||
     !Number.isFinite(call.shieldCopyAssignmentInput)||call.shieldCopyAssignmentInput<0||
     call.amount>call.shieldCopyAssignmentInput||
     (call.before===null?call.amount!==0||call.shieldCopyAssignmentInput!==0:Math.abs(call.shieldCopyAssignmentInput-call.before)>.01)||
     call.amount>(call.before??0)||call.amount>identity.amount||execute.shieldCopyAssignCount!==0)
   throw new Error('unclosed copy assign');
  call.shieldCopyAssignOpening=identity;
 }catch(e){atomicShieldCopyReject(parent,'assign_open_unavailable',call);call.ignore=true;}
 return true;
}
function atomicShieldCopyAssignExit(call,end){
 const execute=call.shieldCopyAssign,parent=execute.shieldCopyParent;
 try{
  const identity=atomicShieldComponentIdentity(call),after=dynamic(call.bb);
  const debit=execute.shieldCopyModes.debit==='incoming'?call.incoming:call.amount;
  if(parent.active!==execute||!sameMitigationTime(call.when,end)||!atomicShieldCopySame(call.shieldCopyAssignOpening,identity)||
     identity.amount!==call.incoming||identity.cancel!==0||after!==Math.fround(call.shieldCopyAssignmentInput-debit)||
     execute.shieldCopyModes.debit==='absorbed'&&after<0)
   throw new Error('copy assign changed');
  execute.shieldCopyAssignCount++;execute.shieldCopyAssignAmount=call.amount;
  execute.shieldCopyAssignmentInput=call.shieldCopyAssignmentInput;
  if(atomicShieldTotal&&execute.totalBlockFrame)try{
   atomicShieldTotalInnerGuards();
   atomicShieldTotalGuard(atomicShieldTotalMethods.blockClass,atomicShieldTotalMethods.blockHotfix);
   if(call.totalAssignmentExtra===undefined)atomicShieldTotalReject('aggregate_changed');
   atomicShieldRequireCopy(execute.totalBlockFrame,call,'leave','assign_return',call.totalAssignmentBytes,atomicShieldChainBytes(call.shieldModifierRef,0x98,'total.raw_modifier'));
   execute.totalAbsorbedBits=call.totalAbsorbedBits;
  }catch(e){atomicShieldTotalCaught(execute.totalBlockFrame,e,'assign','capture_unavailable',call,'leave');}
 }catch(e){atomicShieldCopyReject(parent,'assign_close_unavailable',call);}
}
function atomicShieldExecuteExit(call,end){
 const parent=call.shieldCopyParent;if(!parent)return;
 try{
  const identity=atomicShieldComponentIdentity(call),modes=atomicShieldResourceModes(call.shieldExecuteNode);
  const after=atomicShieldResource(call.bb,'dynamic',call,'leave');
  call.shieldCopyAfter=after;
  if(parent.active!==call||parent.issue||!sameMitigationTime(call.when,end)||
     !call.shieldExecuteNode.readPointer().equals(atomicShieldCopyClass)||
     !call.shieldExecuteSnapshot.add(0x10).readPointer().equals(parent.buff)||
     JSON.stringify(modes)!==JSON.stringify(call.shieldCopyModes)||
     activeApplyScopes.get(call.tid)?.at(-1)!==parent.scope||!atomicShieldCopySame(call.shieldCopyOpening,identity))
   throw new Error('copy Execute changed');
  const observed=call.before!==null&&after!==null?call.before-after:null;
  const needsAssign=modes.source==='fixed'||modes.debit==='incoming',v2=call.shieldCopyAssignCount===1;
  if(modes.source==='fixed'&&atomicShieldResource(call.bb,'value',call,'leave')!==call.before)throw new Error('fixed shield input changed');
  call.amount=v2?call.shieldCopyAssignAmount:!needsAssign&&observed!==null?observed:null;
  if(call.shieldCopyReadOnly||call.amount===0||modes.source===null||call.before===null&&identity.amount===call.incoming){
   if(identity.amount!==call.incoming||identity.cancel!==call.shieldCopyOpening.cancel)
    throw new Error('nonnumeric block changed modifier');
   // No assignment is distinct from an assignment whose observation was
   // lost. Require both owned copies and an unchanged resource when read.
   if(call.hitReferenceBlock&&call.shieldCopyAssignCount===0&&call.before!==null&&after===call.before&&
      call.hitReferenceBlock.open===call.hitReferenceBlock.close)
    call.hitReferenceBlock.stationary=true;
   const hold=call.shieldComponent;
   if(hold){
    if(after!==null&&after!==call.before)atomicShieldComponentIssue(hold.layer,'unrepresented_resource_change');
    if(hold.layer.pending===hold)hold.layer.pending=null;call.shieldComponent=null;
   }
   return;
  }
  const debit=modes.debit==='incoming'?call.incoming:call.amount;
  if(!(call.amount>0)||after===null||call.before===null||call.amount>call.before||call.amount>call.incoming||
     needsAssign&&!v2||v2&&(!(call.shieldCopyAssignmentInput>0)||call.amount>call.shieldCopyAssignmentInput||
       Math.fround(call.before)!==call.before||Math.fround(after)!==after||modes.debit==='absorbed'&&after<0||
       Math.abs(call.shieldCopyAssignmentInput-call.before)>.01||after!==Math.fround(call.shieldCopyAssignmentInput-debit))||
     !v2&&Math.abs(observed-call.amount)>.01||
     Math.abs(identity.amount-(call.incoming-call.amount))>.01||
     !(identity.cancel===0||[3,4].includes(identity.cancel)&&identity.amount===0))throw new Error('copy debit changed');
  atomicShieldComponentEnd(call,after,end);
  if(parent.frame.shieldComponentIssue)throw new Error('copy receipt failed');
  parent.frame.shieldCopyPending=(parent.frame.shieldCopyPending??0)+1;
  parent.children.push({amount:call.amount});
  parent.absorbed+=call.amount;parent.remaining=identity.amount;parent.cancel=identity.cancel;
  atomicShieldCopyCount('positive_layers');
 }catch(e){atomicShieldCopyReject(parent,'execute_close_unavailable',call);parent.frame.shieldComponentIssue??='shield_copy_unverified';}
 finally{if(parent.active===call)parent.active=null;}
}
function atomicShieldBuffExit(call,end){
 const parent=call.atomicShieldBuff;if(!parent)return;
 atomicShieldCopyCount('buff_windows_closed');
 const stack=atomicShieldBuffScopes.get(call.tid);
 try{
  if(stack?.at(-1)!==parent||parent.active||parent.issue||!sameMitigationTime(parent.when,end)||
     activeApplyScopes.get(call.tid)?.at(-1)!==parent.scope)throw new Error('Buff copy window changed');
  if(!parent.children.length)return;
  const identity=atomicShieldComponentIdentity({shieldBuffRef:parent.buff,shieldModifierRef:parent.modifier,
   bb:parent.buff.add(0xb8).readPointer(),shieldScope:parent.scope,shieldCopyContext:true});
  if(!atomicShieldCopySame(parent.before,identity)||Math.abs(identity.amount-parent.remaining)>.01||
     Math.abs(parent.before.amount-parent.absorbed-identity.amount)>.01||
     !(identity.cancel===0||[3,4].includes(identity.cancel)&&identity.amount===0))throw new Error('Buff copy writeback changed');
  parent.frame.shieldCopyPending-=parent.children.length;
  parent.scope.firstShieldIncoming??=parent.before.amount;
  parent.scope.numericShield=(parent.scope.numericShield??0)+parent.absorbed;
  // Resource slots can reset or carry debt. Their total drop is not damage.
  // Only the proven actual absorption enters the existing frame flow.
  parent.frame.atomicShieldDebit+=parent.absorbed;
  const ledger=atomicFindTarget(parent.tx,parent.before.target);
  if(ledger)ledger.totalShieldDebit+=parent.absorbed;
  atomicShieldCopyDiagnostics.linked_layers=Math.min(1000000,atomicShieldCopyDiagnostics.linked_layers+parent.children.length);
 }catch(e){
  atomicShieldCopyReject(parent,'buff_close_unavailable',call);
  if(parent.children.length){parent.frame.shieldComponentIssue??='shield_copy_unverified';parent.scope.numericShieldUnknown=true;}
 }finally{
  if(stack?.at(-1)===parent)stack.pop();else if(stack){const index=stack.indexOf(parent);if(index>=0)stack.splice(index,1);}
  if(stack?.length===0)atomicShieldBuffScopes.delete(call.tid);
  call.atomicShieldBuff=null;
 }
}
function atomicShieldBuffAbort(call){
 const parent=call.atomicShieldBuff;if(!parent)return;
 atomicShieldCopyCount('buff_windows_closed');atomicShieldCopyReject(parent,'buff_return_unavailable',call);
 if(parent.children.length)parent.frame.shieldComponentIssue??='shield_copy_unverified';
 if(parent.active){atomicShieldComponentAbort(parent.active);parent.active=null;}
 const stack=atomicShieldBuffScopes.get(call.tid),index=stack?.indexOf(parent)??-1;
 if(index>=0)stack.splice(index,1);
 if(stack?.length===0)atomicShieldBuffScopes.delete(call.tid);
 call.atomicShieldBuff=null;
}
// Hook C': MaxHP rebase moves HP without being damage; conserve separately.
function atomicMaxHpRebase(targetId,hpBefore,hpAfter,threadId){
 if(!atomicLedgerWire||stopped||fatal||!enemyDamageReady||!targetId)return;
 if(!Number.isFinite(hpBefore)||!Number.isFinite(hpAfter))return;
 try{
  if(!atomicTransactions.size)return;
  const open=atomicOpenTransactionForWrite(targetId,threadId);
  if(!open)return;
  const tx=open.tx,ledger=atomicTouchTarget(tx,targetId,hpBefore,NaN);
  if(!ledger)return;
  if(open.cross)ledger.crossThreadDirty=true;
  // A rebase is itself an observed, accounted move of HP, so it re-anchors the
  // continuity baseline; otherwise the next ordinary setter would look
  // discontinuous even though nothing was missed.
  if(ledger.lastHpAfter!==null&&Math.abs(ledger.lastHpAfter-hpBefore)>ATOMIC_EPSILON)
   ledger.hpDiscontinuity??='max_hp_before_mismatch';
  ledger.totalMaxHpRebase+=hpAfter-hpBefore;ledger.hpAfter=hpAfter;
  if(atomicHpMain&&!atomicHitEvidence)ledger.componentActivityEpoch=(ledger.componentActivityEpoch??0)+1;
  ledger.lastHpAfter=hpAfter;
 }catch(e){/* MaxHP rebase accounting is diagnostic until accepted. */}
}
// A lifecycle callback can retire a lethal setter before its leave. Capture
// attribution while that setter opens; only its own uninterrupted transaction
// and the same active owner may later consume either closing observation.
function atomicBeginHpWriter(write){
 if(!atomicLedgerWire)return;
 const open=atomicOpenTransactionForWrite(write.key,write.thread);
 if(!open)return;
 write.atomicTx=open.tx;
 write.atomicOwnerId=atomicTopFrameForTarget(open.tx,write.key)?.frameId??0;
}
// C8 books the owned leaf once. A setter wrapper is a balance check,
// never a second debit. Even unchanged writes have two observed endpoints.
function recordHpTransfer(tx,ledger,write,hp,lifecycle){
 const frame=tx.frames.get(write.atomicOwnerId);
 const before=write.hpBefore;
 if(!Number.isFinite(hp)||hp<0){ledger.hpDiscontinuity??='invalid_transfer';return;}
 if(write.containsWriter){
  if(lifecycle||ledger.lastHpAfter!==hp)ledger.hpDiscontinuity??='unobserved_wrapper_change';
  return;
 }
 const kind=write.maxHpBefore!==null?'rebase':lifecycle??'hp',delta=hp-before;
 if(kind==='rebase'&&lifecycle){ledger.hpDiscontinuity??='max_hp_lifecycle_close';return;}
 const owned=frame&&!frame.scope.sourceReferenceUnknown&&frame.uid===write.uid&&frame.targetId===write.key&&
  frame.scope.settlementDomainEntry?.id===write.evidence.target;
 if(ledger.lastHpAfter!==before)ledger.hpDiscontinuity??='transfer_opening_changed';
 ledger.hpAfter=ledger.lastHpAfter=hp;
 if(kind==='rebase')ledger.totalMaxHpRebase+=delta;
 else if(delta>0)ledger.totalHpHeal+=delta;
 else if(delta<0){
  ledger.totalHpDebit-=delta;
  if(owned)frame.atomicHpDebit-=delta;
  else ledger.unattributedHpDebit-=delta;
 }
 if(!owned){ledger.hpDiscontinuity??='unowned_transfer';return;}
 const index=tx.transfers.length;
 if(index>=ATOMIC_MAX_FRAMES){ledger.hpDiscontinuity??='transfer_capacity';return;}
 const transfer=[frame.frameId,kind,before,hp,null];
 tx.transfers.push(transfer);write.atomicTransfer=transfer;
 if(delta!==0)ledger.lastTransfer=index;
 if(kind!=='rebase'&&delta<0){
  frame.firstDebit??=index;
  frame.lastDebit=index;
  frame.lastDebitAfter=hp;
  if(hp===0)frame.zeroDebits=(frame.zeroDebits??0)+1;
 }
}
function atomicCompleteHpWriter(write,end,hp,thread,lifecycle=null){
 if(!atomicLedgerWire||write.atomicCompleted||!write.atomicTx)return;
 const tx=write.atomicTx;
 if(atomicTransactions.get(atomicTxKey(end,thread))!==tx)return;
 const ledger=atomicTouchTarget(tx,write.key,write.hpBefore,NaN);
 if(!ledger)return;
 if(write.superseded||write.thread!==thread||!sameAtomicScope(write.when)||!sameAtomicScope(end)||
    !sameMitigationTime(write.when,end)||
    (atomicTopFrameForTarget(tx,write.key)?.frameId??0)!==write.atomicOwnerId){
  ledger.hpDiscontinuity??='writer_context_changed';return;
 }
 if(atomicHitEvidence){
  if(ledger.windows){
   const window=ledger.openTargetInterval;
   if(!window||write.uid!==window.uid||write.evidence.target!==window.cid||!write.atomicOwnerId)
    ledger.hpDiscontinuity??='unmatched_window_write';
  }
  recordHpTransfer(tx,ledger,write,hp,lifecycle);
  if(!write.outerWriter||lifecycle)ledger.writerPending=false;
 }else if(write.maxHpBefore!==null){
  if(lifecycle){ledger.hpDiscontinuity??='max_hp_lifecycle_close';return;}
  atomicMaxHpRebase(write.key,write.hpBefore,hp,thread);
 }else atomicHpWrite(write.key,write.hpBefore,hp,thread);
 write.atomicCompleted=true;
 ledger.completedHpWriters++;
 if(lifecycle==='finish')ledger.terminalHpWriters++;
 if(lifecycle==='fake_death')ledger.fakeDeathHpWriters++;
}
// OnFinish / DoFakeDeath already own this target's UID, id, HP and clock at entry.
// This is a closing edge of a real pending setter, not inferred damage from
// death or the root residual. No setter means no debit; pooled pointers and
// invalidated/foreign writers can never supply this witness.
function atomicClosePendingHpWriter(enemy,uid,when,evidence,thread,lifecycle='finish'){
 if(!atomicLedgerWire||evidence.hp_after!==0)return;
 const write=enemyHpWrites.get(enemy.toString());
 if(!write||write.superseded||write.atomicCompleted||write.uid!==uid||write.evidence.target!==evidence.target||
    write.thread!==thread||!(write.hpBefore>0))return;
 atomicCompleteHpWriter(write,when,evidence.hp_after,thread,lifecycle);
 if(lifecycle==='finish'&&write.atomicCompleted)return write;
}
function atomicFinishedWriterMatches(write,tx,frame,hpBefore){
 const finish=write.atomicFinishWhen,scope=frame.scope,domain=scope.settlementDomainEntry;
 const owner=tx.frames.get(write.atomicOwnerId);
 return !!finish&&write.superseded&&write.atomicTx===tx&&write.thread===tx.thread&&!!owner&&
  frame.uid===write.uid&&domain?.kind==='potential'&&domain.id===write.evidence.target&&hpBefore===0&&
  sameMitigationTime(scope.when,finish)&&matchesOpeningAutoChessScope(owner.scope,finish)&&
  matchesOpeningAutoChessScope(scope,finish);
}
function atomicObserveTargetActivity(key,cause,thread=null){
 // A qualifying zero-HP child depends on continuity through root close.
 // The original writer can return while that transaction is still open.
 // An open target interval also tracks activity before its terminal witness.
 if(!atomicTransactions.size)return;
 for(const tx of atomicTransactions.values()){
  const componentLedger=atomicHpMain?atomicFindTarget(tx,key):null;
  if(componentLedger){
   if(cause==='post_finish_repeated')componentLedger.componentFinishCount=(componentLedger.componentFinishCount??0)+1;
   else if(cause!=='post_finish_hp_setter'&&(!atomicHitEvidence||cause!=='post_finish_max_hp_setter'))
    componentLedger.componentActivityEpoch=(componentLedger.componentActivityEpoch??0)+1;
  }
  if(atomicHitEvidence){
   if(!componentLedger)continue;
   // A recorded finish closes this target for the rest of this root.
   // Subsequent reads may confirm the zero, but cannot revive the balance.
   if(componentLedger.retirement)componentLedger.hpDiscontinuity??=cause;
   if(cause==='post_finish_hp_setter'||cause==='post_finish_max_hp_setter'){
    if(thread!==tx.thread)componentLedger.crossThreadDirty=true;
    if(!enemyHpWrites.has(key)){
     if(componentLedger.writerPending)componentLedger.hpDiscontinuity??='unclosed_writer';
     componentLedger.writerPending=true;
    }
    if(componentLedger.windows&&!componentLedger.openTargetInterval)
     componentLedger.hpDiscontinuity??='outside_target_window';
   }else if(componentLedger.windows&&(cause!=='post_finish_repeated'||!componentLedger.openTargetInterval))
    componentLedger.hpDiscontinuity??=cause;
   continue;
  }
  if(!tx.hasPostFinishZeroChild&&!tx.hasTargetInterval)continue;
  const ledger=atomicFindTarget(tx,key);
  if(ledger?.postFinishWitness)ledger.hpDiscontinuity??=cause;
  const interval=ledger?.openTargetInterval;
  if(!interval)continue;
  if(cause==='post_finish_repeated')interval.finishCallbacks++;
  else if(cause==='post_finish_hp_setter'||cause==='post_finish_max_hp_setter'){
   // Nested native setter wrappers share one existing writer slot.
   if(!enemyHpWrites.has(key))interval.writerAttempts++;
   if(thread!==tx.thread)interval.foreignWriter=true;
   if(cause==='post_finish_max_hp_setter')interval.maxHpWriter=true;
  }else interval.lifecycleChanged=true;
 }
}
// Group a target's nested frames under its outermost Apply. Each sibling
// starts from the previous sibling's observed close, never a reconstructed HP.
function atomicOpenTargetWindow(frame,ledger,domain,hp,enclosing,writer){
 const current=ledger.openTargetInterval;
 ledger.windows??=[];
 if(!frame.uid||!Number.isFinite(hp)||hp<0||hp!==ledger.lastHpAfter||
    domain?.kind!=='potential'||!domain.id||!domain.klass||domain.uid!==frame.uid||
    frame.scope.settlementDomainUncertain||frame.scope.nestedCrossThreadActivity||
    !enclosing||enclosing.length>ATOMIC_MAX_STACK||writer&&!writer.atomicCompleted){
  ledger.hpDiscontinuity??='invalid_target_open';return;
 }
 if(current){
  if(current.cid!==domain.id||!current.klass.equals(domain.klass)||current.uid!==frame.uid)
   ledger.hpDiscontinuity??='target_identity_changed';
  frame.targetWindow=current;return;
 }
 const prior=ledger.windows.at(-1);
 if(enclosing.some(parent=>parent!==frame.scope&&atomicTargetKey(parent.target)===frame.targetId)||
    (prior?prior.receipt?.hp_after!==hp||prior.cid!==domain.id||!prior.klass.equals(domain.klass)||
     prior.receipt.exit_sequence>frame.entrySequence:ledger.hpBefore!==hp)){
  ledger.hpDiscontinuity??='discontinuous_target_windows';return;
 }
 const window={cid:domain.id,klass:domain.klass,uid:frame.uid,hp,debit:ledger.totalHpDebit,
  heal:ledger.totalHpHeal,rebase:ledger.totalMaxHpRebase,assigned:0};
 ledger.windows.push(window);
 ledger.openTargetInterval=frame.targetIntervalOpening=frame.targetWindow=window;
}
// Hook A: ApplyModifier entry only declares attribution context (push frame).
function atomicFrameEnter(scope,hpBefore,shieldBefore,threadId,damageType){
 if(!atomicLedgerWire||stopped||fatal||!enemyDamageReady)return;
 try{
  // Reclaim a slot stranded by a skipped onLeave before reusing it.
  atomicReclaimStaleTransaction(scope.when,threadId);
  if(fatal)return;
  const tx=atomicRootTransactionFor(scope.when,threadId);
  if(!tx)return;
  if(tx.incompleteCause!==null)return;
  if(tx.stack.length>=ATOMIC_MAX_STACK){tx.incompleteCause='stack_capacity';return;}
  if(tx.frames.size>=ATOMIC_MAX_FRAMES){tx.incompleteCause='frame_capacity';return;}
  const target=scope.target;
  const frame={frameId:++atomicFrameSequence,
   parentFrameId:tx.stack.at(-1)?.frameId??0,targetId:atomicTargetKey(target),uid:damageTargetUid(target),
   source:scope.source??null,sourceCharacterUid:scope.sourceCharacterUid??null,damageType,entrySequence:sequence,
   atomicHpDebit:0,atomicShieldDebit:0,scope};
  const ledger=atomicTouchTarget(tx,frame.targetId,hpBefore,shieldBefore);
  if(!ledger){
   tx.incompleteCause??='target_unavailable';
   if(!tx.stack.length)atomicTransactions.delete(atomicTxKey(scope.when,threadId));
   return;
  }
  frame.targetIndex=ledger.index;
  if(atomicHitEvidence){
   frame.hpSpan=[tx.transfers.length,null];
   frame.hpEndpoints=[Number.isFinite(hpBefore)?hpBefore:null,null];
   if(hpBefore!==ledger.lastHpAfter)ledger.hpDiscontinuity??='entry_balance_changed';
  }
  if(atomicHpMain){
   frame.componentActivityEpoch=ledger.componentActivityEpoch??0;
   frame.componentFinishCount=ledger.componentFinishCount??0;
  }
  const uid=frame.uid?String(frame.uid):null;
  if(ledger.uid!==null&&uid!==ledger.uid)ledger.consistentUid=false;
  ledger.uid??=uid;
  if(atomicMarkForeignWrites(frame.targetId,threadId))ledger.crossThreadDirty=true;
  const writer=enemyHpWrites.get(frame.targetId);
  const root=tx.stack[0],domain=scope.settlementDomainEntry,enclosing=activeApplyScopes.get(threadId);
  // Track one owned same-target call interval. Sibling intervals must start
  // from their own entry HP, even when they share a root target ledger.
  if(atomicHitEvidence){
   const subject=ledger.subject??=domain;
   if(!uid||domain?.kind!=='potential'||!domain.klass||!domain.id||domain.uid!==frame.uid||
      subject.id!==domain.id||!subject.klass?.equals(domain.klass))ledger.hpDiscontinuity??='target_identity_changed';
   const closed=ledger.retirement;
   if(writer&&(!closed||!writer.atomicCompleted||!writer.superseded||writer.atomicTx!==tx||
      writer.thread!==threadId||writer.atomicFinishSequence!==closed.sequence))
    ledger.hpDiscontinuity??='pending_writer_overlap';
   if(closed&&(hpBefore!==0||closed.cid!==domain?.id||closed.uid!==frame.uid||
      !sameMitigationTime(scope.when,closed.when)||!matchesOpeningAutoChessScope(scope,closed.when)))
    ledger.hpDiscontinuity??='retired_target_changed';
   if(root&&root.targetId!==frame.targetId)atomicOpenTargetWindow(frame,ledger,domain,hpBefore,enclosing,writer);
  }
  else if(atomicHpMain&&root&&root.targetId!==frame.targetId&&!writer&&!ledger.openTargetInterval&&uid&&hpBefore>0&&
     Number.isFinite(hpBefore)&&domain?.kind==='potential'&&domain.id&&domain.klass&&
     enclosing&&enclosing.length<=ATOMIC_MAX_STACK&&
     !enclosing.some(parent=>parent!==scope&&atomicTargetKey(parent.target)===frame.targetId)){
   frame.targetIntervalOpening={cid:domain.id,hp:hpBefore,debit:ledger.totalHpDebit,heal:ledger.totalHpHeal,
    rebase:ledger.totalMaxHpRebase,unattributed:ledger.unattributedHpDebit,writers:ledger.completedHpWriters,
    finishWriters:ledger.terminalHpWriters,zeroChildren:ledger.postFinishZeroFrames,zeroExits:ledger.postFinishZeroExits,
    finishCallbacks:0,writerAttempts:0,lifecycleChanged:false,foreignWriter:false,maxHpWriter:false,
    zeroFrameIds:[],descendantFrameIds:[]};
   ledger.openTargetInterval=frame.targetIntervalOpening;
   tx.hasTargetInterval=true;
  }
  if(!atomicHitEvidence&&ledger.openTargetInterval&&ledger.openTargetInterval!==frame.targetIntervalOpening)
   ledger.openTargetInterval.descendantFrameIds.push(frame.frameId);
  // A recorded OnFinish can settle the debit before the setter returns.
  // Permit a child observing that same terminal zero. Other pending setter
  // overlaps still invalidate continuity.
  if(!atomicHitEvidence&&writer){
   if(atomicFinishedWriterMatches(writer,tx,frame,hpBefore)){
    ledger.postFinishWitness??={cid:writer.evidence.target,uid:writer.uid,when:writer.atomicFinishWhen,
     ownerFrameId:writer.atomicOwnerId,finishSequence:writer.atomicFinishSequence};
    tx.hasPostFinishZeroChild=true;
    frame.postFinishZeroChild=true;
    frame.postFinishTargetCid=writer.evidence.target;
    ledger.postFinishZeroFrames++;
    if(ledger.openTargetInterval)ledger.openTargetInterval.zeroFrameIds.push(frame.frameId);
   }
   else ledger.hpDiscontinuity??='pending_writer_overlap';
  }else if(!atomicHitEvidence&&ledger.postFinishWitness){
   const {cid,uid,when}=ledger.postFinishWitness;
   const domain=scope.settlementDomainEntry;
   frame.postFinishTargetCid=cid;
   if(hpBefore!==0||frame.uid!==uid||domain?.kind!=='potential'||domain.id!==cid||
      !sameMitigationTime(scope.when,when)||!matchesOpeningAutoChessScope(scope,when))
    ledger.hpDiscontinuity??='hp_before_mismatch';
  }
  tx.frames.set(frame.frameId,frame);
  tx.stack.push(frame);scope.atomicFrameId=frame.frameId;
  if(atomicHitEvidence)hitReferenceOpen(frame);
  atomicShieldTotalOpen(frame);
  atomicShieldTraceOpen(frame,tx);
 }catch(e){/* Atomic attribution never blocks the existing settlement path. */}
}
// Bind only the held canonical hit identity, not a pointer reread or amount
// inferred from legacy settlement. Sequence allocation is not publication/ACK.
function atomicOriginalEvent(frame){
 return atomicHpMain?frame.atomicHpEvent:frame.scope.settlementRecord;
}
function atomicFrameEventMatches(frame,rootFrameId){
 const event=atomicOriginalEvent(frame),marker=event?.proof?.atomic_hp_pending;
 return event?.kind==='damage_settlement'&&Number.isSafeInteger(event.sequence)&&
  (!atomicHpMain||marker?.version===1&&marker.frame_id===frame.frameId&&marker.root_frame_id===rootFrameId)&&
  event.sequence>frame.entrySequence&&event.sequence<=sequence&&
  event.target_instance===frame.targetId&&event.target_uid===String(frame.uid)&&
  (event.source??null)===frame.source&&(event.source_character_uid??null)===frame.sourceCharacterUid&&
  event.damage_type===frame.damageType&&queueSettlementScopes.has(event);
}
// Canonical, root-close evidence is distinct from the diagnostic journal.
// Original hits are immutable and retain their original sequence/skill order.
function atomicHpPendingFrame(scope){
 if(!atomicHpMain||!scope?.tracksModifier||scope.atomicFrameId===undefined)return null;
 const tx=atomicTransactions.get(atomicTxKey(scope.when,scope.tid)),frame=tx?.frames.get(scope.atomicFrameId);
 return frame?.scope===scope?{tx,frame}:null;
}
// A legacy output object supplies its raw fields, never the Apply frame's
// authority. Only the still-held lexical Apply caller can grant that binding.
function atomicOutputPendingFrame(owner,output,target,identity,type,when){
 if(!atomicHpMain)return null;
 try{
  const pending=atomicHpPendingFrame(owner),a=owner?.settlementAnchor;
  if(!pending||owner.name!=='Entity.ApplyModifier'||owner.atomicHpReturn!==when||output.modifierScope!==owner||
     pending.tx.thread!==owner.tid||output.tid!==owner.tid||pending.tx.stack.at(-1)!==pending.frame||
     output.name!=='Entity.OnAfterOutputDamage'||!output.mod?.equals(owner.mod)||
     !output.nativeModifierSource?.equals(owner.nativeModifierSource)||
     output.source!==pending.frame.source||
     output.sourceCharacterUid!==pending.frame.sourceCharacterUid||
     !Number.isSafeInteger(owner.nativeSourceInstanceUid)||owner.nativeSourceInstanceUid<=0||
     output.nativeSourceInstanceUid!==owner.nativeSourceInstanceUid||
     captureInvocationRead(owner,()=>verifiedSourceInstance(owner))!==owner.nativeSourceInstanceUid||
     !target?.equals(owner.target)||!output.target?.equals(owner.target)||
     type!==pending.frame.damageType||!a||identity.target!==a.targetId||
     identity.target_uid!==String(pending.frame.uid)||identity.target_instance!==pending.frame.targetId||
     !sameMitigationTime(output.when,when)||!sameMitigationTime(owner.when,when)||
     !sameAtomicScope(owner.when)||!matchesOpeningAutoChessScope(owner,when)||
     !stableSettlementAnchor(owner,when))throw new Error('atomic output owner changed');
  return pending;
 }catch(e){
  const current=output?.modifierScope;
  if(current?.atomicHpReturn===when&&current.tracksModifier&&current.mod&&damageModifier(output.tid,current.mod)===current)
   try{noteSettlementProofGap(current,when,'atomic HP output owner binding unavailable');}catch(e){/* Diagnostic only. */}
  else markDamageSettlementUnknown(when,'atomic HP output owner binding unavailable');
  return null;
 }
}
// Read each invocation's borrowed pointers only at its own return. The root
// later publishes detached scalars and rechecks shared layer invalidations.
// Keep the detached checkpoints of existing calls. The optional log is
// diagnostic only. It cannot supply any of the following business facts.
// Bounded separate lanes keep the opening controls from crowding out a
// later problem. Sampling limits apply only to the optional comparison log.
function newHitReferenceSamples(){
 return {positive:0,zero:0,unverified:0,hits:0,unapplied:0,gaps:{},orphanTargets:0,orphanHp:0};
}
let hitReferenceSamples=newHitReferenceSamples();
const HIT_SAMPLE_BLOCKS=4;
function hitReferenceBits(mod,held){
 // A v2 source record owns both fields. Null is a definitive absence.
 // Older providers and the two shield-copy edges use the exact role path.
 if(held!==undefined)return held;
 try{
  const observed=probeAdapter.captureTraceRead('hit.accumulator',()=>fixedBits(mod.add(0x50).readS64()));
  return observed.available?observed.value:null;
 }catch(_){return null;}
}
function hitReferenceOpen(frame){
 // Positive and stationary callbacks share the transaction's bounded budget.
 const scope=frame.scope;
 const ref=scope.hitReference={applyOpen:hitReferenceBits(scope.mod,scope.atomicSourceReference?.hitAccumulator),
  unitAttempts:0,units:0,executions:0,assignments:0};
 // The modifier snapshot already contains the signed delta. Its endpoints
 // can contradict a non-settlement, never substitute for a resource write.
 if(scope.atomicNominalEntryBits===0n||frame.hpEndpoints[0]===0)try{
  ref.deltaOpen=fixedBits(scope.mod.add(0x48).readS64());
 }catch(_){/* Missing endpoints cannot establish non-settlement. */}
}
function hitReferenceBlock(ref,call,args){
 if(ref.units!==1||ref.unitClose!==undefined)ref.unscoped=true;
 if(call.name==='BlockDamage.Execute'){
  ref.executions++;
  const scope=activeApplyScopes.get(call.tid)?.at(-1);
  const tx=scope&&atomicTransactions.get(atomicTxKey(scope.when,call.tid));
  if(!tx||scope.hitReference!==ref){ref.unmatched=true;return;}
  if((tx.blockCount??0)>=ATOMIC_MAX_FRAMES){ref.capacity=true;return;}
  tx.blockCount=(tx.blockCount??0)+1;
  const row={open:hitReferenceBits(args[3].add(0x20))};
  (ref.rows??=[]).push(row);
  call.hitReferenceBlock=row;
 }else{
  ref.assignments++;
  const parent=atomicShieldBuffScopes.get(call.tid)?.at(-1),row=parent?.active?.hitReferenceBlock;
  if(!row||parent.scope.hitReference!==ref||row.assignOpen!==undefined){ref.unmatched=true;return;}
  row.assignOpen=hitReferenceBits(args[2]);
  row.absorbed=fixedBits(args[4]);
  call.hitReferenceAssign=row;
 }
}
// One Unit invocation belongs to the current Apply, including a child Apply.
// Its arguments, owned source and receiver have already been checked on entry.
// Do not couple these observations to an HP witness or a legacy output decision.
function hitReferenceUnitEnter(invocation,scope){
 const ref=scope.hitReference,anchor=scope.settlementAnchor;
 if(!ref||!anchor||scope.settlementDomainUncertain||scope.atomicSourceConflict||
    invocation.atomicSourceOwner!==scope||activeApplyScopes.get(scope.tid)?.at(-1)!==scope||
    !invocation.mod.equals(anchor.modifier)||!invocation.target.equals(anchor.target)||
    scope.targetHit?.uid!==anchor.targetUid||!sameMitigationTime(anchor.when,invocation.when))return;
 ref.units++;
 ref.unitInput=invocation.amount;
 ref.unitOpen=hitReferenceBits(invocation.mod,invocation.atomicSourceReference?.hitAccumulator);
 invocation.hitReferenceScope=scope;
}
function hitReferenceUnitExit(invocation,when){
 const scope=invocation.hitReferenceScope;
 if(!scope||scope.atomicSourceConflict||activeApplyScopes.get(scope.tid)?.at(-1)!==scope||
    !sameMitigationTime(invocation.when,when)||!stableSettlementAnchor(scope,when))return;
 const ref=scope.hitReference;
 ref.unitOutput=fp(invocation.mod.add(0x30));
 ref.unitClose=hitReferenceBits(invocation.mod,invocation.hitAccumulatorClose);
 const tx=atomicTransactions.get(atomicTxKey(scope.when,scope.tid));
 if(tx&&!enemyHpWrites.has(atomicTargetKey(scope.target)))ref.unitAt=tx.transfers.length;
}
function ledgerObservationBound(frame,end){
 const scope=frame.scope;
 return atomicShieldCopyMethod&&atomicSourceReferenceClasses&&scope.atomicHpReturn===end&&
  frame.atomicHpEvent?.proof?.method==='Entity.ApplyModifier'&&frame.componentCapture?.identity_verified&&
  [1,2,3].includes(frame.damageType)&&!scope.atomicSourceConflict&&!scope.settlementDomainUncertain&&
  !scope.targetObservationCrossThreadActivity&&!scope.targetHitAmbiguous&&!scope.nestedModifierConflict;
}
// A formula is an offer. A leaf with no available input or HP balance can
// close without settlement only when *both* observation channels are intact.
// No Unit, block or HP writer (even a stationary one) may have participated.
function unappliedModifier(frame,ledger,end,match){
 const scope=frame.scope,ref=scope.hitReference,hit=frame.atomicHpEvent;
 const [opening,closing]=frame.hpEndpoints;
 if(!match||!ref||!ledgerCallsObservable||!ledgerObservationBound(frame,end)||ref.nested||
    !Number.isFinite(opening)||opening<0||opening!==closing||opening>0&&match.entry_bits!=='0'||
    match.entry_bits!==match.return_bits||frame.entrySequence+1!==hit.sequence||
    frame.hpSpan[0]!==frame.hpSpan[1]||frame.atomicHpDebit!==0||frame.atomicShieldDebit!==0||
    ledger.crossThreadDirty||ledger.hpDiscontinuity||!ledger.consistentUid||
    frame.componentActivityEpoch!==(ledger.componentActivityEpoch??0)||
    frame.componentFinishCount!==(ledger.componentFinishCount??0)||
    ref.unitAttempts!==0||ref.units!==0||ref.executions!==0||ref.assignments!==0||
    ref.capacity||ref.unmatched||ref.unscoped||ref.applyOpen!==0n||ref.applyClose!==0n||
    frame.shieldComponentIssue||frame.shieldCopyPending||frame.shieldLayers?.length||
    scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield||ref.deltaOpen!==0n)return null;
 const deltaClose=fixedBits(scope.mod.add(0x48).readS64());
 if(deltaClose!==0n)return null;
 return {match,cancel_reason:frame.componentCapture.cancel,apply_entry_bits:String(ref.applyOpen),
  apply_return_bits:String(ref.applyClose),delta_entry_bits:String(ref.deltaOpen),delta_return_bits:String(deltaClose),
  unit_attempts:ref.unitAttempts,executions:ref.executions,assignments:ref.assignments};
}
// Certify the accumulator on this hit only. The transfer amount comes from
// the matching native returns. Amounts and ordered assignments can veto it,
// but their difference or sum alone can never establish a missing endpoint.
function hitAccumulatorReceipt(frame,shield,end){
 const scope=frame.scope,ref=scope.hitReference;
 if(!ref)return null;
 ref.stage='binding';
 if(!ledgerObservationBound(frame,end)||ref.unitAttempts!==1||ref.units!==1)return null;
 ref.stage='endpoints';
 if(ref.applyOpen!==0n||ref.unitOpen!==0n||typeof ref.unitClose!=='bigint'||ref.unitClose<0n||
    ref.unitClose!==ref.applyClose||ref.unitClose>BigInt(Number.MAX_SAFE_INTEGER))return null;
 const amount=Number(ref.unitClose)/4294967296;
 if(!(ref.unitInput>0&&ref.unitOutput>=0)||!Number.isFinite(ref.unitInput)||!Number.isFinite(ref.unitOutput)||
    frame.atomicHpDebit>ref.unitOutput)return null;
 if(ref.capacity){ref.stage='block_capacity';return null;}
 ref.stage='assignments';
 const rows=ref.rows??[];
 if(ref.unmatched||ref.unscoped||ref.executions!==rows.length||
    scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield||
    frame.shieldComponentIssue||frame.shieldCopyPending||frame.atomicShieldDebit>0&&frame.atomicShieldDebit!==amount||
    (shield?.length??0)!==ref.assignments)return null;
 // A Unit may adjust incoming damage before any absorption. Its initial
 // amount is not the shield's opening balance. Reconcile the accumulator
 // and the ordered resource writes at their own observation points.
 const layers=shield?.slice().sort((a,b)=>a.entry_order-b.entry_order)??[],blocks=[];
 let cursor=0n,index=0,remainder=null;
 for(const row of rows){
  if(row.open!==cursor)return null;
  if(row.stationary){
   if(row.close!==cursor||row.assignOpen!==undefined||row.absorbed!==undefined)return null;
   blocks.push({entry_bits:String(row.open),return_bits:String(row.close)});
   continue;
  }
  const layer=layers[index++];
  if(row.assignOpen!==cursor||row.assignClose!==cursor||
     typeof row.absorbed!=='bigint'||row.absorbed<=0n||row.close!==cursor+row.absorbed||
     row.close>ref.unitClose||layer?.version!==2||layer.absorbed!==Number(row.absorbed)/4294967296||
     remainder!==null&&layer.incoming!==remainder)return null;
  remainder=layer.incoming-layer.absorbed;
  blocks.push({entry_bits:String(row.open),assign_entry_bits:String(row.assignOpen),
   assign_return_bits:String(row.assignClose),absorbed_bits:String(row.absorbed),return_bits:String(row.close)});
  cursor=row.close;
 }
 if(cursor!==ref.unitClose||index!==layers.length||remainder!==null&&remainder!==ref.unitOutput)return null;
 ref.stage='verified';
 return {apply_entry_bits:String(ref.applyOpen),unit_entry_bits:String(ref.unitOpen),
  unit_return_bits:String(ref.unitClose),apply_return_bits:String(ref.applyClose),
  unit_input:ref.unitInput,unit_output:ref.unitOutput,blocks};
}
// Scope counters cover every registered hit. Samples are deliberately
// bounded and cannot influence publication, proof selection or payment.
function ledgerGapReasons(frame,ledger,target){
 const fact=frame.publishedFact,scope=frame.scope,ref=scope.hitReference,capture=frame.componentCapture;
 const absent=frame.componentOmitted?'byte_budget':
  !frame.atomicEventBound?'unbound':!capture?.identity_verified?'identity':null;
 const gaps={};
 if(!target.verified)gaps.hp=!ledger.consistentUid?'identity':
  ledger.hpDiscontinuity??ledger.audit?.hp_issue??ledger.audit?.frame_attribution_issue??'target_unknown';
 if(!fact?.hit_accumulator){
  let cause=absent;
  if(!cause){
   if(![1,2,3].includes(frame.damageType))cause='domain';
   else if(!atomicShieldCopyMethod)cause='observer_missing';
   else if(!ref.unitAttempts)cause='unit_absent';
   else if(ref.unitAttempts!==1||ref.units!==1)cause='unit_binding';
   else if(ref.capacity)cause='block_capacity';
   else if(ref.stage==='endpoints')cause=[ref.applyOpen,ref.applyClose,ref.unitOpen,ref.unitClose]
    .every(v=>typeof v==='bigint')?'endpoint_conflict':'endpoint_missing';
   else if(frame.shieldComponentIssue||frame.shieldCopyPending)cause='layer_identity';
   else if(ref.unmatched||ref.unscoped)cause='assignment_owner';
   else cause=ref.stage??'unavailable';
  }
  gaps.shield=cause;
 }
 if(!fact?.nominal){
  let cause=absent;
  if(!cause){
   if(capture.details_status!=='eligible')cause=capture.details_status;
   else if(ref.assignments||fact?.shield_layers?.length)cause='layer_incoming';
   else if(!scope.mitigation)cause='formula_missing';
   else if(scope.atomicNominalEntryBits===undefined)cause='formula_identity';
   else if(!fact?.hit_accumulator)cause='transition_unproved';
   else if(frame.firstDebit===undefined)cause='no_debit';
   else if(!(ref.unitAt<=frame.firstDebit))cause='unit_order';
   else cause='formula_conflict';
  }
  gaps.nominal=cause;
 }
 if(!fact?.terminal)gaps.terminal=gaps.hp??absent??(frame.lastDebit===undefined?'no_own_close':
  frame.lastDebitAfter===0?'finish_unbound':'lifecycle');
 if(!fact?.mitigation)gaps.mitigation=gaps.nominal?'nominal_unproved':'pair_missing';
 return gaps;
}
function ledgerCoverage(){
 const {hits,unapplied,gaps,orphanTargets,orphanHp}=hitReferenceSamples;
 return {version:1,hits,...(unapplied?{unapplied}:{}),gaps:{...gaps},orphan_targets:orphanTargets,orphan_hp:orphanHp,
  output_observer:outputObserverAvailable};
}
function publishHitReference(frame,ledger,bodySequence,target){
 const ref=frame.scope.hitReference,event=frame.atomicHpEvent;
 if(!ref||!event||!ledger)return;
 const scope=frame.scope,report=hitReferenceSamples;
 report.hits++;
 const fact=frame.publishedFact;
 if(fact?.unapplied){report.unapplied++;return;}
 const closed=target.verified&&fact?.hit_accumulator&&fact.nominal&&fact.terminal&&fact.mitigation;
 const lane=closed?(ref.unitClose>0n?'positive':'zero'):'unverified';
 let gaps=null,novel=false;
 if(!closed){
  gaps=ledgerGapReasons(frame,ledger,target);
  for(const axis of Object.keys(gaps)){
   const key=axis+'.'+gaps[axis];
   if(report.gaps[key]===undefined)novel=true;
   report.gaps[key]=(report.gaps[key]??0)+1;
  }
 }
 if(report[lane]>=(lane==='unverified'?32:3)||lane==='unverified'&&!novel&&report[lane]>=4)return;
 report[lane]++;
 const bits=value=>typeof value==='bigint'?String(value):null;
 const amount=value=>Number.isFinite(value)?value:null;
 const note={kind:'atomic_hit_observation',version:2,event_sequence:event.sequence,commit_sequence:bodySequence,
  gaps,unit_return_at:ref.unitAt??null,first_debit:frame.firstDebit??null,last_debit:frame.lastDebit??null,
  formula:amount(scope.mitigation?.after),formula_bound:scope.atomicNominalEntryBits!==undefined,
  blocks_omitted:Math.max(0,(ref.rows?.length??0)-HIT_SAMPLE_BLOCKS),
  frame_id:frame.frameId,frame:event.frame,game_time:event.game_time,target_uid:event.target_uid,
  source_instance_uid:event.source_instance_uid??null,lane,
  apply_entry:bits(ref.applyOpen),unit_entry:bits(ref.unitOpen),unit_leave:bits(ref.unitClose),apply_leave:bits(ref.applyClose),
  stage:ref.stage??'unverified',unit_attempts:ref.unitAttempts,
  closing_hp:amount(ledger.closingHp),
  retired_by:ledger.retirement?.owner??null,
  target_identity:!!atomicSourceReferenceClasses,shield_ready:!!atomicShieldCopyMethod,
  unscoped:ref.unscoped===true,shield_unknown:!!(scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield),
  unit_calls:ref.units,unit_returned:ref.unitClose!==undefined,unit_before:amount(ref.unitInput),
  unit_after:amount(ref.unitOutput),apply_amount:amount(frame.componentCapture?.amount),cancel:frame.componentCapture?.cancel??null,
  hp_writers:ledger.completedHpWriters,
  identity:frame.componentCapture?.identity_verified===true,shield_issue:frame.shieldComponentIssue??null,
  executions:ref.executions,assignments:ref.assignments,unmatched:ref.unmatched===true,
  blocks:(ref.rows??[]).slice(0,HIT_SAMPLE_BLOCKS).map(row=>({entry:bits(row.open),assign_entry:bits(row.assignOpen),
   assign_leave:bits(row.assignClose),absorbed:bits(row.absorbed),leave:bits(row.close)}))};
 recordHpContext(note,true,bodySequence);
}
// A direct debit has its own closing HP, including inside a nested tree.
// A no-debit hit needs a separately observed, isolated closing balance.
function ledgerTerminal(frame,ledger,hit){
 if(ledger.crossThreadDirty||!ledger.consistentUid||
    frame.componentActivityEpoch!==(ledger.componentActivityEpoch??0))return null;
 const finishes=(ledger.componentFinishCount??0)-frame.componentFinishCount;
 const index=frame.lastDebit;
 if(index===undefined){
  // Other targets can move inside this call. Only this target's writes
  // can break the independently observed stationary balance.
  if(frame.hpEndpoints[1]>0&&finishes===0&&(ledger.lastTransfer??-1)<frame.hpSpan[0])
   return {state:'alive',finish_sequence:null,transfer_index:null};
  return null;
 }
 const finish=ledger.retirement,scope=frame.scope;
 if(finishes!==0&&(finishes!==1||!finish||finish.method!=='Enemy.OnFinish'||
    finish.uid!==frame.uid||finish.cid!==hit.target||!sameMitigationTime(scope.when,finish.when)||
    !matchesOpeningAutoChessScope(scope,finish.when)||finish.sequence<=frame.entrySequence||
    finish.sequence>=hit.sequence))return null;
 // The balance immediately after this owner's last debit determines survival.
 // A later fatal write is a different owner's terminal, even inside this call.
 if(frame.lastDebitAfter>0&&!frame.zeroDebits&&
    (finishes===0||finish.owner!==frame.frameId&&finish.index>index))
  return {state:'alive',finish_sequence:null,transfer_index:index};
 if(frame.lastDebitAfter===0&&frame.zeroDebits===1&&finishes===1&&
    finish.owner===frame.frameId&&finish.index===index)
  return {state:'finished',finish_sequence:finish.sequence,transfer_index:index};
 return null;
}
// The final amount already has an independent receipt (formula transition
// or first owned shield input). Bind the two remaining fixed-point operands
// to that same calculation. The sign of the change is an outcome.
function ledgerFormulaPair(scope,nominal,pair){
 const formula=scope.mitigation;
 if(!nominal||!pair||pair.after!==nominal.amount||!formula||
    formula.raw!==scope.atomicNominalEntryBits||typeof formula.beforeRaw!=='bigint'||
    !(formula.beforeRaw>0n&&formula.raw>0n)||BigInt(Number(formula.raw))!==formula.raw||
    BigInt(Number(formula.beforeRaw))!==formula.beforeRaw||
    Number(formula.beforeRaw)/4294967296!==pair.before)return null;
 if(nominal.method==='shield_incoming'&&Number(formula.raw)/4294967296!==nominal.amount)return null;
 return [String(formula.beforeRaw),String(formula.raw)];
}
function atomicCaptureComponentFacts(frame,ledger,end){
 if(!atomicHpMain||!ledger||!frame.atomicHpEvent){
  if(atomicShieldTotal&&!frame.atomicHpEvent)atomicShieldTotalFail(frame,'unbound_original','emit');
  return;
 }
 const scope=frame.scope,hit=frame.atomicHpEvent;
 // This bounded per-frame note reuses values read below at the owned return.
 // It never authorizes a component or replaces the immutable hit/commit.
 const capture=frame.componentCapture={version:1,identity_verified:false,amount:null,cancel:null,
  shield_layers:frame.shieldLayers?.length??0,shield_issue:frame.shieldComponentIssue??null,
  shield_pending:frame.shieldCopyPending??0,details_status:'identity_unverified'};
 try{
  if(!stableSettlementAnchor(scope,end)||scope.nestedCrossThreadActivity||!matchesOpeningAutoChessScope(scope,end)||
     !Number.isSafeInteger(hit.source_instance_uid)||hit.source_instance_uid<=0||
     verifiedSourceInstance(scope)!==hit.source_instance_uid){
   if(atomicShieldTotal)atomicShieldTotalFail(frame,'identity_changed','apply');
   return;
  }
  capture.identity_verified=true;
  const shield=atomicShieldComponentFacts(frame),type=frame.damageType;
  let accumulator=atomicHitEvidence?hitAccumulatorReceipt(frame,shield,end):null;
  let nominal=null,mitigation=null,terminal=null;
  try{
  const amount=fp(scope.mod.add(0x30));capture.amount=Number.isFinite(amount)?amount:null;
  const cancel=scope.mod.add(0x70).readS32();capture.cancel=cancel;
  const first=shield?.length?shield.reduce((earliest,layer)=>layer.entry_order<earliest.entry_order?layer:earliest):null;
  const fullyBlocked=first&&amount===0&&(atomicHitEvidence||frame.atomicHpDebit===0)&&
   Math.abs(shield.reduce((sum,layer)=>sum+layer.absorbed,0)-first.incoming)<=(atomicHitEvidence?0:.01);
  // A layer owns its earlier closed absorption independently of later
  // cancellation or ambiguity in legacy target/output certificates. Those
  // decisions may withhold the other axes, never erase that layer.
  capture.details_status=!atomicHitEvidence&&(scope.outputAmbiguous||scope.settlementAmbiguous)?'legacy_ambiguous':
   cancel===0||[3,4].includes(cancel)&&fullyBlocked?'eligible':'cancel_unverified';
  // V5 owns a unique formula result and its exact Apply entry/return bits.
  // Older output certificates still control their own optional pair, not
  // this separate nominal proof. A post-shield remainder cannot use it.
  const matched=atomicNominalResult&&cancel===0&&!shield?.length&&Number.isFinite(amount)&&
   (amount>0||atomicHitEvidence&&amount===0)&&
   (atomicHitEvidence||scope.mitigation?.after===amount)?
   atomicFormulaNominalMatch(scope,frame,hit,end,amount,accumulator):null;
  if(atomicHitEvidence&&matched&&!accumulator&&frame.atomicHpDebit===0){
   const unapplied=unappliedModifier(frame,ledger,end,matched);
   if(unapplied){
    frame.componentFact={version:6,frame_id:frame.frameId,entry_sequence:frame.entrySequence,
     exit_sequence:sequence,target_cid:hit.target,source_instance_uid:hit.source_instance_uid,unapplied};
    return;
   }
  }
  // A bare offered value is not nominal damage. Without a resource movement
  // or a closed Unit observation, the operation remains unresolved.
  if(matched&&amount>0&&(!atomicHitEvidence||accumulator||frame.atomicHpDebit>0))
   nominal={method:'formula_matched_result',amount,cancel_reason:0,match:matched};
  if(capture.details_status==='eligible'){
  // The return can already be a post-shield remainder. A bare positive value
  // therefore proves no nominal amount without an independent formula match.
  if(first&&!scope.numericShieldUnknown&&!scope.unmatchedShield&&!scope.unclockedShield){
   const incoming=first.incoming;
   if(Number.isFinite(incoming)&&incoming>0){
    nominal={method:'shield_incoming',amount:incoming,cancel_reason:0};
    const pair=shieldMitigationEvidence(scope,type,incoming);
    if(pair)mitigation={before:pair.mitigation_before,after:pair.mitigation_after};
   }
  }else if(cancel===0&&!shield?.length&&Number.isFinite(amount)&&amount>0&&
           (matched||!atomicHitEvidence&&scope.mitigation?.after===amount)){
   let pair=null;
   if(matched){
    try{pair=mitigationEvidence(scope,type,amount);}catch(e){/* The matched result owns nominal independently. */}
   }else pair=mitigationEvidence(scope,type,amount);
   if(!atomicHitEvidence&&!nominal&&pair&&!scope.mitigation.nominalDirect)nominal={method:'formula_matched_return',amount,cancel_reason:0};
   if(nominal&&pair)mitigation={before:pair.mitigation_before,after:pair.mitigation_after};
  }
  }
  }catch(e){capture.details_status='optional_unavailable';}
  // Every surviving nominal, including one retained after an optional read
  // failure, must cover all independently known effective damage.
  const knownShield=Math.max(!atomicHitEvidence&&Number.isFinite(hit.shield_absorbed)?hit.shield_absorbed:0,
   shield?.reduce((sum,layer)=>sum+layer.absorbed,0)??0);
  const knownHp=atomicHitEvidence?frame.atomicHpDebit:Math.max(frame.atomicHpDebit,hit.amount);
  if(nominal&&nominal.amount+(atomicHitEvidence?0:.01)<knownHp+knownShield){
   nominal=null;mitigation=null;
   if(atomicHitEvidence)capture.details_status='nominal_conflict';
  }
  else if(atomicHitEvidence)mitigation=ledgerFormulaPair(scope,nominal,mitigation);
  else if(mitigation&&!(mitigation.before>=mitigation.after&&mitigation.after===nominal?.amount)){
   mitigation=null;
   // The owned incoming value proves its own nominal amount. The v4 formula
   // method still needs an admissible pair; it cannot borrow that authority.
   if(nominal?.method!=='shield_incoming'&&nominal?.method!=='formula_matched_result')nominal=null;
  }
  // Independent amounts may disagree. Keep the proved transfer and
  // withhold a conflicting nominal instead of dropping the shield total.
  if(accumulator&&nominal&&!shield?.length&&nominal.amount!==accumulator.unit_output){
   nominal=null;mitigation=null;capture.details_status='nominal_conflict';
  }
  if(atomicHitEvidence)terminal=ledgerTerminal(frame,ledger,hit);
  else if(!frame.componentPositiveChild&&!ledger.crossThreadDirty&&ledger.consistentUid&&
     frame.componentActivityEpoch===(ledger.componentActivityEpoch??0)){
   const domain=scope.settlementDomainEntry;
   const interval=frame.targetHpInterval;
   const root=frame.parentFrameId===0;
   const after=root&&ledger.totalHpHeal===0&&ledger.totalMaxHpRebase===0?ledger.closingHp:
    !root&&interval?.issue===null?interval.hp_after:null;
   const finishes=(ledger.componentFinishCount??0)-frame.componentFinishCount;
   if(after>0&&finishes===0)terminal={state:'alive',finish_sequence:null};
   else if(after===0&&finishes===1){
    const finish=frame.componentFinish;
    if(finish&&finish.uid===frame.uid&&finish.cid===domain?.id&&
       finish.hpBefore===frame.atomicHpDebit&&
       frame.atomicHpDebit>0&&sameMitigationTime(scope.when,finish.when)&&matchesOpeningAutoChessScope(scope,finish.when)&&
       finish.finishSequence>frame.entrySequence&&finish.finishSequence<hit.sequence)
     terminal={state:'finished',finish_sequence:finish.finishSequence};
   }
  }
  const total=atomicShieldTotalClose(frame,end);
  if(nominal||shield?.length||terminal||total||accumulator)frame.componentFact={
   version:atomicHitEvidence?6:total?3:nominal?.method==='formula_matched_result'?2:1,frame_id:frame.frameId,
   entry_sequence:frame.entrySequence,exit_sequence:sequence,target_cid:hit.target,
   source_instance_uid:hit.source_instance_uid,nominal,mitigation,shield_layers:shield,terminal,
   ...(atomicHitEvidence?{hit_accumulator:accumulator}:total?{shield_total:total}:{})};
 }catch(e){/* Missing component evidence cannot invalidate an independent HP fact. */}
}
function atomicComponentUtf8Bytes(value){
 let bytes=0;
 for(let i=0;i<value.length;i++){
  const code=value.charCodeAt(i);
  if(code<0x80)bytes++;else if(code<0x800)bytes+=2;
  else if(code>=0xd800&&code<=0xdbff&&i+1<value.length&&value.charCodeAt(i+1)>=0xdc00&&value.charCodeAt(i+1)<=0xdfff){bytes+=4;i++;}
  else bytes+=3;
 }
 return bytes;
}
const atomicComponentLimit=2*1024*1024;
function atomicComponentBudgetAfter(fact,used,soleFrame){
 // Every UTF-16 unit needs at most three UTF-8 bytes. An upper bound
 // suffices only if it proves admission and no other frame can follow.
 const encoded=JSON.stringify(fact),upper=used+encoded.length*3;
 if(soleFrame&&upper<=atomicComponentLimit)return upper;
 return used+atomicComponentUtf8Bytes(encoded);
}
function atomicEmitHpCommit(tx,scope,end){
 if(!atomicHpMain)return;
 const pending=Array.from(tx.frames.values()).filter(frame=>frame.atomicHpEvent);
 if(!pending.length){if(atomicShieldTotal)for(const frame of tx.frames.values())atomicShieldTotalFail(frame,'unbound_original','emit');return;}
 if(!end||!sameMitigationTime(scope.when,end)||pending.some(frame=>
    frame.atomicHpEvent.frame!==end.frame||frame.atomicHpEvent.game_time!==end.game_time||
    !sameNativeEventScope(frame.atomicHpEvent,end))){
  if(atomicShieldTotal)for(const frame of tx.frames.values())atomicShieldTotalFail(frame,'clock_changed','emit');
  fatal='atomic HP root crossed its clock or scope';return;
 }
 const number=value=>Number.isFinite(value)?value:null,complete=tx.incompleteCause===null;
 const targets=Array.from(tx.targets.values(),ledger=>{
  const uid=ledger.uid;
  const a=ledger.audit;
  return {target_instance:ledger.targetId,target_uid:uid,
   verified:complete&&!ledger.outsideEnemyDomain&&ledger.consistentUid&&uid!==null&&
    a.hp_issue===null&&a.frame_attribution_issue===null,
   hp_before:number(a.hp_before),hp_after:number(a.hp_after),total_hp_debit:number(a.total_hp_debit),
   total_hp_heal:number(a.total_hp_heal),total_maxhp_rebase:number(a.total_maxhp_rebase),
   attributed_hp_debit:number(a.attributed_hp_debit),event_bound_hp_debit:number(a.event_bound_hp_debit),
   unattributed_hp_debit:number(a.unattributed_hp_debit),unbound_hp_debit:number(a.unbound_hp_debit)};
 });
 const frames=Array.from(tx.frames.values(),frame=>({frame_id:frame.frameId,parent_frame_id:frame.parentFrameId,
  target_index:frame.targetIndex,
  event_sequence:frame.atomicHpEvent?.sequence??null,source:frame.source,
  source_character_uid:frame.sourceCharacterUid,target_uid:frame.uid?String(frame.uid):null,
  damage_type:frame.damageType,hp_loss:number(frame.atomicHpDebit),
  ...(atomicHitEvidence?{hp_span:frame.hpSpan,hp_endpoints:frame.hpEndpoints}:{})}));
 const intervals=[];
 if(complete)for(const frame of tx.frames.values()){
  const interval=frame.targetHpInterval,ledger=atomicFindTarget(tx,frame.targetId);
  if(atomicHitEvidence){
   if(interval&&targets[frame.targetIndex].verified)intervals.push(interval);
   continue;
  }
  if(!interval||interval.issue!==null||!frame.atomicEventBound||
     ledger.outsideEnemyDomain||!ledger.consistentUid||targets[frame.targetIndex].verified||
     (interval.finish_sequence!==null&&interval.finish_sequence>=frame.atomicHpEvent.sequence)||
     frame.atomicHpEvent.sequence>frame.targetIntervalExitSequence)continue;
  intervals.push({version:interval.version,frame_id:frame.frameId,finish_sequence:interval.finish_sequence,
   entry_sequence:frame.entrySequence,exit_sequence:frame.targetIntervalExitSequence,
   target_cid:frame.scope.settlementDomainEntry.id,hp_before:interval.hp_before,hp_after:interval.hp_after,
   hp_debit:interval.hp_debit,zero_child_frame_ids:frame.targetIntervalZeroFrames});
 }
 const components=[],intervalOwners=new Set(intervals.map(interval=>interval.frame_id));
 let componentBytes=2,componentOmitted=0;
 if(atomicShieldTotal&&!complete)for(const frame of tx.frames.values())atomicShieldTotalFail(frame,'capacity','emit');
 if(complete)for(const frame of tx.frames.values()){
  if(!frame.componentFact||!frame.atomicEventBound){
   if(atomicShieldTotal)atomicShieldTotalFail(frame,'unbound_original','emit');continue;
  }
  const ledger=atomicFindTarget(tx,frame.targetId);
  if(ledger.outsideEnemyDomain||!ledger.consistentUid){
   if(atomicShieldTotal)atomicShieldTotalFail(frame,'identity_changed','emit');continue;
  }
  const fact=frame.componentFact.unapplied?frame.componentFact:
   {...frame.componentFact,shield_layers:atomicShieldComponentFacts(frame)};
  if(fact.unapplied){
   if(!targets[frame.targetIndex].verified||frame.shieldComponentIssue||frame.shieldCopyPending||
      frame.shieldLayers?.length)continue;
  }else{
   if(fact.shield_total&&!atomicShieldTotalFinalLayers(frame,fact.shield_layers)){
    delete fact.shield_total;fact.version=fact.nominal?.method==='formula_matched_result'?2:1;
   }
   if(fact.nominal?.method==='shield_incoming'&&!fact.shield_layers?.length){fact.nominal=null;fact.mitigation=null;}
   if(atomicHitEvidence){
    if(!targets[frame.targetIndex].verified)fact.terminal=null;
   }else if(!((frame.parentFrameId===0&&targets[frame.targetIndex].verified)||intervalOwners.has(frame.frameId)))
    fact.terminal=null;
   // A later frame can invalidate a shared layer. It cannot validate a
   // formerly absent receipt, nor turn a positive amount into explicit zero.
   if(fact.hit_accumulator&&(frame.shieldComponentIssue||frame.shieldCopyPending||
      (fact.shield_layers?.length??0)!==frame.scope.hitReference.assignments)){
    fact.hit_accumulator=null;frame.scope.hitReference.stage='layer_invalidated';
   }
   if(atomicHitEvidence&&fact.nominal?.match&&
      (!fact.hit_accumulator&&!(frame.atomicHpDebit>0&&targets[frame.targetIndex].verified)||
       fact.nominal.match.unit_return_at!==undefined&&(!fact.hit_accumulator||!targets[frame.targetIndex].verified))){
    fact.nominal=null;fact.mitigation=null;
   }
   if(!fact.nominal&&!fact.shield_layers?.length&&!fact.terminal&&!fact.shield_total&&!fact.hit_accumulator)continue;
  }
  const next=atomicComponentBudgetAfter(fact,componentBytes+(components.length?1:0),tx.frames.size===1);
  if(next>atomicComponentLimit){componentOmitted++;frame.componentOmitted=true;if(atomicShieldTotal)atomicShieldTotalFail(frame,'capacity','emit');continue;}
  components.push(fact);componentBytes=next;
  if(atomicHitEvidence)frame.publishedFact=fact;
 }
 const receipt=record(null,'atomic_hp_commit',0,end,{method:'atomic_hp_commit',atomic_hp_commit:{
  version:atomicCommitVersion,root_frame_id:scope.atomicFrameId,complete,targets,frames,intervals,components,
  ...(atomicHitEvidence?{transfers:tx.transfers}:{}),component_omitted:componentOmitted}});
 if(!Number.isSafeInteger(receipt?.sequence)){
  // A native retention failure already blocks publication until the worker
  // discards this entire queue generation. Other omissions remain fatal.
  if(!queueRecoveryPending)fatal??='atomic HP root receipt was not retained';
  return;
 }
 atomicHpPendingFrames-=pending.length;
 if(atomicHitEvidence)for(const frame of pending)try{
  publishHitReference(frame,atomicFindTarget(tx,frame.targetId),receipt.sequence,targets[frame.targetIndex]);
 }catch(_){hpContextDropped++;}
 return receipt.sequence;
}
function atomicModifierClosingHp(frame,end,terminalCid=frame.postFinishTargetCid,targetClass=null){
 const {scope,targetId,uid}=frame;
 if(!uid||!sameAtomicScope(end)||!sameMitigationTime(scope.when,end))return null;
 try{
  // This callback owns its modifier target at leave. Never use a child's
  // target address to read the object later from the root callback.
  const target=scope.mod.add(0x10).readPointer();
  if(atomicTargetKey(target)!==targetId||damageTargetUid(target)!==uid)return null;
  if(targetClass&&!target.readPointer().equals(targetClass))return null;
  if(terminalCid!==undefined&&(!matchesOpeningAutoChessScope(scope,end)||targetKey(target)!==terminalCid))return null;
  return targetHp(target);
 }catch(e){return null;}
}
// A direct cross-target call has no same-target descendants. Its own held
// modifier supplies both endpoints; later siblings are outside this window.
function atomicObserveDirectTargetIntervalExit(frame,ledger,end){
 const opening=frame.targetIntervalOpening,finish=frame.targetIntervalFinish;
 const hpAfter=atomicModifierClosingHp(frame,end,opening.cid,frame.scope.settlementDomainEntry.klass);
 const debit=ledger.totalHpDebit-opening.debit,tolerance=Math.max(ATOMIC_EPSILON,opening.hp*1e-6);
 let issue=null;
 if(hpAfter===null)issue='closing_hp_unavailable';
 else if(ledger.crossThreadDirty||opening.foreignWriter||frame.scope.nestedCrossThreadActivity)issue='cross_thread';
 else if(ledger.hpDiscontinuity||!ledger.consistentUid||opening.lifecycleChanged)issue='hp_discontinuous';
 else if(enemyHpWrites.has(frame.targetId))issue='writer_open';
 else if(opening.descendantFrameIds.length!==0||opening.zeroFrameIds.length!==0||
         opening.writerAttempts!==1||opening.maxHpWriter||ledger.completedHpWriters!==opening.writers+1||
         ledger.totalHpHeal!==opening.heal||ledger.totalMaxHpRebase!==opening.rebase||
         ledger.unattributedHpDebit!==opening.unattributed||!Number.isFinite(debit)||debit<=0||
         !(hpAfter>=0&&hpAfter<opening.hp)||frame.atomicHpDebit!==opening.hp-hpAfter||
         Math.abs(debit-frame.atomicHpDebit)>tolerance)issue='allocation_mismatch';
 else if(hpAfter===0){
  if(!finish||finish.uid!==frame.uid||finish.cid!==opening.cid||
     !sameMitigationTime(frame.scope.when,finish.when)||!matchesOpeningAutoChessScope(frame.scope,finish.when)||
     finish.finishSequence<=frame.entrySequence||opening.finishCallbacks!==1||
     ledger.terminalHpWriters!==opening.finishWriters+1)issue='hp_discontinuous';
 }else if(finish!==undefined||opening.finishCallbacks!==0||ledger.terminalHpWriters!==opening.finishWriters)
  issue='hp_discontinuous';
 frame.targetHpInterval={version:2,finish_sequence:finish?.finishSequence??null,hp_before:opening.hp,
  hp_after:hpAfter,hp_debit:frame.atomicHpDebit,zero_child_frames:0,zero_child_exits:0,issue};
 if(issue===null){frame.targetIntervalZeroFrames=[];frame.targetIntervalExitSequence=sequence;}
}
// Only this callback owns the target on exit. Detach its scalar endpoints
// now, and defer the entire target's publication until all siblings close.
function atomicCloseTargetWindow(frame,ledger,end,opening){
 const after=atomicModifierClosingHp(frame,end,opening.cid,opening.klass);
 const debit=ledger.totalHpDebit-opening.debit,heal=ledger.totalHpHeal-opening.heal,
  rebase=ledger.totalMaxHpRebase-opening.rebase;
 if(!Number.isFinite(after)||after<0||after!==ledger.lastHpAfter||ledger.writerPending||
    frame.scope.nestedCrossThreadActivity||
    !Number.isFinite(debit+heal+rebase)||debit<0||heal<0||
    Math.abs(opening.hp-after-(debit-heal-rebase))>Math.max(ATOMIC_EPSILON,debit*1e-6)){
  ledger.hpDiscontinuity??='invalid_target_close';return;
 }
 ledger.closingHp=after;
 opening.receipt=frame.targetHpInterval={version:4,frame_id:frame.frameId,
  entry_sequence:frame.entrySequence,exit_sequence:sequence,target_cid:opening.cid,
  hp_before:opening.hp,hp_after:after,total_hp_debit:debit,total_hp_heal:heal,total_maxhp_rebase:rebase};
}
function atomicTargetWindowsConserve(ledger){
 if(ledger.openTargetInterval||!ledger.windows.length)return false;
 let debit=0,heal=0,rebase=0;
 for(const {receipt,assigned} of ledger.windows){
  if(!receipt||Math.abs(assigned-receipt.total_hp_debit)>Math.max(ATOMIC_EPSILON,receipt.total_hp_debit*1e-6))return false;
  debit+=receipt.total_hp_debit;heal+=receipt.total_hp_heal;rebase+=receipt.total_maxhp_rebase;
 }
 return Math.abs(debit-ledger.totalHpDebit)<=Math.max(ATOMIC_EPSILON,ledger.totalHpDebit*1e-6)&&
  Math.abs(heal-ledger.totalHpHeal)<=Math.max(ATOMIC_EPSILON,ledger.totalHpHeal*1e-6)&&
  Math.abs(rebase-ledger.totalMaxHpRebase)<=Math.max(ATOMIC_EPSILON,Math.abs(ledger.totalMaxHpRebase)*1e-6);
}
function atomicObserveTargetIntervalExit(tx,frame,ledger,end){
 const opening=frame.targetIntervalOpening,witness=ledger.postFinishWitness;
 if(!opening)return;
 if(atomicHitEvidence)return atomicCloseTargetWindow(frame,ledger,end,opening);
 if(!(frame.atomicHpDebit>0))return;
 if(ledger.postFinishZeroFrames===opening.zeroChildren){
  atomicObserveDirectTargetIntervalExit(frame,ledger,end);return;
 }
 if(!witness||witness.ownerFrameId!==frame.frameId||witness.uid!==frame.uid||
    witness.cid!==opening.cid||!Number.isSafeInteger(witness.finishSequence)||
    witness.finishSequence<=frame.entrySequence)return;
 const hpAfter=atomicModifierClosingHp(frame,end,opening.cid,frame.scope.settlementDomainEntry.klass);
 const debit=ledger.totalHpDebit-opening.debit;
 const zeroChildren=ledger.postFinishZeroFrames-opening.zeroChildren;
 const zeroExits=ledger.postFinishZeroExits-opening.zeroExits;
 const tolerance=Math.max(ATOMIC_EPSILON,opening.hp*1e-6);
 let issue=null;
 if(hpAfter===null)issue='closing_hp_unavailable';
 else if(hpAfter!==0)issue='closing_hp_nonzero';
 else if(ledger.crossThreadDirty||opening.foreignWriter||frame.scope.nestedCrossThreadActivity)issue='cross_thread';
 else if(ledger.hpDiscontinuity||!ledger.consistentUid||opening.lifecycleChanged||opening.finishCallbacks!==1)
  issue='hp_discontinuous';
 else if(enemyHpWrites.has(frame.targetId))issue='writer_open';
 else if(!(zeroChildren>0&&zeroExits===zeroChildren&&opening.zeroFrameIds.length===zeroChildren&&
         opening.zeroFrameIds.every(id=>{
          const child=tx.frames.get(id);
          return child?.postFinishZeroVerified===true&&!child.atomicHpEvent&&child.atomicHpDebit===0;
         })))
  issue='zero_child_unverified';
 else if(!opening.descendantFrameIds.every(id=>{
  const child=tx.frames.get(id);
  return child&&child.atomicHpDebit===0&&!child.atomicHpEvent;
 }))issue='allocation_mismatch';
 else if(opening.writerAttempts!==1||opening.maxHpWriter||ledger.completedHpWriters!==opening.writers+1||
         ledger.terminalHpWriters!==opening.finishWriters+1||ledger.totalHpHeal!==opening.heal||
         ledger.totalMaxHpRebase!==opening.rebase||ledger.unattributedHpDebit!==opening.unattributed||
         !Number.isFinite(debit)||debit<=0||Math.abs(opening.hp-debit)>tolerance||
         frame.atomicHpDebit!==opening.hp)issue='allocation_mismatch';
 frame.targetHpInterval={version:1,finish_sequence:witness.finishSequence,hp_before:opening.hp,hp_after:hpAfter,
  hp_debit:frame.atomicHpDebit,zero_child_frames:zeroChildren,zero_child_exits:zeroExits,issue};
 if(issue===null){
  frame.targetIntervalZeroFrames=opening.zeroFrameIds;
  frame.targetIntervalExitSequence=sequence;
 }
}
// Hook A exit: pop frame. When the root frame closes, run the single
// conservation check per touched target and attach the certificate to each
// frame's pending hit resolution.
function atomicFrameExit(scope,end){
 if(stopped||fatal||!sameAtomicScope(scope.when))return;
 const key=atomicTxKey(scope.when,scope.tid),tx=atomicTransactions.get(key);
 const frame=tx?.frames.get(scope.atomicFrameId);
 if(!frame)return;
 if(tx.stack.at(-1)===frame)tx.stack.pop();
 else tx.incompleteCause??='stack_order';
 const ledger=atomicFindTarget(tx,frame.targetId);
 if(scope.atomicSourceConflict&&ledger){
  // A sibling can still publish this root. Preserve the observed debit in
  // the target balance, without naming an actor on the rejected frame.
  ledger.unattributedHpDebit+=frame.atomicHpDebit;
  frame.atomicHpDebit=0;frame.source=null;frame.sourceCharacterUid=null;
 }
 if(!atomicHitEvidence&&ledger&&frame.postFinishTargetCid!==undefined){
  // A zero entry can be followed by a contradictory owned exit even if
  // the root's final HP returns to zero. Preserve that disagreement.
  const closing=atomicModifierClosingHp(frame,end);
  if(closing!==0)ledger.hpDiscontinuity??='post_finish_child_exit';
  else if(frame.postFinishZeroChild){ledger.postFinishZeroExits++;frame.postFinishZeroVerified=true;}
 }
 if(atomicHitEvidence){
  frame.hpSpan[1]=tx.transfers.length;
  if(scope.hitReference)scope.hitReference.applyClose=hitReferenceBits(scope.mod,scope.hitAccumulatorClose);
 }
 if(frame.parentFrameId!==0){
  if(frame.targetIntervalOpening&&ledger?.openTargetInterval===frame.targetIntervalOpening){
   ledger.openTargetInterval=null;
   atomicObserveTargetIntervalExit(tx,frame,ledger,end);
   frame.targetIntervalOpening=null;
   if(atomicHitEvidence)frame.hpEndpoints[1]=frame.targetHpInterval?.hp_after??null;
  }else if(atomicHitEvidence&&ledger){
   // A nested owner must close against its own target, even if a later
   // sibling would otherwise restore the root balance.
   const closing=atomicModifierClosingHp(frame,end,ledger.retirement?.cid);
   frame.hpEndpoints[1]=closing;
   if(!Number.isFinite(closing)||closing!==ledger.lastHpAfter)ledger.hpDiscontinuity??='child_exit_balance_changed';
  }
  atomicCaptureComponentFacts(frame,ledger,end);
  return;
 }
 if(tx.stack.length){
  tx.incompleteCause??='stack_order';
  if(atomicHpMain){
   atomicTransactions.delete(key);fatal='atomic HP root did not close its stack';return;
  }
 }
 atomicTransactions.delete(key);
 if(ledger){
  ledger.closingHp=atomicModifierClosingHp(frame,end,atomicHitEvidence?ledger.retirement?.cid:ledger.postFinishWitness?.cid);
  if(ledger.postFinishWitness&&ledger.closingHp!==0)ledger.hpDiscontinuity??='post_finish_root_exit';
  if(atomicHitEvidence){
   frame.hpEndpoints[1]=ledger.closingHp;
   if(ledger.closingHp!==ledger.lastHpAfter)ledger.hpDiscontinuity??='exit_balance_changed';
  }
 }
 atomicCaptureComponentFacts(frame,ledger,end);
 const overflowed=tx.incompleteCause!==null;
 if(overflowed)atomicLedgerOverflowed++;
 const boundFramesBySequence=new Map();
 for(const frame of tx.frames.values()){
  frame.atomicEventMatched=atomicFrameEventMatches(frame,scope.atomicFrameId);
  const event=atomicOriginalEvent(frame);
  frame.atomicEventBound=frame.atomicEventMatched&&event.frame===frame.scope.when.frame&&
   event.game_time===frame.scope.when.game_time&&
   queueSettlementScopes.get(event)===frame.scope.when.settlementScope&&matchesOpeningAutoChessScope(frame.scope,event);
  if(!frame.atomicEventMatched)continue;
  const eventSequence=event.sequence,prior=boundFramesBySequence.get(eventSequence);
  if(prior){
   prior.atomicEventMatched=prior.atomicEventBound=false;
   frame.atomicEventMatched=frame.atomicEventBound=false;
  }else boundFramesBySequence.set(eventSequence,frame);
 }
 const targetUids=atomicHitEvidence&&tx.targets.size>1?new Map():null;
 for(const frame of tx.frames.values()){
  const ledger=atomicFindTarget(tx,frame.targetId);
  if(!ledger)continue;
  if(targetUids&&frame.uid){
   const prior=targetUids.get(frame.uid);
   if(prior&&prior!==ledger)prior.consistentUid=ledger.consistentUid=false;
   else targetUids.set(frame.uid,ledger);
  }
  if(ledger.windows){
   const window=frame.targetWindow,receipt=window?.receipt,hit=frame.atomicHpEvent;
   if(!receipt||(receipt.frame_id===frame.frameId||hit)&&!frame.atomicEventBound||
      hit&&(hit.target!==receipt.target_cid||hit.sequence<=receipt.entry_sequence||hit.sequence>receipt.exit_sequence)||
      frame.scope.settlementDomainUncertain||frame.scope.nestedCrossThreadActivity)
    ledger.hpDiscontinuity??='unbound_target_window';
   else window.assigned+=frame.atomicHpDebit;
  }
  ledger.frameCount++;
  if(frame.scope.settlementOutsideDomain===true)ledger.outsideFrames++;
  ledger.attributedHpDebit+=frame.atomicHpDebit;
  if(frame.atomicEventBound)ledger.eventBoundHpDebit+=frame.atomicHpDebit;
  else ledger.unboundHpDebit+=frame.atomicHpDebit;
 }
 for(const ledger of tx.targets.values()){
  if(ledger.windows&&!atomicTargetWindowsConserve(ledger))ledger.hpDiscontinuity??='target_window_residual';
  const observed=Number.isFinite(ledger.hpBefore)&&Number.isFinite(ledger.closingHp)
   ?ledger.hpBefore-ledger.closingHp:null;
  const accounted=ledger.totalHpDebit-ledger.totalHpHeal-ledger.totalMaxHpRebase;
  if(atomicHitEvidence&&ledger.writerPending)ledger.hpDiscontinuity??='unclosed_writer';
  const issue=overflowed?'transaction_incomplete':ledger.crossThreadDirty?'cross_thread':
   ledger.hpDiscontinuity?'hp_discontinuous':observed===null?'closing_hp_unavailable':
   Math.abs(observed-accounted)>Math.max(ATOMIC_EPSILON,Math.abs(accounted)*1e-6)?'hp_residual':null;
  const tolerance=Math.max(ATOMIC_EPSILON,Math.abs(ledger.totalHpDebit)*1e-6);
  const allocationValid=ledger.attributedHpDebit>=0&&ledger.eventBoundHpDebit>=0&&
   ledger.unattributedHpDebit>=0&&ledger.unboundHpDebit>=0&&ledger.totalHpDebit>=0&&
   Number.isFinite(ledger.attributedHpDebit+ledger.eventBoundHpDebit+ledger.unattributedHpDebit+
    ledger.unboundHpDebit+ledger.totalHpDebit);
  const attributionIssue=issue!==null?'hp_unverified':!allocationValid?'attribution_residual':
   ledger.unattributedHpDebit>0?'unattributed_hp_debit':
   ledger.unboundHpDebit>0?'event_binding_incomplete':
   Math.abs(ledger.attributedHpDebit+ledger.unattributedHpDebit-ledger.totalHpDebit)>tolerance||
   Math.abs(ledger.eventBoundHpDebit+ledger.unboundHpDebit-ledger.attributedHpDebit)>tolerance?'attribution_residual':null;
  // Reuse the existing final enemy-domain decision, never infer exclusion
  // from a CID prefix or reread a retired frame. Mixed/unknown domains fail.
  ledger.outsideEnemyDomain=ledger.frameCount>0&&ledger.outsideFrames===ledger.frameCount;
  if(atomicHpMain&&!ledger.outsideEnemyDomain&&(ledger.unboundHpDebit>0||ledger.unattributedHpDebit>0)){
   markDamageSettlementUnknown(end,'atomic HP debit lacks a frame or canonical event');
   if(atomicHitEvidence){
    hitReferenceSamples.orphanTargets++;
    hitReferenceSamples.orphanHp+=ledger.unboundHpDebit+ledger.unattributedHpDebit;
   }
  }
  if(ledger.outsideEnemyDomain)atomicFrameAttributionOutsideTargets++;
  else if(attributionIssue===null)atomicFrameAttributionVerifiedTargets++;
  else atomicFrameAttributionUnverifiedTargets++;
  ledger.audit={attributed_hp_debit:ledger.attributedHpDebit,event_bound_hp_debit:ledger.eventBoundHpDebit,
   unattributed_hp_debit:ledger.unattributedHpDebit,unbound_hp_debit:ledger.unboundHpDebit,
   frame_attribution_issue:attributionIssue,hp_before:ledger.hpBefore,hp_after:ledger.closingHp??null,
   total_hp_debit:ledger.totalHpDebit,total_hp_heal:ledger.totalHpHeal,
   total_maxhp_rebase:ledger.totalMaxHpRebase,observed_hp_drop:observed,
   accounted_hp_drop:accounted,overflowed,hp_issue:issue,
   ...(overflowed?{transaction_incomplete_cause:tx.incompleteCause}:{}),
   completed_hp_writers:ledger.completedHpWriters,terminal_hp_writers:ledger.terminalHpWriters,
   fake_death_hp_writers:ledger.fakeDeathHpWriters,
   ...(issue==='hp_discontinuous'?{hp_discontinuity_cause:ledger.hpDiscontinuity}:{}),
   ...(ledger.postFinishZeroFrames>0?{post_finish_zero_frames:ledger.postFinishZeroFrames}:{}),
   ...(ledger.postFinishZeroExits>0?{post_finish_zero_exit_frames:ledger.postFinishZeroExits}:{})};
 }
 // V6 diagnostics describe the final canonical publication decision, after
 // budget and identity checks. The commit is an existing business event;
 // diagnostics still allocate no sequence or delivery/ACK authority.
 const rootCommitSequence=atomicShieldTotal?atomicEmitHpCommit(tx,scope,end):null;
 const rootTrace=atomicShieldTotal?atomicShieldTracePublish(frame):null;
 let shadowNotes=0;
 for(const frame of tx.frames.values()){
  const targetLedger=atomicFindTarget(tx,frame.targetId),ledger=targetLedger?.audit,event=atomicOriginalEvent(frame);
  if(frame.componentFact?.shield_total)atomicShieldTotalFinalLayers(frame,atomicShieldComponentFacts(frame));
  if(targetLedger&&!targetLedger.outsideEnemyDomain&&!frame.atomicEventBound&&frame.atomicHpDebit>0)
   atomicUnboundHpFrames++;
  // Retain already-negative clock/scope diagnostics for an exact canonical
  // identity, but never emit a successful HP fact against an unbound frame.
  if(!ledger||!frame.atomicEventMatched||!frame.atomicEventBound&&ledger.hp_issue===null){
   if(frame.shieldTotalCapture&&(!frame.atomicEventMatched||!frame.atomicEventBound)&&shadowNotes<ATOMIC_MAX_SHADOW_NOTES){
    atomicShieldTotalFail(frame,'unbound_original','emit');shadowNotes++;
    recordHpContext({kind:'atomic_settlement_shadow',version:1,root_frame_id:scope.atomicFrameId,
     frame_id:frame.frameId,parent_frame_id:frame.parentFrameId,event_sequence:null,
     frame:end.frame,game_time:end.game_time,target_uid:frame.uid?String(frame.uid):null,
     source:frame.source,source_character_uid:frame.sourceCharacterUid,damage_type:frame.damageType,
     hp_verified:false,frame_attribution_verified:false,shield_verified:false,ledger:ledger??{},
     shield_total_capture:{...frame.shieldTotalCapture},
     ...(frame.frameId===scope.atomicFrameId&&rootTrace?{shield_total_trace:rootTrace}:{})},true,rootCommitSequence);
   }
   atomicLedgerUnpublishedFrames++;continue;
  }
  const hpVerified=ledger.hp_issue===null;
  if(hpVerified)atomicLedgerConservedFrames++;else atomicLedgerUnconservedFrames++;
  // Preserve the attribution counters and canonical receipt below. Only
  // the redundant per-hit shadow copy and its retention cost are optional.
  if(atomicHpCore)continue;
  // Large roots can publish all their diagnostics at a single watermark.
  // Bound this optional payload without reducing the canonical receipt.
  if(shadowNotes>=ATOMIC_MAX_SHADOW_NOTES){hpContextDropped++;continue;}
  shadowNotes++;
  const stamp=event.native_autochess_scope;
  const interval=frame.targetHpInterval;
  const intervalBound=!overflowed&&interval&&frame.atomicEventBound&&frame.atomicHpEvent===event&&
   interval.finish_sequence<event.sequence;
  // The journal owns retention and ACK. Its delivery watermark can be later
  // than the hit it describes; event_sequence always names the original hit.
  recordHpContext({kind:'atomic_settlement_shadow',version:1,root_frame_id:scope.atomicFrameId,
   frame_id:frame.frameId,parent_frame_id:frame.parentFrameId,event_sequence:event.sequence,
   frame:event.frame,game_time:event.game_time,
   round:stamp?.status==='available'?stamp.round:null,phase:stamp?.status==='available'?stamp.phase:null,
   target_uid:event.target_uid,source:event.source,source_character_uid:event.source_character_uid??null,
   damage_type:event.damage_type,legacy_complete:event.settlement_complete===true,legacy_hp_loss:event.amount,
   nominal_amount:event.nominal_amount??null,effective_hp_loss:frame.atomicHpDebit,
   observed_shield_loss:frame.atomicShieldDebit,hp_verified:hpVerified,
   frame_attribution_verified:ledger.frame_attribution_issue===null,shield_verified:false,ledger,
   ...(frame.componentCapture?{component_capture:{...frame.componentCapture}}:{}),
   ...(frame.shieldTotalCapture?{shield_total_capture:{...frame.shieldTotalCapture}}:{}),
   ...(frame.frameId===scope.atomicFrameId&&rootTrace?{shield_total_trace:rootTrace}:{}),
   ...(intervalBound?{target_hp_interval:interval}:{})},true,rootCommitSequence);
 }
 if(!atomicShieldTotal)atomicEmitHpCommit(tx,scope,end);
}
function atomicLedgerQuality(){
 return {atomic_ledger_version:1,atomic_ledger_wire:true,transactions_open:atomicTransactions.size,
  ...(atomicHitEvidence?{ledger_coverage:ledgerCoverage()}:{}),
  conserved_frames:atomicLedgerConservedFrames,unconserved_frames:atomicLedgerUnconservedFrames,
  overflowed_transactions:atomicLedgerOverflowed,unpublished_frames:atomicLedgerUnpublishedFrames,
  frame_attribution_verified_targets:atomicFrameAttributionVerifiedTargets,
  frame_attribution_unverified_targets:atomicFrameAttributionUnverifiedTargets,
  frame_attribution_outside_targets:atomicFrameAttributionOutsideTargets,unbound_hp_frames:atomicUnboundHpFrames};
}
let atomicLedgerConservedFrames=0,atomicLedgerUnconservedFrames=0,atomicLedgerOverflowed=0;
let atomicLedgerUnpublishedFrames=0;
let atomicFrameAttributionVerifiedTargets=0,atomicFrameAttributionUnverifiedTargets=0,atomicUnboundHpFrames=0;
let atomicFrameAttributionOutsideTargets=0;
let tracedModifierSequence=0,scopedTraceCount=0,scopedTraceDropped=0;
let nestedParentTraceCount=0,nestedParentTraceDropped=0;
const SCOPED_TRACE_LIMIT=4096;
// Optional, bounded research trace. It never changes event sequence or amount.
function traceModifierPhase(invocation,phase){
 if(!probeAdapter.scopedModifierTrace||!traceHpContext||!invocation.mod)return;
 if(scopedTraceCount>=SCOPED_TRACE_LIMIT){scopedTraceDropped++;return;}
 const diagnostic={diagnostic_version:1,phase,hook:invocation.name,thread:invocation.tid,
  sequence:++hpSequence,frame:invocation.when?.frame,game_time:invocation.when?.game_time};
 try{
  const scope=invocation.tracksModifier?invocation:damageModifier(invocation.tid,invocation.mod);
  const target=invocation.mod.add(0x10).readPointer(),source=invocation.mod.readPointer();
  diagnostic.modifier_scope=scope?.traceModifierId??null;
  diagnostic.modifier_instance=invocation.mod.toString();
  diagnostic.source=invocation.source??null;
  diagnostic.source_instance=source.toString();
  diagnostic.target=targetKey(target);diagnostic.target_instance=target.toString();
  diagnostic.target_uid=damageTargetUid(target);
  diagnostic.real_delta_entry=invocation.real??null;
  diagnostic.real_delta_current=fp(invocation.mod.add(0x48));
  diagnostic.amount_current=fp(invocation.mod.add(0x30));
  diagnostic.hp_before=invocation.hpBefore??null;diagnostic.hp_current=targetHp(target);
  diagnostic.output_real=scope?.outputSettlement?.real??null;
  diagnostic.target_hit=!!scope?.targetHit;
  diagnostic.target_hit_ambiguous=!!scope?.targetHitAmbiguous;
  diagnostic.output_ambiguous=!!scope?.outputAmbiguous;
  diagnostic.modifier_reused=!!scope?.mitigationModifierReused;
  diagnostic.source_matches_scope=!!scope?.nativeModifierSource?.equals(source);
  diagnostic.target_matches_scope=!!scope?.target?.equals(target);
  diagnostic.scope_target_uid=scope?.settlementTargetUid??null;
  diagnostic.target_entry_amount=scope?.targetHit?.commit?.entryAmount??null;
  diagnostic.target_return_amount=scope?.targetHit?.commit?.returnAmount??null;
 }catch(error){diagnostic.read_error=String(error);}
 scopedTraceCount++;
 recordHpContext(diagnostic,false);
}
function traceNestedParents(child,phase){
 if(!traceHpContext||!traceNestedParent||!child.mod||!child.target)return;
 for(const parent of activeModifiers.get(child.tid)||[]){
  if(parent===child||!parent.target?.equals(child.target)||!sameMitigationTime(parent.when,child.when))continue;
  if(nestedParentTraceCount>=SCOPED_TRACE_LIMIT){nestedParentTraceDropped++;continue;}
  const diagnostic={diagnostic_version:2,kind:'nested_parent_checkpoint',phase,
   sequence:++hpSequence,frame:child.when.frame,game_time:child.when.game_time,
   thread:child.tid,parent_scope:parent.traceModifierId??null,child_scope:child.traceModifierId??null,
   parent_modifier:parent.mod.toString(),child_modifier:child.mod.toString(),
   parent_source:parent.source??null,parent_source_character_uid:parent.sourceCharacterUid??null};
  try{
   diagnostic.target=targetKey(child.target);diagnostic.target_instance=child.target.toString();
   diagnostic.target_uid=damageTargetUid(child.target);diagnostic.target_hp=targetHp(child.target);
   diagnostic.parent_hp_before=parent.hpBefore??null;
   diagnostic.parent_target_hit_hp_before=parent.targetHit?.hpBefore??null;
   diagnostic.parent_target_hit_uid=parent.targetHit?.uid??null;
   diagnostic.parent_real_delta=captureInvocationRead(parent,()=>fp(parent.mod.add(0x48)));diagnostic.parent_amount=captureInvocationRead(parent,()=>fp(parent.mod.add(0x30)));
   diagnostic.parent_source_instance=captureInvocationRead(parent,()=>parent.mod.readPointer()).toString();
   diagnostic.parent_source_matches=!!parent.nativeModifierSource?.equals(captureInvocationRead(parent,()=>parent.mod.readPointer()));
   diagnostic.parent_target_matches=captureInvocationRead(parent,()=>parent.mod.add(0x10).readPointer()).equals(child.target);
   diagnostic.parent_target_hit_ambiguous=!!parent.targetHitAmbiguous;
   diagnostic.parent_modifier_reused=!!parent.mitigationModifierReused;
   diagnostic.parent_numeric_shield=parent.numericShield??null;
   diagnostic.parent_numeric_shield_unknown=!!parent.numericShieldUnknown;
   diagnostic.child_hp_before=child.hpBefore??null;
   diagnostic.child_real_delta=fp(child.mod.add(0x48));diagnostic.child_amount=fp(child.mod.add(0x30));
   diagnostic.child_type=child.mod.add(0x68).readS32();
   diagnostic.child_source_instance=child.mod.readPointer().toString();
  }catch(error){diagnostic.read_error=String(error);}
  nestedParentTraceCount++;
  recordHpContext(diagnostic,false);
 }
}
function traceNestedParentFinal(parent){
 if(!traceHpContext||!traceNestedParent||!parent.targetSettlementNested)return;
 if(nestedParentTraceCount>=SCOPED_TRACE_LIMIT){nestedParentTraceDropped++;return;}
 const diagnostic={diagnostic_version:2,kind:'nested_parent_checkpoint',phase:'parent_return',
  sequence:++hpSequence,frame:parent.when.frame,game_time:parent.when.game_time,thread:parent.tid,
  parent_scope:parent.traceModifierId??null,parent_modifier:parent.mod.toString(),
  parent_source:parent.source??null,parent_source_character_uid:parent.sourceCharacterUid??null};
 try{
  diagnostic.target=targetKey(parent.target);diagnostic.target_instance=parent.target.toString();
  diagnostic.target_uid=damageTargetUid(parent.target);diagnostic.target_hp=targetHp(parent.target);
  diagnostic.parent_hp_before=parent.hpBefore??null;
  diagnostic.parent_target_hit_hp_before=parent.targetHit?.hpBefore??null;
  diagnostic.parent_real_delta=captureInvocationRead(parent,()=>fp(parent.mod.add(0x48)));diagnostic.parent_amount=captureInvocationRead(parent,()=>fp(parent.mod.add(0x30)));
  diagnostic.parent_source_matches=!!parent.nativeModifierSource?.equals(captureInvocationRead(parent,()=>parent.mod.readPointer()));
  diagnostic.parent_target_matches=captureInvocationRead(parent,()=>parent.mod.add(0x10).readPointer()).equals(parent.target);
  diagnostic.parent_target_hit_ambiguous=!!parent.targetHitAmbiguous;
  diagnostic.parent_modifier_reused=!!parent.mitigationModifierReused;
 }catch(error){diagnostic.read_error=String(error);}
 nestedParentTraceCount++;
 recordHpContext(diagnostic,false);
}
function damageModifier(thread,modifier){
 const scopes=activeModifiers.get(thread)||[];
 for(let index=scopes.length-1;index>=0;index--){
  if(scopes[index].mod.equals(modifier))return scopes[index];
 }
 return null;
}
function enterModifier(scope){
 const scopes=activeModifiers.get(scope.tid)||[];
 const overlapping=scopes.length?damageModifier(scope.tid,scope.mod):null;
 if(overlapping){
  // A recursive call on the same Modifier& can change either call's value.
  overlapping.mitigationModifierReused=true;
  scope.mitigationModifierReused=true;
 }
 scopes.push(scope);activeModifiers.set(scope.tid,scopes);scope.tracksModifier=true;
 if(probeAdapter.scopedModifierTrace&&traceHpContext)scope.traceModifierId=++tracedModifierSequence;
}
function leaveModifier(scope){
 const scopes=activeModifiers.get(scope.tid);
 if(!scopes)return;
 const index=scopes.lastIndexOf(scope);
 if(index!==-1)scopes.splice(index,1);
 if(!scopes.length)activeModifiers.delete(scope.tid);
}
function possiblySameSettlementTarget(left,right){
 return !left||left.isNull()||!right||right.isNull()||left.equals(right);
}
function activeTargetSettlementOverlap(scope,target){
 const local=activeApplyScopes.get(scope.tid);
 if(activeApplyScopes.size===1&&local?.length===1)return false;
 for(const [thread,calls] of activeApplyScopes){
  let afterParent=thread!==scope.tid;
  for(const call of calls){
   if(call===scope){afterParent=true;continue;}
   // Other targets on this thread can be real ancestors. Only later calls,
   // foreign-thread writers, and any shared Modifier can overlap this hit.
   if(call.mod?.equals(scope.mod)||afterParent&&possiblySameSettlementTarget(call.target,target))return true;
  }
 }
 return false;
}
function beginTargetSettlement(invocation,scope){
 try{
  if(atomicHitEvidence)return hitReferenceUnitEnter(invocation,scope);
  if(knownNonEnemyTarget(invocation.target))return;
  const hit=scope.targetHit,source=invocation.mod.readPointer();
  if(!hit||!Number.isFinite(hit.hpBefore)||scope.targetHitAmbiguous||!scope.target?.equals(invocation.target)||
     !scope.mod.equals(invocation.mod)||!scope.nativeModifierSource?.equals(source)||
     !hit.uid||hit.uid!==scope.settlementTargetUid||!sameMitigationTime(scope.when,invocation.when))return;
  const type=invocation.mod.add(0x68).readS32();
  if(![1,2,3].includes(type)||invocation.mod.add(0x60).readS32()!==0)return;
  const sourceUid=source.add(0x18).readU32();if(!sourceUid)return;
  hit.commit={source,sourceUid,sourceClass:source.readPointer(),targetClass:hit.target.readPointer(),
    targetKey:targetKey(hit.target),modifier:invocation.mod,entryAmount:invocation.amount,type,
    when:invocation.when,returned:false,invalid:false};
  if(scope.nestedModifierConflict||scope.mitigationModifierReused||activeTargetSettlementOverlap(scope,hit.target)){
   scope.targetSettlementNested=true;
   noteNestedSettlementFailure(scope,'target_entry','overlapping_target_or_modifier');
  }else{
   // The first independent HP observation starts this settlement interval.
   // An already ended writer cannot participate in its subsequent debit.
   if(scope.nestedCrossThreadActivity)scope.nestedCrossThreadActivity=false;
   if(scope.nestedBeforeTarget){
    scope.nestedBeforeTarget=false;
    scope.targetSettlementNested=false;
   }
  }
  invocation.targetSettlementScope=scope;invocation.targetSettlementHit=hit;
 }catch(e){/* Missing target proof keeps strict settlement partial. */}
}
function targetSettlementIdentity(scope,hit,when,allowShieldCancel=false){
 return captureInvocationRead(scope,()=>{
 const commit=hit?.commit;
 const raw=commit?.source&&typeof __arkdpsOwnedModifierFacts==='function'
  ?__arkdpsOwnedModifierFacts(scope.mod,commit.source,hit.target):null;
 return !!commit&&!commit.invalid&&scope.targetHit===hit&&!scope.targetHitAmbiguous&&
  !scope.nestedModifierConflict&&!scope.targetObservationCrossThreadActivity&&
  !scope.outputAmbiguous&&!scope.settlementAmbiguous&&!scope.mitigationModifierReused&&
  sameMitigationTime(scope.when,when)&&sameMitigationTime(commit.when,when)&&
  damageModifier(scope.tid,scope.mod)===scope&&scope.mod.equals(commit.modifier)&&
  scope.nativeModifierSource?.equals(commit.source)&&
  (raw?raw.sourceUid===commit.sourceUid:
   scope.mod.readPointer().equals(commit.source)&&commit.source.add(0x18).readU32()===commit.sourceUid)&&
  entityId(commit.source)===scope.source&&
  (raw?raw.sourceClass===commit.sourceClass.value&&raw.targetClass===commit.targetClass.value:
   commit.source.readPointer().equals(commit.sourceClass)&&hit.target.readPointer().equals(commit.targetClass))&&
  targetKey(hit.target)===commit.targetKey&&scope.target?.equals(hit.target)&&
  (raw!==null||scope.mod.add(0x10).readPointer().equals(hit.target))&&damageTargetUid(hit.target,raw)===hit.uid&&
  hit.uid===scope.settlementTargetUid&&
  (raw?raw.targetType===0&&raw.type===commit.type&&(allowShieldCancel||raw.cancel===0):
   scope.mod.add(0x60).readS32()===0&&scope.mod.add(0x68).readS32()===commit.type&&
    (allowShieldCancel||scope.mod.add(0x70).readS32()===0)); });
}
function numericFullBlockSettlement(scope,hit,when,amount){
 return captureInvocationRead(scope,()=>{
 const absorbed=scope.numericShield,incoming=scope.firstShieldIncoming;
 return !scope.targetSettlementNested&&amount===0&&!scope.numericShieldUnknown&&!scope.unmatchedShield&&
  Number.isFinite(absorbed)&&absorbed>0&&Number.isFinite(incoming)&&
  Math.abs(absorbed-incoming)<=Math.max(0.01,incoming*1e-6)&&
  targetSettlementIdentity(scope,hit,when,true)&&fp(scope.mod.add(0x30))===0&&
  fp(scope.mod.add(0x48))===0&&targetHp(hit.target)===hit.hpBefore; });
}
function observeNestedTargetSettlement(invocation){
 traceNestedParents(invocation,'child_entry');
 try{
  const target=invocation.target,hasTarget=target&&!target.isNull();
  const raw=activeApplyScopes.get(invocation.tid);
  if(activeApplyScopes.size>1||raw?.length>1){
   // The money stack excludes foreign/unknown sources. Borrowed modifier
   // aliases and concurrent target writers must still be visible here.
   for(const [thread,other] of activeApplyScopes){
    for(const concurrent of other){
     if(concurrent===invocation)continue;
     observeNestedNonEnemyDomain(concurrent,invocation.settlementDomainEntry);
     if(concurrent.mod?.equals(invocation.mod)){
      concurrent.nestedModifierConflict=true;invocation.nestedModifierConflict=true;
     }
     if(possiblySameSettlementTarget(concurrent.target,target)){
      if(concurrent.targetHit)concurrent.targetHpWriterOverlap=true;
      if(thread!==invocation.tid){
       concurrent.nestedCrossThreadActivity=true;invocation.nestedCrossThreadActivity=true;
       if(concurrent.targetHit)concurrent.targetObservationCrossThreadActivity=true;
      }
     }
    }
   }
  }
  if(atomicHitEvidence)return; // Only the conflict and identity checks above apply to the ledger.
  const scopes=activeModifiers.get(invocation.tid);
  if(!hasTarget||!scopes?.length)return;
  const type=invocation.mod.add(0x68).readS32();
  if(![1,2,3,4,5].includes(type))return;
  for(const previous of scopes){
   if(previous.target?.equals(invocation.target)&&sameMitigationTime(previous.when,invocation.when)){
    if(!previous.targetHit){
     // Keep the original conservative state until the first target read can
     // prove that no child is still in flight. A missing read never clears it.
     previous.nestedBeforeTarget=true;previous.targetSettlementNested=true;
     continue;
    }
    if(previous.targetSettlementNested){
     const chain=previous.nestedElementalChain,last=chain&&chain.steps[chain.steps.length-1];
     // An actual descendant of the pending child belongs to that child's own
     // closure. Do not register it twice or confuse a same-thread call tree
     // with overlapping independent writers.
     if(chain?.pending&&pendingSettlementDescendant(previous,invocation,chain.pending))continue;
     previous.nestedTargetCheckpoint=null;
     if(chain){
      const pending=[1,2,3,5].includes(type)&&!chain.pending&&last&&chain.steps.length<NESTED_ELEMENTAL_CHAIN_LIMIT?
       captureNestedSettlementStep(previous,invocation,chain.checkpoint,nestedStepEnd(last),last.parentInterval?.real_delta_after??chain.checkpoint.real):null;
      if(pending)chain.pending=pending;
      else{
       noteNestedSettlementFailure(previous,'child_entry',chain.pending?'overlapping_child':
        chain.steps.length>=NESTED_ELEMENTAL_CHAIN_LIMIT?'chain_limit':'discontinuous_or_unsupported_child',
        type,invocation.settlementDomainEntry?.targetType);
       previous.nestedElementalChain=null;
      }
     }
    }else{
     const checkpoint=captureParentBeforeNestedSettlement(previous,invocation);
     previous.nestedTargetCheckpoint=checkpoint;
     if(checkpoint){
      const pending=captureNestedSettlementStep(previous,invocation,checkpoint,checkpoint.hpAfter);
      if(pending)previous.nestedElementalChain={checkpoint,pending,steps:[]};
      else noteNestedSettlementFailure(previous,'child_entry','unverified_elemental_child_entry',
       type,invocation.settlementDomainEntry?.targetType);
     }
     if(!checkpoint)noteNestedSettlementFailure(previous,'child_entry','missing_parent_checkpoint',
      type,invocation.settlementDomainEntry?.targetType);
    }
    previous.targetSettlementNested=true;
   }
  }
 }catch(e){/* No target certificate is added from unreadable callbacks. */}
}
function finishTargetSettlement(invocation,when){
 if(atomicHitEvidence){
  try{hitReferenceUnitExit(invocation,when);}catch(_){/* Missing Unit close leaves absorption unknown. */}
  return;
 }
 const scope=invocation.targetSettlementScope,hit=invocation.targetSettlementHit;
 if(!scope||!hit?.commit)return;
 try{
  const amount=fp(scope.mod.add(0x30));
  if(!targetSettlementIdentity(scope,hit,when)&&
     !numericFullBlockSettlement(scope,hit,when,amount)){
   // Keep this identity witness separate from a normal settlement return.
   // The enclosing modifier still needs to prove zero consumption.
   if(scope.mod.add(0x70).readS32()===3&&stableSettlementAnchor(scope,when)&&
      targetSettlementIdentity(scope,hit,when,true)){
    hit.commit.cancelReturnWhen=when;
    return;
   }
   hit.commit.invalid=true;return;
  }
  // Native listeners may adjust the amount before or after this return.
  // Keep the measured stage value, never use it as an identity invariant.
  hit.commit.returnAmount=amount;
  hit.commit.returned=true;hit.commit.returnWhen=when;
 }catch(e){hit.commit.invalid=true;}
}
function verifiedZeroCancellation(scope,hit,when,amount){
 try{
  const commit=hit?.commit;
  const returned=commit?.returned?commit.returnWhen:commit?.cancelReturnWhen;
  if(amount!==0||!returned||!sameMitigationTime(returned,when)||
     scope.targetSettlementNested||scope.outputSeen||scope.outputSettlement||scope.settlementRecordEmitted||
     scope.settlementFailureReason||scope.numericShieldUnknown||scope.unmatchedShield||
     scope.unclockedShield||(scope.numericShield??0)!==0||
     !stableSettlementAnchor(scope,when)||!targetSettlementIdentity(scope,hit,when,true)||
     settlementScopeQualification(scope,when,hit.target)!=='potential')return false;
  const evidence=overkillEvidence(scope.mod,hit.target,hit.hpBefore,when.frame,null,when.settlementScope);
  // The target return anchors identity; its amount can still be a proposal.
  // A late cancellation must prove the final native amount and HP instead.
  return evidence?.cancel_reason===3&&fp(scope.mod.add(0x30))===0&&evidence.real_delta===0&&
   evidence.hp_before>0&&evidence.hp_before===evidence.hp_after&&evidence.shield_absorbed===0;
 }catch(e){return false;}
}
// One independent native HP writer may close the same modifier when the
// target/output notifications are absent. This supplies witnesses to the
// canonical verifier; it never computes damage from the nominal amount.
function noteModifierHpWriterAttempt(target,thread,attributeChange){
 if(!activeApplyScopes.size)return;
 for(const calls of activeApplyScopes.values())for(const scope of calls){
  // On C8 this is an exclusion guard for a retiring friendly identity
  // only. Opponent balances and their owners never use a writer count.
  if(atomicHitEvidence&&scope.settlementDomainEntry?.kind!=='unrelated')continue;
  if(!scope.target?.equals(target))continue;
  scope.hpWriterCount=(scope.hpWriterCount||0)+1;
  if(attributeChange)scope.maxHpWriterCount=(scope.maxHpWriterCount||0)+1;
  if(thread!==scope.tid)scope.hpWriterCrossThread=true;
 }
}
function beginModifierHpWriter(write,klass,label){
 const calls=activeApplyScopes.get(write.thread);
 if(activeApplyScopes.size!==1||calls?.length!==1)return;
 const scope=calls[0],a=scope.settlementAnchor;
 if(!a||!scope.target?.equals(write.enemy)||a.targetUid!==write.uid||
    !a.targetClass.equals(klass)||!sameMitigationTime(scope.when,write.when))return;
 if(label==='Entity.OnAttributeDirty'){
  if(scope.maxHpWriterCount===1&&scope.targetHit?.commit&&scope.targetHit.hpBefore===write.hpBefore&&
     Number.isSafeInteger(a.sourceCharacterUid)&&a.sourceCharacterUid>0&&a.sourceCharacterUid<=0xffffffff&&
     matchesOpeningAutoChessScope(scope,write.when))write.maxHpSettlementScope=scope;
  return;
 }
 if(scope.hpWriterCount!==1)return;
 write.modifierScope=scope;write.modifierMethod=label;
}
function finishModifierHpWriter(write,end,hp){
 const scope=write.modifierScope;
 if(!scope||scope.hpWriterCount!==1||write.maxHpBefore!==null||
    scope.hpWriterEvidence||!sameMitigationTime(write.when,end)||
    activeApplyScopes.size!==1||activeApplyScopes.get(write.thread)?.length!==1||
    activeApplyScopes.get(write.thread)[0]!==scope)return;
 scope.hpWriterEvidence={target:write.enemy,uid:write.uid,hpBefore:write.hpBefore,hpAfter:hp,
  when:end,method:write.modifierMethod};
}
function finishModifierMaxHpAdjustment(write,when,hp,maxHp){
 const scope=write.maxHpSettlementScope;
 if(!scope||scope.maxHpWriterCount!==1||scope.hpWriterCrossThread||
    activeApplyScopes.size!==1||activeApplyScopes.get(write.thread)?.length!==1||
    activeApplyScopes.get(write.thread)[0]!==scope||!sameNativeEventScope(write.when,when))return;
 const before=write.hpBefore,maxBefore=write.maxHpBefore;
 if(!Number.isFinite(maxBefore)||!Number.isFinite(maxHp)||!(maxBefore>maxHp&&maxHp>0)||
    !(before>hp&&hp>0)||before>maxBefore+0.01||hp>maxHp+0.01||
    Math.abs(hp-before*(maxHp/maxBefore))>0.01)return;
 scope.targetMaxHpAdjustment={when,uid:write.uid,hpBefore:before,hpAfter:hp,maxBefore,maxAfter:maxHp};
}
function verifiedMaxHpAdjustedSettlement(scope,hit,when){
 const adjustment=scope.targetMaxHpAdjustment;
 if(!adjustment||scope.maxHpWriterCount!==1||scope.hpWriterCrossThread||scope.targetHpWriterOverlap||scope.nestedCrossThreadActivity||
    scope.nestedModifierConflict||scope.unclockedShield||scope.numericShieldUnknown||scope.unmatchedShield||
    scope.numericShield>0||scope.outputSeen||activeTargetSettlementOverlap(scope,hit.target)||
    !sameMitigationTime(adjustment.when,when)||!sameNativeEventScope(adjustment.when,when)||
    adjustment.hpBefore!==hit.hpBefore||adjustment.uid!==hit.uid)return null;
 // Begin the damage interval at the observed post-adjustment HP. The actual
 // final HP and the same Modifier's signed result still have to agree.
 const evidence=overkillEvidence(scope.mod,hit.target,adjustment.hpAfter,when.frame,null,when.settlementScope);
 if(!evidence||!(evidence.real_delta<0)||evidence.cancel_reason!==0||evidence.shield_absorbed!==0||
    evidence.killed!==(evidence.hp_after===0))return null;
 evidence.target_max_hp_adjustment={version:1,method:'Entity.OnAttributeDirty',target_uid:String(adjustment.uid),
  frame:adjustment.when.frame,game_time:adjustment.when.game_time,hp_before:adjustment.hpBefore,hp_after:adjustment.hpAfter,
  max_hp_before:adjustment.maxBefore,max_hp_after:adjustment.maxAfter};
 return evidence;
}
function verifiedTargetSettlement(scope,target,when,amount,type){
 if(!enemyDamageReady)return null;
 const qualification=settlementScopeQualification(scope,when,target);
 if(qualification==='outside')return null;
 function reject(reason){
  scope.targetCommitRejected=true;
  noteSettlementProofGap(scope,when,reason);
  return null;
 }
 try{
  const hit=scope.targetHit,commit=hit?.commit;
  if(qualification==='unknown')return reject('unverified enemy settlement domain');
  if(scope.settlementAnchor&&!stableSettlementAnchor(scope,when,false))
   return reject('modifier scope identity or clock changed');
  if(!commit){
   const writer=scope.hpWriterEvidence;
   if(!writer||scope.hpWriterCount!==1||scope.targetHit||scope.outputSeen||scope.outputSettlement||
      scope.hpWriterUncertain||scope.targetSettlementNested||scope.nestedBeforeTarget||scope.nestedCrossThreadActivity||
      scope.targetObservationCrossThreadActivity||scope.nestedModifierConflict||
      scope.targetHitAmbiguous||scope.outputAmbiguous||scope.settlementAmbiguous||
      activeTargetSettlementOverlap(scope,target)||!stableSettlementAnchor(scope,when)||
      !writer.target.equals(target)||writer.uid!==scope.settlementTargetUid||
      !sameMitigationTime(writer.when,when)||writer.hpBefore!==scope.hpBefore||
      targetHp(target)!==writer.hpAfter)return null;
   const evidence=overkillEvidence(scope.mod,target,writer.hpBefore,when.frame,scope,when.settlementScope);
   if(!evidence||evidence.hp_after!==writer.hpAfter||evidence.cancel_reason!==0||
      !Number.isFinite(amount)||amount<0||amount+0.01<-evidence.real_delta+(scope.numericShield||0)||
      fp(scope.mod.add(0x30))!==amount)return null;
   scope.hpWriterSettlementMethod=writer.method;
   scope.targetSettlementEvidence=evidence;
   return evidence;
  }
  if(scope.targetSettlementNested){
   const nested=verifiedParentBeforeNestedSettlement(scope,target,when,amount,type);
   if(nested){scope.targetSettlementEvidence=nested;return nested;}
   noteNestedSettlementFailure(scope,'parent_close','unverified_parent_or_incomplete_chain');
   return reject('nested modifier changed target settlement scope');
  }
  // A fully witnessed block can zero m_value during the target callback.
  // Its existing numeric-shield certificate is independent of this HP fallback.
  if(commit.returned&&sameMitigationTime(commit.returnWhen,when)&&
     numericFullBlockSettlement(scope,hit,when,amount))return null;
  if(!commit.returned||commit.type!==type||
     !target?.equals(hit.target)||!sameMitigationTime(commit.returnWhen,when)||
     !targetSettlementIdentity(scope,hit,when))return reject('target settlement identity or clock changed');
  // OnTakeDamage can return before the engine commits HP and realDelta.
  // Its unique same-scope target/HP-before proof is checked again against
  // the final signed Modifier result and actual HP at ApplyModifier return.
  let evidence=overkillEvidence(scope.mod,target,hit.hpBefore,when.frame,scope,when.settlementScope);
  if(!evidence){
   const closed=verifiedClosedOutputSettlement(scope,when,amount,type);
   if(closed){scope.targetSettlementEvidence=closed;return closed;}
   evidence=verifiedMaxHpAdjustedSettlement(scope,hit,when);
  }
  if(evidence)scope.settlementObservedHp=evidence;
  if(!evidence||!targetSettlementIdentity(scope,hit,when)||
     fp(scope.mod.add(0x30))!==amount)return reject('target settlement final HP proof unavailable');
  // Final m_value is the nominal settlement amount. Its earlier stage values
  // can differ; only the final value must cover the actually witnessed HP and
  // same-hit numeric shield components. Never infer absorption from a delta.
  const shield=scope.numericShield>0?scope.numericShield:0;
  if(!Number.isFinite(amount)||amount<0||amount+0.01<-evidence.real_delta+shield)
   return reject('final nominal amount contradicts HP or numeric shield consumption');
  if(amount===0&&evidence.real_delta===0&&!(shield>0)&&
     (commit.entryAmount>0||commit.returnAmount>0||scope.mitigation?.after>0))
   return reject('zeroed positive modifier lacks numeric absorption proof');
  scope.targetSettlementEvidence=evidence;
  return evidence;
 }catch(e){return reject('target settlement proof could not be read');}
}
function captureClosedOutputSettlement(scope,output,when,evidence){
 try{
  const hit=scope.targetHit,commit=hit?.commit;
  if(!evidence||!commit?.returned||scope.closedOutputSettlement||scope.outputAmbiguous||
     scope.outputSettlement!==output||scope.targetSettlementNested||scope.nestedCrossThreadActivity||
     scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield||scope.numericShield>0||
     evidence.shield_absorbed!==0||evidence.cancel_reason!==0||evidence.real_delta>0||
     !sameMitigationTime(output.when,when)||!sameNativeEventScope(scope.when,when)||
     !stableSettlementAnchor(scope,when)||!targetSettlementIdentity(scope,hit,when)||
     !sameMitigationTime(commit.returnWhen,when))return;
  const values=captureInvocationRead(scope,()=>({amount:fp(scope.mod.add(0x30)),real:fp(scope.mod.add(0x48)),
   type:scope.mod.add(0x68).readS32(),sourceData:scope.nativeModifierSource.add(characterDataOffset).readPointer()}));
  if(values.amount!==output.amount||values.real!==evidence.real_delta||values.type!==commit.type||
     !Number.isFinite(values.amount)||values.amount<0||values.amount+0.01<-values.real)return;
  scope.closedOutputSettlement=Object.freeze({output,hit,sourceData:values.sourceData,amount:values.amount,
   type:values.type,when:Object.freeze({...when,native_autochess_scope:when.native_autochess_scope&&
    Object.freeze({...when.native_autochess_scope})}),evidence:Object.freeze({...evidence})});
 }catch(e){/* Missing owned checkpoint fields cannot certify an output interval. */}
}
function verifiedClosedOutputSettlement(scope,when,amount,type){
 const closed=scope.closedOutputSettlement;
 if(!closed)return null;
 try{return captureInvocationRead(scope,()=>{
  const evidence=closed.evidence,hp=targetHp(scope.target);
  if(scope.outputSettlement!==closed.output||scope.targetHit!==closed.hit||scope.targetSettlementNested||
     scope.nestedCrossThreadActivity||scope.nestedModifierConflict||scope.mitigationModifierReused||
     scope.outputAmbiguous||scope.settlementAmbiguous||scope.targetObservationCrossThreadActivity||
     scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield||scope.numericShield>0||
     activeTargetSettlementOverlap(scope,scope.target)||!sameMitigationTime(closed.when,when)||
     !sameNativeEventScope(closed.when,when)||!stableSettlementAnchor(scope,when)||
     !targetSettlementIdentity(scope,closed.hit,when)||closed.amount!==amount||closed.type!==type||
     fp(scope.mod.add(0x30))!==amount||fp(scope.mod.add(0x48))!==evidence.real_delta||
     !scope.nativeModifierSource.add(characterDataOffset).readPointer().equals(closed.sourceData)||
     !Number.isFinite(hp)||hp<0||hp>evidence.hp_after||
     shieldContextUnknown(when.frame,scope.target,when.settlementScope)||shieldTotal(when.frame,scope.target,when.settlementScope)!==0)return null;
  return evidence;
 });}catch(e){return null;}
}
function shieldModifier(thread,modifier,target,when){
 if(!modifier)return null;
 const scope=damageModifier(thread,modifier);
 if(!scope||scope.mitigationModifierReused||!scope.target?.equals(target)||
    !sameMitigationTime(scope.when,when)||!scope.settlementTargetUid||
    damageTargetUid(target)!==scope.settlementTargetUid)return null;
 return scope;
}
function markUnmatchedShield(thread,modifier,target,when){
 // A copied Modifier& on this thread or the same reference on another
 // thread can flag uncertainty, but cannot supply a shield amount.
 for(const [ownerThread,scopes] of activeModifiers){
  for(const scope of scopes){
   if(!scope.settlementTargetUid||!sameMitigationTime(scope.when,when))continue;
   const sameModifier=scope.mod.equals(modifier);
   const sameThreadTarget=ownerThread===thread&&target&&!target.isNull()&&scope.target?.equals(target);
   if(sameModifier||sameThreadTarget){
    scope.numericShieldUnknown=true;
    scope.unmatchedShield=true;
   }
  }
 }
}
function recordElementalBar(scope,when,amount){
 if(scope.elementalBarRecorded)return;
 const target=scope.elementalBarTarget;
 if(!target)return;
 const evidence={target_instance:target.pointer.toString()};
 if(target.uid&&damageTargetUid(target.pointer)===target.uid)evidence.target_uid=String(target.uid);
 const proof={method:scope.name,type:0,target:5},tokenHost=autoTokenHostEvidence(scope,when);
 if(tokenHost)proof.native_autochess_token_host=tokenHost;
 const characterForm=autoCharacterFormEvidence(scope,when);
 if(characterForm)proof.native_autochess_character_form=characterForm;
 if(scope.elementalBarBirthReturn)proof.native_enemy_bar_birth=scope.elementalBarBirthReturn;
 record(scope.source,'elemental_bar',amount,when,proof,evidence,scope.sourceCharacterUid);
 scope.elementalBarRecorded=true;
}
function recordTriggeringElementalBar(burst,when){
 const target=burst.target;
 if(!target||target.isNull())return;
 const uid=target.add(0x18).readU32();
 if(!uid)return;
 const candidates=(activeModifiers.get(burst.tid)||[]).filter(scope=>
  scope.elementalBarTarget?.uid===uid&&scope.elementalBarTarget.pointer.equals(target)&&
  sameMitigationTime(scope.when,when));
 if(candidates.length!==1)return;
 const bar=candidates[0];
 if(bar.mitigationModifierReused||captureInvocationRead(bar,()=>bar.mod.add(0x60).readS32())!==5||
    captureInvocationRead(bar,()=>bar.mod.add(0x68).readS32())!==0||
    !captureInvocationRead(bar,()=>bar.mod.add(0x10).readPointer()).equals(target)||captureInvocationRead(bar,()=>entityId(bar.mod.readPointer()))!==bar.source)return;
 // A full bar can invoke the HP settlement before its own ApplyModifier
 // returns. Publish the verified triggering bar first, once per invocation.
 recordElementalBar(bar,when,captureInvocationRead(bar,()=>fp(bar.mod.add(0x30))));
}
// Absorption observed in a frame but not verifiable for a target cannot prove
// that a lethal hit's excess was not absorbed, so its overkill stays unknown.
function markShieldUnknown(frame,target,ownerScope=damageSettlementScope){
 if(ownerScope!==damageSettlementScope)return;
 if(!Number.isFinite(frame)){
  // A shield callback with no clock cannot certify zero for an open modifier.
  for(const modifiers of activeModifiers.values())
   for(const scope of modifiers)scope.unclockedShield=true;
  atomicMarkUnclockedShield(null);
  return;
 }
 let set=shieldUnknownByFrame.get(frame);
 if(!set){set=new Set();shieldUnknownByFrame.set(frame,set);if(shieldUnknownByFrame.size>300)for(const old of shieldUnknownByFrame.keys())if(old<frame-300)shieldUnknownByFrame.delete(old);}
 set.add(target&&!target.isNull()?target.toString():'*');
 atomicMarkUnclockedShield(target&&!target.isNull()?target.toString():null);
}
// An unmeasured shield change on this target cannot be reconciled. Flag any
// open root transaction that already touches it so conservation refuses it.
function atomicMarkUnclockedShield(targetId){
 if(!atomicLedgerWire)return;
 for(const tx of atomicTransactions.values()){
  if(targetId===null){for(const ledger of tx.targets.values())ledger.hasUnclockedShield=true;continue;}
  const ledger=atomicFindTarget(tx,targetId);
  if(ledger)ledger.hasUnclockedShield=true;
 }
}
function shieldContextUnknown(frame,target,ownerScope=damageSettlementScope){
 if(ownerScope!==damageSettlementScope)return true;
 const set=shieldUnknownByFrame.get(frame);
 return !!set&&(set.has('*')||(!!target&&!target.isNull()&&set.has(target.toString())));
}
function noteShield(frame,target,amount,ownerScope=damageSettlementScope){if(ownerScope!==damageSettlementScope||!target||target.isNull())return;let map=shieldByFrame.get(frame);if(!map){map=new Map();shieldByFrame.set(frame,map);}const key=target.toString();map.set(key,(map.get(key)||0)+amount);if(shieldByFrame.size>300)for(const old of shieldByFrame.keys())if(old<frame-300)shieldByFrame.delete(old);}
function shieldTotal(frame,target,ownerScope=damageSettlementScope){if(ownerScope!==damageSettlementScope)return 0;const map=shieldByFrame.get(frame);return map&&target?(map.get(target.toString())||0):0;}
// Only a fully verifiable HP settlement yields overkill evidence. Any missing or
// contradictory field (shared with Python) leaves the metric unknown, never zero.
function overkillEvidence(mod,targetPtr,hpBefore,frame,diagnosticScope=null,ownerScope=damageSettlementScope){
 try{
  if(hpBefore===null||hpBefore===undefined||!targetPtr||targetPtr.isNull())return null;
  const hpAfter=targetHp(targetPtr),key=targetKey(targetPtr),real=fp(mod.add(0x48));
  if(!key||hpAfter===null||!Number.isFinite(real)||real>0||
     Math.abs((hpBefore-hpAfter)+real)>Math.max(0.01,Math.abs(real)*1e-6)){
   if(diagnosticScope)diagnosticScope.settlementObservedHp={hp_before:hpBefore,hp_after:hpAfter,real_delta:real};
   return null;
  }
  // m_value is the incoming value before shield/block settlement (captured
  // frame 697: value 14, realDelta 0, HP unchanged, BlockDamage absorbed 14).
  // Python subtracts the verified absorption; an unverified frame sends none.
  const absorbed=shieldContextUnknown(frame,targetPtr,ownerScope)?null:shieldTotal(frame,targetPtr,ownerScope);
  return {target:key,real_delta:real,hp_before:hpBefore,hp_after:hpAfter,killed:hpAfter<=1e-6,
          target_type:mod.add(0x60).readS32(),damage_type:mod.add(0x68).readS32(),
          cancel_reason:mod.add(0x70).readS32(),shield_absorbed:absorbed};
 }catch(e){return null;}
}
function nonlethalEvidence(targetPtr){
 // A target that is still alive after this hit proves overkill=0, even if a
 // same-frame concurrent hit made HP-before/real-delta reconstruction fail.
 try{
  const hp=targetHp(targetPtr);
  if(hp===null||hp<=0)return null;
  const key=targetKey(targetPtr)||targetPtr.toString();
  return {target:key,hp_after:hp,killed:false};
 }catch(e){return null;}
}
function nonlethalSettlement(target, before, real, amount) {
 // The output callback can run after a nested modifier has killed the
 // target. Its signed delta still belongs to this exact modifier.
 if(!Number.isFinite(before)||!Number.isFinite(real)||!Number.isFinite(amount)
    ||real>=0||-real>amount+0.01||before+real<=0.01)return null;
 const key=targetKey(target);
 return key?{target:key,hp_after:before+real,killed:false}:null;
}
function damageTargetUid(target,verifiedFields=null){
 if(!enemyEntryConfig||!target||target.isNull())return null;
 if(verifiedFields!==null)return verifiedFields.targetUid||null;
 try{return target.add(0x18).readU32()||null;}catch(e){return null;}
}
function captureParentBeforeNestedSettlement(parent,child){
 try{
  const hit=parent.targetHit,commit=hit?.commit;
  if(!commit||commit.returned&&!sameMitigationTime(commit.returnWhen,child.when)||
     !targetSettlementIdentity(parent,hit,child.when))return null;
  const childType=child.mod.add(0x68).readS32();
  const ordinary=[1,2,3].includes(childType);
  if((!ordinary&&childType!==5)||
     child.mod.add(0x60).readS32()!==0||child.mod.add(0x70).readS32()!==0||
     damageTargetUid(child.target)!==hit.uid||!child.mod.add(0x10).readPointer().equals(hit.target)||
     parent.numericShieldUnknown||parent.unmatchedShield||parent.numericShield>0||
     shieldContextUnknown(child.when.frame,hit.target,child.when.settlementScope)||shieldTotal(child.when.frame,hit.target,child.when.settlementScope)!==0)return null;
  const {real,hp,amount}=captureInvocationRead(parent,()=>({real:fp(parent.mod.add(0x48)),hp:targetHp(hit.target),amount:fp(parent.mod.add(0x30))}));
  // Target-callback return and HP commit are independent: it may return before
  // HP changes or stay active after the native debit. Classify the held HP and
  // signed result here; final parent verification still requires its return.
  if(real===0&&hp>0&&hp===hit.hpBefore&&hp===child.hpBefore)
   return {child,ordinary,ordering:'children_before_parent',when:child.when,uid:hit.uid,
    real,hpBefore:hp,hpAfter:hp};
  if(!Number.isFinite(real)||!(real<0)||!Number.isFinite(hp)||hp<0||
     hp!==child.hpBefore||!Number.isFinite(hit.hpBefore)||
     Math.abs(hit.hpBefore-hp+real)>Math.max(0.01,Math.abs(real)*1e-6)||
     !Number.isFinite(amount)||amount+0.01<-real)return null;
  // This is the parent's signed native result at the child's entry, paired
  // with the target-side HP-before. Nominal damage never supplies its HP.
  return {child,ordinary,when:child.when,uid:hit.uid,real,hpBefore:hit.hpBefore,hpAfter:hp};
 }catch(e){return null;}
}
function rememberNestedOrdinarySettlement(child,when,evidence,event){
 rememberNestedChildSettlement(child,when,evidence);
 // The child supplies its own checked target callback and signed result.
 // Never recover either hit by subtracting nominal values or final HP totals.
 // A fully certified child kill is also a closed HP interval: its zero
 // endpoint cannot erase the parent's independently captured prior debit.
 if(event?.settlement_complete!==true||!child.targetSettlementEvidence||
    child.targetSettlementEvidence!==evidence||child.targetSettlementNested||
    evidence.shield_absorbed!==0||!(evidence.real_delta<0)||
    !(evidence.hp_before>evidence.hp_after)||!(evidence.hp_after>=0)||
    evidence.killed!==(evidence.hp_after===0)||
    event.amount!==-evidence.real_delta)return;
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes.length<2||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(parent=>
  parent.nestedTargetCheckpoint?.ordinary&&parent.nestedTargetCheckpoint.child===child);
 for(const parent of parents){
  const checkpoint=parent.nestedTargetCheckpoint;
  parent.nestedOrdinarySettlement=parents.length===1&&parent.nestedOrdinarySettlement===undefined&&
    checkpoint.hpAfter===evidence.hp_before&&sameMitigationTime(checkpoint.when,when)?
    {child,when,event,uid:checkpoint.uid,hpBefore:evidence.hp_before,
     hpAfter:evidence.hp_after,real:evidence.real_delta}:null;
 }
}
const NESTED_ELEMENTAL_CHAIN_LIMIT=16;
// Historical chain/wire names remain compatible. Each step carries its actual
// native damage type and references one independently verified child receipt.
function pendingSettlementDescendant(parent,invocation,pending){
 const raw=activeApplyScopes.get(invocation.tid),child=pending.child,
  scopes=activeModifiers.get(invocation.tid);
 if(!raw||!scopes||parent.tid!==invocation.tid||child.tid!==invocation.tid||
    raw[raw.length-1]!==invocation||!scopes.includes(child)||
    parent.nestedCrossThreadActivity||child.nestedCrossThreadActivity||invocation.nestedCrossThreadActivity||
    parent.nestedModifierConflict||child.nestedModifierConflict||invocation.nestedModifierConflict||
    child.mitigationModifierReused||child.settlementRecordEmitted||
    !child.target?.equals(invocation.target)||!sameMitigationTime(child.when,invocation.when))return false;
 const p=raw.indexOf(parent),c=raw.indexOf(child),i=raw.indexOf(invocation),domain=invocation.settlementDomainEntry;
 return p>=0&&p<c&&c<i&&i===raw.length-1&&domain?.kind==='potential'&&
  domain.uid===parent.nestedElementalChain.checkpoint.uid&&domain.klass?.equals(pending.targetClass)&&
  domain.id===pending.targetId;
}
function nestedStepEnd(step){return step.tree?.nodes.at(-1)?.step.hpAfter??step.hpAfter;}
function nestedStepNodes(step){
 return [{step,parent:null},...(step.tree?.nodes??[]).map(node=>({step:node.step,parent:node.parent??step.settlement}))];
}
function checkedNestedNodes(steps,uid,target,when){
 const nodes=steps.flatMap(nestedStepNodes),records=new Set();
 if(!nodes.length||nodes.length>NESTED_ELEMENTAL_CHAIN_LIMIT)return null;
 let hp=nodes[0].step.hpBefore;
 for(const node of nodes){const step=node.step,record=step.settlement;
  if(!matchesNestedSettlementRecords(step,uid,target,when)||records.has(record)||
     step.hpBefore!==hp||!Object.isFrozen(record)||
     node.parent&&(!records.has(node.parent)||record.sequence>=node.parent.sequence))return null;
  records.add(record);hp=step.hpAfter;
 }
 return nodes;
}
function matchesClosedNestedTree(child,tree,uid,target,when){
 if(!tree||tree!==child.nestedElementalChain?.closed||tree.ordering!=='parent_before_children'||
    !child.settlementRecordEmitted||!child.settlementRecord||
    tree.proof!==JSON.stringify(child.settlementRecord.proof?.nested_elemental_chain??
      child.settlementRecord.proof?.nested_settlement))return false;
 const nodes=checkedNestedNodes(child.nestedElementalChain.steps,uid,target,when);
 return !!nodes&&nodes.length===tree.nodes.length&&nodes.every((node,index)=>
  node.step===tree.nodes[index].step&&node.parent===tree.nodes[index].parent&&
  node.step.settlement.sequence<child.settlementRecord.sequence);
}
function noteNestedSettlementFailure(scope,stage,reason,childType,childTargetType){
 const commit=scope.targetHit?.commit;
 scope.nestedSettlementFailure??={stage,reason,verified_children:scope.nestedElementalChain?.steps.length??0,
  parent_target_stage:commit?(commit.returned?'returned':'in_progress'):'unavailable',
  ...(Number.isInteger(childType)?{child_type:childType}:{}),
  ...(Number.isInteger(childTargetType)?{child_target_type:childTargetType}:{})};
}
function matchesOpeningAutoChessScope(scope,when){
 const stamp=when.native_autochess_scope;
 return scope.nativeScopeKey===undefined?stamp===undefined:
  !!scope.nativeScopeKey&&stamp?.status==='available'&&stamp.scope_key===scope.nativeScopeKey;
}
function captureNestedSettlementStep(parent,child,checkpoint,hpBefore,previousReal=checkpoint.real){
 try{
  const commit=parent.targetHit.commit,type=child.mod.add(0x68).readS32();
  const real=captureInvocationRead(parent,()=>fp(parent.mod.add(0x48))),currentHp=targetHp(child.target);
  const progressed=real!==previousReal||currentHp!==hpBefore;
  if(progressed&&(!Number.isFinite(real)||real>previousReal||
     !(hpBefore>=currentHp&&currentHp>0)||
     Math.abs(hpBefore-currentHp+real-previousReal)>Math.max(0.01,Math.abs(real-previousReal)*1e-6)))return null;
  if(![1,2,3,5].includes(type))return null;
  if(parent.nestedCrossThreadActivity||child.nestedCrossThreadActivity||
     parent.nestedModifierConflict||child.nestedModifierConflict||
     !(currentHp>=0)||child.hpBefore!==currentHp||
     !sameMitigationTime(checkpoint.when,child.when)||
     !targetSettlementIdentity(parent,parent.targetHit,child.when)||
     child.mod.add(0x60).readS32()!==0||child.mod.add(0x70).readS32()!==0||
     damageTargetUid(child.target)!==checkpoint.uid||!child.mod.add(0x10).readPointer().equals(child.target)||
     parent.numericShieldUnknown||parent.unmatchedShield||parent.numericShield>0||
     shieldContextUnknown(child.when.frame,child.target,child.when.settlementScope)||shieldTotal(child.when.frame,child.target,child.when.settlementScope)!==0)return null;
  const opening=stampEventScope({...child.when});
  if(!matchesOpeningAutoChessScope(parent,opening))return null;
  const targetId=commit.targetKey,targetClass=commit.targetClass;
  const parentInterval=Object.freeze({hp_before:hpBefore,hp_after:currentHp,
   real_delta_before:previousReal,real_delta_after:real});
  hpBefore=currentHp;
  const source=child.mod.readPointer();
  if(source.isNull())return type===5?{child,source,cid:null,type,hpBefore,opening,targetId,targetClass,parentInterval}:null;
  const cid=entityId(source),uid=sourceCharacterUid(source,cid),instance=source.add(0x18).readU32();
  if(!own(cid)||!uid||!instance)return null;
  return {child,source,cid,uid,instance,type,klass:source.readPointer(),data:source.add(characterDataOffset).readPointer(),
   hpBefore,opening,targetId,targetClass,parentInterval};
 }catch(e){return null;}
}
function matchesNestedSettlementRecords(step,uid,target,when){
 const {child,cid,settlement,hpBefore,hpAfter,real}=step,killed=hpAfter===0;
 return child.settlementRecordEmitted&&settlement===child.settlementRecord&&
  settlement?.kind==='damage_settlement'&&settlement.source===cid&&settlement.source_character_uid===step.uid&&
  settlement.damage_type===step.type&&settlement.settlement_complete===true&&settlement.shield_absorbed===0&&
  settlement.killed===killed&&settlement.amount===-real&&settlement.target_uid===String(uid)&&
  settlement.target===step.targetId&&settlement.target_instance===target.toString()&&
  settlement.frame===when.frame&&settlement.game_time===when.game_time&&
  settlement.hp_before===hpBefore&&settlement.hp_after===hpAfter&&settlement.real_delta===real&&
  settlement.cancel_reason===0&&Number.isSafeInteger(settlement.sequence)&&
  sameNativeEventScope(settlement,when);
}
function closeNestedSettlementStep(step,uid,when,evidence,noConsumption=false){
 const {child,source,cid,hpBefore}=step,target=child.target;
 try{
  const tree=child.targetSettlementNested?child.nestedElementalChain?.closed:null;
  if(child.sourceReadFailed||child.targetSettlementNested&&
     (noConsumption||!matchesClosedNestedTree(child,tree,uid,target,when))||child.mitigationModifierReused||
     child.nestedCrossThreadActivity||child.nestedModifierConflict||
     !sameMitigationTime(child.when,when)||!sameNativeEventScope(step.opening,when)||
     (step.type===5?child.elementalTargetUid:child.settlementTargetUid)!==uid||
     !child.nativeModifierSource?.equals(source)||!child.mod.readPointer().equals(source)||
     child.source!==cid||child.sourceCharacterUid!==step.uid||
     (cid===null?!child.nativeSourceNull:source.add(0x18).readU32()!==step.instance||
      !source.readPointer().equals(step.klass)||!source.add(characterDataOffset).readPointer().equals(step.data)||
      entityId(source)!==cid||sourceCharacterUid(source,cid)!==step.uid)||
     damageModifier(child.tid,child.mod)!==child||damageTargetUid(target)!==uid||
     targetKey(target)!==step.targetId||!target.readPointer().equals(step.targetClass)||
     !target.equals(child.mod.add(0x10).readPointer())||child.mod.add(0x60).readS32()!==0||
     child.mod.add(0x68).readS32()!==step.type||child.mod.add(0x70).readS32()!==0||
     evidence?.cancel_reason!==0||evidence.shield_absorbed!==0||evidence.hp_before!==hpBefore||
     noConsumption&&(child.numericShieldUnknown||child.unmatchedShield||child.unclockedShield||child.numericShield>0)||
     !(noConsumption?child.settlementNoConsumption&&evidence.real_delta===0&&evidence.hp_after===hpBefore:
       evidence.real_delta<0&&evidence.hp_after>=0&&hpBefore>evidence.hp_after)||
     evidence.killed!==(evidence.hp_after===0)||targetHp(target)!==(tree?tree.nodes.at(-1).step.hpAfter:evidence.hp_after)||
     Math.abs(hpBefore-evidence.hp_after+evidence.real_delta)>Math.max(0.01,Math.abs(evidence.real_delta)*1e-6)||
     fp(child.mod.add(0x48))!==evidence.real_delta||
     shieldContextUnknown(when.frame,target,when.settlementScope)||shieldTotal(when.frame,target,when.settlementScope)!==0)return null;
  const closed=Object.freeze({...step,settlement:child.settlementRecord,hpAfter:evidence.hp_after,real:evidence.real_delta,
   ...(tree?{tree}:{})});
  return noConsumption||matchesNestedSettlementRecords(closed,uid,target,when)?closed:null;
 }catch(e){return null;}
}
function rememberNestedChildSettlement(child,when,evidence){
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes.length<2||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(parent=>parent.nestedElementalChain?.pending?.child===child);
 for(const parent of parents){
  const chain=parent.nestedElementalChain;
  const closed=parents.length===1?closeNestedSettlementStep(chain.pending,chain.checkpoint.uid,when,evidence):null;
  if(!closed){
   noteNestedSettlementFailure(parent,'child_close','unverified_child_return',chain.pending?.type,child.settlementDomainEntry?.targetType);
   parent.nestedElementalChain=null;continue;
  }
  if(chain.steps.reduce((n,step)=>n+nestedStepNodes(step).length,0)+nestedStepNodes(closed).length>NESTED_ELEMENTAL_CHAIN_LIMIT){
   noteNestedSettlementFailure(parent,'child_close','chain_limit',closed.type,child.settlementDomainEntry?.targetType);
   parent.nestedElementalChain=null;continue;
  }
  chain.steps.push(closed);chain.pending=null;
 }
}
function rememberNestedNoConsumption(child,when,evidence){
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes.length<2||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(parent=>parent.nestedElementalChain?.pending?.child===child);
 if(parents.length!==1)return;
 const parent=parents[0],chain=parent.nestedElementalChain;
 if(!closeNestedSettlementStep(chain.pending,chain.checkpoint.uid,when,evidence,true))return;
 // The existing zero-consumption verifier emits no hit. It supplies no new
 // HP interval or sequence, but closes this exact child's interference.
 chain.pending=null;
 if(!chain.steps.length){
  parent.nestedElementalChain=null;parent.nestedTargetCheckpoint=null;
  parent.targetSettlementNested=false;
 }
}
function checkedInterleavedHp(scope,evidence){
 return evidence===scope.targetSettlementEvidence&&evidence?.interleaved_parent===true&&
  scope.nestedElementalChainProof?.ordering==='interleaved_parent';
}
function verifiedInterleavedParent(scope,target,when,amount,parentReal,finalHp,chain){
 const checkpoint=chain.checkpoint,steps=chain.steps;
 if(scope.settlementAnchor?.entryReal!==0||!steps.length||chain.pending||
    scope.unclockedShield||scope.nestedCrossThreadActivity||scope.nestedModifierConflict||
    !matchesOpeningAutoChessScope(scope,when)||steps.some(step=>step.tree)||
    !Number.isFinite(parentReal)||!(parentReal<0)||amount+0.01<-parentReal)return null;
 const intervals=[];let hp=checkpoint.hpBefore,real=0,sequence=0;
 const append=(segment,terminal=false)=>{
  if(!segment||segment.hp_before!==hp||segment.real_delta_before!==real||
     ![segment.hp_after,segment.real_delta_after].every(Number.isFinite)||
     segment.hp_after<0||segment.hp_after>hp)return false;
  const debit=real-segment.real_delta_after;
  // A zero endpoint is valid only when the parent's own last interval killed.
  if(debit<0||segment.hp_after===0&&(!terminal||!(hp>0&&debit>0))||
     Math.abs(hp-segment.hp_after-debit)>Math.max(0.01,debit*1e-6))return false;
  intervals.push(segment);hp=segment.hp_after;real=segment.real_delta_after;return true;
 };
 for(let index=0;index<steps.length;index++){
  const step=steps[index],segment=index?step.parentInterval:
   {hp_before:checkpoint.hpBefore,hp_after:checkpoint.hpAfter,real_delta_before:0,real_delta_after:checkpoint.real};
  if(!append(segment)||step.hpBefore!==hp||step.settlement.sequence<=sequence||
     !matchesNestedSettlementRecords(step,checkpoint.uid,target,when)||!(step.hpAfter>0))return null;
  hp=step.hpAfter;sequence=step.settlement.sequence;
 }
 if(!append({hp_before:hp,hp_after:finalHp,real_delta_before:real,real_delta_after:parentReal},true)||
    !intervals.slice(1).some(segment=>segment.real_delta_after<segment.real_delta_before)){
  noteNestedSettlementFailure(scope,'parent_close','unverified_interleaved_parent_interval',steps.at(-1).type);
  return null;
 }
 scope.nestedElementalChainProof={version:2,ordering:'interleaved_parent',target_uid:String(checkpoint.uid),
  parent_real_entry:scope.settlementAnchor.entryReal,
  parent_real_delta:parentReal,parent_hp_before:checkpoint.hpBefore,parent_hp_after:finalHp,
  parent_intervals:intervals,children:steps.map(step=>({source:step.cid,source_character_uid:step.uid,
   settlement_sequence:step.settlement.sequence,hp_before:step.hpBefore,hp_after:step.hpAfter,real_delta:step.real}))};
 // These are the actual outer endpoints, including independently referenced
 // child intervals. Never synthesize a contiguous parent-only HP endpoint.
 return {target:scope.targetHit.commit.targetKey,real_delta:parentReal,hp_before:checkpoint.hpBefore,
  hp_after:finalHp,killed:finalHp===0,target_type:0,damage_type:scope.targetHit.commit.type,
  cancel_reason:0,shield_absorbed:0,interleaved_parent:true};
}
function verifiedParentBeforeNestedSettlement(scope,target,when,amount,type){
 try{
  const chain=scope.nestedElementalChain,checkpoint=chain?.checkpoint??scope.nestedTargetCheckpoint,hit=scope.targetHit;
  const childrenFirst=checkpoint?.ordering==='children_before_parent';
  const parentReal=fp(scope.mod.add(0x48));
  if(!checkpoint||!sameMitigationTime(checkpoint.when,when)||
     !hit?.commit?.returned||hit.commit.type!==type||!sameMitigationTime(hit.commit.returnWhen,when)||
     !target?.equals(hit.target)||!targetSettlementIdentity(scope,hit,when)||
     (!Number.isFinite(parentReal)||parentReal>0)||
     fp(scope.mod.add(0x30))!==amount||
     !Number.isFinite(amount)||amount+0.01<-parentReal||
     scope.numericShieldUnknown||scope.unmatchedShield||scope.numericShield>0||
     shieldContextUnknown(when.frame,target,when.settlementScope)||shieldTotal(when.frame,target,when.settlementScope)!==0)return null;
  const finalHp=targetHp(target);
  const reject=()=>{
   scope.settlementObservedHp={hp_before:checkpoint.hpBefore,hp_after:finalHp,real_delta:parentReal};
   return null;
  };
  // A child may settle before the first parent debit. Only movement between
  // children makes that case interleaved; a final debit alone stays child-first.
  if(chain&&(chain.steps.some(step=>step.parentInterval&&step.parentInterval.real_delta_after!==checkpoint.real)||
     !childrenFirst&&parentReal!==checkpoint.real))
   return verifiedInterleavedParent(scope,target,when,amount,parentReal,finalHp,chain)??reject();
  let parentBefore=checkpoint.hpBefore,parentAfter=checkpoint.hpAfter,zeroAfterChildren=false;
  const proof={target_uid:String(checkpoint.uid),parent_real_delta:parentReal,
   parent_hp_before:checkpoint.hpBefore,parent_hp_after:checkpoint.hpAfter};
  if(checkpoint.ordinary&&chain?.steps.length===1&&!chain.pending&&!chain.steps[0].tree){
   const child=scope.nestedOrdinarySettlement;
   if(!child||child.child!==checkpoint.child||!child.child.settlementRecordEmitted||
      child.event!==child.child.settlementRecord||child.event.target_uid!==String(checkpoint.uid)||
      child.event.target_instance!==target.toString()||
      checkpoint.uid!==child.uid||child.hpBefore!==checkpoint.hpAfter||
      !sameMitigationTime(child.when,when))return reject();
   if(childrenFirst){
    if(scope.unclockedShield||child.child.unclockedShield||!matchesOpeningAutoChessScope(scope,when)||
       !sameNativeEventScope(child.event,when))return reject();
    if(parentReal===0){
     if(!(amount>0)||child.hpAfter!==0||finalHp!==0)return reject();
     zeroAfterChildren=true;
    }else if(finalHp===null||!(child.hpAfter>finalHp)||
             Math.abs(child.hpAfter-finalHp+parentReal)>Math.max(0.01,Math.abs(parentReal)*1e-6))return reject();
    parentBefore=proof.parent_hp_before=child.hpAfter;
    parentAfter=proof.parent_hp_after=finalHp;
    proof.parent_entry_hp_before=checkpoint.hpBefore;
    proof.ordering=zeroAfterChildren?'child_before_parent_zero':'child_before_parent';
   }else if(finalHp!==child.hpAfter)return reject();
   scope.nestedParentSettlementProof={...proof,child_hp_before:child.hpBefore,child_hp_after:child.hpAfter,
    child_real_delta:child.real};
  }else{
   if(!chain||chain.pending||!chain.steps.length||scope.nestedCrossThreadActivity||scope.nestedModifierConflict)return reject();
   let hp=checkpoint.hpAfter,sequence=0;
   for(const step of chain.steps){
    if(step.hpBefore!==hp||step.settlement.sequence<=sequence||
       !matchesNestedSettlementRecords(step,checkpoint.uid,target,when)||
       step.tree&&(childrenFirst||!matchesClosedNestedTree(step.child,step.tree,checkpoint.uid,target,when)))return reject();
    hp=nestedStepEnd(step);sequence=step.settlement.sequence;
   }
   if(childrenFirst){
    if(parentReal===0){
     // The same independent chain can exhaust the target before the parent
     // applies anything. Keep the observed nominal hit as full overkill.
     if(chain.steps.length<2||!(amount>0)||hp!==0||finalHp!==0)return reject();
     zeroAfterChildren=true;proof.parent_entry_hp_before=checkpoint.hpBefore;
    }else if(finalHp===null||!(hp>finalHp)||
             Math.abs(hp-finalHp+parentReal)>Math.max(0.01,Math.abs(parentReal)*1e-6))return reject();
    parentBefore=proof.parent_hp_before=hp;parentAfter=proof.parent_hp_after=finalHp;
   }else if(finalHp!==hp)return reject();
   const nodes=checkedNestedNodes(chain.steps,checkpoint.uid,target,when);
   if(!nodes)return reject();
   const nestedTree=chain.steps.some(step=>step.tree);
   if(chain.steps.length===1&&!childrenFirst&&!nestedTree){
    const [step]=chain.steps;
    scope.nestedParentSettlementProof={...proof,child_hp_before:step.hpBefore,
     child_hp_after:step.hpAfter,child_real_delta:step.real};
   }else{
    scope.nestedElementalChainProof={version:nestedTree?3:2,ordering:childrenFirst?'children_before_parent':'parent_before_children',
     ...proof,children:(nestedTree?nodes:chain.steps.map(step=>({step,parent:null}))).map(({step,parent})=>({
     source:step.cid,source_character_uid:step.uid,settlement_sequence:step.settlement.sequence,
     hp_before:step.hpBefore,hp_after:step.hpAfter,real_delta:step.real,
     ...(nestedTree?{parent_settlement_sequence:parent?.sequence??null}:{})}))};
   }
  }
  if(!childrenFirst&&chain){
   const nodes=checkedNestedNodes(chain.steps,checkpoint.uid,target,when);
   if(!nodes)return reject();
   chain.closed=Object.freeze({ordering:'parent_before_children',
    proof:JSON.stringify(scope.nestedElementalChainProof??scope.nestedParentSettlementProof),
    nodes:Object.freeze(nodes.map(node=>Object.freeze(node)))});
  }
  return {target:hit.commit.targetKey,real_delta:parentReal,
   hp_before:parentBefore,hp_after:parentAfter,killed:parentAfter===0,
   target_type:0,damage_type:type,cancel_reason:0,shield_absorbed:0,
   ...(zeroAfterChildren?{settled_after_nested_kill:true}:{})};
 }catch(e){return null;}
}
function rememberNestedElementalKill(child,when,evidence){
 const uid=child.elementalTargetUid;
 if(!uid||child.mitigationModifierReused||!evidence?.killed||evidence.cancel_reason!==0||
    evidence.shield_absorbed!==0||!(evidence.real_delta<0)||evidence.hp_after!==0||
    damageTargetUid(child.target)!==uid||!child.target.equals(child.mod.add(0x10).readPointer())||
    !child.nativeModifierSource?.equals(child.mod.readPointer()))return;
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(scope=>{
  const hit=scope.targetHit;
  return hit?.uid===uid&&hit.target.equals(child.target)&&scope.target?.equals(child.target)&&
         hit.hpBefore>=evidence.hp_before&&sameMitigationTime(scope.when,when);
 });
 for(const parent of parents){
  parent.nestedElementalKill=parents.length===1&&parent.nestedElementalKill===undefined?
    {uid,when,child,hpBefore:evidence.hp_before,hpAfter:evidence.hp_after,real:evidence.real_delta,
     settlementRecord:child.settlementRecord,observedAfterChild:targetHp(child.target)}:null;
 }
}
function damageSettledAfterNestedKill(scope,when,amount){
 const kill=scope.nestedElementalKill,hit=scope.targetHit;
 if(!kill||kill.hpBefore!==hit?.hpBefore||scope.targetHitAmbiguous||scope.outputAmbiguous||scope.mitigationModifierReused||
    !scope.nativeModifierSource||!(amount>0)||!sameMitigationTime(kill.when,when))return null;
 const target=hit.target,mod=scope.mod,child=kill.child,settlement=kill.settlementRecord;
 if(!child?.settlementRecordEmitted||!settlement||settlement!==child.settlementRecord||
    settlement.kind!=='damage_settlement'||settlement.settlement_complete!==true||settlement.damage_type!==5||
    settlement.target_uid!==String(kill.uid)||settlement.target_instance!==target.toString()||
    settlement.shield_absorbed!==0||settlement.amount!==-kill.real||settlement.killed!==true||
    settlement.real_delta!==kill.real||settlement.hp_before!==kill.hpBefore||settlement.hp_after!==kill.hpAfter||
    settlement.cancel_reason!==0||!Number.isSafeInteger(settlement.sequence)||
    !sameMitigationTime(child.when,when)||settlement.frame!==when.frame||settlement.game_time!==when.game_time||
    !sameNativeEventScope(settlement,when)||
    kill.hpAfter!==0||kill.observedAfterChild!==kill.hpAfter)return null;
 const parentAfter=targetHp(target),parentReal=fp(mod.add(0x48));
 if(damageTargetUid(target)!==kill.uid||!target.equals(mod.add(0x10).readPointer())||
    !scope.nativeModifierSource.equals(mod.readPointer())||
    mod.add(0x70).readS32()!==0||parentReal!==0||parentAfter!==0||fp(mod.add(0x30))!==amount||
    shieldContextUnknown(when.frame,target,when.settlementScope)||shieldTotal(when.frame,target,when.settlementScope)!==0)return null;
 // The outer modifier still has a settlement amount, but only the child's
 // HP changed. Do not attach the parent's pre-nesting target HP to this hit.
 scope.nestedParentSettlementProof={target_uid:String(kill.uid),ordering:'child_before_parent_zero',
  parent_entry_hp_before:hit.hpBefore,parent_real_delta:parentReal,
  parent_hp_before:kill.observedAfterChild,parent_hp_after:parentAfter,
  child_hp_before:kill.hpBefore,child_hp_after:kill.hpAfter,child_real_delta:kill.real};
 return {real_delta:0,hp_before:0,hp_after:0,killed:true,cancel_reason:0,shield_absorbed:0,
         settled_after_nested_kill:true};
}
function dynamic(p){
 const n=captureRead('blackboard.count',()=>p.add(0x18).readS32());
 if(n<0||n>128)throw new Error('bad blackboard');
 return captureRead('blackboard.entries',()=>{
  const a=p.add(0x10).readPointer().add(0x20);
  for(let i=0;i<n;i++)if(str(a.add(i*24).readPointer())==='dynamic')return a.add(i*24+8).readFloat();
  throw new Error('missing shield value');
 });
}
function fixedArg(p){return Number(BigInt.asIntN(64,BigInt(p.toString())))/4294967296;}
function own(id){return id!==null&&(id.startsWith('char_')||id.startsWith('token_'));}
function record(source,kind,amount,when,proof,evidence,sourceUid){
// @research-hp:boundary-1

 if(source!==null&&sourceUid!==undefined)evidence={...evidence,source_character_uid:sourceUid};
 const event=enqueueEvent(source,kind,amount,when,proof,evidence);
// @research-hp:record-birth-index

 return event;
}
function enqueueEvent(source,kind,amount,when,proof,evidence){
 if(stopped||fatal||queueRecoveryPending)return;
 if(!Number.isFinite(amount)||amount<0){
  const error=new Error('invalid amount');
  if(globalThis.arkdpsNativeAsyncCapture===true&&typeof __arkdpsClaimEventRecordFailure==='function')
   __arkdpsClaimEventRecordFailure(error,true);
  throw error;
 }
 const event={sequence:undefined,frame:when.frame,game_time:when.game_time,source,kind,amount,proof};
 if(evidence)Object.assign(event,evidence);
 // A delayed/coalesced record retains the scope observed with its own clock.
 // Reading the current scope here would move an old tail into the next round.
 if(Object.prototype.hasOwnProperty.call(when,'native_autochess_scope'))
  event.native_autochess_scope=when.native_autochess_scope&&typeof when.native_autochess_scope==='object'
   ?{...when.native_autochess_scope}:when.native_autochess_scope;
 if(omitNonCombatEvent(when)||omitUnrelatedAutoChessEvent(event)){
  // Callers still receive their assembled proof, so nested settlement and
  // quality bookkeeping run normally. No sequence was allocated or queued.
  delete event.sequence;return event;
 }
 if(queue.length>=EVENT_BUFFER_LIMIT){
  // A later read or mark must expose the gap even if the emitting hook only
  // degrades its own diagnostic quality on failure.
  reportEventCapacity('event buffer overflow: too many unacknowledged events');
  return;
 }
 if(sequence>=Number.MAX_SAFE_INTEGER){
  fatal='event sequence exhausted';
  return;
 }
 event.sequence=sequence+1;
 let retained;
 try{retained=eventStore.append(event);}catch(error){
  if(error instanceof ArkdpsEventCapacityError)reportEventCapacity(String(error.message||error));
  else reportEventRecordFailure(error,true);
  return;
 }
 sequence=retained.sequence;
 queueSettlementScopes.set(retained,when.settlementScope);
 return retained;
}
function reportEventCapacity(reason){
 if(typeof __nativeQueueRetentionExhausted==='function'&&__nativeQueueRetentionExhausted())queueRecoveryPending=true;
 else fatal=reason;
}
function reportEventRecordFailure(error,messageOnly=false){
 if(globalThis.arkdpsNativeAsyncCapture===true&&typeof __arkdpsClaimEventRecordFailure==='function'&&
    __arkdpsClaimEventRecordFailure(error))throw error;
 fatal=String(messageOnly?(error?.message||error):error);
}
function omitNonCombatEvent(when){
 // Preparation and cleanup do not have a combat statistics owner. Decide
 // before allocating a sequence, while still returning the assembled proof
 // to callers so nested writers and actor lifecycle cleanup finish normally.
 // A native inactive permission is private and bound to this captured point;
 // a missing/unknown scope is never evidence that an event is unrelated.
 if(typeof omitLiveAutoChessInactiveEvent==='function'&&omitLiveAutoChessInactiveEvent(when)===true)return true;
 if(typeof probeAdapter.omitInactiveEvent==='function'&&probeAdapter.omitInactiveEvent(when)===true)return true;
 const scope=when?.native_autochess_scope;
 return scope?.protocol_version===1&&scope.status==='available'&&scope.verified_same_frame===true&&
  typeof scope.scope_key==='string'&&scope.scope_key.length>0&&
  Number.isSafeInteger(scope.round)&&scope.round>=0&&
  [0,1,2,3,7,8,9,100,101,102,103,104].includes(scope.phase)&&
  ['all','local'].includes(scope.collection_mode)&&
  Number.isSafeInteger(when.frame)&&when.frame>=0&&scope.frame===when.frame&&
  Number.isFinite(when.game_time)&&when.game_time>=0&&scope.game_time===when.game_time;
}
function omitUnrelatedAutoChessEvent(event){
 if(event.native_autochess_scope?.collection_mode!=='local')return false;
 if(typeof probeAdapter.eventCollectionOwner!=='function')return false;
 // Shared enemy/elemental settlements and target-dependent healing/shields
 // remain authoritative facts even when the source belongs to another player.
 const skill=event.kind==='skill_start'||event.kind==='skill_end';
 const legacyDamage=(event.kind==='damage'||event.kind==='hp_damage')&&
  [1,2,3].includes(event.damage_type)&&event.target_type===0&&
  typeof event.target==='string'&&/^(enemy_|trap_)/.test(event.target);
 if(!skill&&!legacyDamage)return false;
 try{return probeAdapter.eventCollectionOwner(event)==='foreign';}
 catch(e){return false;}
}
// @research-hp:coalescer-state
// Baseline evidence describes only already observed, unacknowledged queue
// records. Platform adapters opt in through their envelope metadata; this
// helper performs no native reads, event replay, clock or cursor updates.
function discardedAutoChessSkills(fields,records,acknowledged,through){
 if(!fields||!Object.prototype.hasOwnProperty.call(fields,'native_autochess_context'))return {};
 const result={baseline_discarded_skill_events:[],baseline_discarded_skill_events_complete:true};
 if(!Array.isArray(records)||records.length>100000||!Number.isSafeInteger(acknowledged)||acknowledged<0||
    !Number.isSafeInteger(through)||through<acknowledged){result.baseline_discarded_skill_events_complete=false;return result;}
 // These are identities of already observed queue records, not native reads.
 function scopeKey(scope,frame,game_time){
  if(!scope||scope.protocol_version!==1||scope.status!=='available'||scope.verified_same_frame!==true||
     scope.frame!==frame||scope.game_time!==game_time||!Number.isSafeInteger(frame)||frame<0||
     !Number.isFinite(game_time)||game_time<0||![0,1,2,3,4,5,6,7,8,9,100,101,102,103,104].includes(scope.phase)||
     !Number.isSafeInteger(scope.round)||scope.round<0||typeof scope.scope_key!=='string')return null;
  const parts=scope.scope_key.split(':');
  if(parts.length!==7||parts[5]!=='autochess'||!/^(0|[1-9][0-9]{0,15})$/.test(parts[6])||
     !Number.isSafeInteger(Number(parts[6])))return null;
  for(const root of parts.slice(0,5)){
   if(!/^0x[0-9a-f]{1,16}$/.test(root))return null;
   const number=BigInt(root);if(number<0x10000n||number>0x7fffffffffffn||number%8n)return null;
   if('0x'+number.toString(16)!==root)return null;
  }
  // Epoch changes alone do not prove a foreign actor: the same roots and
  // phase/round may have discarded an earlier start during a clock reset.
  return JSON.stringify([parts.slice(0,5),scope.phase,scope.round]);
 }
 const current=fields.native_autochess_context;
 let currentKey=scopeKey(current,current?.frame,current?.game_time);
 if(currentKey!==null&&(fields.native_frame!==current.frame||typeof fields.native_fixed_time!=='string'||
    !/^[0-9]{1,20}$/.test(fields.native_fixed_time)||
    Number(BigInt(fields.native_fixed_time))/4294967296!==current.game_time))currentKey=null;
 const roots=fields.native_identity;
 if(currentKey!==null&&(!roots||['controller','native','logger','stats','level'].map(name=>roots[name]).join(':')+
    ':autochess:'!==current.scope_key.slice(0,current.scope_key.lastIndexOf(':')+1)))currentKey=null;
 const seen=new Set();let expected=acknowledged+1;
 for(const event of records){
  if(!event||!Number.isSafeInteger(event.sequence)){result.baseline_discarded_skill_events_complete=false;continue;}
  if(event.sequence<=acknowledged||event.sequence>through)continue;
  if(event.sequence!==expected)result.baseline_discarded_skill_events_complete=false;
  expected=Math.max(expected,event.sequence+1);
  if(event.kind!=='skill_start'||event.proof?.method==='BasicSkill.OnCastFinish')continue;
  const scope=event.native_autochess_scope,eventKey=scopeKey(scope,event.frame,event.game_time);
  if(currentKey!==null&&eventKey!==null&&currentKey!==eventKey)continue;
  const identity=scope&&typeof scope==='object'?
   [scope.protocol_version,scope.status,scope.verified_same_frame,scope.scope_key,scope.phase,scope.round]:null;
  const key=JSON.stringify([event.source,event.source_character_uid,identity]);
  if(seen.has(key))continue;
  if(result.baseline_discarded_skill_events.length>=512){result.baseline_discarded_skill_events_complete=false;break;}
  seen.add(key);
  const evidence={};
  for(const field of ['sequence','frame','game_time','source','source_character_uid','proof','native_autochess_scope']){
   if(Object.prototype.hasOwnProperty.call(event,field)&&event[field]!==undefined)
    evidence[field]=event[field]&&typeof event[field]==='object'?JSON.parse(JSON.stringify(event[field])):event[field];
  }
  result.baseline_discarded_skill_events.push(evidence);
 }
 if(expected<=through)result.baseline_discarded_skill_events_complete=false;
 return result;
}
function sameAutoChessRoundStartBinding(point,fields){
 if(!point||!fields||point.native_generation!==fields.native_generation||
    point.native_process_pid!==fields.native_process_pid||point.native_stage_id!==fields.native_stage_id||
    !['controller','native','logger','stats','level'].every(key=>point.native_identity[key]===fields.native_identity?.[key]))return false;
 return sameNativeEventScope({native_autochess_scope:point.native_autochess_context},
                            {native_autochess_scope:fields.native_autochess_context});
}
function autoChessRoundStartEnvelope(fields,records,acknowledged,through){
 // PREPARE can run a whole clock of its own before the next combat reset.
 // Offer only a closing fence for the preceding, still unacknowledged tail.
 // This is never a combat zero or permission to discard a baseline.
 const prepare=autoChessUnclaimedZero?.prepare,context=fields?.native_autochess_context;
 if(prepare&&acknowledged<prepare.sequence&&through===prepare.sequence&&
    fields.native_generation===prepare.native_generation&&fields.native_process_pid===prepare.native_process_pid&&
    fields.native_stage_id===prepare.native_stage_id&&
    Object.keys(prepare.native_identity).every(key=>prepare.native_identity[key]===fields.native_identity?.[key])&&
    context?.status==='available'&&context.verified_same_frame===true&&context.phase===3&&
    context.round===prepare.round&&context.scope_key===prepare.scope_key&&
    context.collection_mode===prepare.collection_mode&&context.match_key===prepare.match_key)
  return {autochess_prepare_reset:prepare};
 const point=autoChessRoundStart;
 if(!sameAutoChessRoundStartBinding(point,fields))return {};
 // An already released origin prefix cannot be rebuilt after a host rebind.
 // Keep the historical source point internally, without offering a bootstrap.
 if(acknowledged>point.sequence)return {autochess_round_start_unavailable:'prefix_already_acknowledged'};
 const result={autochess_round_start:point,autochess_round_start_events:[],autochess_round_start_events_complete:false};
 const count=through-point.sequence,offset=point.sequence-acknowledged;
 // Validate the retained prefix before offering it, including its paged form.
 // Only a single transport-sized prefix needs a copy for the baseline reply.
 if(count<0||count>EVENT_BUFFER_LIMIT||offset+count>records.length)return result;
 const start={native_autochess_scope:point.native_autochess_context};
 const current=fields.native_autochess_context;
 let previousFrame=0,previousTime=0;
 for(let index=0;index<count;index++){
  const event=records[offset+index],scope=event?.native_autochess_scope;
  if(event?.sequence!==point.sequence+index+1)return result;
  if(!sameNativeEventScope(start,event)||scope.frame!==event.frame||scope.game_time!==event.game_time||
     !Number.isSafeInteger(event.frame)||event.frame<previousFrame||event.frame>current.frame||
     !Number.isFinite(event.game_time)||event.game_time<previousTime||event.game_time>current.game_time||
     event.frame===previousFrame&&event.game_time!==previousTime||
     event.frame===current.frame&&event.game_time!==current.game_time)
   return {autochess_round_start_unavailable:'invalid_prefix_scope_or_clock'};
  previousFrame=event.frame;previousTime=event.game_time;
 }
 if(count>AUTOCHESS_ROUND_START_EVENT_LIMIT)return result;
 result.autochess_round_start_events=records.slice(offset,offset+count);
 result.autochess_round_start_events_complete=true;
 return result;
}
function sameNativeEventScope(left,right){
 const a=left.native_autochess_scope,b=right.native_autochess_scope;
 if(a===undefined&&b===undefined)return true;
 return !!a&&!!b&&a.protocol_version===1&&b.protocol_version===1
  &&a.status==='available'&&b.status==='available'
  &&a.verified_same_frame===true&&b.verified_same_frame===true
  &&typeof a.scope_key==='string'&&a.scope_key.length>0&&a.scope_key===b.scope_key
  &&a.phase===b.phase&&a.round===b.round&&a.collection_mode===b.collection_mode;
}
// @research-hp:record-implementation
function recordEnemyHp(write,when,method,hp,maxHp){
 const {evidence,hpBefore}=write;
 if(maxHp!==null)evidence.enemy_max_hp=maxHp;
 evidence.hp_before=hpBefore;
 evidence.hp_after=hp;
 const observed=record(null,'enemy_hp',0,when,{method},evidence);
 return !!observed;
}
function recordHpContext(context,flush=true,preferredSequence=null){
 const trace=context?.shield_total_trace,draft=trace&&atomicShieldTraceDrafts.has(trace);
 const rejectTrace=admission=>{if(draft)atomicShieldTraceNotAdmitted(trace,context,admission);};
 if(stopped||fatal){rejectTrace('stopped');return false;}
 if(hpContext.length>=HP_CONTEXT_BUFFER_LIMIT){
  hpContextDropped++;
  rejectTrace('count_budget');return false;
 }
// @research-hp:boundary-2

 // Diagnostics do not advance the authoritative sequence. Attach late
 // diagnostics to the next event so repeating a read returns the same slice.
 const published=typeof __arkdpsPublicationJournal==='object'&&Number.isSafeInteger(__arkdpsPublicationJournal.publishedThrough)?__arkdpsPublicationJournal.publishedThrough:0;
 const immutable=Math.max(eventStore.readThrough,published),delivery=Number.isSafeInteger(preferredSequence)&&
  preferredSequence===sequence&&preferredSequence>immutable?preferredSequence:Math.max(sequence,immutable+1);
 const value=context;
 try{
  eventStore.appendContext(delivery,value);
  if(draft&&value===context)atomicShieldTraceAdmitted(trace);
  return true;
 }catch(error){
  hpContextDropped++;rejectTrace('byte_budget');
  if(draft&&value===context){
   const bare={...context};delete bare.shield_total_trace;
   try{eventStore.appendContext(delivery,bare);return true;}catch(_){/* Same bounded journal; no second queue. */}
  }
  return false;
 }
}
function readEvents(after,through){
 const valid=Number.isSafeInteger(after)&&Number.isSafeInteger(through)&&
  eventStore.retainedFloor<=after&&after<=through&&through<=sequence;
 const error=fatal||(valid?null:'event read range is unavailable');
 const prepared=error||stopped?null:probeAdapter.prepareEventEnvelope?.();
 const envelope=probeAdapter.readEnvelope(prepared);
 const result={events:[],hp_context:[],hp_context_dropped:hpContextDropped,error,stopped,
  ...(probeAdapter.terminalReadVersion===1?{terminal_read_version:1}:{}),
  ...eventQuality(),terminal_boundary_diagnostics:{...terminalDiagnostics},...envelope.fields};
 if(traceNestedParent){
  result.nested_parent_trace_count=nestedParentTraceCount;
  result.nested_parent_trace_dropped=nestedParentTraceDropped;
 }
 if(!envelope.ready)return result;
 if(error||stopped)return result;
 result.events=queue.slice(after-eventStore.retainedFloor,through-eventStore.retainedFloor);
 if(after===through&&typeof probeAdapter.baselineEnvelope==='function'){
  try{
   Object.assign(result,probeAdapter.baselineEnvelope(envelope.fields,queue,eventStore.retainedFloor,through),
                 autoChessRoundStartEnvelope(envelope.fields,queue,eventStore.retainedFloor,through));
  }catch(e){
   result.baseline_discarded_skill_events=[];
   result.baseline_discarded_skill_events_complete=false;
   result.baseline_discarded_skill_events_error=String(e);
  }
 }
 result.hp_context=hpContext.filter(item=>after<item.eventSequence&&item.eventSequence<=through)
  .map(item=>item.context);
 eventStore.served(through);
 return result;
}
function ackEvents(through){
 if(fatal)return {acknowledged:eventStore.acknowledged,error:fatal};
 return eventStore.ack(through);
}
function readTerminalEvents(after,through,advanceReadWatermark=true){
 // The ordinary read requires a live native binding. Only this explicit API
 // may drain the retained queue after a real OnDestroy has removed it.
 const fence={sequence,epoch,active,active_hooks:[...activeHooks.keys()]};
 const result={events:[],hp_context:[],hp_context_dropped:hpContextDropped,
  error:fatal,stopped,...eventQuality(),...fence,after,through,terminal_only:true,
  terminal_read_version:probeAdapter.terminalReadVersion??null,
  terminal_boundary_diagnostics:{...terminalDiagnostics},retry:true};
 const reject=reason=>({...result,terminal_read_rejection:reason});
 if(probeAdapter.terminalReadVersion!==1)return reject('unsupported');
 const boundary=currentTerminalBoundary();
 if(!boundary)return reject('terminal_boundary_unavailable');
 if(!probeHooksReady||fatal||stopped||active||activeHooks.size)return reject('producer_not_quiet');
 if(!Number.isSafeInteger(after)||!Number.isSafeInteger(through)||eventStore.retainedFloor>after
    ||after<0||after>through||through!==boundary.sequence||through!==sequence)
  return reject('terminal_read_range_unavailable');
 const invalidate=reason=>{if(terminalBoundary===boundary)terminalBoundary=null;
  countTerminalDiagnostic('invalidated');terminalDiagnostics.last_rejection=reason;return reject(reason);};
 try{if(!probeAdapter.validateTerminalBinding(boundary))return invalidate('terminal_binding_changed');}
 catch(e){return invalidate('terminal_binding_unreadable');}
 // No synthesized prefix or old acknowledged record can fill a lost tail.
 const records=queue.slice(after-eventStore.retainedFloor,through-eventStore.retainedFloor);
 if(records.length!==through-after||records.some((record,index)=>record.sequence!==after+index+1
    ||queueSettlementScopes.get(record)!==boundary.damage_settlement_scope
    ||!Number.isSafeInteger(record.frame)||record.frame>boundary.frame
    ||!Number.isFinite(record.game_time)||record.game_time>boundary.game_time))
  return reject('terminal_queue_incomplete');
 if(currentTerminalBoundary(boundary)!==boundary||sequence!==fence.sequence||epoch!==fence.epoch
    ||active||activeHooks.size)return reject('terminal_fence_changed');
 Object.assign(result,{events:records,
  hp_context:hpContext.filter(item=>after<item.eventSequence&&item.eventSequence<=through)
  .map(item=>item.context),retry:false,frame:boundary.frame,game_time:boundary.game_time,
  terminal_boundary:boundary});
 for(const key of Object.keys(boundary))if(key.startsWith('native_'))result[key]=boundary[key];
 if(advanceReadWatermark)eventStore.served(through);
 return result;
}
function refreshEnemyEntryFrame(frame) {
 if(enemyEntryFrame!==null&&frame<enemyEntryFrame){
// @research-hp:boundary-3

  awaitingEnemyTile.clear();enemyBirthProofs.clear();
  enemyEntryUnknown=false;
  enemyHealthPhases.clear();
  pendingEnemyRebirth.clear();
  enemyPhaseUnknown=false;
  enemyHpWrites.clear();
  enemyStateUnknown=false;
  bossDamageUnknown=false;
 }
 enemyEntryFrame=frame;
}
function isEnemy(object,klass=object.readPointer()) {
 if(klass.equals(enemyEntryConfig.enemy))return true;
 const key=klass.toString();
 if(!enemyClassCache.has(key))enemyClassCache.set(key,enemyEntryConfig.assignable(enemyEntryConfig.enemy,klass));
 return enemyClassCache.get(key);
}
function stageTrapId(object,id=targetKey(object),io=null) {
 return id?.startsWith('trap_')&&enemyEntryConfig.assignable(enemyEntryConfig.bObject,io?ptr(io.trapClass(object).toString()):object.readPointer())?id:null;
}
function recordEnemyFinish(when,label,evidence,atomicWriter){
 const scope=when.native_autochess_scope;
 if(nativeAutoStage?.enabled&&!(scope?.status==='available'&&scope.verified_same_frame===true&&
    scope.frame===when.frame&&scope.game_time===when.game_time)&&!omitNonCombatEvent(when))
  enemyStateUnknown=true;
 const event=record(null,'enemy_finish',0,when,{method:label},evidence);
 if(atomicWriter&&Number.isSafeInteger(event?.sequence)&&sameNativeEventScope(when,event)){
  atomicWriter.atomicFinishWhen=when;
  if(atomicHitEvidence){
   const tx=atomicWriter.atomicTx,owner=tx?.frames.get(atomicWriter.atomicOwnerId);
   const ledger=atomicFindTarget(tx,atomicWriter.key),transfer=atomicWriter.atomicTransfer;
   if(ledger&&owner&&transfer?.[1]==='finish'&&tx.transfers[owner.lastDebit]===transfer){
    transfer[4]=event.sequence;
    atomicWriter.atomicFinishSequence=event.sequence;
    ledger.retirement={owner:owner.frameId,index:owner.lastDebit,method:label,
     uid:atomicWriter.uid,cid:evidence.target,when,sequence:event.sequence};
   }else if(ledger)ledger.hpDiscontinuity??='finish_missing_owner';
  }else if(label==='Enemy.OnFinish'){
   atomicWriter.atomicFinishSequence=event.sequence;
   const owner=atomicWriter.atomicTx?.frames.get(atomicWriter.atomicOwnerId);
   if(atomicHpMain&&owner)owner.componentFinish={uid:atomicWriter.uid,cid:evidence.target,when,
    finishSequence:event.sequence,hpBefore:atomicWriter.hpBefore};
   if(!atomicHitEvidence&&owner?.targetIntervalOpening)
    owner.targetIntervalFinish={uid:atomicWriter.uid,cid:evidence.target,when,finishSequence:event.sequence};
  }
 }else if(atomicHitEvidence&&atomicWriter){
  const ledger=atomicFindTarget(atomicWriter.atomicTx,atomicWriter.key);
  if(ledger)ledger.hpDiscontinuity??='finish_missing_event';
 }
 return event;
}
function beginEnemyHook(label) {
 epoch++;active++;activeHooks.set(label,(activeHooks.get(label)||0)+1);
}
function endEnemyHook(label) {
 active--;
 const left=activeHooks.get(label)-1;
 if(left)activeHooks.set(label,left);else activeHooks.delete(label);
}
function enemyIdentity(enemy,uid) {
 if(!uid)throw new Error('missing enemy instance UID');
 return {target:entityId(enemy),target_instance:String(uid)};
}
function enemyDamageIdentity(target,confirmedUid) {
 const key=targetKey(target);
 if(!key)throw new Error('missing settled target');
 // Some targetable stage objects enter the HP pool, others do not. Keep
 // the UID for both and let the host match the exact admitted instance.
 if(!key.startsWith('enemy_')&&!key.startsWith('trap_'))return null;
 if(!enemyEntryConfig.assignable(enemyEntryConfig.bObject,target.readPointer()))
  throw new Error('settled target is not a battle object');
 const uid=confirmedUid??target.add(0x18).readU32();
 if(!uid)throw new Error('missing settled target UID');
 return {target:key,target_uid:String(uid),target_instance:target.toString()};
}
function knownNonEnemyTarget(target){
 const key=targetKey(target);
 return key&&!key.startsWith('enemy_')&&!key.startsWith('trap_');
}
function damageSettlement(scope,target,real,when,{nominal,shield,complete=false,reduction,identity,type,nested=false,unverified=false,killed,evidenceMethod,hpEvidence,nativeModifierAmount,targetCheckpoint,outputCheckpoint,atomicOwner=null}={}) {
 if(!enemyDamageReady||scope.source&&!own(scope.source))return;
 const emitted=atomicHpMain&&scope.settlementRecordEmitted?scope.settlementRecord:null;
 if(emitted&&!emitted.proof?.atomic_hp_pending){
  // A failed earlier lease still published one immutable raw observation.
  // Reusing that emitter cannot add a second hit or retrofit its marker.
  markDamageSettlementUnknown(when,'atomic HP original was already emitted without a binding');
  return emitted;
 }
 const qualification=settlementScopeQualification(scope,when,target);
 if(qualification==='outside')return;
 if(qualification==='unknown'){noteSettlementProofGap(scope,when,'unverified enemy settlement domain');return;}
 try{
  const damageType=type??scope.mod.add(0x68).readS32();
  if(![1,2,3,5].includes(damageType))return;
  if(scope.sourceReadFailed)throw new Error('missing settled source identity');
  if(!scope.source&&!(damageType===5&&scope.nativeSourceNull))return;
  if(!Number.isFinite(real)||real>0)throw new Error('invalid settled HP delta');
  if(real===0&&!(shield>0)&&!nested&&!unverified)return;
  const actualTarget=identity??enemyDamageIdentity(target);
  if(!actualTarget)return;
  const evidence={...actualTarget,damage_type:damageType,shield_absorbed:shield??null,
                  settlement_complete:complete};
  if(!complete)captureSettlementFailureSample(scope,when,
   scope.settlementFailureReason??'incomplete HP or shield settlement proof',evidence);
  if(Number.isFinite(nominal)&&nominal+0.01>=-real+(shield??0))
   evidence.nominal_amount=nominal;
  if(nested)evidence.settled_after_nested_kill=true;
  if(typeof killed==='boolean')evidence.killed=killed;
  // Only the same-hit checked HP closure may enter this certificate. These
  // endpoints replace the legacy burst record as the nested chain witness.
  if(hpEvidence){
   if(hpEvidence.real_delta!==real||hpEvidence.cancel_reason!==0||
      !Number.isFinite(hpEvidence.hp_before)||!Number.isFinite(hpEvidence.hp_after)||
      hpEvidence.hp_before<0||hpEvidence.hp_after<0||
      Math.abs(hpEvidence.hp_before-hpEvidence.hp_after+real)>Math.max(0.01,Math.abs(real)*1e-6)&&
       !checkedInterleavedHp(scope,hpEvidence))
    throw new Error('invalid checked settlement HP checkpoint');
   Object.assign(evidence,{hp_before:hpEvidence.hp_before,hp_after:hpEvidence.hp_after,
    real_delta:real,cancel_reason:0,target_type:0});
  }
  const proof={method:scope.name,settlement_wire_version:2};if(evidenceMethod)proof.evidence_method=evidenceMethod;
  const atomicPending=atomicOwner&&atomicOwner!==scope?
   atomicOutputPendingFrame(atomicOwner,scope,target,actualTarget,damageType,when):atomicHpPendingFrame(scope);
  if(atomicPending?.frame.atomicHpEvent){fatal='atomic HP frame emitted multiple original hits';return;}
  if(atomicPending)proof.atomic_hp_pending={version:1,root_frame_id:atomicPending.tx.frames.values().next().value.frameId,
   frame_id:atomicPending.frame.frameId};
  if(hpEvidence)Object.assign(proof,{type:damageType,target:0});
  if(Number.isFinite(nativeModifierAmount)&&nativeModifierAmount>=0)
   proof.native_modifier_observation={version:1,method:'Entity.ApplyModifier',amount:nativeModifierAmount};
  if(targetCheckpoint)proof.target_callback_checkpoint=targetCheckpoint;
  if(outputCheckpoint)proof.output_callback_checkpoint=outputCheckpoint;
  if(hpEvidence?.target_max_hp_adjustment)proof.target_max_hp_adjustment=hpEvidence.target_max_hp_adjustment;
  const tokenHost=autoTokenHostEvidence(scope,when);
  if(tokenHost)proof.native_autochess_token_host=tokenHost;
  const characterForm=autoCharacterFormEvidence(scope,when);
  if(characterForm)proof.native_autochess_character_form=characterForm;
  if(scope.nestedParentSettlementProof)proof.nested_settlement=scope.nestedParentSettlementProof;
  if(scope.nestedElementalChainProof)proof.nested_elemental_chain=scope.nestedElementalChainProof;
  if(!complete&&scope.nestedSettlementFailure)proof.nested_settlement_detail=scope.nestedSettlementFailure;
  if(!complete&&scope.settlementFailureReason)proof.settlement_unknown_reason=scope.settlementFailureReason;
  const instance=verifiedSourceInstance(scope);if(instance)evidence.source_instance_uid=instance;
  const event=record(scope.source,'damage_settlement',real===0?0:-real,when,proof,
         {...evidence,...reduction},scope.sourceCharacterUid);
  if(event){scope.settlementRecordEmitted=true;scope.settlementRecord=event;}
  if(atomicPending&&Number.isSafeInteger(event?.sequence)){
   atomicPending.frame.atomicHpEvent=event;atomicHpPendingFrames++;
  }
  return event;
 }catch(e){
  const owner=scope.tracksModifier?scope:scope.modifierScope;
  if(owner)noteSettlementProofGap(owner,when,String(e));
  else markDamageSettlementUnknown(when,String(e));
 }
}
function flushOutputSettlement(scope,when) {
 const output=scope.outputSettlement;
 if(output){
  const event=damageSettlement(output,output.target,output.real,when,{identity:output.settlementIdentity,
                   type:output.settlementType,atomicOwner:scope});
  if(event)scope.settlementRecordEmitted=true;
 }
 scope.outputSettlement=null;
}
function matchOutputSettlement(output,scope,source) {
 if(!enemyDamageReady)return false;
 const qualification=settlementScopeQualification(output,output.when);
 if(qualification==='outside')return false;
 if(qualification==='unknown'){noteSettlementProofGap(scope||output,output.when,'unverified output settlement domain');return false;}
 if(!source||!scope||scope.mitigationModifierReused||!scope.nativeModifierSource?.equals(source)||
    !scope.target?.equals(output.target)||!sameMitigationTime(scope.when,output.when))return false;
 const uid=damageTargetUid(output.target);
 if(!uid||uid!==scope.settlementTargetUid)return false;
 try{
  output.settlementType=output.mod.add(0x68).readS32();
  output.settlementIdentity=enemyDamageIdentity(output.target,uid);
 }
 catch(e){noteSettlementProofGap(scope||output,output.when,String(e));return false;}
 if(!output.settlementIdentity)return false;
 if(scope.settlementAmbiguous)return true;
 const previous=scope.outputSettlement;
 if(previous){
  // A single ApplyModifier is the deduplication boundary. More than one
  // incompatible output without distinct target-side commits is ambiguous.
  if(scope.targetHitAmbiguous||output.real!==previous.real||output.amount!==previous.amount||
     output.settlementType!==previous.settlementType||
     output.settlementIdentity.target!==previous.settlementIdentity.target||
     output.sourceCharacterUid!==previous.sourceCharacterUid){
   scope.outputSettlement=null;
   scope.settlementAmbiguous=true;
   if(output.settlementType!==previous.settlementType||
      output.settlementIdentity.target!==previous.settlementIdentity.target||
      output.sourceCharacterUid!==previous.sourceCharacterUid)
    markDamageSettlementUnknown(output.when,'ambiguous output identity for one modifier');
   else noteSettlementProofGap(scope,output.when,'ambiguous output for one modifier');
  }
 }else scope.outputSettlement=output;
 return true;
}
function verifiedNoConsumption(scope,witness,evidence,killed,real) {
 return !!witness&&real===0&&killed===false&&
        evidence.hp_before===evidence.hp_after&&evidence.shield_absorbed===0&&
        !scope.numericShieldUnknown&&!scope.unmatchedShield&&!scope.unclockedShield&&!(scope.numericShield>0);
}
function settleDamage(scope,target,when,amount,type,reduction,exactEvidence=null) {
 if(!enemyDamageReady)return false;
 const qualification=settlementScopeQualification(scope,when,target);
 if(qualification==='outside')return false;
 if(qualification==='unknown'){noteSettlementProofGap(scope,when,'unverified enemy settlement domain');return false;}
 if(scope.settlementAnchor&&!stableSettlementAnchor(scope,when,false)){
  scope.targetCommitRejected=true;noteSettlementProofGap(scope,when,'modifier scope identity or clock changed');return false;
 }
 if(!enemyDamageReady||!scope.tracksModifier||!target||target.isNull()||
    !scope.nativeModifierSource||!scope.nativeModifierSource.equals(scope.mod.readPointer())||
    !scope.target?.equals(target)||!scope.settlementTargetUid||
    damageTargetUid(target)!==scope.settlementTargetUid)return false;
 if(scope.mitigationModifierReused){
  noteSettlementProofGap(scope,when,'reused damage modifier');
  return false;
 }
 const output=scope.outputSettlement;
 const targetCommit=!!exactEvidence&&scope.targetSettlementEvidence===exactEvidence;
 const hpWriterCommit=targetCommit&&!!scope.hpWriterSettlementMethod;
 // Signed result from the exact output callback or a checked elemental
 // ApplyModifier. Do not promote the nominal value of an unmatched callback.
 const real=scope.settlementAmbiguous||
  (scope.targetCommitRejected||scope.targetHit?.commit?.invalid)&&!exactEvidence?.settled_after_nested_kill?null:
  targetCommit?exactEvidence.real_delta:output?.real??exactEvidence?.real_delta;
 const shield=scope.numericShield;
 const shieldIncoming=scope.firstShieldIncoming;
 // The shield hook witnessed incoming damage before the engine zeroed
 // m_value on a full block. Keep that measured value within this hit.
 const shieldedZero=shield>0&&amount===0&&Number.isFinite(shieldIncoming)&&
    (real===0||real==null&&fp(scope.mod.add(0x48))===0&&
     Math.abs(shield-shieldIncoming)<=Math.max(0.01,shieldIncoming*1e-6));
 const settledAmount=shieldedZero?shieldIncoming:amount;
 const nativeAmount=shieldedZero?shieldIncoming:targetCommit?amount:output?.amount??amount;
 const tolerance=Math.max(0.01,Math.abs(settledAmount)*1e-6);
 if(output&&output.settlementType!==type){
  flushOutputSettlement(scope,when);
  return false;
 }
 const nested=exactEvidence?.settled_after_nested_kill===true;
 const cancel=scope.mod.add(0x70).readS32();
 const exact=shieldedZero||Number.isFinite(real)&&real<=0&&Number.isFinite(settledAmount)&&
             Math.abs(nativeAmount-settledAmount)<=tolerance;
 // HP may be capped after the formula even while the target is alive. Use
 // measured HP endpoints and the numeric shield callbacks for this hit.
 const hit=scope.targetHit;
 const nestedParent=scope.nestedParentSettlementProof,elementalChain=scope.nestedElementalChainProof;
 // A certified child-first hit starts at the child's closing HP. The target
 // callback checkpoint still carries the earlier HP at parent entry.
 const maxHpAdjustment=targetCommit&&exactEvidence.target_max_hp_adjustment;
 let checkedHpBefore=maxHpAdjustment?maxHpAdjustment.hp_after:hit?.hpBefore;
 if(targetCommit&&elementalChain?.ordering==='children_before_parent')checkedHpBefore=elementalChain.parent_hp_before;
 if(targetCommit&&(nestedParent?.ordering==='child_before_parent'||nestedParent?.ordering==='child_before_parent_zero'))
  checkedHpBefore=nestedParent.parent_hp_before;
 const capturedHp=exact&&Number.isFinite(real)&&real<=0&&cancel===0&&exactEvidence?.real_delta===real&&
    Number.isFinite(exactEvidence.hp_before)&&Number.isFinite(exactEvidence.hp_after)&&
    (Math.abs(exactEvidence.hp_before-exactEvidence.hp_after+real)<=Math.max(0.01,Math.abs(real)*1e-6)||
     checkedInterleavedHp(scope,exactEvidence))&&
    (type===5&&exactEvidence.hp_before===scope.hpBefore||
     hpWriterCommit&&exactEvidence.hp_before===scope.hpBefore||
     (targetCommit||output)&&hit?.target.equals(target)&&hit.uid===scope.settlementTargetUid&&
     !scope.targetHitAmbiguous&&!scope.outputAmbiguous&&exactEvidence.hp_before===checkedHpBefore);
 let killed;
 if(capturedHp&&exactEvidence.killed===true&&exactEvidence.hp_after===0&&
    (real<0||nested&&targetCommit))killed=true;
 if(capturedHp&&exactEvidence.killed===false&&exactEvidence.hp_after>0)killed=false;
 // A matched output can leave HP and shield unchanged during a target
 // transition. Keep the ordinary damage event without adding a zero hit.
 if(!nested&&verifiedNoConsumption(scope,output||targetCommit&&capturedHp,exactEvidence,killed,real)){
  scope.outputSettlement=null;
  scope.settlementNoConsumption=true;
  rememberNestedNoConsumption(scope,when,exactEvidence);
  return true;
 }
 const absorbed=shield>0?shield:!scope.numericShieldUnknown&&
      (nested||real<0&&(capturedHp||exact&&Math.abs(settledAmount+real)<=tolerance))?0:null;
 const unverified=scope.settlementAmbiguous||scope.unmatchedShield&&!(settledAmount>0)&&!(shield>0)||
    amount>0&&cancel===0&&!nested&&(!Number.isFinite(real)||(real===0&&!(absorbed>0)));
 if(!exact&&!(absorbed>0)&&!unverified)return false;
 const settledReal=Number.isFinite(real)&&real<=0?real:0;
 const consistent=exact&&settledAmount+0.01>=-settledReal+(absorbed??0);
 const nominal=(consistent&&(cancel===0||absorbed>0)&&settledAmount>0?settledAmount:undefined);
 // Existing formula evidence was matched inside this same modifier scope.
 const pair=consistent&&shieldedZero?shieldMitigationEvidence(scope,type,shieldIncoming):
       consistent&&(real<0||absorbed>0||nested)?reduction:undefined;
 scope.outputSettlement=null;
 scope.settlementFailureCheckpoint={real,nativeAmount,absorbed,cancel,nested,
  hpBefore:exactEvidence?.hp_before??hit?.hpBefore,hpAfter:exactEvidence?.hp_after};
 if(unverified)noteSettlementProofGap(scope,when,scope.settlementFailureReason||'missing same-hit target or output settlement proof');
 const recipient=targetCommit?scope:output||scope;
 recipient.settlementFailureCheckpoint=scope.settlementFailureCheckpoint;
 if(scope.nestedParentSettlementProof)recipient.nestedParentSettlementProof=scope.nestedParentSettlementProof;
 if(scope.settlementFailureReason)recipient.settlementFailureReason=scope.settlementFailureReason;
 if(scope.nestedSettlementFailure)recipient.nestedSettlementFailure=scope.nestedSettlementFailure;
 const event=damageSettlement(recipient,target,settledReal,when,{nominal,shield:absorbed,type,nested,unverified,killed,
                   atomicOwner:scope,
                   identity:output?.settlementIdentity,reduction:pair,hpEvidence:capturedHp||nested&&scope.nestedParentSettlementProof?exactEvidence:undefined,nativeModifierAmount:amount,
                   targetCheckpoint:(targetCommit||nested&&scope.nestedParentSettlementProof)&&hit?.commit?.returned?
                    {version:1,method:'Unit.OnTakeDamage',returned:true,source:scope.source,source_character_uid:scope.sourceCharacterUid,
                     target_uid:String(hit.uid),hp_before:hit.hpBefore,frame:hit.commit.when.frame,game_time:hit.commit.when.game_time}:undefined,
                   outputCheckpoint:targetCommit&&exactEvidence===scope.closedOutputSettlement?.evidence?
                    {version:1,method:'Entity.OnAfterOutputDamage',returned:true,source:scope.source,
                     source_character_uid:scope.sourceCharacterUid,target_uid:String(hit.uid),frame:scope.closedOutputSettlement.when.frame,
                     game_time:scope.closedOutputSettlement.when.game_time,hp_before:exactEvidence.hp_before,
                     hp_after:exactEvidence.hp_after,real_delta:exactEvidence.real_delta}:undefined,
                   evidenceMethod:maxHpAdjustment?'Unit.OnTakeDamage+Entity.OnAttributeDirty+Entity.ApplyModifier':
                    hpWriterCommit?scope.hpWriterSettlementMethod+'+Entity.ApplyModifier':
                    targetCommit&&exactEvidence===scope.closedOutputSettlement?.evidence?'Entity.OnAfterOutputDamage+Entity.ApplyModifier':
                    targetCommit?'Unit.OnTakeDamage+Entity.ApplyModifier':undefined,
                   complete:consistent&&absorbed!==null&&!scope.numericShieldUnknown&&!unverified});
 if(event){scope.settlementRecordEmitted=true;scope.settlementRecord=event;}
 if(event&&targetCommit&&!hpWriterCommit&&capturedHp&&[1,2,3].includes(type))
  rememberNestedOrdinarySettlement(scope,when,exactEvidence,event);
 return true;
}
function settleSourcelessBurst(scope,evidence,when,amount,reduction) {
 if(!enemyDamageReady||scope.source||scope.burstTarget===null)return;
 try{
  if(settleDamage(scope,scope.target,when,amount,5,reduction,evidence))return;
  const real=evidence?.real_delta??fp(scope.mod.add(0x48));
  if(real===0&&!scope.numericShield)return;
  const target=scope.burstTarget;
  if(!scope.nativeSourceNull||!evidence||!target||!Number.isFinite(real)||real>0
     ||target.target!==evidence.target||target.target_uid!==String(scope.target.add(0x18).readU32()))
   throw new Error('unverified sourceless burst settlement');
  // The host must attribute the HP deduction before the burst consumes its
  // elemental bar owner. Both records stay within this callback's barrier.
  damageSettlement(scope,scope.target,real,when,{identity:target});
 }catch(e){markDamageSettlementUnknown(when,String(e));}
}
// One optional observation joins the existing ApplyModifier damage event.
let mitigationReady=false,mitigationNoEventReady=false,mitigationFactoryReady=false;
const FORMULA_PENDING_LIMIT=256;
// Cumulative observer counters. Each sample reason has its own small budget.
const MITIGATION_SAMPLES_PER_REASON=2;
const UNPAIRED_DAMAGE_SAMPLE_LIMIT=12;
const mitigationCounts={
 formula_scopes:0,formula_candidates:0,formula_missing_pre:0,
 apply_missing_candidate:0,apply_ambiguous_candidate:0,apply_value_mismatch:0,
 apply_changed_at_leave:0,emitted:0,emitted_after_adjustment:0,
 factory_candidates:0,factory_ambiguous:0,factory_emitted:0,unpaired_damage:0,
};
const mitigationSamples=[],unpairedDamageSamples=[];
function noteMitigationDiagnostic(reason,source,when,formula,amount){
 mitigationCounts[reason]++;
 const sameReason=mitigationSamples.filter(sample=>sample.reason===reason);
 if(sameReason.length>=MITIGATION_SAMPLES_PER_REASON
    ||sameReason.some(sample=>sample.source===source))return;
 mitigationSamples.push({reason,source,frame:when.frame,
  formula_before:Number.isFinite(formula?.before)?formula.before:null,
  formula_after:Number.isFinite(formula?.after)?formula.after:null,
  modifier_amount:Number.isFinite(amount)?amount:null});
}
function mitigationDiagnostics(){return {...mitigationCounts,
 no_event_ready:mitigationNoEventReady,no_event_error:cfg.mitigationNoEventError||null,
 factory_ready:mitigationFactoryReady,factory_error:cfg.mitigationFactoryError||null,
 samples:mitigationSamples.slice(),unpaired_damage_samples:unpairedDamageSamples.slice()};}

function sameFormulaHit(scope,attack){
 return scope&&(scope.attack.equals(attack)||scope.internalAttack?.equals(attack));
}
function sameMitigationTime(a,b){
 return a.frame===b.frame&&a.game_time===b.game_time&&a.settlementScope===b.settlementScope;
}
function mitigationTargetId(target){
 const id=targetKey(target);
 return id&&!id.startsWith('char_')&&!id.startsWith('token_')?id:null;
}
function noteUnpairedSettlement(scope,when,type,amount,evidence){
 // Diagnostics describe this measured native modifier, not whether a second
 // legacy wire record happened to be emitted. Formula/amount provenance stays
 // unchanged when modern consumers no longer need that record.
 if(stopped||fatal||!scope.source||!(amount>0)||evidence?.mitigation_before!==undefined)return;
 try{
  const target=mitigationTargetId(scope.target);
  if(!target||scope.target.equals(scope.mod.readPointer()))return;
  mitigationCounts.unpaired_damage++;
  let callerRva=null;
  try{
   const caller=scope.returnAddress;
   if(caller&&Process.findModuleByAddress(caller)?.name===il.name)callerRva=caller.sub(il.base).toString();
  }catch(e){/* The sample remains useful without a caller address. */}
  const prior=unpairedDamageSamples.findIndex(sample=>sample.source===scope.source&&sample.target===target&&
   sample.damage_type===type&&sample.caller_rva===callerRva);
  if(prior!==-1)unpairedDamageSamples.splice(prior,1);
  else if(unpairedDamageSamples.length>=UNPAIRED_DAMAGE_SAMPLE_LIMIT)unpairedDamageSamples.shift();
  unpairedDamageSamples.push({source:scope.source,target,damage_type:type,frame:when.frame,
   amount,caller_rva:callerRva});
 }catch(e){/* A diagnostic must not change delivery of the queued event. */}
}
function formulaDamageKey(source,target,type){return [source,target,type].join('/');}
function unownedFormulaKey(target,uid,type,raw){return [target,uid,type,raw,''].join('/');}
function formulaBatch(thread,when,create=false){
 let batch=pendingFormulaDamage.get(thread);
 if(!batch||!sameMitigationTime(batch,when)){
  if(!create)return null;
  batch={...when,hits:new Map(),unowned:new Map(),factories:new Map(),
   postFormulaAttacks:new Map(),postFormulaHits:new Map()};
  pendingFormulaDamage.set(thread,batch);
 }
 return batch;
}
function retireFormulaThread(thread,when=damageSettlementClock){
 const batch=pendingFormulaDamage.get(thread);
 if(!batch||!when||formulaScopes.has(thread)||activeDamageFactories.has(thread))return;
 if(batch.settlementScope<when.settlementScope||batch.settlementScope===when.settlementScope&&
    (batch.frame<when.frame||batch.game_time<when.game_time))pendingFormulaDamage.delete(thread);
}
function rememberUnique(hits,key,candidate){
 if(hits.has(key))hits.set(key,null);
 else if(hits.size<FORMULA_PENDING_LIMIT)hits.set(key,candidate);
}
function rememberFormulaDamage(scope,raw,after){
 mitigationCounts.formula_candidates++;
 const batch=formulaBatch(scope.tid,scope.when,true);
 const candidate={raw,before:scope.before,beforeRaw:scope.beforeRaw,after,source:scope.source,target:scope.target,type:scope.type,
  ...(atomicNominalResult&&!scope.source.isNull()&&[1,2,3].includes(scope.type)?{nominalDirect:true}:{}),
  ...(atomicNominalResult&&scope.nominalMatch?{nominalMatch:scope.nominalMatch}:{})};
 if(scope.source.isNull()){
  const key=unownedFormulaKey(scope.target,scope.targetUid,scope.type,raw)+scope.beforeRaw;
  rememberUnique(batch.unowned,key,candidate);
  return;
 }
 rememberUnique(batch.hits,formulaDamageKey(scope.source,scope.target,scope.type),candidate);
}
function consumeFormula(hits,key){
 const result=hits?.get(key);
 if(result!==undefined)hits.delete(key);
 return result;
}
function verifiedFactoryModifier(result,modifier){
 return !modifier.isNull()&&result.source.equals(modifier.readPointer())&&
  result.target.equals(modifier.add(0x10).readPointer())&&
  result.sourceUid===(result.source.isNull()?0:result.source.add(0x18).readU32())&&
  result.targetUid===result.target.add(0x18).readU32()&&
  result.raw===fixedBits(modifier.add(0x30).readS64())&&modifier.add(0x60).readS32()===0&&
  result.type===modifier.add(0x68).readS32()&&result.beforeRaw===fixedBits(modifier.add(0x80).readS64())&&
  result.originValue===fixedBits(modifier.add(0x88).readS64());
}
function takeFormulaDamage(scope,source,type,raw){
 const batch=formulaBatch(scope.tid,scope.when);
 const when=scope.when,key=formulaDamageKey(source,scope.target,type);
 // Consume pending evidence on the first settlement, even if it is rejected.
 const ordinary=consumeFormula(batch?.hits,key),factory=consumeFormula(batch?.factories,key);
 batch?.postFormulaHits.delete(key);
 if(ordinary?.raw===raw)return ordinary;
 if(factory?.raw===raw&&verifiedFactoryModifier(factory,scope.mod))return factory;
 if(ordinary===undefined&&factory===undefined){
  if(mitigationTargetId(scope.target))mitigationCounts.apply_missing_candidate++;
  return null;
 }
 if(ordinary===null||factory===null){mitigationCounts.apply_ambiguous_candidate++;return null;}
 noteMitigationDiagnostic('apply_value_mismatch',scope.source,when,ordinary||factory,Number(raw)/4294967296);
 return null;
}
function fixedBits(value){return BigInt.asIntN(64,BigInt(value.toString()));}
function mitigationDamageType(type){return type===1||type===2||type===3||type===5;}
function captureMitigation(scope,source){
 if(!mitigationReady||!scope.target||scope.target.isNull()||source.equals(scope.target)||
    !mitigationTargetId(scope.target)||scope.mod.add(0x60).readS32()!==0)return;
 const type=scope.mod.add(0x68).readS32();
 if(!mitigationDamageType(type)||(source.isNull()&&type!==5))return;
 const raw=fixedBits(scope.mod.add(0x30).readS64());
 scope.mitigation=takeFormulaDamage(scope,source,type,raw);
 if(atomicNominalResult){
  const matched=scope.mitigation?.nominalMatch;
  if(matched&&matched.sourceUid===scope.nativeSourceInstanceUid&&matched.targetUid===scope.settlementTargetUid&&
     matched.sourceId===scope.source&&matched.targetId===scope.settlementDomainEntry?.id&&
     scope.mitigation.type===type)scope.atomicNominalEntryBits=raw;
 }
}
function atomicFormulaNominalMatch(scope,frame,hit,end,amount,accumulator){
 const result=scope.mitigation,matched=result?.nominalMatch,raw=scope.atomicNominalEntryBits;
 if(!matched||scope.atomicHpReturn!==end||scope.mitigationModifierReused||![1,2,3].includes(frame.damageType)||
    !sameMitigationTime(scope.when,end)||result.type!==frame.damageType||raw===undefined||raw<0n||
    raw===0n&&!atomicHitEvidence||
    result.raw!==raw||
    matched.sourceUid!==hit.source_instance_uid||matched.targetUid!==frame.uid||
    matched.sourceId!==frame.source||matched.targetId!==hit.target||
    !result.source.equals(scope.nativeModifierSource)||!result.target.equals(scope.target))return null;
 const final=fixedBits(scope.mod.add(0x30).readS64());
 if(final<0n||Number(final)/4294967296!==amount||atomicHitEvidence&&BigInt(Number(final))!==final)return null;
 const match={formula_bits:String(result.raw),entry_bits:String(raw),return_bits:String(final),
  source_instance_uid:matched.sourceUid,target_uid:String(matched.targetUid),damage_type:result.type};
 if(raw===final)return match;
 if(raw===0n||final===0n)return null;
 // Unit's return proves an adjustment only when the formula was still
 // present at entry, no shield moved, and the return preceded this hit's
 // first debit. Never use a clipped HP amount to reconstruct the offer.
 if(!atomicHitEvidence||!accumulator||accumulator.unit_return_bits!=='0'||
    raw>BigInt(Number.MAX_SAFE_INTEGER)||final>BigInt(Number.MAX_SAFE_INTEGER)||
    accumulator.unit_input!==Number(raw)/4294967296||accumulator.unit_output!==amount||
    !Number.isSafeInteger(frame.firstDebit)||!(scope.hitReference.unitAt<=frame.firstDebit))return null;
 return {...match,unit_return_at:scope.hitReference.unitAt};
}
function mitigationEvidence(scope,type,amount,verifiedShield=false){
 const result=scope.mitigation;
 if(!result||!Number.isFinite(result.before)||result.before<=0)return null;
 if(scope.mitigationModifierReused||result.type!==type||scope.mod.add(0x60).readS32()!==0||
    !Number.isFinite(amount)||amount<0||
    !result.source.equals(scope.mod.readPointer())||!result.target.equals(scope.mod.add(0x10).readPointer())||
    (!verifiedShield&&scope.mod.add(0x70).readS32()!==0)){
  noteMitigationDiagnostic('apply_changed_at_leave',scope.source,scope.when,result,amount);
  return null;
 }
 // The unique formula result matched m_value exactly on entry. Damage
 // modifiers can adjust that value during this call before shield and HP
 // settlement, so keep the matched formula input and report final m_value.
 if(result.after!==amount)
  noteMitigationDiagnostic('emitted_after_adjustment',scope.source,scope.when,result,amount);
 mitigationCounts.emitted++;
 if(result.originValue!==undefined)mitigationCounts.factory_emitted++;
 return {mitigation_before:result.before,mitigation_after:amount};
}
function shieldMitigationEvidence(scope,type,incoming){
 // Take only the pending formula matched to this same modifier. Its
 // pre-shield result must equal the numeric shield hook's incoming value.
 if(scope.mitigation?.after!==incoming)return null;
 return mitigationEvidence(scope,type,incoming,true);
}
function beginDamageFormula(invocation,target,source,attack,eligible,nested){
 const previous=formulaScopes.get(invocation.tid);
 // The eventful wrapper calls NoEvent with the same target/source and a
 // by-value copy. Its outer return is the one result for that calculation.
 if(nested&&previous?.outer&&previous.target.equals(target)&&previous.source.equals(source))return;
 invocation.previous=previous;
 invocation.entered=true;
 formulaScopes.set(invocation.tid,null);
 pendingFormulaDamage.get(invocation.tid)?.postFormulaAttacks.delete(attack.toString());
 if(!eligible||target.isNull()||attack.isNull()||source.equals(target))return;
 const targetId=mitigationTargetId(target);
 if(!targetId)return;
 let sourceId=null,targetUid=null;
 if(source.isNull()){
  if(!mitigationFactoryReady)return;
  targetUid=target.add(0x18).readU32();
  if(!targetUid)return;
 }else{
  sourceId=entityId(source);
  if(!own(sourceId))return;
 }
 const scope={tid:invocation.tid,source,sourceId,target,targetUid,attack,when:time(false,false),outer:!nested};
 if(atomicNominalResult&&sourceId)try{
  const type=attack.add(mitigationMethods.damageType).readS32(),sourceUid=source.add(0x18).readU32(),uid=target.add(0x18).readU32();
  if([1,2,3].includes(type)&&sourceUid&&uid)scope.nominalEntry={type,sourceUid,targetUid:uid,sourceId,targetId};
 }catch(e){/* Optional formula identity cannot authorize a nominal result. */}
 invocation.formula=scope;
 formulaScopes.set(invocation.tid,scope);
 mitigationCounts.formula_scopes++;
}
function finishDamageFormula(result){
 const scope=this.formula;
 if(!scope||!sameMitigationTime(scope.when,time(false,false)))return;
 const type=scope.attack.add(mitigationMethods.damageType).readS32(),raw=fixedBits(result);
 const after=Number(raw)/4294967296;
 if(!mitigationDamageType(type)||!Number.isFinite(after)||after<0)return;
 if(scope.source.isNull()&&raw===0n&&scope.beforeRaw===0n)return;
 if(atomicNominalResult&&scope.nominalEntry)try{
  const entry=scope.nominalEntry;
  if(type===entry.type&&scope.source.add(0x18).readU32()===entry.sourceUid&&
     scope.target.add(0x18).readU32()===entry.targetUid)scope.nominalMatch=entry;
 }catch(e){/* The original mitigation path keeps its own eligibility. */}
 // Type 5 HP settlements use the final GetFinalAtk result carried by the
 // damage factory. CalculateElementDamage also serves elemental buildup,
 // which is a separate event and must never supply this pair.
 if(type===5||scope.conflict||type!==scope.type||!Number.isFinite(scope.before)||scope.before<=0){
  if(scope.sourceId&&type!==5)
   noteMitigationDiagnostic('formula_missing_pre',scope.sourceId,scope.when,{after},null);
  if(atomicNominalResult&&scope.nominalMatch&&[1,2,3].includes(type)){
   scope.before=undefined;scope.beforeRaw=undefined;scope.type=type;
   rememberFormulaDamage(scope,raw,after);return;
  }
  // Some producers call GetFinalAtk on the original AttackInfo only after
  // the outer formula returns. Its nested calculations can change type.
  // Keep the final type and return value for the subsequent factory call.
  if(mitigationFactoryReady&&!this.previous&&(scope.sourceId||type===5)){
   const sourceUid=scope.source.isNull()?0:scope.source.add(0x18).readU32();
   const targetUid=scope.target.add(0x18).readU32();
   if((sourceUid||scope.source.isNull())&&targetUid){
    const batch=formulaBatch(scope.tid,scope.when,true);
    rememberUnique(batch.postFormulaAttacks,scope.attack.toString(),
     {raw,after,source:scope.source,target:scope.target,sourceUid,targetUid,type});
   }
  }
  return;
 }
 rememberFormulaDamage(scope,raw,after);
}
function restoreDamageFormula(){
 if(!this.entered)return;
 if(this.previous)formulaScopes.set(this.tid,this.previous);
 else formulaScopes.delete(this.tid);
 retireFormulaThread(this.tid);
}
function enterDamageFactory(nativeArgs,index){
 if(activeDamageFactories.has(this.tid))return; // seven-argument wrapper can delegate to eight
 activeDamageFactories.add(this.tid);
 this.enteredFactory=true;
 const batch=pendingFormulaDamage.get(this.tid);
 if(!batch||(batch.unowned.size===0&&batch.postFormulaHits.size===0))return;
 const when=time(false,false);
 if(!sameMitigationTime(batch,when))return;
 const type=probeAdapter.factoryArgument(nativeArgs,index).toInt32(),target=probeAdapter.factoryArgument(nativeArgs,index+3);
 if(!mitigationDamageType(type)||target.isNull())return;
 const targetId=mitigationTargetId(target);
 if(!targetId)return;
 const targetUid=target.add(0x18).readU32();
 if(!targetUid)return;
 const raw=fixedBits(probeAdapter.factoryArgument(nativeArgs,0)),originValue=index===2?fixedBits(probeAdapter.factoryArgument(nativeArgs,1)):raw;
 const beforeRaw=fixedBits(probeAdapter.factoryArgument(nativeArgs,index+5));
 const source=probeAdapter.factoryArgument(nativeArgs,index+2),unowned=batch.unowned;
 const unownedFormula=consumeFormula(unowned,unownedFormulaKey(target,targetUid,type,raw)+beforeRaw);
 if(originValue!==raw){
  // The eight-argument factory carries an independent reference amount.
  // A matching source-null calculation belongs to that reference slot.
  const reference=unownedFormulaKey(target,targetUid,type,originValue);
  for(const key of unowned.keys())if(key.startsWith(reference))unowned.delete(key);
 }
 if(unownedFormula===null){mitigationCounts.factory_ambiguous++;return;}
 if(source.equals(target))return;
 const sourceId=source.isNull()?null:entityId(source);
 if(source.isNull()?type!==5:!own(sourceId))return;
 const key=formulaDamageKey(source,target,type);
 const postFormula=consumeFormula(batch.postFormulaHits,key);
 const ordinary=batch.hits.get(key);
 if(ordinary?.raw===raw)return; // prefer the directly attributed calculation
 const sourceUid=source.isNull()?0:source.add(0x18).readU32(),storage=probeAdapter.factoryStorage(nativeArgs,this);
 if((!sourceUid&&!source.isNull())||!storage||storage.isNull())return;
 const matchesPost=postFormula?.raw===raw&&postFormula.beforeRaw===beforeRaw&&
  postFormula.sourceUid===sourceUid&&postFormula.targetUid===targetUid;
 if(!unownedFormula&&postFormula===null){mitigationCounts.factory_ambiguous++;return;}
 const formula=unownedFormula||(matchesPost&&ordinary===undefined?postFormula:null);
 if(!formula)return;
 this.factory={batch,when,key,storage,result:{...formula,source,sourceUid,targetUid,originValue}};
 // Keep the factory's own identity. A matching Apply cannot retroactively
 // supply the IDs of the calculation which produced it.
 if(atomicHitEvidence&&sourceId&&[1,2,3].includes(type))
  this.factory.result.nominalMatch={sourceUid,targetUid,sourceId,targetId};
}
function finishDamageFactory(){
 const factory=this.factory;
 if(!factory||!sameMitigationTime(factory.when,time(false,false))||
    !verifiedFactoryModifier(factory.result,factory.storage))return;
 mitigationCounts.factory_candidates++;
 rememberUnique(factory.batch.factories,factory.key,factory.result);
}
function restoreDamageFactory(){
 if(this.enteredFactory){activeDamageFactories.delete(this.tid);retireFormulaThread(this.tid);}
}
function installMitigationHooks(){
 if(!mitigationMethods)return;
 const attached=[];
 function observe(address,name,enter,leave,cleanup,barrier=false){
  attached.push(registerProbeHook(address,{
   arkdpsName:name,
   onEnter(args){
    this.tid=this.threadId;
    if(barrier){
     active++;epoch++;
     activeHooks.set(name,(activeHooks.get(name)||0)+1);
    }
    try{enter.call(this,args);}catch(e){this.failed=true;}
   },
   onLeave(result){
    try{if(!this.failed)leave.call(this,result);}catch(e){/* Unmatched hit has no mitigation fields. */}
    finally{
     if(cleanup)cleanup.call(this);
     if(barrier){
      active--;
      const left=(activeHooks.get(name)||1)-1;
      if(left>0)activeHooks.set(name,left);else activeHooks.delete(name);
     }
    }
   }
  }));
 }
 try{
  observe(mitigationMethods.outer,'BattleFormula.CalculateDamage',function(args){
   beginDamageFormula(this,args[0],args[1],args[4],!!(args[2].toInt32()||args[3].toInt32()),false);
  },finishDamageFormula,restoreDamageFormula,true);
  if(mitigationMethods.noEvent){
   try{
    observe(mitigationMethods.noEvent,'BattleFormula.CalculateDamageNoEvent',function(args){
     beginDamageFormula(this,args[0],args[1],args[2],true,true);
    },finishDamageFormula,restoreDamageFormula,true);
    mitigationNoEventReady=true;
   }catch(e){cfg.mitigationNoEventError=String(e);}
  }
  observe(mitigationMethods.internal,'BattleFormula.CalculateDamageInternal',function(args){
   const scope=formulaScopes.get(this.tid);
   if(!scope||!scope.target.equals(args[3]))return;
   // The verified AttackInfo is indirect in both supported 64-bit ABIs; each passes
   // its by-value argument indirectly. Borrow that copy only during this call.
   this.scope=scope;
   this.previousAttack=scope.internalAttack;
   scope.internalAttack=args[0];
  },function(){},function(){
   if(this.scope)this.scope.internalAttack=this.previousAttack;
  });
  observe(mitigationMethods.final,'AttackInfo.GetFinalAtk',function(args){
   const scope=formulaScopes.get(this.tid);
   if(sameFormulaHit(scope,args[0])){
    this.scope=scope;
    this.type=args[0].add(mitigationMethods.damageType).readS32();
   }else if(!formulaScopes.has(this.tid)){
    const batch=pendingFormulaDamage.get(this.tid);
    if(!batch?.postFormulaAttacks.size)return;
    const key=args[0].toString(),candidate=batch.postFormulaAttacks.get(key);
    if(candidate===undefined||!sameMitigationTime(batch,time(false,false)))return;
    // Same-frame claims consume even ambiguous candidates or a mismatched type.
    batch.postFormulaAttacks.delete(key);
    if(candidate&&candidate.type===args[0].add(mitigationMethods.damageType).readS32()){
     this.postFormula=candidate;
     this.postFormulaBatch=batch;
    }
   }
  },function(result){
   if(this.postFormula){
    const candidate=this.postFormula,batch=this.postFormulaBatch;
    const beforeRaw=fixedBits(result);
    if(beforeRaw<=0n||!sameMitigationTime(batch,time(false,false)))return;
    const key=formulaDamageKey(candidate.source,candidate.target,candidate.type);
    rememberUnique(batch.postFormulaHits,key,{...candidate,beforeRaw,before:Number(beforeRaw)/4294967296});
    return;
   }
   const scope=this.scope;
   if(!scope||this.type<1||this.type>3)return;
   const beforeRaw=fixedBits(result);
   if(scope.beforeRaw!==undefined&&(scope.beforeRaw!==beforeRaw||scope.type!==this.type))scope.conflict=true;
   scope.before=Number(beforeRaw)/4294967296;
   scope.beforeRaw=beforeRaw;
   scope.type=this.type;
  });
  if(mitigationMethods.factories){
   const start=attached.length;
   try{
    for(let i=0;i<mitigationMethods.factories.length;i++)
     observe(mitigationMethods.factories[i],'Modifier.NewDamageModifierAfterCalculate',
      function(args){enterDamageFactory.call(this,args,i+1);},finishDamageFactory,restoreDamageFactory,true);
    mitigationFactoryReady=true;
   }catch(e){
    for(const handle of attached.splice(start))handle.detach();
    cfg.mitigationFactoryError=String(e);
   }
  }
  hooks.push(...attached);
  mitigationReady=true;
 }catch(e){
  for(const handle of attached)handle.detach();
  mitigationNoEventReady=false;
  mitigationFactoryReady=false;
  cfg.mitigationError=String(e);
 }
}
function includeEnemyHp(evidence,enemy) {
 try{
  const hp=targetHp(enemy);
  if(hp!==null)evidence.hp_after=hp;
 }catch(e){/* Identity and lifecycle remain observable without current HP. */}
}
function omitPendingHpWrite(enemy) {
 const write=enemyHpWrites.get(enemy.toString());
 if(write){
  if(write.atomicFinishWhen)write.atomicFinishWhen=null;
  write.superseded=true;
 }
}
const MAX_HP_ATTRIBUTE=0;
function enemyCachedAttributes(enemy) {
 const attributes=enemy.add(0xb0).readPointer();
 if(attributes.isNull())return null;
 const cached=attributes.add(0x68).readPointer();
 if(cached.isNull())return null;
 const count=cached.add(0x18).readU32();
 return count&&count<=64?{cached,count}:null;
}
function enemyAttribute(data,index) {
 if(index>=data.count)return null;
 const slot=data.cached.add(0x20+index*0x28);
 if(slot.add(0x10).readU8()!==1)return null;
 const key=BigInt(slot.readU64().toString()),hidden=BigInt(slot.add(8).readU64().toString());
 const value=Number(BigInt.asIntN(64,hidden^key))/4294967296;
 return Math.abs(value)<1e10&&(index!==MAX_HP_ATTRIBUTE||value>0)?value:null;
}
function decodeEnemyMaxHpWords(key,value,ready){
 if(ready!==1)return null;
 const decoded=Number(BigInt.asIntN(64,key^value))/4294967296;
 return decoded>0&&decoded<1e10?decoded:null;
}
function decodeEnemyMaxHp(view){
 if(view.byteLength!==0x14)throw new Error('native block read unavailable');
 return decodeEnemyMaxHpWords(view.getBigUint64(0,true),view.getBigUint64(8,true),view.getUint8(0x10));
}
function enemyMaxHp(enemy,io=pointerHpIo) {
 if(!enemyAttributesReady)return null;
 try{
  const attributes=io.attributes(enemy);if(attributes===null)return null;
  const count=io.attributeCount(attributes);if(!count||count>64)return null;
  const words=io.attributeWords(attributes);
  return decodeEnemyMaxHpWords(words[0],words[1],words[2]);
 }catch(e){return null;}
}
function enemyEntryAttributes(enemy) {
 if(!enemyAttributesReady)return null;
 const result={};
 try{
  const data=enemyCachedAttributes(enemy);
  if(!data)return null;
  // AttributeType slots in the verified ARM64 ObscuredFP[] layout.
  for(const [name,index] of [['max_hp',MAX_HP_ATTRIBUTE],['atk',1],['def',2],['res',3],['move_speed',6],['attack_speed',7]]){
   const value=enemyAttribute(data,index);
   if(value!==null)result[name]=value;
  }
 }catch(e){/* Keep any fields that were read successfully. */}
 return Object.keys(result).length?result:null;
}
function recordEnemyEntry(enemy,uid,when,method) {
 const evidence=enemyIdentity(enemy,uid);
 includeEnemyHp(evidence,enemy);
 const attributes=enemyEntryAttributes(enemy);
 if(attributes)evidence.enemy_entry_attributes=attributes;
 const birth=enemyBirthProofs.get(uid),proof={method};
 try{if(birth&&birth.target_instance===enemy.toString()&&birth.target===entityId(enemy)&&
    birth.klass===enemy.readPointer().toString()&&sameNativeEventScope(birth,when)){
  const {klass,...certificate}=birth;proof.native_enemy_birth=certificate;
 }}catch(e){/* Optional birth evidence cannot reject the existing admission. */}
 awaitingEnemyTile.delete(uid);enemyBirthProofs.delete(uid);
 atomicObserveTargetActivity(enemy.toString(),'post_finish_enter');
 record(null,'enemy_enter',0,when,proof,evidence);
}
function installEnemyEntryHooks() {
 if(!enemyEntryConfig)return;
 const installed=[];
 try{
  for(const [method,address] of [['_UpdatePlayerSideAndMapLayer',enemyEntryConfig.layer],['Born',enemyEntryConfig.born]]){
   const label='enemy entry '+method;
   const isBorn=method==='Born';
   installed.push(registerProbeHook(address,{
    arkdpsName:label,
    onEnter(args){
     if(stopped||fatal||!enemyEntryReady)return;
     try{
      const enemy=args[0];
      if(enemy.isNull()||(isBorn&&(!isEnemy(enemy)||enemy.add(0x25).readU8())))return;
      const uid=enemy.add(0x18).readU32();
      // A tile change is only an entry if we saw this object Born without a
      // tile. Moving, reappearing or attaching mid-battle cannot start a life.
      if(!isBorn&&!awaitingEnemyTile.get(uid)?.equals(enemy))return;
      const when=time();
      refreshEnemyEntryFrame(when.frame);
      if(!isBorn&&!awaitingEnemyTile.has(uid))return;
      this.enemy=enemy;this.uid=uid;this.when=when;
      beginEnemyHook(label);
      if(isBorn){
       enemyBirthProofs.delete(uid);
       try{this.birth={version:1,source_method:'BObject.Born',target:entityId(enemy),target_uid:String(uid),
        target_instance:enemy.toString(),klass:enemy.readPointer().toString(),frame:when.frame,
        game_time:when.game_time,fixed:captureClockFixed().toString(),sequence_before_born:sequence,
        ...(when.native_autochess_scope!==undefined?{native_autochess_scope:{...when.native_autochess_scope}}:{})};
       }catch(e){/* Keep the ordinary guarded enemy entry without this option. */}
      }
     }catch(e){enemyEntryUnknown=true;}
    },
    onLeave(){
     if(!this.when)return;
     try{
      if(stopped||fatal)return;
      const when=time();
      if(when.frame!==this.when.frame||when.game_time!==this.when.game_time)
       throw new Error('enemy entry callback crossed frame');
      const enemy=this.enemy,uid=this.uid;
      if(enemy.add(0x18).readU32()!==uid)throw new Error('enemy identity changed during entry');
      if(enemy.add(0x26).readU8()){
       awaitingEnemyTile.delete(uid);enemyBirthProofs.delete(uid);
       return;
      }
      if(!enemy.add(0x25).readU8())return;
      if(isBorn&&this.birth)try{
       if(uid>0&&this.birth.target===entityId(enemy)&&this.birth.klass===enemy.readPointer().toString()
          &&this.birth.fixed===captureClockFixed().toString()&&sameNativeEventScope(this.birth,when))
        enemyBirthProofs.set(uid,{...this.birth,sequence_after_born:sequence,epoch_after_born:epoch});
      }catch(e){enemyBirthProofs.delete(uid);}
      if(isBorn&&enemyPhaseReady){
       const hp=targetHp(enemy);
       if(hp>0)enemyHealthPhases.set(uid,{total:hp,count:1,fromBirth:true});
      }
      if(enemy.add(enemyTileOffset).readPointer().isNull()){
       if(isBorn)awaitingEnemyTile.set(uid,enemy);
       return;
      }
      if(!isBorn&&!awaitingEnemyTile.has(uid))return;
      recordEnemyEntry(enemy,uid,when,method);
     }catch(e){enemyBirthProofs.delete(this.uid);enemyEntryUnknown=true;}
     finally{endEnemyHook(label);}
    }
   }));
  }
  installed.push(registerProbeHook(enemyEntryConfig.recycle,{arkdpsName:'BObject.OnRecycle',
   onEnter(args){
    try{
     if(atomicTransactions.size)
      atomicObserveTargetActivity(args[0].toString(),'post_finish_recycled');
// @research-hp:recycle-fast-return
     if(!awaitingEnemyTile.size&&!enemyBirthProofs.size&&!enemyHealthPhases.size&&!pendingEnemyRebirth.size&&!enemyHpWrites.size)return;
     const object=args[0],uid=object.add(0x18).readU32();
// @research-hp:recycle-index
     // Retire an in-flight setter before the pooled pointer can be reused.
     enemyHpWrites.delete(object.toString());
     if(awaitingEnemyTile.get(uid)?.equals(object))awaitingEnemyTile.delete(uid);
     enemyBirthProofs.delete(uid);
     enemyHealthPhases.delete(uid);
     pendingEnemyRebirth.delete(uid);
    }catch(e){enemyEntryUnknown=true;}
   }
  }));
  hooks.push(...installed);
  enemyEntryReady=true;
 }catch(e){
  for(const hook of installed)hook.detach();
  cfg.enemyEntryError=String(e);
 }
}
function installEnemyPhaseHook() {
 if(!enemyEntryReady||!enemyPhaseMethods)return;
 const label='enemy phase DoReborn';
 const installed=[];
 try{
  installed.push(registerProbeHook(enemyPhaseMethods.fakeDeath,{arkdpsName:'Enemy.DoFakeDeath',
   onEnter(args){
    if(stopped||fatal)return;
    try{
      const enemy=args[0];
      atomicObserveTargetActivity(enemy.toString(),'post_finish_fake_death');
      const when=time(),uid=enemy.add(0x18).readU32();
      refreshEnemyEntryFrame(when.frame);
      if(pendingEnemyRebirth.has(uid))return;
      pendingEnemyRebirth.set(uid,'waiting');enemyBirthProofs.delete(uid);
      this.started=true;beginEnemyHook('Enemy.DoFakeDeath');
      try{
       const evidence=enemyIdentity(enemy,uid);
       includeEnemyHp(evidence,enemy);
       atomicClosePendingHpWriter(enemy,uid,when,evidence,this.threadId,'fake_death');
       record(null,'enemy_fake_death',0,when,{method:'Enemy.DoFakeDeath'},evidence);
      }catch(e){enemyStateUnknown=true;}
      finally{
       // Keep lifecycle suppression even when the snapshot cannot close the
       // shadow writer. DoReborn must never revive this pending debit.
       omitPendingHpWrite(enemy);
      }
    }catch(e){enemyPhaseUnknown=true;}
    },
    onLeave(){
     if(this.started)endEnemyHook('Enemy.DoFakeDeath');
   }
  }));
  installed.push(registerProbeHook(enemyPhaseMethods.reborn,{arkdpsName:'Enemy.DoReborn',
   onEnter(args){
    if(stopped||fatal)return;
    try{
     const enemy=args[0];
     atomicObserveTargetActivity(enemy.toString(),'post_finish_reborn');
     const when=time();
     refreshEnemyEntryFrame(when.frame);
     this.uid=enemy.add(0x18).readU32();enemyBirthProofs.delete(this.uid);
      if(pendingEnemyRebirth.get(this.uid)!=='waiting'){
      enemyPhaseUnknown=true;
      return;
     }
     omitPendingHpWrite(enemy);
     this.hpBefore=targetHp(enemy);
      pendingEnemyRebirth.set(this.uid,'restoring');
     this.enemy=enemy;this.when=when;
      beginEnemyHook(label);
    }catch(e){enemyPhaseUnknown=true;}
   },
   onLeave(){
    if(!this.when)return;
    try{
     if(stopped||fatal)return;
     const when=time(),enemy=this.enemy,uid=this.uid;
     if(when.frame!==this.when.frame||when.game_time!==this.when.game_time||enemy.add(0x18).readU32()!==uid)
      throw new Error('enemy rebirth changed identity or crossed a frame');
      if(pendingEnemyRebirth.get(uid)!=='restoring')throw new Error('enemy rebirth was interrupted');
     const hp=targetHp(enemy);
     if(this.hpBefore===null||!(hp>0))throw new Error('enemy rebirth HP could not be confirmed');
     const old=enemyHealthPhases.get(uid)||{total:0,count:0,fromBirth:false};
     const phase={total:old.total+hp,count:old.count+1,fromBirth:old.fromBirth};
     const eid=entityId(enemy);
     try{
      record(null,'enemy_reborn',hp,when,{method:'Enemy.DoReborn'},
       {target:eid,target_instance:String(uid),hp_before:this.hpBefore,hp_after:hp,
        phase_total_hp:phase.total,phase_count:phase.count,phase_from_birth:phase.fromBirth});
      enemyHealthPhases.set(uid,phase);
     }catch(e){reportEventRecordFailure(e);}
    }catch(e){enemyPhaseUnknown=true;}
     finally{
      if(pendingEnemyRebirth.get(this.uid)==='restoring')pendingEnemyRebirth.delete(this.uid);
      endEnemyHook(label);
     }
   }
  }));
  hooks.push(...installed);
  enemyPhaseReady=true;
 }catch(e){
  for(const hook of installed)hook.detach();
  cfg.enemyPhaseError=String(e);
 }
}
// Raw acquisition is separate from the single HP state owner. The ordinary
// provider preserves independent reads and nullable pointer-chain boundaries.
const pointerHpIo=Object.freeze({
 identity(enemy){const view=checkedNativeView(enemy,0x1c);return [view.getBigUint64(0,true),view.getUint32(0x18,true)];},
 born(enemy){return enemy.add(0x25).readU8();},
 id(enemy){return str(enemy.add(0x148).readPointer());},
 hp(enemy){return BigInt(enemy.add(0x40).readS64().toString());},
 clock(){const bytes=captureRead('clock_open',()=>clock.readByteArray(12));if(bytes===null||bytes.byteLength!==12)throw new Error('callback clock unavailable');const view=new DataView(bytes);return [view.getUint32(0,true),view.getBigInt64(4,true),captureClockFrame()];},
 closing(enemy){const view=checkedNativeView(enemy.add(0x18),0x30);return [view.getUint32(0,true),view.getBigInt64(0x28,true)];},
 trapClass(enemy){return BigInt(enemy.readPointer().toString());},
 attributes(enemy){const attributes=enemy.add(0xb0).readPointer();if(attributes.isNull())return null;const cached=attributes.add(0x68).readPointer();return cached.isNull()?null:cached;},
 attributeCount(attributes){return attributes.add(0x18).readU32();},
 attributeWords(attributes){const view=checkedNativeView(attributes.add(0x20),0x14);return [view.getBigUint64(0,true),view.getBigUint64(8,true),view.getUint8(0x10)];}
});
function hpObservationIo(edge,enemy){
 if(typeof probeAdapter.captureHpObservation!=='function')return pointerHpIo;
 const observation=probeAdapter.captureHpObservation(edge,enemy);
 return observation===null?pointerHpIo:observation;
}
function applyHpEntry(receiver,args,io,label,attributeChange,enemyOverride=null){
 if(stopped||fatal||(attributeChange&&args[1].toInt32()!==MAX_HP_ATTRIBUTE))return;
 // Keep every attempt while a modifier is open (including zero changes and
 // cross-thread writers). Outside settlement, only MaxHP dirty events matter.
 if(!collectEnemyHpChanges&&!attributeChange&&!activeApplyScopes.size)return;
 let enemyTarget=true;
 try{
  const enemy=enemyOverride??args[0],key=enemy.toString();
  if(enemy.isNull())return;
  const cause=attributeChange?'post_finish_max_hp_setter':'post_finish_hp_setter';
  atomicObserveTargetActivity(key,cause,receiver.threadId);
  noteModifierHpWriterAttempt(enemy,receiver.threadId,attributeChange);
  const existing=enemyHpWrites.get(key);
  if(existing){
   // A new setter entry after the recorded finish is unobserved by the
   // single pending writer slot. It cannot borrow the terminal witness.
   if(existing.atomicFinishWhen){
    const ledger=atomicFindTarget(existing.atomicTx,key);
    if(ledger)ledger.hpDiscontinuity??=cause;
   }
   // Same-thread nested setters may implement the outer write. A concurrent
   // writer cannot share its before/after certificate or coalescing tail.
   if(existing.thread!==undefined&&receiver.threadId!==undefined&&existing.thread!==receiver.threadId){
// @research-hp:boundary-4

    existing.superseded=true;enemyStateUnknown=true;return;
   }
   if(atomicHitEvidence&&existing.atomicTx){
    if(existing.superseded||existing.atomicCompleted)return;
    // A MaxHP notification already observes both sides of the rebase.
    // Its implementation setters cannot supply additional damage.
    if(existing.maxHpBefore!==null)return;
    const ledger=atomicFindTarget(existing.atomicTx,key);
    if(!ledger)return;
    if((existing.writerDepth??1)>=ATOMIC_MAX_STACK){ledger.hpDiscontinuity??='writer_depth';return;}
    existing.containsWriter=true;
    existing.awaitingChild=true;
   }else{
    if(attributeChange&&existing.enemyTarget&&existing.maxHpBefore===null){
// @research-hp:boundary-5

     existing.maxHpBefore=fixedArg(args[2]);
    }
    return;
   }
  }
  if(io===null)io=hpObservationIo('entry',enemy);
  const identity=io.identity(enemy);
  // HP observation identity words are raw bigints in both providers.
  const klass=ptr(identity[0].toString()),uid=identity[1];
  enemyTarget=isEnemy(enemy,klass);
  // Before Born, enemy HP initialization is covered by enemy_enter.
  // Stage traps never create an entry; the host admits them via snapshot.
  if(enemyTarget&&!(io.born(enemy)))return;
  let capturedId;
  if(!enemyTarget){
   if(attributeChange)return;
   try{capturedId=io.id(enemy)||null;}catch(error){return;}
   if(!stageTrapId(enemy,capturedId,io))return;
  }
  // This setter publishes only the closing scope. The opening clock still
  // detects a new round and brackets the write with the closing clock.
// @research-hp:defer-scope
  const deferScope=!collectEnemyHpChanges&&!attributeChange;
  const clockValues=io.clock();
  const when=validatedClockValues(clockValues[0],clockValues[1],clockValues[2],false,!deferScope,clockValues[3]);
  refreshEnemyEntryFrame(when.frame);
  if(awaitingEnemyTile.has(uid)||pendingEnemyRebirth.has(uid))return;
// @research-hp:boundary-6

  if(!uid)throw new Error('missing enemy instance UID');
  const eid=io.id(enemy);if(!eid)throw new Error('missing source identity');
  const evidence={target:eid,target_instance:String(uid)};
  const rawHp=Number(io.hp(enemy))/4294967296;
  const hpBefore=Number.isFinite(rawHp)&&rawHp>=0&&rawHp<1e9?rawHp:null;
  if(hpBefore===null)throw new Error('enemy HP unreadable before setter');
  const maxHpBefore=attributeChange?fixedArg(args[2]):null;
  receiver.write={enemy,key,uid,when,evidence,hpBefore,maxHpBefore,enemyTarget,deferScope,thread:receiver.threadId,superseded:false};
  atomicBeginHpWriter(receiver.write);
  if(atomicHitEvidence&&existing){
   const nested=receiver.write,ledger=atomicFindTarget(existing.atomicTx,key);
   if(existing.atomicTx!==nested.atomicTx||existing.atomicOwnerId!==nested.atomicOwnerId||
      existing.uid!==uid||existing.evidence.target!==eid||ledger.lastHpAfter!==hpBefore||
      !sameMitigationTime(existing.when,when))ledger.hpDiscontinuity??='nested_writer_changed';
   existing.awaitingChild=false;
   nested.outerWriter=existing;nested.writerDepth=(existing.writerDepth??1)+1;
  }
  if(!atomicHitEvidence)beginModifierHpWriter(receiver.write,klass,label);
  enemyHpWrites.set(key,receiver.write);
  beginEnemyHook(label);
 }catch(e){
// @research-hp:boundary-7

  if(enemyTarget)enemyStateUnknown=true;
 }
}
function applyHpLeave(receiver,io,label){
 const write=receiver.write;
 if(!write)return;
 try{
  const {enemy,key,uid,when,evidence,hpBefore,maxHpBefore,deferScope,superseded}=write;
  if(enemyHpWrites.get(key)!==write){
   const interrupted=atomicHitEvidence&&atomicFindTarget(write.atomicTx,key);
   if(interrupted)interrupted.hpDiscontinuity??='writer_return_order';
   return;
  }
  if(write.outerWriter){
   const outer=write.outerWriter;
   enemyHpWrites.set(key,outer);
   if(superseded){
    outer.superseded=true;
    if(write.atomicFinishWhen){
     outer.atomicFinishWhen=write.atomicFinishWhen;outer.atomicFinishSequence=write.atomicFinishSequence;
     outer.atomicCompleted=true;
    }
   }
  }else enemyHpWrites.delete(key);
  if(write.awaitingChild)atomicFindTarget(write.atomicTx,key).hpDiscontinuity??='unobserved_child';
  if(stopped||fatal||superseded)return;
  if(io===null)io=hpObservationIo('leave',enemy);
  const clockValues=io.clock();
  const end=validatedClockValues(clockValues[0],clockValues[1],clockValues[2],false,!deferScope,clockValues[3]);
  const closing=io.closing(enemy);
  if(end.frame!==when.frame||end.game_time!==when.game_time||closing[0]!==uid)
   throw new Error('enemy HP callback changed identity or crossed a frame');
  const hp=Number(closing[1])/4294967296;
  if(!Number.isFinite(hp)||hp<0||hp>=1e9)throw new Error('enemy HP unreadable after callback');
  if(!atomicHitEvidence)finishModifierHpWriter(write,end,hp);
  // Book the genuine native write against the attribution stack. A MaxHP
  // attribute change moves HP without being damage and conserves separately.
  atomicCompleteHpWriter(write,end,hp,receiver.threadId);
  if(write.containsWriter)return true;
  if(!collectEnemyHpChanges&&maxHpBefore===null)return true;
  if(hp===hpBefore&&maxHpBefore===null)return true;
  const maxHp=write.enemyTarget?enemyMaxHp(enemy,io):null;
  if(!atomicHitEvidence&&write.maxHpSettlementScope)finishModifierMaxHpAdjustment(write,end,hp,maxHp);
  if(hp===hpBefore&&(maxHp===null||maxHp===maxHpBefore))return;
  if(deferScope){
   // Most setters do not change HP and never ask for a scope. Keep their
   // entry/closing validation free of memoization and token allocation.
   if(clockValues[3]!==undefined&&typeof probeAdapter.captureValidatedClockSample==='function')
    probeAdapter.captureValidatedClockSample(end,clockValues[3]);
   stampEventScope(end);
  }
  const priorSequence=sequence;
  const recorded=recordEnemyHp(write,end,label,hp,maxHp);
  if(write.atomicTransfer){
   if(recorded&&sequence>priorSequence)write.atomicTransfer[4]=sequence;
   else if(hp!==hpBefore)atomicFindTarget(write.atomicTx,key).hpDiscontinuity??='unobserved_max_hp_change';
  }
  return recorded;
 }catch(e){
// @research-hp:boundary-8

  if(atomicHitEvidence&&write.atomicTx){
   const ledger=atomicFindTarget(write.atomicTx,write.key);
   if(ledger)ledger.hpDiscontinuity??='writer_close_unavailable';
  }
  if(write.enemyTarget)enemyStateUnknown=true;
 }
 finally{endEnemyHook(label);}
}
// @research-hp:leaf-reducer
function installEnemyStateHooks() {
 if(!enemyEntryReady||!enemyStateMethods)return;
 const installed=[];
 try{
  const writes=[['Entity.SetHpInternal',enemyStateMethods.hp],
   ['Entity.SetHpInternalDirectly',enemyStateMethods.directHp]];
  if(enemyStateMethods.attributes)writes.push(['Entity.OnAttributeDirty',enemyStateMethods.attributes]);
  for(const [label,address] of writes){
   const attributeChange=label==='Entity.OnAttributeDirty';
   const callbacks={
    onEnter(args){return applyHpEntry(this,args,null,label,attributeChange);},
    onLeave(){return applyHpLeave(this,null,label);}
   };
   // Native direct dispatch only changes observation transport. Every path
   // still applies the exact same HP state transitions and rejection order.
   if(label==='Entity.SetHpInternal'){
    callbacks.arkdpsDirectHpEntry=function(enemy,issuedIo){return applyHpEntry(this,null,issuedIo,label,false,enemy);};
    callbacks.arkdpsDirectHpLeave=function(issuedIo){return applyHpLeave(this,issuedIo,label);};
   }
   try{
    callbacks.arkdpsName='hp.'+label;
    installed.push(registerProbeHook(address,callbacks));
    if(attributeChange)enemyMaxHpReady=enemyAttributesReady;
   }catch(e){
    if(!attributeChange)throw e;
    cfg.enemyMaxHpError=String(e);
   }
  }
  const label='Enemy.OnFinish';
  installed.push(registerProbeHook(enemyStateMethods.finish,{arkdpsName:label,
   onEnter(args){
    if(stopped||fatal)return;
    try{
     const enemy=args[0];
     if(enemy.isNull())return;
     atomicObserveTargetActivity(enemy.toString(),'post_finish_repeated');
     if(!isEnemy(enemy))return;
     const when=time(),uid=enemy.add(0x18).readU32();
     refreshEnemyEntryFrame(when.frame);
     // FinishMe sets the backing field before invoking this callback. The
     // instance may be recycled or have its fields cleared during the call.
     const reason=args[1].toInt32();
     if(reason===0||enemy.add(0x158).readS32()!==reason)throw new Error('enemy finish reason unavailable');
     const evidence={...enemyIdentity(enemy,uid),finish_reason:reason};
     includeEnemyHp(evidence,enemy);
     if(awaitingEnemyTile.get(uid)?.equals(enemy)){
      // A delayed tile assignment can finish the unit inside the layer hook,
      // before its onLeave sees the already committed entry state.
      if(enemy.add(0x25).readU8()&&!enemy.add(enemyTileOffset).readPointer().isNull()){
       if(enemy.add(0x26).readU8())enemyEntryUnknown=true;
       else recordEnemyEntry(enemy,uid,when,label);
      }
      awaitingEnemyTile.delete(uid);enemyBirthProofs.delete(uid);
     }
     pendingEnemyRebirth.delete(uid);
     const atomicWriter=atomicClosePendingHpWriter(enemy,uid,when,evidence,this.threadId);
     omitPendingHpWrite(enemy);
     this.started=true;beginEnemyHook(label);
     recordEnemyFinish(when,label,evidence,atomicWriter);
    }catch(e){enemyStateUnknown=true;}
   },
   onLeave(){
    if(this.started)endEnemyHook(label);
   }
  }));
  if(enemyStateMethods.trapFinish){
   const label='Entity.OnFinish';
   try{
    installed.push(registerProbeHook(enemyStateMethods.trapFinish,{arkdpsName:label,
     onEnter(args){
      if(stopped||fatal)return;
      try{
       const trap=args[0];
       if(trap.isNull()||isEnemy(trap)||!stageTrapId(trap))return;
       atomicObserveTargetActivity(trap.toString(),'post_finish_repeated');
       const uid=trap.add(0x18).readU32(),reason=args[1].toInt32();
       if(!reason||trap.add(0x158).readS32()!==reason)return;
       const when=time();
       refreshEnemyEntryFrame(when.frame);
       const evidence={...enemyIdentity(trap,uid),finish_reason:reason};
       includeEnemyHp(evidence,trap);
       const atomicWriter=atomicClosePendingHpWriter(trap,uid,when,evidence,this.threadId);
       omitPendingHpWrite(trap);
       this.started=true;beginEnemyHook(label);
       recordEnemyFinish(when,label,evidence,atomicWriter);
      }catch(e){/* Optional stage-object evidence is independent of enemy coverage. */}
     },
     onLeave(){
      if(this.started)endEnemyHook(label);
     }
    }));
   }catch(e){cfg.stageObjectFinishError=String(e);}
  }
  hooks.push(...installed);
  enemyStateReady=true;
 }catch(e){
  for(const hook of installed)hook.detach();
  enemyMaxHpReady=false;
  cfg.enemyStateError=String(e);
 }
}
const SKILL_START_METHODS=new Set(['OnSkillStart','SwitchToSkillState','OnSkillCastSucceed','OnToggleSkillStart','OnSkillRetriggered']);
const SKILL_END_METHODS=new Set(['OnSkillFinish','SwitchOutFromSkillState','OnAfterSkill']);
function skillIdentity(charPtr,skillPtr){
 try{
  const sk=(skillPtr&&!skillPtr.isNull())?skillPtr:charPtr.add(skillF.charSkill).readPointer();
  if(!sk||sk.isNull())return {};
  const data=sk.add(skillF.data).readPointer();
  if(!data||data.isNull())return {};
  const key=str(data.add(skillF.prefab).readPointer());
  const id=str(data.add(skillF.id).readPointer());
  const name=str(data.add(skillF.name).readPointer());
  return {skill_key:key||id||null,skill_id:id||null,skill_name:name||null};
 }catch(e){return {};}
}
function verifiedSourceInstance(scope){
 if(!enemyEntryConfig&&!characterLifecycleMethods)return null;
 try{
  const p=scope.nativeModifierSource,uid=scope.nativeSourceInstanceUid;
  if(!p||p.isNull()||!Number.isSafeInteger(uid)||uid<=0||p.add(0x18).readU32()!==uid
    ||entityId(p)!==scope.source||sourceCharacterUid(p,scope.source)!==scope.sourceCharacterUid)return null;
  return uid;
 }catch(e){return null;}
}
function beginCharacterLifecycle(actor){
 try{
 if(!characterLifecycleMethods||!actor||actor.isNull()||!actor.readPointer().equals(characterLifecycleMethods.character))return null;
 const source=entityId(actor),uid=sourceCharacterUid(actor,source),instance=actor.add(0x18).readU32();
 if(!source?.startsWith('char_')||!uid||!instance)return null;
 const when=time(),fixed=captureClockFixed().toString();
 if(captureClockFrame()!==when.frame)return null;
 return {actor,source,uid,instance,when,fixed};
 }catch(e){return null;}
}
function endCharacterLifecycle(start,end){
 const current=beginCharacterLifecycle(start.actor);
 if(!current||!sameMitigationTime(start.when,end)||!sameMitigationTime(current.when,end)||current.fixed!==start.fixed
    ||current.source!==start.source||current.uid!==start.uid||current.instance!==start.instance)return null;
 return {version:1,instance_uid:current.instance,data_uid:current.uid,frame:end.frame,game_time:end.game_time,fixed:current.fixed};
}
function installCharacterBornHook(){
 if(!characterLifecycleMethods)return;
 const label='Character.Born';
 try{
 const hook=registerProbeHook(characterLifecycleMethods.born,{arkdpsName:label,
  onEnter(args){
   if(stopped||fatal)return;
   // Born may allocate instanceUid inside the call. Capture receiver/data and the raw clock first.
   if(!args[0].readPointer().equals(characterLifecycleMethods.character))return;
   if(args[0].add(0x25).readU8()!==0)return;
   this.started=true;beginEnemyHook(label);this.actor=args[0];this.when=time();
   this.fixed=captureClockFixed().toString();this.source=entityId(this.actor);
   this.uid=sourceCharacterUid(this.actor,this.source);
  },
  onLeave(){if(!this.started)return;try{
   const end=time(),identity=beginCharacterLifecycle(this.actor);
   if(!identity||!this.uid||identity.uid!==this.uid||identity.source!==this.source||!sameMitigationTime(this.when,end)
      ||identity.fixed!==this.fixed||this.actor.add(0x25).readU8()!==1||this.actor.add(0x26).readU8()!==0)return;
   const proof=endCharacterLifecycle(identity,end);if(!proof)return;
   record(identity.source,'character_born',0,end,{method:'Character.Born'},
    {source_instance_uid:identity.instance,actor_lifecycle:{...proof,state:'born'}},identity.uid);
  }finally{endEnemyHook(label);}}
 });hooks.push(hook);characterLifecycleBornReady=true;
 }catch(e){cfg.characterLifecycleError=String(e);}
}
function nativeSkillCastIdentity(skill,observation=null){
 const config=skillCastStateMethods;
 if(!config||!skill||skill.isNull())return null;
 const klass=skill.readPointer();
 if(klass.isNull()||!config.assignable(config.basicSkill,klass))return null;
 const owner=skill.add(skillF.owner).readPointer();
 if(owner.isNull())return null;
 const ownerClass=owner.readPointer();
 if(ownerClass.isNull())return null;
 // Only Entity/BObject receivers have the verified id/instance UID layout.
 // Classify a known foreign owner before requiring player Character fields.
 if(!config.assignable(config.entity,ownerClass)||!config.assignable(config.bObject,ownerClass))return null;
 const source=entityId(owner);
 if(!source.startsWith('char_'))return null;
 if(observation)observation.confirmedLocal=true;
 if(!ownerClass.equals(config.character)||!owner.add(skillF.charSkill).readPointer().equals(skill))throw new Error('native skill owner/current skill mismatch');
 const ownerUid=owner.add(0x18).readU32(),data=owner.add(characterDataOffset).readPointer();
 if(!ownerUid||data.isNull()||!data.readPointer().equals(config.characterData))throw new Error('native skill character identity unavailable');
 const sourceUid=data.add(0x6c).readU32(),skillData=skill.add(skillF.data).readPointer();
 if(!sourceUid||skillData.isNull()||!skillData.readPointer().equals(config.skillData))throw new Error('native skill data identity unavailable');
 const info=skillIdentity(owner,skill);
 if(!info.skill_key)throw new Error('native skill key unavailable');
 return {skill,klass,owner,ownerUid,data,sourceUid,skillData,source,info};
}
function sameNativeSkillCastIdentity(a,b){
 return a&&b&&a.skill.equals(b.skill)&&a.klass.equals(b.klass)&&a.owner.equals(b.owner)
  &&a.ownerUid===b.ownerUid&&a.data.equals(b.data)&&a.sourceUid===b.sourceUid
  &&a.skillData.equals(b.skillData)&&a.source===b.source
  &&a.info.skill_key===b.info.skill_key&&a.info.skill_id===b.info.skill_id;
}
function nativeSkillCastParent(actor,skill,thread){
 const stack=nativeSkillCastCalls.get(thread),parent=stack?.[stack.length-1];
 if(!parent||!parent.identity||!parent.identity.owner.equals(actor)||skill&&!parent.identity.skill.equals(skill))return null;
 return parent;
}
function installSkillCastStateHook(){
 if(!skillCastStateMethods)return;
 const label='BasicSkill.OnCastFinish';
 try{
  const hook=registerProbeHook(skillCastStateMethods.address,{
   arkdpsName:label,
   onEnter(args){
    if(stopped||fatal)return;
    this.started=true;beginEnemyHook(label);
    try{this.skill=args[0];this.identity=nativeSkillCastIdentity(this.skill,this);
     if(!this.identity)return;
     this.fixed=captureClockFixed().toString();this.when=time();
     if(captureClockFrame()!==this.when.frame||captureClockFixed().toString()!==this.fixed)throw new Error('unstable native skill entry clock');
     this.reason=args[2].toInt32();this.invocation=++nativeSkillCastInvocation;this.tid=this.threadId;
     if(!Number.isSafeInteger(this.invocation))throw new Error('native skill invocation exhausted');
     let stack=nativeSkillCastCalls.get(this.tid);if(!stack){stack=[];nativeSkillCastCalls.set(this.tid,stack);}stack.push(this);
    }
    catch(e){this.invalid=true;if(this.confirmedLocal)skillUnknown=true;}
   },
   onLeave(){
    if(!this.started)return;
    try{
     if(this.invalid||!this.identity)return;
     const end=time(),current=nativeSkillCastIdentity(this.skill);
     if(!sameMitigationTime(this.when,end)||!sameNativeSkillCastIdentity(this.identity,current))throw new Error('native skill state identity/clock changed');
     const wait=this.skill.add(skillCastStateMethods.wait).readU8();
     if(wait!==0&&wait!==1)throw new Error('invalid native skill wait Boolean');
     if(captureClockFrame()!==end.frame||captureClockFixed().toString()!==this.fixed)throw new Error('native skill fixed clock changed');
     record(current.source,'skill_end',1,end,{method:label},
      {...current.info,skill_reason:this.reason,skill_wait_for_end:wait===1,source_instance_uid:current.ownerUid,skill_cast_invocation:this.invocation},current.sourceUid);
    }catch(e){if(this.confirmedLocal)skillUnknown=true;}
    finally{
     if(this.invocation){const stack=nativeSkillCastCalls.get(this.tid);if(stack?.[stack.length-1]===this)stack.pop();else skillUnknown=true;
      if(!stack?.length)nativeSkillCastCalls.delete(this.tid);}
     endEnemyHook(label);
    }
   }
  });
  hooks.push(hook);skillCastStateReady=true;
 }catch(e){cfg.skillCastStateError=String(e);}
}
function shouldObserveCallback({owner,name,address}){
 if(atomicHitEvidence&&owner==='Entity'&&name==='OnAfterOutputDamage'&&!outputObserverAvailable)return false;
 if(owner==='BlockDamage'&&name==='Execute')return atomicHpMain&&atomicShieldCopyMethod!==null&&ptr(address).equals(atomicShieldCopyMethod);
 if(owner==='Entity'&&['ApplyModifier','OnAfterOutputDamage'].includes(name)
    ||owner==='Unit'&&name==='OnTakeDamage'
    ||owner==='Buff'&&name==='OnTakeDamage'
    ||owner==='BlockDamage'&&name==='_AssignDynamicVar'
    ||owner==='Character'||owner==='BattleController'&&name==='OnCharacterFinished')return true;
 return atomicShieldTotal&&owner==='Entity'&&name==='OnTakeDamage'||traceHpContext&&(owner==='Entity'&&name==='OnTakeDamage'
   ||owner==='Unit'&&name==='OnAfterOutputDamage');
}
for(const m of cfg.methods.filter(shouldObserveCallback)){
 hooks.push(registerProbeHook(ptr(m.address),{
  arkdpsName:m.owner+'.'+m.name,
  ...(m.owner==='Buff'&&m.name==='OnTakeDamage'&&atomicHpMain&&!atomicShieldTotal&&probeAdapter.buffLeafMode
   ?{arkdpsBuffLeaf:atomicShieldBuffLeaf}:{}),
  onEnter(args){
   active++;epoch++;this.callbackEpoch=epoch;this.started=true;this.name=m.owner+'.'+m.name;this.tid=this.threadId;
   if(atomicShieldTotal){
    const role={'Entity.ApplyModifier':'apply','Buff.OnTakeDamage':'buff','BlockDamage.Execute':'block','BlockDamage._AssignDynamicVar':'assign','Unit.OnTakeDamage':'unit','Entity.OnTakeDamage':'entity'}[this.name];
    if(role){if(atomicDiagnostics&&role==='apply')this.shieldTraceOpeningArgs=[args[0],args[1]];atomicShieldTraceEnter(this,args,role);}
   }
   activeHooks.set(this.name,(activeHooks.get(this.name)||0)+1);
   if(this.name==='Entity.ApplyModifier'){
    if(atomicHpMain)for(const parent of atomicShieldBuffScopes.get(this.tid)??[])
     if(parent.active)atomicShieldCopyReject(parent,'intervening_modifier',this);
    let raw=activeApplyScopes.get(this.tid);
    if(raw){
     // The independent-writer certificate requires an unnested raw call,
     // including foreign/unknown calls absent from the money stack.
     if(!atomicHitEvidence){this.hpWriterUncertain=true;for(const parent of raw)parent.hpWriterUncertain=true;}
     else if(raw.at(-1)?.hitReference)raw.at(-1).hitReference.nested=true;
    }else{raw=[];activeApplyScopes.set(this.tid,raw);}
    raw.push(this);
   }else if(atomicHitEvidence&&(this.name==='Unit.OnTakeDamage'||this.name==='BlockDamage.Execute'||
                                this.name==='BlockDamage._AssignDynamicVar')){
    // Count attempts before any filtering, clock checks or identity reads.
    // An unreadable additional call is not evidence for zero absorption.
    const ref=activeApplyScopes.get(this.tid)?.at(-1)?.hitReference;
    if(ref){
     if(this.name==='Unit.OnTakeDamage')ref.unitAttempts++;
     else try{hitReferenceBlock(ref,this,args);}catch(_){ref.unmatched=true;}
    }
   }
   try{
    if(this.name==='BattleController.OnCharacterFinished'){
     this.skillEnd=true;
     this.source=entityId(args[1]);
     // A deployable's removal does not end its owner's skill.
     if(!this.source.startsWith('char_')){this.ignore=true;return;}
     this.sourceCharacterUid=sourceCharacterUid(args[1],this.source);
     this.lifecycle=beginCharacterLifecycle(args[1]);
     this.skillReason=args[2].toInt32();
     return;
    }
    if(this.name.startsWith('Character.')){
     const method=this.name.slice('Character.'.length);
     if(SKILL_START_METHODS.has(method)||SKILL_END_METHODS.has(method)){
      this.skillStart=SKILL_START_METHODS.has(method);this.skillEnd=!this.skillStart;
      try{
       this.source=entityId(args[0]);
       this.sourceCharacterUid=sourceCharacterUid(args[0],this.source);
       this.lifecycle=beginCharacterLifecycle(args[0]);
       this.nativeCastParent=method!=='OnAfterSkill'||skillCastStateMethods&&ptr(m.address).equals(skillCastStateMethods.afterSkill)
        ?nativeSkillCastParent(args[0],method==='OnAfterSkill'?args[1]:null,this.tid):null;
       this.skill=skillIdentity(args[0],method==='OnAfterSkill'?args[1]:null);
       this.skillReason=(method==='OnAfterSkill'&&args[2])?args[2].toInt32():null;
      }catch(e){skillUnknown=true;this.ignore=true;}
      return;
     }
    }
    // Nested modifier bookkeeping compares the clock and settlement generation.
    // The published hit receives its own freshly verified scope at settlement.
    this.when=time(false,false);
    if(atomicShieldTotal){
     const descriptor=atomicShieldTotalMethods?.hooks.find(h=>h.existing===this.name);
     if(descriptor)try{atomicShieldTotalRole(this,args,descriptor);}
      catch(error){atomicShieldTotalCaught(atomicShieldTotalCurrent(this.tid),error,descriptor.role);}
    }
    if(this.name==='Buff.OnTakeDamage'){
     atomicShieldBuffEnter(this,args);
     atomicShieldTotalBuffEnter(this,args);
     const s=stacks.get(this.tid)||[];s.push(args[0]);stacks.set(this.tid,s);this.pushed=true;return;
    }
    if(this.name==='BlockDamage.Execute'){this.shieldCopyExecute=true;atomicShieldExecuteEnter(this,args);atomicShieldTotalExecuteEnter(this,args);return;}
    if(this.name==='BlockDamage._AssignDynamicVar'&&atomicHpMain&&atomicShieldCopyAssignEnter(this,args))return;
    if(this.name.endsWith('.OnAfterOutputDamage')){
     // args[0] is the hidden IL2CPP `this` receiver; modifier is args[1].
     this.mod=args[1];
     try{this.target=this.mod.add(0x10).readPointer();if(traceHpContext)this.hpBefore=targetHp(this.target);}catch(e){this.target=null;this.hpBefore=null;}
     captureSettlementDomain(this);
     try{
      if(!atomicUseSourceReference(this,this.mod)){
      const source=this.mod.readPointer();
      this.nativeModifierSource=source;
      this.nativeSourceInstanceUid=(!enemyEntryConfig&&!characterLifecycleMethods)||source.isNull()?null:source.add(0x18).readU32();
      this.source=source.isNull()?null:entityId(source);
      this.sourceCharacterUid=sourceCharacterUid(source,this.source);
      }
     }catch(e){this.source=null;this.sourceReadFailed=true;}
     // An independently observed source form or token host needs a same-scope return.
     if(this.sourceCharacterUid&&this.source?.startsWith('token_'))stampEventScope(this.when);
     if(this.sourceCharacterUid&&this.source==='char_002_amiya')beginAutoCharacterForm(this);
     if(!atomicHitEvidence||traceHpContext){
      try{this.amount=fp(this.mod.add(0x30));}catch(e){this.amount=null;}
      try{this.real=fp(this.mod.add(0x48));}catch(e){this.real=null;}
     }
     this.modifierScope=damageModifier(this.tid,this.mod);
     atomicBindHpSource(this,this.modifierScope);
     if(this.modifierScope)observeSettlementDomain(this.modifierScope,this.settlementDomainEntry);
     traceModifierPhase(this,'enter');
     if(this.name==='Entity.OnAfterOutputDamage'&&enemyDamageReady){
      if(this.sourceReadFailed)noteSettlementProofGap(this,this.when,'missing output source identity');
      if(this.source&&own(this.source)){
       if(this.modifierScope?.mitigationModifierReused){
        noteSettlementProofGap(this.modifierScope||this,this.when,'reused output modifier');
       }else if(atomicHitEvidence){
        // An output without an Apply owner is a coverage gap. It cannot
        // supply an original or be attached to a nearby hit.
        if(!this.modifierScope&&settlementScopeQualification(this,this.when)!=='outside')
         markDamageSettlementUnknown(this.when,'output has no ledger owner',this);
       }else if(!matchOutputSettlement(this,this.modifierScope,this.nativeModifierSource))
        damageSettlement(this,this.target,this.real,this.when);
      }
     }
     return;
    }
    if(this.name==='Entity.OnTakeDamage'||this.name==='Unit.OnTakeDamage'){
     // Signature: OnTakeDamage(Modifier& modifier, bool force), invoked on the
     // target entity. args[0] is hidden `this`; modifier is args[1].
     // Keep target/HP even if the source identity read fails; never discard
     // the whole target-side evidence for that reason.
     this.receiver=args[0];this.mod=args[1];
     const sourceOwner=atomicSourceReferenceEnabled()?damageModifier(this.tid,this.mod):null;
     try{
      this.target=this.receiver&&!this.receiver.isNull()?this.receiver:this.mod.add(0x10).readPointer();
      this.hpBefore=targetHp(this.target);
     }catch(e){atomicBindHpSource(this,sourceOwner);this.ignore=true;return;}
     try{
      if(!atomicUseSourceReference(this,this.mod)){
      const source=this.mod.readPointer();
      this.source=entityId(source);
      this.sourceCharacterUid=sourceCharacterUid(source,this.source);
      }
     }catch(e){this.source=null;}
     atomicBindHpSource(this,sourceOwner);
     try{this.amount=fp(this.mod.add(0x30));}catch(e){this.amount=null;}
     if(traceHpContext)try{this.real=fp(this.mod.add(0x48));}catch(e){this.real=null;}
     if(this.name==='Unit.OnTakeDamage'&&this.source){
      const scope=atomicSourceReferenceEnabled()?sourceOwner:damageModifier(this.tid,this.mod);
      this.modifierScope=scope;
      if(scope)observeSettlementDomain(scope,readSettlementDomain(this.target,this.mod,this.when));
      if(scope&&scope.source===this.source&&sameMitigationTime(scope.when,this.when)){
       if(!scope.target?.equals(this.target)){
        const unique=!scope.targetHit&&!scope.targetHitAmbiguous&&!scope.targetCallbackMismatch;
        // This receiver is a real callback observation, but cannot certify the
        // parent's different Modifier target. Keep descriptive entry values;
        // never borrow its pointer from a later parent replay lease.
        scope.targetCallbackMismatch=unique?{target:targetKey(this.target),
         target_instance:this.target.toString()}:{target:null,target_instance:null};
        scope.targetHitAmbiguous=true;scope.targetCommitRejected=true;
       }else if(scope.targetHit||scope.targetCallbackMismatch){
        scope.targetHitAmbiguous=true;
        if(scope.targetCallbackMismatch)scope.targetCallbackMismatch={target:null,target_instance:null};
       }
       else{
        scope.targetHit={target:this.target,hpBefore:this.hpBefore,uid:damageTargetUid(this.target)};
        beginTargetSettlement(this,scope);
       }
      }
     }
     traceModifierPhase(this,'enter');
     return;
    }
    if(this.name==='Entity.ApplyModifier'){
     this.nativeScopeKey=nativeAutoStage?.enabled?(nativeAutoEffective?.scope_key??null):undefined;
     this.mod=args[1];
     try{this.target=this.mod.add(0x10).readPointer();this.hpBefore=targetHp(this.target);}catch(e){this.target=null;this.hpBefore=null;}
     captureSettlementDomain(this);
     observeNestedTargetSettlement(this);
     try{
      if(!atomicUseSourceReference(this,this.mod)){
      const source=this.mod.readPointer();
      this.nativeModifierSource=source;
      this.nativeSourceInstanceUid=(!enemyEntryConfig&&!characterLifecycleMethods)||source.isNull()?null:source.add(0x18).readU32();
      this.nativeSourceNull=source.isNull();
      this.source=this.nativeSourceNull?null:entityId(source);
      this.sourceCharacterUid=sourceCharacterUid(source,this.source);
      }
    }catch(e){this.source=null;this.sourceReadFailed=true;}
     // An independently observed source form or token host needs a same-scope return.
     if(this.sourceCharacterUid&&this.source?.startsWith('token_'))stampEventScope(this.when);
     if(this.sourceCharacterUid&&this.source==='char_002_amiya')beginAutoCharacterForm(this);
    if(enemyDamageReady&&this.sourceReadFailed)
     noteSettlementProofGap(this,this.when,'missing modifier source identity');
    if(enemyDamageReady&&this.nativeSourceNull){
      try{
       if(this.mod.add(0x68).readS32()===5)this.burstTarget=enemyDamageIdentity(this.target);
      }catch(e){/* An unverified target only affects an actual settlement. */}
     }
     if(this.sourceReferenceUnknown){this.sourceEndpointUid=damageTargetUid(this.target);this.sourceEndpointId=targetKey(this.target);}
     if((this.source&&own(this.source))||this.sourceReferenceUnknown||
        (this.nativeSourceNull&&this.mod.add(0x68).readS32()===5)){
      const unknownParent=this.sourceReferenceUnknown&&(activeApplyScopes.get(this.tid)?.length??0)>0;
      enterModifier(this);
      const type=this.mod.add(0x68).readS32();
      if(probeAdapter.directHealingProof&&type===4&&this.target&&!this.target.isNull())
       this.healingTarget={id:targetKey(this.target),uid:damageTargetUid(this.target)};
      if(enemyDamageReady&&[1,2,3,5].includes(type))this.settlementTargetUid=damageTargetUid(this.target);
      captureSettlementAnchor(this,type);
      captureSettlementIssueSource(this);
      try{captureMitigation(this,this.mod.readPointer());}catch(e){/* Existing damage remains observable. */}
      if(type===5)this.elementalTargetUid=this.settlementTargetUid??damageTargetUid(this.target);
      // Declare attribution context only; HP/shield flow is booked by setters.
      if(type!==4&&(!this.sourceReferenceUnknown||unknownParent))atomicFrameEnter(this,this.hpBefore,NaN,this.tid,type);
      if(this.source&&this.target&&!this.target.isNull()&&this.mod.add(0x60).readS32()===5&&
         type===0){
       this.elementalBarTarget={pointer:this.target,uid:null};
       try{
        this.elementalBarTarget.uid=this.target.add(0x18).readU32();
        const birth=enemyBirthProofs.get(this.elementalBarTarget.uid);
        if(birth&&birth.target_instance===this.target.toString()&&birth.klass===this.target.readPointer().toString()
           &&birth.target===entityId(this.target)&&this.callbackEpoch>birth.epoch_after_born&&sameNativeEventScope(birth,this.when))
         this.elementalBarBirthReturn={version:1,sequence_after_born:birth.sequence_after_born,
          epoch_after_born:birth.epoch_after_born,modifier_enter_epoch:this.callbackEpoch};
       }catch(e){/* The normal bar record still has its target pointer. */}
      }
     }
     traceModifierPhase(this,'enter');
     return;
    }
    this.bb=args[1];this.shieldModifierRef=args[2];
    try{this.damageTarget=this.shieldModifierRef.add(0x10).readPointer();}catch(e){this.damageTarget=null;}
    this.shieldScope=enemyDamageReady?shieldModifier(this.tid,this.shieldModifierRef,this.damageTarget,this.when):null;
    const s=stacks.get(this.tid)||[];
    if(!s.length){
     shieldUnknown=true;markShieldUnknown(this.when.frame,null,this.when.settlementScope);
     if(enemyDamageReady)markUnmatchedShield(this.tid,this.shieldModifierRef,this.damageTarget,this.when);
     this.ignore=true;return;
    }
    this.buff=buff(s[s.length-1]);
    if(enemyDamageReady&&!this.shieldScope&&this.buff.hasShield===1)
     markUnmatchedShield(this.tid,this.shieldModifierRef,this.damageTarget,this.when);
    if(this.shieldScope&&this.buff.hasShield===1){
     this.before=dynamic(this.bb);this.amount=fixedArg(args[4]);this.incoming=fp(this.shieldModifierRef.add(0x30));
     if([this.before,this.amount,this.incoming].every(value=>Number.isFinite(value)&&value>=0)&&
        this.amount<=this.incoming+0.01&&this.amount<=this.before+0.01)
      this.settlementShield=true;
     else this.shieldScope.numericShieldUnknown=true;
    }
    atomicShieldComponentBegin(this,s[s.length-1]);
    try{this.source=entityId(this.buff.source);}catch(e){this.source=null;}
    // A non-player shield still absorbs damage dealt to that target, so the
    // hit's overkill cannot claim the absorbed part as its own excess.
    if(!own(this.source)){
     if(!this.source)shieldUnknown=true;
     markShieldUnknown(this.when.frame,this.damageTarget,this.when.settlementScope);this.ignore=!this.settlementShield;return;
    }
    if(this.buff.hasShield!==1||!['shining_s_2','catsld_t_1[core]'].includes(this.buff.key)){shieldUnknown=true;markShieldUnknown(this.when.frame,this.damageTarget,this.when.settlementScope);this.ignore=!this.settlementShield;return;}
    this.legacyShield=true;
    this.sourceCharacterUid=sourceCharacterUid(this.buff.source,this.source);
    if(!this.settlementShield){this.before=dynamic(this.bb);this.amount=fixedArg(args[4]);this.incoming=fp(args[2].add(0x30));}
    if(!Number.isFinite(this.before)||this.before<0||!Number.isFinite(this.incoming)||this.incoming<0){shieldUnknown=true;markShieldUnknown(this.when.frame,this.damageTarget,this.when.settlementScope);this.ignore=true;return;}
   }catch(e){
    if(this.skillStart||this.skillEnd){skillUnknown=true;}
    else if(this.name==='Entity.ApplyModifier'){if(this.source&&own(this.source))unknownSources.add(this.source);else{skippedUnattributed++;}}
    else{
     shieldUnknown=true;markShieldUnknown(this.when?this.when.frame:null,this.damageTarget,this.when?.settlementScope);
     if(enemyDamageReady&&this.shieldModifierRef&&this.when)
      markUnmatchedShield(this.tid,this.shieldModifierRef,this.damageTarget,this.when);
    }
    this.ignore=true;
   }
  },
  onLeave(result){
   atomicShieldTraceLeave(this,result);
   let endStamp;
   try{
    if(this.pushed){
     try{
      // A stack-only Buff pop has no leave clock outside a publication.
      // Only active shield observers own closing witnesses.
      if(this.atomicShieldBuff)atomicShieldBuffExit(this,time(false,false));
      if(this.totalBuffEntered)atomicShieldTotalBuffExit(this);
     }
     finally{
      atomicShieldBuffAbort(this);
      const s=stacks.get(this.tid);s.pop();if(!s.length)stacks.delete(this.tid);
     }
     return;
    }
    if((this.tracksModifier||this.atomicSourceOwner)&&atomicSourceReferenceEnabled()){
     atomicCloseHpSource(this);
    }
    if(this.ignore&&this.name!=='Entity.ApplyModifier')return;
    const end=endStamp=time();
    if(this.name==='Entity.ApplyModifier')atomicSourceEndpoint(this,end);
    if(this.totalEntered)atomicShieldTotalRoleExit(this,result);
    if(atomicHpMain&&this.name==='Entity.ApplyModifier'&&this.tracksModifier)this.atomicHpReturn=end;
    // Unwind the shield role even when this callback contradicted the owner.
    // No target/output fallback may attribute a hit to either identity.
    if(this.atomicSourceConflict||this.atomicSourceOwner?.atomicSourceConflict)return;
    if(atomicHitEvidence){
     if(this.hitReferenceBlock)this.hitReferenceBlock.close=hitReferenceBits(this.shieldModifierRef);
     if(this.hitReferenceAssign)this.hitReferenceAssign.assignClose=hitReferenceBits(this.shieldModifierRef);
    }
    if(this.shieldCopyExecute){atomicShieldExecuteExit(this,end);atomicShieldTotalExecuteExit(this,end,result);return;}
    if(this.shieldCopyAssign){atomicShieldCopyAssignExit(this,end);return;}
    if(this.skillStart||this.skillEnd){
     if(this.ignore)return;
     if(!this.source){skillUnknown=true;return;}
     const info=this.skill||{};
     const evidence={skill_key:info.skill_key||null,skill_id:info.skill_id||null,skill_name:info.skill_name||null};
     if(this.skillEnd)evidence.skill_reason=this.skillReason;
     const parent=this.nativeCastParent;
     if(parent&&parent.identity.source===this.source&&parent.identity.sourceUid===this.sourceCharacterUid
        &&sameMitigationTime(parent.when,end)&&nativeSkillCastCalls.get(parent.tid)?.includes(parent)){
      evidence.source_instance_uid=parent.identity.ownerUid;
      if(['Character.OnAfterSkill','Character.OnSkillFinish','Character.SwitchOutFromSkillState'].includes(this.name))
       evidence.skill_cast_invocation=parent.invocation;
     }
     if(this.lifecycle){
      const identity=endCharacterLifecycle(this.lifecycle,end);
      if(identity){
       evidence.source_instance_uid=identity.instance_uid;
       if(this.name==='BattleController.OnCharacterFinished')evidence.actor_lifecycle={...identity,
        state:'finish',reason_type:'Torappu.Battle.Entity.FinishReason',reason:this.skillReason};
      }
     }
     try{record(this.source,this.skillStart?'skill_start':'skill_end',1,end,{method:this.name},evidence,this.sourceCharacterUid);}catch(e){skillUnknown=true;}
     return;
    }
     if(!sameMitigationTime(end,this.when))throw new Error('callback crossed frame');
    if(this.name==='Unit.OnTakeDamage')finishTargetSettlement(this,end);
    traceModifierPhase(this,'leave');
    if(this.name==='Entity.ApplyModifier'){
     traceNestedParents(this,'child_return');
     traceNestedParentFinal(this);
    }
    if(this.name.endsWith('.OnAfterOutputDamage')||this.name==='Entity.OnTakeDamage'||this.name==='Unit.OnTakeDamage'){
     if(this.ignore)return;
     if(!this.target||this.target.isNull())return;
     if(!atomicHitEvidence&&(!enemyDamageReady||this.modifierScope?.settlementDomainEntry?.kind!=='potential')&&this.name==='Unit.OnTakeDamage'&&this.source&&own(this.source)&&this.target&&!this.target.isNull()&&Number.isFinite(this.amount)){
      const targetKeyValue=targetKey(this.target)||this.target.toString();
      const shield=shieldContextUnknown(end.frame,this.target,end.settlementScope)?null:shieldTotal(end.frame,this.target,end.settlementScope);
      try{record(this.source,'hp_damage',this.amount,end,{method:this.name,type:this.mod.add(0x68).readS32(),target:this.mod.add(0x60).readS32()},{target:targetKeyValue,hp_before:this.hpBefore,shield_absorbed:shield,target_instance:this.target.toString(),target_type:this.mod.add(0x60).readS32(),damage_type:this.mod.add(0x68).readS32()},this.sourceCharacterUid);}catch(e){reportEventRecordFailure(e);}
     }
     const scope=this.modifierScope;
     if(!atomicHitEvidence&&this.name==='Entity.OnAfterOutputDamage'&&scope&&scope.targetHit
        &&!scope.targetHitAmbiguous&&scope.source===this.source
        &&scope.when.frame===end.frame&&scope.targetHit.target.equals(this.target)){
      if(scope.outputSeen)scope.outputAmbiguous=true;
      scope.outputSeen=true;
      const measured=overkillEvidence(this.mod,this.target,scope.targetHit.hpBefore,end.frame,null,end.settlementScope);
      const settled=measured||nonlethalSettlement(this.target,scope.targetHit.hpBefore,this.real,this.amount);
      if(settled&&Number.isFinite(this.amount)&&!scope.outputAmbiguous)
       scope.settlement={amount:this.amount,evidence:settled,method:this.name};
      if(measured)captureClosedOutputSettlement(scope,this,end,measured);
     }
     if(traceHpContext){
      const hpAfter=targetHp(this.target);
      recordHpContext({sequence:++hpSequence,hook:this.name,frame:end.frame,game_time:end.game_time,
       source:this.source||null,target:targetKey(this.target)||this.target.toString(),
       target_instance:this.target.toString(),modifier_instance:this.mod.toString(),amount:this.amount,
       real_delta:this.real,hp_before:this.hpBefore,hp_after:hpAfter,
       killed:hpAfter!==null&&hpAfter<=1e-6,
       target_type:this.mod.add(0x60).readS32(),damage_type:this.mod.add(0x68).readS32(),
       cancel_reason:this.mod.add(0x70).readS32()});
     }
     return;
    }
    if(this.name==='Entity.ApplyModifier'){
     const targetType=this.mod.add(0x60).readS32(),type=this.mod.add(0x68).readS32();
     const instance=this.target&&!this.target.isNull()?this.target.toString():null;
     const owned=this.source&&own(this.source);
     if(atomicHitEvidence&&[1,2,3,5].includes(type)){
      // Register before the legacy miss/death/parent and output branches.
      // The finally path closes even a failed or early-returning frame.
      if(this.tracksModifier)finalizeModifierSettlement(this,end);
      return;
     }
     const amount=fp(this.mod.add(0x30));
     if(owned&&type===0&&targetType===5){
      try{recordElementalBar(this,end,amount);}catch(e){reportEventRecordFailure(e);}
      return;
     }
     if(type===5){
      if(targetType!==0||(!owned&&!this.nativeSourceNull)||!mitigationTargetId(this.target))return;
      const evidence=overkillEvidence(this.mod,this.target,this.hpBefore,end.frame,null,end.settlementScope);
      if(this.nativeSourceNull&&evidence?.cancel_reason===0){
       try{recordTriggeringElementalBar(this,end);}catch(e){/* Unverified parent; keep the settlement. */}
      }
      if(evidence&&instance){
       evidence.target_instance=instance;
       let reduction;
       try{
        reduction=mitigationEvidence(this,type,amount);
        if(reduction)Object.assign(evidence,reduction);
       }catch(e){/* Missing formula evidence affects only mitigation. */}
       try{
        if(owned)settleDamage(this,this.target,end,amount,type,reduction,evidence);
        else settleSourcelessBurst(this,evidence,end,amount,reduction);
        if(!this.settlementRecordEmitted)record(owned?this.source:null,'elemental_burst',amount,end,{method:this.name,type,target:targetType},evidence,this.sourceCharacterUid);
        if(this.settlementRecord)try{
         rememberNestedChildSettlement(this,end,evidence);
         rememberNestedElementalKill(this,end,evidence);
        }catch(e){/* Independently verified burst remains queued. */}
        noteUnpairedSettlement(this,end,type,amount,evidence);
       }catch(e){reportEventRecordFailure(e);}
      }else{
       if(owned)settleDamage(this,this.target,end,amount,type);
       else settleSourcelessBurst(this,evidence,end,amount);
       if(amount>0&&fp(this.mod.add(0x48))!==0)bossDamageUnknown=true;
      }
      return;
     }
     if(!owned)return;
     if(targetType!==0)return;
     if(![1,2,3,4].includes(type)){unknownSources.add(this.source);engagementUnknownSources.add(this.source);return;}
     const kind=type===4?'healing':'damage';
     let damageInstance=instance,evidence=null;
     const proof={method:this.name,type,target:targetType};
     if(probeAdapter.directHealingProof&&kind==='healing')proof.direct_healing=directHealingProof(this,amount);
     if(kind==='damage'){
      if(this.targetCallbackMismatch){
       evidence={target:this.targetCallbackMismatch.target,
        target_instance:this.targetCallbackMismatch.target_instance,
        target_type:targetType,damage_type:type};
       noteSettlementProofGap(this,end,'target callback receiver differs from modifier target');
      }else{
      const hit=this.targetHitAmbiguous||this.outputAmbiguous?null:this.targetHit;
      const settlement=hit&&this.settlement;
      // Prefer the settled callback for this exact Modifier& and target. A
      // different hit or same-frame elemental bar cannot supply its HP.
      if(settlement&&settlement.amount===amount){
       evidence=settlement.evidence;
       damageInstance=hit.target.toString();
       proof.evidence_method=settlement.method;
      }else if(hit){
       evidence=overkillEvidence(this.mod,hit.target,hit.hpBefore,end.frame,null,end.settlementScope);
       damageInstance=hit.target.toString();
      }else{
       evidence=overkillEvidence(this.mod,this.target,this.hpBefore,end.frame,null,end.settlementScope);
      }
      if(!evidence){
       const target=hit?hit.target:this.target;
       if(target&&!target.isNull())evidence=nonlethalEvidence(target);
      }
      if(!evidence)try{evidence=damageSettledAfterNestedKill(this,end,amount);}catch(e){/* Keep the nominal settlement. */}
      const damageTarget=hit?hit.target:this.target;
      evidence={target:targetKey(damageTarget),target_instance:damageInstance,
       target_type:targetType,damage_type:type,...evidence};
      // Modifier.CancelReason.MISS can retain its nominal damage value. A
      // verified miss does not enter the native damage counter.
      const missed=evidence.cancel_reason===2&&evidence.shield_absorbed===0;
      if(evidence&&evidence.real_delta===0&&evidence.hp_before===evidence.hp_after
         &&!evidence.settled_after_nested_kill
         &&(evidence.hp_before===0&&evidence.killed||evidence.cancel_reason===1||missed)){
       this.settlementNoConsumption=true;
       rememberNestedNoConsumption(this,end,evidence);
       return;
      }
      if(evidence.cancel_reason===3&&verifiedZeroCancellation(this,hit,end,amount)){
       this.settlementNoConsumption=true;return;
      }
      let reduction;
      try{
       reduction=mitigationEvidence(this,type,amount);
       if(reduction)evidence=Object.assign(evidence||{},reduction);
      }catch(e){/* Missing formula evidence affects only mitigation. */}
      const targetEvidence=verifiedTargetSettlement(this,damageTarget,end,amount,type);
      if(targetEvidence){
       evidence={...evidence,...targetEvidence};
       proof.evidence_method='Unit.OnTakeDamage+Entity.ApplyModifier';
      }
      if(this.nestedParentSettlementProof)proof.nested_settlement=this.nestedParentSettlementProof;
      if(this.nestedElementalChainProof)proof.nested_elemental_chain=this.nestedElementalChainProof;
      settleDamage(this,damageTarget,end,amount,type,reduction,targetEvidence||
                   (evidence.settled_after_nested_kill||proof.evidence_method==='Entity.OnAfterOutputDamage'?evidence:null));
      }
     }
     if(kind==='damage'&&enemyDamageReady){
      finalizeModifierSettlement(this,end);
      if(this.settlementRecordEmitted){
       noteUnpairedSettlement(this,end,type,amount,evidence);
       return;
      }
      // This independent native observation has no certificate replacement.
      // Keep it with its existing quality failure/outside-domain semantics.
     }
     try{
      const instance=verifiedSourceInstance(this);if(instance)evidence={...evidence,source_instance_uid:instance};
      const event=record(this.source,kind,amount,end,proof,evidence,this.sourceCharacterUid);
      if(kind==='damage')noteUnpairedSettlement(this,end,type,amount,evidence);
     }catch(e){reportEventRecordFailure(e);}
    }else{
     const after=dynamic(this.bb);
     if(!Number.isFinite(after)||after<0||Math.abs(this.before-after-this.amount)>0.01){shieldUnknown=true;markShieldUnknown(this.when.frame,this.damageTarget,this.when.settlementScope);if(this.shieldScope)this.shieldScope.numericShieldUnknown=true;return;}
     atomicShieldComponentEnd(this,after,end);
     if(this.settlementShield){
      this.shieldScope.firstShieldIncoming??=this.incoming;
      this.shieldScope.numericShield=(this.shieldScope.numericShield||0)+this.amount;
      // The verified blackboard decrement is a real shield debit for this hit.
      atomicShieldWrite(this.damageTarget?this.damageTarget.toString():null,this.before,after,this.tid,this.shieldScope);
     }
     if(!this.legacyShield)return;
     try{record(this.source,'shield_absorbed',this.amount,end,{method:this.name,buff:this.buff.key,before:this.before,after,incoming:this.incoming},undefined,this.sourceCharacterUid);}catch(e){reportEventRecordFailure(e);}
     noteShield(this.when.frame,this.damageTarget,this.amount,this.when.settlementScope);
    }
   }catch(e){
    if(this.skillStart||this.skillEnd){skillUnknown=true;}
    else if(this.name==='Entity.ApplyModifier'){
     if(enemyDamageReady&&this.tracksModifier)
      noteSettlementProofGap(this,endStamp,'modifier callback could not verify final settlement');
     if(this.source)unknownSources.add(this.source);else{skippedUnattributed++;}
    }
    else{shieldUnknown=true;markShieldUnknown(this.when.frame,this.damageTarget,this.when?.settlementScope);if(this.shieldScope)this.shieldScope.numericShieldUnknown=true;}
   }finally{
    if(this.totalEntered&&!this.totalClosed)atomicShieldTotalFail(this.totalFrame,'tail_missing',this.totalDescriptor.role);
    if(this.totalBlockFrame&&!this.totalBlockClosed)atomicShieldTotalFail(this.totalBlockFrame,'block_unclosed','block');
    if(this.totalBuffEntered&&!this.totalBuffClosed)atomicShieldTotalFail(this.totalBuffFrame,'tail_missing','buff');
    atomicShieldComponentAbort(this);
    if(this.shieldCopyExecute&&this.shieldCopyParent?.active===this){
     atomicShieldCopyReject(this.shieldCopyParent,'execute_return_unavailable',this);this.shieldCopyParent.active=null;
    }
    if(this.name==='Entity.ApplyModifier'){
     const raw=activeApplyScopes.get(this.tid);
     const index=raw?.lastIndexOf(this)??-1;
     if(index>=0)raw.splice(index,1);
     if(raw?.length===0)activeApplyScopes.delete(this.tid);
    }
    if(this.tracksModifier){
     try{
      try{finalizeModifierSettlement(this,endStamp);}
      finally{if(this.atomicFrameId!==undefined)atomicFrameExit(this,endStamp);}
     }finally{if(atomicHpMain)this.atomicHpReturn=null;}
     leaveModifier(this);
    }
    if(this.started){active--;const left=(activeHooks.get(this.name)||1)-1;if(left>0)activeHooks.set(this.name,left);else activeHooks.delete(this.name);}
   }
  }
 }));
 if(characterLifecycleMethods&&m.owner==='BattleController'&&m.name==='OnCharacterFinished'
    &&ptr(m.address).equals(characterLifecycleMethods.finish))characterLifecycleFinishedReady=true;
}
installEnemyEntryHooks();
installCharacterBornHook();
installEnemyPhaseHook();
installEnemyStateHooks();
installMitigationHooks();
installSkillCastStateHook();
installAtomicShieldTotalHooks();
let terminalBoundary=null,terminalGeneration=0;
const terminalDiagnostics={destroy_entered:0,destroy_left:0,candidates:0,captured:0,rejected:0,invalidated:0,last_rejection:null,
 ...(atomicHpMain?{counter_attempts:0,counter_captured:0,counter_rejected:0,counter_last_rejection:null}:{})};
function terminalCounterQuality(){
 if(!atomicHpMain||typeof probeAdapter.terminalCounterReadiness!=='function')return {};
 return {terminal_counter_snapshot_version:1,terminal_counter_diagnostics:{version:1,...probeAdapter.terminalCounterReadiness(),
  attempts:terminalDiagnostics.counter_attempts,captured:terminalDiagnostics.counter_captured,
  rejected:terminalDiagnostics.counter_rejected,last_rejection:terminalDiagnostics.counter_last_rejection}};
}
function countTerminalDiagnostic(key){terminalDiagnostics[key]=Math.min(1000000,terminalDiagnostics[key]+1);}
function rejectTerminal(reason){countTerminalDiagnostic('rejected');terminalDiagnostics.last_rejection=reason;}
// IL2CPP class metadata is immutable for this attached process. Cache only
// its name, never object class pointers, owners, roots or gameplay fields.
const terminalClassNames=new Map();
function terminalClassName(klass){
 const key=klass.toString();
 if(terminalClassNames.has(key))return terminalClassNames.get(key);
 // A rejected live object can carry a class outside setup's metadata closure.
 // Its captured class word is enough to reject it; never borrow uncaptured
 // metadata merely to name it while validating a cold ownership root.
 if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()&&!immutableClassNames.has(key))return null;
 const name=className(klass);
 if(terminalClassNames.size<128)terminalClassNames.set(key,name);
 return name;
}
function terminalIdentity(controller,controllerClass,reject){
 if(controller.isNull())return reject?.('singleton_empty')??null;
 const nativeOffset=probeAdapter.nativeOffset??0x10;
 const captured=typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive();
 // The cold tree owns only the class word when its exact-type gate rejects.
 // Read that witness before asking for a block whose bytes require the gate.
 // Live adapters retain their single block read and validate its class below.
 let controllerFields=nativeOffset===0x10&&!captured?checkedNativeView(controller,0x18):null;
 const klass=controllerFields?ptr(controllerFields.getBigUint64(0,true).toString()):controller.readPointer();
 if(!klass.equals(controllerClass)){
  if(!reject)return null;
  let observed=null;
  try{if(!klass.isNull())observed=captured?immutableClassNames.get(klass.toString())??null:className(klass);
  }catch(e){/* The mismatch is already proved; diagnostics need no new reads. */}
  return reject('controller_class_mismatch',observed);
 }
 if(nativeOffset===0x10&&!controllerFields)controllerFields=checkedNativeView(controller,0x18);
 // Keep the class check on the block too; the preliminary captured class word
 // is not authority for any subsequently supplied block.
 if(controllerFields&&!ptr(controllerFields.getBigUint64(0,true).toString()).equals(controllerClass))
  return reject?.('controller_class_mismatch')??null;
 // Use the same two ownership references as the guarded native snapshot.
 const native=controllerFields?ptr(controllerFields.getBigUint64(0x10,true).toString()):controller.add(nativeOffset).readPointer();
 const logger=controller.add(probeAdapter.loggerOffset).readPointer();
 const level=controller.add(probeAdapter.levelOffset).readPointer();
 if(native.isNull())return reject?.('native_missing')??null;
 if(logger.isNull())return reject?.('logger_missing')??null;
 if(level.isNull())return reject?.('level_missing')??null;
 if(!native.add(probeAdapter.nativeOwnerOffset??0x28).readPointer().equals(controller))return reject?.('native_owner_mismatch')??null;
 const loggerFields=(probeAdapter.loggerOwnerOffset??0x18)===0x18&&(probeAdapter.statsOffset??0x30)===0x30?
  checkedNativeView(logger,0x38):null;
 const loggerClass=terminalClassName(loggerFields?ptr(loggerFields.getBigUint64(0,true).toString()):logger.readPointer());
 if(loggerClass!=='BattleLogger')return reject?.('logger_class_mismatch',loggerClass)??null;
 if(!(loggerFields?ptr(loggerFields.getBigUint64(0x18,true).toString()):logger.add(probeAdapter.loggerOwnerOffset??0x18).readPointer()).equals(controller))return reject?.('logger_owner_mismatch')??null;
 const levelClass=terminalClassName(level.readPointer());
 if(levelClass!=='LevelData')return reject?.('level_class_mismatch',levelClass)??null;
 const stats=loggerFields?ptr(loggerFields.getBigUint64(0x30,true).toString()):logger.add(probeAdapter.statsOffset??0x30).readPointer();
 if(stats.isNull())return reject?.('stats_missing')??null;
 const statsClass=terminalClassName(stats.readPointer());
 if(statsClass!=='BattleStats')return reject?.('stats_class_mismatch',statsClass)??null;
 return {controller:controller.toString(),native:native.toString(),logger:logger.toString(),
  stats:stats.toString(),level:level.toString()};
}
function currentTerminalBoundary(candidate=terminalBoundary){
 if(!candidate)return null;
 const reason=active?'callbacks_active':fatal?'fatal':stopped?'stopped':candidate.sequence!==sequence?'sequence_changed':
  candidate.epoch!==epoch?'epoch_changed':candidate.damage_settlement_scope!==damageSettlementScope?'settlement_scope_changed':null;
 if(reason){
  countTerminalDiagnostic('invalidated');terminalDiagnostics.last_rejection=reason;
  if(candidate===terminalBoundary)terminalBoundary=null;
  return null;
 }
 return candidate;
}
function installTerminalHooks(){
 if(!terminalMethods)return;
 try{
  hooks.push(registerProbeHook(terminalMethods.state,{arkdpsName:'BattleController.set_state',
   onEnter(args){
    probeAdapter.enterTerminalStateHook(this,args);
    const state=args[1].toInt32();
    this.nativeStateValue=state;this.nativeStateController=args[0];
    if(state===1||state===2){
// @research-hp:boundary-9

     terminalGeneration++;terminalBoundary=null;
      try{
       const identity=terminalIdentity(args[0],terminalMethods.controller);
       probeAdapter.observeTerminalState(args,state,identity);
       if(identity)observeDamageSettlementController(identity,{starting:true});
      }catch(e){/* The checked battle clock can still establish a new round. */}
    }
   },
   onLeave(){
    probeAdapter.leaveTerminalStateHook(this);
   }
  }));
  hooks.push(registerProbeHook(terminalMethods.destroy,{arkdpsName:'BattleController.Destroy',
   onEnter(args){
    countTerminalDiagnostic('destroy_entered');
    this.generation=++terminalGeneration;
    terminalBoundary=null;
    if(active||fatal||stopped){rejectTerminal(active?'callbacks_active':fatal?'fatal':'stopped');return;}
// @research-hp:boundary-10

    try{
     const identity=terminalIdentity(args[0],terminalMethods.controller),stamp=time(true);
     if(identity&&stamp){
      observeDamageSettlementController(identity);
      let binding=null;
      try{if(typeof probeAdapter.captureTerminalBinding==='function')binding=probeAdapter.captureTerminalBinding(identity,stamp);}
      catch(e){/* A missing tail binding must not erase the existing raw fence. */}
      this.boundary={...identity,...binding,frame:stamp.frame,game_time:stamp.game_time,sequence,epoch,active,
        damage_settlement_scope:stamp.settlementScope};
      countTerminalDiagnostic('candidates');
     }else rejectTerminal(!identity?'identity_unavailable':'clock_unstable');
    }catch(e){rejectTerminal('destroy_entry_unreadable');}
   },
   onLeave(){
    countTerminalDiagnostic('destroy_left');
    if(!this.boundary)return;
    if(this.generation!==terminalGeneration){rejectTerminal('generation_changed');return;}
    const candidate=currentTerminalBoundary(this.boundary);
    if(!candidate)return;
    try{
     const stamp=time(true);
     if(stamp?.frame===candidate.frame&&stamp.game_time===candidate.game_time&&
        stamp.settlementScope===candidate.damage_settlement_scope){
       let counters=null;
       if(atomicHpMain&&typeof probeAdapter.captureTerminalCounters==='function'){
        countTerminalDiagnostic('counter_attempts');
        try{counters=probeAdapter.captureTerminalCounters(candidate);}
        catch(e){terminalDiagnostics.counter_last_rejection=String(e?.message??e).slice(0,160);}
        if(counters){countTerminalDiagnostic('counter_captured');terminalDiagnostics.counter_last_rejection=null;}
        else{countTerminalDiagnostic('counter_rejected');terminalDiagnostics.counter_last_rejection??=
         probeAdapter.terminalCounterReadiness?.().setup_rejection??'counter_witness_unavailable';}
       }
       terminalBoundary=counters?{...candidate,terminal_counter_snapshot:counters}:candidate;
       countTerminalDiagnostic('captured');terminalDiagnostics.last_rejection=null;
      }else rejectTerminal('destroy_clock_changed');
    }catch(e){rejectTerminal('destroy_leave_unreadable');}
   }
  }));
 }catch(e){probeAdapter.terminalInstallFailed(e);}
}
installTerminalHooks();
const enemyStateError=cfg.enemyStateError||cfg.enemyPhaseError||cfg.enemyEntryError||null;
function enemyEntryQuality(frame){
 if(enemyEntryReady&&frame!==undefined)refreshEnemyEntryFrame(frame);
 return {...(!collectEnemyHpChanges?{enemy_hp_mode:'snapshots'}:{}),enemy_entry_ready:enemyEntryReady,enemy_entry_unknown:enemyEntryUnknown,
  enemy_phase_ready:enemyPhaseReady,enemy_phase_unknown:enemyPhaseUnknown,
  enemy_state_ready:enemyStateReady&&enemyPhaseReady,
  enemy_state_unknown:enemyStateUnknown||enemyPhaseUnknown||enemyEntryUnknown,
  enemy_state_error:enemyStateError,
  enemy_max_hp_ready:enemyMaxHpReady,enemy_max_hp_error:cfg.enemyMaxHpError||null,
  stage_object_finish_error:cfg.stageObjectFinishError||null};
}
function eventQuality(frame){
 return {quality_contract_version:1,
  autochess_round_start_ready:!!autoChessRoundResetMethod&&!cfg.autoChessRoundResetError,
  character_lifecycle_ready:characterLifecycleReady(),
  unknown_sources:[...unknownSources],engagement_unknown_sources:[...engagementUnknownSources],
  source_attribution_version:1,
  partial_damage_version:atomicHpMain?8:7,
  ...(atomicHpMain?{atomic_hp_settlement_version:atomicCommitVersion,atomic_hp_pending_frames:atomicHpPendingFrames,...atomicShieldCopyQuality(),...terminalCounterQuality()}:{}),
  ...(atomicShieldTotal?{atomic_shield_total_ready:atomicShieldTotalReady,atomic_shield_total_reason:cfg.atomicShieldTotalReason??null,
   atomic_shield_chain_ready:atomicShieldChainReady,atomic_shield_chain_reason:atomicShieldChainReason??atomicShieldTotalMethods?.chainReason??(atomicShieldChainReady?null:'readiness_unavailable'),
   atomic_source_reference_ready:!!atomicSourceReferenceClasses}:{}),
  ...(atomicHpCore?{atomic_source_reference_ready:!!atomicSourceReferenceClasses}:{}),
  ...(atomicSupportBatchAudit?{atomic_support_batch:atomicSupportBatchAudit}:{}),
  source_character_uid_ready:sourceCharacterClasses!==null,
  boss_damage_ready:true,boss_damage_unknown:bossDamageUnknown,
  shield_unknown:shieldUnknown,damage_unknown:damageUnknown,engagement_unknown:engagementUnknown,
  skill_unknown:skillUnknown||!cfg.skillReady,skill_ready:!skillUnknown&&cfg.skillReady,
  ...damageSettlementQuality(),...(atomicLedgerWire?atomicLedgerQuality():{}),
  // Global hook availability only; each hit still needs its own matched pair.
  mitigation_ready:mitigationReady,mitigation_unknown:!mitigationReady,mitigation_error:cfg.mitigationError||null,
  mitigation_diagnostics:mitigationDiagnostics(),...enemyEntryQuality(frame)};
}
function autoChessResetOwner(controller){
 const identity=currentNativeIdentity();
 if(!identity||identity.controller!==controller.toString())return null;
 const stageAddress=ptr(identity.level).add(probeAdapter.autoChessStageOffset??0x18);
 const stagePointer=stageAddress.readPointer(),stage=str(stagePointer);
 if(typeof stage!=='string'||!/AUTOCHESS/i.test(stage))return null;
 return {identity,stagePointer,stage};
}
function sameAutoChessResetOwner(left,right){
 return !!left&&!!right&&left.stage===right.stage&&left.stagePointer.equals(right.stagePointer)&&
  Object.keys(left.identity).every(key=>left.identity[key]===right.identity[key]);
}
function clearAutoChessRoundQuality(previousScope){
 if(damageSettlementScope===previousScope){
  resetDamageSettlementScope();
  damageSettlementStamp(0,0,false);
 }
 unknownSources.clear();engagementUnknownSources.clear();
 shieldUnknown=false;damageUnknown=false;engagementUnknown=false;skillUnknown=false;
 shieldByFrame.clear();shieldUnknownByFrame.clear();
 awaitingEnemyTile.clear();enemyBirthProofs.clear();enemyHealthPhases.clear();pendingEnemyRebirth.clear();enemyHpWrites.clear();
 enemyEntryFrame=0;enemyEntryUnknown=false;enemyPhaseUnknown=false;enemyStateUnknown=false;bossDamageUnknown=false;
}
function installAutoChessRoundResetHook(){
 if(!autoChessRoundResetMethod)return;
 const label='BattleController.ClearRunTimeData';
 const otherCallbacks=()=>active>0||(probeAdapter.pendingMarkCallbacks?.()??0)>1;
 try{
  hooks.push(registerProbeHook(autoChessRoundResetMethod,{arkdpsName:label,
   onEnter(args){
    if(!probeHooksReady||stopped||fatal)return;
    const unclaimed=autoChessUnclaimedZero;
    autoChessUnclaimedZero=null;
    const idle=!otherCallbacks();
    beginEnemyHook(label);this.roundResetStarted=true;
    if(!idle)return;
    try{
     const controller=args[0],owner=autoChessResetOwner(controller);
     if(!owner)return;
     // Preserve the exact Q32.32 value from time()'s existing opening block.
     // Number game_time cannot reconstruct every raw fixed-point bit.
     const bytes=captureRead('clock_open',()=>clock.readByteArray(12));
     if(bytes===null||bytes.byteLength!==12)throw new Error('callback clock unavailable');
     const view=new DataView(bytes),fixed=view.getBigInt64(4,true);
     const opening=validatedClockValues(view.getUint32(0,true),fixed,captureClockFrame(),true,false);
     if(!opening)return;
     let previous_clock={frame:opening.frame,game_time:opening.game_time,native_fixed_time:fixed.toString()};
     // The loader can reset in PREPARE, then StartGame finds the same zero.
     // Only a previously guarded zero with no intervening callback can carry
     // that start forward. A second clear cannot erase a first clear's gap.
     if(opening.frame===0&&opening.game_time===0&&epoch!==1){
      if(!sameAutoChessResetOwner(unclaimed,owner)||unclaimed.sequence!==sequence||unclaimed.epoch!==epoch-1||!unclaimed.previous_clock)return;
      previous_clock=unclaimed.previous_clock;
     }
     // A pending HP tail belongs to the old clock. Queue it before taking the
     // immutable per-round sequence origin, never at the new game clock.
// @research-hp:boundary-11

     this.roundReset={...owner,controller,sequence,epoch,previous_clock,settlementScope:damageSettlementScope};
    }catch(e){/* An unreadable opening owner cannot prove a new origin. */}
   },
   onLeave(){
    if(!this.roundResetStarted)return;
    endEnemyHook(label);
    const entry=this.roundReset;
    if(!entry||stopped||fatal||otherCallbacks()||sequence!==entry.sequence||epoch!==entry.epoch)return;
    try{
     if(captureClockFrame()!==0||captureClockFixed().toString()!=='0')return;
     const binding=nativeBinding(null,true),context=binding?.native_autochess_context;
     const closing=autoChessResetOwner(entry.controller);
     if(!sameAutoChessResetOwner(entry,closing)||otherCallbacks()||sequence!==entry.sequence||
        epoch!==entry.epoch||captureClockFrame()!==0||captureClockFixed().toString()!=='0')return;
     autoChessUnclaimedZero={...closing,sequence,epoch,previous_clock:entry.previous_clock};
     if(probeAdapter.moduleName==='GameAssembly.dll'&&context?.status==='available'&&
        context.verified_same_frame===true&&context.phase===3&&context.match_key&&
        binding.native_frame===0&&binding.native_fixed_time==='0'&&binding.native_stage_id===entry.stage&&
        Object.keys(entry.identity).every(key=>binding.native_identity?.[key]===entry.identity[key])){
      const {native_process_pid,native_generation,native_stage_id,native_identity}=binding;
      const {phase,round,scope_key,collection_mode,match_key}=context;
      autoChessUnclaimedZero.prepare={version:1,source_method:label,previous_clock:entry.previous_clock,
       frame:0,game_time:0,native_fixed_time:'0',sequence,epoch,active:0,native_process_pid,native_generation,
       native_stage_id,native_identity:{...native_identity},phase,round,scope_key,collection_mode,match_key};
     }
     if(!binding||context?.status!=='available'||context.verified_same_frame!==true||
        ![4,5,6].includes(context.phase)||binding.native_frame!==0||binding.native_fixed_time!=='0'||
        binding.native_stage_id!==entry.stage||Object.keys(entry.identity).some(key=>
          binding.native_identity[key]!==entry.identity[key])||sameAutoChessRoundStartBinding(autoChessRoundStart,binding))return;
     autoChessUnclaimedZero=null;
     clearAutoChessRoundQuality(entry.settlementScope);
     const {native_process_pid,native_generation,native_stage_id,native_identity,native_autochess_context,
            live_character_collection_empty,live_character_data_uids,lifecycle_baseline}=binding;
     autoChessRoundStart=JSON.parse(JSON.stringify({version:3,source_method:label,previous_clock:entry.previous_clock,
      frame:0,game_time:0,native_fixed_time:'0',sequence,epoch,active:0,native_process_pid,native_generation,
      native_stage_id,native_identity,native_autochess_context,quality:eventQuality(0),
      live_character_collection_empty,live_character_data_uids,...(lifecycle_baseline?{lifecycle_baseline}:{})}));
    }catch(e){/* The ordinary guarded sample remains available without the origin. */}
   }
  }));
 }catch(e){cfg.autoChessRoundResetError=String(e);}
}
installAutoChessRoundResetHook();
function captureControlStatus(){
 return {capture_pause_version:1,paused:capturePaused,revision:captureRevision,
  capture_generation:captureGeneration,sequence,epoch,active:Math.max(active,captureCallbacks),
  active_hooks:[...activeHooks.keys()],retry:false,error:fatal,stopped};
}
function resetCaptureContexts(reason='manual_capture_pause'){
 // Preserve every queued record and its old settlement provenance. Only state
 // that could bridge an unobserved interval is discarded at the new segment.
// @research-hp:boundary-12
 resetDamageSettlementScope();
 stacks.clear();atomicShieldBuffScopes.clear();nativeSkillCastCalls.clear();activeModifiers.clear();activeApplyScopes.clear();
 formulaScopes.clear();pendingFormulaDamage.clear();activeDamageFactories.clear();
 shieldByFrame.clear();shieldUnknownByFrame.clear();enemyHpWrites.clear();
 awaitingEnemyTile.clear();enemyBirthProofs.clear();enemyHealthPhases.clear();pendingEnemyRebirth.clear();
 enemyEntryFrame=null;terminalBoundary=null;autoChessRoundStart=null;autoChessUnclaimedZero=null;
 if(typeof probeAdapter.discardInitialBoundary==='function')probeAdapter.discardInitialBoundary(reason);
}
function __arkdpsResetCaptureQueue(){
 if(globalThis.arkdpsNativeAsyncCapture!==true||stopped||fatal)
  throw Error('event producer cannot reset its queue');
 const floor=eventStore.discardRetained();
 __arkdpsPublicationJournal.resetRetained(floor);
 // Append can commit before a later callback operation fails. Continue from
 // the authoritative store floor even when the local sequence assignment did
 // not finish. Discarding that interval is distinct from acknowledging it.
 sequence=floor;
 // The native worker has retired all invocation owners. The discard above
 // removes their uncommitted hits without ACK. No ordinary scope change or
 // pause may clear this count while pending hits are still retained.
 atomicHpPendingFrames=0;
 resetCaptureContexts('native_queue_reset');
 active=0;captureCallbacks=0;activeHooks.clear();
 queueRecoveryPending=false;
 return floor;
}
function setCapturePaused(paused,revision){
 const rejected=error=>({...captureControlStatus(),error});
 if(typeof paused!=='boolean'||!Number.isInteger(revision)||revision<1||revision>2147483647)
  return rejected('invalid capture control request');
 if(stopped||fatal)return rejected(fatal||'event probe stopped');
 if(revision<captureRevision||(revision===captureRevision&&paused!==capturePaused))
  return rejected('stale capture control revision');
 if(revision===captureRevision)return captureControlStatus();
 // Frida callbacks are serialized with this control. Gate new invocations,
 // allow admitted onLeave work to finish, then physically detach listeners.
 if(paused&&!capturePaused)captureInterrupted=true;
 captureBlocked=true;
 if(captureCallbacks||active||activeHooks.size)
  return {...captureControlStatus(),revision,retry:true};
 if(paused){
  if(globalThis.__arkdpsNativeCaptureControl!==true)
   for(const entry of captureHooks)if(!entry.detached&&entry.listener){entry.listener.detach();entry.listener=null;}
// @research-hp:boundary-13

 }else{
  if(capturePaused||captureInterrupted)resetCaptureContexts();
  if(globalThis.__arkdpsNativeCaptureControl!==true)
   for(const entry of captureHooks)if(!entry.detached&&!entry.listener)
    attachCaptureListener(entry);
 }
 if(globalThis.__arkdpsNativeCaptureControl!==true&&typeof Interceptor.flush==='function')Interceptor.flush();
 if(capturePaused!==paused||!paused&&captureInterrupted)captureGeneration++;
 capturePaused=paused;captureRevision=revision;captureBlocked=paused;captureInterrupted=false;
 return captureControlStatus();
}
function markEvents(withPresence=false){
 const pending=probeAdapter.markEntryCallbacks?.()??probeAdapter.pendingMarkCallbacks?.()??0;
 if(pending>0&&!fatal&&!stopped)
  return {sequence,epoch,active:pending,active_hooks:[...activeHooks.keys()],retry:true,error:null,stopped:false,
   mark_retry_reason:'callback_pending_at_start'};
// @research-hp:boundary-14

 const terminal_boundary=currentTerminalBoundary();
 const prepared=probeAdapter.prepareEventEnvelope?.();
 let current;
 // Only the clock is consumed here. The adapter constructs and validates the
 // scope attached to the mark inside its independently guarded envelope.
 try{current=time(true,false);}
 catch(e){if(!terminal_boundary)throw e;current=null;}
 const envelope=probeAdapter.markEnvelope(current,prepared);
 const quality={...eventQuality(current?.frame),terminal_boundary:currentTerminalBoundary(terminal_boundary),
  terminal_boundary_diagnostics:{...terminalDiagnostics},
  ...(probeAdapter.terminalReadVersion===1?{terminal_read_version:1}:{}),
  ...envelope.fields};
 const fence={sequence,epoch,active,active_hooks:[...activeHooks.keys()]};
 if(!envelope.ready)return {...fence,retry:true,error:fatal,stopped,...quality};
 if(current===null)return {...fence,retry:true,error:fatal,stopped,...quality};
 const mark={frame:current.frame,game_time:current.game_time,...fence,error:fatal,stopped,...quality};
 // The optional Android endpoint has its own bracket. Its failure cannot
 // change the original mark, which remains authoritative for event admission.
 if(withPresence===true&&probeAdapter.autoChessReflected&&!fatal&&!stopped){
  const point=captureAutoChessPresence(mark);
  if(point)mark.native_autochess_presence=point;
 }
 return mark;
}
// Called by the single worker only while this exact closed native record is
// the sealed replay owner. New producer activity cannot invalidate an already
// proved historical prefix; every binding input below comes from owned roles.
function __arkdpsRetireCaptureGraphs(bounds){
 if(typeof probeAdapter.retireCaptureGraphs!=='function')throw new Error('capture retirement unsupported');
 return probeAdapter.retireCaptureGraphs(bounds);
}
function __arkdpsCaptureModeState(){
 if(typeof probeAdapter.captureModeState!=='function')throw new Error('capture mode control unsupported');
 return probeAdapter.captureModeState();
}
// Called by the native worker at a low frequency. Count retained JS owners
// only: no game reads, cleanup, publication, cursor or ACK changes.
function __arkdpsRetentionDiagnostics(){
 const total=(owners,count)=>{let n=0;for(const value of owners.values())n+=count(value);return n;};
 const result={version:1,event_count:eventStore.events.length,context_count:eventStore.contexts.length,
  event_bytes:eventStore.retainedBytes,formula_threads:pendingFormulaDamage.size,
  formula_candidates:total(pendingFormulaDamage,b=>b.hits.size+b.unowned.size+b.factories.size+b.postFormulaAttacks.size+b.postFormulaHits.size),
  // Retained lookup caches that never cross a match boundary and are not
  // otherwise visible: class metadata, enemy classification, source lineage,
  // layout geometry and terminal names. A monotonic count here is evidence of
  // cross-match retention, not of a live battle.
  unknown_sources:unknownSources.size,engagement_unknown_sources:engagementUnknownSources.size,
  active_modifier_threads:activeModifiers.size,active_apply_threads:activeApplyScopes.size,
  enemy_class_entries:enemyClassCache.size,source_lineage_entries:sourceCharacterLineage.size,
  class_name_entries:immutableClassNames.size,class_namespace_entries:immutableClassNamespaces.size,
  class_lineage_entries:immutableClassLineages.size,terminal_class_entries:terminalClassNames.size,
  auto_layout_entries:nativeAutoLayouts.size,
  shield_frames:shieldByFrame.size,shield_targets:total(shieldByFrame,b=>b.size),
  shield_unknown_frames:shieldUnknownByFrame.size,shield_unknown_targets:total(shieldUnknownByFrame,b=>b.size)};
 if(typeof __arkdpsPublicationJournal==='object'){
  result.journal_marks=__arkdpsPublicationJournal.marks.length;
  result.journal_metadata_bytes=__arkdpsPublicationJournal.metadataBytes;
 }
 if(typeof nativeCaptureScopes==='object')result.scope_graphs=nativeCaptureScopes.size;
 if(typeof nativeCapturePublications==='object')result.publication_graphs=nativeCapturePublications.size;
 if(typeof nativeCaptureModeHistory==='object')result.mode_entries=nativeCaptureModeHistory.size;
 return result;
}
function __arkdpsInstallCaptureMode(enabled,barrier){
 if(typeof probeAdapter.installCaptureMode!=='function')throw new Error('capture mode control unsupported');
 return probeAdapter.installCaptureMode(enabled,barrier);
}
function __arkdpsPublicationServed(through){
 if(!Number.isSafeInteger(through)||through<eventStore.retainedFloor||through>sequence)throw new Error('served publication range unavailable');
 eventStore.served(through);
}
function __arkdpsSnapshotPublication(fence,terminalProof=null){
 if(!fence||fence.sequence!==sequence||fence.epoch!==epoch||active!==0||activeHooks.size!==0)throw new Error('publication reducer fence changed');
 const published=typeof __arkdpsPublicationJournal==='object'?__arkdpsPublicationJournal.publishedThrough:eventStore.retainedFloor;
 if(!Number.isSafeInteger(published)||published<eventStore.retainedFloor||published>sequence)throw new Error('publication delta origin unavailable');
 const retained=eventStore.snapshot(published,sequence);
 const records=retained.events;
 if(records.length!==sequence-published||records.some((event,index)=>event.sequence!==published+index+1))throw new Error('publication delta incomplete');
 const baseline={};
 if(typeof probeAdapter.baselineEnvelope==='function')Object.assign(baseline,probeAdapter.baselineEnvelope(fence,queue,eventStore.retainedFloor,sequence));
 Object.assign(baseline,autoChessRoundStartEnvelope(fence,queue,eventStore.retainedFloor,sequence));
 const mark={...fence,...baseline};
 const read_fields={...eventQuality(),...fence,...baseline,hp_context_dropped:hpContextDropped};
 let terminal_read=terminalProof;
 if(terminal_read===null&&currentTerminalBoundary()){
  const terminal=readTerminalEvents(eventStore.retainedFloor,sequence,false);
  if(terminal.retry===false)terminal_read=terminal;
 }
 return Object.freeze({mark,acknowledged:eventStore.acknowledged,events_after:published,events_through:sequence,
  events:retained.events,hp_context:retained.hp_context,read_fields,terminal_read});
}
function __arkdpsOnClosedRecord(record){
 return typeof probeAdapter.captureRecordMode==='function'?probeAdapter.captureRecordMode(record,()=>capturedClosedRecordProjection(record)):capturedClosedRecordProjection(record);
}
function capturedClosedRecordProjection(record){
 const sampling=record?.kind==='sampling_checkpoint'&&record.edge==='checkpoint'
  &&probeAdapter.verifiedSamplingCheckpoint?.(record)===true;
 if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive()||record!==__arkdpsReplayRecord()||
    (record.edge!=='leave'&&!sampling)||record.closed_after!==true||active!==0||!Number.isSafeInteger(record.facts?.scope_mode_epoch)||record.facts.scope_mode_epoch<0||typeof probeAdapter.capturedPublicationBinding!=='function')return null;
 try{
 const boundary=currentTerminalBoundary();
 if(boundary){
  // Only the actual Destroy completion creates this terminal certificate.
  // Terminal acquisition serves its retained token through the native
  // scheduler; a sampling point must not re-issue it without a body contract.
  if(sampling||probeAdapter.capturedTerminalRecord?.(record)!==true)return null;
  const rawTerminal=readTerminalEvents(eventStore.retainedFloor,sequence,false);
  if(rawTerminal.retry!==false)return null;
  const terminal={...rawTerminal,native_capture_scope_mode_epoch:record.facts.scope_mode_epoch};
  const {events:_events,hp_context:_context,after:_after,through:_through,terminal_only:_terminal,...fence}=terminal;
  return __arkdpsSnapshotPublication(fence,terminal);
 }
 const binding=probeAdapter.capturedPublicationBinding();if(!binding)return null;
// @research-hp:boundary-15

 const current=time(true,false);if(!current)return null;
 if(binding.native_frame!==current.frame||Number(BigInt(binding.native_fixed_time))/4294967296!==current.game_time)return null;
 const value={frame:current.frame,game_time:current.game_time,sequence,epoch,active:0,active_hooks:[],error:fatal,stopped,native_capture_scope_mode_epoch:record.facts.scope_mode_epoch,
  ...eventQuality(current.frame),...binding,terminal_boundary:currentTerminalBoundary(),
  terminal_boundary_diagnostics:{...terminalDiagnostics},terminal_read_version:1};
 return __arkdpsSnapshotPublication(value);
 }catch(error){return null;}
}

function receiveEventRequest(){
 // Frida recv is one-shot. Rearm before dispatch; a late reply can be safely
 // ignored by the host because reads are replayable and ACKs idempotent.
 recv('arkdps-event-request',request=>{
  receiveEventRequest();
  let result;
  try{
   switch(request.operation){
    case 'mark':
     if(Object.prototype.hasOwnProperty.call(request,'autochess_enabled')&&typeof probeAdapter.setAutoChessMode==='function')
      probeAdapter.setAutoChessMode(request.autochess_enabled);
     result=markEvents(request.with_presence===true);break;
    case 'read':result=readEvents(request.after,request.through);break;
    case 'terminal_read':result=readTerminalEvents(request.after,request.through);break;
    case 'ack':result=ackEvents(request.sequence);break;
    case 'capture_control':result=setCapturePaused(request.paused,request.revision);break;
    default:result={error:'unknown event transport operation'};
   }
  }catch(e){result={error:String(e)};}
  send({kind:'arkdps-event-response',id:request.id,result});
 });
}
rpc.exports={
 mark:markEvents,
 readEvents,
 readTerminalEvents,
 ackEvents,
 setCapturePaused,
 captureControlStatus,
 stop(){stopped=true;if(typeof probeAdapter.discardInitialBoundary==='function')probeAdapter.discardInitialBoundary('stopped');
  for(const h of hooks)h.detach();
  const result={active,error:fatal};
  if(atomicDiagnostics){
   try{result.atomic_diagnostic_tail=eventStore.retainedContextSnapshot({maxContexts:33,maxBytes:Math.min(eventStore.maxBytes,3*1024*1024),
    select:context=>context.kind==='atomic_settlement_shadow'&&!!context.shield_total_trace||context.kind==='source_identity_hp_endpoints'});}
   catch(_){/* Debug-only export cannot prevent hooks from stopping. */}
   if(atomicShieldTraceUnadmitted)result.atomic_diagnostic_unadmitted=atomicShieldTraceUnadmitted.value;
  }
  return result;}
};
if(typeof __arkdpsPublicationJournal==='object')__arkdpsPublicationJournal.bindStore(eventStore.view());
probeHooksReady=true;
receiveEventRequest();
send({ready:true,arch:Process.arch,...(globalThis.arkdpsNativeAsyncCapture===true&&globalThis.__arkdpsSamplingCapturePlan?.complete===true&&typeof __arkdpsVerifiedSamplingCheckpoint==='function'?{native_sampling_version:1}:{}),capture_pause_version:1,skill_ready:!skillUnknown&&cfg.skillReady,
 ...(probeAdapter.terminalReadVersion===1?{terminal_read_version:1}:{}),
 autochess_round_start_ready:!!autoChessRoundResetMethod&&!cfg.autoChessRoundResetError,
 autochess_round_start_error:cfg.autoChessRoundResetError||null,
 coalesce_enemy_hp:coalesceEnemyHp,trace_hp_context:traceHpContext,
 source_character_uid_ready:sourceCharacterClasses!==null,source_character_uid_error:cfg.sourceCharacterUidError||null,
 skill_finish_error:cfg.skillFinishError||null,
 character_lifecycle_ready:characterLifecycleReady(),character_lifecycle_error:cfg.characterLifecycleError||null,
 skill_cast_state_ready:skillCastStateReady,skill_cast_state_error:cfg.skillCastStateError||null,
 mitigation_ready:mitigationReady,mitigation_error:cfg.mitigationError||null,
 mitigation_diagnostics:mitigationDiagnostics(),
 mitigation_no_event_ready:mitigationNoEventReady,mitigation_no_event_error:cfg.mitigationNoEventError||null,
 mitigation_factory_ready:mitigationFactoryReady,mitigation_factory_error:cfg.mitigationFactoryError||null,
 terminal_error:cfg.terminalError||null,
 enemy_entry_ready:enemyEntryReady,enemy_entry_error:cfg.enemyEntryError||null,
 enemy_phase_ready:enemyPhaseReady,enemy_phase_error:cfg.enemyPhaseError||null,
 enemy_state_ready:enemyStateReady&&enemyPhaseReady,enemy_state_error:enemyStateError,
 enemy_max_hp_ready:enemyMaxHpReady,enemy_max_hp_error:cfg.enemyMaxHpError||null,
 stage_object_finish_error:cfg.stageObjectFinishError||null});
