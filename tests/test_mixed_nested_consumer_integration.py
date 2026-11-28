"""Mixed producer facts reach the existing solo/player/Boss ledgers once."""
import json
from pathlib import Path
import subprocess

import pytest

from boss_catalog import classify_boss
from test_nested_elemental_chain_integration import (
    accounts, test_multi_stage_certificates_keep_amounts_owners_and_replay_once as _solo,
    test_solo_and_multiplayer_use_same_certificates_without_same_name_leak as _players)


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producer():
    run = subprocess.run(['node', 'tests/event_probe_mixed_nested_fixture.js'], cwd=ROOT,
                         capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
    result = json.loads(run.stdout)
    for backend in result.values():
        backend['valid'] = list(backend['valid'].values())
    return result


@pytest.mark.parametrize('platform', ['mumu', 'native_pc'])
def test_solo_conserves_owned_hp_and_repeat_read_is_idempotent(producer, platform):
    for report in producer['android' if platform == 'mumu' else platform]['valid']:
        records = report['batch']['events']
        _identities, _nominal, hp, _hits, _overkill = accounts(records)
        expected = report['expected']
        # Input HP intervals are independent of emitted certificates and totals.
        parent = expected['parent']
        expected_hp = parent['hp_before'] - parent['hp_after'] + sum(
            c['hp_before'] - c['hp_after'] for c in expected['children'])
        assert sum(hp.values()) == pytest.approx(expected_hp), report['name']
        assert all(classify_boss(e['target']) is True for e in records
                   if e['kind'] == 'damage_settlement')
    _solo(producer, platform)


@pytest.mark.parametrize('platform', ['android', 'native_pc'])
@pytest.mark.parametrize('mode', ['all', 'local'])
def test_player_identity_and_same_cid_neighbor_remain_isolated(producer, platform, mode):
    _players(producer, platform, mode)
