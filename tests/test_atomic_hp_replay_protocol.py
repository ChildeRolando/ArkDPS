"""Replay identity stays raw; new HP cannot mint other evidence."""
from copy import deepcopy
import pytest
from atomic_hp import atomic_hp_resolutions
from event_probe import event_processing_payload
from test_atomic_hp_protocol import prefix, resolve


def replay_with_replaced_literal(record):
    changed = deepcopy(record)
    if changed['kind'] == 'atomic_hp_commit':
        changed['amount'] = False
    else:
        changed['proof']['atomic_hp_pending']['version'] = True
    return changed


def test_accepted_raw_partial_replays_use_existing_receipts_without_resolving_money_again():
    events=prefix();receipts={e['sequence']:deepcopy(e) for e in events}
    assert atomic_hp_resolutions([events[0]],8,1,accepted_sequence=3,receipts=receipts)=={}
    assert atomic_hp_resolutions([events[-1]],8,1,accepted_sequence=3,receipts=receipts)=={}
    changed=deepcopy(events[0]);changed['amount']=99
    with pytest.raises(ValueError,match='replay changed'):
        atomic_hp_resolutions([changed],8,1,accepted_sequence=3,receipts=receipts)
    fresh=deepcopy(events[-1]);fresh['sequence']=4
    with pytest.raises(ValueError,match='no pending'):
        atomic_hp_resolutions([fresh],8,1,accepted_sequence=3,receipts=receipts)


@pytest.mark.parametrize('index', [0, 2])
def test_duplicate_replay_preserves_literal_types(index):
    events = prefix()
    record = events[index]
    changed = replay_with_replaced_literal(record)
    assert changed == record  # Python equality conflates zero/one with booleans.
    with pytest.raises(ValueError, match='conflicting replay'):
        resolve([*events[:index + 1], changed, *events[index + 1:]])
    receipts = {event['sequence']: deepcopy(event) for event in events}
    with pytest.raises(ValueError, match='accepted raw replay changed'):
        atomic_hp_resolutions([changed], 8, 1, accepted_sequence=3, receipts=receipts)


@pytest.mark.parametrize('field,value', [('source','char_forged'),('amount',1),('hp_before',0),
                                        ('atomic_hp',{}),('proof',{'method':'fake'})])
def test_invalid_control_envelope_is_rejected_during_preflight(field,value):
    events=prefix();events[-1][field]=value
    with pytest.raises(ValueError):resolve(events)


def test_existing_complete_components_remain_complete_only_when_hp_agrees():
    events=prefix();resolved=resolve(events)
    for e in events[:2]:
        e.update(amount=resolved[e['sequence']],settlement_complete=True,shield_absorbed=0,
                 nominal_amount=resolved[e['sequence']],killed=False)
        value=event_processing_payload(e,atomic_hp=resolved)
        assert value['settlement_complete'] is True and value['killed'] is False
    events[0].update(amount=6,hp_before=10,hp_after=4,real_delta=-6,killed=False)
    value=event_processing_payload(events[0],atomic_hp=resolved)
    assert value['amount']==7 and value['settlement_complete'] is False
    assert 'hp_before' not in value and 'real_delta' not in value and 'killed' not in value


def test_legacy_iterables_keep_their_original_single_owner():
    events=iter([{'sequence':1,'kind':'damage'}])
    assert atomic_hp_resolutions(events,7)=={}
    assert next(events)=={'sequence':1,'kind':'damage'}
