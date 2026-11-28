"""Real shared callbacks must retain independently closed ordinary/mixed hits."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from acceptance.verify_live_events import pc_mechanism_evidence

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ['native_pc', 'android', 'native_pc_after_hp', 'android_after_hp']


@pytest.fixture(scope='module')
def producer():
    run = subprocess.run(['node', 'tests/event_probe_mixed_nested_fixture.js'], cwd=ROOT,
                         capture_output=True, text=True, encoding='utf8', timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
    return json.loads(run.stdout)


@pytest.mark.parametrize('platform', PLATFORMS)
@pytest.mark.parametrize('name', ['elemental_control', 'mixed', 'ordinary_then_elemental',
    'two_ordinary', 'three_ordinary', 'same_actor', 'children_first_mixed', 'single_ordinary',
    'single_children_first', 'terminal_child', 'zero_after', 'zero_before', 'zero_only', 'zero_without_output'])
def test_full_checked_chain_counts_each_hp_interval_once(producer, platform, name):
    report = producer[platform]['valid'][name]
    records = [e for e in report['batch']['events'] if e['kind'] == 'damage_settlement']
    expected = report['expected']
    assert len(records) == 1 + sum(child['amount'] > 0 for child in expected['children'])
    assert all(e['settlement_complete'] is True for e in records)
    parent = records[-1]
    assert parent['amount'] == expected['parent']['amount']
    assert sum(e['amount'] for e in records) == expected['parent']['amount'] + sum(
        child['amount'] for child in expected['children'])
    if name != 'zero_only':
        assert pc_mechanism_evidence(report['batch']['events'])['nested']['passed'] is True


@pytest.mark.parametrize('platform', PLATFORMS)
def test_unproved_neighbors_do_not_upgrade_parent(producer, platform):
    for name, report in producer[platform]['invalid'].items():
        records = [e for e in report['batch']['events'] if e['kind'] == 'damage_settlement']
        parent = records[-1]  # The outer Apply returns after every child.
        assert parent['source'] == report['expected']['parent']['source']
        assert parent['settlement_complete'] is False, name
        assert parent['amount'] == 0, name
        assert 'nested_elemental_chain' not in parent.get('proof', {}), name


@pytest.mark.parametrize('platform', PLATFORMS)
@pytest.mark.parametrize('mutation', ['type', 'reference', 'uid', 'clock', 'hp', 'duplicate'])
def test_consumer_rechecks_actual_v2_child_records(producer, platform, mutation):
    events = deepcopy(producer[platform]['valid']['mixed']['batch']['events'])
    parent = next(e for e in events if e.get('proof', {}).get('nested_elemental_chain'))
    chain = parent['proof']['nested_elemental_chain']
    step = chain['children'][-1]
    child = next(e for e in events if e['sequence'] == step['settlement_sequence'])
    if mutation == 'type':
        child['damage_type'] = 4
    elif mutation == 'reference':
        step['settlement_sequence'] = parent['sequence']
    elif mutation == 'uid':
        child['source_character_uid'] += 1
    elif mutation == 'clock':
        child['frame'] += 1
    elif mutation == 'hp':
        child['hp_before'] += 1
    else:
        chain['children'].append(deepcopy(step))
    assert pc_mechanism_evidence(events)['nested']['passed'] is False
