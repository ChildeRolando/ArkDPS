'use strict';
// Scalar layer receipts use production callbacks. Owned mode captures the
// callback's own entry/leave fields, with native-TLS-like Buff parent roots.
const vm=require('node:vm'),assert=require('node:assert/strict'),fs=require('node:fs');
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const fixed=n=>BigInt(Math.round(n*4294967296));

function installOwnedShield(f,actors,{missingUid=false,finishWitnesses=false,hpScope}={}){
 const base=require('./interleaved_parent_owned_callbacks.js').install(f,actors,{hpWriters:true,finishWitnesses,hpScope});
 const c=f.context,metadata=vm.runInContext('nativeCaptureMetadata',c);
 const held=require('./native_pc_owned_field_fixture.js').ownedFields(f,metadata,{reuseBridge:true});
 const graph=vm.runInContext('interleavedScope',c),original=f.callback,entries=new WeakMap(),buffs=new Map(),complete=[];
 let serial=100000;
 f.callback=(name,owner)=>{
  const callback=original(name,owner),isBuff=name==='OnTakeDamage'&&owner.equals(f.buffClass),
   isBlock=['_AssignDynamicVar','Execute'].includes(name)&&owner.equals(f.blockDamage);
  if(!isBuff&&!isBlock)return callback;
  c.shieldPlanLabel=isBuff?'Buff.OnTakeDamage':'BlockDamage.'+name;
  const plan=vm.runInContext('nativeCapturePlan(shieldPlanLabel,ptr(1),nativeCaptureMetadata)',c);
  const invoke=(edge,call,args)=>{
   let stack=buffs.get(call.threadId);if(!stack){stack=[];buffs.set(call.threadId,stack);}
   if(edge==='entry'){
    call.nativeCaptureInvocation=String(++serial);entries.set(call,args);
    if(isBuff)stack.push(args[0]);
   }else args=entries.get(call);
   const fields=plan.fields.filter(field=>field.phase===edge);
   const body=held.captureFields(fields,args,args,[stack.at(-1)]);
   if(missingUid&&isBlock&&edge==='leave'){
    const field=fields.find(field=>field.name==='buff.uid');
    for(const segment of body.segments)if(segment.field_id===field.field_id)segment.status='unreadable';
    body.fields.find(state=>state.field_id===field.field_id).status='field_unreadable';
   }
   const guards=held.captureFields(graph.fields.map((field,i)=>({...field,field_id:1000+i})),[],[],[]);
   const record={version:1,edge,checkpoint:0,invocation_id:call.nativeCaptureInvocation,thread_id:call.threadId,
    fields:[...body.fields,...guards.fields],segments:[...body.segments,...guards.segments],
    facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:700,parent_checkpoints:[]}};
   held.replay(record,()=>callback[edge==='entry'?'onEnter':'onLeave'].call(call,...(edge==='entry'?[args]:[])));
   complete.push(c.fixtureSummary.complete);assert(c.fixtureSummary.complete,JSON.stringify(c.fixtureSummary));
   if(isBuff&&edge==='leave'){stack.pop();if(!stack.length)buffs.delete(call.threadId);}
  };
  return {onEnter(args){return invoke('entry',this,args);},onLeave(){return invoke('leave',this);}};
 };
 return {finish(){const late=held.late();held.restore();const parent=base.finish();return {complete,
  late_live_reads:late+parent.late_live_reads,parent_complete:parent.complete};}};
}

function create({owned=false,main=true,platform='native_pc',missingUid=false}={}){
 const h=harness({main,platform}),{f,source,explicit,enemy}=h;
 const target=enemy('enemy_shield_fixture',501);f.write(target.add(0x40),fixed(100));
 const held=owned?installOwnedShield(f,[source,explicit,target],{missingUid}):null;
 const apply=f.callback('ApplyModifier',f.entity),block=f.callback('_AssignDynamicVar',f.blockDamage),buffHook=f.callback('OnTakeDamage',f.buffClass);
 const modifier=(actor=source,value=40,threadId=1)=>{
  const mod=f.modifier(actor,target,value,0,1),call={threadId};apply.onEnter.call(call,[target,mod]);return {mod,call};
 };
 const layer=(value=50,uid=700,key='fixture_shield')=>{
  const buff=f.alloc(),bb=f.alloc(),array=f.alloc();f.write(buff,f.buffClass);f.write(buff.add(0x18),source);
  f.write(buff.add(0x20),source.add(0x18).readU32());
  f.write(buff.add(0xb8),bb);f.write(buff.add(0x208),f.text(key));f.write(buff.add(0x218),uid);f.write(buff.add(0x27c),1);
  f.write(bb.add(0x18),1);f.write(bb.add(0x10),array);f.write(array.add(0x20),f.text('dynamic'));f.write(array.add(0x28),value);
  return {buff,bb,array};
 };
 const enter=(hit,shield,absorbed=10)=>{
  const parent={threadId:hit.call.threadId},call={threadId:hit.call.threadId};
  buffHook.onEnter.call(parent,[shield.buff,hit.mod]);
  block.onEnter.call(call,[f.ptr(0),shield.bb,hit.mod,f.ptr(0),f.ptr(fixed(absorbed))]);
  return {hit,shield,absorbed,parent,call};
 };
 const leave=(hold,{after,remaining,cancel}={})=>{
  f.write(hold.shield.array.add(0x28),after??hold.call.before-hold.absorbed);
  if(remaining!==undefined)f.write(hold.hit.mod.add(0x30),fixed(remaining));
  if(cancel!==undefined)f.write(hold.hit.mod.add(0x70),cancel);
  block.onLeave.call(hold.call);buffHook.onLeave.call(hold.parent);
 };
 const facts=hit=>{
  f.context.shieldFrameId=hit.call.atomicFrameId;f.context.shieldThread=hit.call.threadId;
  return JSON.parse(vm.runInContext('JSON.stringify((()=>{const tx=atomicTransactions.get(atomicTxKey(null,shieldThread));const frame=tx?.frames.get(shieldFrameId);return {layers:atomicShieldComponentFacts(frame),issue:frame?.shieldComponentIssue??null,debit:frame?.atomicShieldDebit??null,count:tx?.shieldComponentCount??0,component_state:!!(tx?.shieldComponentLayers||frame?.shieldLayers)};})())',f.context));
 };
 return {...h,target,apply,modifier,layer,enter,leave,facts,finish:()=>held?.finish()};
}

function run(mode,{owned=false,main=true,platform='native_pc'}={}){
 const h=create({owned,main,platform,missingUid:mode==='missing_uid'}),{f,source,explicit}=h;
 const p=h.modifier(),shield=h.layer();let child=null;
 if(mode==='parent_during_child')child=h.modifier(explicit,7);
 if(mode==='no_callback')return {parent:h.facts(p),replay:h.finish()};
 let hold=h.enter(p,shield,mode==='full'?40:mode==='zero'?0:10);
 if(mode==='overlap'){
  const nested=h.enter(p,shield,5);h.leave(nested,{after:45});
 }
 if(mode==='cross_thread'){
  child=h.modifier(explicit,7,2);const foreign=h.enter(child,shield,5);h.leave(foreign,{after:45});
 }
 if(mode==='identity_uid')f.write(shield.buff.add(0x218),701);
 if(mode==='buff_class')f.write(shield.buff,f.unitClass);
 if(mode==='modifier_source')f.write(p.mod,explicit);
 if(mode==='modifier_target_uid')f.write(h.target.add(0x18),502);
 if(mode==='modifier_type')f.write(p.mod.add(0x68),2);
 if(mode==='blackboard_pointer')f.write(shield.buff.add(0xb8),f.alloc());
 if(mode==='buff_key')f.write(shield.buff.add(0x208),f.text('other'));
 h.leave(hold,{after:mode==='gain'?55:mode==='full'?10:mode==='zero'?50:40,
  remaining:mode==='partial'?30:mode==='full'?0:mode==='modifier_amount'?39:undefined,
  cancel:mode==='cancel'?2:mode==='full'?3:undefined});
 if(mode==='continuous'||mode==='reuse'||mode==='discontinuity'||mode==='later_gain'){
  if(mode==='reuse')f.write(shield.buff.add(0x218),701);
  if(mode==='discontinuity')f.write(shield.array.add(0x28),35);
  if(mode==='later_gain')f.write(shield.array.add(0x28),45);
  hold=h.enter(p,shield,5);h.leave(hold,{after:mode==='discontinuity'?30:mode==='later_gain'?40:35});
 }
 if(mode==='two_layers'){const second=h.layer(30,701,'second_shield');h.leave(h.enter(p,second,5),{after:25});}
 const parent=h.facts(p),nested=child?h.facts(child):null;
 const replay=h.finish();
 return {parent,child:nested,replay};
}

function capacity(){
 const h=create(),p=h.modifier(undefined,10000),shield=h.layer(10000);
 for(let i=0;i<8192;i++)h.leave(h.enter(p,shield,1),{after:9999-i});
 const before=h.facts(p);
 h.f.context.shieldDetached=p.call.atomicFrameId;
 const detached=vm.runInContext('(()=>{const f=atomicTransactions.get(atomicTxKey(null,1)).frames.get(shieldDetached);const a=atomicShieldComponentFacts(f);a[0].before=-1;return atomicShieldComponentFacts(f)[0].before===10000;})()',h.f.context);
 h.leave(h.enter(p,shield,1),{after:1807});
 const after=h.facts(p);
 return {before:{layers:before.layers.length,count:before.count,absorbed:before.layers.reduce((n,x)=>n+x.absorbed,0),
  last_order:before.layers.at(-1).exit_order},after,detached};
}

function budget({unicode=false}={}){
 const h=create(),p=h.modifier(undefined,10000),shield=h.layer(10000,700,unicode?'盾'.repeat(200):'s');
 for(let i=0;i<8192;i++)h.leave(h.enter(p,shield,1),{after:9999-i});
 h.writeHp(h.target,95);h.f.write(p.mod.add(0x48),fixed(-5));h.f.write(p.mod.add(0x30),fixed(1808));
 h.apply.onLeave.call(p.call);
 const mark=h.f.mark(),batch=h.f.context.rpc.exports.readEvents(0,mark.sequence);
 vm.runInContext(fs.readFileSync('native_pc/native_event_runtime/publication.js','utf8')+
  '\n__arkdpsPublicationJournal.bindStore(eventStore.view());',h.f.context);
 h.f.context.shieldBudgetMark=mark;
 const publication=vm.runInContext(`(()=>{
  const j=__arkdpsPublicationJournal,p=j.publish({version:1,edge:'leave',ticket:'1',activity_begin:'2',activity_end:'3',closed_after:true,active_after:0},__arkdpsSnapshotPublication(shieldBudgetMark));
  const q={operation:'read',publication_token:p.native_publication.token,bounded_read_version:1,after:0,through:shieldBudgetMark.sequence};
  const a=j.read(q,n=>eventStore.served(n)),b=j.read(q,n=>eventStore.served(n));
  const canonical=JSON.stringify(a.events)===JSON.stringify(eventStore.events),frozen=eventStore.events.every(Object.isFrozen);
  const ack=j.ack(shieldBudgetMark.sequence,n=>eventStore.ack(n));
  return {stable:JSON.stringify(a)===JSON.stringify(b),canonical,frozen,capability:a.atomic_hp_settlement_version,
   bounded_read_version:a.bounded_read_version,acknowledged:ack.acknowledged,retained:eventStore.events.length,error:a.error};
 })()`,h.f.context);
 return {mark,events:batch.events,publication};
}

function terminalTransition(mode){
 const h=create(),{f,target}=h;
 if(mode==='heal_after_child'){
  const p=h.modifier(undefined,10),other=h.enemy('enemy_after_child',502);f.write(other.add(0x40),fixed(100));
  const mod=f.modifier(h.explicit,other,50,0,1),call={threadId:1};h.apply.onEnter.call(call,[other,mod]);
  const shield=h.layer();h.leave(h.enter({mod,call},shield,10),{after:40});
  h.writeHp(other,70);f.write(mod.add(0x48),fixed(-30));f.write(mod.add(0x30),fixed(40));h.apply.onLeave.call(call);
  h.writeHp(other,80);h.apply.onLeave.call(p.call);
  const mark=f.mark();return {mark,events:f.context.rpc.exports.readEvents(0,mark.sequence).events};
 }
 let cache=null;
 if(mode==='rebase'){
  const attributes=f.alloc();cache=f.alloc();f.write(target.add(0xb0),attributes);f.write(attributes.add(0x68),cache);
  f.write(cache.add(0x18),1);f.write(cache.add(0x20),0n);f.write(cache.add(0x28),fixed(200));f.write(cache.add(0x30),1);
 }
 const p=h.modifier(undefined,150),shield=h.layer();h.leave(h.enter(p,shield,10),{after:40});
 if(mode==='heal'){
  h.writeHp(target,0);f.write(p.mod.add(0x48),fixed(-100));h.writeHp(target,100);
 }else{
  const dirty=f.callback('OnAttributeDirty',f.entity),call={threadId:1};
  dirty.onEnter.call(call,[target,f.ptr(0),f.ptr(fixed(100))]);
  f.write(cache.add(0x28),fixed(100));h.writeHp(target,50);dirty.onLeave.call(call);
  h.writeHp(target,20);f.write(p.mod.add(0x48),fixed(-30));
 }
 f.write(p.mod.add(0x30),fixed(140));h.apply.onLeave.call(p.call);
 const mark=f.mark();return {mark,events:f.context.rpc.exports.readEvents(0,mark.sequence).events};
}

module.exports={create,run,installOwnedShield,capacity,budget,terminalTransition};
if(require.main===module){
 const out={};
 for(const platform of ['native_pc','mumu'])for(const mode of ['positive','partial','full','zero','two_layers','continuous','parent_during_child','no_callback',
  'overlap','cross_thread','identity_uid','modifier_source','modifier_target_uid','modifier_type','blackboard_pointer','buff_key','gain','cancel','reuse','discontinuity','later_gain'])
  out[platform+':'+mode]=run(mode,{platform});
 for(const mode of ['positive','partial','full','continuous','parent_during_child','missing_uid','buff_class','modifier_amount'])out['owned:'+mode]=run(mode,{owned:true});
 out.legacy=run('positive',{main:false});
 out.capacity=capacity();
 process.stdout.write(JSON.stringify(out));
}
