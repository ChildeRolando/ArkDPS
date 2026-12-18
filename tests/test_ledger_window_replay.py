"""The same C8 owner proof must survive projection to the resource journal."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_resources import replay_resources, resource_journal
from test_ledger_elemental import wrapped
from test_ledger_resource_windows import windows
from test_ledger_target_windows import cases as target_windows


@pytest.fixture(scope='module')
def examples(windows, wrapped, target_windows):
    return {
        'hit': target_windows['multiple'],
        'heal': target_windows['heal'],
        'rebase': target_windows['rebase'],
        'observation': wrapped['alive']['events'],
        **{name: windows[name]['events'] for name in (
            'repeated', 'cross', 'last', 'stationary', 'before', 'held', 'unknown',
            'remote', 'charge', 'mixed', 'other_only', 'split',
        )},
    }


def receipt(stream):
    return next(row['proof']['atomic_hp_commit'] for row in stream if row['kind'] == 'atomic_hp_commit')


def test_replay_needs_only_the_resource_projection(examples):
    for name, events in examples.items():
        atomic_settlement_resolutions(events, 8, 8)
        body = receipt(events)
        projection = resource_journal(body)
        assert all(not {'hp_loss', 'source', 'damage_type', 'source_character_uid'} & node.keys()
                   for node in projection['frames'])
        assert replay_resources(projection) == replay_resources(body), name


def test_archive_order_cannot_move_independently_timed_windows(examples):
    stream = deepcopy(examples['hit'])
    original = receipt(stream)
    hp, components = atomic_settlement_resolutions(stream, 8, 8)
    trace = replay_resources(resource_journal(original))
    original['intervals'].reverse()
    assert atomic_settlement_resolutions(stream, 8, 8) == (hp, components)
    assert replay_resources(resource_journal(original)) == trace


def test_source_classification_and_external_identity_stay_in_the_full_preflight(examples):
    for key in ('damage_type', 'target_cid'):
        stream = deepcopy(examples['observation'])
        body = receipt(stream)
        expected = replay_resources(resource_journal(body))
        if key == 'damage_type':
            body['frames'][1][key] = 57
        else:
            body['intervals'][0][key] = 'enemy_other'
        # A single CID in the projection has no external observation to
        # compare to. This grants no authority to reduce or acknowledge.
        assert replay_resources(resource_journal(body)) == expected
        with pytest.raises(ValueError, match='atomic HP'):
            atomic_settlement_resolutions(stream, 8, 8)


@pytest.mark.parametrize('name', ['hit', 'heal', 'rebase', 'observation', 'repeated', 'cross', 'held'])
def test_a_verified_secondary_target_cannot_lose_its_window(examples, name):
    assert receipt(examples[name])['intervals']
    for position in range(len(receipt(examples[name])['intervals'])):
        stream = deepcopy(examples[name])
        body = receipt(stream)
        del body['intervals'][position]
        reject_both(stream)


def reject_both(events):
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)
    with pytest.raises(ValueError, match='atomic HP'):
        replay_resources(resource_journal(receipt(events)))


@pytest.mark.parametrize('name,fault', [
    ('hit', 'primary'), ('hit', 'nested'), ('hit', 'move_owner'), ('hit', 'target'),
    ('hit', 'credit_without_hit'), ('hit', 'close_as_wrapper'), ('hit', 'extra'),
    ('observation', 'close_on_primary'), ('observation', 'close_on_wrapper'),
    ('observation', 'close_on_missing'), ('observation', 'unknown_field'),
    ('repeated', 'different_target'), ('repeated', 'reverse_at_same_time'),
    ('cross', 'rewind'), ('last', 'no_witness'), ('last', 'wrong_writer'),
    ('stationary', 'boolean_cursor'), ('stationary', 'duplicate'),
])
def test_transfer_arithmetic_does_not_replace_window_proof(examples, name, fault):
    stream = deepcopy(examples[name])
    body = receipt(stream)
    spans, frames = body['intervals'], body['frames']
    first = spans[0]
    if fault == 'primary':
        root = frames[0]
        spans.append(dict(first, frame_id=root['frame_id'], exit_sequence=root['event_sequence'],
                          hp_before=root['hp_endpoints'][0], hp_after=root['hp_endpoints'][1],
                          total_hp_debit=root['hp_loss']))
    elif fault in ('nested', 'move_owner'):
        child = frames[2]
        nested = dict(first, frame_id=child['frame_id'], exit_sequence=child['event_sequence'],
                      hp_before=child['hp_endpoints'][0], hp_after=child['hp_endpoints'][1],
                      total_hp_debit=child['hp_loss'])
        if fault == 'nested':
            spans.insert(1, nested)
        else:
            spans[0] = nested
    elif fault == 'target':
        first['target_cid'] += '_foreign'
    elif fault == 'credit_without_hit':
        frames[2]['event_sequence'] = None
    elif fault == 'close_as_wrapper':
        first.update(version=5, closing_frame_id=frames[2]['frame_id'])
    elif fault == 'extra':
        first['exit_witness'] = None
    elif fault == 'close_on_primary':
        first['closing_frame_id'] = frames[0]['frame_id']
    elif fault == 'close_on_wrapper':
        first['closing_frame_id'] = first['frame_id']
    elif fault == 'close_on_missing':
        del first['closing_frame_id']
    elif fault == 'unknown_field':
        first['authorized'] = True
    elif fault == 'different_target':
        first['target_cid'] = first['exit_witness']['target_cid'] = 'enemy_foreign'
    elif fault == 'reverse_at_same_time':
        spans[:2] = reversed(spans[:2])
    elif fault == 'rewind':
        first['exit_sequence'] = 1
    elif fault == 'no_witness':
        del first['exit_witness']
    elif fault == 'wrong_writer':
        first['exit_witness']['last_write'] = 0
    elif fault == 'boolean_cursor':
        first['entry_sequence'] = False
    elif fault == 'duplicate':
        spans.append(first.copy())
    else:
        raise AssertionError(fault)
    reject_both(stream)
