"""Resource ownership survives an unreadable modifier operation."""
from copy import deepcopy
from runpy import run_path

import pytest

from atomic_hp import preflight_settlements
from atomic_resources import replay_resources, resource_journal
from test_atomic_accumulator import ROOT, node
from test_atomic_hp_interval_integration import terminal_history_roundtrip


LedgerAudit = run_path(str(ROOT / 'tools/audit_ledger_coverage.py'))['LedgerAudit']


@pytest.fixture(scope='module')
def cases():
    return node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict');
const result={terminal:{}};
function both(key,options) {
  const held=run(options),direct=run({...options,owned:false});
  assert.equal(held.replay.late_live_reads,0,key);
  assert(held.replay.parent_complete.length>0&&held.replay.parent_complete.every(Boolean),key);
  for(const r of [held,direct]) {
    assert.equal(r.mark.error,null,key);
    assert.equal(r.mark.atomic_hp_pending_frames,0,key);
    assert.equal(r.batch.transactions_open,0,key);
    assert.equal(r.ack.acknowledged,r.events.length,key);
  }
  assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events),key);
  result[key]=held.batch;
  if(key.startsWith('type/entry/named/'))result.terminal[options.outer]=held;
}
for(const field of ['type','targetType']) {
  for(const edge of ['entry','exit','both']) {
    const missingOperation={field,entry:edge!=='exit',exit:edge!=='entry'};
    for(const actor of ['named','npc'])for(const outer of ['none','same','cross']) {
      both([field,edge,actor,outer].join('/'),{actor,outer,missingOperation,unit:false});
    }
  }
}
const missingOperation={field:'type',entry:true};
for(const move of [-23,0,25])both('move'+move,{actor:'named',move,missingOperation});
both('idle',{unit:false,write:false,missingOperation});
both('valid',{actor:'named'});
both('unpaid',{actor:'npc',type:71});
both('gain',{actor:'named',type:4,outer:'same',unit:false,move:-23,missingOperation});
both('recovered',{actor:'named',type:4,outer:'same',unit:false,move:-23});
const {tree}=require('./tests/ledger_owner_roles_fixture');
result.window=tree([0,true,1,[1,false,71,-3,[1,true,1,10]],10]).batch;
console.log(JSON.stringify(result));
""")


def journal(raw):
    events = raw['events']
    commit, = [e for e in events if e['kind'] == 'atomic_hp_commit']
    body = commit['proof']['atomic_hp_commit']
    decisions = preflight_settlements(events, 8, 8)
    trace = replay_resources(resource_journal(body))
    audit = LedgerAudit()
    audit.add(dict(raw, after=0, through=len(events), sequence=len(events)))
    assert audit.total['writes'] == len(trace.writes)
    return decisions, body, trace


@pytest.mark.parametrize('field', ['type', 'targetType'])
@pytest.mark.parametrize('edge', ['entry', 'exit', 'both'])
@pytest.mark.parametrize('actor', ['named', 'npc'])
@pytest.mark.parametrize('outer', ['none', 'same', 'cross'])
def test_unreadable_operation_owns_its_own_write_without_a_surrogate_original(
        cases, field, edge, actor, outer):
    raw = cases['/'.join([field, edge, actor, outer])]
    batch, body, trace = journal(raw)
    child = body['frames'][-1]
    writer = child['frame_id']
    assert child['event_sequence'] is None
    assert child['damage_type'] == (1 if edge == 'exit' else None)
    assert trace.writes[0] == (writer, child['target_index'], 'hp', 100, 75, None)
    assert trace.debits[writer] == 25 and not trace.detached
    assert body['targets'][child['target_index']]['verified'] is False
    assert batch.hp == {'none': {}, 'cross': {1: 10}, 'same': {1: None}}[outer]
    gap, = batch.gaps.values()
    assert gap.hp and raw['ledger_coverage']['orphan_hp'] == 25
    if actor == 'named':
        assert raw['enemy_damage_unknown']


@pytest.mark.parametrize('move', [-23, 0, 25])
def test_unit_callback_does_not_reconstruct_the_missing_opening_operation(cases, move):
    batch, body, trace = journal(cases['move' + str(move)])
    frame, = body['frames']
    assert frame['damage_type'] is frame['event_sequence'] is None
    assert trace.writes == [(1, 0, 'hp', 100, 100 - move, None)]
    assert trace.recoveries == ({1: -move} if move < 0 else {})
    assert trace.unchanged == ({0} if not move else set())
    assert trace.debits == ({1: move} if move > 0 else {})
    assert not batch.hp and not batch.components
    assert bool(batch.gaps) == (move > 0)


def test_missing_operation_alone_does_not_create_a_resource_transaction(cases):
    assert cases['idle']['events'] == []


@pytest.mark.parametrize('outer,known', [('none', 0), ('same', 0), ('cross', 10)])
def test_operation_gap_and_known_debits_survive_final_ack_and_saved_history(cases, tmp_path, outer, known):
    saved = terminal_history_roundtrip(cases['terminal'][outer], tmp_path, capability=8)
    assert not saved['enemy_damage']['complete']
    assert sum(t['amount'] for t in saved['enemy_damage']['by_uid'].values()) == known
    assert sum(row['settled_damage']['known_hp_damage'] for row in saved['rows'].values()) == known


def test_unclassified_gain_still_closes_the_primary_balance_without_crediting_a_healer(cases):
    batch, _, trace = journal(cases['gain'])
    assert trace.recoveries == {2: 23} and trace.debits == {1: 10}
    assert batch.hp == {1: 10} and not batch.gaps
    assert [e['kind'] for e in cases['gain']['events']] == ['damage_settlement', 'atomic_hp_commit']
    assert cases['recovered']['events'][0]['kind'] == 'healing'


@pytest.mark.parametrize('name', ['unpaid', 'window'])
def test_unreadable_operation_cannot_certify_a_modifier_match(cases, name):
    # The movement journal remains readable without classification. A formal
    # Unit match or a v6 operation check needs an observed opening, however.
    events = deepcopy(cases[name]['events'])
    preflight_settlements(events, 8, 8)
    body = events[-1]['proof']['atomic_hp_commit']
    if name == 'window':
        owner, = [w['frame_id'] for w in body['intervals'] if w['version'] == 6]
    else:
        observation, = body['observations']
        assert observation['hit_accumulator'] is not None
        owner = observation['frame_id']
    frame, = [n for n in body['frames'] if n['frame_id'] == owner]
    assert frame['event_sequence'] is None and frame['damage_type'] == 71
    prior = resource_journal(body)
    frame['damage_type'] = None
    assert resource_journal(body) == prior and replay_resources(prior).writes
    with pytest.raises(ValueError):
        preflight_settlements(events, 8, 8)


@pytest.mark.parametrize('invalid', [None, False, 1.5, '1'])
def test_no_nullable_operation_on_an_original(cases, invalid):
    events = deepcopy(cases['valid']['events'])
    assert preflight_settlements(events, 8, 8).hp == {1: 25}
    events[-1]['proof']['atomic_hp_commit']['frames'][0]['damage_type'] = invalid
    with pytest.raises(ValueError):
        preflight_settlements(events, 8, 8)
