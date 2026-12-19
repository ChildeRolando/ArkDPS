"""Independent controls for the private fixed-hit study. No game process required."""
from copy import deepcopy
from fractions import Fraction
from itertools import permutations
import json
from pathlib import Path
import random
import subprocess
import sys
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The application owns a vendored package named tools. Test the independent
# research CLI modules in a separate namespace in either collection order.
_research = ModuleType('_settlement_research')
_research.__path__ = [str(ROOT/'tools')]
sys.modules[_research.__name__] = _research
from _settlement_research.native_settlement_study import analyze
from _settlement_research.rdps_calculation import MAX_BITS, MAX_EXTERNAL, Q, Unproved, multiply, shares, single_rate
from _settlement_research.rdps_study import conditional_accounts, study
from _settlement_research.settlement_roles import effect_requests, read_sealed, roles, summarize


@pytest.fixture(scope='module')
def raw():
    return json.loads(subprocess.check_output(['node', 'tests/native_settlement_study.js', '--scale', '--json'],
                                               cwd=ROOT))


@pytest.fixture
def notes(raw):
    return deepcopy(raw)


def test_fixed_actor_partition_and_actual_cap(notes):
    result = study(notes)
    assert result['outcomes'] == {'fixed_actions_only': 3, 'unreadable_snapshot': 1}
    assert result['scale_receipts']['outside_apply'] == 1
    assert result['certified_player_transfers'] == 0
    rows = result['rows']
    for row, nominal, actual in zip(rows, [[12, 9, 15], [12, 6], [8, 4]], [[12, 9, 15], [12, 5], [4, 0]]):
        split = row['counterfactual']['allocations']
        assert [r['actor'][1] for r in split] == [11, 12, 13][:len(actual)]
        assert [Fraction(*r['nominal']) / Q for r in split] == nominal
        assert [Fraction(*r['effective']) / Q for r in split] == actual
        assert sum(actual) * Q == row['hp_bits'] and sum(nominal) * Q == row['nominal_bits']
    assert rows[-1]['hp_bits'] == 12*Q and 'counterfactual' not in rows[-1]
    subset = result['fixed_subset']
    assert (subset['observed'], subset['replayed'], subset['external_gain_hits']) == (4, 3, 2)
    accounts = {r['origin'][1]: r for r in subset['accounts']}
    assert accounts[11]['initial_hp_bits'] == 57*Q
    assert accounts[11]['given'] == [29*Q, 1]
    assert [accounts[k]['conditional_hp'] for k in (11, 12, 13)] == [[28*Q, 1], [14*Q, 1], [15*Q, 1]]
    with pytest.raises(ValueError, match='duplicate'):
        conditional_accounts(rows+[rows[0]])


def test_player_joins_do_not_use_amount_frame_name_type_or_delivery_order(notes):
    original = study(notes)
    for r in notes:
        r.pop('frame_id', None)
        if r.get('frame') is not None:
            r['frame'] = 999
        if r['role'] in ('apply', 'execute', 'log', 'scale'):
            for phase in ('enter', 'exit'):
                if r[phase] is None:
                    continue
                v = r[phase] if r['role'] == 'apply' else r[phase]['values']
                v[4] = 1251
                if r['role'] == 'scale':
                    r[phase]['effect']['key'] = 'identical'
    changed = study(list(reversed(notes)))
    for r in original['rows']:
        r['frame'] = 999
    assert changed == original
    for r in notes:
        if r['role'] == 'scale' and r['enter'] and r['enter']['effect']['uid'] == 502:
            for phase in ('enter', 'exit'):
                r[phase]['effect'].update(cached=91, source=['ok', 91, 1, 0])
    split = study(notes)['rows'][0]['counterfactual']['allocations']
    assert [r['actor'][1] for r in split] == [11, 91, 13]


@pytest.mark.parametrize('fault', [
    'action_ref', 'apply_ref', 'returned', 'detached', 'missing_actor', 'different_caster',
    'changed_actor', 'stack', 'delta_cache', 'missing_effect', 'foreign_buff', 'unrelated_holder',
    'changed_type', 'entry_gap', 'inner_gap', 'exit_gap', 'missing_step', 'missing_route', 'es',
])
def test_fail_closed_locally_preserves_other_hits(notes, fault):
    steps = sorted((r for r in notes if r['role'] == 'scale'), key=lambda r: r['id'])
    first, middle, last = steps[:3]
    main = next(r for r in notes if r['id'] == first['parent'])
    run = next(r for r in notes if r['role'] == 'execute' and r.get('apply') == main['id'])
    if fault == 'action_ref':
        middle['same_refs'][0] = False
    if fault == 'apply_ref':
        middle['same_apply_refs'][1] = False
    if fault == 'returned':
        middle['completed'] = 0
    if fault == 'detached':
        middle['same_effect'] = False
    if fault == 'stack':
        middle['mode']['stackable'] = 1
    if fault == 'delta_cache':
        middle['mode']['writes_delta'] = True
    if fault == 'missing_effect':
        middle['enter']['effect'] = None
    if fault == 'changed_actor':
        middle['exit']['effect']['source'][3] = 3
    for phase in ('enter', 'exit'):
        effect = middle[phase]['effect']
        if fault == 'missing_actor':
            effect['source'] = ['missing']
        if fault == 'different_caster':
            effect['cached'] = 13
        if fault == 'foreign_buff':
            effect['source'][2] = 2
        if fault == 'unrelated_holder':
            effect['owner'][1] += 1
        if fault == 'changed_type':
            middle[phase]['values'][4] += 1
        if fault == 'es':
            run[phase]['balances'][1] = str(Q)
    if fault == 'entry_gap':
        first['enter']['values'][0] = str(7*Q)
    if fault == 'inner_gap':
        middle['enter']['values'][0] = str(13*Q)
    if fault == 'exit_gap':
        last['exit']['values'][0] = str(45*Q)
    if fault == 'missing_step':
        notes.remove(middle)
    if fault == 'missing_route':
        main.pop('route_stable')
    result = study(notes)
    affected, good = result['rows'][:2]
    assert 'counterfactual' not in affected and affected['hp_bits'] == 36*Q
    assert good['status'] == 'fixed_actions_only' and good['hp_bits'] == 17*Q


def test_owned_copies_observe_an_inner_change_even_at_equal_outer_endpoints():
    obs = json.loads(subprocess.check_output(
        ['node', 'tests/native_settlement_study.js', '--scale', '--accumulator', '--json'], cwd=ROOT))
    result = study(obs)['rows']
    changed, clean = result[:2]
    by_id = {row['id']: row for row in obs}
    assert by_id[changed['request']]['extra_bits'] == ['0', '0']
    assert by_id[changed['execution']]['extra_bits'] == ['0', '0']
    assert by_id[changed['steps'][1]['receipt']]['extra_bits'] == [str(3*Q)]*2
    assert changed['accumulator'] == 'nonzero' and changed['status'] == 'unverified_resource_path'
    assert changed['hp_bits'] == 36*Q and 'counterfactual' not in changed
    assert clean['accumulator'] == 'zero_at_observed_edges' and clean['counterfactual']


def test_an_unreadable_edge_is_distinct_from_an_older_research_capture(notes):
    sample = study(notes)['rows'][0]
    next(r for r in notes if r['id'] == sample['execution'])['extra_bits'][0] = None
    partial = study(notes)['rows'][0]
    assert partial['accumulator'] == 'incomplete' and 'counterfactual' not in partial
    for r in notes:
        r.pop('extra_bits', None)
    historical = study(notes)['rows'][0]
    assert historical['accumulator'] == 'not_observed'
    assert historical['counterfactual'] == sample['counterfactual']


def test_malformed_tree_cannot_reassign_a_multiplier(notes):
    r = next(r for r in notes if r['role'] == 'scale')
    r['apply'] = None
    with pytest.raises(ValueError, match='shifted multiplier'):
        study(notes)
    with pytest.raises(ValueError, match='duplicate'):
        study(notes + [r])


def test_net_equal_with_intervening_call_keeps_observation_but_does_not_allocate(notes):
    victim = study(notes)['rows'][0]
    execution = victim['execution']
    child = deepcopy(next(r for r in notes if r['role'] == 'apply' and r['completed'] == 0))
    for r in notes:
        for key in ('id', 'end', 'parent', 'apply'):
            if (r.get(key) or 0) > execution:
                r[key] += 2
    child.update(id=execution+1, end=execution+2, parent=execution)
    result = study(notes+[child])
    row = result['rows'][0]
    assert row['hp_bits'] == victim['hp_bits'] and row['execution_bits'] == victim['execution_bits']
    assert not row['isolated'] and 'counterfactual' not in row
    assert result['rows'][1]['status'] == 'fixed_actions_only'


@pytest.fixture(scope='module')
def with_origins():
    return json.loads(subprocess.check_output(
        ['node', 'tests/native_settlement_study.js', '--scale', '--origins', '--json'], cwd=ROOT))


def test_trigger_corroborated_actor_and_actual_modifier_are_distinct(with_origins):
    notes = deepcopy(with_origins)
    mechanism, added = study(notes)['rows'][-2:]
    trigger = ['ok', 11, 1, 0]
    assert mechanism['origin'] == ['mechanism', mechanism['episode']]
    assert mechanism['actor'] is None and mechanism['trigger'] == trigger
    assert added['origin'] == added['actor'] == trigger and added['trigger'] is None
    assert [x['effective'] for x in mechanism['counterfactual']['allocations']] == [[8*Q, 1], [4*Q, 1]]
    assert [x['effective'] for x in added['counterfactual']['allocations']] == [[12*Q, 1]]
    assigned = conditional_accounts([mechanism, added])['accounts']
    assert [a['origin'] for a in assigned] == [['break_element', 1], trigger]
    assert [a['conditional_hp'] for a in assigned] == [[8*Q, 1], [16*Q, 1]]
    award = next(r for r in notes if r['role'] == 'award')
    award['exit']['count'] = award['enter']['count']
    changed = study(notes)['rows'][-2]
    assert changed['trigger'] is None and changed['counterfactual'] == mechanism['counterfactual']
    extra = next(r for r in notes if r['role'] == 'action' and r['enter']['buff'] == 903)
    for phase in ('enter', 'exit'):
        extra[phase]['effect'].update(cached=77, source=['ok', 77, 1, 0])
    uncertain = study(notes)['rows'][-1]
    assert uncertain['actor'] is None and uncertain['hp_bits'] == 12*Q and 'counterfactual' not in uncertain


@pytest.mark.parametrize('witness', ['registration', 'context', 'ability', 'projectile', 'caster'])
def test_a_contradiction_cannot_convert_an_unknown_into_a_mechanism_or_actor(with_origins, witness):
    notes = deepcopy(with_origins)
    action = next(r for r in notes if r['role'] == 'action' and r['enter']['buff'] == 700
                  and r['enter']['source'] == ['empty'])
    extra = next(r for r in notes if r['role'] == 'action' and r['enter']['buff'] == 903)
    if witness == 'registration':
        next(r for r in notes if r['role'] == 'effect')['source_empty'] = False
    for phase in ('enter', 'exit'):
        if witness == 'context':
            action[phase]['source'] = ['ok', 77, 1, 0]
        elif witness == 'ability':
            action[phase]['ability_empty'] = False
        elif witness == 'projectile':
            action[phase]['effect']['projectile'] = ['missing']
        elif witness == 'caster':
            extra[phase]['source'] = ['ok', 77, 1, 0]
    main, added = study(notes)['rows'][-2:]
    assert main['trigger'] == ['ok', 11, 1, 0]
    blocked, valid = (added, main) if witness == 'caster' else (main, added)
    assert blocked['origin'] is None and 'counterfactual' not in blocked
    assert blocked['hp_bits'] == valid['hp_bits'] == 12*Q
    assert valid['counterfactual']


def test_mechanism_totals_follow_the_break_element_without_a_counter_or_multipliers(with_origins):
    notes = deepcopy([r for r in with_origins if r['role'] not in ('scale', 'award')])
    episode = next(r for r in notes if r['role'] == 'break')
    for value in (1, 713, None):
        episode['element'] = value
        result = summarize(roles(notes, analyze(notes)))
        group = result['by_break_element']
        assert group == {str(value) if value else 'unknown': result['by_side_player_instance']['mechanism']}
        assert sum(v['hp_bits'] for v in group.values()) == 12*Q
        assert result['rows'][-2]['trigger'] is None
        assert result['rows'][-1]['actor'] == ['ok', 11, 1, 0]


def test_unknown_route_and_malformed_action_are_not_neutral_steps(notes):
    first = min((r for r in notes if r['role'] == 'scale'), key=lambda r: r['id'])
    assert first['apply']
    first['mode']['valid_stacks'] = 1
    assert study(notes)['rows'][0]['status'] == 'stateful_or_unknown_mode'
    first['mode']['valid_stacks'] = 0
    first['completed'] = False
    first['exit']['values'][0] = first['enter']['values'][0]
    assert study(notes)['rows'][0]['status'] == 'action_return'
    next(r for r in notes if r['id'] == first['apply']).pop('attack')
    assert study(notes)['rows'][0]['status'] == 'nested_or_changed_route'


def test_request_source_survives_without_hp_execution_but_creates_no_payment():
    obs = json.loads(subprocess.check_output(
        ['node', 'tests/native_settlement_study.js', '--without-hp', '--json'], cwd=ROOT))
    native = analyze(obs)
    intent = {r['frame_id']: r for r in effect_requests(obs, native)}
    for i in (900, 901):
        assert intent[i]['issuer'] == ['ok', 12, 1, 0]
        assert intent[i]['execute_count'] == intent[i]['log_count'] == 0
    assert intent[902]['issuer'] is None and intent[902]['status'] == 'request_disagreement'
    assert not {r['request'] for r in roles(obs, native)} & {r['request'] for r in intent.values()}
    request = next(r for r in obs if r['id'] == intent[900]['request'])
    request['same_refs'][1] = False
    changed = {r['frame_id']: r for r in effect_requests(obs, analyze(obs))}
    assert changed[900]['issuer'] is None and changed[901] == intent[901]


def test_execution_and_log_disagreeing_on_a_source_cannot_pay_either(notes):
    first = study(notes)['rows'][0]
    log = next(r for r in notes if r['role'] == 'log' and r['parent'] == first['request'])
    for end in ('enter', 'exit'):
        log[end]['source'] = ['ok', 71, 1, 0]
        log[end]['values'][8] = 71
    row = study(notes)['rows'][0]
    assert row['direct_state'] == 'conflict'
    assert row['actor'] is row['origin'] is None and 'counterfactual' not in row
    assert row['hp_bits'] == first['hp_bits']


def test_factor_must_be_unique_and_reproducible():
    for x, y, reason in [(2*Q, 3*Q+1, 'no_exact_rate'), (1, 1, 'ambiguous_rate'), (False, 1, 'domain'),
                         (-1, 1, 'domain'), (Q, 2**63, 'domain')]:
        with pytest.raises(Unproved, match=reason):
            single_rate(x, y)
    with pytest.raises(Unproved):
        multiply(MAX_BITS, 2*Q)
    with pytest.raises(Unproved, match='reduction'):
        shares(Q, [('b', Q-1)], 'a', 4*Q, Q, Q)
    with pytest.raises(Unproved, match='too_many'):
        shares(Q, [(i+1, 2*Q) for i in range(MAX_EXTERNAL+1)], 'a', 4*Q, Q, Q)
    with pytest.raises(Unproved, match='replay'):
        shares(Q, [('b', 2*Q)], 'a', 4*Q, 2*Q, Q)


def test_shares_equal_all_actor_orders_and_preserve_fixed_rounding():
    # Independent permutation oracle. Include repeated, self, and fractional
    # factors and a cap before, between and after individual coalition totals.
    rng = random.Random(36071)
    for n in range(5):
        actors = tuple(range(2, n+2))
        for trial in range(15):
            start = rng.randint(Q, 57*Q)
            steps = [(a, rng.randrange(Q, 2*Q)) for a in (1, *actors, *actors)]
            rng.shuffle(steps)
            cap = rng.randint(1, 8*start)

            def amount(active):
                value = start
                for owner, rate in steps:
                    if owner == 1 or owner in active:
                        changed = int(Fraction(value) * Fraction(rate, Q))
                        assert single_rate(value, changed) == rate
                        value = changed
                return value, min(value, cap)

            full = amount(actors)
            candidate = shares(start, steps, 1, cap, *full)
            orders = list(permutations(actors))
            for i, split in enumerate(candidate):
                reference = {1: amount(())[i]}
                for order in orders:
                    for j, actor in enumerate(order):
                        delta = amount(order[:j+1])[i] - amount(order[:j])[i]
                        reference[actor] = reference.get(actor, 0) + Fraction(delta, len(orders))
                assert split == reference and sum(split.values()) == full[i]


def test_sealed_input_is_one_generation_and_receipts_do_not_depend_on_ack_page(notes, tmp_path):
    import hashlib
    for i, r in enumerate(notes):
        r.update(g=1, ref=str(i))
    raw = json.dumps(notes).encode()
    header = dict(ok=True, issues=[], hp_context_dropped=0, confirmed=len(notes), events=len(notes),
                  notes=len(notes), feed='one', battle_id='one:1', outputs={'notes.json': hashlib.sha256(raw).hexdigest()},
                  terminal=[dict(g=1, through=len(notes), seq=19)],
                  decisions=[dict(confirmed=True, generation=1, through=len(notes), observation=19, feed='one')],
                  groups=[dict(g=1, after=i, through=i+1, notes=[i, i+1], ref=str(i)) for i in range(len(notes))])
    (tmp_path/'notes.json').write_bytes(raw)
    path = tmp_path/'summary.json'
    path.write_text(json.dumps(header))
    assert read_sealed(tmp_path)[0] == notes
    assert study(read_sealed(tmp_path)[0]) == study(notes)
    for broken in (dict(hp_context_dropped=1), dict(groups=header['groups'][:-1]),
                   dict(groups=header['groups'][1:]), dict(confirmed=0), dict(decisions=[]),
                   dict(terminal=[dict(header['terminal'][0], g=2)])):
        path.write_text(json.dumps(dict(header, **broken)))
        with pytest.raises(ValueError):
            read_sealed(tmp_path)


def test_absent_multiplier_receipts_are_unknown_not_zero(notes):
    rows = [r for r in notes if r['role'] != 'scale']
    result = study(rows)
    assert result['outcomes'] == {'change_without_steps': 4}
    assert result['fixed_subset'] == dict(observed=4, replayed=0, external_gain_hits=0, accounts=[])
    assert all('counterfactual' not in r for r in result['rows'])
    data = roles(rows, analyze(rows))
    with pytest.raises(ValueError, match='duplicate'):
        summarize(data+[data[0]])
