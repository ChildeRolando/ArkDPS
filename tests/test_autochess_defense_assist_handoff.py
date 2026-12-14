"""Owned producer boundaries model the saved defense-to-assistance transition.

The saved debug-off archives establish the phase/clock order, not their raw
callback or ACK prefix. These tests exercise that order with explicit fences.
"""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from types import SimpleNamespace

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_capture import CaptureRetry
from event_probe import StreamGap
from test_autochess_scope_end import OwnedScopeEnd, old_local


def test_single_page_tail_budget_includes_sample_and_fences(monkeypatch):
    import event_probe

    def handoff():
        case = OwnedScopeEnd('native_pc', phase=4, mode='all')
        install_range_reader(case)
        case.advance(1.25, amount=75)
        case.advance(1.5, phase=5)
        return case.fixture

    original = handoff().poll().events
    proof = original['scope_successor_tail']
    assert proof['version'] == 1 and len(proof['pages']) == 1

    def encoded(value):
        return len(json.dumps(value, ensure_ascii=True, allow_nan=False))

    packed = deepcopy(original)
    packed['scope_successor_tail'].update(
        version=2, pages=event_probe.compact_scope_tail_pages(proof['pages'], original['sequence']))
    budget = (encoded(packed) + encoded(original)) // 2
    assert 2 * encoded(proof['pages'][0]) < budget
    assert encoded(packed) <= budget < encoded(original)
    monkeypatch.setattr(event_probe, '_PENDING_SCOPE_BYTES', budget)

    source = handoff()
    acquired = []
    read_page = source.observer.read_round_start_range
    def read(after, through):
        acquired.append((after, through))
        return read_page(after, through)
    source.observer.read_round_start_range = read
    result = source.poll()
    assert result.kind == 'preparing'
    tail = result.events['scope_successor_tail']
    assert tail['version'] == 2 and encoded(result.events) <= budget
    assert acquired == [(tail['after'], result.events['sequence'])]
    assert source.commits[-1] == result.events['sequence']
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 375

    rejected = handoff()
    commits = list(rejected.commits)
    monkeypatch.setattr(event_probe, '_PENDING_SCOPE_BYTES', encoded(packed) - 128)
    with pytest.raises(StreamGap):
        rejected.poll()
    assert rejected.commits == commits


@pytest.mark.parametrize('has_suffix', [False, True])
def test_large_owned_tail_counts_each_receipt_once_within_the_journal_budget(monkeypatch, has_suffix):
    import event_probe
    case = OwnedScopeEnd('native_pc', phase=4, mode='all')
    source = case.fixture
    install_range_reader(case)
    for _ in range(320):
        case.advance(1.25, amount=75)
    source_records = list(source.queue)
    raw_size = len(json.dumps(source_records).encode())
    budget = raw_size * 3 // 2
    monkeypatch.setattr(event_probe, '_PENDING_SCOPE_BYTES', budget)
    case.advance(1.5, phase=5, amount=25 if has_suffix else None)
    result = source.poll()
    assert result.kind == 'preparing'
    encoded_size = len(json.dumps(result.events).encode())
    assert encoded_size <= budget
    assert source.commits[-1] == source_records[-1]['sequence']
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 300 + 320 * 75
    assert result.events['drain']['events'] == source_records

    replay = BattleSessions(result.feed)
    for observation in case.records[:-1]:
        assert replay.consume(observation_from_json(asdict(observation)))
    mutated = asdict(result)
    mutated['events']['drain']['events'][0]['amount'] += 1
    with pytest.raises(StreamGap):
        replay.consume(observation_from_json(mutated))
    if has_suffix:
        wrong_page = asdict(result)
        wrong_page['events']['scope_successor_tail']['window_pages'][0]['prefix_sha256'] = '0' * 64
        with pytest.raises(StreamGap):
            replay.consume(observation_from_json(wrong_page))
    with monkeypatch.context() as constrained:
        constrained.setattr(event_probe, '_PENDING_SCOPE_BYTES', encoded_size - 1)
        with pytest.raises(StreamGap):
            replay.consume(observation_from_json(asdict(result)))
    assert replay.adapter.event_stream.sequence == 1
    assert replay.consume(observation_from_json(asdict(result)))
    case.advance(1.75, amount=None if has_suffix else 25)
    current = source.poll()
    assert replay.consume(observation_from_json(asdict(current)))
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 25
    archive, = source.runtime.sessions.pop_archives()
    assert old_local(archive)['observed_damage'] == 300 + 320 * 75
    assert list(replay.pop_archives()) == [archive]


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('mode', ['all', 'local'])
def test_same_round_defense_to_assist_seals_only_the_accepted_defense_watermark(platform, mode):
    case = OwnedScopeEnd(platform, phase=4, mode=mode)
    # R8's persisted order is defense ~117s -> assistance ~118s -> assistance
    # zero. The later assistance clock is never a defense endpoint witness.
    case.advance(117)
    case.fixture.poll()
    old_sample = deepcopy(case.fixture.runtime.sessions.latest_sample)
    old_commits = list(case.fixture.commits)
    case.advance(118, phase=5)
    successor = case.fixture.poll()
    archive, = case.fixture.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished' and archive['event_error'] is None
    assert archive['last_sample']['game_time'] == archive['statistics']['game_time'] == 117
    assert archive['last_sample']['frame'] == old_sample['frame']
    assert archive['last_sample']['autochess_context']['phase'] == 4
    assert successor.sample['autochess_context']['phase'] == 5
    assert successor.sample['game_time'] == 118
    assert old_local(archive)['observed_damage'] == 300
    assert case.fixture.commits == old_commits + [old_commits[-1]]
    case.advance(0, phase=5)
    case.fixture.poll()
    fragment, = case.fixture.runtime.sessions.pop_archives()
    assert fragment['last_sample']['autochess_context']['phase'] == 5
    assert archive['statistics']['game_time'] == 117
    replay = BattleSessions(successor.feed)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    recreated = replay.pop_archives()
    assert list(recreated) == [archive, fragment]


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('fault', ['no_output_callback', 'observer', 'late_start'])
def test_defense_assist_candidate_never_hides_a_real_missing_prefix(platform, fault):
    case = OwnedScopeEnd(platform, phase=4, mode='all', start=.5 if fault == 'late_start' else 0)
    if fault == 'no_output_callback':
        case.extra_epoch += 1
    elif fault == 'observer':
        case.fixture.observer = SimpleNamespace(**vars(case.fixture.observer))
    successor, archive = case.finish(phase=5)
    expected = 'finished' if fault == 'no_output_callback' else 'gap'
    assert archive['event_status'] == expected
    assert archive['event_error'] == (None if expected == 'finished' else '未取得最终事件水位')
    assert old_local(archive)['observed_damage'] == 300
    assert archive['statistics']['game_time'] == 1


def install_range_reader(case, *, missing=False):
    source = case.fixture
    batch = source.batch if case.platform == 'native_pc' else source.read_through

    def read_range(after, through):
        retained = source.queue if case.platform == 'native_pc' else source.events
        return dict(batch(through), events=[] if missing else deepcopy([
            event for event in retained if after < event['sequence'] <= through]))

    source.observer.read_round_start_range = read_range


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_defense_assist_valid_old_tail_is_consumed_once_before_new_scope(platform):
    case = OwnedScopeEnd(platform, phase=4, mode='all')
    source = case.fixture
    install_range_reader(case)
    case.advance(1.25, amount=75)
    old_event = deepcopy((source.queue if platform == 'native_pc' else source.events)[-1])
    old_sample = deepcopy(source.runtime.sessions.capture.last_sample)
    case.advance(1.5, phase=5)
    successor = source.poll()
    assert successor.kind == 'preparing' and 'scope_successor_tail' in successor.events
    assert len(source.runtime.sessions.pop_archives()) == 0
    assert source.runtime.sessions.adapter.event_stream.sequence == old_event['sequence']
    assert max(source.commits) == old_event['sequence']
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 375
    assert source.runtime.sessions.capture.last_sample == old_sample
    assert successor.events['drain']['events'] == [old_event]
    retained = source.queue if platform == 'native_pc' else source.events
    assert not [event for event in retained if event['sequence'] > max(source.commits)]
    case.advance(1.75, amount=75)
    assert source.poll().kind == 'sample'
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert archive['metadata']['final_counter_status'] == 'unknown'
    assert archive['statistics']['ended'] is False
    assert archive['statistics']['terminal_time_known'] is False
    assert old_local(archive)['observed_dps'] is None
    assert old_local(archive)['observed_damage'] == 375
    assert archive['last_sample']['frame'] == old_sample['frame']
    assert archive['last_sample']['game_time'] == 1
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    assert source.runtime.sessions.multiplayer.result()['players'][2]['coverage_complete'] is False
    assert max(source.commits) == old_event['sequence'] + 1
    source.poll()
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_defense_assist_cross_scope_collection_mode_is_a_new_owner(platform):
    case = OwnedScopeEnd(platform, phase=4, mode='all')
    case.mode = 'local'
    if platform == 'android':
        case.fixture.mode = 'local'
    successor, archive = case.finish(phase=5)
    assert successor.kind == 'sample'
    assert archive['event_status'] == 'finished' and archive['event_error'] is None
    assert archive['last_sample']['multiplayer']['collection_mode'] == 'all'
    assert old_local(archive)['observed_damage'] == 300
    assert archive['statistics']['game_time'] == 1
    assert case.fixture.runtime.sessions.multiplayer.result()['collection_mode'] == 'local'
    case.advance(2, amount=75)
    case.fixture.poll()
    assert case.fixture.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_defense_assist_recovers_closed_capture_after_missing_page(platform):
    case = OwnedScopeEnd(platform, phase=4, mode='all')
    source = case.fixture
    case.advance(1.25, amount=75)
    retained = deepcopy(source.queue if platform == 'native_pc' else source.events)
    commits = list(source.commits)
    install_range_reader(case, missing=True)
    case.advance(1.5, phase=5)
    with pytest.raises(StreamGap, match='incomplete retained partial prefix'):
        source.poll()
    assert source.commits == commits
    assert (source.queue if platform == 'native_pc' else source.events) == retained
    assert source.runtime.sessions.adapter.event_stream.sequence == commits[-1]
    assert source.runtime.display_sample()['multiplayer']['players'][2]['observed_damage'] == 300
    assert source.runtime.sessions.event_status == 'gap'

    install_range_reader(case)
    with pytest.raises(CaptureRetry, match='awaits its current-scope head'):
        source.poll()
    assert source.commits == commits
    case.advance(1.75, amount=75)
    recovered = source.poll()
    sessions = source.runtime.sessions
    assert recovered.kind == 'sample' and sessions.event_status == 'recording'
    assert source.commits[-1] == commits[-1] + 2
    assert sessions.adapter.event_stream.baseline_sequence == commits[-1] + 1
    archive, = sessions.pop_archives()
    assert archive['event_status'] == 'gap' and old_local(archive)['observed_damage'] == 300
    source.poll()
    player = sessions.multiplayer.result()['players'][2]
    assert player['observed_damage'] == 75 and player['coverage_complete'] is False
    assert sessions.adapter.statistics.event_coverage_broken

    replay = BattleSessions(recovered.feed)
    for observation in case.records:
        assert replay.consume(observation_from_json(asdict(observation)))
    assert list(replay.pop_archives()) == [archive]
    assert replay.multiplayer.result() == sessions.multiplayer.result()
    assert replay.adapter.event_stream.sequence == source.commits[-1]


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_same_scope_mode_change_does_not_rebind_multiplayer_owner(platform):
    case = OwnedScopeEnd(platform, phase=4, mode='all')
    source = case.fixture
    identity = deepcopy(source.runtime.sessions.multiplayer.result()['context_identity'])
    commits = list(source.commits)
    retained = deepcopy(source.queue if platform == 'native_pc' else source.events)
    case.mode = 'local'
    if platform == 'android':
        source.mode = 'local'
    case.advance(1.5)
    source.poll()
    result = source.runtime.sessions.multiplayer.result()
    assert result['status'] == 'gap' and result['collection_mode'] == 'all'
    assert result['context_identity'] == identity
    assert result['players'][2]['observed_damage'] == 300
    assert max(source.commits) == commits[-1]
    assert source.runtime.sessions.adapter.event_stream.sequence == commits[-1]
    assert (source.queue if platform == 'native_pc' else source.events) == retained
    assert len(source.runtime.sessions.pop_archives()) == 0


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('fault', ['account', 'epoch', 'sequence', 'clock', 'build'])
def test_defense_assist_raw_replay_keeps_account_source_and_clock_guards(platform, fault):
    case = OwnedScopeEnd(platform, phase=4, mode='all')
    successor, archive = case.finish(phase=5)
    assert archive['event_status'] == 'finished'
    sample, evidence = deepcopy(successor.sample), deepcopy(successor.autochess_successor)
    if fault == 'account':
        sample['autochess_context']['players'][0]['uid'] += '-different'
    elif fault in ('epoch', 'sequence'):
        evidence['before'][fault] += 1
    elif fault == 'clock':
        evidence['before']['game_time'] = 0
    else:
        sample['battle_metadata']['source_build'] += '-different'
    replay = BattleSessions(successor.feed)
    for record in case.records[:-1]:
        assert replay.consume(record)
    assert replay.consume(replace(successor, sample=sample, autochess_successor=evidence))
    rejected, = replay.pop_archives()
    assert rejected['event_status'] == 'gap'
    assert rejected['statistics']['game_time'] == 1
