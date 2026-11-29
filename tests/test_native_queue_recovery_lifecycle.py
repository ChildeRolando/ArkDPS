import json

import pytest

from battle_history import BattleHistory
from capture_battles import _replay_capture_segment, replay_product
from capture_cli import json_value
from event_capture import CaptureRetry
from event_probe import ObserverReadRetry, probe_cursor_lifetime, reset_probe_cursor
from test_postcommit_feature_recovery import owned_session


def test_accepted_owned_ack_is_retried_before_a_later_sample(tmp_path):
    source, session, observer, pipe = owned_session(tmp_path)
    source.advance(0)
    session.read()
    source.advance(1)
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    original_commit = observer.commit_events
    observer.commit_events = lambda sequence: False
    session.read()
    assert session.runtime._pending_event_ack[1] == 1

    trace = []
    original_request = pipe.request
    def request(operation, **arguments):
        trace.append(operation)
        return original_request(operation, **arguments)

    def commit(sequence):
        trace.append(('ack', sequence))
        return original_commit(sequence)

    observer.can_retry_owned_ack = lambda sequence: sequence == 1
    observer.commit_events, pipe.request = commit, request
    source.advance(2)
    result = session.read()
    assert trace[:2] == [('ack', 1), 'mark']
    assert result['multiplayer']['players'][2]['observed_damage'] == 75
    assert session.runtime._pending_event_ack is None


def test_queue_reset_archives_accepted_prefix_and_reopens_same_game_scope(tmp_path):
    journal = []
    history = BattleHistory(tmp_path / 'history')
    source, session, observer, _ = owned_session(tmp_path, history=history,
        audit=lambda kind, data: journal.append((kind, data)))
    session.audit('lifecycle_header', {'feed': session.runtime.feed.id})
    source.advance(0)
    first = session.read()
    source.advance(1)
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    commit = observer.commit_events
    observer.commit_events = lambda sequence: False
    assert session.read()['multiplayer']['players'][2]['observed_damage'] == 75
    assert session.runtime._pending_event_ack[1] == 1
    old_sessions = session.runtime.sessions
    old_cursor = probe_cursor_lifetime(observer)

    source.advance(2)
    source.advance(2, [source.scoped_hit(2, 3, 450)])
    observer.queue_recovery_generation = 1
    attempts = []

    def queue_reset():
        attempts.append(1)
        assert source.commits == [0]
        assert probe_cursor_lifetime(observer) is old_cursor
        assert source.sequence == 2
        if len(attempts) == 1:
            raise ObserverReadRetry('原生写入尚未排空')
        source.queue.clear()
        reset_probe_cursor(observer)
        observer._committed_sequence = observer._acknowledged_sequence = source.sequence
        observer.queue_recovery_generation = None
        observer.commit_events = commit
        return dict(version=1, generation=2, sequence=source.sequence)

    observer.recover_event_queue = queue_reset
    with pytest.raises(CaptureRetry, match='原生写入尚未排空'):
        session.read()
    assert session.runtime.sessions is old_sessions and session.observer is observer
    assert not history.list_recent().records
    with pytest.raises(CaptureRetry, match='事件队列已恢复'):
        session.read()
    assert session.observer is observer and source.commits == [0]
    assert session.runtime._pending_event_ack is None
    record, = history.list_recent().records
    assert record.to_dict()['metadata']['capture_segment'] == {
        'reason': 'native_event_queue_reset', 'complete': False}
    assert record.to_dict()['last_sample']['multiplayer']['players'][2]['observed_damage'] == 75

    handoff, = [data for kind, data in journal if kind == 'event_capture_segment']
    assert handoff['queue_reset'] == dict(version=1, generation=2, sequence=2)
    replay_segment = _replay_capture_segment(old_sessions, handoff, {old_sessions.feed_id})
    assert replay_segment.feed_id == session.runtime.feed.id
    with pytest.raises(ValueError, match='invalid capture segment handoff'):
        _replay_capture_segment(old_sessions, dict(handoff, queue_reset={'version': 1}), {old_sessions.feed_id})

    observer.read_round_start_range = lambda after, through: source.batch(through)
    source.advance(3)
    source.advance(3, [source.scoped_hit(3, 3, 20)])
    reopened = session.read()
    assert reopened['battle_identity'] == first['battle_identity']
    player = reopened['multiplayer']['players'][2]
    assert player['observed_damage'] == 20 and player['coverage_complete'] is False
    assert source.commits == [0, 3]

    session.audit('lifecycle_summary', session.runtime.sessions.live())
    replayed = replay_product(json.dumps({'kind': kind, 'data': data}, default=json_value)
                              for kind, data in journal)
    assert replayed['archives'] == 1
    assert replayed['last_state']['statistics'] == session.runtime.sessions.live()['statistics']
