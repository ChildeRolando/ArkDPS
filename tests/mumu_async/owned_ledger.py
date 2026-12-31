"""Check the isolated owned_hp.cpp scene with the existing C8 writer and reader."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from atomic_hp import preflight_settlements


def _require(ok, message):
    if not ok:
        raise ValueError('owned HP scene: ' + message)


def _edges(ledger):
    """Check source edges before any projection. The scene has two nested writes."""
    _require(type(ledger) is dict, 'missing ledger')
    rows = ledger.get('records')
    _require(type(rows) is list and len(rows) == 8 and type(ledger.get('published')) is int
             and ledger['published'] == len(rows), 'incomplete publication')
    _require(type(ledger.get('final_hp')) is int, 'missing independent scene return')
    # kind, phase, invocation, parent, depth. IDs count both Apply and setter.
    grammar = [(6, 0, 1, 0, 1), (7, 0, 2, 1, 2), (7, 1, 2, 1, 2), (6, 0, 3, 1, 2),
               (7, 0, 4, 3, 3), (7, 1, 4, 3, 3), (6, 1, 3, 1, 2), (6, 1, 1, 0, 1)]
    for ticket, (row, call) in enumerate(zip(rows, grammar), 1):
        length = 10 if call[0] == 7 else 15 if ticket == 4 else 14
        _require(type(row) is list and len(row) == length and all(type(v) is int for v in row)
                 and row[:6] == [ticket, *call] and 0 < row[6] == rows[0][6] <= 0xffffffff
                 and row[7] == 30, f'invalid edge {ticket}')
    parent, before, after, child, inner_before, inner_after, child_exit, parent_exit = rows
    _require(parent[8:13] == [10, 510, 1, 20, 0] and child[8:13] == [11, 510, 1, 7, 0]
             and parent_exit[8:12] == parent[8:12] and child_exit[8:12] == child[8:12]
             and all(edge[8] == parent[9] for edge in (before, after, inner_before, inner_after)),
             'actor, operation or target changed')
    _require(parent[13] == before[9] == 100 and after[9] == child[13] == inner_before[9]
             and inner_after[9] == child_exit[13] == parent_exit[13] == ledger['final_hp'],
             'disconnected HP observation or scene return')
    _require(child[14] == parent_exit[12] == after[9] - before[9] == -parent[11]
             and child_exit[12] == inner_after[9] - inner_before[9] == -child[11],
             'delta or parent checkpoint mismatch')
    return rows


def _replay(rows):
    result = subprocess.run(['node', str(Path(__file__).with_suffix('.js'))],
                            cwd=ROOT, input=json.dumps(rows), capture_output=True,
                            encoding='utf-8', timeout=30)
    _require(result.returncode == 0, 'worker replay failed ' + result.stderr[:800])
    return json.loads(result.stdout)


def validate(ledger):
    """Check one closed synthetic transaction. Return only after C8 preflight."""
    rows = _edges(ledger)
    replay = _replay(rows)
    events = replay['events']
    _require(replay['terminal_sequence'] == len(events) == 3
             and [event['sequence'] for event in events] == [1, 2, 3]
             and [event['kind'] for event in events] == ['damage_settlement'] * 2 + ['atomic_hp_commit']
             and all(event['frame'] == rows[0][7] for event in events), 'incomplete terminal prefix')
    settled = preflight_settlements(events, 8, 8)
    body = events[-1]['proof']['atomic_hp_commit']
    _require(body['complete'] and len(body['targets']) == 1 and not settled.gaps
             and len(body['transfers']) == len(body['frames']) == 2, 'unverified root')
    target = body['targets'][0]
    _require(target['verified'] and target['hp_before'] == rows[0][13]
             and target['hp_after'] == ledger['final_hp'], 'unverified final HP')
    # C8 publishes child before parent. Compare both writes in execution order.
    hits = []
    for i, (opening, start, end) in enumerate(((0, 1, 2), (3, 4, 5))):
        event, frame = events[1 - i], body['frames'][i]
        owner, before, after = rows[opening][8], rows[start][9], rows[end][9]
        _require(event['source_instance_uid'] == owner and event['target_uid'] == str(rows[opening][9])
                 and frame['parent_frame_id'] == i and frame['event_sequence'] == event['sequence']
                 and settled.hp.get(event['sequence']) == before - after
                 and body['transfers'][i][:4] == [frame['frame_id'], 'hp', before, after],
                 'C8 writer or debit mismatch')
        hits.append(dict(source_uid=owner, sequence=event['sequence'], hp=settled.hp[event['sequence']]))
    _require(target['total_hp_debit'] == rows[0][13] - ledger['final_hp'], 'unmatched debit')
    return dict(scope='owned_hp_offline_c8', hits=hits, final_hp=target['hp_after'],
                total_hp_debit=target['total_hp_debit'], terminal_sequence=replay['terminal_sequence'],
                late_live_reads=replay['late_live_reads'])
