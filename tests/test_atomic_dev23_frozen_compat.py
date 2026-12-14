"""Missing live component facts stay missing after producer fixes."""
from copy import deepcopy
import json
from pathlib import Path

from atomic_hp import atomic_settlement_resolutions
from event_probe import event_processing_payload


def test_tw8_zero_return_does_not_retroactively_certify_shield_or_nominal():
    fixture = Path(__file__).parent / 'fixtures/atomic/dev23-tw8-zero-return.json'
    events = json.loads(fixture.read_text(encoding='utf-8'))['events']
    raw = deepcopy(events)
    hit, receipt = events
    body = receipt['proof']['atomic_hp_commit']
    assert hit['target'] == 'enemy_1091_mdhmmr'
    assert hit['proof']['native_modifier_observation']['amount'] == 0
    assert hit['settlement_complete'] is False
    assert body['components'] == []
    hp, components = atomic_settlement_resolutions(events, 8, 4, baseline_sequence=1776)
    assert hp == {1777: 0}
    assert components == {}
    payload = event_processing_payload(hit, atomic_hp=hp)
    assert payload['amount'] == 0
    assert payload['settlement_complete'] is False
    assert payload.get('shield_absorbed') is None
    assert payload.get('nominal_amount') is None
    assert events == raw
