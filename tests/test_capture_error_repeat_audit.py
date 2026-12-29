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


def test_first_sample_wait_remains_visible_without_claiming_a_stale_clock(tmp_path, monkeypatch):
    now = [0.]
    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: now[0])
    retry = dict(error_type='CaptureRetry', code='observer_retry', before_first_sample=True)
    with journal(tmp_path) as log:
        for at in range(0, 151, 5):
            now[0] = at
            log.write('capture_retry', retry)
        log.write('connected', {})
        log.write('capture_retry', retry)
        log.write('capture_retry', dict(retry, before_first_sample='private'))
    rows = records(tmp_path)
    assert not any(row['kind'] == 'capture_health' for row in rows)
    failures = [row['data'] for row in rows if row['kind'] == 'capture_retry']
    assert 'private' not in str(failures)
    assert [r.get('before_first_sample') for r in failures] == [True] * 7 + [None]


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


@pytest.mark.parametrize('debug', [False, True])
def test_advancing_pc_window_keeps_first_rejected_event_and_periodic_evidence(tmp_path, monkeypatch, debug):
    from event_probe import StreamGap
    from test_retained_partial_scope_prefix import acquired

    source, *_ = acquired(monkeypatch)
    source.queue[0]['native_autochess_scope']['scope_key'] = 'UNRELATED_SCOPE'
    now = [0.]
    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: now[0])
    attempts = []
    with journal(tmp_path, debug) as log:
        for elapsed in (0, 1, 9, 10, 11):
            now[0] = elapsed
            source.advance(2 + elapsed)
            with pytest.raises(StreamGap) as caught:
                source.poll()
            failure = caught.value.stream_gap_failure
            assert failure['partial_prefix']['condition'] == 'scope_identity'
            attempts.append(failure)
            log.write('capture_error', dict(payload(), stream_gap_failure=failure))
    rows = [r['data']['stream_gap_failure'] for r in records(tmp_path) if r['kind'] == 'capture_error']
    assert rows == (attempts if debug else [attempts[0], attempts[3]])
    assert [r['partial_prefix']['points']['after']['frame'] for r in rows] == (
        [60, 90, 330, 360, 390] if debug else [60, 360])
    assert source.commits == [0, 1] and len(source.queue) == 1


def test_rejected_record_and_scope_changes_start_new_errors_even_inside_repeat_period(tmp_path, monkeypatch):
    from test_partial_prefix_failure_context import held_case, rejected

    _, sample, evidence = held_case(monkeypatch, 'scope_identity')
    _, detail = rejected(sample, evidence)
    first = detail['partial_prefix']
    longer = dict(first, through=first['through'] + 1, record_count=first['record_count'] + 1)
    other_round = dict(longer, scope=dict(first['scope'], window_round=100))
    other_event = dict(other_round, expected_sequence=100, actual_sequence=100, after=98)
    other_reason = dict(other_event, condition='scope_stamp_invalid')
    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: 0.)
    with journal(tmp_path) as log:
        for partial in (first, longer, other_round, other_event, other_reason):
            log.write('capture_error', dict(payload(), stream_gap_failure=dict(detail, partial_prefix=partial)))
    assert [r['data']['stream_gap_failure']['partial_prefix'] for r in records(tmp_path)
            if r['kind'] == 'capture_error'] == [first, other_round, other_event, other_reason]


def test_advancing_window_and_handoff_keep_new_generation_and_cursor(tmp_path, monkeypatch):
    from event_probe import annotate_pending_handoff_failure, StreamGap

    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: 0.)
    with journal(tmp_path) as log:
        for frame, generation, successor, cursor in [
                (2, 1, 1, 0), (3, 1, 1, 0), (4, 2, 1, 0), (5, 2, 2, 0), (6, 2, 2, 1)]:
            point = dict(frame=frame, epoch=frame, sequence=frame, native_generation=generation)
            window = dict(stage='guarded_events', cursor=cursor, after=point, guard=dict(before=point))
            gap = payload('pending_handoff_tail')
            gap['stream_gap_failure']['handoff'] = annotate_pending_handoff_failure(
                StreamGap(), 'sequence_changed', 'successor_after', {}, {},
                dict(after=dict(point, native_generation=successor))).handoff_failure
            log.write('capture_error', dict(gap, window_failure=window))
    rows = [r['data'] for r in records(tmp_path) if r['kind'] == 'capture_error']
    assert [r['window_failure']['guard']['before']['frame'] for r in rows] == [2, 4, 5, 6]
    assert [r['stream_gap_failure']['handoff']['points']['successor_after']['frame'] for r in rows] == [2, 4, 5, 6]


@pytest.mark.parametrize('boundary', ['connected', 'observer_ready', 'event_capture_segment'])
def test_repeated_error_does_not_mask_first_failure_after_source_change(tmp_path, monkeypatch, boundary):
    monkeypatch.setattr('desktop_audit.time.monotonic', lambda: 0.)
    with journal(tmp_path) as log:
        log.write('capture_error', payload())
        log.write(boundary, {})
        log.write('capture_error', payload())
    assert sum(row['kind'] == 'capture_error' for row in records(tmp_path)) == 2
