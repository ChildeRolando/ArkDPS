"""Exercise cross-target C8 windows through the production reducer and Python preflight."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions


ROOT = Path(__file__).resolve().parents[1]
CASES = """
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {harness} = require('./tests/event_probe_atomic_ledger_fixture.js');
const fixed = value => BigInt(value) << 32n;

function run(mode) {
  const {f, source, explicit, apply, writeHp, enemy, spawn} =
    harness({main:true, hitEvidence:true, shieldExecute:true});
  const root = enemy('enemy_primary', 501);
  const target = enemy('enemy_secondary', mode === 'alias' ? 501 : 502);
  const enter = (unit, amount, actor=source) => spawn(f.modifier(actor, unit, amount, 0, 1), unit);
  const leave = call => apply.onLeave.call(call);
  writeHp(root, 100);
  writeHp(target, 100);
  const parent = enter(root, 5);
  writeHp(root, 95);

  // The same owner deals 5 before the child and 10 after it. The child's
  // independent source must own only the movement during its own frame.
  const outer = enter(target, 60);
  writeHp(target, 95);
  if (mode === 'heal') writeHp(target, 100);
  if (mode === 'rebase') {
    const attributes = f.alloc(), cache = f.alloc();
    f.write(target.add(0xb0), attributes);
    f.write(attributes.add(0x68), cache);
    f.write(cache.add(0x18), 1);
    f.write(cache.add(0x20), 0n);
    f.write(cache.add(0x28), fixed(200));
    f.write(cache.add(0x30), 1);
    const dirty = f.callback('OnAttributeDirty', f.entity), call = {threadId:1};
    dirty.onEnter.call(call, [target, f.ptr(0), f.ptr(fixed(200))]);
    f.write(cache.add(0x28), fixed(100));
    writeHp(target, 80);
    dirty.onLeave.call(call);
  }
  const child = enter(target, 30, explicit);
  writeHp(target, 75);
  leave(child);
  writeHp(target, 65);
  leave(outer);

  // Tamper with the observation stream before the second window. No wire
  // data is edited after publication. Feed the lifecycle transition directly
  // to the reducer to isolate it from the rebirth event's identity fields.
  if (mode === 'missing') f.write(target.add(0x40), fixed(70));
  if (mode === 'outside') writeHp(target, 75);
  if (mode === 'lifecycle') {
    f.context.targetKeyForTest = target.toString();
    vm.runInContext("atomicObserveTargetActivity(targetKeyForTest, 'post_finish_reborn')", f.context);
  }
  if (mode === 'wrong_uid') f.write(target.add(0x18), 999);
  const sibling = enter(target, 20);
  if (mode === 'unfinished_writer') f.callback('SetHpInternal', f.entity).onEnter.call({threadId:1}, [target]);
  else writeHp(target, mode === 'unchanged_writer' ? 65 : 60);
  if (mode === 'missing_exit') f.write(target.add(0x40), fixed(59));
  leave(sibling);
  leave(parent);

  const mark = f.mark();
  assert.equal(mark.error, null);
  const events = f.context.rpc.exports.readEvents(0, mark.sequence).events;
  assert.equal(events.length, mark.sequence);
  assert.equal(f.context.rpc.exports.ackEvents(mark.sequence).acknowledged, mark.sequence);
  return events;
}
const modes = ['multiple','heal','rebase','alias','missing','outside','lifecycle',
               'missing_exit','wrong_uid','unchanged_writer','unfinished_writer'];
console.log(JSON.stringify(Object.fromEntries(modes.map(mode => [mode, run(mode)]))));
"""


@pytest.fixture(scope='module')
def cases():
    raw = subprocess.run(['node', '-e', CASES], cwd=ROOT, capture_output=True, encoding='utf8',
                         check=True, timeout=60)
    return json.loads(raw.stdout)


def resolve(events):
    records = [e for e in events if e['kind'] == 'atomic_hp_commit']
    assert len(records) == 1
    body = records[0]['proof']['atomic_hp_commit']
    assert body['version'] == 8 and body['complete']
    hp, components = atomic_settlement_resolutions(events, 8, 8, baseline_sequence=0)
    root, outer, child, sibling = body['frames']
    assert root['frame_id'] == body['root_frame_id']
    assert outer['parent_frame_id'] == sibling['parent_frame_id'] == root['frame_id']
    assert child['parent_frame_id'] == outer['frame_id']
    assert child['source'] != outer['source']
    assert child['target_index'] == sibling['target_index'] == outer['target_index'] != root['target_index']
    assert all(frame['event_sequence'] in hp for frame in body['frames'])
    return body, hp, components


@pytest.mark.parametrize('mode,child_loss,healing,rebase', [
    ('multiple', 20, 0, 0), ('heal', 25, 5, 0), ('rebase', 5, 0, -15),
])
def test_outer_windows_cover_all_nested_transfers_exactly_once(cases, mode, child_loss, healing, rebase):
    body, hp, components = resolve(cases[mode])
    root, outer, child, sibling = body['frames']
    assert [hp[f['event_sequence']] for f in body['frames']] == [5, 15, child_loss, 5]
    assert all(t['verified'] for t in body['targets'])
    target = body['targets'][outer['target_index']]
    assert (target['hp_before'], target['hp_after']) == (100, 60)
    assert target['total_hp_debit'] == target['event_bound_hp_debit'] == 20 + child_loss
    assert (target['total_hp_heal'], target['total_maxhp_rebase']) == (healing, rebase)

    first, last = body['intervals']
    assert first['version'] == last['version'] == 4
    assert first['frame_id'] == outer['frame_id'] and last['frame_id'] == sibling['frame_id']
    assert first['target_cid'] == last['target_cid'] == 'enemy_secondary'
    assert (first['hp_before'], first['hp_after'], last['hp_before'], last['hp_after']) == (100, 65, 65, 60)
    assert first['entry_sequence'] < child['event_sequence'] < outer['event_sequence'] <= first['exit_sequence']
    assert first['exit_sequence'] <= last['entry_sequence'] < sibling['event_sequence'] <= last['exit_sequence']
    assert (first['total_hp_debit'], first['total_hp_heal'], first['total_maxhp_rebase']) == (
        15 + child_loss, healing, rebase)
    assert (last['total_hp_debit'], last['total_hp_heal'], last['total_maxhp_rebase']) == (5, 0, 0)
    # Every closing reference now points to the owner's own last debit.
    assert {seq for seq, c in components.items() if c.terminal == 'alive'} == set(hp)
    references = {c['frame_id']: c['terminal']['transfer_index'] for c in body['components']}
    assert len(set(references.values())) == 4
    for owner, end in zip((root, outer, child, sibling), (95, 65, 75, 60)):
        movement = body['transfers'][references[owner['frame_id']]]
        assert (movement[0], movement[3]) == (owner['frame_id'], end)


@pytest.mark.parametrize('mode', [
    'missing', 'outside', 'lifecycle', 'missing_exit', 'wrong_uid', 'unfinished_writer',
])
def test_one_bad_window_withholds_the_entire_secondary_target(cases, mode):
    body, hp, components = resolve(cases[mode])
    root, *secondary = body['frames']
    assert body['intervals'] == []
    assert body['targets'][root['target_index']]['verified']
    assert not body['targets'][secondary[0]['target_index']]['verified']
    assert hp[root['event_sequence']] == 5
    assert all(hp[f['event_sequence']] is None for f in secondary)
    assert all(seq == root['event_sequence'] or c.terminal is None for seq, c in components.items())


def test_two_instances_claiming_one_uid_certify_neither_target(cases):
    body, hp, components = resolve(cases['alias'])
    assert len(body['targets']) == 2 and {t['target_uid'] for t in body['targets']} == {'501'}
    assert not any(t['verified'] for t in body['targets'])
    assert body['intervals'] == []
    assert all(value is None for value in hp.values())
    assert all(c.terminal is None for c in components.values())


@pytest.mark.parametrize('fault', [
    'missing', 'duplicate', 'nested', 'version', 'open', 'overlap', 'clock', 'split', 'assignment', 'target', 'rebase',
])
def test_windows_cannot_certify_a_different_transaction(cases, fault):
    events = deepcopy(cases['multiple'])
    body, _, _ = resolve(events)
    first, last = body['intervals']
    if fault == 'missing':
        body['intervals'].pop()
    elif fault == 'duplicate':
        body['intervals'].append(first)
    elif fault == 'nested':
        first['frame_id'] = body['frames'][2]['frame_id']
    elif fault == 'version':
        first['version'] = 3
    elif fault == 'open':
        first['hp_before'] += 1
    elif fault == 'overlap':
        last['entry_sequence'] = first['entry_sequence']
    elif fault == 'clock':
        first['exit_sequence'] = first['entry_sequence']
    elif fault == 'split':
        # Preserve per-window net flows but disconnect adjacent endpoints.
        last['hp_before'] += 1
        last['hp_after'] += 1
    elif fault == 'assignment':
        # The global target still balances. Window assignment does not.
        body['frames'][1]['hp_loss'] -= 1
        body['frames'][3]['hp_loss'] += 1
    elif fault == 'target':
        first['target_cid'] += '_other'
    elif fault == 'rebase':
        # Equal net change is not proof of the same kind of movement.
        first['total_maxhp_rebase'] -= 1
        first['total_hp_heal'] += 1
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.mark.parametrize('fault', [
    'absent', 'cursor', 'disconnected', 'alternate_owner', 'borrow', 'wrong_close', 'wrong_kind',
    'unlinked', 'duplicate', 'wrong_reference', 'orphan', 'underflow', 'reordered',
])
def test_each_transfer_is_reconciled_with_its_owner_and_target(cases, fault):
    events = deepcopy(cases['rebase'])
    body, _, _ = resolve(events)
    flow = body['transfers']
    root, outer, child, sibling = body['frames']
    refs = {c['frame_id']: c['terminal'] for c in body['components']}
    index = refs[outer['frame_id']]['transfer_index']
    other = refs[child['frame_id']]['transfer_index']
    rebase = next(x for x in flow if x[1] == 'rebase')
    if fault == 'absent':
        del body['transfers']
    elif fault == 'cursor':
        child['hp_span'][0] = False
    elif fault == 'disconnected':
        flow[index][2] += .001
    elif fault == 'alternate_owner':
        # The same target still balances. The outer frame cannot claim the
        # child's payment even when both per-frame totals are rewritten.
        flow[other][0] = outer['frame_id']
        outer['hp_loss'] += child['hp_loss']
        child['hp_loss'] = 0
    elif fault == 'borrow':
        refs[outer['frame_id']]['transfer_index'] = other
    elif fault == 'wrong_close':
        refs[outer['frame_id']]['transfer_index'] = outer['hp_span'][0]
    elif fault == 'wrong_kind':
        rebase[1] = 'hp'
    elif fault == 'unlinked':
        rebase[4] = None
    elif fault == 'duplicate':
        flow[index][4] = rebase[4]
    elif fault == 'wrong_reference':
        events[rebase[4] - 1]['target_instance'] = '999'
    elif fault == 'orphan':
        flow[index][0] = 999
    elif fault == 'underflow':
        sibling['hp_span'][0] -= 1
    elif fault == 'reordered':
        flow[other], flow[index] = flow[index], flow[other]
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)


def test_unchanged_writer_has_its_own_two_confirmed_endpoints(cases):
    body, hp, decisions = resolve(cases['unchanged_writer'])
    sibling = body['frames'][-1]
    assert [hp[f['event_sequence']] for f in body['frames']] == [5, 15, 20, 0]
    assert body['targets'][sibling['target_index']]['verified']
    assert body['transfers'][-1] == [sibling['frame_id'], 'hp', 65, 65, None]
    assert sibling['hp_endpoints'] == [65, 65]
    assert decisions[sibling['event_sequence']].terminal == 'alive'
    tampered = deepcopy(cases['unchanged_writer'])
    tampered[-1]['proof']['atomic_hp_commit']['transfers'][-1][3] += .001
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(tampered)
