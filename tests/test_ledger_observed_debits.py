"""The observed debit belongs to one frame even on a withheld target."""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from atomic_resources import replay_resources, resource_journal
from event_probe import StreamGap
from test_atomic_accumulator import node
from test_atomic_hp_main_integration import ordinary


@pytest.fixture(scope='module')
def roots():
    return node("""
const {run,tree}=require('./tests/ledger_owner_roles_fixture');
console.log(JSON.stringify({
  single:run({move:25}),
  multi:tree([0,true,1,10,[0,false,71,3,4]]),
  nested:tree([0,true,1,3,[0,false,71,2],[0,true,1,8],4]),
  primary:tree([0,true,1,3,[0,true,1,8],4]),
  healing:tree([0,true,1,10,[0,false,71,-3,0]]),
  mixed:run({outer:'cross',move:6,layers:[3,4]}),
  conflict:run({outer:'cross',move:6,layers:[3,4],fault:'source'})
}));
""")


def receipt(events):
    return events[-1]['proof']['atomic_hp_commit']


def observation(body, owner):
    return next(item for item in body['components'] + body.get('observations', [])
                if item['frame_id'] == owner)


@pytest.mark.parametrize('name,owner,amount', [
    ('single', 1, 25), ('multi', 2, 7), ('multi', 1, 10),
    ('nested', 1, 7), ('nested', 2, 2), ('nested', 3, 8),
])
@pytest.mark.parametrize('declared', [0, None, 'intact'])
def test_unit_bound_checks_all_positive_writes_before_payment(roots, name, owner, amount, declared):
    events = deepcopy(roots[name]['events'])
    body = receipt(events)
    assert not body['targets'][0]['verified']
    frame = next(row for row in body['frames'] if row['frame_id'] == owner)
    assert frame['hp_loss'] == amount
    if declared != 'intact':
        frame['hp_loss'] = declared
    total = observation(body, owner)['hit_accumulator']
    assert total['unit_output'] == amount
    total['unit_output'] = amount - 1
    with pytest.raises(ValueError, match='accumulator'):
        replay_resources(resource_journal(body))
    with pytest.raises(ValueError, match='accumulator'):
        preflight_settlements(events, 8, 8)


@pytest.mark.parametrize('name,writes,payments', [
    ('single', {1: 25}, {}),
    ('multi', {1: 10, 2: 7}, {1: None}),
    ('nested', {1: 7, 2: 2, 3: 8}, {1: None, 2: None}),
    ('primary', {1: 7, 2: 8}, {1: 8, 2: 7}),
    ('healing', {1: 10}, {1: 10}),
    ('mixed', {1: 10, 2: 6}, {1: 10}),
    ('conflict', {1: 10, 2: 6}, {1: 10}),
])
def test_observation_never_upgrades_a_withheld_target(roots, name, writes, payments):
    events = roots[name]['events']
    body = receipt(events)
    raw = resource_journal(body)
    assert all('hp_loss' not in frame for frame in raw['frames'])
    trace = replay_resources(raw)
    assert trace.debits == writes
    if name == 'healing':
        assert trace.recoveries == {2: 3} and trace.unchanged == {2}
    if name in ('mixed', 'conflict'):
        assert trace.absorption[2] == 7
        assert (2 in trace.complete_shields) is (name == 'mixed')
    result = preflight_settlements(events, 8, 8)
    assert result.hp == payments
    assert all(key in payments for key in result.components)


def test_high_declaration_still_cannot_override_an_observation(roots):
    events = deepcopy(roots['single']['events'])
    body = receipt(events)
    body['frames'][0]['hp_loss'] += 1
    assert replay_resources(resource_journal(body)).debits == {1: 25}
    with pytest.raises(ValueError, match='accumulator'):
        preflight_settlements(events, 8, 8)


def test_contradiction_cannot_ack_an_earlier_verified_hit(roots):
    _, observer, capture, records = ordinary(roots['mixed'], 'native_pc', capability=8)
    body = receipt(records)
    denied = body['targets'][1]
    frame = body['frames'][1]
    # Preserve all target totals and endpoints, but the owner now exceeds
    # the 6 returned by its Unit. Allocation is explicitly withheld.
    body['transfers'][0][3] -= 1
    frame['hp_endpoints'][1] -= 1
    frame['hp_loss'] = None
    denied['hp_after'] -= 1
    for key in ('total_hp_debit', 'attributed_hp_debit', 'unbound_hp_debit'):
        denied[key] += 1
    with pytest.raises(StreamGap, match='accumulator'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == observer.acknowledged == 0
