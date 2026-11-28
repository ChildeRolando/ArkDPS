"""Nested proof reuse is connected HP evidence, never extra damage accounting."""
from pathlib import Path
import json
import subprocess

import pytest

from acceptance.verify_live_events import pc_mechanism_evidence

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producer():
    result = subprocess.run(['node', 'tests/event_probe_nested_tree_fixture.js'], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf8', timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('name', ['three', 'four', 'same_actor', 'mixed_tree', 'limit'])
def test_each_real_atomic_hit_is_counted_once_across_nested_proofs(producer, platform, name):
    report = producer[platform]['valid'][name]
    records = [e for e in report['batch']['events'] if e['kind'] == 'damage_settlement']
    assert report['root_complete'] is True
    assert len(records) == report['depth']
    assert all(e['settlement_complete'] is True for e in records)
    assert report['mark']['enemy_damage_unknown'] is False
    assert report['mark']['damage_settlement_unlocalized_unknown'] is False
    assert sum(e['amount'] for e in records) == report['expected']['total']
    root = records[-1]
    assert root['amount'] == 20
    proof = root['proof']['nested_elemental_chain']
    assert proof['version'] == 3
    assert len(proof['children']) == report['depth'] - 1
    assert len({n['settlement_sequence'] for n in proof['children']}) == len(proof['children'])
    assert pc_mechanism_evidence(report['batch']['events'])['nested']['passed'] is True


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_true_interference_or_missing_subtree_never_authorizes_root(producer, platform):
    for name, report in producer[platform]['invalid'].items():
        assert report['root_complete'] is False, name
        roots = [e for e in report['batch']['events'] if e.get('sequence') == report['root_sequence']]
        assert not any(e.get('proof', {}).get('nested_elemental_chain') for e in roots), name
