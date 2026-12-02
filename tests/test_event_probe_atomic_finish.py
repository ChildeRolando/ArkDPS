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
        resolutions = atomic_hp_resolutions(report['events'], 8, 1)
        adopted_by_actor = {event['source_character_uid']: resolutions[event['sequence']]
                            for event in report['events'] if event['kind'] == 'damage_settlement'}
        assert adopted_by_actor == {301: pytest.approx(PARENT), 101: pytest.approx(CHILD)}
        frames = report['events'][-1]['proof']['atomic_hp_commit']['frames']
        assert [frame['hp_loss'] for frame in frames] == pytest.approx([PARENT, CHILD, 0])
        assert frames[-1]['event_sequence'] is None


@pytest.mark.parametrize('fault', ['thread', 'uid', 'nonzero', 'setter', 'rebase', 'fake_death',
                                   'fake_after_finish', 'fake_after_child'])
def test_post_finish_child_rejects_changed_identity_or_an_unobserved_followup_write(reports, fault):
    report = reports['postFinish']['invalid'][fault]
    parent = next(note for note in report['notes'] if note['parent_frame_id'] == 0)
    assert parent['hp_verified'] is False
    # A later contradiction can reject the root after a qualifying child.
    if fault == 'fake_after_child':
        assert parent['ledger']['post_finish_zero_frames'] == 1
    resolutions = atomic_hp_resolutions(report['events'], 8, 1)
    assert parent['event_sequence'] in resolutions
    assert all(hp is None for hp in resolutions.values())
