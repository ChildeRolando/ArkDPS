"""Pinned-native inputs through real callbacks and business consumers.

Expected amounts below are independently derived native examples. No total,
absorbed argument or predicate result is supplied to the input fixture. Shared
helpers below only drive the actual reader, terminal ACK and history services.
"""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from event_stream import StreamGap
from test_atomic_shield_total_integration import ordinary, resolve, root, history_roundtrip

ROOT=Path(__file__).resolve().parents[1]
CID='char_4082_qiubai'
Q=1<<32
CASES={
    'pure':('pure',{},40,0,40),
    'mixed':('mixed',{},40,30,10),
    'negative_debit':('negative',{},40,30,10),
    'zero_resource':('zero_resource',{},40,40,0),
    'fixed':('mixed',{'node':{'dynamic':False,'fixed':True},'blackboard':{'value':10}},40,30,10),
    'sp_ignored':('mixed',{'modifier':{'ignore_for_sp':True}},40,30,10),
    'filtered':('pure',{'node':{'filter_damage':True,'damage_mask':4}},40,40,0),
    'ignore_cancel':('pure',{'modifier':{'ignore_cancel':8}},40,40,0),
    'reason4':('pure',{'showNumber':True},40,0,40),
    'event54_empty':('pure',{'event54Kind':'none'},40,0,40),
    'event54_block':('pure',{'event54Kind':'block'},40,0,40),
    'finish_context7':('mixed',{'contextModifier':{'value_bits':str(17*Q),'extra_bits':str(7*Q)}},40,30,10),
    'multilayer':('mixed',{'resources':[10,20]},100,70,30),
    'depleted_then_false':('pure',{'resources':[10,90,50]},100,0,100),
}
FAULTS={
    'missing_snapshot_hook':('mixed',{'omitHooks':['context_take_snapshot']}),
    'missing_owned_snapshot':('mixed',{'missingField':'support.snapshot','allowIncompleteOwned':True}),
    'missing_chain_modifier':('mixed',{'missingField':'total.chain_modifier'}),
    'missing_chain_snapshot':('mixed',{'missingField':'total.chain_snapshot'}),
    'missing_chain_node':('mixed',{'missingField':'total.chain_node'}),
    'missing_sp_modifier':('mixed',{'missingField':'total.sp_modifier'}),
    'context_copy_changed':('mixed',{'wrongContextCopy':True}),
    'ref_writeback_changed':('mixed',{'wrongRefWriteback':True}),
    'fresh_source_changed':('mixed',{'sourceUidAtAssign':True}),
    'fresh_target_changed':('mixed',{'targetUidAtAssign':True}),
    'finish_before_dispose':('mixed',{'finishBeforeDispose':True}),
    'incidental_getter_parent':('pure',{'wrongGetterParent':True}),
    'animator_slot40':('pure',{'virtualFault':'animator_ignore'}),
    'target_slot108':('pure',{'virtualFault':'target_ignore'}),
    'hotfix_inner_get_value':('mixed',{'hotfix':{'key':'Modifier','field':'__Hotfix0_get_value'}}),
    'hotfix_run_actions':('mixed',{'hotfix':{'key':'Buff','field':'__Hotfix0__RunActions'}}),
    'hotfix_enemy_ignore':('pure',{'hotfix':{'key':'Enemy','field':'__Hotfix0_TryIgnoreEffect'}}),
    'hotfix_animator_ignore':('pure',{'hotfix':{'key':'EmptyAnimator','field':'__Hotfix0_TryIgnoreEffect'}}),
}
UNKNOWN_INPUTS={
    'no_resource':('pure',{'node':{'dynamic':False,'fixed':False}}),
    'negative_resource':('pure',{'resource':-10}),
    'value_locked':('pure',{'modifier':{'flags':65536}}),
    'entry_carry':('pure',{'modifier':{'extra_bits':str(5*Q)}}),
}


@pytest.fixture(scope='module')
def reports():
    script="""
const {run}=require('./tests/event_probe_shield_native_chain_fixture'),out={};
for(const[key,[name,options]]of Object.entries(JSON.parse(process.argv[1])))
 out[key]=run(name,{owned:true,...options});
process.stdout.write(JSON.stringify(out));
"""
    cases={key:row[:2]for key,row in CASES.items()}|FAULTS|UNKNOWN_INPUTS
    result=subprocess.run(['node','-e',script,json.dumps(cases)],cwd=ROOT,capture_output=True,
                          encoding='utf-8',check=False,timeout=60)
    assert result.returncode==0,result.stderr[-5000:]
    return json.loads(result.stdout)


def healthy(report):
    assert report['mark']['error']is None and report['mark']['active']==0
    replay=report['replay']
    assert all(replay['complete'])and replay['late_live_reads']==0
    assert replay['owned_read_failures']==replay['projection_failures']==[]


@pytest.mark.parametrize('name',CASES)
def test_native_inputs_have_exact_expected_money_before_using_the_producer(reports,name):
    report=reports[name];healthy(report)
    _,_,nominal,hp,shield=CASES[name]
    # Literals are the independently audited 40/50, 40/10 and 100/(10,20)
    # examples, not values read from producer output or a success certificate.
    assert report['inputs']==dict(nominal=nominal,hp=hp,shield=shield)
    assert report['layers'][-1]['final']['value']==str(hp*Q)
    assert report['layers'][-1]['final']['extra']==str(shield*Q)
    for row in report['snapshots']:
        assert len({row['taken'],row['action'],row['coreOut'],row['out']})==4
        assert row['index']==row['event']


def test_actual_schedule_queries_before_cancel_and_delays_finish_until_container_disposal(reports):
    pure=reports['pure'];labels=[row['label']for row in pure['calls']if row['edge']=='entry']
    assert labels.count('assign')==1 and labels.count('getter')==2
    assert labels.index('assign')<labels.index('entity_block_damage')<labels.index('create_effect4')
    assert labels.index('create_effect4')<labels.index('try_ignore_effect')<labels.index('animator_ignore_effect')
    assert [row['event']for row in pure['snapshots']]==[10,54]
    assert [row['context_extra']for row in pure['snapshots']]==['0',str(40*Q)]
    mixed=reports['mixed'];edges=mixed['calls']
    find=lambda label,edge:next(i for i,row in enumerate(edges)if row['label']==label and row['edge']==edge)
    assert find('finish_dispatch','entry')<find('mark_finish','entry')<find('core_context_dispose','entry')
    assert find('context_dispose','leave')<find('check_finished','entry')<find('buff_finish','entry')
    # Stock MarkFinish disables an active Buff before force-finishing it.
    # OnDisable unconditionally runs event25, even when its array is empty;
    # that returned snapshot is discarded rather than copied to the damage ref.
    assert [row['event']for row in mixed['snapshots']]==[10,25,1]
    assert mixed['snapshots'][-1]['context_extra']=='0'
    assert reports['finish_context7']['snapshots'][-1]['context_extra']==str(7*Q)
    assert [row['event']for row in reports['negative_debit']['snapshots']]==[10]
    assert [row['event']for row in reports['event54_empty']['snapshots']]==[10]


def test_multilayer_and_other_buff54_use_independent_holders_and_one_container_dispose(reports):
    report=reports['depleted_then_false'];layers=report['layers']
    assert [row['assign_count']for row in layers]==[1,1,0]
    assert layers[1]['initial']['extra']==str(10*Q)and layers[2]['initial']['extra']==str(100*Q)
    calls=report['calls'];start=next(i for i,row in enumerate(calls)if row['label']=='container_block_damage'and row['edge']=='entry')
    end=next(i for i,row in enumerate(calls)if row['label']=='container_block_damage'and row['edge']=='leave')
    inside=[row['label']for row in calls[start:end]if row['edge']=='entry']
    # The first Buff was already force-finished/disabled by its true suffix.
    # Container54's real finished-or-disabled getter skips that subscriber.
    assert inside.count('buff_block_damage')==2
    assert inside.count('context_set_modifier')==2 and inside.count('context_dispose')==1
    assert inside.count('core_context_dispose')==3  # Two54 + delayed first-Buff Finish1.
    copies=[row for row in report['snapshots']if row['event']==54]
    assert len(copies)==2 and len({row['action']for row in copies})==2
    assert {row['context_extra']for row in copies}=={str(100*Q)}


@pytest.mark.parametrize('name',CASES)
def test_native_chain_grants_its_own_exact_total_and_original_identity(reports,name):
    report=reports[name];healthy(report)
    _,_,nominal,expected_hp,shield=CASES[name]
    hit,commit,fact,hp,decision=resolve(report)
    assert hp==expected_hp
    assert commit['version']==6 and fact['version']==3
    total=fact['shield_total']
    assert total['method']=='modifier_extra_data'and total['entry_bits']=='0'
    assert total['amount']==shield and total['return_bits']==str(shield*Q)
    assert sum(int(row['absorbed_bits'])for row in total['layer_bits'])==shield*Q
    assert decision.shield==shield and decision.shield_total_known is True
    assert decision.shield_total_authority=='modifier_extra_data'and decision.nominal==nominal
    assert fact['source_instance_uid']==hit['source_instance_uid']==10
    assert hit['source']==CID and hit['source_character_uid']==301 and hit['target_uid']=='501'


@pytest.mark.parametrize('name',['pure','mixed','zero_resource','multilayer','depleted_then_false'])
def test_actual_reader_stats_skill_ack_history_and_replay_agree_once(reports,tmp_path,name):
    report=reports[name];_,_,nominal,hp,shield=CASES[name]
    observer,capture,records=ordinary(report);before=deepcopy(records)
    result=capture.sample();lane=result['rows'][CID]['settled_damage']
    assert lane['known_hp_damage']==hp and lane['known_shield_damage']==shield
    assert lane['observed_damage']==lane['observed_skill_damage']==nominal
    assert lane['observed_skill_damage_effective']==hp+shield
    assert lane['observed_hits']==lane['nominal_hits']==1
    assert lane['observed_non_skill_damage']==lane['observed_overkill_damage']==0
    assert observer.acknowledged==report['mark']['sequence']and capture.sample()==result
    assert records==before
    saved=history_roundtrip(report,tmp_path)
    persisted=saved['rows'][CID]['settled_damage']
    for key in ['known_hp_damage','known_shield_damage','observed_damage','observed_skill_damage',
                'observed_skill_damage_effective','observed_hits','nominal_hits','observed_overkill_damage']:
        assert persisted[key]==lane[key]


@pytest.mark.parametrize('fault',['amount','one_bit','source','layer_identity','missing_close'])
def test_consumer_mutations_cannot_apply_money_or_skill_or_ack_any_prefix(reports,fault):
    report=deepcopy(reports['mixed']);_,commit,fact=root(report)
    # Establish independent positive control before testing a corrupt batch.
    assert fact['version']==3 and fact['shield_total']['return_bits']==str(10*Q)
    if fault=='amount':fact['shield_total']['amount']+=1
    elif fault=='one_bit':fact['shield_total']['return_bits']=str(10*Q+1)
    elif fault=='source':fact['source_instance_uid']=11
    elif fault=='layer_identity':fact['shield_total']['layer_bits'][0]['layer_id']='0xdead'
    else:
        report['events']=[event for event in report['events']if event['kind']!='atomic_hp_commit']
        # Keep a contiguous transport batch so this checks the missing atomic
        # close, rather than failing earlier on the transport sequence gap.
        for index,event in enumerate(report['events'],1):event['sequence']=index
        report['mark']['sequence']=len(report['events'])
    observer,capture,records=ordinary(report);before=deepcopy(records)
    statistics=capture.adapter.statistics
    skill_fields=('skill_windows','skill_seen','settlement_skill_active','completed_skill_cast_invocations')
    skill_before={key:deepcopy(getattr(statistics,key))for key in skill_fields}
    with pytest.raises(StreamGap,match='atomic'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert not statistics.settled_boss and all(getattr(statistics,key)==value for key,value in skill_before.items())
    assert capture.adapter.event_stream.sequence==0 and observer.ack_calls==[0]
    assert records==before


@pytest.mark.parametrize('name',UNKNOWN_INPUTS)
def test_declared_unknown_native_numeric_domains_do_not_acquire_total_from_endpoint(reports,name):
    report=reports[name];healthy(report)
    _,_,fact,_,decision=resolve(report)
    assert fact is None or 'shield_total'not in fact
    assert decision is None or decision.shield_total_authority is None
    result=report['layers'][0]
    if name=='entry_carry':
        assert result['initial']['extra']==str(5*Q)
    else:
        assert result['positive_math_domain']is False and result['unknown']


@pytest.mark.parametrize('name',FAULTS)
def test_owned_producer_faults_withhold_only_the_total_and_keep_independent_axes(reports,name):
    # A passing negative requires its same fixture initialization to produce
    # real, independently checked controls. No authority is inserted by tests.
    _,_,fact,_,control=resolve(reports['mixed'])
    assert fact['version']==3 and control.shield_total_authority=='modifier_extra_data'
    report=reports[name];healthy(report)
    assert report['scope'].startswith('Adversarial owned')
    hit,_,fact,hp,decision=resolve(report)
    expected_hp=0 if FAULTS[name][0]=='pure'else 30
    assert hp==expected_hp
    assert not fact or 'shield_total'not in fact
    assert decision is None or decision.shield_total_authority is None
    # Lower-bound layers may survive. They cannot be upgraded by final bits,
    # event54 copies, incidental getters or a valid independent HP receipt.
    observer,capture,records=ordinary(report);before=deepcopy(records)
    lane=capture.sample()['rows'][CID]['settled_damage']
    assert lane['known_hp_damage']==expected_hp
    if name not in ('fresh_source_changed','fresh_target_changed'):
        assert lane['observed_damage']==lane['observed_skill_damage']==40
    else:
        # These faults directly break the identity used by shield_incoming.
        # They prove HP/total separation, not a fresh independent nominal40
        # certificate. The receipt records that narrower assertion explicitly.
        assert lane['observed_damage']==lane['observed_skill_damage']
    assert lane['observed_hits']==1 and observer.acknowledged==report['mark']['sequence']
    assert records==before
