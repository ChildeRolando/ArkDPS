"""Repeated host failures remain bounded but visible across later rounds."""
import json

import pytest

from capture_cli import json_value
from desktop_audit import DesktopCaptureJournal


def payload(reason='partial_prefix_event'):
    return dict(error_type='StreamGap', code='host_gap_source_preserved',
        stream_gap_failure=dict(version=1, reason=reason, stage='acquire', frames=[
            dict(module='event_probe', function='verified_partial_scope_prefix', line=1363)]))


def records(path):
    return [row for file in sorted(path.glob('wpf-*.jsonl'))
            for row in map(json.loads, file.read_text(encoding='utf8').splitlines())]


def journal(path, debug=False):
    return DesktopCaptureJournal(path, encoder=json_value, warn=pytest.fail,
        header=lambda source, **kwargs: dict(kind='log_header', data=kwargs), debug_mode=debug)


def test_same_capture_error_reappears_after_monotonic_expiry(tmp_path, monkeypatch):
    now = [0.]
    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: now[0])
    value = payload()
    with journal(tmp_path) as log:
        for at in (0., 1., 100.):
            now[0] = at
            log.write('capture_error', value)
    failures = [r for r in records(tmp_path) if r['kind'] == 'capture_error']
    assert len(failures) == 2
    assert all(r['data']['stream_gap_failure'] == value['stream_gap_failure'] for r in failures)


def test_new_payload_immediate_and_other_repeat_rules_unchanged(tmp_path, monkeypatch):
    now = [0.]
    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: now[0])
    with journal(tmp_path) as log:
        log.write('capture_error', payload())
        log.write('capture_retry', dict(error_type='CaptureRetry', code='observer_retry'))
        now[0] = 1.
        log.write('capture_error', payload('successor_tail'))
        now[0] = 100.
        log.write('capture_retry', dict(error_type='CaptureRetry', code='observer_retry'))
    rows = records(tmp_path)
    assert sum(r['kind'] == 'capture_error' for r in rows) == 2
    assert sum(r['kind'] == 'capture_retry' for r in rows) == 1


@pytest.mark.parametrize('debug', [False, True])
def test_typed_private_diagnostics_stay_sanitized_in_both_modes(tmp_path, debug):
    with journal(tmp_path, debug) as log:
        value = payload()
        value['window_failure'] = dict(stage='guarded_events', before=dict(frame='C:/private/token'))
        log.write('capture_error', value)
    text = ''.join(json.dumps(r) for r in records(tmp_path))
    assert 'C:/private' not in text
    row = next(r for r in records(tmp_path) if r['kind'] == 'capture_error')
    assert row['data']['stream_gap_failure'] == value['stream_gap_failure']


@pytest.mark.parametrize('debug', [False, True])
def test_independent_window_has_bounded_shared_journal_schema(tmp_path, debug):
    window = dict(attempts=1, clock=1, counters=1, with_game_flow=1,
                  window_us=123, optional_us=21, reads=150, optional_reads=31)
    with journal(tmp_path, debug) as log:
        for sample in [dict(window, address='private'), dict(window, reads=True),
                       dict(window, clock=2), dict(window, optional_us=200), dict(private='private')]:
            log.write('capture_retry', dict(error_type='CaptureRetry', code='native_clock_busy',
                                            native_window=sample))
            log.write('capture_health', dict(phase='stale', code='native_clock_busy',
                                             retry_count=1, native_window=sample))
    for kind in ('capture_retry', 'capture_health'):
        rows = [r['data'] for r in records(tmp_path) if r['kind'] == kind]
        assert 'private' not in str(rows)
        assert [v['native_window'] for v in rows if 'native_window' in v] == [window]


def test_detailed_mode_keeps_original_per_call_detail(tmp_path, monkeypatch):
    now = [0.]
    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: now[0])
    with journal(tmp_path, True) as log:
        for at in (0., 1., 100.):
            now[0] = at
            log.write('capture_error', payload())
    assert sum(r['kind'] == 'capture_error' for r in records(tmp_path)) == 3
