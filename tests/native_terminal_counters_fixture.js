'use strict';
// Actual Destroy callback and projection plans over self-owned typed objects.
const vm=require('node:vm');
const {world}=require('./native_pc_autochess_context_fixture.js');
const {ownedFields}=require('./native_pc_owned_field_fixture.js');
const json=value=>JSON.parse(JSON.stringify(value));

function run(fault='valid',{main=true,owned=true}={}){
 const f=world({fixtureOptions:{settlement:true,enemyHpState:true,researchHpReference:false,
  globals:{arkdpsAtomicHpMain:main}}});
 f.write(f.level.add(0x18),f.text('owned-stage'));f.clock(30,10n*4294967296n);f.mark();
 const binding=vm.runInContext('nativeBinding()',f.context);
 const logger=f.controller.add(0xe0).readPointer(),stats=logger.add(0x30).readPointer();
 const types=f.klass('List`1','System.Collections.Generic',6),rows=f.klass('ListDict`2','Torappu',1);
 const summaryClass=f.klass('CharAdvancedStats','',12),summary=f.alloc(),container=f.alloc(),pairs=f.alloc(),typed=f.alloc(),array=f.alloc();
 f.write(summary,summaryClass);f.write(container,rows);f.write(typed,types);
 f.write(stats.add(0x30),container);f.write(container.add(0x10),pairs);f.write(container.add(0x18),1);f.write(container.add(0x1c),1);
 f.write(pairs.add(0x18),1n);f.write(pairs.add(0x20),f.text('a'));f.write(pairs.add(0x28),summary);
 f.write(summary.add(0x38),typed);f.write(typed.add(0x10),array);f.write(typed.add(0x18),6);f.write(typed.add(0x1c),1);f.write(array.add(0x18),6n);
 const floats=new Map(),float=(p,value)=>{f.write(p,value);floats.set(p.toString(),value);};
 float(stats.add(0xb8),7);float(stats.add(0xbc),55);float(summary.add(0x20),-62);
 [0,50,5,0,7,0].forEach((value,i)=>float(array.add(0x20+i*4),value));
 const classes=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
 Object.assign(classes,{BattleController:f.controllerClass.toString(),BObject:f.bObject.toString(),Character:f.character.toString(),
  Enemy:f.enemyClass.toString(),Entity:f.entity.toString()});
 const metadata={clock:vm.runInContext('clock',f.context),string_class:classes.String,classes,immutable_class_parents:true,
  skill_offsets:vm.runInContext('({...skillF})',f.context),
  ...(fault==='metadata_missing'?{terminal_counter_setup_rejection:'owned_missing_counter_layout'}:{}),
  ...(main&&fault!=='metadata_missing'?{terminal_counter_types:{stats:stats.readPointer().toString(),logger:logger.readPointer().toString(),
   summary:summaryClass.toString(),rows:rows.toString(),types:types.toString()}}:{})};
 const helper=owned?ownedFields(f,metadata):null;
 if(!owned){f.context.fixtureMetadata=metadata;vm.runInContext('nativeCaptureMetadata=fixtureMetadata',f.context);}
 const plan=vm.runInContext("nativeCapturePlan('BattleController.Destroy',ptr(1),nativeCaptureMetadata)",f.context);
 if(owned){
  f.context.fixtureCounterScope={autochess:false,identity:binding.native_identity,
   roots:['controller','native','logger','stats','level'].map(key=>binding.native_identity[key]).join(':'),addresses:{},scopeGuards:[]};
  f.context.fixtureCounterStage={enabled:false,key:f.context.fixtureCounterScope.roots+':owned-stage',
   stageAddress:f.level.add(0x18),stagePointer:f.level.add(0x18).readPointer()};
 }
 const graph=owned?vm.runInContext('const terminalCounterScope=nativeCaptureScopeGraph(fixtureCounterScope,fixtureCounterStage,clock,700);nativeCaptureScopes.set(700,terminalCounterScope);terminalCounterScope;',f.context):null;
 if(owned){f.context.fixtureCounterBinding=binding;vm.runInContext('nativeCapturePublications.set(701,{mode_epoch:0,binding:fixtureCounterBinding,guards:[]})',f.context);}
 const raw=(p,n)=>{
  const bytes=helper.raw(p,n),view=new DataView(bytes);
  for(const [key,value]of floats){const delta=BigInt(key)-p.value;if(delta>=0n&&delta+4n<=BigInt(n))view.setFloat32(Number(delta),value,true);}
  return bytes;
 };
 function tree(field,root){
  const segments=[];
  const copy=(p,n)=>{const bytes=raw(p,n);segments.push({field_id:field.field_id,role:field.role,checkpoint:0,address:p.toString(),bytes,status:'ok',guard_id:field.guard_id});};
  function visit(index,p){
   const node=plan.projections[index];
   for(const offset of node.pointer_offsets){copy(p.add(offset),8);p=helper.old.readPointer.call(p.add(offset));}
   if(p.isNull()){if(node.allow_null)return;throw Error('missing projection root');}
   if(node.kind==='utf16'){
    copy(p,8);copy(p.add(0x10),4);const n=helper.old.readS32.call(p.add(0x10)),text=helper.old.readUtf16String.call(p.add(0x14),n);
    const b=new ArrayBuffer(n*2),v=new DataView(b);for(let i=0;i<n;i++)v.setUint16(i*2,text.charCodeAt(i),true);
    segments.push({field_id:field.field_id,role:field.role,checkpoint:0,address:p.add(0x14).toString(),bytes:b,status:'ok',guard_id:field.guard_id});return;
   }
   if(node.kind==='array'){
    const count=helper.old.readS32.call(p.add(node.count_offset)),items=helper.old.readPointer.call(p.add(node.items_offset));
    if(count<0||count>node.max_count)throw Error('projection array bound');
    if(count)copy(items.add(node.data_offset),count*node.element_bytes);
    for(let i=0;i<count;i++)for(let j=0;j<node.child_count;j++)visit(node.child_begin+j,items.add(node.data_offset+i*node.element_bytes));return;
   }
   if(node.gate==='exact'&&helper.old.readPointer.call(p).toString()!==node.expected_class)throw Error('projection class');
   copy(p.add(node.offset),node.bytes);
   for(let i=0;i<node.child_count;i++)visit(node.child_begin+i,p);
  }
  try{visit(field.projection_root,root);return {segments,fields:[{field_id:field.field_id,role:field.role,checkpoint:0,status:'ok'}]};}
  catch(e){return {segments:[],fields:[{field_id:field.field_id,role:field.role,checkpoint:0,status:'field_unreadable'}]};}
 }
 const destroy=f.callback('OnDestroy',f.controllerClass),call={threadId:1},args=[f.controller],entryRefs=[...args];
 entryRefs[8]=logger;entryRefs[9]=f.level;entryRefs[10]=f.controller.add(0x10).readPointer();entryRefs[11]=stats;
 f.write(f.controller.add(0x228),3);
 let complete=[],captureInput=[];
 const invoke=edge=>{
  if(!owned)return destroy[edge==='entry'?'onEnter':'onLeave'].call(call,...(edge==='entry'?[args]:[]));
  const fields=plan.fields.filter(field=>field.phase===edge),record={version:1,edge,checkpoint:0,invocation_id:'1',thread_id:1,
   segments:[],fields:[],facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:700,publication_revision:701,parent_checkpoints:[]}};
  for(const field of fields){
   const held=field.kind==='projection_tree'?tree(field,f.controller):helper.captureFields([field],args,entryRefs,[]);
   record.segments.push(...held.segments);record.fields.push(...held.fields);
   if(field.name==='terminal.counter_open'&&fault==='same_count_array'){
    const replacement=f.alloc();f.write(replacement.add(0x18),1n);f.write(replacement.add(0x20),pairs.add(0x20).readPointer());f.write(replacement.add(0x28),summary);f.write(container.add(0x10),replacement);
   }
  }
  if(fault==='missing_counter'&&edge==='leave'){
   const field=record.fields.find(x=>x.role==='terminal.counter_close');if(field)field.status='field_unreadable';
  }
  if(fault==='same_count_array'&&edge==='leave')for(const field of record.fields)
   if(field.role==='terminal.counter_open'||field.role==='terminal.counter_close')field.status='changed_guard';
  const scope=helper.captureFields(graph.fields.map((field,index)=>({...field,field_id:1000+index})),[],[],[]);
  record.fields.push(...scope.fields);record.segments.push(...scope.segments);
  if(edge==='leave')captureInput=record.segments.filter(s=>s.role.startsWith('terminal.counter_'))
   .map(s=>({address:s.address,bytes:Array.from(new Uint8Array(s.bytes))}));
  helper.replay(record,()=>destroy[edge==='entry'?'onEnter':'onLeave'].call(call,...(edge==='entry'?[args]:[])));
  complete.push(f.context.fixtureSummary.complete);
 };
 invoke('entry');
 const singleton=vm.runInContext('nativeControllerClass.add(0x58).readPointer().add(0xb8).readPointer()',f.context);
 if(fault==='null_singleton')f.write(singleton,f.ptr(0));
 if(fault==='replacement_singleton')f.write(singleton,f.alloc());
 if(fault==='cleared_logger')f.write(f.controller.add(0xe0),f.ptr(0));
 if(fault==='replaced_stats')f.write(logger.add(0x30),f.alloc());
 if(fault==='negative_typed')float(array.add(0x24),-1);
 if(fault==='unknown_counter')f.write(pairs.add(0x20),f.text('unknown-counter'));
 if(fault==='empty_rows'){f.write(container.add(0x18),0);f.write(container.add(0x10),f.ptr(0));}
 invoke('leave');
 const boundary=json(vm.runInContext('terminalBoundary',f.context)),late=helper?.late()??0;
 helper?.restore();
 return {fault,main,boundary,complete,late_live_reads:late,plan:json(plan),quality:json(vm.runInContext('terminalCounterQuality()',f.context)),capture_input:captureInput,
  addresses:{controller:f.controller.toString(),stats:stats.toString(),container:container.toString(),pairs:pairs.toString()}};
}
module.exports={run};
if(require.main===module)process.stdout.write(JSON.stringify(Object.fromEntries([
 'valid','null_singleton','replacement_singleton','cleared_logger','replaced_stats','negative_typed','missing_counter','same_count_array','metadata_missing','empty_rows'
].map(mode=>[mode,run(mode)]).concat([['v7',run('valid',{main:false})]]))));
