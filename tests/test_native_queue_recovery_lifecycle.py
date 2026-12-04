import json
from dataclasses import replace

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


def _owned_reset_session(tmp_path):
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
    return source, session, observer, history, journal


@pytest.mark.parametrize('opening_snapshot', [False, True], ids=['direct', 'snapshot-first'])
@pytest.mark.parametrize('first_page', ['same_scope', 'foreign_event', 'scope_changed'])
def test_consecutive_resets_reconcile_live_history_and_replay(tmp_path, monkeypatch, first_page, opening_snapshot):
    source, session, observer, history, journal = _owned_reset_session(tmp_path)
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

    if opening_snapshot:
        source.advance(4.5)
        with monkeypatch.context() as patch:
            patch.setattr(session.runtime.feed, '_drain', lambda *args, **kwargs: None)
            snapshot = session.read()
        assert snapshot['battle_identity'] == original_identity
        assert session.runtime.sessions.adapter.event_stream is None
        assert source.commits == [1, 3]

    baseline_requests = []
    read_baseline = observer.read_baseline

    def record_baseline(sequence):
        baseline_requests.append(sequence)
        return read_baseline(sequence)

    monkeypatch.setattr(observer, 'read_baseline', record_baseline)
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
    assert baseline_requests == []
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
    if first_page == 'same_scope':
        session.runtime.process_changed()
        session._drain_archives()
        recovered, = [record for record in history.list_recent().records
                      if record.battle_id == session.runtime.sessions.battle_id]
        assert recovered.to_dict()['last_sample']['multiplayer']['players'][2]['observed_damage'] == 30
    session.audit('lifecycle_summary', session.runtime.sessions.live())
    replayed = replay_product(json.dumps({'kind': kind, 'data': data}, default=json_value)
                              for kind, data in journal)
    assert replayed['archives'] == 2 + int(first_page == 'same_scope')
    assert replayed['last_state'] == session.runtime.sessions.live()


@pytest.mark.parametrize('later_floors', [(3,), (3, 3, 4)])
def test_resets_without_an_accepted_page_keep_queue_gaps(tmp_path, later_floors):
    source, session, observer, history, journal = _owned_reset_session(tmp_path)
    source.advance(0)
    identity = session.read()['battle_identity']
    source.advance(1)
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    session.read()

    floors = (2, *later_floors)
    for epoch, floor in enumerate(floors, 1):
        source.advance(floor)
        if floor > source.sequence:
            source.advance(floor, [source.scoped_hit(floor, 3, 900)])
        observer.queue_recovery_generation = epoch
        with pytest.raises(CaptureRetry, match='事件队列已恢复'):
            session.read()
        assert observer._native_queue_floor == floor
        assert observer._native_queue_generation == epoch + 1
        assert observer._committed_sequence == observer._acknowledged_sequence == 1
        assert source.commits == [1]

    handoffs = [row for kind, row in journal if kind == 'event_capture_segment']
    assert [row.get('queue_gap') for row in handoffs] == [
        dict(after=after, through=through) if after < through else None
        for after, through in zip((1, *floors[:-1]), floors)]
    prefix, = history.list_recent().records
    assert prefix.to_dict()['last_sample']['multiplayer']['players'][2]['observed_damage'] == 75
    assert prefix.metadata['capture_segment']['queue_gap'] == dict(after=1, through=2)

    resumed = floors[-1] + 1
    source.advance(resumed)
    source.advance(resumed, [source.scoped_hit(resumed, 3, 30)])
    live = session.read()
    assert live['battle_identity'] == identity
    assert live['multiplayer']['players'][2]['observed_damage'] == 30
    assert live['multiplayer']['players'][2]['coverage_complete'] is False
    session.read()
    assert source.commits == [1, resumed]
    segment = dict(reason='native_event_queue_reset', complete=False,
                   opening_queue_gap=dict(after=2, through=floors[-1]))
    assert session.runtime.sessions.live()['metadata']['capture_segment'] == segment

    session.runtime.process_changed()
    session._drain_archives()
    recovered = next(record.to_dict() for record in history.list_recent().records
                     if record.metadata['capture_segment'] == segment)
    archived = next(row for kind, row in journal
                    if kind == 'archive_ready' and row['metadata']['capture_segment'] == segment)
    assert recovered['statistics'] == archived['statistics']
    assert recovered['last_sample']['multiplayer']['players'][2]['observed_damage'] == 30
    final = session.runtime.sessions.live()
    session.audit('lifecycle_summary', final)

    def replay_journal(rows):
        return replay_product(json.dumps({'kind': kind, 'data': data}, default=json_value)
                              for kind, data in rows)

    replayed = replay_journal(journal)
    assert replayed['archives'] == 2
    assert replayed['last_state'] == final
    with pytest.raises(ValueError, match='invalid capture segment queue gap'):
        replay_journal((kind, dict(row, queue_gap=dict(after=1, through=3)) if row is handoffs[1] else row)
                       for kind, row in journal)

    legacy_journal = json.loads(json.dumps(journal, default=json_value))
    for kind, row in legacy_journal:
        if kind == 'event_capture_segment' and row['queue_reset']['generation'] > 2:
            row.pop('queue_gap', None)
        elif kind in ('archive_ready', 'lifecycle_summary'):
            row['metadata']['capture_segment'].pop('opening_queue_gap', None)
    assert replay_journal(legacy_journal)['archives'] == 2


@pytest.mark.parametrize('opening_snapshot', [False, True], ids=['direct', 'snapshot-first'])
def test_resets_after_archive_carry_all_gaps_into_the_next_scope(tmp_path, monkeypatch, opening_snapshot):
    source, session, observer, history, journal = _owned_reset_session(tmp_path)
    source.advance(0)
    previous_scope = session.read()['multiplayer']['scope']
    source.advance(1)
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    session.read()

    source.native_phase = 3
    source.autochess_epoch += 1
    source.advance(1.5)
    with pytest.raises(CaptureRetry, match='lifecycle: preparing'):
        session.read()
    previous, = history.list_recent().records
    previous = previous.to_dict()
    assert 'capture_segment' not in previous['metadata']
    assert previous['last_sample']['multiplayer']['players'][2]['observed_damage'] == 75

    source.native_phase = 4
    source.native_round += int(not opening_snapshot)
    source.autochess_epoch += 1
    if opening_snapshot:
        source.advance(1.75)
        with monkeypatch.context() as patch:
            patch.setattr(session.runtime.feed, '_drain', lambda *args, **kwargs: None)
            session.read()
        assert session.runtime.sessions.adapter.event_stream is None
        assert session.runtime.sessions.generation > previous['generation']
        assert source.commits == [1]

    for epoch, floor in ((1, 2), (2, 3)):
        source.advance(floor)
        source.advance(floor, [source.scoped_hit(floor, 3, 900)])
        observer.queue_recovery_generation = epoch
        with pytest.raises(CaptureRetry, match='事件队列已恢复'):
            session.read()
        assert observer._native_queue_floor == floor
        assert observer._native_queue_generation == epoch + 1
        assert observer._committed_sequence == observer._acknowledged_sequence == 1
    assert source.commits == [1]
    assert [row['queue_gap'] for kind, row in journal if kind == 'event_capture_segment'] == [
        dict(after=1, through=2), dict(after=2, through=3)]
    records = {record.battle_id: record.to_dict() for record in history.list_recent().records}
    assert records.pop(previous['battle_id']) == previous
    if opening_snapshot:
        snapshot, = records.values()
        assert snapshot['metadata']['capture_segment'] == dict(reason='native_event_queue_reset', complete=False,
                                                               queue_gap=dict(after=1, through=2))
    else:
        assert not records

    source.advance(4)
    source.advance(4, [source.scoped_hit(4, 3, 30)])
    live = session.read()['multiplayer']
    assert live['scope'] != previous_scope
    assert live['players'][2]['observed_damage'] == 30
    player = session.read()['multiplayer']['players'][2]
    assert player['observed_damage'] == 30
    assert player['coverage_complete'] is False
    assert source.commits == [1, 4]
    segment = dict(reason='native_event_queue_reset', complete=False,
                   opening_queue_gap=dict(after=1 + int(opening_snapshot), through=3))
    assert session.runtime.sessions.live()['metadata']['capture_segment'] == segment

    session.runtime.process_changed()
    session._drain_archives()
    records = {record.battle_id: record.to_dict() for record in history.list_recent().records}
    assert records.pop(previous['battle_id']) == previous
    recovered = records.pop(session.runtime.sessions.battle_id)
    assert len(records) == int(opening_snapshot)
    assert recovered['metadata']['capture_segment'] == segment
    assert recovered['last_sample']['multiplayer']['players'][2]['observed_damage'] == 30

    final = session.runtime.sessions.live()
    session.audit('lifecycle_summary', final)
    replayed = replay_product(json.dumps({'kind': kind, 'data': data}, default=json_value)
                              for kind, data in journal)
    assert replayed['archives'] == 2 + int(opening_snapshot)
    assert replayed['last_state'] == final
    assert replayed['last_state']['metadata']['capture_segment'] == segment


def test_snapshot_between_resets_does_not_replace_the_verified_floor(tmp_path):
    source, session, observer, history, journal = _owned_reset_session(tmp_path)
    source.advance(0)
    session.read()
    source.advance(1)
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    session.read()
    previous = next(row for kind, row in reversed(journal) if kind == 'lifecycle_observation')

    for epoch, floor in ((1, 2), (2, 3)):
        source.advance(floor)
        source.advance(floor, [source.scoped_hit(floor, 3, 900)])
        observer.queue_recovery_generation = epoch
        with pytest.raises(CaptureRetry, match='事件队列已恢复'):
            session.read()
        if epoch == 1:
            feed = session.runtime.feed.id
            snapshot = replace(previous, feed=feed, sequence=1, generation=1, events=None,
                               sample=dict(previous.sample, session=f'{feed}:1'))
            assert session.runtime._consume(snapshot)
            assert session.runtime.sessions.adapter.event_stream is None

    assert source.commits == [1]
    assert [row.get('queue_gap') for kind, row in journal if kind == 'event_capture_segment'] == [
        dict(after=1, through=2), dict(after=2, through=3)]
    assert sorted(record.metadata['capture_segment']['queue_gap']['through']
                  for record in history.list_recent().records) == [2, 3]
    session.audit('lifecycle_summary', session.runtime.sessions.live())
    replayed = replay_product(json.dumps({'kind': kind, 'data': data}, default=json_value)
                              for kind, data in journal)
    assert replayed['archives'] == 2


@pytest.mark.parametrize('first_snapshot', [False, True], ids=['preparing', 'snapshot-only'])
def test_resets_before_first_event_baseline_keep_the_initial_queue_gap(tmp_path, monkeypatch, first_snapshot):
    source, session, observer, history, journal = _owned_reset_session(tmp_path)
    source.advance(0)
    if first_snapshot:
        def reject_baseline(*args, **kwargs):
            raise StreamGap('first event baseline could not be verified')

        with monkeypatch.context() as patch:
            patch.setattr(observer, 'read_baseline', reject_baseline)
            session.read()
        assert session.runtime.sessions.adapter.event_stream is None
    else:
        source.native_phase = 3
        with pytest.raises(CaptureRetry, match='lifecycle: preparing'):
            session.read()
        assert session.runtime.sessions.adapter is None
        source.native_phase = 4
        source.autochess_epoch += 1
    assert observer._native_queue_generation == 1
    assert observer._native_queue_floor == observer._committed_sequence == observer._acknowledged_sequence == 0

    for epoch in (1, 2):
        source.advance(epoch)
        source.advance(epoch, [source.scoped_hit(epoch, 3, 900)])
        observer.queue_recovery_generation = epoch
        with pytest.raises(CaptureRetry, match='事件队列已恢复'):
            session.read()
        assert observer._native_queue_generation == epoch + 1
        assert observer._native_queue_floor == epoch
        assert observer._committed_sequence == observer._acknowledged_sequence == 0
    assert source.commits == []
    assert [row.get('queue_gap') for kind, row in journal if kind == 'event_capture_segment'] == [
        dict(after=0, through=1), dict(after=1, through=2)]
    records = history.list_recent().records
    if first_snapshot:
        initial, = records
        assert initial.metadata['capture_segment'] == dict(reason='native_event_queue_reset', complete=False,
                                                           queue_gap=dict(after=0, through=1))
    else:
        assert not records

    source.advance(3)
    source.advance(3, [source.scoped_hit(3, 3, 30)])
    for _ in range(2):
        player = session.read()['multiplayer']['players'][2]
        assert player['observed_damage'] == 30
        assert player['coverage_complete'] is False
    assert source.commits == [3]
    segment = dict(reason='native_event_queue_reset', complete=False,
                   opening_queue_gap=dict(after=int(first_snapshot), through=2))
    assert session.runtime.sessions.live()['metadata']['capture_segment'] == segment

    session.runtime.process_changed()
    session._drain_archives()
    records = history.list_recent().records
    assert len(records) == 1 + int(first_snapshot)
    record, = [record for record in records if record.metadata['capture_segment'] == segment]
    assert record.to_dict()['last_sample']['multiplayer']['players'][2]['observed_damage'] == 30
    final = session.runtime.sessions.live()
    session.audit('lifecycle_summary', final)
    replayed = replay_product(json.dumps({'kind': kind, 'data': data}, default=json_value)
                              for kind, data in journal)
    assert replayed['archives'] == len(records)
    assert replayed['last_state'] == final
    assert replayed['last_state']['metadata']['capture_segment'] == segment


def test_snapshot_only_successor_cannot_reset_the_gap_start_to_zero(tmp_path):
    source, session, observer, history, journal = _owned_reset_session(tmp_path)
    source.advance(0)
    session.read()
    source.advance(1)
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    session.read()
    accepted = next(row for kind, row in reversed(journal) if kind == 'lifecycle_observation')

    source.native_phase = 3
    source.autochess_epoch += 1
    source.advance(1.5)
    with pytest.raises(CaptureRetry, match='lifecycle: preparing'):
        session.read()
    previous, = history.list_recent().records
    previous = previous.to_dict()

    sessions = session.runtime.sessions
    generation = sessions.preparing_generation
    snapshot = replace(accepted, generation=generation, sequence=sessions.sequence + 1, events=None,
                       sample=dict(accepted.sample, session=f'{sessions.feed_id}:{generation}'))
    assert session.runtime._consume(snapshot)
    assert sessions.adapter.event_stream is None
    assert source.commits == [1]

    source.advance(3)
    source.advance(3, [source.scoped_hit(2, 3, 900)])
    observer.queue_recovery_generation = 1
    with pytest.raises(CaptureRetry, match='事件队列已恢复'):
        session.read()
    reset, = [row for kind, row in journal if kind == 'event_capture_segment']
    assert reset['queue_reset']['sequence'] == 2
    assert reset['queue_gap'] == dict(after=1, through=2)
    assert source.commits == [1]
    assert previous in [record.to_dict() for record in history.list_recent().records]
