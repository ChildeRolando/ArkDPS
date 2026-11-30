"""A next-round header cannot reassign old combat output or start a battle."""
from copy import deepcopy
from dataclasses import asdict

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_capture import CaptureRetry
from event_probe import StreamGap
from test_autochess_scope_end import OwnedScopeEnd
from test_pc_serial_clock_reset_end import CollectorClockBattle, reset_native_clock


@pytest.fixture
def boss(monkeypatch):
    import test_autochess_scope_end
    from event_probe import reset_probe_cursor

    class Source(CollectorClockBattle):
        def __init__(self):
            super().__init__()
            reset_probe_cursor(self.observer)

    monkeypatch.setattr(test_autochess_scope_end, 'CrossingPcBattle', Source)
    case = OwnedScopeEnd('native_pc', phase=6, mode='all')
    source = case.fixture
    source.range_reads = []

    def read_range(after, through):
        source.range_reads.append((after, through))
        return dict(source.batch(through), events=deepcopy([event for event in source.queue
            if after < event['sequence'] <= through]))

    source.observer.read_round_start_range = read_range
    source.observer.stop = lambda: pytest.fail('healthy source must not stop')
    return case


def local_damage(source):
    return source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage']


def assert_replay(source, records):
    replay = BattleSessions(source.runtime.feed.id)
    for record in records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
    assert list(replay.pop_archives()) == list(source.runtime.sessions.pop_archives())


@pytest.mark.parametrize('same_clock', [False, True])
def test_boss_old_combat_tail_before_next_round_clock_reset(boss, same_clock):
    case, source = boss, boss.fixture
    capture = source.runtime.sessions.capture
    old_sample = deepcopy(capture.last_sample)
    case.advance(1 if same_clock else 1.25, amount=75)
    old_event = deepcopy(source.queue[-1])
    case.advance(1 if same_clock else 1.5, phase=6, next_round=True)
    result = source.poll()
    assert result.kind == 'preparing'
    assert result.generation == source.runtime.sessions.generation
    assert source.runtime.sessions.capture.last_sample == old_sample
    assert source.runtime.sessions.adapter.event_stream.sequence == old_event['sequence']
    assert source.runtime.sessions.adapter.event_stream.game_time == old_event['game_time']
    assert source.queue == [] and max(source.commits) == old_event['sequence']
    assert local_damage(source) == 375
    assert old_event['native_autochess_scope']['round'] != result.sample['autochess_context']['round']
    case.advance(2)
    assert source.poll().kind == 'preparing'
    case.advance(8)
    assert source.poll().kind == 'preparing'
    reset_native_clock(case)
    assert source.poll().kind == 'sample'
    case.advance(.5, amount=75)
    source.poll()
    source.poll()
    assert source.queue == [] and local_damage(source) == 75
    assert_replay(source, case.records)


def test_no_tail_header_does_not_install_a_new_boss_battle(boss):
    case, source = boss, boss.fixture
    old_generation = source.runtime.sessions.generation
    case.advance(1.5, phase=6, next_round=True)
    assert source.poll().kind == 'preparing'
    assert source.runtime.sessions.generation == old_generation
    assert max(source.commits) == 1 and source.queue == []
    case.advance(10)
    assert source.poll().kind == 'preparing'
    assert source.runtime.sessions.generation == old_generation
    reset_native_clock(case)
    assert source.poll().kind == 'sample'
    case.advance(.5, amount=75)
    source.poll()
    assert local_damage(source) == 75
    assert_replay(source, case.records)


@pytest.mark.parametrize('fault', ['unknown_scope', 'foreign_scope', 'missing_page', 'old_new_old'])
def test_bad_old_tail_never_advances_ack(boss, fault):
    case, source = boss, boss.fixture
    case.advance(1.25, amount=75)
    if fault == 'unknown_scope':
        source.queue[-1]['native_autochess_scope']['status'] = 'unknown'
    elif fault == 'foreign_scope':
        source.queue[-1]['native_autochess_scope']['scope_key'] += ':foreign'
    raw = deepcopy(source.queue)
    case.advance(1.5, phase=6, next_round=True, amount=75 if fault == 'old_new_old' else None)
    if fault == 'old_new_old':
        event = deepcopy(raw[-1])
        event['sequence'] = source.sequence + 1
        event['frame'], event['game_time'] = source.frame, source.when
        event['native_autochess_scope'].update(frame=source.frame, game_time=source.when)
        source.sequence += 1
        source.queue.append(event)
    if fault == 'missing_page':
        read = source.observer.read_round_start_range
        source.observer.read_round_start_range = lambda after, through: dict(read(after, through), events=[])
    raw = deepcopy(source.queue)
    for _ in range(2):
        with pytest.raises((StreamGap, CaptureRetry)):
            source.poll()
        assert max(source.commits) == 1 and source.queue == raw
        assert source.runtime.sessions.adapter.event_stream.sequence == 1


def test_transient_old_tail_page_retry_is_atomic(boss):
    case, source = boss, boss.fixture
    case.advance(1.25, amount=75)
    case.advance(1.5, phase=6, next_round=True)
    old_capture = source.runtime.sessions.capture
    records = len(case.records)
    read = source.observer.read_round_start_range
    calls = []

    def retry_once(after, through):
        calls.append((after, through))
        return dict(retry=True) if len(calls) == 1 else read(after, through)

    source.observer.read_round_start_range = retry_once
    with pytest.raises(CaptureRetry):
        source.poll()
    assert source.runtime.sessions.capture is old_capture
    assert local_damage(source) == 300 and len(case.records) == records
    assert max(source.commits) == 1 and len(source.queue) == 1
    assert source.poll().kind == 'preparing'
    assert local_damage(source) == 375 and source.queue == []


@pytest.mark.parametrize('has_tail', [False, True])
def test_android_round_header_waits_without_reassigning_old_tail(has_tail):
    case = OwnedScopeEnd('android', phase=6, mode='all')
    source = case.fixture

    def read_range(after, through):
        return dict(source.read_through(through), events=deepcopy([
            event for event in source.events if after < event['sequence'] <= through]))

    source.observer.read_round_start_range = read_range
    source.observer.stop = lambda: pytest.fail('Android source must remain attached')
    generation = source.runtime.sessions.generation
    if has_tail:
        case.advance(1.25, amount=75)
    case.advance(1.5, phase=6, next_round=True)
    assert source.poll().kind == 'preparing'
    assert source.runtime.sessions.generation == generation
    assert max(source.commits) == (2 if has_tail else 1)
    if has_tail:
        assert local_damage(source) == 375
        assert source.runtime.sessions.capture.last_sample['game_time'] == 1
    case.advance(2)
    assert source.poll().kind == 'preparing'
    assert_replay(source, case.records)


def test_real_frida_unknown_tail_ack_retries_without_new_read_or_double_count(monkeypatch):
    import test_autochess_scope_end
    from types import SimpleNamespace
    from event_observer import FridaEventObserver, ObserverStatus
    from event_probe import NATIVE_PC_CONTRACT

    class Source(CollectorClockBattle):
        def __init__(self):
            super().__init__()
            original = self.observer
            probe = FridaEventObserver(self.collector, None)
            probe.contract = NATIVE_PC_CONTRACT
            probe.status = ObserverStatus.READY
            probe.request_timeout = 0
            probe.session = SimpleNamespace(is_detached=False)
            self.operations = []
            self.lost = 2
            self.remote_ack = 0

            def post(request):
                operation = request['operation']
                self.operations.append((operation, request.get('sequence')))
                if operation == 'mark':
                    reply = original.mark()
                elif operation == 'read':
                    reply = dict(original.read_through(request['through']), events=deepcopy([
                        event for event in self.queue if request['after'] < event['sequence'] <= request['through']]))
                elif operation == 'ack':
                    sequence = request['sequence']
                    original.commit_events(sequence)
                    self.remote_ack = max(self.remote_ack, sequence)
                    if sequence == 2 and self.lost:
                        self.lost -= 1
                        return
                    reply = dict(acknowledged=self.remote_ack)
                else:
                    raise AssertionError(operation)
                probe._message({'type': 'send', 'payload': {
                    'kind': 'arkdps-event-response', 'id': request['id'], 'result': reply}}, None)

            probe.script = SimpleNamespace(is_destroyed=False, post=post)
            self.observer = probe

    monkeypatch.setattr(test_autochess_scope_end, 'CrossingPcBattle', Source)
    case = OwnedScopeEnd('native_pc', phase=6, mode='all')
    source = case.fixture
    source.collector.process.process_alive = lambda: True
    case.advance(1.25, amount=75)
    case.advance(1.5, phase=6, next_round=True)
    assert source.poll().kind == 'preparing'
    assert local_damage(source) == 375
    pending = source.runtime._pending_event_ack
    assert pending is not None and pending[5] is not None
    count = len(source.operations)
    with pytest.raises(CaptureRetry):
        source.poll()
    assert source.operations[count:] == [('ack', 2)]
    assert source.runtime._pending_event_ack is pending
    assert local_damage(source) == 375
    assert source.observer.status is ObserverStatus.READY
    assert source.poll().kind == 'preparing'
    assert source.runtime._pending_event_ack is None
    assert [seq for operation, seq in source.operations if operation == 'ack' and seq == 2] == [2, 2, 2]
    assert source.remote_ack == 2 and source.queue == []


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('transition', ['boss_round', 'defense_assistance', 'defense_round_quality_reset'])
def test_old_then_current_prefix_routes_without_discard_or_scope_retag(platform, transition, monkeypatch):
    if platform == 'native_pc':
        import test_autochess_scope_end
        monkeypatch.setattr(test_autochess_scope_end, 'CrossingPcBattle', CollectorClockBattle)
    case = OwnedScopeEnd(platform, phase=6 if transition == 'boss_round' else 4, mode='all')
    source = case.fixture
    queue = source.queue if platform == 'native_pc' else source.events
    reads = []

    def read_range(after, through):
        reads.append((after, through))
        batch = source.batch(through) if platform == 'native_pc' else source.read_through(through)
        return dict(batch, events=deepcopy([event for event in queue if after < event['sequence'] <= through]))

    source.observer.read_round_start_range = read_range
    case.advance(1.25, amount=75)
    old = deepcopy(queue[-1])
    if transition == 'defense_round_quality_reset':
        # Old accepted watermark still owns the previous defense. The paired
        # successor window has a fresh quality generation but the same clock
        # and producer. Both the old and new combat outputs remain unread.
        if platform == 'native_pc':
            source.scope += 1
        else:
            old_mark = source.observer.mark
            source.observer.mark = lambda *a, **kw: dict(old_mark(*a, **kw), damage_settlement_scope=2)
            source.observer.read_round_start_range = lambda after, through: dict(
                read_range(after, through), damage_settlement_scope=2)
    case.advance(1.5, phase={'boss_round': 6, 'defense_assistance': 5, 'defense_round_quality_reset': 4}[transition],
                 next_round=transition != 'defense_assistance', amount=75)
    current = deepcopy(queue[-1])
    held = source.poll()
    assert held.kind == 'preparing'
    assert held.events['sequence'] == old['sequence']
    assert held.events['after']['sequence'] == current['sequence']
    assert held.events['drain']['events'] == [old]
    assert reads[:2] == [(1, 3), (1, 2)]
    assert max(source.commits) == old['sequence']
    assert local_damage(source) == 375
    admitted = source.poll()
    assert admitted.kind == 'sample'
    assert 'partial_scope_prefix' in admitted.events
    assert admitted.events['drain']['events'] == [current]
    assert max(source.commits) == current['sequence']
    assert local_damage(source) == 75
    player = source.runtime.sessions.multiplayer.result()['players'][2]
    assert player['coverage_complete'] is False
    assert source.runtime.sessions.adapter.statistics.event_coverage_start > 0
    source.poll()
    assert local_damage(source) == 75
    assert_replay(source, case.records)


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_local_defense_tail_stays_local_before_all_assistance(platform, monkeypatch):
    if platform == 'native_pc':
        import test_autochess_scope_end
        monkeypatch.setattr(test_autochess_scope_end, 'CrossingPcBattle', CollectorClockBattle)
    case = OwnedScopeEnd(platform, phase=4, mode='local')
    source = case.fixture
    queue = source.queue if platform == 'native_pc' else source.events

    def read_range(after, through):
        batch = source.batch(through) if platform == 'native_pc' else source.read_through(through)
        return dict(batch, events=deepcopy([event for event in queue if after < event['sequence'] <= through]))

    source.observer.read_round_start_range = read_range
    case.advance(1.25, amount=75)
    old = deepcopy(queue[-1])
    case.mode = 'all'
    if platform == 'android':
        source.mode = 'all'
    case.advance(1.5, phase=5, amount=75)
    current = deepcopy(queue[-1])
    assert old['native_autochess_scope']['collection_mode'] == 'local'
    assert current['native_autochess_scope']['collection_mode'] == 'all'
    held = source.poll()
    assert held.kind == 'preparing' and held.events['drain']['events'] == [old]
    assert local_damage(source) == 375 and max(source.commits) == 2
    assert source.runtime.sessions.multiplayer._collection_mode == 'local'
    admitted = source.poll()
    assert admitted.kind == 'sample' and admitted.events['drain']['events'] == [current]
    assert source.runtime.sessions.multiplayer._collection_mode == 'all'
    assert local_damage(source) == 75 and max(source.commits) == 3
    assert_replay(source, case.records)


def test_missing_successor_closing_proof_cannot_commit_old_tail(boss):
    case, source = boss, boss.fixture
    case.advance(1.25, amount=75)
    case.advance(1.5, phase=6, next_round=True)
    observation = source.runtime._acquire(source.collector, source.observer)
    raw = asdict(observation)
    raw['events']['after']['active'] = 1
    raw['events']['after']['active_hooks'] = ['Enemy.SetHp']
    replay = BattleSessions(source.runtime.feed.id)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    old_result = deepcopy(replay.multiplayer.result())
    with pytest.raises((StreamGap, CaptureRetry)):
        replay.consume(observation_from_json(raw))
    assert replay.multiplayer.result() == old_result
    assert max(source.commits) == 1 and len(source.queue) == 1
    assert source.runtime.sessions.adapter.event_stream.sequence == 1
    assert replay.consume(observation)
    assert replay.multiplayer.result()['players'][2]['observed_damage'] == 375


def test_retained_producer_zero_origin_releases_header_even_after_sample_passed_old_clock(boss):
    from test_event_probe_round_start_contract import inputs
    from event_probe import _ROUND_START_BINDING
    case, source = boss, boss.fixture
    generation = source.runtime.sessions.generation
    case.advance(0, phase=6, next_round=True)
    zero = source.observer.mark()
    _, declared, _ = inputs(events=[])
    point = {key: deepcopy(zero[key]) for key in _ROUND_START_BINDING}
    quality = deepcopy(declared['autochess_round_start']['quality'])
    quality['damage_settlement_scope'] = zero['damage_settlement_scope']
    point.update(version=1, source_method='BattleController.ClearRunTimeData',
                 native_fixed_time='0', frame=0, game_time=0, sequence=zero['sequence'],
                 epoch=zero['epoch'], active=0,
                 native_autochess_context=deepcopy(zero['native_autochess_context']),
                 quality=quality, live_character_collection_empty=True)
    read_baseline = source.observer.read_baseline

    def retained(sequence):
        return dict(read_baseline(sequence), autochess_round_start=deepcopy(point),
                    autochess_round_start_events=[], autochess_round_start_events_complete=True)

    source.observer.read_baseline = retained
    case.advance(2)
    admitted = source.poll()
    assert admitted.kind == 'sample' and admitted.generation > generation
    assert source.runtime.sessions.adapter.statistics.event_coverage_start == 0
    assert source.runtime.sessions.capture.last_sample['autochess_snapshot_anchor']['game_time'] == 2
    assert source.runtime.sessions.capture.last_sample['game_time'] == 2
    source.observer.read_baseline = read_baseline
    case.advance(2.5, amount=75)
    source.poll()
    source.poll()
    assert local_damage(source) == 75 and source.queue == []
    assert_replay(source, case.records)


@pytest.mark.parametrize('old_unknown,new_unknown', [(False, True), (True, False)])
def test_tail_keeps_old_quality_and_does_not_import_new_window_quality(boss, old_unknown, new_unknown):
    case, source = boss, boss.fixture
    mark = source.observer.mark

    def quality(unknown):
        def checked():
            value = mark()
            value.update(enemy_damage_unknown=unknown, damage_settlement_unknown=unknown)
            return value
        return checked

    # Already-owned historical quality is a state precondition here, not a
    # producer permission or a forged current-window certificate.
    source.runtime.sessions.adapter.statistics.settlement_stream_incomplete = old_unknown
    assert source.runtime.sessions.adapter.statistics.settlement_stream_incomplete is old_unknown
    case.advance(1.25, amount=75)
    source.observer.mark = quality(new_unknown)
    case.advance(1.5, phase=6, next_round=True)
    assert source.poll().kind == 'preparing'
    assert source.runtime.sessions.adapter.statistics.settlement_stream_incomplete is old_unknown
    assert local_damage(source) == 375


@pytest.mark.parametrize('has_current_fact', [False, True])
def test_two_round_header_jump_without_a_clock_reset_never_creates_an_empty_combat(boss, has_current_fact):
    case, source = boss, boss.fixture
    generation = source.runtime.sessions.generation
    case.advance(1.5, phase=6, next_round=True)
    case.advance(1.75, phase=6, next_round=True, amount=75 if has_current_fact else None)
    result = source.poll()
    if has_current_fact:
        assert result.kind == 'sample' and 'partial_scope_prefix' in result.events
        assert local_damage(source) == 75
        assert source.runtime.sessions.multiplayer.result()['players'][2]['coverage_complete'] is False
        assert max(source.commits) == 2
    else:
        assert result.kind == 'preparing'
        assert source.runtime.sessions.generation == generation
        assert max(source.commits) == 1


def test_two_separately_published_old_scope_tails_continue_the_same_owner(boss):
    case, source = boss, boss.fixture
    case.advance(1.25, amount=75)
    old = deepcopy(source.queue[-1])
    case.advance(1.5, phase=6, next_round=True)
    assert source.poll().kind == 'preparing'
    assert local_damage(source) == 375 and max(source.commits) == 2
    case.advance(1.75)
    later = deepcopy(old)
    later['sequence'] = source.sequence + 1
    later['frame'], later['game_time'] = source.frame, source.when
    later['native_autochess_scope'].update(frame=source.frame, game_time=source.when)
    source.sequence += 1
    source.queue.append(later)
    assert source.poll().kind == 'preparing'
    assert local_damage(source) == 450
    assert max(source.commits) == 3 and source.queue == []
    assert source.runtime.sessions.capture.last_sample['game_time'] == 1
    case.advance(2)
    assert source.poll().kind == 'preparing'
    reset_native_clock(case)
    assert source.poll().kind == 'sample'
    case.advance(.5, amount=75)
    source.poll()
    assert local_damage(source) == 75
    assert_replay(source, case.records)


def test_boss_waiting_consumes_owned_old_tail_before_ack_and_archives_only_the_old_scope(boss):
    case, source = boss, boss.fixture
    old_sample = deepcopy(source.runtime.sessions.capture.last_sample)
    case.advance(1.25, amount=75)
    old_event = deepcopy(source.queue[-1])
    case.advance(1.5, phase=101)
    observation = source.poll()
    assert observation.kind == 'preparing'
    assert source.runtime.sessions.capture.last_sample == old_sample
    assert source.runtime.sessions.adapter.event_stream.sequence == old_event['sequence']
    assert source.range_reads == [(1, 2)]
    assert source.queue == [] and max(source.commits) == 2
    assert local_damage(source) == 375
    case.advance(2)
    assert source.poll().kind == 'preparing'
    archives = list(source.runtime.sessions.pop_archives())
    assert len(archives) == 1 and archives[0]['event_status'] == 'finished'
    assert archives[0]['last_sample']['autochess_context']['phase'] == 6
    replay = BattleSessions(source.runtime.feed.id)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert list(replay.pop_archives()) == archives
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
