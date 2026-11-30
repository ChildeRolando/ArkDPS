"""HP conservation alone does not certify debit allocation or event binding."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(['node', 'tests/event_probe_atomic_attribution_fixture.js'], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8', timeout=60, check=True)
    return json.loads(result.stdout)


def parent(report):
    return next(n for n in report['notes'] if n['parent_frame_id'] == 0)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('scenario', ['owned', 'foreign_zero', 'foreign_heal', 'unpublished_zero'])
def test_complete_positive_debits_require_owned_frames_and_matching_events(reports, platform, scenario):
    report = reports[platform][scenario]
    note = parent(report)
    assert note['hp_verified'] is True
    assert note['frame_attribution_verified'] is True
    l = note['ledger']
    assert l['frame_attribution_issue'] is None
    assert l['unattributed_hp_debit'] == l['unbound_hp_debit'] == 0
    assert l['attributed_hp_debit'] == pytest.approx(l['total_hp_debit'])
    assert l['event_bound_hp_debit'] == pytest.approx(l['attributed_hp_debit'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('scenario', ['foreign', 'foreign_tiny'])
def test_untracked_same_target_debit_is_not_credited_to_an_owned_ancestor(reports, platform, scenario):
    note = parent(reports[platform][scenario])
    assert note['hp_verified'] is True  # Independently conserved HP remains true.
    assert note['effective_hp_loss'] == 5
    assert note['frame_attribution_verified'] is False
    l = note['ledger']
    assert l['frame_attribution_issue'] == 'unattributed_hp_debit'
    assert l['unattributed_hp_debit'] == pytest.approx(7 if scenario == 'foreign' else .001)
    assert l['attributed_hp_debit'] == l['event_bound_hp_debit'] == 5


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('scenario', ['unpublished', 'binding_source', 'binding_uid', 'binding_type', 'binding_sequence',
                                      'binding_kind', 'binding_time', 'binding_scope', 'binding_detached'])
def test_owned_debit_without_a_matching_canonical_event_is_not_ready(reports, platform, scenario):
    report = reports[platform][scenario]
    note = parent(report)
    assert note['hp_verified'] is True and note['frame_attribution_verified'] is False
    l = note['ledger']
    assert l['frame_attribution_issue'] == 'event_binding_incomplete'
    assert l['total_hp_debit'] == l['attributed_hp_debit'] == 12
    assert l['event_bound_hp_debit'] == 5 and l['unbound_hp_debit'] == 7
    assert l['unattributed_hp_debit'] == 0
    assert len(report['notes']) == 1  # Never attach facts to a mismatched event.


@pytest.mark.parametrize('scenario', ['owned', 'foreign', 'unpublished', 'unpublished_zero'])
def test_attribution_audit_uses_owned_fields_without_late_reads(reports, scenario):
    report = reports['owned'][scenario]
    assert report['replay']['late_live_reads'] == 0
    assert all(report['replay']['complete'])
    expected = scenario in ('owned', 'unpublished_zero')
    assert parent(report)['frame_attribution_verified'] is expected


def test_readiness_facts_do_not_modify_canonical_business_events(reports):
    assert reports['native_pc']['owned']['events'] == reports['off']['events']
    assert reports['off']['notes'] == []


def test_frame_attribution_readiness_reaches_the_desktop_projection(reports):
    from desktop_bridge import _shadow_diagnostics

    for scenario, expected in [('owned', True), ('foreign', False), ('unpublished', False)]:
        projected = _shadow_diagnostics({'hp_context': reports['native_pc'][scenario]['notes']}, limit=10)
        assert len(projected) == len(reports['native_pc'][scenario]['notes'])
        assert all(n['hp_verified'] is True and n['frame_attribution_verified'] is expected for n in projected)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_even_tiny_owned_debit_without_an_event_cannot_hide_in_arithmetic_tolerance(reports, platform):
    note = parent(reports[platform]['unpublished_tiny'])
    assert note['hp_verified'] is True and note['frame_attribution_verified'] is False
    assert note['ledger']['unbound_hp_debit'] == pytest.approx(.001)
    assert note['ledger']['frame_attribution_issue'] == 'event_binding_incomplete'


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_one_canonical_event_cannot_certify_two_different_frames(reports, platform):
    report = reports[platform]['duplicate']
    note = parent(report)
    assert note['hp_verified'] is True and note['frame_attribution_verified'] is False
    assert note['ledger']['attributed_hp_debit'] == note['ledger']['total_hp_debit'] == 15
    assert note['ledger']['event_bound_hp_debit'] == 5
    assert note['ledger']['unbound_hp_debit'] == 10
    assert len(report['notes']) == 1


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('scenario', ['owned', 'foreign', 'foreign_tiny', 'foreign_zero',
                                      'foreign_heal', 'unpublished', 'unpublished_zero', 'friendly', 'friendly_unknown'])
def test_each_ordinary_callback_flow_keeps_the_canonical_wire_unchanged(reports, platform, scenario):
    assert reports[platform][scenario]['events'] == reports['offCases'][platform][scenario]['events']
    assert reports['offCases'][platform][scenario]['notes'] == []


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_corrupt_frame_accounting_cannot_be_certified_by_conserved_target_hp(reports, platform):
    note = parent(reports[platform]['allocation_residual'])
    assert note['hp_verified'] is True and note['frame_attribution_verified'] is False
    assert note['ledger']['frame_attribution_issue'] == 'attribution_residual'


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_nonfinite_internal_accounting_is_explicitly_dropped_not_certified(reports, platform):
    report = reports[platform]['allocation_nonfinite']
    assert report['notes'] == []
    assert report['dropped'] == 2
    assert report['transactionsOpen'] == 0
    assert len(report['events']) == 2


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_a_root_without_any_business_hit_still_reports_positive_unbound_frames(reports, platform):
    report = reports[platform]['root_unpublished']
    assert report['events'] == report['notes'] == []
    assert report['quality']['frame_attribution_verified_targets'] == 0
    assert report['quality']['frame_attribution_unverified_targets'] == 1
    assert report['quality']['unbound_hp_frames'] == 2
    assert report['transactionsOpen'] == report['dropped'] == 0


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_target_readiness_counters_do_not_depend_on_the_presence_of_diagnostic_rows(reports, platform):
    for scenario, rejected, unbound in [('owned', 0, 0), ('foreign', 1, 0),
                                        ('unpublished', 1, 1), ('unpublished_zero', 0, 0)]:
        quality = reports[platform][scenario]['quality']
        assert quality['frame_attribution_unverified_targets'] == rejected
        assert quality['frame_attribution_verified_targets'] == 1 - rejected
        assert quality['unbound_hp_frames'] == unbound


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_proved_friendly_domain_is_not_an_enemy_frame_binding_failure(reports, platform):
    report = reports[platform]['friendly']
    assert not any(e['kind'] == 'damage_settlement' for e in report['events'])
    assert report['notes'] == []
    assert report['quality']['frame_attribution_outside_targets'] == 1
    assert report['quality']['frame_attribution_unverified_targets'] == 0
    assert report['quality']['unbound_hp_frames'] == 0


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_unreadable_closing_domain_cannot_reuse_an_opening_friendly_exclusion(reports, platform):
    report = reports[platform]['friendly_unknown']
    assert report['quality']['frame_attribution_outside_targets'] == 0
    assert report['quality']['frame_attribution_unverified_targets'] == 1
