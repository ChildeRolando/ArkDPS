"""Closed shield checkpoints survive unrelated legacy whole-hit decisions."""
import json
from copy import deepcopy
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_hp_interval_integration import terminal_history_roundtrip

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def returns():
    script = """
const {run}=require('./tests/event_probe_atomic_shield_copy_fixture.js');
const result={};
for(const platform of ['native_pc','mumu','owned'])
 for(const mode of ['partial','full'])
  for(const variant of ['number','late_number','late_unknown','old_ambiguity',
    'number_wrong_amount','number_snapshot_source','number_missing_return','final_uid',
    'optional_amount_unavailable']){
   result[[platform,mode,variant].join(':')]=run(mode,
    {platform:platform==='mumu'?'mumu':'native_pc',owned:platform==='owned',variant});
  }
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True,
                            text=True, encoding='utf-8', check=True, timeout=60)
    return json.loads(result.stdout)


def components(report):
    return atomic_settlement_resolutions(report['events'], 8, 4)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('variant', ['number', 'late_number'])
def test_numbered_full_block_closes_its_actual_shield_copy(returns, platform, variant):
    report = returns[f'{platform}:full:{variant}']
    assert report['callback_pipeline']['target'] is True
    hp, facts = components(report)
    fact, = facts.values()
    assert list(hp.values()) == [0]
    assert fact.shield == fact.nominal == 40
    assert fact.terminal == 'alive'
    assert report['mark']['atomic_shield_copy_diagnostics']['linked_layers'] == 1
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('mode,hp,shield', [('partial', 30, 10), ('full', 0, 40)])
@pytest.mark.parametrize('variant', ['late_unknown', 'old_ambiguity', 'optional_amount_unavailable'])
def test_closed_layer_is_independent_of_later_cancel_or_legacy_output_ambiguity(
        returns, platform, mode, hp, shield, variant):
    report = returns[f'{platform}:{mode}:{variant}']
    amounts, facts = components(report)
    fact, = facts.values()
    assert list(amounts.values()) == [hp]
    assert fact.shield == shield
    assert fact.nominal is fact.mitigation is None
    assert fact.terminal == 'alive'
    assert report['mark']['atomic_shield_copy_diagnostics']['linked_layers'] == 1
    if variant == 'old_ambiguity':
        assert report['callback_pipeline']['output_ambiguous'] is True
        assert report['callback_pipeline']['settlement_ambiguous'] is True
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])
    note, = (item['component_capture'] for item in report['batch']['hp_context']
             if item.get('kind') == 'atomic_settlement_shadow')
    assert note['identity_verified'] is True
    assert note['shield_layers'] == 1 and note['shield_issue'] is None and note['shield_pending'] == 0
    assert note['details_status'] == {
        'late_unknown': 'cancel_unverified', 'old_ambiguity': 'legacy_ambiguous',
        'optional_amount_unavailable': 'optional_unavailable'}[variant]
    if variant == 'optional_amount_unavailable':
        assert note['amount'] is note['cancel'] is None


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('variant', ['number_wrong_amount', 'number_snapshot_source',
                                   'number_missing_return', 'final_uid'])
def test_numbered_block_never_bypasses_copy_closure_or_common_actor_identity(
        returns, platform, variant):
    report = returns[f'{platform}:full:{variant}']
    _, facts = components(report)
    assert all(fact.shield in (None, 0) for fact in facts.values())
    assert not any(fact['shield_layers'] for event in report['events']
                   if event['kind'] == 'atomic_hp_commit'
                   for fact in event['proof']['atomic_hp_commit']['components'])


@pytest.mark.parametrize('mode,variant,hp,shield', [
    ('full', 'number', 0, 40), ('full', 'late_number', 0, 40),
    ('full', 'late_unknown', 0, 40), ('partial', 'old_ambiguity', 30, 10),
    ('partial', 'optional_amount_unavailable', 30, 10),
])
def test_independent_layers_reach_original_actor_and_saved_history(returns, tmp_path, mode, variant, hp, shield):
    report = returns[f'native_pc:{mode}:{variant}']
    result = terminal_history_roundtrip(report, tmp_path)
    lane = result['rows']['char_4082_qiubai']['settled_damage']
    assert lane['observed_hits'] == 1
    assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == shield


def test_component_capture_diagnostic_cannot_replace_a_missing_canonical_layer(returns):
    report = deepcopy(returns['native_pc:partial:number'])
    for event in report['events']:
        if event['kind'] == 'atomic_hp_commit':
            event['proof']['atomic_hp_commit']['components'] = []
        else:
            event['proof']['component_capture'] = dict(version=1, identity_verified=True,
                amount=1000, cancel=0, shield_layers=8192, shield_issue=None, shield_pending=0,
                details_status='eligible')
    hp, facts = components(report)
    assert list(hp.values()) == [30]
    assert facts == {}
