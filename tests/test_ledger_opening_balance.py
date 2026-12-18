"""The target, its opening balance and the actor are independent facts."""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import terminal_history_roundtrip
from test_ledger_operation_loss import journal


@pytest.fixture(scope='module')
def reports():
    return node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict');
const rows={};
function capture(key,opts) {
  const raw=run(opts),direct=run({...opts,owned:false});
  assert.equal(raw.replay.late_live_reads,0,key);
  assert(raw.replay.parent_complete.length>0&&raw.replay.parent_complete.every(Boolean),key);
  for(const r of [raw,direct]) {
    assert.equal(r.mark.error,null,key);
    assert.equal(r.mark.atomic_hp_pending_frames,0,key);
    assert.equal(r.batch.transactions_open,0,key);
    assert.equal(r.ack.acknowledged,r.events.length,key);
  }
  assert.equal(JSON.stringify(raw.events),JSON.stringify(direct.events),key);
  rows[key]=raw;
}
const missing={edge:'apply',field:'hp'};
for(const actor of ['named','npc'])for(const outer of ['none','same','cross']){
  capture([actor,outer].join('/'),{actor,outer,missing});
  if(outer!=='none')capture('target/'+actor+'/'+outer,{actor,outer,missing:{edge:'apply',field:'target'}});
}
for(const move of [-11,0,25]){
  capture('early/'+move,{missing,move,outer:'same',early:true});
  capture('opaque/'+move,{missing,move,missingOperation:{field:'type',entry:true},actor:'named',type:87});
}
capture('ordinary',{actor:'named'});
capture('separate',{missing,outer:'cross',during:true});
capture('shield',{missing,layers:[5,8]});
console.log(JSON.stringify(rows));
""")


@pytest.mark.parametrize('outer', ['same', 'cross', 'none'])
@pytest.mark.parametrize('actor', ['npc', 'named'])
def test_missing_opening_keeps_the_child_and_cannot_move_its_debit(reports, actor, outer):
    raw = reports[actor + '/' + outer]['batch']
    batch, body, trace = journal(raw)
    child = body['frames'][-1]
    index, writer = child['target_index'], child['frame_id']
    assert writer == (1 if outer == 'none' else 2)
    assert child['hp_endpoints'] == [None, 75]
    assert not body['targets'][index]['verified']
    assert trace.writes[0] == (writer, index, 'hp', 100, 75, None)
    assert not trace.detached and trace.debits[writer] == 25
    if outer != 'none':
        assert trace.debits[1] == 10
    assert child['event_sequence'] == (1 if actor == 'named' else None)
    paid = [None] if actor == 'named' else []
    if outer != 'none':
        paid.append(10 if outer == 'cross' else None)
    assert batch.hp == dict(enumerate(paid, 1))
    assert bool(batch.gaps) == (actor == 'npc')
    if actor == 'npc':
        assert raw['enemy_damage_unknown'] and raw['ledger_coverage']['orphan_hp'] == 25


@pytest.mark.parametrize('actor', ['named', 'npc'])
@pytest.mark.parametrize('outer', ['same', 'cross'])
def test_unknown_target_cannot_be_skipped_to_reach_an_ancestor(reports, actor, outer):
    batch, body, trace = journal(reports['target/' + actor + '/' + outer]['batch'])
    assert trace.writes[0][:5] == (None, int(outer == 'cross'), 'hp', 100, 75)
    assert len(trace.detached) == 1 and trace.debits == {1: 10}
    assert len(body['frames']) == 1 and next(iter(batch.gaps.values())).hp
    if outer == 'same':
        assert batch.hp == {1: None}


@pytest.mark.parametrize('move', [-11, 0, 25])
def test_missing_balance_is_never_replaced_by_the_last_writer(reports, move):
    batch, body, trace = journal(reports['early/' + str(move)]['batch'])
    assert trace.writes == [(1, 0, 'hp', 100, 90, None), (2, 0, 'hp', 90, 90 - move, None)]
    assert body['frames'][1]['hp_endpoints'] == [None, 90 - move]
    assert batch.hp == {1: None}
    assert bool(batch.gaps) == (move > 0)


@pytest.mark.parametrize('move', [-11, 0, 25])
def test_independent_writer_remains_when_both_operation_and_hp_are_missing(reports, move):
    batch, body, trace = journal(reports['opaque/' + str(move)]['batch'])
    frame, = body['frames']
    assert frame['event_sequence'] is frame['damage_type'] is frame['hp_endpoints'][0] is None
    assert trace.writes == [(1, 0, 'hp', 100, 100 - move, None)]
    assert not batch.hp and bool(batch.gaps) == (move > 0)


def test_optional_unit_balance_cannot_erase_the_unit_identity(reports):
    held, direct = node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
console.log(JSON.stringify([true,false].map(owned=>
  run({actor:'named',missing:{edge:'unit',field:'hp'},owned}))));
""")
    assert held['replay']['late_live_reads'] == 0
    assert held['events'] == direct['events'] == reports['ordinary']['events']


def test_reader_rejects_restored_payment_with_a_missing_opening(reports):
    events = deepcopy(reports['ordinary']['events'])
    assert preflight_settlements(events, 8, 8).hp == {1: 25}
    events[-1]['proof']['atomic_hp_commit']['frames'][0]['hp_endpoints'][0] = None
    with pytest.raises(ValueError):
        preflight_settlements(events, 8, 8)


def test_proven_different_target_still_allows_an_active_ancestor_to_own_its_write(reports):
    batch, _, trace = journal(reports['separate']['batch'])
    assert trace.writes == [(1, 0, 'hp', 100, 90, None), (2, 1, 'hp', 100, 75, None)]
    assert batch.hp == {1: 10} and not trace.detached


def test_missing_hp_cannot_erase_independent_shield_layers(reports):
    batch, _, trace = journal(reports['shield']['batch'])
    assert not batch.hp and trace.debits == {1: 25}
    assert trace.complete_shields == {1}


@pytest.mark.parametrize('actor', ['npc', 'named'])
@pytest.mark.parametrize('outer,known', [('none', 0), ('same', 0), ('cross', 10)])
def test_no_parent_overpayment_survives_history(reports, tmp_path, actor, outer, known):
    saved = terminal_history_roundtrip(reports[actor + '/' + outer], tmp_path, capability=8)
    assert not saved['enemy_damage']['complete']
    assert sum(t['amount'] for t in saved['enemy_damage']['by_uid'].values()) == known
    assert sum(row['settled_damage']['known_hp_damage'] for row in saved['rows'].values()) == known
