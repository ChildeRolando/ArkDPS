"""Owned action inputs and F32 outputs remain distinct from actual absorption."""
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_hp_main_integration import ordinary
from test_atomic_hp_interval_integration import terminal_history_roundtrip

ROOT = Path(__file__).resolve().parents[1]
GOOD = ['dynamic', 'fixed_first', 'fixed_reset', 'dynamic_fixed', 'fixed_dynamic',
        'debt', 'fixed_debt', 'debt_positive', 'both_flags', 'large_absorb', 'large_debt', 'v1_v2_continuous']
BAD = ['fixed_no_assign', 'debt_no_assign', 'mixed_gap', 'mode_changed', 'fixed_input_changed',
       'different_node_assign', 'debt_wrong_output', 'debt_wrong_ulp', 'large_absorb_wrong_ulp',
       'large_debt_wrong_ulp', 'negative_input', 'overspend_input', 'negative_after', 'wrong_input', 'dynamic_missing',
       'small_reset', 'same_sign_ulp_reset', 'v1_v2_reset']

@pytest.fixture(scope='module')
def produced():
    script = """
const {resource}=require('./tests/event_probe_atomic_shield_copy_fixture');
const cases=JSON.parse(process.argv[1]),reports={};
for(const platform of ['native_pc','mumu','owned'])for(const mode of cases)
 reports[platform+':'+mode]=resource(mode,{owned:platform==='owned',platform:platform==='mumu'?'mumu':'native_pc'});
for(const mode of ['fp_byref','fp_size','fp_name','fp_namespace','fp_reference'])reports[mode]=resource(mode);
process.stdout.write(JSON.stringify(reports));
"""
    result = subprocess.run(['node', '-e', script, json.dumps(GOOD + BAD)], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8', check=True, timeout=60)
    return json.loads(result.stdout)

@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('case', GOOD)
def test_exact_actual_assign_uses_v2_receipt_and_only_actual_absorption(produced, platform, case):
    report = produced[f'{platform}:{case}']
    hp, facts = atomic_settlement_resolutions(report['events'], 8, 4)
    proof, = facts.values()
    assert proof.shield == pytest.approx(report['inputs']['shield'], abs=.001)
    assert sum(hp.values()) == pytest.approx(report['inputs']['hp'], abs=.001)
    assert report['frame']['debit'] == report['inputs']['shield']
    shadows = [note for note in report['batch']['hp_context'] if note['kind'] == 'atomic_settlement_shadow']
    assert sum(note['observed_shield_loss'] for note in shadows) == report['inputs']['shield']
    assert all(note['shield_verified'] is False for note in shadows)
    layers = report['frame']['layers']
    assert len(layers) == len(report['trace'])
    for layer, trace in zip(layers, report['trace']):
        assert layer['version'] == (1 if trace['noAssign'] else 2)
        if not trace['noAssign']:
            assert layer['source_mode'] == trace['source']
            assert layer['debit_mode'] == ('incoming' if trace['debt'] else 'absorbed')
            assert layer['assignment_input'] == trace['input']
        assert layer['before'] == trace['before'] and layer['after'] == trace['after']
        assert layer['absorbed'] == trace['amount']
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])
    _, _, capture, _ = ordinary(report, 'mumu' if platform == 'mumu' else 'native_pc')
    lane = capture.sample()['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_shield_damage'] == pytest.approx(report['inputs']['shield'], abs=.001)

@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('case', BAD)
def test_unclosed_or_wrong_typed_resource_proof_keeps_hp_without_shield(produced, platform, case):
    report = produced[f'{platform}:{case}']
    hp, facts = atomic_settlement_resolutions(report['events'], 8, 4)
    assert sum(hp.values()) == pytest.approx(report['inputs']['hp'], abs=.001)
    assert all(proof.shield in (None, 0) for proof in facts.values())
    assert report['frame']['layers'] is None
    assert report['mark']['atomic_shield_copy_diagnostics']['rejections'] > 0
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])

@pytest.mark.parametrize('case', ['fixed_first', 'fixed_reset', 'debt', 'large_absorb', 'large_debt'])
def test_v2_layer_survives_terminal_ack_and_raw_replay(produced, tmp_path, case):
    report = produced[f'native_pc:{case}']
    lane = terminal_history_roundtrip(report, tmp_path)['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_shield_damage'] == pytest.approx(report['inputs']['shield'], abs=.001)

@pytest.mark.parametrize('case', ['fp_byref', 'fp_size', 'fp_name', 'fp_namespace', 'fp_reference'])
def test_assign_input_and_absorption_signature_must_be_nonbyref_8byte_fp(produced, case):
    assert not produced[case]['mark']['atomic_shield_copy_ready']
    assert 'fixed-point' in produced[case]['mark']['atomic_shield_copy_error']

def test_float_rounding_and_incoming_debit_are_not_booked_as_absorption(produced):
    rounded = produced['native_pc:large_absorb']['trace'][0]
    assert rounded['before'] - rounded['after'] == 599.25
    assert rounded['amount'] == 599.21875
    debt = produced['native_pc:large_debt']['trace'][0]
    assert debt['after'] == -99999984
    assert debt['amount'] == 25

def test_noassign_dynamic_nonnegative_keeps_original_v1_wire_fields():
    result = subprocess.run(['node', '-e', "process.stdout.write(JSON.stringify(require('./tests/event_probe_atomic_shield_copy_fixture').run('no_assign')));"],
                            cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True)
    report = json.loads(result.stdout)
    layer, = next(event for event in report['events'] if event['kind'] == 'atomic_hp_commit')['proof']['atomic_hp_commit']['components'][0]['shield_layers']
    assert layer['version'] == 1
    assert set(layer) == {'version', 'layer_id', 'buff_uid', 'buff_key', 'entry_order', 'exit_order',
                          'before', 'after', 'absorbed', 'incoming'}
