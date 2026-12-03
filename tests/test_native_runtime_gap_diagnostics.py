"""Replay rejection evidence survives transport without accepting arbitrary text."""
from copy import deepcopy
import json

import pytest

from desktop_audit import DesktopCaptureJournal
from metrics import sanitize_native_runtime_failure
from capture_cli import json_value


def failure():
    return dict(version=1, stage=6, cause=1, json_exception_id=0,
                record=dict(ticket='18078444', hook_id=1, edge=0), script_lines=[])


def test_native_first_fault_is_retained_without_arbitrary_values():
    first = dict(site=1, reason=8, checkpoint=2, field_id=-1, owned_status=0, vm_failure=True)
    expected = dict(failure(), first_fault=first, vm_failure=True)
    supplied = dict(expected, first_fault=dict(first, private='discarded'))
    assert sanitize_native_runtime_failure(supplied) == expected


@pytest.mark.parametrize('terminal', [1, 5, 6, 7, 8, 9, 14])
def test_first_cause_and_later_terminal_fault_are_both_retained(terminal):
    data = dict(failure(), native_failure_code=12, terminal_failure_code=terminal)
    assert sanitize_native_runtime_failure(data) == data


@pytest.mark.parametrize('terminal', [True, 0, 2, 3, 4, 10, 11, 12, 13, 15])
def test_recoverable_or_invalid_code_cannot_be_a_terminal_fault(terminal):
    data = dict(failure(), native_failure_code=14)
    assert sanitize_native_runtime_failure(dict(data, terminal_failure_code=terminal)) == data


@pytest.mark.parametrize('key,value', [
    ('site', True), ('site', 0), ('site', 4), ('reason', -1), ('reason', 32),
    ('checkpoint', False), ('checkpoint', 65536), ('field_id', -2), ('field_id', 65536),
    ('owned_status', 11), ('vm_failure', 1),
])
def test_invalid_native_first_fault_keeps_base_diagnostic(key, value):
    first = dict(site=1, reason=8, checkpoint=2, field_id=-1, owned_status=0, vm_failure=False)
    first[key] = value
    assert sanitize_native_runtime_failure(dict(failure(), first_fault=first)) == failure()


def gap():
    return dict(version=1, ticket='18078444', hook_id=1, edge=0, role=65535,
                checkpoint=65535, field_id=-1, gap_count=16,
                metadata_read_size=1048576, codes=[0, 30, 31], frames=[[1, 1], [2, 999999]])


def test_old_runtime_diagnostic_is_unchanged():
    assert sanitize_native_runtime_failure(failure()) == failure()


@pytest.mark.parametrize('kind', [1, 2])
def test_native_vm_exception_identity_is_optional_and_finite(kind):
    data = dict(failure(), cause=3, vm_failure=True, vm_exception_kind=kind)
    assert sanitize_native_runtime_failure(data) == data


@pytest.mark.parametrize('kind', [True, False, 0, 3, -1, 1.0, '1', None, {}, []])
def test_invalid_vm_exception_identity_keeps_only_existing_diagnostic(kind):
    assert sanitize_native_runtime_failure(dict(failure(), vm_exception_kind=kind)) == failure()


@pytest.mark.parametrize('memory', [0, 512 * 1024**2, 2**64 - 1])
def test_native_vm_memory_count_is_uint64_at_a_verified_exception_identity(memory):
    data = dict(failure(), cause=3, vm_exception_kind=1, vm_memory_bytes=memory)
    assert sanitize_native_runtime_failure(data) == data


@pytest.mark.parametrize('memory', [True, False, -1, 2**64, 1.0, '1', None])
def test_invalid_native_vm_memory_count_does_not_replace_exception_identity(memory):
    data = dict(failure(), vm_exception_kind=2)
    assert sanitize_native_runtime_failure(dict(data, vm_memory_bytes=memory)) == data


@pytest.mark.parametrize('kind', [None, True, 0, 3])
def test_vm_memory_count_without_valid_native_identity_is_not_resource_evidence(kind):
    assert sanitize_native_runtime_failure(dict(failure(), vm_exception_kind=kind,
        vm_memory_bytes=123456)) == failure()


@pytest.mark.parametrize('debug', [False, True])
@pytest.mark.parametrize('kind', [1, 2])
@pytest.mark.parametrize('event', ['native_hook_request_failed', 'native_replay_recovery_required'])
def test_native_vm_exception_identity_survives_both_journal_modes(tmp_path, debug, kind, event):
    expected = dict(failure(), cause=3, vm_exception_kind=kind, vm_memory_bytes=123456)
    data = dict(expected, raw_error='PRIVATE_VM_EXCEPTION_TEXT')
    payload = dict(runtime_failure=data)
    if event == 'native_replay_recovery_required':
        payload['generation'] = 1
    else:
        payload['op'] = 'mark'
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            header=lambda source, **kwargs: dict(kind='log_header', data=kwargs),
            debug_mode=debug) as journal:
        journal.write(event, payload)
    log, = tmp_path.glob('wpf-*.jsonl')
    text = log.read_text(encoding='utf-8')
    row, = [row for row in map(json.loads, text.splitlines()) if row['kind'] == event]
    assert row['data']['runtime_failure'] == expected
    assert 'PRIVATE_VM_EXCEPTION_TEXT' not in text


@pytest.mark.parametrize('cause,kind', [(1, 0), (1, 1), (3, 2)])
def test_optional_finite_diagnostics_retained(cause, kind):
    data = dict(failure(), cause=cause, exception_kind=kind, native_failure_code=6,
                replay_gap=gap())
    assert sanitize_native_runtime_failure(data) == data


@pytest.mark.parametrize('step', [1, 2, 3, 4])
def test_replay_substep_survives_diagnostic_filter(step):
    data = dict(failure(), replay_step=step)
    assert sanitize_native_runtime_failure(data) == data


@pytest.mark.parametrize('step', [True, 0, 5, 'private'])
def test_invalid_replay_substep_does_not_enter_diagnostic(step):
    assert sanitize_native_runtime_failure(dict(failure(), replay_step=step)) == failure()


@pytest.mark.parametrize('label,retained', [
    ('Character.OnSkillFinish', True), ('Enemy.OnFinish', True),
    ('PRIVATE_PATH_AND_TOKEN', False), ('Character.OnSkillFinish\nPRIVATE', False),
    (None, False), (1, False),
])
def test_runtime_hook_name_uses_the_finite_label_set(label, retained):
    expected = failure()
    if retained:
        expected['record']['hook'] = label
    data = failure()
    data['record']['hook'] = label
    assert sanitize_native_runtime_failure(data) == expected


@pytest.mark.parametrize('key,value', [
    ('version', True), ('version', 2), ('ticket', '018078444'),
    ('ticket', str(2**64)), ('ticket', 18078444), ('hook_id', True),
    ('hook_id', 2), ('edge', True), ('edge', 1), ('role', -1), ('role', 65536),
    ('checkpoint', False), ('checkpoint', 65536), ('field_id', -2),
    ('field_id', 65536), ('gap_count', 0), ('gap_count', 17),
    ('metadata_read_size', 1048577), ('codes', []), ('codes', [True]),
    ('codes', [32]), ('codes', [0] * 17), ('codes', 'private'),
    ('frames', [[0, 1]]), ('frames', [[1, 0]]), ('frames', [[2, 1000000]]),
    ('frames', [[True, 1]]), ('frames', [[1, True]]), ('frames', [[1, 1, 'secret']]),
    ('frames', [[1, 1]] * 4), ('frames', 'private'),
])
def test_invalid_optional_gap_does_not_erase_base_failure(key, value):
    detail = gap()
    detail[key] = value
    assert sanitize_native_runtime_failure(dict(failure(), replay_gap=detail)) == failure()


@pytest.mark.parametrize('key', tuple(gap()))
def test_partial_gap_is_not_published(key):
    detail = gap()
    del detail[key]
    assert sanitize_native_runtime_failure(dict(failure(), replay_gap=detail)) == failure()


@pytest.mark.parametrize('key,value', [
    ('exception_kind', True), ('exception_kind', -1), ('exception_kind', 3),
    ('exception_kind', 2), ('native_failure_code', False),
    ('native_failure_code', 0), ('native_failure_code', 15),
])
def test_invalid_optional_category_does_not_erase_base_failure(key, value):
    assert sanitize_native_runtime_failure(dict(failure(), **{key: value})) == failure()


def test_replay_gap_requires_current_record_and_copies_owned_lists():
    data = dict(failure(), replay_gap=gap())
    result = sanitize_native_runtime_failure(data)
    data['replay_gap']['codes'].append(5)
    data['replay_gap']['frames'][0][0] = 2
    assert result['replay_gap'] == gap()
    assert 'replay_gap' not in sanitize_native_runtime_failure(dict(data, record=None))


@pytest.mark.parametrize('debug', [False, True])
def test_finite_gap_survives_normal_and_debug_capture_without_message(tmp_path, debug):
    expected = dict(failure(), exception_kind=0, native_failure_code=6, replay_gap=gap())
    data = deepcopy(expected)
    data['message'] = 'PRIVATE_PATH_AND_TOKEN'
    data['replay_gap']['secret'] = 'PRIVATE_PATH_AND_TOKEN'
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            header=lambda source, **kwargs: dict(kind='log_header', data=kwargs),
            debug_mode=debug) as journal:
        journal.write('native_hook_request_failed', dict(op='mark', runtime_failure=data))
    log, = tmp_path.glob('wpf-*.jsonl')
    text = log.read_text(encoding='utf-8')
    assert 'PRIVATE_PATH_AND_TOKEN' not in text
    row, = [r for r in map(json.loads, text.splitlines()) if r['kind'] == 'native_hook_request_failed']
    assert row['data']['runtime_failure'] == expected


@pytest.mark.parametrize('debug', [False, True])
def test_replay_recovery_first_cause_survives_normal_and_debug_journal(tmp_path, debug):
    expected = dict(failure(), cause=3, replay_step=3)
    expected['record']['hook'] = 'Character.OnSkillFinish'
    data = deepcopy(expected)
    data['message'] = 'PRIVATE_PATH_AND_TOKEN'
    data['record']['address'] = 'PRIVATE_PATH_AND_TOKEN'
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            header=lambda source, **kwargs: dict(kind='log_header', data=kwargs),
            debug_mode=debug) as journal:
        journal.write('native_replay_recovery_required', dict(
            generation=7, runtime_failure=data, message='PRIVATE_PATH_AND_TOKEN'))
    log, = tmp_path.glob('wpf-*.jsonl')
    text = log.read_text(encoding='utf-8')
    assert 'PRIVATE_PATH_AND_TOKEN' not in text
    row, = [r for r in map(json.loads, text.splitlines())
            if r['kind'] == 'native_replay_recovery_required']
    assert row['data']['generation'] == 7
    assert row['data']['runtime_failure'] == expected
    assert set(row['data']) <= {'generation', 'runtime_failure', 'utc'}


@pytest.mark.parametrize('debug', [False, True])
@pytest.mark.parametrize('generation', [True, 0, 2**53, 'PRIVATE_PATH_AND_TOKEN'])
def test_replay_recovery_rejects_invalid_generation(tmp_path, debug, generation):
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            header=lambda source, **kwargs: dict(kind='log_header', data=kwargs),
            debug_mode=debug) as journal:
        journal.write('native_replay_recovery_required', dict(generation=generation,
                                                            runtime_failure=failure()))
    for log in tmp_path.glob('wpf-*.jsonl'):
        assert all(row['kind'] != 'native_replay_recovery_required'
                   for row in map(json.loads, log.read_text(encoding='utf-8').splitlines()))
