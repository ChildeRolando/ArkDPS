"""Reconstructed live HP shapes, not reconstructed original native stacks."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(['node', 'tests/event_probe_atomic_live_shapes.js'], cwd=ROOT,
                            text=True, capture_output=True, encoding='utf-8', timeout=60, check=True)
    return json.loads(result.stdout)


@pytest.mark.parametrize('transport', ['native', 'android', 'owned'])
def test_gravel_physical_and_mlynar_true_damage_keep_their_own_real_debit(reports, transport):
    report = reports['gravel'][transport]
    assert len(report['notes']) == 2
    assert all(n['hp_verified'] is True and n['shield_verified'] is False for n in report['notes'])
    assert all(n['frame_attribution_verified'] is True for n in report['notes'])
    debits = {n['source']: n['effective_hp_loss'] for n in report['notes']}
    assert debits == pytest.approx({'char_237_gravel': 387.36101100454107,
                                   'char_4064_mlynar': 1167.638988995459})
    assert sum(debits.values()) == pytest.approx(1555)
    assert all(n['ledger']['hp_before'] == 1555 and n['ledger']['hp_after'] == 0 for n in report['notes'])
    assert all(n['ledger']['terminal_hp_writers'] == 1 for n in report['notes'])


@pytest.mark.parametrize('transport', ['native', 'android', 'owned'])
def test_etlchi_maxhp_rebase_is_not_attack_damage_even_with_unchanged_setters(reports, transport):
    note, = reports['etlchi'][transport]['notes']
    assert note['hp_verified'] is True and note['shield_verified'] is False
    assert note['frame_attribution_verified'] is True
    assert note['effective_hp_loss'] == pytest.approx(497.17000552266836)
    l = note['ledger']
    assert l['total_hp_debit'] == pytest.approx(497.17000552266836)
    assert l['total_maxhp_rebase'] == pytest.approx(-5.167764942161739)
    assert l['total_hp_heal'] == 0
    assert l['observed_hp_drop'] == pytest.approx(502.3377704648301)
    assert l['accounted_hp_drop'] == pytest.approx(l['observed_hp_drop'])
    assert l['completed_hp_writers'] == 4


@pytest.mark.parametrize('scenario', ['gravel', 'etlchi'])
def test_owned_live_shapes_need_independent_closing_hp_and_never_modify_business_events(reports, scenario):
    report = reports[scenario]
    assert report['native']['events'] == report['off']['events']
    assert report['off']['notes'] == []
    assert report['owned']['replay']['late_live_reads'] == 0
    assert all(report['owned']['replay']['complete'])
    assert report['missing']['replay']['late_live_reads'] == 0
    assert all(n['hp_verified'] is False and n['ledger']['hp_issue'] == 'hp_residual'
               for n in report['missing']['notes'])
