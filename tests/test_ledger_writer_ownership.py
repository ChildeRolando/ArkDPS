"""Actual HP writes, their wrappers and independent target boundaries in C8."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_accumulator import node


@pytest.fixture(scope='module')
def writers():
    return node("""
const {harness} = require('./tests/event_probe_atomic_ledger_fixture');
const vm = require('node:vm');
const fixed = n => BigInt(n) << 32n;
const modes = ['net', 'restored', 'one', 'stationary', 'lethal', 'multiple', 'wrapper_gap',
               'before_gap', 'missing_exit', 'same_zero', 'other_debit', 'own_child_debit',
               'alias', 'other_thread', 'interrupted', 'nested_gap', 'nested_zero', 'nonowner'];
function run(mode) {
  const {f, source, explicit, apply, writeHp, enemy, spawn, hp} = harness({
    main:true, hitEvidence:true, shieldExecute:true});
  const target=enemy('enemy_ledger', 510), other=enemy('enemy_second', 511);
  const raw=n=>f.write(target.add(0x40),fixed(n));
  raw(100);f.write(other.add(0x40),fixed(100));
  const parent=spawn(f.modifier(source,target,150,0,1),target);
  const enter = () => {
    const ctx={threadId:1};
    hp.onEnter.call(ctx,[target]);
    return ctx;
  };
  const exit = ctx => hp.onLeave.call(ctx);
  if (mode === 'same_zero') writeHp(target,100);
  else if (['other_debit','own_child_debit','nested_gap','nested_zero'].includes(mode)) {
    const unit=mode==='other_debit'?other:target;
    const child=spawn(f.modifier(explicit,unit,10,0,1),unit);
    if (mode==='nested_gap') raw(99);
    else if (mode!=='nested_zero') writeHp(unit,90);
    apply.onLeave.call(child);
    if (mode==='nested_gap') raw(100);
  } else if (mode === 'nonowner') {
    writeHp(other,90);
    writeHp(target,99);
  } else {
    const outer=enter();
    if (mode==='before_gap') raw(95);
    const middle=mode==='multiple'?enter():null;
    if (mode==='alias') f.write(target.add(0x18),999);
    if (mode==='other_thread') writeHp(target,80,{threadId:2});
    else if (mode==='missing_exit') {enter();raw(80);}
    else if (mode==='interrupted') {
      const child=spawn(f.modifier(explicit,target,20,0,1),target);
      writeHp(target,80);apply.onLeave.call(child);
    } else writeHp(target,mode==='stationary'?100:80);
    if (mode==='alias') f.write(target.add(0x18),510);
    if (mode==='wrapper_gap') raw(90);
    if (mode==='net'||mode==='multiple') writeHp(target,90);
    if (mode==='restored') writeHp(target,100);
    if (mode==='lethal') {
      const inner=enter(), finish=f.callback('OnFinish',f.enemyClass), d={threadId:1};
      raw(0);f.write(target.add(0x158),2);
      finish.onEnter.call(d,[target,f.ptr(2)]);finish.onLeave.call(d);exit(inner);
    }
    if (middle) exit(middle);
    exit(outer);
  }
  apply.onLeave.call(parent);
  const mark=f.mark(), batch=f.context.rpc.exports.readEvents(0,mark.sequence);
  return {mark,events:batch.events,notes:batch.hp_context};
}
console.log(JSON.stringify(Object.fromEntries(modes.map(m=>[m,run(m)]))));
""")


def parsed(sample):
    events = sample['events']
    hp, decisions = atomic_settlement_resolutions(events, 8, 8)
    return events[-1]['proof']['atomic_hp_commit'], hp, decisions


@pytest.mark.parametrize('mode,loss,heal,changes', [
    ('net', 20, 10, [(100, 80), (80, 90)]),
    ('restored', 20, 20, [(100, 80), (80, 100)]),
    ('one', 20, 0, [(100, 80)]),
    ('stationary', 0, 0, [(100, 100)]),
    ('same_zero', 0, 0, [(100, 100)]),
    ('multiple', 20, 10, [(100, 80), (80, 90)]),
    ('lethal', 100, 0, [(100, 80), (80, 0)]),
])
def test_leaf_writes_are_booked_once_independent_of_wrappers(writers, mode, loss, heal, changes):
    body, hp, decisions = parsed(writers[mode])
    target, = body['targets']
    owner, = body['frames']
    assert target['verified'] and list(hp.values()) == [loss]
    assert (target['total_hp_debit'], target['total_hp_heal']) == (loss, heal)
    assert [(x[2], x[3]) for x in body['transfers']] == changes
    assert owner['hp_endpoints'] == [100, 100 - loss + heal]
    assert decisions[owner['event_sequence']].terminal == ('finished' if mode == 'lethal' else 'alive')


@pytest.mark.parametrize('mode', ['alias', 'other_thread', 'wrapper_gap', 'before_gap', 'missing_exit',
                                  'interrupted', 'nested_gap'])
def test_missing_motion_or_unmatched_owner_is_a_gap_even_if_net_amount_matches(writers, mode):
    body, hp, decisions = parsed(writers[mode])
    assert hp and all(value is None for value in hp.values())
    assert not body['targets'][0]['verified']
    assert all(d.terminal is None for d in decisions.values())


@pytest.mark.parametrize('mode', ['other_debit', 'own_child_debit', 'nested_zero'])
def test_stationary_close_is_local_to_owner_and_target(writers, mode):
    body, hp, decisions = parsed(writers[mode])
    root, child = body['frames']
    assert hp[root['event_sequence']] == 0
    assert hp[child['event_sequence']] == (0 if mode == 'nested_zero' else 10)
    assert decisions[child['event_sequence']].terminal == 'alive'
    if mode == 'own_child_debit':
        decision = decisions.get(root['event_sequence'])
        assert decision is None or decision.terminal is None
    else:
        assert decisions[root['event_sequence']].terminal == 'alive'


def test_orphan_has_no_authority_on_another_target(writers):
    body, hp, _ = parsed(writers['nonowner'])
    assert list(hp.values()) == [1]
    assert [t['verified'] for t in body['targets']] == [True, False]
    quality = writers['nonowner']['mark']['ledger_coverage']
    assert (quality['orphan_targets'], quality['orphan_hp']) == (1, 10)


@pytest.mark.parametrize('fault', ['open', 'exit', 'amount', 'bound', 'wire', 'origin', 'nested_field'])
def test_preflight_refuses_disconnected_endpoints_and_legacy_proofs(writers, fault):
    sample = deepcopy(writers['net'])
    body, _, _ = parsed(sample)
    frame = body['frames'][0]
    proof = sample['events'][frame['event_sequence'] - 1]['proof']
    if fault in ('open', 'exit'):
        frame['hp_endpoints'][int(fault == 'exit')] += .00001
    elif fault == 'amount':
        body['targets'][0]['attributed_hp_debit'] -= .001
    elif fault == 'bound':
        body['targets'][0]['event_bound_hp_debit'] -= .001
    elif fault == 'wire':
        proof['settlement_wire_version'] = 1
    elif fault == 'origin':
        proof['method'] = 'Damage.Output'
    else:
        proof['nominal_amount'] = 150
    with pytest.raises(ValueError, match='atomic HP'):
        parsed(sample)
