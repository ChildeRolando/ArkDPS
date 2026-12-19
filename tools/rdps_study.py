"""Post-battle, diagnostic-only analysis of a fixed HP loss and observed DamageScale actions."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import json
from pathlib import Path

from .native_settlement_study import analyze, bits, current, effect_id, identity, require, vector
from .rdps_calculation import Q, Unproved, shares, single_rate
from .settlement_roles import read_sealed, roles


def checked(ok, reason):
    if not ok:
        raise Unproved(reason)


def matched(flags):
    return type(flags) is list and len(flags) == 3 and all(flag is True for flag in flags)


def _scale(row, main, value, victim, source):
    """Validate this particular write, including the identity of the active buff."""
    left, right = row.get('enter'), row.get('exit')
    checked(left and right, 'unreadable_snapshot')
    checked(row.get('method') == 'DamageScale.Execute' and row.get('parent') == main['id']
            and row.get('apply') == main['id'] and row['thread'] == main['thread']
            and row['end'] == row['id']+1, 'unbound_modifier')
    checked(matched(row.get('same_apply_refs')) and matched(row.get('same_refs')), 'different_modifier_refs')
    a, b = vector(left['values']), vector(right['values'])
    checked(a and b and a[1:] == b[1:] == main['enter'][1:]
            and left['way'] == right['way'] == main['way'] and left['attack'] == right['attack'] == main['attack'],
            'different_modifier')
    checked(bits(a[0]) == value, 'gap_before_action')
    first, last = left.get('effect'), right.get('effect')
    checked(row.get('same_effect') is True and first == last and effect_id(first), 'effect_unverified')
    checked(first['owner'] in (victim, source), 'third_party_holder')
    after = bits(b[0])
    checked(type(row.get('completed')) is int, 'action_return')
    if after == value and row['completed'] == 0:
        return after, None
    checked(row['completed'] == 1, 'action_return')
    mode = row.get('mode') or {}
    checked(all(type(mode.get(k)) is int and mode[k] == 0 for k in ('stackable', 'one_minus', 'valid_stacks'))
            and mode.get('writes_delta') is False,
            'stateful_or_unknown_mode')
    rate = single_rate(value, after)
    actor = identity([first.get('source', ['missing'])])
    checked(current(actor) and first.get('cached') == current(actor), 'unknown_effect_source')
    checked(actor[2] == 1, 'non_allied_modifier')
    return after, dict(receipt=row['id'], effect=first['uid'], holder=first['owner'], actor=actor,
                       before_bits=value, after_bits=after, rate_bits=rate)


def _accumulator(edges, observed):
    """Distinguish older captures from a missing copy or a nonzero boundary.

    extraData can reflect a block, inheritance or another edit. A nonzero
    endpoint vetoes an HP-only scenario. It never proves a shield amount.
    """
    if not observed:
        return 'not_observed'
    incomplete = False
    for edge in edges:
        pair = edge.get('extra_bits')
        if not isinstance(pair, list) or len(pair) != 2 or None in pair:
            incomplete = True
        elif any(bits(v) for v in pair):
            return 'nonzero'
    return 'incomplete' if incomplete else 'zero_at_observed_edges'


def _eligible(row, call, main, execute, steps):
    actor = row['origin']
    checked(actor and (actor[0] == 'mechanism' or actor[2] == 1), 'unresolved_or_other_side')
    checked(row['hp_bits'] is not None and call['completed'] == 1 and call['target_bound']
            and call['log_count'] == 1 and call['execution_bits'] == call['log_bits'] == call['exit_bits']
            and call['source_state'] in ('ok', 'empty') and call['original_state'] in ('ok', 'empty')
            and matched(main.get('same_refs')), 'unverified_execution')
    checked(execute['parent'] == main['id'] and row['isolated']
            and type(main.get('way')) is int and type(main.get('attack')) is int
            and main.get('route_stable') is True, 'nested_or_changed_route')
    logged, = (s for s in call['stages'] if s['role'] == 'log')
    checked(execute['end'] < logged['id'] and logged['input_bits'] == bits(main['exit'][0])
            and logged['target'] == row['target'], 'unbound_log')
    begin, end = main['enter'], main['exit']
    before, after = execute['enter'], execute['exit']
    checked(begin and end and begin[2:4] == [0, 2] and begin[7] == 0 and bits(begin[1]) == 0
            and begin[2:] == end[2:] and before['values'][1:] == begin[1:]
            and after['values'] == end and before['values'][0] == end[0], 'non_scalar_change')
    value = bits(begin[0])
    next_id = main['id']+1
    for change in steps:
        checked(change['id'] == next_id and change['end'] < execute['id'], 'uncovered_action_interval')
        value, evidence = _scale(change, main, value, row['target'], row['source'])
        if evidence:
            row['steps'].append(evidence)
        next_id = change['end']+1
    checked(next_id == execute['id'], 'uncovered_apply_interval')
    checked(value == bits(before['values'][0]) and call['request_bits'] == -value, 'gap_before_execution')
    checked(row['accumulator'] not in ('nonzero', 'incomplete'), 'unverified_resource_path')
    start_hp, start_es = map(bits, before['balances'])
    final_hp, final_es = map(bits, after['balances'])
    checked(start_es == final_es == 0 and start_hp-final_hp == row['hp_bits'] and final_hp >= 0,
            'unsupported_resource')
    checked(any(s['rate_bits'] != Q for s in row['steps']), 'no_effective_multiplier')
    nominal, actual = shares(bits(begin[0]), [(tuple(s['actor']), s['rate_bits']) for s in row['steps']],
                             tuple(actor), start_hp, value, row['hp_bits'])
    # Fractions stay exact until presentation. Use a common raw-bit unit for
    # both outputs. This is a partition of one hit, never an additional hit.
    def rational(x):
        return [x.numerator, x.denominator]
    row['counterfactual'] = dict(cap_bits=start_hp, allocations=[
        dict(actor=list(k), retained=k == tuple(actor),
             nominal=rational(v), effective=rational(actual[k])) for k, v in nominal.items()])


def conditional_accounts(rows):
    """Partition only the replayed hits. No denominator or whole-battle rate."""
    accounts = defaultdict(Counter)
    seen = set()
    used = moved = 0
    for row in rows:
        require(row['execution'] not in seen, 'duplicate execution')
        seen.add(row['execution'])
        trial = row.get('counterfactual')
        if not trial:
            continue
        require(row['status'] == 'fixed_actions_only', 'unverified distribution')
        used += 1
        origin = tuple(row['origin'])
        owner = (('break_element', row['break_element'])
                 if origin[0] == 'mechanism' and row['break_element'] else origin)
        accounts[owner]['initial'] += row['hp_bits']
        outgoing = 0
        for share in trial['allocations']:
            actor = tuple(share['actor'])
            if actor == origin:
                continue
            amount = Fraction(*share['effective'])
            accounts[actor]['incoming'] += amount
            outgoing += amount
        accounts[owner]['outgoing'] += outgoing
        moved += outgoing > 0
    result = []
    for key, values in accounts.items():
        initial, incoming, outgoing = (values[k] for k in ('initial', 'incoming', 'outgoing'))
        effective = initial + incoming - outgoing
        require(0 <= outgoing <= initial and incoming >= 0, 'invalid account balance')
        result.append(dict(origin=list(key), initial_hp_bits=initial,
                           received=[incoming.numerator, incoming.denominator],
                           given=[outgoing.numerator, outgoing.denominator],
                           conditional_hp=[effective.numerator, effective.denominator]))
    require(sum(r['initial_hp_bits'] for r in result) == sum(Fraction(*r['conditional_hp']) for r in result),
            'conditional HP was not conserved')
    return dict(observed=len(seen), replayed=used, external_gain_hits=moved, accounts=result)


def study(receipts):
    native = analyze(receipts)
    projected = roles(receipts, native)
    by_id = {r['id']: r for r in receipts}
    calls = {c['id']: c for c in native['calls']}
    changes = defaultdict(list)
    for r in sorted(receipts, key=lambda a: a['id']):
        if r['role'] != 'scale':
            continue
        # Re-derive the enclosing Apply from the validated call tree. A bad
        # cross-reference must not silently remove a step from a different hit.
        owner = r['parent']
        while owner is not None and by_id[owner]['role'] != 'apply':
            owner = by_id[owner]['parent']
        require(owner == r.get('apply'), 'shifted multiplier receipt')
        changes[owner].append(r)

    counts = Counter()
    dispositions = Counter()
    observed = any('extra_bits' in r for r in receipts)
    for row in projected:
        k = row['request']
        call, main, execute = calls[k], by_id[k], by_id[row['execution']]
        row['steps'] = []
        row['apply_bits'] = bits(main['enter'][0]) if main['enter'] else None
        row['nominal_bits'] = -call['request_bits'] if call['request_bits'] is not None else None
        steps = changes.pop(k, [])
        row['accumulator'] = _accumulator([main, *steps, execute], observed)
        try:
            if not steps:
                changed = row['apply_bits'] != row['nominal_bits']
                raise Unproved('change_without_steps' if changed else 'no_observed_steps')
            _eligible(row, call, main, execute, steps)
            row['status'] = 'fixed_actions_only'
        except Unproved as error:
            row['status'] = str(error)
        counts[row['status']] += 1
        dispositions[row['status']] += len(steps)
    for k, extra in changes.items():
        dispositions['outside_apply' if k is None else 'outside_enemy_loss'] += len(extra)
    require(sum(dispositions.values()) == native['roles'].get('scale', 0), 'lost scale receipt')
    return dict(scope='observed_enemy_hp_only', assumption='hold_all_other_actions_and_selection_fixed',
                certified_player_transfers=0, outcomes=counts, scale_receipts=dispositions,
                fixed_subset=conditional_accounts(projected), rows=projected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    receipts, header = read_sealed(args.directory)
    report = study(receipts)
    with args.output.open('x', encoding='utf8') as stream:
        json.dump(dict(header=header, **report), stream, ensure_ascii=False, allow_nan=False, indent=1)
    print(report['outcomes'], report['scale_receipts'])


if __name__ == '__main__':
    main()
