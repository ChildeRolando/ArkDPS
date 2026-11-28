"""Real producer actor-quality certificates isolate quality, never target amounts."""
import json
from pathlib import Path
import subprocess

import pytest

from multiplayer_battle import MultiplayerBattleStatistics
from test_multiplayer_native_context import consume, context, member, stamp, hit, player


@pytest.fixture(scope='module')
def producer_cases():
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(['node', str(root / 'tests/event_probe_actor_quality_fixture.js')],
        cwd=root, capture_output=True, text=True, encoding='utf-8', check=True, timeout=20)
    return json.loads(completed.stdout)['results']


def test_real_pc_and_android_source_witnesses(producer_cases):
    assert len(producer_cases) == 18
    for row in producer_cases:
        assert row['localized'] is (row['fault'] is None)
        assert row['quality']['enemy_damage_unknown'] is True
        assert not any(e['kind'] == 'damage_settlement' and e.get('settlement_complete') is True
                       for e in row['events'])


def test_actual_native_plan_owned_replay_has_no_live_field_fallback():
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(['node', str(root / 'tests/event_probe_actor_quality_owned_fixture.js')],
        cwd=root, capture_output=True, text=True, encoding='utf-8', check=True, timeout=20)
    rows = json.loads(completed.stdout)['results']
    assert len(rows) == 5
    for row in rows:
        assert row['late_live_reads'] == 0
        assert row['unknown'] is True
        assert row['unlocalized'] is (row['fault'] not in (None, 'target_identity'))
        assert row['entryComplete'] is (row['fault'] != 'missing_source')


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('fault', [None, 'source_uid'])
def test_actual_producer_quality_isolated_in_shared_consumer(producer_cases, platform, fault):
    good = next(row for row in producer_cases if row['platform'] == platform and row['fault'] is None)
    actual = next(row for row in producer_cases if row['platform'] == platform and row['fault'] == fault)
    issue = good['issues'][0]
    scope = issue['native_autochess_scope']
    native = lambda when: dict(context(when, root=scope['scope_key'], phase=scope['phase'],
        native_round=scope['round'], members=[member(3, uid=101, cid='char_shared'),
                                            member(3, uid=302, cid='char_clean')]), collection_mode=scope['collection_mode'],
        **({'match_key':good['context']['match_key']} if platform == 'mumu' else {}))
    event_scope = stamp(when=1, root=scope['scope_key'], phase=scope['phase'],
                        native_round=scope['round'], collection_mode=scope['collection_mode'])
    metadata = dict(platform='native_pc' if platform == 'native_pc' else 'android',
                    stage_id='Activities/ACT3AUTOCHESS/level_act3autochess_m12')
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), battle_metadata=metadata)
    # The shared consumer accepts the producer's enemy_damage declarations.
    # This helper supplies modern aliases by default; make those aliases carry
    # the actual producer values rather than the helper's always-clean defaults.
    quality = dict(actual['quality'],
        damage_settlement_ready=actual['quality']['enemy_damage_ready'],
        damage_settlement_unknown=actual['quality']['enemy_damage_unknown'])
    result = consume(meter, 2, [
        hit(1, 3, 1, 0, uid=101, cid='char_shared', settlement_complete=False,
            event_scope=event_scope),
        hit(2, 3, 1, 75, uid=302, cid='char_clean', event_scope=event_scope)],
        native=native(2), quality=quality, battle_metadata=metadata)
    lanes = {row['cid']: row['ledger'] for row in player(result, 3)['actor_ledgers']}
    assert lanes['char_shared']['complete'] is False
    assert lanes['char_clean']['effective_damage'] == 75
    assert lanes['char_clean']['unverified_hits'] == 0
    assert lanes['char_clean']['complete'] is (fault is None)
    diagnostic = result['settlement_quality_diagnostic']
    assert diagnostic['localization'] == ('owner' if fault is None else 'global_unlocalized')
    assert diagnostic['validated_source_uids'] == ([101] if fault is None else [])

@pytest.mark.parametrize('bad', [False, True])
def test_first_quality_diagnostic_is_finite_detached_and_json_safe(bad):
    meter = MultiplayerBattleStatistics()
    native = lambda when: dict(context(when, members=[member(3)]), collection_mode='local')
    metadata = dict(platform='native_pc', stage_id='Activities/ACT3AUTOCHESS/level_act3autochess_m12')
    consume(meter, 0, native=native(0), battle_metadata=metadata)
    point = dict(frame=30, game_time=1., sequence=1,
                 reason='nested modifier changed target settlement scope')
    if bad:
        point.update(frame=True, game_time=10**1000, sequence=2**53,
                     reason='C:/private/token', private='C:/private/secret')
    quality = dict(damage_settlement_unknown=True, enemy_damage_unknown=True,
        damage_settlement_source_quality_version=1, damage_settlement_unlocalized_unknown=True,
        damage_settlement_source_issues=[], damage_settlement_first_issue=point)
    result = consume(meter, 2, [hit(1, 3, 1, 75)], native=native(2),
                     quality=quality, battle_metadata=metadata)
    diagnostic = result['settlement_quality_diagnostic']
    assert diagnostic['localization'] == 'global_unlocalized'
    assert diagnostic['validated_source_issue_count'] is None
    assert diagnostic['validated_source_uids'] == []
    assert diagnostic['scope'] == dict(phase=4, round=4)
    expected = dict(reason_code='unknown') if bad else dict(
        frame=30, game_time=1., sequence=1, reason_code='nested_scope')
    assert diagnostic['producer_first_issue'] == expected
    encoded = json.dumps(diagnostic, allow_nan=False)
    assert 'C:/private' not in encoded and 'char_' not in encoded and 'scope_key' not in encoded
    assert json.loads(encoded) == diagnostic
    diagnostic['producer_first_issue']['reason_code'] = 'changed'
    assert meter.result()['settlement_quality_diagnostic']['producer_first_issue'] == expected
    # A later declaration cannot overwrite the first accepted failure witness.
    again = consume(meter, 3, native=native(3), quality=quality, battle_metadata=metadata)
    assert again['settlement_quality_diagnostic']['producer_first_issue'] == expected
    assert player(again, 3)['actor_ledgers'][0]['ledger']['effective_damage'] == 75
    next_scope = dict(context(4, phase=5, members=[member(3)]), collection_mode='local')
    fresh = consume(meter, 4, native=next_scope, battle_metadata=metadata)
    assert 'settlement_quality_diagnostic' not in fresh


def test_owner_diagnostic_upgrades_to_first_global_only():
    meter = MultiplayerBattleStatistics()
    native = lambda when: dict(context(when, members=[member(3)]), collection_mode='local')
    metadata = dict(platform='native_pc', stage_id='Activities/ACT3AUTOCHESS/level_act3autochess_m12')
    consume(meter, 0, native=native(0), battle_metadata=metadata)
    issue = dict(source='char_367_swllow', source_character_uid=301, frame=30, game_time=1,
                 native_autochess_scope=stamp(when=1, collection_mode='local'))
    quality = dict(damage_settlement_unknown=True, enemy_damage_unknown=True,
        damage_settlement_source_quality_version=1, damage_settlement_unlocalized_unknown=False,
        damage_settlement_source_issues=[issue],
        damage_settlement_first_issue=dict(frame=30, game_time=1, sequence=1,
            reason='unverified enemy settlement domain'))
    owner = consume(meter, 2, [hit(1, 3, 1, 75)], native=native(2),
                    quality=quality, battle_metadata=metadata)
    assert owner['settlement_quality_diagnostic']['localization'] == 'owner'
    assert owner['settlement_quality_diagnostic']['observed_at'] == dict(frame=60, game_time=2)
    quality.update(damage_settlement_unlocalized_unknown=True)
    global_result = consume(meter, 3, native=native(3), quality=quality, battle_metadata=metadata)
    saved = global_result['settlement_quality_diagnostic']
    assert saved['localization'] == 'global_unlocalized'
    assert saved['observed_at'] == dict(frame=90, game_time=3)
    assert saved['producer_first_issue'] == dict(frame=30, game_time=1, sequence=1,
                                               reason_code='target_domain')
    quality['damage_settlement_first_issue'] = dict(frame=120, game_time=4, sequence=2,
        reason='nested modifier changed target settlement scope')
    later = consume(meter, 4, native=native(4), quality=quality, battle_metadata=metadata)
    assert later['settlement_quality_diagnostic'] == saved
    assert player(later, 3)['actor_ledgers'][0]['ledger']['effective_damage'] == 75


@pytest.mark.parametrize('context_value', ['C:/private/token', [1], True, 9])
def test_malformed_diagnostic_context_cannot_throw_or_leak(context_value):
    meter = MultiplayerBattleStatistics()
    meter._note_settlement_quality_failure(dict(autochess_context=context_value,
        frame=True, game_time=10**1000), dict(damage_settlement_first_issue=dict(
        frame='C:/private/token', game_time=10**1000, sequence=False,
        reason='C:/private/token')), 'global_invalid')
    diagnostic = meter._settlement_quality_failure
    assert diagnostic['scope'] == diagnostic['observed_at'] == {}
    assert diagnostic['producer_first_issue'] == dict(reason_code='unknown')
    assert 'C:/private' not in json.dumps(diagnostic, allow_nan=False)
