"""Closed callbacks with no output do not create an unread event prefix."""
from copy import deepcopy
from dataclasses import asdict
import pytest
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from test_autochess_scope_end import OwnedScopeEnd, old_local
from test_pc_serial_clock_reset_end import reset_native_clock


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_closed_no_output_callback_retires_at_original_accepted_watermark(platform):
    case = OwnedScopeEnd(platform, phase=4)
    source = case.fixture
    commits = list(source.commits)
    accepted_time = source.runtime.sessions.latest_sample.get('captured_monotonic')
    case.extra_epoch += 1
    successor, archive = case.finish(phase=7)
    assert archive['event_status'] == 'finished'
    assert archive['statistics']['game_time'] == archive['last_sample']['game_time'] == 1
    assert old_local(archive)['observed_damage'] == 300
    assert source.commits == commits
    assert archive['last_sample'].get('captured_monotonic') == accepted_time
    replay = BattleSessions(successor.feed)
    for row in case.records:
        assert replay.consume(observation_from_json(asdict(row)))
    assert replay.pop_archives()[0] == archive


def test_closed_no_output_callback_before_real_pc_clock_reset_preserves_old_complete_scope():
    case = OwnedScopeEnd('native_pc', phase=4, mode='all')
    source = case.fixture
    case.extra_epoch += 1
    reset_native_clock(case)
    assert source.poll().kind == 'sample'
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert archive['statistics']['game_time'] == 1
    assert old_local(archive)['observed_damage'] == 300
    case.advance(.5, amount=75)
    source.poll()
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


@pytest.mark.parametrize('kind', ['successor_pc', 'successor_android', 'reset_pc'])
@pytest.mark.parametrize('fault', ['regressed_after_epoch', 'regressed_epoch', 'boolean_epoch',
    'unread_sequence', 'active', 'active_hooks', 'quality', 'identity', 'generation',
    'missing_before', 'missing_after'])
def test_activity_advance_never_replaces_closed_identity_quality_and_prefix(kind, fault):
    platform = 'android' if kind == 'successor_android' else 'native_pc'
    case = OwnedScopeEnd(platform, phase=4)
    source = case.fixture
    case.extra_epoch += 2
    if kind == 'reset_pc':
        reset_native_clock(case)
    else:
        case.advance(1.5, phase=7)
    observation = source.runtime._acquire(getattr(source, 'collector', source), source.observer)
    sessions = source.runtime.sessions
    stream = sessions.adapter.event_stream
    checked = sessions._clock_reset_matches_watermark if kind == 'reset_pc' else sessions._autochess_successor_matches_watermark
    assert checked(observation, stream) is True
    evidence = observation.round_reset if kind == 'reset_pc' else observation.autochess_successor
    after = evidence['after']
    if fault == 'regressed_after_epoch':
        after['epoch'] = evidence['before']['epoch'] - 1
    elif fault == 'regressed_epoch':
        evidence['before']['epoch'] = after['epoch'] = sessions._last_event_mark['epoch'] - 1
    elif fault == 'boolean_epoch':
        evidence['before']['epoch'] = after['epoch'] = True
    elif fault == 'unread_sequence':
        evidence['sequence'] += 1
    elif fault == 'active':
        after['active'] = 1
    elif fault == 'active_hooks':
        after['active_hooks'] = ['owned_pending']
    elif fault == 'quality':
        after['skill_unknown'] = not after['skill_unknown']
    elif fault == 'identity':
        after['native_identity'] = dict(after['native_identity'], controller='0x999999')
    elif fault == 'missing_before':
        evidence['before'] = None
    elif fault == 'missing_after':
        evidence['after'] = None
    else:
        after['native_generation'] += 1
    cursor, sequence = list(source.commits), stream.sequence
    assert checked(observation, stream) is False
    assert source.commits == cursor and stream.sequence == sequence


@pytest.mark.parametrize('kind', ['successor_pc', 'successor_android', 'reset_pc'])
def test_completed_callback_between_marks_is_not_an_open_callback(kind):
    """Retain the former open_epoch input: active/quality/sequence stay closed."""
    platform = 'android' if kind == 'successor_android' else 'native_pc'
    case = OwnedScopeEnd(platform, phase=4)
    source = case.fixture
    case.extra_epoch += 2
    if kind == 'reset_pc':
        reset_native_clock(case)
    else:
        case.advance(1.5, phase=7)
    observation = source.runtime._acquire(getattr(source, 'collector', source), source.observer)
    sessions = source.runtime.sessions
    stream = sessions.adapter.event_stream
    evidence = observation.round_reset if kind == 'reset_pc' else observation.autochess_successor
    evidence['after']['epoch'] += 1
    checked = sessions._clock_reset_matches_watermark if kind == 'reset_pc' else sessions._autochess_successor_matches_watermark
    cursor, sequence = list(source.commits), stream.sequence
    assert checked(observation, stream) is True
    assert source.commits == cursor and stream.sequence == sequence
