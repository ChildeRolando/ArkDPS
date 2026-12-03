"""Real Block -> IsZero -> skipped suffix arrays, and separate SetSharedFlag."""
from copy import deepcopy
import json
import subprocess

import pytest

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
const{run,runBlockGuard}=require('./tests/event_probe_shield_total_action_array_fixture'),result={},configs=JSON.parse(process.argv[1]);
for(const owned of [false,true])for(const [key,[mode,options]]of Object.entries(configs))result[owned+':'+key]=run(mode,{owned,...options});
for(const owned of [false,true])for(const phase of ['enter','exit'])result[owned+':block_guard:'+phase]=runBlockGuard(phase,{owned});
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(['node', '-e', script, json.dumps(configs)], cwd=ROOT,
                            check=True, capture_output=True, encoding='utf-8', timeout=180)
    return json.loads(result.stdout)


def checked(reports, owned, key):
    report = reports[f'{str(owned).lower()}:{key}']
    assert report['mark']['error'] is None and report['mark']['active'] == 0
    assert report['mark']['atomic_hp_settlement_version'] == 6
    if owned:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        assert report['replay']['owned_read_failures'] == report['replay']['projection_failures'] == []
    return report


def assert_money(report, *, nominal=40, hp=30, shield=10, overkill=0):
    observer, capture, raw = ordinary(report)
    original = deepcopy(raw)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert_lane(lane, nominal=nominal, hp=hp, shield=shield, overkill=overkill)
    assert observer.acknowledged == report['mark']['sequence'] and raw == original
    return lane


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
    dispatches = [item['label'] for item in report['trace'] if item['event'] == 'entry' and item['label'].endswith('_dispatch')]
    assert dispatches == ['block_dispatch', 'predicate_dispatch'] * total['block_count']
    getters = [item for item in report['trace'] if item['event'] == 'native_getter' and item['label'] == 'allowed_source']
    assert [item['mask'] for item in getters] == [63, 63, 1] * total['block_count']
    assert all(not (int(item['result'], 16) & 255) for item in report['trace']
               if item['event'] == 'leave' and item['label'] in ('predicate_dispatch', 'action_util'))
    assert_money(report, nominal=nominal, hp=hp, shield=shield)


@pytest.mark.parametrize('owned', [False, True])
def test_source_zero_is_a_native_subset_and_still_executes_block_and_predicate(reports, owned):
    report = checked(reports, owned, 'source0')
    *_, decision = resolve(report)
    assert decision.shield_total_authority == 'modifier_extra_data' and decision.shield == 10
    assert any(item['label'] == 'block_dispatch' and item['event'] == 'entry' for item in report['trace'])
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
def test_block_only_mask63_accepts_source3_without_borrowing_finish_mask1(reports, owned):
    report = checked(reports, owned, 'block_source3')
    _, _, fact, hp, decision = resolve(report)
    assert hp == 30 and decision.shield == 10 and decision.shield_total_authority == 'modifier_extra_data'
    assert fact['shield_total']['block_count'] == 1
    assert [row['label'] for row in report['trace'] if row['event'] == 'entry' and row['label'].endswith('_dispatch')] == ['block_dispatch']
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('phase', ['enter', 'exit'])
def test_false_predicate_still_requires_next_unexecuted_block_allowed_getter_nil(reports, owned, phase):
    report = checked(reports, owned, 'block_guard:' + phase)
    _, _, fact, hp, decision = resolve(report)
    assert hp == 40 and decision.nominal == 40 and decision.shield == 0
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    note = report['batch']['hp_context'][0]['shield_total_capture']
    assert note['reason'] == 'hotfix_unverified' and note['gate'] == 'BlockDamage.__Hotfix0_get_allowedSource'
    assert not any(row['event'] == 'entry' and row['label'] == 'execute' for row in report['trace'])
    assert_money(report, hp=40, shield=0)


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
def test_actual_finish_execute_is_outside_the_skipped_suffix_authority(reports, owned, kind):
    report = checked(reports, owned, f'{kind}:executed')
    _, _, fact, hp, decision = resolve(report)
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert any(item['label'] == 'suffix_dispatch' and item['event'] == 'entry' for item in report['trace'])
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('klass', SUFFIX_CLASSES)
def test_each_skipped_only_class_is_rejected_if_its_execute_is_actually_called(reports, owned, klass):
    report = checked(reports, owned, f'suffix_executed:{klass}')
    _, _, fact, hp, decision = resolve(report)
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    note = report['batch']['hp_context'][0]['shield_total_capture']
    assert note['reason'] == 'action_unverified' and note['stage'] == 'action_dispatch'
    assert note['action_class_index'] == {'FinishBuff': 14273, 'SwitchMode': 14411,
        'CreateEffect': 14423, 'FinishBuffsById': 14275}[klass]
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('fault', ARRAY_FAULTS)
def test_whole_array_and_actual_dispatch_gaps_do_not_borrow_the_native_sum(reports, owned, fault):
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
    report = checked(reports, owned, f'suffix:{klass}:{gate}:{phase}')
    _, _, fact, hp, decision = resolve(report)
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert not any(item['label'] == 'suffix_dispatch' and item['event'] == 'entry' for item in report['trace'])
    assert_money(report)


@pytest.mark.parametrize('owned', [False, True])
@pytest.mark.parametrize('position', ['before', 'after'])
@pytest.mark.parametrize('mode', ['mixed', 'zero_lethal'])
def test_single_set_flag_owns_its_separate_copy_without_equating_it_to_frame_sum(reports, owned, position, mode):
    report = checked(reports, owned, f'set:{position}:{mode}')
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
    assert note['reason'] == 'action_unverified' and note['stage'] == 'action_dispatch'
    assert note['action_class_index'] == 14813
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
        assert note['reason'] == 'writer_observed' and note['stage'] == 'lua'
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
