"""A same-target MaxHP change must not erase or inflate the following hit."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from acceptance.verify_live_events import _single_settlement_event
from event_probe import NATIVE_PC_CONTRACT
from multiplayer_battle import MultiplayerBattleStatistics
from test_multiplayer_native_context import consume, context, member, player, stamp


ROOT = Path(__file__).resolve().parents[1]
ACTOR = 'char_4010_etlchi'
ROLE_UID = 1010


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(
        ['node', 'tests/event_probe_max_hp_adjustment_fixture.js'], cwd=ROOT,
        encoding='utf-8', capture_output=True, timeout=30, check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('case,max_before,max_after,hp_before,hp_rebased,hp_after,nominal', [
    ('live_shape', 3715, 3640, 3715, 3640, 2905.149996191263, 734.8500038087368),
    ('lethal', 3802, 3727, 554, 554 * 3727 / 3802, 0, 734.8500038087368),
])
def test_max_hp_resize_and_native_attack_keep_separate_endpoints(
        reports, platform, case, max_before, max_after, hp_before, hp_rebased, hp_after, nominal):
    result = reports[platform][case]
    assert result['writerAttempts'] == 3
    hp, = [event for event in result['batch']['events'] if event['kind'] == 'enemy_hp']
    hit, = [event for event in result['batch']['events'] if event['kind'] == 'damage_settlement']
    assert [hp['hp_before'], hp['hp_after'], hp['enemy_max_hp']] == pytest.approx(
        [hp_before, hp_rebased, max_after])
    assert hit['source'] == ACTOR and hit['source_character_uid'] == ROLE_UID
    assert hit['settlement_complete'] is True and hit['shield_absorbed'] == 0
    assert hit['killed'] is (hp_after == 0)
    assert [hit['hp_before'], hit['hp_after'], hit['real_delta'], hit['amount'], hit['nominal_amount']] == pytest.approx(
        [hp_rebased, hp_after, hp_after - hp_rebased, hp_rebased - hp_after, nominal])
    proof = hit['proof']
    assert proof['evidence_method'] == 'Unit.OnTakeDamage+Entity.OnAttributeDirty+Entity.ApplyModifier'
    assert proof['target_callback_checkpoint']['hp_before'] == hp_before
    resize = proof['target_max_hp_adjustment']
    assert resize == {
        'version': 1, 'method': 'Entity.OnAttributeDirty',
        'target_uid': hit['target_uid'], 'frame': hit['frame'], 'game_time': hit['game_time'],
        'hp_before': hp_before, 'hp_after': hp['hp_after'],
        'max_hp_before': max_before, 'max_hp_after': max_after,
    }
    assert _single_settlement_event(hit) is True


def test_native_autochess_held_callbacks_keep_exact_scope_and_use_no_late_reads(reports):
    report = reports['native_pc']['owned_autochess']
    assert report['heldResult'] == {'complete': [True] * 10, 'late_live_reads': 0}
    hp, hit = report['batch']['events']
    assert (hp['kind'], hit['kind']) == ('enemy_hp', 'damage_settlement')
    assert hp['native_autochess_scope'] == hit['native_autochess_scope']
    scope = hit['native_autochess_scope']
    mark = report['mark']['native_autochess_context']
    assert (scope['status'], scope['verified_same_frame'], scope['round']) == ('available', True, 7)
    assert scope['scope_key'] == mark['scope_key']
    assert (hit['amount'], hit['settlement_complete']) == (734.8500038087368, True)
    assert _single_settlement_event(hit) is True


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('fault', ['unobserved_rebase', 'concurrent_setter', 'fake_rebase', 'unmatched_debit'])
def test_max_hp_resize_never_certifies_an_unexplained_debit(reports, platform, fault):
    hit, = [event for event in reports[platform][fault]['batch']['events']
            if event['kind'] == 'damage_settlement']
    assert (hit['amount'], hit['settlement_complete']) == (0, False)
    assert 'target_max_hp_adjustment' not in hit['proof']


@pytest.mark.parametrize('section,field,value', [
    ('target_max_hp_adjustment', 'target_uid', 'other'),
    ('target_max_hp_adjustment', 'frame', 483),
    ('target_max_hp_adjustment', 'max_hp_after', 3641),
    ('target_callback_checkpoint', 'returned', False),
    ('target_callback_checkpoint', 'hp_before', 3640),
    ('hit', 'amount', 809.8500038087368),
    ('hit', 'hp_before', 3715),
    ('hit', 'shield_absorbed', 1),
])
def test_independent_verifier_rejects_contradictory_resize_witness(reports, section, field, value):
    hit = deepcopy(reports['native_pc']['owned_autochess']['batch']['events'][-1])
    receipt = hit if section == 'hit' else hit['proof'][section]
    receipt[field] = value
    with pytest.raises(ValueError, match='invalid target MaxHP adjustment checkpoint'):
        _single_settlement_event(hit)


@pytest.mark.parametrize('case,expected_hp,expected_overkill', [
    ('live_shape', 734.8500038087368, 0),
    ('lethal', 554 * 3727 / 3802, 734.8500038087368 - 554 * 3727 / 3802),
])
def test_autochess_ledger_counts_only_the_attack_once(reports, case, expected_hp, expected_overkill):
    report = reports['native_pc'][case]
    meter = MultiplayerBattleStatistics()
    members = [member(3, uid=ROLE_UID, cid=ACTOR), member(1, uid=2010, cid=ACTOR)]
    metadata = dict(platform='native_pc', stage_id='Activities/ACT3AUTOCHESS/level_act3autochess_m04')
    consume(meter, 0, native=context(0, members=members), battle_metadata=metadata)
    records = deepcopy(report['batch']['events'])
    for event in records:
        event['native_autochess_scope'] = dict(stamp(when=event['game_time']), frame=event['frame'])
    frame, when = report['mark']['frame'], report['mark']['game_time']
    observed = dict(context(when, members=members), frame=frame)
    quality = {key: value for key, value in NATIVE_PC_CONTRACT.normalize_quality(report['batch']).items()
               if key != 'events'}
    result = consume(meter, when, records, native=observed, quality=quality, frame=frame, battle_metadata=metadata)
    lane = player(result, 3)['actor_ledgers'][0]['ledger']
    assert (lane['observed_hits'], lane['unverified_hits']) == (1, 0)
    assert lane['known_hp_damage'] == pytest.approx(expected_hp)
    assert lane['effective_damage_by_type'] == {'physical': pytest.approx(expected_hp)}
    assert lane['overkill_damage'] == pytest.approx(expected_overkill)
    assert all(actor['ledger']['observed_hits'] == 0 for actor in player(result, 1)['actor_ledgers'])
    assert consume(meter, when, records, native=observed, quality=quality, frame=frame, battle_metadata=metadata) == result
