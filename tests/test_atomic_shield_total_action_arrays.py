"""Independent stock arrays plus separately labelled consumer-only contracts.

The stock false branch uses negative debit:40/10 stores-30, so IsZero is
false. Legacy source0/3 and external SetSharedFlag interleavings have no
independently proved Core caller and remain consumer-wire contracts only.
Both retained legacy parameter labels use actual owned capture for the new
native controls; False does not mean direct replay grants authority.
"""
from copy import deepcopy
import json
import subprocess

import pytest
from shield_consumer_wire_overlay import with_consumer_components, with_consumer_totals

from test_atomic_shield_total_integration import (
    ROOT, ROOT_CID, ordinary, resolve, assert_lane, history_roundtrip,
    test_total_keeps_native_world_hp_separate_from_player_shield_amounts as verify_world,
    test_total_preserves_exact_player_role_uid_and_skill_classification as verify_player,
)

ARRAYS = {
    'finish': [14516, 14150, 14273],
    'switch_effect': [14516, 14150, 14273, 14411, 14423],
    'finishbyid_effect': [14516, 14150, 14273, 14275, 14423],
}
AMOUNTS = {'mixed': (40, 30, 10), 'pure': (40, 0, 40), 'multilayer': (100, 70, 30),
           'zero_lethal': (40, 30, 0)}
ARRAY_FAULTS = (
    'dispatch_order', 'node_substitution', 'wrong_bb', 'wrong_source', 'missing_predicate',
    'duplicate_predicate', 'false_then_dispatch', 'predicate_nonbool', 'snapshot_changed',
    'header_changed', 'count_changed', 'array_reordered', 'node_changed', 'return_nonbool',
    'return_true', 'missing_action_return', 'prior_failure',
)
SUFFIX_CLASSES = {'FinishBuff': 'finish', 'SwitchMode': 'switch_effect',
                  'CreateEffect': 'switch_effect', 'FinishBuffsById': 'finishbyid_effect'}
SET_FAULTS = (
    'node_allowed_enter', 'node_allowed_exit', 'node_execute_enter', 'node_execute_exit',
    'modifier_int_enter', 'modifier_int_exit', 'modifier_ushort_enter', 'modifier_ushort_exit',
    'slot4_enter', 'slot4_exit', 'slot5_enter', 'slot5_exit', 'slot6_enter', 'slot6_exit',
    'multiple', 'missing_dispatch', 'missing_return', 'wrong_flags', 'raw_changed',
    'nonbool', 'false_return', 'header_changed', 'outer_false', 'outer_nonbool', 'prior_failure',
    'original_flags',
)


@pytest.fixture(scope='module')
def reports():
    configs = {}
    for kind in ARRAYS:
        for mode in ('mixed', 'pure', 'multilayer'):
            configs[f'{kind}:{mode}'] = [mode, {'arrayKind': kind}]
        configs[f'{kind}:executed'] = ['mixed', {'arrayKind': kind, 'predicateOutcome': True}]
    configs['source0'] = ['mixed', {'sourceType': 0}]
    configs['block_source3'] = ['mixed', {'arrayKind': 'block_only', 'sourceType': 3}]
    configs['source3'] = ['mixed', {'sourceType': 3}]
    configs['source128'] = ['mixed', {'sourceType': 128}]
    for fault in ARRAY_FAULTS:
        configs['array:' + fault] = ['mixed', {'arrayKind': 'switch_effect', 'arrayFault': fault}]
    for klass, kind in SUFFIX_CLASSES.items():
        configs[f'suffix_executed:{klass}'] = ['mixed', dict(singleSuffix=klass, predicateOutcome=True)]
        for gate in ('allowed', 'slot4', 'slot5', 'slot6'):
            for phase in ('enter', 'exit'):
                configs[f'suffix:{klass}:{gate}:{phase}'] = ['mixed', dict(
                    arrayKind=kind, faultClass=klass, arrayFault=f'suffix_{gate}_{phase}')]
    for position in ('before', 'after'):
        for mode in ('mixed', 'zero_lethal'):
            configs[f'set:{position}:{mode}'] = [mode, {'setFlagPosition': position}]
    for index in (0, 31, 32, 65535):
        configs[f'index:{index}'] = ['mixed', dict(setFlagPosition='after', setFlagIndex=index)]
    configs['set_source0'] = ['mixed', dict(setFlagPosition='before', setFlagSourceType=0)]
    configs['set_source128'] = ['mixed', dict(setFlagPosition='before', setFlagSourceType=128)]
    configs['set_bound'] = ['mixed', dict(setFlagPosition='bound', setFlagCarryBits='0')]
    for fault in SET_FAULTS:
        configs['set_fault:' + fault] = ['mixed', dict(setFlagPosition='before', setFlagFault=fault)]
    script = """
const{run,runBlockGuard}=require('./tests/event_probe_shield_total_action_array_fixture'),native=require('./tests/event_probe_shield_native_array_fixture'),result={},configs=JSON.parse(process.argv[1]);
for(const owned of [false,true])for(const [key,[mode,options]]of Object.entries(configs)){
 if(key.startsWith('finish:')||key.startsWith('switch_effect:')||key.startsWith('finishbyid_effect:')||key.startsWith('array:')||key.startsWith('suffix:')||key.startsWith('suffix_executed:'))
  result[owned+':'+key]=native.run(mode,options);
 else result[owned+':'+key]=run(mode,{owned,...options});
}
for(const owned of [false,true])for(const phase of ['enter','exit'])result[owned+':block_guard:'+phase]=runBlockGuard(phase,{owned});
for(const owned of [false,true])for(const phase of [null,'enter','exit'])result[owned+':native_block_guard:'+phase]=native.runBlockGuard(phase);
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(['node', '-e', script, json.dumps(configs)], cwd=ROOT,
                            check=True, capture_output=True, encoding='utf-8', timeout=180)
    reports=json.loads(result.stdout)
    for owned in (False,True):
        prefix=str(owned).lower()+':'
        for key in configs:
            if key.startswith(('finish:','switch_effect:','finishbyid_effect:','array:','suffix:','suffix_executed:')):continue
            report=reports[prefix+key]
            if key.startswith('set:'):
                amounts=(40,30,0,'finished',10)if key.endswith('zero_lethal')else(40,30,10,'alive',0)
                positive=True
            else:
                amounts=(40,40,0,'alive',0)if key=='source128'else(40,30,10,'alive',0)
                positive=key in ('source0','block_source3','set_source0')or key.startswith('index:')
            reports[prefix+key]=(with_consumer_totals(report,{ROOT_CID:amounts})if positive
                                 else with_consumer_components(report,{ROOT_CID:amounts}))
        for phase in ('enter','exit'):
            reports[prefix+'block_guard:'+phase]=with_consumer_components(reports[prefix+'block_guard:'+phase],
                {ROOT_CID:(40,40,0,'alive',0)})
    return reports


def checked(reports, owned, key):
    report = reports[f'{str(owned).lower()}:{key}']
    assert report['mark']['error'] is None and report['mark']['active'] == 0
    assert report['mark']['atomic_hp_settlement_version'] == 6
    if report['replay']is not None:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        assert report['replay']['projection_failures']==[]
        if 'consumer_wire_overlay'in report:
            assert report['replay']['owned_read_failures']==report['consumer_wire_overlay']['original_owned_read_failures']
        else:assert report['replay']['owned_read_failures']==[]
    return report


def assert_money(report, *, nominal=40, hp=30, shield=10, overkill=0):
    observer, capture, raw = ordinary(report)
    original = deepcopy(raw)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert_lane(lane, nominal=nominal, hp=hp, shield=shield, overkill=overkill)
    assert observer.acknowledged == report['mark']['sequence'] and raw == original
    return lane


def native_control(reports,owned,kind='finish'):
    report=checked(reports,owned,kind+':mixed')
    assert 'consumer_wire_overlay'not in report
    _,_,fact,hp,decision=resolve(report)
    assert hp==30 and fact['shield_total']['return_bits']==str(10*(1<<32))
    assert decision.shield_total_authority=='modifier_extra_data'and decision.shield==10
    return report


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('kind', ARRAYS)
@pytest.mark.parametrize('mode', ['mixed', 'pure', 'multilayer'])
def test_actual_block_then_false_predicate_stops_before_suffix_execute(reports, owned, kind, mode):
    report = checked(reports, owned, f'{kind}:{mode}')
    _, _, fact, hp, decision = resolve(report)
    nominal, expected_hp, shield = AMOUNTS[mode]
    assert fact['version'] == 3 and hp == expected_hp and decision.nominal == nominal
    assert decision.shield_total_authority == 'modifier_extra_data' and decision.shield == shield
    total = fact['shield_total']
    assert total['entry_bits'] == '0' and int(total['return_bits']) == shield * (1 << 32)
    assert total['block_count'] == (2 if mode == 'multilayer' else 1)
    assert sum(int(item['absorbed_bits']) for item in total['layer_bits']) == int(total['return_bits'])
    assert [item['layer_id'] for item in total['layer_bits']] == [item['layer_id'] for item in fact['shield_layers']]
    assert report['array_contract']['domain']=='independent_stock_numeric_array_control'
    assert report['array_contract']['negative_debit']is(mode!='pure')
    dispatches = [item['label'] for item in report['calls'] if item['edge'] == 'entry' and item['label']in('block_dispatch','predicate_dispatch','finish_dispatch')]
    assert dispatches == ['block_dispatch', 'predicate_dispatch'] * total['block_count']
    assert all(layer['blackboard_after']['dynamic']!=0 for layer in report['layers'])
    assert_money(report, nominal=nominal, hp=hp, shield=shield)


@pytest.mark.parametrize('owned', [False, True])
def test_consumer_wire_source_zero_subset_retains_the_old_block_predicate_contract(reports, owned):
    report = checked(reports, owned, 'source0')
    assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    *_, decision = resolve(report)
    assert decision.shield_total_authority == 'modifier_extra_data' and decision.shield == 10
    assert any(item['label'] == 'block_dispatch' and item['event'] == 'entry' for item in report['trace'])
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
def test_consumer_wire_block_source3_contract_does_not_borrow_finish_mask1(reports, owned):
    report = checked(reports, owned, 'block_source3')
    assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    _, _, fact, hp, decision = resolve(report)
    assert hp == 30 and decision.shield == 10 and decision.shield_total_authority == 'modifier_extra_data'
    assert fact['shield_total']['block_count'] == 1
    assert [row['label'] for row in report['trace'] if row['event'] == 'entry' and row['label'].endswith('_dispatch')] == ['block_dispatch']
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('phase', ['enter', 'exit'])
def test_block_allowed_gate_has_valid_native_noop_control_and_preserves_legacy_wire_case(reports, owned, phase):
    report = checked(reports, owned, 'block_guard:' + phase)
    _, _, fact, hp, decision = resolve(report)
    assert hp == 40 and decision.nominal == 40 and decision.shield == 0
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    assert not any(row['event'] == 'entry' and row['label'] == 'execute' for row in report['trace'])
    assert_money(report, hp=40, shield=0)
    control=checked(reports,owned,'native_block_guard:null')
    *_,decision=resolve(control)
    assert decision.shield_total_authority=='modifier_extra_data'and decision.shield==0
    native=checked(reports,owned,'native_block_guard:'+phase)
    _,_,fact,hp,decision=resolve(native)
    assert hp==40 and decision.nominal==40 and 'shield_total'not in fact
    note=native['batch']['hp_context'][0]['shield_total_capture']
    assert note['reason']=='hotfix_unverified'and note['gate']=='BlockDamage.__Hotfix0_get_allowedSource'
    assert_money(native,hp=40,shield=0)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('source,hp,shield', [(3, 30, 10), (128, 40, 0)])
def test_allowed_mismatch_reaches_unproven_error_chain_and_never_certifies_zero(reports, owned, source, hp, shield):
    report = checked(reports, owned, f'source{source}')
    _, _, fact, actual_hp, decision = resolve(report)
    assert actual_hp == hp and decision.nominal == 40 and decision.shield == shield
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert any(item['event'] == 'native_error_path' for item in report['trace'])
    assert_money(report, hp=hp, shield=shield)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('kind', ARRAYS)
def test_actual_finish_is_proved_while_further_executed_suffix_bodies_stay_unknown(reports, owned, kind):
    native_control(reports,owned,kind)
    report = checked(reports, owned, f'{kind}:executed')
    _, _, fact, hp, decision = resolve(report)
    if kind=='finish':
        assert decision.shield_total_authority=='modifier_extra_data'and fact['shield_total']['amount']==10
    else:
        assert 'shield_total'not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert any(item['label']=='finish_dispatch'and item['edge']=='entry'for item in report['calls'])
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('klass', SUFFIX_CLASSES)
def test_finish_execute_has_own_proof_and_other_suffix_execute_classes_do_not(reports, owned, klass):
    native_control(reports,owned,SUFFIX_CLASSES[klass])
    report = checked(reports, owned, f'suffix_executed:{klass}')
    _, _, fact, hp, decision = resolve(report)
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    if klass=='FinishBuff':assert decision.shield_total_authority=='modifier_extra_data'
    else:
        assert 'shield_total'not in fact and decision.shield_total_authority is None
        note=report['batch']['hp_context'][0]['shield_total_capture']
        assert note['reason']=='action_unverified'and note['stage']=='action_dispatch'
        assert note['action_class_index']=={'SwitchMode':14411,'CreateEffect':14423,'FinishBuffsById':14275}[klass]
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('fault', ARRAY_FAULTS)
def test_whole_array_and_actual_dispatch_gaps_do_not_borrow_the_native_sum(reports, owned, fault):
    native_control(reports,owned,'switch_effect')
    report = checked(reports, owned, 'array:' + fault)
    _, _, fact, hp, decision = resolve(report)
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    note = report['batch']['hp_context'][0]['shield_total_capture']
    assert note['status'] == 'unverified'
    if fault == 'prior_failure':
        assert note['stage'] == 'lua' and note['reason'] == 'writer_observed'
        assert 'action_classes' not in note
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('klass', SUFFIX_CLASSES)
@pytest.mark.parametrize('gate', ['allowed', 'slot4', 'slot5', 'slot6'])
@pytest.mark.parametrize('phase', ['enter', 'exit'])
def test_even_unexecuted_suffix_requires_exact_whole_array_getter_and_slots(reports, owned, klass, gate, phase):
    native_control(reports,owned,SUFFIX_CLASSES[klass])
    report = checked(reports, owned, f'suffix:{klass}:{gate}:{phase}')
    _, _, fact, hp, decision = resolve(report)
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert not any(item['label']=='finish_dispatch'and item['edge']=='entry'for item in report['calls'])
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('position', ['before', 'after'])
@pytest.mark.parametrize('mode', ['mixed', 'zero_lethal'])
def test_single_set_flag_owns_its_separate_copy_without_equating_it_to_frame_sum(reports, owned, position, mode):
    report = checked(reports, owned, f'set:{position}:{mode}')
    assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    _, _, fact, hp, decision = resolve(report)
    nominal, expected_hp, shield = AMOUNTS[mode]
    assert hp == expected_hp and decision.shield_total_authority == 'modifier_extra_data'
    assert decision.nominal == nominal and decision.shield == shield
    helper, = [item for item in report['trace'] if item['label'] == 'set_flag_inputs']
    assert helper['carry_bits'] == helper['after_bits'] == str(7 * (1 << 32))
    assert helper['original_flags'] == 0 and helper['after_flags'] == 0x80000000
    assert fact['shield_total']['block_count'] == (1 if mode == 'mixed' else 0)
    assert_money(report, nominal=nominal, hp=hp, shield=shield, overkill=10 if mode == 'zero_lethal' else 0)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('index', [0, 31, 32, 65535])
def test_set_flag_uses_unsigned_or_and_the_native_low_five_shift_bits(reports, owned, index):
    report = checked(reports, owned, f'index:{index}')
    *_, decision = resolve(report)
    assert decision.shield_total_authority == 'modifier_extra_data'
    helper, = [item for item in report['trace'] if item['label'] == 'set_flag_inputs']
    assert helper['after_flags'] == 0x80000000 | (1 << (index & 31))
    assert helper['original_flags'] == 0
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('source', [0, 128])
def test_set_flag_source_subset_and_error_path_are_separate_domains(reports, owned, source):
    report = checked(reports, owned, f'set_source{source}')
    _, _, fact, hp, decision = resolve(report)
    if source == 0:
        assert decision.shield_total_authority == 'modifier_extra_data'
    else:
        assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
def test_set_flag_actual_dispatch_is_not_authorized_inside_bound_buff_context(reports, owned):
    report = checked(reports, owned, 'set_bound')
    _, _, fact, hp, decision = resolve(report)
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    note = report['batch']['hp_context'][0]['shield_total_capture']
    assert note['status']=='unverified'
    assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    helper, = [item for item in report['trace'] if item['label'] == 'set_flag_inputs']
    assert helper['original_flags'] == 0 and helper['carry_bits'] == helper['after_bits'] == '0'
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('fault', SET_FAULTS)
def test_set_flag_bad_copy_writer_hotfix_dispatch_or_return_keeps_total_unknown(reports, owned, fault):
    report = checked(reports, owned, 'set_fault:' + fault)
    _, _, fact, hp, decision = resolve(report)
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    note = report['batch']['hp_context'][0]['shield_total_capture']
    if fault == 'prior_failure':
        # This legacy interleaving can lose capture before the writer. Retain
        # its actual first failure and the call; the same Lua fault on a real
        # PASS array control is tested separately above.
        assert note['status']=='unverified'
        assert any(row['event']=='entry'and row['label']=='lua'for row in report['trace'])
    assert_money(report)


@pytest.mark.parametrize('key', ['finish:mixed', 'switch_effect:pure', 'finishbyid_effect:multilayer',
                                 'set:before:mixed', 'set:after:zero_lethal'])
def test_full_arrays_and_helper_keep_true_skill_ack_history_and_raw_replay(reports, tmp_path, key):
    report = checked(reports, True, key)
    saved = history_roundtrip(report, tmp_path)
    nominal, hp, shield = AMOUNTS[key.rsplit(':', 1)[1]]
    assert_lane(saved['rows'][ROOT_CID]['settled_damage'], nominal=nominal, hp=hp, shield=shield,
                overkill=10 if key.endswith('zero_lethal') else 0)


@pytest.mark.parametrize('key', ['switch_effect:mixed', 'set:after:mixed'])
def test_full_array_amounts_keep_native_world_hp_separate(reports, monkeypatch, key):
    verify_world({'owned:mixed': checked(reports, True, key)}, monkeypatch, 'mixed')


@pytest.mark.parametrize('collection,owner', [('all', 1), ('local', 3)])
def test_full_array_keeps_exact_player_uid_and_host_collection(reports, collection, owner):
    verify_player({'owned:mixed': checked(reports, True, 'finishbyid_effect:mixed')}, collection, owner, 'mixed')
