const assert=require('node:assert/strict'),path=require('node:path');
const {fixture}=require('./native_pc_frida_probe_fixture.js');
function world(platform){const f=fixture({platform,settlement:true,sourcePath:path.resolve(platform==='native_pc'?'event_probe_native_pc.js':'event_probe_android2791.js')});f.clock(30,4294967296n);f.vm.runInContext('globalThis.demandStampCalls=0;const demandOriginalStampClock=probeAdapter.stampClock;probeAdapter.stampClock=function(...args){demandStampCalls++;return demandOriginalStampClock.apply(this,args);};',f.context);return f;}
const results=[];
for(const platform of ['native_pc','mumu']){
 const f=world(platform),hook=f.callback('OnTakeDamage',f.buffClass),call={threadId:7};
 const buffStamps=f.context.demandStampCalls;hook.onEnter.call(call,[f.ptr(0xdead)]);assert.equal(f.context.demandStampCalls,buffStamps,'Buff E must not stamp scope');
 assert.equal(call.pushed,true);assert.equal(f.vm.runInContext('stacks.get(7).length',f.context),1);
 hook.onLeave.call(call);assert.equal(f.context.demandStampCalls,buffStamps,'Buff L must not stamp scope');assert.equal(f.vm.runInContext('stacks.has(7)',f.context),false);
 assert.equal(f.vm.runInContext('active',f.context),0);assert.equal(f.context.rpc.exports.mark().shield_unknown,false);
 results.push({platform,case:'unreadable_buff_without_block',stack_balanced:true,shield_unknown:false});
 const g=world(platform),source=g.unit('char_147_shining',10),target=g.unit('enemy_test',12),mod=g.modifier(source,target,40,-30,1);
 const buff=g.alloc(),bb=g.alloc(),array=g.alloc();g.write(buff,g.buffClass);g.write(buff.add(0x18),source);g.write(buff.add(0x208),g.managedString('shining_s_2'));g.write(buff.add(0x27c),1);g.write(bb.add(0x18),1);g.write(bb.add(0x10),array);g.write(array.add(0x20),g.managedString('dynamic'));g.write(array.add(0x28),15);
 const bh=g.callback('OnTakeDamage',g.buffClass),block=g.callback('_AssignDynamicVar',g.blockDamage),bc={threadId:1},sc={threadId:1};
 const beforeBuff=g.context.demandStampCalls;bh.onEnter.call(bc,[buff,mod]);assert.equal(g.context.demandStampCalls,beforeBuff,'Buff E no scope');const beforeBlock=g.context.demandStampCalls;block.onEnter.call(sc,[g.ptr(0),bb,mod,g.ptr(0),g.ptr(10n*4294967296n)]);assert.equal(g.context.demandStampCalls,beforeBlock,'Block E no scope');g.write(array.add(0x28),5);block.onLeave.call(sc);assert(g.context.demandStampCalls>beforeBlock,'Block L requires scope');const afterBlock=g.context.demandStampCalls;bh.onLeave.call(bc);assert.equal(g.context.demandStampCalls,afterBlock,'Buff L no scope');
 const mark=g.context.rpc.exports.mark(),batch=g.context.rpc.exports.readEvents(0,mark.sequence),event=batch.events.find(e=>e.kind==='shield_absorbed');
 assert(event);assert.equal(event.amount,10);assert.equal(event.proof.before,15);assert.equal(event.proof.after,5);assert.equal(event.proof.incoming,40);
 results.push({platform,case:'block_reads_parent_buff_and_blackboard_at_own_edges',amount:event.amount,before:event.proof.before,after:event.proof.after});
 const bad={threadId:1},badBlock={threadId:1};bh.onEnter.call(bad,[g.ptr(0xdead),mod]);block.onEnter.call(badBlock,[g.ptr(0),bb,mod,g.ptr(0),g.ptr(1n*4294967296n)]);block.onLeave.call(badBlock);bh.onLeave.call(bad);assert.equal(g.context.rpc.exports.mark().shield_unknown,true);results.push({platform,case:'block_bad_parent_buff_is_unknown',shield_unknown:true});
}
// The ordinary Buff capture gate depends on the nearest raw Apply, even when
// that Apply never entered the damage ledger. Exercise the registered callbacks
// against both live fixture memory and the actual clock-only replay contract.
const {harness}=require('./event_probe_atomic_ledger_fixture.js');
const {ownedFields}=require('./native_pc_owned_field_fixture.js');
function nestedBuff(kind,capture){
 const {f,source,explicit,enemy,spawn,writeHp,apply}=harness({main:true,hitEvidence:true,shieldExecute:true});
 const c=f.context,evaluate=code=>f.vm.runInContext(code,c);
 const first=enemy('enemy_parent',501),second=enemy('enemy_child',502);
 for(const t of [first,second])f.write(t.add(0x40),100n<<32n);
 const outer=f.modifier(source,first,40,0,2);
 const inner=kind==='null_apply'?f.ptr(0):f.modifier(kind==='foreign_apply'?enemy('enemy_foreign',503):explicit,second,40,0,2);
 const parent=spawn(outer,first),child=spawn(inner,second);
 assert(parent.atomicFrameId&&parent.tracksModifier);
 assert.equal(evaluate('activeApplyScopes.get(1).length'),2);
 // C8 observes a real modifier even when the attacker is not a player.
 assert.equal(evaluate('activeModifiers.get(1).length'),kind==='null_apply'?1:2);
 if(kind==='foreign_apply')assert.equal(child.settlementDomainEntry.kind,'potential');
 if(kind==='null_apply')assert.equal(child.settlementDomainEntry.kind,'unknown');
 const hook=f.callback('OnTakeDamage',f.buffClass),call={threadId:1};
 const buff=f.alloc(),key=f.text('copy_shield');
 const classes=Object.fromEntries([...f.ownedClasses.values()].map(x=>[x.name,x.klass.toString()]));
 f.write(key,f.ptr(classes.String));f.write(buff,f.buffClass);f.write(buff.add(0x18),source);
 f.write(buff.add(0x20),source.add(0x18).readU32());
 f.write(buff.add(0xb8),f.alloc());f.write(buff.add(0x208),key);f.write(buff.add(0x218),700);f.write(buff.add(0x27c),1);
 const args=[buff,kind==='match'?inner:kind==='null_buff_modifier'?f.ptr(0):outer];
 let opened=false;
 const enter=()=>{hook.onEnter.call(call,args);opened=!!call.atomicShieldBuff;assert.equal(call.pushed,true);};
 const leave=()=>hook.onLeave.call(call);
 if(capture==='direct'){enter();leave();}
 else{
  const clock=evaluate('clock'),held=ownedFields(f,{clock,string_class:classes.String,atomic_shield_copy:true,
   skill_offsets:evaluate('({...skillF})'),immutable_class_parents:true,classes});
  const plan=evaluate("nativeCapturePlan('Buff.OnTakeDamage',ptr(1),nativeCaptureMetadata)");
  assert.equal(plan.buff_identity_demand,2);
  call.nativeCaptureInvocation='101';
  const read=c.__arkdpsOwnedRead;
  let identityReads=0;
  c.__arkdpsOwnedRead=(p,n)=>{if(p<clock.value||p+BigInt(n)>clock.value+12n)identityReads++;return read(p,n);};
  try{
   for(const edge of ['entry','leave']){
    const full=capture==='full'&&edge==='entry';
    const fields=plan.fields.filter(field=>field.phase===edge&&(full||field.role!=='body'));
    if(!full)assert.equal(fields.length,2);
    const record={version:1,edge,checkpoint:0,invocation_id:call.nativeCaptureInvocation,thread_id:1,
     ...held.captureFields(fields,args,args,[]),facts:{mode_epoch:0,scope_mode_epoch:0,scope_revision:0,parent_checkpoints:[]}};
    identityReads=0;
    held.replay(record,edge==='entry'?enter:leave);
    const needsIdentity=kind==='match'&&edge==='entry';
    assert.equal(identityReads>0,needsIdentity,kind+' '+edge+' identity demand');
    assert.equal(c.fixtureSummary.complete,full||!needsIdentity,JSON.stringify(c.fixtureSummary));
    assert.equal(held.late(),0);
   }
  }finally{c.__arkdpsOwnedRead=read;held.restore();}
 }
 assert.equal(evaluate('stacks.has(1)||atomicShieldCopyQuality().atomic_shield_copy_diagnostics.pending_buff_windows!==0'),false);
 if(child.atomicFrameId){f.write(inner.add(0x48),-10n<<32n);writeHp(second,90);}
 apply.onLeave.call(child);f.write(outer.add(0x48),-10n<<32n);writeHp(first,90);apply.onLeave.call(parent);
 assert.equal(evaluate('activeApplyScopes.has(1)||activeModifiers.has(1)||active!==0'),false);
 const mark=f.mark(),batch=c.rpc.exports.readEvents(0,mark.sequence);
 return JSON.parse(JSON.stringify({opened,events:batch.events,hp_context:batch.hp_context,
  diagnostics:mark.atomic_shield_copy_diagnostics,shield_unknown:mark.shield_unknown,enemy_damage_unknown:mark.enemy_damage_unknown}));
}
for(const kind of ['outer_below_inner','foreign_apply','null_apply','null_buff_modifier','match']){
 const direct=nestedBuff(kind,'direct'),clocks=nestedBuff(kind,'clocks');
 assert.equal(direct.opened,kind==='match');
 assert(direct.events.some(event=>event.kind==='damage_settlement'));
 assert.equal(direct.diagnostics.buff_windows,1);
 assert.equal(direct.diagnostics.buff_windows_closed,kind==='match'?1:0);
 assert.equal(direct.diagnostics.rejections,0);
 assert.deepEqual(nestedBuff(kind,'full'),direct);
 if(kind==='match'){
  assert.equal(clocks.opened,false);
  assert.equal(clocks.diagnostics.reasons.buff_open_unavailable,1);
 }else assert.deepEqual(clocks,direct);
 results.push({platform:'native_pc',case:'buff_nearest_apply_'+kind,requires_identity:direct.opened});
}
console.log(JSON.stringify({kind:'damage_demand_owned_semantics',results}));
