'use strict';
// Real producer callbacks over independently derived native schedules. The
// generic metadata/owned recorder is reused; no legacy Block body is invoked.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),vm=require('node:vm');
const assert=require('node:assert/strict'),math=require('./shield_native_branch_oracle');
const traceFile=path.resolve(__dirname,'event_probe_shield_total_trace_fixture.js');
// Multi-line fixture anchors must also match a Windows CRLF checkout.
let machinery=fs.readFileSync(traceFile,'utf8').replace(/\r\n/g,'\n');
const old="const oracle=require('./fixtures/atomic/shield-total-trace-native-metadata.json');";
assert.equal(machinery.split(old).length,2);
machinery=machinery.replace(old,"const oracle=require('./fixtures/atomic/shield-native-chain-metadata.json');");
// Names of real generic classes contain a backtick. Move only the immutable
// metadata payload through base64 so nested source-template parsing preserves
// those names exactly instead of treating them as template delimiters.
machinery=machinery.replace('const traceOracle=${JSON.stringify(oracle.classes)};',"const traceOracle=JSON.parse(Buffer.from('${Buffer.from(JSON.stringify(oracle.classes)).toString('base64')}','base64').toString('utf8'));");
machinery=machinery.replace('  const traceOracle=JSON.parse','  const totalGenericDefinitions=new Map();\n  const traceOracle=JSON.parse');
const sourceLoad="let source=fs.readFileSync(filename,'utf8');";
assert.equal(machinery.split(sourceLoad).length,2);
machinery=machinery.replace(sourceLoad,sourceLoad+"\nsource=source.replace('return {totalClasses,totalArrayClass,totalSpecs,context','return {totalGenericDefinitions,totalClasses,totalArrayClass,totalSpecs,context');");
const definitionLookup='const k=totalClasses[row.key];\n   const old=classes.indexOf(k);';
assert.equal(machinery.split(definitionLookup).length,2,'Unique fixture class definition lookup');
machinery=machinery.replace(definitionLookup,'const k=totalGenericDefinitions.get(row.key)??totalClasses[row.key];\n   const old=classes.indexOf(k);');
const fieldLine="   for(const field of row.fields)totalField(k,field.name,Number(field.offset),field.name.includes('__Hotfix'));";
assert.equal(machinery.split(fieldLine).length,2);
machinery=machinery.replace(fieldLine,`
   for(const field of row.fields){
    const nativeField=totalField(k,field.name,Number(field.offset),field.name.includes('__Hotfix'));
    if(field.closed_fixture_class_key&&totalClasses[field.closed_fixture_class_key]){
     const target=totalClasses[field.closed_fixture_class_key];
     const nativeType=type(target.add(0x10).readPointer().readCString(),target.add(0x18).readPointer().readCString(),{klassPointer:target});
     skillCastFieldTypes.set(nativeField.toString(),nativeType);write(nativeField.add(8),nativeType);
    }
   }
`);
const methodLine="   for(const method of row.methods){if(globals.traceMissingObserver&&row.key==='Entity'&&method.name==='OnBlockDamage')continue;totalMethod(k,method.name,method.argc,method.rva);}";
assert.equal(machinery.split(methodLine).length,2);
machinery=machinery.replace(methodLine,`
   for(const method of row.methods){
    if(globals.traceMissingObserver&&row.key==='Entity'&&method.name==='OnBlockDamage')continue;
    if(row.key==='Modifier'&&method.name==='SetSharedFlag'){
     // The two real overloads both have argc1. Preserve their distinct native
     // MethodInfo rows/RVAs; the old generic name+argc helper merged them.
     const meta=methodTables.get(k.toString()),code=ptr(0x1000+method.rva);
     const found=meta.records.find(m=>m.add(0x18).readPointer().readCString()===method.name&&methods.get(m.toString())===method.argc&&m.readPointer().equals(code));
     if(!found){const m=alloc();meta.records.push(m);write(m,code);write(m.add(0x18),text(method.name));write(m.add(0x20),k);methods.set(m.toString(),method.argc);
      meta.records.forEach((m,i)=>write(meta.table.add(i*8),m));write(k.add(0x120),meta.records.length);}
    }else{
     const nativeMethod=totalMethod(k,method.name,method.argc,method.rva);
     if(['DoubleBufferedList','ForwardEnumerator','BackwardEnumerator','StateDictionary','IntEqualityBase','IntEqualityComparer'].includes(row.key))write(k.add(0x98),methodTables.get(k.toString()).table);
     if(['DoubleBufferedList','ForwardEnumerator','BackwardEnumerator','StateDictionary','IntEqualityBase','IntEqualityComparer'].includes(row.key)&&method.slot!==65535){write(k.add(0x140+method.slot*16),ptr(0x1000+method.rva));write(k.add(0x148+method.slot*16),nativeMethod);}
    }
   }
`);
const metadataLine='   const k=totalClass(row.full,row.key);';
assert.equal(machinery.split(metadataLine).length,2);
machinery=machinery.replace(metadataLine,`
   let k=totalClass(row.full,row.key);
   if(['DoubleBufferedList','ForwardEnumerator','BackwardEnumerator','StateDictionary','IntEqualityBase','IntEqualityComparer'].includes(row.key)){
    const definition=k;
    k=klass(definition.add(0x10).readPointer().readCString(),definition.add(0x18).readPointer().readCString(),{});
    const imageIndex=classes.indexOf(k);if(imageIndex>=0)classes[imageIndex]=ptr(0);
    totalGenericDefinitions.set(row.key,definition);totalClasses[row.key]=k;
    for(const field of row.open_generic_metadata_fields)totalField(definition,field.name,0,field.name.includes('__Hotfix'));
    for(const method of row.methods){const info=totalMethod(definition,method.name,method.argc,method.rva);write(info,ptr(0));}
    if(row.declaring_key){write(definition.add(0x18),text(''));totalDeclaring.set(definition.toString(),totalGenericDefinitions.get(row.declaring_key)??totalClasses[row.declaring_key]);}
   }
   if(row.declaring_key){write(k.add(0x18),text(''));totalDeclaring.set(k.toString(),totalGenericDefinitions.get(row.declaring_key)??totalClasses[row.declaring_key]);}
   if(['DoubleBufferedBuffList','SortedDoubleBufferedBuffList'].includes(row.key))write(k.add(0x58),totalClasses[row.parent_key]);
   if(row.key==='IntEqualityComparer')write(k.add(0x58),totalClasses.IntEqualityBase);
   if(['DoubleBufferedList','ForwardEnumerator','BackwardEnumerator'].includes(row.key)){
    const rgctx=alloc();write(k.add(0xc0),rgctx);
    write(rgctx,row.key==='DoubleBufferedList'?k:totalClasses.NativeBuffIList);
    if(row.key!=='DoubleBufferedList')write(rgctx.add(0x18),totalClasses.NativeBuffICollection);
    for(const method of row.methods)if(method.slot!==65535){write(k.add(0x140+method.slot*16),ptr(0x1000+method.rva));write(k.add(0x148+method.slot*16),ptr(0));}
   }
   if(row.key==='BackwardEnumerator'){
    const parentRg=totalClasses.DoubleBufferedList.add(0xc0).readPointer();
    write(parentRg.add(0x90),totalClasses.ForwardEnumerator);write(parentRg.add(0xd8),totalClasses.BackwardEnumerator);
   }
   if(row.parent_key==='ActionNode'){
    write(k.add(0x58),totalClasses.ActionNode);
    write(k.add(0x140+5*16),ptr(0x1000+0x1095430));write(k.add(0x148+5*16),ptr(0));
    for(const method of row.methods)if(method.slot!==null&&method.slot<16){write(k.add(0x140+method.slot*16),ptr(0x1000+method.rva));write(k.add(0x148+method.slot*16),ptr(0));}
   }
   if(row.key==='Unit'){write(k.add(0x140+108*16),ptr(0x1000+0xb4a040));write(k.add(0x148+108*16),ptr(0));}
   if(row.key==='Enemy'){
    write(k.add(0x58),totalClasses.Unit);
    for(const [slot,rva]of [[40,0x745360],[52,0xafa320],[108,0xaf06c0],[162,0xb4c9e0]]){write(k.add(0x140+slot*16),ptr(0x1000+rva));write(k.add(0x148+slot*16),ptr(0));}
   }
   if(['EmptyAnimator','UnitAnimator'].includes(row.key)){
    for(const method of row.methods)if(method.name==='TryIgnoreEffect'){write(k.add(0x140+40*16),ptr(0x1000+method.rva));write(k.add(0x148+40*16),ptr(0));}
    if(row.parent_key==='UnitAnimator')write(k.add(0x58),totalClasses.UnitAnimator);
   }
   if(row.key==='Context'){
    totalClasses.EventActionTable=klass('ActionNode[][]','Torappu.Battle.Action',{});
    totalClasses.ByteArray=klass('Byte[]','System',{});
    totalClasses.NativeBuffList=klass('List'+String.fromCharCode(96)+'1','System.Collections.Generic',{});
    totalClasses.NativeBuffIList=klass('IList'+String.fromCharCode(96)+'1','System.Collections.Generic',{});
    totalClasses.NativeBuffICollection=klass('ICollection'+String.fromCharCode(96)+'1','System.Collections.Generic',{});
    for(const [key,name,namespace,arity]of [['Dictionary','Dictionary','System.Collections.Generic',2],['HashSet','HashSet','System.Collections.Generic',1],['EventPool','EventPool','Torappu',1],['ListDict','ListDict','Torappu',2],['GenericEqualityComparer','GenericEqualityComparer','System.Collections.Generic',1]])
     totalClasses['Feedback'+key]=klass(name+String.fromCharCode(96)+arity,namespace,{});
    totalClasses.FeedbackEventPoolBase=klass('EventPoolBase','Torappu.EventPoolInternal',{});
    totalClasses.FeedbackCallbackSet=klass('AddOrRemoveSafeCallbackSet','',{});totalDeclaring.set(totalClasses.FeedbackCallbackSet.toString(),totalClasses.FeedbackEventPoolBase);
   }
`);
const enumerationMarker='  // Stand-in enumeration obtains indices from the disk table, not a producer';
assert.equal(machinery.split(enumerationMarker).length,2);
machinery=machinery.replace(enumerationMarker,`
  // Resolve forward references only after every constructed class exists.
  for(const row of traceOracle)for(const field of row.fields)if(field.closed_fixture_class_key){
   const k=totalClasses[row.key],target=totalClasses[field.closed_fixture_class_key],meta=fieldTables.get(k.toString());
   const nativeField=Array.from({length:meta.count},(_,i)=>meta.table.add(i*32)).find(p=>p.readPointer().readCString()===field.name);
   const nativeType=type(target.add(0x10).readPointer().readCString(),target.add(0x18).readPointer().readCString(),{klassPointer:target});
   skillCastFieldTypes.set(nativeField.toString(),nativeType);write(nativeField.add(8),nativeType);
  }
  const scalarMethod=(key,rva)=>methodTables.get(totalClasses[key].toString()).records.find(p=>p.readPointer().equals(ptr(0x1000+rva)));
  const scalarIntType=type('Int32','System',{klassPointer:totalClasses.Int32,valueType:true,size:4});
  for(const row of traceOracle)if(['StateDictionary','IntEqualityBase','IntEqualityComparer','Int32'].includes(row.key))for(const method of row.methods){
   const info=scalarMethod(row.key,method.rva);write(info.add(0x50),method.slot);write(info.add(0x52),method.argc);
   skillCastMethodTypes.set(info.toString(),{parameters:Array(method.argc).fill(scalarIntType),flags:method.flags??0});
  }
  const dictRg=alloc(),baseRg=alloc(),comparerRg=alloc();
  write(totalClasses.StateDictionary.add(0xc0),dictRg);write(dictRg.add(0xa8),scalarMethod('StateDictionary',0x5b16750));
  write(dictRg.add(0x10),scalarMethod('IntEqualityBase',0x4a68a90));write(dictRg.add(0x138),scalarMethod('Int32',0x875bb0));
  write(totalClasses.IntEqualityBase.add(0xc0),baseRg);write(baseRg,totalClasses.IntEqualityBase);
  write(totalClasses.IntEqualityComparer.add(0xc0),comparerRg);
  write(comparerRg.add(0x10),scalarMethod('Int32',0x6212cd0));write(comparerRg.add(0x18),scalarMethod('Int32',0x875bb0));
  // Explicit preinitialized standard CLR cache, independent of the amount.
  // The feedback uint comparer remains a different closed fixture class.
  const standardIntComparer=alloc();write(standardIntComparer,totalClasses.IntEqualityComparer);
  write(totalClasses.IntEqualityBase.add(0xb8).readPointer(),standardIntComparer);
`+enumerationMarker);
const loaded=new Module(traceFile,module);loaded.filename=traceFile;loaded.paths=module.paths;loaded._compile(machinery,traceFile);
const {setup,ownedDriver}=loaded.exports;

function run(caseName='pure',options={}){
 assert(['predicate','none','block'].includes(options.event54Kind??'predicate'),'Declared event54 action domain');
 const incoming=options.incoming??(options.resources?100:40);
 const resource=options.resource??(caseName==='mixed'||caseName==='negative'?10:caseName==='zero_resource'?0:50);
 const config={modifier:{value_bits:math.fixed(incoming),extra_bits:0n,...options.modifier},
  node:{dynamic:true,negative:caseName==='negative',show_number:options.showNumber===true,...options.node},
  blackboard:{dynamic:resource,...options.blackboard},effect_target_kind:'unit',...options.native};
 const expected=math.executeBlock(config),h=options.sharedHandle??setup(options),{f,source:actor,target}=h;
 assert.notEqual(expected.final,null,'Native exception/hotfix has no fabricated normal endpoint');
 h.traceOptions={missingField:options.missingField};
 const ptr=f.ptr,write=f.write,alloc=f.alloc;
 write(actor.add(0x10),ptr(0xc001000)); // Unity cachedPtr is opaque and nonzero; never dereferenced.
 write(target.add(0x10),ptr(0xc002000));
 write(target.add(0x398),ptr(0)); // Declared Enemy rootTile used by Core.set_tile.
 const startingHp=options.startingHp??(options.lethal?30:100);write(target.add(0x40),math.fixed(startingHp));
 if(options.hotfix){
  const metadata=require('./fixtures/atomic/shield-native-chain-metadata.json');
  const owner=metadata.classes.find(row=>row.key===options.hotfix.key);
  const field=owner?.fields.find(row=>row.name===options.hotfix.field);assert(field,'Declared native hotfix field');
  write(f.totalClasses[owner.key].add(0xb8).readPointer().add(Number(field.offset)),ptr(0x1234));
 }
 // Scalar stand-in cells have no byte width. Retain explicit packed-byte
 // writes so an unaligned bulk read cannot skip a real +1fa/+1fb transition.
 // This only repairs the mechanical memory image; no callback value is supplied.
 const P=ptr(0).constructor,packedBytes=P.__nativePackedBytes??=new Map(),priorByteArray=P.__nativeOriginalByteArray??=P.prototype.readByteArray;
 const writeByte=(p,value)=>{assert(Number.isInteger(value)&&value>=0&&value<=255);write(p,value);packedBytes.set(p.toString(),value);};
 if(!options.sharedDriver)P.prototype.readByteArray=function(size){
  let cell;try{cell=this.cell();}catch{}
  if(typeof cell==='string'){
   const result=new Uint8Array(size),raw=Buffer.from(cell+'\0','utf8');result.set(raw.subarray(0,size));return result.buffer;
  }
  const exact=Array.from({length:size},(_,i)=>packedBytes.get(this.add(i).toString()));
  const result=exact.every(value=>value!==undefined)?Uint8Array.from(exact).buffer:priorByteArray.call(this,size),view=new DataView(result);
  for(let i=0;i<size;i++){const value=packedBytes.get(this.add(i).toString());if(value!==undefined)view.setUint8(i,value);}return result;};
 const owned=options.sharedDriver??(options.owned?ownedDriver(h):null),physical=[],unobserved=[],snapshots=[],calls=[],ownedEdgeErrors=[];
 options.onSharedReady?.({handle:h,driver:owned});
 function ownedEdge(...args){try{owned.edge(...args);}catch(error){
  if(!options.allowIncompleteOwned||error.code!=='ERR_ASSERTION')throw error;
  ownedEdgeErrors.push({label:args[1],edge:args[2],error:error.message});
 }}
 const call=(rva,label,args,body=()=>{},result=ptr(0))=>{
  options.beforeCall?.({label,rva,args,f});
  let hook;try{hook=f.hookAt(ptr(0x1000+rva));}catch{}
  if(options.omitHooks?.includes(label))hook=null;
  calls.push({edge:'entry',label,rva:'0x'+rva.toString(16)});
  if(!hook){unobserved.push({label,rva:'0x'+rva.toString(16)});body();if(typeof result==='function')result=result();
   const changed=options.afterBody?.({label,rva,args,f,result});if(changed?.result!==undefined)result=changed.result;
   calls.push({edge:'leave',label});options.afterCall?.({label,rva,args,f,result});return;}
  const invocation={threadId:1};physical.push(label);
  if(owned)ownedEdge(hook,label,'entry',invocation,args);else hook.onEnter.call(invocation,args);
  body();
  if(typeof result==='function')result=result();
  const changed=options.afterBody?.({label,rva,args,f,result});if(changed?.result!==undefined)result=changed.result;
  if(owned)ownedEdge(hook,label,'leave',invocation,args,result);else hook.onLeave.call(invocation,result);
  physical.pop();calls.push({edge:'leave',label});
  options.afterCall?.({label,rva,args,f,result});
 };
 const spec=require('./fixtures/atomic/shield-native-chain-metadata.json').specs;
 const role=(name,args,body=()=>{},result=ptr(0))=>{
  const row=spec.find(r=>r.role===name&&(name!=='animator'||r.key==='EmptyAnimator'));assert(row,name);
  return call(row.rva,name,args,body,result);
 };
 const clear=(p,n)=>{for(let i=0;i<n;i+=4)write(p.add(i),0);};
 // Entity.alive is StateMachine.running && HP>0, not BObject.borned(+25).
 // Standard int Dictionary inputs use the exact FindEntry(5b16750) layout.
 // The default input has one key; larger/colliding controls are also valid.
 const runningState=alloc(),stateDict=alloc(),stateBuckets=alloc(),stateEntries=alloc();
 clear(runningState,0x60);clear(stateDict,0x50);clear(stateBuckets,0x30);clear(stateEntries,0x40);
 write(stateDict,f.totalClasses.StateDictionary);
 const stateKeys=options.stateKeys??[1],stateBucketCount=options.stateBucketCount??Math.max(1,stateKeys.length),currentStateId=options.currentStateId??1;
 assert(stateKeys.length>0&&stateKeys.length<=2000&&new Set(stateKeys).size===stateKeys.length&&stateKeys.every(Number.isInteger),'Declared wellformed int Dictionary keys');
 assert(Number.isInteger(stateBucketCount)&&stateBucketCount>0&&stateBucketCount<=2000,'Declared bucket count');
 write(runningState,f.totalClasses.StateMachine);write(runningState.add(0x30),stateDict);write(runningState.add(0x48),currentStateId);
 write(stateDict.add(0x10),stateBuckets);write(stateDict.add(0x18),stateEntries);write(stateDict.add(0x20),stateKeys.length);write(stateDict.add(0x30),ptr(0));
 write(stateBuckets.add(0x18),stateBucketCount);for(let i=0;i<stateBucketCount;i++)write(stateBuckets.add(0x20+i*4),0);
 write(stateEntries.add(0x18),stateKeys.length);
 for(let i=0;i<stateKeys.length;i++){
  const key=stateKeys[i],hash=key&0x7fffffff,bucket=hash%stateBucketCount,entry=stateEntries.add(0x20+i*24);
  write(entry,hash);write(entry.add(4),stateBuckets.add(0x20+bucket*4).readS32()-1);write(entry.add(8),key);write(entry.add(0x10),alloc());write(stateBuckets.add(0x20+bucket*4),i+1);
 }
 write(target.add(0x38),runningState);
 const stateContains=key=>{const hash=key&0x7fffffff;let index=stateBuckets.add(0x20+(hash%stateBucketCount)*4).readS32()-1,visited=0;
  while(index>=0&&index<stateKeys.length){const entry=stateEntries.add(0x20+index*24);if(entry.readS32()===hash&&entry.add(8).readS32()===key)return true;
   index=entry.add(4).readS32();assert(++visited<=stateKeys.length,'Wellformed native Dictionary collision chain');}return false;};
 const reentry=require('./fixtures/atomic/shield-native-chain-byte-proof.json').native_event_reentry;
 const byteArray=()=>{const p=alloc();clear(p,0x20);write(p,f.totalClasses.ByteArray);write(p.add(0x18),reentry.array_count);
  for(let i=0;i<reentry.array_count;i++)writeByte(p.add(0x20+i),0);return p;};
 const limitsArray=byteArray(),buffStatics=f.totalClasses.Buff.add(0xb8).readPointer();
 for(const [event,limit]of Object.entries(reentry.nonzero_limits))writeByte(limitsArray.add(0x20+Number(event)),limit);
 writeByte(buffStatics.add(0x20),Number(reentry.enabled));write(buffStatics.add(0x28),limitsArray);
 const put=(p,state)=>{
  clear(p,0x98);write(p,actor);write(p.add(8),10);write(p.add(0x10),target);write(p.add(0x18),501);
  write(p.add(0x20),actor);write(p.add(0x28),10);write(p.add(0x30),BigInt(state.value));
  write(p.add(0x38),Number(state.ignore_for_sp));
  write(p.add(0x3c),state.flags);write(p.add(0x40),state.ignore_miss);write(p.add(0x44),state.ignore_cancel);
  write(p.add(0x48),0n);write(p.add(0x50),BigInt(state.extra));write(p.add(0x58),ptr(0));
  for(const [key,offset]of [['target_type',0x60],['delta_type',0x64],['damage_type',0x68],['apply_way',0x6c],['cancel',0x70]])write(p.add(offset),state[key]);
 };
 const copyBytes=(from,to,size,modifierOffset=null)=>{
  const bytes=new DataView(from.readByteArray(size));for(let i=0;i<size;i+=4)write(to.add(i),bytes.getUint32(i,true));
  // Preserve raw64 primitive cells for the stand-in direct reader as well as
  // byte identity for the owned recorder. No missing byte is invented here.
  const offsets=modifierOffset===null?[]:[0,0x10,0x20,0x30,0x48,0x50,0x58,0x80,0x88].map(x=>x+modifierOffset);
  if(size===0x100)offsets.push(0,8,0x10,0x18,0xb8,0xc0,0xc8,0xd0,0xd8,0xe0,0xe8,0xf0,0xf8);
  for(const off of offsets)write(to.add(off),bytes.getBigUint64(off,true));
 };
 const makeSnapshot=(modifier,buff)=>{const state=contextFrames.at(-1),p=alloc();clear(p,0x100);write(p,state.source);write(p.add(8),state.target);write(p.add(0x10),state.buff);write(p.add(0x18),ptr(0));copyBytes(modifier,p.add(0x20),0x98,0);return p;};
 const makeArray=nodes=>{const p=alloc();write(p,f.totalArrayClass);write(p.add(8),ptr(0));write(p.add(0x10),ptr(0));write(p.add(0x18),nodes.length);nodes.forEach((node,i)=>write(p.add(0x20+i*8),node));return p;};
 const original=f.modifier(actor,target,incoming,0,1);put(original,expected.initial);
 const buff=alloc(),bb=alloc(),keys=alloc(),node=alloc(),assignCopy=alloc(),local=alloc(),context=alloc();
 clear(buff,0x290);write(buff,f.buffClass);write(buff.add(0x10),h.container);write(buff.add(0x18),actor);write(buff.add(0x20),10);
 for(let off=0x1f2;off<=0x201;off++)writeByte(buff.add(off),0);
 writeByte(buff.add(0x1fe),1);
 writeByte(buff.add(0x1ff),1);writeByte(buff.add(0x200),1);
 write(buff.add(0xb8),bb);write(buff.add(0x208),f.text('native_chain_shield'));write(buff.add(0x218),700);write(buff.add(0x27c),0);
 write(bb,f.totalClasses.Blackboard);write(bb.add(0x10),keys);write(bb.add(0x18),Object.keys(config.blackboard).length);
 Object.entries(config.blackboard).forEach(([key,value],i)=>{write(keys.add(0x20+i*24),f.text(key));write(keys.add(0x28+i*24),Math.fround(value));write(keys.add(0x30+i*24),ptr(0));});
 clear(node,0x40);write(node,f.blockDamage);
 for(const [key,offset]of [['dynamic',0x18],['negative',0x19],['fixed',0x1a],['show_number',0x1b],['filter_damage',0x10],['filter_apply',0x30]])write(node.add(offset),Number(!!config.node[key]));
 write(node.add(0x14),config.node.damage_mask??0);write(node.add(0x34),config.node.apply_filter??0);write(node.add(0x20),ptr(0));
 clear(context,0x60);write(context,f.totalClasses.Context);
 write(f.controller.add(0x88),context); // Pinned get_context678570 nil body: mov rax,[this+88].
 for(let off=0x10;off<=0x58;off+=8){const stack=alloc();clear(stack,0x20);write(stack.add(0x10),alloc());write(stack.add(0x18),1);write(context.add(off),stack);}
 const contextModifiers=[alloc()];
 // External Context is an independent input. Container disposal restores it;
 // it cannot be guessed from the held Apply Modifier or action Snapshot.
 put(contextModifiers[0],math.snapshot(math.modifier(options.contextModifier??{value_bits:0n,delta_type:0,damage_type:0})));
 const contextGuards=[],containerLeases=[];let leaseSerial=0;
 const contextFrames=[{source:ptr(0),target:ptr(0),buff:ptr(0),tile:ptr(0)}];
 const containerContext=()=>{call(0x6f2e80,'container_context',[h.container],()=>call(0x678570,'controller_context',[f.controller],()=>{},context),context);return context;};
 const buffContext=buff=>{call(0x6cfa20,'buff_context',[buff],containerContext,context);return context;};
 const buffOwner=buff=>{call(0x6d0430,'buff_owner',[buff],()=>call(0x6f2f00,'container_owner',[h.container],()=>{},target),target);return target;};
 const buffSource=buff=>{const candidate=buff.add(0x18).readPointer(),cached=buff.add(0x20).readU32();
  const source=!candidate.isNull()&&!candidate.add(0x10).readPointer().isNull()&&candidate.add(0x18).readU32()===cached?candidate:ptr(0);
  call(0x6d08c0,'buff_source',[buff],()=>{},source);return source;};
 const buffUid=buff=>{const value=buff.add(0x218).readU32();call(0x6cfdc0,'buff_uid',[buff],()=>{},ptr(value));return value;};
 const finished=buff=>{const result=buff.add(0x1fa).readU8()!==0;
  assert.equal(buff.add(0x1f9).readU8(),0,'Declared stock domain has no lifetime timer');
  call(0x6cff40,'buff_is_finished',[buff],()=>{},ptr(Number(result)));return result;};
 const finishedOrDisabled=buff=>{let result;call(0x6cfeb0,'buff_finished_or_disabled',[buff],()=>{
  result=finished(buff);if(!result){const enabled=buff.add(0x1fe).readU8();call(0x6cfe30,'buff_is_enabled',[buff],()=>{},ptr(enabled));result=!enabled;}
 },()=>ptr(Number(result)));return result;};
 function withContainerModifiers(subscribers,valueOf,body){
  const guard=alloc();write(guard,context);
  const lease={id:++leaseSerial,guard:String(guard),ancestorDepth:contextGuards.length,disposed:false};containerLeases.push(lease);
  containerContext();
  call(0x708f80,'container_context_begin',[context],()=>{},context);
  // Context.Push is once per Container invocation. set_modifier replaces its
  // one top copy for each subscriber; Dispose pops once after enumeration.
  const held=alloc();copyBytes(contextModifiers.at(-1),held,0x98,0);contextModifiers.push(held);contextGuards.push(guard);
  enumerateSubscribers(subscribers,false,subscriber=>{
   if(finishedOrDisabled(subscriber.buff))return;
   const value=valueOf(subscriber),byValue=alloc();copyBytes(value,byValue,0x98,0);
   call(0x7068d0,'context_set_modifier',[guard,byValue],()=>copyBytes(byValue,held,0x98,0));body(subscriber);
  });
  call(0x706030,'context_dispose',[guard],()=>{assert.equal(contextGuards.pop(),guard);contextModifiers.pop();assert.equal(containerLeases.pop(),lease);lease.disposed=true;});
  return lease;
 }
 function runActions(entry,event,array,body){
  const {buff,bb}=entry;
  const limit=reentry.nonzero_limits[event]??0,depth=entry.depths.get(event)??0;
  assert(!limit||depth<limit,'Declared inputs stay below the stock event reentry limit');
  const out=alloc(),coreOut=alloc(),taken=alloc(),action=alloc();[out,coreOut,taken,action].forEach(p=>clear(p,0x100));
  call(0x6ce230,'buff_run_actions',[out,buff,ptr(event),ptr(1)],()=>{
   const savedUid=limit?buffUid(buff):null;
   if(limit){entry.depths.set(event,depth+1);writeByte(entry.depthArray.add(0x20+event),depth+1);}
   call(0x6cddb0,'buff_run_actions_core',[coreOut,buff,ptr(event),ptr(1),ptr(event)],()=>{
    const coreGuard=alloc(),contextCopy=alloc();write(coreGuard,context);
    buffContext(buff);call(0x708f80,'context_begin',[context],()=>{},context);
    const frame={...contextFrames.at(-1)};contextFrames.push(frame);
    call(0x706720,'context_set_buff',[coreGuard,buff],()=>{frame.buff=buff;});
    const source=buffSource(buff);call(0x706a80,'context_set_source',[coreGuard,source],()=>{frame.source=source;});
    const owner=buffOwner(buff);call(0x706b10,'context_set_target',[coreGuard,owner],()=>{frame.target=owner;});
    buffOwner(buff);let alive;
    call(0x745360,'target_alive',[target],()=>{let running=false;
     call(0x26a3010,'state_running',[runningState],()=>{const id=runningState.add(0x48).readS32();if(id>0)
      call(0x5b148c0,'state_contains',[stateDict,ptr(id),genericMI('StateDictionary',0x5b148c0)],()=>{running=stateContains(id);},()=>ptr(Number(running)));
     },()=>ptr(Number(running)));alive=running&&target.add(0x40).readS64()>0n;},()=>ptr(Number(alive)));
    if(alive){buffOwner(buff);const tile=target.add(0x398).readPointer();call(0xafa320,'target_root_tile',[target],()=>{},tile);call(0x706ba0,'context_set_tile',[coreGuard,tile],()=>{frame.tile=tile;});}
    buffOwner(buff);buffSource(buff);call(0x678570,'controller_context',[f.controller],()=>{},context);
    copyBytes(contextModifiers.at(-1),contextCopy,0x98,0);contextModifiers.push(contextCopy);
    call(0x709130,'context_take_snapshot',[taken,context],()=>{
     copyBytes(makeSnapshot(contextModifiers.at(-1),buff),taken,0x100,0x20);
     if(options.wrongContextCopy)write(taken.add(0x70),BigInt(entry.expected.initial.extra)+1n);
    },taken);
    copyBytes(taken,action,0x100,0x20);
    snapshots.push({event,index:event,taken:String(taken),action:String(action),coreOut:String(coreOut),out:String(out),context_extra:String(contextModifiers.at(-1).add(0x50).readS64()),returnedHolderUse:event===25||event===1?'discarded_no_modifier_ref_writeback':'callback_copyback'});
    let returned=true;
    role('action_util',[array,ptr(1),bb,action],()=>{returned=body?body(action):true;},()=>ptr(Number(returned)));
    copyBytes(action,coreOut,0x100,0x20);
    call(0x706030,'core_context_dispose',[coreGuard],()=>{contextModifiers.pop();contextFrames.pop();});
   },coreOut);
   copyBytes(coreOut,out,0x100,0x20);
   if(limit&&buffUid(buff)===savedUid){entry.depths.set(event,depth);writeByte(entry.depthArray.add(0x20+event),depth);}
  },out);
  return out;
 }
 const predicateNode=alloc(),finishNode=alloc();clear(predicateNode,0x20);clear(finishNode,0x20);
 write(predicateNode,f.totalClasses.IsBlackboardZero);write(predicateNode.add(0x10),f.text('dynamic'));write(predicateNode.add(0x18),1);
 write(finishNode,f.totalClasses.FinishBuff);writeByte(finishNode.add(0x10),0);writeByte(finishNode.add(0x11),0);
 const actions=makeArray(options.withSuffix===false?[node]:[node,predicateNode,finishNode]);
 const event54Actions=makeArray(options.event54Kind==='none'?[]:[options.event54Kind==='block'?node:predicateNode]);
 const event1Actions=makeArray([]),event25Actions=makeArray([]),beforeFinishActions=makeArray([]),eventTable=alloc();
 clear(eventTable,0x20+112*8);write(eventTable,f.totalClasses.EventActionTable);write(eventTable.add(0x18),112);
 for(let i=0;i<112;i++)write(eventTable.add(0x20+i*8),ptr(0));
 for(const [event,array]of [[10,actions],[54,event54Actions],[1,event1Actions],[25,event25Actions],[111,beforeFinishActions]])write(eventTable.add(0x20+event*8),array);
 write(buff.add(0xb0),eventTable);
 const extension=()=>({f,actions,node,predicateNode,finishNode,bb,buff,call,role,copyBytes,put,makeArray,original,context,writeByte,
  actor,target,sp:h.sp,container:h.container,animator:h.animator,mode:h.mode,containerValid,runningState,stateDict,stateBuckets,stateEntries});
 options.configureActions?.(extension());
 const valid=(entry,event,array)=>{const result=array.add(0x18).readS32()>0;call(0x6cc4c0,'buff_valid',[entry.buff,ptr(event)],()=>{},ptr(Number(result)));return result;};
 const firstDepth=byteArray();write(buff.add(0x280),firstDepth);
 const entries=[{buff,bb,keys,node,actions,event54Actions,event1Actions,event25Actions,beforeFinishActions,expected,config,currentBB:{...config.blackboard},depthArray:firstDepth,depths:new Map()}];
 if(options.resources){
  assert(Array.isArray(options.resources)&&options.resources.length>0&&options.resources.length<=8);
  entries.length=0;let current=expected.initial;
  for(const [i,resource]of options.resources.entries()){
   const layerConfig={...config,modifier:current,blackboard:{dynamic:resource}};
   const layerExpected=math.executeBlock(layerConfig);assert(layerExpected.final);
   const ownBuff=alloc(),ownBB=alloc(),ownKeys=alloc();clear(ownBuff,0x290);
   write(ownBuff,f.buffClass);write(ownBuff.add(0x10),h.container);write(ownBuff.add(0x18),actor);write(ownBuff.add(0x20),10);
   for(let off=0x1f2;off<=0x201;off++)writeByte(ownBuff.add(off),0);
   writeByte(ownBuff.add(0x1fe),1);
   writeByte(ownBuff.add(0x1ff),1);writeByte(ownBuff.add(0x200),1);
   write(ownBuff.add(0xb0),eventTable);write(ownBuff.add(0xb8),ownBB);
   write(ownBuff.add(0x208),f.text('native_chain_shield_'+i));write(ownBuff.add(0x218),700+i);write(ownBuff.add(0x27c),0);
   write(ownBB,f.totalClasses.Blackboard);write(ownBB.add(0x10),ownKeys);write(ownBB.add(0x18),1);
   write(ownKeys.add(0x20),f.text('dynamic'));write(ownKeys.add(0x28),Math.fround(resource));write(ownKeys.add(0x30),ptr(0));
   const depthArray=byteArray();write(ownBuff.add(0x280),depthArray);
   entries.push({buff:ownBuff,bb:ownBB,keys:ownKeys,node,actions,event54Actions,event1Actions,event25Actions,beforeFinishActions,
    expected:layerExpected,config:layerConfig,currentBB:{...layerConfig.blackboard},depthArray,depths:new Map()});current=layerExpected.final;
  }
 }
 put(original,entries[0].expected.initial);
 // Project-owned DoubleBufferedList is not treated as a CLR primitive.
 // Its physical list/iterator/delegate links and closed nil slots are inputs;
 // only the underlying standard List/Queue operations are abstracted.
 const projectList=alloc(),listBuffer=alloc(),listCurrent=alloc(),baseItems=alloc(),cachedItems=alloc();
 for(const p of [projectList,listBuffer,listCurrent,baseItems,cachedItems])clear(p,0x100);
 write(projectList,f.totalClasses.SortedDoubleBufferedBuffList);write(projectList.add(0x10),listCurrent);write(projectList.add(0x18),listBuffer);write(projectList.add(0x20),0);
 const queue=()=>{const p=alloc(),items=alloc();clear(p,0x40);clear(items,0x100);write(p.add(0x10),items);write(items.add(0x18),16);return p;};
 write(projectList.add(0x28),queue());write(projectList.add(0x30),queue());write(h.container.add(0x18),projectList);
 for(const [list,items]of [[listCurrent,baseItems],[listBuffer,cachedItems]]){
  write(list,f.totalClasses.NativeBuffList);write(list.add(0x10),items);write(list.add(0x18),entries.length);write(items.add(0x18),entries.length);
  entries.forEach((e,i)=>{write(items.add(0x20+i*16),e.buff);write(items.add(0x28+i*16),e.buff.add(0x218).readU32());});
 }
 const genericMI=(key,rva)=>{const k=f.totalClasses[key],table=k.add(0x98).readPointer(),count=k.add(0x120).readU16();
  for(let i=0;i<count;i++){const method=table.add(i*8).readPointer();if(method.readPointer().equals(ptr(0x1000+rva))&&method.add(0x20).readPointer().equals(k))return method;}
  throw Error('Missing independently seeded constructed generic MethodInfo '+key+'/'+rva.toString(16));
 };
 const byBuff=new Map(entries.map(e=>[String(e.buff),e]));
 function enumerateSubscribers(allowed,reverse,callback){
  const enumKey=reverse?'BackwardEnumerator':'ForwardEnumerator';
  const enumMethod=kind=>genericMI(enumKey,kind==='current'?0x4bef5e0:kind==='move'?reverse?0x58e2470:0x4bef3e0:kind==='dispose'?reverse?0x58e22d0:0x4bef240:reverse?0x58e2560:0x4bef580);
  const listMethod=genericMI('DoubleBufferedList',reverse?0x5d8a850:0x5d8a470);
  let iterator;const pool=projectList.add(reverse?0x30:0x28).readPointer();
  const disposeRva=reverse?0x5d8b5a0:0x5d8b720;
  call(reverse?0x5d8a850:0x5d8a470,reverse?'list_get_inverse_enumerator':'list_get_enumerator',[projectList,listMethod],()=>{
   if(projectList.add(0x20).readU16()===0){const count=listCurrent.add(0x18).readS32();copyBytes(baseItems,cachedItems,0x20+count*16);write(listBuffer.add(0x18),count);}
   write(projectList.add(0x20),projectList.add(0x20).readU16()+1);
   if(pool.add(0x20).readS32()>0){
    const head=pool.add(0x18).readS32(),items=pool.add(0x10).readPointer();iterator=items.add(0x20+head*8).readPointer();
    write(pool.add(0x18),(head+1)%16);write(pool.add(0x20),pool.add(0x20).readS32()-1);
    write(iterator.add(0x18),reverse?listBuffer.add(0x18).readS32():-1);writeByte(iterator.add(0x1c),0);
   }else{
    iterator=alloc();const delegate=alloc();clear(iterator,0x30);clear(delegate,0x60);write(iterator,f.totalClasses[enumKey]);
    write(delegate.add(0x18),ptr(0x1000+disposeRva));write(delegate.add(0x28),genericMI('DoubleBufferedList',disposeRva));write(delegate.add(0x40),projectList);
    call(reverse?0x58e2560:0x4bef580,reverse?'backward_ctor':'forward_ctor',[iterator,listBuffer,delegate,enumMethod('ctor')],()=>{
     write(iterator.add(0x10),listBuffer);write(iterator.add(0x18),reverse?listBuffer.add(0x18).readS32():-1);writeByte(iterator.add(0x1c),0);write(iterator.add(0x20),delegate);
    });
   }
  },()=>iterator);
  for(;;){let next;
   call(reverse?0x58e2470:0x4bef3e0,reverse?'backward_move_next':'forward_move_next',[iterator,enumMethod('move')],()=>{
    const cursor=iterator.add(0x18).readS32()+(reverse?-1:1);write(iterator.add(0x18),cursor);next=reverse?cursor>=0:cursor<listBuffer.add(0x18).readS32();
   },()=>ptr(Number(next)));
   if(!next)break;
   const out=alloc();clear(out,0x10);
   call(0x4bef5e0,'list_get_current',[out,iterator,enumMethod('current')],()=>{
    const index=iterator.add(0x18).readS32(),items=listBuffer.add(0x10).readPointer();copyBytes(items.add(0x20+index*16),out,0x10);
   },out);
   const locked=out.readPointer(),entry=byBuff.get(String(locked));
   assert(entry&&locked.add(0x218).readU32()===out.add(8).readU32(),'Wellformed ObjectPtr<Buff> enumeration');
   if(allowed.includes(entry)&&callback(entry)===false)break;
  }
  call(reverse?0x58e22d0:0x4bef240,reverse?'backward_dispose':'forward_dispose',[iterator,enumMethod('dispose')],()=>{
   writeByte(iterator.add(0x1c),1);
   call(disposeRva,reverse?'list_backward_dispose':'list_forward_dispose',[projectList,iterator,genericMI('DoubleBufferedList',disposeRva)],()=>{
    const depth=projectList.add(0x20).readU16();assert(depth>0);write(projectList.add(0x20),depth-1);
    const size=pool.add(0x20).readS32(),tail=pool.add(0x1c).readS32(),items=pool.add(0x10).readPointer();assert(size<16);
    write(items.add(0x20+tail*8),iterator);write(pool.add(0x1c),(tail+1)%16);write(pool.add(0x20),size+1);
   });
  });
 }
 const pendingFinishes=new Set();
 // Post-copy feedback uses a separate, valid finite managed-object domain.
 // These objects contain Buff/entity identities, never this damage holder.
 // Their callbacks remain opaque after copyback+Context disposal; they do not
 // authorize money and the DLL is not being executed by this harness.
 const feedbackGraph=[];
 const obj=(key,size=0x60)=>{const p=alloc();clear(p,size);write(p,f.totalClasses[key]);feedbackGraph.push(p);return p;};
 const emptyList=()=>{const p=obj('NativeBuffList'),items=alloc();clear(items,0x100);write(items.add(0x18),8);write(p.add(0x10),items);return p;};
 const dictionary=(key,value)=>{const p=obj('FeedbackDictionary'),buckets=alloc(),items=alloc();clear(buckets,0x30);clear(items,0x60);
  write(buckets.add(0x18),1);write(buckets.add(0x20),1);write(items.add(0x18),1);write(items.add(0x20),key);write(items.add(0x24),-1);write(items.add(0x28),key);write(items.add(0x30),value);
  write(p.add(0x10),buckets);write(p.add(0x18),items);write(p.add(0x20),1);return p;};
 const attributes=obj('Attributes'),modifierSet=obj('FeedbackHashSet');write(attributes.add(0x10),modifierSet);write(target.add(0xb0),attributes);
 const callbackSet=()=>{const p=obj('FeedbackCallbackSet');write(p.add(0x18),obj('FeedbackHashSet'));write(p.add(0x20),emptyList());return p;};
 const eventPool=obj('FeedbackEventPool'),ordinaryCallbacks=callbackSet(),onceCallbacks=callbackSet();
 write(eventPool.add(0x10),dictionary(17,ordinaryCallbacks));write(eventPool.add(0x18),dictionary(17,onceCallbacks));write(target.add(0xb8),eventPool);
 const recycleMap=obj('FeedbackListDict'),recycleItems=alloc(),recycleList=emptyList(),uintComparer=obj('FeedbackGenericEqualityComparer'),equalsDelegate=alloc(),equalsMI=alloc(),equalsRg=alloc(),uintEqualsMI=alloc();
 clear(recycleItems,0x60);clear(equalsDelegate,0x60);clear(equalsMI,0x40);clear(equalsRg,0x20);clear(uintEqualsMI,0x40);
 write(recycleItems.add(0x18),1);write(recycleItems.add(0x20),31);write(recycleItems.add(0x28),recycleList);write(recycleMap.add(0x10),recycleItems);write(recycleMap.add(0x18),1);
 write(equalsDelegate.add(0x18),ptr(0x1000+0x4c059e0));write(equalsDelegate.add(0x28),equalsMI);write(equalsDelegate.add(0x40),uintComparer);
 write(equalsMI.add(0x20),f.totalClasses.FeedbackGenericEqualityComparer);write(f.totalClasses.FeedbackGenericEqualityComparer.add(0xc0),equalsRg);write(equalsRg.add(0x10),uintEqualsMI);write(uintEqualsMI,ptr(0x1000+0x6212cd0));
 write(recycleMap.add(0x28),equalsDelegate);write(f.controller.add(0x20),recycleMap);
 const feedbackWitnesses=[];
 function removeEmptyAttributes(buff,label){
  call(0x684700,label,[attributes,buff],()=>{
   assert(modifierSet.add(0x10).readPointer().isNull(),'Finite standard HashSet empty path');
   assert.equal(buff.add(0x220).readU32(),0);call(0x6cf8a0,'attribute_mask',[buff],()=>{},ptr(0));
   call(0x6850d0,'abnormal_dirty_by_modifier',[attributes,buff],()=>{
    for(const [rva,offset,name]of [[0x6cf720,0x228,'abnormal_flag'],[0x6cf6a0,0x240,'abnormal_combo'],[0x6cf7a0,0x230,'abnormal_immune'],[0x6cf620,0x248,'abnormal_combo_immune']]){
     assert.equal(buff.add(offset).readU32(),0);call(rva,name,[buff],()=>{},ptr(0));
    }
   });
  });
 }
 function markFinished(entry){const buff=entry.buff;if(buff.add(0x1fa).readU8())return;
  buffOwner(buff);valid(entry,111,entry.beforeFinishActions);
  writeByte(buff.add(0x200),0);
  call(0x6cec30,'buff_update_enabled',[buff],()=>{
   buffOwner(buff);for(let off=0x1f2;off<=0x1f8;off++)assert.equal(buff.add(off).readU8(),0,'Declared no owner-state enable filters');
   const old=buff.add(0x1fe).readU8();writeByte(buff.add(0x1fe),0);
   if(old){buffOwner(buff);call(0x7457d0,'target_attributes',[target],()=>{},attributes);removeEmptyAttributes(buff,'pre_remove_attribute_modifier');runActions(entry,25,entry.event25Actions);}
  });
  writeByte(buff.add(0x1fa),1);writeByte(buff.add(0x1fc),0);
  call(0x6c0390,'mark_clear_derived',[buff,ptr(0)]);pendingFinishes.add(entry);
 }
 function finishFeedback(entry,lease){const buff=entry.buff;
  const before=Buffer.from(original.readByteArray(0x98)).toString('hex');
  // The deliberate early-close adversary retains a lease. Record that broken
  // prerequisite and let the real producer reject it; do not abort the batch
  // before exercising the consumer's denial path.
  // A nested event54 Container can already be disposed while its ancestor
  // Container10 still holds a distinct value copy. Retain that depth in the
  // witness; only the actual owning Container's disposal closes this callback.
  buffOwner(buff);call(0x7457d0,'target_attributes',[target],()=>{},attributes);
  removeEmptyAttributes(buff,'remove_attribute_modifier');
  buffOwner(buff);call(0x73b700,'entity_buff_finish',[target,buff,ptr(0)],()=>{
   // Explicit empty listeners still emit; they are not omitted or replaced
   // by a null event pool. Their standard-collection bookkeeping is abstract.
   call(0x735e70,'feedback_emit',[target,ptr(17),buff]);
   call(0x6cfb30,'feedback_effect_key',[buff],()=>{},ptr(0));call(0x73f030,'feedback_remove_effect',[target,ptr(0),ptr(0)]);
   call(0x6cf920,'feedback_audio',[buff],()=>{},ptr(0));
  });
  feedbackWitnesses.push({buff:String(buff),attributes:String(attributes),eventPool:String(eventPool),recycleMap:String(recycleMap),holderUnchanged:before===Buffer.from(original.readByteArray(0x98)).toString('hex'),contextLeaseDepth:contextGuards.length,
   localContainerLease:lease?{...lease}:null,originalCopyback:entry.lastCopyback??null,
   ancestorHolders:contextModifiers.map(p=>String(p)),ancestorHoldersIndependent:contextModifiers.every(p=>!p.equals(original)&&!p.equals(local)&&!p.equals(assignCopy)),
   noAlias:feedbackGraph.every(p=>!p.equals(original)&&!p.equals(local)&&!p.equals(assignCopy))});
 }
 function containerValid(event,label){let result=false;
  call(0x6f1400,label,[h.container,ptr(event)],()=>{
   enumerateSubscribers(entries,false,entry=>{const array=event===10?entry.actions:entry.event54Actions;
    if(!finishedOrDisabled(entry.buff)&&valid(entry,event,array)){result=true;return false;}
   });
  },()=>ptr(Number(result)));return result;
 }
 function checkFinished(lease){
  // Container runs this after per-Buff ChangeGuard.Dispose, including the
  // empty scan. FinishBuff only marked the Buff; this is the delayed event1.
  call(0x6f1610,'check_finished',[h.container],()=>{
   for(const entry of [...entries].reverse()){
    const {buff}=entry;
    if(!finished(buff)||!pendingFinishes.has(entry))continue;
    call(0x6f2940,'remove_finished',[h.container,buff],()=>{
     const count=listCurrent.add(0x18).readS32();for(let i=0;i<count;i++)if(baseItems.add(0x20+i*16).readPointer().equals(buff)){
      for(let j=i+1;j<count;j++)copyBytes(baseItems.add(0x20+j*16),baseItems.add(0x20+(j-1)*16),0x10);
      write(listCurrent.add(0x18),count-1);break;
     }
     call(0x6f2a30,'remove_buff',[h.container,buff,ptr(1),ptr(1),ptr(0)],()=>{
      call(0x6c18f0,'mark_already_finished',[buff,ptr(1)]);
      call(0x6c4a00,'buff_finish',[buff,ptr(0)],()=>{
       assert.equal(buff.add(0x1fb).readU8(),0);writeByte(buff.add(0x1fb),1);
       call(0x6c0390,'clear_derived',[buff,ptr(1)]);
       runActions(entry,1,entry.event1Actions);finishFeedback(entry,lease);pendingFinishes.delete(entry);
      },ptr(1));
      const ptrValue=alloc();clear(ptrValue,0x10);write(ptrValue,buff);write(ptrValue.add(8),buff.add(0x218).readU32());
      call(0x665470,'recycle_buff_next_frame',[f.controller,ptrValue],()=>{const size=recycleList.add(0x18).readS32(),items=recycleList.add(0x10).readPointer();assert(size<8);copyBytes(ptrValue,items.add(0x20+size*16),0x10);write(recycleList.add(0x18),size+1);});
     });});
   }
  });
 }
 function blockBody(entry,snapshot){
  const {expected,bb,keys,node,config}=entry;
  const openingQuery=expected.steps.find(r=>r.op==='get_isCancelled');role('cancel',[snapshot.add(0x20)],()=>{},ptr(Number(openingQuery.returned)));
  if(expected.returned===false)return;
  put(local,expected.initial);
  if(expected.assign_copy){
   put(assignCopy,expected.assign_copy);
   call(0x116e4f0,'assign',[node,bb,assignCopy,ptr(BigInt(expected.resource_bits)),ptr(BigInt(expected.absorbed_bits))],()=>{
    const pair=Object.keys(config.blackboard).indexOf('dynamic');
    if(pair>=0)write(keys.add(0x28+pair*24),expected.blackboard_after.dynamic);
    entry.currentBB={...expected.blackboard_after};
    if(options.clockAtAssign)f.clock(31,math.fixed(1));
    if(options.sourceUidAtAssign)write(actor.add(0x18),11);
    if(options.targetUidAtAssign)write(target.add(0x18),502);
   });
   if(options.clockAtAssign)f.clock(30,math.fixed(1));
   if(options.sourceUidAtAssign)write(actor.add(0x18),10);
   if(options.targetUidAtAssign)write(target.add(0x18),501);
  }
  const postAdd=expected.steps.find(r=>r.op==='local_add_extra');put(local,postAdd.modifier);
  const cancelQuery=expected.steps.find(r=>r.op==='get_isCancelled'&&r.holder.endsWith('.local'));
  if(cancelQuery){
   role('cancel',[local],()=>{},ptr(Number(cancelQuery.returned)));
   const entry=expected.steps.find(r=>r.op==='on_block_damage_enter');
   if(entry){
    put(local,entry.modifier);
    call(0x73b470,'entity_block_damage',[target,local],()=>{
     role('container_getter',[target],()=>{},h.container);
     call(0x6e1870,'container_block_damage',[h.container,local],()=>{
      if(!containerValid(54,'container_valid54'))return;
      const lease=withContainerModifiers(entries,()=>local,subscriber=>call(0x6c3980,'buff_block_damage',[subscriber.buff,local],()=>{
       const event54Actions=subscriber.event54Actions;
       if(valid(subscriber,54,event54Actions)){
        const out=runActions(subscriber,54,event54Actions,snapshot=>{
         if(options.event54Kind==='block'){
          const inner=math.executeBlock({modifier:entry.modifier,blackboard:expected.blackboard_after});
          assert.equal(inner.returned,false,'Cancelled local makes nested Block a native early false');
          call(0x4bc60,'event54_block_dispatch',[ptr(6),node,subscriber.bb,ptr(1),snapshot],()=>
           call(0x116dba0,'event54_block',[node,subscriber.bb,ptr(1),snapshot],()=>role('cancel',[snapshot.add(0x20)],()=>{},ptr(1)),ptr(0)),ptr(0));
          return false;
         }
         const choice=math.predicate(subscriber.currentBB,'dynamic');
         call(0x4bc60,'event54_predicate_dispatch',[ptr(6),predicateNode,subscriber.bb,ptr(1),snapshot],()=>{},ptr(Number(choice.returned)));
         return choice.returned;
        });copyBytes(out.add(0x20),local,0x98,0);subscriber.lastCopyback={lease:containerLeases.at(-1)?.id,event:54,holder:String(local),completed:true};
       }
      }));checkFinished(lease);
     });
    });
   }
   const effect=f.text(config.node.show_number?'common_buff_parry_02':'common_buff_parry_01');
   if(options.virtualFault==='target_ignore')write(f.enemyClass.add(0x140+108*16),ptr(0xdead000));
   if(options.virtualFault==='animator_ignore')write(f.totalClasses.EmptyAnimator.add(0x140+40*16),ptr(0xdead000));
   call(0x655970,'create_effect4',[f.controller,effect,target,ptr(0),ptr(0)],()=>
    call(0x655af0,'create_effect5',[f.controller,effect,target,ptr(0),ptr(0),ptr(0)],()=>
     call(0xaf06c0,'try_ignore_effect',[target,effect],()=>{
      if(!options.wrongGetterParent){role('getter',[target],()=>{},h.animator);role('getter',[target],()=>{},h.animator);}
      // EmptyAnimator whitelist is null, so stock TryIgnoreEffect returns
      // false. Its real slot40 and all hotfixes come from disk metadata.
      write(h.animator.add(0x68),ptr(0));
      call(0x625d20,'animator_ignore_effect',[h.animator,effect],()=>{},ptr(0));
     },ptr(0)),ptr(0)),ptr(0));
   if(options.wrongGetterParent){role('getter',[target],()=>{},h.animator);role('getter',[target],()=>{},h.animator);}
  }
  put(snapshot.add(0x20),expected.final);
 }
 const final=entries.at(-1).expected.final;
 const nativePreconditions={
  buffers:entries.map(e=>({buff:String(e.buff),enabled:e.buff.add(0x1fe).readU8(),requested:e.buff.add(0x200).readU8(),forceFinished:e.buff.add(0x1fa).readU8(),lifetimeLimited:e.buff.add(0x1f9).readU8(),sourceCachedUid:e.buff.add(0x20).readU32()})),
  sourceCachedPtr:String(actor.add(0x10).readPointer()),sourceObjectUid:actor.add(0x18).readU32(),modifierSourceCachedUid:original.add(8).readU32(),
  stateMachine:String(target.add(0x38).readPointer()),currentState:runningState.add(0x48).readS32(),dictionaryKey:stateEntries.add(0x28).readS32(),
  projectList:String(h.container.add(0x18).readPointer()),projectListClosedClass:String(f.totalClasses.DoubleBufferedList),
  genericClasses:Object.fromEntries([['DoubleBufferedList',1422],['ForwardEnumerator',1420],['BackwardEnumerator',1421]].map(([key,index])=>[key,{
   definition:String(f.totalGenericDefinitions.get(key)),imageDefinition:String(f.metadataExports.il2cpp_image_get_class(ptr(0),index)),constructed:String(f.totalClasses[key]),
   definitionMethods:f.methodTables.get(String(f.totalGenericDefinitions.get(key))).records.map(method=>String(method.readPointer())),
   constructedMethods:f.methodTables.get(String(f.totalClasses[key])).records.map(method=>String(method.readPointer()))}])),
  constructedEnumRoots:{forward:String(f.totalClasses.DoubleBufferedList.add(0xc0).readPointer().add(0x90).readPointer()),backward:String(f.totalClasses.DoubleBufferedList.add(0xc0).readPointer().add(0xd8).readPointer())},
  runningStateDomain:{stateCount:stateKeys.length,bucketCount:stateBucketCount,currentStateId,comparer:'NULL',defaultCache:'preinitialized exact GenericEqualityComparer<Int32>',
   dictionaryClass:String(f.totalClasses.StateDictionary),defaultClass:String(f.totalClasses.IntEqualityComparer),int32Class:String(f.totalClasses.Int32)},
  attributes:String(target.add(0xb0).readPointer()),eventPool:String(target.add(0xb8).readPointer()),recycleMap:String(f.controller.add(0x20).readPointer()),
  domain:'Finite wellformed managed inputs and pinned branch schedule; primitive CLR operations are abstracted, not a full Unity/CLR heap or DLL execution.'};
 const mitigation=f.context.syntheticMitigationPlan,attack=alloc();write(attack.add(mitigation.damageType),1);
 if(options.skill!==false){
  const skill=alloc(),data=alloc();write(skill,f.basicSkill);write(data,f.skillData);write(actor.add(0x3c8),skill);
  write(skill.add(0xa8),actor);write(skill.add(0xb0),data);write(data.add(0x50),f.text('native-chain-skill'));
  write(data.add(0x18),f.text('native_chain_skill'));write(data.add(0x10),f.text('NativeChain'));
  const begin=f.callback('OnSkillStart',f.character);call(Number(BigInt(begin.totalFixtureAddress.toString())-0x1000n),'skill_start',[actor]);
 }
 call(Number(BigInt(mitigation.outer.toString())-0x1000n),'formula',[target,actor,ptr(1),ptr(0),attack],()=>
  call(Number(BigInt(mitigation.final.toString())-0x1000n),'before',[attack],()=>{},ptr(math.fixed(incoming*2))),ptr(math.fixed(incoming)));
 if(options.staleSource){
  // Representation-level stale ObjectPtr: the referenced Character has been
  // reinitialized; existing Modifier/Buff caches retain UID10. No claim that
  // a particular live game object actually underwent this transition.
  const stringClass=actor.add(0x148).readPointer().readPointer(),newId=f.text('char_1040_blaze2');write(newId,stringClass);
  write(actor.add(0x148),newId);write(actor.add(0x18),11);write(actor.add(0x538).readPointer().add(0x6c),101);
  nativePreconditions.sourceAtApply={uid:actor.add(0x18).readU32(),modifierCachedUid:original.add(8).readU32(),buffCachedUid:buff.add(0x20).readU32(),nativeGetterExpected:null};
 }
 const apply=f.callback('ApplyModifier',f.entity),applyRva=Number(BigInt(apply.totalFixtureAddress.toString())-0x1000n);
 call(applyRva,'apply',[target,original,ptr(0)],()=>{
  options.beforeApply?.(extension());
  role('cancel',[original],()=>{},ptr(0));
  role('unit',[target,original,ptr(0)],()=>{
   role('entity',[target,original,ptr(0)],()=>{
    role('sp',[h.sp,original]);role('container_getter',[target],()=>{},h.container);
    role('buff_container',[h.container,original],()=>{
     assert(containerValid(10,'container_valid10'));
     const lease=withContainerModifiers(entries,()=>original,entry=>{
      const {buff,bb,node,actions,expected}=entry;
      call(0x6c7170,'buff',[buff,original],()=>{
      assert(valid(entry,10,actions));
      const out=runActions(entry,10,actions,snapshot=>{
       call(0x4bc60,'block_dispatch',[ptr(6),node,bb,ptr(1),snapshot],()=>
        call(0x116dba0,'block',[node,bb,ptr(1),snapshot],()=>blockBody(entry,snapshot),ptr(Number(expected.returned))),ptr(Number(expected.returned)));
       if(!expected.returned||options.withSuffix===false)return expected.returned;
       const choice=math.predicate(expected.blackboard_after,'dynamic');
       call(0x4bc60,'predicate_dispatch',[ptr(6),predicateNode,bb,ptr(1),snapshot],()=>{},ptr(Number(choice.returned)));
       if(!choice.returned)return false;
       call(0x4bc60,'finish_dispatch',[ptr(6),finishNode,bb,ptr(1),snapshot],()=>{
        call(0x10fecc0,'finish_execute',[finishNode,bb,ptr(1),snapshot],()=>
         call(0x6c18f0,'mark_finish',[buff,ptr(0)],()=>markFinished(entry)),ptr(1));
       },ptr(1));
       return true;
      });
      copyBytes(out.add(0x20),original,0x98,0);
      entry.lastCopyback={lease:containerLeases.at(-1)?.id,event:10,holder:String(original),completed:true};
      if(options.wrongRefWriteback)write(original.add(0x50),BigInt(expected.final.extra)+1n);
      if(options.finishBeforeDispose)checkFinished(containerLeases.at(-1));
     });
     });checkFinished(lease);
    });
    options.afterBuffs?.(extension());
    role('mode_finalize',[h.mode,target,original]);
   });
   const cancelled=final.delta_type===0||math.isZero(BigInt(final.value));
   role('cancel',[original],()=>{},ptr(Number(cancelled)));
   if(!cancelled){role('getter',[target],()=>{},h.animator);role('animator',[h.animator,original]);}
  });
  const cancelled=final.delta_type===0||math.isZero(BigInt(final.value));
  role('cancel',[original],()=>{},ptr(Number(cancelled)));
  if(!cancelled){
   role('mode_pre',[h.mode,target,original],()=>{},ptr(1));
   const hp=f.callback('SetHpInternal',f.entity),rva=Number(BigInt(hp.totalFixtureAddress.toString())-0x1000n);
   call(rva,'hp',[target],()=>{
    const requested=BigInt(final.value),currentHp=BigInt(target.add(0x40).readS64().toString()),debit=requested<currentHp?requested:currentHp;
    write(target.add(0x40),currentHp-debit);write(original.add(0x48),-debit);
    if(options.lethal){
     write(target.add(0x158),2);const finish=f.callback('OnFinish',f.enemyClass);
     call(Number(BigInt(finish.totalFixtureAddress.toString())-0x1000n),'enemy_finish',[target,ptr(2)]);
    }
   });
  }
 });
 if(options.skill!==false){const end=f.callback('OnSkillFinish',f.character);call(Number(BigInt(end.totalFixtureAddress.toString())-0x1000n),'skill_finish',[actor]);}
 const replay=options.sharedDriver||options.keepOwned?null:owned?.finish()??null,mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 let stopEvidence=null;
 if(options.inspectStop){
  const before=vm.runInContext('({sequence,acknowledged:eventStore.acknowledged,readThrough:eventStore.readThrough,retainedBytes:eventStore.retainedBytes})',f.context);
  const reply=f.context.rpc.exports.stop();
  const after=vm.runInContext('({sequence,acknowledged:eventStore.acknowledged,readThrough:eventStore.readThrough,retainedBytes:eventStore.retainedBytes})',f.context);
  stopEvidence={before,reply,after};
 }
 return {caseName,expected,mark,batch,events:batch.events,replay,calls,unobserved,snapshots,ownedEdgeErrors,
  layers:entries.map(entry=>entry.expected),feedbackWitnesses,nativePreconditions,stopEvidence,
  inputs:{nominal:incoming,hp:Math.min(startingHp,Number(BigInt(final.value))/4294967296),
   shield:Number(entries.reduce((sum,entry)=>sum+BigInt(entry.expected.absorbed_bits??0),0n))/4294967296},
  scope:(options.omitHooks||options.missingField||options.wrongContextCopy||options.wrongRefWriteback||options.finishBeforeDispose||options.wrongGetterParent||options.virtualFault||options.clockAtAssign||options.sourceUidAtAssign||options.targetUidAtAssign||options.staleSource||options.hotfix)
   ?'Adversarial owned observation/call faults against a stock numerical control; not a reachable stock-native positive or live game.'
   :'Owned stock branch schedule from independent numerical model; no live game or injected authority.'};
}
module.exports={run,setup,ownedDriver};
if(require.main===module)process.stdout.write(JSON.stringify(run(process.argv[2]??'pure',{owned:process.argv.includes('--owned')})));
