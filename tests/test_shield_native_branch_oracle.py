"""Native inputs determine numbers and copy order, independently of producer."""
import json
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]
Q=1<<32


def run(input):
    node=shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for independent native branch model')
    script="const o=require('./tests/shield_native_branch_oracle');process.stdout.write(JSON.stringify(o.executeBlock(JSON.parse(process.argv[1]))));"
    return json.loads(subprocess.check_output([node,'-e',script,json.dumps(input)],cwd=ROOT,text=True))


@pytest.mark.parametrize('bb,node,absorbed,remaining,stored,predicate',[
    ({'dynamic':50},{},40,0,10,False),
    ({'dynamic':10},{},10,30,0,True),
    ({'dynamic':10},{'negative':True},10,30,-30,False),
    ({'dynamic':0},{},0,40,0,True),
    ({},{},0,40,0,True),
    ({'value':10},{'dynamic':False,'fixed':True},10,30,0,True),
    ({'dynamic':50,'value':1},{'dynamic':True,'fixed':True},40,0,10,False),
])
def test_native_min_and_debit_determine_real_pure_mixed_zero_fixed_and_negative_inputs(bb,node,absorbed,remaining,stored,predicate):
    result=run({'blackboard':bb,'node':node})
    assert result['absorbed_bits']==str(absorbed*Q)
    assert result['final']['value']==str(remaining*Q)
    assert result['final']['extra']==str(absorbed*Q)
    assert result['blackboard_after']['dynamic']==stored
    assert result['assign_copy']['value']==str(40*Q)and result['assign_copy']['extra']=='0'
    assert result['assign_count']==1 and result['returned']is True
    assert (stored==0)is predicate


def test_assign_sees_opening_before_local_add_and_final_snapshot_copyback():
    result=run({'modifier':{'extra_bits':str(5*Q)},'blackboard':{'dynamic':50}})
    rows=result['steps'];ops=[row['op']for row in rows]
    assign=next(row for row in rows if row['op']=='assign_enter')
    local=next(row for row in rows if row['op']=='local_add_extra')
    leave=next(row for row in rows if row['op']=='assign_leave')
    copyback=next(row for row in rows if row['op']=='snapshot_writeback')
    assert assign['modifier']['extra']==leave['modifier']['extra']==str(5*Q)
    assert local['modifier']['extra']==copyback['modifier']['extra']==str(45*Q)
    assert ops.index('assign_enter')<ops.index('assign_leave')<ops.index('local_add_extra')<ops.index('snapshot_writeback')
    assert assign['holder']!=local['holder']!=copyback['holder']
    queries=[row for row in rows if row['op']=='get_isCancelled']
    assert len(queries)==2
    assert queries[0]['holder'].endswith('.snapshot')and queries[1]['holder'].endswith('.local')
    assert all(row['returned']is False and row['modifier']['cancel']==0 and row['modifier']['delta_type']==1 for row in queries)
    assert ops.index('set_deltaType')<ops.index('set_cancelReason')<ops.index('on_block_damage_enter')


@pytest.mark.parametrize('input,branch',[
    ({'modifier':{'delta_type':0}},'cancelled_or_zero'),
    ({'modifier':{'value_bits':'0'}},'cancelled_or_zero'),
    ({'modifier':{'value_bits':'42949'}},'cancelled_or_zero'),
    ({'modifier':{'damage_type':0}},'not_damage'),
    ({'modifier':{'damage_type':4}},'not_damage'),
    ({'modifier':{'target_type':1}},'not_damage'),
    ({'node':{'filter_damage':True,'damage_mask':4}},'damage_mask_mismatch'),
    ({'modifier':{'apply_way':3},'node':{'filter_apply':True,'apply_filter':1}},'apply_way_mismatch'),
    ({'modifier':{'ignore_cancel':8}},'ignore_block_reason'),
    ({'modifier':{'ignore_cancel':16},'node':{'show_number':True}},'ignore_block_reason'),
])
def test_native_early_false_is_not_an_assign_missing_positive_or_a_fabricated_zero_layer(input,branch):
    result=run(input)
    assert result['branches']==[branch]and result['returned']is False
    assert result['assign_count']==0 and result['assign_copy']is None
    assert result['initial']==result['final']and result['positive_layers']==[]
    assert not any(row['op']=='snapshot_writeback'for row in result['steps'])


def test_no_resource_skips_assign_but_absorbs_incoming_and_is_explicitly_outside_numeric_authority():
    result=run({'node':{'dynamic':False,'fixed':False},'blackboard':{}})
    assert result['assign_count']==0 and result['absorbed_bits']==str(40*Q)
    assert result['final']['extra']==str(40*Q)and result['final']['value']=='0'
    assert result['unknown']==['no_resource_authority']and result['positive_math_domain']is False


def test_negative_resource_native_min_is_negative_and_never_becomes_positive_layer():
    result=run({'blackboard':{'dynamic':-10}})
    assert result['absorbed_bits']==str(-10*Q)and result['final']['value']==str(50*Q)
    assert result['positive_layers']==[]and result['positive_math_domain']is False


def test_native_fp_epsilon_uses_strict_boundary_and_immutable_locked_value_is_not_faked():
    boundary=run({'modifier':{'value_bits':'42950'},'blackboard':{'dynamic':50}})
    assert boundary['returned']is True and boundary['assign_count']==1
    locked=run({'modifier':{'flags':65536},'blackboard':{'dynamic':50}})
    assert locked['final']['value']==str(40*Q)and locked['final']['extra']==str(40*Q)
    assert 'value_locked_authority'in locked['unknown']


@pytest.mark.parametrize('input',[
    {'hotfixes':['BlockDamage.__Hotfix0_Execute']},
    {'blackboard':None},
    {'controller_present':False,'blackboard':{'dynamic':50}},
])
def test_unmodeled_hotfix_or_native_exception_never_has_a_fabricated_normal_endpoint(input):
    result=run(input)
    assert result['returned']is None and result['final']is None and result['total_candidate_bits']is None


def test_native_single_precision_boundaries_do_not_silently_double_round_int64():
    script="""
const o=require('./tests/shield_native_branch_oracle');
const n=(1n<<60n)+(1n<<36n)+1n;
process.stdout.write(JSON.stringify({actual:o.fpAsFloat(n),naive:Math.fround(Number(n)/4294967296),
 from:o.fpFromFloat(.1).toString(),epsilon:o.FP_EPS.toString(),minimum_zero:o.isZero(-(1n<<63n))}));
"""
    report=json.loads(subprocess.check_output(['node','-e',script],cwd=ROOT,text=True))
    assert report['actual']==268435488 and report['naive']==268435456
    assert report['from']=='429496736'and report['epsilon']=='42950'and report['minimum_zero']is False


def test_results_cannot_be_supplied_as_oracle_inputs():
    script="""
const o=require('./tests/shield_native_branch_oracle');let rejected=0;
for(const key of ['absorbed','absorbed_bits','predicateOutcome'])try{o.executeBlock({[key]:10});}catch{rejected++;}
process.stdout.write(String(rejected));
"""
    assert subprocess.check_output(['node','-e',script],cwd=ROOT,text=True)=='3'


def test_multi_buff_copyback_is_the_next_buff_opening_and_depletion_stops_later_assigns():
    script="""
const o=require('./tests/shield_native_branch_oracle');
process.stdout.write(JSON.stringify({mixed:o.executeLayers({resources:[10,20]}),
 depleted:o.executeLayers({resources:[10,90,50]}),carry:o.executeLayers({resources:[10,20],extra_bits:'21474836480'})}));
"""
    result=json.loads(subprocess.check_output(['node','-e',script],cwd=ROOT,text=True))
    mixed=result['mixed'];assert mixed['final']['value']==str(70*Q)and mixed['final']['extra']==str(30*Q)
    assert mixed['layers'][0]['assign_copy']['extra']=='0'
    assert mixed['layers'][1]['assign_copy']['extra']==str(10*Q)
    assert mixed['layers'][1]['assign_copy']['value']==str(90*Q)
    depleted=result['depleted'];assert depleted['final']['extra']==str(100*Q)
    assert [layer['assign_count']for layer in depleted['layers']]==[1,1,0]
    assert depleted['layers'][2]['branches']==['cancelled_or_zero']
    assert result['carry']['initial']['extra']==str(5*Q)and result['carry']['final']['extra']==str(35*Q)


@pytest.mark.parametrize('input',[
    {'node':{'predicateOutcome':True}}, {'node':{'virtualOverride':123}},
    {'blackboard':{'Dynamic':50}}, {'blackboard':{'dynamic':'50'}},
    {'blackboard':{'dynamic':50,'unknown':1}},
])
def test_unsupported_data_is_rejected_instead_of_silently_projecting_a_known_domain(input):
    script="const o=require('./tests/shield_native_branch_oracle');try{o.executeBlock(JSON.parse(process.argv[1]));process.exit(2)}catch(e){process.stdout.write(e.message)}"
    result=subprocess.run(['node','-e',script,json.dumps(input)],cwd=ROOT,text=True,capture_output=True)
    assert result.returncode==0 and ('Unsupported'in result.stdout or 'declared canonical'in result.stdout)


def test_show_number_reason4_effect_and_target_absence_are_derived_from_native_inputs():
    show=run({'node':{'show_number':True},'blackboard':{'dynamic':50},'target_live':False})
    assert show['final']['cancel']==4 and show['final']['delta_type']==0
    assert not any(row['op']=='on_block_damage_enter'for row in show['steps'])
    assert next(row for row in show['steps']if row['op']=='effect_dispatch')['effect']=='common_buff_parry_02'
    nonunit=run({'blackboard':{'dynamic':50},'effect_target_kind':'non_unit'})
    assert not any(row['op']=='incidental_get_animator'for row in nonunit['steps'])
    override=run({'blackboard':{'dynamic':50},'effect_override':True})
    assert 'effect_virtual_override'in override['unknown']and override['positive_math_domain']is False
