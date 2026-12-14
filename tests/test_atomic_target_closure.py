"""The raw gap survives; only a complete target transaction can close the effective lane."""
from copy import deepcopy
import json
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_hp_interval_integration import ROOT, ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary
from test_independent_effective_coverage import view


@pytest.fixture(scope='module')
def cases():
    result = subprocess.run(['node', '-e', """
const copy=require('./tests/event_probe_atomic_shield_copy_fixture.js');
const nested=require('./tests/event_probe_component_fixture.js');
const result={};
for (const variant of ['during_finish','during_finish_splash','during_finish_no_formula','during_finish_bad_signed',
                       'during_finish_drift','during_finish_missing_point','during_finish_no_copy','during_finish_no_space',
                       'during_finish_no_log','rebase','rebase_extra','rebase_inherited','rebase_reset',
                       'rebase_late','rebase_copy_change','lethal_positive','rebase_chain','rebase_chain_gap']){
 const run=owned=>variant.startsWith('during')?
  nested.run('own_finishes',{hitEvidence:true,owned,terminalFault:variant}):
  copy.run('partial',{hitEvidence:true,owned,variant});
 const held=run(true),direct=run(false);
 const assert=require('node:assert/strict');
 assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events));
 assert.equal(JSON.stringify(held.batch.hp_context),JSON.stringify(direct.batch.hp_context));
 result[variant]=held;
}
console.log(JSON.stringify(result));"""], cwd=ROOT, capture_output=True, encoding='utf8', check=True, timeout=60)
    return json.loads(result.stdout)


def root(events):
    body = next(x['proof']['atomic_hp_commit'] for x in events if x['kind'] == 'atomic_hp_commit')
    fact = next(c for c in body['components'] if c['frame_id'] == body['root_frame_id'])
    node = next(n for n in body['frames'] if n['frame_id'] == body['root_frame_id'])
    return body, fact, events[node['event_sequence']-1]


def preflight(events):
    return atomic_settlement_resolutions(events, 8, 7, baseline_sequence=0)


GOOD = [('rebase', 30, 10, 0), ('rebase_chain', 30, 10, 0), ('during_finish', 30, 0, 10), ('during_finish_splash', 30, 0, 10),
        ('during_finish_no_formula', 30, 0, None), ('lethal_positive', 20, 10, 10)]


@pytest.mark.parametrize('case,hp,shield,excess', GOOD)
def test_source_to_live_history_and_replay_keeps_independent_axes(cases, case, hp, shield, excess, tmp_path):
    report = cases[case]
    raw = deepcopy(report['events'])
    body, fact, hit = root(raw)
    assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    assert all(report['replay'].get('parent_complete', [True]))
    assert report['ack'] == dict(acknowledged=len(raw), error=None)
    assert hit['settlement_complete'] is False and hit['amount'] == 0
    assert body['version'] == 7 and fact['version'] == 4
    assert fact['closed_target']['real_delta'] == -hp
    assert fact['closed_target']['apply_return_bits'] == str(shield << 32)
    evidence = report['batch']['hp_context']
    assert len(evidence) == 1 and evidence[0]['event_sequence'] == hit['sequence']
    assert evidence[0]['stage'] == 'accepted' and evidence[0]['signed_delta'] == -hp
    assert evidence[0]['shield_ready'] and evidence[0]['target_identity']
    assert evidence[0]['zero_children'] == evidence[0]['zero_exits'] == len(fact['closed_target']['zero_child_frame_ids'])
    assert evidence[0]['commit_sequence'] == raw[hit['sequence']]['sequence']
    assert evidence[0]['unit_leave'] == evidence[0]['apply_leave'] == str(shield << 32)
    if case == 'rebase_chain':
        assert evidence[0]['adjustment_count'] == fact['terminal']['rebase_count'] == 5
        assert [event['hp_after'] for event in raw[:5]] == [70, 100, 70, 100, 70]
    if case == 'during_finish_splash':
        assert len(body['targets']) == 2 and len(fact['closed_target']['zero_child_frame_ids']) == 2
        assert not evidence[0]['first_child']['same_target']
    values, parts = preflight(raw)
    part = parts[hit['sequence']]
    assert values[hit['sequence']] == hp and part.shield == shield and part.shield_total_known
    assert part.shield_total_authority == 'unit_and_writer'
    assert part.nominal == (40 if excess is not None else None)
    assert raw == report['events']

    _, observer, capture, records = ordinary(report, 'native_pc', capability=7)
    active = capture.sample()
    observer.records = deepcopy(records)
    assert capture.sample() == active
    persisted = terminal_history_roundtrip(report, tmp_path, capability=7)
    for stats in (active, persisted):
        lane = stats['rows'][ROOT_CID]['settled_damage']
        assert not lane['complete'] and lane['unverified_hits'] == 1
        assert lane['effective_evidence']['independent_hits'] == 1
        assert lane['effective_evidence']['complete'] and lane['effective_damage'] == hp + shield
        assert lane['observed_damage_complete'] is (excess is not None)
        assert lane['overkill_damage'] == excess and lane['overkill_coverage_complete'] is (excess is not None)
        assert lane['skill_split_effective_complete'] and lane['skill_effective_unclassified_hits'] == 0
        assert lane['observed_skill_damage_effective'] == (hp + shield if case.startswith('during') else 0)
        row = next(e for e in view(stats)['entries'] if e['owner_id'] == ROOT_CID)
        assert not row['incomplete'] and row['value'] == hp + shield
        assert '扣血或扣盾' not in row['rate_note']


@pytest.mark.parametrize('case', ['during_finish_bad_signed', 'during_finish_drift', 'rebase_extra',
                                   'during_finish_missing_point', 'during_finish_no_copy', 'during_finish_no_space',
                                   'rebase_chain_gap', 'rebase_inherited', 'rebase_reset', 'rebase_late', 'rebase_copy_change'])
def test_optional_readings_cannot_override_failed_physical_proofs(cases, case):
    report = cases[case]
    body, fact, hit = root(report['events'])
    assert fact['version'] in (1, 2) and 'closed_target' not in fact
    assert report['ack']['acknowledged'] == len(report['events'])
    values, parts = preflight(report['events'])
    assert values[hit['sequence']] == 30 and not parts[hit['sequence']].shield_total_known
    forged = deepcopy(report)
    forged['batch']['hp_context'] = deepcopy(cases['rebase']['batch']['hp_context'])
    stats = ordinary(forged, 'native_pc', capability=7)[2].sample()
    lane = stats['rows'][ROOT_CID]['settled_damage']
    assert 'effective_evidence' not in lane and not lane['complete']
    assert view(stats)['entries'][0]['incomplete']


@pytest.mark.parametrize('case', ['during_finish', 'rebase'])
@pytest.mark.parametrize('field,value', [
    ('method', 'modifier_extra_data'), ('real_delta', False), ('real_delta', -29.999999999999996),
    ('hp_before', 0), ('unit_input', 39), ('unit_output', 35), ('apply_entry_bits', '1'),
    ('apply_return_bits', '00'), ('apply_return_bits', -1), ('unit_entry_bits', '1'),
    ('unit_return_bits', '7'), ('first_child_sequence', True), ('zero_child_frame_ids', [False]),
    ('other', 0),
])
def test_claim_is_bound_to_all_inputs(cases, case, field, value):
    events = deepcopy(cases[case]['events'])
    _, fact, _ = root(events)
    fact['closed_target'][field] = value
    with pytest.raises(ValueError):
        preflight(events)


@pytest.mark.parametrize('field,value', [
    ('entry_bits', '1'), ('assign_entry_bits', '1'), ('assign_return_bits', None),
    ('return_bits', '42949672959'), ('absorbed_bits', '42949672961'), ('typo', '0'),
])
def test_assignment_must_be_the_same_copy_and_exact_amount(cases, field, value):
    events = deepcopy(cases['rebase']['events'])
    _, fact, _ = root(events)
    fact['closed_target']['block'][field] = value
    with pytest.raises(ValueError):
        preflight(events)


@pytest.mark.parametrize('problem', ['omit', 'duplicate', 'foreign', 'prior', 'positive', 'other_order',
                                     'crossed', 'unbound', 'uncounted', 'wrong_type', 'terminal', 'old_total'])
def test_whole_prefix_rejects_different_or_unbound_sibling(cases, problem):
    events = deepcopy(cases['during_finish_splash']['events'])
    body, fact, original = root(events)
    closed = fact['closed_target']
    children = closed['zero_child_frame_ids']
    child = next(n for n in body['frames'] if n['frame_id'] == children[0])
    if problem == 'omit':
        children.pop()
    elif problem == 'duplicate':
        children[1] = children[0]
    elif problem == 'foreign':
        children[1] = body['frames'][1]['frame_id']
    elif problem == 'prior':
        closed['first_child_sequence'] = fact['entry_sequence']
    elif problem == 'positive':
        child['hp_loss'] = 1e-6
    elif problem == 'other_order':
        closed['first_child_sequence'] = body['frames'][1]['event_sequence']
    elif problem == 'crossed':
        child['target_uid'] = '123'
    elif problem == 'unbound':
        original['proof']['native_modifier_observation']['amount'] = 390
    elif problem == 'uncounted':
        original['shield_absorbed'] = 10
    elif problem == 'wrong_type':
        original['settlement_complete'] = 0
    elif problem == 'terminal':
        fact['terminal'] = None
    elif problem == 'old_total':
        body['version'] = 6
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events, 8, body['version'], baseline_sequence=0)


@pytest.mark.parametrize('change', [
    'remove', 'swap', 'clock', 'scope', 'wrong_target', 'positive', 'other_method',
    'extra_finish', 'missing_uid', 'wrong_hp', 'rounded', 'bool_count', 'short', 'negative', 'late',
])
def test_adjustment_chain_is_verified_at_each_step_not_just_its_total(cases, change):
    events = deepcopy(cases['rebase_chain']['events'])
    body, fact, hit = root(events)
    middle, terminal = events[2], fact['terminal']
    if change == 'remove':
        events.pop(2)
    elif change == 'swap':
        events[1], events[2] = events[2], events[1]
        events[1]['sequence'], events[2]['sequence'] = 2, 3
    elif change == 'clock':
        middle['frame'] += 1
    elif change == 'scope':
        middle['native_autochess_scope'] = {'round': 3}
    elif change == 'wrong_target':
        middle['target_instance'] = '987'
    elif change == 'positive':
        middle['amount'] = 1
    elif change == 'other_method':
        middle['proof']['method'] = 'Entity.SetHpInternal'
    elif change == 'extra_finish':
        middle['kind'] = 'enemy_finish'
    elif change == 'missing_uid':
        del middle['target_instance']
    elif change == 'wrong_hp':
        middle['hp_after'] = 100
    elif change == 'rounded':
        middle['hp_before'] += 1e-9
    elif change == 'bool_count':
        terminal['rebase_count'] = True
    elif change == 'short':
        terminal['rebase_count'] = 3
    elif change == 'negative':
        terminal['rebase_count'] = -1
    elif change == 'late':
        terminal['rebase_sequence'] = hit['sequence']
    with pytest.raises(ValueError):
        preflight(events)


def test_log_failure_cannot_change_money_or_ack(cases):
    control, no_log = cases['during_finish'], cases['during_finish_no_log']
    assert control['batch']['hp_context'] and not no_log['batch']['hp_context']
    assert no_log['events'] == control['events'] and no_log['ack'] == control['ack']
    assert preflight(no_log['events']) == preflight(control['events'])


def test_optional_receipt_yields_first_to_existing_facts_at_capacity(cases):
    budget = cases['during_finish_no_space']
    body, fact, hit = root(budget['events'])
    assert body['component_omitted'] == 0 and fact['version'] == 2
    assert fact['nominal']['amount'] == 40 and fact['terminal']['state'] == 'finished'
    assert preflight(budget['events'])[0][hit['sequence']] == 30
    assert budget['batch']['hp_context'][0]['stage'] == 'component_budget'
