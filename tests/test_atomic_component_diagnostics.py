"""Per-frame failure localization stays bounded and cannot become a receipt."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from atomic_hp import atomic_settlement_resolutions
from desktop_bridge import _shadow_diagnostics
from event_probe import event_processing_payload
from test_atomic_ledger_package import _shadow


def diagnostic():
    return dict(version=1, identity_verified=True, amount=0, cancel=4,
                shield_layers=1, shield_issue=None, shield_pending=0, details_status='eligible')


def test_projection_retains_only_bounded_detached_scalars_without_promoting_shield():
    note = _shadow()
    note['component_capture'] = dict(diagnostic(), pointer='0xbad', nominal=9999)
    before = deepcopy(note)
    row, = _shadow_diagnostics({'hp_context': [note]}, limit=1)
    assert row['component_capture'] == diagnostic()
    assert row['shield_verified'] is False and note == before
    assert 'component_capture' not in _shadow_diagnostics({'hp_context': [_shadow()]}, limit=1)[0]


@pytest.mark.parametrize('key,value', [
    ('version', True), ('version', 2), ('identity_verified', 1),
    ('amount', float('nan')), ('amount', float('inf')), ('amount', True),
    ('cancel', 2**31), ('cancel', True), ('shield_layers', 8193),
    ('shield_layers', True), ('shield_pending', -1),
    ('shield_issue', '0xbad'), ('shield_issue', ['shield_copy_unverified']),
    ('details_status', '0xbad'),
])
def test_invalid_optional_diagnostic_does_not_hide_the_original_shadow(key, value):
    note = _shadow()
    note['component_capture'] = diagnostic()
    note['component_capture'][key] = value
    row, = _shadow_diagnostics({'hp_context': [note]}, limit=1)
    assert 'component_capture' not in row
    assert row['event_sequence'] == 3 and row['shield_verified'] is False


def test_claimed_ready_diagnostic_cannot_replace_a_missing_canonical_component():
    raw = json.loads((Path(__file__).parent/'fixtures/atomic/dev24-tw8-components.json').read_text(encoding='utf-8'))
    case = next(item for item in raw['cases'] if item['hit_sequence'] == 3215)
    events = case['events']
    before = deepcopy(events)
    hp, components = atomic_settlement_resolutions(events, 8, 4,
                                                    baseline_sequence=case['baseline_sequence'])
    hit = next(event for event in events if event['sequence'] == 3215)
    note = _shadow()
    note['component_capture'] = diagnostic()
    assert _shadow_diagnostics({'hp_context': [note]}, limit=1)[0]['component_capture']['identity_verified']
    assert hp == {3215: 0} and components == {}
    payload = event_processing_payload(dict(hit, component_capture=diagnostic()), atomic_hp=hp)
    assert payload.get('nominal_amount') is None
    assert payload['shield_absorbed'] == 210.77203369140625
    assert events == before
