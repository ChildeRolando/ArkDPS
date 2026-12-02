"""An actual HP setter may finish its target before its own return edge.

The shadow must retain the independently witnessed terminal debit without
reviving a superseded lifecycle write or modifying any statistical event.
"""
from pathlib import Path
import json
import subprocess

import pytest

from atomic_hp import atomic_hp_resolutions
from native_pc.pc_runtime_layout import PC_2801_LAYOUT

ROOT = Path(__file__).resolve().parents[1]
CHILD = 344.22299949172884
PARENT = 916.9085151695181
TOTAL = CHILD + PARENT


def resolve_producer(report):
    return atomic_hp_resolutions(
        report['events'], 8, report['mark']['atomic_hp_settlement_version']
    )


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(['node', 'tests/event_probe_atomic_finish_fixture.js',
                             json.dumps(PC_2801_LAYOUT.event_layout())], cwd=ROOT,
                            text=True, capture_output=True, encoding='utf-8', timeout=60, check=True)
    return json.loads(result.stdout)


def assert_terminal_debits(report):
    notes = report['notes']
    assert len(notes) == 2
    assert all(n['hp_verified'] is True and n['shield_verified'] is False for n in notes)
    assert all(n['frame_attribution_verified'] is True for n in notes)
    parent = next(n for n in notes if n['parent_frame_id'] == 0)
    child = next(n for n in notes if n['parent_frame_id'] != 0)
    assert parent['effective_hp_loss'] == pytest.approx(PARENT)
    assert child['effective_hp_loss'] == pytest.approx(CHILD)
    assert sum(n['effective_hp_loss'] for n in notes) == pytest.approx(TOTAL)
    assert child['event_sequence'] == report['childSequence']
    ledger = parent['ledger']
    assert ledger['hp_before'] == pytest.approx(TOTAL) and ledger['hp_after'] == 0
    assert ledger['total_hp_debit'] == pytest.approx(TOTAL)
    assert ledger['observed_hp_drop'] == pytest.approx(ledger['accounted_hp_drop'])
    assert ledger['terminal_hp_writers'] == 1
    assert ledger['completed_hp_writers'] == 2
    assert 'post_finish_zero_frames' not in ledger
    assert report['counts']['transactions_open'] == 0
    assert report['legacyUnchanged'] is True


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('case', ['valid', 'direct', 'repeated', 'recycle'])
def test_terminal_snapshot_completes_pending_writer_once(reports, platform, case):
    assert_terminal_debits(reports[platform][case])


def test_terminal_snapshot_uses_owned_native_fields_without_late_reads(reports):
    report = reports['owned']
    assert_terminal_debits(report)
    assert report['replay']['late_live_reads'] == 0
    assert len(report['replay']['complete']) == 10
    assert all(report['replay']['complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('fault', ['uid', 'target_id', 'clock', 'thread', 'prior_superseded',
                                  'nonzero_finish', 'no_writer', 'owner', 'fake_death', 'attribute'])
def test_finish_without_the_same_uninterrupted_writer_cannot_prove_a_debit(reports, platform, fault):
    notes = reports[platform]['invalid'][fault]['notes']
    if fault == 'clock' and platform == 'native_pc':
        # Returning to the earlier PC frame creates a new settlement scope;
        # the crossed transaction must disappear, not be certified there.
        assert notes == []
        assert reports[platform]['invalid'][fault]['counts']['transactions_open'] == 0
        return
    assert len(notes) == 2
    assert all(n['hp_verified'] is False for n in notes)
    assert all(n['ledger']['terminal_hp_writers'] == 0 for n in notes)
    parent = next(n for n in notes if n['parent_frame_id'] == 0)
    assert parent['effective_hp_loss'] == 0


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_legacy_wire_is_identical_when_shadow_is_disabled(reports, platform):
    on, off = reports[platform]['valid'], reports[platform]['off']
    assert on['events'] == off['events']
    assert off['notes'] == []


def test_real_terminal_notes_reach_the_desktop_projection_with_witness_counts(reports):
    from desktop_bridge import _shadow_diagnostics

    projected = _shadow_diagnostics({'hp_context': reports['owned']['notes']}, limit=2)
    assert len(projected) == 2
    assert all(note['hp_verified'] is True and note['shield_verified'] is False for note in projected)
    assert all(note['ledger']['terminal_hp_writers'] == 1 for note in projected)
    assert all(note['ledger']['completed_hp_writers'] == 2 for note in projected)
    assert sum(note['effective_hp_loss'] for note in projected) == pytest.approx(TOTAL)


@pytest.mark.parametrize('case', ['native_pc', 'mumu', 'direct', 'owned', 'owned_pc_2801'])
def test_post_finish_child_at_zero_does_not_invalidate_the_recorded_terminal_write(reports, case):
    from desktop_bridge import _shadow_diagnostics

    report = reports['postFinish'][case]
    notes = report['notes']
    assert len(notes) == 2
    assert all(note['hp_verified'] and note['frame_attribution_verified'] for note in notes)
    assert sum(note['effective_hp_loss'] for note in notes) == pytest.approx(TOTAL)
    assert all(note['ledger']['terminal_hp_writers'] == 1 for note in notes)
    projected = _shadow_diagnostics({'hp_context': notes}, limit=2)
    assert [note['ledger']['post_finish_zero_frames'] for note in projected] == [1, 1]
    if case == 'native_pc':
        assert report['events'] == reports['postFinish']['off']['events']
    if case in ('owned', 'owned_pc_2801'):
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])
        finish = next(event for event in report['events'] if event['kind'] == 'enemy_finish')
        assert finish['native_autochess_scope']['status'] == 'available'
        assert finish['native_autochess_scope']['phase'] == 4
        resolutions = resolve_producer(report)
        adopted_by_actor = {event['source_character_uid']: resolutions[event['sequence']]
                            for event in report['events'] if event['kind'] == 'damage_settlement'}
        assert adopted_by_actor == {301: pytest.approx(PARENT), 101: pytest.approx(CHILD)}
        frames = report['events'][-1]['proof']['atomic_hp_commit']['frames']
        assert [frame['hp_loss'] for frame in frames] == pytest.approx([PARENT, CHILD, 0])
        assert frames[-1]['event_sequence'] is None


@pytest.mark.parametrize('fault,cause', [
    ('thread', None), ('uid', 'pending_writer_overlap'), ('nonzero', 'pending_writer_overlap'),
    ('setter', 'post_finish_hp_setter'), ('rebase', 'post_finish_max_hp_setter'),
    ('fake_death', 'pending_writer_overlap'), ('fake_after_finish', 'pending_writer_overlap'),
    ('fake_after_child', 'post_finish_fake_death'),
    ('setter_then_fake_death', 'post_finish_hp_setter'),
])
def test_post_finish_child_rejects_changed_identity_or_an_unobserved_followup_write(reports, fault, cause):
    from desktop_bridge import _shadow_diagnostics

    report = reports['postFinish']['invalid'][fault]
    parent = next(note for note in report['notes'] if note['parent_frame_id'] == 0)
    assert parent['hp_verified'] is False
    assert parent['ledger'].get('hp_discontinuity_cause') == cause
    projected, = _shadow_diagnostics({'hp_context': [parent]}, limit=1)
    assert projected['ledger'].get('hp_discontinuity_cause') == cause
    # A later contradiction can reject the root after a qualifying child.
    if fault == 'fake_after_child':
        assert parent['ledger']['post_finish_zero_frames'] == 1
    resolutions = resolve_producer(report)
    assert parent['event_sequence'] in resolutions
    assert all(hp is None for hp in resolutions.values())

@pytest.mark.parametrize('fault', ['leave_nonzero', 'leave_uid'])
def test_owned_post_finish_child_requires_its_own_zero_hp_exit(reports, fault):
    report = reports['postFinishBadExit'][fault]
    parent = next(note for note in report['notes'] if note['parent_frame_id'] == 0)
    assert parent['ledger']['hp_after'] == 0
    assert parent['ledger']['post_finish_zero_frames'] == 1
    assert parent['hp_verified'] is False
    assert parent['ledger']['hp_discontinuity_cause'] == 'post_finish_child_exit'
    resolved = resolve_producer(report)
    assert resolved[parent['event_sequence']] is None
    assert report['replay']['late_live_reads'] == 0


def test_cross_target_exit_is_observed_without_substituting_for_root_close(reports):
    report = reports['crossTarget']
    parent, child = sorted(report['notes'], key=lambda note: note['target_uid'])
    assert parent['hp_verified'] is True
    assert child['ledger']['post_finish_zero_frames'] == 1
    assert child['ledger']['post_finish_zero_exit_frames'] == 1
    assert child['ledger']['hp_after'] is None
    assert child['ledger']['hp_issue'] == 'closing_hp_unavailable'
    assert resolve_producer(report) == {
        parent['event_sequence']: 30, child['event_sequence']: 80,
    }
    assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0


@pytest.mark.parametrize('case,cause', [
    ('repeat_finish', 'post_finish_repeated'),
    ('invalid_finish_reason', 'post_finish_repeated'),
    ('fake_death', 'post_finish_fake_death'),
    ('reborn', 'post_finish_reborn'),
    ('recycle', 'post_finish_recycled'),
    ('setter', 'post_finish_hp_setter'),
    ('foreign_setter', 'post_finish_hp_setter'),
    ('rebase', 'post_finish_max_hp_setter'),
    ('setter_then_fake_death', 'post_finish_hp_setter'),
    ('restore_zero', 'post_finish_hp_setter'),
    ('child_entry_nonzero', 'hp_before_mismatch'),
    ('child_exit_nonzero', 'post_finish_child_exit'),
    ('root_exit_nonzero', 'post_finish_root_exit'),
    ('child_zero', None),
    ('unrelated_recycle', None),
])
def test_qualifying_zero_child_requires_continuity_after_the_original_setter_returns(reports, case, cause):
    from desktop_bridge import _shadow_diagnostics

    report = reports['afterReturn'][case]
    assert report['replay']['late_live_reads'] == 0
    assert all(report['replay']['complete'])
    notes = report['notes']
    assert len(notes) == (3 if case in ('child_entry_nonzero', 'child_exit_nonzero') else 2)
    assert all(note['ledger']['post_finish_zero_frames'] == note['ledger']['post_finish_zero_exit_frames'] == 1
               for note in notes)
    if case == 'foreign_setter':
        assert all(note['ledger']['hp_issue'] == 'cross_thread' for note in notes)
    else:
        assert all(note['ledger'].get('hp_discontinuity_cause') == cause for note in notes)
        projected = _shadow_diagnostics({'hp_context': notes}, limit=len(notes))
        assert len(projected) == len(notes)
        assert all(note['ledger'].get('hp_discontinuity_cause') == cause for note in projected)
    if case == 'restore_zero':
        ledger = notes[0]['ledger']
        assert ledger['hp_after'] == 0
        assert ledger['total_hp_heal'] == pytest.approx(1)
        assert ledger['total_hp_debit'] == pytest.approx(TOTAL + 1)
    resolved = resolve_producer(report)
    assert resolved == {note['event_sequence']: note['effective_hp_loss'] if cause is None else None
                        for note in notes}


@pytest.mark.parametrize('case', ['valid', 'after_child'])
def test_cross_target_interval_uses_only_its_own_owned_edges(reports, case):
    from desktop_bridge import _shadow_diagnostics

    report = reports['crossTargetIntervals'][case]
    assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    parent, earlier, lethal = report['notes']
    assert parent['parent_frame_id'] == 0
    assert earlier['target_uid'] == lethal['target_uid'] == '502'
    assert earlier['event_sequence'] < lethal['event_sequence']
    assert earlier['effective_hp_loss'] == 40
    assert lethal['ledger']['hp_before'] == 120
    assert lethal['ledger']['total_hp_debit'] == 120
    assert lethal['ledger']['hp_after'] is None
    assert lethal['ledger']['hp_issue'] == 'closing_hp_unavailable'
    assert 'target_hp_interval' not in parent
    assert earlier['target_hp_interval']['version'] == 2
    assert earlier['target_hp_interval']['hp_before'] == 120
    assert earlier['target_hp_interval']['hp_after'] == 80
    assert earlier['target_hp_interval']['hp_debit'] == 40
    finish, = [event for event in report['events'] if event['kind'] == 'enemy_finish']
    assert finish['proof']['method'] == 'Enemy.OnFinish'
    assert earlier['event_sequence'] < finish['sequence'] < lethal['event_sequence']
    assert lethal['target_hp_interval'] == {
        'version': 1, 'finish_sequence': finish['sequence'],
        'hp_before': 80, 'hp_after': 0, 'hp_debit': 80,
        'zero_child_frames': 1, 'zero_child_exits': 1, 'issue': None,
    }
    projected, = _shadow_diagnostics({'hp_context': [lethal]}, limit=1)
    assert projected['target_hp_interval'] == lethal['target_hp_interval']
    assert projected['hp_verified'] is False

    hit = next(event for event in report['events'] if event['sequence'] == lethal['event_sequence'])
    assert hit['amount'] == 0
    assert 'target_hp_interval' not in hit['proof']
    assert resolve_producer(report) == {
        parent['event_sequence']: 30,
        earlier['event_sequence']: 40,
        lethal['event_sequence']: 80,
    }
    if case == 'after_child':
        assert report['events'] == reports['crossTargetIntervals']['valid']['events']


@pytest.mark.parametrize('case, issue', [
    ('leave_nonzero', 'closing_hp_nonzero'),
    ('inside_setter', 'hp_discontinuous'),
    ('recycle_before_finish', 'hp_discontinuous'),
    ('untracked_foreign_overlap', 'cross_thread'),
    ('entry_before_finish', 'hp_discontinuous'),
    ('descendant_event', 'allocation_mismatch'),
])
def test_cross_target_interval_rejects_a_conflicting_endpoint_or_in_scope_mutation(reports, case, issue):
    from desktop_bridge import _shadow_diagnostics

    report = reports['crossTargetIntervals'][case]
    assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    parent, earlier, lethal, *descendants = report['notes']
    assert lethal['target_hp_interval']['issue'] == issue
    assert earlier['target_hp_interval']['version'] == 2
    projected, = _shadow_diagnostics({'hp_context': [lethal]}, limit=1)
    assert projected['target_hp_interval']['issue'] == issue
    receipt, = [event['proof']['atomic_hp_commit'] for event in report['events']
                if event['kind'] == 'atomic_hp_commit']
    assert receipt['complete'] is True
    assert all(item['version'] == 2 and item['hp_debit'] == 40 for item in receipt['intervals'])
    expected = {
        parent['event_sequence']: 30,
        earlier['event_sequence']: 40,
        lethal['event_sequence']: None,
    }
    if case == 'entry_before_finish':
        entry, = [event for event in report['events'] if event['kind'] == 'enemy_enter']
        assert entry['target_instance'] == lethal['target_uid']
        assert entry['proof']['method'] == 'Born'
        assert earlier['event_sequence'] < entry['sequence'] < lethal['target_hp_interval']['finish_sequence']
    if case == 'descendant_event':
        descendant, = descendants
        assert descendant['target_uid'] == lethal['target_uid']
        assert descendant['parent_frame_id'] == lethal['frame_id']
        assert descendant['effective_hp_loss'] == 0
        assert lethal['target_hp_interval']['zero_child_frames'] == lethal['target_hp_interval']['zero_child_exits'] == 1
        original = next(event for event in report['events'] if event['sequence'] == descendant['event_sequence'])
        assert original['kind'] == 'damage_settlement' and original['amount'] == 0
        assert original['settlement_complete'] is False
        assert original['proof']['atomic_hp_pending']['frame_id'] == descendant['frame_id']
        expected[descendant['event_sequence']] = None
    else:
        assert not descendants
    assert resolve_producer(report) == expected


def test_cross_target_interval_cannot_attach_after_the_lethal_target_uid_changes(reports):
    report = reports['crossTargetIntervals']['leave_uid']
    assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    parent, earlier = report['notes']
    assert earlier['effective_hp_loss'] == 40
    assert 'target_hp_interval' not in parent
    assert earlier['target_hp_interval']['version'] == 2
    assert any(event['kind'] == 'damage' and event['amount'] == 80 for event in report['events'])
    assert resolve_producer(report) == {
        parent['event_sequence']: 30,
        earlier['event_sequence']: 40,
    }


def test_cross_target_interval_cannot_skip_an_untracked_same_target_parent(reports):
    report = reports['crossTargetIntervals']['untracked_same_target_parent']
    assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    parent, earlier, lethal = report['notes']
    assert lethal['target_uid'] == earlier['target_uid'] == '502'
    assert lethal['effective_hp_loss'] == 80
    assert lethal['ledger']['post_finish_zero_exit_frames'] == 1
    assert 'target_hp_interval' not in lethal
    assert resolve_producer(report) == {
        parent['event_sequence']: 30,
        earlier['event_sequence']: 40,
        lethal['event_sequence']: None,
    }
