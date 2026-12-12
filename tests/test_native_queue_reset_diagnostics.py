"""Recovery errors supplement first-cause evidence without changing source authority."""
import json

import pytest

from capture_cli import json_value
from desktop_audit import DesktopCaptureJournal
from metrics import sanitize_native_runtime_failure
from test_native_runtime_gap_diagnostics import failure


def reset_failure(**changes):
    return dict(dict(version=1, stage=2, reason=1, exception_kind=0), **changes)


@pytest.mark.parametrize('stage', [1, 2])
@pytest.mark.parametrize('kind', [0, 1, 2])
def test_recovery_exception_keeps_the_original_record_failure(stage, kind):
    original = dict(failure(), cause=3, vm_failure=True, terminal_failure_code=6)
    detail = reset_failure(stage=stage, exception_kind=kind)
    supplied = dict(original, reset_failure=dict(detail, private='PRIVATE_EXCEPTION'))
    assert sanitize_native_runtime_failure(supplied) == dict(original, reset_failure=detail)


def test_capacity_reset_without_a_callback_uses_its_own_stage_and_no_record():
    data = dict(version=1, stage=11, cause=4, json_exception_id=0, record=None,
                script_lines=[], reset_failure=reset_failure(reason=2))
    assert sanitize_native_runtime_failure(data) == data
    assert sanitize_native_runtime_failure(dict(data, stage=12)) is None


@pytest.mark.parametrize('key,value', [
    ('version', True), ('version', 2), ('stage', True), ('stage', 0), ('stage', 3),
    ('reason', False), ('reason', 0), ('reason', 3), ('exception_kind', True),
    ('exception_kind', -1), ('exception_kind', 3), ('exception_kind', '1'),
])
def test_bad_recovery_detail_does_not_erase_good_callback_evidence(key, value):
    detail = reset_failure(**{key: value})
    assert sanitize_native_runtime_failure(dict(failure(), reset_failure=detail)) == failure()


@pytest.mark.parametrize('kind', [1, 2])
def test_invalid_receipt_is_not_an_exception_identity(kind):
    detail = reset_failure(reason=2, exception_kind=kind)
    assert sanitize_native_runtime_failure(dict(failure(), reset_failure=detail)) == failure()


@pytest.mark.parametrize('debug', [False, True])
def test_recovery_cause_survives_normal_log_and_rotation_without_private_text(tmp_path, debug):
    expected = dict(failure(), reset_failure=reset_failure(), terminal_failure_code=6)
    supplied = dict(expected, reset_failure=reset_failure(private='PRIVATE_EXCEPTION'))
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            segment_bytes=1, total_bytes=16384, debug_mode=debug,
            header=lambda *_args, **_kwargs: dict(kind='log_header', data={})) as journal:
        journal.write('native_hook_request_failed', dict(op='queue_reset', runtime_failure=supplied))
        journal.write('native_source_diagnostics', dict(version=1, pid=1,
            process_created_filetime=2, queue_epoch=9,
            recovery=dict(transport_attempts=0, transport_successes=0,
                transport_failures=0, transport_retries=0, queue_attempts=9,
                queue_successes=8, queue_failures=1, queue_retries=0),
            last_runtime_failure=supplied))
        journal.write('capture_retry', dict(error_type='CaptureRetry'))
    rows = [json.loads(line) for path in sorted(tmp_path.glob('wpf-*.jsonl'))
            for line in path.read_text(encoding='utf-8').splitlines()]
    failed, = [row for row in rows if row['kind'] == 'native_hook_request_failed']
    assert failed['data']['runtime_failure'] == expected
    checkpoint, = [row for row in rows if row['kind'] == 'native_source_diagnostics_checkpoint']
    assert checkpoint['data']['last_runtime_failure'] == expected
    assert 'PRIVATE_EXCEPTION' not in json.dumps(rows)
