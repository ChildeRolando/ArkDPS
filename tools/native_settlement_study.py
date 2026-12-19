"""Offline, single-battle projection of native receipts. No C8 inputs or payouts."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import struct

Q = 1 << 32
ROLES = {'apply', 'execute', 'log', 'break', 'award', 'create', 'effect', 'action', 'derive', 'scale'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def integer(n):
    return type(n) is int and n > 0


def bits(s):
    require(isinstance(s, str) and 1 <= len(s) <= 20 and str(int(s)) == s
            and -(1 << 63) <= int(s) < (1 << 63), 'invalid Q32.32')
    return int(s)


def vector(v):
    if v is None:
        return None
    require(type(v) is list and len(v) == 11 and all(type(n) is int for n in v[2:]), 'invalid modifier')
    bits(v[0])
    bits(v[1])
    return v


def ancestry(notes):
    """Validate the observed invocation forest, including omitted or repeated parents."""
    seen, edge, active = {}, {}, defaultdict(list)
    for r in notes:
        require(r.get('kind') == 'native_settlement_study' and r.get('version') == 1 and
                r.get('g', 1) == 1 and r.get('role') in ROLES, 'unrecognized receipt or generation')
        i, end, thread = r['id'], r['end'], r['thread']
        require(integer(i) and integer(end) and integer(thread) and i < end
                and i not in edge and end not in edge, 'duplicate or invalid edge')
        require(r['parent'] is None or integer(r['parent']), 'invalid parent')
        seen[i] = edge[i] = edge[end] = r
    chain = {}
    for n, r in sorted(edge.items()):
        lane = active[r['thread']]
        if n == r['end']:
            require(lane and lane.pop() == r['id'], 'crossing scopes')
        else:
            require(r['parent'] == (lane[-1] if lane else None), 'detached or shifted parent')
            chain[n] = {seen[i]['role']: i for i in lane}
            lane.append(n)
    return seen, chain


def identity(observations):
    """Preserve an explicit null, failed read, change and verified UID separately."""
    for a in observations:
        require(isinstance(a, list) and a and
                (len(a) == 1 and a[0] in ('missing', 'empty', 'conflict') or
                 len(a) == 4 and a[0] == 'ok' and integer(a[1]) and
                 type(a[2]) is int and type(a[3]) is int), 'actor shape')
    keys = {tuple(a) for a in observations if a[0] != 'missing'}
    if len(keys) > 1 or ('conflict',) in keys:
        return ['conflict']
    if not observations or any(a[0] == 'missing' for a in observations):
        return ['missing']
    return observations[0]


def current(a):
    return a[1] if a[0] == 'ok' else None


def fp(x):
    return struct.unpack('<f', struct.pack('<f', x))[0]


def logged_delta(v):
    # Nominal Logger input in the default implementation. Does not prove
    # non-cancellation, character eligibility or that a row was incremented.
    sign = {1: 1, 2: -1}.get(v[3])
    return None if sign is None else sign * max(0, bits(v[0]))


def stage(r, target):
    a, b = r['enter'], r['exit']
    result = dict(id=r['id'], end=r['end'], role=r['role'], valid=False)
    if not a or not b:
        return result
    left, right = vector(a['values']), vector(b['values'])
    links = r.get('same_apply_refs')
    ends = r.get('same_refs')
    for k, index in [('source', 8), ('target', 9), ('original', 10)]:
        item = identity([a[k], b[k]])
        if not ends or ends[index-8] is not True:
            item = ['conflict']
        if current(item) is not None and (left[index] != item[1] or right[index] != item[1]):
            item = ['conflict']
        if item == ['empty'] and (left[index] or right[index]):
            item = ['conflict']
        result[k] = item
    result.update(input_bits=bits(left[0]), start_bits=bits(left[1]), end_bits=bits(right[1]),
                  element=left[5] if left[5] == right[5] else None)
    same = (r.get('same_request') is True and links is not None and links[1] is True and integer(target) and
            current(result['target']) == target and left[2] == right[2])
    result['target_bound'] = same
    if r['role'] == 'execute':
        result['completed'] = r.get('completed')
        result['valid'] = same and a.get('receiver') is True and b.get('receiver') is True
        if a.get('balances') is not None and b.get('balances') is not None:
            x, y = map(bits, a['balances'])
            u, v = map(bits, b['balances'])
            result.update(hp_net=u-x, es_net=v-y)
            # A matching interval can still contain nested activity.
            if left[2] == 0:
                result['net_matches'] = (u-x)+(v-y) == bits(right[1])
    else:
        result.update(request_bits=logged_delta(left), entity_key=r.get('entity_key'))
        result['valid'] = same and left == right
        before, after = a.get('global'), b.get('global')
        if r.get('same_stats') is True and all(type(x) in (float, int) and math.isfinite(x) for x in (before, after)):
            result.update(global_before=before, global_after=after)
            # An unchanged rounded value cannot exclude a tiny increment.
            y = bits(left[1])
            predicted = fp(before + fp(max(0, -y)/Q))
            result['global_change'] = ('unchanged' if before == after else
                                        'matches_R' if predicted == after else 'different')
    return result


def project_apply(r, stages):
    a, b = vector(r['enter']), vector(r['exit'])
    req = a or b
    target = req[9] if req and integer(req[9]) else None
    domain = req[2] if req else None
    stable = bool(a and b and r.get('receiver') is True and target and r.get('same_refs') and
                  r['same_refs'][1] is True and
                  (a[9], a[2]) == (b[9], b[2]))
    out = dict(id=r['id'], frame_id=r.get('frame_id'), frame=r.get('frame'), domain=domain,
               target_uid=target, element=a[5] if a and b and a[5] == b[5] else None, completed=r.get('completed'),
               target_bound=stable, exit_bits=bits(b[1]) if b else None, stages=[], request_bits=None)
    for role, key in [('execute', 'execution_bits'), ('log', 'log_bits')]:
        selected = [s for s in stages if s['role'] == role]
        out[key] = None
        out[role+'_count'] = len(selected)
        readings = [stage(s, target) for s in selected]
        out['stages'].extend(readings)
        if len(selected) != 1 or not stable or not readings[0]['valid']:
            continue
        record = selected[0]
        v = record['enter']['values']
        if v[2] != domain:
            continue
        if role == 'execute':
            if record.get('completed') == 1:
                out[key] = readings[0]['end_bits']
        else:
            out[key] = readings[0]['start_bits']
            out['request_bits'] = readings[0]['request_bits']
    for name, index in [('source', 8), ('original', 10)]:
        observed = [s.get(name, ['missing']) for s in out['stages']]
        item = identity(observed)
        if a and b and (a[index] != b[index] or not r.get('same_refs') or r['same_refs'][index-8] is not True
                or any(x.get('same_apply_refs') and x['same_apply_refs'][index-8] is not True for x in stages)
                or any(
                x.get(name, ['missing'])[0] == 'ok' and x[name][1] != a[index] for x in out['stages'])):
            item = ['conflict']
        if not stable or not observed or any(not x['valid'] for x in out['stages']):
            if item[0] != 'conflict':
                item = ['missing']
        out[name+'_state'], out[name+'_uid'] = item[0], current(item)
    out['target_bound'] = stable and bool(out['stages']) and all(
        s.get('target_bound') is True for s in out['stages'])
    return out


def award(r):
    a, b = r['enter'], r['exit']
    if not a or not b:
        return dict(id=r['id'], verified=False)
    actor = identity([a['actor'], b['actor']])
    verified = bool(current(actor) and r.get('same_row') is True and a.get('key') and a['key'] == b.get('key')
                    and integer(r.get('element')) and type(a.get('count')) is int and a['count'] >= 0
                    and type(b.get('count')) is int and b['count'] == a['count']+1)
    return dict(id=r['id'], verified=verified, actor_uid=current(actor), key=a['key'],
                before=a.get('count'), after=b.get('count'), element=r['element'])


def observed_contributors(calls, episodes):
    """Report only observed EP decreases, not an inferred share of the HP.

    The first window may have started before observation. A reset, a missing
    receipt or a simultaneous second execution leaves the cycle unproved.
    """
    by_pair = defaultdict(list)
    for r in calls.values():
        if (r['domain'] == 5 and integer(r['element']) and r['target_bound']
                and r['execution_bits'] is not None and r['element'] == r['stages'][0]['element']):
            by_pair[r['target_uid'], r['element']].append(r)
    # The unit of observation is an executed modifier. A single execution
    # can notify several listeners, including repeated notifications for the
    # same element. Keep every boundary but never count the execution twice.
    observed = set()
    previous = {}
    for b in episodes:
        t, e = b['target_uid'], b['element']
        # Even a break outside Apply separates observations. If the owner
        # or subtype cannot be read, fence every potentially affected pair.
        if not t or not integer(e):
            for pair in by_pair:
                if (not t or t == pair[0]) and (not integer(e) or e == pair[1]):
                    if pair not in previous or previous[pair]['end'] < b['end']:
                        previous[pair] = b
            continue
        last = previous.get((t, e))
        if last is None or last['end'] < b['end']:
            previous[t, e] = b
        owner = b['ep_apply']
        if owner is None or owner in observed:
            continue
        observed.add(owner)
        start = last['end'] if last else 0
        if calls[owner]['stages'][0]['id'] <= start:
            continue
        b['previous_observed_break'] = last['id'] if last else None
        group = [r for r in by_pair[t, e] if r['stages'][0]['id'] > start and
                 (r['stages'][0]['end'] < b['id'] or r['id'] == b['ep_apply'])]
        b['observed_ep_calls'] = [r['id'] for r in group]
        b['decreasing_source_uids'] = sorted({
            r['source_uid'] for r in group if r['source_state'] == 'ok'
            and r['execution_bits'] < 0 and r['stages'][0]['start_bits'] == 0})
        b['trigger_apply_source_uid'] = calls[b['ep_apply']]['source_uid']


def effect_id(x):
    """An instance alone cannot bridge a changed key or holder."""
    if not x or not integer(x.get('uid')) or not x.get('key'):
        return None
    holder = identity([x.get('owner', ['missing'])])
    return (x['uid'], x['key'], tuple(holder)) if current(holder) else None


def registration(r):
    """Keep attempted links separate from a completed one-item list append."""
    a, b = r.get('enter'), r.get('exit')
    if not a or not b or r.get('same_list') is not True:
        return False
    parent, child = (effect_id(a.get(k)) for k in ('parent_buff', 'child_buff'))
    if not parent or not child or parent[0] == child[0]:
        return False
    if (parent != effect_id(b.get('parent_buff')) or child != effect_id(b.get('child_buff'))
            or a.get('cached') != child[0] or b.get('cached') != child[0]):
        return False
    start, end = a.get('length'), b.get('length')
    return bool(start and len(start) == 2 and all(type(v) is int and v >= 0 for v in start)
                and end == [start[0]+1, start[1]+1])


def effect_chains(ordered, calls, seen, episodes):
    """Project actual actions without a break/award gate or any damage-based join.

    A derived edge means the two instances were registered together. It is
    neither a permanent lifetime guarantee nor permission to inherit a caster.
    """
    roots, links, direct = defaultdict(list), defaultdict(list), defaultdict(list)
    for ep in episodes:
        for e in ep['effects']:
            roots[e['buff']].append((seen[e['id']], ep))
    for r in ordered:
        if r['role'] == 'derive':
            # Both endpoints of a conflicting receipt prevent a clean join.
            for uid in {v.get('uid') for x in (r['enter'], r['exit']) if x
                        for v in [x.get('child_buff')] if v and integer(v.get('uid'))}:
                links[uid].append(r)
        elif r['role'] == 'apply' and calls[r['id']]['domain'] == 0:
            direct[r['parent']].append(calls[r['id']])

    def walk(action, leaf, row):
        visited = set()
        while True:
            child = effect_id(leaf)
            if not child:
                return 'incomplete_instance'
            uid = child[0]
            if uid in visited:
                return 'cycle'
            visited.add(uid)
            row['path'].append(leaf)
            # A link registered after a synchronous trigger is not a
            # pre-existing link, even if the new child has the expected UID.
            edges = [v for v in links[uid] if v['id'] < action['id']]
            anchors = [(v, ep) for v, ep in roots[uid] if v['id'] < action['id']]
            if len(edges) + len(anchors) > 1:
                return 'ambiguous'
            if anchors:
                root, ep = anchors[0]
                if (tuple(root['enter']) != child[2] or root['thread'] != action['thread']
                        or root.get('key') != child[1]):
                    return 'root_conflict'
                if row['target'] != root['enter']:
                    return 'different_recipient'
                row['break_id'] = ep['id']
                return 'break_instance'
            if not edges:
                return 'no_parent_observed'
            edge, = edges
            if (edge['end'] >= action['id'] or edge['thread'] != action['thread']
                    or not registration(edge) or effect_id(edge['exit']['child_buff']) != child):
                return 'unverified_link'
            row['links'].append(edge['id'])
            registered = [edge[k]['child_buff'].get('source', ['missing']) for k in ('enter','exit')]
            row['source_checks'].append(dict(at_link=registered, consistency=identity(
                    registered + [leaf.get('source', ['missing'])])[0]))
            leaf = edge['exit']['parent_buff']

    result = []
    for r in ordered:
        if r['role'] != 'action':
            continue
        a, b = r['enter'] or {}, r['exit'] or {}
        target = identity([v.get('target', ['missing']) for v in (a, b)])
        source = identity([v.get('source', ['missing']) for v in (a, b)])
        row = dict(id=r['id'], method=r.get('method'), target=target, snapshot_source=source,
                   snapshot_ability_empty=[v.get('ability_empty') for v in (a, b)],
                   buff=a.get('buff') if a.get('buff') == b.get('buff') else None,
                   path=[], links=[], source_checks=[], break_id=None, executions=[])
        before, after = a.get('effect'), b.get('effect')
        if (integer(row['buff']) and effect_id(before) and effect_id(before)==effect_id(after)
                and row['buff']==before['uid']):
            leaf = dict(before)
            leaf['source'] = identity([v.get('source',['missing']) for v in (before,after)])
            if before != after:
                row['changed_effect'] = after
            row['lineage'] = walk(r, leaf, row)
        else:
            row['lineage'] = ('not_observed' if not before and not after else
                              'incomplete_instance' if not effect_id(before) or not effect_id(after)
                              else 'instance_changed')
        for call in direct[r['id']]:
            actual = identity([s.get('target', ['missing']) for s in call['stages']])
            bound = (call['target_bound'] and bool(current(target)) and actual == target
                     and call['completed'] == 1 and call['execution_bits'] is not None)
            executions = [v for v in call['stages'] if v['role']=='execute']
            row['executions'].append(dict(id=call['id'], bound=bound,
                 net_matches=executions[0].get('net_matches') if len(executions)==1 else None,
                 source=[call['source_state'],call['source_uid']],
                 original=[call['original_state'],call['original_uid']]))
        result.append(row)
    return result


def analyze(notes):
    seen, chain = ancestry(notes)
    ordered = sorted(notes, key=lambda r: r['id'])
    stages, children = defaultdict(list), defaultdict(list)
    unbound = []
    for r in ordered:
        role, parents = r['role'], chain[r['id']]
        if role in ('execute','log'):
            parent = parents.get('apply')
            require(r['apply'] == parent, 'shifted Apply link')
            if parent is not None:
                stages[parent].append(r)
            else:
                unbound.append(r['id'])
        if 'break' in parents:
            children[parents['break']].append(r)
    calls = {r['id']: project_apply(r, stages[r['id']]) for r in ordered if r['role']=='apply'}
    episodes, used_effects = [], Counter(r.get('buff') for r in notes if r['role']=='effect')
    for r in ordered:
        if r['role'] != 'break':
            continue
        n = r['id']
        t = current(identity([r['enter'],r['exit']]))
        e = r.get('element')
        candidates = children[n]
        awards = [award(c) for c in candidates if c['role']=='award']
        owner = calls.get(chain[n].get('apply'))
        episode = dict(id=n, end=r['end'], target_uid=t, element=e, awards=awards, counted_actor=None,
                       ep_apply=None, effects=[], actions=[], action_scopes=[], nested_hp=[])
        if integer(e) and t and len(awards)==1 and awards[0]['verified'] and awards[0]['element']==e:
            episode['counted_actor'] = awards[0]['actor_uid']
        if (owner and t and integer(e) and owner['domain']==5 and owner['target_bound']
                and owner['target_uid']==t and owner['element']==e and owner['execute_count']==1
                and chain[n].get('execute') == owner['stages'][0]['id']
                and owner['stages'][0]['element'] == e and owner['execution_bits'] is not None):
            episode['ep_apply'] = owner['id']
        effects = set()
        for c in candidates:
            if c['role'] != 'effect':
                continue
            creation = seen.get(chain[c['id']].get('create'))
            if (creation and c['parent']==creation['id'] and chain[creation['id']].get('break')==n and t
                    and current(identity([r['enter'],r['exit'],creation['enter'],creation['exit'],c['enter'],c['exit']]))==t
                    and integer(c.get('buff')) and used_effects[c['buff']]==1):
                effects.add(c['buff'])
                episode['effects'].append(dict(id=c['id'],buff=c['buff'],
                         source_empty=c['source_empty'],ability_empty=c['ability_empty']))
        actions, scopes = set(), set()
        for c in candidates:
            if c['role']!='action':
                continue
            a,b=c['enter'],c['exit']
            if not (a and b and t and current(identity([r['enter'],r['exit'],a['target'],b['target']]))==t):
                continue
            # Containment and instance equality are distinct observations.
            # An inner action may run before the outer creation even returns.
            scopes.add(c['id'])
            buff = a['buff'] if integer(a['buff']) and a['buff']==b['buff'] else None
            observed = dict(id=c['id'], buff=buff, snapshot_source=identity([a['source'],b['source']]))
            creator = chain[c['id']].get('effect')
            outer = next((x for x in episode['effects'] if x['id']==creator), None)
            episode['action_scopes'].append(dict(observed, enclosing_effect=creator,
                same_effect=outer['buff']==buff if outer and buff else None))
            if buff in effects and (outer and outer['buff']==buff or creator is None and any(
                    e['buff']==buff and seen[e['id']]['end'] < c['id'] for e in episode['effects'])):
                actions.add(c['id'])
                episode['actions'].append(observed)
        for c in candidates:
            call = calls.get(c['id'])
            if call and call['domain']==0:
                action = chain[c['id']].get('action')
                # Require the action's own direct observed Apply, not a
                # descendant's strike. This proves containment, never credit.
                direct = (action in scopes and c['parent']==action and call['target_bound']
                          and t==call['target_uid'] and r['enter']==identity([
                              s.get('target',['missing']) for s in call['stages']]))
                episode['nested_hp'].append(dict(id=c['id'], action_scope=action if direct else None,
                    observed_action=action if direct and action in actions else None))
        episodes.append(episode)
    observed_contributors(calls, episodes)
    result=list(calls.values())
    roles=Counter(r['role'] for r in notes)
    return dict(version=1, roles=roles, calls=result, episodes=episodes, detached_stages=unbound,
                effect_actions=effect_chains(ordered, calls, seen, episodes),
                detached_awards=[award(r) for r in ordered if r['role']=='award' and 'break' not in chain[r['id']]],
                counts=dict(hp=sum(r['domain']==0 for r in result),
                            ep=sum(r['domain']==5 for r in result),
                            verified_break_increments=sum(bool(r['counted_actor']) for r in episodes),
                            multi_source_windows=sum(len(r.get('decreasing_source_uids', ()))>1 for r in episodes),
                            direct_action_calls=sum(bool(x['action_scope']) for r in episodes for x in r['nested_hp']),
                            matched_actions=sum(bool(x['observed_action']) for r in episodes for x in r['nested_hp']),
                            matched_execution_and_log=sum(r['execution_bits'] is not None and
                                r['log_bits'] is not None for r in result)))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('extraction',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    summary=json.loads((args.extraction/'summary.json').read_bytes())
    require(summary.get('ok') is True, 'incomplete extraction')
    packet=(args.extraction/'notes.json').read_bytes()
    digest=hashlib.sha256(packet).hexdigest()
    require(summary.get('outputs',{}).get('notes.json') == digest, 'receipt digest mismatch')
    result=analyze(json.loads(packet))
    result['notes_sha256']=digest
    require(result['counts']['hp'] and result['roles']['log'], 'no HP/log study coverage')
    with args.output.open('x',encoding='utf-8') as stream:
        json.dump(result,stream,ensure_ascii=False,allow_nan=False,indent=1)
    print(dict(result['roles']),result['counts'])


if __name__=='__main__':
    main()
