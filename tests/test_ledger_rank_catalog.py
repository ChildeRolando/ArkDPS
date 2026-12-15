"""An enemy rank affects only the boss filter. Old captures keep their original input."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path

import pytest

from battle_history import BattleRecord, HistoryError
from battle_lifecycle import BattleFeed, BattleSessions
from capture_battles import observation_from_json
from event_probe import reset_probe_cursor
import boss_catalog as catalog
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_hp_interval_integration import INTERVAL_CID, ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_ledger_only_statistics import archive, components, statistics
from test_ledger_unapplied import reports
from test_multiplayer_native_context import consume, context, member


def test_rank_snapshot_matches_every_legacy_level_and_has_an_independent_source():
    digest = catalog.capture_rank_catalog()
    assert digest == catalog.CURRENT_RANKS
    raw = (catalog.RANKS_DIR / (digest + '.json')).read_bytes()
    assert sha256(raw).hexdigest() == digest
    version = json.loads(raw)
    assert version['source_sha256'] == 'fac8ac3c16498f599bec979ec781e556c3879972d8cb0ee53c03586f56dfe625'
    old = json.loads(catalog.CATALOG_PATH.read_bytes())['enemyData']
    assert len(version['ranks']) == 1856
    assert all(version['ranks'][key] == value['enemyLevel'] for key, value in old.items())
    for key, level in version['ranks'].items():
        assert catalog.classify_boss(key, catalog=digest) is (level == 'BOSS')


def test_builder_rejects_unpinned_or_ambiguous_data():
    build = run_path(str(Path(__file__).resolve().parents[1] / 'tools/build_enemy_ranks.py'))['snapshot']
    row = dict(enemyId='enemy_unknown', enemyLevel='ELITE', linkEnemies=['enemy_unrelated'])
    source = json.dumps(dict(enemyData={'enemy_unknown': row})).encode()
    assert json.loads(build(source, sha256(source).hexdigest()))['ranks'] == {'enemy_unknown': 'ELITE'}
    with pytest.raises(ValueError, match='digest'):
        build(source, '0' * 64)
    for change in (dict(enemyLevel='UNSUPPORTED'), dict(enemyId='enemy_unrelated')):
        raw = json.dumps(dict(enemyData={'enemy_unknown': dict(row, **change)})).encode()
        with pytest.raises(ValueError, match='rank'):
            build(raw, sha256(raw).hexdigest())


def test_unavailable_or_corrupt_snapshot_never_inherits_a_classification(tmp_path, monkeypatch):
    path = tmp_path / (catalog.CURRENT_RANKS + '.json')
    path.write_bytes(b'{"ranks":{"enemy_1506_patrt":"NORMAL"}}')
    monkeypatch.setattr(catalog, 'RANKS_DIR', tmp_path)
    assert catalog.capture_rank_catalog() == 'unavailable'
    for pin in ('unavailable', [], '../invalid', '0' * 64, catalog.CURRENT_RANKS):
        assert catalog.classify_boss('enemy_1506_patrt', catalog=pin) is None
    assert catalog.classify_boss('enemy_1506_patrt') is True


def test_desktop_annotates_only_the_c8_host_envelope_without_mutating_the_producer():
    feed = BattleFeed()
    for capability in (5, 6, 7, 8):
        drain = dict(partial_damage_version=8, atomic_hp_settlement_version=capability)
        events = dict(drain=drain)
        expected = deepcopy(events)
        observed = feed._emit('sample', events=events)
        assert events == expected and observed.events['drain'] == expected['drain']
        if capability == 8:
            assert observed.events['enemy_rank_catalog'] == catalog.CURRENT_RANKS
        else:
            assert observed.events == expected


@pytest.mark.parametrize('target,is_boss', [('enemy_10252_dctmcn', False), ('enemy_10250_dctmst', False),
                                            ('enemy_1599_dctwch', True), ('enemy_1599_dctwch_extra', None)])
def test_one_resource_payment_and_separate_classification(target, is_boss):
    lanes = []
    for pin in (None, 'unavailable', catalog.CURRENT_RANKS):
        stats = statistics(capability=8)
        stats.enemy_rank_catalog = pin
        stats.observe_boss_damage(complete=True)
        stats.record_damage_settlement(1, 'local', 'char_a', 7, 'char_a', target, '77', 'instance', 35,
                                       None, False, 1, None, None, None, hp_evidence=True,
                                       damage_components=components(0, nominal=35, terminal='alive', pair=(35, 35)))
        result = stats.result()
        assert result.get('enemy_rank_catalog') == pin
        row = result['rows']['char_a']
        lanes.append(row['settled_damage'])
        boss = row['boss_damage']
        known = pin == catalog.CURRENT_RANKS and is_boss is not None
        assert boss['complete'] is known
        assert boss['known_hp_damage'] == (35 if known and is_boss else 0)
        assert boss['unverified_hits'] == int(not known)
    assert lanes[0] == lanes[1] == lanes[2] and lanes[0]['known_hp_damage'] == 35


def test_direct_collection_desktop_replay_and_history_bind_the_same_snapshot(reports, tmp_path):
    report = reports['mixed']
    _, observer, capture, raw = ordinary(report, 'native_pc', capability=8)
    direct = capture.sample()
    assert direct['enemy_rank_catalog'] == catalog.CURRENT_RANKS
    assert observer.acknowledged == len(raw)
    stats = terminal_history_roundtrip(report, tmp_path, capability=8)
    assert stats['enemy_rank_catalog'] == catalog.CURRENT_RANKS
    saved = json.loads(next(tmp_path.glob('*.json')).read_bytes())
    assert BattleRecord.from_dict(saved).statistics['enemy_rank_catalog'] == catalog.CURRENT_RANKS
    old = archive()
    assert 'enemy_rank_catalog' not in BattleRecord.from_dict(old).statistics
    for pin in (False, '', '../unknown', None):
        saved['statistics']['enemy_rank_catalog'] = pin
        with pytest.raises(HistoryError, match='rank catalog'):
            BattleRecord.from_dict(saved)


def test_player_projections_inherit_one_catalog_without_changing_the_shared_prefix(reports):
    report = reports['mixed']
    identity = report['events'][0]['native_autochess_scope']
    members = [member(3, uid=301, cid=ROOT_CID), member(1, uid=101, cid=INTERVAL_CID)]
    original = deepcopy(report)
    meter = MultiplayerBattleStatistics(enemy_rank_catalog=catalog.CURRENT_RANKS)
    for when in (0, 1):
        native = dict(context(when, root=identity['scope_key'], phase=identity['phase'],
                              native_round=identity['round'], members=members), collection_mode='all')
        consume(meter, when, report['events'] if when else (), native=native, quality=quality(report, capability=8))
    assert report == original and len(meter._players) >= 2
    for player in meter._players.values():
        assert player.statistics.result()['enemy_rank_catalog'] == catalog.CURRENT_RANKS


@pytest.mark.parametrize('pin', [catalog.CURRENT_RANKS, 'unavailable'])
def test_retained_round_carries_its_own_rank_through_live_and_replay(monkeypatch, reports, pin):
    import test_autochess_scope_end as owner
    from test_boss_round_transition_tail import checkpoint_handoff
    from test_pc_serial_clock_reset_end import CollectorClockBattle

    class Source(CollectorClockBattle):
        def __init__(self):
            super().__init__()
            reset_probe_cursor(self.observer)
            self.observer.read_round_start_range = self.read_range

        def read_range(self, after, through):
            events = [e for e in self.queue if after < e['sequence'] <= through]
            return dict(self.batch(through), events=deepcopy(events))

        def quality(self):
            return dict(super().quality(), partial_damage_version=8, atomic_hp_settlement_version=8)

        def advance(self, when, events=(), **kwargs):
            expanded = []
            for original in events:
                hit, commit = deepcopy(reports['limited']['events'])
                n = self.sequence + len(expanded) + 1
                for i, event in enumerate((hit, commit)):
                    event.update(sequence=n + i, frame=original['frame'], game_time=original['game_time'],
                                 native_autochess_scope=deepcopy(original['native_autochess_scope']))
                hit.update(source=original['source'], source_character_uid=original['source_character_uid'],
                           target='enemy_1599_dctwch')
                hit['proof']['atomic_hp_pending'].update(root_frame_id=n, frame_id=n)
                body = commit['proof']['atomic_hp_commit']
                body['root_frame_id'] = n
                body['frames'][0].update(source=hit['source'], source_character_uid=hit['source_character_uid'],
                                         frame_id=n, event_sequence=n)
                body['components'][0].update(target_cid=hit['target'], frame_id=n, entry_sequence=n - 1, exit_sequence=n)
                body['transfers'][0][0] = n
                expanded.extend((hit, commit))
            super().advance(when, expanded, **kwargs)

    def check(sessions, expected):
        assert sessions.generation == 2 and sessions.event_status == 'recording'
        assert sessions.adapter.statistics.enemy_rank_catalog == expected
        assert sessions.multiplayer_error is None
        rows = []
        for player in sessions.multiplayer._players.values():
            assert player.statistics.enemy_rank_catalog == expected
            rows.extend(r for r in player.statistics.result()['rows'].values()
                        if r.get('settled_damage', {}).get('observed_hits'))
        row, = rows
        assert row['settled_damage']['known_hp_damage'] == 32
        boss = row['boss_damage']['settled_damage']
        assert (boss['known_hp_damage'], boss['unverified_hits']) == (
            (32, 0) if expected == catalog.CURRENT_RANKS else (0, 2))

    monkeypatch.setattr(owner, 'CrossingPcBattle', Source)
    case = owner.OwnedScopeEnd('native_pc', phase=6, mode='all')
    source = case.fixture
    with monkeypatch.context() as scoped:
        scoped.setattr('battle_lifecycle.capture_rank_catalog', lambda: pin)
        held = checkpoint_handoff(case)
    assert held.kind == 'preparing'
    head = source.poll()
    assert set(head.events) == {'sequence', 'scope_successor_head'}
    case.advance(2, phase=6, amount=25)
    source.poll()
    assert source.commits == [0, 2, 4, 6, 8]
    check(source.runtime.sessions, pin)
    for old in (False, True):
        replay = BattleSessions(source.runtime.feed.id)
        for observation in case.records:
            record = asdict(observation)
            if old:
                (record.get('events') or {}).pop('enemy_rank_catalog', None)
            assert replay.consume(observation_from_json(record))
        check(replay, None if old else pin)
