"""Failure-only partial-prefix diagnostics use held facts, never live reads."""
from copy import deepcopy
import json

import pytest

import event_probe as probe
from event_stream import StreamGap
from event_observer import ObserverStatus
from test_retained_partial_scope_prefix import acquired


CONDITIONS = (
    'record_shape', 'sequence', 'frame_type', 'frame_before_previous', 'frame_after_window',
    'time_type', 'time_before_previous', 'time_after_window', 'same_frame_previous_time',
    'same_frame_window_time', 'scope_stamp_invalid', 'scope_identity', 'collection_mode')


def held_case(monkeypatch, condition=None):
    source, sample, _, evidence = acquired(monkeypatch)
    page = evidence['partial_scope_prefix']['pages'][0]
    events = page['batch']['events']
    second = deepcopy(events[0])
    second.update(sequence=3, frame=55, game_time=1.8)
    second['native_autochess_scope'].update(frame=55, game_time=1.8)
    events.append(second)
    evidence['sequence'] = page['through'] = 3
    for point in (evidence['before'], evidence['after'], evidence['drain'], page['batch']):
        point['sequence'] = 3
    evidence['drain']['events'] = deepcopy(events)
    if condition == 'record_shape':
        events[1] = 'PRIVATE_RECORD'
    elif condition == 'sequence':
        second['sequence'] = True
    elif condition == 'frame_type':
        second['frame'] = True
    elif condition == 'frame_before_previous':
        second['frame'] = 50
    elif condition == 'frame_after_window':
        second['frame'] = 61
    elif condition == 'time_type':
        second['game_time'] = True
    elif condition == 'time_before_previous':
        second['game_time'] = 1.6
    elif condition == 'time_after_window':
        second['game_time'] = 2.1
    elif condition == 'same_frame_previous_time':
        second['frame'] = 51
        second['native_autochess_scope']['frame'] = 51
    elif condition == 'same_frame_window_time':
        second['frame'] = 60
        second['native_autochess_scope']['frame'] = 60
    elif condition == 'scope_stamp_invalid':
        second['native_autochess_scope']['protocol_version'] = 2
    elif condition == 'scope_identity':
        second['native_autochess_scope']['scope_key'] = 'PRIVATE_SCOPE_ROOT_UID'
    elif condition == 'collection_mode':
        second['native_autochess_scope']['collection_mode'] = 'local'
    return source, sample, evidence


def rejected(sample, evidence):
    with pytest.raises(StreamGap, match='^retained partial event has a different sequence/scope/clock$') as caught:
        probe.verified_partial_scope_prefix(sample, evidence, previous_sequence=1)
    return caught.value, probe.stream_gap_failure_context(caught.value, 'acquire')


@pytest.mark.parametrize('condition', CONDITIONS)
@pytest.mark.parametrize('debug', [False, True])
def test_each_real_or_rejection_keeps_reason_no_ack_and_journals_child(monkeypatch, tmp_path, condition, debug):
    from capture_cli import json_value
    from desktop_audit import DesktopCaptureJournal

    source, sample, evidence = held_case(monkeypatch, condition)
    observer_status = getattr(source.observer, 'status', None)
    error, detail = rejected(sample, evidence)
    child = detail['partial_prefix']
    assert detail['reason'] == 'partial_prefix_event'
    assert child == error.partial_prefix_failure
    assert child['condition'] == condition
    assert child['record_index'] == 1 and child['record_count'] == 2
    assert child['expected_sequence'] == 3 and child['after'] == 1 and child['through'] == 3
    assert child['actual_sequence'] == (None if condition in ('record_shape', 'sequence') else 3)
    assert child['points']['previous'] == dict(frame=51, game_time=1.7)
    assert child['points']['sample_projected'] == dict(frame=60, game_time=2)
    assert child['points']['independent_anchor'] == dict(frame=60, game_time=2)
    assert child['points']['before'] == child['points']['after'] == dict(frame=60, game_time=2)
    assert child['event_kind'] == ('unknown' if condition == 'record_shape' else 'damage_settlement')
    if condition == 'scope_identity':
        assert child['scope']['scope_valid'] is True
        assert child['scope']['scope_key_matches'] is False
        assert child['scope']['phase_matches'] is child['scope']['round_matches'] is True
    assert source.commits == [0, 1]
    assert source.runtime.sessions.adapter.event_stream.sequence == 1
    assert getattr(source.observer, 'status', None) is observer_status
    with DesktopCaptureJournal(tmp_path, encoder=json_value, warn=pytest.fail, debug_mode=debug,
            header=lambda *a, **kw: dict(kind='log_header', data={})) as journal:
        journal.write('capture_error', dict(error_type='StreamGap', stream_gap_failure=detail))
    rows = [json.loads(line) for line in next(tmp_path.glob('wpf-*.jsonl')).read_text(encoding='utf-8').splitlines()]
    assert rows[1]['data']['stream_gap_failure'] == detail
    assert 'PRIVATE_' not in json.dumps(rows)


def test_success_never_builds_diagnostic_and_still_replays_same_facts(monkeypatch):
    source, sample, evidence = held_case(monkeypatch)
    original = deepcopy(evidence)
    monkeypatch.setattr(probe, '_annotate_partial_prefix_failure', lambda *a, **kw: pytest.fail('success emitted diagnostic'))
    result = probe.verified_partial_scope_prefix(sample, evidence, previous_sequence=1)
    assert [event['sequence'] for event in result['events']] == [2, 3]
    assert evidence == original and source.commits == [0, 1]


@pytest.mark.parametrize('fault', ['stamp_frame', 'stamp_time', 'missing', 'unknown', 'invalid'])
def test_scope_internal_clock_and_absence_are_distinct_owned_flags(monkeypatch, fault):
    _, sample, evidence = held_case(monkeypatch)
    record = evidence['partial_scope_prefix']['pages'][0]['batch']['events'][1]
    if fault == 'stamp_frame':
        record['native_autochess_scope']['frame'] += 1
    elif fault == 'stamp_time':
        record['native_autochess_scope']['game_time'] += .1
    elif fault == 'missing':
        del record['native_autochess_scope']
    elif fault == 'unknown':
        record['native_autochess_scope']['status'] = 'unknown'
    else:
        record['native_autochess_scope'] = 'PRIVATE_INVALID_SCOPE'
    _, detail = rejected(sample, evidence)
    scope = detail['partial_prefix']['scope']
    assert detail['partial_prefix']['condition'] == 'scope_stamp_invalid'
    assert scope['scope_valid'] is False
    if fault == 'stamp_frame':
        assert scope['stamp_frame_matches'] is False and scope['stamp_time_matches'] is True
    elif fault == 'stamp_time':
        assert scope['stamp_frame_matches'] is True and scope['stamp_time_matches'] is False
    else:
        assert scope['stamp_status'] == fault
    assert 'PRIVATE' not in json.dumps(detail)


def test_original_same_frame_rejection_is_not_replaced_by_later_drain_mismatch(monkeypatch):
    source, sample, evidence = held_case(monkeypatch, 'same_frame_previous_time')
    # Remove the unrelated drain mismatch so dropping the actual clock guard
    # would accept this payload: the test must protect that original condition.
    evidence['drain']['events'] = deepcopy(evidence['partial_scope_prefix']['pages'][0]['batch']['events'])
    _, detail = rejected(sample, evidence)
    assert detail['partial_prefix']['condition'] == 'same_frame_previous_time'
    assert source.commits == [0, 1]


def test_invalid_optional_child_never_discards_base_reason_frames_or_old_schema(monkeypatch):
    _, sample, evidence = held_case(monkeypatch, 'scope_identity')
    error, detail = rejected(sample, evidence)
    base = {key: value for key, value in detail.items() if key != 'partial_prefix'}
    assert probe.sanitize_stream_gap_failure(base) == base
    child = detail['partial_prefix']
    bad_children = [None, {}, dict(child, version=True), dict(child, condition='PRIVATE'),
                    dict(child, event_kind='PRIVATE_KIND'), dict(child, private='PRIVATE_VALUE')]
    for key, value in [('record_index', -1), ('actual_sequence', True), ('through', 2**53)]:
        bad_children.append(dict(child, **{key: value}))
    for key, value in [('frame', True), ('frame', -1), ('frame', 2**53), ('game_time', float('nan')),
                       ('game_time', float('inf')), ('game_time', True)]:
        bad = deepcopy(child); bad['points']['record'][key] = value; bad_children.append(bad)
    for key, value in [('scope_valid', 1), ('event_phase', True), ('event_round', 2**31)]:
        bad = deepcopy(child); bad['scope'][key] = value; bad_children.append(bad)
    for bad in bad_children:
        assert probe.sanitize_partial_prefix_failure(bad) is None
        assert probe.sanitize_stream_gap_failure(dict(base, partial_prefix=bad)) == base
        error.partial_prefix_failure = bad
        assert probe.stream_gap_failure_context(error, 'acquire') == base
    assert probe.stream_gap_failure_context(probe.BarrierBusy('typed retry'), 'acquire') is None


def test_missing_previous_or_anchor_stays_null_and_event_kind_is_allowlisted(monkeypatch):
    _, sample, evidence = held_case(monkeypatch)
    record = evidence['partial_scope_prefix']['pages'][0]['batch']['events'][0]
    record['frame'] = True
    record['kind'] = 'PRIVATE_ARBITRARY_KIND'
    sample.pop('autochess_snapshot_anchor')
    _, detail = rejected(sample, evidence)
    child = detail['partial_prefix']
    assert child['record_index'] == 0 and child['event_kind'] == 'unknown'
    assert child['points']['previous'] == child['points']['independent_anchor'] == dict(frame=None, game_time=None)
    assert child['points']['record']['frame'] is None
    assert 'PRIVATE' not in json.dumps(detail)


def test_actual_shared_hp_damage_kind_and_ready_mumu_source_are_retained(monkeypatch):
    source, sample, _, evidence = acquired(monkeypatch, 'mumu')
    record = evidence['partial_scope_prefix']['pages'][0]['batch']['events'][0]
    record['kind'] = 'hp_damage'
    record['native_autochess_scope']['scope_key'] = 'PRIVATE_OLD_SCOPE'
    assert source.observer.status is ObserverStatus.READY
    _, detail = rejected(sample, evidence)
    assert detail['partial_prefix']['event_kind'] == 'hp_damage'
    assert source.observer.status is ObserverStatus.READY
    assert source.commits == [0, 1]
