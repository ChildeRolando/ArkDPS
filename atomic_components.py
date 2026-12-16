"""Independent component facts from the bounded canonical settlement reader.

The validated HP tree and raw hits belong to atomic_hp. This module validates
only the additional component axis and returns immutable consumer decisions;
it keeps no receipts, event cache or second damage ledger.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import json
import re
from struct import pack, unpack

MAX_COMPONENT_BYTES = 2 * 1024 * 1024


def _float32(value):
    try:
        return unpack('<f', pack('<f', value))[0]
    except OverflowError:
        return None


@dataclass(frozen=True)
class ComponentResolution:
    nominal: float | None
    shield: float | None
    mitigation: tuple | None
    terminal: str | None
    shield_total_known: bool
    shield_total_authority: str | None = None


@dataclass(frozen=True)
class UnappliedModifier:
    """A non-monetary receipt. Only a preflighted original can consume it."""
    sequence: int
    source_instance_uid: int
    target_uid: str
    damage_type: int
    formula_bits: int


def _nonnegative_fixed_bits(value):
    if type(value) is str and re.fullmatch(r'0|[1-9][0-9]{0,18}', value):
        raw = int(value)
        if raw <= (1 << 63) - 1:
            return raw
    return None


def _verify_formula_identity(match, fact, node, target):
    from atomic_hp import _require

    explicit_null = fact.get('source_mode') == 'explicit_null'
    _require((match['source_instance_uid'] is None if explicit_null else type(match['source_instance_uid']) is int)
             and match['source_instance_uid'] == fact['source_instance_uid']
             and type(match['target_uid']) is str and match['target_uid'] == target['target_uid']
             and type(match['damage_type']) is int and match['damage_type'] in ((5,) if fact['version'] == 8 else (1, 2, 3))
             and match['damage_type'] == node['damage_type'], 'invalid formula match component')


def _unapplied_modifier(fact, node, target, hp, motion, dependents):
    """Bind an unspent offer to the original's empty span, not its net HP."""
    from atomic_hp import MAX_SAFE, _integer, _require

    proof = fact['unapplied']
    counters = {'unit_attempts', 'executions', 'assignments', 'cancel_reason'}
    entered_unit = fact['version'] == 7 and type(proof) is dict and 'unit' in proof
    endpoints = {'delta_entry_bits', 'delta_return_bits'}
    evidence = {'unit', 'unit_return_at', 'child_calls'} if entered_unit else {'apply_entry_bits', 'apply_return_bits'}
    _require(type(proof) is dict and proof.keys() == counters | endpoints | evidence | {'match'}
             and all(type(proof[k]) is int for k in counters)
             and proof['unit_attempts'] == int(entered_unit)
             and proof['executions'] == proof['assignments'] == 0
             and all(proof[k] == '0' for k in endpoints), 'invalid unapplied observations')
    match = proof['match']
    _require(type(match) is dict and match.keys() == {
        'formula_bits', 'entry_bits', 'return_bits', 'source_instance_uid', 'target_uid', 'damage_type',
    }, 'invalid unapplied formula')
    _verify_formula_identity(match, fact, node, target)
    bits = _nonnegative_fixed_bits(match['formula_bits'])
    _require(bits is not None and int(float(bits)) == bits
             and match['formula_bits'] == match['entry_bits'] == match['return_bits'],
             'changed unapplied formula')
    owner = fact['frame_id']
    children = dependents.get(owner, ())
    _require(target['verified'] and hp == 0 and owner in motion.stationary
             and node['source'] and node['hp_span'][0] == node['hp_span'][1]
             and fact['entry_sequence'] + 1 == fact['exit_sequence']
             and node['hp_endpoints'][0] == node['hp_endpoints'][1],
             'unapplied modifier lacks independent stationary evidence')
    if entered_unit:
        unit = proof['unit']
        _require(0 < bits <= MAX_SAFE and 0 <= proof['cancel_reason'] < 2**31
                 and _integer(proof['unit_return_at'], zero=True)
                 and proof['unit_return_at'] == node['hp_span'][0]
                 and _integer(proof['child_calls'], zero=True) and proof['child_calls'] == len(children),
                 'invalid stationary Unit scope')
        # The count covers direct calls. Every descendant must be independently
        # identified. Indirect re-entry into this target invalidates the proof.
        pending = list(children)
        while pending:
            child = pending.pop()
            _require(child['target_index'] != node['target_index'] and child['target_uid']
                     and child['target_uid'] != node['target_uid'] and child['event_sequence'] is None,
                     'invalid stationary Unit scope')
            pending.extend(dependents.get(child['frame_id'], ()))
        _require(_hit_accumulator(unit, None, node, None, hp) == 0 and not unit['blocks']
                 and unit['unit_input'] == unit['unit_output'] == bits / 4294967296,
                 'unapplied Unit changed its offer or consumed a resource')
    else:
        _require(not children and proof['cancel_reason'] == 0
                 and proof['apply_entry_bits'] == proof['apply_return_bits'] == '0'
                 and (bits == 0 or node['hp_endpoints'][0] == 0),
                 'unapplied modifier lacks independent stationary evidence')
    return UnappliedModifier(node['event_sequence'], fact['source_instance_uid'], target['target_uid'],
                             node['damage_type'], bits)


def _ledger_formula_pair(pair, nominal):
    """Bind [GetFinalAtk, formula return] to this hit before computing any ratio."""
    from atomic_hp import _require

    _require(type(pair) is list and len(pair) == 2 and nominal is not None, 'invalid formula pair')
    before, result = map(_nonnegative_fixed_bits, pair)
    _require(before and result and int(float(before)) == before and int(float(result)) == result,
             'invalid formula operands')
    match = nominal.get('match')
    if match is not None:
        _require(pair[1] == match['formula_bits'], 'formula pair disagrees with the owned result')
    else:
        _require(nominal['method'] == 'shield_incoming' and result == nominal['amount'] * 4294967296,
                 'formula pair disagrees with the owned result')
    return before / 4294967296, nominal['amount']


def _verify_unit_transition(match, node, debit, total, through_shield):
    """The opening formula and actual remainder belong to one ordered Unit call."""
    from atomic_hp import MAX_SAFE, _integer, _require

    at = match['unit_return_at']
    opening, closing = int(match['entry_bits']), int(match['return_bits'])
    limit = debit.first if debit is not None else node['hp_span'][1]
    _require((debit is not None or through_shield and closing == 0)
             and _integer(at, zero=True) and node['hp_span'][0] <= at <= limit
             and type(total) is dict and (total.get('unit_return_bits') != '0') == through_shield
             and opening <= MAX_SAFE and closing <= MAX_SAFE
             and total.get('unit_input') == opening / 4294967296
             and total.get('unit_output') == closing / 4294967296,
             'invalid formula transition')


def _hit_accumulator(total, layers, node, nominal, hp, *, elemental=False):
    """Check the same hit's two endpoints against its ordered shield assignments."""
    from atomic_hp import MAX_FRAMES, MAX_SAFE, _number, _require

    fields = {'apply_entry_bits', 'apply_return_bits', 'unit_entry_bits', 'unit_return_bits',
              'unit_input', 'unit_output', 'blocks'}
    endpoints = {'entry_bits', 'return_bits'}
    assignment = endpoints | {'assign_entry_bits', 'assign_return_bits', 'absorbed_bits'}
    _require(type(total) is dict and total.keys() == fields
             and (node['damage_type'] == 5 if elemental else
                  node['source'] is not None and node['damage_type'] in (1, 2, 3)), 'invalid hit accumulator')
    raw = _nonnegative_fixed_bits(total['apply_return_bits'])
    _require(raw is not None and raw <= MAX_SAFE
             and total['apply_entry_bits'] == total['unit_entry_bits'] == '0'
             and total['unit_return_bits'] == total['apply_return_bits']
             and _number(total['unit_input']) and total['unit_input'] > 0
             and _number(total['unit_output'], positive=True)
             and (hp is None or hp <= total['unit_output']),
             'hit accumulator endpoints disagree')
    # The attack can change inside Unit before the first shield. Only observed
    # assignments move the accumulator. A stationary block is still a receipt.
    blocks = total['blocks']
    _require(type(blocks) is list and len(blocks) <= MAX_FRAMES, 'invalid hit accumulator blocks')
    ordered = sorted(layers or (), key=lambda item: item['entry_order'])
    balance = index = 0
    remainder = None
    for block in blocks:
        _require(type(block) is dict and block.keys() in (endpoints, assignment)
                 and block['entry_bits'] == str(balance), 'invalid hit accumulator block')
        if block.keys() == endpoints:
            _require(block['return_bits'] == str(balance), 'stationary block changed accumulator')
            continue
        _require(index < len(ordered), 'missing shield layer')
        layer = ordered[index]
        delta = _nonnegative_fixed_bits(block['absorbed_bits'])
        _require(delta is not None and 0 < delta <= raw
                 and block['assign_entry_bits'] == block['assign_return_bits'] == str(balance)
                 and block['return_bits'] == str(balance + delta)
                 and layer['version'] == 2 and layer['absorbed'] == delta / 4294967296
                 and (remainder is None or layer['incoming'] == remainder),
                 'hit accumulator assignment disagrees with layer')
        balance += delta
        index += 1
        remainder = layer['incoming'] - layer['absorbed']
    _require(balance == raw and index == len(ordered)
             and (remainder is None or remainder == total['unit_output']), 'hit accumulator does not conserve')
    if nominal is not None:
        amount = ordered[0]['incoming'] if ordered else total['unit_output']
        _require(nominal['amount'] == amount, 'nominal contradicts resource observations')
    return raw / 4294967296


def _verify_rebase_close(body, fact, hit, target, debit, observed_events, observations):
    # The adjustment is a separate, published movement. The following
    # damage setter must own both endpoints, not just balance the root.
    from atomic_hp import MAX_FRAMES, _integer, _number, _require, _same_clock_scope

    terminal = fact['terminal']
    entered, exited = fact['entry_sequence'], fact['exit_sequence']
    number, count = terminal['rebase_sequence'], terminal['rebase_count']
    _require(body['version'] == 7 and len(body['frames']) == len(body['targets']) == 1
             and body['root_frame_id'] == fact['frame_id'] and target['verified'] and debit > 0
             and terminal['state'] == 'alive' and terminal['finish_sequence'] is None
             and target['total_hp_heal'] == 0 and target['total_maxhp_rebase'] < 0
             and _integer(count) and count <= MAX_FRAMES and _integer(number)
             and number == entered + count and number + 1 == hit['sequence'] == exited,
             'invalid adjusted HP closing')
    uid = target['target_uid']
    timeline = observations.get(uid, ())
    begin, stop = bisect_right(timeline, entered), bisect_right(timeline, exited)
    _require(stop - begin == count, 'missing or competing MaxHP observation')
    cursor, delta = target['hp_before'], 0
    for index in range(begin, stop):
        key = timeline[index]
        prior = observed_events.get(key)
        _require(key == entered + 1 + index - begin and prior is not None
                 and prior.get('kind') == 'enemy_hp' and type(prior.get('proof')) is dict
                 and prior['proof'].get('method') == 'Entity.OnAttributeDirty'
                 and prior.get('source', False) is None and type(prior.get('amount')) is int and prior['amount'] == 0
                 and prior.get('target_instance') == uid and prior.get('target_uid', uid) == uid
                 and prior.get('target') == fact['target_cid'] and _integer(prior.get('frame'), zero=True)
                 and _number(prior.get('game_time'), positive=True) and _same_clock_scope(prior, hit),
                 'missing or competing MaxHP observation')
        _require(all(_number(prior.get(k)) for k in ('hp_before', 'hp_after', 'enemy_max_hp'))
                 and prior['hp_before'] == cursor and cursor > 0 and cursor != prior['hp_after']
                 and 0 < prior['hp_after'] <= prior['enemy_max_hp'], 'broken MaxHP chain')
        delta += prior['hp_after'] - cursor
        cursor = prior['hp_after']
    before, after = terminal['hp_before'], terminal['hp_after']
    _require(_number(before) and _number(after) and 0 < after < before == cursor
             and delta == target['total_maxhp_rebase'] and after == target['hp_after']
             and before - after == debit == target['total_hp_debit'], 'adjusted HP writer endpoints do not match')


def _closed_target_amount(body, fact, node, hit, target, debit, nodes):
    """Recheck one signed target settlement, without assigning any residual."""
    from atomic_hp import _integer, _number, _require

    proof = hit['proof']
    native = proof.get('native_modifier_observation')
    evidence = fact['closed_target']
    terminal = fact['terminal']
    keys = {'method', 'hp_before', 'real_delta', 'unit_input', 'unit_output', 'apply_entry_bits',
            'unit_entry_bits', 'unit_return_bits', 'apply_return_bits', 'block', 'first_child_sequence',
            'zero_child_frame_ids'}
    _require(type(evidence) is dict and evidence.keys() == keys and evidence['method'] == 'unit_and_writer'
             and body['version'] == 7 and body['complete'] and fact['frame_id'] == body['root_frame_id']
             and node['damage_type'] in (1, 2, 3) and node['source'] is not None
             and fact['target_cid'].startswith(('enemy_', 'trap_')) and target['verified'] and terminal is not None
             and hit.get('settlement_complete') is False and _number(hit.get('amount')) and hit['amount'] == 0
             and proof.get('method') == 'Entity.ApplyModifier' and type(native) is dict
             and native.get('method') == proof['method'] and type(native.get('version')) is int
             and native['version'] == 1 and _number(native.get('amount')), 'invalid closed target binding')
    incoming, outgoing = evidence['unit_input'], evidence['unit_output']
    _require(_number(evidence['hp_before']) and _number(evidence['real_delta'])
             and evidence['hp_before'] == target['hp_before'] and target['total_hp_heal'] == 0
             and 0 < debit == -evidence['real_delta'] == target['total_hp_debit']
             and debit == target['event_bound_hp_debit'] == target['attributed_hp_debit']
             and _number(incoming) and _number(outgoing) and debit <= outgoing == native['amount']
             and (fact['nominal'] is None or incoming == fact['nominal']['amount']),
             'closed target signed HP or amount changed')

    # A native total is read at the two returns, never derived by subtraction.
    bits = _nonnegative_fixed_bits(evidence['apply_return_bits'])
    _require(bits is not None and bits <= (1 << 53) - 1
             and evidence['unit_return_bits'] == evidence['apply_return_bits']
             and evidence['apply_entry_bits'] == evidence['unit_entry_bits'] == '0',
             'closed target accumulator mismatch')
    amount = bits / 4294967296
    _require(incoming - amount == outgoing, 'closed target input does not reconcile')
    block, layers = evidence['block'], fact['shield_layers']
    if bits == 0:
        _require(block is None and not layers and 'shield_absorbed' in hit and hit['shield_absorbed'] is None,
                 'explicit zero contradicts existing shield evidence')
    else:
        _require(type(block) is dict and block.keys() == {
                     'entry_bits', 'assign_entry_bits', 'assign_return_bits', 'absorbed_bits', 'return_bits'}
                 and block['entry_bits'] == block['assign_entry_bits'] == block['assign_return_bits'] == '0'
                 and block['return_bits'] == block['absorbed_bits'] == evidence['apply_return_bits']
                 and _number(hit.get('shield_absorbed')) and amount == hit['shield_absorbed']
                 and fact['nominal'] is not None and fact['nominal']['method'] == 'shield_incoming'
                 and layers and len(layers) == 1 and layers[0]['version'] == 2
                 and layers[0]['source_mode'] == 'dynamic' and layers[0]['debit_mode'] == 'absorbed'
                 and layers[0]['before'] == layers[0]['absorbed'] == layers[0]['assignment_input'] == amount
                 and layers[0]['after'] == 0 and layers[0]['incoming'] == incoming,
                 'closed target lacks the same numeric resource debit')
    children = evidence['zero_child_frame_ids']
    first = evidence['first_child_sequence']
    if terminal['state'] == 'alive':
        _require('rebase_sequence' in terminal and first is None and children == [] and amount > 0
                 and outgoing == debit and proof.get('settlement_unknown_reason')
                 == 'target settlement final HP proof unavailable', 'unsupported live target settlement')
    else:
        detail = proof.get('nested_settlement_detail')
        _require(type(detail) is dict and detail.get('reason') == 'missing_parent_checkpoint'
                 and detail.get('stage') == 'child_entry' and detail.get('parent_target_stage') == 'returned'
                 and proof.get('settlement_unknown_reason') == 'nested modifier changed target settlement scope'
                 and target['hp_before'] == debit and target['hp_after'] == target['total_maxhp_rebase'] == 0
                 and _integer(first) and terminal['finish_sequence'] <= first < hit['sequence']
                 and type(children) is list and 0 < len(children) < len(nodes) and all(_integer(i) for i in children),
                 'unsupported lethal target settlement')
        expected = set()
        for child_id, child in nodes.items():
            if child_id == fact['frame_id']:
                continue
            if child['target_index'] == node['target_index']:
                _require(child['target_uid'] == node['target_uid'] and child['parent_frame_id'] == fact['frame_id']
                         and child['event_sequence'] is None and child['hp_loss'] == 0,
                         'post-finish child is not empty')
                expected.add(child_id)
            else:
                _require(child['target_uid'] != node['target_uid']
                         and (child['event_sequence'] is None or first < child['event_sequence']),
                         'post-finish child order or identity changed')
        _require(len(children) == len(expected) and set(children) == expected,
                 'incomplete post-finish child coverage')
    return amount


def _transfer_terminal(body, node, terminal, debit, stationary):
    """The last positive debit belongs to this frame even if a child ran between writes."""
    from atomic_hp import _integer, _require

    index = terminal['transfer_index']
    if debit is None:
        _require(index is None and node['hp_loss'] == 0 and node['frame_id'] in stationary
                 and terminal['state'] == 'alive', 'terminal lacks an owned debit')
        return node['hp_endpoints'][1]
    _require(_integer(index, zero=True) and index == debit.last, 'terminal borrows another debit')
    _, kind, _, after, observation = body['transfers'][index]
    if terminal['state'] == 'finished':
        # _verify_transfers has already checked the complete reference.
        if type(observation) is dict:
            observation = observation['sequence']
        _require(debit.lethal == 1 and kind == 'finish' and observation == terminal['finish_sequence'],
                 'terminal lacks the lethal write')
    else:
        _require(not debit.lethal and kind == 'hp', 'terminal crosses a lethal debit')
    return after


def resolve_components(record, body, nodes, hits, hp, observed_events, observations, used_finishes,
                       component_finishes, fresh_floor, movement_evidence=None):
    # Import at call time: atomic_hp owns shared primitive and identity checks.
    from atomic_hp import MAX_FRAMES, _integer, _number, _require, _same_clock_scope, _verify_hit_identity

    facts = body['components']
    omitted = body['component_omitted']
    _require(type(facts) is list and len(facts) <= MAX_FRAMES
             and _integer(omitted, zero=True) and len(facts) + omitted <= len(nodes),
             'invalid component bound')
    try:
        size = len(json.dumps(facts, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8'))
    except (ValueError, TypeError, OverflowError, UnicodeError, RecursionError) as exc:
        raise ValueError('atomic HP: invalid component serialization') from exc
    _require(size <= MAX_COMPONENT_BYTES, 'component byte budget exceeded')
    unchanged = {item['frame_id'] for item in body['intervals'] if item['version'] == 3}
    if not facts:
        _require(not unchanged, 'unchanged interval lacks its component')
        return {}

    ledger_only = body['version'] == 8
    if ledger_only:
        _require(movement_evidence is not None, 'missing movement preflight')
        debits = movement_evidence.debits
        linked = movement_evidence.linked
        stationary = movement_evidence.stationary
    else:
        # One linear tree walk indexes positive descendants. No HP proof is rerun.
        children, starts, ends, positives = {}, {}, {}, {}
        for frame_id, node in nodes.items():
            children.setdefault(node['parent_frame_id'], []).append(frame_id)
        stack = [(body['root_frame_id'], True)]
        position = 0
        while stack:
            frame_id, entering = stack.pop()
            if not entering:
                ends[frame_id] = position
                continue
            starts[frame_id] = position
            node = nodes[frame_id]
            if _number(node['hp_loss'], positive=True) and node['hp_loss'] > 0:
                positives.setdefault(node['target_index'], []).append(position)
            position += 1
            stack.append((frame_id, False))
            stack.extend((child, True) for child in reversed(children.get(frame_id, ())))
    intervals = {interval['frame_id']: interval for interval in body['intervals']}
    own_finishes = {interval['finish_sequence']: interval['frame_id'] for interval in body['intervals']
                    if interval.get('finish_sequence') is not None}
    layers, result, owners = {}, {}, set()
    total_layers = total_blocks = 0
    header = {'version', 'frame_id', 'entry_sequence', 'exit_sequence', 'target_cid', 'source_instance_uid'}
    fields = header | {'nominal', 'mitigation', 'shield_layers', 'terminal'}
    dependents = None
    allowed_versions = {5: (1, 2), 6: (1, 2, 3), 7: (1, 2, 4), 8: (5, 6, 7, 8)}.get(body['version'], (1,))
    layer_fields = {'version', 'layer_id', 'buff_uid', 'buff_key', 'entry_order', 'exit_order',
                    'before', 'after', 'absorbed', 'incoming'}
    layer_v2_fields = layer_fields | {'source_mode', 'debit_mode', 'assignment_input'}
    for fact in facts:
        _require(type(fact) is dict, 'invalid component fields')
        fact_version = fact.get('version')
        _require(type(fact_version) is int, 'invalid component version')
        unapplied = fact_version in (6, 7) and 'unapplied' in fact
        if unapplied:
            expected = header | {'unapplied'}
        else:
            extra = 'hit_accumulator' if ledger_only else {3: 'shield_total', 4: 'closed_target'}.get(fact_version)
            expected = fields | {extra} if extra else fields
            if fact_version == 8:
                expected = expected | {'source_mode'}
        _require(fact_version in allowed_versions
                 and fact.keys() == expected
                 and _integer(fact['frame_id']), 'invalid component fields')
        owner = fact['frame_id']
        node = nodes.get(owner)
        _require(node is not None and owner not in owners, 'invalid or repeated component owner')
        owners.add(owner)
        target = body['targets'][node['target_index']]
        hit = hits.get(node['event_sequence'])
        _require(hit is not None and target['target_uid'] is not None, 'component lacks original hit')
        _verify_hit_identity(hit, node, target)
        _require(_same_clock_scope(hit, record), 'crossed component clock or scope')
        entered, exited = fact['entry_sequence'], fact['exit_sequence']
        _require(_integer(entered, zero=True) and entered >= fresh_floor and _integer(exited)
                 and entered < node['event_sequence'] <= exited < record['sequence'],
                 'invalid component sequence bounds')
        if ledger_only:
            lower, upper = movement_evidence.entry_bounds[owner]
            _require(lower <= entered < upper and exited == node['event_sequence'],
                     'component crosses an owned observation')
        _require(isinstance(fact['target_cid'], str) and 0 < len(fact['target_cid']) <= 128
                 and fact['target_cid'] == hit.get('target'), 'component identity changed')
        # An elemental bar can attribute the hit later. It never supplies the
        # missing instance of a modifier. Only the owned blocks prove absorption.
        if fact_version == 8:
            _require(node['damage_type'] == 5 and fact['source_mode'] in ('explicit_null', 'instance'),
                     'invalid elemental source mode')
        if fact.get('source_mode') == 'explicit_null':
            _require(node['source'] is None and node['source_character_uid'] is None
                     and hit.get('source') is None and 'source_character_uid' not in hit
                     and 'source_instance_uid' not in hit and fact['source_instance_uid'] is None
                     and type(fact['hit_accumulator']) is dict,
                     'invalid explicit null component')
        else:
            _require(_integer(fact['source_instance_uid'])
                     and type(hit.get('source_instance_uid')) is int
                     and fact['source_instance_uid'] == hit['source_instance_uid']
                     and (fact_version != 8 or node['source'] is not None), 'component identity changed')

        if unapplied:
            _require(body['complete'], 'unapplied modifier on incomplete transaction')
            if dependents is None:
                dependents = {}
                for item in nodes.values():
                    dependents.setdefault(item['parent_frame_id'], []).append(item)
            number = node['event_sequence']
            result[number] = _unapplied_modifier(fact, node, target, hp[number], movement_evidence, dependents)
            continue

        nominal, pair, shield, terminal = fact['nominal'], fact['mitigation'], fact['shield_layers'], fact['terminal']
        through_shield = (fact_version in (6, 7, 8) and type(nominal) is dict
                          and nominal.get('method') == 'shield_incoming' and 'match' in nominal)
        if through_shield or fact_version == 2 or (fact_version in (3, 4, 5, 6, 7, 8) and type(nominal) is dict
                                and nominal.get('method') == 'formula_matched_result'):
            _require(type(nominal) is dict and nominal.keys() == {'method', 'amount', 'cancel_reason', 'match'}
                     and (through_shield or nominal['method'] == 'formula_matched_result')
                     and _number(nominal['amount'], positive=True) and nominal['amount'] > 0
                     and type(nominal['cancel_reason']) is int and nominal['cancel_reason'] == 0,
                     'invalid nominal component')
            match = nominal['match']
            match_fields = {'formula_bits', 'entry_bits', 'return_bits', 'source_instance_uid',
                            'target_uid', 'damage_type'}
            adjusted = ledger_only and type(match) is dict and 'unit_return_at' in match
            if adjusted:
                match_fields.add('unit_return_at')
            _require(type(match) is dict and match.keys() == match_fields
                     and _nonnegative_fixed_bits(match['entry_bits'])
                     and match['formula_bits'] == match['entry_bits']
                     and _nonnegative_fixed_bits(match['return_bits']) is not None,
                     'invalid formula match component')
            if through_shield:
                _require(adjusted and pair is not None and target['verified']
                         and int(match['entry_bits']) != nominal['amount'] * 4294967296,
                         'invalid shield formula transition')
            else:
                _require((match['entry_bits'] != match['return_bits'] or fact_version == 8) == adjusted
                         and float(int(match['return_bits'])) / 4294967296 == nominal['amount']
                         and (not ledger_only or int(match['return_bits']) == nominal['amount'] * 4294967296),
                         'invalid formula match component')
            _verify_formula_identity(match, fact, node, target)
            if fact_version in (7, 8) and not through_shield:
                _require(target['verified'] and node['hp_loss'] > 0, 'nominal offer without HP payment')
            elif fact_version in (6, 7, 8):
                _require(fact['hit_accumulator'] is not None or target['verified'] and node['hp_loss'] > 0,
                         'nominal offer without settlement evidence')
            if adjusted:
                _verify_unit_transition(match, node, debits.get(owner), fact['hit_accumulator'], through_shield)
        elif nominal is not None:
            if fact_version == 8:
                _require(shield and type(nominal) is dict and nominal.get('method') == 'shield_incoming',
                         'unowned elemental nominal')
            _require(type(nominal) is dict and nominal.keys() == {'method', 'amount', 'cancel_reason'}
                     and nominal['method'] in ('formula_matched_return', 'shield_incoming')
                     and _number(nominal['amount'], positive=True) and nominal['amount'] > 0
                     and type(nominal['cancel_reason']) is int and nominal['cancel_reason'] == 0,
                     'invalid nominal component')
        if pair is not None and fact_version in (6, 7, 8):
            pair = _ledger_formula_pair(pair, nominal)
        elif pair is not None:
            _require(type(pair) is dict and pair.keys() == {'before', 'after'} and nominal is not None
                     and _number(pair['before'], positive=True) and _number(pair['after'], positive=True)
                     and pair['before'] >= pair['after'] == nominal['amount'], 'invalid mitigation component')
            pair = pair['before'], pair['after']
        if nominal is not None and nominal['method'] == 'formula_matched_return':
            _require(not ledger_only and pair is not None, 'nominal return lacks independent formula match')

        observed_shield = None
        if shield is not None:
            _require(type(shield) is list and len(shield) <= MAX_FRAMES, 'invalid shield component bound')
            total_layers += len(shield)
            _require(total_layers <= MAX_FRAMES, 'root shield layer budget exceeded')
            observed_shield = 0.0 if shield else None
            for layer in shield:
                _require(type(layer) is dict and type(layer.get('version')) is int
                         and layer['version'] in (1, 2)
                         and layer.keys() == (layer_fields if layer['version'] == 1 else layer_v2_fields)
                         and isinstance(layer['layer_id'], str)
                         and re.fullmatch(r'0x[0-9a-fA-F]{1,16}', layer['layer_id'])
                         and int(layer['layer_id'], 16) > 0
                         and _integer(layer['buff_uid']) and isinstance(layer['buff_key'], str)
                         and 0 < len(layer['buff_key']) <= 200
                         and _integer(layer['entry_order']) and _integer(layer['exit_order'])
                         and layer['entry_order'] < layer['exit_order']
                         and all(_number(layer[key], positive=True)
                                 for key in ('before', 'absorbed', 'incoming'))
                         and layer['absorbed'] > 0 and layer['absorbed'] <= layer['before']
                         and layer['absorbed'] <= layer['incoming'],
                         'invalid shield layer receipt')
                if layer['version'] == 1:
                    _require(_number(layer['after'], positive=True)
                             and layer['before'] >= layer['after']
                             and abs(layer['before'] - layer['after'] - layer['absorbed']) <= .01,
                             'invalid shield layer receipt')
                else:
                    # The dynamic assignment may debit the entire incoming
                    # amount and become negative. Only the captured absorbed
                    # argument supplies shield damage, never this counter delta.
                    _require(type(layer['source_mode']) is str and layer['source_mode'] in ('dynamic', 'fixed')
                             and type(layer['debit_mode']) is str and layer['debit_mode'] in ('absorbed', 'incoming')
                             and layer['before'] > 0 and _float32(layer['before']) == layer['before']
                             and _number(layer['after']) and _float32(layer['after']) == layer['after']
                             and _number(layer['assignment_input']) and layer['assignment_input'] > 0
                             and layer['absorbed'] <= layer['assignment_input']
                             and (layer['debit_mode'] == 'incoming' or layer['after'] >= 0)
                             and abs(layer['assignment_input'] - layer['before']) <= .01
                             and layer['after'] == _float32(layer['assignment_input'] - layer[
                                 'absorbed' if layer['debit_mode'] == 'absorbed' else 'incoming']),
                             'invalid shield layer v2 receipt')
                key = int(layer['layer_id'], 16)
                identity = (layer['buff_uid'], layer['buff_key'], target['target_uid'])
                bucket = layers.setdefault(key, (identity, []))
                _require(bucket[0] == identity, 'shield layer identity changed')
                bucket[1].append(layer)
                observed_shield += layer['absorbed']
            _require(observed_shield is None or _number(observed_shield, positive=True), 'shield sum overflow')
        if nominal is not None and nominal['method'] == 'shield_incoming':
            _require(shield is not None and len(shield) > 0
                     and nominal['amount'] == min(shield, key=lambda layer: layer['entry_order'])['incoming'],
                     'nominal incoming lacks first owned shield receipt')
        native_total = None
        if fact_version == 3:
            total = fact['shield_total']
            total_fields = {'method', 'entry_bits', 'return_bits', 'amount', 'block_count', 'layer_bits'}
            _require(type(total) is dict and total.keys() == total_fields
                     and body['complete']
                     and node['damage_type'] in (1, 2, 3) and node['source'] is not None
                     and fact['target_cid'].startswith(('enemy_', 'trap_'))
                     and total['method'] == 'modifier_extra_data' and total['entry_bits'] == '0'
                     and _nonnegative_fixed_bits(total['entry_bits']) == 0
                     and _nonnegative_fixed_bits(total['return_bits']) is not None
                     and _number(total['amount'], positive=True)
                     and float(int(total['return_bits'])) / 4294967296 == total['amount']
                     and _integer(total['block_count'], zero=True) and total['block_count'] <= MAX_FRAMES
                     and type(total['layer_bits']) is list
                     and len(total['layer_bits']) == len(shield or ())
                     and len(total['layer_bits']) <= total['block_count'], 'invalid shield total component')
            raw_sum = 0
            for receipt, layer in zip(total['layer_bits'], shield or ()):
                raw = _nonnegative_fixed_bits(receipt.get('absorbed_bits')) if type(receipt) is dict else None
                _require(type(receipt) is dict and receipt.keys() == {'layer_id', 'entry_order', 'absorbed_bits'}
                         and receipt['layer_id'] == layer['layer_id']
                         and type(receipt['entry_order']) is int and receipt['entry_order'] == layer['entry_order']
                         and raw is not None and raw > 0
                         and float(raw) / 4294967296 == layer['absorbed'], 'invalid shield total layer reference')
                raw_sum += raw
            _require(raw_sum <= (1 << 63) - 1 and raw_sum == int(total['return_bits']),
                     'shield total contradicts closed numeric layers')
            native_total = total['amount']
        resolved_hp = hp[node['event_sequence']]
        if ledger_only:
            total = fact['hit_accumulator']
            shield_complete = total is not None
            if shield_complete:
                _require(body['complete'], 'accumulator on incomplete transaction')
                selected_shield = _hit_accumulator(total, shield, node, nominal, resolved_hp,
                                                   elemental=fact_version == 8)
                total_blocks += len(total['blocks'])
                _require(total_blocks <= MAX_FRAMES, 'root block budget exceeded')
            else:
                selected_shield = observed_shield
            # Only the observed lower bound constrains an independent nominal.
            # An unknown HP amount remains unknown in the decision.
            known_hp = resolved_hp if resolved_hp is not None else 0
        else:
            old_shield = hit.get('shield_absorbed')
            selected_shield = old_shield if _number(old_shield, positive=True) else None
            if observed_shield is not None:
                # Positive receipts certify an observed lower bound. Preserve a
                # larger old amount; never turn an empty receipt set into zero.
                selected_shield = max(selected_shield or 0.0, observed_shield)
            if native_total is not None:
                # The native endpoint owns this exact amount, including zero.
                # Old raw facts remain immutable; a larger legacy amount cannot
                # replace the independently closed total with a lower bound.
                selected_shield = native_total
            known_hp = resolved_hp if resolved_hp is not None else hit['amount']
            shield_complete = (hit.get('settlement_complete') is True and resolved_hp is not None
                               and resolved_hp == hit['amount'] and _number(old_shield, positive=True)
                               and (observed_shield is None or observed_shield <= old_shield + .01))
            if native_total is not None:
                shield_complete = True

        if nominal is not None:
            tolerance = 0 if ledger_only else .01
            _require(nominal['amount'] + tolerance >= known_hp + (selected_shield or 0.0),
                     'nominal component contradicts known effective damage')
        state = None
        interval = intervals.get(owner)
        if owner in unchanged:
            _require(entered == interval['entry_sequence'] and exited == interval['exit_sequence']
                     and terminal is not None and (ledger_only or shield_complete) and shield
                     and all(item['version'] == 2 for item in shield),
                     'unchanged interval lacks matching shield component')
        if terminal is not None:
            fields_terminal = {'state', 'finish_sequence'}
            if ledger_only:
                fields_terminal.add('transfer_index')
            adjusted = body['version'] == 7 and type(terminal) is dict and 'rebase_sequence' in terminal
            if adjusted:
                fields_terminal |= {'rebase_sequence', 'rebase_count', 'hp_before', 'hp_after'}
            _require(type(terminal) is dict and terminal.keys() == fields_terminal
                     and terminal['state'] in ('alive', 'finished') and body['complete']
                     and resolved_hp is not None, 'invalid terminal component')
            if ledger_only:
                after = _transfer_terminal(body, node, terminal, debits.get(owner), stationary)
            else:
                if adjusted:
                    _verify_rebase_close(body, fact, hit, target, resolved_hp, observed_events, observations)
                elif owner == body['root_frame_id'] and target['verified']:
                    # Root closing HP is an aggregate. Intervening healing or
                    # MaxHP rebase cannot certify this hit's own terminal state.
                    # Isolated intervals retain their own independently closed
                    # window even when another part of the root later heals.
                    _require(target['total_hp_heal'] == 0 and target['total_maxhp_rebase'] == 0,
                             'terminal root includes heal or rebase')
                after = (target['hp_after'] if owner == body['root_frame_id'] and target['verified']
                         else interval['hp_after'] if interval is not None else None)
                _require(_number(after, positive=True), 'terminal lacks independent own HP closing')
                index = positives.get(node['target_index'], ())
                _require(bisect_left(index, ends[owner]) == bisect_right(index, starts[owner]),
                         'terminal borrows a positive same-target descendant')
            state, finish_number = terminal['state'], terminal['finish_sequence']
            target_observations = observations.get(target['target_uid'], ())
            begin, stop = bisect_right(target_observations, entered), bisect_right(target_observations, exited)
            if ledger_only and begin != stop:
                # Reconciled HP notifications and a later lethal writer
                # cannot change this owner's independently witnessed close.
                # A missing or unowned lifecycle event still contradicts it.
                target_observations = [
                    n for n in target_observations[begin:stop]
                    if n not in linked or (observed_events[n]['kind'] != 'enemy_hp'
                                           and (linked[n] == owner or state != 'alive'
                                                or observed_events[n]['proof']['method'] != 'Enemy.OnFinish'))
                ]
                begin, stop = 0, len(target_observations)
            if state == 'alive':
                _require(after > 0 and finish_number is None and (adjusted or begin == stop),
                         'contradictory alive component')
            else:
                _require(after == 0 and resolved_hp > 0 and _integer(finish_number)
                         and entered < finish_number < node['event_sequence']
                         and finish_number not in component_finishes
                         and (finish_number not in used_finishes or own_finishes.get(finish_number) == owner),
                         'invalid or repeated component finish')
                finish = observed_events.get(finish_number)
                proof = finish.get('proof') if finish is not None else None
                _require(type(proof) is dict and finish.get('kind') == 'enemy_finish'
                         and proof.get('method') == 'Enemy.OnFinish'
                         and finish.get('source', False) is None
                         and type(finish.get('amount')) is int and finish['amount'] == 0
                         and type(finish.get('finish_reason')) is int and finish['finish_reason'] != 0
                         and finish.get('target_instance') == target['target_uid']
                         and finish.get('target_uid', target['target_uid']) == target['target_uid']
                         and finish.get('target') == fact['target_cid']
                         and _number(finish.get('hp_after'), positive=True) and finish['hp_after'] == 0
                         and _same_clock_scope(finish, hit)
                         and stop - begin == 1 and target_observations[begin] == finish_number,
                         'component lacks matching terminal observation')
                component_finishes[finish_number] = owner
        authority = 'modifier_extra_data' if native_total is not None else None
        if ledger_only and shield_complete:
            authority = 'hit_accumulator'
        if fact_version == 4:
            selected_shield = _closed_target_amount(body, fact, node, hit, target, resolved_hp, nodes)
            shield_complete, authority = True, 'unit_and_writer'
        result[node['event_sequence']] = ComponentResolution(
            nominal['amount'] if nominal is not None else None, selected_shield,
            pair, state, shield_complete, authority)

    _require(unchanged <= owners, 'unchanged interval lacks its component')
    for _, receipts in layers.values():
        receipts.sort(key=lambda layer: layer['entry_order'])
        for left, right in zip(receipts, receipts[1:]):
            # V2 dynamic reads the very same stored Float32 output. A fresh
            # fixed input may differ; the V1 tolerance remains unchanged.
            continuous = (abs(left['after'] - right['before']) <= .01 if right['version'] == 1 else
                          right['source_mode'] == 'fixed' or left['after'] == right['before'])
            _require(left['exit_order'] <= right['entry_order']
                     and continuous,
                     'overlapping, repeated or disconnected shield layer receipts')
    return result
