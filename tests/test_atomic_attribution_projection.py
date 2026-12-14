"""The desktop rechecks additive attribution facts, independently of HP math."""
from copy import deepcopy

import pytest

from desktop_bridge import _shadow_diagnostics
from test_atomic_ledger_package import _shadow


def complete_note():
    note = _shadow()
    note['frame_attribution_verified'] = True
    note['ledger'].update(attributed_hp_debit=40, event_bound_hp_debit=40,
                          unattributed_hp_debit=0, unbound_hp_debit=0,
                          frame_attribution_issue=None)
    return note


def projected(note):
    row, = _shadow_diagnostics({'hp_context': [note]}, limit=1)
    return row


def test_older_hp_only_note_cannot_be_upgraded_to_attribution_ready():
    row = projected(_shadow())
    assert row['hp_verified'] is True and row['frame_attribution_verified'] is False
    assert row['ledger']['frame_attribution_issue'] == 'incomplete_diagnostic'


def test_valid_allocation_is_separate_and_pointer_free():
    note = complete_note()
    before = deepcopy(note)
    row = projected(note)
    assert row['hp_verified'] is True and row['frame_attribution_verified'] is True
    assert row['ledger']['frame_attribution_issue'] is None
    assert note == before
    assert 'pointer' not in row['ledger'] and 'target_instance' not in row


@pytest.mark.parametrize('field', ['attributed_hp_debit', 'event_bound_hp_debit',
                                   'unattributed_hp_debit', 'unbound_hp_debit'])
@pytest.mark.parametrize('value', [True, '0', -1, None, float('inf')])
def test_invalid_or_missing_allocation_numbers_never_gain_a_ready_flag(field, value):
    note = complete_note()
    note['ledger'][field] = value
    row = projected(note)
    assert row['hp_verified'] is True and row['frame_attribution_verified'] is False


@pytest.mark.parametrize('kind', ['unattributed', 'unbound'])
def test_tiny_known_missing_debit_cannot_be_forgiven_by_hp_math_tolerance(kind):
    note = complete_note()
    l = note['ledger']
    l['event_bound_hp_debit'] -= .001
    if kind == 'unattributed':
        l['attributed_hp_debit'] -= .001
        l['unattributed_hp_debit'] = .001
    else:
        l['unbound_hp_debit'] = .001
    row = projected(note)
    assert row['hp_verified'] is True and row['frame_attribution_verified'] is False


@pytest.mark.parametrize('field', ['attributed_hp_debit', 'event_bound_hp_debit'])
def test_claimed_ready_flag_cannot_hide_a_large_frame_sum_residual(field):
    note = complete_note()
    note['ledger'][field] += 1
    assert projected(note)['frame_attribution_verified'] is False


def test_attribution_never_overrides_failed_hp_conservation():
    note = complete_note()
    note['ledger']['hp_after'] = 90
    row = projected(note)
    assert row['hp_verified'] is row['frame_attribution_verified'] is False


def test_hp_discontinuity_cause_requires_a_matching_issue_and_known_label():
    note = complete_note()
    ledger = note['ledger']
    ledger['hp_discontinuity_cause'] = 'post_finish_child_exit'
    assert 'hp_discontinuity_cause' not in projected(note)['ledger']
    ledger['hp_issue'] = 'hp_discontinuous'
    assert projected(note)['ledger']['hp_discontinuity_cause'] == 'post_finish_child_exit'
    ledger['hp_discontinuity_cause'] = 'raw source 0x123'
    assert 'hp_discontinuity_cause' not in projected(note)['ledger']


def test_transaction_capacity_cause_requires_a_bounded_known_label_and_overflow():
    note = complete_note()
    ledger = note['ledger']
    ledger['transaction_incomplete_cause'] = 'target_capacity'
    assert 'transaction_incomplete_cause' not in projected(note)['ledger']
    ledger.update(hp_issue='transaction_incomplete', overflowed=True)
    row = projected(note)
    assert row['ledger']['transaction_incomplete_cause'] == 'target_capacity'
    assert row['hp_verified'] is row['frame_attribution_verified'] is False
    ledger['transaction_incomplete_cause'] = 'untrusted details'
    assert 'transaction_incomplete_cause' not in projected(note)['ledger']


def test_zero_child_counts_use_the_v8_frame_bound():
    from atomic_hp import MAX_FRAMES

    note = complete_note()
    counts = dict(terminal_hp_writers=1, post_finish_zero_frames=MAX_FRAMES,
                  post_finish_zero_exit_frames=MAX_FRAMES)
    note['ledger'].update(counts)
    assert projected(note)['ledger']['post_finish_zero_exit_frames'] == MAX_FRAMES
    note['ledger']['post_finish_zero_frames'] += 1
    assert 'post_finish_zero_frames' not in projected(note)['ledger']


def interval_note():
    note = complete_note()
    note.update(frame_id=4, parent_frame_id=2, hp_verified=False)
    note['ledger'].update(hp_after=None, observed_hp_drop=None, hp_issue='closing_hp_unavailable')
    note['target_hp_interval'] = dict(version=1, finish_sequence=2, hp_before=40, hp_after=0, hp_debit=40,
                                     zero_child_frames=1, zero_child_exits=1, issue=None)
    return note


def test_target_interval_projection_keeps_the_verified_local_endpoints_separate():
    note = interval_note()
    note['target_hp_interval']['pointer'] = '0xbad'
    result = projected(note)
    assert result['target_hp_interval'] == interval_note()['target_hp_interval']
    assert result['hp_verified'] is result['frame_attribution_verified'] is False
    assert result['ledger']['hp_after'] is None


@pytest.mark.parametrize('after, finish', [(80, None), (0, 2)])
def test_direct_interval_projection_keeps_its_version_and_independent_endpoints(after, finish):
    note = interval_note()
    interval = note['target_hp_interval']
    interval.update(version=2, finish_sequence=finish, hp_before=40 + after, hp_after=after,
                    zero_child_frames=0, zero_child_exits=0)
    assert projected(note)['target_hp_interval'] == interval
    interval['finish_sequence'] = 2 if finish is None else None
    assert 'target_hp_interval' not in projected(note)


@pytest.mark.parametrize('change', [
    dict(version=True), dict(finish_sequence=3), dict(hp_after=1), dict(hp_debit=41),
    dict(zero_child_exits=0), dict(issue='untrusted'), dict(issue='closing_hp_unavailable'),
])
def test_target_interval_projection_drops_inconsistent_claims(change):
    note = interval_note()
    note['target_hp_interval'].update(change)
    assert 'target_hp_interval' not in projected(note)


@pytest.mark.parametrize('change', [
    dict(parent_frame_id=1), dict(parent_frame_id=4), dict(parent_frame_id=10**40),
    dict(target_uid=None), dict(target_uid='not-an-instance'), dict(target_uid='4294967296'),
])
def test_target_interval_projection_requires_a_valid_parent_and_target_uid(change):
    note = interval_note()
    note.update(change)
    assert 'target_hp_interval' not in projected(note)


@pytest.mark.parametrize('count', [0, 3, True, '1', None])
def test_post_finish_exit_count_stays_within_the_retained_entry_count(count):
    note = complete_note()
    note['ledger'].update(terminal_hp_writers=1, post_finish_zero_frames=2,
                          post_finish_zero_exit_frames=count)
    assert 'post_finish_zero_exit_frames' not in projected(note)['ledger']
    note['ledger']['post_finish_zero_exit_frames'] = 2
    assert projected(note)['ledger']['post_finish_zero_exit_frames'] == 2


@pytest.mark.parametrize('value', [1, 'true', False, None])
def test_attribution_flag_requires_literal_true(value):
    note = complete_note()
    note['frame_attribution_verified'] = value
    assert projected(note)['frame_attribution_verified'] is False
