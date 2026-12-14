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


def _nonnegative_fixed_bits(value):
    if type(value) is str and re.fullmatch(r'0|[1-9][0-9]{0,18}', value):
        raw = int(value)
        if raw <= (1 << 63) - 1:
            return raw
    return None


def resolve_components(record, body, nodes, hits, hp, finishes, observations, used_finishes,
                       component_finishes, fresh_floor):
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
    if not facts:
        return {}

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
                    if interval['finish_sequence'] is not None}
    layers, result, owners = {}, {}, set()
    total_layers = 0
    fields = {'version', 'frame_id', 'entry_sequence', 'exit_sequence', 'target_cid',
              'source_instance_uid', 'nominal', 'mitigation', 'shield_layers', 'terminal'}
    layer_fields = {'version', 'layer_id', 'buff_uid', 'buff_key', 'entry_order', 'exit_order',
                    'before', 'after', 'absorbed', 'incoming'}
    layer_v2_fields = layer_fields | {'source_mode', 'debit_mode', 'assignment_input'}
    for fact in facts:
        _require(type(fact) is dict, 'invalid component fields')
        fact_version = fact.get('version')
        allowed_versions = (1, 2, 3) if body['version'] == 6 else (1, 2) if body['version'] == 5 else (1,)
        _require(type(fact_version) is int and fact_version in allowed_versions
                 and fact.keys() == (fields | {'shield_total'} if fact_version == 3 else fields)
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
        _require(isinstance(fact['target_cid'], str) and 0 < len(fact['target_cid']) <= 128
                 and fact['target_cid'] == hit.get('target')
                 and _integer(fact['source_instance_uid'])
                 and type(hit.get('source_instance_uid')) is int
                 and fact['source_instance_uid'] == hit['source_instance_uid'], 'component identity changed')

        nominal, pair, shield, terminal = fact['nominal'], fact['mitigation'], fact['shield_layers'], fact['terminal']
        if fact_version == 2 or (fact_version == 3 and type(nominal) is dict
                                and nominal.get('method') == 'formula_matched_result'):
            _require(type(nominal) is dict and nominal.keys() == {'method', 'amount', 'cancel_reason', 'match'}
                     and nominal['method'] == 'formula_matched_result'
                     and _number(nominal['amount'], positive=True) and nominal['amount'] > 0
                     and type(nominal['cancel_reason']) is int and nominal['cancel_reason'] == 0,
                     'invalid nominal component')
            match = nominal['match']
            match_fields = {'formula_bits', 'entry_bits', 'return_bits', 'source_instance_uid',
                            'target_uid', 'damage_type'}
            _require(type(match) is dict and match.keys() == match_fields
                     and all(type(match[key]) is str and re.fullmatch(r'[1-9][0-9]{0,18}', match[key])
                             for key in ('formula_bits', 'entry_bits', 'return_bits'))
                     and match['formula_bits'] == match['entry_bits'] == match['return_bits']
                     and int(match['formula_bits']) <= (1 << 63) - 1
                     and float(int(match['formula_bits'])) / 4294967296 == nominal['amount']
                     and type(match['source_instance_uid']) is int
                     and match['source_instance_uid'] == fact['source_instance_uid']
                     and type(match['target_uid']) is str and match['target_uid'] == target['target_uid']
                     and type(match['damage_type']) is int and match['damage_type'] in (1, 2, 3)
                     and match['damage_type'] == node['damage_type'], 'invalid formula match component')
        elif nominal is not None:
            _require(type(nominal) is dict and nominal.keys() == {'method', 'amount', 'cancel_reason'}
                     and nominal['method'] in ('formula_matched_return', 'shield_incoming')
                     and _number(nominal['amount'], positive=True) and nominal['amount'] > 0
                     and type(nominal['cancel_reason']) is int and nominal['cancel_reason'] == 0,
                     'invalid nominal component')
        if pair is not None:
            _require(type(pair) is dict and pair.keys() == {'before', 'after'} and nominal is not None
                     and _number(pair['before'], positive=True) and _number(pair['after'], positive=True)
                     and pair['before'] >= pair['after'] == nominal['amount'], 'invalid mitigation component')
        if nominal is not None and nominal['method'] == 'formula_matched_return':
            _require(pair is not None, 'nominal return lacks independent formula match')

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
        resolved_hp = hp[node['event_sequence']]
        known_hp = resolved_hp if resolved_hp is not None else hit['amount']
        if nominal is not None:
            _require(nominal['amount'] + .01 >= known_hp + (selected_shield or 0.0),
                     'nominal component contradicts known effective damage')
        shield_complete = (hit.get('settlement_complete') is True and resolved_hp is not None
                           and resolved_hp == hit['amount'] and _number(old_shield, positive=True)
                           and (observed_shield is None or observed_shield <= old_shield + .01))
        if native_total is not None:
            shield_complete = True

        state = None
        if terminal is not None:
            _require(type(terminal) is dict and terminal.keys() == {'state', 'finish_sequence'}
                     and terminal['state'] in ('alive', 'finished') and body['complete']
                     and resolved_hp is not None, 'invalid terminal component')
            interval = intervals.get(owner)
            if owner == body['root_frame_id'] and target['verified']:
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
            if state == 'alive':
                _require(after > 0 and finish_number is None and begin == stop, 'contradictory alive component')
            else:
                _require(after == 0 and resolved_hp > 0 and _integer(finish_number)
                         and entered < finish_number < node['event_sequence']
                         and finish_number not in component_finishes
                         and (finish_number not in used_finishes or own_finishes.get(finish_number) == owner),
                         'invalid or repeated component finish')
                finish = finishes.get(finish_number)
                proof = finish.get('proof') if finish is not None else None
                _require(type(proof) is dict and proof.get('method') == 'Enemy.OnFinish'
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
        result[node['event_sequence']] = ComponentResolution(
            nominal['amount'] if nominal is not None else None, selected_shield,
            (pair['before'], pair['after']) if pair is not None else None, state, shield_complete,
            'modifier_extra_data' if native_total is not None else None)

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
