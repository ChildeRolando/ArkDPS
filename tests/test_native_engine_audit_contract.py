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
        'provider-diagnostic-identity', 'worker-retention-diagnostics', 'worker-dispatch-ownership')]
    path = tmp_path / 'receipt.json'
    path.write_text(json.dumps({'cases': cases}), encoding='utf-8')
    return path, cases


def test_native_engine_receipt_counts_required_real_diagnostic_cases(tmp_path):
    path, _ = receipt(tmp_path)
    assert validate_engine_receipt('bounded', path) == 55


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
