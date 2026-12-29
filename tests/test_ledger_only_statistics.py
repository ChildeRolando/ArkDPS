"""The C8 consumer accepts original identities, never old monetary conclusions."""
from copy import deepcopy

import pytest

from atomic_components import ComponentResolution, LedgerHit
from battle_history import BattleHistory, BattleRecord, HistoryError, _validate_statistics_hp_evidence
from panel_model import Category, _coverage, _effective_damage, _rate_display, rows_from_statistics
from test_atomic_component_ledger import statistics
from test_battle_history import record


def admit(stats, proof=True, facts=None, *, hp=40, world=False, state='local', old=True):
    if stats.atomic_hp_settlement_version == 8:
        hit = LedgerHit(1, 7, '77', 1, hp if proof else None, facts)
        stats.record_ledger_hit(1, state, 'char_a', 7, 'char_a', 'enemy_1506_patrt', hit, world_only=world)
        return
    legacy(stats, proof, facts, hp, world, state, old)


def legacy(stats, proof, facts, hp, world, state, old=True):
    stats.record_damage_settlement(
        1, state, 'char_a', 7, 'char_a', 'enemy_1506_patrt', '77', 'instance',
        hp, 10 if old else None, old, 1, 100 if old else None,
        200 if old else None, 100 if old else None, killed=old, settled_after_nested_kill=old,
        world_only=world, hp_evidence=proof, damage_components=facts)


def components(shield=0, *, terminal=None, nominal=None, pair=None, closed=True):
    return ComponentResolution(nominal, shield, pair, terminal, closed, 'hit_accumulator' if closed else None)


@pytest.mark.parametrize('proof', [None, False, True])
def test_old_body_has_no_vote_even_if_hp_is_unchanged(proof):
    stats = statistics(capability=8)
    with pytest.raises(ValueError, match='legacy settlement'):
        legacy(stats, proof, None, 40, False, 'local')
    admit(stats, proof)
    clean = statistics(capability=8)
    admit(clean, proof, hp=40 if proof else 0, old=False)
    result = stats.result()
    assert result == clean.result()
    assert result['hp_settlement_basis'] == 'atomic_hp_v8_ledger_only'
    lane = result['rows']['char_a']['settled_damage']
    assert lane['observed_hits'] == lane['unverified_hits'] == 1
    assert lane['effective_damage'] == (40 if proof else None)
    assert lane['observed_damage'] is lane['observed_overkill_damage'] is None
    assert lane['mitigation_matched_hits'] == lane['hp_evidence']['legacy_complete_hits'] == 0
    assert lane['known_shield_damage'] == lane['hp_evidence']['unverified_hp_damage'] == 0
    assert lane['hp_evidence']['canonical_hits'] == int(bool(proof))
    row, = rows_from_statistics(result)
    assert _effective_damage(row) == lane['effective_damage']
    if proof:
        assert _coverage(row)['effective_damage']['failed_share'] == 1


def test_same_hit_intersection_not_independent_marginal_counts():
    stats = statistics(capability=8)
    admit(stats, True, components(5, closed=False))
    admit(stats, False, components(7))
    admit(stats, True, components(0))
    result = stats.result()
    _validate_statistics_hp_evidence(result)
    lane = result['rows']['char_a']['settled_damage']
    assert lane['known_hp_damage'] == 80 and lane['known_shield_damage'] == 12
    assert lane['effective_damage'] == 92
    assert lane['hp_evidence']['canonical_hits'] == lane['effective_evidence']['shield_total_hits'] == 2
    assert lane['effective_evidence']['verified_hits'] == 1
    assert lane['observed_hits'] == 3 and lane['unverified_share'] == 2 / 3
    assert lane['recent_effective_damage_unverified_share'] == 2 / 3
    assert lane['skill_effective_damage_unverified_share'] == 2 / 3
    assert not lane['complete'] and not lane['skill_split_effective_complete']


@pytest.mark.parametrize('hp', [0, 40])
def test_zero_shield_is_an_independent_fact_even_without_nominal_or_terminal(hp):
    stats = statistics(capability=8)
    stats.settlement_skill_active[('char_a', 7)] = {'start': .5}
    admit(stats, True, components(0), hp=hp)
    result = stats.result()
    _validate_statistics_hp_evidence(result)
    row = result['rows']['char_a']
    for lane in (row['settled_damage'], row['boss_damage']['settled_damage']):
        assert lane['observed_hits'] == lane['effective_evidence']['verified_hits'] == 1
        assert lane['complete'] and lane['effective_damage'] == hp
        assert lane['skill_split_effective_complete'] and lane['observed_skill_damage_effective'] == hp
        assert lane['observed_damage'] is lane['overkill_damage'] is None
        assert lane['mitigation_matched_hits'] == lane['nominal_hits'] == 0
    panel_row, = rows_from_statistics(result)
    assert _effective_damage(panel_row) == hp
    assert 'effective_damage' not in _coverage(panel_row)


def test_proven_zero_hit_has_zero_engagement_time_but_no_engagement_rate():
    stats = statistics(capability=8)
    admit(stats, True, components(0), hp=0)
    result = stats.result()
    row = result['rows']['char_a']
    for lane in (row['settled_damage'], row['boss_damage']['settled_damage']):
        assert lane['active_effective_damage'] == 0
        assert lane['engagement_effective_damage'] is None
    panel_row, = rows_from_statistics(result)
    status, label, reason = _rate_display(
        panel_row, Category.DAMAGE, panel_row.effective_observed(), True, effective=True)
    assert (status, label) == ('unknown', '—') and '接敌时间不足' in reason


@pytest.mark.parametrize('case', ['empty', 'unknown_hp', 'unknown_shield', 'broken', 'prior'])
def test_absent_unknown_and_older_hits_do_not_gain_an_engagement_time(case):
    stats = statistics(capability=7 if case == 'prior' else 8)
    if case == 'prior':
        admit(stats, True, ComponentResolution(10, 0, None, 'alive', True, 'unit_and_writer'),
              hp=0, old=False)
    elif case != 'empty':
        admit(stats, case != 'unknown_hp', None if case == 'unknown_shield' else components(), hp=0)
        stats.settlement_stream_incomplete = case == 'broken'
    lane = stats._settlement_row('char_a')
    assert lane['active_effective_damage'] is None and lane['engagement_effective_damage'] is None


@pytest.mark.parametrize('terminal,closed,nominal,expected', [
    (None, True, 50, None), (None, True, 100, None), ('alive', False, 100, 0),
    ('finished', False, 100, None), ('finished', True, None, None), ('finished', True, 100, 50),
])
def test_no_overkill_from_a_residual_or_a_legacy_kill(terminal, closed, nominal, expected):
    stats = statistics(capability=8)
    admit(stats, True, components(10, terminal=terminal, nominal=nominal, closed=closed))
    lane = stats._settlement_row('char_a')
    assert lane['overkill_damage'] == expected
    assert lane['overkill_coverage_complete'] is (expected is not None)
    assert lane['complete'] is closed


def test_nominal_and_formula_survive_unknown_hp_but_cannot_replace_it():
    stats = statistics(capability=8)
    admit(stats, False, components(4, nominal=60, pair=(90, 60), terminal='finished'))
    lane = stats._settlement_row('char_a')
    assert lane['observed_damage'] == 60 and lane['observed_mitigation_before'] == 90
    assert lane['observed_mitigation_after'] == 60 and lane['mitigation_complete']
    assert lane['effective_damage'] == 4 and not lane['complete']
    assert lane['overkill_damage'] is None


@pytest.mark.parametrize('world', [True, False])
def test_enemy_hp_coverage_does_not_depend_on_shield_or_old_completeness(world):
    stats = statistics(capability=8)
    stats.observe_enemy_damage(complete=True)
    admit(stats, True, world=world, old=False)
    assert stats.enemy_damage['77']['amount'] == 40 and not stats.enemy_damage_incomplete
    admit(stats, False, world=world, old=True)
    assert stats.enemy_damage['77']['amount'] == 40 and stats.enemy_damage_incomplete
    assert bool(stats.settled) is not world


def test_unassigned_and_stream_gaps_remain_distinct_from_unverified_amounts():
    stats = statistics(capability=8)
    admit(stats, True, components(0))
    admit(stats, False, state='unknown')
    lane = stats._settlement_row('char_a')
    assert stats.settlement_unassigned == dict(hits=1, hp=0, shield=0)
    assert lane['hp_evidence']['missing_hits'] == 1 and lane['unverified_share'] == .5
    stats.settlement_stream_incomplete = True
    result = stats.result()
    _validate_statistics_hp_evidence(result)
    evidence = result['rows']['char_a']['settled_damage']['effective_evidence']
    assert evidence['unverified_share'] is None and not evidence['stream_complete']
    assert evidence['unverified_hits'] == evidence['verified_hits'] == 1


def test_capability_cannot_import_shield_authority_from_another_generation():
    stats = statistics(capability=8)
    with pytest.raises(ValueError, match='component decision'):
        admit(stats, True, ComponentResolution(100, 10, None, 'finished', True, 'unit_and_writer'))
    assert not stats.settled
    prior = statistics(capability=7)
    with pytest.raises(ValueError, match='component decision'):
        admit(prior, True, components(10))
    admit(prior, False)
    lane = prior._settlement_row('char_a')
    assert lane['effective_damage'] == lane['overkill_damage'] == 50
    assert lane['hp_evidence']['legacy_complete_hits'] == 1


@pytest.mark.parametrize('hp', [-1, float('nan'), float('inf'), True])
def test_invalid_hp_cannot_be_a_payment_or_cover_a_gap(hp):
    stats = statistics(capability=8)
    with pytest.raises(ValueError, match='invalid ledger HP'):
        admit(stats, True, components(0), hp=hp)
    assert not stats.settled and not stats.settlement_unassigned['hits']


def test_archived_stream_refuses_a_ledger_payment():
    prior = statistics(capability=7)
    with pytest.raises(ValueError, match='requires a C8 decision'):
        prior.record_ledger_hit(1, 'local', 'char_a', 7, 'char_a', 'enemy_1506_patrt',
                                LedgerHit(1, 7, '77', 1, 40, components(0)))
    assert not prior.settled


def archive():
    data = record().to_dict()
    stats = statistics(capability=8)
    stats.observe_boss_damage(complete=True)
    stats.snapshot(data['duration'], {'char_a': {'damage': 100, 'healing': 0}})
    stats.partial_watermark = stats.now
    admit(stats, True, components(0))
    admit(stats, False)
    current = stats.result()
    frozen = data['statistics']
    for key in ('damage_settlement_version', 'atomic_hp_settlement_version', 'hp_settlement_basis'):
        frozen[key] = current[key]
    row = current['rows']['char_a']
    for key in ('settled_damage', 'partial_damage', 'boss_damage'):
        frozen['rows']['a'][key] = deepcopy(row[key])
    return data


def test_ledger_history_roundtrip(tmp_path):
    data = archive()
    saved = BattleRecord.from_dict(data)
    history = BattleHistory(tmp_path)
    assert history.save(saved).written
    restored, = BattleHistory(tmp_path).get(saved.battle_id).records
    assert restored.to_dict() == saved.to_dict()


@pytest.mark.parametrize('fault', ['basis', 'scope', 'hp', 'effective', 'legacy', 'raw', 'intersection',
                                  'window', 'empty', 'mirror', 'share', 'downgrade'])
def test_ledger_history_rejects_legacy_or_unsubstantiated_coverage(fault):
    data = archive()
    stats = data['statistics']
    row = stats['rows']['a']
    lane = row['settled_damage']
    hp, effective = lane['hp_evidence'], lane['effective_evidence']
    if fault == 'basis':
        stats['hp_settlement_basis'] = 'atomic_hp_v8_or_legacy_fallback'
    elif fault == 'scope':
        row['boss_damage'].pop('settled_damage')
    elif fault == 'hp':
        lane.pop('hp_evidence')
    elif fault == 'effective':
        lane.pop('effective_evidence')
    elif fault == 'legacy':
        hp.update(legacy_complete_hits=1, unverified_hits=0)
    elif fault == 'raw':
        hp.update(unverified_hp_damage=1, canonical_hp_damage=39)
    elif fault == 'intersection':
        effective.update(shield_total_hits=2, verified_hits=0)
    elif fault == 'window':
        effective['window'] = (0, 1)
    elif fault == 'empty':
        lane['effective_damage'] = None
    elif fault == 'mirror':
        row['partial_damage'].pop('hp_evidence')
    elif fault == 'share':
        effective['unverified_share'] = 0
    elif fault == 'downgrade':
        stats['atomic_hp_settlement_version'] = 7
    with pytest.raises(HistoryError):
        BattleRecord.from_dict(data)


def test_conflicting_nominal_does_not_authorize_a_formula_or_a_lethal_excess():
    stats = statistics(capability=8)
    amount = 50 - 2**-32
    admit(stats, True, components(10, nominal=amount, pair=(90, amount), terminal='finished'))
    lane = stats._settlement_row('char_a')
    assert lane['effective_damage'] == 50 and lane['effective_evidence']['complete']
    assert lane['observed_damage'] is lane['observed_mitigation_after'] is lane['overkill_damage'] is None
    assert lane['nominal_hits'] == lane['mitigation_matched_hits'] == lane['overkill_matched_hits'] == 0
