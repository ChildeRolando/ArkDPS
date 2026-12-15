"""Hosted native validation must retain the new real-engine negative cases."""
import importlib.util
import json
from pathlib import Path

import pytest

# The vendor has its own concrete `tools` package. Load the repository CLI by
# its owned path so test collection order cannot select the vendor namespace.
_path = Path(__file__).resolve().parents[1] / 'tools/ci_windows_native_engine_audit.py'
_spec = importlib.util.spec_from_file_location('arkdps_ci_native_engine_contract', _path)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
validate_engine_receipt = _module.validate_engine_receipt


def receipt(tmp_path):
    cases = [{'case': 'baseline-' + str(i), 'pass': True} for i in range(52)]
    cases += [{'case': name, 'pass': True} for name in (
        'provider-diagnostic-identity', 'worker-retention-diagnostics', 'worker-dispatch-ownership',
        'provider-secondary-recovery', 'provider-secondary-structural', 'queue-reset-ledger')]
    path = tmp_path / 'receipt.json'
    path.write_text(json.dumps({'cases': cases}), encoding='utf-8')
    return path, cases


def test_native_engine_receipt_counts_required_real_diagnostic_cases(tmp_path):
    path, _ = receipt(tmp_path)
    assert validate_engine_receipt('bounded', path) == 58


def sampling_receipt(tmp_path, names=None):
    names = list(_module.SAMPLING_CASES if names is None else names)
    path = tmp_path / 'sampling-receipt.json'
    path.write_text(json.dumps({'cases': [{'case': name, 'pass': True} for name in names]}),
                    encoding='utf-8')
    return path


def test_sampling_receipt_must_prove_every_arm_including_retire_ack(tmp_path):
    assert validate_engine_receipt('sampling', sampling_receipt(tmp_path)) == 11
    assert '--retire-ack' in _module.SAMPLING_CASES
    assert '--mark-backlog' in _module.SAMPLING_CASES
    assert '--idle-projection' in _module.SAMPLING_CASES


@pytest.mark.parametrize('damage', ['missing-arm', 'renamed-arm', 'unproven-arm'])
def test_sampling_receipt_rejects_a_replaced_or_unproven_arm(tmp_path, damage):
    names = list(_module.SAMPLING_CASES)
    if damage == 'missing-arm':
        names.pop()
    elif damage == 'renamed-arm':
        names[-1] = 'unrelated-case'
    path = sampling_receipt(tmp_path, names)
    if damage == 'unproven-arm':
        data = json.loads(path.read_text(encoding='utf-8'))
        data['cases'][-1]['pass'] = False
        path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError, match='Native engine'):
        validate_engine_receipt('sampling', path)


@pytest.mark.parametrize('damage', ['missing', 'duplicate', 'failed', 'truthy', 'missing-diagnostic'])
def test_native_engine_receipt_rejects_missing_or_unproven_cases(tmp_path, damage):
    path, cases = receipt(tmp_path)
    if damage == 'missing':
        cases.pop()
    elif damage == 'duplicate':
        cases[-1]['case'] = cases[0]['case']
    elif damage == 'missing-diagnostic':
        cases[-1]['case'] = 'unrelated-case'
    else:
        cases[-1]['pass'] = 1 if damage == 'truthy' else False
    path.write_text(json.dumps({'cases': cases}), encoding='utf-8')
    with pytest.raises(ValueError, match='Native engine'):
        validate_engine_receipt('bounded', path)


@pytest.mark.parametrize('name', sorted(_module.REQUIRED_DIAGNOSTIC_CASES))
def test_same_count_cannot_substitute_an_unrelated_case_for_a_required_boundary(tmp_path, name):
    path, cases = receipt(tmp_path)
    next(case for case in cases if case['case'] == name)['case'] = 'unrelated-case'
    path.write_text(json.dumps({'cases': cases}), encoding='utf-8')
    with pytest.raises(ValueError, match='Native engine case identities'):
        validate_engine_receipt('bounded', path)


def retention_receipt():
    memory = dict.fromkeys(('malloc_size', 'memory_used_size', 'malloc_count', 'object_count',
                           'shape_count', 'array_count', 'atom_count', 'string_count'), 1)
    return dict(version=1, suite='inactive-retention', **{'pass': True}, rounds=100,
        records_per_round=1000,
        cases=[dict(case=name, **{'pass': True}, rounds=100, records_per_round=1000,
                    baseline=dict(memory), last_after_gc=dict(memory), max_after_gc=dict(memory),
                    **({'peak_before_gc': {'object_count': 1, 'malloc_size': 1}} if name == 'active-owned' else {}))
               for name in sorted(_module.INACTIVE_RETENTION_CASES)],
        negative_control=dict(**{'pass': True}, exit_code=2, detected_growth=True))


def test_retention_gate_requires_all_workloads_and_a_measured_old_code_failure(tmp_path):
    path = tmp_path / 'retention.json'
    path.write_text(json.dumps(retention_receipt()), encoding='utf-8')
    assert _module.validate_inactive_retention_receipt(path) == 5


@pytest.mark.parametrize('damage', ['version-bool', 'short-run', 'less-work', 'duplicate',
    'false-pass', 'truthy-pass', 'negative-succeeded', 'negative-crashed-without-growth',
    'missing-measurement', 'object-growth', 'heap-growth', 'case-less-work'])
def test_retention_gate_rejects_incomplete_or_unmeasured_work(tmp_path, damage):
    data = retention_receipt()
    if damage == 'version-bool':
        data['version'] = True
    elif damage == 'short-run':
        data['rounds'] = 99
    elif damage == 'less-work':
        data['records_per_round'] = 999
    elif damage == 'duplicate':
        data['cases'][-1]['case'] = data['cases'][0]['case']
    elif damage in ('false-pass', 'truthy-pass'):
        data['cases'][-1]['pass'] = False if damage == 'false-pass' else 1
    elif damage == 'negative-succeeded':
        data['negative_control']['exit_code'] = 0
    elif damage == 'negative-crashed-without-growth':
        data['negative_control']['detected_growth'] = False
    elif damage == 'missing-measurement':
        del data['cases'][0]['last_after_gc']['shape_count']
    elif damage == 'object-growth':
        data['cases'][0]['max_after_gc']['object_count'] += 129
    elif damage == 'heap-growth':
        data['cases'][0]['last_after_gc']['malloc_size'] += 65537
    else:
        data['cases'][0]['records_per_round'] = 999
    path = tmp_path / 'retention.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError, match='Native inactive retention'):
        _module.validate_inactive_retention_receipt(path)


@pytest.mark.parametrize('peak', [None, {}, {'object_count': 1}, {'object_count': True, 'malloc_size': 1},
                                  {'object_count': 130, 'malloc_size': 1}, {'object_count': 1, 'malloc_size': 65538},
                                  {'object_count': 0, 'malloc_size': 1}])
def test_active_window_needs_bounded_measurements_before_collection(tmp_path, peak):
    report = retention_receipt()
    row = next(r for r in report['cases'] if r['case'] == 'active-owned')
    if peak is None:
        del row['peak_before_gc']
    else:
        row['peak_before_gc'] = peak
    path = tmp_path / 'retention.json'
    path.write_text(json.dumps(report), encoding='utf-8')
    with pytest.raises(ValueError, match='active window'):
        _module.validate_inactive_retention_receipt(path)
