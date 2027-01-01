"""Reconcile one original against its own debit, including re-entrant retirement.

The fixture supplies callback inputs only. A non-damaging child is independent
of the setter tree. Its target alone cannot decide who paid the original.
"""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from test_atomic_accumulator import node
from test_atomic_hp_main_integration import ordinary


@pytest.fixture(scope="module")
def originals():
    return node(r"""
const assert = require('node:assert/strict');
const {harness} = require('./tests/event_probe_atomic_ledger_fixture');
const {installOwnedShield} = require('./tests/event_probe_atomic_shield_layers_fixture');
const {applyBlocks} = require('./tests/ledger_resource_flow_fixture');
const fixed = n => BigInt(n * 4294967296);
const call = () => ({threadId:1});

function record(type, variant) {
  const {f, source, explicit, enemy} = harness({main:true, hitEvidence:true, shieldExecute:true});
  const target = enemy('enemy_flow', 501);
  const raw = n => f.write(target.add(0x40),fixed(n));
  raw(25);
  const held = installOwnedShield(f,[source,explicit,target],{finishWitnesses:true});
  f.installSyntheticMitigation();
  const plan=f.context.syntheticMitigationPlan, attack=f.alloc(), calc=call(), pre=call();
  const outer=f.hookAt(plan.outer), final=f.hookAt(plan.final);
  f.write(attack.add(plan.damageType),type);
  outer.onEnter.call(calc,[target,source,f.ptr(type),f.ptr(0),attack]);
  final.onEnter.call(pre,[attack]);
  final.onLeave.call(pre,f.ptr(fixed(100)));
  outer.onLeave.call(calc,f.ptr(fixed(40)));

  const apply=f.callback('ApplyModifier',f.entity), take=f.callback('OnTakeDamage',f.unitClass);
  const setter=f.callback('SetHpInternal',f.entity), finish=f.callback('OnFinish',f.enemyClass);
  const dirty=f.callback('OnAttributeDirty',f.entity);
  const root=call(), unit=call(), writer=call(), end=call();
  const mod=f.modifier(source,target,40,0,type);
  apply.onEnter.call(root,[target,mod]);
  const incoming=variant==='adjusted'?55:40;
  f.write(mod.add(0x30),fixed(incoming));
  take.onEnter.call(unit,[target,mod,f.ptr(0)]);
  applyBlocks(f,{source,explicit,target,mod,incoming,layers:[],type});
  take.onLeave.call(unit);
  const wrapper=variant.startsWith('wrapper')?call():null;
  if (wrapper) setter.onEnter.call(wrapper,[target]);
  setter.onEnter.call(writer,[target]);
  raw(0);
  f.write(target.add(0x158),2);
  finish.onEnter.call(end,[target,f.ptr(2)]);
  let pendingChild;
  if (!['plain','rewrite'].includes(variant)) {
    const receiver=variant==='other'?explicit:target, child=call();
    const childMod=f.modifier(source,receiver,0,0,0);
    const oldId=target.add(0x148).readPointer();
    if (variant==='changed_id') f.write(target.add(0x148),f.text('enemy_replacement'));
    apply.onEnter.call(child,[receiver,childMod]);
    if (variant==='changed_id') f.write(target.add(0x148),oldId);
    if (variant==='deep') {
      const middle=call(), leaf=call();
      apply.onEnter.call(middle,[explicit,f.modifier(source,explicit,0,0,0)]);
      apply.onEnter.call(leaf,[target,f.modifier(source,target,0,0,0)]);
      apply.onLeave.call(leaf);
      apply.onLeave.call(middle);
    }
    if (variant==='bad_endpoint') raw(3);
    if (['inside','inside_change','writer_first'].includes(variant)) pendingChild=child;
    else apply.onLeave.call(child);
    if (variant==='bad_endpoint') raw(0);
  }
  if (!pendingChild) finish.onLeave.call(end);
  if (!['plain','same_only'].includes(variant)) {
    const notice=call(), nested=call();
    dirty.onEnter.call(notice,[target,f.ptr(0),f.ptr(fixed(200))]);
    setter.onEnter.call(nested,[target]);
    if (variant==='changed'||variant==='inside_change') raw(4);
    if (['tree','changed','inside','inside_change'].includes(variant)) {
      const direct=f.callback('SetHpInternalDirectly',f.entity), inner=call();
      direct.onEnter.call(inner,[target]);
      raw(0);
      direct.onLeave.call(inner);
    }
    if (variant==='reused') f.write(target.add(0x18),607);
    setter.onLeave.call(nested);
    if (variant==='reused') f.write(target.add(0x18),501);
    dirty.onLeave.call(notice);
  }
  if (variant==='writer_first') setter.onLeave.call(writer);
  if (pendingChild) {
    apply.onLeave.call(pendingChild);
    finish.onLeave.call(end);
  }
  if (variant==='wrapper_change') raw(4);
  if (variant!=='writer_first') setter.onLeave.call(writer);
  if (wrapper) {
    raw(0);
    setter.onLeave.call(wrapper);
  }
  const outcome=variant==='wrong_sign'?25:variant==='wrong_amount'?-24:-25;
  f.write(mod.add(0x48), fixed(outcome));
  apply.onLeave.call(root,variant==='no_return'?undefined:f.ptr(1));
  const replay=held.finish(), mark=f.mark(), batch=f.context.rpc.exports.readEvents(0,mark.sequence);
  assert.equal(replay.late_live_reads,0,variant);
  assert.equal(mark.error,null,variant);
  assert.equal(f.context.rpc.exports.ackEvents(mark.sequence).acknowledged,batch.events.length);
  return {events:batch.events,mark,batch};
}

const rows={};
for (const type of [1,2,3]) {
  for (const variant of ['plain','rewrite','same_only','same','other','tree','inside','deep','wrapper','adjusted'])
    rows[type+'_'+variant]=record(type,variant);
}
for (const variant of ['wrong_sign','wrong_amount','no_return','changed','reused','inside_change','bad_endpoint','writer_first','changed_id','wrapper_change'])
  rows['2_'+variant]=record(2,variant);
console.log(JSON.stringify(rows));
""")


def read_payment(report):
    raw = report["events"]
    hit, = (event for event in raw if event["kind"] == "damage_settlement")
    seq = hit["sequence"]
    batch = preflight_settlements(raw, 8, 8)
    assert set(batch.hp) == {seq}
    _, observer, capture, records = ordinary(report, "native_pc", capability=8)
    first = capture.sample()
    row = first["rows"][hit["source"]]
    assert row["damage"] == 2000  # Independent client total from ordinary().
    observer.records = deepcopy(records)
    assert capture.sample()["rows"] == first["rows"]
    assert sum(item.hits for item in capture.adapter.statistics.settled.values()) == 1
    return batch.hp[seq], row["settled_damage"]


@pytest.mark.parametrize("kind,school", [(1, "physical"), (2, "arts"), (3, "true")])
@pytest.mark.parametrize("variant", ["plain", "rewrite", "same_only", "same", "other", "tree", "inside", "deep", "wrapper", "adjusted"])
def test_one_owned_debit_survives_zero_balance_notifications(originals, variant, kind, school):
    debit, lane = read_payment(originals[f"{kind}_{variant}"])
    assert debit == 25
    amount = 55 if variant == "adjusted" else 40
    assert lane["observed_damage"] == amount
    assert lane["effective_damage"] == 25
    assert lane["overkill_damage"] == amount - debit
    assert lane["effective_damage_by_type"] == {school: 25}
    assert lane["unverified_hits"] == 0


@pytest.mark.parametrize("variant", ["wrong_sign", "wrong_amount", "no_return", "changed", "reused", "inside_change", "bad_endpoint", "writer_first", "changed_id", "wrapper_change"])
def test_an_inconsistent_or_incomplete_original_cannot_pay_from_final_zero(originals, variant):
    debit, lane = read_payment(originals[f"2_{variant}"])
    assert debit is None
    assert lane["effective_damage"] is None
    assert lane["overkill_damage"] is None
    assert lane["unverified_hits"] == 1


@pytest.mark.parametrize("tamper", ["open", "close", "both", "generation", "movement", "edge", "version", "reborn", "recycled", "repeated"])
def test_replay_rejects_fabricated_child_continuity(originals, tamper):
    raw = deepcopy(originals["2_inside"]["events"])
    body = raw[-1]["proof"]["atomic_hp_commit"]
    parent, child = body["frames"]
    window, = body["write_windows"]
    assert window["version"] == 2 and window["edges"][0][2] == child["frame_id"]
    assert window["edges"][-1][2] == parent["frame_id"]
    if tamper in ("open", "close", "both"):
        child["hp_endpoints"] = [int(tamper != "close"), int(tamper != "open")]
    elif tamper == "generation":
        child["target_uid"] = "9876"
    elif tamper == "movement":
        child["hp_loss"] = 1
    elif tamper in ("reborn", "recycled", "repeated"):
        body["interruptions"][0][3] = "post_finish_" + tamper
    elif tamper == "version":
        window["version"] = 1
    else:
        window["edges"][0][3] = 1
    with pytest.raises(ValueError, match="atomic HP"):
        preflight_settlements(raw, 8, 8)
