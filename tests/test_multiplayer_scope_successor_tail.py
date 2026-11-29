"""Successor bounds never turn old-scope multiplayer facts into a new owner."""
from copy import deepcopy

import pytest

from event_probe import reset_probe_cursor
from event_stream import StreamGap
from test_autochess_scope_end import OwnedScopeEnd
from test_pc_serial_clock_reset_end import CollectorClockBattle


def owned_tail(monkeypatch):
    import test_autochess_scope_end

    class Source(CollectorClockBattle):
        def __init__(self):
            super().__init__()
            reset_probe_cursor(self.observer)

    monkeypatch.setattr(test_autochess_scope_end, 'CrossingPcBattle', Source)
    case = OwnedScopeEnd('native_pc', phase=6, mode='all')
    source = case.fixture
    source.observer.read_round_start_range = lambda after, through: dict(
        source.batch(through), events=deepcopy([event for event in source.queue
                                              if after < event['sequence'] <= through]))
    owner = deepcopy(source.runtime.sessions.multiplayer)
    case.advance(1.25, amount=75)
    case.advance(1.5, next_round=True)
    observation = source.poll()
    assert observation.kind == 'preparing'
    assert 'scope_successor_tail' in observation.events
    return source, owner, observation


def consume_tail(owner, observation, *, evidence=None, **options):
    evidence = observation.events if evidence is None else evidence
    return owner.consume(
        observation.sample, observation.roster, evidence['sequence'], evidence['drain'],
        mark=evidence['after'], round_id=owner._base_round,
        successor_tail=evidence, **options,
    )


def damage(owner):
    return owner.result()['players'][2]['observed_damage']


def test_old_boss_tail_uses_same_owner_once_and_only_actual_record_clock(monkeypatch):
    source, owner, observation = owned_tail(monkeypatch)
    context, fingerprint = deepcopy(owner._context), owner._context_fingerprint
    identity = owner._base_round, owner._sample_session, owner._native_session, owner._scope
    quality = [(player.statistics.event_coverage_broken, player.statistics.settlement_stream_incomplete)
               for player in owner._players.values()]
    assert damage(owner) == 300
    result = consume_tail(owner, observation)
    assert damage(owner) == 375
    assert owner._context == context and owner._active_context == context
    assert owner._context_fingerprint == fingerprint
    assert (owner._base_round, owner._sample_session, owner._native_session, owner._scope) == identity
    assert owner._now == 1.25 < observation.sample['game_time']
    assert owner._frame == observation.events['drain']['events'][-1]['frame']
    assert owner._terminal_tail is False and owner._successor_tail is False
    assert quality == [(player.statistics.event_coverage_broken, player.statistics.settlement_stream_incomplete)
                       for player in owner._players.values()]
    assert consume_tail(owner, observation) == result
    assert damage(owner) == 375
    assert source.commits == [0, 1, 2]


@pytest.mark.parametrize('fault', ['old_scope', 'mode', 'sequence', 'accepted_owner',
                                  'source', 'conflict_replay', 'ordinary_stage', 'terminal'])
def test_successor_tail_rechecks_raw_evidence_and_owner_without_applying(monkeypatch, fault):
    source, owner, observation = owned_tail(monkeypatch)
    evidence = deepcopy(observation.events)
    if fault == 'conflict_replay':
        consume_tail(owner, observation)
    before = deepcopy(owner.result())
    if fault in ('old_scope', 'mode', 'sequence', 'conflict_replay'):
        record = evidence['scope_successor_tail']['pages'][0]['batch']['events'][0]
        if fault == 'old_scope':
            record['native_autochess_scope']['round'] += 1
        elif fault == 'mode':
            record['native_autochess_scope']['collection_mode'] = 'local'
        elif fault == 'sequence':
            record['sequence'] += 1
        else:
            record['amount'] += 1
        evidence['drain']['events'] = deepcopy(evidence['scope_successor_tail']['pages'][0]['batch']['events'])
    elif fault == 'accepted_owner':
        owner._sample_session = 'another-host-session'
    elif fault == 'source':
        evidence['before']['native_process_pid'] += 1
    elif fault == 'ordinary_stage':
        observation.sample['battle_metadata']['stage_id'] = 'ordinary-stage'
    with pytest.raises(StreamGap):
        consume_tail(owner, observation, evidence=evidence, terminal=fault == 'terminal')
    assert owner.result() == before
    assert owner._successor_tail is False and owner._terminal_tail is False
    assert source.commits == [0, 1, 2]


def test_public_true_is_not_a_successor_tail_certificate(monkeypatch):
    _, owner, observation = owned_tail(monkeypatch)
    before = deepcopy(owner.result())
    with pytest.raises(StreamGap):
        owner.consume(observation.sample, observation.roster, observation.events['sequence'],
                      observation.events['drain'], mark=observation.events['after'],
                      round_id=owner._base_round, successor_tail=True)
    assert owner.result() == before

def test_successor_tail_archive_keeps_final_coverage_and_whole_cycle_unknown(monkeypatch, tmp_path):
    from panel_model import RateBasis
    from test_autochess_scope_end import selected_effective

    source, _, observation = owned_tail(monkeypatch)
    old_last_sample = deepcopy(source.runtime.sessions.capture.last_sample)
    source.advance(1.75)
    assert source.poll().kind == 'preparing'
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert archive['metadata']['final_counter_status'] == 'unknown'
    assert archive['last_sample']['frame'] == old_last_sample['frame']
    assert archive['last_sample']['game_time'] == old_last_sample['game_time']
    assert archive['last_sample']['captured_monotonic'] == old_last_sample['captured_monotonic']
    player = archive['last_sample']['multiplayer']['players'][2]
    assert player['observed_damage'] == 375
    assert player['damage'] is None and player['dps'] is None
    assert player['coverage_complete'] is True
    assert player['observed_dps'] is None
    assert player['statistics']['ended'] is False
    assert player['statistics']['terminal_time_known'] is False
    ledger, = player['actor_ledgers']
    assert ledger['ledger']['complete'] is True
    assert ledger['ledger']['observed_damage_complete'] is True
    assert ledger['ledger']['skill_split_complete'] is False
    entry, = selected_effective(tmp_path, archive, RateBasis.FULL_CYCLE)
    assert entry['value'] == 375
    assert entry['rate'] is None
