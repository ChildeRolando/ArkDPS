"""Pause a same-source global prefix across its real reset-owned partitions."""
from copy import deepcopy
from dataclasses import asdict

import pytest

from collection_session import CollectionSession
from event_capture import CaptureRetry
from event_observer import ObserverReadRetry, ObserverStatus
from event_probe import request_capture_pause, reset_probe_cursor
from test_boss_round_transition_tail import boss, local_damage
from test_continuity_reset_retained_tail import prepared_reset_tail


def paused_session(case):
    source = case.fixture
    observer = source.observer
    observer.status = ObserverStatus.READY
    observer.capture_pause_supported = True
    observer.capture_paused = False
    controls = []
    generation = [0]

    def exchange(operation, **arguments):
        assert operation == 'capture_control'
        controls.append(deepcopy(arguments))
        if observer.capture_paused != arguments['paused']:
            generation[0] += 1
        return dict(capture_pause_version=1, paused=arguments['paused'], revision=arguments['revision'],
                    capture_generation=generation[0], sequence=source.sequence, epoch=3,
                    active=0, active_hooks=[], retry=False, error=None, stopped=False,
                    native_paused=arguments['paused'], native_quiet=arguments['paused'])

    observer._request = exchange
    observer.set_capture_paused = lambda paused, revision: request_capture_pause(observer, paused, revision)
    audit = [('lifecycle_header', dict(feed=source.runtime.feed.id))]
    audit.extend(('lifecycle_observation', deepcopy(record)) for record in case.records)
    session = CollectionSession(None, None, collector=source.collector,
                                audit=lambda kind, data: audit.append((kind, deepcopy(data))))
    session.enable_lifecycle(source.runtime)
    def record(observation):
        case.records.append(observation)
        audit.append(('lifecycle_observation', deepcopy(observation)))

    source.runtime.record = record
    session.observer = observer
    return session, audit, controls


def test_pause_completes_old_then_new_prefix_and_resume_keeps_each_hit_once(boss):
    source = prepared_reset_tail(boss)
    session, audit, controls = paused_session(boss)
    observer = source.observer
    with pytest.raises(ObserverReadRetry):
        session.set_events_paused(True, 1)
    assert local_damage(source) == 375 and max(source.commits) == 2
    assert len(source.queue) == 1 and session._pause_tail[2] is observer
    assert source.runtime.display_sample()['multiplayer']['players'][2]['coverage_complete'] is False
    session.set_events_paused(True, 1)
    assert session.events_paused and session._pause_tail is None
    assert max(source.commits) == 3 and source.queue == []
    archives = [data for kind, data in audit if kind == 'archive_ready']
    assert [row['last_sample']['multiplayer']['players'][2]['observed_damage'] for row in archives] == [375, 75]
    assert all(not row['last_sample']['multiplayer']['players'][2]['coverage_complete'] for row in archives)
    assert archives[0]['last_sample']['game_time'] == 1
    assert session.observer is observer and observer.capture_paused
    # The normal event-only fixture intentionally omits physical actor rows.
    # Supply a separately controlled native counter report for the paused
    # snapshot path; no player/event amount is inferred from this CID total.
    from test_multiplayer_integration import CID
    raw_sample = source.collector.process.sample
    counter = [75.0]

    def counters(**kwargs):
        report = raw_sample(**kwargs)
        report['sample'].update(actor_rows_status='available', actor_rows=[dict(
            id=CID, damage=counter[0], healing=0., physical=counter[0], arts=0., true=0., elemental=0.)],
            roster_status='available', roster=dict(local_side=0, entries=[]),
            total_damage=counter[0], total_heal=0.)
        return report

    source.collector.process.sample = counters
    boss.advance(.75)
    snapshot = session.read()
    assert snapshot['event_status'] == 'paused'
    assert snapshot['game_time'] == .75
    # Real resume clears retained reset contexts; do not advertise point2
    # again after its prefix was released through ACK3.
    source.observer.read_baseline = lambda sequence: dict(source.batch(sequence), events=[])
    session.set_events_paused(False, 2)
    boss.advance(1)
    session.read()
    boss.advance(1.25, amount=75)
    counter[0] = 150.0
    session.read()
    session.read()
    assert local_damage(source) == 75 and max(source.commits) == 4
    assert source.runtime.sessions.event_status == 'recording'
    assert not source.runtime.sessions.capture.closed
    assert session.observer is observer and not observer.capture_paused
    import json
    from capture_cli import json_value
    from capture_battles import replay_product
    audit.append(('lifecycle_summary', source.runtime.sessions.live()))
    lines = [json.dumps(dict(kind=kind, data=data), default=json_value) for kind, data in audit]
    product = replay_product(lines)
    assert product['archives'] == 3
    assert product['last_state']['multiplayer']['players'][2]['observed_damage'] == 75


@pytest.mark.parametrize('fault', ['observer', 'lifetime'])
def test_control_target_is_not_reused_after_source_retirement(boss, fault):
    from types import SimpleNamespace
    source = prepared_reset_tail(boss)
    session, _, controls = paused_session(boss)
    with pytest.raises(ObserverReadRetry):
        session.set_events_paused(True, 1)
    old_tail = session._pause_tail
    if fault == 'observer':
        session.observer = SimpleNamespace(**vars(source.observer))
    else:
        reset_probe_cursor(session.observer)
    calls = len(controls)
    with pytest.raises(ObserverReadRetry):
        session.set_events_paused(True, 1)
    assert session._pause_tail is None and session._pending_event_control is None
    assert len(controls) == calls and max(source.commits) == 2
    assert source.queue[0]['sequence'] == 3
    assert source.runtime._accepted_event_observer is None
    assert old_tail[2].status is ObserverStatus.READY
    # Cancellation is local: repeated reads are not trapped by the old target.
    assert session._cancel_stale_pause_tail() is False


def test_control_closing_sequence_cannot_read_or_ack_past_pause_target(boss):
    from event_probe import StreamGap, probe_cursor_lifetime
    source = prepared_reset_tail(boss)
    reads = list(source.range_reads)
    with pytest.raises(StreamGap):
        source.runtime.poll_control_tail(source.collector, source.observer, 2,
            source.runtime.sessions.generation, source.observer, probe_cursor_lifetime(source.observer))
    assert source.range_reads == reads and max(source.commits) == 1
    assert [event['sequence'] for event in source.queue] == [2, 3]


def test_control_does_not_accept_a_broken_reset_prefix(boss):
    from event_probe import StreamGap, probe_cursor_lifetime
    source = prepared_reset_tail(boss)
    read = source.observer.read_round_start_range
    source.observer.read_round_start_range = lambda after, through: dict(read(after, through), events=[])
    with pytest.raises(StreamGap):
        source.runtime.poll_control_tail(source.collector, source.observer, 3,
            source.runtime.sessions.generation, source.observer, probe_cursor_lifetime(source.observer))
    assert max(source.commits) == 1 and len(source.queue) == 2
    assert local_damage(source) == 300
