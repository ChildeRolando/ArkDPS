"""A commit summary never supplies an amount or a missing identity."""
import pytest

from battle_history import BattleHistory, BattleRecord, HistoryError
from stats_core import LEDGER_ONLY_BASIS
from test_ledger_only_statistics import archive
from test_multiplayer_native_history import native_record


def summary(**changes):
    # The two kinds of gaps can overlap on the same commit.
    return dict(version=1, commits=3, hp_unreconciled=2, allocation_gaps=3,
                outside_player=1, owner_scoped=1, unresolved=1) | changes


def test_commit_counts_survive_history_without_changing_either_damage_lane(tmp_path):
    data = archive()
    legacy = BattleRecord.from_dict(data)
    assert 'resource_coverage' not in legacy.presentation_statistics()
    data['statistics']['resource_coverage'] = summary()
    record = BattleRecord.from_dict(data)
    assert BattleHistory(tmp_path).save(record).written
    restored, = BattleHistory(tmp_path).get(record.battle_id).records
    assert restored.statistics['resource_coverage'] == summary()
    panel = restored.presentation_statistics()
    assert panel['resource_coverage'] == summary()
    assert panel['rows'] == legacy.presentation_statistics()['rows']
    panel['resource_coverage']['unresolved'] = 0
    assert restored.presentation_statistics()['resource_coverage'] == summary()


@pytest.mark.parametrize('payload', [
    None, {}, summary(version=True), summary(version=2), summary(commits=3.0),
    summary(commits=0, hp_unreconciled=0, allocation_gaps=0, outside_player=0, owner_scoped=0, unresolved=0),
    summary(hp_unreconciled=4), summary(hp_unreconciled=-1),
    summary(commits=2), summary(unresolved=0), summary(outside_player=True),
    summary(owner_scoped=-1, unresolved=3), summary(complete=True),
    {k: v for k, v in summary().items() if k != 'hp_unreconciled'},
])
def test_commit_counts_must_form_a_partition(payload):
    data = archive()
    data['statistics']['resource_coverage'] = payload
    with pytest.raises(HistoryError, match='resource coverage'):
        BattleRecord.from_dict(data)


def test_player_summary_uses_its_own_capability_and_does_not_migrate_to_world():
    data = native_record()
    player = data['last_sample']['multiplayer']['players'][0]['statistics']
    assert not player['rows']
    player['resource_coverage'] = summary()
    with pytest.raises(HistoryError, match='resource coverage'):
        BattleRecord.from_dict(data)
    player.update(damage_settlement_version=8, atomic_hp_settlement_version=8,
                  hp_settlement_basis=LEDGER_ONLY_BASIS)
    record = BattleRecord.from_dict(data)
    assert record.last_sample['multiplayer']['players'][0]['statistics']['resource_coverage'] == summary()
    assert 'resource_coverage' not in record.statistics
    player['resource_coverage']['unresolved'] += 1
    with pytest.raises(HistoryError, match='resource coverage'):
        BattleRecord.from_dict(data)
