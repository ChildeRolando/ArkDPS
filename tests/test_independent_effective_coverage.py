"""HP and a closed numeric shield certify effective damage only, including in history."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from atomic_components import ComponentResolution
from battle_history import BattleRecord, HistoryError
from desktop_bridge import DesktopState, EventAvailability
from panel_model import (PanelConfig, _coverage, live_damage_rates,
                         rows_from_statistics)
from test_atomic_component_ledger import statistics
from test_battle_history import record as sample_record


def add(s, *, hp=30, amount=10, nominal=50, terminal='finished', total=True, hp_proof=True,
        when=1, cid='enemy_1506_patrt', uid='77'):
    component = ComponentResolution(nominal, amount, None, terminal, total,
                                    'modifier_extra_data' if total else None)
    s.record_damage_settlement(when, 'local', 'char_a', 7, 'char_a', cid, uid, 'target',
                               hp, None, False, 1, None, None, None, hp_evidence=hp_proof,
                               damage_components=component)


def view(result, *, boss=False, rate='engagement'):
    config = PanelConfig.from_dict(dict(panel_id='test', category='damage', ranking='total',
                                        effective_only=True, rate_basis=rate, boss_only=boss))
    desktop = object.__new__(DesktopState)
    desktop.layout = SimpleNamespace(number_units='western')
    desktop._presentation_revision = 0
    return desktop.view(config, result,
                        event=EventAvailability('recording', None, live=True))


def current(s):
    return s.result()['rows']['char_a']['settled_damage']


@pytest.mark.parametrize('amount,terminal,nominal,excess', [
    (0, 'finished', 50, 20), (10, 'finished', 50, 10), (10, None, 40, None),
    (10, None, None, None), (10, 'alive', None, 0),
])
def test_independent_effective_coverage_does_not_require_or_grant_other_metrics(amount, terminal, nominal, excess):
    s = statistics(capability=6)
    add(s, amount=amount, terminal=terminal, nominal=nominal)
    lane = current(s)
    assert not lane['complete'] and lane['unverified_hits'] == 1 and lane['unverified_share'] == 1
    assert lane['effective_evidence'] == dict(version=1, independent_hits=1, complete=True, window=(0, 2),
                                               unverified_hits=0, unverified_share=0, reason=None)
    assert lane['effective_damage'] == 30 + amount
    assert lane['skill_split_effective_complete'] and lane['skill_effective_unclassified_hits'] == 0
    assert lane['skill_split_complete'] is (nominal is not None)
    assert not lane['mitigation_complete'] and lane['observed_damage_complete'] is (nominal is not None)
    assert lane['recent_effective_damage_complete']
    assert lane['overkill_damage'] == excess and lane['overkill_coverage_complete'] is (excess is not None)
    if excess is None:
        assert '扣盾' not in lane['overkill_unknown_reason']
    for boss in (False, True):
        result = view(s.result(), boss=boss)
        entry, = result['entries']
        assert entry['value'] == 30 + amount and not entry['incomplete']
        assert not entry['coverage']
        assert result['footer_total_complete'] and result['footer_rate_complete']
    rate, _ = live_damage_rates(s.result(), 2, effective=True)
    assert rate == (30 + amount) / 2


@pytest.mark.parametrize('unknown', ['layer', 'no_hp', 'stream', 'actor', 'missing', 'side', 'clock'])
def test_separate_proof_never_clears_unrelated_coverage(unknown):
    s = statistics(capability=6)
    add(s, total=unknown != 'layer', hp_proof=unknown != 'no_hp', nominal=40, terminal=None)
    if unknown == 'stream':
        s.settlement_stream_incomplete = True
    if unknown == 'actor':
        s.settlement_source_incomplete.add('char_a')
    if unknown == 'missing':
        s.settlement_missing['char_a'] = 1
    if unknown == 'side':
        s.settlement_sides_known = False
    if unknown == 'clock':
        s.partial_watermark = 1.5
    lane = current(s)
    if unknown in ('layer', 'no_hp'):
        assert 'effective_evidence' not in lane
    else:
        assert not lane['effective_evidence']['complete']
    assert not lane['skill_split_effective_complete'] and not lane['recent_effective_damage_complete']
    assert lane['overkill_damage'] is None
    panel = view(s.result())
    entry, = panel['entries']
    assert 'effective_damage' in entry['coverage']
    assert not panel['footer_total_complete'] and not panel['footer_rate_complete']


def test_unknown_skill_window_does_not_block_independent_total():
    s = statistics(capability=6)
    s.settlement_skill_initial_pending.add(('char_a', 7))
    add(s, terminal=None)
    lane = current(s)
    assert lane['effective_evidence']['complete']
    assert not lane['skill_split_effective_complete']
    assert lane['skill_effective_unclassified_hits'] == lane['skill_initial_unknown_hits'] == 1
    row, = rows_from_statistics(s.result())
    issues = _coverage(row)
    assert 'effective_damage' not in issues and 'skill_effective_damage' in issues


def test_effective_counts_keep_partial_hits_separate_from_complete_boss_and_recent():
    s = statistics(capability=6)
    add(s, when=1, total=False, terminal=None, cid='enemy_1007_slime_2', uid='99')
    add(s, when=2)
    result = s.result()
    row, = rows_from_statistics(result)
    for key in ('effective_damage', 'engagement_effective_damage', 'skill_effective_damage'):
        info = _coverage(row)[key]
        assert (info['unverified_hits'], info['observed_hits'], info['failed_share']) == (1, 2, .5)
    assert current(s)['unverified_hits'] == 2
    assert not view(result)['footer_total_complete']
    assert view(result, boss=True)['footer_total_complete']
    s.snapshot(6.5, {'char_a': {'damage': 100, 'healing': 0}})
    s.partial_watermark = s.now
    lane = current(s)
    assert lane['recent_effective_damage_complete'] and not lane['effective_evidence']['complete']
    assert lane['recent_effective_damage'] == 40 / 5


def test_full_cycle_uses_the_effective_window_even_when_nominal_is_unknown(tmp_path):
    from dataclasses import replace
    from test_lifecycle_full_cycle_panel import CONFIG, sample

    s = statistics(capability=6)
    add(s, nominal=None, terminal='alive')
    lane = current(s)
    assert lane['observed_damage_window'] is None
    source = sample(settled_damage=lane, lifecycle_presence_window=(0, 2))
    source['game_time'] = 2
    desktop = DesktopState(tmp_path)
    config = replace(CONFIG, effective_only=True)
    row, = desktop.view(config, source)['entries']
    assert row['value'] == 20 and not row['incomplete']
    assert not desktop.view(replace(CONFIG, effective_only=False), source)['entries']
    source['rows']['a']['lifecycle_presence_window'] = (0, 1.5)
    assert not desktop.view(config, source)['entries']


def archive():
    s = statistics(capability=6)
    add(s, terminal=None, nominal=40)
    value = sample_record(0).to_dict()
    value['statistics'].update(damage_settlement_version=8, atomic_hp_settlement_version=6)
    result = s.result()['rows']['char_a']
    for k in ('settled_damage', 'partial_damage', 'boss_damage'):
        value['statistics']['rows']['a'][k] = deepcopy(result[k])
    # The synthetic persisted battle runs from second 10 to 12.
    row = value['statistics']['rows']['a']
    for lane in (row['settled_damage'], row['partial_damage'], row['boss_damage']['settled_damage']):
        lane['observed_damage_window'] = lane['effective_evidence']['window'] = (10, 12)
    return value


def test_optional_coverage_survives_history_without_upgrading_old_records():
    data = archive()
    restored = BattleRecord.from_dict(data).to_dict()['statistics']['rows']['a']
    assert restored['settled_damage']['effective_evidence']['complete']
    assert not restored['settled_damage']['complete']
    for lane in (restored['settled_damage'], restored['partial_damage']):
        del lane['effective_evidence']
    assert 'effective_damage' in _coverage(next(iter(rows_from_statistics({'rows': {'a': restored}}))))


@pytest.mark.parametrize('defect', ['capability', 'hp', 'count', 'missing', 'stream', 'scope', 'share', 'mirror', 'window', 'boolean_window'])
def test_corrupt_coverage_is_not_authoritative_in_history(defect):
    data = archive()
    stats = data['statistics']
    row = stats['rows']['a']
    if defect == 'capability':
        stats['atomic_hp_settlement_version'] = 5
    elif defect == 'mirror':
        del row['partial_damage']['effective_evidence']
    else:
        for field in ('settled_damage', 'partial_damage'):
            lane = row[field]
            proof = lane['effective_evidence']
            if defect == 'hp':
                del lane['hp_evidence']
            if defect == 'window':
                proof['window'] = [0, 1.5]
            if defect == 'boolean_window':
                proof['window'] = [False, 2]
            if defect == 'count':
                proof['independent_hits'] = True
            if defect == 'missing':
                proof['unverified_hits'] = -1
            if defect == 'stream':
                lane['unverified_share'] = None
            if defect == 'scope':
                proof['complete'] = 1
            if defect == 'share':
                proof['unverified_share'] = .5
    with pytest.raises(HistoryError):
        BattleRecord.from_dict(data)


@pytest.mark.parametrize('defect', ['only_partial', 'dropped_mirror', 'no_nominal_short', 'future'])
def test_history_checks_independent_window_and_mirror_even_without_nominal(defect):
    data = archive()
    row = data['statistics']['rows']['a']
    if defect == 'only_partial':
        del row['settled_damage']
    elif defect == 'dropped_mirror':
        del row['partial_damage']['hp_evidence'], row['partial_damage']['effective_evidence']
    else:
        for lane in (row['settled_damage'], row['partial_damage']):
            lane['observed_damage_window'] = None
            lane['effective_evidence']['window'] = (10, 13 if defect == 'future' else 11)
    with pytest.raises(HistoryError):
        BattleRecord.from_dict(data)
