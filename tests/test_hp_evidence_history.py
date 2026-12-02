"""Optional HP provenance is preserved, validated, and never backfilled."""
from copy import deepcopy
import json

import pytest

from battle_history import BattleHistory, BattleRecord, HistoryError
from capture_battles import _recorded_settlement, _same_statistics
from test_battle_history import record
from test_multiplayer_native_history import native_record
from test_hp_evidence_ledger import statistics as evidence_statistics, record as admit_hit


def evidence():
    return dict(version=1, observed_hits=4, canonical_hits=1, canonical_hp_damage=3.,
                legacy_complete_hits=2, legacy_complete_hp_damage=5.,
                unverified_hits=1, unverified_hp_damage=4., missing_hits=1)


def summary(index=0):
    data = record(index).to_dict()
    data['statistics'].update(damage_settlement_version=8, atomic_hp_settlement_version=3)
    lane = dict(observed_hits=5, known_hp_damage=12., complete=False, hp_evidence=evidence())
    data['statistics']['rows']['a'].update(settled_damage=lane, partial_damage=deepcopy(lane),
                                          boss_damage=dict(settled_damage=deepcopy(lane)))
    return data


def lane(data):
    return data['statistics']['rows']['a']['settled_damage']


@pytest.mark.parametrize('capability', [3, 4])
def test_new_hp_source_summary_survives_save_and_readback_without_changing_other_fields(tmp_path, capability):
    data = summary()
    data['statistics']['atomic_hp_settlement_version'] = capability
    saved = BattleRecord.from_dict(data)
    history = BattleHistory(tmp_path)
    assert history.save(saved).written
    restored, = BattleHistory(tmp_path).get(saved.battle_id).records
    assert restored.to_dict() == saved.to_dict()
    assert restored.statistics['rows']['a']['settled_damage']['hp_evidence'] == evidence()


def test_older_capability_three_summary_without_hp_source_evidence_stays_without_it():
    data = summary()
    for scope in (data['statistics']['rows']['a'], data['statistics']['rows']['a']['boss_damage']):
        for field in ('settled_damage', 'partial_damage'):
            if field in scope:
                scope[field].pop('hp_evidence', None)
    restored = BattleRecord.from_dict(data).to_dict()
    assert restored == data
    assert 'hp_evidence' not in lane(restored)


@pytest.mark.parametrize('key,value', [
    ('version', True), ('version', 1.), ('version', 2),
    ('observed_hits', True), ('observed_hits', 4.), ('observed_hits', -1),
    ('canonical_hits', False), ('canonical_hits', -1),
    ('legacy_complete_hits', 2.), ('unverified_hits', None), ('missing_hits', False),
    ('canonical_hp_damage', True), ('canonical_hp_damage', -1), ('canonical_hp_damage', '3'),
    ('legacy_complete_hp_damage', float('nan')), ('unverified_hp_damage', float('inf')),
    ('canonical_hp_damage', 3.001), ('canonical_hits', 2), ('missing_hits', 2),
    ('complete', True),
])
def test_hp_evidence_rejects_wrong_types_extra_flags_and_inconsistent_sums(key, value):
    data = summary()
    lane(data)['hp_evidence'][key] = value
    with pytest.raises(HistoryError):
        BattleRecord.from_dict(data)


@pytest.mark.parametrize('remove', ['canonical_hits', 'unverified_hp_damage', 'missing_hits'])
def test_present_hp_evidence_requires_every_field(remove):
    data = summary()
    lane(data)['hp_evidence'].pop(remove)
    with pytest.raises(HistoryError, match='HP evidence fields'):
        BattleRecord.from_dict(data)


def test_zero_hit_source_cannot_claim_positive_hp_even_when_all_global_sums_match():
    data = summary()
    lane(data)['hp_evidence'].update(canonical_hits=0, legacy_complete_hits=3)
    with pytest.raises(HistoryError, match='amount without source hits'):
        BattleRecord.from_dict(data)


def test_hp_subtotals_allow_only_small_float_regrouping_without_certifying_a_false_zero():
    data = summary()
    target = lane(data)
    target.update(observed_hits=3, known_hp_damage=.3)
    target['hp_evidence'].update(observed_hits=2, canonical_hits=1, canonical_hp_damage=.1,
                                legacy_complete_hits=1, legacy_complete_hp_damage=.2,
                                unverified_hits=0, unverified_hp_damage=0.)
    # Keep the independent scope copies unchanged; this test concerns one lane.
    data['statistics']['rows']['a'].pop('partial_damage')
    assert BattleRecord.from_dict(data).statistics['rows']['a']['settled_damage']['known_hp_damage'] == .3
    target['known_hp_damage'] = 0.
    target['hp_evidence'].update(canonical_hp_damage=1e-10, legacy_complete_hp_damage=0.)
    with pytest.raises(HistoryError, match='HP sum differs'):
        BattleRecord.from_dict(data)


def test_present_mirrored_sources_must_agree_but_older_absent_projection_is_not_backfilled():
    data = summary()
    partial = data['statistics']['rows']['a']['partial_damage']
    partial['hp_evidence'].update(canonical_hits=2, legacy_complete_hits=1)
    with pytest.raises(HistoryError, match='mirrored HP evidence differs'):
        BattleRecord.from_dict(data)
    partial.pop('hp_evidence')
    result = BattleRecord.from_dict(data).to_dict()
    assert 'hp_evidence' not in result['statistics']['rows']['a']['partial_damage']


@pytest.mark.parametrize('version,capability', [(7, 3), (8, 1), (8, 2), (8, 3.), (8, True)])
def test_only_declared_capability_three_can_store_hp_source_evidence(version, capability):
    data = summary()
    data['statistics'].update(damage_settlement_version=version, atomic_hp_settlement_version=capability)
    with pytest.raises(HistoryError, match='requires capability three'):
        BattleRecord.from_dict(data)


@pytest.mark.parametrize('path', ['settled_damage', 'partial_damage', 'boss'])
def test_all_existing_settlement_projections_validate_present_hp_evidence(path):
    data = summary()
    row = data['statistics']['rows']['a']
    target = row['boss_damage']['settled_damage'] if path == 'boss' else row[path]
    target['hp_evidence']['unverified_hp_damage'] += 1
    with pytest.raises(HistoryError, match='HP sum differs'):
        BattleRecord.from_dict(data)


def test_readback_rejects_corrupted_hp_subtotals_instead_of_using_the_validated_cache(tmp_path):
    data = summary()
    history = BattleHistory(tmp_path)
    value = BattleRecord.from_dict(data)
    assert history.save(value).written
    path, = tmp_path.glob('*.json')
    raw = json.loads(path.read_text(encoding='utf-8'))
    lane(raw)['hp_evidence']['canonical_hp_damage'] += 1
    path.write_text(json.dumps(raw), encoding='utf-8')
    result = history.get(value.battle_id)
    assert not result.records and result.diagnostics


def test_overflowing_finite_hp_subtotals_report_one_bad_record_without_stopping_other_history(tmp_path):
    history = BattleHistory(tmp_path)
    bad = BattleRecord.from_dict(summary())
    good = BattleRecord.from_dict(summary(2))
    assert history.save(bad).written and history.save(good).written
    path = next(path for path in tmp_path.glob('*.json')
                if json.loads(path.read_text(encoding='utf-8'))['battle_id'] == bad.battle_id)
    raw = json.loads(path.read_text(encoding='utf-8'))
    lane(raw)['known_hp_damage'] = 1e308
    lane(raw)['hp_evidence'].update(canonical_hp_damage=1e308, legacy_complete_hp_damage=1e308)
    path.write_text(json.dumps(raw), encoding='utf-8')
    result = history.list_recent()
    assert [record.battle_id for record in result.records] == [good.battle_id]
    assert result.diagnostics


def test_old_record_projection_drops_only_the_absent_new_field():
    actual = lane(summary())
    original = deepcopy(actual)
    recorded = deepcopy(actual)
    recorded.pop('hp_evidence')
    assert _recorded_settlement(actual, recorded) == recorded
    assert actual == original and 'hp_evidence' not in recorded
    assert _recorded_settlement(actual, actual)['hp_evidence'] == evidence()


def test_new_record_projection_compares_hp_evidence_exactly_and_does_not_hide_other_changes():
    actual = summary()['statistics']
    recorded = deepcopy(actual)
    assert _same_statistics(actual, recorded)
    recorded['rows']['a']['settled_damage']['hp_evidence']['canonical_hits'] = True
    assert not _same_statistics(actual, recorded)
    recorded = deepcopy(actual)
    for scope in (recorded['rows']['a'], recorded['rows']['a']['boss_damage']):
        for field in ('settled_damage', 'partial_damage'):
            if field in scope:
                scope[field].pop('hp_evidence', None)
    assert _same_statistics(actual, recorded)
    recorded['rows']['a']['settled_damage']['known_hp_damage'] += 1
    assert not _same_statistics(actual, recorded)


def test_real_boss_projection_compares_present_evidence_and_only_omits_absent_older_field():
    stats = evidence_statistics()
    stats.observe_boss_damage(complete=True)
    admit_hit(stats, proof=True, target='enemy_1506_patrt')
    stats.mark_boss_watermark(2)
    actual = stats.result()
    boss = actual['rows']['char_a']['boss_damage']
    assert boss['hp_evidence'] == boss['settled_damage']['hp_evidence']

    def older(value):
        if isinstance(value, dict):
            return {key: older(item) for key, item in value.items() if key != 'hp_evidence'}
        if isinstance(value, (list, tuple)):
            return [older(item) for item in value]
        return value

    recorded = older(actual)
    assert _same_statistics(actual, recorded)
    recorded['rows']['char_a']['boss_damage']['known_hp_damage'] += 1
    assert not _same_statistics(actual, recorded)
    recorded = deepcopy(actual)
    recorded['rows']['char_a']['boss_damage']['hp_evidence']['canonical_hits'] = True
    assert not _same_statistics(actual, recorded)


def test_direct_boss_hp_evidence_and_nested_settlement_must_match_when_both_present():
    data = summary()
    boss = data['statistics']['rows']['a']['boss_damage']
    boss.update(deepcopy(boss['settled_damage']))
    assert BattleRecord.from_dict(data)
    boss['hp_evidence'].update(canonical_hits=0, canonical_hp_damage=0.,
                               legacy_complete_hits=3, legacy_complete_hp_damage=8.)
    with pytest.raises(HistoryError, match='mirrored HP evidence differs'):
        BattleRecord.from_dict(data)


@pytest.mark.parametrize('capability', [3, 4])
def test_native_player_rows_validate_hp_evidence_at_their_own_statistics_capability(tmp_path, capability):
    data = native_record()
    player = data['last_sample']['multiplayer']['players'][2]
    stats = player['statistics']
    stats.update(damage_settlement_version=8, atomic_hp_settlement_version=capability)
    actor, = player['actor_ledgers']
    target = actor['ledger']
    hp = target['known_hp_damage']
    count = target['observed_hits']
    source = dict(version=1, observed_hits=count, canonical_hits=count, canonical_hp_damage=hp,
                  legacy_complete_hits=0, legacy_complete_hp_damage=0.,
                  unverified_hits=0, unverified_hp_damage=0., missing_hits=0)
    target['hp_evidence'] = deepcopy(source)
    stats['rows'][actor['owner_id']]['settled_damage']['hp_evidence'] = deepcopy(source)
    saved = BattleRecord.from_dict(data)
    history = BattleHistory(tmp_path)
    assert history.save(saved).written
    assert history.get(saved.battle_id).records[0].last_sample == saved.last_sample
    target['hp_evidence']['canonical_hp_damage'] += 1
    stats['rows'][actor['owner_id']]['settled_damage']['hp_evidence']['canonical_hp_damage'] += 1
    with pytest.raises(HistoryError, match='HP sum differs'):
        BattleRecord.from_dict(data)
