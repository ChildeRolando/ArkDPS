"""Reset-domain prefixes retain unconsumed damage; never retime old records."""
from copy import deepcopy
from dataclasses import asdict

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_probe import StreamGap, _ROUND_START_BINDING
from event_capture import CaptureRetry
from test_boss_round_transition_tail import boss, local_damage
from test_event_probe_round_start_contract import inputs
from test_pc_serial_clock_reset_end import reset_native_clock


def install_observed_zero_receipt(case, *, version=3, previous_clock=None, observed_zero=None):
    source = case.fixture
    zero = source.observer.mark() if observed_zero is None else deepcopy(observed_zero)
    _, declarations, _ = inputs(events=[])
    quality = deepcopy(declarations['autochess_round_start']['quality'])
    quality['damage_settlement_scope'] = zero['damage_settlement_scope']
    point = {key: deepcopy(zero[key]) for key in _ROUND_START_BINDING}
    point.update(version=version, source_method='BattleController.ClearRunTimeData',
                 native_fixed_time='0', frame=0, game_time=0, sequence=zero['sequence'],
                 epoch=zero['epoch'], active=0,
                 native_autochess_context=deepcopy(zero['native_autochess_context']),
                 quality=quality, live_character_collection_empty=True)
    if version >= 2:
        point['live_character_data_uids'] = []
    if version == 3:
        point['previous_clock'] = deepcopy(previous_clock)
    original = source.observer.read_baseline

    def retained(through):
        return dict(original(through), autochess_round_start=deepcopy(point),
                    autochess_round_start_events=deepcopy([event for event in (source.queue if hasattr(source, 'queue') else source.events)
                        if point['sequence'] < event['sequence'] <= through]),
                    autochess_round_start_events_complete=True)

    source.observer.read_baseline = retained
    return point


def test_reset_without_old_domain_closing_evidence_keeps_unconsumed_tail(boss):
    case, source = boss, boss.fixture
    case.advance(1.25, amount=75)
    old = deepcopy(source.queue[-1])
    case.advance(1.5, phase=6, next_round=True)
    reset_native_clock(case)
    case.advance(.5)
    with pytest.raises(StreamGap):
        source.poll()
    assert source.queue == [old] and max(source.commits) == 1
    assert local_damage(source) == 300


def test_new_zero_origin_does_not_silently_ack_unconsumed_old_combat_tail(boss):
    case, source = boss, boss.fixture
    case.advance(1.25, amount=75)
    old = deepcopy(source.queue[-1])
    case.advance(1.5, phase=6, next_round=True)
    reset_native_clock(case)
    point = install_observed_zero_receipt(case, previous_clock={
        'frame': 45, 'game_time': 1.5, 'native_fixed_time': str(3 << 31)})
    assert point['sequence'] == old['sequence'] == 2
    case.advance(.5, amount=75)
    held = source.poll()
    assert held.kind == 'preparing' and max(source.commits) == 2
    assert local_damage(source) == 375 and len(source.queue) == 1
    assert source.runtime.sessions.capture.last_sample['game_time'] == 1
    assert held.events['drain']['events'] == [old]
    source.poll()
    # A real new origin certifies the new clock only. It cannot count as an
    # actual old-prefix read or charge the old 75 to the new owner.
    archives = list(source.runtime.sessions.pop_archives())
    assert archives[0]['last_sample']['multiplayer']['players'][2]['observed_damage'] == 375
    assert source.queue == [] and max(source.commits) == 3
    assert local_damage(source) == 75


@pytest.mark.parametrize('version', [1, 2])
def test_legacy_origin_waits_without_ack_then_a_complete_v3_reply_recovers(boss, version):
    case, source = boss, boss.fixture
    case.advance(1.25, amount=75)
    case.advance(1.5, phase=6, next_round=True)
    reset_native_clock(case)
    observed_zero = source.observer.mark()
    install_observed_zero_receipt(case, version=version, observed_zero=observed_zero)
    case.advance(.5, amount=75)
    old_capture = source.runtime.sessions.capture
    records = len(case.records)
    with pytest.raises(CaptureRetry):
        source.poll()
    assert source.runtime.sessions.capture is old_capture
    assert local_damage(source) == 300 and max(source.commits) == 1
    assert len(source.queue) == 2 and len(case.records) == records
    # Install the stronger complete source reply, not a host-patched old point.
    install_observed_zero_receipt(case, observed_zero=observed_zero, previous_clock={
        'frame': 45, 'game_time': 1.5, 'native_fixed_time': str(3 << 31)})
    assert source.poll().kind == 'preparing'
    assert local_damage(source) == 375 and max(source.commits) == 2
    assert source.poll().kind == 'sample'
    assert local_damage(source) == 75 and max(source.commits) == 3


def prepared_reset_tail(case):
    source = case.fixture
    case.advance(1.25, amount=75)
    case.advance(1.5, phase=6, next_round=True)
    reset_native_clock(case)
    install_observed_zero_receipt(case, previous_clock={
        'frame': 45, 'game_time': 1.5, 'native_fixed_time': str(3 << 31)})
    case.advance(.5, amount=75)
    return source


@pytest.mark.parametrize('fault', ['frame_bool', 'frame_negative', 'frame_uint32_overflow',
    'fixed_mismatch', 'fixed_negative', 'closing_before_record', 'generation', 'birth', 'old_page_scope'])
def test_invalid_reset_closing_proof_never_changes_old_ledger_or_ack(boss, fault):
    source = prepared_reset_tail(boss)
    observation = source.runtime._acquire(source.collector, source.observer)
    raw = asdict(observation)
    tx = raw['events']['scope_successor_tail']
    point = tx['reset_origin']['drain']['autochess_round_start']
    clock = point['previous_clock']
    if fault == 'frame_bool':
        clock['frame'] = True
    elif fault == 'frame_negative':
        clock['frame'] = -1
    elif fault == 'frame_uint32_overflow':
        clock['frame'] = 1 << 32
    elif fault == 'fixed_mismatch':
        clock['native_fixed_time'] = '1'
    elif fault == 'fixed_negative':
        clock['native_fixed_time'] = '-1'
    elif fault == 'closing_before_record':
        clock.update(frame=30, game_time=1, native_fixed_time=str(1 << 32))
    elif fault == 'generation':
        point['native_generation'] += 1
    elif fault == 'birth':
        raw['sample']['native_window_guard']['process_instance_after'][1] += 1
    elif fault == 'old_page_scope':
        tx['pages'][0]['batch']['events'][0]['native_autochess_scope']['round'] += 1
        raw['events']['drain']['events'] = deepcopy(tx['pages'][0]['batch']['events'])
    replay = BattleSessions(source.runtime.feed.id)
    for record in boss.records:
        assert replay.consume(observation_from_json(asdict(record)))
    previous = deepcopy(replay.multiplayer.result())
    with pytest.raises(StreamGap):
        replay.consume(observation_from_json(raw))
    assert replay.multiplayer.result() == previous
    assert max(source.commits) == 1 and len(source.queue) == 2
    assert replay.consume(observation)
    assert replay.multiplayer.result()['players'][2]['observed_damage'] == 375


def test_reset_v3_page_retry_does_not_commit_then_exact_source_replies_recover(boss):
    source = prepared_reset_tail(boss)
    read = source.observer.read_round_start_range
    calls = []

    def temporary(after, through):
        calls.append((after, through))
        return dict(retry=True) if len(calls) == 1 else read(after, through)

    source.observer.read_round_start_range = temporary
    capture = source.runtime.sessions.capture
    records = len(boss.records)
    with pytest.raises(CaptureRetry):
        source.poll()
    assert source.runtime.sessions.capture is capture and local_damage(source) == 300
    assert max(source.commits) == 1 and len(boss.records) == records
    assert source.poll().kind == 'preparing'
    assert local_damage(source) == 375 and max(source.commits) == 2
    assert source.poll().kind == 'sample'
    assert local_damage(source) == 75 and max(source.commits) == 3
    replay = BattleSessions(source.runtime.feed.id)
    for record in boss.records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
    assert list(replay.pop_archives()) == list(source.runtime.sessions.pop_archives())


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_closed_capture_recovers_at_a_proved_reset_without_reducing_its_tail(boss, platform):
    if platform == 'native_pc':
        case, source = boss, prepared_reset_tail(boss)
    else:
        case, _ = prepared_android_reset_tail()
        source = case.fixture
    read = source.observer.read_round_start_range
    source.observer.read_round_start_range = lambda after, through: dict(read(after, through), events=[])
    with pytest.raises(StreamGap):
        source.poll()
    sessions = source.runtime.sessions
    assert sessions.capture.closed and source.commits[-1] == 1
    assert local_damage(source) == 300

    def wrong_suffix(after, through):
        batch = deepcopy(read(after, through))
        batch['events'][-1]['amount'] += 1
        return batch

    source.observer.read_round_start_range = wrong_suffix
    with pytest.raises(StreamGap):
        source.poll()
    assert sessions.capture.closed and source.commits[-1] == 1
    source.observer.read_round_start_range = read
    recovered = source.poll()
    assert recovered.kind == 'sample' and sessions.event_status == 'recording'
    assert sessions.adapter.event_stream.baseline_sequence == 2 and source.commits[-1] == 3
    assert local_damage(source) == 75
    source.poll()
    assert local_damage(source) == 75
    archive, = sessions.pop_archives()
    assert archive['event_status'] == 'gap'
    assert archive['last_sample']['multiplayer']['players'][2]['observed_damage'] == 300

    replay = BattleSessions(recovered.feed)
    assert sum('closed_reset_prefix' in (record.events or {}) for record in case.records) == 1
    for record in case.records:
        if 'closed_reset_prefix' in (record.events or {}):
            for fault in ('missing_pages', 'after', 'old_scope', 'changed_suffix', 'wrong_kind'):
                raw = asdict(record)
                evidence = raw['events']
                proof = evidence['closed_reset_prefix']
                if fault == 'missing_pages':
                    del evidence['closed_reset_prefix']
                elif fault == 'after':
                    proof['after'] -= 1
                elif fault == 'old_scope':
                    proof['pages'][0]['batch']['events'][0]['native_autochess_scope']['round'] += 1
                elif fault == 'changed_suffix':
                    proof['pages'][-1]['batch']['events'][-1]['amount'] += 1
                else:
                    raw['kind'] = 'preparing'
                sequence = replay.sequence
                with pytest.raises(StreamGap):
                    replay.consume(observation_from_json(raw))
                assert replay.sequence == sequence and replay.adapter.event_stream.sequence == 1
                assert replay.multiplayer.result()['players'][2]['observed_damage'] == 300
                assert list(replay.pop_archives()) == []
        assert replay.consume(observation_from_json(asdict(record)))
    assert list(replay.pop_archives()) == [archive]
    assert replay.multiplayer.result() == sessions.multiplayer.result()


def test_three_adjacent_reset_domains_keep_every_old_and_new_hit_once(boss):
    case, source = boss, boss.fixture
    observer = source.observer
    for cycle in range(3):
        case.advance(1.25, amount=75)
        case.advance(1.5, phase=6, next_round=True)
        # A physical guarded read can advance the sampler while event
        # publication is still pending. It consumes/ACKs no event prefix.
        source.collector.read_guarded_pair(source.collector.read_lifecycle())
        reset_native_clock(case)
        install_observed_zero_receipt(case, previous_clock={
            'frame': 45, 'game_time': 1.5, 'native_fixed_time': str(3 << 31)})
        case.advance(.5, amount=75)
        held = source.poll()
        assert held.kind == 'preparing'
        assert local_damage(source) == (375 if cycle == 0 else 150)
        assert max(source.commits) == 2 + cycle * 2 and len(source.queue) == 1
        assert source.poll().kind == 'sample'
        assert local_damage(source) == 75 and max(source.commits) == 3 + cycle * 2
        assert source.observer is observer and source.queue == []
    replay = BattleSessions(source.runtime.feed.id)
    for record in boss.records:
        assert replay.consume(observation_from_json(asdict(record)))
    archives = list(source.runtime.sessions.pop_archives())
    assert [item['last_sample']['multiplayer']['players'][2]['observed_damage']
            for item in archives] == [375, 150, 150]
    assert list(replay.pop_archives()) == archives
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()


def prepared_android_reset_tail():
    from test_autochess_scope_end import OwnedScopeEnd
    case = OwnedScopeEnd('android', phase=6, mode='all')
    source = case.fixture
    generation = [1]
    raw_mark = source.mark
    source.mark = lambda: dict(raw_mark(), native_generation=generation[0])
    case.raw_mark = source.mark

    def read_range(after, through):
        return dict(source.read_through(through), events=deepcopy([
            event for event in source.events if after < event['sequence'] <= through]))

    source.observer.read_round_start_range = read_range
    source.observer.stop = lambda: pytest.fail('shared reset recovery must not stop Android')
    case.advance(1.25, amount=75)
    old = deepcopy(source.events[-1])
    case.advance(1.5, phase=6, next_round=True)
    # Model the production adapter's measured +1 generation on clock
    # regression; its independent Android session/roots remain unchanged.
    generation[0] += 1
    case.extra_epoch += 1
    case.advance(0)
    install_observed_zero_receipt(case, previous_clock={
        'frame': 45, 'game_time': 1.5, 'native_fixed_time': str(3 << 31)})
    case.advance(.5, amount=75)
    return case, old


def test_android_uses_its_own_root_session_guard_for_reset_old_and_new_prefixes():
    case, old = prepared_android_reset_tail()
    source = case.fixture
    held = source.poll()
    assert held.kind == 'preparing' and held.events['drain']['events'] == [old]
    assert local_damage(source) == 375 and max(source.commits) == 2
    assert 'native_window_guard' not in held.sample
    assert source.poll().kind == 'sample'
    assert local_damage(source) == 75 and max(source.commits) == 3
    replay = BattleSessions(source.runtime.feed.id)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    assert replay.multiplayer.result() == source.runtime.sessions.multiplayer.result()
    assert list(replay.pop_archives()) == list(source.runtime.sessions.pop_archives())
