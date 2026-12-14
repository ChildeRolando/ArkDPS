"""Versioned shield assignments keep actual absorption distinct from counters."""
from copy import deepcopy
from struct import pack, unpack

import pytest

from atomic_components import ComponentResolution
from atomic_hp import atomic_hp_resolutions
from event_stream import StreamGap
from test_atomic_component_ledger import record, statistics
from test_atomic_component_protocol import component_prefix, layer, resolve
from test_atomic_hp_interval_protocol import _node, _target
from test_atomic_hp_main_integration import ordinary


def f32(value):
    return unpack('<f', pack('<f', value))[0]


def assignment(*, before=50, absorbed=10, incoming=40, source='fixed', debit='incoming',
               entry=1, exit=2):
    return dict(version=2, layer_id='0xabc', buff_uid=99, buff_key='shield_test',
                entry_order=entry, exit_order=exit, before=before,
                after=f32(before-(absorbed if debit == 'absorbed' else incoming)),
                absorbed=absorbed, incoming=incoming, source_mode=source,
                debit_mode=debit, assignment_input=before)


def prefix(**options):
    events, body, fact = component_prefix()
    fact['shield_layers'] = [assignment(**options)]
    return events, body, fact


def split_prefix():
    events, body, outer = prefix()
    child = deepcopy(events[0])
    child['proof']['atomic_hp_pending']['frame_id'] = 2
    body['frames'][0].update(event_sequence=2, hp_loss=25)
    body['frames'].append(_node(2, 1, 1, 5, 0))
    events[0]['sequence'] = outer['exit_sequence'] = 2
    events[-1]['sequence'] = 3
    events.insert(0, child)
    outer['terminal'] = None
    inner = deepcopy(outer)
    inner.update(frame_id=2, exit_sequence=1)
    body['components'].append(inner)
    outer['shield_layers'] = [assignment(entry=3, exit=4)]
    return events, body, inner, outer


def report(events):
    return dict(events=events, mark=dict(frame=30, game_time=1, sequence=events[-1]['sequence']),
                batch=dict(partial_damage_version=8, atomic_hp_settlement_version=4,
                           quality_contract_version=1, source_attribution_version=1))


@pytest.mark.parametrize('source', ['dynamic', 'fixed'])
@pytest.mark.parametrize('debit', ['absorbed', 'incoming'])
def test_v2_assignments_resolve_actual_absorption_without_mutating_the_raw_receipt(source, debit):
    events, body, _ = prefix(source=source, debit=debit)
    frozen = deepcopy(events)
    hp, components = resolve(events)
    assert hp == atomic_hp_resolutions(events, 8, 4) == {1: 30}
    assert components == {1: ComponentResolution(40, 10, (80, 40), 'alive', False)}
    assert body['version'] == 4 and body['components'][0]['version'] == 1
    assert events == frozen
    assert resolve(events, accepted_sequence=2, receipts={e['sequence']: e for e in events}) == ({}, {})


@pytest.mark.parametrize('source', ['dynamic', 'fixed'])
def test_incoming_debit_can_make_dynamic_output_negative_without_inventing_shield_damage(source):
    events, _, fact = prefix(before=5, absorbed=5, source=source)
    assert fact['shield_layers'][0]['after'] == -35
    hp, components = resolve(events)
    assert hp == {1: 30}
    assert components[1] == ComponentResolution(40, 5, (80, 40), 'alive', False)
    stats = statistics(capability=4)
    record(stats, components[1])
    lane = stats._settlement_row('char_a')
    assert lane['known_hp_damage'] == 30 and lane['known_shield_damage'] == 5
    assert lane['effective_damage'] == 35 and lane['observed_damage'] == 40
    assert lane['complete'] is False and lane['unverified_hits'] == 1


def test_v2_uses_actual_assignment_input_with_a_small_tolerance_only_for_the_input_conversion():
    events, _, fact = prefix()
    receipt = fact['shield_layers'][0]
    receipt.update(assignment_input=50.005, after=f32(10.005))
    assert resolve(events)[1][1].shield == 10
    receipt['after'] = 10.02
    with pytest.raises(ValueError, match='shield layer v2'):
        resolve(events)


@pytest.mark.parametrize(('before', 'absorbed', 'incoming', 'debit', 'after'), [
    (1_000_000, 599.21875, 1000, 'absorbed', 999400.75),
    (25, 25, 100000012, 'incoming', -99999984),
])
def test_v2_uses_exact_float32_storage_even_when_rounding_exceeds_old_absolute_tolerance(
        before, absorbed, incoming, debit, after):
    events, _, fact = prefix(before=before, absorbed=absorbed, incoming=incoming, debit=debit)
    fact['nominal']['amount'] = fact['mitigation']['after'] = incoming
    fact['mitigation']['before'] = incoming * 2
    receipt = fact['shield_layers'][0]
    assert receipt['after'] == after
    deduction = absorbed if debit == 'absorbed' else incoming
    assert abs(after - (before - deduction)) > .01
    assert resolve(events)[1][1].shield == absorbed
    # A one-ULP change is still a valid Float32; the exact assignment result
    # must reject it rather than using a relative or absolute output tolerance.
    bits = unpack('<I', pack('<f', after))[0]
    receipt['after'] = unpack('<f', pack('<I', bits + 1))[0]
    with pytest.raises(ValueError, match='shield layer v2'):
        resolve(events)


@pytest.mark.parametrize('key', ['before', 'after'])
def test_v2_rejects_numbers_that_could_not_have_been_the_stored_blackboard_float32(key):
    events, _, fact = prefix()
    receipt = fact['shield_layers'][0]
    if key == 'before':
        receipt.update(before=50.0000001, assignment_input=50.0000001,
                       after=f32(50.0000001-40))
    else:
        receipt['after'] = 10.0000001
    with pytest.raises(ValueError, match='shield layer v2'):
        resolve(events)


@pytest.mark.parametrize('receipt', [
    dict(assignment(before=.00390625, absorbed=.00390625),
         assignment_input=-.00390625, after=f32(-40.00390625)),
    dict(assignment(before=1, absorbed=1, debit='absorbed'), after=-.00390625),
    dict(assignment(before=.00390625, absorbed=.00390625),
         assignment_input=.001953125, after=f32(.001953125-40)),
])
def test_tolerance_cannot_reverse_the_actual_input_budget_or_absorbed_output_sign(receipt):
    events, _, fact = prefix()
    fact['shield_layers'] = [receipt]
    with pytest.raises(ValueError, match='shield layer v2'):
        resolve(events)


@pytest.mark.parametrize(('key', 'value'), [
    ('version', True), ('version', 2.0), ('version', 3), ('source_mode', 'cached'),
    ('source_mode', None), ('source_mode', True), ('debit_mode', 'counter_delta'),
    ('debit_mode', None), ('debit_mode', 1), ('assignment_input', False),
    ('assignment_input', float('nan')), ('assignment_input', float('inf')),
    ('assignment_input', 49.98), ('before', 0), ('before', -1), ('before', True),
    ('after', False), ('after', float('nan')), ('after', float('inf')), ('after', 40),
    ('after', 10.02), ('absorbed', 0), ('absorbed', -1), ('absorbed', False),
    ('absorbed', 51), ('absorbed', 41), ('incoming', False), ('incoming', 9), ('extra', 0),
])
def test_v2_invalid_values_fail_closed_in_the_full_batch_preflight(key, value):
    events, _, fact = prefix()
    fact['shield_layers'][0][key] = value
    frozen = deepcopy(events)
    with pytest.raises(ValueError, match='atomic HP:'):
        resolve(events)
    assert events == frozen


@pytest.mark.parametrize('key', ['source_mode', 'debit_mode', 'assignment_input'])
def test_v2_requires_all_new_fields_and_v1_cannot_borrow_the_new_arithmetic(key):
    events, _, fact = prefix()
    receipt = fact['shield_layers'][0]
    del receipt[key]
    with pytest.raises(ValueError, match='shield layer'):
        resolve(events)
    receipt[key] = assignment()[key]
    receipt['version'] = 1
    with pytest.raises(ValueError, match='shield layer'):
        resolve(events)


def test_v1_signed_output_and_incoming_debit_remain_invalid_and_empty_layers_remain_unknown():
    events, _, fact = component_prefix()
    fact['shield_layers'][0].update(before=5, absorbed=5, after=-35)
    with pytest.raises(ValueError, match='shield layer'):
        resolve(events)
    fact['shield_layers'][0] = layer()
    fact['shield_layers'][0]['after'] = 60  # incoming 40, actual absorbed 10
    with pytest.raises(ValueError, match='shield layer'):
        resolve(events)
    fact['nominal']['method'] = 'formula_matched_return'
    fact['shield_layers'] = []
    assert resolve(events)[1][1].shield is None


@pytest.mark.parametrize('source', ['dynamic', 'fixed'])
@pytest.mark.parametrize('connected', [False, True])
def test_only_the_current_dynamic_source_requires_previous_output_continuity(source, connected):
    events, _, inner, outer = split_prefix()
    inner['shield_layers'] = [assignment(before=50, source='fixed')]
    outer['shield_layers'] = [assignment(before=10 if connected else 50, absorbed=5,
                                         source=source, entry=3, exit=4)]
    if source == 'dynamic' and not connected:
        with pytest.raises(ValueError, match='disconnected shield layer'):
            resolve(events)
    else:
        hp, components = resolve(events)
        assert hp == {1: 5, 2: 25}
        assert components[1].shield == 10 and components[2].shield == 5


def test_fixed_read_can_restart_after_negative_output_but_a_dynamic_read_cannot():
    events, _, inner, outer = split_prefix()
    inner['shield_layers'] = [assignment(before=5, absorbed=5, source='dynamic')]
    outer['shield_layers'] = [assignment(before=5, absorbed=5, source='fixed', entry=3, exit=4)]
    assert inner['shield_layers'][0]['after'] == -35
    assert resolve(events)[1][2].shield == 5
    outer['shield_layers'][0]['source_mode'] = 'dynamic'
    with pytest.raises(ValueError, match='disconnected shield layer'):
        resolve(events)


@pytest.mark.parametrize('previous_version', [1, 2])
@pytest.mark.parametrize('change', ['cross_zero', 'one_ulp'])
@pytest.mark.parametrize('source', ['dynamic', 'fixed'])
def test_current_v2_dynamic_requires_exact_stored_output_while_fixed_can_read_a_new_value(
        previous_version, change, source):
    events, _, inner, outer = split_prefix()
    for fact in (inner, outer):
        fact.update(nominal=None, mitigation=None)
    if change == 'cross_zero':
        previous = (layer(before=.001953125, absorbed=.001953125) if previous_version == 1 else
                    assignment(before=.00390625, absorbed=.001953125,
                               incoming=.0078125, source='dynamic'))
        current = assignment(before=.00390625, absorbed=.001953125, incoming=.005859375,
                             source=source, debit='absorbed', entry=3, exit=4)
        assert previous['after'] <= 0 < current['before']
    else:
        previous = (layer(before=2, absorbed=1) if previous_version == 1 else
                    assignment(before=2, absorbed=1, debit='absorbed'))
        next_ulp = unpack('<f', pack('<I', unpack('<I', pack('<f', 1))[0] + 1))[0]
        current = assignment(before=next_ulp, absorbed=.25, source=source,
                             debit='absorbed', entry=3, exit=4)
        assert previous['after'] == 1 < current['before']
    assert abs(previous['after'] - current['before']) < .01
    inner['shield_layers'], outer['shield_layers'] = [previous], [current]
    if source == 'dynamic':
        with pytest.raises(ValueError, match='disconnected shield layer'):
            resolve(events)
    else:
        hp, components = resolve(events)
        assert hp == {1: 5, 2: 25}
        assert components[2].shield == current['absorbed']


@pytest.mark.parametrize('previous_version', [1, 2])
def test_current_v1_retains_its_original_small_continuity_tolerance(previous_version):
    events, _, inner, outer = split_prefix()
    inner['shield_layers'] = [(layer(before=2, absorbed=1) if previous_version == 1 else
                              assignment(before=2, absorbed=1, debit='absorbed'))]
    next_ulp = unpack('<f', pack('<I', unpack('<I', pack('<f', 1))[0] + 1))[0]
    outer['shield_layers'] = [layer(before=next_ulp, absorbed=.25, entry=3, exit=4)]
    assert resolve(events)[1][2].shield == .25


@pytest.mark.parametrize('change', ['overlap', 'duplicate', 'uid', 'key'])
def test_fixed_reads_never_relax_layer_identity_or_nonoverlap(change):
    events, _, inner, outer = split_prefix()
    left, right = inner['shield_layers'][0], outer['shield_layers'][0]
    if change == 'overlap':
        right['entry_order'] = 1
    elif change == 'duplicate':
        outer['shield_layers'] = [deepcopy(left)]
    elif change == 'uid':
        right['buff_uid'] += 1
    else:
        right['buff_key'] = 'another_shield'
    with pytest.raises(ValueError, match='shield layer'):
        resolve(events)


def test_fixed_reads_cannot_reuse_one_blackboard_identity_for_a_different_target_uid():
    events, body, _, _ = split_prefix()
    events[1].update(target_instance='0x20000', target_uid='502')
    body['frames'][0]['target_uid'] = '502'
    body['frames'][1]['target_index'] = 1
    body['targets'] = [_target('0x20000', '502', True, 100, 75, 25),
                       _target('0x10000', '501', True, 100, 95, 5)]
    with pytest.raises(ValueError, match='shield layer identity changed'):
        resolve(events)


def test_mixed_versions_keep_v1_dynamic_continuity_and_fixed_v2_can_read_fresh_input():
    events, _, inner, outer = split_prefix()
    inner['shield_layers'] = [assignment(before=50)]  # after 10
    outer['shield_layers'] = [layer(before=50, entry=3, exit=4)]
    with pytest.raises(ValueError, match='disconnected shield layer'):
        resolve(events)
    outer['shield_layers'] = [layer(before=10, absorbed=5, entry=3, exit=4)]
    assert resolve(events)[1][2].shield == 5
    inner['shield_layers'] = [layer()]
    outer['shield_layers'] = [assignment(before=50, entry=3, exit=4)]
    assert resolve(events)[1][2].shield == 10


def test_nominal_uses_earliest_incoming_and_shield_sums_only_actual_absorbed():
    events, _, fact = prefix(before=5, absorbed=5)
    later = assignment(before=5, absorbed=5, incoming=30, entry=3, exit=4)
    fact['shield_layers'].insert(0, later)  # list order has no nominal authority
    hp, components = resolve(events)
    assert hp == {1: 30} and components[1].nominal == 40 and components[1].shield == 10
    later['incoming'] = 20
    later['after'] = -15
    assert resolve(events)[1][1].nominal == 40
    fact['nominal']['amount'] = fact['mitigation']['after'] = 30
    with pytest.raises(ValueError, match='first owned shield receipt'):
        resolve(events)


@pytest.mark.parametrize(('before', 'absorbed'), [(50, 10), (5, 5)])
def test_v2_reaches_statistics_and_ack_without_promoting_complete_or_native_counter(before, absorbed):
    events, _, _ = prefix(before=before, absorbed=absorbed)
    _, observer, capture, records = ordinary(report(events), 'native_pc')
    frozen = deepcopy(records)
    result = capture.sample()
    lane = result['rows']['char_test']['settled_damage']
    assert lane['known_hp_damage'] == 30 and lane['known_shield_damage'] == absorbed
    assert lane['effective_damage'] == 30 + absorbed and lane['observed_damage'] == 40
    assert lane['complete'] is False and result['rows']['char_test']['damage'] == 2000
    assert observer.acknowledged == events[-1]['sequence']
    assert records == frozen
    observer.records = deepcopy(records)
    assert capture.sample() == result


@pytest.mark.parametrize('original_complete', [False, True])
def test_negative_v2_output_does_not_itself_certify_complete_shield_or_lethal_excess(original_complete):
    events, _, fact = component_prefix(finished=True)
    fact['nominal']['amount'] = fact['mitigation']['after'] = 50
    fact['shield_layers'] = [assignment(before=5, absorbed=5, incoming=50)]
    hit = events[1]
    hit.update(amount=30, settlement_complete=original_complete,
               shield_absorbed=5 if original_complete else None)
    _, components = resolve(events)
    component = components[2]
    assert component.shield == 5 and component.shield_total_known is original_complete
    stats = statistics(capability=4)
    record(stats, component, hp=30, shield=hit['shield_absorbed'], complete=original_complete)
    lane = stats._settlement_row('char_a')
    assert lane['observed_overkill_damage'] == (15 if original_complete else None)
    assert lane['overkill_coverage_complete'] is original_complete


def test_invalid_late_v2_receipt_cannot_partially_reduce_hp_shield_or_advance_ack():
    events, _, _, outer = split_prefix()
    # The earlier child is independently valid. A malformed later component
    # must still reject this complete publication before either hit is applied.
    outer['shield_layers'][0]['after'] += 1
    _, observer, capture, records = ordinary(report(events), 'native_pc')
    frozen = deepcopy(records)
    with pytest.raises(StreamGap, match='atomic HP'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == observer.acknowledged == 0
    assert observer.ack_calls == [0] and records == frozen
