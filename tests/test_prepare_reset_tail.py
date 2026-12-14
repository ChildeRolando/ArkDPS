"""A real PREPARE clock reset must not strand the preceding combat tail."""
from copy import deepcopy
from dataclasses import asdict

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_probe import StreamGap, _ROUND_START_BINDING
from event_capture import CaptureRetry
from test_boss_round_transition_tail import boss, local_damage
from test_continuity_reset_retained_tail import install_observed_zero_receipt
from test_pc_serial_clock_reset_end import reset_native_clock


def prepare_reset(case, *, count=1):
    source = case.fixture
    case.advance(1.25)
    hits = [source.scoped_hit(source.sequence + i + 1, 3, 75) for i in range(count)]
    for hit in hits:
        hit['native_autochess_scope']['collection_mode'] = 'all'
    source.advance(1.25, hits)
    case.advance(1.5, phase=3, next_round=True)
    source.collector.read_guarded_pair(source.collector.read_lifecycle())
    reset_native_clock(case)
    zero = source.observer.mark()
    point = {key: deepcopy(zero[key]) for key in _ROUND_START_BINDING}
    point.update(version=1, source_method='BattleController.ClearRunTimeData',
                 native_fixed_time='0', frame=0, game_time=0, sequence=zero['sequence'],
                 epoch=zero['epoch'], active=0, phase=3, round=source.native_round,
                 scope_key=source.native_scope, collection_mode='all', match_key='0x400000:0x410000',
                 previous_clock={'frame': 45, 'game_time': 1.5, 'native_fixed_time': str(3 << 31)})
    mark, read = source.observer.mark, source.observer.read_round_start_range
    source.observer.mark = lambda: dict(mark(), autochess_prepare_reset=deepcopy(point))
    source.observer.read_round_start_range = lambda a,b: dict(read(a,b), autochess_prepare_reset=deepcopy(point))
    case.advance(.25)
    return source, mark, read


def test_prepare_reset_consumes_old_pages_before_next_boss_reset(boss, monkeypatch):
    import event_probe
    monkeypatch.setattr(event_probe, '_PENDING_SCOPE_PAGE_SIZE', 2)
    source, mark, read = prepare_reset(boss, count=5)
    old = deepcopy(source.runtime.sessions.capture.last_sample)
    tail = source.poll()
    assert tail.kind == 'preparing' and tail.reason == 'retained_prepare_tail'
    assert source.range_reads == [(1,3),(3,5),(5,6)] and source.queue == []
    assert source.commits[-1] == 6 and local_damage(source) == 675
    assert source.runtime.sessions.capture.last_sample == old
    assert source.runtime.sessions.adapter.event_stream.game_time == 1.25
    source.observer.mark, source.observer.read_round_start_range = mark, read
    assert source.poll().kind == 'preparing'
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'gap'  # No independent final combat proof.
    assert archive['last_sample']['multiplayer']['players'][2]['observed_damage'] == 675
    boss.advance(.5, phase=6)
    source.collector.read_guarded_pair(source.collector.read_lifecycle())
    reset_native_clock(boss)
    install_observed_zero_receipt(boss, previous_clock={
        'frame': 15, 'game_time': .5, 'native_fixed_time': str(1 << 31)})
    boss.advance(.5, amount=30)
    assert source.poll().kind == 'sample' and source.commits[-1] == 7
    assert local_damage(source) == 30 and source.queue == []
    replay = BattleSessions(tail.feed)
    for record in boss.records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert list(replay.pop_archives()) == [archive]
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()


def test_atomic_prepare_receipt_cannot_trigger_repeat_reads_after_ack(monkeypatch):
    from test_atomic_hp_scope_handoff import atomic_scope_case

    case = atomic_scope_case(monkeypatch, 5, phase=6)
    source, _, _ = prepare_reset(case, count=2)
    pages = []
    ranged = source.observer.read_round_start_range

    def read_once(after, through):
        pages.append((after, through))
        return ranged(after, through)

    source.observer.read_round_start_range = read_once
    assert source.poll().reason == 'retained_prepare_tail'
    assert local_damage(source) == 450 and source.commits[-1] == 6
    # Simulate a cached publication still carrying the old closing receipt.
    for when in (.5, .75):
        case.advance(when)
        assert source.poll().kind == 'preparing'
    assert pages == [(2, 6)] and source.commits.count(6) == 1
    assert len(list(source.runtime.sessions.pop_archives())) == 1


def test_dev37_round14_retained_4400_events_after_queue_recovery(monkeypatch):
    """Reproduce the dev.37 v8c5 cursor ranges with synthetic hit/commit pairs.

    Capture 35:357 accepted 4,232 records after a queue reset. At 35:474
    delivery had advanced another 4,400 before PREPARE (35:477). The old
    payload was not retained, so neither hit counts nor amounts are live data.
    """
    import test_atomic_hp_scope_handoff as atomic
    from capture_battles import _replay_capture_segment
    from event_probe import probe_cursor_lifetime, reset_probe_cursor
    from test_pc_serial_clock_reset_end import CollectorClockBattle

    class Round14Source(CollectorClockBattle):
        def __init__(self):
            super().__init__()
            self.native_round, self.native_generation = 14, 44
            self.autochess_epoch = 97  # Entering phase 6 advances to scope 98.
            self.sequence = 123562  # The fixture accepts one pair before recovery.

    monkeypatch.setattr(atomic, 'CollectorClockBattle', Round14Source)
    case = atomic.atomic_scope_case(monkeypatch, 5, phase=6)
    source = case.fixture
    observer, runtime = source.observer, source.runtime
    assert source.commits[-1] == 123564
    cursor = probe_cursor_lifetime(observer)
    reset_probe_cursor(observer)
    source.sequence = 126741
    receipt = dict(version=1, generation=2, sequence=source.sequence)
    boundary = runtime.begin_queue_recovery_segment(observer, cursor, receipt)
    assert boundary['queue_gap'] == {'after': 123564, 'through': 126741}

    reads, acknowledgements = [], []
    read_range, commit = observer.read_round_start_range, observer.commit_events

    def read_page(after, through):
        reads.append((after, through))
        if through == 135373 and reads.count((after, through)) == 1:
            return {'retry': True}  # Fail the last page after two successful reads.
        return read_range(after, through)

    def acknowledge(through):
        sessions = runtime.sessions
        acknowledgements.append((through, sessions.adapter.event_stream.sequence,
                                 sessions.multiplayer.recording_sequence, local_damage(source)))
        commit(through)

    observer.read_round_start_range = read_page
    observer.commit_events = acknowledge
    case.advance(1.125)
    hits = [source.scoped_hit(seq, 3, 10) for seq in range(126742, 130974, 2)]
    for hit in hits:
        hit['native_autochess_scope']['collection_mode'] = 'all'
    source.advance(1.125, hits)
    first = source.poll()
    assert first.kind == 'sample' and 'partial_scope_prefix' in first.events
    assert reads == [(126741, 128789), (128789, 130837), (130837, 130973)]
    assert acknowledgements == [(130973, 130973, 130973, 21160)]
    assert source.queue == []

    _, mark, reader = prepare_reset(case, count=2200)
    pages = [(130973, 133021), (133021, 135069), (135069, 135373)]
    with pytest.raises(CaptureRetry):
        source.poll()
    assert reads[3:] == pages and len(source.queue) == 4400
    assert source.commits[-1] == 130973 and local_damage(source) == 21160
    assert runtime.sessions.adapter.event_stream.sequence == runtime.sessions.multiplayer.recording_sequence == 130973
    tail = source.poll()
    assert tail.kind == 'preparing' and tail.reason == 'retained_prepare_tail'
    assert reads[3:] == pages * 2 and source.queue == []
    tx = tail.events['scope_successor_tail']
    assert [(page['after'], page['through']) for page in tx['pages']] == pages
    assert tx['accepted_mark']['native_generation'] == 44
    assert tx['reset_origin']['after']['autochess_prepare_reset']['native_generation'] == 45
    old_events = tail.events['drain']['events']
    assert [event['sequence'] for event in old_events] == list(range(130974, 135374))
    assert all(event['native_autochess_scope']['round'] == 14 for event in old_events)
    world = runtime.sessions.adapter.statistics.result()['enemy_damage']['by_uid']
    assert len(world) == 2116 + 2200 and sum(row['amount'] for row in world.values()) == 186160

    # The same PREPARE receipt can still be visible after the old prefix ACK.
    case.advance(.375)
    assert source.poll().kind == 'preparing' and reads[3:] == pages * 2
    prior, recovered = runtime.sessions.pop_archives()
    assert prior['metadata']['capture_segment']['queue_gap'] == boundary['queue_gap']
    assert recovered['event_status'] == 'gap'  # Partial coverage stays partial.
    player = recovered['last_sample']['multiplayer']['players'][2]
    assert player['observed_damage'] == 186160 and player['coverage_complete'] is False
    assert player['actor_ledgers'][0]['ledger']['observed_hits'] == 4316

    observer.mark, observer.read_round_start_range = mark, reader
    case.advance(.5, phase=6)
    source.collector.read_guarded_pair(source.collector.read_lifecycle())
    reset_native_clock(case)
    point = install_observed_zero_receipt(case, previous_clock={
        'frame': 15, 'game_time': .5, 'native_fixed_time': str(1 << 31)})
    point['quality'].update(partial_damage_version=8, atomic_hp_settlement_version=5)
    assert point['native_generation'] == 46 and point['sequence'] == 135373
    case.advance(.5, amount=30)
    head = source.poll()
    assert head.kind == 'sample' and head.sample['autochess_context']['round'] == 15
    assert local_damage(source) == 30 and source.queue == []
    assert acknowledgements == [(130973, 130973, 130973, 21160),
                                (135373, 135373, 135373, 186160),
                                (135375, 135375, 135375, 30)]
    replay = BattleSessions(boundary['previous_feed'])
    for record in case.records:
        if record.feed != replay.feed_id:
            replay = _replay_capture_segment(replay, dict(boundary, queue_reset=receipt), {replay.feed_id})
        assert replay.consume(observation_from_json(asdict(record)))
    assert list(replay.pop_archives()) == [prior, recovered]
    assert replay.multiplayer.result() == runtime.sessions.multiplayer.result()


@pytest.mark.parametrize('fault', ['missing', 'wrong_clock', 'bad_generation', 'wrong_sequence', 'scope',
                                    'epoch', 'page', 'different_source', 'reassigned_hit'])
def test_prepare_tail_proof_is_rechecked_without_retiring_old_owner(boss, fault):
    source, _, _ = prepare_reset(boss)
    obs = source.runtime._acquire(source.collector, source.observer)
    raw = asdict(obs)
    e = raw['events']
    tx = e['scope_successor_tail']
    page = tx['pages'][0]['batch']
    points = [x['autochess_prepare_reset'] for x in
              (e['before'],e['after'],tx['reset_origin']['before'],tx['reset_origin']['after'],page,e['drain'])]
    for p in points:
        if fault == 'wrong_clock':
            p['previous_clock'].update(frame=31,game_time=1.125,native_fixed_time=str(9 << 29))
        elif fault == 'bad_generation':
            p['native_generation'] += 1
        elif fault == 'wrong_sequence':
            p['sequence'] += 1
        elif fault == 'scope':
            p['scope_key'] += ':wrong'
        elif fault == 'epoch':
            p['epoch'] = tx['accepted_mark']['epoch']
        elif fault == 'different_source':
            p['native_identity']['level'] = '0x70000'
    if fault == 'missing':
        del e['before']['autochess_prepare_reset']
    elif fault == 'page':
        page.pop('autochess_prepare_reset')
        e['drain'].pop('autochess_prepare_reset')
    elif fault == 'reassigned_hit':
        page['events'][0]['native_autochess_scope']['round'] += 1
        e['drain']['events'] = deepcopy(page['events'])
    replay = BattleSessions(obs.feed)
    for record in boss.records:
        assert replay.consume(observation_from_json(asdict(record)))
    with pytest.raises(StreamGap):
        replay.consume(observation_from_json(raw))
    assert replay.adapter.event_stream.sequence == 1
    assert replay.multiplayer.result()['players'][2]['observed_damage'] == 300
    assert source.commits[-1] == 1 and len(source.queue) == 1
    assert replay.consume(obs)


def test_prepare_tail_retry_does_not_archive_or_skip(boss):
    source, _, _ = prepare_reset(boss)
    read = source.observer.read_round_start_range
    source.observer.read_round_start_range = lambda a,b: dict(retry=True)
    with pytest.raises(CaptureRetry):
        source.poll()
    assert source.commits[-1] == 1 and local_damage(source) == 300
    assert not list(source.runtime.sessions.pop_archives())
    source.observer.read_round_start_range = read
    assert source.poll().kind == 'preparing'
    assert source.commits[-1] == 2 and local_damage(source) == 375
