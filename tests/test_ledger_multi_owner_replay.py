"""Multi-hit, interleaved C8 inputs with an oracle independent of the ledger."""
import json

import pytest

from atomic_hp import preflight_settlements
from atomic_resources import replay_resources, resource_journal
from test_atomic_accumulator import node


def plan(size, branch, operation, reverse):
    def visit(i):
        player = i % 3 != 1
        target = (i // 2) % 2
        if player:
            kind, writes = 1, [i % 4 + 1]
        elif operation == 'debit' and i == 4:
            kind, writes = 1, [2]
        elif operation == 'zero':
            kind, writes = -17, [0, -1, 0]
        else:
            kind, writes = 78, [-2]
        children = [visit(k) for k in range(i+1, size) if (k-1)//branch == i]
        split = (i+1) % (len(children)+1)
        actions = children[:split] + writes + children[split:]
        return [target, player, kind, *(reversed(actions) if reverse else actions)]
    return visit(0)


def expected(tree):
    hp, writes, originals, unclaimed = [100, 100], [], [], {}
    serial = 0

    def visit(row):
        nonlocal serial
        serial += 1
        key, debit = serial, 0
        target, player, _, *actions = row
        for action in actions:
            if isinstance(action, list):
                visit(action)
                continue
            before = hp[target]
            hp[target] -= action
            writes.append((key, target, 'hp', before, hp[target], None))
            if action > 0:
                debit += action
                if not player:
                    unclaimed[target] = unclaimed.get(target, 0) + action
        if player:
            originals.append((key, target, debit))

    visit(tree)
    return writes, originals, unclaimed


@pytest.mark.parametrize('size,branch,operation', [(17, 1, 'zero'), (11, 2, 'debit'), (6, 6, 'heal')])
@pytest.mark.parametrize('reverse', [True, False])
def test_multiple_originals_keep_their_own_writes_in_both_directions(size, branch, operation, reverse):
    tree = plan(size, branch, operation, reverse)
    writes, originals, unclaimed = expected(tree)
    events = node("""
const {tree}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict');
const input=""" + json.dumps(tree) + """;
const saved=tree(input,true),direct=tree(input,false);
assert.deepEqual(JSON.stringify(saved.events),JSON.stringify(direct.events));
assert.equal(saved.replay.late_live_reads,0);
for(const sample of [saved,direct]){
  assert.equal(sample.mark.error,null);
  assert.equal(sample.batch.transactions_open,0);
  assert.equal(sample.ack.acknowledged,sample.events.length);
}
console.log(JSON.stringify(saved.events));
""")
    batch = preflight_settlements(events, 8, 8)
    body = events[-1]['proof']['atomic_hp_commit']
    resource = replay_resources(resource_journal(body))
    indices = [int(row['target_uid']) - 801 for row in body['targets']]
    assert [(f, indices[i], *detail) for f, i, *detail in resource.writes] == writes
    assert {indices[i] for i in resource.withheld} == set(unclaimed)
    assert not resource.breaks
    assert len(batch.gaps) == int(bool(unclaimed))
    assert len(events) == len(originals) + 1
    for row, (frame, subject, debit) in zip(events, originals):
        assert row['target_uid'] == str(801 + subject)
        assert row['proof']['atomic_hp_pending']['frame_id'] == frame
        assert batch.hp[row['sequence']] == (None if subject in unclaimed else debit)
