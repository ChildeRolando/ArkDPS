"""A typed old prefix can close while final counter/time evidence remains absent."""
from copy import deepcopy
from dataclasses import asdict, replace
import pytest
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from test_autochess_scope_end import OwnedScopeEnd, old_local
from test_autochess_defense_assist_handoff import install_range_reader


def tail_case(platform='native_pc', *, start=0, suffix=False):
    case = OwnedScopeEnd(platform, phase=5, mode='all', start=start)
    install_range_reader(case)
    case.advance(1.25, amount=75)
    case.advance(1.5, next_round=True, amount=25 if suffix else None)
    first = case.fixture.poll()
    assert first.kind == 'preparing'
    assert case.fixture.runtime.sessions.adapter.event_stream.sequence == 2
    return case


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_accepted_tail_then_closed_successor_keeps_amount_without_final_clock(platform):
    case = tail_case(platform)
    source = case.fixture
    accepted = deepcopy(source.runtime.sessions.latest_sample)
    case.advance(1.75)
    source.poll()
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished' and archive['event_error'] is None
    assert old_local(archive)['observed_damage'] == 375
    assert {k: v for k, v in archive['last_sample'].items() if k != 'multiplayer'} == {k: v for k, v in accepted.items() if k != 'multiplayer'}
    assert archive['metadata']['final_counter_status'] == 'unknown'
    assert archive['metadata']['event_source_prefix_complete'] is True
    assert archive['statistics']['game_time'] == 1.25
    assert source.commits[-1] == 2
    assert source.runtime.sessions.adapter.statistics.end_time is None
    assert all(p.statistics.end_time is None for p in source.runtime.sessions.multiplayer._players.values())
    lane, = [a['ledger'] for a in old_local(archive)['actor_ledgers'] if a['ledger']['observed_hits']]
    assert lane['observed_damage_complete'] is True
    assert lane['observed_dps'] is None and lane['terminal_time_known'] is False
    replay = BattleSessions(case.records[-1].feed)
    for record in case.records:
        assert replay.consume(observation_from_json(asdict(record)))
    restored, = replay.pop_archives()
    assert restored == archive


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_current_suffix_is_only_consumed_by_new_owner(platform):
    case = tail_case(platform, suffix=True)
    source = case.fixture
    assert source.commits[-1] == 2
    retained = source.queue if platform == 'native_pc' else source.events
    assert [x['sequence'] for x in retained if x['sequence'] > source.commits[-1]] == [3]
    case.advance(1.75)
    source.poll()
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert old_local(archive)['observed_damage'] == 375
    assert source.commits[-1] == 3
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 25


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_fragment_origin_cannot_gain_full_coverage_from_a_tail(platform):
    case = tail_case(platform, start=.5)
    case.advance(1.75)
    case.fixture.poll()
    archive, = case.fixture.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'gap'
    assert old_local(archive)['observed_damage'] == 375


@pytest.mark.parametrize('fault', ['quality', 'scope', 'roots', 'generation', 'mode', 'epoch', 'sequence', 'clock', 'process_birth'])
def test_consumed_tail_receipt_is_not_a_blanket_successor_certificate(fault):
    case = tail_case()
    source = case.fixture
    case.advance(1.75)
    observation = source.runtime._acquire(source.collector, source.observer)
    sessions = source.runtime.sessions
    stream = sessions.adapter.event_stream
    assert sessions._accepted_successor_tail_closes_prefix(observation, stream)
    evidence = deepcopy(observation.autochess_successor)
    after = evidence['after']
    if fault == 'process_birth':
        sample = deepcopy(observation.sample)
        sample['native_window_guard']['process_instance_before'][1] += 1
        sample['native_window_guard']['process_instance_after'][1] += 1
        observation = replace(observation, sample=sample)
    elif fault == 'quality': after['skill_unknown'] = True
    elif fault == 'scope': after['native_autochess_context']['scope_key'] += ':bad'
    elif fault == 'roots': after['native_identity']['controller'] = '0x999999'
    elif fault == 'generation': after['native_generation'] += 1
    elif fault == 'mode': after['native_autochess_context']['collection_mode'] = 'local'
    elif fault == 'epoch': after['epoch'] = evidence['before']['epoch'] - 1
    elif fault == 'clock': after['frame'] -= 1
    else: after['sequence'] += 1
    malformed = replace(observation, autochess_successor=evidence)
    cursor = list(source.commits)
    assert not sessions._accepted_successor_tail_closes_prefix(malformed, stream)
    assert source.commits == cursor and stream.sequence == 2


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_later_current_facts_use_existing_bounded_partial_proof(platform):
    case = tail_case(platform)
    case.advance(1.75, amount=25)
    case.fixture.poll()
    archive, = case.fixture.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert old_local(archive)['observed_damage'] == 375
    assert case.fixture.commits[-1] == 3
    assert case.fixture.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 25


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_a_later_old_tail_replaces_only_the_same_owned_cursor(platform):
    case = tail_case(platform)
    source = case.fixture
    first = deepcopy(source.runtime.sessions.adapter.event_stream.received[2])
    case.advance(1.75)
    record = deepcopy(first)
    record.update(sequence=3, frame=source.frame, game_time=source.when)
    record['native_autochess_scope'].update(frame=source.frame, game_time=source.when)
    if platform == 'native_pc':
        source.sequence += 1
        source.queue.append(record)
    else:
        source.events.append(record)
    source.poll()
    assert source.runtime.sessions.adapter.event_stream.sequence == 3
    assert source.commits[-1] == 3
    case.advance(2)
    source.poll()
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert old_local(archive)['observed_damage'] == 450
    assert archive['last_sample']['game_time'] == 1
    assert archive['statistics']['ended'] is False


def test_actor_skill_does_not_get_a_fabricated_terminal_endpoint():
    case = OwnedScopeEnd('native_pc', phase=5, mode='all')
    source = case.fixture
    install_range_reader(case)
    case.advance(1.125, amount=0)
    skill = source.queue[-1]
    skill.update(kind='skill_start', amount=1, skill_method='Character.OnSkillStart',
                 skill_key='held_skill', skill_id='held_skill', skill_wait_for_end=True)
    source.poll()
    case.advance(1.25, amount=75)
    case.advance(1.5, next_round=True)
    source.poll()
    case.advance(1.75)
    source.poll()
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert archive['statistics']['ended'] is False
    assert archive['metadata']['final_time_status'] == 'unknown'
    local = old_local(archive)
    assert local['observed_dps'] is None
    assert local['statistics']['ended'] is False
    assert all(not row.get('lifecycle_terminal_complete') for row in local['statistics']['rows'].values())
    assert any(row['skill_active_seconds'] is None and row['skill_coverage_complete'] is False for row in local['statistics']['rows'].values())


def test_lifetime_reset_cannot_close_the_previous_accepted_tail():
    from event_probe import reset_probe_cursor, StreamGap
    case = tail_case()
    source = case.fixture
    cursor = list(source.commits)
    reset_probe_cursor(source.observer)
    case.advance(1.75)
    with pytest.raises(StreamGap, match='lifetime'):
        source.poll()
    assert source.commits == cursor
    assert not source.runtime.sessions.pop_archives()


def test_true_frida_lost_ack_is_retried_before_the_prefix_closes(monkeypatch):
    import test_boss_round_transition_tail as existing
    original = existing.OwnedScopeEnd
    owned = []
    def remember(*args, **kwargs):
        result = original(*args, **kwargs)
        owned.append(result)
        return result
    monkeypatch.setattr(existing, 'OwnedScopeEnd', remember)
    existing.test_real_frida_unknown_tail_ack_retries_without_new_read_or_double_count(monkeypatch)
    case, = owned
    archive, = case.fixture.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert old_local(archive)['observed_damage'] == 375
    assert archive['statistics']['ended'] is False
    assert archive['metadata']['final_time_status'] == 'unknown'


def test_an_unissued_metadata_flag_cannot_close_an_old_scope():
    case = OwnedScopeEnd('native_pc', phase=5, mode='all')
    source = case.fixture
    source.runtime.sessions.metadata['scope_successor_tail_through'] = 1
    case.advance(1.5, next_round=True)
    observation = source.runtime._acquire(source.collector, source.observer)
    assert not source.runtime.sessions._accepted_successor_tail_closes_prefix(
        observation, source.runtime.sessions.adapter.event_stream)


@pytest.mark.parametrize('fault', ['open', 'quality', 'receipt_missing'])
def test_actual_closure_rejection_records_finite_failure_context(fault):
    import json
    case = tail_case()
    source = case.fixture
    case.advance(1.75)
    observation = source.runtime._acquire(source.collector, source.observer)
    sessions = source.runtime.sessions
    if fault == 'receipt_missing':
        sessions.capture.scope_successor_window = None
    else:
        evidence = deepcopy(observation.autochess_successor)
        if fault == 'open': evidence['after']['active'] = 1
        else: evidence['after']['skill_unknown'] = True
        observation = replace(observation, autochess_successor=evidence)
    assert sessions._finish_at_verified_watermark(observation) is False
    value = sessions.metadata['final_event_boundary_failure']
    assert value['version'] == 1 and value['reason'] == 'successor_unverified'
    assert value['stream_clock_matches_snapshot'] is False
    assert all(type(x) is bool or x is None for k, x in value.items() if k not in ('version', 'reason'))
    assert '0x' not in json.dumps(value) and 'UID' not in json.dumps(value)
    frozen = deepcopy(value)
    sessions._remember_final_boundary_failure(observation, sessions.adapter.event_stream, 'terminal_unverified')
    assert sessions.metadata['final_event_boundary_failure'] == frozen


def test_failure_summary_sanitizer_rejects_text_and_preserves_legacy_absence():
    from battle_lifecycle import _sanitize_final_boundary_failure, _FINAL_BOUNDARY_FLAGS
    assert _sanitize_final_boundary_failure(None) is None
    value = dict(version=1, reason='successor_unverified', **{key: None for key in _FINAL_BOUNDARY_FLAGS})
    assert _sanitize_final_boundary_failure(dict(value, private_text='secret0x123')) == value
    assert _sanitize_final_boundary_failure(dict(value, version=True)) is None
    assert _sanitize_final_boundary_failure(dict(value, reason='secret0x123')) is None
    assert _sanitize_final_boundary_failure(dict(value, hooks_empty=1)) is None


@pytest.mark.parametrize('fault', ['event_status', 'prefix', 'counter', 'time', 'statistics', 'player', 'rate', 'error'])
def test_history_unknown_terminal_time_requires_the_exact_format_contract(fault):
    from battle_history import BattleRecord, HistoryError
    case = tail_case()
    case.advance(1.75)
    case.fixture.poll()
    archive, = case.fixture.runtime.sessions.pop_archives()
    record = BattleRecord.from_archive(archive)
    restored = BattleRecord.from_dict(record.to_dict())
    assert restored.to_dict() == record.to_dict()
    value = record.to_dict()
    if fault == 'event_status': value['event_status'] = 'gap'
    elif fault == 'prefix': value['metadata'].pop('event_source_prefix_complete')
    elif fault == 'counter': value['metadata']['final_counter_status'] = 'verified'
    elif fault == 'time': value['metadata'].pop('final_time_status')
    elif fault == 'statistics': value['statistics'].pop('terminal_time_known')
    elif fault == 'error': value['event_error'] = 'unknown'
    else:
        player = next(x for x in value['last_sample']['multiplayer']['players'] if x.get('statistics'))
        if fault == 'rate': player['observed_dps'] = 999
        else: player['statistics'].pop('terminal_time_known')
    with pytest.raises(HistoryError):
        BattleRecord.from_dict(value)


def test_closed_prefix_repeated_poll_cannot_duplicate_an_archive_or_amount():
    case = tail_case()
    source = case.fixture
    case.advance(1.75)
    source.poll()
    archive, = source.runtime.sessions.pop_archives()
    source.poll()
    assert not source.runtime.sessions.pop_archives()
    assert old_local(archive)['observed_damage'] == 375
    assert source.commits[-1] == 2


@pytest.mark.parametrize('fault', ['actor_rate', 'row_rate', 'global_rate', 'global_ledger_rate'])
def test_history_rejects_fabricated_whole_cycle_rates_for_unknown_terminal_time(fault):
    from battle_history import BattleRecord, HistoryError
    case = tail_case()
    case.advance(1.75)
    case.fixture.poll()
    archive, = case.fixture.runtime.sessions.pop_archives()
    value = BattleRecord.from_archive(archive).to_dict()
    player = next(p for p in value['last_sample']['multiplayer']['players'] if p.get('actor_ledgers'))
    actor = player['actor_ledgers'][0]
    row = player['statistics']['rows'][actor['owner_id']]
    if fault.startswith('global'):
        from test_battle_history import archive as ordinary_archive
        template = next(iter(ordinary_archive()['statistics']['rows'].values()))
        global_row = dict(deepcopy(template), **deepcopy(row))
        value['statistics']['rows'] = {actor['owner_id']: global_row}
        BattleRecord.from_dict(deepcopy(value))
        if fault == 'global_rate': global_row['observed_dps'] = 123
        else: global_row['settled_damage']['observed_dps'] = 123
    elif fault == 'actor_rate':
        actor['ledger']['observed_dps'] = row['settled_damage']['observed_dps'] = 123
    else: row['observed_dps'] = 123
    with pytest.raises(HistoryError):
        BattleRecord.from_dict(value)
