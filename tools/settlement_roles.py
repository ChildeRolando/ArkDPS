"""Sealed native execution and actor associations. No C8, bar or rDPS inputs."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from .native_settlement_study import analyze, current, identity, integer, require


def read_sealed(directory):
    """A single confirmed generation. An ACK is not an effect lifetime boundary."""
    header = json.loads((directory / 'summary.json').read_bytes())
    raw = (directory / 'notes.json').read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(header.get('ok') is True and header.get('issues') == [] and header.get('hp_context_dropped') == 0
            and header['outputs']['notes.json'] == digest, 'incomplete or changed study')
    rows = json.loads(raw)
    require(len(rows) == header['notes'] > 0, 'receipt count')
    end = header['confirmed']
    require(integer(end) and end == header['events'] and len(header['decisions']) == len(header['terminal']) == 1,
            'missing confirmation')
    decision, terminal = header['decisions'][0], header['terminal'][0]
    require(decision['confirmed'] is True and decision['feed'] == header['feed']
            and decision['generation'] == terminal['g'] == 1
            and terminal['through'] == decision['through'] == end and decision['observation'] == terminal['seq'],
            'unsealed generation')
    after = start = 0
    for group in header['groups']:
        lo, hi = group['notes']
        require(group['g'] == 1 and group['after'] == after and group['through'] >= after
                and lo == start <= hi <= len(rows)
                and all(n['g'] == 1 and n['ref'] == group['ref'] for n in rows[lo:hi]), 'shifted receipt group')
        after, start = group['through'], hi
    require(after == end and start == len(rows), 'unconfirmed tail')
    return rows, dict(battle=header['battle_id'], receipts=digest, confirmed=end)


def _trigger(episode, by_id):
    if not episode or not episode['counted_actor']:
        return None
    counter = by_id[episode['awards'][0]['id']]
    actor = identity([counter['enter']['actor'], counter['exit']['actor']])
    return actor if current(actor) == episode['counted_actor'] else None


def _path_issue(action):
    if not action:
        return 'no_action'
    if not action['path'] or action['lineage'] not in ('break_instance', 'no_parent_observed'):
        return action['lineage']
    if action.get('changed_effect') or any(
            item['consistency'] not in ('ok', 'empty') for item in action['source_checks']):
        return 'effect_changed'


def _role(action, execution, call, episode):
    """Keep the mechanism and trigger association distinct from the HP source."""
    if call['source_state'] == 'ok':
        return 'direct', execution['source'], 'execution'
    if call['source_state'] != 'empty':
        return 'unknown', None, call['source_state']
    issue = _path_issue(action)
    if issue:
        return 'unknown', None, issue
    path = action['path']
    snapshot = action['snapshot_source']
    if action['lineage'] == 'break_instance':
        # The creation, action snapshot and registered instances must all
        # agree. No counter is needed to observe a mechanical origin.
        root, = (e for e in episode['effects'] if e['buff'] == path[-1]['uid'])
        if (root['source_empty'] is not True or root['ability_empty'] is not True
                or snapshot != ['empty'] or call['original_state'] != 'empty'
                or any(v is not True for v in action['snapshot_ability_empty'])
                or any(p.get('source') != ['empty'] or p.get('cached') != 0
                       or p.get('ability', {}).get('owner') != ['empty']
                       or p.get('projectile') != ['empty'] for p in path)):
            return 'break_link', None, 'other_origin'
        return 'break_link', ['mechanism', episode['id']], 'registered_mechanism'
    if call['original_state'] not in ('ok', 'empty'):
        return 'effect', None, 'witness_conflict'
    return _caster(action, [execution['original']])


def _caster(action, witnesses):
    path = action['path']
    source = path[0].get('source', ['missing'])
    snapshot = action['snapshot_source']
    if not current(source) or path[0].get('cached') != current(source):
        return 'effect', None, 'caster_unverified'
    if snapshot != ['empty'] and snapshot != source:
        return 'effect', None, 'snapshot_disagreement'
    ability = path[0].get('ability', {})
    if current(ability.get('owner', ['missing'])):
        if ability.get('same_owner') is not True or not integer(ability.get('id')):
            return 'effect', None, 'ability_conflict'
    witnesses.append(ability.get('owner', ['missing']))
    projectile = path[0].get('projectile', ['missing'])
    if current(projectile):
        witnesses.append(path[0].get('launcher', ['missing']))
    elif projectile != ['empty']:
        return 'effect', None, 'projectile_unverified'
    if any(w != ['empty'] and w != source for w in witnesses):
        return 'effect', None, 'witness_conflict'
    if source not in witnesses:
        return 'effect', None, 'no_corroboration'
    return 'effect', source, 'corroborated_caster'


def effect_requests(receipts, native):
    """Observe the issuer even if a request never reaches HP execution.

    A request carries no payment. Cached UIDs may disprove an association,
    never establish a caster, an empty source or the existence of a loss.
    """
    by_id = {n['id']: n for n in receipts}
    calls = {c['id']: c for c in native['calls']}
    requests = {}
    for action in native['effect_actions']:
        for child in action['executions']:
            k = child['id']
            require(k not in requests, 'duplicate effect request')
            call, note = calls[k], by_id[k]
            row = requests[k] = dict(request=k, action=action['id'], target=action['target'],
                frame_id=call['frame_id'], execute_count=call['execute_count'], log_count=call['log_count'],
                issuer=None, status='unbound_request')
            start, end = note['enter'], note['exit']
            refs = note.get('same_refs')
            if not (start and end and note.get('receiver') is True and type(refs) is list
                    and len(refs) == 3 and all(v is True for v in refs)
                    and current(action['target']) == start[9] and start[8:] == end[8:] and start[2] == end[2]):
                continue
            issue = _path_issue(action)
            if issue:
                row['status'] = issue
                continue
            _, caster, reason = _caster(action, [])
            if caster and (action['snapshot_source'] != caster
                           or any(uid not in (0, current(caster)) for uid in (start[8], start[10]))):
                caster, reason = None, 'request_disagreement'
            row.update(issuer=caster, status=reason)
    return list(requests.values())


def roles(receipts, native):
    """One row per observed negative enemy execution. Grouping changes no amounts."""
    by_id = {n['id']: n for n in receipts}
    episodes = {b['id']: b for b in native['episodes']}
    parents = {}
    for action in native['effect_actions']:
        for child in action['executions']:
            require(child['id'] not in parents, 'duplicate action for an execution')
            parents[child['id']] = (action, child)
    rows = []
    for call in native['calls']:
        if call['domain'] != 0 or (call['execution_bits'] or 0) >= 0:
            continue
        e, = (v for v in call['stages'] if v['role'] == 'execute')
        if e['target'][2] != 2:
            continue
        request = call['id']
        action, child = parents.get(request, (None, None))
        if child is not None and not child['bound']:
            action = None
        episode = episodes.get(action['break_id']) if action else None
        role, origin, reason = _role(action, e, call, episode)
        matched = e.get('net_matches') is True and e.get('es_net') == 0 and e['hp_net'] == call['execution_bits']
        # Counting a trigger and casting the resulting effect are independent.
        # A mechanism can have a stable identity even without a trigger counter.
        actor = origin if origin and current(origin) else None
        trigger = _trigger(episode, by_id)
        element = episode['element'] if episode and integer(episode['element']) else None
        # No other source may turn uncertain HP into a zero or supply a missing UID.
        rows.append(dict(request=request, execution=e['id'], target=e['target'], frame=call['frame'],
                         source=e['source'], original=e['original'], direct_state=call['source_state'],
                         role=role, actor=actor, trigger=trigger, origin=origin, reason=reason,
                         effect=action['buff'] if action else None, episode=action['break_id'] if action else None,
                         break_element=element,
                         isolated=e['end'] == e['id']+1,
                         execution_bits=call['execution_bits'], hp_bits=-call['execution_bits'] if matched else None))
    return rows


def group(rows, key):
    totals = defaultdict(Counter)
    for row in rows:
        entry = totals[key(row)]
        entry['hits'] += 1
        if not row['isolated']:
            entry['nonisolated'] += 1
        if row['hp_bits'] is None:
            entry['unverified'] += 1
        else:
            entry['hp_bits'] += row['hp_bits']
    return dict(totals)


def summarize(rows):
    def person(r):
        a = r['actor']
        if not a and r['origin']:
            return 'mechanism'
        return f'{a[2]}/{a[3]}/{a[1]}' if a else 'unassigned'

    origins = group(rows, lambda row: row['role'])
    contributions = group(rows, person)
    require(len({r['execution'] for r in rows}) == len(rows), 'duplicate execution')
    require(sum(v['hp_bits'] for v in origins.values()) == sum(v['hp_bits'] for v in contributions.values()),
            'association changed HP')
    # A second view of the same mechanism subtotal. Group by the game's
    # observed break type, never the name of an action or the triggering unit.
    elements = group((r for r in rows if r['origin'] and r['origin'][0] == 'mechanism'),
                     lambda r: str(r['break_element']) if r['break_element'] else 'unknown')
    return dict(mechanisms=origins, by_side_player_instance=contributions,
                by_break_element=elements, rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    receipts, header = read_sealed(args.directory)
    native = analyze(receipts)
    result = summarize(roles(receipts, native))
    result['effect_requests'] = effect_requests(receipts, native)
    with args.output.open('x', encoding='utf8') as out:
        json.dump(dict(header=header, **result), out, ensure_ascii=False, allow_nan=False, indent=1)
    print(result['mechanisms'])


if __name__ == '__main__':
    main()
