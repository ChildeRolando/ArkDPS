"""Atomic settlement ledger: attribution and real HP flow are booked apart.

Each frame is credited only the genuine native delta on its own target, and a
root transaction is certified conserved when the observed target endpoints
equal the accounted debits/heals/rebases. Death order, tree depth and
interleaving never change the result.
"""
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producer():
    result = subprocess.run(['node', 'tests/event_probe_atomic_ledger_fixture.js'], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf8', timeout=60, check=True)
    return json.loads(result.stdout)


def events(report):
    skip = ('name', 'observed', 'resid_read')
    return [value for key, value in report.items() if key not in skip and isinstance(value, dict) and 'cert' in value]


def test_children_before_parent_keeps_each_true_child_and_zero_parent(producer):
    report = producer['children_before_parent']
    events_ = events(report)
    # Each verified child credits its own 1 HP; the exhausted target gives the
    # physical parent a legitimate zero, never an "unverified hit".
    assert [(e['amount'], e['complete']) for e in events_] == [(1, True), (1, True), (0, False)]
    certs = [e['cert'] for e in events_]
    assert all(c['hp_verified'] is True for c in certs)
    assert [c['effective_hp_loss'] for c in certs] == [1, 1, 0]
    assert certs[0]['parent_frame_id'] != 0 and certs[2]['parent_frame_id'] == 0


def test_interleaved_parent_kill_credits_each_observed_debit(producer):
    report = producer['interleaved_parent_kill']
    certs = [e['cert'] for e in events(report)]
    assert [c['effective_hp_loss'] for c in certs] == [600, 172]
    assert all(c['hp_verified'] is True for c in certs)
    # The root frame carries the parent's cumulative 172 debit; the child
    # carries the terminal 600. Neither is inferred from the other.
    root = next(c for c in certs if c['parent_frame_id'] == 0)
    assert root['effective_hp_loss'] == 172


def test_three_level_tree_keeps_each_depths_own_debit(producer):
    report = producer['three_level_tree']
    certs = [e['cert'] for e in events(report)]
    # leaf (depth 2) 3, middle (depth 1) 4, parent (depth 0) 10
    assert sorted(c['effective_hp_loss'] for c in certs) == [3, 4, 10]
    assert all(c['hp_verified'] is True for c in certs)
    assert len({c['parent_frame_id'] for c in certs}) >= 2


def test_maxhp_rebase_does_not_pollute_the_damage_frame(producer):
    report = producer['max_hp_rebase']
    certs = [e['cert'] for e in events(report)]
    assert len(certs) == 1 and certs[0]['hp_verified'] is True
    # Rebase dropped HP 100 -> 50, then a real 30 debit took it to 20.
    assert certs[0]['effective_hp_loss'] == 30
    ledger = certs[0]['ledger']
    assert ledger['total_maxhp_rebase'] == -50
    assert ledger['observed_hp_drop'] == 80 and ledger['accounted_hp_drop'] == 80


def test_cross_target_billing_stays_on_the_hit_target(producer):
    report = producer['cross_target_splash']
    certs = [e['cert'] for e in events(report)]
    assert len(certs) == 1 and certs[0]['hp_verified'] is True
    assert certs[0]['effective_hp_loss'] == 30


def test_every_reported_certificate_is_conserved(producer):
    for name, report in producer.items():
        if name == 'interleaved_read':
            continue
        for cert in (e['cert'] for e in events(report)):
            ledger = cert['ledger']
            assert ledger is not None, name
            assert abs(ledger['observed_hp_drop'] - ledger['accounted_hp_drop']) <= 0.05, name
            assert ledger['overflowed'] is False, name
            assert cert['hp_verified'] is True, name
            assert cert['frame_attribution_verified'] is True, name


def test_acked_child_gets_final_diagnostic_without_mutating_legacy_hit(producer):
    report = producer['interleaved_read']
    assert report['released'] and report['open'] == 0
    assert report['first_pending'] and report['child_unchanged'] and report['next_has_no_attached_cert']
    notes = report['notes']
    assert len(notes) == 2
    assert all(note['frame_attribution_verified'] is True for note in notes)
    child = next(note for note in notes if note['event_sequence'] == report['child_sequence'])
    assert child['hp_verified'] is True and child['shield_verified'] is False
    assert child['effective_hp_loss'] == 3


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_ack_cannot_rebind_a_child_to_an_identical_retagged_copy(producer, platform):
    report = producer['interleaved_copy'][platform]
    assert report['released'] and report['open'] == 0
    assert report['child_unchanged'] and report['first_pending']
    parent, = report['notes']
    assert parent['event_sequence'] != report['child_sequence']
    assert parent['frame_attribution_verified'] is False
    assert parent['ledger']['frame_attribution_issue'] == 'event_binding_incomplete'
    assert parent['ledger']['unbound_hp_debit'] == 3


def test_sequential_frames_each_open_a_fresh_conserved_transaction(producer):
    """A closed transaction must never be reused by the next root frame."""
    frames = producer['sequential_frames']['frames']
    assert [item['seq'] for item in frames] == [1, 2, 3, 4]
    assert all(item['verified'] is True for item in frames)


def test_skipped_child_leave_does_not_strand_the_round(producer):
    """A leaked onLeave closes conservatively; a later frame resumes verified."""
    assert producer['skipped_child_leave']['resumed_verified'] is True


def test_unhooked_write_is_not_certified_conserved(producer):
    """A direct HP store past the setter hook must fail the independent audit.

    Every hook-derived endpoint moves with the ghost write, so only the
    independent owned closing HP can catch it; the frame must not be verified.
    """
    assert producer['unhooked_write']['unhooked_verified'] is False


def test_finalize_published_settlement_still_binds_a_certificate(producer):
    """A settlement first published after the root closed keeps its evidence."""
    report = producer['finalize_published']
    assert report['has_cert'] is True
    assert report['unpublished'] == 0


def test_unobserved_write_after_last_setter_yields_hp_residual(producer):
    report = producer['unhooked_trailing']
    assert report['unhooked_verified'] is False
    assert report['ledger']['hp_issue'] == 'hp_residual'
    assert report['ledger']['observed_hp_drop'] == 55
    assert report['ledger']['accounted_hp_drop'] == 5


def test_owned_leave_and_native_publication_keep_shadow_facts_off_the_event(producer):
    report = producer['unhooked_owned']
    assert report['owned'] == {'complete': [True] * 4, 'late_live_reads': 0}
    assert report['publication'] == {'stable': True, 'ack_clean': True}
    assert report['canonical'] is True
    assert report['unhooked_verified'] is False
    assert report['ledger']['observed_hp_drop'] == 55
    assert report['ledger']['accounted_hp_drop'] == 5
