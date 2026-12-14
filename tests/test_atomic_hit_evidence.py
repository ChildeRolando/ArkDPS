"""C7 controlled counterfactuals. The recorded C5 events carry no new proof."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from atomic_hp import atomic_settlement_resolutions


def sample(name):
    return json.loads((Path(__file__).parent / 'fixtures' / ('tw8_' + name + '.json')).read_bytes())


def resolve(events, version=7):
    return atomic_settlement_resolutions(events, 8, version, baseline_sequence=events[0]['sequence'] - 1)


def receipt(events):
    return events[-1]['proof']['atomic_hp_commit']


def zero_example():
    events = sample('dev35_cross_target')
    body = receipt(events)
    body['version'] = 7
    for fact in body['components'][1:3]:
        fact['terminal'] = dict(state='alive', finish_sequence=None)
        body['intervals'].append(dict(version=3, hp_before=35178.665854618885, hp_after=35178.665854618885,
                                      hp_debit=0, zero_child_frame_ids=[], finish_sequence=None,
                                      **{k: fact[k] for k in ('entry_sequence', 'exit_sequence',
                                                             'frame_id', 'target_cid')}))
    return events


def adjusted_example():
    events = sample('dev48_rebase')
    body = receipt(events)
    body['version'] = 7
    body['components'][0]['terminal'] = dict(state='alive', finish_sequence=None, rebase_sequence=959, rebase_count=1,
                                            hp_before=10000, hp_after=7499.049167540623)
    return events


@pytest.mark.parametrize('sample_name', ['dev35_cross_target', 'dev48_rebase'])
def test_capability_alone_never_improves_coverage(sample_name):
    events = sample(sample_name)
    old = resolve(events, 5)
    receipt(events)['version'] = 7
    assert resolve(events) == old


@pytest.mark.parametrize('builder', [zero_example, adjusted_example])
@pytest.mark.parametrize('version', [4, 5, 6])
def test_new_receipts_do_not_fit_old_wire(builder, version):
    events = builder()
    receipt(events)['version'] = version
    with pytest.raises(ValueError):
        resolve(events, version)


def test_zero_debit_is_local_to_two_disjoint_same_target_frames():
    events = zero_example()
    before = deepcopy(events)
    hp, parts = resolve(events)
    assert before == events
    for shield, other in [(2941, 2943), (2942, 2944)]:
        assert hp[shield] == 0 and parts[shield].terminal == 'alive'
        assert parts[shield].shield == hp[other] > 0 and parts[other].shield == 0
        assert parts[shield].shield_total_known and parts[other].shield_total_known
    assert not parts[2945].shield_total_known


@pytest.mark.parametrize('field,value', [
    ('entry_sequence', 2939), ('exit_sequence', 2942), ('target_cid', 'wrong'), ('hp_before', 0),
    ('hp_debit', False), ('hp_debit', .01), ('hp_after', 0), ('hp_after', 35178.66585461889),
    ('zero_child_frame_ids', [1762]), ('finish_sequence', 2940), ('version', 2), ('frame_id', 1757)
])
def test_zero_debit_rejects_nonlocal_or_changed_interval(field, value):
    events = zero_example()
    receipt(events)['intervals'][2][field] = value
    with pytest.raises(ValueError):
        resolve(events)


@pytest.mark.parametrize('field,value', [
    ('amount', False), ('amount', .01), ('settlement_complete', False),
    ('shield_absorbed', None), ('shield_absorbed', 0), ('target_uid', '441'),
    ('hp_before', 35179), ('hp_after', 35177),
])
def test_zero_debit_cannot_override_missing_or_conflicting_hit(field, value):
    events = zero_example()
    events[1][field] = value
    with pytest.raises(ValueError):
        resolve(events)


@pytest.mark.parametrize('field,value', [
    ('hp_before', 17), ('hp_after', 0), ('total_hp_debit', .01), ('total_hp_heal', .01),
    ('total_maxhp_rebase', -.01), ('unbound_hp_debit', .01)
])
def test_zero_debit_cannot_erase_a_different_target_history(field, value):
    events = zero_example()
    receipt(events)['targets'][1][field] = value
    with pytest.raises(ValueError):
        resolve(events)


def test_rebase_terminal_closes_only_the_last_hp_write():
    events = adjusted_example()
    original = deepcopy(events)
    hp, parts = resolve(events)
    assert events == original and hp == {960: 2500.950832459377}
    assert parts[960].terminal == 'alive' and parts[960].shield == 927.962646484375
    assert parts[960].nominal == 3428.913478943752
    assert not parts[960].shield_total_known


@pytest.mark.parametrize('field,value', [
    ('sequence', 958), ('amount', False), ('kind', 'enemy_enter'), ('target_instance', '307'),
    ('target_uid', '307'), ('target', 'wrong'), ('source', 'someone'), ('frame', 3071),
    ('game_time', 102), ('hp_after', 9999), ('hp_before', 14999), ('enemy_max_hp', 9999),
    ('proof', {'method': 'Entity.set_hp'}), ('proof', None),
])
def test_rebase_requires_the_matching_raw_observation(field, value):
    events = adjusted_example()
    events[0][field] = value
    with pytest.raises(ValueError):
        resolve(events)


@pytest.mark.parametrize('field,value', [
    ('hp_before', 15000), ('hp_after', 7499.049167540624), ('hp_after', False),
    ('state', 'finished'), ('finish_sequence', 959), ('rebase_sequence', 958),
    ('rebase_count', True), ('rebase_count', 2), ('rebase_count', 0), ('rebase_sequence', 959.), ('surprise', True),
])
def test_rebase_requires_own_exact_closing(field, value):
    events = adjusted_example()
    receipt(events)['components'][0]['terminal'][field] = value
    with pytest.raises(ValueError):
        resolve(events)


def test_rebase_cannot_bridge_missing_or_extra_target_activity():
    events = adjusted_example()
    with pytest.raises(ValueError):
        resolve(events[1:])
    events.insert(0, dict(events[0], sequence=958))
    receipt(events)['components'][0]['entry_sequence'] = 957
    with pytest.raises(ValueError):
        resolve(events)


@pytest.mark.parametrize('field,value', [('hp_loss', .000001), ('target_uid', None), ('target_uid', '441')])
def test_unchanged_requires_zero_even_in_an_unbound_sibling(field, value):
    events = zero_example()
    body = receipt(events)
    sibling = dict(body['frames'][1], frame_id=1764, event_sequence=None)
    body['frames'].append(sibling)
    assert resolve(events)[0][2941] == 0
    sibling[field] = value
    with pytest.raises(ValueError):
        resolve(events)
