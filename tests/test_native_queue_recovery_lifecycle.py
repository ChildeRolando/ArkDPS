import json

import pytest

from battle_history import BattleHistory
from capture_battles import _replay_capture_segment, replay_product
from capture_cli import json_value
from event_capture import CaptureRetry
from event_probe import ObserverReadRetry, probe_cursor_lifetime, reset_probe_cursor
from event_stream import StreamGap
from native_pc.native_hook_source import NativeHookEventProbe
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
        'reason': 'native_event_queue_reset', 'complete': False,
        'queue_gap': {'after': 1, 'through': 2}}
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
    with pytest.raises(ValueError, match='invalid capture segment queue gap'):
        replay_product(json.dumps({'kind': kind, 'data': dict(data, queue_gap={'after': 0, 'through': 2})
                                  if kind == 'event_capture_segment' else data}, default=json_value)
                       for kind, data in journal)

    legacy_journal = json.loads(json.dumps(journal, default=json_value))
    for kind, data in legacy_journal:
        if kind == 'event_capture_segment':
            data.pop('queue_gap')
        elif kind == 'archive_ready':
            data['metadata']['capture_segment'].pop('queue_gap')
    assert replay_product(json.dumps({'kind': kind, 'data': data}) for kind, data in legacy_journal)['archives'] == 1


@pytest.mark.parametrize('first_page', ['same_scope', 'foreign_event', 'scope_changed'])
def test_consecutive_resets_reconcile_live_history_and_replay(tmp_path, first_page):
    journal = []
    history = BattleHistory(tmp_path / 'history')
    source, session, observer, pipe = owned_session(tmp_path, history=history,
        audit=lambda kind, data: journal.append((kind, data)))
    observer._native_queue_generation = 1
    wire = pipe.request

    def request(operation, **arguments):
        if operation == 'ack':
            sequence = arguments['sequence']
            source.commit(sequence)
            return {'acknowledged': sequence}
        if operation == 'queue_reset':
            source.queue.clear()
            return {'native_queue_reset': dict(version=1, generation=arguments['generation'] + 1,
                                               sequence=source.sequence)}
        return wire(operation, **arguments)

    pipe.request = request
    observer.commit_events = NativeHookEventProbe.commit_events.__get__(observer)
    observer.read_round_start_range = lambda after, through: source.batch(through)
    session.audit('lifecycle_header', {'feed': session.runtime.feed.id})
    source.advance(0)
    original_identity = session.read()['battle_identity']

    for epoch, damage in ((1, 75), (2, 20)):
        accepted = 2 * epoch - 1
        source.advance(accepted)
        source.advance(accepted, [source.scoped_hit(accepted, 3, damage)])
        live = session.read()
        assert live['battle_identity'] == original_identity
        assert live['multiplayer']['players'][2]['observed_damage'] == damage
        floor = accepted + 1
        source.advance(floor)
        source.advance(floor, [source.scoped_hit(floor, 3, 900)])
        observer.queue_recovery_generation = epoch
        cursor = probe_cursor_lifetime(observer)
        with pytest.raises(CaptureRetry, match='事件队列已恢复'):
            session.read()
        assert probe_cursor_lifetime(observer) is not cursor
        assert observer._native_queue_floor == floor and observer._native_queue_generation == epoch + 1
        assert observer._committed_sequence == observer._acknowledged_sequence == accepted

    source.advance(5)
    scope = 'foreign-scope' if first_page == 'foreign_event' else None
    source.advance(5, [source.scoped_hit(5, 3, 30, scope=scope)])
    if first_page == 'scope_changed':
        source.autochess_epoch += 1
    if first_page != 'same_scope':
        with pytest.raises((CaptureRetry, StreamGap)):
            session.read()
        assert [event['sequence'] for event in source.queue] == [5]
    else:
        live = session.read()
        assert live['battle_identity'] == original_identity
        assert live['multiplayer']['players'][2]['observed_damage'] == 30
        assert live['multiplayer']['players'][2]['coverage_complete'] is False
        session.read()
        assert session.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 30
    assert source.commits == ([1, 3, 5] if first_page == 'same_scope' else [1, 3])

    records = {record.to_dict()['metadata']['capture_segment']['queue_gap']['through']: record.to_dict()
               for record in history.list_recent().records}
    archives = {row['metadata']['capture_segment']['queue_gap']['through']: row
                for kind, row in journal if kind == 'archive_ready'}
    assert set(records) == set(archives) == {2, 4}
    for floor, damage in ((2, 75), (4, 20)):
        record = records[floor]
        assert record['metadata']['capture_segment']['queue_gap'] == dict(after=floor - 1, through=floor)
        assert record['last_sample']['multiplayer']['players'][2]['observed_damage'] == damage
        assert record['statistics'] == archives[floor]['statistics']
    session.audit('lifecycle_summary', session.runtime.sessions.live())
    replayed = replay_product(json.dumps({'kind': kind, 'data': data}, default=json_value)
                              for kind, data in journal)
    assert replayed['archives'] == 2
    assert replayed['last_state']['statistics'] == session.runtime.sessions.live()['statistics']
