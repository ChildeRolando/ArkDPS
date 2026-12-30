"""A later break in continuity must not reopen a previously settled HP write."""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from atomic_resources import replay_resources
from event_stream import reducer_input
from test_atomic_accumulator import node
from test_ledger_lifecycle import commit


@pytest.fixture(scope='module')
def examples():
    return node("""
const assert=require('node:assert/strict');
const {run}=require('./tests/ledger_closed_debit_fixture');
const result={};
for(const mode of ['late','secondary','nested','recover','lost','foreign','control']){
 const options={mode,secondary:mode==='secondary'};
 const replay=run({...options,owned:true}), direct=run({...options,directFrida:true});
 assert.equal(replay.error,null);assert.equal(direct.error,null);
 assert.equal(replay.replay.late_live_reads,0);
 assert.equal(replay.ack.acknowledged,replay.events.length);
 assert.deepEqual(JSON.parse(JSON.stringify(replay.events)),JSON.parse(JSON.stringify(direct.events)),mode);
 result[mode]=replay.events;
}
console.log(JSON.stringify(result));
""")


@pytest.mark.parametrize('mode,first,second', [
    ('late', 200, 300), ('nested', 300, 200), ('secondary', 200, 300), ('recover', 200, 310)])
def test_only_returned_owners_pay_from_actual_debits(examples, mode, first, second):
    events = examples[mode]
    batch = preflight_settlements(events, 8, 8)
    independent = {5: 0} if mode == 'secondary' else {}
    assert batch.hp == {1: first, 2: second, 4: None, **independent}
    assert not batch.resources[events[-1]['sequence']].hp_reconciled
    hits = [reducer_input(e, batch, 8)[1] for e in events if e['kind'] == 'damage_settlement']
    assert [x.hp for x in hits] == [first, second, None, *independent.values()]
    assert [x.source_instance_uid for x in hits[:2]] == ([10, 11] if mode == 'nested' else [11, 10])
    assert preflight_settlements(events + [events[-1]], 8, 8).hp == batch.hp
    old = deepcopy(events)
    del commit(old)['closed_hp']
    assert replay_resources(commit(old)) == replay_resources(commit(events))
    assert preflight_settlements(old, 8, 8).hp == {1: None, 2: None, 4: None, **independent}


def test_ordinary_writes_have_no_wire_cost_and_early_or_concurrent_gaps_do_not_pay(examples):
    for name in ('control', 'lost', 'foreign'):
        assert 'closed_hp' not in commit(examples[name])
    assert preflight_settlements(examples['control'], 8, 8).hp == {1: 200, 2: 300, 4: 500}
    for name in ('lost', 'foreign'):
        assert set(preflight_settlements(examples[name], 8, 8).hp.values()) == {None}


@pytest.mark.parametrize('fault', ['uid', 'source', 'instance', 'cid', 'cursor', 'order', 'nested', 'payment',
                                   'duplicate', 'barrier', 'overflow', 'no_break', 'version', 'extra', 'missing',
                                   'lethal', 'open', 'close', 'gap', 'event', 'bool', 'allocation'])
def test_reject_altered_receipt_before_ack(examples, fault):
    raw = deepcopy(examples['late'])
    body = commit(raw)
    windows = body['closed_hp']['windows']
    frame = body['frames'][1]
    if fault == 'uid':
        frame['target_uid'] = '609'
    elif fault == 'source':
        raw[0]['source'] = 'char_foreign'
    elif fault == 'instance':
        raw[0]['target_instance'] = '0xABC'
    elif fault == 'cid':
        windows[0][3] = 'enemy_other'
    elif fault == 'cursor':
        windows[1][1] = 0
    elif fault == 'order':
        windows[0][2] = 2
    elif fault == 'nested':
        frame['hp_span'][1] = 3
    elif fault == 'payment':
        frame['hp_loss'] = 199
    elif fault == 'duplicate':
        windows.append(windows[0])
    elif fault == 'barrier':
        body['interruptions'][0][1] = 1
    elif fault == 'overflow':
        body['complete'] = False
    elif fault == 'no_break':
        del body['interruptions']
    elif fault == 'version':
        body['closed_hp']['version'] = True
    elif fault == 'extra':
        body['closed_hp']['amount'] = 200
    elif fault == 'missing':
        windows.clear()
    elif fault == 'lethal':
        windows.append([1, 0, 4, 'enemy_flow'])
    elif fault == 'open':
        frame['hp_endpoints'][0] = 991
    elif fault == 'close':
        frame['hp_endpoints'][1] = 750
    elif fault == 'gap':
        body['transfers'][0][2] -= 10
    elif fault == 'event':
        windows[0][2] = True
    elif fault == 'bool':
        windows[0][1] = False
    elif fault == 'allocation':
        body['targets'][0]['unbound_hp_debit'] = 10
    with pytest.raises(ValueError):
        preflight_settlements(raw, 8, 8)
