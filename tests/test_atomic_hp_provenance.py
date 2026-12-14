"""HP evidence comes from batch preflight, never from equal amounts or raw flags."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_hp_provenance, atomic_hp_resolutions
from test_atomic_hp_interval_protocol import _prefix


def test_equal_and_changed_amounts_keep_the_same_canonical_source():
    records, _, _ = _prefix()
    records[-2]['amount'] = 5
    raw = deepcopy(records)
    resolved = atomic_hp_resolutions(records, 8, 2)
    assert atomic_hp_provenance(records[0], resolved) is False
    assert atomic_hp_provenance(records[2], resolved) is True
    assert atomic_hp_provenance(records[-2], resolved) is True
    assert atomic_hp_provenance(records[-1], resolved) is None
    assert records == raw


def test_an_untrusted_raw_flag_cannot_replace_a_missing_or_fallback_receipt():
    records, _, _ = _prefix()
    records[0]['hp_evidence'] = True
    resolved = atomic_hp_resolutions(records, 8, 2)
    assert atomic_hp_provenance(records[0], resolved) is False
    with pytest.raises(ValueError, match='preflighted HP provenance'):
        atomic_hp_provenance(records[0], {})
    event = dict(records[0], proof={})
    assert atomic_hp_provenance(event, resolved) is None


@pytest.mark.parametrize('value', [True, False, -1, float('nan'), float('inf'), '5'])
def test_provenance_rejects_non_numeric_or_invalid_preflight_values(value):
    records, _, _ = _prefix()
    with pytest.raises(ValueError, match='invalid resolved HP provenance'):
        atomic_hp_provenance(records[0], {1: value})


def test_verified_zero_hp_is_not_a_legacy_fallback():
    records, _, _ = _prefix()
    assert atomic_hp_provenance(records[0], {1: 0}) is True
    assert atomic_hp_provenance(records[0], {1: None}) is False
