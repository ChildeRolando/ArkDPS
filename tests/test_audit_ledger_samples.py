"""Retained diagnostics can locate a difference, never certify a payment."""
from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
from runpy import run_path

import pytest

from test_atomic_accumulator import node


tool = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))


@pytest.fixture(scope='module')
def batches():
    return node("""
const {run}=require('./tests/ledger_resource_flow_fixture');
const out={};
for(const [key,options] of Object.entries({
 same:{}, changed:{incoming:60}, before:{fault:'late_entry',incoming:41},
 during:{fault:'late_entry',incoming:62}, after:{fault:'late_change',incoming:62},
 missing:{fault:'no_formula'}, incomplete:{fault:'late_extra',incoming:52},
 shield:{layers:[2,5]}, lethal:{hp:9,incoming:63},
})){
 const r=run(options);
 out[key]={...r.batch,after:0,through:r.mark.sequence,sequence:r.mark.sequence};
}
console.log(JSON.stringify(out));
""")


def review(batch):
    checker = tool['LedgerAudit']()
    checker.add(batch)
    return dict(checker.report(include_observations=True), history=None)


@pytest.mark.parametrize('case,observed', [
    ('before', 'unit_equal'), ('during', 'unit_changed'), ('after', 'unit_changed'),
    ('incomplete', 'unit_missing'), ('missing', 'unit_equal'),
])
def test_all_nominal_gaps_keep_their_own_unit_evidence_without_samples(batches, case, observed):
    batch = batches[case]
    plain = review(dict(batch, hp_context=[]))
    bounds = plain['nominal_bounds']
    assert bounds == review(batch)['nominal_bounds']
    assert bounds['observed'][observed] == bounds['observed']['hits'] == 1
    assert bounds['observed']['effective_known'] == int(case != 'incomplete')
    assert bounds['batches'] == 1 and not bounds['mixed_batches']
    intervals, = bounds['by_cause'].values()
    assert intervals[observed] == [1, 1]
    assert not plain['samples'] and not plain['totals']['nominal_hits']


def test_mixed_causes_report_exact_possible_counts_even_without_an_assignment():
    # Check each bound against every allocation of two arbitrary reasons.
    for n in range(2, 8):
        for changed in range(n + 1):
            for k in range(1, n):
                audit = tool['NominalBounds']()
                for i in range(n):
                    audit.observe(dict(unit_input=2, unit_output=1 if i < changed else 2,
                                       apply_return_bits='0'), 1)
                audit.close({'one': k, 'two': n - k})
                result = audit.report()
                assert result['mixed_batches'] == 1
                for name, size in [('one', k), ('two', n - k)]:
                    possible = [sum(i < changed for i in s) for s in combinations(range(n), size)]
                    bounds = result['by_cause'][name]
                    assert bounds['unit_changed'] == [min(possible), max(possible)]
                    assert bounds['output_equals_hp'] == bounds['unit_changed']
                    assert bounds['output_above_hp'] == [size - max(possible), size - min(possible)]


def test_separate_releases_preserve_stronger_bounds_and_do_not_conflate_absorption():
    audit = tool['NominalBounds']()
    for bits, hp in [('1', 1), ('0', 0), ('0', None)]:
        audit.observe(dict(unit_input=2, unit_output=1, apply_return_bits=bits), hp)
    audit.close({'a': 3})
    first = audit.report()
    audit.close({})
    audit.observe(None, 1)
    audit.close({'b': 1})
    result = audit.report()
    assert first['by_cause'] == {'a': result['by_cause']['a']}
    assert result['batches'] == 2 and not result['mixed_batches']
    assert result['by_cause']['a']['unit_changed'] == [3, 3]
    assert result['by_cause']['b']['unit_changed'] == [0, 0]
    assert result['observed']['effective_known'] == 2
    assert not result['observed']['positive_hp_zero_shield']
    assert not result['observed']['output_equals_hp']
    assert not result['observed']['output_above_hp']
    with pytest.raises(ValueError, match='outside release'):
        audit.close({'a': 1})


@pytest.mark.parametrize('case,changed', [
    ('before', {'before_unit'}), ('during', {'before_unit', 'inside_unit'}),
    ('after', {'inside_unit', 'after_unit'}),
])
def test_disagreement_is_located_per_edge_without_assigning_nominal(batches, case, changed):
    result = review(batches[case])
    report = result['observation_checks']
    assert report['conflicts'] == 0 and report['matched_accumulators'] == 1
    assert report['nominal']['formula_conflict'] == dict(
        total=1, sampled=1, unsampled=0, compared=1, **{k: 1 for k in changed})
    assert result['totals']['effective_hits'] == 1
    assert result['totals']['nominal_hits'] == result['totals']['mitigation_hits'] == 0
    assert tool['reconciled'](result)


@pytest.mark.parametrize('case', ['same', 'changed', 'shield', 'lethal'])
@pytest.mark.parametrize('key,value', [
    ('unit_before', 45), ('unit_after', -1), ('apply_entry', '10'), ('apply_leave', '15'),
    ('unit_entry', 0), ('unit_leave', None), ('frame', 31), ('game_time', True),
    ('source_instance_uid', 999), ('first_debit', False), ('last_debit', 1),
])
def test_conflicts_stop_acceptance_without_changing_verified_money(batches, case, key, value):
    batch = deepcopy(batches[case])
    honest = review(batch)
    note, = batch['hp_context']
    note[key] = value
    result = review(batch)
    check = result['observation_checks']
    assert result['issues']['sample_conflicts'] == check['conflicts'] == 1
    assert check['examples'] == [dict(sequence=note['event_sequence'], commit=note['commit_sequence'],
                                      fields=[key])]
    assert check['matched_accumulators'] == 0 and check['nominal'] == {}
    assert not tool['reconciled'](result)
    for field in ('totals', 'by_target_uid', 'by_source', 'observed_debits', 'through', 'gaps'):
        assert result[field] == honest[field]


@pytest.mark.parametrize('field,value', [
    ('formula', 41), ('formula_bound', False), ('unit_return_at', 9), ('apply_amount', 61),
])
def test_existing_formula_receipt_owns_its_amount_and_order(batches, field, value):
    batch = deepcopy(batches['changed'])
    batch['hp_context'][0][field] = value
    result = review(batch)
    assert result['observation_checks']['examples'][0]['fields'] == [field]
    assert result['totals']['nominal'] == result['totals']['hp'] == 60


@pytest.mark.parametrize('case,reason', [('missing', 'formula_missing'), ('incomplete', 'transition_unproved')])
def test_a_missing_phase_is_not_a_disagreement(batches, case, reason):
    proof = review(batches[case])['observation_checks']
    assert proof['conflicts'] == 0
    assert proof['nominal'][reason] == dict(total=1, sampled=1, unsampled=0, insufficient=1)


@pytest.mark.parametrize('fault,expected', [
    ('absent', dict(total=1, sampled=0, unsampled=1)),
    ('partial', dict(total=1, sampled=1, unsampled=0, insufficient=1)),
    ('conflict', dict(total=1, sampled=1, unsampled=0, conflicts=1)),
])
def test_without_both_receipts_no_inference_about_where_the_change_occurred(batches, fault, expected):
    batch = deepcopy(batches['before'])
    if fault == 'absent':
        batch['hp_context'] = []
    elif fault == 'partial':
        del batch['hp_context'][0]['apply_leave']
    else:
        batch['hp_context'][0]['unit_after'] += 1
    result = review(batch)
    proof = result['observation_checks']
    assert proof['nominal']['formula_conflict'] == expected
    assert proof['matched_accumulators'] == 0
    assert proof['incomplete'] == int(fault == 'partial')
    assert result['totals'] == review(batches['before'])['totals']


def test_confirmed_delivery_remains_visible_when_diagnostics_disagree(tmp_path, batches):
    batch = dict(deepcopy(batches['before']), native_generation=1, native_stage_id='test',
                 native_session='owned', source_build='owned')
    end = batch['sequence']
    batch['hp_context'][0]['unit_before'] = 40
    rows = [dict(kind='log_header', data=dict(source='desktop_capture', desktop_run_id='1' * 32,
                                              build=dict(head='a' * 40))),
            dict(kind='lifecycle_observation', data=dict(feed='one', sequence=1, generation=1,
                                                         events=dict(sequence=end, drain=batch))),
            dict(kind='native_hook_request_timing', data=dict(
                op='ack', ack_version=1, ack_cursor=1, ack_same_cursor=True, ack_requested=end, ack_previous=0,
                outcome='success', ack_reply_matches=True, ack_returned=end))]
    path = tmp_path / 'wpf-part-000001.jsonl'
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf8')
    result = tool['audit_capture']([path])
    assert result['delivery']['confirmed_through'] == end and result['totals']['hp'] == 41
    assert result['observation_checks']['conflicts'] == 1 and not tool['reconciled'](result)
