"""Certified trees pass through the existing owner and Boss subsets once."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from multiplayer_battle import MultiplayerBattleStatistics
from test_multiplayer_native_context import consume, context, member, player, stamp
from test_nested_elemental_chain_integration import (
    accounts, quality_of,
    test_multi_stage_certificates_keep_amounts_owners_and_replay_once as _solo,
    test_solo_and_multiplayer_use_same_certificates_without_same_name_leak as _isolation)


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producer():
    run = subprocess.run(['node', 'tests/event_probe_nested_tree_fixture.js'], cwd=ROOT,
                         capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
    result = json.loads(run.stdout)
    for backend in result.values():
        backend['valid'] = list(backend['valid'].values())
    return result


@pytest.mark.parametrize('platform', ['mumu', 'native_pc'])
def test_solo_ledger_accepts_tree_and_ignores_repeated_delivery(producer, platform):
    _solo(producer, platform)


@pytest.mark.parametrize('platform', ['android', 'native_pc'])
@pytest.mark.parametrize('mode', ['all', 'local'])
def test_boss_subset_and_player_amounts_survive_json_roundtrip(producer, platform, mode):
    _isolation(producer, platform, mode)
    for report in producer[platform]['valid']:
        records = json.loads(json.dumps(report['batch']['events']))
        identities, _nominal, expected, _hits, _overkill = accounts(records)
        members = [member(3, uid=uid, cid=cid) for cid, uid in identities.items()]
        meter = MultiplayerBattleStatistics()
        metadata = dict(platform=platform, stage_id='Activities/ACT3AUTOCHESS/level_act3autochess_m03')
        consume(meter, 0, native=dict(context(0, members=members), collection_mode=mode),
                battle_metadata=metadata)
        for event in records:
            event['native_autochess_scope'] = dict(stamp(when=event['game_time'], collection_mode=mode),
                                                  frame=event['frame'])
        when = report['mark']['game_time']
        native = dict(context(when, members=members), collection_mode=mode, frame=report['mark']['frame'])
        result = consume(meter, when, records, native=native, quality=quality_of(report, platform),
                         frame=report['mark']['frame'], battle_metadata=metadata)
        rows = player(result, 3)['statistics']['rows']
        boss = {row['cid']: row['boss_damage'] for row in rows.values()}
        assert sum(lane['effective_damage'] for lane in boss.values()) == report['expected']['total']
        for cid, amount in expected.items():
            assert boss[cid]['effective_damage'] == amount
            assert boss[cid]['unverified_hits'] == 0
            assert boss[cid]['complete'] is True
        assert consume(meter, when, deepcopy(records), native=native, quality=quality_of(report, platform),
                       frame=report['mark']['frame'], battle_metadata=metadata) == result
