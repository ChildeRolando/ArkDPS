"""Canonical HP evidence stays an internal, positional consumer decision."""
from copy import deepcopy

import pytest

from event_probe import event_processing_payload
from event_stream import EventStream, StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from stats_core import Statistics
from test_atomic_hp_direct_interval_protocol import direct_prefix
from test_atomic_hp_main_integration import ordinary
from test_multiplayer_native_context import consume, context, member, player, stamp


DECLARED = dict(partial_damage_version=8, atomic_hp_settlement_version=3,
                quality_contract_version=1, source_attribution_version=1)


def mixed_prefix(spoof=None):
    events, body, _ = direct_prefix()
    earlier, owner = events[:2]
    earlier.update(settlement_complete=True, shield_absorbed=0, nominal_amount=2, killed=False)
    # No amount change can identify this hit's provenance: the owning receipt
    # is what certifies it, while the earlier complete hit explicitly falls back.
    owner.update(amount=5, settlement_complete=True, shield_absorbed=0, nominal_amount=5, killed=False)
    if spoof is not None:
        earlier['hp_evidence'] = spoof
        owner['hp_evidence'] = not spoof
    return events, body


def report(events):
    return dict(events=events, mark=dict(frame=30, game_time=1, sequence=events[-1]['sequence']),
                batch=DECLARED)


def assert_hp_evidence(lane, *, canonical_hits, canonical_hp, legacy_hits=0, legacy_hp=0,
                       unverified_hits=0, unverified_hp=0):
    assert lane['hp_evidence'] == dict(version=1,
        observed_hits=canonical_hits + legacy_hits + unverified_hits,
        canonical_hits=canonical_hits, canonical_hp_damage=canonical_hp,
        legacy_complete_hits=legacy_hits, legacy_complete_hp_damage=legacy_hp,
        unverified_hits=unverified_hits, unverified_hp_damage=unverified_hp,
        missing_hits=0)


@pytest.mark.parametrize('spoof', [True, False])
@pytest.mark.parametrize('legacy_complete', [True, False])
def test_same_amount_receipt_and_raw_same_named_fields_cannot_select_hp_evidence(spoof, legacy_complete):
    events, _ = mixed_prefix(spoof)
    events[0]['settlement_complete'] = legacy_complete
    _, observer, capture, records = ordinary(report(events), 'native_pc')
    frozen = deepcopy(records)
    result = capture.sample()
    lane = result['rows']['char_test']['settled_damage']
    assert (lane['known_hp_damage'], lane['observed_hits']) == (12, 3)
    assert_hp_evidence(lane, canonical_hits=2, canonical_hp=10,
                       legacy_hits=int(legacy_complete), legacy_hp=2 if legacy_complete else 0,
                       unverified_hits=int(not legacy_complete), unverified_hp=0 if legacy_complete else 2)
    assert 'hp_evidence' not in event_processing_payload(records[0], atomic_hp={1: None})
    observer.records = deepcopy(records)
    replay = capture.sample()
    assert replay['rows'] == result['rows']
    assert records == frozen and observer.acknowledged == records[-1]['sequence']


def test_bad_receipt_preflight_does_not_partially_reduce_hp_evidence_or_ack():
    events, body = mixed_prefix(True)
    body['intervals'][0]['hp_debit'] += 1
    _, observer, capture, _ = ordinary(report(events), 'native_pc')
    with pytest.raises(StreamGap, match='atomic HP'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == 0
    assert observer.ack_calls == [0]


def test_bad_multiplayer_receipt_keeps_every_player_hp_evidence_unmodified():
    events, body = mixed_prefix(True)
    for event in events:
        event['native_autochess_scope'] = stamp(when=1, collection_mode='all')
    body['intervals'][0]['hp_debit'] += 1
    native = lambda when: dict(context(when, members=[member(3, uid=101, cid='char_test')]),
                              collection_mode='all')
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=DECLARED)
    consume(meter, 1, events, native=native(1), quality=DECLARED)
    assert meter._sequence == 0
    assert all(not lane.statistics.settled for lane in meter._players.values())


@pytest.mark.parametrize('mode', ['all', 'local'])
@pytest.mark.parametrize('inner_player', [1, 3])
def test_hp_evidence_follows_exact_role_uid_and_local_player_scope(mode, inner_player):
    events, body = mixed_prefix(True)
    for event in events:
        event['native_autochess_scope'] = stamp(when=1, collection_mode=mode)
        if event['kind'] == 'damage_settlement':
            event.update(source='char_outer' if event['target_uid'] == '502' else 'char_inner',
                         source_character_uid=301 if event['target_uid'] == '502' else 101)
    for node in body['frames']:
        node.update(source='char_outer' if node['target_index'] == 0 else 'char_inner',
                    source_character_uid=301 if node['target_index'] == 0 else 101)
    members = [member(3, uid=301, cid='char_outer'), member(inner_player, uid=101, cid='char_inner'),
               member(1 if inner_player == 3 else 3, uid=999, cid='char_inner')]
    native = lambda when: dict(context(when, members=members), collection_mode=mode)
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=DECLARED)
    result = consume(meter, 1, events, native=native(1), quality=DECLARED)
    actors = {(index, row['actor_uid']): row['ledger']
              for index in range(1, 5) for row in player(result, index)['actor_ledgers']}
    assert_hp_evidence(actors[3, 301], canonical_hits=1, canonical_hp=5)
    if mode == 'all' or inner_player == 3:
        assert_hp_evidence(actors[inner_player, 101], canonical_hits=1, canonical_hp=5,
                           legacy_hits=1, legacy_hp=2)
    else:
        assert (inner_player, 101) not in actors
    assert all(lane['observed_hits'] == 0 for (_, uid), lane in actors.items() if uid == 999)
    assert consume(meter, 1, deepcopy(events), native=native(1), quality=DECLARED) == result


def bare_stream(version=8):
    stats = Statistics('hp-evidence', 0, event_coverage=True)
    stats.partial_damage_enabled = stats.settlement_enabled = True
    stats.damage_settlement_version = version
    stats.atomic_hp_settlement_version = 3
    stats.register_source('char_test', 'char_test')
    stats.snapshot(0, {'char_test': {'damage': 0, 'healing': 0}})
    stats.advance(1)
    return stats, EventStream(stats, session=stats.session, baseline_frame=0, baseline_sequence=0)


def settlement_payload():
    return dict(session='hp-evidence', sequence=1, frame=30, game_time=1, source='char_test',
                source_character_uid=101, kind='damage_settlement', amount=5,
                target='enemy_cross_target', target_uid='501', target_instance='0x10000',
                damage_type=2, settlement_complete=False, shield_absorbed=None,
                settlement_identity=('local', 'char_test', 101))


@pytest.mark.parametrize('flag', [0, 1, 'canonical', {}, []])
def test_internal_evidence_requires_literal_bool(flag):
    stats, stream = bare_stream()
    with pytest.raises(StreamGap, match='HP evidence'):
        stream.accept(None, (), False, False, False, flag, **settlement_payload())
    assert not stats.settled and stream.sequence == 0


@pytest.mark.parametrize('version, kind', [(7, 'damage_settlement'), (8, 'damage')])
def test_internal_evidence_requires_v8_settlement_kind(version, kind):
    stats, stream = bare_stream(version)
    event = settlement_payload()
    event['kind'] = kind
    with pytest.raises(StreamGap, match='HP evidence'):
        stream.accept(None, (), False, False, False, True, **event)
    assert not stats.settled and stream.sequence == 0


def test_internal_evidence_is_positional_only_and_not_a_wire_keyword():
    stats, stream = bare_stream()
    with pytest.raises(TypeError):
        stream.accept(hp_evidence=True, **settlement_payload())
    assert not stats.settled and stream.sequence == 0


@pytest.mark.parametrize('route', ['normal', 'unknown', 'elemental', 'world_only', 'wrong_world_scope'])
def test_adapter_routing_preserves_only_the_internal_hp_decision(monkeypatch, route):
    events, _ = mixed_prefix()
    _, _, capture, _ = ordinary(report(events), 'native_pc')
    adapter = capture.adapter
    stats = adapter.statistics
    stats.advance(1)
    event = settlement_payload()
    event.pop('settlement_identity')
    event.update(session=stats.session, replay_record=deepcopy(events[1]))
    event['replay_record']['sequence'] = event['sequence']
    seen = []
    original = stats.record_damage_settlement
    def observe(*args, **kwargs):
        seen.append((kwargs.get('hp_evidence'), kwargs.get('world_only')))
        return original(*args, **kwargs)
    monkeypatch.setattr(stats, 'record_damage_settlement', observe)
    if route in ('unknown', 'elemental'):
        event['source'] = None
    if route == 'elemental':
        event['damage_type'] = 5
        stats.record_settlement_bar('501', 'enemy_cross_target', '0x10000', 'local', 'char_test', 101)
    if route in ('world_only', 'wrong_world_scope'):
        adapter._events_only = True
        adapter._world_context = context(1, members=[member(3, uid=101, cid='char_test')])
        adapter._world_previous_context = None
        adapter._world_actor_lookup = adapter._world_previous_actor_lookup = None
        raw = dict(event['replay_record'], native_autochess_scope=stamp(when=1))
        event['replay_record'] = raw
        adapter._world_identity = (stamp()['scope_key'], 4, 4)
        if route == 'wrong_world_scope':
            adapter._world_identity = ('other-world', 4, 4)
    adapter.accept_event(True, **event)
    assert seen == ([] if route == 'wrong_world_scope' else [(True, route == 'world_only')])
    if route == 'wrong_world_scope':
        assert not stats.settled and adapter.event_stream.sequence == 1
