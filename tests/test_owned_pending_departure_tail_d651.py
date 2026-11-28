"""Departure cannot turn an unaccepted pending tail into a new baseline."""
from copy import deepcopy
from dataclasses import asdict, replace

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_capture import CaptureRetry
from event_probe import StreamGap, stream_gap_failure_context, probe_cursor_lifetime
from snapshot_adapter import BattleStatisticsAdapter, MappingUnavailable
from test_pending_scope_start import pending_case, start_pending


def depart_pending(case):
    source = case.fixture
    original_lifecycle = source.collector.read_lifecycle
    life = deepcopy(original_lifecycle())
    life['battle'] = None
    source.collector.read_lifecycle = lambda: deepcopy(life)
    ending = source.poll()
    source.collector.read_lifecycle = original_lifecycle
    assert ending.events['pending_scope_end']['reason'] == 'battle_absent'
    assert source.commits == [0, 1]
    return ending


def enable_legacy_scope_end_wire(case, monkeypatch):
    """Reconstruct historical wire admission, not modern header-only sampling.

    The old protocol admitted a positive empty successor. Modern live admission
    correctly waits for a real start. These compatibility cases still exercise
    the original producer/consumer empty-handoff proof, candidate retry and ACK.
    All marks, pages and raw guards below come from the actual owned observer.
    """
    source = case.fixture
    runtime = source.runtime
    acquire = runtime._acquire

    def historical_acquire(collector, observer, **options):
        observation = acquire(collector, observer, **options)
        if observation.kind != 'preparing' or observation.events is not None:
            return observation
        sample = deepcopy(observation.sample)
        sample['session'] = sample['native_session']
        opening = observer.mark()
        evidence = runtime.feed._guarded_events(observer, (opening, None), sample)
        evidence, deferred = runtime.feed._pending_scope_drain(observer, evidence,
            sample, observation.roster, generation=observation.generation,
            published_generation=runtime.sessions.generation,
            published_capture=runtime.sessions.capture,
            published_observer=observer, published_event_mark=runtime.sessions._last_event_mark,
            cursor_lifetime=probe_cursor_lifetime(observer), capture=None)
        assert not deferred
        if 'pending_scope_superseded' not in evidence:
            # An earlier accepted legacy exit can already have retired the
            # pending interval. Its historical next empty baseline must still
            # be the exact same source cursor, with no discarded output.
            exit_proof = (case.records[-1].events or {}).get('pending_scope_exit')
            assert exit_proof is not None
            assert evidence['sequence'] == exit_proof['successor']['sequence']
            assert evidence['sequence'] == runtime.sessions.adapter.event_stream.sequence
            assert evidence['drain']['events'] == []
        return replace(observation, kind='sample', reason='legacy_scope_end_wire', events=evidence)

    monkeypatch.setattr(runtime, '_acquire', historical_acquire)


def test_pending_departure_unread_tail_does_not_become_new_baseline(monkeypatch):
    case = pending_case(monkeypatch)
    source = case.fixture
    start_pending(case)
    case.advance(2, amount=75)
    depart_pending(case)
    assert len(source.queue) == 1
    certificate = source.runtime.sessions.capture.rejected_pending_prefix
    case.advance(3, phase=4, next_round=True)
    for _ in range(2):
        with pytest.raises(StreamGap) as rejected:
            source.poll()
        assert stream_gap_failure_context(rejected.value, 'acquire')['reason'] == 'pending_handoff_tail'
        assert source.commits == [0, 1]
        assert source.queue[0]['amount'] == 75
        assert source.runtime.sessions.capture.rejected_pending_prefix is certificate


def test_empty_departure_handoff_recovers_then_counts_first75_once_and_replays(monkeypatch):
    case = pending_case(monkeypatch)
    source = case.fixture
    start_pending(case)
    depart_pending(case)
    assert source.runtime.sessions.capture.rejected_pending_prefix.departure is not None
    enable_legacy_scope_end_wire(case, monkeypatch)
    case.advance(3, phase=5, next_round=True)
    resumed = source.poll()
    assert resumed.kind == 'sample'
    assert resumed.events['pending_scope_superseded']['mode'] == 'scope_end'
    assert not hasattr(source.runtime.sessions.capture, 'rejected_pending_prefix')
    assert source.commits == [0, 1, 1]
    case.advance(3.5, amount=75)
    source.poll()
    assert source.commits == [0, 1, 1, 2]
    source.poll()
    assert source.commits == [0, 1, 1, 2, 2]
    assert source.queue == []
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    replay = BattleSessions(resumed.feed)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
    assert replay.pop_archives() == source.runtime.sessions.pop_archives()


def test_verified_empty_departure_candidate_retry_keeps_certificate_until_commit(monkeypatch):
    case = pending_case(monkeypatch)
    source = case.fixture
    start_pending(case)
    depart_pending(case)
    certificate = source.runtime.sessions.capture.rejected_pending_prefix
    enable_legacy_scope_end_wire(case, monkeypatch)
    case.advance(3, phase=5, next_round=True)

    def unavailable(*args, **kwargs):
        raise MappingUnavailable('owned candidate retry after valid empty handoff')

    with monkeypatch.context() as retry:
        retry.setattr(BattleStatisticsAdapter, 'update', unavailable)
        with pytest.raises(CaptureRetry):
            source.poll()
    assert source.runtime.sessions.capture.rejected_pending_prefix is certificate
    assert source.commits == [0, 1]
    assert source.queue == []
    source.poll()
    assert not hasattr(source.runtime.sessions.capture, 'rejected_pending_prefix')
    case.advance(3.5, amount=75)
    source.poll()
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


@pytest.mark.parametrize('fault', ['latest_epoch', 'latest_sequence', 'latest_quality', 'anchor_epoch'])
def test_serialized_departure_successor_rechecks_old_proof_before_install(monkeypatch, fault):
    """Feed admission cannot replace the replay consumer's independent check."""
    case = pending_case(monkeypatch)
    source = case.fixture
    start_pending(case)
    depart_pending(case)
    records = list(case.records)
    enable_legacy_scope_end_wire(case, monkeypatch)
    case.advance(3, phase=5, next_round=True)
    candidate = source.runtime._acquire(source.collector, source.observer)
    original = asdict(candidate)
    forged = deepcopy(original)
    proof = forged['events']['pending_scope_superseded']
    if fault == 'latest_epoch':
        proof['latest']['after']['epoch'] += 1
    elif fault == 'latest_sequence':
        proof['latest']['after']['sequence'] += 1
    elif fault == 'latest_quality':
        proof['latest']['after']['damage_unknown'] = True
    else:
        proof['anchor']['after']['epoch'] += 1
    replay = BattleSessions(candidate.feed)
    for record in records:
        assert replay.consume(observation_from_json(asdict(record)))
    generation, sequence = replay.generation, replay.sequence
    with pytest.raises(StreamGap):
        replay.consume(observation_from_json(forged))
    assert replay.generation == generation and replay.sequence == sequence
    assert replay.consume(observation_from_json(original))
    assert replay.event_status == 'recording' and not replay.capture.closed
    assert source.commits == [0, 1]
    assert source.queue == []


@pytest.mark.parametrize('stage', ['before', 'inside', 'after'])
@pytest.mark.parametrize('continuation', ['original_scope', 'new_scope'])
def test_pending_end_retry_can_resume_without_losing_first_hit_or_replay(
        monkeypatch, stage, continuation):
    from event_stream import BarrierBusy

    case = pending_case(monkeypatch)
    source = case.fixture
    start_pending(case)
    pending = source.runtime.feed._pending_scope
    old_capture = source.runtime.sessions.capture
    old_generation = source.runtime.sessions.generation
    old_multiplayer = deepcopy(source.runtime.sessions.multiplayer.result())
    original_records = len(case.records)
    if continuation == 'original_scope':
        case.advance(2, amount=75)
    original_lifecycle = source.collector.read_lifecycle
    life = deepcopy(original_lifecycle())
    life['battle'] = None
    source.collector.read_lifecycle = lambda: deepcopy(life)
    events = BattleSessions._events
    event_calls = []

    def before_update(*args, **kwargs):
        raise MappingUnavailable('owned pending end before baseline update')

    def staged_events(sessions, observation):
        event_calls.append(observation.sample['game_time'])
        target = 1 if stage == 'inside' else 2
        if len(event_calls) == target:
            raise BarrierBusy('owned pending end event stage retry')
        return events(sessions, observation)

    with monkeypatch.context() as retry:
        if stage == 'before':
            retry.setattr(BattleStatisticsAdapter, 'update', before_update)
        else:
            retry.setattr(BattleSessions, '_events', staged_events)
        with pytest.raises(CaptureRetry):
            source.poll()
    assert source.runtime.feed.identity is None
    assert source.runtime.feed._pending_scope is pending
    assert source.runtime.sessions.capture is old_capture
    assert source.runtime.sessions.generation == old_generation
    assert source.runtime.sessions.multiplayer.result() == old_multiplayer
    assert len(case.records) == original_records
    assert source.commits == [0, 1]
    assert len(source.queue) == int(continuation == 'original_scope')
    if source.queue:
        assert source.queue[0]['amount'] == 75
    source.collector.read_lifecycle = original_lifecycle

    if continuation == 'original_scope':
        case.advance(2.5)
        resumed = source.poll()
    else:
        enable_legacy_scope_end_wire(case, monkeypatch)
        case.advance(2, phase=5, next_round=True)
        ending = source.poll()
        assert ending.events['pending_scope_exit']['version'] == 1
        assert source.runtime.feed._pending_scope is None
        assert source.commits == [0, 1]
        resumed = source.poll()
        case.advance(2.5, amount=75)
        source.poll()
    assert resumed.kind == 'sample'
    assert source.runtime.feed._pending_scope is None
    assert source.queue == []
    assert source.commits[-1] == 2
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    source.poll()
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    replay = BattleSessions(resumed.feed)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
    assert replay.pop_archives() == source.runtime.sessions.pop_archives()


def test_modern_header_only_departure_waits_for_real_reset_then_first_hit(monkeypatch):
    """The compatibility constructor above never grants modern live admission."""
    from test_pc_serial_clock_reset_end import reset_native_clock

    case = pending_case(monkeypatch)
    source = case.fixture
    start_pending(case)
    depart_pending(case)
    certificate = source.runtime.sessions.capture.rejected_pending_prefix
    case.advance(3, phase=5, next_round=True)
    waiting = source.poll()
    assert waiting.kind == 'preparing'
    assert source.commits == [0, 1]
    assert source.queue == []
    assert source.runtime.sessions.capture.rejected_pending_prefix is certificate
    reset_native_clock(case)
    resumed = source.poll()
    assert resumed.kind == 'sample'
    assert resumed.events['pending_scope_superseded']['mode'] == 'reset'
    assert not hasattr(source.runtime.sessions.capture, 'rejected_pending_prefix')
    case.advance(.5, amount=75)
    source.poll()
    source.poll()
    assert source.commits[-1] == 2 and source.queue == []
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    replay = BattleSessions(resumed.feed)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
    assert replay.pop_archives() == source.runtime.sessions.pop_archives()
