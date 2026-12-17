"""An observed callback, a resource write and a payment are different facts."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_resources import replay_resources, resource_journal
from test_atomic_accumulator import node
from test_ledger_retired_writes import audit


@pytest.fixture(scope='module')
def trees():
    return node("""
const assert=require('node:assert/strict');
const {run}=require('./tests/ledger_resource_flow_fixture');
const batches={};
for(const retirement of ['tree','tree_change','tree_limit','tree_lost','tree_cross','tree_recycle',
                          'rewrite','rewrite_restore','writer_open','writer_uid','writer_changed','notify']){
 const opt={hp:25,retirement}, held=run(opt), direct=run({...opt,owned:false});
 assert.equal(held.replay.late_live_reads,0);
 assert.deepEqual(JSON.parse(JSON.stringify(held.events)),JSON.parse(JSON.stringify(direct.events)));
 assert.equal(held.ack.acknowledged,held.events.length);
 batches[retirement]={...held.batch,after:0,through:held.mark.sequence,sequence:held.mark.sequence};
}
console.log(JSON.stringify(batches));
""")


def body(batch):
    return batch['events'][-1]['proof']['atomic_hp_commit']


def test_no_unobserved_movement_or_attribution_from_matching_endpoints(trees):
    assert body(trees['rewrite_restore']) == body(trees['rewrite'])
    assert 'write_windows' not in body(trees['notify'])
    for mode, batch in trees.items():
        if mode == 'notify':
            continue
        journal = resource_journal(body(batch))
        assert all('source' not in frame and 'damage_type' not in frame for frame in journal['frames'])
        trace = replay_resources(journal)
        assert trace.withheld == {0} and trace.breaks[0][0] == 1
        assert len(trace.writes) == 1 and trace.debits == {1: 25}
        assert not trace.recoveries and not trace.unchanged
        assert list(atomic_settlement_resolutions(batch['events'], 8, 8)[0].values()) == [None]
        row, = audit(batch)['write_windows']
        assert row['edges'] == trace.write_windows[0]['edges']
        assert row['nonzero'] == (mode in ('tree_change', 'writer_changed'))
        assert row['closed'] == (mode not in ('tree_cross', 'tree_limit', 'tree_lost', 'tree_recycle', 'writer_open'))
        assert row['cut'] == (mode in ('tree_cross', 'tree_limit', 'tree_lost', 'writer_open'))
        assert row['unbound'] == (mode in ('writer_uid', 'tree_recycle'))
        if mode in ('tree', 'tree_change'):
            assert row['depth'] == 3 and row['calls'] == 3
            assert [r[0] for r in row['edges']] == [1, 2, 3, -3, -2, -1, 0]


@pytest.mark.parametrize('fault', ['version', 'target', 'owner', 'origin', 'sequence', 'cut', 'hp', 'frame',
                                   'tag', 'position', 'cross', 'duplicate', 'oversize', 'no_break', 'early_return'])
def test_invalid_tree_never_becomes_a_receipt(trees, fault):
    batch = deepcopy(trees['tree'])
    ledger = body(batch)
    window, = ledger['write_windows']
    edges = window['edges']
    if fault in ('version', 'target', 'owner', 'origin', 'sequence'):
        window[fault] = True if fault == 'version' else 99
    elif fault == 'cut':
        window['cut'] = True
    elif fault in ('hp', 'frame', 'tag', 'position'):
        edges[1][{'hp': 3, 'frame': 2, 'tag': 0, 'position': 1}[fault]] = False
    elif fault == 'cross':
        edges[3], edges[4] = edges[4], edges[3]
    elif fault == 'duplicate':
        ledger['write_windows'].append(window)
    elif fault == 'oversize':
        window['edges'] = [edges[1]] * 16386
    elif fault == 'no_break':
        del ledger['interruptions']
    else:
        edges[2][0] = 0
    with pytest.raises(ValueError):
        replay_resources(resource_journal(ledger))
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(batch['events'], 8, 8)


@pytest.mark.parametrize('groups', [1, 2, 5, 13])
@pytest.mark.parametrize('inner_frame', ['known', 'missing'])
def test_repeated_calls_under_same_owner_do_not_restore_lost_hp(trees, groups, inner_frame):
    batch = deepcopy(trees['tree'])
    ledger = body(batch)
    window, = ledger['write_windows']
    owner = window['owner']
    nested = owner if inner_frame == 'known' else None
    pos = window['origin'] + 1
    edges = []
    for _ in range(groups):
        row = len(edges) + 1
        edges.extend([[1, pos, owner, 0], [2, pos, nested, None],
                      [-row - 1, pos, nested, None], [-row, pos, owner, 0]])
    edges.append([0, pos, owner, None])
    window['edges'] = edges
    journal = resource_journal(ledger)
    assert not any('damage_type' in f or 'source' in f for f in journal['frames'])
    trace = replay_resources(journal)
    assert trace.withheld == {0} and trace.debits == {owner: 25}
    assert len(trace.writes) == 1 and not trace.unchanged
    report = audit(batch)
    span, = report['resource_breaks']
    assert span['withheld'] and span['before'] == [0] and span['after'] == []
    row, = report['write_windows']
    assert row['closed'] and row['depth'] == 2 and row['calls'] == groups * 2
    assert row['missing_hp'] == groups * 2 + 1 and not row['different_frame']
    assert row['missing_frame'] == (0 if nested else groups * 2)
    assert list(atomic_settlement_resolutions(batch['events'], 8, 8)[0].values()) == [None]
