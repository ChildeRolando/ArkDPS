"""An enemy rank affects only the boss filter. Old captures keep their original input."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path

import pytest

from battle_history import BattleRecord, HistoryError
from battle_lifecycle import BattleFeed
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
