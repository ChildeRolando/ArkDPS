"""Retained diagnostics can locate a difference, never certify a payment."""
from copy import deepcopy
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
