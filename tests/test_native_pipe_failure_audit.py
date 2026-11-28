"""Finite native pipe diagnostics never carry arbitrary error text."""
import json

import pytest

from capture_cli import json_value
from desktop_audit import DesktopCaptureJournal
from metrics import (NATIVE_PIPE_FAILURE_REASONS, NATIVE_PIPE_FAILURE_STAGES,
                     sanitize_native_pipe_failure)


def failure():
    return dict(version=1, reason='runtime_error', stage='server', request_id=2**64-1,
                request_bytes=8388608, response_bytes=16777216)


def test_complete_pipe_failure_strips_extra_fields():
    value = failure()
    assert sanitize_native_pipe_failure(dict(value, secret='C:/private/token')) == value


@pytest.mark.parametrize('reason', sorted(NATIVE_PIPE_FAILURE_REASONS))
def test_declared_categories_and_zero_counters(reason):
    for stage in NATIVE_PIPE_FAILURE_STAGES:
        value = dict(version=1, reason=reason, stage=stage, request_id=0,
                     request_bytes=0, response_bytes=0)
        assert sanitize_native_pipe_failure(value) == value


@pytest.mark.parametrize('key,value', [
    ('version', True), ('version', 2), ('reason', 'C:/private/token'),
    ('stage', 'private'), ('request_id', True), ('request_id', -1),
    ('request_id', 2**64), ('request_bytes', True), ('request_bytes', 8388609),
    ('response_bytes', -1), ('response_bytes', 16777217), ('response_bytes', '12'),
])
def test_invalid_pipe_failure_is_rejected_as_a_whole(key, value):
    data = failure()
    data[key] = value
    assert sanitize_native_pipe_failure(data) is None


@pytest.mark.parametrize('key', tuple(failure()))
def test_incomplete_pipe_failure_is_rejected(key):
    data = failure()
    del data[key]
    assert sanitize_native_pipe_failure(data) is None


@pytest.mark.parametrize('debug', [False, True])
@pytest.mark.parametrize('valid', [False, True])
def test_normal_and_detailed_journal_sanitize_pipe_failure(tmp_path, debug, valid):
    data = failure()
    if not valid:
        data['request_id'] = 'C:/private/token'
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            header=lambda source, **kwargs: dict(kind='log_header', data=kwargs),
            debug_mode=debug) as journal:
        journal.write('native_hook_request_failed', dict(op='mark', error_type='RuntimeError',
            native_pipe_failure=dict(data, secret='C:/private/token')))
    log, = tmp_path.glob('wpf-*.jsonl')
    text = log.read_text(encoding='utf-8')
    assert 'C:/private' not in text and 'secret' not in text
    record = next(row for row in map(json.loads, text.splitlines())
                  if row['kind'] == 'native_hook_request_failed')
    assert record['data'].get('native_pipe_failure') == (failure() if valid else None)


def runtime_failure():
    return dict(version=1, stage=10, cause=4, json_exception_id=599,
                record=dict(ticket=str(2**64-1), hook_id=511, edge=1),
                script_lines=[dict(source=3, line=1000000)])


def test_runtime_failure_strips_all_extra_text_and_accepts_null_record():
    from metrics import sanitize_native_runtime_failure
    data = runtime_failure()
    data['record']['secret'] = 'C:/private/token'
    data['script_lines'][0]['text'] = 'secret'
    assert sanitize_native_runtime_failure(dict(data, path='C:/private')) == runtime_failure()
    assert sanitize_native_runtime_failure(dict(runtime_failure(), record=None, script_lines=[])) is not None


@pytest.mark.parametrize('key,value', [
    ('version', True), ('stage', True), ('stage', 0), ('stage', 11),
    ('cause', True), ('cause', 5), ('json_exception_id', True),
    ('json_exception_id', 99), ('json_exception_id', 600),
    ('record', {}), ('record', dict(ticket='01', hook_id=0, edge=0)),
    ('record', dict(ticket=str(2**64), hook_id=0, edge=0)),
    ('record', dict(ticket='0', hook_id=True, edge=0)),
    ('record', dict(ticket='0', hook_id=512, edge=0)),
    ('record', dict(ticket='0', hook_id=0, edge=True)),
    ('script_lines', [dict(source=True, line=1)]),
    ('script_lines', [dict(source=1, line=0)]),
    ('script_lines', [dict(source=1, line=1)] * 4),
    ('script_lines', 'C:/private/token'),
])
def test_invalid_runtime_failure_rejected_whole(key, value):
    from metrics import sanitize_native_runtime_failure
    data = runtime_failure()
    data[key] = value
    assert sanitize_native_runtime_failure(data) is None


@pytest.mark.parametrize('key', tuple(runtime_failure()))
def test_incomplete_runtime_failure_rejected(key):
    from metrics import sanitize_native_runtime_failure
    data = runtime_failure()
    del data[key]
    assert sanitize_native_runtime_failure(data) is None


@pytest.mark.parametrize('debug', [False, True])
def test_runtime_sidecar_normal_debug_privacy(tmp_path, debug):
    data = runtime_failure()
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail,
            header=lambda source, **kwargs: dict(kind='log_header', data=kwargs),
            debug_mode=debug) as journal:
        journal.write('native_hook_request_failed', dict(op='mark', runtime_failure=dict(data, secret='C:/private')))
        journal.write('native_hook_request_failed', dict(op='read', runtime_failure=dict(data, stage='C:/private')))
    log, = tmp_path.glob('wpf-*.jsonl')
    text = log.read_text(encoding='utf-8')
    assert 'C:/private' not in text and 'secret' not in text
    rows = [r['data'] for r in map(json.loads, text.splitlines()) if r['kind'] == 'native_hook_request_failed']
    assert rows[0]['runtime_failure'] == data and 'runtime_failure' not in rows[1]
