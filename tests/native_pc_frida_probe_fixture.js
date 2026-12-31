// Execute the production probe with an owned, in-memory IL2CPP fixture.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const path = require('node:path');
// Historical owned-memory compatibility layout, never the current bundle's
// effective Android layout. Production must receive its host-selected values.
const LEGACY_ANDROID_FIXTURE_LAYOUT=Object.freeze({native:0x10,nativeOwner:0x28,logger:0xd8,
  loggerOwner:0x18,stats:0x30,level:0x158,state:0x220,levelId:0x18,characterData:0x538,enemyTile:0x360});
function loadProbeSource(sourcePath,researchHp=false,ledgerOnly=true,released=false,researchLedger=false) {
  // Historical callbacks must use the same writer as their HP patch table.
  // Keep explicit temporary input files (including integrity tests) intact.
  const archive = process.env.ARKDPS_PROBE_FIXTURE_ROOT;
  if (archive && path.dirname(path.resolve(sourcePath)) === path.resolve(__dirname, '..') &&
      ['event_probe_native_pc.js', 'event_probe_android2791.js'].includes(path.basename(sourcePath))) {
    sourcePath = path.join(archive, path.basename(sourcePath));
  }
  // A v7 fixture explicitly requests the historical writer. An explicitly
  // supplied source, including a packaged program, always wins.
  const repo = !archive && process.versions?.node && typeof __dirname === 'string' &&
    path.dirname(path.resolve(sourcePath)) === path.resolve(__dirname, '..');
  const android = repo && path.basename(sourcePath) === 'event_probe_android2791.js';
  const prior = repo && !ledgerOnly && (android ? researchHp||researchLedger : path.basename(sourcePath) === 'event_probe_native_pc.js');
  const read = name => {
    if (prior) return require('./legacy_probe_inputs').archivedProbe(name,released);
    if (android && ['event_probe_runtime.js', 'event_probe_store.js'].includes(name)) name='mumu/'+name;
    return fs.readFileSync(path.join(path.dirname(sourcePath), name), 'utf8');
  };
  const adapter = (prior ? read(path.basename(sourcePath)) : fs.readFileSync(sourcePath, 'utf8')).replace(/\r\n?/g, '\n');
  if (!adapter.startsWith('// ArkDPS event probe adapter v1;')) return adapter;
  let runtime = read('event_probe_runtime.js')
    .replace(/\r\n?/g, '\n');
  if(researchHp)runtime=require('./experiments/hp_research_assembly.js').assembleResearchRuntime(runtime);
  const autochess = read('event_probe_autochess.js')
    .replace(/\r\n?/g, '\n');
  const store = read('event_probe_store.js')
    .replace(/\r\n?/g, '\n');
  const common = store + '\n' + autochess + '\n' + adapter + '\n' + runtime;
  // Frozen compatibility fixtures before assembly v4 ship the writer inline.
  if (ledgerOnly || runtime.includes('function settleDamage(')) return common;
  const legacy = read('event_probe_legacy.js')
    .replace(/\r\n?/g, '\n');
  return common + '\n' + legacy;
}

const pcDirectReadOracle=`
// Direct observation of the synthetic memory is an independent test oracle.
// Never expose this reader in a collector package or a native worker.
Object.assign(probeAdapter,{
 setAutoChessMode,
 prepareEventEnvelope(){return prepareAutoChessRetryBody(typeof __nativeActive==='function');},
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
});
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
function markEvents(){
 const pending=probeAdapter.markEntryCallbacks?.()??probeAdapter.pendingMarkCallbacks?.()??0;
 if(pending>0&&!fatal&&!stopped)
  return {sequence,epoch,active:pending,active_hooks:[...activeHooks.keys()],retry:true,error:null,stopped:false,
   mark_retry_reason:'callback_pending_at_start'};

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
 return mark;
}
Object.assign(rpc.exports,{
 mark:markEvents,readEvents,
 readTerminalEvents(after,through){
  const value=terminalProjection(after,through);
  if(value.retry===false)eventStore.served(through);
  return value;
 }
});
`;

function fixture({platform = 'native_pc', sourcePath = process.argv[2], nativeSourceCallbacks = false, released = false,
  researchHpReference = true, settlement = false, outputObserver = true, enemyHpState = false, traceHpContext = false, traceNestedParent = false, skillCastState = false, characterLifecycle = false, failLifecycleBornHook = false,
  loggerOffset = platform === 'native_pc' ? 0xe0 : 0xd8, stateMethod = true, roundResetMethod = false, nullClassIndex = null,
  unreadableClassIndex = null, extraNullRow = false, duplicateEntity = false, lazySkillFields = false,
  fieldOwnerMismatch = false, fieldCountMismatch = false, fieldIteratorMismatch = false,
  fieldApiLeavesTableNull = false, fieldApiStalls = false, lazySkillMethods = false,
  methodCountMismatch = false, methodIteratorMismatch = false, methodOwnerMismatch = false,
  methodApiLeavesTableNull = false, methodApiStalls = false, globals = {},
  loggerMetadataOffset, stateMetadataOffset, androidBattleLayout, shieldExecute = false} = {}) {
  const candidate=androidBattleLayout??globals.arkdpsAndroidBattleLayout;
  const physicalLayout=platform==='native_pc'?null:
    candidate&&typeof candidate==='object'&&Object.keys(LEGACY_ANDROID_FIXTURE_LAYOUT).every(k=>Number.isInteger(candidate[k]))?
      candidate:LEGACY_ANDROID_FIXTURE_LAYOUT;
  const physicalLogger=physicalLayout?.logger??loggerOffset,physicalState=physicalLayout?.state??0x228;
  const nativePcLayout=platform==='native_pc'?globals.arkdpsNativePcEventLayout:null;
  const physicalCharacterData=physicalLayout?.characterData??nativePcLayout?.characterData??0x538;
  const physicalEnemyTile=physicalLayout?.enemyTile??nativePcLayout?.enemyTile??0x360;
  let next = 0x10000;
  const memory = new Map();
  const methods = new Map();
  const hooks = new Map();
  const callbacks = new Map();
  const hookTrace = [];
  let rejectedHook = null;
  const messages = [];
  const requests = new Map();
  const fieldTables = new Map(),methodTables=new Map(),apiCalls=[];
  class Pointer {
    constructor(value) { this.value = BigInt(value); }
    add(offset) { return new Pointer(this.value + BigInt(offset)); }
    sub(other) { return new Pointer(this.value - other.value); }
    isNull() { return this.value === 0n; }
    equals(other) { return other instanceof Pointer && this.value === other.value; }
    toString() { return '0x' + this.value.toString(16); }
    toInt32() { return Number(BigInt.asIntN(32, this.value)); }
    cell() {
      if (!memory.has(this.toString())) throw Error('Unreadable fixture address ' + this);
      return memory.get(this.toString());
    }
    readPointer() { const value = this.cell(); return value instanceof Pointer ? value : ptr(value); }
    readCString() { return this.cell(); }
    readUtf16String() { return this.cell(); }
    readU8() { return Number(this.cell()); }
    readU16() { return Number(this.cell()); }
    readU32() { return Number(this.cell()); }
    readS32() { return Number(this.cell()); }
    readFloat() { return Number(this.cell()); }
    readS64() {
      const value = BigInt(this.cell());
      return {toString: () => value.toString(), toNumber: () => Number(value)};
    }
    readU64() { return this.readS64(); }
    readByteArray(size) {
      assert(Number.isSafeInteger(size) && size >= 0 && size <= 128, 'owned byte-read bound');
      const bytes = new ArrayBuffer(size), view = new DataView(bytes);
      for (let offset = 0; offset < size;) {
        const key = this.add(offset).toString();
        // Scalar fixture cells omit struct padding; real allocated bytes exist.
        if (!memory.has(key)) { offset += 4; continue; }
        const value = memory.get(key);
        // An explicit undefined cell models an unreadable native field. It is
        // not omitted padding: DataView's NaN-to-zero conversion would invent
        // a valid clock and hide faults after production switched to bulk reads.
        if (value === undefined) throw Error('Unreadable fixture address ' + key);
        if (value instanceof Pointer || typeof value === 'bigint') {
          assert(offset + 8 <= size, 'owned pointer exceeds byte-read range');
          view.setBigUint64(offset, BigInt.asUintN(64, value instanceof Pointer ? value.value : value), true);
          offset += 8;
        } else {
          view.setInt32(offset, Number(value), true);
          offset += 4;
        }
      }
      return bytes;
    }
    writeU64(value) { write(this, BigInt(value)); }
  }
  function ptr(value) { return value instanceof Pointer ? value : new Pointer(value); }
  // Frida 17 rejects a bigint with 'expected a pointer'; QuickJS accepts it.
  // The probe sees only this strict host so a bigint reaching ptr() inside
  // the production source fails here instead of stalling every in-battle
  // mark on the Frida backend. Fixture-owned synthetic memory keeps the
  // permissive local ptr above; only probe code is under contract.
  function strictPtr(value) {
    if (typeof value === 'bigint') throw Error('expected a pointer');
    return ptr(value);
  }
  function alloc() { const value = ptr(next); next += 0x2000; return value; }
  function write(pointer, value) { memory.set(pointer.toString(), value); }
  function text(value) { const pointer = alloc(); write(pointer, value); return pointer; }
  function managedString(value) {
    const pointer = alloc(); write(pointer.add(0x10), value.length); write(pointer.add(0x14), value); return pointer;
  }
  const classes = [];
  function klass(name, namespace, fields, names = {}) {
    const k = alloc();
    write(k.add(0x10), text(name)); write(k.add(0x18), text(namespace));
    const ft = alloc(); write(k.add(0x80), ft); write(k.add(0x124), Object.keys(fields).length);
    fieldTables.set(k.toString(), {table: ft, count: Object.keys(fields).length});
    Object.entries(fields).forEach(([name, offset], index) => {
      const f = ft.add(index * 32);
      write(f, text(name)); write(f.add(16), k); write(f.add(24), offset);
    });
    const mt = alloc(); write(k.add(0x98), mt); write(k.add(0x120), Object.keys(names).length);
    const records=[];methodTables.set(k.toString(),{table:mt,records});
    Object.entries(names).forEach(([name, argc], index) => {
      const m = alloc(), code = alloc();
      write(mt.add(index * 8), m); write(m, code); write(m.add(0x18), text(name)); write(m.add(0x20), k);
      methods.set(m.toString(), argc); callbacks.set(name + '@' + k, code);
      records.push(m);
    });
    classes.push(k); return k;
  }
  const entity = klass('Entity', 'Torappu.Battle', {'m_hp': 0x40, '<id>k__BackingField': 0x148,
    ...(enemyHpState ? {'m_attributes': 0xb0, '<finishReason>k__BackingField': 0x158} : {})},
    {ApplyModifier: 2, ...(outputObserver ? {OnAfterOutputDamage: 1} : {}),
      ...(enemyHpState ? {SetHpInternal: 4, SetHpInternalDirectly: 1, OnAttributeDirty: 2} : {})});
  const unitClass = klass('Unit', 'Torappu.Battle', {}, {OnTakeDamage: 2});
  const buffClass = klass('Buff', 'Torappu.Battle', {
    m_source: 0x18, m_blackboard: 0xb8, '<key>k__BackingField': 0x208,
    '<instanceUid>k__BackingField': 0x218, '<hasShield>k__BackingField': 0x27c,
  }, {OnTakeDamage: 1});
  klass('BuffContainer', '', {});
  const blockDamage = klass('BlockDamage', '', shieldExecute?{
    _useDynamicVar:0x18,_allowNegativeDynamicVar:0x19,_useFixedValue:0x1a}: {}, {_AssignDynamicVar: 4,...(shieldExecute?{Execute:3}:{})});
  const modifierClass = klass('Modifier', 'Torappu.Battle', {
    ...(nativeSourceCallbacks ? {__Hotfix0_get_source: 0xe8} : {}),
    m_source: 0x10, m_target: 0x20, m_originalSource: 0x30, m_value: 0x40, realDelta: 0x58,
    '<targetType>k__BackingField': 0x70, '<damageType>k__BackingField': 0x78, '<cancelReason>k__BackingField': 0x80,
  });
  const controllerMethods = {OnDestroy: 0, OnCharacterFinished: 2};
  if (stateMethod) controllerMethods.set_state = 1;
  if (roundResetMethod) controllerMethods.ClearRunTimeData = roundResetMethod.arity ?? 0;
  const controllerClass = klass('BattleController', 'Torappu.Battle', {
    s_fixedFrameCnt: 0x14, s_fixedPlayTime: 0x18, m_logger: loggerMetadataOffset??physicalLogger,
    m_levelData: physicalLayout?.level??0x160, m_state: stateMetadataOffset??physicalState,
  }, controllerMethods);
  const character = klass('Character', 'Torappu.Battle', {'<data>k__BackingField': physicalCharacterData, m_skill: 0x3c8},
    {OnSkillStart: 0, OnSkillFinish: 0, OnAfterSkill: 2, ...(characterLifecycle?{Born:0}:{}),
      ...(skillCastState?{SwitchToSkillState:0,OnSkillCastSucceed:0}:{})});
  const basicSkill = klass('BasicSkill', 'Torappu.Battle', {m_owner: 0xa8, m_data: 0xb0,
    ...(skillCastState?{m_waitForSkillEnd:0x98}:{})}, {Tick:0,...(skillCastState?{OnCastFinish:3}:{})});
  const bObject = settlement || enemyHpState || skillCastState ? klass('BObject', 'Torappu.Battle', {
    '<instanceUid>k__BackingField': 0x18, '<borned>k__BackingField': 0x25,
    '<isDisappeared>k__BackingField': 0x26,
  }, {Born: 0, OnRecycle: 0}) : null;
  const enemyClass = settlement || enemyHpState ? klass('Enemy', 'Torappu.Battle', {m_currentTile: physicalEnemyTile},
    {_UpdatePlayerSideAndMapLayer: 0,
      ...(enemyHpState ? {DoFakeDeath: 1, DoReborn: 1, OnFinish: 1} : {})}) : null;
  if(enemyHpState)klass('Attributes', 'Torappu.Battle', {m_cachedData: 0x68});
  if(lazySkillFields)write(basicSkill.add(0x80),ptr(0));
  if(lazySkillMethods)write(basicSkill.add(0x98),ptr(0));
  if(fieldOwnerMismatch)write(fieldTables.get(basicSkill.toString()).table.add(16),entity);
  if(methodOwnerMismatch){
    const stateIndex=Object.keys(controllerMethods).indexOf('set_state');
    write(methodTables.get(controllerClass.toString()).records[stateIndex].add(0x20),entity);
  }
  const skillData = klass('SkillData', 'Torappu', {prefabKey: 0x50, skillId: 0x18, name: 0x10});
  const characterData = klass('BattleCharacterData', 'Torappu.Battle', {uniqueId: 0x6c});
  const skillCastFieldTypes=new Map(),skillCastMethodTypes=new Map(),skillCastTypeInfo=new Map(),skillCastDeclaring=new Map();
  function type(name,namespace,{valueType=false,size=0,byRef=false,isEnum=false,klassPointer=null}={}){
    const k=klassPointer||klass(name,namespace,{}),t=alloc();
    skillCastTypeInfo.set(t.toString(),{klass:k,valueType,size,byRef,isEnum});
    skillCastTypeInfo.set(k.toString(),{klass:k,valueType,size,byRef,isEnum});
    return t;
  }
  let abilityClass=null,castSkillClass=null;
  if(shieldExecute){
    const owner=klass('Context','Torappu.Battle',{}),snapshot=klass('Snapshot','',{
      source:0x10,target:0x18,buff:0x20,ability:0x28,modifier:typeof shieldExecute==='object'&&shieldExecute.badOffset?0x38:0x30});
    skillCastDeclaring.set(snapshot.toString(),owner);
    const snapshotType=type('Snapshot','',{klassPointer:snapshot,valueType:true,size:0x100,byRef:true});
    const reference=type('Modifier','Torappu.Battle',{klassPointer:modifierClass,valueType:true,byRef:true});
    const value=type('Modifier','Torappu.Battle',{klassPointer:modifierClass,valueType:true});
    const options=typeof shieldExecute==='object'?shieldExecute:{};
    const fp=type(options.wrongFpName?'Int64':'FP',options.wrongFpNamespace?'Other':'Torappu',{valueType:!options.notFpValue,size:options.wrongFpSize?4:8,byRef:!!options.fpByRef});
    for(const method of methodTables.get(blockDamage.toString()).records){
      const name=method.add(0x18).readPointer().readCString();
      skillCastMethodTypes.set(method.toString(),{parameters:name==='Execute'?[value,value,snapshotType]:[value,value,fp,fp],flags:0});
    }
    for(const method of methodTables.get(buffClass.toString()).records)
      skillCastMethodTypes.set(method.toString(),{parameters:[reference],flags:0});
  }
  if(skillCastState){
    const options=typeof skillCastState==='object'?skillCastState:{};
    abilityClass=klass('Ability','Torappu.Battle',{});
    castSkillClass=klass('CastSkillWithLimitTimes','Torappu.Battle',{});
    const boolean=type('Boolean','System',{valueType:true,size:1});
    const integer=type('Int32','System',{valueType:true,size:4});
    const voidType=type('Void','System',{valueType:true});
    const ability=type('Ability','Torappu.Battle',{klassPointer:abilityClass,byRef:!!options.abilityByRef});
    const reason=type('FinishReason','',{valueType:true,size:options.reasonSize||4,isEnum:!options.reasonNotEnum,byRef:!!options.reasonByRef});
    const reasonClass=skillCastTypeInfo.get(reason.toString()).klass;
    skillCastDeclaring.set(reasonClass.toString(),options.reasonWrongOwner?entity:abilityClass);
    for(const m of methodTables.get(character.toString()).records)
      if(m.add(0x18).readPointer().readCString()==='OnAfterSkill')
        skillCastMethodTypes.set(m.toString(),{parameters:[type('BasicSkill','Torappu.Battle',{klassPointer:basicSkill}),reason],result:voidType,flags:0});
    const last=options.lastInt?integer:options.lastByRef?type('Boolean','System',{valueType:true,size:1,byRef:true}):boolean;
    const fields=fieldTables.get(basicSkill.toString());
    for(let i=0;i<fields.count;i++){
      const field=fields.table.add(i*32);
      if(field.readPointer().readCString()==='m_waitForSkillEnd')skillCastFieldTypes.set(field.toString(),options.waitInt?integer:boolean);
    }
    for(const m of methodTables.get(basicSkill.toString()).records){
      if(m.add(0x18).readPointer().readCString()==='OnCastFinish')skillCastMethodTypes.set(m.toString(),
        {parameters:[ability,reason,last],result:voidType,flags:options.staticMethod?452|0x10:452});
    }
  }
  const lifecycleEnumValues=new Map(),lifecycleDeclaring=new Map();
  if(characterLifecycle){
    const options=typeof characterLifecycle==='object'?characterLifecycle:{};
    const values={NONE:0,REACH_EXIT:1,HP_ZERO:2,FALLDOWN:3,WITHDRAW:4,DEADLIKE_WITHDRAW:5,SILENT_WITHDRAW:6,OTHER:7,HP_ZERO_WITH_NO_SOURCE:8,REPLACED:9,RESPAWN_SELF:10,MOVE_LIKE_RESPAWN_SELF:11,MOVE_LIKE_RESPAWN_EXTERNAL:12};
    const reason=type('FinishReason','',{valueType:true,size:4,isEnum:true});
    const reasonClass=skillCastTypeInfo.get(reason.toString()).klass;
    lifecycleDeclaring.set(reasonClass.toString(),options.wrongEnumOwner?abilityClass:entity);
    const table=alloc();write(reasonClass.add(0x80),table);write(reasonClass.add(0x124),Object.keys(values).length);
    Object.entries(values).forEach(([name,value],i)=>{
      const field=table.add(i*32);write(field,text(name));write(field.add(16),reasonClass);
      lifecycleEnumValues.set(field.toString(),options.wrongEnumValue&&name==='HP_ZERO'?99:value);
    });
    const voidType=type('Void','System',{valueType:true});
    const actor=type('Character','Torappu.Battle',{klassPointer:options.wrongActor?entity:character});
    for(const m of methodTables.get(controllerClass.toString()).records)
      if(m.add(0x18).readPointer().readCString()==='OnCharacterFinished')
        skillCastMethodTypes.set(m.toString(),{parameters:[actor,reason],result:voidType,flags:0});
    for(const owner of [character,bObject])for(const m of methodTables.get(owner.toString()).records)
      if(m.add(0x18).readPointer().readCString()==='Born')
        skillCastMethodTypes.set(m.toString(),{parameters:[],result:voidType,flags:0});
  }
  if(characterLifecycle&&typeof characterLifecycle==='object'&&characterLifecycle.aliasBorn){
    const base=callbacks.get('Born@'+bObject);
    for(const m of methodTables.get(character.toString()).records)if(m.add(0x18).readPointer().readCString()==='Born')write(m,base);
    callbacks.set('Born@'+character,base);
  }
  if(roundResetMethod){
    const reset=methodTables.get(controllerClass.toString()).records[Object.keys(controllerMethods).indexOf('ClearRunTimeData')];
    skillCastMethodTypes.set(reset.toString(),{parameters:[],flags:roundResetMethod.static?0x10:0,
      result:type(roundResetMethod.nonVoid?'Int32':'Void','System',{byRef:roundResetMethod.byRef})});
  }
  const parent = alloc(), singletonStatics = alloc(), clockStatics = alloc();
  const controller = alloc(), native = alloc(), logger = alloc(), stats = alloc(), level = alloc();
  const loggerClass = alloc(), statsClass = alloc(), levelClass = klass('LevelData', 'Torappu', {levelId: physicalLayout?.levelId??0x18});
  // Typed optional stage reflection needs the actual String field type too.
  // Use reserved bytes in this owned allocation; keep every existing fixture
  // address unchanged so the complete frozen normal-wire oracle stays exact.
  const levelIdType=levelClass.add(0x1800);
  write(levelIdType,ptr(0));write(levelIdType.add(8),14<<16);
  write(fieldTables.get(levelClass.toString()).table.add(8),levelIdType);
  for (const [k, name] of [[loggerClass, 'BattleLogger'], [statsClass, 'BattleStats']])
    write(k.add(0x10), text(name));
  write(controllerClass.add(0x58), parent); write(parent.add(0xb8), singletonStatics);
  write(singletonStatics, controller); write(controllerClass.add(0xb8), clockStatics);
  write(controller, controllerClass); write(controller.add(physicalLayout?.native??0x10), native);
  write(native.add(physicalLayout?.nativeOwner??0x28), controller);
  write(controller.add(physicalState), 2);
  write(controller.add(physicalLogger), logger); write(logger, loggerClass); write(logger.add(physicalLayout?.loggerOwner??0x18), controller);
  write(logger.add(physicalLayout?.stats??0x30), stats); write(stats, statsClass);
  write(controller.add(physicalLayout?.level??0x160), level); write(level, levelClass);
  write(level.add(physicalLayout?.levelId??0x18), managedString('Obt/Weekly/level_weekly_melee_5'));
  function clock(frame, rawTime) { write(clockStatics.add(0x14), frame); write(clockStatics.add(0x18), rawTime); }
  clock(0, 0n);
  if (duplicateEntity) klass('Entity', 'Torappu.Battle', {});
  const domain = alloc(), assemblyArray = alloc(), assembly = alloc(), image = alloc();
  write(assemblyArray, assembly);
  const exports = {
    il2cpp_domain_get: () => domain, il2cpp_thread_attach: () => alloc(), il2cpp_thread_detach: () => {},
    il2cpp_domain_get_assemblies: (_domain, size) => { size.writeU64(1); return assemblyArray; },
    il2cpp_assembly_get_image: () => image, il2cpp_image_get_name: () => text('Assembly-CSharp.dll'),
    il2cpp_image_get_class_count: () => classes.length + (extraNullRow ? 1 : 0),
    il2cpp_image_get_class: (_image, index) => index === unreadableClassIndex ? ptr(0x10) :
      index === nullClassIndex || index >= classes.length ? ptr(0) : classes[index],
    il2cpp_method_get_param_count: method => methods.get(method.toString()),
    il2cpp_class_is_assignable_from: (base, candidate) => base.equals(candidate) ||
      skillCastState && base.equals(basicSkill) && candidate.equals(castSkillClass) ||
      skillCastState && base.equals(entity) && [unitClass,character,enemyClass].filter(Boolean).some(k=>k.equals(candidate)) ||
      bObject !== null && base.equals(bObject) && [entity, unitClass, character, enemyClass].some(k => k.equals(candidate)),
    il2cpp_class_get_fields: (k,iterator) => {
      const metadata=fieldTables.get(k.toString()),index=iterator.readU64().toNumber();
      if(index===0&&!(fieldApiLeavesTableNull&&k.equals(basicSkill)))write(k.add(0x80),metadata.table);
      const count=metadata.count-(fieldCountMismatch&&k.equals(basicSkill)?1:0);
      if(index>=count)return ptr(0);
      if(!(fieldApiStalls&&k.equals(basicSkill)))iterator.writeU64(index+1);
      return metadata.table.add(index*32+(fieldIteratorMismatch&&k.equals(basicSkill)?32:0));
    },
    il2cpp_class_get_methods: (k,iterator) => {
      const metadata=methodTables.get(k.toString()),index=iterator.readU64().toNumber();
      if(index===0&&!(methodApiLeavesTableNull&&k.equals(basicSkill)))write(k.add(0x98),metadata.table);
      const count=metadata.records.length-(methodCountMismatch&&k.equals(basicSkill)?1:0);
      if(index>=count)return ptr(0);
      if(!(methodApiStalls&&k.equals(basicSkill)))iterator.writeU64(index+1);
      return methodIteratorMismatch&&k.equals(basicSkill)?methodTables.get(entity.toString()).records[0]:metadata.records[index];
    },
  };
  if(skillCastState||roundResetMethod||shieldExecute)Object.assign(exports,{
    il2cpp_class_from_type:t=>skillCastTypeInfo.get(t.toString()).klass,
    il2cpp_type_is_byref:t=>!!skillCastTypeInfo.get(t.toString()).byRef,
    il2cpp_class_get_namespace:k=>k.add(0x18).readPointer(),
    il2cpp_field_get_type:f=>skillCastFieldTypes.get(f.toString()),
    il2cpp_field_get_flags:f=>lifecycleEnumValues.has(f.toString())?0x40:typeof skillCastState==='object'&&skillCastState.waitStatic?0x10:1,
    il2cpp_class_get_declaring_type:k=>lifecycleDeclaring.get(k.toString())||skillCastDeclaring.get(k.toString())||ptr(0),
    il2cpp_field_static_get_value:(f,out)=>write(out,lifecycleEnumValues.get(f.toString())),
    il2cpp_class_is_valuetype:k=>!!skillCastTypeInfo.get(k.toString())?.valueType,
    il2cpp_class_is_enum:k=>!!skillCastTypeInfo.get(k.toString())?.isEnum,
    il2cpp_class_value_size:k=>skillCastTypeInfo.get(k.toString())?.size??0,
    il2cpp_method_get_param:(m,i)=>skillCastMethodTypes.get(m.toString()).parameters[i],
    il2cpp_method_get_return_type:m=>skillCastMethodTypes.get(m.toString()).result,
    il2cpp_method_get_flags:m=>skillCastMethodTypes.get(m.toString()).flags,
  });
  const module = {name: platform === 'native_pc' ? 'GameAssembly.dll' : 'libil2cpp.so',
    base: ptr(0x1000), getExportByName: name => name};
  const context = {
    // Preserve the historical full-event contract in existing reference tests.
    // Lightweight production cases explicitly override this with false.
    arkdpsCollectEnemyHpChanges: true,
    ...(platform==='native_pc'?{}:{arkdpsAndroidBattleLayout:physicalLayout}),
    arkdpsTraceHpContext: traceHpContext,
    arkdpsTraceNestedParent: traceNestedParent,
    Process: {platform: platform === 'native_pc' ? 'windows' : 'linux',
      arch: platform === 'native_pc' ? 'x64' : 'arm64', id: 1234,
      getModuleByName: () => module, findModuleByAddress: () => module},
    NativeFunction: function(name) {
      if (!(name in exports)) throw Error('Missing fixture API ' + name);
      return (...args)=>{apiCalls.push(name);return exports[name](...args);};
    },
    Memory: {alloc}, Interceptor: {attach: (address, callback) => {
      if (address.toString() === rejectedHook) throw Error('synthetic mitigation hook installation failure');
      if(failLifecycleBornHook&&address.equals(callbacks.get('Born@'+character)))throw Error('synthetic lifecycle Born installation failure');
      if(hooks.has(address.toString()))throw Error('duplicate fixture Interceptor address '+address);
      hookTrace.push({operation: 'attach', address: address.toString()});
      hooks.set(address.toString(), callback);
      return {detach: () => {hookTrace.push({operation: 'detach', address: address.toString()}); hooks.delete(address.toString());}};
    }}, ptr: strictPtr, recv: (kind,callback) => requests.set(kind,callback), send: value => messages.push(value), rpc: {},
  };
  // An owned VM registry is the only test substitute for the C++ worker.
  if(platform==='native_pc'||globals.__androidArm64Worker===true)context.__arkdpsRegisterCaptureHook=context.Interceptor.attach;
  Object.assign(context,globals);
  vm.createContext(context);
  const source = loadProbeSource(sourcePath,researchHpReference&&context.arkdpsCollectEnemyHpChanges===true,
                                 context.arkdpsAtomicHitEvidence===true,released,context.arkdpsAtomicLedgerWire===true);
  if (nativeSourceCallbacks) {
    const statics = alloc();
    write(modifierClass.add(0xb8), statics);
    write(statics.add(0xe8), ptr(0));
  }
  if (nativeSourceCallbacks && context.arkdpsNativeAsyncCapture === true) {
    // This host delivers the callbacks directly from owned memory. The DLL's
    // cold plan and hook registration are covered by the production-plan suite.
    const split = source.indexOf('// Shared ArkDPS event runtime');
    assert(split > 0);
    vm.runInContext(source.slice(0, split), context);
    vm.runInContext('probeAdapter.prepareCaptureHook=()=>{};probeAdapter.prepareCaptureMetadata=()=>{};', context);
    vm.runInContext(source.slice(split), context);
  } else {
    vm.runInContext(source, context);
  }
  if(source.includes('__arkdpsRegisterCaptureHook')){
    assert.equal(requests.size,0,'PC worker registered a direct request handler');
    for(const operation of ['mark','readEvents','readTerminalEvents'])
      assert.equal(context.rpc.exports[operation],undefined,'PC worker exposed '+operation);
    vm.runInContext(pcDirectReadOracle,context);
  }
  function callback(name, owner) {
    const code = callbacks.get(name + '@' + owner);
    const callback = hooks.get(code.toString()); assert(callback, 'Production callback installed for ' + name); return callback;
  }
  function unit(id, uid) {
    const pointer = alloc(), data = alloc(); write(pointer, character); write(data, characterData);
    write(pointer.add(0x148), managedString(id)); write(pointer.add(0x18), uid);
    write(pointer.add(physicalCharacterData), data); write(data.add(0x6c), uid + 1000); return pointer;
  }
  function modifier(source, target, amount, real, type) {
    const p = alloc(); write(p, source); write(p.add(0x10), target);
    write(p.add(0x30), BigInt(Math.round(amount * 4294967296)));
    write(p.add(0x48), BigInt(Math.round(real * 4294967296)));
    write(p.add(0x60), 0); write(p.add(0x68), type); write(p.add(0x70), 0); return p;
  }
  function installSyntheticMitigation({fail = false, factories = 0, noEvent = false} = {}) {
    const plan = {outer: alloc(), internal: alloc(), final: alloc(), damageType: 0x18,
      ...(factories?{factories:Array.from({length:factories},()=>alloc())}:{}),...(noEvent?{noEvent:alloc()}:{})};
    const before = hooks.size;
    if (fail) rejectedHook = plan.internal.toString();
    context.syntheticMitigationPlan = plan;
    // Supply owned stand-in method addresses, then execute the actual source
    // installer. Never assign mitigationReady or an unknown flag in a test.
    vm.runInContext('mitigationMethods=syntheticMitigationPlan;cfg.mitigationError=null;installMitigationHooks();', context);
    rejectedHook = null;
    return {synthetic: true, installed_hook_delta: hooks.size - before};
  }
  // Fault injection replaces canonical frozen facts; it never mutates them.
  // Preserve the private provenance tag so a test fails for its chosen field.
  vm.runInContext(`globalThis.corruptQueuedEvent=(event,changes)=>{
    const index=queue.indexOf(event);
    if(index<0)throw Error('fault injection event is not queued');
    const tagged=queueSettlementScopes.has(event),scope=queueSettlementScopes.get(event);
    const replacement=Object.freeze({...event,...changes});
    for(const key of Object.keys(changes))if(!Object.is(replacement[key],changes[key])||Object.is(event[key],changes[key]))
      throw Error('fault injection did not change '+key);
    queue[index]=replacement;
    if(tagged)queueSettlementScopes.set(replacement,scope);
    if(queue[index]!==replacement||queueSettlementScopes.has(replacement)!==tagged||
       queueSettlementScopes.get(replacement)!==scope)throw Error('fault injection lost provenance');
    return replacement;
  };`,context);
  function hookAt(address) {
    const hook = hooks.get(address.toString());
    assert(hook, 'Production callback installed at synthetic address ' + address);
    return hook;
  }
  return {context, messages, requests, write, text, managedString, alloc, ptr, clock, callback, unit, modifier,
    androidBattleLayout:physicalLayout,
    entity, unitClass, character, basicSkill, skillData, buffClass, blockDamage, level, controller, controllerClass,
    apiCalls, fieldTables, methodTables, metadataExports:exports, vm, installSyntheticMitigation, hookTrace, hookAt,
    abilityClass,castSkillClass,skillCastFieldTypes,skillCastMethodTypes,skillCastTypeInfo,characterData,enemyClass,bObject};
}

module.exports = {fixture, loadProbeSource, LEGACY_ANDROID_FIXTURE_LAYOUT};
if (require.main === module) {
const f = fixture();
assert.equal(f.messages.at(-1).ready, true);
const first = f.context.rpc.exports.mark();
assert.equal(first.native_process_pid, 1234);
assert.equal(first.native_frame, 0); assert.equal(first.native_fixed_time, '0');
assert.equal(first.native_generation, 0);
assert.equal(first.native_stage_id, 'Obt/Weekly/level_weekly_melee_5');
f.clock(30, 4294967296n);
const source = f.unit('char_147_shining', 10), target = f.unit('char_122_beagle', 11);
const enemy = f.unit('enemy_test', 12), damage = f.modifier(source, enemy, 40, -40, 1);
f.write(enemy.add(0x40), 50n * 4294967296n);
const damageApply = f.callback('ApplyModifier', f.entity), takeDamage = f.callback('OnTakeDamage', f.unitClass);
const damageCall = {threadId: 1}, targetCall = {threadId: 1};
damageApply.onEnter.call(damageCall, [enemy, damage, f.ptr(0)]);
takeDamage.onEnter.call(targetCall, [enemy, damage, f.ptr(0)]);
f.write(enemy.add(0x40), 10n * 4294967296n);
takeDamage.onLeave.call(targetCall); damageApply.onLeave.call(damageCall);
f.write(target.add(0x40), 50n * 4294967296n);
const heal = f.modifier(source, target, 80, 23.5, 4), apply = f.callback('ApplyModifier', f.entity);
const call = {threadId: 1};
apply.onEnter.call(call, [target, heal, f.ptr(0)]);
assert.equal(f.context.rpc.exports.mark().active, 1);
f.write(target.add(0x40), BigInt(73.5 * 4294967296));
apply.onLeave.call(call);
let mark = f.context.rpc.exports.mark();
assert.equal(mark.active, 0);
let batch = f.context.rpc.exports.readEvents(0, mark.sequence);
assert.equal(batch.events.length, 3); assert.equal(batch.events[2].kind, 'healing');
assert.equal(batch.events[0].kind, 'hp_damage'); assert.equal(batch.events[0].amount, 40);
assert.equal(batch.events[1].kind, 'damage'); assert.equal(batch.events[1].amount, 40);
assert.equal(batch.events[1].hp_after, 10); assert.equal(batch.events[1].real_delta, -40);
assert.equal(batch.events[2].amount, 80); assert.equal(batch.events[2].source_character_uid, 1010);
const healingProof = batch.events[2].proof.direct_healing;
assert.equal(healingProof.amount, 80); assert.equal(healingProof.modifier_actual_delta, 23.5);
assert.equal(healingProof.hp_before, 50); assert.equal(healingProof.hp_after, 73.5);
assert.equal(healingProof.target, 'char_122_beagle'); assert.equal(healingProof.target_instance, target.toString());
assert.equal(healingProof.target_uid, null);
f.write(heal.add(0x48), -5n * 4294967296n);
assert.equal(f.context.directHealingProof(call, 80).modifier_actual_delta, -5);
f.write(heal.add(0x48), BigInt(23.5 * 4294967296));
f.write(heal.add(0x10), enemy);
const changedTarget = f.context.directHealingProof(call, 80);
assert.equal(changedTarget.modifier_actual_delta, 23.5);
assert.equal(changedTarget.hp_before, null); assert.equal(changedTarget.hp_after, null);
assert.equal(changedTarget.target, null); assert.equal(changedTarget.target_instance, null);
f.write(heal.add(0x10), target);
const skill = f.alloc(), skillInfo = f.alloc(); f.write(skill, f.basicSkill); f.write(skillInfo, f.skillData);
f.write(source.add(0x3c8), skill); f.write(skill.add(0xb0), skillInfo);
f.write(skillInfo.add(0x50), f.managedString('shining_s_2')); f.write(skillInfo.add(0x18), f.managedString('skill_2'));
f.write(skillInfo.add(0x10), f.managedString('Shield'));
for (const name of ['OnSkillStart', 'OnSkillFinish']) {
  const hook = f.callback(name, f.character), call = {threadId: 1};
  hook.onEnter.call(call, [source]); hook.onLeave.call(call);
}
function shield(before, incoming, after) {
  const buff = f.alloc(), bb = f.alloc(), array = f.alloc();
  f.write(buff, f.buffClass); f.write(buff.add(0x18), source);
  f.write(buff.add(0x208), f.managedString('shining_s_2')); f.write(buff.add(0x27c), 1);
  f.write(bb.add(0x18), 1); f.write(bb.add(0x10), array);
  f.write(array.add(0x20), f.managedString('dynamic')); f.write(array.add(0x28), before);
  const mod = f.modifier(f.ptr(0), target, incoming, 0, 1);
  const buffHook = f.callback('OnTakeDamage', f.buffClass), block = f.callback('_AssignDynamicVar', f.blockDamage);
  const outer = {threadId: 1}, inner = {threadId: 1};
  buffHook.onEnter.call(outer, [buff, mod]);
  block.onEnter.call(inner, [f.alloc(), bb, mod, f.ptr(0), f.ptr(BigInt(Math.round(Math.min(before, incoming) * 4294967296)))]);
  f.write(array.add(0x28), after);
  block.onLeave.call(inner); buffHook.onLeave.call(outer);
}
shield(100, 40, 60); shield(25, 60, 0);
mark = f.context.rpc.exports.mark(); batch = f.context.rpc.exports.readEvents(0, mark.sequence);
assert.deepEqual(Array.from(batch.events, e => e.kind), ['hp_damage', 'damage', 'healing', 'skill_start', 'skill_end', 'shield_absorbed', 'shield_absorbed']);
assert.deepEqual(Array.from(batch.events.filter(e => e.kind === 'shield_absorbed'), e => e.amount), [40, 25]);
assert.equal(batch.native_fixed_time, '4294967296');
assert.equal(batch.events[5].proof.before, 100); assert.equal(batch.events[6].proof.after, 0);
assert.equal(f.context.rpc.exports.readEvents(0, mark.sequence).events.length, 7);
assert.equal(f.context.rpc.exports.ackEvents(mark.sequence).acknowledged, mark.sequence);
assert.equal(f.context.rpc.exports.readEvents(mark.sequence, mark.sequence).events.length, 0);
f.clock(0, 0n); assert.equal(f.context.rpc.exports.mark().native_generation, 1);
assert.equal(f.context.rpc.exports.mark().native_generation, 1);
f.write(f.level.add(0x18), f.managedString('Obt/Main/level_main_01-07'));
assert.equal(f.context.rpc.exports.mark().native_generation, 2);
assert.equal(f.context.rpc.exports.mark().native_stage_id, 'Obt/Main/level_main_01-07');
f.clock(60, 2n * 4294967296n);
f.write(f.controller.add(0x228), 3);
const setState = f.callback('set_state', f.controllerClass), stateCall = {threadId: 1};
setState.onEnter.call(stateCall, [f.controller, f.ptr(2)]);
assert.equal(f.context.rpc.exports.mark().active, 1);
f.write(f.controller.add(0x228), 2); setState.onLeave.call(stateCall);
assert.equal(f.context.rpc.exports.mark().native_generation, 3);
const repeatedState = {threadId: 1};
setState.onEnter.call(repeatedState, [f.controller, f.ptr(2)]);
setState.onLeave.call(repeatedState);
assert.equal(f.context.rpc.exports.mark().native_generation, 3);
for (const state of [0, 1]) {
  f.write(f.controller.add(0x228), state);
  assert.equal(f.context.rpc.exports.mark().retry, true);
}
f.write(f.controller.add(0x228), 2);
for (const explicitCount of [7, 8]) {
  const raw = 40n * 4294967296n, before = 80n * 4294967296n;
  const origin = explicitCount === 8 ? 60n * 4294967296n : raw;
  const storage = f.alloc(), args = [storage, f.ptr(raw)];
  if (explicitCount === 8) args.push(f.ptr(origin));
  args.push(f.ptr(1), f.ptr(0), source, enemy, f.ptr(0), f.ptr(before));
  f.context.fixtureArgs = args;
  f.context.fixtureFactory = {source, target: enemy, raw, beforeRaw: before, origin};
  vm.runInContext(`{
    const f=fixtureFactory, when=time(), tid=7;
    const candidate={raw:f.raw,beforeRaw:f.beforeRaw,before:80,after:40,source:ptr(0),target:f.target,type:1};
    const key=unownedFormulaKey(f.target,12,1,f.raw)+f.beforeRaw;
    pendingFormulaDamage.set(tid,{...when,unowned:new Map([[key,candidate]]),postFormulaHits:new Map(),hits:new Map(),factories:new Map()});
    globalThis.factoryInvocation={tid};
  }`, f.context);
  f.context.enterDamageFactory.call(f.context.factoryInvocation, args, explicitCount - 6);
  const record = f.context.factoryInvocation.factory;
  assert(record); assert(record.storage.equals(storage));
  assert(record.result.source.equals(source)); assert(record.result.target.equals(enemy));
  assert.equal(record.result.type, 1); assert.equal(record.result.raw, raw);
  assert.equal(record.result.originValue, origin);
  f.context.restoreDamageFactory.call(f.context.factoryInvocation);
}
shield(100, 40, 30);
assert.equal(f.context.rpc.exports.mark().shield_unknown, true);
assert.equal(f.context.rpc.exports.readEvents(mark.sequence, mark.sequence).events.length, 0);
const crossedFrame = {threadId: 2};
apply.onEnter.call(crossedFrame, [target, heal, f.ptr(0)]);
f.clock(61, 2n * 4294967296n);
apply.onLeave.call(crossedFrame);
assert.equal(f.context.rpc.exports.mark().sequence, mark.sequence);
assert(f.context.rpc.exports.mark().unknown_sources.includes('char_147_shining'));
f.context.rpc.exports.stop();
assert.equal(f.context.rpc.exports.mark().stopped, true);
assert.throws(() => fixture({loggerOffset: 0xd8}), /unsupported layout BattleController.m_logger/);
assert.throws(() => fixture({stateMethod: false}), /missing or ambiguous method set_state/);
assert.throws(() => fixture({nullClassIndex: 0}), /class not found Entity/);
assert.throws(() => fixture({unreadableClassIndex: 0}), /Unreadable fixture address 0x20/);
assert.equal(fixture({extraNullRow: true}).messages.at(-1).ready, true);
// Exercise the current shared writer on both architectures, independent of
// the historical callbacks above. An unnamed row cannot stand for Entity.
const android2801 = {native: 0x10, nativeOwner: 0x28, logger: 0xe0, loggerOwner: 0x18, stats: 0x30,
  level: 0x160, state: 0x228, levelId: 0x18, characterData: 0x558, enemyTile: 0x398};
for (const platform of ['native_pc', 'mumu']) {
  const globals = {arkdpsAtomicHitEvidence: true, ...(platform === 'mumu'
    ? {__androidArm64Worker: true, arkdpsAndroidBattleLayout: android2801} : {})};
  const start = options => fixture({platform, globals, researchHpReference: false, enemyHpState: true, ...options});
  assert.equal(start({extraNullRow: true}).messages.at(-1).ready, true);
  assert.throws(() => start({nullClassIndex: 0}), /class not found Entity/);
  assert.throws(() => start({duplicateEntity: true}), /ambiguous class Entity/);
  assert.throws(() => start({unreadableClassIndex: 0}), /Unreadable fixture address 0x20/);
}
const lazy=fixture({lazySkillFields:true,lazySkillMethods:true});
assert.equal(lazy.messages.at(-1).ready,true);
assert(!lazy.basicSkill.add(0x80).readPointer().isNull());
assert(!lazy.basicSkill.add(0x98).readPointer().isNull());
assert(lazy.apiCalls.includes('il2cpp_class_get_fields'));
assert(lazy.apiCalls.includes('il2cpp_class_get_methods'));
assert(lazy.apiCalls.every(name=>!['il2cpp_runtime_class_init','il2cpp_runtime_invoke','il2cpp_class_init'].includes(name)));
assert.throws(()=>fixture({lazySkillFields:true,fieldOwnerMismatch:true}),/field owner mismatch/);
assert.throws(()=>fixture({lazySkillFields:true,fieldCountMismatch:true}),/field metadata count mismatch/);
assert.throws(()=>fixture({lazySkillFields:true,fieldIteratorMismatch:true}),/field metadata iterator mismatch/);
assert.throws(()=>fixture({lazySkillFields:true,fieldApiLeavesTableNull:true}),/field metadata table missing/);
assert.throws(()=>fixture({lazySkillFields:true,fieldApiStalls:true}),/field metadata count mismatch/);
assert.throws(()=>fixture({lazySkillFields:true,loggerOffset:0xd8}),/unsupported layout BattleController.m_logger/);
assert.throws(()=>fixture({lazySkillMethods:true,methodCountMismatch:true}),/method metadata count mismatch/);
assert.throws(()=>fixture({lazySkillMethods:true,methodIteratorMismatch:true}),/method metadata iterator mismatch/);
assert.throws(()=>fixture({lazySkillMethods:true,methodApiLeavesTableNull:true}),/method metadata table missing/);
assert.throws(()=>fixture({lazySkillMethods:true,methodApiStalls:true}),/method metadata count mismatch/);
assert.throws(()=>fixture({lazySkillMethods:true,methodOwnerMismatch:true}),/missing or ambiguous method set_state/);
console.log(JSON.stringify({events: 7, shield_amounts: [40, 25], direct_healing: 80,
  damage: 40, queue_ack: true, identity_rollback: true, windows_sret: [7, 8]}));
}
