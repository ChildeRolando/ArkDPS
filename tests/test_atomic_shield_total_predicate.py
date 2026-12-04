"""Stock IsBlackboardZero is read-only; only actual Block dispatch adds shield."""
from copy import deepcopy
import json
import subprocess

import pytest

from test_atomic_shield_total_integration import ROOT, ROOT_CID, ordinary, resolve, assert_lane, history_roundtrip
from shield_consumer_wire_overlay import with_consumer_totals
from test_atomic_shield_total_integration import (
    test_total_keeps_native_world_hp_separate_from_player_shield_amounts as verify_world,
    test_total_preserves_exact_player_role_uid_and_skill_classification as verify_player,
)

HOTFIX = {
    'predicate_allowed': 'IsBlackboardZero.__Hotfix0_get_allowedSource',
    'predicate_execute': 'IsBlackboardZero.__Hotfix0_Execute',
    'bb_fp': 'Blackboard.__Hotfix0_GetFpOrDefault',
    'bb_tryfp': 'Blackboard.__Hotfix0_TryGetFP',
    'bb_number': 'Blackboard.__Hotfix0__TryGetNumber',
}
FAULTS = tuple(key + '_' + phase for key in HOTFIX for phase in ('enter', 'exit')) + tuple(
    f'slot{slot}_{phase}' for slot in (4, 5, 6) for phase in ('enter', 'exit')) + (
    'snapshot_enter', 'snapshot_exit', 'block_during', 'bad_return', 'missing_return',
    'prior_failure', 'temporary_scope')
POSITIVES = {
    'mixed': ('mixed', {}, 40, 30, 10, 'alive', 0),
    'pure': ('pure', {}, 40, 0, 40, 'alive', 0),
    'multilayer': ('multilayer', {}, 100, 70, 30, 'alive', 0),
    'false': ('mixed', {'predicateOutcome': False}, 40, 40, 0, 'alive', 0),
    'false_lethal': ('mixed', {'predicateOutcome': False, 'lethal': True}, 40, 30, 0, 'finished', 10),
    'true_lethal': ('mixed', {'lethal': True}, 40, 30, 10, 'finished', 0),
}


@pytest.fixture(scope='module')
def reports():
    configurations = {name: [mode, options] for name, (mode, options, *_) in POSITIVES.items()}
    configurations['source_mismatch'] = ['mixed', {'sourceType': 128}]
    configurations.update({name: ['mixed', {'predicateFault': name}] for name in FAULTS})
    configurations['unknown_after'] = ['unknown_action', {'predicateOutcome': False}]
    for fault in ('method', 'missing'):
        for include in (False, True):
            configurations[f'optional_{fault}_{include}'] = ['mixed', dict(predicateMetadataFault=fault, includePredicate=include)]
    script = """
const{run}=require('./tests/shield_native_contract_variant_fixture'),legacy=require('./tests/event_probe_shield_total_predicate_fixture'),config=JSON.parse(process.argv[1]),result={};
for(const owned of [false,true])for(const [name,[mode,options]]of Object.entries(config)){
 if(['false','false_lethal','source_mismatch'].includes(name))result[owned+':'+name]=legacy.run(mode,{owned,...options});
 else if(name==='unknown_after')result[owned+':'+name]=run('negative',{owned,configureActions({f,actions}){
  const node=f.alloc();for(let i=0;i<0x28;i+=4)f.write(node.add(i),0);f.write(node,f.totalClasses.CreateBuff);f.write(actions.add(0x30),node);
 }});
 else result[owned+':'+name]=run(mode,{owned,...options});
}
process.stdout.write(JSON.stringify(result));
"""
    completed = subprocess.run(['node', '-e', script, json.dumps(configurations)], cwd=ROOT,
        capture_output=True, encoding='utf-8', check=True, timeout=180)
    output=json.loads(completed.stdout)
    for owned in ('false','true'):
        for name in ('false','false_lethal'):
            _,_,nominal,hp,shield,terminal,overkill=POSITIVES[name]
            output[owned+':'+name]=with_consumer_totals(output[owned+':'+name],
                {ROOT_CID:(nominal,hp,shield,terminal,overkill)},block_counts={ROOT_CID:0})
    return output


def checked(reports, owned, name):
    report = reports[f'{str(owned).lower()}:{name}']
    assert report['mark']['error'] is None and report['mark']['active'] == 0
    assert report['mark']['atomic_hp_settlement_version'] == 6
    if owned:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        assert report['replay']['owned_read_failures'] == report['replay']['projection_failures'] == []
    return report


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('name', POSITIVES)
def test_predicate_native_suffix_and_explicit_historical_prefix_contract(reports, owned, name):
    report = checked(reports, owned, name)
    if name in ('false','false_lethal'):
        assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    else:
        assert report['fixture_domain']=='independent_native_chain_variants'
    _, _, fact, hp, decision = resolve(report)
    _, options, nominal, expected_hp, shield, terminal, overkill = POSITIVES[name]
    assert report['predicate_supported'] is True
    assert fact['version'] == 3 and decision.shield_total_authority == 'modifier_extra_data'
    assert decision.shield_total_known and decision.shield == shield and hp == expected_hp
    assert decision.nominal == nominal and decision.terminal == terminal
    total = fact['shield_total']
    expected_blocks = 2 if name == 'multilayer' else 1 if shield else 0
    assert total['block_count'] == expected_blocks
    assert sum(int(row['absorbed_bits']) for row in total['layer_bits']) == int(total['return_bits'])
    assert int(total['return_bits']) / (1 << 32) == shield
    predicate_entries = [row for row in report['trace'] if row['label'] == 'predicate_dispatch' and row['event'] == 'entry']
    block_entries = [row for row in report['trace'] if row['label'] == 'execute' and row['event'] == 'entry']
    assert len(block_entries) == expected_blocks
    assert len(predicate_entries) == (2 if name == 'multilayer' else 1)
    returns = [int(row['result'], 16) & 255 for row in report['trace'] if row['label'] == 'action_util' and row['event'] == 'leave']
    expected_return=0 if name in ('false','false_lethal','pure')else 1
    assert returns and all(value == expected_return for value in returns)
    if name in ('false', 'false_lethal'):
        predicate_returns = [int(row['result'], 16) & 255 for row in report['trace']
            if row['label'] == 'predicate_dispatch' and row['event'] == 'leave']
        assert predicate_returns == [0] and not block_entries
    observer, capture, raw = ordinary(report)
    before = deepcopy(raw)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert_lane(lane, nominal=nominal, hp=hp, shield=shield, overkill=overkill)
    assert observer.acknowledged == report['mark']['sequence'] and raw == before


@pytest.mark.parametrize('owned', [False, True])
def test_source_mismatch_is_an_unproven_native_error_path_instead_of_a_zero_certificate(reports, owned):
    # The source128 certificate emitted by 51f0eba is preserved in
    # runtime/atomic-ledger-dev28/action-array-before-fix.json as a bug witness.
    # RunActions calls an unproven ToString/DLog chain on allowed mismatch.
    report = checked(reports, owned, 'source_mismatch')
    # This older sparse fixture is a retained error-path counterfactual; its
    # missing support cannot prove the active source-mask guard. Native mask
    # controls/perturbations live in the actual action-array fixture.
    _, _, fact, hp, decision = resolve(report)
    assert hp == 40 and decision.nominal == 40 and decision.shield == 0
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert not any(row['event'] == 'entry' and row['label'] in ('execute', 'predicate_dispatch')
                   for row in report['trace'])
    observer, capture, _ = ordinary(report)
    assert_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'], nominal=40, hp=40, shield=0, overkill=0)
    assert observer.acknowledged == report['mark']['sequence']


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('fault', FAULTS)
def test_predicate_failure_keeps_total_unknown_without_erasing_independent_axes(reports, owned, fault):
    report = checked(reports, owned, fault)
    *_, control = resolve(checked(reports, owned, 'mixed'))
    assert control.shield_total_authority == 'modifier_extra_data'
    _, _, fact, hp, decision = resolve(report)
    note = report['batch']['hp_context'][0]['shield_total_capture']
    assert note['status'] == 'unverified' and note['reason'] is not None
    if fault == 'temporary_scope':
        assert fact is None and decision is None and hp is None
        assert note['reason'] == 'clock_changed'
        return
    assert fact and 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.shield == 10 and decision.nominal == 40
    key = fault.rsplit('_', 1)[0]
    if key in HOTFIX:
        assert note['reason'] == 'hotfix_unverified' and note['gate'] == HOTFIX[key]
    if fault == 'prior_failure':
        assert note['reason'] == 'writer_observed' and note['stage'] == 'lua'
        assert note.get('action_classes')in(None,[14516,14150,14273])
    observer, capture, _ = ordinary(report)
    assert_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'], nominal=40, hp=30, shield=10, overkill=0)
    assert observer.acknowledged == report['mark']['sequence']


@pytest.mark.parametrize('owned', [False, True])
def test_supported_predicate_never_authorizes_a_later_unknown_action(reports, owned):
    report = checked(reports, owned, 'unknown_after')
    _, _, fact, hp, decision = resolve(report)
    assert hp == 30 and decision.shield_total_authority is None and 'shield_total' not in fact
    note = report['batch']['hp_context'][0]['shield_total_capture']
    assert note['reason'] == 'action_unverified'
    assert note['action_classes']==[14516,14150,14284]and note['action_class_index']==14284
    assert len([row for row in report['trace']if row['label']=='execute'and row['event']=='entry'])==1
    assert not any(row['label']=='unknown_action_execute'for row in report['trace'])


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('fault', ['method', 'missing'])
@pytest.mark.parametrize('include', [False, True])
def test_optional_predicate_readiness_cannot_withdraw_the_existing_block_domain(reports, owned, fault, include):
    report = checked(reports, owned, f'optional_{fault}_{include}')
    _, _, fact, hp, decision = resolve(report)
    assert report['predicate_supported'] is False and report['mark']['atomic_shield_total_ready'] is True
    assert hp == 30 and decision.shield == 10
    if include:
        assert 'shield_total' not in fact and decision.shield_total_authority is None
    else:
        assert fact['shield_total']['amount'] == 10 and decision.shield_total_authority == 'modifier_extra_data'


@pytest.mark.parametrize('name', ['mixed', 'false', 'false_lethal', 'pure'])
def test_predicate_amounts_follow_actual_skill_terminal_ack_history_and_raw_replay(reports, tmp_path, name):
    report = checked(reports, True, name)
    saved = history_roundtrip(report, tmp_path)
    _, _, nominal, hp, shield, _, overkill = POSITIVES[name]
    assert_lane(saved['rows'][ROOT_CID]['settled_damage'], nominal=nominal, hp=hp, shield=shield, overkill=overkill)


@pytest.mark.parametrize('name,expected_case', [('mixed', 'mixed'), ('false', 'zero_block')])
def test_predicate_keeps_shared_world_hp_out_of_attributed_player_amounts(reports, monkeypatch, name, expected_case):
    # The existing business helper consumes the actual report. Its case key
    # supplies only the corresponding expected HP/shield tuple, never a wire
    # capability, record rewrite or synthesized component.
    verify_world({'owned:' + expected_case: checked(reports, True, name)}, monkeypatch, expected_case)


@pytest.mark.parametrize('name,expected_case', [('mixed', 'mixed'), ('false', 'zero_block')])
@pytest.mark.parametrize('collection,owner', [('all', 1), ('local', 3)])
def test_predicate_preserves_exact_multiplayer_uid_and_collection_owner(reports, name, expected_case, collection, owner):
    verify_player({'owned:' + expected_case: checked(reports, True, name)}, collection, owner, expected_case)
