'use strict';
// Feed only callback inputs. The independent stock oracle implements the
// by-value assignment copy, including returns which perform no assignment.
const assert = require('node:assert/strict');
const {harness} = require('./event_probe_atomic_ledger_fixture');
const {installOwnedShield} = require('./event_probe_atomic_shield_layers_fixture');
const {executeBlock} = require('./shield_native_branch_oracle');
const fixed = x => BigInt(Math.round(x * 4294967296));
const scalar = x => Number(BigInt(x)) / 4294967296;

function run({base=40, unitValue=base, incoming=unitValue, layers=[], fault='', owned=true, directFrida=false, hp=200, pre=100,
              retirement=null, notifications=1, hpScope, returnCode, outcomeBits, type=1, chunks=[]}={}) {
  const {f, source, explicit, enemy} = harness({main:true, hitEvidence:true, shieldExecute:true, directFrida});
  f.installSyntheticMitigation();
  const target = enemy('enemy_flow', 501);
  f.write(target.add(0x40), fixed(hp));
  const held = owned && installOwnedShield(f, [source, explicit, target], {finishWitnesses:true,hpScope});
  const apply = f.callback('ApplyModifier', f.entity), take = f.callback('OnTakeDamage', f.unitClass);
  const call = () => ({threadId:1});
  const formula = () => {
    const plan = f.context.syntheticMitigationPlan, attack = f.alloc();
    f.write(attack.add(plan.damageType), type);
    const outer = f.hookAt(plan.outer), final = f.hookAt(plan.final), a=call(), b=call();
    outer.onEnter.call(a, [target, source, f.ptr(type), f.ptr(0), attack]);
    final.onEnter.call(b, [attack]); final.onLeave.call(b, f.ptr(fixed(pre)));
    outer.onLeave.call(a, f.ptr(fixed(base)));
  };
  if (fault !== 'no_formula') formula();
  if (fault === 'ambiguous') formula();
  const mod = f.modifier(source,target,base,0,type), root = call(), unit = call();
  apply.onEnter.call(root, [target,mod]);
  if (unitValue !== base) f.write(mod.add(0x30), fixed(unitValue));
  if (fault === 'late_entry') f.write(mod.add(0x30), fixed(base+1));
  take.onEnter.call(unit, [target,mod,f.ptr(0)]);
  const {state,observations}=applyBlocks(f,{source,explicit,target,mod,incoming,layers,fault,type});
  const loss=Math.min(hp,scalar(state.value)+(fault==='excess_debit'?1/4294967296:0));
  const raw=value=>f.write(target.add(0x40),value);
  function notify(){
    const mode=retirement, dirty=f.callback('OnAttributeDirty',f.entity);
    const ctx={threadId:mode==='foreign'?2:1};
    const args=[target,f.ptr(0),f.ptr(fixed(200))];
    const cid=target.add(0x148).readPointer();
    if(mode==='uid')f.write(target.add(0x18),607);
    if(mode==='cid')f.write(target.add(0x148),f.text('enemy_other'));
    if(mode==='open')raw(1n);
    dirty.onEnter.call(ctx,args);
    if(mode==='uid_exit')f.write(target.add(0x18),607);
    if(mode==='close')raw(1n);
    if(mode==='unobserved'){raw(1n);raw(0n);}
    if(mode==='nested'){
      const inner=call();dirty.onEnter.call(inner,args);dirty.onLeave.call(inner);
    }
    if(['tree','tree_change','tree_cross','tree_lost','tree_limit','tree_recycle'].includes(mode)){
      const setter=f.callback('SetHpInternal',f.entity);
      const direct=f.callback('SetHpInternalDirectly',f.entity);
      const a=call(), b=call();
      setter.onEnter.call(a,[target]);
      if(mode==='tree_change')raw(fixed(4));
      direct.onEnter.call(b,[target]);
      if(mode==='tree_recycle'){
        const recycle=f.callback('OnRecycle',f.bObject), child=call();
        recycle.onEnter.call(child,[target]);recycle.onLeave.call(child);
      }
      if(mode==='tree_change')raw(0n);
      if(mode==='tree_limit'){
        const nested=Array.from({length:33},()=>call());
        for(const c of nested)setter.onEnter.call(c,[target]);
        for(const c of nested.reverse())setter.onLeave.call(c);
      }
      if(mode==='tree_cross')setter.onLeave.call(a);
      if(mode!=='tree_lost')direct.onLeave.call(b);
      if(mode!=='tree_cross')setter.onLeave.call(a);
    }
    if(['rewrite','rewrite_restore','concurrent'].includes(mode)){
      const setter=f.callback('SetHpInternal',f.entity), w={threadId:mode==='concurrent'?2:1};
      setter.onEnter.call(w,[target]);
      if(mode==='rewrite_restore'){raw(1n);raw(0n);}
      setter.onLeave.call(w);
    }
    if(['fake','reborn','recycle'].includes(mode)){
      const name={fake:'DoFakeDeath',reborn:'DoReborn',recycle:'OnRecycle'}[mode];
      const hook=f.callback(name,mode==='recycle'?f.bObject:f.enemyClass), child=call();
      hook.onEnter.call(child,[target]);hook.onLeave.call(child);
    }
    if(mode!=='missing_exit')dirty.onLeave.call(ctx);
    if(mode==='uid'||mode==='uid_exit')f.write(target.add(0x18),501);
    if(mode==='cid')f.write(target.add(0x148),cid);
    raw(0n);
  }
  function retry() {
    const setter=f.callback('SetHpInternal',f.entity), ctx=call();
    setter.onEnter.call(ctx,[target]);
    if(retirement==='writer_changed')raw(fixed(7));
    if(retirement==='writer_uid')f.write(target.add(0x18),607);
    if(retirement!=='writer_open')setter.onLeave.call(ctx);
    if(retirement==='writer_uid')f.write(target.add(0x18),501);
    raw(0n);
  }
  function debit() {
    if (loss <= 0) return;
    const setter=f.callback('SetHpInternal',f.entity), w=call();
    let partial=0;
    for(const chunk of chunks){
      partial+=chunk;assert(partial<loss&&chunk>0);
      const write=call();setter.onEnter.call(write,[target]);
      f.write(target.add(0x40),fixed(hp-partial));setter.onLeave.call(write);
    }
    const wrapper=retirement==='wrapped'?call():null;
    if(wrapper)setter.onEnter.call(wrapper,[target]);
    setter.onEnter.call(w,[target]);
    f.write(target.add(0x40),fixed(hp-loss));
    if (loss===hp) {
      const finish=f.callback('OnFinish',f.enemyClass), d=call();
      f.write(target.add(0x158),2);
      finish.onEnter.call(d,[target,f.ptr(2)]);
      if(retirement==='inside')notify();
      finish.onLeave.call(d);
      if(retirement?.startsWith('writer_'))retry();
      else if(retirement&&!['inside','after','bare_order','returned'].includes(retirement)){
        for(let n=0;n<notifications;n++)notify();
      }
      if(retirement==='twice')notify();
      if(retirement==='repeat'){
        const second=call();finish.onEnter.call(second,[target,f.ptr(2)]);finish.onLeave.call(second);
      }
      if(retirement==='return')raw(1n);
    }
    if(!['missing_return','bare_order'].includes(retirement))setter.onLeave.call(w);
    if(wrapper)setter.onLeave.call(wrapper);
    if(retirement==='after')notify();
    if(retirement==='returned')retry();
    if(retirement==='return')raw(0n);
    f.write(mod.add(0x48),outcomeBits??fixed(-loss));
  }
  if (fault === 'early_debit') debit();
  take.onLeave.call(unit);
  if (fault !== 'early_debit') debit();
  if (fault === 'late_change') f.write(mod.add(0x30),fixed(incoming+1));
  if (fault === 'late_extra') f.write(mod.add(0x50),BigInt(state.extra)+1n);
  apply.onLeave.call(root,returnCode===undefined?undefined:f.ptr(returnCode));
  const replay = held ? held.finish() : null, mark=f.mark();
  const batch=f.context.rpc.exports.readEvents(0,mark.sequence),events=batch.events;
  const ack=f.context.rpc.exports.ackEvents(mark.sequence);
  return {events,mark,batch,ack,replay,observations};
}
function applyBlocks(f, {source,explicit,target,mod,incoming,layers,fault,type=1,keyPrefix='flow'}) {
  const call = () => ({threadId:1});
  const buffTake = f.callback('OnTakeDamage', f.buffClass);
  const block = f.callback('Execute', f.blockDamage), assign = f.callback('_AssignDynamicVar', f.blockDamage);
  let state = {damage_type:type, value:fixed(incoming), extra:0n, cancel:0};
  function writeModifier(p, m) {
    f.write(p,source); f.write(p.add(0x10),target); f.write(p.add(0x30),BigInt(m.value));
    f.write(p.add(0x48),0n); f.write(p.add(0x50),BigInt(m.extra));
    f.write(p.add(0x60),0); f.write(p.add(0x68),type); f.write(p.add(0x70),m.cancel);
  }
  writeModifier(mod,state);
  const observations=[];
  for (const [i, value] of layers.entries()) {
    const reject = value === null, resource = reject ? 100 : value;
    const oracle = executeBlock({modifier:state, blackboard:{dynamic:resource},
                                 node:{filter_damage:reject,damage_mask:0}});
    assert(oracle.final);
    const buff=f.alloc(),bb=f.alloc(),slots=f.alloc(),node=f.alloc(),snapshot=f.alloc();
    const caster=source.isNull()?explicit:source;
    f.write(buff,f.buffClass); f.write(buff.add(0x18),caster); f.write(buff.add(0x20),caster.add(0x18).readU32());
    f.write(buff.add(0xb8),bb);
    f.write(buff.add(0x208),f.text(keyPrefix+i)); f.write(buff.add(0x218),700+i); f.write(buff.add(0x27c),1);
    f.write(bb.add(0x18),1); f.write(bb.add(0x10),slots); f.write(slots.add(0x20),f.text('dynamic'));
    f.write(slots.add(0x28),resource);
    f.write(node,f.blockDamage); f.write(node.add(0x18),1); f.write(node.add(0x19),0); f.write(node.add(0x1a),0);
    f.write(snapshot.add(0x10),buff);
    const embedded=snapshot.add(0x20);
    writeModifier(embedded,oracle.initial);
    const owner=call(), exec=call();
    const ref=fault==='stale_buff_source'?buff.add(0x20):fault==='stale_modifier_source'?mod.add(8):
      fault==='stale_modifier_target'?mod.add(0x18):null;
    const generation=ref?.readU32();
    if(ref)f.write(ref,generation+1);
    buffTake.onEnter.call(owner,[buff,mod]);
    if(ref)f.write(ref,generation);
    // A re-entrant call can use the identical Buff and Modifier addresses.
    // Invalidate only its opening. Restore the fields before BlockDamage.
    let inner;
    if(fault==='nested_stale'||fault==='nested_no_modifier'||fault==='sibling_closed'||fault==='crossed_buff'){
      inner=call();
      const targetUid=mod.add(0x18).readU32();
      if(fault==='nested_stale')f.write(mod.add(0x18),targetUid+1);
      buffTake.onEnter.call(inner,[buff,['nested_no_modifier','sibling_closed'].includes(fault)?f.ptr(0):mod]);
      f.write(mod.add(0x18),targetUid);
      if(fault==='sibling_closed'){buffTake.onLeave.call(inner);inner=null;}
      if(fault==='crossed_buff')buffTake.onLeave.call(owner);
    }
    if(fault==='replaced_key')f.write(buff.add(0x208),f.text(keyPrefix+i));
    if(fault==='replaced_buff')f.write(buff.add(0x218),900+i);
    if(fault==='replaced_caster')f.write(buff.add(0x18),explicit);
    block.onEnter.call(exec,[node,bb,f.ptr(0),snapshot]);
    if (oracle.assign_copy && fault !== 'skip_assignment') {
      const cp=f.modifier(source.isNull()?explicit:source,target,scalar(oracle.assign_copy.value),0,type), a=call();
      writeModifier(cp,oracle.assign_copy);
      assign.onEnter.call(a,[node,bb,cp,f.ptr(BigInt(oracle.resource_bits)),f.ptr(BigInt(oracle.absorbed_bits))]);
      f.write(slots.add(0x28),oracle.blackboard_after.dynamic);
      if(fault==='crossed_assign'){
        inner=call();buffTake.onEnter.call(inner,[buff,f.ptr(0)]);
      }
      assign.onLeave.call(a);
      if(fault==='crossed_assign'){buffTake.onLeave.call(inner);inner=null;}
    } else f.write(slots.add(0x28),oracle.blackboard_after.dynamic);
    writeModifier(embedded,oracle.final);
    if (!oracle.assign_copy) {
      if (fault === 'foreign_copy') f.write(embedded,explicit);
      if (fault === 'mutated_extra') f.write(embedded.add(0x50),BigInt(oracle.final.extra)+1n);
      if (fault === 'mutated_value') f.write(embedded.add(0x30),BigInt(oracle.final.value)+1n);
    }
    if(fault==='crossed_execute'){
      inner=call();buffTake.onEnter.call(inner,[buff,f.ptr(0)]);
    }
    block.onLeave.call(exec);
    state=oracle.final;
    writeModifier(mod,state);
    if(fault==='late_key')f.write(buff.add(0x208),f.text(keyPrefix+i));
    if(inner)buffTake.onLeave.call(inner);
    if(fault!=='crossed_buff')buffTake.onLeave.call(owner);
    observations.push({entry:oracle.initial,exit:oracle.final,assignment:oracle.absorbed_bits});
  }
  return {state,observations};
}
module.exports = {run, applyBlocks};
