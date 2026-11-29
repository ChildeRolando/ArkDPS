"""Friendly exclusion needs no live rereads or new native capture contract."""
import json
from pathlib import Path
import subprocess


def test_native_owned_plan_preserves_typed_non_enemy_exclusion():
    root = Path(__file__).resolve().parents[1]
    process = subprocess.run(['node', 'tests/event_probe_non_enemy_owned_fixture.js'],
                             cwd=root, capture_output=True, encoding='utf-8',
                             check=True, timeout=30)
    rows = json.loads(process.stdout)['rows']
    for row in rows:
        assert row['late_live_reads'] == 0
        assert row['completeness'] == [True, True]
    for row in rows[:2]:
        assert row['enemy_damage_unknown'] is False
        assert row['settlements'] == []
        assert len(row['damage']) == 1
        assert row['damage'][0]['amount'] == 10
    assert rows[2]['enemy_damage_unknown'] is True
    assert not any(e.get('settlement_complete') is True for e in rows[2]['settlements'])
