"""Fake death can witness an actual pending debit, never an inferred one."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
BEFORE = 676.1103882824536
CHILD = 223.03538546315394
PARENT = BEFORE - CHILD


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(['node', 'tests/event_probe_atomic_fake_death_fixture.js'], cwd=ROOT,
                            text=True, capture_output=True, encoding='utf-8', timeout=60, check=True)
    return json.loads(result.stdout)


def assert_fake_death_debits(report):
    notes = report['notes']
    assert len(notes) == 2
    assert all(n['hp_verified'] is True and n['shield_verified'] is False for n in notes)
    assert all(n['frame_attribution_verified'] is True for n in notes)
    parent = next(n for n in notes if n['parent_frame_id'] == 0)
    child = next(n for n in notes if n['parent_frame_id'] != 0)
    assert parent['effective_hp_loss'] == pytest.approx(PARENT)
    assert child['effective_hp_loss'] == pytest.approx(CHILD)
    ledger = parent['ledger']
    assert ledger['hp_before'] == pytest.approx(BEFORE) and ledger['hp_after'] == 0
    assert ledger['total_hp_debit'] == pytest.approx(BEFORE)
    assert ledger['accounted_hp_drop'] == pytest.approx(ledger['observed_hp_drop'])
    assert ledger['completed_hp_writers'] == 2
    assert ledger['terminal_hp_writers'] == 0
    assert ledger['fake_death_hp_writers'] == 1
    assert sum(e['kind'] == 'enemy_fake_death' for e in report['events']) == 1
    assert all('atomic_settlement' not in e for e in report['events'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('case', ['valid', 'repeated', 'direct'])
def test_real_fake_death_entry_completes_child_setter_once(reports, platform, case):
    assert_fake_death_debits(reports[platform][case])


def test_fake_death_uses_only_production_owned_entry_fields(reports):
    assert_fake_death_debits(reports['owned'])
    assert reports['owned']['replay']['late_live_reads'] == 0
    assert len(reports['owned']['replay']['complete']) == 10
    assert all(reports['owned']['replay']['complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('fault', ['uid', 'target_id', 'clock', 'thread', 'prior_superseded',
                                  'nonzero', 'missing_hp', 'no_writer', 'owner', 'attribute'])
def test_fake_death_cannot_resurrect_a_missing_or_interrupted_writer(reports, platform, fault):
    notes = reports[platform]['invalid'][fault]['notes']
    if fault == 'clock' and platform == 'native_pc':
        assert notes == []
        return
    assert len(notes) == 2
    assert all(n['hp_verified'] is False for n in notes)
    assert all(n['ledger']['fake_death_hp_writers'] == 0 for n in notes)
    child = next(n for n in notes if n['parent_frame_id'] != 0)
    assert child['effective_hp_loss'] == 0


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_fake_death_does_not_modify_business_events_or_count_rebirth_as_damage(reports, platform):
    assert reports[platform]['valid']['events'] == reports[platform]['off']['events']
    on, off = reports[platform]['reborn'], reports[platform]['rebornOff']
    assert on['events'] == off['events']
    assert off['notes'] == [] and reports[platform]['off']['notes'] == []
    # The positive HP restoration lacks a setter witness. Do not manufacture
    # healing/rebase facts to certify this same-transaction revival.
    assert len(on['notes']) == 2
    assert all(n['hp_verified'] is False for n in on['notes'])
    assert all(n['ledger']['total_hp_debit'] == pytest.approx(BEFORE) for n in on['notes'])
    assert all(n['ledger']['total_hp_heal'] == n['ledger']['total_maxhp_rebase'] == 0 for n in on['notes'])
    assert any(e['kind'] == 'enemy_reborn' and e['hp_after'] == 900 for e in on['events'])


def test_real_fake_death_diagnostics_survive_the_desktop_projection(reports):
    from desktop_bridge import _shadow_diagnostics

    projected = _shadow_diagnostics({'hp_context': reports['owned']['notes']}, limit=2)
    assert len(projected) == 2
    assert all(n['hp_verified'] is True and n['ledger']['fake_death_hp_writers'] == 1 for n in projected)
    assert reports['ownedReborn']['replay']['late_live_reads'] == 0
    assert all(reports['ownedReborn']['replay']['complete'])
