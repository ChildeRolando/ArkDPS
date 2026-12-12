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
