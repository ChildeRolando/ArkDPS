"""A callback can bracket real setters even without a verified Apply target."""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import terminal_history_roundtrip
from test_ledger_detached_writes import body, review, trace
from test_ledger_resource_coverage import silent


@pytest.fixture(scope='module')
def cases():
    return node("""
const {run}=require('./tests/ledger_detached_fixture');
const assert=require('node:assert/strict'),result={};
const mix=[['write',75],['write',100],['write',100]];
const plans={
  idle:[[]],single:[[['write',75]]],mixed:[mix],wrapped:[mix,{wrap:true}],
  unchanged:[[['write',100]]],gain:[[['write',128]]],rebase:[[['rebase',80]]],
  finish:[[['finish',0]]],other:[[['write',75],['other',94]]],
  nested:[[['write',75],['apply',65]]],
  nested_first:[[['apply',90],['write',65]]],only_child:[[['apply',90]]],
  fresh:[mix,{edge:'previous'}],
  independent:[[['write',75],['apply_other',90],['write',78]]],
  independent_first:[[['apply_other',90],['write',75]]],
  replaced:[[['write',75],['switch',599],['write',60]]],
};
for(const edge of ['entry','exit','round','stale'])plans[edge]=[mix,{edge}];
for(const scope of ['npc','missing','outside'])for(const [name,[steps,opts]] of Object.entries(plans)){
  if(scope==='outside'&&name!=='single')continue;
  const call=held=>run(steps,{pay:false,scope,held,...opts});
  const a=call(false),b=call(true),key=scope+'/'+name;
  assert.equal(JSON.stringify(a.events),JSON.stringify(b.events),key);
  assert.equal(a.ack.error,b.ack.error,key);
  assert(b.replay.parent_complete.every(Boolean)&&b.replay.late_live_reads===0,key);
  if(!opts?.edge){
    assert.equal(b.mark.error,null,key);
    assert.equal(b.batch.transactions_open,0,key);
    assert.equal(b.ack.acknowledged,b.events.length,key);
  }
  result[key]=b;
}
console.log(JSON.stringify(result));
""")


def test_scope_without_observations_and_setter_outside_scope_stay_silent(cases):
    for name in ('npc/idle', 'missing/idle', 'outside/single'):
        assert not cases[name]['events']


@pytest.mark.parametrize('scope', ['npc', 'missing'])
def test_a_new_unbound_scope_cannot_attach_to_an_older_stranded_call(cases, scope):
    raw = cases[scope + '/fresh']
    assert not raw['ack']['error'] and raw['ack']['acknowledged'] == 1
    assert not raw['batch']['transactions_open'] and len(trace(raw).detached) == 3
    assert raw['events'][0]['frame'] == 240
    assert preflight_settlements(raw['events'], 8, 8).gaps


@pytest.mark.parametrize('scope', ['npc', 'missing'])
@pytest.mark.parametrize('case,count,cost', [
    ('single', 1, 25), ('mixed', 3, 25), ('wrapped', 3, 25), ('gain', 1, 0),
    ('unchanged', 1, 0), ('finish', 1, 100), ('rebase', 1, 0),
    ('other', 2, 31), ('replaced', 2, 40),
])
def test_setters_prove_the_target_without_lending_it_to_the_scope(cases, scope, case, count, cost):
    raw = cases[scope + '/' + case]
    root, = body(raw)['frames']
    assert root['target_index'] is root['target_uid'] is root['event_sequence'] is None
    assert root['source'] is root['source_character_uid'] is root['damage_type'] is None
    assert root['hp_loss'] is None and root['hp_endpoints'] == [None, None]
    assert root['hp_span'] == [0, count]
    assert not any(t['verified'] for t in body(raw)['targets'])
    batch = preflight_settlements(raw['events'], 8, 8)
    moves = trace(raw)
    assert len(moves.writes) == len(moves.detached) == count
    assert all(item[0] is None for item in moves.writes)
    assert not moves.debits and not batch.hp and not batch.components
    assert bool(batch.gaps) == bool(cost)
    assert raw['batch']['ledger_coverage']['orphan_hp'] == cost
    if cost:
        assert raw['batch']['enemy_damage_unknown']
    if case == 'mixed':
        assert [(a, b) for _, _, _, a, b, _ in moves.writes] == [(100, 75), (75, 100), (100, 100)]
    assert review(raw)['totals']['detached_writes'] == count


@pytest.mark.parametrize('scope', ['npc', 'missing'])
@pytest.mark.parametrize('case,expected', [
    ('nested', None), ('nested_first', None), ('independent', 10), ('independent_first', 10),
])
def test_real_child_uses_only_its_own_verified_target(cases, scope, case, expected):
    raw = cases[scope + '/' + case]
    batch = preflight_settlements(raw['events'], 8, 8)
    assert list(batch.hp.values()) == [expected] and len(batch.gaps) == 1
    assert review(raw)['totals']['detached_writes'] == (2 if case == 'independent' else 1)


@pytest.mark.parametrize('scope', ['npc', 'missing'])
def test_even_a_single_payable_child_requires_its_own_close(cases, scope):
    raw = deepcopy(cases[scope + '/only_child'])
    batch = preflight_settlements(raw['events'], 8, 8)
    assert list(batch.hp.values()) == [10] and not batch.gaps
    assert trace(raw).debits == {body(raw)['frames'][1]['frame_id']: 10}
    body(raw)['intervals'].clear()
    with pytest.raises(ValueError):
        trace(raw)
    with pytest.raises(ValueError):
        preflight_settlements(raw['events'], 8, 8)


@pytest.mark.parametrize('scope', ['npc', 'missing'])
@pytest.mark.parametrize('edge', ['entry', 'exit', 'round', 'stale'])
def test_scope_still_requires_clock_and_closure(cases, scope, edge):
    raw = cases[scope + '/' + edge]
    assert not raw['events'] and raw['ack']['acknowledged'] == 0
    assert raw['ack']['error'] == raw['batch']['error'] and 'atomic HP' in raw['batch']['error']


@pytest.mark.parametrize('name,amount', [('npc/mixed', 0), ('missing/nested', 0), ('npc/independent', 10)])
def test_missing_actor_summary_does_not_hide_unbound_writes(cases, tmp_path, name, amount):
    saved = terminal_history_roundtrip(silent(cases[name], clear_target=True), tmp_path, capability=8)
    assert not saved['enemy_damage']['complete']
    assert sum(t['amount'] for t in saved['enemy_damage']['by_uid'].values()) == amount
    assert sum(row['settled_damage']['known_hp_damage'] for row in saved['rows'].values()) == amount


@pytest.mark.parametrize('key,value', [
    ('target_uid', '512'), ('hp_span', [1, 1]), ('hp_endpoints', [100, 75]),
    ('source', 'char_002_amiya'), ('source_character_uid', 1),
    ('event_sequence', 1), ('hp_loss', 0), ('damage_type', 1),
])
def test_scope_cannot_gain_actor_identity_balance_or_authority(cases, key, value):
    raw = deepcopy(cases['npc/single'])
    body(raw)['frames'][0][key] = value
    with pytest.raises(ValueError):
        preflight_settlements(raw['events'], 8, 8)
    if key in ('target_uid', 'hp_span', 'hp_endpoints', 'event_sequence'):
        with pytest.raises(ValueError):
            trace(raw)


@pytest.mark.parametrize('fault', ['owner', 'observed', 'component', 'omitted', 'verified', 'window', 'child'])
def test_scope_is_not_a_resource_owner(cases, fault):
    raw = deepcopy(cases['missing/independent'])
    receipt = body(raw)
    root, child = receipt['frames']
    if fault == 'owner':
        transfer = receipt['transfers'][0]
        transfer[0], transfer[4] = root['frame_id'], None
    elif fault == 'observed':
        receipt['observations'] = [dict(frame_id=root['frame_id'], source_status='unreadable',
                                        shield_layers=[], hit_accumulator=None)]
    elif fault == 'component':
        receipt['components'][0]['frame_id'] = root['frame_id']
    elif fault == 'omitted':
        receipt.update(component_omitted=1, omitted_frames=[root['frame_id']])
    elif fault == 'verified':
        receipt['targets'][0]['verified'] = True
    elif fault == 'window':
        receipt['intervals'][0]['frame_id'] = root['frame_id']
    else:
        child['target_index'] = None
    with pytest.raises(ValueError):
        preflight_settlements(raw['events'], 8, 8)
    with pytest.raises(ValueError):
        trace(raw)
