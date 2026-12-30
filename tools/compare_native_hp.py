"""Independent HP evidence for sealed native studies. Never a writer or a player-credit resolver."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

if __package__:
    from . import native_settlement_study as native
else:
    import native_settlement_study as native


def _stable_target(row):
    """Only a stable instance can prove that an overlapping call concerns a different target."""
    first, last = row['enter'], row['exit']
    same = row.get('same_refs')
    if not first or not last or not same or same[1] is not True:
        return None
    if row['role'] == 'execute':
        actor = native.identity([first['target'], last['target']])
        if (first.get('receiver') is not True or last.get('receiver') is not True
                or native.current(actor) != first['values'][9]):
            return None
        first, last = first['values'], last['values']
    elif row.get('receiver') is not True:
        return None
    uid = first[9]
    return uid if native.integer(uid) and native.integer(last[9]) and uid == last[9] else None


def _isolated(notes):
    """An execution may change other resources or actors. Reject overlapping claims on this actor."""
    active, shared = {}, set()
    edges = sorted((n, r) for r in notes if r['role'] in ('apply', 'execute') for n in (r['id'], r['end']))
    for n, r in edges:
        if n == r['end']:
            active.pop(r['id'], None)
            continue
        uid = _stable_target(r)
        for prior, (other, target) in active.items():
            if target and uid and uid != target:
                continue
            # A synchronous enclosing Apply can contain several disjoint executions.
            # Its own Execute is subject to the same overlap test as any other one.
            if other['role'] == 'execute':
                shared.add(prior)
            if r['role'] == 'execute' and (other['role'] == 'execute' or other['thread'] != r['thread']):
                shared.add(n)
        active[n] = (r, uid)
    return shared


def execution_proofs(notes):
    """Key by native Apply ID. No resource transfer, damage type, character or game formula is an input."""
    seen, chain = native.ancestry(notes)
    ambiguous = _isolated(notes)
    stages = defaultdict(list)
    for row in notes:
        if row['role'] in ('execute', 'log'):
            parent = chain[row['id']].get('apply')
            native.require(row['apply'] == parent, 'shifted Apply link')
            if parent is not None:
                stages[parent].append(row)
    proofs = {}
    for key, row in seen.items():
        if row['role'] != 'apply':
            continue
        call = native.project_apply(row, stages[key])
        if (call['domain'] != 0 or not call['target_bound'] or type(call['completed']) is not int
                or call['completed'] != 1 or call['execute_count'] != 1 or call['log_count'] != 1):
            continue
        execute, log = call['stages']
        x, y = seen[execute['id']], seen[log['id']]
        if (execute['id'] in ambiguous or execute['end'] >= log['id']
                or type(x.get('completed')) is not int or execute.get('start_bits') != 0
                or not execute.get('net_matches') or not log['valid']
                or execute['target'] != log['target'] or execute['target'][2] != 2
                or not (call['execution_bits'] == call['exit_bits'] == call['log_bits'] == execute['hp_net'])):
            continue
        opening, closing = x['enter']['balances'], x['exit']['balances']
        # R is signed. It can include ES. A net zero does not prove no change.
        if (min(native.bits(opening[0]), native.bits(closing[0])) < 0
                or native.bits(opening[1]) or native.bits(closing[1]) or call['execution_bits'] > 0):
            continue
        proofs[key] = dict(apply_id=key, execute_id=x['id'], log_id=y['id'], target_uid=call['target_uid'],
                           frame=row['frame'], frame_id=row['frame_id'], source_state=call['source_state'],
                           source_uid=call['source_uid'], signed_bits=call['execution_bits'])
    return proofs


def resolve(hp, proof):
    """Compare only the HP channel. Never add the same debit, an ES debit or a shield layer twice."""
    if proof is None:
        return ('ledger', hp) if hp is not None else ('unknown', None)
    amount = -proof['signed_bits'] / native.Q
    if hp is None:
        return ('native', amount) if amount > 0 else ('unknown', None)
    # Compare Q32.32 at the representation of the original resource observations.
    if hp != amount:
        return 'conflict', None
    return 'agree', hp


def _unregistered(events, proofs, used):
    """Compare native executions to observed transfers, never to claimed frame totals.

    A matching debit is not a registered hit. Instance checks cannot authorize it,
    and a conflicting source does not erase the target's observed loss.
    """
    from atomic_resources import replay_resources, resource_journal

    rows = {k: dict(native=v, hp_status='missing', source_status='unknown')
            for k, v in proofs.items() if k not in used and v['signed_bits'] < 0}
    wanted = {r['native']['frame_id']: r for r in rows.values() if r['native']['frame_id'] is not None}
    if not wanted:
        return list(rows.values())
    for event in events:
        if event['kind'] != 'atomic_hp_commit':
            continue
        body = event['proof']['atomic_hp_commit']
        matches = [f for f in body['frames'] if f['frame_id'] in wanted]
        if not matches:
            continue
        trace = replay_resources(resource_journal(body))
        inputs = {o['frame_id']: o for o in body.get('observations', ())}
        for frame in matches:
            key = frame['frame_id']
            row = wanted[key]
            native.require('commit' not in row, 'ambiguous unregistered frame')
            row['commit'] = event['sequence']
            proof = row['native']
            if (frame['event_sequence'] is not None or event['frame'] != proof['frame']
                    or frame['target_uid'] != str(proof['target_uid'])):
                row['hp_status'] = 'unlinked'
                continue
            observed = trace.debits.get(key)
            row['observed_hp'] = observed
            if observed is not None:
                row['hp_status'] = 'observed' if observed == -proof['signed_bits'] / native.Q else 'different'
            item = inputs.get(key, {})
            actor = item.get('source_identity')
            if proof['source_state'] == 'ok' and actor and actor['instance_uid'] == proof['source_uid']:
                row.update(source_status='instance', source_key=actor['key'])
            elif proof['source_state'] == 'empty' and item.get('source_status') == 'explicit_null':
                row['source_status'] = 'explicit_null'
            elif (proof['source_state'] == 'conflict' or item.get('source_status') == 'conflict' or
                  proof['source_state'] in ('ok', 'empty') and (actor or item.get('source_status') == 'explicit_null')):
                row['source_status'] = 'conflict'
    return list(rows.values())


def compare(events, notes):
    from atomic_hp import preflight_settlements
    settled = preflight_settlements(events, 8, 8)
    proofs = execution_proofs(notes)
    frame_index = {}
    for row in notes:
        if row['role'] == 'apply' and row.get('frame_id') is not None:
            frame_id = row['frame_id']
            native.require(native.integer(frame_id) and frame_id not in frame_index, 'duplicate Apply frame')
            frame_index[frame_id] = row['id']
    result, counts, used = [], Counter(), set()
    for event in events:
        if event['kind'] != 'damage_settlement':
            continue
        seq = event['sequence']
        frame = event['proof']['atomic_hp_pending']['frame_id']
        key = frame_index.get(frame)
        proof = proofs.get(key)
        if proof:
            native.require(key not in used and proof['frame'] == event['frame']
                           and str(proof['target_uid']) == event['target_uid'], 'native link does not identify hit')
            used.add(key)
        hp = settled.hp[seq]
        decision, value = resolve(hp, proof)
        counts[decision] += 1
        if decision == 'agree':
            counts['positive' if value else 'zero'] += 1
        if hp is None or decision == 'conflict':
            result.append(dict(sequence=seq, frame_id=frame, status=decision, ledger_hp=hp, compared_hp=value,
                               event_source_uid=event.get('source_instance_uid'), native=proof))
    extra = _unregistered(events, proofs, used)
    return dict(counts=dict(counts), hits=len(settled.hp), exceptions=result,
                unregistered_positive=len(extra), unregistered=extra)


def sealed(folder):
    meta = json.loads((folder/'summary.json').read_bytes())
    native.require(meta['ok'] is True and meta['hp_context_dropped'] == 0 and len(meta['terminal']) == 1
                   and meta['confirmed'] == meta['terminal'][0]['ack'] == meta['terminal'][0]['through'],
                   'incomplete battle')
    def read(key):
        data = (folder/(key+'.json')).read_bytes()
        native.require(hashlib.sha256(data).hexdigest() == meta['outputs'][key+'.json'], 'study hash mismatch')
        value = json.loads(data)
        native.require(len(value) == meta[key], 'study length mismatch')
        return value
    events = read('events')
    native.require(len(events) == meta['confirmed'], 'incomplete event prefix')
    return dict(battle=meta['battle_id'], inputs=meta['outputs'], **compare(events, read('notes')))


if __name__ == '__main__':
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('fields', nargs='+', type=Path)
    print(json.dumps([sealed(folder) for folder in cli.parse_args().fields], ensure_ascii=False, indent=2))
