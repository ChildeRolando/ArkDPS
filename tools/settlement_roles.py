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


def _role(action, execution, call, episodes, by_id):
    """Keep the mechanism and trigger association distinct from the HP source."""
    if call['source_state'] != 'empty':
        return 'direct' if call['source_state'] == 'ok' else 'unknown', execution['source'], 'execution'
    if not action:
        return 'unknown', None, 'no_action'
    path = action['path']
    if not path or action['lineage'] not in ('break_instance', 'no_parent_observed'):
        return 'unknown', None, action['lineage']
    if action.get('changed_effect') or any(
            item['consistency'] not in ('ok', 'empty') for item in action['source_checks']):
        return 'unknown', None, 'effect_changed'
    source = path[0].get('source', ['missing'])
    if action['lineage'] == 'break_instance':
        ep = episodes[action['break_id']]
        # The counter identifies one trigger. It is not a payment for every
        # descendant. A separate caster or original must not be overwritten.
        if any(part.get('source') != ['empty'] for part in path) or call['original_state'] != 'empty':
            return 'break_link', None, 'other_origin'
        if not ep['counted_actor']:
            return 'break_link', None, 'no_counter'
        counter = by_id[ep['awards'][0]['id']]
        actor = identity([counter['enter']['actor'], counter['exit']['actor']])
        if current(actor) != ep['counted_actor']:
            return 'break_link', None, 'invalid_counter'
        return 'break_link', actor, 'counted_trigger'
    if not current(source) or path[0].get('cached') != current(source):
        return 'effect', None, 'caster_unverified'
    witnesses = [execution['original']]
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
    if call['original_state'] not in ('ok', 'empty') or any(
            w != ['empty'] and w != source for w in witnesses):
        return 'effect', None, 'witness_conflict'
    if source not in witnesses:
        return 'effect', None, 'no_corroboration'
    return 'effect', source, 'corroborated_caster'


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
        role, actor, reason = _role(action, e, call, episodes, by_id)
        matched = e.get('net_matches') is True and e.get('es_net') == 0 and e['hp_net'] == call['execution_bits']
        # Counting a trigger and casting the resulting effect are independent.
        # A mechanism can have a stable identity even without a trigger counter.
        actor = actor if actor and current(actor) else None
        trigger = None
        if role == 'break_link':
            trigger, actor = actor, None
        origin = actor
        if role == 'break_link' and reason in ('counted_trigger', 'no_counter', 'invalid_counter'):
            origin = ['mechanism', action['break_id']]
        # No other source may turn uncertain HP into a zero or supply a missing UID.
        rows.append(dict(request=request, execution=e['id'], target=e['target'], frame=call['frame'],
                         source=e['source'], original=e['original'], direct_state=call['source_state'],
                         role=role, actor=actor, trigger=trigger, origin=origin, reason=reason,
                         effect=action['buff'] if action else None, episode=action['break_id'] if action else None,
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
    return dict(mechanisms=origins, by_side_player_instance=contributions, rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    receipts, header = read_sealed(args.directory)
    result = summarize(roles(receipts, analyze(receipts)))
    with args.output.open('x', encoding='utf8') as out:
        json.dump(dict(header=header, **result), out, ensure_ascii=False, allow_nan=False, indent=1)
    print(result['mechanisms'])


if __name__ == '__main__':
    main()
