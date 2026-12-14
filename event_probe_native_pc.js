// ArkDPS event probe adapter v1; loaded with event_probe_runtime.js.
if(Process.platform!=='windows'||Process.arch!=='x64')throw new Error('Windows x64 process required');
const nativePcEventLayout=globalThis.arkdpsNativePcEventLayout===undefined?
 {characterData:0x538,enemyTile:0x360,battleControllerFieldCount:515,autoChessGameManagerFieldCount:152}:
 globalThis.arkdpsNativePcEventLayout;
if(!nativePcEventLayout||typeof nativePcEventLayout!=='object'||Object.keys(nativePcEventLayout).length!==4||
 ['characterData','enemyTile'].some(name=>{
  const offset=nativePcEventLayout[name];return !Number.isInteger(offset)||offset<0x10||offset>0x2000||offset%8!==0;
 })||['battleControllerFieldCount','autoChessGameManagerFieldCount'].some(name=>{
  const count=nativePcEventLayout[name];return !Number.isInteger(count)||count<1||count>1000;
 }))throw new Error('invalid verified PC event layout');
function classFieldOffsets(k){
 const n=k.add(0x124).readU16(),seen={};
 if(n>1000)throw new Error('invalid field metadata');
 // GetFields expands lazy field metadata without running a class constructor.
 // Do not dereference Class.fields until the official metadata iterator has
 // completed; even a fully initialized VM can leave BasicSkill.fields null.
 const getField=api('il2cpp_class_get_fields','pointer',['pointer','pointer']);
 const iterator=Memory.alloc(8),fields=[];iterator.writeU64(0);
 for(;;){
  const f=getField(k,iterator);if(f.isNull())break;
  if(fields.length>=n)throw new Error('field metadata count mismatch');
  fields.push(f);
 }
 if(fields.length!==n||k.add(0x124).readU16()!==n)throw new Error('field metadata count mismatch');
 const a=k.add(0x80).readPointer();
 if(n&&a.isNull())throw new Error('field metadata table missing');
 for(let i=0;i<n;i++){
  const f=fields[i];
  if(!f.equals(a.add(i*32)))throw new Error('field metadata iterator mismatch');
  if(!f.add(16).readPointer().equals(k))throw new Error('field owner mismatch');
  seen[f.readPointer().readCString()]=f.add(24).readS32();
 }
 return seen;
}
function classMethods(k){
 const n=k.add(0x120).readU16();
 if(n>2000)throw new Error('invalid method metadata');
 const getMethod=api('il2cpp_class_get_methods','pointer',['pointer','pointer']);
 const iterator=Memory.alloc(8),methods=[];iterator.writeU64(0);
 for(;;){
  const method=getMethod(k,iterator);if(method.isNull())break;
  if(methods.length>=n)throw new Error('method metadata count mismatch');
  methods.push(method);
 }
 if(methods.length!==n||k.add(0x120).readU16()!==n)throw new Error('method metadata count mismatch');
 const array=k.add(0x98).readPointer();
 if(n&&array.isNull())throw new Error('method metadata table missing');
 for(let i=0;i<n;i++)if(!methods[i].equals(array.add(i*8).readPointer()))
  throw new Error('method metadata iterator mismatch');
 return methods;
}
let nativeControllerClass=null,nativeGeneration=0,nativeLastBinding=null;
let nativeInitialBoundary=null;
// Sequence numbers belong to the process. Only a verified, fully acknowledged
// previous terminal can be the starting cursor of an immediately following game.
let priorNativeTerminal=null;
function rememberNativeTerminal(){
 priorNativeTerminal=null;
 const prior=currentTerminalBoundary();
 if(!prior)return;
 if(!probeHooksReady||prior.native_process_pid!==Process.id||prior.native_generation!==nativeGeneration||
    !prior.native_stage_id||prior.native_stage_id.toUpperCase().includes('AUTOCHESS')||
    !Number.isSafeInteger(sequence)||sequence<=0||sequence!==eventStore.acknowledged||
    sequence!==eventStore.retainedFloor||sequence!==eventStore.sequence)return;
 priorNativeTerminal=Object.freeze({native_process_pid:prior.native_process_pid,
  native_generation:prior.native_generation,native_stage_id:prior.native_stage_id,
  sequence:prior.sequence,epoch:prior.epoch,acknowledged:eventStore.acknowledged,
  damage_settlement_scope:prior.damage_settlement_scope});
}
function matchesPriorTerminal(prior,binding){
 return prior&&prior.native_process_pid===binding.native_process_pid
  &&prior.native_generation+1===binding.native_generation&&prior.native_stage_id===binding.native_stage_id
  &&prior.epoch<epoch&&prior.damage_settlement_scope<damageSettlementScope
  &&prior.sequence===sequence&&eventStore.acknowledged===sequence&&eventStore.retainedFloor===sequence
  &&eventStore.sequence===sequence;
}

const nativeInitialDiagnostics={attempts:0,captured:0,rejected:0,invalidated:0,last_rejection:null};
function countNativeInitial(key){nativeInitialDiagnostics[key]=Math.min(1000000,nativeInitialDiagnostics[key]+1);}
function discardNativeInitialBoundary(reason){
 if(reason!=='battle_initializing'&&reason!=='battle_started'&&reason!=='settlement_scope_changed')
  priorNativeTerminal=null;
 if(nativeInitialBoundary){countNativeInitial('invalidated');nativeInitialBoundary=null;nativeInitialDiagnostics.last_rejection=reason;}
}
function sameNativeInitialScope(binding,boundary){
 return binding&&binding.native_process_pid===boundary.native_process_pid
  &&binding.native_generation===boundary.native_generation&&binding.native_stage_id===boundary.native_stage_id
  &&damageSettlementScope===boundary.damage_settlement_scope
  &&['controller','native','logger','stats','level'].every(key=>binding.native_identity?.[key]===boundary.native_identity[key]);
}
function captureNativeInitialBoundary(invocation){
 countNativeInitial('attempts');
 const reject=reason=>{countNativeInitial('rejected');nativeInitialDiagnostics.last_rejection=reason;};
 try{
  if(!probeHooksReady)return reject('hooks_not_ready');
  if(fatal||stopped)return reject(fatal?'fatal':'stopped');
  if(active)return reject('callbacks_active');
  const binding=nativeBinding();
  if(!binding)return reject('binding_unavailable');
  if(nativeInitialBoundary&&sameNativeInitialScope(binding,nativeInitialBoundary))return;
  if(![0,1,3].includes(invocation.nativePreviousState))return reject('not_playing_transition');
  if(!invocation.nativeStateController||binding.native_identity.controller!==invocation.nativeStateController.toString())
   return reject('controller_mismatch');
  if(invocation.nativeStateController.add(0x228).readS32()!==2)return reject('not_playing');
  if(binding.native_frame!==0||binding.native_fixed_time!=='0')return reject('not_frame_zero');
  const observedSequence=sequence,transition=invocation.nativeInitialTransition;
  const prior=priorNativeTerminal;
  priorNativeTerminal=null;
  if(observedSequence!==0&&!atomicHpMain&&!matchesPriorTerminal(prior,binding))
   return reject('events_precede_initial_boundary');
  if(observedSequence!==0&&atomicHpMain&&(!transition||transition.sequence!==observedSequence||
     transition.acknowledged!==observedSequence||eventStore.acknowledged!==observedSequence||
     !Number.isSafeInteger(transition.generation)||binding.native_generation<=transition.generation||
     !Number.isSafeInteger(transition.scope)||damageSettlementScope<=transition.scope))
   return reject('events_precede_initial_boundary');
  const observedEpoch=epoch,observedScope=damageSettlementScope;
  const after=nativeBinding();
  if(!after||after.native_frame!==0||after.native_fixed_time!=='0'||active||sequence!==observedSequence
     ||observedSequence!==0&&eventStore.acknowledged!==observedSequence
     ||observedSequence!==0&&!atomicHpMain&&!matchesPriorTerminal(prior,after)
     ||epoch!==observedEpoch||damageSettlementScope!==observedScope
     ||!sameNativeInitialScope(after,{...binding,damage_settlement_scope:observedScope})
     ||invocation.nativeStateController.add(0x228).readS32()!==2)
   return reject('initial_observation_changed');
  nativeInitialBoundary=Object.freeze({version:observedSequence===0?1:2,source:'native-pc-producer',method:'BattleController.set_state',
   phase:'leave',state:2,hooks_ready:true,native_identity:Object.freeze({...after.native_identity}),
   native_stage_id:after.native_stage_id,native_generation:after.native_generation,
   native_process_pid:after.native_process_pid,native_frame:0,native_fixed_time:'0',
   frame:0,game_time:0,sequence:observedSequence,epoch:observedEpoch,active:0,damage_settlement_scope:observedScope,
   ...(observedSequence===0?{}:!atomicHpMain?{previous_terminal:prior}:{acknowledged_sequence:observedSequence,
    previous_native_generation:transition.generation,previous_damage_settlement_scope:transition.scope})});
  countNativeInitial('captured');nativeInitialDiagnostics.last_rejection=null;
 }catch(e){reject('initial_observation_unreadable');}
}
function nativeInitialEnvelope(binding){
 if(fatal||stopped)discardNativeInitialBoundary(fatal?'fatal':'stopped');
 if(nativeInitialBoundary&&binding&&!sameNativeInitialScope(binding,nativeInitialBoundary))
  discardNativeInitialBoundary('battle_scope_changed');
 // This is a historical start witness, not a replacement for the live mark.
 // Later events/ACKs do not change it; prefix completeness is checked by the host.
 return {initial_boundary:binding&&nativeInitialBoundary?nativeInitialBoundary:null,
  initial_boundary_diagnostics:{...nativeInitialDiagnostics}};
}
function captureNativeTerminalBinding(identity,stamp){
 const binding=nativeBinding();
 if(!binding||binding.native_frame!==stamp.frame
    ||Number(BigInt(binding.native_fixed_time))/4294967296!==stamp.game_time
    ||['controller','native','logger','stats','level'].some(key=>binding.native_identity[key]!==identity[key]))return null;
 // This is evidence observed before destruction, not a later native snapshot.
 // Detach the AutoChess body too: its cache may be retired after OnDestroy.
 const frozen=JSON.parse(JSON.stringify(binding));
 Object.freeze(frozen.native_identity);return Object.freeze(frozen);
}
function validateNativeTerminalBinding(candidate){
 // Closed-record projection runs after the callback's body wrapper has
 // returned. Terminal root witnesses belong to this captured body, while the
 // clock and optional stage text keep their own independent roles below.
 if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()){
  if(!capturedNativeTerminalRecord(__arkdpsReplayRecord()))return false;
  return __arkdpsReplayPoint('body',()=>validateNativeTerminalBindingPoint(candidate));
 }
 return validateNativeTerminalBindingPoint(candidate);
}
function validateNativeTerminalBindingPoint(candidate){
 if(candidate.native_process_pid!==Process.id||candidate.native_generation!==nativeGeneration)return false;
 const keys=['controller','native','logger','stats','level'],identity=candidate.native_identity;
 if(!identity||keys.some(key=>candidate[key]!==identity[key]))return false;
 const key=[...keys.map(name=>identity[name]),candidate.native_stage_id].join(':');
 if(nativeLastBinding?.key!==key)return false;
 const frame=captureClockFrame(),fixed=captureClockFixed().toString();
 if(frame!==candidate.frame||frame!==candidate.native_frame||fixed!==candidate.native_fixed_time
    ||Number(BigInt(fixed))/4294967296!==candidate.game_time)return false;
 // An empty singleton after destruction is expected. An unreadable slot is
 // not an empty singleton, and a newly installed controller is never this tail.
 const parent=nativeControllerClass.add(0x58).readPointer();
 if(parent.isNull())return false;
 const statics=parent.add(0xb8).readPointer();if(statics.isNull())return false;
 const controller=statics.readPointer();
 if(!controller.isNull()){
  if(controller.toString()!==identity.controller)return false;
  // Cleared destruction references do not constitute a new live binding. If
  // a retained reference is still readable, any non-NULL replacement is a
  // conflict. Released objects are not dereferenced as new live snapshots.
  try{if(!controller.readPointer().equals(nativeControllerClass))return false;}catch(e){}
  for(const [name,offset]of [['native',0x10],['logger',0xe0],['level',0x160]]){
   try{const root=controller.add(offset).readPointer();if(!root.isNull()&&root.toString()!==identity[name])return false;}
   catch(e){}
  }
  try{const stats=ptr(identity.logger).add(0x30).readPointer();
   if(!stats.isNull()&&stats.toString()!==identity.stats)return false;}catch(e){}
 }
 // A successfully read replacement stage is a conflict, not a missing view.
 // The frozen stage remains historical evidence when its object was released.
 try{const stage=ptr(identity.level).add(0x18).readPointer();
  if(!stage.isNull()){
   const value=typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()?__arkdpsReplayOptional('terminal.stage_text',()=>str(stage)):{available:true,value:str(stage)};
   if(value.available&&value.value!==candidate.native_stage_id)return false;
  }}catch(e){}
 return captureClockFrame()===frame&&captureClockFixed().toString()===fixed
  &&statics.readPointer().equals(controller)&&candidate.native_generation===nativeGeneration;
}
let nativeCaptureMetadata=null,nativeCaptureModeEpoch=0,nativeSourceReferenceMetadata=null;
let nativeCaptureModeHistory=new Map();
const nativeTerminalReplayRecords=new WeakMap();
function capturedNativeTerminalRecord(record){
 return typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()&&record===__arkdpsReplayRecord()
  &&record.edge==='leave'&&typeof __arkdpsReplayModeRecord==='function'
  &&nativeTerminalReplayRecords.get(record)===__arkdpsReplayModeRecord();
}
let nativeActiveHpContract=null;
function captureNativeHpObservation(edge,enemy){
 if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive()||__arkdpsReplayRecord().native_view!==true)return null;
 if(typeof __arkdpsOwnedHpObservation!=='function')return null;
 if(!nativeActiveHpContract||__arkdpsReplayRecord().edge!==edge)__arkdpsReplayGap('HP observation contract unavailable');
 return __arkdpsOwnedHpObservation(nativeActiveHpContract,enemy);
}
function prepareNativeCaptureMetadata(meta){
 if(globalThis.arkdpsNativeAsyncCapture!==true)return;
 nativeCaptureModeHistory.set(0,nativeAutoDesiredMode);
 const fields=meta.found.SkillData.add(0x80).readPointer(),count=meta.found.SkillData.add(0x124).readU16();
 const fieldType=api('il2cpp_field_get_type','pointer',['pointer']),classFrom=api('il2cpp_class_from_type','pointer',['pointer']);
 let stringClass=null;
 for(let i=0;i<count;i++){
  const field=fields.add(i*32);
  if(field.readPointer().readCString()==='prefabKey')stringClass=classFrom(fieldType(field));
 }
 if(!stringClass||stringClass.isNull()||className(stringClass)!=='String'||stringClass.add(0x18).readPointer().readCString()!=='System')
  throw new Error('capture String metadata unavailable');
 nativeCaptureMetadata={clock:meta.clock,string_class:stringClass.toString(),coalesce_enemy_hp:coalesceEnemyHp,collect_enemy_hp_changes:collectEnemyHpChanges,skill_offsets:{...meta.skillF},
  atomic_shield_copy:meta.atomic_shield_copy===true,
  ...(nativeSourceReferenceMetadata?{source_reference:nativeSourceReferenceMetadata}:{}),
  ...(meta.atomic_shield_total?{atomic_shield_total:meta.atomic_shield_total}:{}),
  ...(meta.atomic_nominal_result===true?{atomic_nominal_result:true}:{}),
  character_data_offset:nativePcEventLayout.characterData,enemy_tile_offset:nativePcEventLayout.enemyTile,
  skill_wait:meta.skillCastStateMethods?.wait??null,attack_type_offset:meta.mitigationMethods?.damageType??null,
  factory_addresses:meta.mitigationMethods?.factories?.map(x=>x.toString())??[],
  classes:Object.fromEntries(Object.entries(meta.found).filter(([,v])=>v&&!v.isNull()).map(([k,v])=>[k,v.toString()]))};
 nativeCaptureMetadata.hp_non_enemy_classes=[];
 const enemyClass=meta.found.Enemy;
 if(enemyClass&&!enemyClass.isNull()){
  const assignable=api('il2cpp_class_is_assignable_from','bool',['pointer','pointer']);
  for(const name of ['BObject','Entity','Unit','Character']){
   const candidate=meta.found[name];if(!candidate||candidate.isNull()||candidate.equals(enemyClass))continue;
   try{if(assignable(enemyClass,candidate)===false&&!nativeCaptureMetadata.hp_non_enemy_classes.includes(candidate.toString()))
    nativeCaptureMetadata.hp_non_enemy_classes.push(candidate.toString());}catch(error){/* No result is never exclusion evidence. */}
  }
 }
 Object.freeze(nativeCaptureMetadata.hp_non_enemy_classes);
 if(typeof __arkdpsPrepareColdMetadata==='function'){
  const extra=__arkdpsPrepareColdMetadata({...meta,native_capture:nativeCaptureMetadata});
  if(extra!==undefined){if(!extra||typeof extra!=='object')throw new Error('invalid cold metadata');Object.assign(nativeCaptureMetadata,extra);}
 }
 nativeCaptureMetadata.immutable_class_parents=typeof __arkdpsColdMetadataRead==='function';
 if(typeof __arkdpsBuildColdCapturePlan==='function')nativeCaptureMetadata.cold_plan=__arkdpsBuildColdCapturePlan(nativeCaptureMetadata);
 // Reuse only snapshots made and recursively authenticated by this owner.
 // Mutable setup objects are copied, never cached or frozen in place.
 for(const key of ['cold_plan','classes','skill_offsets','hp_non_enemy_classes','source_reference'])
  if(nativeCaptureMetadata[key]!==undefined)nativeCaptureMetadata[key]=sealedCaptureContract(nativeCaptureMetadata[key]);
 const sampling=nativeSamplingCapturePlan(nativeCaptureMetadata,
  typeof __nativeCaptureCapabilities==='function'?__nativeCaptureCapabilities():null);
 const previous=globalThis.__arkdpsSamplingCapturePlan;
 if(previous!==undefined&&JSON.stringify(previous)!==JSON.stringify(sampling))
  throw new Error('native sampling capture plan changed during setup');
 if(previous===undefined)Object.defineProperty(globalThis,'__arkdpsSamplingCapturePlan',{
  value:sealedCaptureContract(sampling),writable:false,configurable:false});
}
function nativeSamplingCapturePlan(metadata,capabilities){
 // A worker observation point, never a method address or a game invocation.
 // Clock witnesses bracket the same scope/publication/cold capture machinery.
 const fields=['clock_open','clock_close'].map((name,index)=>({field_id:index+1,
  phase:'checkpoint',name,role:name,root:'global_slot',root_index:0,pointer_offsets:[],offset:0,
  bytes:12,kind:'bytes',guard_id:1,guard_side:index?'after':'before',required:true}));
 return finalizeNativeCapturePlan({schema_version:1,complete:false,raw_collection:'all',
  name:'sampling checkpoint',address:'0x0',abi:'win64-gp',profile:'sampling_checkpoint',
  arg_count:0,arg_mask:0,globals:[metadata.clock.toString()],fields,max_bytes:65536,max_reads:4096,
  cold_plan:metadata.cold_plan,required_projections:['live_scope_guards','same_point_class_ancestry','full_native_binding']},
  metadata,capabilities);
}
const nativeCaptureColdBindings=new WeakMap();
let nativeCaptureColdRebuilding=false,nativeCaptureColdScope=null;
let nativeCaptureScopeRevision=0;
let nativeCaptureScopes=new Map();
function prepareNativeCaptureScope(cache,stage=nativeAutoStage,modeEpoch=nativeCaptureModeEpoch){
 if(typeof __publishCaptureScope!=='function')throw new Error('native scope publisher unavailable');
 const revision=nativeCaptureScopeRevision+1;
 if(!Number.isSafeInteger(revision))throw new Error('native capture scope revision exhausted');
 if(nativeCaptureScopes.size>=256)throw new Error('capture scope history budget exceeded');
 const graph=nativeCaptureScopeGraph(cache,stage,clock,revision,modeEpoch);
 const scopes=new Map(nativeCaptureScopes);scopes.set(revision,graph);
 return {graph,scopes};
}
function commitNativeCaptureScope({graph,scopes}){
 __arkdpsReplayDisallowQueueRecovery();
 try{__publishCaptureScope(graph);}catch(error){
  if(__arkdpsReplayActive())__arkdpsRejectReplayGraphCandidate(error,1);
  throw error;
 }
 nativeCaptureScopes=scopes;nativeCaptureScopeRevision=graph.revision;
 if(__arkdpsReplayActive())__arkdpsConfirmReplayGraph(1,graph.mode_epoch,graph.revision);
}
function publishNativeCaptureScope(){
 if(globalThis.arkdpsNativeAsyncCapture!==true)return;
 if(__arkdpsReplayRecordFailed())return;
 if(nativeCaptureColdRebuilding)nativeCaptureColdScope={cache:nativeAutoCache,stage:nativeAutoStage};
 else commitNativeCaptureScope(prepareNativeCaptureScope(nativeAutoCache));
}
function captureModeState(){return {version:1,mode_epoch:nativeCaptureModeEpoch,desired_mode:nativeCaptureModeHistory.get(nativeCaptureModeEpoch)??nativeAutoDesiredMode,effective_mode:nativeAutoEffective?.mode??null};}
function installCaptureMode(enabled,control){
 if(typeof enabled!=='boolean'||__arkdpsReplayActive())throw new Error('capture mode control during replay');
 if(!control||control.version!==1||!Number.isSafeInteger(control.mode_epoch)||control.mode_epoch!==nativeCaptureModeEpoch+1)throw new Error('invalid capture mode epoch');
 if(nativeCaptureModeHistory.size>=256)throw new Error('capture mode history budget exceeded');
 const modeEpoch=control.mode_epoch,desired=enabled?'all':'local';
 const receipt={version:1,mode_epoch:modeEpoch,desired_mode:desired,desired_mode_bit:enabled?1:0,effective_mode:nativeAutoEffective?.mode??null};
 const history=new Map(nativeCaptureModeHistory);history.set(modeEpoch,desired);
 if(globalThis.arkdpsNativeAsyncCapture===true){
  const previous=[...nativeCapturePublications.values()].at(-1)?.binding;
  const scope=previous&&!previous.native_autochess_context?prepareOrdinaryNativeCaptureScope(previous,modeEpoch)
   :prepareNativeCaptureScope(nativeAutoCache,nativeAutoStage,modeEpoch);
  const publication=previous?prepareNativeCapturePublication(previous,modeEpoch):null;
  // The native producer still uses the old epoch. The worker can discard the
  // unpublished target if either native graph publication fails.
  __publishCaptureScope(scope.graph);
  if(publication)__publishCapturePublication(publication.graph);
  nativeCaptureScopes=scope.scopes;nativeCaptureScopeRevision=scope.graph.revision;
  if(publication){nativeCapturePublications=publication.publications;nativeCapturePublicationRevision=publication.graph.revision;}
 }
 nativeCaptureModeHistory=history;nativeCaptureModeEpoch=modeEpoch;nativeAutoDesiredMode=desired;
 // A native invocation pins its entry epoch through its leave. A mode command
 // only installs immutable history; native producer swaps epoch after return.
 return receipt;
}
function retireCaptureGraphs(bounds){
 if(__arkdpsReplayActive()||!bounds||typeof bounds!=='object')throw new Error('invalid capture retirement');
 for(const [key,map,current]of [['scope_before',nativeCaptureScopes,nativeCaptureScopeRevision],['publication_before',nativeCapturePublications,nativeCapturePublicationRevision],['mode_before',nativeCaptureModeHistory,nativeCaptureModeEpoch]]){
  const bound=bounds[key];if(bound===undefined)continue;
  if(!Number.isSafeInteger(bound)||bound<0||bound>current)throw new Error('invalid capture retirement bound');
  for(const revision of map.keys())if(revision<bound)map.delete(revision);
 }
}
function withCapturedMode(record,body){
 if(!__arkdpsReplayActive())return body();
 const epoch=record.facts?.mode_epoch;
 if(!Number.isSafeInteger(epoch)||!nativeCaptureModeHistory.has(epoch))__arkdpsReplayGap('captured mode epoch unavailable',undefined,13);
 nativeAutoDesiredMode=nativeCaptureModeHistory.get(epoch);
 try{return body();}finally{nativeAutoDesiredMode=nativeCaptureModeHistory.get(nativeCaptureModeEpoch);}
}
function capturedCollectionMode(read){
 const record=__arkdpsReplayRecord(),epoch=record.facts?.scope_mode_epoch;
 if(!Number.isSafeInteger(epoch)||!nativeCaptureModeHistory.has(epoch))__arkdpsReplayGap('captured scope mode epoch unavailable',undefined,13);
 return read(nativeCaptureModeHistory.get(epoch));
}
function captureNativeInvocationRead(scope,read){
 if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive())return read();
 const record=__arkdpsReplayRecord(),invocation=scope?.nativeCaptureInvocation;
 if(typeof invocation!=='string'||typeof record.invocation_id!=='string')__arkdpsReplayGap('missing native scope invocation');
 if(scope.tid!==record.thread_id)throw new Error('cross-thread parent checkpoint');
 if(invocation===record.invocation_id)return __arkdpsReplayCheckpoint('body',record.checkpoint??0,read);
 const matches=(record.facts?.parent_checkpoints??[]).filter(point=>point.invocation_id===invocation);
 if(matches.length!==1||!Number.isSafeInteger(matches[0].checkpoint))__arkdpsReplayGap('missing exact parent checkpoint',undefined,6);
 return __arkdpsReplayCheckpoint('parent.body',matches[0].checkpoint,read);
}
const nativeContractSnapshots=new WeakSet();
function sealedCaptureContract(value){
 const path=new Set();
 function copy(item){
  if(item===null||item===undefined||typeof item==='string'||typeof item==='boolean')return item;
  if(typeof item==='number'){if(!Number.isFinite(item))throw new Error('non-JSON capture contract');return item;}
  if(typeof item!=='object')throw new Error('non-JSON capture contract');
  if(nativeContractSnapshots.has(item))return item;
  if(path.has(item))throw new Error('cyclic capture contract');
  const array=Array.isArray(item),prototype=Object.getPrototypeOf(item);
  if(!array&&prototype!==null&&prototype.constructor?.name!=='Object')throw new Error('non-JSON capture contract');
  path.add(item);const result=array?new Array(item.length):{};
  for(const key of Object.keys(item)){
   const property=Object.getOwnPropertyDescriptor(item,key);
   if(!property||!Object.prototype.hasOwnProperty.call(property,'value'))throw new Error('non-JSON capture contract');
   Object.defineProperty(result,key,{value:copy(property.value),writable:true,enumerable:true,configurable:true});
  }
  path.delete(item);Object.freeze(result);nativeContractSnapshots.add(result);return result;
 }
 return copy(value);
}
function prepareNativeCaptureHook(address,callbacks){
 if(globalThis.arkdpsNativeAsyncCapture!==true)return;
 if(!nativeCaptureMetadata||typeof callbacks.arkdpsName!=='string')throw new Error('native hook capture metadata/name missing');
 const plan=nativeCapturePlan(callbacks.arkdpsName,address,nativeCaptureMetadata);
 const capabilities=typeof __nativeCaptureCapabilities==='function'?__nativeCaptureCapabilities():null;
 callbacks.arkdpsCaptureContract=sealedCaptureContract({...finalizeNativeCapturePlan(plan,nativeCaptureMetadata,capabilities),mode_epoch:nativeCaptureModeEpoch});
 const directContract=callbacks.arkdpsCaptureContract;
 if(!directContract.buff_identity_demand||directContract.name!=='Buff.OnTakeDamage')
  delete callbacks.arkdpsBuffLeaf;
 const direct=plan.profile==='hp'&&plan.name==='Entity.SetHpInternal'&&typeof __arkdpsIsPreparedHpObservation==='function';
 for(const member of ['arkdpsDirectHpEntry','arkdpsDirectHpLeave']){
  const stateCallback=callbacks[member];
  if(!direct||typeof stateCallback!=='function'){delete callbacks[member];continue;}
  // The bridge has set body/current checkpoint/auto before this controlled
  // entry. Only an actual native-issued packet for this contract may enter.
  callbacks[member]=member==='arkdpsDirectHpEntry'?function(enemy,issuedIo){
   const modeRecord=typeof __arkdpsReplayModeRecord==='function'?__arkdpsReplayModeRecord():__arkdpsReplayRecord();
   return withCapturedMode(modeRecord,()=>{
    if(modeRecord.edge!=='entry'||__arkdpsIsPreparedHpObservation(issuedIo,directContract,enemy)!==true)__arkdpsReplayGap('unverified prepared HP observation');
    return stateCallback.call(this,enemy,issuedIo);
   });
  }:function(issuedIo){
   const modeRecord=typeof __arkdpsReplayModeRecord==='function'?__arkdpsReplayModeRecord():__arkdpsReplayRecord();
   return withCapturedMode(modeRecord,()=>{
    if(modeRecord.edge!=='leave'||__arkdpsIsPreparedHpObservation(issuedIo,directContract)!==true)__arkdpsReplayGap('unverified prepared HP observation');
    return stateCallback.call(this,issuedIo);
   });
  };
 }

 for(const edge of ['onEnter','onLeave'])if(typeof callbacks[edge]==='function'){
  const callback=callbacks[edge],contract=callbacks.arkdpsCaptureContract;
  callbacks[edge]=contract.profile==='hp'?function(...args){
   const previous=nativeActiveHpContract;nativeActiveHpContract=contract;
   try{return withCapturedMode(__arkdpsReplayActive()?__arkdpsReplayRecord():null,()=>__arkdpsReplayPoint('body',()=>callback.apply(this,args)));}
   finally{nativeActiveHpContract=previous;}
  }:function(...args){
   if(edge==='onLeave'&&contract.name==='BattleController.Destroy'&&contract.complete===true&&__arkdpsReplayActive()){
    const record=__arkdpsReplayRecord();
    if(record.edge==='leave'&&typeof __arkdpsReplayModeRecord==='function')
     nativeTerminalReplayRecords.set(record,__arkdpsReplayModeRecord());
   }
   return withCapturedMode(__arkdpsReplayActive()?__arkdpsReplayRecord():null,()=>__arkdpsReplayPoint('body',()=>callback.apply(this,args)));
  };
 }

}
const probeAdapter={
 captureTerminalCounters:captureNativeTerminalCounters,
 terminalCounterReadiness(){
  const ready=!!nativeCaptureMetadata?.terminal_counter_types;
  return {ready,setup_rejection:ready?null:nativeCaptureMetadata?.terminal_counter_setup_rejection??
   (globalThis.arkdpsNativeAsyncCapture===true?'counter_layout_not_ready':'native_owned_capture_unavailable')};
 },
 capturedTerminalRecord:capturedNativeTerminalRecord,
 verifiedSamplingCheckpoint(record){
  return typeof __arkdpsVerifiedSamplingCheckpoint==='function'&&__arkdpsVerifiedSamplingCheckpoint(record)===true;
 },
 prepareCaptureMetadata:prepareNativeCaptureMetadata,prepareCaptureHook:prepareNativeCaptureHook,publishCaptureScope:publishNativeCaptureScope,publishCapturePublication:publishNativeCapturePublication,capturedPublicationBinding:nativeCapturedPublicationBinding,
 configureAtomicShieldTotal(plan){if(nativeCaptureMetadata)nativeCaptureMetadata.atomic_shield_total=plan;},
 configureSourceReference(classes){
  nativeSourceReferenceMetadata=Object.freeze({Modifier:classes.Modifier.toString(),Entity:classes.Entity.toString()});
  if(nativeCaptureMetadata)nativeCaptureMetadata.source_reference=nativeSourceReferenceMetadata;
 },
 diagnosticObserverAvailable(){
  if(globalThis.arkdpsNativeAsyncCapture!==true)return true;
  return typeof __nativeCaptureCapabilities==='function'&&__nativeCaptureCapabilities()?.diagnostic_observer_version===1;
 },
 supportObserverAvailable(){
  if(globalThis.arkdpsNativeAsyncCapture!==true)return true;
  return typeof __nativeCaptureCapabilities==='function'&&__nativeCaptureCapabilities()?.support_observer_version===1
   &&typeof __arkdpsNativeGroupStatus==='function';
 },
 projectionLeafByteArrayAvailable(){
  try{return typeof __nativeCaptureCapabilities==='function'&&
   __nativeCaptureCapabilities()?.projection_leaf_byte_array_version===1;}catch(_){return false;}
 },
 supportLocalScopeAvailable(){
  try{return typeof __nativeCaptureCapabilities==='function'&&
   __nativeCaptureCapabilities()?.support_local_scope_version===1;}catch(_){return false;}
 },
 supportCaptureReady(details=false,scopePolicy='full'){
  const finish=(available,evidence=null)=>details?{available,evidence}:available;
  if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive())return scopePolicy==='receiver_only'?finish(false):true;
  const record=__arkdpsReplayRecord(),checkpoint=record.checkpoint??0;
  const evidence={requested_role:'body',status:'unavailable',checkpoint,group_count:null,group_status:null};
  if(scopePolicy==='receiver_only'){
   if(record.facts?.support_local_scope!==true||record.facts?.capture_concurrent===true||
      record.facts?.mode_epoch!==record.facts?.scope_mode_epoch)return finish(false,evidence);
  }else if(scopePolicy!=='full'||record.facts?.support_local_scope===true||record.facts?.scope_unavailable===true||!Number.isSafeInteger(record.facts?.scope_revision))return finish(false,evidence);
  if(record.native_view===true){
   if(typeof __arkdpsNativeGroupStatus!=='function'||typeof __arkdpsNativePoint!=='function')return finish(false,evidence);
   const group=__arkdpsNativeGroupStatus('body',checkpoint);
   evidence.group_count=group&65535;evidence.group_status=(group>>>16)&255;
   if((group>>>24)===0||evidence.group_status!==0){evidence.status=(group>>>24)===0?'missing':'unreadable';return finish(false,evidence);}
   for(const role of ['clock_open','clock_close']){const point=__arkdpsNativePoint(role,checkpoint);
    if((point>>>24)!==1||((point>>>16)&255)!==0)return finish(false,{requested_role:role,status:(point>>>24)===0?'missing':'unreadable',checkpoint,group_count:(point>>>24)===0?0:(point>>>24)===1?1:null,group_status:(point>>>16)&255});}
   return finish(true);
  }
  const fields=(record.fields??[]).filter(field=>(field.checkpoint??0)===checkpoint);
  const body=fields.filter(field=>field.role==='body');
  evidence.group_count=body.length;
  if(!body.length||body.some(field=>field.status!=='ok')){evidence.status=body.length?'unreadable':'missing';return finish(false,evidence);}
  for(const role of ['clock_open','clock_close']){const held=fields.filter(field=>field.role===role);
   if(held.length!==1||held[0].status!=='ok')return finish(false,{requested_role:role,status:held.length===0?'missing':held.length>1?'ambiguous':'unreadable',checkpoint,group_count:held.length,group_status:null});}
  return finish(true);
 },
 captureAuthorityRead(role,read){
  if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive())return {available:true,value:read()};
  const record=__arkdpsReplayRecord(),checkpoint=record.checkpoint??0;
  const evidence={requested_role:role,status:'unavailable',checkpoint,group_count:null,group_status:null};
  if(record.native_view===true){
   if(typeof __arkdpsNativeGroupStatus!=='function')return {available:false,value:null,evidence};
   const group=__arkdpsNativeGroupStatus(role,checkpoint);
   evidence.group_count=group&65535;evidence.group_status=(group>>>16)&255;
   if((group>>>24)!==1||evidence.group_status!==0||evidence.group_count!==1){evidence.status=(group>>>24)===0?'missing':evidence.group_count!==1?'ambiguous':'unreadable';return {available:false,value:null,evidence};}
  }else{
   const fields=(record.fields??[]).filter(field=>field.role===role&&(field.checkpoint??0)===checkpoint);
   evidence.group_count=fields.length;
   if(fields.length!==1||fields[0].status!=='ok'){evidence.status=fields.length===0?'missing':fields.length>1?'ambiguous':'unreadable';return {available:false,value:null,evidence};}
  }
  return {available:true,value:__arkdpsReplayPoint(role,read)};
 },
 captureTraceRead(role,read){
  if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive())return {available:true,value:read()};
  const record=__arkdpsReplayRecord();
  // A failed diagnostic point must not call ReplayGap or poison an existing
  // money lease. Only a uniquely present, successful owned point is read.
  if(record.native_view===true){
   if(typeof __arkdpsNativePoint!=='function')return {available:false,value:null};
   const point=__arkdpsNativePoint(role,record.checkpoint??0);
   if((point>>>24)!==1||((point>>>16)&255)!==0)return {available:false,value:null};
  }else{
   const fields=(record.fields??[]).filter(field=>field.role===role&&(field.checkpoint??0)===(record.checkpoint??0));
   if(fields.length!==1||fields[0].status!=='ok')return {available:false,value:null};
  }
  return __arkdpsReplayOptional(role,read);
 },
 captureCharacterFormPoint:capturedCharacterFormPoint,captureTokenHostEvidence:capturedTokenHostEvidence,
 captureRootRead(side,read){
  if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive()&&__arkdpsReplayRecord().facts?.cold_revision!==undefined)
   return __arkdpsReplayWitness('cold.root_'+side,read);
  return read();
 },
 captureBindingRead(read,options={}){
  if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive())return read();
  const record=__arkdpsReplayRecord();
  if(record.facts?.cold_revision!==undefined){
   const captured=prepareCapturedColdBinding(record);if(!captured)return null;
   const binding=JSON.parse(JSON.stringify(captured));
   if(options.captureRoundStart!==true){delete binding.lifecycle_baseline;delete binding.live_character_collection_empty;delete binding.live_character_data_uids;}
   return binding;
  }
  return nativeCapturedPublicationBinding(true);
 },
 captureValidatedClockSample,captureHpObservation:captureNativeHpObservation,captureScopePoint:capturedNativeScopePoint,omitInactiveEvent:omitNativeInactiveEvent,captureModeState,installCaptureMode,retireCaptureGraphs,captureRecordMode:withCapturedMode,captureCollectionMode:capturedCollectionMode,captureInvocationRead:captureNativeInvocationRead,
 captureClassIdentity(klass,name,namespace){
  if(typeof __arkdpsColdClassIdentity!=='function')__arkdpsReplayGap('immutable class identity not frozen');
  return __arkdpsColdClassIdentity(klass,name,namespace);
 },
 captureClassLineage(klass){
  if(typeof __arkdpsColdClassLineage!=='function')__arkdpsReplayGap('immutable class lineage not frozen');
  return __arkdpsColdClassLineage(klass);
 },
 captureImmutableMetadata(address,size){
  if(typeof __arkdpsColdMetadataRead==='function')return __arkdpsColdMetadataRead(address,size);
  if(typeof __arkdpsReplayActive==='function'&&__arkdpsReplayActive())__arkdpsReplayGap('immutable metadata not frozen');
  return address.readByteArray(size);
 },
 captureClockPair(clock){return typeof __arkdpsOwnedClockPair==='function'?__arkdpsOwnedClockPair(clock):null;},
 captureBuffIdentity(buff,modifier){
  if(typeof __arkdpsOwnedBuffIdentity!=='function')return null;
  const view=__arkdpsOwnedBuffIdentity(buff,modifier);
  if(!view)return null;
  return this.decodeBuffIdentity(buff,view);
 },
 decodeBuffIdentity(buff,view,leaf=false){
  const address=at=>leaf?view.getBigUint64(at,true):'0x'+view.getBigUint64(at,true).toString(16);
  // Only a window with a child can compare the key or publish a layer.
  // A leaf still requires a successful, non-empty UTF-16 read this entry.
  let key='';
  if(!leaf)for(let i=112;i<view.byteLength;i+=2)key+=String.fromCharCode(view.getUint16(i,true));
  const actor=address(16);
  const missing=actor===(leaf?0n:'0x0');
  return {buff:leaf?buff:buff.toString(),buffClass:address(8),buffUid:view.getUint32(80,true),
   buffKey:key,buffSource:actor,blackboard:address(24),hasShield:view.getUint8(108),
   source:address(40),sourceClass:address(48),sourceUid:view.getUint32(88,true),
   target:address(56),targetClass:address(64),targetUid:view.getUint32(92,true),
   targetType:view.getInt32(96,true),type:view.getInt32(100,true),cancel:view.getInt32(104,true),
   amount:Number(view.getBigInt64(72,true))/4294967296,
   buffSourceClass:missing?null:address(32),buffSourceUid:missing?null:view.getUint32(84,true)};
 },
 buffLeafMode(mode){
  return typeof __arkdpsReplayActive==='function'&&!__arkdpsReplayActive()&&__nativeReplayHealthy()===true&&
   typeof __arkdpsSealedProvider==='function'&&!!__arkdpsSealedProvider()&&mode===nativeCaptureModeEpoch&&
   nativeCaptureModeHistory.has(mode)&&nativeAutoDesiredMode===nativeCaptureModeHistory.get(mode);
 },
 captureRead(role,read){return typeof __arkdpsReplayWitness==='function'?__arkdpsReplayWitness(role,read):read();},
 moduleName:'GameAssembly.dll',imageSizeType:'size_t',requiredClasses:['LevelData'],allowNullClassRows:true,
 characterDataOffset:nativePcEventLayout.characterData,enemyTileOffset:nativePcEventLayout.enemyTile,
 autoChessFieldCounts:{BattleController:nativePcEventLayout.battleControllerFieldCount,
  AutoChessGameManager:nativePcEventLayout.autoChessGameManagerFieldCount},
 controllerFields:{s_fixedFrameCnt:0x14,s_fixedPlayTime:0x18,m_logger:0xe0,m_levelData:0x160,m_state:0x228},
 validateClasses(found){expectFields(found.LevelData,{levelId:0x18});nativeControllerClass=found.BattleController;},
 validateTerminalController(){},terminalRequired:true,loggerOffset:0xe0,levelOffset:0x160,
 clockRegressed(previous,frame,game_time){return frame<previous.frame||game_time<previous.game_time;},
 onClockRegression(){discardNativeInitialBoundary('clock_regressed');nativeGeneration++;nativeLastBinding=null;},
 // Windows x64 puts the large return buffer in RCX and shifts explicit arguments.
 factoryArgument(args,index){return args[index+1];},
 factoryStorage(args){return args[0];},
 scopedModifierTrace:true,directHealingProof:true,
 terminalReadVersion:1,captureTerminalBinding:captureNativeTerminalBinding,
 validateTerminalBinding:validateNativeTerminalBinding,
 supportsAutoChessAllDefense:true,
 setAutoChessMode,
 eventCollectionOwner:autoEventOwner,
 stampClock(when){stampAutoChessClock(when);},
 baselineEnvelope(fields,records,acknowledged,through){return discardedAutoChessSkills(fields,records,acknowledged,through);},
 prepareEventEnvelope(){return prepareAutoChessRetryBody(typeof __nativeActive==='function');},
 pendingMarkCallbacks(){return typeof __nativeActive==='function'?__nativeActive():0;},
 markEntryCallbacks(){return typeof __arkdpsMarkEntryActive==='function'?__arkdpsMarkEntryActive():this.pendingMarkCallbacks();},
 readEnvelope(prepared){
  const binding=nativeBinding(prepared);
  return {fields:{scoped_trace_count:scopedTraceCount,scoped_trace_dropped:scopedTraceDropped,
   ...binding,...nativeInitialEnvelope(binding),retry:binding===null,
   ...(!binding&&nativeAutoBindingDiagnostic?{autochess_binding_diagnostic:nativeAutoBindingDiagnostic}:{})},ready:binding!==null};
 },
 markEnvelope(current,prepared){
  const binding=nativeBinding(prepared);
  return {fields:{...binding,...nativeInitialEnvelope(binding),
   ...(!binding&&nativeAutoBindingDiagnostic?{autochess_binding_diagnostic:nativeAutoBindingDiagnostic}:{})},ready:!(binding===null||current&&binding.native_frame!==current.frame
   ||current&&Number(BigInt(binding.native_fixed_time))/4294967296!==current.game_time)};
 },
 enterTerminalStateHook(invocation,args){
  // The shared transition handler retires the old terminal before setting the new state.
  // Read the existing fence before entering this callback's busy interval.
  try{if(terminalBoundary)rememberNativeTerminal();}catch(e){priorNativeTerminal=null;}
  beginEnemyHook('BattleController.set_state');invocation.nativeStateHook=true;
  // This entry witness precedes the owned playing transition and its scope
  // reset. A later global sequence alone cannot establish a fresh zero point.
  invocation.nativeInitialTransition=atomicHpMain?Object.freeze({sequence,acknowledged:eventStore.acknowledged,
   generation:nativeGeneration,scope:damageSettlementScope}):null;
  try{invocation.nativePreviousState=args[0].add(0x228).readS32();}catch(e){invocation.nativePreviousState=null;}
 },
 observeTerminalState(args,state,identity){
  if(state===1)discardNativeInitialBoundary('battle_initializing');
  const current=currentNativeIdentity();
  if(state===2&&args[0].add(0x228).readS32()!==2&&identity&&current&&identity.controller===current.controller){
   discardNativeInitialBoundary('battle_started');
   nativeGeneration++;nativeLastBinding=null;resetDamageSettlementScope();
  }
 },
 leaveTerminalStateHook(invocation){
  if(invocation.nativeStateHook)endEnemyHook('BattleController.set_state');
  if(invocation.nativeStateValue===2)captureNativeInitialBoundary(invocation);
 },
 discardInitialBoundary:discardNativeInitialBoundary,
 terminalInstallFailed(error){throw new Error('native battle transition observation failed: '+String(error));}
};
// Capture plans are compiled before native hooks enable. No live values are
// inferred here: pointers below identify read roots, never ownership or amounts.
function nativeCapturePlan(name,address,metadata){
 const characterDataOffset=metadata.character_data_offset??0x538,enemyTileOffset=metadata.enemy_tile_offset??0x360;
 const normalized=name.replace(/^hp\./,'').replace(/^enemy entry /,'Enemy.');
 const fields=[],globals=[metadata.clock.toString()],totalGuards=new Map();let next=1,counterProjections=null;
 const total=metadata.atomic_shield_total;
 const totalDescriptor=total?.hooks.find(h=>h.name===name)??total?.chainHooks?.find(h=>h.name===name)??total?.traceHooks?.find(h=>h.name===name)??(name==='Total.action_dispatch'?total?.dispatchDescriptor:null);
 const add=(phase,role,root,index,path,offset,bytes,extra={})=>{
  const field={field_id:next++,phase,role:extra.guard_id?role:(phase==='checkpoint'?'parent.body':'body'),name:role,root,root_index:index,pointer_offsets:[...path],offset,bytes,kind:'bytes',guard_id:0,guard_side:'none',required:true,...extra};
  fields.push(field);return field.field_id;
 };
 const clock=(phase,publicationOnly=false)=>{
  const tier=publicationOnly?{tier:'publication'}:{};
  add(phase,'clock_open','global_slot',0,[],0,12,{guard_id:1,guard_side:'before',...tier});
  add(phase,'clock_close','global_slot',0,[],0,12,{guard_id:1,guard_side:'after',...tier});
 };
 const entity=(phase,role,index,path=[],optional=false,rootOverride=null,dataProof=true,shape={})=>{
  const root=rootOverride??(phase==='entry'?'arg':'entry_ref'),required=!optional;
  add(phase,role,root,index,path,0,8,{required});
  add(phase,role,root,index,path,0x18,4,{required});
  // Buff writeback consumes only the class and instance UID of these three
  // actors. The key belongs to the Buff itself, not to an actor or its data.
  if(shape.identityOnly)return;
  if(shape.born!==false)add(phase,role,root,index,path,0x25,2,{required});
  if(shape.hp!==false)add(phase,role,root,index,path,0x40,8,{required});
  add(phase,role,root,index,[...path,0x148],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required});
  // Data UID is a distinct optional domain: foreign non-Characters must not
  // become attributed merely because this address happens to be readable.
  if(dataProof){
  add(phase,role+'.data',root,index,[...path,characterDataOffset],0,8,{required:false});
  add(phase,role+'.data',root,index,[...path,characterDataOffset],0x6c,4,{required:false});
  if(dataProof!=='uid'){
  // Token/form fields are copied independently of actor attribution; only the
  // existing reducer may validate their same-scope membership and host proof.
  add(phase,role+'.data.flags',root,index,[...path,characterDataOffset],0x90,2,{required:false});
  add(phase,role+'.data.host_uid',root,index,[...path,characterDataOffset],0xa0,4,{required:false});
  add(phase,role+'.data.cid_pointer',root,index,[...path,characterDataOffset],0x50,8,{required:false});
  add(phase,role+'.data.host_pointer',root,index,[...path,characterDataOffset],0x98,8,{required:false});
  add(phase,role+'.data.cid',root,index,[...path,characterDataOffset,0x50],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:false});
  add(phase,role+'.data.host',root,index,[...path,characterDataOffset,0x98],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:false});
  add(phase,role+'.player_side',root,index,path,0x20,4,{required:false});
  }
  }
  if(!metadata.immutable_class_parents)for(let depth=0;depth<10;depth++)
   add(phase,role+'.lineage',root,index,[...path,0,...Array(depth).fill(0x58)],0x58,8,{required:false});
 };
 const modifier=(phase,index=1,{source=true,sourceData=true,origin=true}={})=>{
  const root=phase==='entry'?'arg':'entry_ref';
  // Distinct exact regions avoid copying unrelated padding on hot paths.
  for(const [offset,bytes] of [[0,8],[0x10,8],[0x30,8],[0x48,8],[0x60,4],[0x68,4],[0x70,4],[0x80,16]])
   if(origin||offset!==0x80)add(phase,'modifier',root,index,[],offset,bytes);
  if(source)entity(phase,'source',index,[0],true,null,sourceData,{born:false,hp:false});
  entity(phase,'target',index,[0x10],true,null,false,{born:false});
 };
 const shieldBuff=(phase,root,index=0,identityOnly=false)=>{
  for(const [name,offset,bytes] of [['class',0,8],['source',0x18,8],['blackboard',0xb8,8],['key_pointer',0x208,8],['uid',0x218,4],['shield',0x27c,1]])
   add(phase,'buff.'+name,root,index,[],offset,bytes,{required:false});
  add(phase,'buff.key',root,index,[0x208],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:false});
  entity(phase,'buff.source_actor',index,[0x18],true,root,'uid',{born:false,hp:false,identityOnly});
 };
 const shieldModifier=(phase,index,base=0,identityOnly=false)=>{
  const root=phase==='entry'?'arg':'entry_ref';
  for(const [offset,bytes] of [[0,8],[0x10,8],[0x30,8],[0x60,4],[0x68,4],[0x70,4]])
   add(phase,'shield.modifier',root,index,[],base+offset,bytes,{required:false});
  entity(phase,'shield.source',index,[base],true,null,false,{born:false,hp:false,identityOnly});
  entity(phase,'shield.target',index,[base+0x10],true,null,false,{born:false,hp:false,identityOnly});
 };
 const attr=(phase,index,entryAll=false)=>{
  const root=phase==='entry'?'arg':'entry_ref',path=[0xb0,0x68];
  add(phase,'attributes.count',root,index,path,0x18,4,{required:false});
  for(const slot of entryAll?[0,1,2,3,6,7]:[0])
   add(phase,'attributes.slot'+slot,root,index,path,0x20+slot*0x28,0x14,{required:false});
 };
 const skill=(phase,index,path=[])=>{
  const root=phase==='entry'?'arg':'entry_ref',f=metadata.skill_offsets;
  add(phase,'skill',root,index,path,0,8);
  add(phase,'skill.owner',root,index,path,f.owner,8);
  add(phase,'skill.owner.current',root,index,[...path,f.owner],f.charSkill,8);
  entity(phase,'skill.actor',index,[...path,f.owner],true);
  add(phase,'skill.data',root,index,[...path,f.data],0,8);
  for(const field of ['prefab','id','name']){
   add(phase,'skill.'+field+'.pointer',root,index,[...path,f.data],f[field],8);
   add(phase,'skill.'+field,root,index,[...path,f.data,f[field]],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:false});
  }
  if(metadata.skill_wait!==null)add(phase,'skill.wait',root,index,path,metadata.skill_wait,1);
 };
 let profile;
 if(totalDescriptor?.support){
  profile='support_observer';const d=totalDescriptor;
  const local=d.localScope&&probeAdapter.supportLocalScopeAvailable()===true?d.localScope:null;
  const localGlobals=local?Object.fromEntries([['init',il.base.add(local.initByteRva)],['class_slot',il.base.add(local.classSlotRva)],...(local.cctorOffset===undefined?[]:[['cctor',d.klass]])].map(([key,p])=>{
   let index=globals.indexOf(p.toString());if(index<0){index=globals.length;globals.push(p.toString());}return [key,index];})):null;
  for(const phase of ['entry','leave']){
   clock(phase);const root=phase==='entry'?'arg':'entry_ref';
   if(local)for(const [key,bytes,offset]of [['init',1,0],['class_slot',8,0],...(local.cctorOffset===undefined?[]:[['cctor',4,local.cctorOffset]])])
    add(phase,'support.local.'+key,'global_slot',localGlobals[key],[],offset,bytes,{required:false,role:'support.local.'+key});
   if(d.modifierArg!==undefined){
    add(phase,'support.modifier',root,d.modifierArg,[],0,0x98);
    entity(phase,'support.source',d.modifierArg,[0],true,null,'uid',{born:false,hp:false});
    entity(phase,'support.target',d.modifierArg,[0x10],true,null,false,{born:false,hp:false});
   }
   if(d.receiverArg!==undefined){
    add(phase,'support.receiver',root,d.receiverArg,[],0,8);
    if(local)add(phase,'support.local.input',root,d.receiverArg,[],local.inputOffset,local.inputBytes);
    else for(const [offset,bytes,path=[]]of d.ownFields??[])add(phase,'support.own',root,d.receiverArg,path,offset,bytes);
    if(d.key==='Buff'){
     if(local){
      add(phase,'support.local.key_pointer',root,d.receiverArg,[],0x208,8);
      if(local.inputOffset!==0x218)add(phase,'support.local.uid',root,d.receiverArg,[],0x218,4);
     }else{
      for(const [offset,bytes]of [[0x10,8],[0x18,16],[0xb8,8],[0x1f2,16],[0x208,8],[0x218,4]])
       add(phase,'support.buff',root,d.receiverArg,[],offset,bytes);
      add(phase,'support.buff.key',root,d.receiverArg,[0x208],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200});
     }
    }
    if(d.slot!==undefined)add(phase,'support.virtual',root,d.receiverArg,[0],0x140+d.slot*16,8);
    if(d.role==='effect_ignore')add(phase,'support.getter_virtual',root,d.receiverArg,[0],0xb60,8);
    if(d.role==='effect_animator'&&d.key==='EmptyAnimator')add(phase,'support.effect_whitelist',root,d.receiverArg,[],0x68,8);
    if(d.role==='finish_execute'){
     add(phase,'support.finish_flags',root,d.receiverArg,[],0x10,2);
     add(phase,'support.finish_snapshot',root,d.snapshotArg,[],0,0x100);
    }
    if(d.role==='unknown_action_execute'){
     add(phase,'support.action_node',root,d.receiverArg,[],0,0x28);
     add(phase,'support.action_snapshot',root,d.snapshotArg,[],0,0x100);
    }
    if(d.role==='context_snapshot')add(phase,'support.context.modifier_stack',root,d.receiverArg,[],0x30,8);
   }
   if(d.guardArg!==undefined){
    add(phase,'support.guard',root,d.guardArg,[],0,8);
    add(phase,'support.guard.context_class',root,d.guardArg,[0],0,8);
   }
   if(d.role==='buff_source'){
    for(const [offset,bytes]of [[0x10,8],[0x18,4]])add(phase,'support.source_reference',root,d.receiverArg,[0x18],offset,bytes);
   }
   if(d.role==='target_alive')add(phase,'support.state_machine',root,d.receiverArg,[],0x38,8);
   if(d.role==='state_running'){
    add(phase,'support.running',root,0,[],0x30,0x20);
   }
   if(d.role==='attribute_remove'){
    add(phase,'support.attributes_empty',root,0,[0x10],0x10,8);
    add(phase,'support.attribute_buff',root,1,[],0x220,0x30);
   }
   if(d.methodInfoArg!==undefined){
    add(phase,'support.generic_binding',root,d.methodInfoArg,[],0x20,8,{role:'support.generic_binding'});
    if(d.role==='state_contains'){
     add(phase,'support.generic_receiver',root,0,[],0,8,{role:'support.generic_receiver'});
     add(phase,'support.state_dictionary',root,0,[],0,0x38);
     for(const[path,offset,bytes]of [[[],0,0x28],[[0x20],0xc0,8],[[0x20,0xc0],0xa8,8],[[0x20,0xc0,0xa8],0,0x28],
      [[0x20,0xc0,0xa8,0x20],0xc0,8],[[0x20,0xc0,0xa8,0x20,0xc0],0x10,8],[[0x20,0xc0,0xa8,0x20,0xc0,0x10],0,0x28],
      [[0x20,0xc0,0xa8,0x20,0xc0,0x10,0x20],0xc0,8],[[0x20,0xc0,0xa8,0x20,0xc0,0x10,0x20,0xc0],0,8],
      [[0x20,0xc0,0xa8,0x20,0xc0,0x10,0x20,0xc0,0],0xb8,8],[[0x20,0xc0,0xa8,0x20,0xc0,0x10,0x20,0xc0,0,0xb8],0,8]])
      add(phase,'support.state_method_chain',root,d.methodInfoArg,path,offset,bytes);
     counterProjections??=[];
     const leaf=(path,offset,bytes,children=[],extra={})=>({kind:'object',pointer_offsets:path,offset,bytes,max_visits:1,children,...extra});
     // Projection objects are bounded to128B. Own only the used immutable
     // class head, slot8/9 pair and RGCTX inputs, each before/after its children;
     // the outer instance.class pointer brackets the complete metadata tree.
     const definition=leaf([],0,8,[leaf([0],0,0x20,[leaf([0x10],0,64),leaf([0x18],0,64),
      leaf([],0x1c0,0x20,[leaf([8],0,0x58,[leaf([0x18],0,32)]),leaf([0x18],0,0x58,[leaf([0x18],0,32)])]),
      leaf([0xc0],0x10,16,[leaf([0],0,0x28),leaf([8],0,0x28)])])],{allow_null:true});
     const append=(definition)=>{const index=counterProjections.length;counterProjections.push(null);
      const fill=(at,node)=>{const{children,...fields}=node,begin=counterProjections.length;for(const child of children)counterProjections.push(null);
       counterProjections[at]={...fields,child_begin:begin,child_count:children.length};children.forEach((child,i)=>fill(begin+i,child));};fill(index,definition);return index;};
     const at=append(definition);
     add(phase,'support.state_default',root,d.methodInfoArg,[0x20,0xc0,0xa8,0x20,0xc0,0x10,0x20,0xc0,0,0xb8,0],0,0,{kind:'projection_tree',projection_root:at});
    }else{
    add(phase,'support.methodinfo',root,d.methodInfoArg,[],0x20,8);
    add(phase,'support.rgctx',root,d.methodInfoArg,[0x20],0xc0,8);
    add(phase,'support.generic_owner',root,d.methodInfoArg,[0x20,0xc0],0,8);
    if(d.genericGate!==undefined)add(phase,'support.generic_nil',root,d.methodInfoArg,[0x20,0xc0,0,0xb8],d.genericGate,8);
    if(d.role==='list_get_enumerator'||d.role==='list_forward_dispose')add(phase,'support.project_list',root,0,[],0,0x38);
    const iteratorRoot=d.role==='list_get_enumerator'?'return_value':root,iteratorIndex=d.role==='list_get_enumerator'?0:d.role==='list_forward_dispose'?1:d.receiverArg;
    if(d.role!=='list_get_enumerator'||phase==='leave'){
     add(phase,'support.iterator',iteratorRoot,iteratorIndex,[],0,0x28);
     add(phase,'support.iterator_virtual',iteratorRoot,iteratorIndex,[0],0x180,0x30);
     add(phase,'support.iterator_delegate',iteratorRoot,iteratorIndex,[0x20],0x18,0x30);
     add(phase,'support.delegate_method_owner',iteratorRoot,iteratorIndex,[0x20,0x28],0x20,8);
     add(phase,'support.delegate_owner_rgctx',iteratorRoot,iteratorIndex,[0x20,0x28,0x20],0xc0,8);
     add(phase,'support.delegate_closed_owner',iteratorRoot,iteratorIndex,[0x20,0x28,0x20,0xc0],0,8);
     counterProjections??=[];const at=counterProjections.length;
     counterProjections.push({kind:'object',pointer_offsets:[],offset:0,bytes:0x20,max_visits:1,child_begin:at+1,child_count:1},
      {kind:'array',pointer_offsets:[0x10],offset:0,bytes:0,count_offset:0x18,items_offset:0,inline_items:true,data_offset:0x20,element_bytes:16,max_count:128,max_visits:1,child_begin:0,child_count:0});
     add(phase,'support.iterator_items',iteratorRoot,iteratorIndex,[0x10],0,0,{kind:'projection_tree',projection_root:at});
    }
    if(d.role==='list_get_current'&&phase==='leave')add(phase,'support.current_pair',root,0,[],0,16);
    }
   }
   if(['context_begin','controller_context'].includes(d.role)&&phase==='leave')add(phase,'support.context_result','return_value',0,[],0,8);
   if(phase==='leave'&&d.snapshotOutArg!==undefined)add(phase,'support.snapshot',root,d.snapshotOutArg,[],0,0x100);
   if(d.targetArg!==undefined){
    entity(phase,'support.effect_target',d.targetArg,[],true,null,false,{born:false,hp:false});
    for(const slot of [10,108])add(phase,'support.effect_target.virtual',root,d.targetArg,[0],0x140+slot*16,8);
   }
   if(d.sourceArg!==undefined){
    counterProjections??=[];const at=counterProjections.length;
    counterProjections.push({kind:'object',pointer_offsets:[],offset:0,bytes:0x1c,max_visits:1,allow_null:true,child_begin:at+1,child_count:1},
     {kind:'object',pointer_offsets:[0],offset:0x7f0,bytes:8,max_visits:1,child_begin:0,child_count:0});
    add(phase,'support.effect_source',root,d.sourceArg,[],0,0,{kind:'projection_tree',projection_root:at,role:'support.effect_source'});
   }
   if(['buff_actions','buff_core'].includes(d.role)){
    let globalIndex=globals.indexOf(total.classes.Buff.toString());if(globalIndex<0){globalIndex=globals.length;globals.push(total.classes.Buff.toString());}
    add(phase,'support.reentry_enabled','global_slot',globalIndex,[0xb8],0x20,1);
    for(const spec of [{root:'global_slot',index:globalIndex,path:[0xb8,0x28],name:'limits'},{root,index:d.receiverArg,path:[0x280],name:'depth'}]){
     counterProjections??=[];const at=counterProjections.length;
     counterProjections.push({kind:'object',pointer_offsets:[],offset:0,bytes:0x20,max_visits:1,child_begin:at+1,child_count:1},
      {kind:'array',pointer_offsets:[],offset:0,bytes:0,count_offset:0x18,items_offset:0,inline_items:true,data_offset:0x20,element_bytes:1,max_count:128,max_visits:1,child_begin:0,child_count:0});
     add(phase,'support.reentry_'+spec.name,spec.root,spec.index,spec.path,0,0,{kind:'projection_tree',projection_root:at});
    }
   }
  }
 }else if(totalDescriptor){
  profile=totalDescriptor.role==='block_damage_observer'?'diagnostic_observer':'formula';
  for(const phase of ['entry','leave']){
   clock(phase);const root=phase==='entry'?'arg':'entry_ref',d=totalDescriptor;
   if(d.role==='block_damage_observer')continue;
   if(d.modifierArg!==undefined&&!['constructor','assign_modifier'].includes(d.role)){
    modifier(phase,d.modifierArg,{source:true,sourceData:'uid',origin:false});
    add(phase,'total.extra',root,d.modifierArg,[],0x50,8,{required:false});
    if(d.role==='sp')add(phase,'total.sp_modifier',root,d.modifierArg,[],0,0x98,{required:false,role:'total.raw_modifier'});
   }
   if(d.receiverArg!==undefined){
    add(phase,'total.receiver',root,d.receiverArg,[],0,8,{required:false});
    if(d.slot!==undefined)add(phase,'total.virtual',root,d.receiverArg,[0],0x140+d.slot*16,8,{required:false});
   }
   if(d.role==='entity')add(phase,'total.sp',root,d.receiverArg,[],0xf8,8,{required:false});
   if(d.role==='container_getter'&&phase==='leave')add(phase,'total.container','return_value',0,[],0,8,{required:false});
   if(d.role==='getter'&&phase==='leave'){
    add(phase,'total.animator','return_value',0,[],0,8,{required:false});
    add(phase,'total.animator.virtual','return_value',0,[0],0x380,8,{required:false});
    add(phase,'total.animator.effect_virtual','return_value',0,[0],0x3c0,8,{required:false});
   }
   if(d.role==='action_util'){
    add(phase,'total.chain_snapshot',root,d.snapshotArg,[],0,0x100,{required:false,role:'total.raw_snapshot'});
    add(phase,'total.snapshot_buff',root,d.snapshotArg,[],0x10,8,{required:false});
    add(phase,'total.snapshot_extra',root,d.snapshotArg,[],0x70,8,{required:false});
    add(phase,'total.snapshot_flags',root,d.snapshotArg,[],0x5c,4,{required:false});
    // Inline IL2CPP ActionNode[]: the native generic projection owns only
    // count-bounded slots, then each node's class and actual Execute slot.
    counterProjections=[{kind:'object',pointer_offsets:[],offset:0,bytes:0x20,max_visits:1,child_begin:1,child_count:1},
     {kind:'array',pointer_offsets:[],offset:0,bytes:0,count_offset:0x18,items_offset:0,inline_items:true,data_offset:0x20,element_bytes:8,max_count:64,max_visits:1,child_begin:2,child_count:1},
     {kind:'object',pointer_offsets:[0],offset:0,bytes:8,max_visits:64,child_begin:3,child_count:1},
     {kind:'object',pointer_offsets:[0],offset:0x180,bytes:0x28,max_visits:64,child_begin:0,child_count:0}];
    add(phase,'total.actions',root,d.arrayArg,[],0,0,{kind:'projection_tree',projection_root:0,required:false});
   }
   if(d.role==='action_dispatch'){
    add(phase,'total.action',root,1,[],0,8,{required:false});
    add(phase,'total.action.virtual',root,1,[0],0x180,0x28,{required:false});
    add(phase,'total.action.flag_index',root,1,[],0x10,2,{required:false});
    add(phase,'total.snapshot_extra',root,4,[],0x70,8,{required:false});
    add(phase,'total.snapshot_flags',root,4,[],0x5c,4,{required:false});
   }
  }
 }else if(['Entity.ApplyModifier','Entity.OnAfterOutputDamage','Unit.OnAfterOutputDamage','Unit.OnTakeDamage','Entity.OnTakeDamage'].includes(normalized)){
  const targetCallback=normalized.endsWith('.OnTakeDamage');
  profile='modifier';for(const phase of ['entry','leave']){
   clock(phase);modifier(phase,1,{source:!targetCallback||phase==='entry',sourceData:targetCallback?'uid':true,origin:normalized==='Entity.ApplyModifier'});
   if(targetCallback)entity(phase,'receiver',0,[],true,null,false,{born:false});
  }
  // The parent pointers come from native TLS, never the delayed JS stack.
  for(const [offset,bytes] of [[0,8],[0x10,8],[0x30,8],[0x48,8],[0x60,4],[0x68,4],[0x70,4]])add('checkpoint','parent.modifier','parent_ref',1,[],offset,bytes,{required:false});
  // Parent proof consumes stable actor identity, not the parent's token/form
  // interpretation. The parent's own callback still captures those fields.
  entity('checkpoint','parent.source',1,[0],true,'parent_ref','uid',{born:false,hp:false});
  // This target shape supplies the single HP witness for this parent point.
  entity('checkpoint','parent.target',1,[0x10],true,'parent_ref',false,{born:false});
 }else if(['Entity.SetHpInternal','Entity.SetHpInternalDirectly','Entity.OnAttributeDirty'].includes(normalized)){
  profile='hp';clock('entry');clock('leave');
  add('entry','hp.identity','arg',0,[],0,0x1c);
  add('entry','hp.born','arg',0,[],0x25,1);
  add('entry','hp.before','arg',0,[],0x40,8);
  add('entry','hp.id','arg',0,[0x148],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200});
  add('leave','hp.closing','entry_ref',0,[],0x18,0x30);
  const optional=fields.length;attr('leave',0);
  for(const field of fields.slice(optional))field.tier='changed';
  // Entry ID text is owned BEFORE the write; no-change cannot delay it.
  // The native profile may skip only changed-tier MaxHP/closing scope when
  // exact opening/closing HP agrees and this is not a max-HP dirty callback.
  // Mechanical raw projection descriptions belong to the very same capture
  // fields. They do not decode Q32, XOR, eligibility, identity or scope.
  const observationValues={clock_open:[['u32',0],['i64',4]],clock_close:[['u32',0],['i64',4]],
   'hp.identity':[['u64',0],['u32',0x18]],'hp.born':[['u8',0]],'hp.before':[['i64',0]],
   'hp.id':[['utf16',0]],'hp.closing':[['u32',0],['i64',0x28]],
   'attributes.count':[['u32',0]],'attributes.slot0':[['u64',0],['u64',8],['u8',0x10]]};
  for(const field of fields){const values=observationValues[field.name];if(values)field.observation={name:field.name,values:values.map(([kind,offset])=>({kind,offset}))};}
 }else if(['Enemy.Born','Enemy._UpdatePlayerSideAndMapLayer','Enemy.DoFakeDeath','Enemy.DoReborn','Enemy.OnFinish','Entity.OnFinish','BObject.OnRecycle','Character.Born'].includes(normalized)){
  profile='lifecycle';for(const phase of ['entry','leave']){clock(phase);entity(phase,'actor',0,[],false,null,normalized==='Character.Born');add(phase,'actor.tile',phase==='entry'?'arg':'entry_ref',0,[],enemyTileOffset,8,{required:false});add(phase,'actor.finish_reason',phase==='entry'?'arg':'entry_ref',0,[],0x158,4,{required:false});}
  if(normalized==='Enemy.Born'||normalized==='Enemy._UpdatePlayerSideAndMapLayer')attr('leave',0,true);
 }else if(normalized==='BasicSkill.OnCastFinish'){
  profile='skill_cast';for(const phase of ['entry','leave']){clock(phase);skill(phase,0);}
 }else if(normalized.startsWith('Character.')||normalized==='BattleController.OnCharacterFinished'){
  profile='skill_transition';const actor=normalized==='BattleController.OnCharacterFinished'?1:0;
  for(const phase of ['entry','leave']){clock(phase);entity(phase,'actor',actor);skill(phase,actor,[metadata.skill_offsets.charSkill]);if(normalized==='Character.OnAfterSkill')skill(phase,1);}
 }else if(normalized==='Buff.OnTakeDamage'){
  // Never infer shield ownership from hasShield. Copy the borrowed Modifier
  // before mutation. A child Execute owns its own Snapshot, not this Modifier.
  profile='buff';clock('entry');clock('leave',!metadata.atomic_shield_copy);
  if(metadata.atomic_shield_copy)for(const phase of ['entry','leave']){
   shieldBuff(phase,phase==='entry'?'arg':'entry_ref',0,!total);shieldModifier(phase,1,0,!total);
  }
 }else if(normalized==='BlockDamage._AssignDynamicVar'||normalized==='BlockDamage.Execute'&&metadata.atomic_shield_copy){
  profile='shield';
  for(const phase of ['entry','leave']){
   clock(phase);const root=phase==='entry'?'arg':'entry_ref';
   if(normalized==='BlockDamage.Execute'){
    add(phase,'shield.node',root,0,[],0,8,{required:false});
    for(const [name,offset] of [['dynamic',0x18],['negative',0x19],['fixed',0x1a]])
     add(phase,'shield.mode_'+name,root,0,[],offset,1,{required:false});
    add(phase,'shield.snapshot_buff',root,3,[],0x10,8,{required:false});
   }
   // The Buff is held by this callback's native TLS parent until its return.
   // Copy both identities here; a later parent/child replay cannot supply them.
   shieldBuff(phase,'parent_ref');
   if(phase==='entry'&&normalized==='BlockDamage._AssignDynamicVar'){
    add(phase,'modifier.target',root,2,[],0x10,8);
    add(phase,'modifier.amount',root,2,[],0x30,8);
    add(phase,'modifier.target.uid',root,2,[0x10],0x18,4,{required:false});
   }
   // Missing component identity affects shield evidence, never HP settlement.
   shieldModifier(phase,normalized==='BlockDamage.Execute'?3:2,normalized==='BlockDamage.Execute'?0x20:0);
   // Count alone cannot detect an entries-array replacement with the same
   // number of keys. Independently bracket the held array pointer as well.
   add(phase,'blackboard.array_open',root,1,[],0x10,8,{guard_id:3,guard_side:'before'});
   const count=add(phase,'blackboard.count',root,1,[],0x18,4,{guard_id:2,guard_side:'before'});
   add(phase,'blackboard.entries',root,1,[0x10],0x20,0,{kind:'utf16_array',count_field_id:count,element_bytes:24,element_pointer_offset:0,max_count:128,expected_class:metadata.string_class,max_units:200,
     // The legacy assignment consumes the first dynamic key. Ledger copies
     // require the entire key list on both edges, even after that key.
     ...(!metadata.atomic_shield_copy?{stop_utf16_literal:'dynamic'}:{}),guard_id:2,guard_side:'member'});
   add(phase,'blackboard.close',root,1,[],0x18,4,{guard_id:2,guard_side:'after'});
   add(phase,'blackboard.array_close',root,1,[],0x10,8,{guard_id:3,guard_side:'after'});
  }
 }else if(normalized.startsWith('BattleFormula.')||normalized==='AttackInfo.GetFinalAtk'||normalized==='Modifier.NewDamageModifierAfterCalculate'){
  // Formula candidates never stamp event scope or attribute a player. Keep
  // only the IDs/UIDs and exact values their shared reducer actually reads.
  const actor=(phase,role,index,id,uid,optional=false)=>{
   const root=phase==='entry'?'arg':'entry_ref';
   if(uid)add(phase,role+'.uid',root,index,[],0x18,4,{required:!optional});
   if(id)add(phase,role+'.id',root,index,[0x148],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:!optional});
  };
  profile='formula';for(const phase of ['entry','leave']){
   clock(phase,normalized==='BattleFormula.CalculateDamageInternal');
   const root=phase==='entry'?'arg':'entry_ref';
   if(normalized==='AttackInfo.GetFinalAtk'){
    if(phase==='entry')add(phase,'attack.type',root,0,[],metadata.attack_type_offset,4);
   }
   else if(normalized==='BattleFormula.CalculateDamageInternal'){/* pointer borrowing only */}
   else if(normalized==='Modifier.NewDamageModifierAfterCalculate'){
    const overload=metadata.factory_addresses.indexOf(address.toString());if(overload<0)throw new Error('unverified factory address');
    if(phase==='leave')for(const [offset,bytes]of [[0,8],[0x10,8],[0x30,8],[0x60,4],[0x68,4],[0x80,16]])
     add(phase,'modifier',root,0,[],offset,bytes);
    const index=overload+1;
    actor(phase,'factory.source',index+3,phase==='entry',true,true);
    actor(phase,'factory.target',index+4,phase==='entry',true);
   }
   else{
    actor(phase,'target',0,phase==='entry',true);
    actor(phase,'source',1,phase==='entry',phase==='leave'||metadata.atomic_nominal_result===true,true);
    if(phase==='leave'||metadata.atomic_nominal_result===true)
     add(phase,'attack.type',root,normalized.endsWith('NoEvent')?2:4,[],metadata.attack_type_offset,4);
   }
  }
 }else if(['BattleController.set_state','BattleController.Destroy','BattleController.ClearRunTimeData'].includes(normalized)){
  profile='boundary';for(const phase of ['entry','leave']){clock(phase);
   const root=phase==='entry'?'arg':'entry_ref';
   for(const [role,path,offset,bytes] of [['controller',[],0,0x18],['controller.state',[],0x228,4],['native',[],0x10,8],['native.owner',[0x10],0x28,8],['logger',[],0xe0,8],['logger.owner',[0xe0],0x18,8],['stats',[0xe0],0x30,8],['level',[],0x160,8]])add(phase,role,root,0,path,offset,bytes,{required:!(normalized==='BattleController.Destroy'&&phase==='leave')});
   add(phase,'terminal.singleton','absolute',0,[0x58,0xb8],0,8,{absolute_address:metadata.classes.BattleController});
   const absolute={absolute_address:metadata.classes.BattleController,required:false};
   for(const [name,path,offset,bytes]of [['root.controller',[0x58,0xb8,0],0,0x18],['root.logger',[0x58,0xb8,0,0xe0],0,0x38],['root.level',[0x58,0xb8,0,0x160],0,8],['root.native_owner',[0x58,0xb8,0,0x10],0x28,8],['root.stats',[0x58,0xb8,0,0xe0,0x30],0,8],['root.state',[0x58,0xb8,0],0x228,4],['root.stage_pointer',[0x58,0xb8,0,0x160],0x18,8]])add(phase,name,'absolute',0,path,offset,bytes,absolute);
   add(phase,'root.stage_text','absolute',0,[0x58,0xb8,0,0x160,0x18],0,0,{...absolute,kind:'utf16',expected_class:metadata.string_class,max_units:200});
   add(phase,'receiver.logger_view',root,0,[0xe0],0,0x38,{required:false});
   add(phase,'receiver.level_class',root,0,[0x160],0,8,{required:false});
   add(phase,'receiver.stats_class',root,0,[0xe0,0x30],0,8,{required:false});

   if(normalized==='BattleController.Destroy'&&phase==='leave'){
    add(phase,'terminal.old_logger_stats','entry_ref',8,[],0x30,8,{required:false});
    add(phase,'terminal.old_stage_pointer','entry_ref',9,[],0x18,8,{required:false});
    add(phase,'terminal.stage_text','entry_ref',9,[0x18],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:false,role:'terminal.stage_text'});
    if(metadata.terminal_counter_types){
     counterProjections=nativeTerminalCounterProjections(metadata);
     add(phase,'terminal.counter_clock_open','global_slot',0,[],0,12,{guard_id:5,guard_side:'before',required:false});
     add(phase,'terminal.counter_singleton_open','absolute',0,[0x58,0xb8],0,8,{absolute_address:metadata.classes.BattleController,guard_id:6,guard_side:'before',required:false});
     add(phase,'terminal.counter_open','entry_ref',0,[],0,0,{kind:'projection_tree',projection_root:0,guard_id:4,guard_side:'before',required:false});
     add(phase,'terminal.counter_close','entry_ref',0,[],0,0,{kind:'projection_tree',projection_root:0,guard_id:4,guard_side:'after',required:false});
     add(phase,'terminal.counter_singleton_close','absolute',0,[0x58,0xb8],0,8,{absolute_address:metadata.classes.BattleController,guard_id:6,guard_side:'after',required:false});
     add(phase,'terminal.counter_clock_close','global_slot',0,[],0,12,{guard_id:5,guard_side:'after',required:false});
    }
   }

  }
 }else throw new Error('unplanned native hook '+name);
 const sourceReference=metadata.source_reference??nativeSourceReferenceMetadata;
 if(sourceReference){
  if(['Entity.ApplyModifier','Unit.OnTakeDamage','Entity.OnTakeDamage','Entity.OnAfterOutputDamage','Unit.OnAfterOutputDamage'].includes(normalized)){
   counterProjections??=[];const at=counterProjections.length;
   counterProjections.push({kind:'object',pointer_offsets:[],offset:0,bytes:0x10,max_visits:1,child_begin:at+1,child_count:1},
    {kind:'object',pointer_offsets:[0],offset:0,bytes:0x20,max_visits:1,allow_null:true,child_begin:0,child_count:0});
   for(const phase of ['entry','leave'])add(phase,'total.source_reference',phase==='entry'?'arg':'entry_ref',1,[],0,0,{kind:'projection_tree',projection_root:at,required:false,role:'total.source_reference'});
   let gateIndex=globals.indexOf(sourceReference.Modifier);if(gateIndex<0){gateIndex=globals.length;globals.push(sourceReference.Modifier);}
   for(const phase of ['entry','leave'])add(phase,'total.source_getter','global_slot',gateIndex,[0xb8],0xe8,8,{required:false,role:'total.source_getter'});
  }
 }
 if(total){
  if(globalThis.arkdpsAtomicDiagnostics===true){
  const traceRole=totalDescriptor?.role==='block_notify'?'block_damage_observer':totalDescriptor?.role??({'Entity.ApplyModifier':'apply','Buff.OnTakeDamage':'buff','BlockDamage.Execute':'block','BlockDamage._AssignDynamicVar':'assign','Unit.OnTakeDamage':'unit','Entity.OnTakeDamage':'entity'}[normalized]);
  const traceMod=traceRole==='block'?{index:3,offset:0x20}:traceRole==='assign'?{index:2,offset:0}:
   traceRole==='action_util'?{index:3,offset:0x20}:traceRole==='action_dispatch'?{index:4,offset:0x20}:
   ['apply','buff','unit','entity','sp','buff_container','block_damage_observer','block_container','block_buff','context_modifier','animator'].includes(traceRole)?{index:1,offset:0}:
   ['mode_pre','mode_finalize'].includes(traceRole)?{index:2,offset:0}:traceRole==='cancel'?{index:0,offset:0}:null;
  for(const phase of ['entry','leave']){
   const root=phase==='entry'?'arg':'entry_ref';
   const trace=(name,index,offset,bytes,extra={})=>add(phase,name,root,index,[],offset,bytes,{required:false,role:name,...extra});
   if(traceMod){
    trace('trace.modifier',traceMod.index,traceMod.offset,0x78);
    if(['apply','buff','block','assign','block_damage_observer','block_container','block_buff','context_modifier'].includes(traceRole)){
     for(const [key,offset]of [['source_uid',0],['target_uid',0x10]])
      add(phase,'trace.'+key,root,traceMod.index,[traceMod.offset+offset],0x18,4,{required:false,role:'trace.'+key});
     for(const [key,offset]of [['source',0],['target',0x10]]){
      add(phase,'trace.'+key+'_native_present',root,traceMod.index,[traceMod.offset+offset],0x10,8,{required:false,role:'trace.'+key+'_native_present'});
      add(phase,'trace.'+key+'_class',root,traceMod.index,[traceMod.offset+offset],0,8,{required:false,role:'trace.'+key+'_class'});
      add(phase,'trace.'+key+'_id',root,traceMod.index,[traceMod.offset+offset,0x148],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:false,role:'trace.'+key+'_id'});
     }
     add(phase,'trace.source_character_uid',root,traceMod.index,[traceMod.offset,characterDataOffset],0x6c,4,{required:false,role:'trace.source_character_uid'});
    }
   }
   if(totalDescriptor?.support){
    const d=totalDescriptor;
    if(d.receiverArg!==undefined)trace('trace.support_receiver',d.receiverArg,0,8);
    if(d.key==='Buff'){
     add(phase,'trace.buff_key',root,d.receiverArg,[0x208],0,0,{kind:'utf16',expected_class:metadata.string_class,max_units:200,required:false,role:'trace.buff_key'});
     trace('trace.buff_uid',d.receiverArg,0x218,4);
    }
    if(d.guardArg!==undefined)trace('trace.context',d.guardArg,0,8);
    if(d.snapshotOutArg!==undefined&&phase==='leave')trace('trace.chain_snapshot',d.snapshotOutArg,0,0xb8);
    else if(d.snapshotArg!==undefined)trace('trace.chain_snapshot',d.snapshotArg,0,0xb8);
    if(d.role==='unknown_action_execute')trace('trace.action_fields',d.receiverArg,0x10,0x18);
    if(d.slot!==undefined)add(phase,'trace.virtual',root,d.receiverArg,[0],0x140+d.slot*16,8,{required:false,role:'trace.virtual'});
    if(d.genericGate!==undefined)add(phase,'trace.generic_nil',root,d.methodInfoArg,[0x20,0xc0,0,0xb8],d.genericGate,8,{required:false,role:'trace.generic_nil'});
    if(Object.keys(d.hotfix).length){
     let globalIndex=globals.indexOf(d.klass.toString());if(globalIndex<0){globalIndex=globals.length;globals.push(d.klass.toString());}
     const offsets=Object.values(d.hotfix),start=Math.min(...offsets),bytes=Math.max(...offsets)-start+8;
     add(phase,'trace.support_hotfix','global_slot',globalIndex,[0xb8],start,bytes,{required:false,role:'trace.support_hotfix'});
    }
   }
   if(traceRole==='block')trace('trace.node',0,0,0x38);
   if(traceRole==='action_dispatch'){
    trace('trace.node',1,0,8);
    add(phase,'trace.virtual',root,1,[0],0x1a0,8,{required:false,role:'trace.virtual'});
   }
   const snapshot=traceRole==='block'||traceRole==='action_util'?3:traceRole==='action_dispatch'?4:null;
   if(snapshot!==null)trace('trace.snapshot',snapshot,0,0x20);
   if(traceRole==='action_util'){
    counterProjections??=[];const at=counterProjections.length;
    counterProjections.push({kind:'object',pointer_offsets:[],offset:0,bytes:0x20,max_visits:1,gate:'exact',expected_class:total.actionArrayClass.toString(),child_begin:at+1,child_count:1},
     {kind:'array',pointer_offsets:[],offset:0,bytes:0,count_offset:0x18,items_offset:0,inline_items:true,data_offset:0x20,element_bytes:8,max_count:64,max_visits:1,child_begin:at+2,child_count:1},
     {kind:'object',pointer_offsets:[0],offset:0,bytes:8,max_visits:64,child_begin:0,child_count:0});
    trace('trace.actions',0,0,0,{kind:'projection_tree',projection_root:at});
   }
   if(traceRole==='action_dispatch'&&total.predicateClass){
    counterProjections??=[];const at=counterProjections.length;
    counterProjections.push({kind:'object',pointer_offsets:[],offset:0,bytes:8,max_visits:1,gate:'exact',expected_class:total.predicateClass.toString(),child_begin:at+1,child_count:1},
     {kind:'utf16',pointer_offsets:[0x10],offset:0,bytes:0,max_visits:1,expected_class:metadata.string_class,max_units:200,child_begin:0,child_count:0});
    trace('trace.predicate',1,0,0,{kind:'projection_tree',projection_root:at});
    const count=trace('trace.bb.count',2,0x18,4,{guard_id:4,guard_side:'before'});
    add(phase,'trace.bb.entries',root,2,[0x10],0x20,0,{kind:'utf16_array',count_field_id:count,element_bytes:24,element_pointer_offset:0,
     max_count:128,expected_class:metadata.string_class,max_units:200,guard_id:4,guard_side:'member',required:false,role:'trace.bb.entries'});
    trace('trace.bb.close',2,0x18,4,{guard_id:4,guard_side:'after'});
   }
  }
  if(traceRole==='block')for(const [owner,fields]of Object.entries(ATOMIC_SHIELD_TRACE_HOTFIX)){
   const klass=total.classes[owner];if(!klass)continue;
   let index=globals.indexOf(klass.toString());if(index<0){index=globals.length;globals.push(klass.toString());}
   if(globals.length>16)throw new Error('trace global budget');
   const offsets=Object.values(fields),start=Math.min(...offsets),bytes=Math.max(...offsets)+8-start;
   for(const phase of ['entry','leave'])add(phase,'trace.hotfix.'+owner,'global_slot',index,[0xb8],start,bytes,{required:false,role:'trace.hotfix.'+owner});
  }
  }
  // Global roots name immutable setup classes; only their live static slots
  // are captured here. No hotfix lookup is performed after native return.
  const guard=(key,slots)=>{
   const klass=total.classes[key];if(!klass)return;
   let index=globals.indexOf(klass.toString());if(index<0){index=globals.length;globals.push(klass.toString());}
   if(globals.length>16)throw new Error('total capture global budget');
   const held=totalGuards.get(key)??{index,slots:{}};Object.assign(held.slots,slots);totalGuards.set(key,held);
  };
  if(totalDescriptor){guard(totalDescriptor.key,totalDescriptor.hotfix);
   for(const [key,fields]of Object.entries(totalDescriptor.guards??{}))guard(key,fields);}
  if(total.predicateClass&&['action_util','action_dispatch'].includes(totalDescriptor?.role)){
   guard('IsBlackboardZero',total.predicateHotfix);guard('Blackboard',total.blackboardHotfix);
  }
  if(totalDescriptor?.role==='action_util'){
   guard('BlockDamage',{__Hotfix0_get_allowedSource:0});
   for(const spec of total.skippedActions)guard(spec.key,spec.hotfix);
  }
  if(total.setFlagClass&&['action_util','action_dispatch'].includes(totalDescriptor?.role)){
   guard('SetSharedFlag',total.setFlagHotfix);guard('Modifier',total.modifierFlagHotfix);
  }
  if(normalized==='Entity.ApplyModifier'){
   for(const phase of ['entry','leave']){
    const root=phase==='entry'?'arg':'entry_ref';
    add(phase,'total.root_modifier',root,1,[],0,0x98,{required:false,role:'total.raw_modifier'});
    for(const[key,offset]of[['source',0],['target',0x10]])add(phase,'total.unity_'+key,root,1,[offset],0x10,8,{required:false,role:'total.unity_'+key});
    add(phase,'total.original_virtual',root,1,[0x10,0],0x900,8,{required:false});
    for(const [offset,bytes]of [[0x38,1],[0x3c,4],[0x40,4],[0x44,4]])add(phase,'total.original_flags',root,1,[],offset,bytes,{required:false});
   }
   guard('Entity',{__Hotfix0_ApplyModifier:0x978,__Hotfix0__OnBeforeApplyingModifier:0x980,__Hotfix0__OnApplyingModifier:0x988,__Hotfix0_OnAppliedModifier:0x998,__Hotfix0_OnAfterOutputDamage:0x9b8,__Hotfix0_DoApplyModifier:0xa08});
   guard('Modifier',{__Hotfix0_get_isCancelled:0xb8,__Hotfix0_get_source:0xe8,__Hotfix0_get_target:0xf0});
  }
  if(['Entity.ApplyModifier','Unit.OnTakeDamage','Entity.OnTakeDamage','Buff.OnTakeDamage'].includes(normalized)){
   for(const phase of ['entry','leave']){
    modifier(phase,1,{source:true,sourceData:'uid',origin:false});
    add(phase,'total.extra',phase==='entry'?'arg':'entry_ref',1,[],0x50,8,{required:false});
   if(normalized==='Buff.OnTakeDamage')add(phase,'total.chain_modifier',phase==='entry'?'arg':'entry_ref',1,[],0,0x98,{required:false,role:'total.raw_modifier'});
   }
   if(normalized==='Buff.OnTakeDamage')guard('Buff',total.buffHotfix);
   const existing=total.hooks.find(h=>h.key+'.'+h.method===normalized&&h.address.toString()===address.toString());
   if(existing){guard(existing.key,existing.hotfix);for(const phase of ['entry','leave']){
    const root=phase==='entry'?'arg':'entry_ref';
    if(existing.slot!==undefined)add(phase,'total.virtual',root,0,[0],0x140+existing.slot*16,8,{required:false});
    if(existing.role==='entity')add(phase,'total.sp',root,0,[],0xf8,8,{required:false});
   }}
  }
  if(normalized==='BlockDamage.Execute'||normalized==='BlockDamage._AssignDynamicVar'){
   guard('BlockDamage',total.blockHotfix);
   guard('Modifier',ATOMIC_SHIELD_TRACE_HOTFIX.Modifier);guard('Blackboard',ATOMIC_SHIELD_TRACE_HOTFIX.Blackboard);
   for(const phase of ['entry','leave']){
    const root=phase==='entry'?'arg':'entry_ref',execute=normalized==='BlockDamage.Execute';
    add(phase,'total.extra',root,execute?3:2,[],execute?0x70:0x50,8,{required:false});
    add(phase,'total.chain_modifier',root,execute?3:2,[],execute?0x20:0,0x98,{required:false,role:'total.raw_modifier'});
    if(execute)add(phase,'total.chain_node',root,0,[],0,0x38,{required:false,role:'total.raw_node'});
   }
  }
 }
 for(const[key,{index,slots}]of totalGuards){
  const offsets=Object.values(slots);if(!offsets.length)continue;
  const start=Math.min(...offsets),bytes=Math.max(...offsets)-start+8;
  for(const phase of ['entry','leave'])add(phase,'total.hotfix.'+key,'global_slot',index,[0xb8],start,bytes,{required:false,role:'total.gates.'+key});
 }
 let argMask=1,argCount=1;
 const argumentsFor=(count,mask=(1<<count)-1)=>{argCount=count;argMask=mask;};
 if(totalDescriptor)argumentsFor(totalDescriptor.argCount??totalDescriptor.argc+(['ActionUtil','ModifierWrap'].includes(totalDescriptor.key)?0:1));
 else if(profile==='modifier')argumentsFor(2);
 else if(profile==='buff'&&metadata.atomic_shield_copy)argumentsFor(2);
 else if(normalized==='Entity.OnAttributeDirty')argumentsFor(3);
 else if(['Enemy.OnFinish','Entity.OnFinish','BattleController.set_state'].includes(normalized))argumentsFor(2);
 else if(profile==='skill_cast')argumentsFor(3,5);
 else if(normalized==='Character.OnAfterSkill')argumentsFor(3);
 else if(normalized==='BattleController.OnCharacterFinished')argumentsFor(3,6);
 else if(profile==='shield')argumentsFor(normalized==='BlockDamage.Execute'?4:5,normalized==='BlockDamage.Execute'?(total?.traceSourceTypeAvailable===true?15:11):metadata.atomic_shield_copy?31:22);
 else if(normalized==='BattleFormula.CalculateDamage')argumentsFor(5);
 else if(normalized==='BattleFormula.CalculateDamageNoEvent')argumentsFor(3);
 else if(normalized==='BattleFormula.CalculateDamageInternal')argumentsFor(4,9);
 else if(normalized==='Modifier.NewDamageModifierAfterCalculate'){
  const overload=metadata.factory_addresses.indexOf(address.toString());
  if(overload<0)throw new Error('unverified factory overload address');argumentsFor(overload+8,overload===0?183:367);
 }
 const totalOwnScope=total&&['Buff.OnTakeDamage','BlockDamage.Execute','BlockDamage._AssignDynamicVar','Unit.OnTakeDamage','Entity.OnTakeDamage'].includes(normalized);
 const consumerEdges=!totalDescriptor&&!totalOwnScope&&(profile==='buff'||profile==='formula'||profile==='shield'||profile==='modifier'&&normalized.endsWith('.OnTakeDamage'));
 if(totalDescriptor?.role==='block_damage_observer'||totalDescriptor?.support)for(const field of fields)field.required=false;
 return {schema_version:1,complete:false,raw_collection:'all',name:normalized,address:address.toString(),abi:'win64-gp',profile,arg_count:argCount,arg_mask:argMask,
  globals,fields,...(counterProjections?{projections:counterProjections}:{}),max_bytes:counterProjections?1048576:profile==='shield'?131072:65536,max_reads:counterProjections?65536:4096,
  ...(profile==='hp'?{hp_filter:{snapshot_hp:metadata.collect_enemy_hp_changes===false,hp_non_enemy_classes:metadata.hp_non_enemy_classes??[],receiver_arg:0,attribute_index_arg:normalized==='Entity.OnAttributeDirty'?1:null,max_hp_attribute:0,enemy_class:metadata.classes.Enemy??null,enemy_base_class:metadata.classes.BObject??null,normal_setter:normalized==='Entity.SetHpInternal',defer_entry_scope:metadata.coalesce_enemy_hp===true&&normalized==='Entity.SetHpInternal',nochange_preserve_epoch:true,preserve_nested_max_hp_dirty:true}}:{}),
  metadata:{classes:metadata.classes,skill_offsets:metadata.skill_offsets,attack_type_offset:metadata.attack_type_offset},
  ...(normalized==='Buff.OnTakeDamage'&&metadata.atomic_shield_copy?{shield_copy_writeback:true}:{}),
  ...(normalized==='Buff.OnTakeDamage'&&metadata.atomic_shield_copy&&!total?{buff_identity_demand:1}:{}),
  // beginTargetSettlement reads the current receiver and modifier. Only
  // finishTargetSettlement reopens an Apply lease against its parent.
  ...(normalized==='Unit.OnTakeDamage'&&consumerEdges&&sourceReference&&!total&&
      globalThis.arkdpsTraceHpContext!==true&&globalThis.arkdpsAtomicDiagnostics!==true?
      {parent_checkpoint_edges:'leave'}:{}),
  ...(normalized==='BlockDamage.Execute'&&metadata.atomic_shield_copy?{shield_resource_modes:true}:{}),
  ...(profile==='boundary'?{entry_roots:[{slot:8,root:'arg',root_index:0,pointer_offsets:[0xe0]},{slot:9,root:'arg',root_index:0,pointer_offsets:[0x160]},{slot:10,root:'arg',root_index:0,pointer_offsets:[0x10]},{slot:11,root:'arg',root_index:0,pointer_offsets:[0xe0,0x30]}]}:{}),
  ...(profile!=='diagnostic_observer'&&profile!=='support_observer'&&metadata.cold_plan?{cold_plan:metadata.cold_plan}:{}),
  ...(profile==='support_observer'?{ancestor_hooks:[...total.ancestorHooks]}:{}),
  ...(profile==='support_observer'&&totalDescriptor.localScope&&probeAdapter.supportLocalScopeAvailable()===true?{scope_policy:'receiver_only'}:{}),
  ...(normalized==='BattleController.set_state'?{force_cold_boundary:{phase:'leave',condition:'arg_equals',arg_index:1,value:2}}:{}),
  ...(normalized==='BattleController.ClearRunTimeData'?{force_cold_boundary:{phase:'leave',condition:'always'}}:{}),
  ...(normalized==='BattleController.Destroy'?{force_full_binding:{phase:'entry'}}:{}),
  // These producer checkpoints are mandatory profile operations. Engine must
  // reject installation until it can capture them, never ignore or sync-fallback.
  required_projections:['diagnostic_observer','support_observer'].includes(profile)?[]:[...(consumerEdges?['consumer_edge_evidence']:['live_scope_guards']),
   'same_point_class_ancestry',...(profile==='modifier'?['open_parent_checkpoint',...(!normalized.endsWith('.OnTakeDamage')?['token_host_and_character_form']:[])]:[]),...(profile==='boundary'?['full_native_binding']:[]),...(profile==='shield'?['current_buff_and_blackboard_keys']:[])]};
}
function nativeTerminalCounterProjections(metadata){
 const kinds=metadata.terminal_counter_types;
 const object=(path,bytes,children=[],extra={})=>({kind:'object',pointer_offsets:path,offset:0,bytes,max_visits:1,children,...extra});
 const scalar=(offset,bytes,visits=1)=>object([],bytes,[],{offset,max_visits:visits});
 const typed=(klass,path,bytes,children=[],extra={})=>object(path,bytes,children,{gate:'exact',expected_class:klass,...extra});
 const array=(bytes,count,visits,children=[])=>({kind:'array',pointer_offsets:[],offset:0,bytes:0,count_offset:0x18,
  items_offset:0x10,data_offset:0x20,element_bytes:bytes,max_count:count,max_visits:visits,children});
 const text={kind:'utf16',pointer_offsets:[0],offset:0,bytes:0,max_visits:128,
  expected_class:metadata.string_class,max_units:110,children:[]};
 const types=typed(kinds.types,[0x38],32,[object([0x10],32,[],{max_visits:128}),array(4,6,128)],{max_visits:128});
 const summary=typed(kinds.summary,[8],8,[scalar(0x20,4,128),types],{max_visits:128});
 const pair=object([],16,[text,summary],{max_visits:128});
 const rows=typed(kinds.rows,[0x30],32,[object([0x10],32,[],{allow_null:true}),array(16,128,1,[pair])]);
 const stats=typed(kinds.stats,[0x30],8,[scalar(0xb8,8),rows]);
 const logger=typed(kinds.logger,[0xe0],0x38,[stats]);
 const root=typed(metadata.classes.BattleController,[],0x18,[object([0x10],48),logger,object([0x160],8),scalar(0x228,4)]);
 const projections=[];
 function flatten(node,index=0){
  const {children,...value}=node,begin=projections.length;
  for(const child of children)projections.push(null);
  projections[index]={...value,child_begin:begin,child_count:children.length};
  children.forEach((child,i)=>flatten(child,begin+i));
 }
 projections.push(null);flatten(root);return projections;
}
function captureNativeTerminalCounters(candidate){
 if(globalThis.arkdpsAtomicHpMain!==true||!nativeCaptureMetadata?.terminal_counter_types)return null;
 const kinds=nativeCaptureMetadata.terminal_counter_types;
 const witness=(role,read)=>{
  if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive())return read();
  const fact=__arkdpsReplayOptional(role,read);
  if(!fact.available)throw new Error('counter_field_or_guard_unavailable:'+role);
  return fact.value;
 };
 const check=(condition,reason='counter_snapshot_inconsistent')=>{if(!condition)throw new Error(reason);};
 const number=value=>Number.isFinite(value)&&Math.abs(value)<=1e15;
 const exactClass=(pointer,klass)=>check(pointer&&!pointer.isNull()&&pointer.readPointer().toString()===klass,'counter_class_unavailable');
 const decode=()=>{
  const controller=ptr(candidate.controller),identity=terminalIdentity(controller,nativeControllerClass);
  check(identity&&['controller','native','logger','stats','level'].every(key=>identity[key]===candidate[key]),'counter_owner_changed');
  check(controller.add(0x228).readS32()===3,'counter_state_unfinished');
  const stats=ptr(identity.stats);exactClass(stats,kinds.stats);
  const globalHeal=stats.add(0xb8).readFloat(),globalTotal=stats.add(0xbc).readFloat();
  check(number(globalHeal)&&number(globalTotal),'counter_value_invalid');
  const container=stats.add(0x30).readPointer();exactClass(container,kinds.rows);
  const count=container.add(0x18).readS32(),array=container.add(0x10).readPointer();
  check(Number.isSafeInteger(count)&&count>=0&&count<=128&&(!array.isNull()||count===0),'counter_list_invalid');
  if(!array.isNull())check(Number(array.add(0x18).readU64().toString())>=count,'counter_list_invalid');
  const rows=[],keys=new Set();
  for(let i=0;i<count;i++){
   const pair=array.add(0x20+i*16),key=pair.readPointer(),summary=pair.add(8).readPointer();
   const id=str(key);check(typeof id==='string'&&id.length>0&&id.length<=110&&/^[A-Za-z0-9_#.-]+$/.test(id)&&!keys.has(id),'counter_row_invalid');keys.add(id);
   exactClass(summary,kinds.summary);const raw=summary.add(0x20).readFloat();check(number(raw),'counter_value_invalid');
   const types=summary.add(0x38).readPointer();exactClass(types,kinds.types);
   const typeArray=types.add(0x10).readPointer();check(types.add(0x18).readS32()===6&&!typeArray.isNull(),'counter_list_invalid');
   check(Number(typeArray.add(0x18).readU64().toString())>=6,'counter_list_invalid');
   const values=Array.from({length:6},(_,j)=>typeArray.add(0x20+j*4).readFloat());
   check(values.every(value=>number(value)&&value>=0),'counter_typed_value_invalid');
   rows.push({id,physical:values[1],arts:values[2],true:values[3],healing:values[4],elemental:values[5],
    damage:values[1]+values[2]+values[3]+values[5],raw_output:raw});
  }
  return {rows,global_total:globalTotal,global_heal:globalHeal};
 };
 const clockAt=role=>witness(role,()=>{const view=checkedNativeView(clock,12);return [view.getUint32(0,true),view.getBigInt64(4,true).toString()];});
 const singletonAt=role=>witness(role,()=>nativeControllerClass.add(0x58).readPointer().add(0xb8).readPointer().readPointer().toString());
 const opening=clockAt('terminal.counter_clock_open');
 const singleton=singletonAt('terminal.counter_singleton_open');
 check(singleton==='0x0'||singleton===candidate.controller,'counter_singleton_changed');
 const before=witness('terminal.counter_open',decode),after=witness('terminal.counter_close',decode);
 check(singletonAt('terminal.counter_singleton_close')===singleton,'counter_singleton_changed');
 const closing=clockAt('terminal.counter_clock_close');
 check(opening[0]===candidate.frame&&opening[1]===candidate.native_fixed_time&&JSON.stringify(opening)===JSON.stringify(closing),'counter_clock_changed');
 check(JSON.stringify(before)===JSON.stringify(after),'counter_snapshot_changed');
 const keys=['frame','game_time','sequence','epoch','active','damage_settlement_scope','native_frame','native_fixed_time',
  'native_generation','native_process_pid','native_identity','native_stage_id'];
 return JSON.parse(JSON.stringify({version:1,method:'BattleController.Destroy.leave',
  ...Object.fromEntries(keys.map(key=>[key,candidate[key]])),...before}));
}
// Publish only the already verified address/expected graph. The callback still
// This is a compatibility gate, not an assertion that native lowering exists.
// The engine independently checks every retained required_projections name.
function finalizeNativeCapturePlan(plan,metadata,capabilities){
 const required=['live_scope_guards','same_point_class_ancestry','open_parent_checkpoint','token_host_and_character_form','full_native_binding','current_buff_and_blackboard_keys','consumer_edge_evidence'];
 if(capabilities===null||capabilities===undefined)return {...plan,complete:false};
 if(capabilities.version!==1||capabilities.raw_collection!=='all'||!Array.isArray(capabilities.lowered_projections)||
    capabilities.lowered_projections.some(name=>typeof name!=='string')||new Set(capabilities.lowered_projections).size!==capabilities.lowered_projections.length)
  throw new Error('unsupported native capture capabilities');
 const lowered=new Set(capabilities.lowered_projections);
 const cold=metadata.cold_plan,fields=cold?.fields;
 const coldReady=metadata.cold_metadata_ready===true&&metadata.immutable_class_parents===true&&
  Array.isArray(cold?.projections)&&cold.projections.length>0&&Array.isArray(fields)&&fields.length===3&&
  fields[0].role==='cold.root_open'&&fields[0].guard_side==='before'&&fields[0].required===true&&
  fields[1].role==='cold.body'&&fields[1].required===false&&fields[1].guard_side==='none'&&
  fields[2].role==='cold.root_close'&&fields[2].guard_side==='after'&&fields[2].required===true&&
  fields[0].guard_id>0&&fields[0].guard_id===fields[2].guard_id&&fields[0].projection_root===fields[2].projection_root;
 const ownedPoints=['__arkdpsReplayPoint','__arkdpsReplayWitness','__arkdpsReplayCheckpoint','__arkdpsReplayOptional','__arkdpsReplayEnd','__arkdpsOwnedRead']
  .every(name=>typeof globalThis[name]==='function');
 return {...plan,complete:plan.raw_collection==='all'&&coldReady&&ownedPoints&&required.every(name=>lowered.has(name))&&
  plan.required_projections.every(name=>lowered.has(name))};
}
// copies both live observations; no cached HP/phase/round value is evidence.
function rawGuardComparison(kind,expected,size){
 const words=[];const u32=value=>Number.isInteger(value)&&value>=0&&value<=0xffffffff;
 const word=(offset,type,value)=>{if(!Number.isInteger(offset)||offset<0||offset+(type==='u8'?1:type==='u64_number'?8:4)>size)return false;words.push(Object.freeze({offset,kind:type,value}));return words.length<=64;};
 try{
  if(kind==='text'){
   if(typeof expected!=='string'||expected.length>200)return null;
   const units=[];for(let i=0;i<expected.length;i++)units.push(expected.charCodeAt(i));
   return Object.freeze({version:1,words:Object.freeze([]),utf16:Object.freeze(units)});
  }
  if(kind==='block'){
   if(!Array.isArray(expected))return null;
   for(const [type,offset,low,high]of expected){
    if(type==='p'){if(!u32(low)||!u32(high)||!word(offset,'u32',low)||!word(offset+4,'u32',high))return null;}
    else if(type==='i'){if(!Number.isInteger(low)||low< -2147483648||low>2147483647||!word(offset,'u32',low>>>0))return null;}
    else return null;
   }
  }else if(kind==='p'){
   const value=BigInt(expected.toString());if(value<0n||value>0xffffffffffffffffn)return null;
   if(!word(0,'u32',Number(value&0xffffffffn))||!word(4,'u32',Number(value>>32n)))return null;
  }else if(kind==='i'){
   if(!Number.isInteger(expected)||expected< -2147483648||expected>2147483647||!word(0,'u32',expected>>>0))return null;
  }else if(kind==='u'){
   if(!u32(expected)||!word(0,'u32',expected))return null;
  }else if(kind==='b'){
   if(!Number.isInteger(expected)||expected<0||expected>255||!word(0,'u8',expected))return null;
  }else if(kind==='n'){
   if(!Number.isInteger(expected)||expected<0||expected>Number(0xffffffffffffffffn)||!word(0,'u64_number',expected))return null;
  }else return null;
  return words.length?Object.freeze({version:1,words:Object.freeze(words)}):null;
 }catch(error){return null;}
}
function matchesRawGuard(view,comparison){
 if(comparison?.version!==1||!Array.isArray(comparison.words))throw new Error('invalid raw guard comparison');
 for(const word of comparison.words){
  const after=word.kind==='u8'?view.getUint8(word.offset):word.kind==='u32'?view.getUint32(word.offset,true):word.kind==='u64_number'?Number(view.getBigUint64(word.offset,true)):NaN;
  if(after!==word.value)return false;
 }
 if(comparison.utf16!==undefined){
  const units=comparison.utf16;if(view.byteLength!==12+units.length*2||view.getInt32(8,true)!==units.length)return false;
  for(let i=0;i<units.length;i++)if(view.getUint16(12+i*2,true)!==units[i])return false;
 }
 return true;
}
function rawGuardView(address,kind,size){
 if(kind!=='utf16')return checkedNativeView(address,size);
 const n=address.add(16).readS32();if(n<0||n>200)throw new Error('bad string');
 const bytes=new ArrayBuffer(12+n*2),view=new DataView(bytes);view.setInt32(8,n,true);
 const text=new Uint8Array(address.add(20).readByteArray(n*2));new Uint8Array(bytes,12).set(text);return view;
}
function scopeFieldProjection(field){
 if(field.role==='scope.clock_open'||field.role==='scope.clock_close'||field.role==='scope.open.3'||field.role==='scope.open.4'||field.role==='scope.controller.state.open'||field.role.includes('logger.class')||field.role.includes('stats.class')||field.expected===undefined||field.expected===null)return {projection:true};
 const kind=field.kind==='utf16'?'text':Array.isArray(field.expected)?'block':field.bytes===4?'i':field.bytes===8?'p':null;
 const comparison=rawGuardComparison(kind,field.expected,field.bytes);
 return {comparison,projection:comparison===null};
}
function scopePrimitiveObservation(field,projection){
 if(!projection||typeof __arkdpsOwnedGraphPrimitives!=='function'||field.kind!=='bytes'||Array.isArray(field.expected))return {};
 const values=field.role==='scope.clock_open'||field.role==='scope.clock_close'
  ?(field.bytes===12?[{kind:'u32',offset:0},{kind:'i64',offset:4}]:null)
  :field.bytes===4?[{kind:'i32',offset:0}]:field.bytes===8?[{kind:'u64',offset:0}]:null;
 return values?{observation:{values}}:{};
}
function checkedScopePrimitives(graph){
 if(typeof __arkdpsOwnedGraphPrimitives!=='function'||!__arkdpsReplayActive()||__arkdpsReplayRecord().native_view!==true)return null;
 const io=__arkdpsOwnedGraphPrimitives('scope',graph);if(io===null)return null;
 if(typeof __arkdpsVerifiedGraphPrimitives!=='function'||__arkdpsVerifiedGraphPrimitives(io,'scope',graph)!==true)__arkdpsReplayGap('unverified native scope primitives');
 return io;
}
function checkedGraphProof(kind,graph){
 if(typeof __arkdpsOwnedGraphCheck!=='function'||!__arkdpsReplayActive()||__arkdpsReplayRecord().native_view!==true)return null;
 const proof=__arkdpsOwnedGraphCheck(kind,graph);if(proof===null)return null;
 if(typeof __arkdpsVerifiedGraphProof!=='function'||__arkdpsVerifiedGraphProof(proof,kind,graph)!==true)__arkdpsReplayGap('unverified native graph proof');
 return proof;
}
function sealRawComparison(comparison){
 if(comparison===null||comparison===undefined)return comparison;
 if(typeof comparison!=='object'||!Array.isArray(comparison.words)||(comparison.utf16!==undefined&&!Array.isArray(comparison.utf16)))throw new Error('invalid raw guard comparison');
 return Object.freeze({...comparison,words:Object.freeze(comparison.words.map(word=>Object.freeze({...word}))),
  ...(comparison.utf16!==undefined?{utf16:Object.freeze([...comparison.utf16])}:{})});
}
function scopeReadGeometry(fields){
 return Object.freeze(fields.map(field=>Object.freeze({...field,
  pointer_offsets:Object.freeze([...field.pointer_offsets]),
  ...(Object.prototype.hasOwnProperty.call(field,'comparison')?{comparison:sealRawComparison(field.comparison)}:{}),
  ...(Object.prototype.hasOwnProperty.call(field,'observation')?{observation:sealedCaptureContract(field.observation)}:{}),
  ...(Array.isArray(field.expected)?{expected:Object.freeze(field.expected.map(row=>Array.isArray(row)?Object.freeze([...row]):row))}:{})})));
}
function sealNativeScopeGraph(graph){
 return Object.freeze({...graph,fields:scopeReadGeometry(graph.fields.map(field=>{const classification=scopeFieldProjection(field);return {...field,...classification,...scopePrimitiveObservation(field,classification.projection)};})),
  ...(graph.context?{context:Object.freeze({...graph.context,identity:Object.freeze({...graph.context.identity})})}:{})});
}
const nativeWarmInactiveHeaders=new WeakMap();
function warmInactiveHeaderGeometry(cache,tuples){
 const h=cache.scopeWitness?.header,identity=cache.identity;if(!h||!identity)return null;
 try{
  const controller=ptr(identity.controller),phase=ptr(cache.addresses.phase),round=ptr(cache.addresses.round);
  if(!h.controller.equals(controller)||!phase.equals(h.machine.add(0x5c))||!round.equals(h.center.add(0x3c))||
     !Number.isInteger(h.dictCount)||h.dictCount<1||h.dictCount>32||!Number.isInteger(h.dictFree)||
     h.dictFree<0||h.dictFree>h.dictCount||!Number.isInteger(h.dictVersion))return null;
  const slot=BigInt(h.managerSlot.toString())-BigInt(h.dictEntries.add(0x30).toString());
  if(slot<0n||slot%24n!==0n||slot/24n>=BigInt(h.dictCount))return null;
  const required=[['p',controller.add(0x2e8),h.host],['p',h.host.add(0x10),h.dict],
   ['p',h.status.add(0x10),h.model],['p',h.model.add(0x18),h.machine],['p',h.managerSlot,h.manager],
   ['p',h.manager.add(0x38),h.status],['p',h.manager.add(0x40),h.center],
   ['p',h.dict.add(0x18),h.dictEntries],['i',h.dict.add(0x20),h.dictCount],
   ['i',h.dict.add(0x28),h.dictFree],['i',h.dict.add(0x2c),h.dictVersion]];
  const key=([kind,address,value])=>kind+':'+address+':'+value;
  const wanted=new Set(required.map(key)),covered=new Set(),guards=[];
  for(let index=3;index<tuples.length;index++){
   const [kind,address,value]=tuples[index],cells=kind==='block'
    ?value.map(([type,offset,low,high])=>{
     if(type==='p'){
      if(![low,high].every(word=>Number.isInteger(word)&&word>=0&&word<=0xffffffff))throw new Error('invalid header pointer comparison');
      return [type,address.add(offset),ptr((BigInt(low)+BigInt(high)*4294967296n).toString())];
     }
     return [type,address.add(offset),low];
    }):[[kind,address,value]];
   const keys=cells.map(key);
   if(keys.length&&keys.every(k=>wanted.has(k))){
    for(const k of keys)covered.add(k);
    guards.push(Object.freeze(['scope.open.'+(index+2),'scope.close.'+(index+2)]));
   }
  }
  if(covered.size!==wanted.size)return null;
  return Object.freeze({guards:Object.freeze(guards),phase:Object.freeze(['scope.open.3','scope.close.3']),
   round:Object.freeze(['scope.open.4','scope.close.4'])});
 }catch(e){return null;}
}
function nativeCaptureScopeGraph(cache,stage,clockAddress,revision,modeEpoch=nativeCaptureModeEpoch){
 if(!Number.isSafeInteger(revision)||revision<=0)throw new Error('invalid capture scope revision');
 if(!cache||!stage)return sealNativeScopeGraph({version:1,revision,mode_epoch:modeEpoch,raw_collection:'all',available:false,fields:[]});
 const fields=[];let next=1;
 const add=(role,address,bytes,guard,side,expected)=>fields.push({field_id:next++,phase:'checkpoint',role,root:'absolute',root_index:0,absolute_address:address.toString(),pointer_offsets:[],offset:0,bytes,kind:'bytes',required:true,guard_id:guard,guard_side:side,...(expected!==undefined?{expected}:{} )});
 add('scope.clock_open',clockAddress,12,1,'before');
 let group=2;
 const enabled=cache.autochess!==false;
 const tuples=[['p',stage.stageAddress,stage.stagePointer],...(enabled?[['i',cache.addresses.phase,null],['i',cache.addresses.round,null]]:[]),...cache.scopeGuards];
 // Separate before/member/after fields retain same-address repeat witnesses.
 for(const [kind,address,expected,size]of tuples){
  if(group>63)throw new Error('capture scope guard capacity exceeded');
  const bytes=kind==='block'?size:kind==='p'?8:4;
  const value=kind==='p'?expected.toString():expected;
  add('scope.open.'+group,address,bytes,group,'before',value);
  add('scope.close.'+group,address,bytes,group,'after',value);group++;
 }
 const identity=cache.identity;
 if(!stage.key?.startsWith(cache.roots+':'))throw new Error('capture scope stage roots mismatch');
 const stageId=stage.key.slice(cache.roots.length+1);
 for(const side of ['before','after'])fields.push({field_id:next++,phase:'checkpoint',role:'scope.stage_text.'+side,root:'absolute',root_index:0,absolute_address:stage.stagePointer.toString(),pointer_offsets:[],offset:0,bytes:0,kind:'utf16',expected_class:nativeCaptureMetadata.string_class,max_units:200,required:true,guard_id:group,guard_side:side,expected:stageId});
 group++;

 if(!nativeCaptureMetadata)throw new Error('scope capture metadata missing');
 const controllerClass=ptr(nativeCaptureMetadata.classes.BattleController);
 for(const side of ['before','after'])fields.push({field_id:next++,phase:'checkpoint',role:'scope.singleton.'+side,root:'absolute',root_index:0,
  absolute_address:controllerClass.toString(),pointer_offsets:[0x58,0xb8],offset:0,bytes:8,kind:'bytes',required:true,guard_id:group,guard_side:side,expected:identity.controller});
 group++;

 for(const [role,address,offset,bytes] of [
  ['controller.class',identity.controller,0,8],['controller.state',identity.controller,0x228,4],['controller.native',identity.controller,0x10,8],
  ['controller.logger',identity.controller,0xe0,8],['controller.level',identity.controller,0x160,8],
  ['native.owner',identity.native,0x28,8],['logger.class',identity.logger,0,8],
  ['logger.owner',identity.logger,0x18,8],['logger.stats',identity.logger,0x30,8],
  ['stats.class',identity.stats,0,8],['level.class',identity.level,0,8]]){
  if(group>63)throw new Error('capture scope identity capacity exceeded');
  const expected={'controller.class':nativeCaptureMetadata.classes.BattleController,'controller.native':identity.native,'controller.logger':identity.logger,'controller.level':identity.level,'native.owner':identity.controller,'logger.owner':identity.controller,'logger.stats':identity.stats,'level.class':nativeCaptureMetadata.classes.LevelData}[role];
  const absolute=ptr(address).add(offset);add('scope.'+role+'.open',absolute,bytes,group,'before',expected);add('scope.'+role+'.close',absolute,bytes,group,'after',expected);group++;
 }
 add('scope.clock_close',clockAddress,12,1,'after');
 const before=fields.filter(f=>f.guard_side==='before'),after=fields.filter(f=>f.guard_side==='after');
 const ordered=[...before,...after];
 const graph=sealNativeScopeGraph({version:1,revision,mode_epoch:modeEpoch,raw_collection:'all',available:true,fields:ordered,body_insertion_index:before.length,max_bytes:65536,max_reads:4096,
  context:{autochess:enabled,stage_id:stageId,identity:{...identity},header_key:cache.headerKey,fingerprint:cache.fingerprint,roots:cache.roots,
   stage_pointer:stage.stagePointer.toString(),phase_address:cache.addresses.phase?.toString()??null,round_address:cache.addresses.round?.toString()??null}});
 if(enabled){const header=warmInactiveHeaderGeometry(cache,tuples);if(header)nativeWarmInactiveHeaders.set(graph,header);}
 return graph;
}
let nativeCapturePublicationRevision=0;
let nativeCapturePublications=new Map();
function sealNativePublicationGraph(graph,retained=null){
 return Object.freeze({...graph,chunks:Object.freeze(graph.chunks.map((chunk,i)=>
  retained?.[i]===chunk?chunk:Object.freeze({...chunk,fields:scopeReadGeometry(chunk.fields)})))});
}
const nativePublicationReadGeometry=new WeakMap();
function publicationReadGeometry(owned,revision){
 let geometry=nativePublicationReadGeometry.get(owned);if(geometry)return geometry;
 const graph=owned.graph??sealNativePublicationGraph({...publicationGuardFields(owned.guards,nativeCaptureMetadata.string_class,revision),mode_epoch:owned.mode_epoch});
 const slots=Object.create(null),fields=[];let index=0;
 for(const chunk of graph.chunks)for(const field of chunk.fields){
  if(slots[field.role]!==undefined)throw new Error('duplicate publication read role');slots[field.role]=index++;fields.push(field);
 }
 geometry=Object.freeze({graph,slots:Object.freeze(slots),fields:Object.freeze(fields)});nativePublicationReadGeometry.set(owned,geometry);return geometry;
}
function nativeGraphChunks(){
 return typeof __arkdpsOwnedGraphReadBatch==='function'&&__arkdpsReplayActive()&&__arkdpsReplayRecord().native_view===true?[]:null;
}
function nativeGraphSlot(kind,graph,index,chunks){
 if(chunks===null)return null;
 const chunk=Math.floor(index/32);if(chunks[chunk]===undefined)chunks[chunk]=__arkdpsOwnedGraphReadBatch(kind,graph,chunk);
 return chunks[chunk]===null?null:chunks[chunk].slot(index%32);
}
function capturedGraphField(kind,graph,index,chunks,role,read,proof=null){
 if(proof!==null)return __arkdpsReplayCheckpoint(role,__arkdpsReplayRecord().checkpoint??0,()=>read(proof.slot(index)));
 if(chunks===null)return __arkdpsReplayWitness(role,()=>read(null));
 // Native GraphBatch already checks the exact field/unique status. Retain the
 // JS role/checkpoint for errors and canonical comparisons without a second FFI.
 return __arkdpsReplayCheckpoint(role,__arkdpsReplayRecord().checkpoint??0,()=>{
  if(!Number.isSafeInteger(index)||index<0)__arkdpsReplayGap('missing graph read field');
  const raw=nativeGraphSlot(kind,graph,index,chunks);
  return raw?read(raw):__arkdpsReplayWitness(role,()=>read(null));
 });
}
const publicationGuardBlock=60;
function publicationGuardFields(guards,stringClass,revision,modeEpoch=nativeCaptureModeEpoch,retained=null){
 const chunks=[];
 for(let start=0;start<guards.length;start+=publicationGuardBlock){
  const existing=retained?.[chunks.length];
  if(existing){chunks.push(existing);continue;}
  const fields=[],part=guards.slice(start,start+publicationGuardBlock);let id=1;
  for(const side of ['before','after'])for(let i=0;i<part.length;i++){
   const [kind,address,before,size]=part[i],text=kind==='text';
   fields.push({field_id:id++,phase:'checkpoint',role:'publication.'+(side==='before'?'open.':'close.')+(start+i),root:'absolute',root_index:0,absolute_address:address.toString(),pointer_offsets:[],offset:0,
    bytes:text?0:kind==='block'?size:kind==='b'?1:kind==='i'||kind==='u'?4:8,
    kind:text?'utf16':'bytes',...(text?{expected_class:stringClass,max_units:Math.max(1,before.length)}:{}),
    required:true,guard_id:i+1,guard_side:side,comparison:rawGuardComparison(kind,before,text?0:kind==='block'?size:kind==='b'?1:kind==='i'||kind==='u'?4:8),projection:false});
  }
  for(const field of fields)if(field.comparison===null)field.projection=true;
  chunks.push({schema_version:1,fields,max_bytes:131072,max_reads:4096});
 }
 return {version:1,revision,mode_epoch:modeEpoch,raw_collection:'all',available:true,chunks};
}
function snapshotPublicationGuards(guards){
 return Object.freeze(guards.map(guard=>{
  const copy=[...guard];copy[1]=Object.freeze(ptr(guard[1].toString()));
  if(guard[0]==='p')copy[2]=Object.freeze(ptr(guard[2].toString()));
  else if(guard[0]==='block')copy[2]=Object.freeze(guard[2].map(row=>Object.freeze([...row])));
  return Object.freeze(copy);
 }));
}
function samePublicationGuards(prior,current,start,end){
 for(let i=start;i<end;i++){
  // autoRead emits scalar tuples. Any other form takes the full compiler.
  const a=prior[i],b=current[i],kind=a[0];
  if(a.length!==3||b.length!==3||kind!==b[0]||a[1].toString()!==b[1].toString())return false;
  if(kind==='p'){if(a[2].toString()!==b[2].toString())return false;}
  else if(kind==='i'||kind==='n'||kind==='u'||kind==='b'||kind==='text'){
   if(a[2]!==b[2])return false;
  }else return false;
 }
 return true;
}
// A cold capture always resolves its own binding and all inputs first. Reuse
// only the installed plan for FUTURE records. Their open/close checks remain
// mandatory, even when no new native graph needs to be compiled.
function sameColdPublicationPlan(binding,body,modeEpoch){
 const installed=nativeCapturePublications.get(nativeCapturePublicationRevision);
 if(!installed?.graph?.available||installed.mode_epoch!==modeEpoch||
    installed.string_class!==nativeCaptureMetadata.string_class||
    !installed.binding.native_autochess_context)return false;
 const current=body.read.guards,prior=installed.guards;
 if(prior.length!==current.length||!samePublicationGuards(prior,current,0,current.length))return false;
 // Both bindings are JSON-owned. Only the two clocks are supplied anew by
 // every warm projection. Keep every other input, including scope/generation,
 // negative membership evidence and zero-only lifecycle metadata, in the key.
 const withoutClock=value=>JSON.stringify({...value,native_frame:0,native_fixed_time:'0',
  native_autochess_context:{...value.native_autochess_context,frame:0,game_time:0}});
 return withoutClock(installed.binding)===withoutClock(binding);
}
function retainedPublicationBlocks(binding,current,modeEpoch){
 const old=nativeCapturePublications.get(nativeCapturePublicationRevision);
 if(!old?.graph?.available||!old.allCompared||old.graph.revision!==nativeCapturePublicationRevision||
    old.mode_epoch!==modeEpoch||old.string_class!==nativeCaptureMetadata.string_class||
    !old.binding.native_autochess_context||old.binding.native_generation!==binding.native_generation||
    old.binding.native_session!==binding.native_session||old.binding.native_stage_id!==binding.native_stage_id||
    typeof __nativeCaptureCapabilities!=='function'||__nativeCaptureCapabilities()?.publication_update_version!==1)return null;
 const retained=[];
 for(let start=0;start<current.length;start+=publicationGuardBlock){
  const end=Math.min(start+publicationGuardBlock,current.length);
  const chunk=old.graph.chunks[start/publicationGuardBlock];
  if(chunk&&chunk.fields.length===2*(end-start)&&samePublicationGuards(old.guards,current,start,end))
   retained[start/publicationGuardBlock]=chunk;
 }
 return retained;
}
function prepareNativeCapturePublication(binding,modeEpoch=nativeCaptureModeEpoch){
 if(typeof __publishCapturePublication!=='function')throw new Error('native publication publisher unavailable');
 const body=nativeAutoBodyCache?.body;
 if(binding.native_autochess_context&&(binding.native_autochess_context.status!=='available'||!body?.allInputsGuarded||!body.read?.guards))return null;
 const localCold=binding.native_autochess_context&&nativeCaptureColdRebuilding&&modeEpoch===nativeCaptureModeEpoch&&
    __arkdpsReplayRecord().facts?.mode_epoch===modeEpoch;
 if(localCold&&sameColdPublicationPlan(binding,body,modeEpoch))return null;
 const revision=nativeCapturePublicationRevision+1;
 if(!Number.isSafeInteger(revision))throw new Error('publication revision exhausted');
 if(nativeCapturePublications.size>=64)throw new Error('capture publication history budget exceeded');
 const guards=snapshotPublicationGuards(binding.native_autochess_context?body.read.guards:[]);
 // These are membership/account/text witnesses, not cached mutable HP. Every
 // original input is re-read by the producer before this view can publish.
 const retained=localCold?retainedPublicationBlocks(binding,guards,modeEpoch):null;
 const graph=sealNativePublicationGraph(publicationGuardFields(guards,nativeCaptureMetadata.string_class,revision,modeEpoch,retained),retained);
 // Keep the complete immutable graph for JS proof and queued revisions.
 // Only the native compiler sees a sparse update, bound to its pinned base.
 let wire=graph;
 const allCompared=graph.chunks.every(c=>c.fields.every(f=>f.projection===false&&f.comparison));
 if(retained?.length && graph.chunks.some((_,i)=>!retained[i]) && allCompared){
  wire={...graph,reuse_revision:nativeCapturePublicationRevision,guard_count:guards.length,
   chunks:graph.chunks.map((chunk,i)=>retained[i]?null:chunk)};
 }
 const value={mode_epoch:modeEpoch,string_class:nativeCaptureMetadata.string_class,binding:JSON.parse(JSON.stringify(binding)),guards,graph,allCompared};
 const publications=new Map(nativeCapturePublications);publications.set(revision,value);
 return {graph,publications,wire};
}
function prepareOrdinaryNativeCaptureScope(binding,modeEpoch=nativeCaptureModeEpoch){
 const roots=['controller','native','logger','stats','level'].map(k=>binding.native_identity[k]).join(':');
 return prepareNativeCaptureScope({autochess:false,identity:binding.native_identity,roots,scopeGuards:[],addresses:{}},nativeAutoStage,modeEpoch);
}
function commitNativeCapturePublication({graph,publications,wire=graph}){
 __arkdpsReplayDisallowQueueRecovery();
 try{__publishCapturePublication(wire);}catch(error){
  if(__arkdpsReplayActive())__arkdpsRejectReplayGraphCandidate(error,2);
  throw error;
 }
 nativeCapturePublications=publications;nativeCapturePublicationRevision=graph.revision;
 if(__arkdpsReplayActive())__arkdpsConfirmReplayGraph(2,graph.mode_epoch,graph.revision);
}
function publishNativeCapturePublication(binding,capturedRecord=null){
 if(globalThis.arkdpsNativeAsyncCapture!==true)return;
 if(__arkdpsReplayActive()){
  // A completed cold tree may install address/expected geometry for FUTURE
  // captures. It cannot certify this record from a freshly installed graph.
  // Accept only the canonical binding just verified and owned by this lease;
  // nativeBindingPoint's in-progress result and caller copies remain barred.
  if(capturedRecord!==__arkdpsReplayRecord()||nativeCaptureColdBindings.get(capturedRecord)!==binding)return;
 }else if(capturedRecord!==null)return;
 if(__arkdpsReplayRecordFailed()||!binding)return;
 const coldScope=nativeCaptureColdRebuilding?nativeCaptureColdScope:null;
 const scope=!binding.native_autochess_context?prepareOrdinaryNativeCaptureScope(binding)
  :coldScope===null?null:prepareNativeCaptureScope(coldScope.cache,coldScope.stage);
 const publication=prepareNativeCapturePublication(binding);
 if(scope)commitNativeCaptureScope(scope);
 if(publication)commitNativeCapturePublication(publication);
}
function capturedGuardValue(guard,role,geometry=null,chunks=null,proof=null){
 const slot=geometry?.slots[role],field=geometry?.fields[slot];
 if(proof!==null&&field?.projection===false)return true;
 return capturedGraphField('publication',geometry?.graph,slot,chunks,role,raw=>{
  const [kind,address,before,size]=guard;
  if(field?.comparison){if(!matchesRawGuard(raw??rawGuardView(address,field.kind,field.bytes),field.comparison))throw new Error('captured publication guard changed');return true;}
  if(kind==='block'){
   if(raw)scopeBlockView(raw,size,before,'captured publication guard changed');else scopeBlock(address,size,before,'captured publication guard changed');
   return true;
  }
  if(kind==='text'){
   const length=raw?raw.getInt32(8,true):address.add(0x10).readS32();
   if(length!==before.length)throw new Error('captured publication string length');
   const after=raw?capturedUtf16(raw):address.add(0x14).readUtf16String(before.length);
   if(after!==before)throw new Error('captured publication string changed');
  }else{
   const after=raw?(kind==='p'?ptr(raw.getBigUint64(0,true).toString()):kind==='i'?raw.getInt32(0,true):kind==='u'?raw.getUint32(0,true):kind==='b'?raw.getUint8(0):Number(raw.getBigUint64(0,true))):
    kind==='p'?address.readPointer():kind==='i'?address.readS32():kind==='u'?address.readU32():kind==='b'?address.readU8():address.readU64().toNumber();
   if(kind==='p'?!after.equals(before):after!==before)throw new Error('captured publication input changed');
  }
  return true;
 },proof);
}
function nativeCapturedPublicationBinding(forCallback=false){
 if(__arkdpsReplayActive()&&__arkdpsReplayRecord().facts?.cold_revision!==undefined){
  const captured=prepareCapturedColdBinding(__arkdpsReplayRecord());
  return captured?{...JSON.parse(JSON.stringify(captured)),...nativeInitialEnvelope(captured)}:null;
 }
 if(!__arkdpsReplayActive())throw new Error('captured publication outside replay');
 const record=__arkdpsReplayRecord(),facts=record.facts;
 const sampling=record.kind==='sampling_checkpoint'&&record.edge==='checkpoint'&&probeAdapter.verifiedSamplingCheckpoint(record);
 if((!forCallback&&((record.edge!=='leave'&&!sampling)||record.closed_after!==true))||!facts||!Number.isSafeInteger(facts.publication_revision))return null;
 const owned=nativeCapturePublications.get(facts.publication_revision);
 if(!owned||owned.mode_epoch!==record.facts.mode_epoch)return null;
 const graph=owned.graph??publicationReadGeometry(owned,facts.publication_revision).graph;
 const proof=checkedGraphProof('publication',graph);
 // The complete native proof has already compared both sides of every
 // non-projected field on THIS lease. Avoid building a second JS slot map
 // merely to look up each role and immediately return true.
 if(!proof||!owned.allCompared){
  const chunks=nativeGraphChunks(),geometry=publicationReadGeometry(owned,facts.publication_revision);
  for(const side of ['open','close'])owned.guards.forEach((guard,index)=>capturedGuardValue(guard,'publication.'+side+'.'+index,geometry,chunks,proof));
 }
 // Scope/root/stage/state/clock proofs have their own roles. Membership graph
 // success does not replace them, and cached values never supply a new clock.
 const stamp=time(true,false);if(!stamp)return null;
 if(stamp.frame===0&&captureClockFixed().toString()==='0')return null;
 const binding=JSON.parse(JSON.stringify(owned.binding));
 if(binding.native_generation!==nativeGeneration)return null;
 const scopeGraph=nativeCaptureScopes.get(facts.scope_revision);
 if(!scopeGraph?.available||scopeGraph.context.stage_id!==binding.native_stage_id||
    Object.keys(binding.native_identity).some(key=>scopeGraph.context.identity[key]!==binding.native_identity[key]))return null;
 const scope=capturedNativeScopePoint(stamp);
 if(binding.native_autochess_context&&(!scope||scope.scope_key!==binding.native_autochess_context.scope_key||scope.phase!==binding.native_autochess_context.phase||scope.round!==binding.native_autochess_context.round))return null;
 if(!binding.native_autochess_context&&scope!==undefined)return null;
 binding.native_frame=stamp.frame;binding.native_fixed_time=captureClockFixed().toString();
 if(binding.native_autochess_context)binding.native_autochess_context={...binding.native_autochess_context,frame:stamp.frame,game_time:stamp.game_time};
 binding.native_battle_state=__arkdpsReplayWitness('scope.controller.state.open',()=>ptr(binding.native_identity.controller).add(0x228).readS32());
 delete binding.lifecycle_baseline;delete binding.live_character_collection_empty;delete binding.live_character_data_uids;
 return {...binding,...nativeInitialEnvelope(binding)};
}
const nativeCaptureScopeReads=new WeakMap();
function compileCapturedScopeReads(graph){
 let reads=nativeCaptureScopeReads.get(graph);if(reads)return reads;
 // Geometry/expected values are setup metadata. Copy nested block tuples so
 // sealing a graph never freezes a mutable AutoChess cache owned elsewhere.
 const fields=Object.isFrozen(graph.fields)?graph.fields:scopeReadGeometry(graph.fields);
 const all=fields.map((field,index)=>{
  const base=Object.freeze(ptr(field.absolute_address)),path=field.pointer_offsets;
  const kind=field.kind==='utf16'?0:(field.role==='scope.clock_open'||field.role==='scope.clock_close')?1:Array.isArray(field.expected)?2:field.bytes===4?3:4;
  const expectedPointer=kind===4&&field.expected!==undefined&&field.expected!==null?Object.freeze(ptr(field.expected)):null;
  const classification=Object.prototype.hasOwnProperty.call(field,'projection')?{comparison:field.comparison,projection:field.projection}:scopeFieldProjection(field);
  return Object.freeze({role:field.role,slot:index,...classification,base,path,offset:field.offset,
   address:path.length?null:Object.freeze(base.add(field.offset)),kind,bytes:field.bytes,expected:field.expected,expectedPointer,
   classCheck:field.role.includes('logger.class')?1:field.role.includes('stats.class')?2:0,
   output:field.role==='scope.open.3'?1:field.role==='scope.open.4'?2:field.role==='scope.controller.state.open'?3:field.role==='scope.controller.state.close'?4:0});
 });
 Object.defineProperty(all,'dynamic',{value:Object.freeze(all.filter(field=>field.projection===true))});reads=Object.freeze(all);
 nativeCaptureScopeReads.set(graph,reads);return reads;
}
function decodeCapturedScopeField(field,when,raw,primitive=null,primitiveOffset=0){
 let address=field.address;
 if(primitive===null&&!raw&&address===null){address=field.base;for(const offset of field.path)address=address.add(offset).readPointer();address=address.add(field.offset);}
 if(field.comparison){if(primitive===null&&!matchesRawGuard(raw??rawGuardView(address,field.kind===0?'utf16':'bytes',field.bytes),field.comparison))throw new Error('captured scope guard changed');return null;}
 if(field.kind===0){const value=raw?capturedUtf16(raw):str(address);if(value!==field.expected)throw new Error('captured stage text changed');return value;}
 if(field.kind===1){
  const view=primitive===null?(raw??checkedNativeView(address,12)):null;
  const frame=primitive===null?view.getUint32(0,true):primitive[primitiveOffset],fixed=primitive===null?view.getBigInt64(4,true):primitive[primitiveOffset+1];
  if(frame!==when.frame||Number(fixed)/4294967296!==when.game_time)throw new Error('captured scope clock mismatch');
  return null;
 }
 if(field.kind===2){if(raw)scopeBlockView(raw,field.bytes,field.expected,'captured scope guard changed');else scopeBlock(address,field.bytes,field.expected,'captured scope guard changed');return null;}
 if(field.kind===3){const current=primitive!==null?primitive[primitiveOffset]:raw?raw.getInt32(0,true):address.readS32();if(field.expected!==null&&field.expected!==undefined&&current!==field.expected)throw new Error('captured scope integer changed');return current;}
 const current=primitive!==null?ptr((primitive[primitiveOffset]).toString()):raw?ptr(raw.getBigUint64(0,true).toString()):address.readPointer();
 if(field.expectedPointer!==null&&!current.equals(field.expectedPointer))throw new Error('captured scope pointer changed');
 if(field.classCheck===1&&className(current)!=='BattleLogger'||field.classCheck===2&&className(current)!=='BattleStats')throw new Error('captured scope class changed');
 return current;
}
const nativeCaptureValidatedClockSamples=new WeakMap();
// These permissions never cross the JS boundary or live on caller objects.
// A new record/lease, modified clock or unproved state must acquire its own proof.
const nativeInactiveRecords=new WeakMap(),nativeInactiveSamples=new WeakMap();
function nativeInactivePointAllowed(point){
 return !!point&&(point.controller_absent===true||[0,1].includes(point.state)||[2,3].includes(point.state)&&
  point.noncombat_header===true&&[0,1,2,3,7,8,9,100,101,102,103,104].includes(point.phase)&&
  Number.isSafeInteger(point.round)&&point.round>=0);
}
function nativeInactiveToken(record){
 if(typeof __arkdpsReplayActive!=='function'||!__arkdpsReplayActive()||
    typeof __arkdpsReplayModeRecord!=='function'||record!==__arkdpsReplayRecord())return null;
 if(!Number.isSafeInteger(record.facts?.mode_epoch)||!nativeCaptureModeHistory.has(record.facts.mode_epoch))return null;
 const token=__arkdpsReplayModeRecord();return token&&typeof token==='object'?token:null;
}
function rememberNativeInactiveSample(when,record,point){
 const token=nativeInactiveToken(record);
 if(!token||!point||nativeInactiveRecords.get(record)!==point||point.token!==token||!nativeInactivePointAllowed(point)||
    !when||point.frame!==when.frame||point.game_time!==when.game_time)return false;
 nativeInactiveSamples.set(when,point);return true;
}
function omitNativeInactiveEvent(when){
 if(!when||typeof when!=='object')return false;
 const point=nativeInactiveSamples.get(when);
 return !!point&&__arkdpsReplayActive()&&point.token===nativeInactiveToken(__arkdpsReplayRecord())&&point.frame===when.frame&&
  point.game_time===when.game_time&&nativeInactivePointAllowed(point);
}
// Activity needs no retired logger/level/member data. It still requires two
// independently owned roots and exact clocks from this same record.
function closedNativeInactivePoint(readIdentity,readClock,readHeader=null){
 const opening=readClock('open'),before=readIdentity('open');
 if(!before)return null;
 const after=readIdentity('close'),closing=readClock('close');
 const frame=opening.getUint32(0,true),fixed=opening.getBigInt64(4,true);
 if(!after||before.parent!==after.parent||before.statics!==after.statics||before.controller!==after.controller||
    fixed<0n||closing.getUint32(0,true)!==frame||closing.getBigInt64(4,true)!==fixed)return null;
 if(before.controller==='0x0')return {controller_absent:true,frame,game_time:Number(fixed)/4294967296};
 if(before.state===after.state&&[0,1].includes(before.state))return {state:before.state,frame,game_time:Number(fixed)/4294967296};
 if(before.state===after.state&&[2,3].includes(before.state)&&readHeader){
  const when={frame,game_time:Number(fixed)/4294967296},first=readHeader('open',when),last=readHeader('close',when);
  if(first&&last&&first.phase===last.phase&&first.round===last.round&&Number.isSafeInteger(first.round)&&first.round>=0&&
     [0,1,2,3,7,8,9,100,101,102,103,104].includes(first.phase))
   return {...when,state:before.state,phase:first.phase,round:first.round,noncombat_header:true};
 }
 return null;
}
function nativeActivityIdentity(controllerClass,readState){
 const parent=controllerClass.add(0x58).readPointer();if(parent.isNull())return null;
 const statics=parent.add(0xb8).readPointer();if(statics.isNull())return null;
 const controller=statics.readPointer(),point={parent:parent.toString(),statics:statics.toString(),controller:controller.toString()};
 if(controller.isNull())return point;
 const state=readState(controller);return state===null?null:{...point,state};
}
function capturedColdInactivePoint(){
 return closedNativeInactivePoint(side=>__arkdpsReplayWitness('cold.root_'+side,()=>nativeActivityIdentity(nativeControllerClass,controller=>{
  if(!controller.readPointer().equals(nativeControllerClass))return null;
  return controller.add(0x228).readS32();
 })),side=>__arkdpsReplayWitness('clock_'+side,()=>checkedNativeView(clock,12)));
}
function capturedWarmInactivePoint(graph){
 if(!Object.isFrozen(graph)||!Object.isFrozen(graph.fields)||!nativeCaptureMetadata?.clock||!nativeCaptureMetadata?.classes?.BattleController)return null;
 const controllerClass=ptr(nativeCaptureMetadata.classes.BattleController),clockAddress=ptr(nativeCaptureMetadata.clock);
 const declared=(role,bytes,path,address,side)=>{
  const fields=graph.fields.filter(field=>field.role===role);if(fields.length!==1)return null;
  const field=fields[0];
  return Object.isFrozen(field)&&Object.isFrozen(field.pointer_offsets)&&field.phase==='checkpoint'&&field.root==='absolute'&&field.root_index===0&&
   field.offset===0&&field.kind==='bytes'&&field.bytes===bytes&&field.required===true&&field.guard_id>0&&field.guard_side===side&&
   field.pointer_offsets.length===path.length&&field.pointer_offsets.every((value,index)=>value===path[index])&&ptr(field.absolute_address).equals(address)?field:null;
 };
 const roots=['before','after'].map(side=>declared('scope.singleton.'+side,8,[0x58,0xb8],controllerClass,side));
 const clocks=['open','close'].map((side,index)=>declared('scope.clock_'+side,12,[],clockAddress,index?'after':'before'));
 if(roots.some(field=>!field)||clocks.some(field=>!field)||roots[0].guard_id!==roots[1].guard_id||clocks[0].guard_id!==clocks[1].guard_id)return null;
 const header=nativeWarmInactiveHeaders.get(graph),compiled=header?compileCapturedScopeReads(graph):null;
 const readHeader=header?((side,when)=>{
  if(__arkdpsReplay.structuralFailed||__arkdpsReplay.structural.length)return null;
  const index=side==='open'?0:1,roles=['scope.open.2','scope.close.2',
   'scope.stage_text.before','scope.stage_text.after',...header.guards.flat(),
   ...['controller.class','controller.native','controller.logger','controller.level','native.owner',
    'logger.class','logger.owner','logger.stats','stats.class','level.class'].flatMap(name=>['scope.'+name+'.open','scope.'+name+'.close'])];
  for(const role of roles){const field=compiled.find(field=>field.role===role);
   if(!field)return null;__arkdpsReplayWitness(role,()=>decodeCapturedScopeField(field,when));}
  const value=pair=>{const field=compiled.find(field=>field.role===pair[index]);
   if(!field)return null;return __arkdpsReplayWitness(field.role,()=>decodeCapturedScopeField(field,when));};
  return {phase:value(header.phase),round:value(header.round)};
 }):null;
 const point=closedNativeInactivePoint(side=>{
  const index=side==='open'?0:1;
  return __arkdpsReplayWitness(roots[index].role,()=>nativeActivityIdentity(controllerClass,controller=>{
   if(controller.toString()!==graph.context?.identity?.controller)return null;
   const classes=['open','close'].map((edge,i)=>declared('scope.controller.class.'+edge,8,[],controller,i?'after':'before'));
   const states=['open','close'].map((edge,i)=>declared('scope.controller.state.'+edge,4,[],controller.add(0x228),i?'after':'before'));
   if(classes.some(field=>!field)||states.some(field=>!field)||classes[0].guard_id!==classes[1].guard_id||states[0].guard_id!==states[1].guard_id)return null;
   if(!__arkdpsReplayWitness(classes[index].role,()=>controller.readPointer()).equals(controllerClass))return null;
   return __arkdpsReplayWitness(states[index].role,()=>controller.add(0x228).readS32());
  }));
 },side=>__arkdpsReplayWitness(clocks[side==='open'?0:1].role,()=>checkedNativeView(clockAddress,12)),readHeader);
 if(__arkdpsReplay.structuralFailed||__arkdpsReplay.structural.length||point?.noncombat_header&&__arkdpsReplay.native&&
    (typeof __nativeReplayHealthy!=='function'||__nativeReplayHealthy()!==true))return null;
 return point;
}
function captureValidatedClockSample(sample,fixed){
 if(typeof __arkdpsReplayModeRecord!=='function'||!__arkdpsReplayActive())return;
 // The bridge owns this immutable, item-unique identity; it binds the native
 // lease/ticket/checkpoint without forcing a lazy public record on HP entry.
 const token=__arkdpsReplayModeRecord();
 nativeCaptureValidatedClockSamples.set(sample,{token,frame:sample.frame,game_time:sample.game_time,fixed:fixed.toString()});
}
function capturedSampleFixed(sample){
 const saved=nativeCaptureValidatedClockSamples.get(sample);
 if(saved&&typeof __arkdpsReplayModeRecord==='function'&&__arkdpsReplayActive()&&
    saved.token===__arkdpsReplayModeRecord()&&saved.frame===sample.frame&&saved.game_time===sample.game_time)return saved.fixed;
 return captureClockFixed().toString();
}
function noteCapturedScopeRejection(when,record,stage,error=null){
 // Only failure paths retain already-owned identifiers. No addresses, raw
 // text, extra game reads or success counters belong in this diagnostic.
 const integer=value=>Number.isSafeInteger(value)&&value>=0?value:0;
 const failure=error?.arkdpsGraphFailure;
 when.native_scope_rejection=Object.freeze({version:1,stage,
  revision:integer(record.facts?.scope_revision),mode_epoch:integer(record.facts?.mode_epoch),
  graph_status:failure?.kind===1&&Number.isInteger(failure.status)&&failure.status>=0&&failure.status<=10?failure.status:0,
  graph_index:failure?.kind===1&&Number.isInteger(failure.index)&&failure.index>=0&&failure.index<4096?failure.index:-1});
}
function capturedNativeScopePoint(when){
 if(__arkdpsReplayActive()&&__arkdpsReplayRecord().facts?.cold_revision!==undefined){
  if(nativeCaptureColdRebuilding)return null;
  const record=__arkdpsReplayRecord(),binding=prepareCapturedColdBinding(record);
  if(rememberNativeInactiveSample(when,record,nativeInactiveRecords.get(record)))return null;
  if(!binding){noteCapturedScopeRejection(when,record,5);return null;}
  if(binding.native_frame!==when.frame||Number(BigInt(binding.native_fixed_time))/4294967296!==when.game_time){noteCapturedScopeRejection(when,record,6);return null;}
  if(binding.native_autochess_context===undefined)return undefined;
  const {protocol_version,status,verified_same_frame,frame,game_time,scope_key,phase,round,collection_mode}=binding.native_autochess_context;
  return {protocol_version,status,verified_same_frame,frame,game_time,scope_key,phase,round,collection_mode};
 }
 if(!__arkdpsReplayActive())throw new Error('captured scope outside replay');
 const record=__arkdpsReplayRecord(),revision=record.facts?.scope_revision;
 const graph=nativeCaptureScopes.get(revision);
 if(!graph?.available){noteCapturedScopeRejection(when,record,1);return null;}
 if(graph.mode_epoch!==record.facts?.mode_epoch){noteCapturedScopeRejection(when,record,2);return null;}
 try{
 let phase=null,round=null,state=null,closingState=null;const chunks=nativeGraphChunks(),primitives=checkedScopePrimitives(graph),proof=primitives===null?checkedGraphProof('scope',graph):null,compiled=compileCapturedScopeReads(graph);
 const flat=primitives!==null&&typeof primitives.flat==='function'?primitives.flat():null;
 for(const field of primitives===null&&proof===null?compiled:compiled.dynamic){
  const value=primitives!==null?(field.classCheck
   ?__arkdpsReplayCheckpoint(field.role,record.checkpoint??0,()=>decodeCapturedScopeField(field,when,null,flat===null?primitives.values(field.slot):flat.packet,flat===null?0:flat.offsets[field.slot]))
   :decodeCapturedScopeField(field,when,null,flat===null?primitives.values(field.slot):flat.packet,flat===null?0:flat.offsets[field.slot]))
   :capturedGraphField('scope',graph,field.slot,chunks,field.role,raw=>decodeCapturedScopeField(field,when,raw),proof);
  if(field.output===1)phase=value;
  if(field.output===2)round=value;
  if(field.output===3)state=value;
  if(field.output===4)closingState=value;
 }
 if(state===closingState&&[0,1].includes(state)){
  const token=nativeInactiveToken(record);
  if(token){
   const point={token,state,frame:when.frame,game_time:when.game_time};nativeInactiveRecords.set(record,point);
   rememberNativeInactiveSample(when,record,point);
  }
  return null;
 }
 if(!graph.context.autochess){if(state!==2&&state!==3)return null;return undefined;}
 if(![0,1,2,3,4,5,6,7,8,9,100,101,102,103,104].includes(phase)||!Number.isInteger(round)||round<0){noteCapturedScopeRejection(when,record,4);return null;}
 if(state!==2&&state!==3){noteCapturedScopeRejection(when,record,4);return null;}
 const context=graph.context,fixed=capturedSampleFixed(when);
 const scope_key=autoScope(context.roots,phase,round,when.frame,fixed,context.fingerprint,context.header_key);
 return {protocol_version:1,status:'available',verified_same_frame:true,frame:when.frame,game_time:when.game_time,
  scope_key,phase,round,collection_mode:autoCollectionMode(scope_key,phase)};
 }catch(error){
  // Only a declared, positively closed inactive state may supersede a failed
  // full roster/retired-root comparison. Structural replay failures stay sticky.
  try{const token=nativeInactiveToken(record),point=token?capturedWarmInactivePoint(graph):null;
   if(point){
    const owned={...point,token};nativeInactiveRecords.set(record,owned);
    if(rememberNativeInactiveSample(when,record,owned))return null;
   }
  }catch(inactiveError){/* Preserve the original rejection and replay gaps. */}
  noteCapturedScopeRejection(when,record,3,error);
  throw error;
 }
}

function capturedActorDataPoint(scope){
 return captureNativeInvocationRead(scope,()=>{
  const source=scope.mod.readPointer();
  if(source.isNull()||!scope.nativeModifierSource?.equals(source))return null;
  const klass=source.readPointer();if(!isCharacterSourceClass(klass)||!__arkdpsCapturedAssignable(ptr(nativeCaptureMetadata.classes.BObject),klass))return null;
  const entity_cid=entityId(source),instance_uid=source.add(0x18).readU32(),data=source.add(characterDataOffset).readPointer();
  if(!instance_uid||data.isNull()||entity_cid!==scope.source)return null;
  const dataClass=data.readPointer();if(!dataClass.equals(sourceCharacterClasses.data))return null;
  const data_uid=data.add(0x6c).readU32(),token=data.add(0x90).readU8(),predefined=data.add(0x91).readU8();
  if(!data_uid||data_uid!==scope.sourceCharacterUid||token>1||predefined>1)return null;
  const data_cid=str(data.add(0x50).readPointer());
  if(typeof data_cid!=='string'||data_cid.length>128||/[\u0000-\u001f\u007f]/.test(data_cid))return null;
  return {source,klass,data,dataClass,entity_cid,data_cid,data_uid,instance_uid,is_token:token===1,is_predefined:predefined===1};
 });
}
function capturedCharacterFormPoint(scope,when,stamp){
 if(scope.source!=='char_002_amiya'||!scope.sourceCharacterUid||!sourceCharacterClasses||!enemyEntryConfig||stamp?.status!=='available'||![4,5,6].includes(stamp.phase)||!['all','local'].includes(stamp.collection_mode))return;
 const captured=capturedNativeScopePoint(when);
 if(!captured||!sameNativeEventScope({native_autochess_scope:captured},{native_autochess_scope:stamp}))return;
 const point=capturedActorDataPoint(scope);
 if(!point||point.is_token||point.is_predefined||point.data_cid===point.entity_cid||!/^char_[A-Za-z0-9_#.-]{1,123}$/.test(point.data_cid??''))return;
 const {is_token,is_predefined,...identity}=point;return identity;
}
function capturedTokenHostEvidence(scope,when){
 const stamp=when.native_autochess_scope;
 if(!scope.source?.startsWith('token_')||!scope.sourceCharacterUid||!sourceCharacterClasses||!enemyEntryConfig||stamp?.status!=='available'||![4,5,6].includes(stamp.phase)||!['all','local'].includes(stamp.collection_mode)||
    !sameMitigationTime(scope.when,when)||!sameNativeEventScope(scope.when,when))return;
 const captured=capturedNativeScopePoint(when);
 if(!captured||!sameNativeEventScope({native_autochess_scope:captured},when))return;
 const point=capturedActorDataPoint(scope);if(!point?.is_token||point.data_cid!==scope.source)return;
 return captureNativeInvocationRead(scope,()=>{
  const host_key=str(point.data.add(0x98).readPointer()),host_uid=point.data.add(0xa0).readU32(),player_side=point.source.add(0x20).readS32();
  if(!host_key||!/^[A-Za-z0-9_#.-]{1,128}$/.test(host_key)||!host_uid||host_uid===point.data_uid||player_side<0||player_side>4)return;
  return {host_key,host_uid,player_side};
 });
}

function prepareCapturedColdBinding(record){
 if(!__arkdpsReplayActive()||record!==__arkdpsReplayRecord()||record.facts?.cold_revision===undefined)__arkdpsReplayGap('cold binding owner mismatch');
 if(nativeCaptureColdBindings.has(record))return nativeCaptureColdBindings.get(record);
 if(nativeCaptureColdRebuilding)__arkdpsReplayGap('recursive cold binding');
 const rememberInactive=point=>{
  const token=nativeInactiveToken(record);
  // QuickJS weak maps strongly mark their values. A record back-reference
  // would keep the weak key alive even after an explicit cycle collection.
  if(token&&nativeInactivePointAllowed(point))nativeInactiveRecords.set(record,{...point,token});
 };
 if(record.facts.zero_finish_cold===true&&record.edge==='entry'&&record.publication_request==='0'){
  // A burst of proven cleanup must not spend a graph revision per callback.
  let inactive=null;
  __arkdpsReplayPoint('cold.body',()=>nativeBindingPoint(null,false,point=>{inactive=point;},true));
  if(inactive?.frame===0&&inactive.game_time===0&&!__arkdpsReplay.structuralFailed&&__arkdpsReplay.structural.length===0&&
     (!__arkdpsReplay.native||__nativeReplayHealthy()===true)){
   rememberInactive(inactive);
   if(nativeInactiveRecords.has(record)){
    nativeCaptureColdBindings.set(record,null);
    return null;
   }
  }
 }
 // Never validate an old body's addresses against a newly discovered scope.
 // Its complete tree was copied in THIS native record, under fresh roots/clock.
 const previousStage=nativeAutoStage,previousScope=nativeAutoScope,previousMode=nativeAutoEffective,previousBinding=nativeLastBinding;
 const discardCandidate=()=>{
  nativeCaptureColdBindings.delete(record);nativeInactiveRecords.delete(record);
  discardAutoChessBody();nativeAutoCache=null;
  nativeAutoStage=previousStage;nativeAutoScope=previousScope;nativeAutoEffective=previousMode;nativeLastBinding=previousBinding;
 };
 discardAutoChessBody();nativeAutoCache=null;
 nativeCaptureColdRebuilding=true;
 try{
  const binding=__arkdpsReplayPoint('cold.body',()=>nativeBindingPoint(null,true,rememberInactive));
  if(__arkdpsReplayRecordFailed()){discardCandidate();return null;}
  if(!binding&&!nativeInactiveRecords.has(record)){
   try{const token=nativeInactiveToken(record),point=token?capturedColdInactivePoint():null;
    if(point&&nativeInactivePointAllowed(point))nativeInactiveRecords.set(record,{...point,token});
   }catch(inactiveError){/* Missing or changed activity evidence remains unknown. */}
  }
  if(__arkdpsReplayRecordFailed()){discardCandidate();return null;}
  const owned=binding?JSON.parse(JSON.stringify(binding)):null;
  nativeCaptureColdBindings.set(record,owned);
  if(owned)publishNativeCapturePublication(owned,record);
  return owned;
 }catch(error){discardCandidate();throw error;}
 finally{nativeCaptureColdScope=null;nativeCaptureColdRebuilding=false;}
}
