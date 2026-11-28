"""Proved zero consumption is not an unverified hit or nominal damage."""
import json
from pathlib import Path
import subprocess
from copy import deepcopy

from event_probe import MUMU_CONTRACT, NATIVE_PC_CONTRACT
from multiplayer_battle import MultiplayerBattleStatistics
from test_multiplayer_native_context import consume, context, member, player, stamp

ROOT = Path(__file__).resolve().parents[1]


def test_exact_target_and_unique_hp_writer_prove_no_consumption_on_both_transports():
    result = subprocess.run(['node', 'tests/event_probe_hp_noop_fixture.js'], cwd=ROOT,
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    reports = json.loads(result.stdout)
    for platform, cases in reports.items():
        contract = NATIVE_PC_CONTRACT if platform == 'native_pc' else MUMU_CONTRACT
        for report in cases.values():
            assert report['noConsumption'] is True
            assert report['mark']['sequence'] == 1
            raw, = report['batch']['events']
            assert raw['kind'] == 'damage' and raw['amount'] == 40 and raw['real_delta'] == 0
            quality = {k: v for k, v in contract.normalize_quality(report['batch']).items() if k != 'events'}
            assert not quality['enemy_damage_unknown']
            meter = MultiplayerBattleStatistics()
            members = [member(3, uid=1010, cid='char_147_shining')]
            metadata = dict(platform='native_pc', stage_id='Activities/ACT3AUTOCHESS/level_act3autochess_m04')
            consume(meter, 0, native=context(0, members=members), battle_metadata=metadata)
            event = deepcopy(raw)
            event['native_autochess_scope'] = dict(stamp(when=1), frame=30)
            result = consume(meter, 1, [event], native=dict(context(1, members=members), frame=30),
                             quality=quality, frame=30, battle_metadata=metadata)
            actor, = player(result, 3)['actor_ledgers']
            ledger = actor['ledger']
            assert ledger['observed_hits'] == 0 and ledger['unverified_hits'] == 0
            assert ledger['known_hp_damage'] == 0 and ledger['complete'] is True
            # Delivery replay cannot introduce the absent settlement hit either.
            again = consume(meter, 1, [event], native=dict(context(1, members=members), frame=30),
                            quality=quality, frame=30, battle_metadata=metadata)
            assert player(again, 3)['actor_ledgers'] == player(result, 3)['actor_ledgers']
