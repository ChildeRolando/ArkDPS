'use strict';
// Diagnostic input schedule, independently grounded in frozen disk tables.
// Reuse only generic mock/owned-capture machinery; replace the old metadata
// source and entire synthetic Block body. No authority or fact is authored.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),assert=require('node:assert/strict');
const oracle=require('./fixtures/atomic/shield-total-trace-native-metadata.json');
const filename=path.resolve(__dirname,'event_probe_shield_total_fixture.js');
let source=fs.readFileSync(filename,'utf8');
const once=(before,after)=>{assert.equal(source.split(before).length,2,'Unique trace machinery edit: '+before);source=source.replace(before,after);};
const begin=source.indexOf('const runtime='),end=source.indexOf('const NEGATIVE_MODES=');assert(begin>=0&&end>begin);
const fields=key=>Object.fromEntries(oracle.classes.find(row=>row.key===key).fields
 .filter(row=>row.name.startsWith('__Hotfix')).map(row=>[row.name,Number(row.offset)]));
source=source.slice(0,begin)+'const SPECS='+JSON.stringify(oracle.specs)+';\nconst GATES='+JSON.stringify({BUFF:fields('Buff'),BLOCK:fields('BlockDamage')})+';\n'+source.slice(end);
// Large frozen class field tables need their own non-overlapping mock pages.
once("let baseSource=fs.readFileSync(baseFile,'utf8');",`let baseSource=fs.readFileSync(baseFile,'utf8').replace('next += 0x2000','next += 0x10000').replace('size <= 128','size <= 4096');
baseSource=baseSource.replace('view.setInt32(offset, Number(value), true);',\`view.setInt32(offset, Number(value), true);
          for(let j=1;j<4&&offset+j<size;j++){const cell=memory.get(this.add(offset+j).toString());
           if(typeof cell==='number')view.setUint8(offset+j,cell);}\`);`);
const metadata=`
  const traceOracle=${JSON.stringify(oracle.classes)};
  for(const row of traceOracle){
   const k=totalClass(row.full,row.key);
   if(!k.add(0xb8).readPointer?.())throw Error('Class static storage');
   let blob;try{blob=k.add(0xb8).readPointer();}catch{blob=ptr(0);}
   if(blob.isNull()){blob=alloc();write(k.add(0xb8),blob);}
   for(let i=0;i<0x1000;i+=8)write(blob.add(i),ptr(0));
   for(const field of row.fields)totalField(k,field.name,Number(field.offset),field.name.includes('__Hotfix'));
   for(const method of row.methods){if(globals.traceMissingObserver&&row.key==='Entity'&&method.name==='OnBlockDamage')continue;totalMethod(k,method.name,method.argc,method.rva);}
   if(row.key==='IsBlackboardZero'){
    write(k.add(0x18),text(''));totalDeclaring.set(k.toString(),nodes);write(k.add(0x58),totalClasses.ActionNode);
    for(const [slot,rva]of [[4,0x10ec3b0],[5,0x1095430],[6,0x10ec240]]){
     write(k.add(0x140+slot*16),ptr(0x1000+rva));write(k.add(0x148+slot*16),ptr(0));
    }
   }
  }
  // Stand-in enumeration obtains indices from the disk table, not a producer
  // diagnostic class-index map. Missing unrelated rows remain null.
  for(const row of traceOracle)if(row.definition_index!==null){const k=totalClasses[row.key];
   const old=classes.indexOf(k);if(old>=0)classes[old]=ptr(0);
   while(classes.length<=row.definition_index)classes.push(ptr(0));classes[row.definition_index]=k;
  }
`;
// New classes can lack static storage until the independent seed is applied.
const safeMetadata=metadata.replace("   if(!k.add(0xb8).readPointer?.())throw Error('Class static storage');\n",'');
once("  const totalArrayClass=klass('ActionNode[]','Torappu.Battle.Action',{});",safeMetadata+"\n  const totalArrayClass=klass('ActionNode[]','Torappu.Battle.Action',{});");
once("function setup({platform='native_pc',main=true,newFlag=true}={}){", "function setup({platform='native_pc',main=true,newFlag=true,missingObserver=false,observerCapabilityCase=null}={}){");
once('arkdpsAtomicShieldTotal:newFlag}}','arkdpsAtomicShieldTotal:newFlag,traceMissingObserver:missingObserver,traceObserverCapabilityCase:observerCapabilityCase}}');
// Exercise the real first installer and actual Interceptor registration set.
// Only native contract preparation is a mechanical stub, avoiding a duplicate
// cold bootstrap in this JS harness; it never supplies readiness or authority.
once("const base=new Module(baseFile,module);",`insert("  const source = loadProbeSource(sourcePath,researchHpReference&&context.arkdpsCollectEnemyHpChanges===true);",
 \`  let source = loadProbeSource(sourcePath,researchHpReference&&context.arkdpsCollectEnemyHpChanges===true);
  if(globals.traceObserverCapabilityCase!==null&&globals.traceObserverCapabilityCase!==undefined){
   const before='\\\\ninstallAtomicShieldTotalHooks();\\\\n';
   assert.equal(source.split(before).length,2,'First real total installer');
   source=source.replace(before,\\\`\\\\n{
    const previousPrepare=probeAdapter.prepareCaptureHook;
    globalThis.tracePreparedHooks=[];
    probeAdapter.prepareCaptureHook=(address,callbacks)=>tracePreparedHooks.push({address:String(address),name:callbacks.arkdpsName});
    globalThis.arkdpsNativeAsyncCapture=true;
    if(traceObserverCapabilityCase==='missing')delete globalThis.__nativeCaptureCapabilities;
    else globalThis.__nativeCaptureCapabilities=()=>{if(traceObserverCapabilityCase==='throws')throw Error('Capability unavailable');return traceObserverCapabilityCase==='missing_field'?{}:{diagnostic_observer_version:traceObserverCapabilityCase};};
    installAtomicShieldTotalHooks();
    globalThis.arkdpsNativeAsyncCapture=false;
    probeAdapter.prepareCaptureHook=previousPrepare;
   }\\\\n\\\`);
  }\`);
const base=new Module(baseFile,module);`);
once(' const entries=new WeakMap(),buffs=[],complete=[],plans=new Map();let serial=800000;',
 ' const entries=new WeakMap(),buffs=[],complete=[],plans=new Map(),physical=[];let serial=800000;');
once("  if(which==='entry'){invocation.nativeCaptureInvocation=String(++serial);entries.set(invocation,args);}",
 "  if(which==='entry'){invocation.nativeCaptureInvocation=String(++serial);invocation.traceNativeParent=physical.at(-1)??'0';physical.push(invocation.nativeCaptureInvocation);entries.set(invocation,args);}");
once('   fields:[...body.fields,...guards.fields],segments:[...body.segments,...guards.segments],',
 "   ...(h.traceOptions?.missingNativeParent?{}:{parent_invocation_id:invocation.traceNativeParent}),\n   fields:[...body.fields,...guards.fields],segments:[...body.segments,...guards.segments],");
once("  complete.push(c.fixtureSummary.complete);", "  if(which==='leave'){assert.equal(physical.pop(),invocation.nativeCaptureInvocation);}\n  complete.push(c.fixtureSummary.complete);");
once('owned_read_failures:failures,projection_failures:projectionFailures',
 'owned_read_failures:failures,projection_failures:projectionFailures,native_arg_masks:Object.fromEntries([...plans].map(([name,plan])=>[name,plan.arg_mask]))');
once("  const guards=held.captureFields(graph.fields.map((field,i)=>({...field,field_id:50000+i})),[],[],[]);",`  if(h.traceOptions?.missingField){
   const missing=plan.fields.filter(field=>field.phase===which&&field.name===h.traceOptions.missingField).map(field=>field.field_id);
   for(const field of body.fields)if(missing.includes(field.field_id))field.status='field_unreadable';
   body.segments=body.segments.filter(segment=>!missing.includes(segment.field_id));
  }
  if(h.traceOptions?.missingObserverFields&&name==='Total.block_damage_observer.73b470'){
   for(const field of body.fields)field.status='field_unreadable';body.segments=[];
  }
  const guards=held.captureFields(graph.fields.map((field,i)=>({...field,field_id:50000+i})),[],[],[]);`);
const runStart=source.indexOf("function run(mode='mixed',options={}){");assert(runStart>0);
source=source.slice(0,runStart)+`
function run(mode='pure',options={}){
 assert(['pure','zero','edge_capacity'].includes(mode),'Diagnostic scenario');
 const sourceType=options.sourceType??1;
 const h=options.sharedHandle??setup(options),{f,source:actor,target}=h;h.traceOptions=options;
 if(options.disableTrace){f.context.traceDisable=true;vm.runInContext('atomicShieldTraceEnter=function(){};atomicShieldTraceLeave=function(){};atomicShieldTraceOpen=function(){};atomicShieldTracePublish=function(){return null;};',f.context);}
 const owned=options.sharedDriver??(options.owned?ownedDriver(h):null),trace=[],roots=[];
 const call=(hook,label,args,body=()=>{},result=f.ptr(0))=>{
  const invocation={threadId:1};trace.push({event:'entry',label,args:args.map(x=>String(x))});
  if(owned)owned.edge(hook,label,'entry',invocation,args);else hook.onEnter.call(invocation,args);
  body();
  if(owned)owned.edge(hook,label,'leave',invocation,args,result);else hook.onLeave.call(invocation,result);
  trace.push({event:'leave',label,result:String(result)});
 };
 const role=(name,args,body=()=>{},result=f.ptr(0))=>{
  const row=SPECS.find(x=>x.role===name&&(name!=='animator'||x.key==='EmptyAnimator'));assert(row,name);
  let hook;try{hook=f.hookAt(f.ptr(0x1000+row.rva));}catch(error){if(options.newFlag!==false)throw error;body();return;}
  call(hook,name,args,body,result);
 };
 const dispatch=(label,args,body,result)=>{
  let hook;try{hook=f.hookAt(f.ptr(0x1000+0x4bc60));}catch(error){if(options.newFlag!==false)throw error;body();return;}
  call(hook,label,args,body,result);
 };
 const put=(p,value,extra=0n,cancel=0,delta=1)=>{
  for(let i=0;i<0x98;i+=4)f.write(p.add(i),0);
  f.write(p,actor);f.write(p.add(8),10);f.write(p.add(0x10),target);f.write(p.add(0x18),501);
  f.write(p.add(0x20),actor);f.write(p.add(0x28),10);f.write(p.add(0x30),fixed(value));
  f.write(p.add(0x48),0n);f.write(p.add(0x50),extra);f.write(p.add(0x58),f.ptr(0));
  f.write(p.add(0x60),0);f.write(p.add(0x64),delta);f.write(p.add(0x68),1);f.write(p.add(0x6c),0);f.write(p.add(0x70),cancel);
 };
 const invokeActions=(actions,bb,snapshot,body=()=>{},result=f.ptr(1))=>role('action_util',[actions,f.ptr(sourceType),bb,snapshot],body,result);
 const empty=()=>{const p=f.alloc();f.write(p,f.totalArrayClass);f.write(p.add(8),f.ptr(0));f.write(p.add(0x10),f.ptr(0));f.write(p.add(0x18),0);return p;};
 const plan=f.context.syntheticMitigationPlan,attack=f.alloc();f.write(attack.add(plan.damageType),1);
 const skill=f.alloc(),data=f.alloc();f.write(skill,f.basicSkill);f.write(data,f.skillData);f.write(actor.add(0x3c8),skill);
 f.write(skill.add(0xa8),actor);f.write(skill.add(0xb0),data);f.write(data.add(0x50),f.text('trace-skill'));f.write(data.add(0x18),f.text('trace_skill'));f.write(data.add(0x10),f.text('Trace'));
 call(f.callback('OnSkillStart',f.character),'skill_start',[actor]);
 call(f.hookAt(plan.outer),'formula',[target,actor,f.ptr(1),f.ptr(0),attack],()=>
  call(f.hookAt(plan.final),'before',[attack],()=>{},f.ptr(fixed(80))),f.ptr(fixed(40)));
 const original=f.modifier(actor,target,40,0,1);put(original,40);
 const buff=f.alloc(),bb=f.alloc(),keys=f.alloc(),node=f.alloc(),snapshot=f.alloc(),copy=f.alloc(),local=f.alloc();
 f.write(buff,f.buffClass);f.write(buff.add(0x18),actor);f.write(buff.add(0xb8),bb);f.write(buff.add(0x208),f.text('trace_shield'));f.write(buff.add(0x218),700);f.write(buff.add(0x27c),0);
 f.write(bb,f.totalClasses.Blackboard);f.write(bb.add(0x18),1);f.write(bb.add(0x10),keys);f.write(keys.add(0x20),f.text('dynamic'));f.write(keys.add(0x28),50);f.write(keys.add(0x30),f.ptr(0));
 for(let i=0;i<0x40;i+=4)f.write(node.add(i),0);f.write(node,f.blockDamage);f.write(node.add(0x18),1);f.write(node.add(0x19),0);f.write(node.add(0x1a),0);f.write(node.add(0x1b),0);f.write(node.add(0x20),f.ptr(0));
 f.write(snapshot.add(0x10),buff);put(snapshot.add(0x20),40);
 const actions=empty();f.write(actions.add(0x18),1);f.write(actions.add(0x20),node);
 let outerPredicate=null;
 if(options.outerSuffixCount!==undefined){
  assert(options.outerSuffixCount>=0&&options.outerSuffixCount<=62);
  outerPredicate=f.alloc();f.write(outerPredicate,f.totalClasses.IsBlackboardZero);
  f.write(outerPredicate.add(0x10),f.text('dynamic'));f.write(outerPredicate.add(0x18),1);
  f.write(actions.add(0x18),2+options.outerSuffixCount);f.write(actions.add(0x28),outerPredicate);
  for(let i=0;i<options.outerSuffixCount;i++)f.write(actions.add(0x30+i*8),node);
 }
 const apply=f.callback('ApplyModifier',f.entity),execute=f.callback('Execute',f.blockDamage),assign=f.callback('_AssignDynamicVar',f.blockDamage),buffHook=f.callback('OnTakeDamage',f.buffClass);
 let observer;try{observer=f.hookAt(f.ptr(0x1000+0x73b470));}catch{}
 call(apply,'apply',[target,original,f.ptr(0)],()=>{
  role('cancel',[original],()=>{},f.ptr(0));
  if(options.zeroEmptyAction||options.preFailureArrayCount){
   const array=empty(),copy=f.alloc();f.write(copy.add(0x10),f.ptr(0));put(copy.add(0x20),40);
   if(options.preFailureArrayCount){const invalid=f.alloc();f.write(invalid,f.entity);f.write(array.add(0x18),options.preFailureArrayCount);
    for(let i=0;i<options.preFailureArrayCount;i++)f.write(array.add(0x20+i*8),invalid);}
   invokeActions(array,bb,copy,()=>{},f.ptr(options.preFailureArrayCount?0:1));
  }
  role('unit',[target,original,f.ptr(0)],()=>{
   role('entity',[target,original,f.ptr(0)],()=>{
    role('sp',[h.sp,original]);role('container_getter',[target],()=>{},h.container);
    role('buff_container',[h.container,original],()=>{
     if(mode==='zero')return;
     call(buffHook,'buff',[buff,original],()=>{
      invokeActions(actions,bb,snapshot,()=>{
       dispatch('block_dispatch',[f.ptr(6),node,bb,f.ptr(sourceType),snapshot],()=>{
        call(execute,'block',[node,bb,f.ptr(sourceType),snapshot],()=>{
         put(copy,40,0n);
         call(assign,'assign',[node,bb,copy,f.ptr(fixed(50)),f.ptr(fixed(40))],()=>f.write(keys.add(0x28),10));
         put(local,40,fixed(40),0,1);
         role('cancel',[local],()=>{},f.ptr(0));
         put(local,40,fixed(40),3,0);
         const afterAdd=()=>{
          role('container_getter',[target],()=>{},h.container);
          const child=f.alloc();f.write(child.add(0x10),buff);put(child.add(0x20),40,fixed(40),3,0);
          if(options.predicateKey!==undefined){
           const predicate=f.alloc(),key=f.managedString(options.predicateKey),strings=[...f.ownedClasses.values()].find(x=>x.name==='String').klass;
           f.write(key,options.predicateFault==='class'?f.entity:strings);
           if(options.predicateFault==='negative_length')f.write(key.add(0x10),-1);
           if(options.predicateFault==='oversized_length')f.write(key.add(0x10),201);
           f.write(predicate,f.totalClasses.IsBlackboardZero);f.write(predicate.add(0x10),options.predicateFault==='missing_var'?undefined:key);f.write(predicate.add(0x18),1);
           const array=empty();f.write(array.add(0x18),1);f.write(array.add(0x20),predicate);
           let predicateBB=bb;
           if(options.predicateBBFault){
            predicateBB=f.alloc();const list=f.alloc();f.write(predicateBB,f.totalClasses.Blackboard);
            f.write(predicateBB.add(0x10),list);f.write(predicateBB.add(0x18),options.predicateBBFault==='duplicate'?2:1);
            for(let i=0;i<(options.predicateBBFault==='duplicate'?2:1);i++){
             f.write(list.add(0x20+i*24),f.text('dynamic'));f.write(list.add(0x28+i*24),10+i);
             f.write(list.add(0x30+i*24),options.predicateBBFault==='string'?f.text('number-looking-string'):f.ptr(0));
            }
           }
           const value=options.predicateKey==='dynamic'?0:1;
           invokeActions(array,predicateBB,child,()=>dispatch('predicate_dispatch',
            [f.ptr(6),predicate,predicateBB,f.ptr(sourceType),child],()=>{},f.ptr(value)),f.ptr(value));
          }else invokeActions(empty(),bb,child);
         };
         if(options.freshSourceUid!==undefined)f.write(actor.add(0x18),options.freshSourceUid);
         if(observer)call(observer,'on_block_damage',[target,local],afterAdd);else afterAdd();
         if(options.freshSourceUid!==undefined)f.write(actor.add(0x18),10);
         for(let i=0;i<(mode==='edge_capacity'?300:2);i++)role('getter',[target],()=>{},h.animator);
         put(snapshot.add(0x20),0,fixed(40),3,0);
        },f.ptr(options.returnAl??0x123401));
       },f.ptr(1));
       if(outerPredicate)dispatch('outer_predicate_dispatch',[f.ptr(6),outerPredicate,bb,f.ptr(sourceType),snapshot],()=>{},f.ptr(0));
      },f.ptr(outerPredicate?0:1));
      put(original,0,fixed(40),3,0);
     });
    });
    role('mode_finalize',[h.mode,target,original]);
   });
   role('cancel',[original],()=>{},f.ptr(mode==='zero'?0:1));
   if(mode==='zero'){role('getter',[target],()=>{},h.animator);role('animator',[h.animator,original]);}
  });
  role('cancel',[original],()=>{},f.ptr(mode==='zero'?0:1));
  if(mode==='zero'){
   role('mode_pre',[h.mode,target,original],()=>{},f.ptr(1));
   call(f.callback('SetHpInternal',f.entity),'hp',[target],()=>{f.write(target.add(0x40),fixed(60));f.write(original.add(0x48),fixed(-40));});
  }
  roots.push({original:String(original),outer_snapshot:String(snapshot),assign_copy:String(copy),block_local:String(local),
   assign_entry_extra_bits:'0',local_post_add_bits:String(fixed(40)),outer_pre_copyback_bits:'0'});
 });
 call(f.callback('OnSkillFinish',f.character),'skill_end',[actor]);
 const replay=options.sharedDriver?null:owned?.finish()??null,mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 return {mode,mark,batch,events:batch.events,replay,trace,roots,observer_installed:!!observer,
  oracle:'pinned disk diagnostic schedule, not a complete repaired authority oracle',inputs:{nominal:40,hp:mode==='zero'?40:0,shield:mode==='zero'?0:40}};
}
module.exports={run,setup,ownedDriver};
module.exports.runSession=(steps,options={})=>{
 const sharedHandle=setup(options),sharedDriver=options.owned?ownedDriver(sharedHandle):null;let last;
 for(const [mode,choice]of steps)last=run(mode,{...options,...choice,sharedHandle,sharedDriver});
 return {mark:last.mark,batch:last.batch,events:last.events,replay:sharedDriver?.finish()??null,
  scope:'Mechanical diagnostic quota stress; separately synthesized callback inputs, not a live/native gameplay oracle.'};
};
`;
const fixture=new Module(filename,module);fixture.filename=filename;fixture.paths=module.paths;fixture._compile(source,filename);
module.exports=fixture.exports;
if(require.main===module)process.stdout.write(JSON.stringify(module.exports.run(process.argv[2]??'pure',{owned:process.argv.includes('--owned')})));
