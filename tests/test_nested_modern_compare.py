"""Cursor offsets are transport coordinates; HP topology and ancestry are not."""
from copy import deepcopy

import pytest

from acceptance.compare_pc_live_probes import semantic_event
from test_compare_pc_live_probes import chain_event, event


def modern(offset=0, version=2):
    value = chain_event(offset)
    chain = value['proof']['nested_elemental_chain']
    chain['version'] = version
    for node in chain['children']:
        node['burst_sequence'] = None
    if version == 3:
        chain['children'][0]['settlement_sequence'] = offset + 3
        chain['children'][1]['settlement_sequence'] = offset + 1
        chain['children'][0]['parent_settlement_sequence'] = None
        chain['children'][1]['parent_settlement_sequence'] = offset + 3
    return value


@pytest.mark.parametrize('version', [2, 3])
def test_modern_cursor_offsets_keep_exact_hp_topology(version):
    left, right = modern(version=version), modern(100, version)
    original = deepcopy((left, right))
    assert semantic_event(left) == semantic_event(right)
    assert (left, right) == original
    steps = semantic_event(left)['proof']['nested_elemental_chain']['children']
    assert [s['settlement_sequence'] for s in steps] == ([-4, -2] if version == 2 else [-2, -4])
    if version == 3:
        assert [s['parent_settlement_sequence'] for s in steps] == [None, -2]


def test_scalar_child_cursor_reference_is_not_cross_probe_identity():
    left = event(sequence=5)
    left['proof']['nested_settlement'] = dict(child_settlement_sequence=1,
                                             child_hp_before=38, child_hp_after=20)
    right = deepcopy(left)
    right['sequence'] += 100
    right['proof']['nested_settlement']['child_settlement_sequence'] += 100
    assert semantic_event(left) == semantic_event(right)
    assert semantic_event(left)['proof']['nested_settlement']['child_settlement_sequence'] == -4


@pytest.mark.parametrize('version', [2, 3])
@pytest.mark.parametrize('value', [True, None, 0, 5, 9])
def test_modern_refs_must_still_be_real_earlier_records(version, value):
    record = modern(version=version)
    record['proof']['nested_elemental_chain']['children'][0]['settlement_sequence'] = value
    with pytest.raises(ValueError, match='sequence references'):
        semantic_event(record)


@pytest.mark.parametrize('value', [True, 0, 1, 5, 9])
def test_ancestry_ref_must_be_an_actual_later_closing_node(value):
    record = modern(version=3)
    record['proof']['nested_elemental_chain']['children'][1]['parent_settlement_sequence'] = value
    with pytest.raises(ValueError, match='sequence references'):
        semantic_event(record)


@pytest.mark.parametrize('key,value', [('hp_after', 21), ('source', 'char_c'),
                                     ('future_proof_field', 'different')])
def test_normalization_preserves_all_non_transport_evidence(key, value):
    left, right = modern(version=3), modern(100, 3)
    right['proof']['nested_elemental_chain']['children'][1][key] = value
    assert semantic_event(left) != semantic_event(right)


@pytest.mark.parametrize('version', [2, 3])
def test_missing_optional_reference_is_not_filled_from_explicit_null(version):
    left, right = modern(version=version), modern(100, version)
    del right['proof']['nested_elemental_chain']['children'][0]['burst_sequence']
    assert semantic_event(left) != semantic_event(right)
    assert 'burst_sequence' not in semantic_event(right)['proof']['nested_elemental_chain']['children'][0]
