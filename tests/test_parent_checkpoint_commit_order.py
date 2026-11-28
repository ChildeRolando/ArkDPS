"""A callback return is independent of the engine's witnessed HP commit."""
from pathlib import Path
import json
import subprocess

import pytest

from acceptance.verify_live_events import pc_mechanism_evidence

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producer():
    result = subprocess.run(['node', 'tests/event_probe_parent_commit_order_fixture.js'], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf8', timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('timing', ['returned_before_hp', 'pending_after_hp'])
def test_parent_commit_is_observed_without_guessing_from_callback_return(producer, platform, timing):
    report = producer[platform][timing]['valid']
    hits = [e for e in report['batch']['events'] if e['kind'] == 'damage_settlement']
    assert len(hits) == 3
    assert all(hit['settlement_complete'] is True for hit in hits)
    assert hits[-1]['amount'] == 20
    assert sum(hit['amount'] for hit in hits) == 22
    assert pc_mechanism_evidence(report['batch']['events'])['nested']['passed'] is True


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('timing', ['returned_before_hp', 'pending_after_hp'])
def test_final_return_must_still_close_same_actor_clock_hp_and_children(producer, platform, timing):
    for name, report in producer[platform][timing]['invalid'].items():
        parent_source = report['expected']['parent']['source']
        parents = [e for e in report['batch']['events']
                   if e['kind'] == 'damage_settlement' and e.get('source') == parent_source]
        assert not any(e['settlement_complete'] is True for e in parents), name
        assert not any(e.get('proof', {}).get('nested_elemental_chain') for e in parents), name
