'use strict';
// Synthetic contract/consumer fixture, not a native reachability oracle.
// Its authored amounts and Assign-copy order are retained as audit evidence;
// derived wrappers do not establish a complete native positive-total chain.
// Extend only owned stand-in metadata before the unmodified production init.
// The optional leaf capability selects only the mechanical owned-segment
// layout; no total readiness, receipt or consumer decision is synthesized.
const fs=require('node:fs'),vm=require('node:vm'),Module=require('node:module'),path=require('node:path');
const assert=require('node:assert/strict');
const fixed=value=>BigInt(Math.round(value*4294967296));
// Total-shield was a research-only profile. Read the very same archived
// source for its specification and for its hooks, including frozen trials.
const runtime=process.env.ARKDPS_PROBE_FIXTURE_ROOT?
 fs.readFileSync(path.join(process.env.ARKDPS_PROBE_FIXTURE_ROOT,'event_probe_runtime.js'),'utf8'):
 require('./legacy_probe_inputs').archivedProbe('event_probe_runtime.js');
const start=runtime.indexOf('const ATOMIC_SHIELD_TOTAL_SPECS=');
assert(start>=0,'Production total specification exists');
const begin=start+'const ATOMIC_SHIELD_TOTAL_SPECS='.length,end=runtime.indexOf('\n];',begin)+2;
assert(end>begin,'Production total specification closes');
const SPECS=vm.runInNewContext('('+runtime.slice(begin,end)+')');
const GATES=Object.fromEntries(['BUFF','BLOCK'].map(key=>[key,vm.runInNewContext('('+runtime.match(
 new RegExp('const ATOMIC_SHIELD_TOTAL_'+key+'_GATES=(\\{[^;]+\\});'))[1]+')')]));
const NEGATIVE_MODES=['entry_carry','drop_close','missing_tail','unknown_mode','nonresource','unowned_execute',
 'hotfix','unit_override','animator_override','lua_setter','zero_lua','ctor_reset','assign_reset','zero_reset',
 'recalc_reset','zero_recalc','copy_extra_mismatch','assign_copy_mismatch','parent_copy_mismatch','negative_total',
 'overflow_total','arg_same_float','unknown_action','source_uid','clock','scope','cancel',
 'ordinary_flags','apply_override','allowed_override','condition_override','action_hotfix'];
const baseFile=path.resolve(__dirname,'native_pc_frida_probe_fixture.js');
let baseSource=fs.readFileSync(baseFile,'utf8');
function insert(before,after){assert.equal(baseSource.split(before).length,2,'Fixture metadata insertion point: '+before);baseSource=baseSource.replace(before,after);}
insert('      hooks.set(address.toString(), callback);',
 '      callback.totalFixtureAddress=address;\n      hooks.set(address.toString(), callback);');
const seed=`
  // Extra stock metadata belongs only to this new fixture. It is installed
  // before production enumerates classes and chooses real method addresses.
  const totalSpecs=${JSON.stringify(SPECS)},totalClasses={},totalDeclaring=new Map();
  const totalNamed=new Map();
  for(const k of classes){
    const n=k.add(0x10).readPointer().readCString(),ns=k.add(0x18).readPointer().readCString();
    totalNamed.set([ns,n].filter(Boolean).join('.'),k);
  }
  function totalClass(full,key=null){
    let k=key&&({Entity:entity,Unit:unitClass,Buff:buffClass,BlockDamage:blockDamage,Modifier:modifierClass})[key];
    if(!k&&key==='BuffContainer')k=classes.find(k=>k.add(0x10).readPointer().readCString()==='BuffContainer');
    if(!k)k=totalNamed.get(full);
    if(!k){
      const parts=full.split('.'),name=parts.pop(),namespace=parts.join('.');
      k=klass(name,namespace,{});totalNamed.set(full,k);
    }
    if(key)totalClasses[key]=k;
    return k;
  }
  for(const spec of totalSpecs)totalClass(spec.full,spec.key);
  totalClass('Torappu.Battle.Action.ActionNode','ActionNode');
  totalClasses.BlockDamage=blockDamage;totalClasses.Modifier=modifierClass;totalClasses.Buff=buffClass;
  // Existing nested BuffContainer/BlockDamage use empty namespace and their
  // real declaring class. All other named classes already have exact qnames.
  totalDeclaring.set(totalClasses.BuffContainer.toString(),buffClass);
  const nodes=totalClass('Torappu.Battle.Action.Nodes');
  write(nodes.add(0x10),text('Nodes'));write(nodes.add(0x18),text('Torappu.Battle.Action'));
  totalDeclaring.set(blockDamage.toString(),nodes);
  totalDeclaring.set(totalClasses.SpController.toString(),entity);
  write(totalClasses.SpController.add(0x10),text('SpController'));write(totalClasses.SpController.add(0x18),text(''));
  const factory=totalClass('Torappu.Battle.GameMode.GameModeFactory');
  totalDeclaring.set(totalClasses.DefaultGameMode.toString(),factory);
  write(totalClasses.DefaultGameMode.add(0x10),text('DefaultGameMode'));write(totalClasses.DefaultGameMode.add(0x18),text(''));
  const totalStaticFields=new Set();
  function totalField(k,name,offset,statik=true){
    const meta=fieldTables.get(k.toString());let field=null;
    for(let i=0;i<meta.count;i++)if(meta.table.add(i*32).readPointer().readCString()===name)field=meta.table.add(i*32);
    if(!field){field=meta.table.add(meta.count++*32);write(field,text(name));write(field.add(16),k);write(field.add(24),offset);}
    if(statik)totalStaticFields.add(field.toString());
    write(k.add(0x124),meta.count);return field;
  }
  totalField(modifierClass,'extraData',0x60,false);
  // Pinned source getter metadata is an independent attribution input. The
  // static blob below supplies its actual nil value, never a ready override.
  if(globals.arkdpsAtomicShieldTotal===true)totalField(modifierClass,'__Hotfix0_get_source',0xe8);
  for(const [name,offset]of Object.entries(${JSON.stringify(GATES.BUFF)}))totalField(buffClass,name,offset);
  for(const spec of totalSpecs){for(const [name,offset]of Object.entries(spec.hotfix))totalField(totalClasses[spec.key],name,offset);
   for(const [key,fields]of Object.entries(spec.guards??{}))for(const [name,offset]of Object.entries(fields))totalField(totalClasses[key],name,offset);}
  for(const [name,offset]of Object.entries(${JSON.stringify(GATES.BLOCK)}))totalField(blockDamage,name,offset);
  for(const k of new Set(Object.values(totalClasses))){
    write(k.add(0x58),ptr(0));const blob=alloc();write(k.add(0xb8),blob);
    for(let offset=0;offset<0x1000;offset+=8)write(blob.add(offset),ptr(0));
  }
  write(unitClass.add(0x58),entity);write(entity.add(0x58),bObject);write(bObject.add(0x58),ptr(0));
  write(character.add(0x58),unitClass);write(enemyClass.add(0x58),unitClass);
  write(blockDamage.add(0x58),totalClasses.ActionNode);
  function totalMethod(k,name,argc,rva){
    const meta=methodTables.get(k.toString());let row=meta.records.find(m=>m.add(0x18).readPointer().readCString()===name&&methods.get(m.toString())===argc);
    if(!row){row=alloc();meta.records.push(row);write(row.add(0x18),text(name));write(row.add(0x20),k);methods.set(row.toString(),argc);}
    const code=ptr(0x1000+rva);write(row,code);callbacks.set(name+'@'+k,code);
    meta.records.forEach((m,i)=>write(meta.table.add(i*8),m));write(k.add(0x120),meta.records.length);
    return row;
  }
  for(const spec of totalSpecs){const k=totalClasses[spec.key];totalMethod(k,spec.method,spec.argc,spec.rva);
    if(spec.slot!==undefined){write(k.add(0x140+spec.slot*16),ptr(0x1000+spec.rva));write(k.add(0x148+spec.slot*16),ptr(0));}}
  // Shared callbacks get these addresses during their original init, so the
  // total watcher and existing shield bridge observe the very same method.
  totalMethod(entity,'ApplyModifier',2,0x733590);totalMethod(entity,'OnAfterOutputDamage',1,0x739f10);
  totalMethod(buffClass,'OnTakeDamage',1,0x6c7170);
  totalMethod(blockDamage,'Execute',3,0x116dba0);totalMethod(blockDamage,'_AssignDynamicVar',4,0x116e4f0);
  totalMethod(entity,'DoApplyModifier',2,0x7353d0);
  totalMethod(blockDamage,'get_allowedSource',0,0x116e760);totalMethod(totalClasses.ActionNode,'get_executeCondition',0,0x1095430);
  for(const k of [unitClass,enemyClass,character]){
    write(k.add(0x900),ptr(0x1000+0x7353d0));write(k.add(0x908),ptr(0));
    write(k.add(0x970),ptr(0x1000+0xb47250));write(k.add(0x978),ptr(0));
    write(k.add(0xb60),ptr(0x1000+0xb4c9e0));write(k.add(0xb68),ptr(0));
  }
  write(blockDamage.add(0x1a0),ptr(0x1000+0x116dba0));write(blockDamage.add(0x1a8),ptr(0));
  write(blockDamage.add(0x180),ptr(0x1000+0x116e760));write(blockDamage.add(0x190),ptr(0x1000+0x1095430));
  const totalArrayClass=klass('ActionNode[]','Torappu.Battle.Action',{});
  write(totalArrayClass.add(0x58),ptr(0));
`;
insert('  const domain = alloc(), assemblyArray = alloc(), assembly = alloc(), image = alloc();',seed+'\n  const domain = alloc(), assemblyArray = alloc(), assembly = alloc(), image = alloc();');
insert('  const module = {name: platform',`
  const oldTotalDeclaring=exports.il2cpp_class_get_declaring_type,oldTotalFlags=exports.il2cpp_field_get_flags;
  exports.il2cpp_class_get_declaring_type=k=>totalDeclaring.get(k.toString())||oldTotalDeclaring?.(k)||ptr(0);
  exports.il2cpp_field_get_flags=f=>totalStaticFields.has(f.toString())?0x10:oldTotalFlags?.(f)??1;
  exports.il2cpp_array_class_get=(k,rank)=>k.equals(totalClasses.ActionNode)&&rank===1?totalArrayClass:ptr(0);
  const module = {name: platform`);
insert('  return {context, messages, requests, write, text, managedString, alloc, ptr, clock, callback, unit, modifier,',
 '  return {totalClasses,totalArrayClass,totalSpecs,context, messages, requests, write, text, managedString, alloc, ptr, clock, callback, unit, modifier,');
const base=new Module(baseFile,module);base.filename=baseFile;base.paths=module.paths;base._compile(baseSource,baseFile);
const worldFile=path.resolve(__dirname,'native_pc_autochess_context_fixture.js'),worldModule=new Module(worldFile,module);
worldModule.filename=worldFile;worldModule.paths=module.paths;
const normalRequire=worldModule.require.bind(worldModule);
worldModule.require=name=>name==='./native_pc_frida_probe_fixture.js'?base.exports:normalRequire(name);
worldModule._compile(fs.readFileSync(worldFile,'utf8'),worldFile);

function setup({platform='native_pc',main=true,newFlag=true}={}){
 const leafCapability=Object.hasOwn(arguments[0]??{},'projectionLeafByteArrayCapability')?arguments[0].projectionLeafByteArrayCapability:1;
 const f=worldModule.exports.world({platform,fixtureOptions:{settlement:true,enemyHpState:true,
  researchHpReference:false,shieldExecute:true,
  globals:{__nativeCaptureCapabilities:()=>{if(leafCapability==='throws')throw Error('Leaf capability unavailable');
    return leafCapability==='missing'?{}:{projection_leaf_byte_array_version:leafCapability};},
    arkdpsAtomicLedgerWire:true,arkdpsAtomicHpMain:main,arkdpsAtomicNominalResult:true,
    arkdpsAtomicDiagnostics:(arguments[0]?.diagnostics??true)===true,arkdpsAtomicShieldTotal:newFlag}}});
 if(newFlag){
  // These legacy counterfactual inputs still use the intended live source and
  // target. Initialize their actual weak-reference headers instead of relying
  // on the old raw-pointer-only attribution bug. No amount, call order or
  // authority result is supplied; the invalid native schedules stay invalid.
  const unit=f.unit,modifier=f.modifier;
  f.unit=(...args)=>{const p=unit(...args);f.write(p.add(0x10),f.ptr(1));return p;};
  f.modifier=(source,target,...args)=>{
   const p=modifier(source,target,...args);
   f.write(p.add(8),source.isNull()?0:source.add(0x18).readU32());
   f.write(p.add(0x18),target.isNull()?0:target.add(0x18).readU32());
   return p;
  };
 }
 f.write(f.roleData[0].add(0x50),f.text('char_1040_blaze2'));
 f.write(f.roleData[2].add(0x50),f.text('char_4082_qiubai'));
 f.write(f.roleData[2].add(0x6c),301);
 f.clock(30,fixed(1));f.mark();
 const source=f.unit('char_4082_qiubai',10);
 f.write(source.add(0x538).readPointer().add(0x6c),301);
 const target=f.unit('enemy_shield_total_fixture',501);f.write(target,f.enemyClass);
 f.write(target.add(0x25),1);f.write(target.add(0x26),0);f.write(target.add(0x40),fixed(100));
 const sp=f.alloc(),container=f.alloc(),animator=f.alloc(),mode=f.alloc();
 f.write(sp,f.totalClasses.SpController);f.write(container,f.totalClasses.BuffContainer);
 f.write(animator,f.totalClasses.EmptyAnimator);f.write(mode,f.totalClasses.DefaultGameMode);
 f.write(target.add(0xf8),sp);f.write(target.add(0x168),container);f.write(target.add(0x1a0),animator);
 f.write(container.add(0x10),target);f.write(sp.add(0x18),target);f.write(animator.add(0x10),target);
 f.installSyntheticMitigation();
 // The production setup chooses and installs this plan. The explicit retry
 // only supports intermediate producer development where init had not yet
 // searched the additional metadata; it still executes the actual resolver.
 if(main&&newFlag&&platform==='native_pc'){
  f.context.totalFixtureClasses=f.totalClasses;
  vm.runInContext(`if(!atomicShieldTotalReady){
   const plan=resolveAtomicShieldTotalMethods(totalFixtureClasses);
   if(typeof installAtomicShieldTotalHooks==='function')installAtomicShieldTotalHooks(plan);
  }`,f.context);
 }
 return {f,source,target,sp,container,animator,mode};
}

function ownedDriver(h){
 const {f,source,target}=h,c=f.context;
 let leafByteArray=false;
 try{leafByteArray=c.__nativeCaptureCapabilities?.()?.projection_leaf_byte_array_version===1;}catch(_){}
 const classes=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
 Object.assign(classes,Object.fromEntries(Object.entries(f.totalClasses).map(([key,klass])=>[key,klass.toString()])),
  {Character:f.character.toString(),Enemy:f.enemyClass.toString(),BObject:f.bObject.toString(),BattleController:f.controllerClass.toString()});
 const metadata={clock:vm.runInContext('clock',c),string_class:classes.String,classes,immutable_class_parents:true,
  atomic_shield_copy:true,atomic_nominal_result:vm.runInContext('atomicNominalResult',c),
  atomic_shield_total:vm.runInContext('atomicShieldTotalMethods',c),
  character_data_offset:0x538,enemy_tile_offset:0x360,attack_type_offset:0x18,
  skill_offsets:vm.runInContext('({...skillF})',c),factory_addresses:[]};
 for(const actor of [source,target])f.write(actor.add(0x148).readPointer(),f.ptr(classes.String));
 const held=require('./native_pc_owned_field_fixture.js').ownedFields(f,metadata);
 const failures=[],projectionFailures=[],traceProjectionFailures=[],ownedRead=c.__arkdpsOwnedRead;
 c.__arkdpsOwnedRead=(address,size)=>{try{return ownedRead(address,size);}catch(error){
  failures.push({address:String(address),size,error:String(error)});throw error;}};
 c.totalFixtureClasses=f.totalClasses;
 vm.runInContext(`if(atomicShieldTotal&&typeof probeAdapter.configureAtomicShieldTotal==='function')
  probeAdapter.configureAtomicShieldTotal(atomicShieldTotalMethods);`,c);
 const graph=vm.runInContext(`const totalFixtureScope=nativeCaptureScopeGraph(nativeAutoCache,nativeAutoStage,clock,700);
  nativeCaptureScopes.set(700,totalFixtureScope);totalFixtureScope;`,c);
 const entries=new WeakMap(),buffs=[],complete=[],plans=new Map();let serial=800000;
 function projection(field,args,entryRefs,parentRefs,plan,checkpoint){
  const segments=[],visits=new Map();let attempted=null,size=0;
  const copy=(p,n)=>{attempted=p;size=n;const bytes=held.raw(p,n);segments.push({field_id:field.field_id,
   role:field.role,checkpoint,address:p.toString(),bytes,status:'ok',guard_id:field.guard_id});return bytes;};
  function visit(index,p,depth=0){
   assert(depth<32,'Projection depth');const node=plan.projections[index],seen=(visits.get(index)??0)+1;
   assert(seen<=node.max_visits,'Projection visit bound');visits.set(index,seen);
   const witnesses=[];const own=(p,n)=>{const bytes=copy(p,n);witnesses.push([p,n,bytes]);return bytes;};
   if(node.parent_byte_offset!==undefined&&node.parent_byte_offset>=0){own(p.add(node.parent_byte_offset),1);
    if(held.old.readU8.call(p.add(node.parent_byte_offset))!==node.parent_byte_value)return;}
   for(const offset of node.pointer_offsets){if(p.isNull()){if(node.allow_null)return;throw Error('Missing projection root');}
    own(p.add(offset),8);p=held.old.readPointer.call(p.add(offset));}
   if(p.isNull()){if(node.allow_null)return;throw Error('Missing projection root');}p=p.add(node.offset??0);
   if(node.gate){own(p,8);const klass=held.old.readPointer.call(p).toString();
    const matched=node.gate==='exact'?klass===node.expected_class:node.expected_classes?.includes(klass);
    if(!matched)return;}
   if(node.kind==='utf16'){
    // Mirror native capture_string: own class/length, bound UTF16 units,
    // copy exactly length*2 bytes, then close all three witnesses.
    own(p,8);own(p.add(0x10),4);
    assert.equal(held.old.readPointer.call(p).toString(),node.expected_class,'Projection string class');
    const length=held.old.readS32.call(p.add(0x10));
    assert(Number.isInteger(node.max_units)&&node.max_units>0&&node.max_units<=200,'Projection string cap');
    assert(length>=0&&length<=node.max_units,'Projection string length');
    const text=held.old.readUtf16String.call(p.add(0x14),length),bytes=new ArrayBuffer(length*2),view=new DataView(bytes);
    for(let i=0;i<length;i++)view.setUint16(i*2,text.charCodeAt(i),true);
    segments.push({field_id:field.field_id,role:field.role,checkpoint,address:p.add(0x14).toString(),bytes,status:'ok',guard_id:field.guard_id});
    assert.equal(held.old.readUtf16String.call(p.add(0x14),length),text,'Projection string changed');
   }else if(node.kind==='object'){
    if(node.bytes)own(p,node.bytes);for(let j=0;j<node.child_count;j++)visit(node.child_begin+j,p,depth+1);
   }else if(node.kind==='array'){
    own(p.add(node.count_offset),4);const count=held.old.readU32.call(p.add(node.count_offset));
    assert(count<=node.max_count,'Projection array bound');let items=p;
    if(!node.inline_items){own(p.add(node.items_offset),8);items=held.old.readPointer.call(p.add(node.items_offset));}
    assert(!count||!items.isNull(),'Missing projection array');
    if(leafByteArray&&count>0&&!node.child_count&&node.element_bytes===1&&count<=128){
     const data=items.add(node.data_offset),bytes=copy(data,count);
     assert.deepEqual(held.raw(data,count),bytes,'Projection leaf byte array changed');
    }else for(let i=0;i<count;i++){const slot=items.add(node.data_offset+i*node.element_bytes),bytes=copy(slot,node.element_bytes);
      for(let j=0;j<node.child_count;j++)visit(node.child_begin+j,slot,depth+1);
      assert.deepEqual(held.raw(slot,node.element_bytes),bytes,'Projection array slot changed');}
   }else throw Error('Unsupported projection kind '+node.kind);
   for(const [p,n,bytes]of witnesses)assert.deepEqual(held.raw(p,n),bytes,'Projection guard changed');
  }
  try{let p=field.root==='absolute'?f.ptr(field.absolute_address):(field.root==='parent_ref'?parentRefs:field.root==='entry_ref'?entryRefs:args)[field.root_index];
   assert(p,'Missing projection field root');for(const offset of field.pointer_offsets){copy(p.add(offset),8);p=held.old.readPointer.call(p.add(offset));}
   visit(field.projection_root,p.add(field.offset));
   return {segments,fields:[{field_id:field.field_id,role:field.role,checkpoint,status:'ok'}]};
  }catch(error){(field.name.startsWith('trace.')?traceProjectionFailures:projectionFailures).push({name:field.name,address:attempted?.toString(),size,error:String(error)});
   for(const segment of segments)segment.status='unreadable';return {segments,fields:[{field_id:field.field_id,
   role:field.role,checkpoint,status:'field_unreadable',...(attempted?{attempted_address:attempted.toString(),attempted_size:size}:{})}]};}
 }
 function capture(fields,args,entryRefs,parentRefs,plan,returned,checkpoint=0){
  const values=[...args,returned];
  const expanded=fields.map(field=>{
   if(field.root==='global_slot')return {...field,root:'absolute',absolute_address:
    (plan.globals[field.root_index]?.toString?.()??plan.globals[field.root_index])};
   if(field.root==='return_value')return {...field,root:'arg',root_index:args.length};
   return field;
  });
  const simple=held.captureFields(expanded.filter(field=>field.kind!=='projection_tree'),values,entryRefs,parentRefs,checkpoint);
  for(const field of expanded.filter(field=>field.kind==='projection_tree')){
   const tree=projection(field,values,entryRefs,parentRefs,plan,checkpoint);simple.fields.push(...tree.fields);simple.segments.push(...tree.segments);
  }return simple;
 }
 function edge(hook,label,which,invocation,args,result){
  if(which==='entry'){invocation.nativeCaptureInvocation=String(++serial);entries.set(invocation,args);}
  else args=entries.get(invocation);
  const name=hook.arkdpsName??label;
  let plan=plans.get(name);
  if(!plan){c.totalFixtureName=name;c.totalFixtureAddress=hook.totalFixtureAddress;
   plan=vm.runInContext('nativeCapturePlan(totalFixtureName,totalFixtureAddress,nativeCaptureMetadata)',c);plans.set(name,plan);}
  if(label==='buff'&&which==='entry')buffs.push(args[0]);
  const body=capture(plan.fields.filter(field=>field.phase===which),args,args,[buffs.at(-1)],plan,result);
  const guards=held.captureFields(graph.fields.map((field,i)=>({...field,field_id:50000+i})),[],[],[]);
  const record={version:1,edge:which,checkpoint:0,invocation_id:invocation.nativeCaptureInvocation,thread_id:invocation.threadId,
   fields:[...body.fields,...guards.fields],segments:[...body.segments,...guards.segments],
   facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:700,parent_checkpoints:[]}};
  const checkpoints=plan.fields.filter(field=>field.phase==='checkpoint');
  if(checkpoints.length){
   c.totalFixtureThread=invocation.threadId;
   const parents=vm.runInContext('Array.from(activeApplyScopes.get(totalFixtureThread)||[])',c);
   for(const parent of parents){if(parent===invocation)continue;
    const at=record.facts.parent_checkpoints.length+1,parentArgs=entries.get(parent);
    const copy=capture(checkpoints,args,args,[null,parentArgs[1]],plan,result,at);
    record.fields.push(...copy.fields);record.segments.push(...copy.segments);
    record.facts.parent_checkpoints.push({invocation_id:parent.nativeCaptureInvocation,checkpoint:at});
   }
  }
  held.replay(record,()=>hook[which==='entry'?'onEnter':'onLeave'].call(invocation,which==='entry'?args:result));
  complete.push(c.fixtureSummary.complete);
  assert(c.fixtureSummary.complete,label+' '+which+' '+JSON.stringify({summary:c.fixtureSummary,reads:failures.slice(-4)}));
  if(label==='buff'&&which==='leave')buffs.pop();
 }
 return {edge,finish(){const late=held.late();held.restore();return {complete,late_live_reads:late,
  owned_read_failures:failures,projection_failures:projectionFailures,
  ...(traceProjectionFailures.length?{trace_projection_failures:traceProjectionFailures}:{})};}};
}

function run(mode='mixed',options={}){
 assert(['mixed','pure','multilayer','zero_block','zero_lethal','nested_fresh','nested_inherit',...NEGATIVE_MODES].includes(mode),'Known fixture schedule '+mode);
 const h=setup(options),{f,source,target}=h,trace=[];
 const owned=options.owned?ownedDriver(h):null;
 const large=mode==='arg_same_float';
 const nominal=large?10000000:mode==='multilayer'?100:40;
 const amounts=large?[4194304]:mode==='pure'?[40]:mode==='multilayer'?[10,20]:mode==='zero_block'?[0]:['zero_lethal','zero_reset','zero_lua','zero_recalc'].includes(mode)?[]:[10];
 const damage=mode==='zero_lethal'||large?30:nominal-amounts.reduce((a,b)=>a+b,0),originalHp=mode==='zero_lethal'?30:100;
 f.write(target.add(0x40),fixed(originalHp));
 function call(hook,label,args,body=()=>{},result=f.ptr(0)){
  const invocation={threadId:1};trace.push({event:'entry',label,args:args.map(x=>x.toString())});
  if(owned)owned.edge(hook,label,'entry',invocation,args);else hook.onEnter.call(invocation,args);
  body(invocation);
  if(!(mode==='drop_close'&&label==='execute')){
   if(owned)owned.edge(hook,label,'leave',invocation,args,result);else hook.onLeave.call(invocation,result);
  }
  trace.push({event:'leave',label,result:result.toString()});return invocation;
 }
 function stock(role,args,body=()=>{},result=f.ptr(0)){
  const spec=SPECS.find(spec=>spec.role===role&&(role!=='animator'||spec.key==='EmptyAnimator'));
  let hook;
  try{hook=f.hookAt(f.ptr(0x1000+spec.rva));}
  catch(error){
   if(options.newFlag!==false&&options.main!==false&&(options.platform??'native_pc')==='native_pc')throw error;
   trace.push({event:'unobserved_native_entry',label:role,args:args.map(x=>x.toString())});body({threadId:1});
   trace.push({event:'unobserved_native_leave',label:role,result:result.toString()});return;
  }
  return call(hook,role,args,body,result);
 }
 const skill=f.alloc(),skillData=f.alloc();
 f.write(skill,f.basicSkill);f.write(skillData,f.skillData);f.write(source.add(0x3c8),skill);
 f.write(skill.add(0xa8),source);f.write(skill.add(0xb0),skillData);
 f.write(skillData.add(0x50),f.text('shield-total-skill'));f.write(skillData.add(0x18),f.text('skill_total'));
 f.write(skillData.add(0x10),f.text('Total shield'));
 call(f.callback('OnSkillStart',f.character),'skill_start',[source]);
 const plan=f.context.syntheticMitigationPlan;
 const formula=()=>{
  const attack=f.alloc();f.write(attack.add(plan.damageType),1);
  call(f.hookAt(plan.outer),'formula',[target,source,f.ptr(1),f.ptr(0),attack],()=>
   call(f.hookAt(plan.final),'before',[attack],()=>{},f.ptr(fixed(nominal*2))),f.ptr(fixed(nominal)));
 };
 const apply=f.callback('ApplyModifier',f.entity),hp=f.callback('SetHpInternal',f.entity);
 const buffHook=f.callback('OnTakeDamage',f.buffClass),execute=f.callback('Execute',f.blockDamage),assign=f.callback('_AssignDynamicVar',f.blockDamage);
 const roots=[];
 const zeroFlags=mod=>{for(const offset of [0x38,0x3c,0x40,0x44])f.write(mod.add(offset),0);};
 function nestedChild(parentExtra){
  const actor=f.unit('char_1040_blaze2',11),victim=f.unit('enemy_total_child',502),mod=f.modifier(actor,victim,8,0,1);
  f.write(actor.add(0x538).readPointer().add(0x6c),101);f.write(victim,f.enemyClass);
  f.write(victim.add(0x25),1);f.write(victim.add(0x26),0);f.write(victim.add(0x40),fixed(50));
  const strings=[...f.ownedClasses.values()].find(row=>row.name==='String').klass;
  f.write(actor.add(0x148).readPointer(),strings);f.write(victim.add(0x148).readPointer(),strings);zeroFlags(mod);
  const sp=f.alloc(),container=f.alloc(),animator=f.alloc();f.write(sp,f.totalClasses.SpController);
  f.write(container,f.totalClasses.BuffContainer);f.write(animator,f.totalClasses.EmptyAnimator);
  f.write(victim.add(0xf8),sp);f.write(victim.add(0x168),container);f.write(victim.add(0x1a0),animator);
  f.write(container.add(0x10),victim);f.write(sp.add(0x18),victim);f.write(animator.add(0x10),victim);
  f.write(mod.add(0x50),parentExtra);
  const attack=f.alloc();f.write(attack.add(plan.damageType),1);
  call(f.hookAt(plan.outer),'formula',[victim,actor,f.ptr(1),f.ptr(0),attack],()=>
   call(f.hookAt(plan.final),'before',[attack],()=>{},f.ptr(fixed(16))),f.ptr(fixed(8)));
  call(apply,'child_apply',[victim,mod,f.ptr(0)],()=>{
   stock('cancel',[mod],()=>{},f.ptr(0x123400));stock('mode_pre',[h.mode,victim,mod],()=>{},f.ptr(0x123401));
   stock('unit',[victim,mod,f.ptr(0)],()=>{
    stock('entity',[victim,mod,f.ptr(0)],()=>{
     stock('sp',[sp,mod]);stock('container_getter',[victim],()=>{},container);
     stock('buff_container',[container,mod]);stock('mode_finalize',[h.mode,victim,mod]);
    });stock('cancel',[mod],()=>{},f.ptr(0x123400));stock('getter',[victim],()=>{},animator);stock('animator',[animator,mod]);
   });call(hp,'child_hp',[victim],()=>{f.write(victim.add(0x40),fixed(42));f.write(mod.add(0x48),fixed(-8));});
  });roots.push({modifier:mod.toString(),entry_bits:String(parentExtra),return_bits:mod.add(0x50).readS64().toString(),
   actual_assignment_bits:[],child:true});
 }
 for(let rootIndex=0;rootIndex<(options.rootCount??1);rootIndex++){
  formula();
  const modifier=f.modifier(source,target,nominal,0,1);f.write(modifier.add(0x50),mode==='entry_carry'?fixed(5):0n);
  zeroFlags(modifier);
  if(mode==='ordinary_flags')f.write(modifier.add(0x38),1);
  if(mode==='apply_override')f.write(f.enemyClass.add(0x900),f.ptr(0xdead000));
  if(mode==='allowed_override')f.write(f.blockDamage.add(0x180),f.ptr(0xdead000));
  if(mode==='condition_override')f.write(f.blockDamage.add(0x190),f.ptr(0xdead000));
  if(mode==='action_hotfix')f.write(f.totalClasses.ActionNode.add(0xb8).readPointer(),f.ptr(0x1234));
  let remaining=nominal,total=0n;
  const setModifier=(p,value,extra=total,cancel=0)=>{
   f.write(p,source);f.write(p.add(0x10),target);f.write(p.add(0x30),fixed(value));f.write(p.add(0x48),0n);
   if(options.newFlag!==false){f.write(p.add(8),10);f.write(p.add(0x18),501);}
   f.write(p.add(0x50),extra);f.write(p.add(0x60),0);f.write(p.add(0x68),1);f.write(p.add(0x70),cancel);
  };
  call(apply,'apply',[target,modifier,f.ptr(0)],()=>{
   // Real Apply prelude checks cancellation before the direct Unit tail;
   // x64 bool returns own AL only, so the unused upper bits stay arbitrary.
   stock('cancel',[modifier],()=>{},f.ptr(0x123400));
   if(['ctor_reset','assign_reset','zero_reset','zero_lua','lua_setter'].includes(mode)){
    const role=['zero_lua','lua_setter'].includes(mode)?'lua':mode==='assign_reset'?'assign_modifier':'constructor';
    stock(role,role==='lua'?[f.ptr(1234)]:[modifier,...Array.from({length:7},()=>f.ptr(0))],()=>f.write(modifier.add(0x50),0n));
   }
   if(mode==='unit_override')f.write(f.enemyClass.add(0x970),f.ptr(0xdead000));
   stock('mode_pre',[h.mode,target,modifier],()=>{
    if(mode==='hotfix')f.write(f.totalClasses.DefaultGameMode.add(0xb8).readPointer().add(0x300),f.ptr(0x1234));
   },f.ptr(0x123401));
   stock('unit',[target,modifier,f.ptr(0)],()=>{
    stock('entity',[target,modifier,f.ptr(0)],()=>{
     stock('sp',[h.sp,modifier]);
     stock('container_getter',[target],()=>{},h.container);
     stock('buff_container',[h.container,modifier],()=>{
      if(mode==='zero_recalc'){
       const snapshot=f.alloc(),reset=f.alloc();setModifier(snapshot.add(0x20),remaining,0n);f.write(reset,f.totalClasses.RecalculateDamage);
       stock('reset_action',[reset,f.ptr(0),f.ptr(1),snapshot],()=>f.write(snapshot.add(0x70),0n));
      }
      for(let i=0;i<amounts.length;i++){
       const absorbed=amounts[i],buff=f.alloc(),bb=f.alloc(),array=f.alloc(),node=f.alloc(),snapshot=f.alloc();
       f.write(buff,f.buffClass);f.write(buff.add(0x18),source);f.write(buff.add(0xb8),bb);
       f.write(buff.add(0x208),f.text('total_shield_'+i));f.write(buff.add(0x218),700+i);f.write(buff.add(0x27c),1);
       const resource=large?10000000:50;
       f.write(bb.add(0x18),1);f.write(bb.add(0x10),array);f.write(array.add(0x20),f.text('dynamic'));f.write(array.add(0x28),resource);
       f.write(node,f.blockDamage);f.write(node.add(0x18),mode==='unknown_mode'?2:mode==='nonresource'?0:1);f.write(node.add(0x19),0);f.write(node.add(0x1a),0);
       f.write(snapshot.add(0x10),buff);setModifier(snapshot.add(0x20),remaining,total);
       const actions=f.alloc();f.write(actions,f.totalArrayClass);f.write(actions.add(0x18),1);f.write(actions.add(0x20),node);
       if(mode==='unknown_action')f.write(actions.add(0x20),f.unit('enemy_unapproved_node',999));
       if(mode==='unowned_execute')call(execute,'unowned_execute',[node,bb,f.ptr(1),snapshot]);
       call(buffHook,'buff',[buff,modifier],()=>{
        stock('action_util',[actions,f.ptr(1),bb,snapshot],()=>{
         const work=()=>call(execute,'execute',[node,bb,f.ptr(1),snapshot],()=>{
          const copy=f.modifier(source,target,remaining,0,1);f.write(copy.add(0x50),total+fixed(absorbed)+(mode==='assign_copy_mismatch'?1n:0n));
          call(assign,'assign',[node,bb,copy,f.ptr(fixed(resource)),f.ptr(fixed(absorbed))],()=>f.write(array.add(0x28),resource-absorbed));
          total+=fixed(absorbed);remaining-=absorbed;
          const extra=total+(['copy_extra_mismatch','arg_same_float'].includes(mode)?1n:0n);
          setModifier(snapshot.add(0x20),remaining,extra,remaining===0?4:0);
         },f.ptr(1));
         let dispatch;try{dispatch=f.hookAt(f.ptr(0x1000+0x4bc60));}catch{}
         if(dispatch)call(dispatch,'dispatch',[f.ptr(6),node,bb,f.ptr(1),snapshot],work,f.ptr(1));else work();
        },f.ptr(1));
        if(mode==='recalc_reset'){
         const reset=f.alloc();f.write(reset,f.totalClasses.RecalculateDamage);
         stock('reset_action',[reset,bb,f.ptr(1),snapshot],()=>f.write(snapshot.add(0x70),0n));
        }
        setModifier(modifier,remaining,total+(['parent_copy_mismatch','arg_same_float'].includes(mode)?1n:0n),remaining===0?4:0);
       });
      }
     });
     if(mode!=='missing_tail')stock('mode_finalize',[h.mode,target,modifier]);
    });
    const cancelled=remaining===0;
    if(mode==='cancel')f.write(modifier.add(0x70),2);
    stock('cancel',[modifier],()=>{},f.ptr(cancelled?0x123401:0x123400));
    if(!cancelled){
     if(mode==='animator_override')f.write(f.totalClasses.EmptyAnimator.add(0x380),f.ptr(0xdead000));
     stock('getter',[target],()=>{},h.animator);stock('animator',[h.animator,modifier]);
    }
   });
   if(mode==='nested_fresh'||mode==='nested_inherit')nestedChild(mode==='nested_inherit'?total:0n);
   if(damage>0)call(hp,'hp',[target],()=>{
    const before=Number(target.add(0x40).readS64().toString())/4294967296;
    f.write(target.add(0x40),fixed(before-damage));f.write(modifier.add(0x48),fixed(-damage));
    if(mode==='zero_lethal'){
     f.write(target.add(0x158),2);call(f.callback('OnFinish',f.enemyClass),'finish',[target,f.ptr(2)]);
    }
   });
   if(mode==='negative_total')f.write(modifier.add(0x50),-1n);
   if(mode==='overflow_total')f.write(modifier.add(0x50),1n<<63n);
   if(mode==='source_uid')f.write(source.add(0x18),90);
   if(mode==='clock')f.clock(31,fixed(1.1));
   if(mode==='scope')f.write(f.center.add(0x3c),2);
   roots.push({modifier:modifier.toString(),entry_bits:'0',return_bits:modifier.add(0x50).readS64().toString(),
    actual_assignment_bits:amounts.map(value=>String(fixed(value)))});
  });
 }
 call(f.callback('OnSkillFinish',f.character),'skill_end',[source]);
 const replay=owned?.finish()??null,mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {mode,platform:options.platform??'native_pc',mark,batch,events:batch.events,replay,trace,roots,
  inputs:{nominal,hp:damage,shield:amounts.reduce((a,b)=>a+b,0),terminal:mode==='zero_lethal'?'finished':'alive',
   fault:NEGATIVE_MODES.includes(mode)?mode:null}};
}
module.exports={run,setup,SPECS,NEGATIVE_MODES};
if(require.main===module)process.stdout.write(JSON.stringify(run(process.argv[2]||'mixed')));
