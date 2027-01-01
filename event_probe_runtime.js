// Shared ArkDPS event runtime for the native ledger.
// The adapter owns the build layout. The host supplies a single ordered stream.
// Only the native worker can register the capture plan. A Frida session
// supplies its own native entry/leave adapter and never runs this reducer.
if(typeof __arkdpsRegisterCaptureHook!=='function'||
   !(probeAdapter.moduleName==='GameAssembly.dll'&&Process.platform==='windows'&&Process.arch==='x64'||
     probeAdapter.androidCapture===true&&probeAdapter.moduleName==='libil2cpp.so'&&Process.platform==='linux'&&
     Process.arch==='arm64'&&typeof __androidArm64Worker==='boolean'&&__androidArm64Worker===true))
 throw Error('ledger requires a supported native capture worker');

const il=Process.getModuleByName(probeAdapter.moduleName);
const characterDataOffset=probeAdapter.characterDataOffset??0x538;
const enemyTileOffset=probeAdapter.enemyTileOffset??0x360;
const traceHpContext=globalThis.arkdpsTraceHpContext===true;
const traceNestedParent=globalThis.arkdpsTraceNestedParent===true;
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
const settlementStudy=typeof arkNativeStudy==='undefined'?null:arkNativeStudy;
let probeHooksReady=false;
let enemyEntryConfig=null,enemyPhaseMethods=null,enemyStateMethods=null,enemyAttributesReady=false;
let mitigationMethods=null;
let terminalMethods=null;
let autoChessRoundResetMethod=null;
let sourceCharacterClasses=null,settlementCharacterClass=null;
let skillCastStateMethods=null,skillCastStateReady=false;
let characterLifecycleMethods=null,characterLifecycleBornReady=false,characterLifecycleFinishedReady=false;
let atomicShieldCopyMethod=null,atomicShieldCopyClass=null;
let atomicSourceReferenceClasses=null;
function atomicReadSourceReference(modifier,includeHit=false){
 const unavailable={status:'unavailable',reason:'source_evidence_unavailable',check:'unconfigured',candidate:null,cached:null,fresh:null,nativePresent:null};

 if(!atomicSourceReferenceClasses)return unavailable;
 const pair=!traceHpContext&&typeof __arkdpsOwnedSourceReference==='function'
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
 const reference=atomicReadSourceReference(modifier,(call.name==='Entity.ApplyModifier'||call.name==='Unit.OnTakeDamage'));
 if(!reference)throw Error('missing source observation');
 call.atomicSourceReference=reference;call.sourceReferenceUnknown=reference.status!=='valid';
 call.nativeModifierSource=reference.candidate;call.nativeSourceInstanceUid=reference.status==='valid'?reference.fresh:null;
 call.nativeSourceNull=explicitNullSource(reference);
 if(call.nativeSourceNull)call.sourceReferenceUnknown=false;
 if(call.sourceReferenceUnknown){call.source=null;call.sourceCharacterUid=undefined;call.sourceReadFailed=false;}
 else if(reference.status==='valid'){call.source=entityId(reference.candidate);call.sourceCharacterUid=sourceCharacterUid(reference.candidate,call.source);}
 else{call.source=null;call.sourceCharacterUid=undefined;}
}
// A null reference observed at both ends is a specific resource owner mode.
// An unreadable, stale or invalid actor must never inherit that mode.
function explicitNullSource(reference){
 return reference?.reason==='source_null'&&reference.status==='invalid'&&
  reference.candidate?.isNull()&&reference.cached===0;
}
// These describe the original reference, never a guessed roster owner.
function ledgerSourceStatus(scope){
 const ref=scope.atomicSourceReference;
 if(scope.atomicSourceConflict||ref?.status==='invalid'&&!explicitNullSource(ref))return 'conflict';
 if(explicitNullSource(ref))return 'explicit_null';
 return ref?.status==='valid'?'instance':'unreadable';
}
// A transient contradiction still counts even if Apply sees the original
// source on return. Only compare snapshots owned by this exact modifier.
function atomicCheckHpSource(owner,reference){
 const opening=owner.atomicSourceReference;
 if(explicitNullSource(opening)){
  if(!explicitNullSource(reference))owner.atomicSourceConflict=true;
  return;
 }
 if(opening?.status!=='valid')return;
 if(reference?.status!=='valid'||reference.fresh!==opening.fresh||
    reference.cached!==opening.cached||!opening.candidate.equals(reference.candidate)||
    !opening.nativeObject.equals(reference.nativeObject)||!opening.klass.equals(reference.klass))
  owner.atomicSourceConflict=true;
}
function atomicBindHpSource(call,owner){
 if(!owner)return;
 call.atomicSourceOwner=owner;
 atomicCheckHpSource(owner,call.atomicSourceReference);
 if(owner.atomicSourceReference?.status==='valid'&&
    (owner.source!==call.source||owner.sourceCharacterUid!==call.sourceCharacterUid))
  owner.atomicSourceConflict=true;
 if(owner.atomicSourceConflict||owner.sourceReferenceUnknown)call.source=null;
}
function atomicCloseHpSource(call){
 const owner=call.tracksModifier?call:call.atomicSourceOwner;
 if(!owner)return;
 // Reference continuity belongs to the observed invocation, even when
 // this operation has no damage anchor and cannot publish an original.
 const empty=explicitNullSource(owner.atomicSourceReference);
 if(!empty&&owner.atomicSourceReference?.status!=='valid')return;
 try{
  const hitEdge=(call.name==='Entity.ApplyModifier'||call.name==='Unit.OnTakeDamage');
  const closing=atomicReadSourceReference(call.mod,hitEdge);
  if(hitEdge)call.hitAccumulatorClose=closing?.hitAccumulator;
  atomicCheckHpSource(owner,closing);
  // OnTakeDamage owns only the reference on leave. Apply and output
  // also own the entity ID and roster UID, distinct from the instance UID.
  if(empty)return;
  if(!owner.atomicSourceConflict&&!call.name.endsWith('.OnTakeDamage')&&
     (entityId(closing.candidate)!==owner.source||
      sourceCharacterUid(closing.candidate,owner.source)!==owner.sourceCharacterUid))
   owner.atomicSourceConflict=true;
  return call===owner&&!owner.atomicSourceConflict;
 }
 catch(e){owner.atomicSourceConflict=true;}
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
 if(observeSourceCharacterUid)optionalClasses.add('BattleCharacterData');
 for(let i=0,n=classCount(im);i<n;i++){
  // A null row cannot be named. Required classes are still checked below;
  // null is neither a readiness signal nor permission to ignore bad metadata.
  const k=classAt(im,i);if(k.isNull())continue;

  const name=className(k);
  if(settlementStudy)settlementStudy.consider(k,name);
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

 settlementCharacterClass=found.Character;
 expectFields(found.Entity,{'m_hp':0x40,'<id>k__BackingField':0x148});
 expectFields(found.Buff,{'m_source':0x18,'m_blackboard':0xb8,'<key>k__BackingField':0x208,'<instanceUid>k__BackingField':0x218,'<hasShield>k__BackingField':0x27c});
 expectFields(found.Modifier,{'m_source':0x10,'m_target':0x20,'m_originalSource':0x30,'m_value':0x40,'realDelta':0x58,'<targetType>k__BackingField':0x70,'<damageType>k__BackingField':0x78,'<cancelReason>k__BackingField':0x80});
 try{
  expectFields(found.Modifier,{__Hotfix0_get_source:0xe8});
  atomicSourceReferenceClasses=Object.freeze({Modifier:found.Modifier,Entity:found.Entity});
  probeAdapter.configureSourceReference?.(atomicSourceReferenceClasses);
 }catch(_){cfg.sourceReferenceReason='source_evidence_unavailable';}
 // FIXED_FRAME_COUNT is verified from the current class metadata, not an old battle object.
 expectFields(found.BattleController,probeAdapter.controllerFields);
 probeAdapter.validateClasses(found);
 if(settlementStudy)settlementStudy.prepare(found);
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
 if(cfg.methods.some(m=>m.owner==='BlockDamage'&&m.name==='Execute')){
  try{atomicShieldCopyMethod=resolveAtomicShieldCopyMethod(found.BlockDamage,found.Buff,found.Modifier);atomicShieldCopyClass=found.BlockDamage;}
  catch(e){cfg.atomicShieldCopyError=String(e);}
 }

 const skillStarts=cfg.methods.filter(m=>m.owner==='Character'&&['OnSkillStart','SwitchToSkillState','OnSkillCastSucceed','OnToggleSkillStart','OnSkillRetriggered'].includes(m.name));
 const skillEnds=cfg.methods.filter(m=>m.owner==='Character'&&['OnSkillFinish','SwitchOutFromSkillState','OnAfterSkill'].includes(m.name));
 cfg.skillReady=skillStarts.length>0&&skillEnds.length>0;
 try{
  const finished=uniqueMethod(found.BattleController,'OnCharacterFinished',2);
  cfg.methods.push({owner:'BattleController',name:'OnCharacterFinished',address:finished.toString()});
 }catch(e){cfg.skillFinishError=String(e);}
 if(typeof probeAdapter.prepareCaptureMetadata==='function')probeAdapter.prepareCaptureMetadata({found,clock,skillF,mitigationMethods,skillCastStateMethods,characterLifecycleMethods,enemyEntryConfig,enemyStateMethods,terminalMethods,
  atomic_shield_copy:(atomicShieldCopyMethod!==null),
  track_retirement_scope:true,track_execution_scope:true,
  ...(atomicSourceReferenceClasses?{source_reference:atomicSourceReferenceClasses}:{}),
  atomic_nominal_result:true});
} finally {api('il2cpp_thread_detach','void',['pointer'])(thread);}
// The single worker replays each invocation between its ordered entry and
// leave records. An open invocation cannot authorize publication.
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
const ledgerCallsObservable=['Unit.OnTakeDamage','BlockDamage._AssignDynamicVar'].every(
 key=>cfg.methods.filter(m=>m.owner+'.'+m.name===key).length===1);
const enemyDamageReady=!!enemyEntryConfig&&((cfg.methods.filter(m=>m.owner==='Entity'&&m.name==='ApplyModifier').length===1));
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
// Only the pre-C8 writer can consume an amount aggregated by frame.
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
const queueSettlementScopes=eventStore.retainedTags;
let hpContextDropped=0;
let autoChessRoundStart=null,autoChessUnclaimedZero=null;
const AUTOCHESS_ROUND_START_EVENT_LIMIT=2048;
const stacks=new Map(), hooks=[];
// The native engine owns physical admission, drain and listener lifetime.
let capturePaused=false,captureBlocked=false,captureInterrupted=false;
let captureRevision=0,captureGeneration=0,captureCallbacks=0;
function attachEventHook(address,callbacks){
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
 const replay={...callbacks,
  onEnter(args){return enter(this,callbacks.onEnter,args);},
  onLeave(result){return leave(this,callbacks.onLeave,result);}
 };
 if(typeof callbacks.arkdpsDirectHpEntry==='function'){
  replay.arkdpsDirectHpEntry=function(enemy,io){return enter(this,callbacks.arkdpsDirectHpEntry,enemy,io);};
  replay.arkdpsDirectHpLeave=function(io){return leave(this,callbacks.arkdpsDirectHpLeave,io);};
 }
 return __arkdpsRegisterCaptureHook(address,replay);
}
function str(p){if(p.isNull())return null;const n=p.add(0x10).readS32();if(n<0||n>200)throw new Error('bad string');return p.add(0x14).readUtf16String(n);}
function fp(p){return p.readS64().toNumber()/4294967296;}
// Several independent settlement checks need the same decoded identity.
// Retain successful primitives only, never a pointer or an attribution verdict.
// Only one replay can be active. The next opaque identity retires the
// previous table (at most eight primitive records), even without a GC.
let currentEntityReads=null;
function entityReadSlot(p){
 const point=typeof __arkdpsOwnedIdentityPoint==='function'?__arkdpsOwnedIdentityPoint(p):null;
 if(!point)return null;
 if(currentEntityReads?.point!==point)currentEntityReads={point,entities:new Map()};
 const entities=currentEntityReads.entities;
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
 hitReferenceSamples=newHitReferenceSamples();
 // Atomic root transactions are keyed by the settlement scope; a new round
 // must not inherit an open ledger from the previous one.
 if((atomicHpPendingFrames>0||Array.from(atomicTransactions.values()).some(atomicRootNeedsReceipt)))
  fatal??='atomic HP scope reset before root commit';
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
  // The operation needs both fields. C8 can still identify a target when
  // this pair is unreadable. A later callback cannot supply the opening.
  try{
   point.type=raw?raw.type:modifier.add(0x68).readS32();
   point.targetType=raw?raw.targetType:modifier.add(0x60).readS32();
  }catch(e){

   point.type=point.targetType=null;
  }
  if(!target||target.isNull())return point;
  point.id=targetKey(target);point.klass=raw?ptr(raw.targetClass):target.readPointer();
  point.uid=raw?raw.targetUid:target.add(0x18).readU32();
  if(!point.id||point.klass.isNull()||!Number.isInteger(point.uid)||point.uid<0||point.uid>0xffffffff||
     !enemyEntryConfig?.assignable(enemyEntryConfig.bObject,point.klass))return point;
  if(point.id.startsWith('enemy_')||point.id.startsWith('trap_'))point.kind='potential';
  else if(point.type!==null&&!enemyEntryConfig.assignable(enemyEntryConfig.enemy,point.klass)){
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
function sameSettlementTarget(a,b,ignoreUid=false){
 return !!a&&!!b&&a.kind!=='unknown'&&b.kind!=='unknown'&&
  a.modifier.equals(b.modifier)&&a.target.equals(b.target)&&a.klass.equals(b.klass)&&
  a.id===b.id&&(ignoreUid||a.uid===b.uid)&&
  !!a.when&&!!b.when&&sameMitigationTime(a.when,b.when);
}
function sameSettlementDomain(a,b,ignoreUid=false){
 return sameSettlementTarget(a,b,ignoreUid)&&a.type===b.type&&a.targetType===b.targetType;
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
  noteSettlementDomainFailure(scope,entry,current);
 }
}
function noteSettlementDomainFailure(scope,entry,current){
 scope.settlementDomainUncertain=true;
 // A later identity failure must survive an earlier operation failure.
 // Compare only the values held at the two observations.
 if(ledgerResourceTarget(scope)&&!sameSettlementTarget(entry,current))scope.resourceIdentityUncertain=true;
 retainSettlementDomainFailure(scope,entry,current);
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
 if(point.kind==='unknown'||point.type===null){
  noteSettlementDomainFailure(scope,entry,point);
 }
 else if(entry&&(scope.tokenRetired||!sameSettlementDomain(entry,point))&&!sameNonEnemyCharacterDomain(entry,point)){
  if(!scope.tokenNestedTarget&&retiredFriendlyToken(scope,entry,point))scope.tokenRetired=true;
  else noteSettlementDomainFailure(scope,entry,point);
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
 if(target&&(!current.target||!target.equals(current.target))){
  // A different or absent target is already a conflict. The current
  // observation does not own a second read of the earlier object.
  noteSettlementDomainFailure(scope,scope.settlementDomainEntry,current);
 }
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
function ledgerResourceTarget(scope){
 return (scope.settlementDomainEntry?.kind==='potential');
}
// Classification belongs to the damage interpreter. An unrecognised
// operation may still own resource writes, but cannot create a hit.
function damageOriginalAllowed(scope,domain){
 // A witnessed null identifies the direct source field, not a player. Apply
 // the same HP operation and ownership checks as for a named original.
 return settlementDamageOperation(domain)&&(scope.source?own(scope.source):explicitNullSource(scope.atomicSourceReference));
}
function captureSettlementAnchor(scope,type){
 const explicitNull=(scope.source===null)&&explicitNullSource(scope.atomicSourceReference);
 // An instance can witness a shield without identifying a player.
 const instance=(scope.atomicSourceReference?.status==='valid');
 if(!enemyDamageReady||
    !explicitNull&&!instance&&(!scope.source||!own(scope.source))||
    scope.mod.add(0x60).readS32()!==0||settlementScopeQualification(scope,scope.when)==='outside')return;
 scope.settlementCandidate=damageOriginalAllowed(scope,scope.settlementDomainEntry);
 try{
  const source=scope.nativeModifierSource,target=scope.target;
  scope.settlementAnchor={source,explicitNull,sourceClass:explicitNull?null:source.readPointer(),
   sourceUid:explicitNull?null:source.add(0x18).readU32(),
   sourceId:scope.source,sourceCharacterUid:scope.sourceCharacterUid,
   target,targetClass:target.readPointer(),targetId:targetKey(target),
   targetUid:damageTargetUid(target),modifier:scope.mod,type,when:scope.when,
   identity:enemyDamageIdentity(target)};
 }catch(e){/* An unreadable identity cannot authorize actor-local coverage. */}
}
function stableSettlementAnchor(scope,when,requireActor=true){
 const a=scope.settlementAnchor;
 try{return captureInvocationRead(scope,()=>{
  if(!a||!scope.tracksModifier||scope.mitigationModifierReused||
     !sameMitigationTime(scope.when,when)||!sameMitigationTime(a.when,when)||
     damageModifier(scope.tid,scope.mod)!==scope||!scope.mod.equals(a.modifier)||
     scope.source!==a.sourceId||scope.sourceCharacterUid!==a.sourceCharacterUid||
     !scope.nativeModifierSource.equals(a.source))return false;
  let raw=null;
  if(a.explicitNull){
   if(scope.atomicSourceConflict||scope.sourceReferenceUnknown||!explicitNullSource(scope.atomicSourceReference)||
      scope.source!==null||scope.sourceCharacterUid!==undefined||!scope.mod.readPointer().isNull())return false;
  }else{
   if(requireActor&&!(Number.isSafeInteger(a.sourceCharacterUid)&&a.sourceCharacterUid>0)||!(a.sourceUid>0))return false;
   if(typeof __arkdpsOwnedModifierFacts==='function')raw=__arkdpsOwnedModifierFacts(scope.mod,a.source,a.target);
   if(!(raw?raw.sourceClass===a.sourceClass.value&&raw.sourceUid===a.sourceUid:
        scope.mod.readPointer().equals(a.source)&&a.source.readPointer().equals(a.sourceClass)&&a.source.add(0x18).readU32()===a.sourceUid)||
      entityId(a.source)!==a.sourceId||sourceCharacterUid(a.source,a.sourceId)!==a.sourceCharacterUid)return false;
  }
  return a.targetUid>0&&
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
// C8 binds the observation while its owner and clock are still live. No
// settlement, output callback or later child can synthesize a second original.
// The amount on the transport envelope is a placeholder, never an HP fact.
function registerLedgerHit(scope,when){
 if(!enemyDamageReady||!scope.tracksModifier)return;
 const domain=scope.settlementDomainEntry;
 if(!settlementDamageOperation(domain)&&!scope.settlementCandidate)return;
 if(!damageOriginalAllowed(scope,domain)&&scope.settlementAnchor)return;
 const issue=reason=>markDamageSettlementUnknown(when??scope.when,reason,scope);
 try{
  const qualification=settlementScopeQualification(scope,when);
  if(qualification==='outside'){
   scope.settlementOutsideDomain=true;
   if(domain?.kind==='unrelated'&&settlementDamageOperation(domain)){
    try{reportNonEnemyUnit(scope,domain,when);}catch(_){/* Never veto an exclusion for a missing diagnostic. */}
   }
   return;
  }
  const pending=atomicHpPendingFrame(scope);
  if(!pending||!when||qualification!=='potential'||scope.sourceReadFailed||
     scope.atomicHpReturn!==when||scope.nestedModifierConflict||scope.mitigationModifierReused||
     !sameMitigationTime(scope.when,when)||!matchesOpeningAutoChessScope(scope,when)){
   issue('ledger original lacks a stable owner or scope');return;
  }
  const {frame,tx}=pending,type=frame.damageType;
  if(frame.atomicHpEvent){fatal='ledger frame already has an original';return;}
  const {identity}=scope.settlementAnchor??{};
  if(!identity||identity.target_instance!==frame.targetId||identity.target_uid!==String(frame.uid)||
     identity.target!==domain?.id||frame.source!==(scope.source??null)||
     frame.sourceCharacterUid!==(scope.sourceCharacterUid??null)||
     !stableSettlementAnchor(scope,when,false)){
   issue('ledger original identity changed');return;
  }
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
 if(scope.resourceOnly||scope.settlementFinalizationAttempted)return;
 scope.settlementFinalizationAttempted=true;
 if(scope.atomicSourceConflict){
  // Neither a deferred output nor a zero placeholder can certify an actor.
  scope.settlementOutsideDomain=settlementScopeQualification(scope,when)==='outside';
  if(!scope.settlementOutsideDomain)markDamageSettlementUnknown(when??scope.when,'modifier source changed during settlement');
  return;
 }
 registerLedgerHit(scope,when);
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
// The modifier target and an HP endpoint are separate observations. Losing
// the latter cannot erase a writer or redirect it to a different call.
function modifierOpeningHp(target){

 try{return targetHp(target);}catch(_){return null;}
}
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
const ATOMIC_MAX_FRAMES=8192,ATOMIC_MAX_TARGETS=2048;
const ATOMIC_EPSILON=0.05;
let atomicFrameSequence=0;
function sameAtomicScope(when){return !!when&&when.settlementScope===damageSettlementScope;}
function atomicTargetKey(target){return target&&!target.isNull()?target.toString():null;}
function atomicFindTarget(tx,targetId){
 return tx?.targets.get(targetId)??null;
}
function atomicTouchTarget(tx,targetId,hp){
 if(!targetId)return null;
 const existing=atomicFindTarget(tx,targetId);
 if(existing)return existing;
 if(tx.targets.size>=ATOMIC_MAX_TARGETS){tx.incompleteCause??='target_capacity';return null;}
 const ledger={targetId,index:tx.targets.size,uid:null,consistentUid:true,
  hpBefore:Number.isFinite(hp)?hp:null,
  totalHpDebit:0,totalHpHeal:0,totalMaxHpRebase:0,
  unattributedHpDebit:0,attributedHpDebit:0,eventBoundHpDebit:0,unboundHpDebit:0,
  frameCount:0,outsideFrames:0,outsideEnemyDomain:false,
  crossThreadDirty:false,completedHpWriters:0,terminalHpWriters:0,fakeDeathHpWriters:0,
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
  const call=raw[i],candidate=atomicTargetKey(call.target);
  // Only an observed different target can exclude this call. A missing
  // target leaves an unowned write, even with a matching ancestor.
  if(candidate===targetId)return tx.frames.get(call.atomicFrameId)??null;
  if((candidate===null))return null;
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
function atomicOpenTransactionForWrite(targetId,thread,write){
 const cross=atomicMarkForeignWrites(targetId,thread);
 let tx=atomicTransactions.get(atomicTxKey(null,thread));
 if(!tx&&write?.enemyTarget&&enemyDamageReady)
  tx=atomicRootTransactionFor(write.when,thread);
 return tx?{tx,cross}:null;
}
// A skipped return can leave an older raw stack below a fresh call. It
// cannot hold a new transaction open or claim its writes across clocks.
function atomicUnboundRoot(when,thread,entering){
 const raw=activeApplyScopes.get(thread);
 let i=raw?.length??0,boundary=null;
 if(entering&&raw?.[i-1]===entering)i--;
 while(i>0){
  const outer=raw[--i];
  if(outer.atomicFrameId!==undefined||outer.atomicBoundaryId!==undefined||!sameAtomicScope(outer.when))break;
  if(!sameMitigationTime(outer.when,when)){
   // A writer itself crossing the innermost open callback is a gap.
   if(!entering&&!boundary)fatal??='atomic HP writer crossed its root clock';
   break;
  }
  boundary=outer;
 }
 return boundary;
}
function atomicRootTransactionFor(when,thread,entering){
 const key=atomicTxKey(when,thread);
 let tx=atomicTransactions.get(key);
 if(!tx){
  // The outer Apply supplies a real clock and extent even if it has no
  // eligible target. Open it lazily on the first observed writer or child.
  // Do not manufacture an Apply for a setter outside this thread's stack.
  const boundary=atomicUnboundRoot(when,thread,entering);
  if(!entering&&!boundary)return null;
  if(atomicTransactions.size>=ATOMIC_TX_LIMIT){atomicLedgerOverflowed++;return null;}
  tx={scope:damageSettlementScope,thread,frames:new Map(),stack:[],targets:new Map(),originalScopes:new Map(),
   enteredAt:(boundary?.when??when).game_time,incompleteCause:null};atomicTransactions.set(key,tx);
  tx.transfers=[];
  if(boundary){
   // No atomicFrameId: this boundary can never own a write, component
   // or original. The observed setter identifies its own target instead.
   const frame={frameId:++atomicFrameSequence,parentFrameId:0,scope:boundary,
    targetId:null,targetIndex:null,uid:null,source:null,sourceCharacterUid:null,
    damageType:null,atomicHpDebit:null,hpSpan:[0,null],hpEndpoints:[null,null]};
   tx.frames.set(frame.frameId,frame);tx.stack.push(frame);
   boundary.atomicBoundaryId=frame.frameId;
  }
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
 if(atomicRootNeedsReceipt(tx))
  fatal='atomic HP root did not close';
 atomicLedgerOverflowed++;
 atomicTransactions.delete(atomicTxKey(when,thread));
}
// Track a verified direct absorption on its owning hit. Cross-thread writes still break ownership.
function recordShieldDebit(scope,target,thread,amount){
 const id=atomicTargetKey(target);
 if(!id||!atomicTransactions.size)return;
 const open=atomicOpenTransactionForWrite(id,thread);
 if(!open)return;
 const ledger=atomicFindTarget(open.tx,id);
 if(!ledger)return;
 if(open.cross)ledger.crossThreadDirty=true;
 const owner=open.tx.frames.get(scope.atomicFrameId);
 if(owner&&owner.targetId===id&&amount>0)owner.atomicShieldDebit+=amount;
}
// These receipts prove only positive decrements of individually observed
// shield layers. Missing callbacks cannot certify zero or a target total.
function atomicShieldComponentIssue(layer,reason){
 if(!layer)return;
 layer.issue??=reason;
 for(const frame of layer.frames)frame.shieldComponentIssue??=reason;
}
// OnTakeDamage opens a lexical window, never a payment. Keep its direct
// references and cached generations. Only Execute can bind this opening
// to a real payer via fresh actor identities, key and resource reads.
function atomicShieldOpeningValid(scope,leaf,klass,uid,key,shield,actor,cached,source,sid,target,tid,targetType,type){
 const a=scope?.settlementAnchor,zero=leaf?0n:'0x0';
 return !!(a&&klass!==zero&&uid&&key!==zero&&(shield===0||shield===1)&&
  (actor===zero?cached===0:cached>0)&&targetType===0&&type===a.type&&
  tid&&tid===scope.settlementTargetUid&&tid===a.targetUid&&
  target===(leaf?scope.target.value:scope.target.toString())&&
  source===(leaf?scope.nativeModifierSource.value:scope.nativeModifierSource.toString())&&
  (a.explicitNull?source===zero&&sid===0:sid&&sid===a.sourceUid));
}
function atomicShieldBuffOpening(scope,b,m){
 const v=probeAdapter.captureBuffIdentity?.(b,m)??{
  buff:b.toString(),buffClass:b.readPointer().toString(),buffUid:b.add(0x218).readU32(),
  buffKeyRef:b.add(0x208).readPointer().toString(),buffSource:b.add(0x18).readPointer().toString(),
  buffSourceUid:b.add(0x20).readU32(),blackboard:b.add(0xb8).readPointer().toString(),hasShield:b.add(0x27c).readU8(),
  source:m.readPointer().toString(),sourceUid:m.add(8).readU32(),
  target:m.add(0x10).readPointer().toString(),targetUid:m.add(0x18).readU32(),
  targetType:m.add(0x60).readS32(),type:m.add(0x68).readS32(),cancel:m.add(0x70).readS32(),amount:fp(m.add(0x30))};
 if(!atomicShieldOpeningValid(scope,false,v.buffClass,v.buffUid,v.buffKeyRef,v.hasShield,v.buffSource,v.buffSourceUid,
    v.source,v.sourceUid,v.target,v.targetUid,v.targetType,v.type)||
    !(v.cancel===0||v.cancel===3||v.cancel===4)||!Number.isFinite(v.amount)||v.amount<0)
  throw new Error('shield opening changed');
 if(v.buffSource==='0x0')v.buffSourceUid=null;
 if(v.source==='0x0')v.sourceUid=null;
 return v;
}
function atomicShieldComponentIdentity(call){
 const b=call.shieldBuffRef,m=call.shieldModifierRef,s=m.readPointer(),t=m.add(0x10).readPointer();
 const anonymous=call.shieldScope?.settlementAnchor?.explicitNull;
 if(!b||b.isNull()||s.isNull()&&!anonymous||t.isNull())throw new Error('shield identity unavailable');
 const key=b.add(0x208).readPointer();
 const value={buff:b.toString(),buffClass:b.readPointer().toString(),buffUid:b.add(0x218).readU32(),
  buffKeyRef:key.toString(),buffKey:str(key),buffSource:b.add(0x18).readPointer().toString(),
  blackboard:b.add(0xb8).readPointer().toString(),hasShield:b.add(0x27c).readU8(),
  source:s.toString(),sourceClass:s.isNull()?null:s.readPointer().toString(),sourceUid:s.isNull()?null:s.add(0x18).readU32(),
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
// Payment requires fresh identities. A copied Modifier is not authority
// for the source: both the instance and its class must match the Apply.
function atomicShieldIdentityValid(call,v,nullSource){
 const copy=call.shieldCopyContext===true,scope=call.shieldScope,a=scope?.settlementAnchor;
 return !!(a&&v.buffClass!=='0x0'&&v.buffUid&&v.buffKey?.length&&v.buffKey.length<=200&&
  (v.hasShield===1||copy&&v.hasShield===0)&&(nullSource||v.buffSourceClass!=='0x0'&&v.buffSourceUid)&&
  v.blackboard===call.bb.toString()&&(v.cancel===0||v.cancel===3||copy&&v.cancel===4)&&
  Number.isFinite(v.amount)&&v.amount>=0&&v.type===a.type&&v.targetType===0&&
  v.target===scope.target.toString()&&v.targetUid&&v.targetUid===scope.settlementTargetUid&&v.targetUid===a.targetUid&&
  v.targetClass!=='0x0'&&v.targetClass===a.targetClass?.toString()&&
  v.source===scope.nativeModifierSource.toString()&&v.sourceUid===a.sourceUid&&
  (a.explicitNull?v.source==='0x0'&&v.sourceClass===null&&v.sourceUid===null:
   v.sourceUid&&v.sourceClass!=='0x0'&&v.sourceClass===a.sourceClass?.toString()));
}
function atomicShieldComponentBegin(call,buffRef){
 if(!call.settlementShield||call.shieldScope?.atomicFrameId===undefined)return;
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
 if(!frame||frame.shieldComponentIssue||frame.shieldCopyPending>0||!frame.shieldLayers?.length)return null;
 return frame.shieldLayers.map(layer=>({...layer}));
}
// A by-value Action Snapshot is linked by its enclosing Buff's exact borrowed
// Modifier and verified writeback. Matching a target alone never creates it.
// One slot per invocation, including calls with no usable opening. A pointer
// can re-enter before its previous invocation has returned. Looking up a
// second, filtered stack could silently borrow that older invocation's proof.
function currentShieldOpening(tid){
 const opening=stacks.get(tid)?.at(-1)?.atomicShieldBuff;
 return opening&&activeApplyScopes.get(tid)?.at(-1)===opening.scope?opening:null;
}
function leaveBuffInvocation(call){
 const stack=stacks.get(call.tid);
 if(!stack)return;
 if(stack.at(-1)===call)stack.pop();
 else{
  const index=stack.indexOf(call);
  if(index<0)return;
  for(let i=index+1;i<stack.length;i++){
   const owner=stack[i].atomicShieldBuff;
   if(owner)atomicShieldCopyReject(owner,'buff_close_unavailable',call);
  }
  stack.splice(index,1);
 }
 if(!stack.length)stacks.delete(call.tid);
}
const atomicShieldCopyDiagnostics={buff_windows:0,buff_windows_closed:0,execute_windows:0,assign_windows:0,positive_layers:0,linked_layers:0,rejections:0,source_unknown:0,skipped_unowned:0,reasons:{},samples:[]};
function atomicShieldCopyCount(key){atomicShieldCopyDiagnostics[key]=Math.min(1000000,atomicShieldCopyDiagnostics[key]+1);}
function atomicShieldCopyQuality(){return {atomic_shield_copy_ready:atomicShieldCopyMethod!==null,
 atomic_shield_copy_error:cfg.atomicShieldCopyError??null,atomic_shield_copy_diagnostics:{...atomicShieldCopyDiagnostics,
  pending_buff_windows:Array.from(stacks.values()).reduce((sum,stack)=>
   sum+stack.filter(call=>call.atomicShieldBuff).length,0),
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
 if(captureBlocked||stopped||fatal||!active||!captureCallbacks||
    atomicShieldCopyMethod===null||!probeAdapter.buffLeafMode(mode)||clock.value!==clockAddress||
    stacks.get(tid)?.length)return false;
 const view=new DataView(clocks),frame=view.getUint32(0,true),fixed=view.getBigInt64(4,true);
 const game_time=Number(fixed)/4294967296;
 if(!damageSettlementClock||fixed<0n||frame!==damageSettlementClock.frame||
    game_time!==damageSettlementClock.game_time||damageSettlementClock.settlementScope!==damageSettlementScope)return false;
 const scope=activeModifiers.get(tid)?.at(-1);
 if(!scope||scope.mod?.value!==modifier||scope.settlementDomainEntry?.kind!=='potential'||scope.mitigationModifierReused||
    activeApplyScopes.get(tid)?.at(-1)!==scope||!sameMitigationTime(scope.when,damageSettlementClock)||
    !atomicTransactions.get(atomicTxKey(scope.when,tid))?.frames.has(scope.atomicFrameId))return false;
 const packet=new DataView(identity);
 if(packet.byteLength!==89||packet.getUint32(0,true)!==2)return false;
 const missing=packet.getBigUint64(16,true)===0n;
 if(!probeAdapter.buffLeafIdentityValid(scope,packet))return false;
 // An empty window leaves no stack, modifier, shield debit or child. The
 // clock already has this exact value, so neither stamp can retire a formula.
 epoch++;
 atomicShieldCopyCount('buff_windows');
 if(missing)atomicShieldCopyCount('source_unknown');
 atomicShieldCopyCount('buff_windows_closed');
 return true;
}
function atomicShieldBuffEnter(call,args){
 if((atomicShieldCopyMethod===null))return;
 atomicShieldCopyCount('buff_windows');
 if(!args[1]||args[1].isNull())return;
 const scope=damageModifier(call.tid,args[1]);
 // This bridge belongs to the enemy-damage ledger. Other attack domains keep
 // the independent player-shield callback and its original amount.
 if(!scope||scope.settlementDomainEntry?.kind!=='potential'||scope.mitigationModifierReused)return;
 let overlapping=false;
 const stack=stacks.get(call.tid);
 for(const entry of stack)if(entry.atomicShieldBuff?.active){
  atomicShieldCopyReject(entry.atomicShieldBuff,'nested_buff_execute',call);overlapping=true;
 }
 if(overlapping)return;
 try{
  const tx=atomicTransactions.get(atomicTxKey(scope.when,scope.tid)),frame=tx?.frames.get(scope.atomicFrameId);
  if(!frame||activeApplyScopes.get(call.tid)?.at(-1)!==scope)return;
  const before=atomicShieldBuffOpening(scope,args[0],args[1]);
  if(!sameMitigationTime(scope.when,call.when))return;
  if(stack.length>32){frame.shieldComponentIssue??='shield_copy_capacity';atomicShieldCopyReject(null,'buff_capacity',call);return;}
  // Individual layer receipts already belong to the frame. This invocation
  // owns only their pending count and aggregate writeback, never a second list.
  call.atomicShieldBuff={scope,frame,tx,buff:call.buffReceiver,modifier:args[1],before,when:call.when,remaining:before.amount,
   absorbed:0,pendingLayers:0,active:null,issue:null};
  if(before.buffSource==='0x0')atomicShieldCopyCount('source_unknown');
 }catch(e){atomicShieldCopyReject(null,'buff_open_unavailable',call);}
}
function atomicShieldExecuteEnter(call,args){
 atomicShieldCopyCount('execute_windows');

 const parent=currentShieldOpening(call.tid);
 if(!parent){
  const scope=activeApplyScopes.get(call.tid)?.at(-1),tx=scope&&atomicTransactions.get(atomicTxKey(scope.when,scope.tid));
  const frame=tx?.frames.get(scope?.atomicFrameId);
  if(frame&&scope.settlementDomainEntry?.kind==='potential'){
   // A real operation without a matching opening is unknown. It cannot
   // certify zero or silently complete a different window on this hit.
   frame.shieldComponentIssue??='shield_copy_unverified';
   scope.numericShieldUnknown=true;
   atomicShieldCopyReject(null,'execute_owner_unavailable',call);
  }else atomicShieldCopyCount('skipped_unowned');
  call.ignore=true;return;
 }
 call.shieldCopyParent=parent;call.shieldScope=parent.scope;call.shieldBuffRef=parent.buff;
 call.bb=args[1];call.shieldModifierRef=args[3].add(0x20);call.damageTarget=parent.scope.target;call.shieldCopyContext=true;
 call.shieldExecuteNode=args[0];
 call.shieldExecuteSnapshot=args[3];
 try{
  if(parent.issue||parent.active||parent.pendingLayers>=8192)throw new Error('copy overlap or capacity');
  if(!call.shieldExecuteNode.readPointer().equals(atomicShieldCopyClass))throw new Error('unverified BlockDamage node');
  // Context source/target are not attacker authority. Its Buff reference must
  // identify this lexical owner; the embedded Modifier proves damage identity.
  if(!call.shieldExecuteSnapshot.add(0x10).readPointer().equals(parent.buff))throw new Error('foreign Snapshot Buff');
  const identity=atomicShieldComponentIdentity(call);
  if(!atomicShieldCopySame(parent.before,identity)||identity.amount!==parent.remaining||
     ((identity.cancel!==(parent.cancel??parent.before.cancel))))
   throw new Error('copy identity or incoming changed');
  // The first real operation pins the full identities through writeback.
  if(!parent.before.buffKey)parent.before=identity;
  call.shieldCopyModes=atomicShieldResourceModes(call.shieldExecuteNode);
  call.before=call.shieldCopyModes.source?atomicShieldResource(call.bb,call.shieldCopyModes.source==='fixed'?'value':'dynamic',call):null;
  call.incoming=identity.amount;call.shieldCopyOpening=identity;
  call.settlementShield=true;call.shieldCopyAssignCount=0;call.shieldCopyAssignAmount=0;
  if((identity.cancel!==0||identity.amount===0)){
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
 const parent=currentShieldOpening(call.tid),execute=parent?.active;
 if(!execute)return false;
 call.shieldCopyAssign=execute;call.shieldScope=parent.scope;call.shieldBuffRef=parent.buff;
 call.bb=args[1];call.shieldModifierRef=args[2];call.damageTarget=parent.scope.target;call.shieldCopyContext=true;
 atomicShieldCopyCount('assign_windows');
 try{
  const identity=atomicShieldComponentIdentity(call);
  call.before=execute.before;call.amount=fixedArg(args[4]);call.incoming=identity.amount;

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
  if(currentShieldOpening(call.tid)!==parent)throw new Error('copy assign owner changed');
  const identity=atomicShieldComponentIdentity(call),after=dynamic(call.bb);
  const debit=execute.shieldCopyModes.debit==='incoming'?call.incoming:call.amount;
  if(parent.active!==execute||!sameMitigationTime(call.when,end)||!atomicShieldCopySame(call.shieldCopyAssignOpening,identity)||
     identity.amount!==call.incoming||identity.cancel!==0||after!==Math.fround(call.shieldCopyAssignmentInput-debit)||
     execute.shieldCopyModes.debit==='absorbed'&&after<0)
   throw new Error('copy assign changed');
  execute.shieldCopyAssignCount++;execute.shieldCopyAssignAmount=call.amount;
  execute.shieldCopyAssignmentInput=call.shieldCopyAssignmentInput;

 }catch(e){atomicShieldCopyReject(parent,'assign_close_unavailable',call);}
}
function atomicShieldExecuteExit(call,end){
 const parent=call.shieldCopyParent;if(!parent)return;
 try{
  if(currentShieldOpening(call.tid)!==parent)throw new Error('copy execute owner changed');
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
  parent.pendingLayers++;
  parent.absorbed+=call.amount;parent.remaining=identity.amount;parent.cancel=identity.cancel;
  atomicShieldCopyCount('positive_layers');
 }catch(e){atomicShieldCopyReject(parent,'execute_close_unavailable',call);parent.frame.shieldComponentIssue??='shield_copy_unverified';}
 finally{if(parent.active===call)parent.active=null;}
}
function atomicShieldBuffExit(call,end){
 const parent=call.atomicShieldBuff;if(!parent)return;
 atomicShieldCopyCount('buff_windows_closed');
 try{
  if(currentShieldOpening(call.tid)!==parent||parent.active||parent.issue||!sameMitigationTime(parent.when,end))
   throw new Error('Buff copy window changed');
  if(!parent.pendingLayers)return;
  const identity=atomicShieldComponentIdentity({shieldBuffRef:parent.buff,shieldModifierRef:parent.modifier,
   bb:parent.buff.add(0xb8).readPointer(),shieldScope:parent.scope,shieldCopyContext:true});
  if(!atomicShieldCopySame(parent.before,identity)||Math.abs(identity.amount-parent.remaining)>.01||
     Math.abs(parent.before.amount-parent.absorbed-identity.amount)>.01||
     !(identity.cancel===0||[3,4].includes(identity.cancel)&&identity.amount===0))throw new Error('Buff copy writeback changed');
  parent.frame.shieldCopyPending-=parent.pendingLayers;
  // Resource slots can reset or carry debt. Their total drop is not damage.
  // Only the proven actual absorption enters the existing frame flow.
  parent.frame.atomicShieldDebit+=parent.absorbed;
  atomicShieldCopyDiagnostics.linked_layers=Math.min(1000000,atomicShieldCopyDiagnostics.linked_layers+parent.pendingLayers);
 }catch(e){
  atomicShieldCopyReject(parent,'buff_close_unavailable',call);
  if(parent.pendingLayers){parent.frame.shieldComponentIssue??='shield_copy_unverified';parent.scope.numericShieldUnknown=true;}
 }finally{call.atomicShieldBuff=null;}
}
function atomicShieldBuffAbort(call){
 const parent=call.atomicShieldBuff;if(!parent)return;
 atomicShieldCopyCount('buff_windows_closed');atomicShieldCopyReject(parent,'buff_return_unavailable',call);
 if(parent.pendingLayers)parent.frame.shieldComponentIssue??='shield_copy_unverified';
 if(parent.active){atomicShieldComponentAbort(parent.active);parent.active=null;}
 call.atomicShieldBuff=null;
}
// A lifecycle callback can retire a lethal setter before its leave. Capture
// attribution while that setter opens; only its own uninterrupted transaction
// and the same active owner may later consume either closing observation.
function atomicBeginHpWriter(write){

 const open=atomicOpenTransactionForWrite(write.key,write.thread,write);
 if(!open)return;
 write.atomicTx=open.tx;
 write.atomicOwnerId=atomicTopFrameForTarget(open.tx,write.key)?.frameId??0;
 // The target can first appear inside a setter wrapper. Establish the
 // opening before its leaves run, without fabricating an Apply frame.
 if(!write.atomicOwnerId&&write.enemyTarget&&!atomicFindTarget(open.tx,write.key)){
  const ledger=atomicTouchTarget(open.tx,write.key,write.hpBefore);
  if(ledger)ledger.writerPending=true;
 }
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
 const owned=frame&&frame.uid===write.uid&&frame.targetId===write.key&&
  frame.scope.settlementDomainEntry?.id===write.evidence.target;
 if(ledger.lastHpAfter!==before)ledger.hpDiscontinuity??='transfer_opening_changed';
 // Track the local resource path independently of the enclosing target audit.
 // A frame can vouch only for its own consecutive, non-increasing writes.
 if(owned&&(ledger.hpDiscontinuity||before!==(frame.lastDebitAfter??frame.hpEndpoints[0])||
            delta>0||kind==='rebase'&&delta!==0))frame.flowConflict=true;
 ledger.lastHpAfter=hp;
 if(kind==='rebase')ledger.totalMaxHpRebase+=delta;
 else if(delta>0)ledger.totalHpHeal+=delta;
 else if(delta<0){
  ledger.totalHpDebit-=delta;
  if(owned)frame.atomicHpDebit-=delta;
  else ledger.unattributedHpDebit-=delta;
 }
 const index=tx.transfers.length;
 if(index>=ATOMIC_MAX_FRAMES){
  // The prefix cannot certify the transaction, even if the lost write
  // was stationary and all visible totals still balance.
  ledger.hpDiscontinuity??='transfer_capacity';
  tx.incompleteCause??='transfer_capacity';
  return;
 }
 if(!owned){
  ledger.hpDiscontinuity??='unowned_transfer';
  if(!write.enemyTarget)return;
  // A real setter can run between calls on this target, or without any
  // matching Apply. Keep its own identity and cursor, never a surrogate hit.
  const root=tx.stack[0];
  if(!root||!sameMitigationTime(root.scope.when,write.when)||
     !write.deferScope&&!matchesOpeningAutoChessScope(root.scope,write.when)){
   fatal??='atomic HP writer crossed its root clock';return;
  }
  const uid=String(write.uid),subjects=tx.detachedTargets??=new Map();
  const prior=subjects.get(write.uid);
  if(prior&&prior!==ledger)prior.consistentUid=ledger.consistentUid=false;
  else subjects.set(write.uid,ledger);
  ledger.uid??=uid;
  if(ledger.uid!==uid)ledger.consistentUid=false;
  const witness={version:1,target_index:ledger.index,target_instance:write.key,
   target_uid:uid,target_cid:write.evidence.target,sequence:null};
  write.atomicTransfer=[null,kind,before,hp,witness];
  tx.transfers.push(write.atomicTransfer);
  return;
 }
 const transfer=[frame.frameId,kind,before,hp,null];
 tx.transfers.push(transfer);write.atomicTransfer=transfer;frame.hasResourceWrite=true;
 if(frame.targetIntervalOpening)frame.targetIntervalOpening.hasOwnTransfer=true;
 // A window spans only this instance, including its same-target descendants.
 // Unlike lastTransfer this also witnesses an actual stationary setter.
 if(frame.targetWindow)frame.targetWindow.lastWrite=index;
 if(delta!==0)ledger.lastTransfer=index;
 if(kind!=='rebase'&&delta<0){
  frame.firstDebit??=index;
  frame.lastDebit=index;
  frame.lastDebitAfter=hp;
  if(hp===0)frame.zeroDebits=(frame.zeroDebits??0)+1;
 }
}
function atomicCompleteHpWriter(write,end,hp,thread,lifecycle=null){
 if(write.atomicCompleted||!write.atomicTx)return;
 const tx=write.atomicTx;
 if(atomicTransactions.get(atomicTxKey(end,thread))!==tx)return;
 const ledger=atomicTouchTarget(tx,write.key,write.hpBefore);
 if(!ledger)return;
 if(write.superseded||write.thread!==thread||!sameAtomicScope(write.when)||!sameAtomicScope(end)||
    !sameMitigationTime(write.when,end)||
    (atomicTopFrameForTarget(tx,write.key)?.frameId??0)!==write.atomicOwnerId){
  ledger.hpDiscontinuity??='writer_context_changed';return;
 }
 {
  if(ledger.windows){
   const window=ledger.openTargetInterval;
   if(!window||write.uid!==window.uid||write.evidence.target!==window.cid||!write.atomicOwnerId)
    ledger.hpDiscontinuity??='unmatched_window_write';
  }
  recordHpTransfer(tx,ledger,write,hp,lifecycle);
  if(!write.outerWriter||lifecycle)ledger.writerPending=false;
 }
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
 if((evidence.hp_after!==0))return;
 const write=enemyHpWrites.get(enemy.toString());
 if(!write||write.superseded||write.atomicCompleted||write.uid!==uid||write.evidence.target!==evidence.target||
    write.thread!==thread||!(write.hpBefore>0))return;
 atomicCompleteHpWriter(write,when,evidence.hp_after,thread,lifecycle);
 if(lifecycle==='finish'&&write.atomicCompleted)return write;
}
function atomicObserveTargetActivity(key,cause,thread=null,checkedTx=null){
 // A qualifying zero-HP child depends on continuity through root close.
 // The original writer can return while that transaction is still open.
 // An open target interval also tracks activity before its terminal witness.
 if(!atomicTransactions.size)return;
 let firstRetry;
 for(const tx of atomicTransactions.values()){
  const componentLedger=atomicFindTarget(tx,key);
  if(componentLedger){
   if(cause==='post_finish_repeated')componentLedger.componentFinishCount=(componentLedger.componentFinishCount??0)+1;
   else if(cause!=='post_finish_hp_setter'&&cause!=='post_finish_max_hp_setter')
    componentLedger.componentActivityEpoch=(componentLedger.componentActivityEpoch??0)+1;
  }
  {
   if(!componentLedger||tx===checkedTx)continue;
   // A recorded finish closes this target for the rest of this root.
   // Subsequent reads may confirm the zero, but cannot revive the balance.
   const finish=componentLedger.retirement;
   if(finish){
    if(cause!=='post_finish_hp_setter'&&cause!=='post_finish_max_hp_setter')finish.invalidated=true;
    componentLedger.hpDiscontinuity??=cause;
    // The boundary is the attempted activity, even when a second setter
    // never returns. It is not another debit or a zero-value receipt.
    componentLedger.interruption??=[componentLedger.index,finish.index,tx.transfers.length,cause];
    // Classify the first subsequent HP setter once per retired subject.
    // Several outstanding hits can be rejected by this single conflict.
    if(cause==='post_finish_hp_setter'&&!componentLedger.retry){
     const phase=thread!==tx.thread?'foreign':!finish.writer?'returned':
      componentLedger.retirementCheck?.notification?'notification':'writer';
     const sample=componentLedger.retry={phase,finish_sequence:finish.sequence,
      frame_id:thread===tx.thread?atomicTopFrameForTarget(tx,key)?.frameId??null:null,
      before:null,after:null};
     if(thread===tx.thread)firstRetry={sample,uid:finish.uid,cid:finish.cid};
    }
   }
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
  }
 }
 return firstRetry;
}
// Group a target's nested frames under its outermost Apply. Each sibling
// starts from the previous sibling's observed close, never a reconstructed HP.
function atomicOpenTargetWindow(frame,ledger,domain,hp,enclosing,writer){
 const current=ledger.openTargetInterval;
 ledger.windows??=[];
 if(!frame.uid||!Number.isFinite(hp)||hp<0||hp!==ledger.lastHpAfter||
    domain?.kind!=='potential'||!domain.id||!domain.klass||domain.uid!==frame.uid||
    frame.scope.resourceIdentityUncertain||frame.scope.nestedCrossThreadActivity||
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
function atomicFrameEnter(scope,hpBefore,threadId,damageType){
 if(stopped||fatal||!enemyDamageReady)return;
 try{
  // Reclaim a slot stranded by a skipped onLeave before reusing it.
  atomicReclaimStaleTransaction(scope.when,threadId);
  if(fatal||(!scope.target||scope.target.isNull()))return;
  const tx=atomicRootTransactionFor(scope.when,threadId,scope);
  if(!tx)return;
  if(tx.incompleteCause!==null)return;
  if(tx.stack.length>=ATOMIC_MAX_STACK){tx.incompleteCause='stack_capacity';return;}
  if(tx.frames.size>=ATOMIC_MAX_FRAMES){tx.incompleteCause='frame_capacity';return;}
  const target=scope.target;
  const frame={frameId:++atomicFrameSequence,
   parentFrameId:tx.stack.at(-1)?.frameId??0,targetId:atomicTargetKey(target),uid:damageTargetUid(target),
   source:scope.resourceOnly?null:scope.source??null,sourceCharacterUid:scope.resourceOnly?null:scope.sourceCharacterUid??null,
   damageType,entrySequence:sequence,
   atomicHpDebit:0,atomicShieldDebit:0,scope};
  const ledger=atomicTouchTarget(tx,frame.targetId,hpBefore);
  if(!ledger){
   tx.incompleteCause??='target_unavailable';
   if(!tx.stack.length)atomicTransactions.delete(atomicTxKey(scope.when,threadId));
   return;
  }
  frame.targetIndex=ledger.index;
  {
   frame.hpSpan=[tx.transfers.length,null];
   frame.hpEndpoints=[Number.isFinite(hpBefore)?hpBefore:null,null];
   if(frame.parentFrameId)frame.openingBound=Number.isFinite(hpBefore)&&hpBefore===ledger.lastHpAfter;
  if(hpBefore!==ledger.lastHpAfter)ledger.hpDiscontinuity??='entry_balance_changed';
  }
  {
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
  {
   const subject=ledger.subject??=domain;
   if(!uid||domain?.kind!=='potential'||!domain.klass||!domain.id||domain.uid!==frame.uid||
      subject.id!==domain.id||!subject.klass?.equals(domain.klass)){
    frame.executionConflict=true;
    ledger.hpDiscontinuity??='target_identity_changed';
   }
   const closed=ledger.retirement;
   if(writer&&(!closed||!writer.atomicCompleted||!writer.superseded||writer.atomicTx!==tx||
      writer.thread!==threadId||writer.atomicFinishSequence!==closed.sequence))
    ledger.hpDiscontinuity??='pending_writer_overlap';
   if(closed&&(hpBefore!==0||closed.cid!==domain?.id||closed.uid!==frame.uid||
      !sameMitigationTime(scope.when,closed.when)||!matchesOpeningAutoChessScope(scope,closed.when))){
    frame.executionConflict=true;
    ledger.hpDiscontinuity??='retired_target_changed';
   }
   if(root&&root.targetId!==frame.targetId)atomicOpenTargetWindow(frame,ledger,domain,hpBefore,enclosing,writer);
  }

  // Count a raw child only once it has a distinct, registered subject.
  // The parent's zero movement cannot be certified by an untracked call.
  if(frame.parentFrameId){
   const parent=tx.stack.at(-1),ref=parent.scope.hitReference;
   // Match direct calls to the raw stack before interpreting their effect.
   // A filtered or unreadable Apply must not be assumed to be harmless.
   if(ref&&enclosing?.at(-2)===parent.scope&&frame.uid&&frame.targetId&&
      ((frame.uid===parent.uid)===(frame.targetId===parent.targetId)))
    ref.boundChildren=(ref.boundChildren??0)+1;
   if(ref&&frame.uid&&frame.uid!==parent.uid&&frame.targetId!==parent.targetId)
    ref.otherChildren=(ref.otherChildren??0)+1;
   // child_calls counts immediate children only. A deeper A -> B -> A
   // still invalidates A's stationary proof, even without a resource write.
   for(let i=tx.stack.length-2;i>=0;i--){
    const ancestor=tx.stack[i],open=ancestor.scope.hitReference;
    if(open&&(!frame.uid||frame.uid===ancestor.uid||frame.targetIndex===ancestor.targetIndex))
     open.nestedTargetConflict=true;
   }
  }
  tx.frames.set(frame.frameId,frame);
  tx.stack.push(frame);scope.atomicFrameId=frame.frameId;
  hitReferenceOpen(frame);
 }catch(e){/* Missing ownership cannot authorize a payment. */}
}
// Bind the held hit identity. Allocating a sequence does not publish or acknowledge it.

function atomicOriginalEvent(frame){
 return frame.atomicHpEvent;
}
function atomicFrameEventMatches(frame,rootFrameId,originalScopes){
 const event=atomicOriginalEvent(frame),marker=event?.proof?.atomic_hp_pending;
 return event?.kind==='damage_settlement'&&Number.isSafeInteger(event.sequence)&&
  ((marker?.version===1&&marker.frame_id===frame.frameId&&marker.root_frame_id===rootFrameId))&&
  event.sequence>frame.entrySequence&&event.sequence<=sequence&&
  event.target_instance===frame.targetId&&event.target_uid===String(frame.uid)&&
  (event.source??null)===frame.source&&(event.source_character_uid??null)===frame.sourceCharacterUid&&
  event.damage_type===frame.damageType&&originalScopes.has(event);
}
// Canonical, root-close evidence is distinct from the diagnostic journal.
// Original hits are immutable and retain their original sequence/skill order.
function atomicHpPendingFrame(scope){
 if(!scope?.tracksModifier||scope.atomicFrameId===undefined)return null;
 const tx=atomicTransactions.get(atomicTxKey(scope.when,scope.tid)),frame=tx?.frames.get(scope.atomicFrameId);
 return frame?.scope===scope?{tx,frame}:null;
}
// Read each invocation's borrowed pointers only at its own return. The root
// later publishes detached scalars and rechecks shared layer invalidations.
// Keep the detached checkpoints of existing calls. The optional log is
// diagnostic only. It cannot supply any of the following business facts.
// Bounded separate lanes keep the opening controls from crowding out a
// later problem. Sampling limits apply only to the optional comparison log.
function newHitReferenceSamples(){
 return {positive:0,zero:0,unverified:0,hits:0,unapplied:0,gaps:{},orphanTargets:0,orphanHp:0,
  nonEnemyCalls:0,nonEnemyAttempts:0,nonEnemySamples:0};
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
const studyApplyResults=globalThis.arkdpsStudyApplyResults===true;
// Isolated C/D study. Read only the already-owned replay image. The Boolean
// describes Apply's return, never an amount or evidence of a successful debit.
function studySignedResult(scope){
 try{return fixedBits(scope.mod.add(0x48).readS64()).toString();}
 catch(_){return null;}
}
function studyApplyExit(scope,result){
 const ref=scope.hitReference;
 if(!ref)return;
 ref.studyExit=studySignedResult(scope);
 try{
  const code=result.toInt32()&255;
  if(code===0||code===1)ref.studyStatus=code;
 }catch(_){/* An unavailable return is distinct from false. */}
}
function studyApplyReceipt(frame,ref,event,commit){
 // Keep diagnostics entirely outside the money, actor and ACK decisions.
 recordHpContext({kind:'apply_result_study',version:1,event_sequence:event.sequence,
  commit_sequence:commit,frame_id:frame.frameId,target_uid:event.target_uid,
  entered:ref.studyEntry??null,returned:ref.studyExit??null,completed:ref.studyStatus??null,
  same_identity:frame.componentCapture?.identity_verified===true,
  cancel:frame.componentCapture?.cancel??null,units:ref.units,attempts:ref.unitAttempts,
  before:ref.unitInput??null,after:ref.unitOutput??null},true,commit);
}
function hitReferenceOpen(frame){
 // Positive and stationary callbacks share the transaction's bounded budget.
 const scope=frame.scope;
 const ref=scope.hitReference={applyOpen:hitReferenceBits(scope.mod,scope.atomicSourceReference?.hitAccumulator),
  unitAttempts:0,units:0,executions:0,assignments:0};
 if(studyApplyResults)ref.studyEntry=studySignedResult(scope);
 // Both values are in the held modifier. The signed result can corroborate
 // a sequence of real owned writes, but can never create a movement.
 try{
  ref.deltaOpen=fixedBits(scope.mod.add(0x48).readS64());
  ref.offer=scope.offerBits??fixedBits(scope.mod.add(0x30).readS64());
 }catch(_){/* No independent execution receipt. */}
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
  const parent=currentShieldOpening(call.tid),row=parent?.active?.hitReferenceBlock;
  if(!row||parent.scope.hitReference!==ref||row.assignOpen!==undefined){ref.unmatched=true;return;}
  row.assignOpen=hitReferenceBits(args[2]);
  row.absorbed=fixedBits(args[4]);
  call.hitReferenceAssign=row;
 }
}
// One Unit invocation belongs to the current Apply, including a child Apply.
// Its arguments, owned source and receiver have already been checked on entry.
// An HP witness is independent of a Unit observation.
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
// The game's source counters can include recipients outside the enemy ledger.
// Observe only an already owned Unit return, and retain it only when the same
// Apply later closes outside the domain. This path has no event or amount vote.
const NON_ENEMY_SAMPLE_LIMIT=32;
function observeNonEnemyUnit(invocation,when){
 const scope=invocation.modifierScope,entry=scope?.settlementDomainEntry;
 if(entry?.kind!=='unrelated'||!settlementDamageOperation(entry)||
    hitReferenceSamples.nonEnemyAttempts>=NON_ENEMY_SAMPLE_LIMIT||
    scope.atomicSourceReference?.status!=='valid'||scope.atomicSourceConflict||
    invocation.atomicSourceOwner!==scope||activeApplyScopes.get(scope.tid)?.at(-1)!==scope||
    !scope.targetHit||scope.targetHitAmbiguous||scope.targetHit.uid!==entry.uid||
    !invocation.target.equals(entry.target)||!invocation.mod.equals(entry.modifier)||
    !sameMitigationTime(entry.when,when))return;
 const output=fp(invocation.mod.add(0x30));
 if(Number.isFinite(output)&&Number.isFinite(invocation.amount))
  scope.nonEnemyUnit={unit_input:invocation.amount,unit_output:output};
}
function reportNonEnemyUnit(scope,entry,when){
 const report=hitReferenceSamples,ordinal=++report.nonEnemyCalls;
 if(!scope.nonEnemyUnit||report.nonEnemyAttempts>=NON_ENEMY_SAMPLE_LIMIT||
    scope.targetHitAmbiguous||scope.atomicSourceConflict||scope.atomicHpReturn!==when||
    !sameMitigationTime(entry.when,when)||!entry.uid||!scope.sourceCharacterUid||
    !scope.nativeSourceInstanceUid||!Number.isFinite(scope.hpBefore))return;
 report.nonEnemyAttempts++;
 const real=fp(scope.mod.add(0x48));
 if(!Number.isFinite(real))return;
 if(recordHpContext({kind:'ledger_non_enemy_unit',version:1,ordinal,after_sequence:sequence,
   frame:when.frame,game_time:when.game_time,source:scope.source,source_character_uid:scope.sourceCharacterUid,
   source_instance_uid:scope.nativeSourceInstanceUid,target:entry.id,target_uid:entry.uid,
   damage_type:entry.type,hp_before:scope.hpBefore,...scope.nonEnemyUnit,real_delta:real,
   retired:scope.tokenRetired===true}))report.nonEnemySamples++;
}
function hitReferenceUnitExit(invocation,when){
 const scope=invocation.hitReferenceScope;
 if(!scope){observeNonEnemyUnit(invocation,when);return;}
 if(scope.atomicSourceConflict||activeApplyScopes.get(scope.tid)?.at(-1)!==scope||
    !sameMitigationTime(invocation.when,when)||!stableSettlementAnchor(scope,when,false))return;
 const ref=scope.hitReference;
 ref.unitOutput=fp(invocation.mod.add(0x30));
 ref.unitClose=hitReferenceBits(invocation.mod,invocation.hitAccumulatorClose);
 const tx=atomicTransactions.get(atomicTxKey(scope.when,scope.tid));
 if(tx&&!enemyHpWrites.has(atomicTargetKey(scope.target)))ref.unitAt=tx.transfers.length;
}
function ledgerObservationBound(frame,end){
 const scope=frame.scope;
 return atomicShieldCopyMethod&&atomicSourceReferenceClasses&&scope.atomicHpReturn===end&&
  frame.componentCapture?.identity_verified&&!scope.atomicSourceConflict&&!scope.settlementDomainUncertain&&
  !scope.targetObservationCrossThreadActivity&&!scope.targetHitAmbiguous&&!scope.nestedModifierConflict;
}
// A formula is an offer. Prove the absence of a resource transfer with
// the original's own observations. Neither a cancellation code nor a
// successful Unit return alone establishes whether damage was applied.
function unappliedModifier(frame,ledger,end,match,unit){
 const scope=frame.scope,ref=scope.hitReference,hit=frame.atomicHpEvent;
 const [opening,closing]=frame.hpEndpoints;
 if(!match||!ref)return null;
 // Keep the first failed proof condition for the scope-wide counters.
 // Samples can fill up without losing the distribution of unresolved calls.
 const reject=reason=>{ref.unappliedIssue=reason;return null;};
 if(!ledgerCallsObservable||!ledgerObservationBound(frame,end))return reject('observer_unbound');
 // Before Unit we require a leaf. Inside Unit, calls to other subjects
 // cannot pay this original. The sequence and transfer spans must both be
 // empty, even when those calls have their own frames in the transaction.
 if(ref.nestedTargetConflict||(ref.nested??0)!==(unit?(ref.otherChildren??0):0)||frame.entrySequence+1!==hit.sequence)
  return reject('nested_activity');
 if(!Number.isFinite(opening)||opening<0||opening!==closing)return reject('balance_changed');
 if(!unit&&opening>0&&match.entry_bits!=='0')return reject('available_input_and_hp');
 if(match.entry_bits!==match.return_bits)return reject('offer_changed');
 if(frame.hpSpan[0]!==frame.hpSpan[1]||frame.atomicHpDebit!==0||frame.atomicShieldDebit!==0)
  return reject('resource_write');
 if(ledger.crossThreadDirty||ledger.hpDiscontinuity||!ledger.consistentUid||
    frame.componentActivityEpoch!==(ledger.componentActivityEpoch??0)||
    frame.componentFinishCount!==(ledger.componentFinishCount??0))return reject('target_activity');
 const expectedUnits=unit?1:0;
 if(ref.unitAttempts!==expectedUnits||ref.units!==expectedUnits||ref.executions!==0||ref.assignments!==0||
    ref.capacity||ref.unmatched||ref.unscoped||
    frame.shieldComponentIssue||frame.shieldCopyPending||frame.shieldLayers?.length||
    scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield)return reject('unit_or_block_activity');
 if(ref.applyOpen!==0n||ref.applyClose!==0n)return reject('shield_endpoints');
 if(unit&&(ref.unitAt!==frame.hpSpan[0]||unit.unit_input!==unit.unit_output||
    unit.unit_input!==Number(match.entry_bits)/4294967296||!Number.isSafeInteger(Number(match.entry_bits))||
    !Number.isSafeInteger(frame.componentCapture.cancel)||frame.componentCapture.cancel<0))
  return reject('unit_transition');
 if(ref.deltaOpen!==0n)return reject(typeof ref.deltaOpen==='bigint'?'delta_entry':'delta_unreadable');
 try{ref.deltaClose=fixedBits(scope.mod.add(0x48).readS64());}
 catch(_){return reject('delta_unreadable');}
 if(ref.deltaClose!==0n)return reject('delta_return');
 const endpoints=unit?{unit,unit_return_at:ref.unitAt,child_calls:ref.nested??0}:
  {apply_entry_bits:String(ref.applyOpen),apply_return_bits:String(ref.applyClose)};
 return {match,cancel_reason:frame.componentCapture.cancel,...endpoints,
  delta_entry_bits:String(ref.deltaOpen),delta_return_bits:String(ref.deltaClose),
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
   if(!mitigationDamageType(frame.damageType))cause='domain';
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
   if(ref.unappliedIssue)cause=ref.unappliedIssue;
   else if(capture.details_status!=='eligible')cause=capture.details_status;
   else if(ref.assignments||fact?.shield_layers?.length)cause='layer_incoming';
   else if(!scope.mitigation)cause='formula_missing';
   else if(scope.atomicNominalEntryBits===undefined)cause='formula_identity';
   else if(!fact?.hit_accumulator)cause='transition_unproved';
   else if(frame.firstDebit===undefined)cause='no_debit';
   else if(!(ref.unitAt<=frame.firstDebit))cause='unit_order';
   else if(frame.withheldNominal)cause='hp_unverified';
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
 const {hits,unapplied,gaps,orphanTargets,orphanHp,nonEnemyCalls,nonEnemySamples}=hitReferenceSamples;
 return {version:1,hits,...(hits?{history_version:1}:{}),...(unapplied?{unapplied}:{}),
  gaps:{...gaps},orphan_targets:orphanTargets,orphan_hp:orphanHp,
  ...(nonEnemyCalls?{non_enemy_calls:nonEnemyCalls,non_enemy_samples:nonEnemySamples}:{}),
  ...(hitReferenceSamples.retries?{retired_writes:{...hitReferenceSamples.retries}}:{}),
  ...(hitReferenceSamples.execution?{execution:{...hitReferenceSamples.execution}}:{}),
  output_observer:outputObserverAvailable};
}
// Only the discretionary opening samples compete for room. Keep the same
// three comparisons used by the offline audit, without any additional reads.
function admitHitObservation(report,lane,frame,gaps,novel,retry){
 if(lane!=='unverified')return report[lane]<3;
 if(report.unverified>=32)return false;
 if(report.unverified>=4)return novel||!!retry;
 const unit=frame.publishedFact?.hit_accumulator,scope=frame.scope;
 if(!gaps.nominal||!unit||scope.atomicNominalEntryBits===undefined)return true;
 const start=scope.mitigation?.after,end=frame.componentCapture?.amount;
 if(!Number.isFinite(start)||start<0||!Number.isFinite(end)||end<0)return true;
 const changes=(start!==unit.unit_input?1:0)|(unit.unit_input!==unit.unit_output?2:0)|
  (unit.unit_output!==end?4:0);
 const seen=report.nominalChanges??=new Set();
 if(!novel&&!retry&&seen.has(changes))return false;
 seen.add(changes);
 return true;
}
function publishHitReference(frame,ledger,bodySequence,target){
 const ref=frame.scope.hitReference,event=frame.atomicHpEvent;
 if(!ref||!event||!ledger)return;
 const scope=frame.scope,report=hitReferenceSamples;
 report.hits++;
 const fact=frame.publishedFact;
 if(fact?.unapplied){report.unapplied++;return;}
 // Keep transaction gaps distinct from the independent original receipts.
 // These diagnostic counters are never used to decide a payment.
 if(fact?.execution){
  const count=report.execution??={hp:0,amount:0};
  if(!target.verified)count.hp++;
  if(!fact.nominal&&fact.execution.offer!==null)count.amount++;
 }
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
 const retry=ledger.retirement?.owner===frame.frameId?ledger.retry:null;
 if(retry){
  const counts=report.retries??={};
  counts[retry.phase]=(counts[retry.phase]??0)+1;
 }
 if(!admitHitObservation(report,lane,frame,gaps,novel,retry))return;
 report[lane]++;
 const bits=value=>typeof value==='bigint'?String(value):null;
 const amount=value=>Number.isFinite(value)?value:null;
 const note={kind:'atomic_hit_observation',version:2,event_sequence:event.sequence,commit_sequence:bodySequence,
  gaps,unit_return_at:ref.unitAt??null,first_debit:frame.firstDebit??null,last_debit:frame.lastDebit??null,
  formula:amount(scope.mitigation?.after),formula_bound:scope.atomicNominalEntryBits!==undefined,
  ...(ref.unappliedIssue?{delta_entry:bits(ref.deltaOpen),delta_return:bits(ref.deltaClose)}:{}),
  blocks_omitted:Math.max(0,(ref.rows?.length??0)-HIT_SAMPLE_BLOCKS),
  frame_id:frame.frameId,frame:event.frame,game_time:event.game_time,target_uid:event.target_uid,
  source_instance_uid:event.source_instance_uid??null,lane,
  apply_entry:bits(ref.applyOpen),unit_entry:bits(ref.unitOpen),unit_leave:bits(ref.unitClose),apply_leave:bits(ref.applyClose),
  stage:ref.stage??'unverified',unit_attempts:ref.unitAttempts,
  closing_hp:amount(ledger.closingHp),
  retired_by:ledger.retirement?.owner??null,
  ...(retry?{retired_write:{...retry}}:{}),
  ...(ledger.retirementCheck?.issue?{retirement_issue:ledger.retirementCheck.issue}:{}),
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
 if(nominal.match?String(formula.raw)!==nominal.match.formula_bits:
    Number(formula.raw)/4294967296!==nominal.amount)return null;
 return [String(formula.beforeRaw),String(formula.raw)];
}
function atomicCaptureComponentFacts(frame,ledger,end){
 if(!ledger||!frame.atomicHpEvent&&(!frame.scope.settlementAnchor)){

  return;
 }
 const scope=frame.scope,hit=frame.atomicHpEvent;
 // This bounded per-frame note reuses values read below at the owned return.
 // It never authorizes a component or replaces the immutable hit/commit.
 const capture=frame.componentCapture={version:1,identity_verified:false,amount:null,cancel:null,
  shield_layers:frame.shieldLayers?.length??0,shield_issue:frame.shieldComponentIssue??null,
  shield_pending:frame.shieldCopyPending??0,details_status:'identity_unverified'};
 try{
  const explicitNull=scope.settlementAnchor?.explicitNull;
  if(!stableSettlementAnchor(scope,end,false)||scope.nestedCrossThreadActivity||!matchesOpeningAutoChessScope(scope,end)||
     hit&&(explicitNull?hit.source!==null||hit.source_instance_uid!==undefined||hit.source_character_uid!==undefined:
      !Number.isSafeInteger(hit.source_instance_uid)||hit.source_instance_uid<=0||
      verifiedSourceInstance(scope)!==hit.source_instance_uid)){

   return;
  }
  capture.identity_verified=true;
  const shield=atomicShieldComponentFacts(frame),type=frame.damageType;
  let accumulator=hitAccumulatorReceipt(frame,shield,end);
  if(!hit){frame.observedAccumulator=accumulator;return;}
  // Resource observations alone cannot authorize an anonymous component.
  // Require Unit's own endpoints before publishing an anonymous component.
  if(explicitNull&&!accumulator){capture.details_status='unit_unverified';return;}
  let nominal=null,mitigation=null,terminal=null;
  try{
  const amount=fp(scope.mod.add(0x30));capture.amount=Number.isFinite(amount)?amount:null;
  const cancel=scope.mod.add(0x70).readS32();capture.cancel=cancel;
  const first=shield?.length?shield.reduce((earliest,layer)=>layer.entry_order<earliest.entry_order?layer:earliest):null;
  const fullyBlocked=first&&amount===0&&
   Math.abs(shield.reduce((sum,layer)=>sum+layer.absorbed,0)-first.incoming)===0;
  // A closed layer stays valid when a later cancellation withholds other axes.

  capture.details_status=(cancel===0||[3,4].includes(cancel)&&fullyBlocked?'eligible':'cancel_unverified');
  // A nominal payment needs a matching formula and Apply bits.
  const noMovement=(frame.atomicHpDebit===0)&&accumulator?.apply_return_bits==='0';
  const matched=(cancel===0||noMovement)&&!shield?.length&&Number.isFinite(amount)&&
   amount>=0?
   atomicFormulaNominalMatch(scope,frame,hit,end,amount,accumulator):null;
  if(!explicitNull&&!scope.mitigation?.nominalMatch?.factory&&matched&&frame.atomicHpDebit===0&&(!accumulator||noMovement)){
   const unapplied=unappliedModifier(frame,ledger,end,matched,accumulator);
   if(unapplied){
    frame.componentFact={version:7,frame_id:frame.frameId,entry_sequence:frame.entrySequence,
     exit_sequence:sequence,target_cid:hit.target,source_instance_uid:hit.source_instance_uid,unapplied};
    return;
   }
  }
  // With no layers, only this frame's actual HP debit admits a nominal
  // payment. Unresolved stationary calls retain their independent axes.
  if(matched&&amount>0&&cancel===0&&((frame.atomicHpDebit>0)))
   nominal={method:'formula_matched_result',amount,cancel_reason:0,match:matched};
  if(capture.details_status==='eligible'){
  // The return can already be a post-shield remainder. A bare positive value
  // therefore proves no nominal amount without an independent formula match.
  if(first&&!scope.numericShieldUnknown&&!scope.unmatchedShield&&!scope.unclockedShield){
   const incoming=first.incoming;
   if(Number.isFinite(incoming)&&incoming>0){
    nominal={method:'shield_incoming',amount:incoming,cancel_reason:0};
    // Unit owns the ordered path from formula through the first shield
    // input to its own remainder. The remainder can equal the original
    // formula again even though the incoming hit was adjusted.
    const changed=scope.mitigation&&scope.mitigation.after!==incoming;
    const transition=changed?atomicFormulaNominalMatch(scope,frame,hit,end,amount,accumulator,true):null;
    const pair=transition?mitigationEvidence(scope,type,incoming,true):shieldMitigationEvidence(scope,type,incoming);
    if(pair){
     mitigation={before:pair.mitigation_before,after:pair.mitigation_after};
     if(transition)nominal.match=transition;
    }
   }
  }else if(cancel===0&&!shield?.length&&Number.isFinite(amount)&&amount>0&&
           (nominal)){
   let pair=null;
   if(matched){
    try{pair=mitigationEvidence(scope,type,amount);}catch(e){/* The matched result owns nominal independently. */}
   }else pair=mitigationEvidence(scope,type,amount);

   if(nominal&&pair)mitigation={before:pair.mitigation_before,after:pair.mitigation_after};
  }
  }
  }catch(e){capture.details_status='optional_unavailable';}
  // Every surviving nominal, including one retained after an optional read
  // failure, must cover all independently known effective damage.
  const knownShield=Math.max(0,
   shield?.reduce((sum,layer)=>sum+layer.absorbed,0)??0);
  const knownHp=frame.atomicHpDebit;
  if(nominal&&nominal.amount+(0)<knownHp+knownShield){
   nominal=null;mitigation=null;
   capture.details_status='nominal_conflict';
  }
  else {
   mitigation=ledgerFormulaPair(scope,nominal,mitigation);
   if(!mitigation&&nominal?.method==='shield_incoming'&&nominal.match)delete nominal.match;
  }
  // Independent amounts may disagree. Keep the proved transfer and
  // withhold a conflicting nominal instead of dropping the shield total.
  if(accumulator&&nominal&&!shield?.length&&nominal.amount!==accumulator.unit_output){
   nominal=null;mitigation=null;capture.details_status='nominal_conflict';
  }
  terminal=ledgerTerminal(frame,ledger,hit);
  if(nominal||shield?.length||terminal||accumulator)frame.componentFact={
   version:9,frame_id:frame.frameId,
   entry_sequence:frame.entrySequence,exit_sequence:sequence,target_cid:hit.target,
   source_instance_uid:explicitNull?null:hit.source_instance_uid,nominal,mitigation,shield_layers:shield,terminal,
   hit_accumulator:accumulator};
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
// A physical write can require a root receipt before a payable original
// exists. Use the same evidence for emission and for abandoned transactions.
function atomicResourceObservation(tx,frame){
 if(frame.atomicHpEvent||!ledgerResourceTarget(frame.scope))return null;
 const ledger=atomicFindTarget(tx,frame.targetId);
 if(!ledger?.consistentUid||!ledger.uid||ledger.uid!==String(frame.uid)||ledger.outsideEnemyDomain)return null;
 const layers=atomicShieldComponentFacts(frame);
 const accumulator=!frame.shieldComponentIssue&&!frame.shieldCopyPending&&
  (layers?.length??0)===frame.scope.hitReference?.assignments?frame.observedAccumulator??null:null;
 if(!frame.hasResourceWrite&&!layers?.length&&!accumulator)return null;
 return {frame_id:frame.frameId,source_status:ledgerSourceStatus(frame.scope),
  shield_layers:layers,hit_accumulator:accumulator};
}
// The physical write is sufficient to retain a root. Eligibility for
// a component payload (including one stable UID) is a separate question.
function atomicUnassignedWrite(frame){
 return !frame.atomicHpEvent&&frame.hasResourceWrite&&ledgerResourceTarget(frame.scope);
}
function atomicRootNeedsReceipt(tx){
 if(tx.detachedTargets)return true;
 for(const frame of tx.frames.values())
  if(frame.atomicHpEvent||atomicUnassignedWrite(frame)||atomicResourceObservation(tx,frame))return true;
 return false;
}
// The same equation applies to every original, regardless of survival,
// target count, sibling order, damage school and the availability of a
// formula. The caller may omit the extra receipt when both axes already
// have independent authority. Committed HP always comes from leaf writes.
function executionReceipt(frame,ledger,fact){
 const s=frame.scope,ref=s.hitReference,u=fact.hit_accumulator,c=frame.componentCapture;
 const hp=frame.atomicHpDebit,first=frame.firstDebit,last=frame.lastDebit;
 if(!(hp>0)||!c?.identity_verified||c.cancel!==0||!ref?.returned||!u||!fact.source_instance_uid||
    !Number.isSafeInteger(first)||!Number.isSafeInteger(last)||frame.flowConflict||
    s.mitigationModifierReused||s.nestedModifierConflict||s.resourceIdentityUncertain||
    s.settlementDomainUncertain||s.nestedCrossThreadActivity||frame.executionConflict||
    (ref.nested??0)!==(ref.boundChildren??0)||!ledger.consistentUid||!ledger.uid||ledger.crossThreadDirty||
    ledger.audit.unattributed_hp_debit!==0||ledger.audit.unbound_hp_debit!==0||
    ledger.audit.total_hp_debit!==ledger.audit.attributed_hp_debit||
    ledger.audit.event_bound_hp_debit!==ledger.audit.attributed_hp_debit||
    ledger.writerPending||!Number.isSafeInteger(ref.unitAt)||ref.unitAt<frame.hpSpan[0]||ref.unitAt>first||
    frame.hpEndpoints[1]!==frame.lastDebitAfter||frame.hpEndpoints[0]-frame.hpEndpoints[1]!==hp||
    !Number.isSafeInteger(hp*4294967296)||ref.deltaOpen!==0n||ref.signed!==-BigInt(hp*4294967296))
  return null;
 // A callback is not a second movement. Require every observed boundary of
 // the writer to agree with its own closing balance, including the return.
 const life=ledger.retirement,check=ledger.retirementCheck;
 if(life?.owner===frame.frameId){
  if(life.writer||life.invalidated||!fact.terminal||life.index!==last)return null;
  if(check&&(check.issue||check.cut||check.pending||check.depth||check.writerHp!==frame.lastDebitAfter||
     check.edges.at(-1)?.[0]!==0||check.edges.at(-1)[2]!==frame.frameId||
     check.edges.some(e=>e[2]===null||e[3]!==frame.lastDebitAfter||
      e[0]<0&&check.edges[-e[0]-1][2]!==e[2])))
   return null;
  if(ledger.interruption&&!check)return null;
 }
 // Each side must agree with its own witness. Unit may legitimately
 // transform the offer. With absorption only the first layer owns incoming.
 const raw=c.amount*4294967296,input=u.unit_input*4294967296;
 const priced=!fact.nominal&&c.details_status==='eligible'&&ref.unitClose===0n&&!fact.shield_layers?.length&&
  c.amount>0&&Number.isSafeInteger(raw)&&Number.isSafeInteger(input)&&
  ref.offer>0n&&ref.offer===BigInt(input)&&c.amount===u.unit_output;
 return {version:1,completed:true,cancel:0,unit_return_at:ref.unitAt,
         signed_open:String(ref.deltaOpen),signed_close:String(ref.signed),
         offer:priced?String(ref.offer):null,remainder:priced?String(raw):null};
}
function atomicEmitHpCommit(tx,scope,end,rootId,unboundDebits){

 const pending=Array.from(tx.frames.values()).filter(frame=>frame.atomicHpEvent);
 // Retain observed transfers even when this root has no payable original.
 // Empty calls and unrelated targets must not manufacture a control event.
 let observations,unassigned=false,changedClock=false;
 if((pending.length!==tx.frames.size)){
  for(const frame of tx.frames.values()){
   const observation=atomicResourceObservation(tx,frame);
   if(!observation&&!atomicUnassignedWrite(frame))continue;
   unassigned=true;
   if(!end||!sameMitigationTime(frame.scope.when,end)||!matchesOpeningAutoChessScope(frame.scope,end))
    changedClock=true;
   if(observation)(observations??=[]).push(observation);
  }
 }
 if(!pending.length&&!unassigned&&!tx.detachedTargets){

  return;
 }
 if(!end||changedClock||!sameMitigationTime(scope.when,end)||
    !matchesOpeningAutoChessScope(scope,end)||pending.some(frame=>
    frame.atomicHpEvent.frame!==end.frame||frame.atomicHpEvent.game_time!==end.game_time||
     !sameNativeEventScope(frame.atomicHpEvent,end))){

  fatal='atomic HP root crossed its clock or scope';return;
 }
 const number=value=>Number.isFinite(value)?value:null,complete=tx.incompleteCause===null;
 const targets=Array.from(tx.targets.values(),ledger=>{
  const uid=ledger.uid;
  const a=ledger.audit;
  const verified=pending.length>0&&complete&&!ledger.outsideEnemyDomain&&ledger.consistentUid&&uid!==null&&
   a.hp_issue===null&&a.frame_attribution_issue===null;
  if(verified&&ledger.retirementCheck){
   const {finish,endpoints,writerHp}=ledger.retirementCheck;
   // Extend the existing reference in place. A partial proof cannot be
   // mistaken for another transfer, or silently lose its closing checks.
   tx.transfers[finish.index][4]={version:1,sequence:finish.sequence,target_uid:uid,
    target_cid:finish.cid,endpoints,writer_hp:writerHp};
  }
  return {target_instance:ledger.targetId,target_uid:uid,verified,
   hp_before:number(a.hp_before),hp_after:number(a.hp_after),total_hp_debit:number(a.total_hp_debit),
   total_hp_heal:number(a.total_hp_heal),total_maxhp_rebase:number(a.total_maxhp_rebase),
   attributed_hp_debit:number(a.attributed_hp_debit),event_bound_hp_debit:number(a.event_bound_hp_debit),
   unattributed_hp_debit:number(a.unattributed_hp_debit),unbound_hp_debit:number(a.unbound_hp_debit)};
 });
 let interruptions,writeWindows,closedHp;
 for(const ledger of tx.targets.values()){
  if(!ledger.interruption)continue;
  (interruptions??=[]).push(ledger.interruption);
  const check=ledger.retirementCheck;
  if(check?.edges.length){
   const {finish,edges}=check;
   (writeWindows??=[]).push({version:check.childScope?2:1,target:ledger.index,origin:finish.index,
    sequence:finish.sequence,owner:finish.owner,cut:!!check.cut,edges});
  }
 }
 // Publish only an already closed debit separated from a later gap by
 // BOTH a transfer and an ordered event. Never promote the target, an
 // open lethal writer, an inferred zero or an amount from a component.
 if(complete&&interruptions)for(const frame of tx.frames.values()){
  if(!frame.closedDebit||!frame.atomicEventBound||frame.scope.resourceIdentityUncertain)continue;
  const ledger=atomicFindTarget(tx,frame.targetId),cut=ledger?.interruption;
  if(!cut||!ledger.consistentUid||!ledger.uid||ledger.crossThreadDirty||ledger.outsideEnemyDomain||
     ledger.unattributedHpDebit||ledger.unboundHpDebit||ledger.totalHpDebit!==ledger.attributedHpDebit||
     ledger.eventBoundHpDebit!==ledger.attributedHpDebit||frame.hpSpan[1]>cut[1])continue;
  const hit=frame.atomicHpEvent,barrier=tx.transfers[cut[1]]?.[4];
  if(!Number.isSafeInteger(barrier)||hit.sequence>=barrier||hit.target!==ledger.subject?.id)continue;
  (closedHp??=[]).push([frame.frameId,frame.entrySequence,hit.sequence,hit.target]);
 }
 const frames=Array.from(tx.frames.values(),frame=>({frame_id:frame.frameId,parent_frame_id:frame.parentFrameId,
  target_index:frame.targetIndex,
  event_sequence:frame.atomicHpEvent?.sequence??null,source:frame.source,
  source_character_uid:frame.sourceCharacterUid,target_uid:frame.uid?String(frame.uid):null,
  damage_type:frame.damageType,hp_loss:number(frame.atomicHpDebit),
  hp_span:frame.hpSpan,hp_endpoints:frame.hpEndpoints}));
 const intervals=[];
 if(complete)for(const frame of tx.frames.values()){
  const interval=frame.targetHpInterval;
  if(interval&&targets[frame.targetIndex].verified)intervals.push(interval);
 }
 const components=[];
 let componentBytes=2,componentOmitted=0,omittedFrames,executions;

 if(complete)for(const frame of tx.frames.values()){
  if(!frame.componentFact||!frame.atomicEventBound){
   continue;
  }
  const ledger=atomicFindTarget(tx,frame.targetId);
  if(ledger.outsideEnemyDomain||!ledger.consistentUid){
   continue;
  }
  const fact=frame.componentFact.unapplied?frame.componentFact:
   {...frame.componentFact,shield_layers:atomicShieldComponentFacts(frame)};
  let supplement;
  if(fact.unapplied){
   if(!targets[frame.targetIndex].verified||frame.shieldComponentIssue||frame.shieldCopyPending||
      frame.shieldLayers?.length)continue;
  }else{
   if(fact.nominal?.method==='shield_incoming'&&!fact.shield_layers?.length){fact.nominal=null;fact.mitigation=null;}
   // A later frame can invalidate a shared layer. It cannot validate a
   // formerly absent receipt, nor turn a positive amount into explicit zero.
   if(fact.hit_accumulator&&(frame.shieldComponentIssue||frame.shieldCopyPending||
      (fact.shield_layers?.length??0)!==frame.scope.hitReference.assignments)){
    fact.hit_accumulator=null;frame.scope.hitReference.stage='layer_invalidated';
   }
   const verified=targets[frame.targetIndex].verified;
   if(!verified||!fact.nominal){
    const receipt=executionReceipt(frame,ledger,fact);
    if(receipt&&(!verified||receipt.offer!==null))supplement={...fact,execution:receipt};
   }
   if(!verified)fact.terminal=null;
   // First reserve all existing facts. Supplementary evidence may not
   // displace the original proof, a sibling or any unassigned observation.
   if(fact.nominal?.match&&
      (fact.nominal.method==='formula_matched_result'&&!(frame.atomicHpDebit>0&&verified)||
       fact.nominal.match.unit_return_at!==undefined&&(!fact.hit_accumulator||!verified))){
    if(fact.nominal.method==='shield_incoming'){
     fact.nominal={...fact.nominal};delete fact.nominal.match;
    }
    else{
     if(!targets[frame.targetIndex].verified)frame.withheldNominal=true;
     fact.nominal=null;
    }
    fact.mitigation=null;
   }
   if(fact.version===9&&fact.source_instance_uid===null&&!fact.hit_accumulator)continue;
   if(!fact.nominal&&!fact.shield_layers?.length&&!fact.terminal&&!fact.hit_accumulator)continue;
  }
  const next=atomicComponentBudgetAfter(fact,componentBytes+(components.length?1:0),tx.frames.size===1);
  if(next>atomicComponentLimit){
   componentOmitted++;frame.componentOmitted=true;
   (omittedFrames??=[]).push(frame.frameId);

   continue;
  }
  if(supplement)(executions??=[]).push([components.length,frame,supplement,next-componentBytes-(components.length?1:0)]);
  components.push(fact);componentBytes=next;
  frame.publishedFact=fact;
 }
 if(observations){
  const retained=[];
  for(const observation of observations){
   const next=atomicComponentBudgetAfter(observation,componentBytes+1,false);
   if(next>atomicComponentLimit){
    componentOmitted++;
    (omittedFrames??=[]).push(observation.frame_id);
    continue;
   }
   retained.push(observation);componentBytes=next;
  }
  // An optional source must never evict a shield layer or another observation.
  for(const observation of retained){
   if(observation.source_status!=='instance')continue;
   const identity=tx.frames.get(observation.frame_id).resourceSource;
   if(!identity)continue;
   const next=atomicComponentBudgetAfter(identity,componentBytes+',"source_identity":'.length,false);
   if(next>atomicComponentLimit)continue;
   observation.source_identity=identity;componentBytes=next;
   unboundDebits?.delete(observation.frame_id);
  }
  observations=retained.length?retained:null;
  // Capacity can drop optional detail, never the root and its HP journal.
  // The frame references are negative evidence only, including when no
  // original was present. One reference per omitted payload at most.
 }
 if(executions)for(const [index,frame,extended,reserved] of executions){
  const next=atomicComponentBudgetAfter(extended,componentBytes-reserved,false);
  if(next>atomicComponentLimit)continue;
  components[index]=frame.publishedFact=extended;
  componentBytes=next;
 }
 const receipt=record(null,'atomic_hp_commit',0,end,{method:'atomic_hp_commit',atomic_hp_commit:{
  version:8,root_frame_id:rootId,complete,targets,frames,intervals,components,
  transfers:tx.transfers,...(observations?{observations}:{}),
  ...(interruptions?{interruptions}:{}),...(writeWindows?{write_windows:writeWindows}:{}),
  ...(closedHp?{closed_hp:{version:1,windows:closedHp}}:{}),
  ...(omittedFrames?{omitted_frames:omittedFrames}:{}),component_omitted:componentOmitted}});
 if(!Number.isSafeInteger(receipt?.sequence)){
  // A native retention failure already blocks publication until the worker
  // discards this entire queue generation. Other omissions remain fatal.
  if(!queueRecoveryPending)fatal??='atomic HP root receipt was not retained';
  return;
 }
 atomicHpPendingFrames-=pending.length;
 for(const frame of pending)try{
  publishHitReference(frame,atomicFindTarget(tx,frame.targetId),receipt.sequence,targets[frame.targetIndex]);
 }catch(_){hpContextDropped++;}
 // Keep every original diagnostic ahead of optional research for this commit.
 if(studyApplyResults)for(const frame of pending)try{
  const ref=frame.scope.hitReference;
  if(ref&&frame.atomicHpEvent)studyApplyReceipt(frame,ref,frame.atomicHpEvent,receipt.sequence);
 }catch(_){hpContextDropped++;}
 return receipt.sequence;
}
// Only called after this Apply has checked its source, target and scope on
// return. Keep primitives, not pointers. A resource writer does not require
// a damage interpreter, a shield accumulator or an assignment to a player.
function observedSourceIdentity(frame,end,cid,klass){
 const s=frame.scope,entry=s.settlementDomainEntry,key=s.source,uid=s.nativeSourceInstanceUid;
 if(!s.resourceSourceClosed||s.atomicHpReturn!==end||s.settlementDomainUncertain||
    s.targetObservationCrossThreadActivity||s.targetHitAmbiguous||s.nestedModifierConflict||
    s.nestedCrossThreadActivity||s.mitigationModifierReused||damageModifier(s.tid,s.mod)!==s||
    entry.modifier!==s.mod||entry.target!==s.target||entry.id!==cid||!entry.klass.equals(klass)||
    !entry.uid||entry.uid!==frame.uid||entry.uid!==s.settlementTargetUid||
    !(uid>0)||uid!==s.atomicSourceReference.fresh||typeof key!=='string'||!/^[A-Za-z0-9_#.-]{0,199}[A-Za-z0-9]$/.test(key)||
    frame.source!==(s.resourceOnly?null:key)||frame.sourceCharacterUid!==(s.sourceCharacterUid??null)||
    frame.sourceCharacterUid!==null&&!(frame.sourceCharacterUid>0))return null;
 return {version:1,key,instance_uid:uid,character_uid:frame.sourceCharacterUid};
}
function atomicModifierClosingHp(frame,end,terminalCid,targetClass=null,returnTarget=null){
 const {scope,targetId,uid}=frame;
 if(!uid||!sameAtomicScope(end)||!sameMitigationTime(scope.when,end))return null;
 // An original already checked its identity at this return. A resource-only
 // frame needs the same class and CID check from its own held callback.
 if(!frame.atomicHpEvent&&ledgerResourceTarget(scope)){
  targetClass??=scope.settlementDomainEntry.klass;
  terminalCid??=scope.settlementDomainEntry.id;
 }
 try{
  // This callback owns its modifier target at leave. Never use a child's
  // target address to read the object later from the root callback.
  const target=scope.mod.add(0x10).readPointer();
  const instance=atomicTargetKey(target);
  if(instance!==targetId)return null;
  const currentUid=damageTargetUid(target);
  if(currentUid!==uid)return null;
  if(targetClass&&!target.readPointer().equals(targetClass))return null;
  if(terminalCid!==undefined){
   if(!matchesOpeningAutoChessScope(scope,end))return null;
   const id=targetKey(target);
   if(id!==terminalCid)return null;
   if(returnTarget){
    const entry=scope.settlementDomainEntry;
    if(scope.mod.add(0x60).readS32()!==entry.targetType||scope.mod.add(0x68).readS32()!==entry.type)return null;
    returnTarget.target_instance=instance;
    returnTarget.target_uid=String(currentUid);
    returnTarget.target_cid=id;
   }
   if(!frame.atomicHpEvent&&ledgerResourceTarget(scope)){
    try{frame.resourceSource=observedSourceIdentity(frame,end,id,targetClass);}
    catch(e){/* Missing source evidence must not erase this target's closing HP. */}
   }
  }
  return targetHp(target);
 }catch(e){return null;}
}
// Only this callback owns the target on exit. Detach its scalar endpoints
// now, and defer the entire target's publication until all siblings close.
function atomicCloseTargetWindow(tx,frame,ledger,end,opening){
 const scope=frame.scope,domain=scope.settlementDomainEntry;
 // HP operations have their own return even if no damage event was issued.
 // Only a real write to this instance in this window can witness that close.
 const independent=!frame.atomicHpEvent&&domain?.targetType===0&&opening.lastWrite!==undefined&&
  !scope.mitigationModifierReused&&!scope.nestedModifierConflict&&!scope.tokenRetired&&
  frame.atomicHpDebit===0;
 const witness=independent?{frames_seen:tx.frames.size,last_write:opening.lastWrite}:null;
 const after=atomicModifierClosingHp(frame,end,opening.cid,opening.klass,witness);
 if(!frame.atomicHpEvent&&domain?.targetType!==0&&!scope.settlementCandidate&&
    !scope.mitigationModifierReused&&!scope.atomicSourceConflict&&!scope.tokenRetired&&
    !scope.sourceReferenceUnknown&&domain?.kind==='potential'){
  // Operations outside HP still need a real closing hit and cannot write HP.
  opening.observationOnly=settlementScopeQualification(scope,end)==='outside'&&
   !scope.tokenRetired&&matchesOpeningAutoChessScope(scope,end);
 }
 const debit=ledger.totalHpDebit-opening.debit,heal=ledger.totalHpHeal-opening.heal,
  rebase=ledger.totalMaxHpRebase-opening.rebase;
 if(!Number.isFinite(after)||after<0||after!==ledger.lastHpAfter||ledger.writerPending||
    frame.scope.nestedCrossThreadActivity||
    !Number.isFinite(debit+heal+rebase)||debit<0||heal<0||
    Math.abs(opening.hp-after-(debit-heal-rebase))>Math.max(ATOMIC_EPSILON,debit*1e-6)){
  ledger.hpDiscontinuity??='invalid_target_close';return;
 }
 ledger.closingHp=after;
 opening.receipt=frame.targetHpInterval={version:witness?6:4,frame_id:frame.frameId,
  ...(witness?{exit_witness:witness}:{}),
  entry_sequence:frame.entrySequence,exit_sequence:sequence,target_cid:opening.cid,
  hp_before:opening.hp,hp_after:after,total_hp_debit:debit,total_hp_heal:heal,total_maxhp_rebase:rebase};
}
function atomicTargetWindowsConserve(ledger){
 if(ledger.openTargetInterval||!ledger.windows.length)return false;
 let debit=0,heal=0,rebase=0;
 for(const {receipt,assigned} of ledger.windows){
  if(!receipt||receipt.version===5&&!receipt.closing_frame_id||
     Math.abs(assigned-receipt.total_hp_debit)>Math.max(ATOMIC_EPSILON,receipt.total_hp_debit*1e-6))return false;
  debit+=receipt.total_hp_debit;heal+=receipt.total_hp_heal;rebase+=receipt.total_maxhp_rebase;
 }
 return Math.abs(debit-ledger.totalHpDebit)<=Math.max(ATOMIC_EPSILON,ledger.totalHpDebit*1e-6)&&
  Math.abs(heal-ledger.totalHpHeal)<=Math.max(ATOMIC_EPSILON,ledger.totalHpHeal*1e-6)&&
  Math.abs(rebase-ledger.totalMaxHpRebase)<=Math.max(ATOMIC_EPSILON,Math.abs(ledger.totalMaxHpRebase)*1e-6);
}
// Hook A exit: pop frame. When the root frame closes, run the single
// conservation check per touched target and attach the certificate to each
// frame's pending hit resolution.
// A child can share its parent's subject without sharing its payment.
// Resolve on scope exit, when the actual interval (including descendants)
// is known. A debit followed by a refund is not an empty interval.
function closeExecutionInterval(tx,frame,ledger,end){
 const s=frame.scope,ref=s.hitReference;
 const opaque=!ref||(ref.nested??0)!==(ref.boundChildren??0);
 const neutral=!opaque&&!frame.executionConflict&&frame.openingBound&&ledger?.consistentUid&&String(frame.uid)===ledger.uid&&
  !s.nestedModifierConflict&&!s.mitigationModifierReused&&!s.nestedCrossThreadActivity&&
  !s.resourceIdentityUncertain&&!s.settlementDomainUncertain&&!frame.flowConflict&&
  !frame.atomicHpDebit&&!frame.atomicShieldDebit&&(ledger.lastTransfer??-1)<frame.hpSpan[0]&&
  frame.hpEndpoints[0]===frame.hpEndpoints[1]&&frame.hpEndpoints[1]===ledger.lastHpAfter&&
  sameMitigationTime(s.when,end)&&matchesOpeningAutoChessScope(s,end);
 // Also cover A -> B -> A. A foreign subject may have its own transfers.
 for(const parent of tx.stack){
  if(opaque)parent.executionConflict=true;
  if(parent.targetIndex!==frame.targetIndex)continue;
  if(!neutral||!sameMitigationTime(parent.scope.when,s.when)||
     parent.uid!==frame.uid||parent.targetId!==frame.targetId)
   parent.executionConflict=true;
 }
}
function atomicFrameExit(scope,end){
 if(stopped||fatal||!sameAtomicScope(scope.when))return;
 const closingId=scope.atomicFrameId??scope.atomicBoundaryId;
 const key=atomicTxKey(scope.when,scope.tid),tx=atomicTransactions.get(key);
 const frame=tx?.frames.get(closingId);
 if(!frame)return;
 // The queue can retire a child before its root closes. Bind the exact
 // frozen original and its observed scope at frame close. This table
 // belongs to the transaction and never authorizes a queue read.
 const original=atomicOriginalEvent(frame);
 if(original&&queueSettlementScopes.has(original))
  tx.originalScopes.set(original,queueSettlementScopes.get(original));
 if(tx.stack.at(-1)===frame)tx.stack.pop();
 else tx.incompleteCause??='stack_order';
 const ledger=atomicFindTarget(tx,frame.targetId);
 if((scope.atomicSourceConflict||scope.sourceReferenceUnknown)&&ledger){
  // A sibling can still publish this root. Preserve the observed debit in
  // the target balance, without naming an actor on the rejected frame.
  ledger.unattributedHpDebit+=frame.atomicHpDebit;
  frame.atomicHpDebit=0;frame.source=null;frame.sourceCharacterUid=null;
 }

 {
  frame.hpSpan[1]=tx.transfers.length;
  if(scope.hitReference)scope.hitReference.applyClose=hitReferenceBits(scope.mod,scope.hitAccumulatorClose);
 }
 if(frame.parentFrameId!==0){
  if(frame.targetIntervalOpening&&ledger?.openTargetInterval===frame.targetIntervalOpening){
   ledger.openTargetInterval=null;
   atomicCloseTargetWindow(tx,frame,ledger,end,frame.targetIntervalOpening);
   frame.targetIntervalOpening=null;
   frame.hpEndpoints[1]=frame.targetHpInterval?.hp_after??null;
  }else if(ledger){
   // A nested owner must close against its own target, even if a later
   // sibling would otherwise restore the root balance.
   const closing=atomicModifierClosingHp(frame,end,ledger.retirement?.cid,ledger.retirementCheck?ledger.subject.klass:null);
   frame.hpEndpoints[1]=closing;
   if(!Number.isFinite(closing)||closing!==ledger.lastHpAfter)ledger.hpDiscontinuity??='child_exit_balance_changed';
  }
  closeExecutionInterval(tx,frame,ledger,end);
  // Nothing is reread here. An unfinished wrapper can still transfer this
  // debit to another scope. In that case a later close cannot seal it.
  if(frame.atomicHpDebit>0&&frame.atomicHpEvent&&ledger&&frame.hpEndpoints[1]>0&&
     !ledger.writerPending&&!ledger.hpDiscontinuity&&!ledger.crossThreadDirty&&
     !scope.nestedCrossThreadActivity&&!scope.resourceIdentityUncertain&&sameMitigationTime(scope.when,end))
   frame.closedDebit=true;
  atomicCaptureComponentFacts(frame,ledger,end);
  return;
 }
 if(tx.stack.length){
  tx.incompleteCause??='stack_order';
  {
   atomicTransactions.delete(key);fatal='atomic HP root did not close its stack';return;
  }
 }
 atomicTransactions.delete(key);
 if(ledger){
  ledger.closingHp=atomicModifierClosingHp(frame,end,ledger.retirement?.cid,
    ledger.retirementCheck?ledger.subject.klass:null);
  {
   frame.hpEndpoints[1]=ledger.closingHp;
   if(ledger.closingHp!==ledger.lastHpAfter)ledger.hpDiscontinuity??='exit_balance_changed';
  }
 }
 atomicCaptureComponentFacts(frame,ledger,end);
 const overflowed=tx.incompleteCause!==null;
 if(overflowed)atomicLedgerOverflowed++;
 const boundFramesBySequence=new Map();
 for(const frame of tx.frames.values()){
  frame.atomicEventMatched=atomicFrameEventMatches(frame,closingId,tx.originalScopes);
  const event=atomicOriginalEvent(frame);
  frame.atomicEventBound=frame.atomicEventMatched&&event.frame===frame.scope.when.frame&&
   event.game_time===frame.scope.when.game_time&&
   tx.originalScopes.get(event)===frame.scope.when.settlementScope&&matchesOpeningAutoChessScope(frame.scope,event);
  if(!frame.atomicEventMatched)continue;
  const eventSequence=event.sequence,prior=boundFramesBySequence.get(eventSequence);
  if(prior){
   prior.atomicEventMatched=prior.atomicEventBound=false;
   frame.atomicEventMatched=frame.atomicEventBound=false;
  }else boundFramesBySequence.set(eventSequence,frame);
 }
 const targetUids=(tx.targets.size>1)?(tx.detachedTargets??new Map()):null;
 for(const frame of tx.frames.values()){
  const ledger=atomicFindTarget(tx,frame.targetId);
  if(!ledger)continue;
  if(targetUids&&frame.uid){
   const prior=targetUids.get(frame.uid);
   if(prior&&prior!==ledger)prior.consistentUid=ledger.consistentUid=false;
   else targetUids.set(frame.uid,ledger);
  }
  if(frame.scope.resourceIdentityUncertain)ledger.hpDiscontinuity??='target_identity_changed';
  if(ledger.windows){
   const window=frame.targetWindow,receipt=window?.receipt,hit=frame.atomicHpEvent;
   // A non-HP envelope observes a target balance but cannot own a
   // transfer. Require an actual same-window hit at the closing sequence.
   // Frames are visited in entry order, so its opening precedes all children.
   const opening=receipt?.frame_id===frame.frameId;
   if(opening&&!hit&&window.observationOnly&&
      !window.hasOwnTransfer&&frame.atomicHpDebit===0)receipt.version=5;
   if(!receipt||((opening&&receipt.version===4)||hit)&&!frame.atomicEventBound||
      hit&&(hit.target!==receipt.target_cid||hit.sequence<=receipt.entry_sequence||hit.sequence>receipt.exit_sequence)||
      (opening||hit)&&frame.scope.settlementDomainUncertain||frame.scope.nestedCrossThreadActivity)
    ledger.hpDiscontinuity??='unbound_target_window';
   else{
    window.assigned+=frame.atomicHpDebit;
    if(receipt.version===5&&hit?.sequence===receipt.exit_sequence)receipt.closing_frame_id=frame.frameId;
   }
  }
  ledger.frameCount++;
  // An operation outside settlement can still own a recovery or stationary write.
  if(frame.scope.settlementOutsideDomain===true&&!ledgerResourceTarget(frame.scope))ledger.outsideFrames++;
  ledger.attributedHpDebit+=frame.atomicHpDebit;
  if(frame.atomicEventBound)ledger.eventBoundHpDebit+=frame.atomicHpDebit;
  else ledger.unboundHpDebit+=frame.atomicHpDebit;
 }
 for(const ledger of tx.targets.values()){
  if(ledger.windows&&!atomicTargetWindowsConserve(ledger))ledger.hpDiscontinuity??='target_window_residual';
  const observed=Number.isFinite(ledger.hpBefore)&&Number.isFinite(ledger.closingHp)
   ?ledger.hpBefore-ledger.closingHp:null;
  const accounted=ledger.totalHpDebit-ledger.totalHpHeal-ledger.totalMaxHpRebase;
  if(ledger.writerPending)ledger.hpDiscontinuity??='unclosed_writer';
  const check=ledger.retirementCheck;
  if(ledger.retirement?.writer||check&&(check.pending||check.writerHp!==0||!check.endpoints.length))
   ledger.hpDiscontinuity??='retirement_order';
  const issue=overflowed?'transaction_incomplete':ledger.crossThreadDirty?'cross_thread':
   ledger.hpDiscontinuity?'hp_discontinuous':observed===null?'closing_hp_unavailable':
   Math.abs(observed-accounted)>Math.max(ATOMIC_EPSILON,Math.abs(accounted)*1e-6)?'hp_residual':null;
  const tolerance=Math.max(ATOMIC_EPSILON,Math.abs(ledger.totalHpDebit)*1e-6);
  const allocationValid=ledger.attributedHpDebit>=0&&ledger.eventBoundHpDebit>=0&&
   ledger.unattributedHpDebit>=0&&ledger.unboundHpDebit>=0&&ledger.totalHpDebit>=0&&
   Number.isFinite(ledger.attributedHpDebit+ledger.eventBoundHpDebit+ledger.unattributedHpDebit+
    ledger.unboundHpDebit+ledger.totalHpDebit)&&
   Math.abs(ledger.attributedHpDebit+ledger.unattributedHpDebit-ledger.totalHpDebit)<=tolerance&&
   Math.abs(ledger.eventBoundHpDebit+ledger.unboundHpDebit-ledger.attributedHpDebit)<=tolerance;
  const attributionIssue=issue!==null?'hp_unverified':!allocationValid?'attribution_residual':
   ledger.unattributedHpDebit>0?'unattributed_hp_debit':
   ledger.unboundHpDebit>0?'event_binding_incomplete':null;
  // Reuse the existing final enemy-domain decision, never infer exclusion
  // from a CID prefix or reread a retired frame. Mixed/unknown domains fail.
  ledger.outsideEnemyDomain=ledger.frameCount>0&&ledger.outsideFrames===ledger.frameCount;
  if(!ledger.outsideEnemyDomain&&(ledger.unboundHpDebit>0||ledger.unattributedHpDebit>0)){
   // A conserved but unregistered movement can be scoped by the consumer
   // only if this commit actually carries the evidence for every writer.
   if(issue!==null||!allocationValid||ledger.unattributedHpDebit>0)
    markDamageSettlementUnknown(end,'atomic HP debit lacks a frame or canonical event');
   hitReferenceSamples.orphanTargets++;
   hitReferenceSamples.orphanHp+=ledger.unboundHpDebit+ledger.unattributedHpDebit;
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
   ...(issue==='hp_discontinuous'?{hp_discontinuity_cause:ledger.hpDiscontinuity}:{})};
 }
 let unboundDebits;
 for(const frame of tx.frames.values()){
  const targetLedger=atomicFindTarget(tx,frame.targetId),ledger=targetLedger?.audit;
  if(targetLedger&&!targetLedger.outsideEnemyDomain&&!frame.atomicEventBound&&frame.atomicHpDebit>0){
   atomicUnboundHpFrames++;
   (unboundDebits??=new Set()).add(frame.frameId);
  }
  // Retain already-negative clock/scope diagnostics for an exact canonical
  // identity, but never emit a successful HP fact against an unbound frame.
  if(!ledger||!frame.atomicEventMatched||!frame.atomicEventBound&&ledger.hp_issue===null){
   atomicLedgerUnpublishedFrames++;continue;
  }
  const hpVerified=ledger.hp_issue===null;
  if(hpVerified)atomicLedgerConservedFrames++;else atomicLedgerUnconservedFrames++;
 }
 const retained=atomicEmitHpCommit(tx,scope,end,closingId,unboundDebits);
 if(unboundDebits&&(!retained||unboundDebits.size))
  markDamageSettlementUnknown(end,'atomic HP debit lacks a frame or canonical event');
}
function atomicLedgerQuality(){
 return {atomic_ledger_version:1,atomic_ledger_wire:true,transactions_open:atomicTransactions.size,
  ledger_coverage:ledgerCoverage(),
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
  diagnostic.target_hit=!!scope?.targetHit;
  diagnostic.target_hit_ambiguous=!!scope?.targetHitAmbiguous;
  diagnostic.modifier_reused=!!scope?.mitigationModifierReused;
  diagnostic.source_matches_scope=!!scope?.nativeModifierSource?.equals(source);
  diagnostic.target_matches_scope=!!scope?.target?.equals(target);
  diagnostic.scope_target_uid=scope?.settlementTargetUid??null;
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

 }catch(e){/* No target certificate is added from unreadable callbacks. */}
}
// Only friendly lifecycle exclusion consumes a count of setter attempts.
function noteModifierHpWriterAttempt(target,thread,attributeChange){
 if(!activeApplyScopes.size)return;
 for(const calls of activeApplyScopes.values())for(const scope of calls){
  // On C8 this is an exclusion guard for a retiring friendly identity
  // only. Opponent balances and their owners never use a writer count.
  if(scope.settlementDomainEntry?.kind!=='unrelated')continue;
  if(!scope.target?.equals(target))continue;
  scope.hpWriterCount=(scope.hpWriterCount||0)+1;
  if(attributeChange)scope.maxHpWriterCount=(scope.maxHpWriterCount||0)+1;
  if(thread!==scope.tid)scope.hpWriterCrossThread=true;
 }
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
function markUnclockedShield(frame,ownerScope=damageSettlementScope){
 if(ownerScope!==damageSettlementScope)return;
 if(!Number.isFinite(frame)){
  // A shield callback with no clock cannot certify zero for an open modifier.
  for(const modifiers of activeModifiers.values())
   for(const scope of modifiers)scope.unclockedShield=true;
 }
}
function damageTargetUid(target,verifiedFields=null){
 if(!enemyEntryConfig||!target||target.isNull())return null;
 if(verifiedFields!==null)return verifiedFields.targetUid||null;
 try{return target.add(0x18).readU32()||null;}catch(e){return null;}
}
const NESTED_ELEMENTAL_CHAIN_LIMIT=16;
function matchesOpeningAutoChessScope(scope,when){
 const stamp=when.native_autochess_scope;
 return scope.nativeScopeKey===undefined?stamp===undefined:
  !!scope.nativeScopeKey&&stamp?.status==='available'&&stamp.scope_key===scope.nativeScopeKey;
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

 if(source!==null&&sourceUid!==undefined)evidence={...evidence,source_character_uid:sourceUid};
 const event=enqueueEvent(source,kind,amount,when,proof,evidence);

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
 if(!skill)return false;
 try{return probeAdapter.eventCollectionOwner(event)==='foreign';}
 catch(e){return false;}
}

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

function recordEnemyHp(write,when,method,hp,maxHp){
 const {evidence,hpBefore}=write;
 if(maxHp!==null)evidence.enemy_max_hp=maxHp;
 evidence.hp_before=hpBefore;
 evidence.hp_after=hp;
 const observed=record(null,'enemy_hp',0,when,{method},evidence);
 return !!observed;
}
function recordHpContext(context,flush=true,preferredSequence=null){
 if(stopped||fatal)return false;
 if(hpContext.length>=HP_CONTEXT_BUFFER_LIMIT){
  hpContextDropped++;
  return false;
 }

 // Diagnostics do not advance the authoritative sequence. Attach late
 // diagnostics to the next event so repeating a read returns the same slice.
 const published=typeof __arkdpsPublicationJournal==='object'&&Number.isSafeInteger(__arkdpsPublicationJournal.publishedThrough)?__arkdpsPublicationJournal.publishedThrough:0;
 const immutable=Math.max(eventStore.readThrough,published),delivery=Number.isSafeInteger(preferredSequence)&&
  preferredSequence===sequence&&preferredSequence>immutable?preferredSequence:Math.max(sequence,immutable+1);
 const value=context;
 try{
  eventStore.appendContext(delivery,value);
  return true;
 }catch(error){
  hpContextDropped++;
  return false;
 }
}
function ackEvents(through){
 if(fatal)return {acknowledged:eventStore.acknowledged,error:fatal};
 return eventStore.ack(through);
}
// Form a terminal publication without serving a range or advancing the ACK
// watermark. Only the native journal can admit a read of this prefix.
function terminalProjection(after,through){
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
 return result;
}
function refreshEnemyEntryFrame(frame) {
 if(enemyEntryFrame!==null&&frame<enemyEntryFrame){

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
  {
   const tx=atomicWriter.atomicTx,owner=tx?.frames.get(atomicWriter.atomicOwnerId);
   const ledger=atomicFindTarget(tx,atomicWriter.key),transfer=atomicWriter.atomicTransfer;
   if(ledger&&transfer?.[0]===null&&transfer[1]==='finish'){
    transfer[4].sequence=event.sequence;
   }else if(ledger&&owner&&transfer?.[1]==='finish'&&tx.transfers[owner.lastDebit]===transfer){
    transfer[4]=event.sequence;
    atomicWriter.atomicFinishSequence=event.sequence;
    ledger.retirement={owner:owner.frameId,index:owner.lastDebit,method:label,
     uid:atomicWriter.uid,cid:evidence.target,when,sequence:event.sequence,writer:atomicWriter};
   }else if(ledger)ledger.hpDiscontinuity??='finish_missing_owner';
  }
 }else if(atomicWriter){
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
  ...(!scope.source.isNull()&&[1,2,3].includes(scope.type)?{nominalDirect:true}:{}),
  ...(scope.nominalMatch?{nominalMatch:scope.nominalMatch}:{})};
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
 scope.offerBits=raw;
 scope.mitigation=takeFormulaDamage(scope,source,type,raw);
 {
  const matched=scope.mitigation?.nominalMatch;
  if(matched&&matched.sourceUid===scope.nativeSourceInstanceUid&&matched.targetUid===scope.settlementTargetUid&&
     matched.sourceId===scope.source&&matched.targetId===scope.settlementDomainEntry?.id&&
     scope.mitigation.type===type)scope.atomicNominalEntryBits=raw;
 }
}
function atomicFormulaNominalMatch(scope,frame,hit,end,amount,accumulator,throughShield=false){
 const result=scope.mitigation,matched=result?.nominalMatch,raw=scope.atomicNominalEntryBits;
 if(!matched||scope.atomicHpReturn!==end||scope.mitigationModifierReused||!mitigationDamageType(frame.damageType)||
    !sameMitigationTime(scope.when,end)||result.type!==frame.damageType||raw===undefined||raw<0n||
    result.raw!==raw||
    matched.sourceUid!==(scope.settlementAnchor?.explicitNull?null:hit.source_instance_uid)||matched.targetUid!==frame.uid||
    matched.sourceId!==frame.source||matched.targetId!==hit.target||
    !result.source.equals(scope.nativeModifierSource)||!result.target.equals(scope.target))return null;
 const final=fixedBits(scope.mod.add(0x30).readS64());
 if(final<0n||Number(final)/4294967296!==amount||(BigInt(Number(final))!==final))return null;
 const match={formula_bits:String(result.raw),entry_bits:String(raw),return_bits:String(final),
  source_instance_uid:matched.sourceUid,target_uid:String(matched.targetUid),damage_type:result.type};
 if(!throughShield&&raw===final&&!matched.factory)return match;
 if(raw===0n||!throughShield&&final===0n)return null;
 // Require both Unit endpoints. Its return must precede the first debit.
 // With no debit only a fully absorbed, zero remainder can close this path.
 if(!accumulator||(accumulator.unit_return_bits!=='0')!==throughShield||
    raw>BigInt(Number.MAX_SAFE_INTEGER)||final>BigInt(Number.MAX_SAFE_INTEGER)||
    accumulator.unit_output!==amount)return null;
 if(accumulator.unit_input!==Number(raw)/4294967296){
  // Apply may transform its uniquely matched offer before its sole Unit.
  // Require a second unchanged pair (Unit in/out and Apply out), a real
  // debit, and no intervening layer. Never infer this edge from HP loss.
  const ref=scope.hitReference;
  if(throughShield||matched.factory||raw===final||!(frame.atomicHpDebit>0)||
     scope.settlementAnchor?.explicitNull||scope.resourceIdentityUncertain||
     ref.offer!==raw||frame.executionConflict||scope.nestedModifierConflict||
     (ref.nested??0)!==(ref.boundChildren??0)||accumulator.blocks.length||
     accumulator.unit_input!==amount)return null;
  match.unit_value_bits=String(final);
 }
 const at=scope.hitReference.unitAt,limit=frame.firstDebit??(final===0n?frame.hpSpan[1]:-1);
 if(!Number.isSafeInteger(at)||at<frame.hpSpan[0]||at>limit)return null;
 return {...match,unit_return_at:at};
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
 if(sourceId)try{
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
 if(scope.nominalEntry)try{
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
  if(scope.nominalMatch&&[1,2,3].includes(type)){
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
 if((sourceId||type===5&&source.isNull()))
  this.factory.result.nominalMatch={factory:true,sourceUid:source.isNull()?null:sourceUid,targetUid,sourceId,targetId};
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

     if(!awaitingEnemyTile.size&&!enemyBirthProofs.size&&!enemyHealthPhases.size&&!pendingEnemyRebirth.size&&!enemyHpWrites.size)return;
     const object=args[0],uid=object.add(0x18).readU32();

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
       // A later rebirth cannot revive a debit from the previous lifetime.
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
// A completed setter has already paid at its bound finish. A notification
// inside that same invocation has no spendable balance. Keep its observed
// boundaries separate from the transfer stream. Never assume that equal
// endpoints describe the unobserved interior of the notification.
function retirementMismatch(check,reason,hp=null,scopeState=null){
 // Keep a boundary mismatch even when the first interruption was only
 // the presence of a callback. Inner wrappers have no edge of their own.
 check.issue??={reason,hp:Number.isFinite(hp)?hp:null,
  ...(scopeState?{scope_state:scopeState}:{})};
 return null;
}
function retirementEndpoint(check,receiver,io,entry,writer){
 const {ledger,finish}=check,write=finish.writer,{enemy,key,atomicTx:tx}=write;
 if(receiver.threadId!==tx.thread||atomicTransactions.get(atomicTxKey(null,tx.thread))!==tx||
    enemyHpWrites.get(key)!==write||ledger.retirement!==finish||ledger.crossThreadDirty||
    finish.invalidated||!ledger.consistentUid||ledger.lastHpAfter!==0||
    !tx.stack.includes(tx.frames.get(finish.owner)))return retirementMismatch(check,'owner');
 const active=atomicTopFrameForTarget(tx,key);
 if(!active||active.uid!==finish.uid)return retirementMismatch(check,'owner');
 // Preserve the actual nested frame. Only the original may close the writer.
 if(active.frameId!==finish.owner){
  if(writer)return retirementMismatch(check,'owner');
  check.childScope=true;
 }
 io??=hpObservationIo(entry?'entry':'leave',enemy);
 const values=io.clock();
 const when=validatedClockValues(values[0],values[1],values[2],false,true,values[3]);
 if(!sameMitigationTime(finish.when,when))return retirementMismatch(check,'clock');
 if(!sameNativeEventScope(finish.when,when)){
  // Revision zero means the record offers no warm proof. It says nothing
  // about whether the game actually changed stage, round or mode.
  const rejection=when.native_autochess_scope?.rejection;
  const state=rejection?.stage===1&&rejection.revision===0?'no_revision':
   sameNativeEventScope(finish.when,finish.when)&&sameNativeEventScope(when,when)?'conflict':'unverified';
  return retirementMismatch(check,'scope',null,state);
 }
 let raw;
 if(entry){
  const [klass,uid]=io.identity(enemy);
  if(uid!==finish.uid)return retirementMismatch(check,'uid');
  if(!ledger.subject.klass.equals(ptr(klass.toString())))return retirementMismatch(check,'class');
  if(io.id(enemy)!==finish.cid)return retirementMismatch(check,'cid');
  raw=io.hp(enemy);
 }else{
  const closing=io.closing(enemy);
  if(closing[0]!==finish.uid)return retirementMismatch(check,'uid');
  raw=closing[1];
 }
 return observedRetryHp(raw);
}
// A post-finish call tree is evidence about ordering, never a transfer.
// Only a notification with no competing setter can still use the existing
// endpoint certificate. A null HP means this boundary could not be bound.
function retirementBoundary(check,receiver,io,tag){
 const {ledger,finish}=check,write=finish.writer,tx=write.atomicTx;
 let hp=null;
 try{hp=retirementEndpoint(check,receiver,io,tag>0,tag===0);}
 catch(_){retirementMismatch(check,'unavailable');}
 if(hp!==0)retirementMismatch(check,'hp',hp);
 // Positive tags open calls, negative tags close that 1-based row. Zero
 // closes the original writer. Positions are cursors in the root journal.
 if(!check.cut){
  const owner=atomicTopFrameForTarget(tx,write.key);
  check.edges.push([tag,tx.transfers.length,owner?.frameId??null,hp]);
 }
 return hp;
}
function openRetirementCheck(receiver,io,write,tag){
 const tx=write.atomicTx,ledger=atomicFindTarget(tx,write.key),finish=ledger?.retirement;
 if(!finish||!write.superseded||!write.atomicCompleted||finish.sequence!==write.atomicFinishSequence||
    finish.owner!==write.atomicOwnerId||finish.writer!==write)return false;
 const check=ledger.retirementCheck??={ledger,finish,endpoints:[],writerHp:null,edges:[],depth:0};
 if(check.finish!==finish||check.cut||check.writerHp!==null||check.depth>=ATOMIC_MAX_STACK||
    (tx.retirementCount??0)>=ATOMIC_MAX_FRAMES){
  check.cut=true;ledger.hpDiscontinuity??='retirement_order';return true;
 }
 tx.retirementCount=(tx.retirementCount??0)+1;
 const hp=retirementBoundary(check,receiver,io,tag);
 const edge=receiver.retirementEdge={check,hp,row:check.edges.length,parent:check.pending,tag};
 if(tag===1){
  if(check.pending)ledger.hpDiscontinuity??='retirement_order';
  else if(hp!==0)ledger.hpDiscontinuity??='retirement_open';
  check.notification=true;
 }
 check.pending=edge;check.depth++;
 return true;
}
function closeRetirementCheck(check,receiver,io,writer){
 const {ledger,pending}=check;
 if(check.cut||(writer?pending||check.writerHp!==null:!pending||pending!==receiver.retirementEdge)){
  check.cut=true;ledger.hpDiscontinuity??='retirement_order';return;
 }
 const outer=writer&&check.finish.writer.outerWriter;
 // Each wrapper must close, even though only the outermost one ends the window.
 const hp=outer?retirementWrapperHp(check,receiver,io):retirementBoundary(check,receiver,io,writer?0:-pending.row);
 if(outer&&hp!==0)retirementMismatch(check,'hp',hp);
 if(hp!==0)ledger.hpDiscontinuity??=writer?'retirement_return':'retirement_close';
 if(writer){if(!outer)check.writerHp=hp;return;}
 if(receiver.retry)receiver.retry.sample.after=hp;
 if(pending.tag===1){
  check.endpoints.push([pending.hp,hp]);check.notification=false;
 }
 check.pending=pending.parent;check.depth--;
}
function retirementWrapperHp(check,receiver,io){
 try{return retirementEndpoint(check,receiver,io,false,true);}
 catch(_){return retirementMismatch(check,'unavailable');}
}
function applyHpEntry(receiver,args,io,label,attributeChange,enemyOverride=null){
 if(stopped||fatal||(attributeChange&&args[1].toInt32()!==MAX_HP_ATTRIBUTE))return;
 // Keep every attempt while a modifier is open (including zero changes and
 // cross-thread writers). Outside settlement, only MaxHP dirty events matter.
 if(!attributeChange&&!activeApplyScopes.size)return;
 let enemyTarget=true;
 try{
  const enemy=enemyOverride??args[0],key=enemy.toString();
  if(enemy.isNull())return;
  const cause=attributeChange?'post_finish_max_hp_setter':'post_finish_hp_setter';
  const existing=enemyHpWrites.get(key);
  const checked=existing?.atomicFinishWhen&&existing.thread===receiver.threadId&&
   openRetirementCheck(receiver,io,existing,attributeChange?1:label==='Entity.SetHpInternalDirectly'?3:2);
  const simpleNotification=checked&&attributeChange&&!receiver.retirementEdge?.check.childScope;
  const retry=atomicObserveTargetActivity(key,cause,receiver.threadId,simpleNotification?existing.atomicTx:null);
  if(retry){
   receiver.retry=retry;
   if(receiver.retirementEdge)retry.sample.before=receiver.retirementEdge.hp;
  }
  noteModifierHpWriterAttempt(enemy,receiver.threadId,attributeChange);
  if(checked)return;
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

    existing.superseded=true;enemyStateUnknown=true;return;
   }
   if(existing.atomicTx){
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

  const deferScope=!attributeChange;
  const clockValues=io.clock();
  const when=validatedClockValues(clockValues[0],clockValues[1],clockValues[2],false,!deferScope,clockValues[3]);
  refreshEnemyEntryFrame(when.frame);
  if(awaitingEnemyTile.has(uid)||pendingEnemyRebirth.has(uid))return;

  if(!uid)throw new Error('missing enemy instance UID');
  const eid=io.id(enemy);if(!eid)throw new Error('missing source identity');
  const evidence={target:eid,target_instance:String(uid)};
  const rawHp=Number(io.hp(enemy))/4294967296;
  const hpBefore=Number.isFinite(rawHp)&&rawHp>=0&&rawHp<1e9?rawHp:null;
  if(hpBefore===null)throw new Error('enemy HP unreadable before setter');
  if(retry&&uid===retry.uid&&eid===retry.cid)retry.sample.before=hpBefore;
  const maxHpBefore=attributeChange?fixedArg(args[2]):null;
  receiver.write={enemy,key,uid,when,evidence,hpBefore,maxHpBefore,enemyTarget,deferScope,thread:receiver.threadId,superseded:false};
  atomicBeginHpWriter(receiver.write);
  if(existing){
   const nested=receiver.write,ledger=atomicFindTarget(existing.atomicTx,key);
   if(existing.atomicTx!==nested.atomicTx||existing.atomicOwnerId!==nested.atomicOwnerId||
      existing.uid!==uid||existing.evidence.target!==eid||ledger.lastHpAfter!==hpBefore||
      !sameMitigationTime(existing.when,when))ledger.hpDiscontinuity??='nested_writer_changed';
   existing.awaitingChild=false;
   nested.outerWriter=existing;nested.writerDepth=(existing.writerDepth??1)+1;
  }

  enemyHpWrites.set(key,receiver.write);
  beginEnemyHook(label);
 }catch(e){

  if(enemyTarget)enemyStateUnknown=true;
 }
}
function observedRetryHp(bits){
 const hp=Number(bits)/4294967296;
 return Number.isFinite(hp)&&hp>=0&&hp<1e9?hp:null;
}
function applyHpLeave(receiver,io,label){
 const retry=receiver.retry;
 if(receiver.retirementEdge)return closeRetirementCheck(receiver.retirementEdge.check,receiver,io,false);
 const write=receiver.write;
 if(!write)return;
 try{
  const {enemy,key,uid,when,evidence,hpBefore,maxHpBefore,deferScope,superseded}=write;
  if(enemyHpWrites.get(key)!==write){
   const interrupted=atomicFindTarget(write.atomicTx,key);
   if(interrupted)interrupted.hpDiscontinuity??='writer_return_order';
   return;
  }
  if(write.atomicFinishWhen){
   const ledger=atomicFindTarget(write.atomicTx,key);
   const finish=ledger?.retirement;
   if(finish?.writer===write){
    if(receiver.threadId!==write.thread||atomicTopFrameForTarget(write.atomicTx,key)?.frameId!==finish.owner)
     ledger.hpDiscontinuity??='retirement_order';
    if(ledger.retirementCheck)closeRetirementCheck(ledger.retirementCheck,receiver,io,true);
    finish.writer=write.outerWriter??null;
   }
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
  if(retry&&retry.sample.before!==null)retry.sample.after=hp;

  // Book the genuine native write against the attribution stack. A MaxHP
  // attribute change moves HP without being damage and conserves separately.
  atomicCompleteHpWriter(write,end,hp,receiver.threadId);
  if(write.containsWriter)return true;
  if(maxHpBefore===null)return true;
  const maxHp=write.enemyTarget?enemyMaxHp(enemy,io):null;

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
   if(recorded&&sequence>priorSequence){
    if(write.atomicTransfer[0]===null)write.atomicTransfer[4].sequence=sequence;
    else write.atomicTransfer[4]=sequence;
   }
   else if(hp!==hpBefore)atomicFindTarget(write.atomicTx,key).hpDiscontinuity??='unobserved_max_hp_change';
  }
  return recorded;
 }catch(e){

  if(write.atomicTx){
   const ledger=atomicFindTarget(write.atomicTx,write.key);
   if(ledger)ledger.hpDiscontinuity??='writer_close_unavailable';
  }
  if(write.enemyTarget)enemyStateUnknown=true;
 }
 finally{endEnemyHook(label);}
}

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
 if((owner==='Entity')&&name==='OnAfterOutputDamage'&&!outputObserverAvailable)return false;
 if(owner==='BlockDamage'&&name==='Execute')return (atomicShieldCopyMethod!==null)&&ptr(address).equals(atomicShieldCopyMethod);
 if(owner==='Entity'&&['ApplyModifier','OnAfterOutputDamage'].includes(name)
    ||owner==='Unit'&&name==='OnTakeDamage'
    ||owner==='Buff'&&name==='OnTakeDamage'
    ||owner==='BlockDamage'&&name==='_AssignDynamicVar'
    ||owner==='Character'||owner==='BattleController'&&name==='OnCharacterFinished')return true;
 return (traceHpContext&&(owner==='Entity'&&name==='OnTakeDamage'
   ||owner==='Unit'&&name==='OnAfterOutputDamage'));
}
for(const m of cfg.methods.filter(shouldObserveCallback)){
 hooks.push(registerProbeHook(ptr(m.address),{
  arkdpsName:m.owner+'.'+m.name,
  ...(m.owner==='Buff'&&m.name==='OnTakeDamage'&&probeAdapter.buffLeafMode
   ?{arkdpsBuffLeaf:atomicShieldBuffLeaf}:{}),
  onEnter(args){
   active++;epoch++;this.callbackEpoch=epoch;this.started=true;this.name=m.owner+'.'+m.name;this.tid=this.threadId;

   activeHooks.set(this.name,(activeHooks.get(this.name)||0)+1);
   if(this.name==='Entity.ApplyModifier'){
    if(settlementStudy)settlementStudy.open(this,args);
    for(const entry of stacks.get(this.tid)??[])
     if(entry.atomicShieldBuff?.active)atomicShieldCopyReject(entry.atomicShieldBuff,'intervening_modifier',this);
    let raw=activeApplyScopes.get(this.tid);
    if(raw){
     // The independent-writer certificate requires an unnested raw call,
     // including foreign/unknown calls absent from the money stack.
     if(raw.at(-1)?.hitReference){
      const ref=raw.at(-1).hitReference;ref.nested=(ref.nested??0)+1;
     }
    }else{raw=[];activeApplyScopes.set(this.tid,raw);}
    raw.push(this);
   }else if((this.name==='Unit.OnTakeDamage'||this.name==='BlockDamage.Execute'||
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
    if(this.name==='Buff.OnTakeDamage'){
     // Reserve the position before reading the receiver or clock. A failed
     // read still hides the caller until this invocation returns.
     const stack=stacks.get(this.tid)??[];
     stack.push(this);stacks.set(this.tid,stack);this.pushed=true;
     this.buffReceiver=args[0];
     this.when=time(false,false);
     atomicShieldBuffEnter(this,args);return;
    }
    this.when=time(false,false);
    if(this.name==='BlockDamage.Execute'){this.shieldCopyExecute=true;atomicShieldExecuteEnter(this,args);return;}
    if(this.name==='BlockDamage._AssignDynamicVar'&&atomicShieldCopyAssignEnter(this,args))return;
    if(this.name.endsWith('.OnAfterOutputDamage')){
     // args[0] is the hidden IL2CPP `this` receiver; modifier is args[1].
     this.mod=args[1];
     try{this.target=this.mod.add(0x10).readPointer();if(traceHpContext)this.hpBefore=modifierOpeningHp(this.target);}catch(e){this.target=null;this.hpBefore=null;}
     captureSettlementDomain(this);
     // Output verifies ownership only. Only Apply may register an original.
     try{atomicUseSourceReference(this,this.mod);}
     catch(e){this.source=null;this.sourceReadFailed=true;}
     if(traceHpContext){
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
       }else {
        // An output without an Apply owner is a coverage gap. It cannot
        // supply an original or be attached to a nearby hit.
        if(!this.modifierScope&&settlementScopeQualification(this,this.when)!=='outside')
         markDamageSettlementUnknown(this.when,'output has no ledger owner',this);
       }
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
     const sourceOwner=damageModifier(this.tid,this.mod);
     try{
      this.target=this.receiver&&!this.receiver.isNull()?this.receiver:this.mod.add(0x10).readPointer();
      // C8 takes enemy HP endpoints from Apply and its writers. Unit owns
      // the hit observation. Only tracing and the non-enemy lifecycle
      // check still consume a separate Unit balance.
      if(traceHpContext||sourceOwner?.settlementDomainEntry?.kind==='unrelated')
       this.hpBefore=modifierOpeningHp(this.target);
     }catch(e){atomicBindHpSource(this,sourceOwner);this.ignore=true;return;}
     try{atomicUseSourceReference(this,this.mod);}catch(e){this.source=null;}
     atomicBindHpSource(this,sourceOwner);
     try{this.amount=fp(this.mod.add(0x30));}catch(e){this.amount=null;}
     if(traceHpContext)try{this.real=fp(this.mod.add(0x48));}catch(e){this.real=null;}
     if(this.name==='Unit.OnTakeDamage'&&(this.source||sourceOwner?.settlementAnchor?.explicitNull)){
      const scope=sourceOwner;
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
        scope.targetHitAmbiguous=true;
       }else if(scope.targetHit||scope.targetCallbackMismatch){
        scope.targetHitAmbiguous=true;
        if(scope.targetCallbackMismatch)scope.targetCallbackMismatch={target:null,target_instance:null};
       }
       else{
        scope.targetHit={target:this.target,hpBefore:this.hpBefore,uid:damageTargetUid(this.target)};
        try{hitReferenceUnitEnter(this,scope);}catch(_){/* An unreadable Unit cannot establish absorption. */}
       }
      }
     }
     traceModifierPhase(this,'enter');
     return;
    }
    if(this.name==='Entity.ApplyModifier'){
     this.nativeScopeKey=nativeAutoStage?.enabled?(nativeAutoEffective?.scope_key??null):undefined;
     this.mod=args[1];
     try{this.target=this.mod.add(0x10).readPointer();this.hpBefore=modifierOpeningHp(this.target);}catch(e){this.target=null;this.hpBefore=null;}
     captureSettlementDomain(this);
     observeNestedTargetSettlement(this);
     try{atomicUseSourceReference(this,this.mod);}
     catch(e){this.source=null;this.sourceReadFailed=true;}
     // An independently observed source form or token host needs a same-scope return.
     if(this.sourceCharacterUid&&this.source?.startsWith('token_'))stampEventScope(this.when);
     if(this.sourceCharacterUid&&this.source==='char_002_amiya')beginAutoCharacterForm(this);
     if(enemyDamageReady&&this.sourceReadFailed)
      noteSettlementProofGap(this,this.when,'missing modifier source identity');
     // A covered target owns its changes even when there is no player to credit.
     // Only the interpreter consumes a formula or creates a player event.
     const resourceTarget=ledgerResourceTarget(this);
     const settlementSource=(this.source&&own(this.source))||this.sourceReferenceUnknown||
       this.nativeSourceNull;
     if(resourceTarget||settlementSource){
      if(!settlementSource)this.resourceOnly=true;
      enterModifier(this);
      const type=resourceTarget?this.settlementDomainEntry.type:this.mod.add(0x68).readS32();
      try{
       if(type===null){
        if(settlementSource)markDamageSettlementUnknown(this.when,'unreadable modifier operation',this);
        return;
       }
       if(settlementSource&&probeAdapter.directHealingProof&&type===4&&this.target&&!this.target.isNull())
        this.healingTarget={id:targetKey(this.target),uid:damageTargetUid(this.target)};
       if(enemyDamageReady)this.settlementTargetUid=damageTargetUid(this.target);
       captureSettlementAnchor(this,type);
       if(settlementSource){
        captureSettlementIssueSource(this);
        try{captureMitigation(this,this.mod.readPointer());}catch(e){/* Existing damage remains observable. */}
       }
      }finally{
       // Missing semantic evidence cannot suppress a covered target's writers.
       if(resourceTarget)atomicFrameEnter(this,this.hpBefore,this.tid,type);
      }
      if(!resourceTarget&&type!==4)
       atomicFrameEnter(this,this.hpBefore,this.tid,type);
     }
     traceModifierPhase(this,'enter');
     return;
    }
    this.bb=args[1];this.shieldModifierRef=args[2];
    try{this.damageTarget=this.shieldModifierRef.add(0x10).readPointer();}catch(e){this.damageTarget=null;}
    this.shieldScope=enemyDamageReady?shieldModifier(this.tid,this.shieldModifierRef,this.damageTarget,this.when):null;
    const s=stacks.get(this.tid)||[];
    if(!s.length){
     shieldUnknown=true;markUnclockedShield(this.when.frame,this.when.settlementScope);
     if(enemyDamageReady)markUnmatchedShield(this.tid,this.shieldModifierRef,this.damageTarget,this.when);
     this.ignore=true;return;
    }
    const receiver=s.at(-1).buffReceiver;
    this.buff=buff(receiver);
    if(enemyDamageReady&&!this.shieldScope&&this.buff.hasShield===1)
     markUnmatchedShield(this.tid,this.shieldModifierRef,this.damageTarget,this.when);
    if(this.shieldScope&&this.buff.hasShield===1){
     this.before=dynamic(this.bb);this.amount=fixedArg(args[4]);this.incoming=fp(this.shieldModifierRef.add(0x30));
     if([this.before,this.amount,this.incoming].every(value=>Number.isFinite(value)&&value>=0)&&
        this.amount<=this.incoming+0.01&&this.amount<=this.before+0.01)
      this.settlementShield=true;
     else this.shieldScope.numericShieldUnknown=true;
    }
    atomicShieldComponentBegin(this,receiver);
    try{this.source=entityId(this.buff.source);}catch(e){this.source=null;}
    // A non-player shield still absorbs damage dealt to that target, so the
    // hit's overkill cannot claim the absorbed part as its own excess.
    if(!own(this.source)){
     if(!this.source)shieldUnknown=true;
     markUnclockedShield(this.when.frame,this.when.settlementScope);this.ignore=!this.settlementShield;return;
    }
    if(this.buff.hasShield!==1||!['shining_s_2','catsld_t_1[core]'].includes(this.buff.key)){shieldUnknown=true;markUnclockedShield(this.when.frame,this.when.settlementScope);this.ignore=!this.settlementShield;return;}
    this.friendlyShield=true;
    this.sourceCharacterUid=sourceCharacterUid(this.buff.source,this.source);
    if(!this.settlementShield){this.before=dynamic(this.bb);this.amount=fixedArg(args[4]);this.incoming=fp(args[2].add(0x30));}
    if(!Number.isFinite(this.before)||this.before<0||!Number.isFinite(this.incoming)||this.incoming<0){shieldUnknown=true;markUnclockedShield(this.when.frame,this.when.settlementScope);this.ignore=true;return;}
   }catch(e){
    if(this.skillStart||this.skillEnd){skillUnknown=true;}
    else if(this.name==='Entity.ApplyModifier'){if(this.source&&own(this.source))unknownSources.add(this.source);else{skippedUnattributed++;}}
    else{
     shieldUnknown=true;markUnclockedShield(this.when?.frame,this.when?.settlementScope);
     if(enemyDamageReady&&this.shieldModifierRef&&this.when)
      markUnmatchedShield(this.tid,this.shieldModifierRef,this.damageTarget,this.when);
    }
    this.ignore=true;
   }
  },
  onLeave(result){
   let endStamp;
   try{
    if(this.pushed){
     try{
      // A stack-only Buff pop has no leave clock outside a publication.
      // Only active shield observers own closing witnesses.
      if(this.atomicShieldBuff)atomicShieldBuffExit(this,time(false,false));
     }
     finally{
      try{atomicShieldBuffAbort(this);}finally{leaveBuffInvocation(this);}
     }
     return;
    }
    const closedSource=(this.tracksModifier||this.atomicSourceOwner)&&atomicCloseHpSource(this);
    if(this.ignore&&this.name!=='Entity.ApplyModifier')return;
    // Every observation still closes its own clock. Only a publisher uses
    // the battle/round/owner graph. Unit, output and internal copy callbacks
    // verify this invocation, but never supply the original's event scope.
    const publishes=this.name==='Entity.ApplyModifier'||this.skillStart||this.skillEnd||this.friendlyShield;
    const end=endStamp=time(false,!!publishes);
    if((this.name==='Entity.ApplyModifier')&&this.tracksModifier)this.atomicHpReturn=end;
    // Unwind the shield role even when this callback contradicted the owner.
    // No target/output fallback may attribute a hit to either identity.
    if(this.atomicSourceConflict||this.atomicSourceOwner?.atomicSourceConflict)return;
    {
     if(this.hitReferenceBlock)this.hitReferenceBlock.close=hitReferenceBits(this.shieldModifierRef);
     if(this.hitReferenceAssign)this.hitReferenceAssign.assignClose=hitReferenceBits(this.shieldModifierRef);
    }
    if(this.shieldCopyExecute){atomicShieldExecuteExit(this,end);return;}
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
    if(this.name==='Unit.OnTakeDamage'){
     try{hitReferenceUnitExit(this,end);}catch(_){/* Missing Unit close leaves absorption unknown. */}
    }
    traceModifierPhase(this,'leave');
    if(this.name==='Entity.ApplyModifier'){
     traceNestedParents(this,'child_return');
     traceNestedParentFinal(this);
    }
    if(this.name.endsWith('.OnAfterOutputDamage')||this.name==='Entity.OnTakeDamage'||this.name==='Unit.OnTakeDamage'){
     if(this.ignore)return;
     if(!this.target||this.target.isNull())return;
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
     if(studyApplyResults)studyApplyExit(this,result);
     const ref=this.hitReference;
     if(ref?.deltaOpen===0n&&ref.units===1&&ref.unitAt!==undefined)try{
      if((result.toInt32()&255)===1){
       ref.signed=fixedBits(this.mod.add(0x48).readS64());
       ref.returned=true;
      }
     }catch(_){/* Absent result leaves existing independent axes intact. */}
     if(this.settlementDomainEntry?.type===null)return;
     const targetType=this.mod.add(0x60).readS32(),type=this.mod.add(0x68).readS32();
     if(closedSource&&ledgerResourceTarget(this))
      this.resourceSourceClosed=type===this.settlementDomainEntry.type&&targetType===this.settlementDomainEntry.targetType;
     const owned=this.source&&own(this.source);
     if([1,2,3,5].includes(type)){
       // Register only the original here. The finally path closes its frame.
       if(this.tracksModifier)finalizeModifierSettlement(this,end);
      return;
     }
     if(!owned||targetType!==0)return;
     if(type!==4){unknownSources.add(this.source);engagementUnknownSources.add(this.source);return;}
     const amount=fp(this.mod.add(0x30));
     const proof={method:this.name,type,target:targetType};
     if(probeAdapter.directHealingProof)proof.direct_healing=directHealingProof(this,amount);
     try{
      const uid=verifiedSourceInstance(this);
      record(this.source,'healing',amount,end,proof,uid?{source_instance_uid:uid}:null,this.sourceCharacterUid);
     }catch(e){reportEventRecordFailure(e);}
    }else{
     const after=dynamic(this.bb);
     if(!Number.isFinite(after)||after<0||Math.abs(this.before-after-this.amount)>0.01){shieldUnknown=true;markUnclockedShield(this.when.frame,this.when.settlementScope);if(this.shieldScope)this.shieldScope.numericShieldUnknown=true;return;}
     atomicShieldComponentEnd(this,after,end);
     if(this.settlementShield){
      // The verified blackboard decrement is a real shield debit for this hit.
      recordShieldDebit(this.shieldScope,this.damageTarget,this.tid,this.before-after);
     }
     if(!this.friendlyShield)return;
     try{record(this.source,'shield_absorbed',this.amount,end,{method:this.name,buff:this.buff.key,before:this.before,after,incoming:this.incoming},undefined,this.sourceCharacterUid);}catch(e){reportEventRecordFailure(e);}

    }
   }catch(e){
    if(this.skillStart||this.skillEnd){skillUnknown=true;}
    else if(this.name==='Entity.ApplyModifier'){
     if(enemyDamageReady&&this.tracksModifier)
      noteSettlementProofGap(this,endStamp,'modifier callback could not verify final settlement');
     if(this.source)unknownSources.add(this.source);else{skippedUnattributed++;}
    }
    else{shieldUnknown=true;markUnclockedShield(this.when.frame,this.when?.settlementScope);if(this.shieldScope)this.shieldScope.numericShieldUnknown=true;}
   }finally{
    atomicShieldComponentAbort(this);
    if(this.shieldCopyExecute&&this.shieldCopyParent?.active===this){
     atomicShieldCopyReject(this.shieldCopyParent,'execute_return_unavailable',this);this.shieldCopyParent.active=null;
    }
    if(this.name==='Entity.ApplyModifier'){
     if(settlementStudy)settlementStudy.close(this,result);
     const raw=activeApplyScopes.get(this.tid);
     const index=raw?.lastIndexOf(this)??-1;
     if(index>=0)raw.splice(index,1);
     if(raw?.length===0)activeApplyScopes.delete(this.tid);
    }
    if(this.tracksModifier){
     try{
      try{finalizeModifierSettlement(this,endStamp);}
      finally{if(this.atomicFrameId!==undefined||this.atomicBoundaryId!==undefined)atomicFrameExit(this,endStamp);}
     }finally{this.atomicHpReturn=null;}
     leaveModifier(this);
    }else if(this.atomicBoundaryId!==undefined)atomicFrameExit(this,endStamp);
    if(this.started){active--;const left=(activeHooks.get(this.name)||1)-1;if(left>0)activeHooks.set(this.name,left);else activeHooks.delete(this.name);}
   }
  }
 }));
 if(characterLifecycleMethods&&m.owner==='BattleController'&&m.name==='OnCharacterFinished'
    &&ptr(m.address).equals(characterLifecycleMethods.finish))characterLifecycleFinishedReady=true;
}
if(settlementStudy)settlementStudy.install();
installEnemyEntryHooks();
installCharacterBornHook();
installEnemyPhaseHook();
installEnemyStateHooks();
installMitigationHooks();
installSkillCastStateHook();
let terminalBoundary=null,terminalGeneration=0;
const terminalDiagnostics={destroy_entered:0,destroy_left:0,candidates:0,captured:0,rejected:0,invalidated:0,last_rejection:null,
 counter_attempts:0,counter_captured:0,counter_rejected:0,counter_last_rejection:null};
function terminalCounterQuality(){
 if((typeof probeAdapter.terminalCounterReadiness!=='function'))return {};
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
       if((typeof probeAdapter.captureTerminalCounters==='function')){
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
 return {enemy_hp_mode:'snapshots',enemy_entry_ready:enemyEntryReady,enemy_entry_unknown:enemyEntryUnknown,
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
  partial_damage_version:8,
  atomic_hp_settlement_version:8,atomic_hp_pending_frames:atomicHpPendingFrames,...atomicShieldCopyQuality(),...terminalCounterQuality(),
  atomic_source_reference_ready:!!atomicSourceReferenceClasses,
  source_character_uid_ready:sourceCharacterClasses!==null,
  boss_damage_ready:true,boss_damage_unknown:bossDamageUnknown,
  shield_unknown:shieldUnknown,damage_unknown:damageUnknown,engagement_unknown:engagementUnknown,
  skill_unknown:skillUnknown||!cfg.skillReady,skill_ready:!skillUnknown&&cfg.skillReady,
  ...damageSettlementQuality(),...atomicLedgerQuality(),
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

 resetDamageSettlementScope();
 stacks.clear();nativeSkillCastCalls.clear();activeModifiers.clear();activeApplyScopes.clear();
 formulaScopes.clear();pendingFormulaDamage.clear();activeDamageFactories.clear();
 enemyHpWrites.clear();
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
 // This explicit discard is also the only non-commit release of a
 // resource-only transaction. A regular scope reset must still detect it.
 atomicTransactions.clear();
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
 // A control can reset scope state only after every admitted replay closes.
 if(paused&&!capturePaused)captureInterrupted=true;
 captureBlocked=true;
 if(captureCallbacks||active||activeHooks.size)
  return {...captureControlStatus(),revision,retry:true};
 if(!paused&&(capturePaused||captureInterrupted))resetCaptureContexts();
 if(capturePaused!==paused||!paused&&captureInterrupted)captureGeneration++;
 capturePaused=paused;captureRevision=revision;captureBlocked=paused;captureInterrupted=false;
 return captureControlStatus();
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
  shield_frames:0,shield_targets:0,shield_unknown_frames:0,shield_unknown_targets:0};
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
  const terminal=terminalProjection(eventStore.retainedFloor,sequence);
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
  const rawTerminal=terminalProjection(eventStore.retainedFloor,sequence);
  if(rawTerminal.retry!==false)return null;
  const terminal={...rawTerminal,native_capture_scope_mode_epoch:record.facts.scope_mode_epoch};
  const {events:_events,hp_context:_context,after:_after,through:_through,terminal_only:_terminal,...fence}=terminal;
  return __arkdpsSnapshotPublication(fence,terminal);
 }
 const binding=probeAdapter.capturedPublicationBinding();if(!binding)return null;

 const current=time(true,false);if(!current)return null;
 if(binding.native_frame!==current.frame||Number(BigInt(binding.native_fixed_time))/4294967296!==current.game_time)return null;
 const value={frame:current.frame,game_time:current.game_time,sequence,epoch,active:0,active_hooks:[],error:fatal,stopped,native_capture_scope_mode_epoch:record.facts.scope_mode_epoch,
  ...eventQuality(current.frame),...binding,terminal_boundary:currentTerminalBoundary(),
  terminal_boundary_diagnostics:{...terminalDiagnostics},terminal_read_version:1};
 return __arkdpsSnapshotPublication(value);
 }catch(error){return null;}
}

// Worker-private control and commit operations. Mark, range and terminal
// requests must go through the immutable publication journal.
rpc.exports={
 ackEvents,
 setCapturePaused,
 captureControlStatus,
 stop(){stopped=true;if(typeof probeAdapter.discardInitialBoundary==='function')probeAdapter.discardInitialBoundary('stopped');
  for(const h of hooks)h.detach();
  const result={active,error:fatal};
  // The next regular event may never arrive after a published end. Preserve
  // only diagnostics in a separate, bounded stop receipt. Never extend or
  // rewrite a served range, the publication watermarks or an ACK.
  if(settlementStudy&&!active&&!fatal){
   try{result.native_study_stop=settlementStudy.stop();}
   catch(_){/* failure to inspect optional evidence cannot block teardown */}
  }
  return result;}
};
if(typeof __arkdpsPublicationJournal==='object')__arkdpsPublicationJournal.bindStore(eventStore.view());
probeHooksReady=true;
send({ready:true,arch:Process.arch,...(globalThis.arkdpsNativeAsyncCapture===true&&globalThis.__arkdpsSamplingCapturePlan?.complete===true&&typeof __arkdpsVerifiedSamplingCheckpoint==='function'?{native_sampling_version:1}:{}),capture_pause_version:1,skill_ready:!skillUnknown&&cfg.skillReady,
 ...(probeAdapter.terminalReadVersion===1?{terminal_read_version:1}:{}),
 autochess_round_start_ready:!!autoChessRoundResetMethod&&!cfg.autoChessRoundResetError,
 autochess_round_start_error:cfg.autoChessRoundResetError||null,
 coalesce_enemy_hp:false,trace_hp_context:traceHpContext,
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
