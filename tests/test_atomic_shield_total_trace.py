"""Disk-grounded diagnostic input schedules; no repaired money authority."""
from copy import deepcopy
import json
import os
import subprocess

import pytest

from desktop_bridge import _shadow_diagnostics
from test_atomic_shield_total_integration import ROOT, ROOT_CID, ordinary, resolve, assert_lane, history_roundtrip

CONFIGS={
    'pure':('pure',{}),'zero':('zero',{}),'disabled':('pure',{'disableTrace':True}),
    'missing_parent':('pure',{'missingNativeParent':True}),
    'missing_observer':('pure',{'missingObserver':True}),
    'missing_observer_fields':('pure',{'missingObserverFields':True}),
    'edge_capacity':('edge_capacity',{}),'fresh_uid':('pure',{'freshSourceUid':99}),
    'source3':('pure',{'sourceType':3}),
}
for key in ('trace.node','trace.modifier','trace.source_uid','trace.hotfix.Modifier'):
    CONFIGS['missing:'+key]=('pure',{'missingField':key})
for byte in (0,2,128,255):CONFIGS[f'al:{byte}']=('pure',{'returnAl':byte})
for key,text in [('empty',''),('dynamic','dynamic'),('limit','x'*200),('over','x'*201)]:
    CONFIGS['predicate:'+key]=('pure',{'predicateKey':text})
for fault in ('class','negative_length','oversized_length','missing_var'):
    CONFIGS['predicate_fault:'+fault]=('pure',{'predicateKey':'dynamic','predicateFault':fault})
for fault in ('duplicate','string'):
    CONFIGS['bb:'+fault]=('pure',{'predicateKey':'dynamic','predicateBBFault':fault})


@pytest.fixture(scope='module')
def reports():
    script="""
const{run,setup,runSession}=require('./tests/event_probe_shield_total_trace_fixture'),vm=require('node:vm'),result={},config=JSON.parse(process.argv[1]);
for(const owned of[false,true])for(const[key,[mode,options]]of Object.entries(config))result[owned+':'+key]=run(mode,{owned,...options});
result.observer_install={};
for(const value of ['missing','missing_field',0,2,'throws',1]){
 const h=setup({observerCapabilityCase:value}),{f}=h;
 const state=vm.runInContext('({ready:atomicShieldTotalReady,observer:atomicShieldTraceObserverReady,reason:cfg.atomicShieldTotalReason,plan:atomicShieldTotalMethods,prepared:tracePreparedHooks})',f.context);
 let actualObserver=null;try{actualObserver=f.hookAt(f.ptr(0x1000+0x73b470)).arkdpsName;}catch{}
 result.observer_install[String(value)]={ready:state.ready,observer_ready:state.observer,reason:state.reason,
  actual_observer:actualObserver,prepared:state.prepared,interceptor_operations:f.hookTrace.slice(),
  actual_authority:state.plan.hooks.concat(state.plan.dispatchDescriptor).map(row=>({address:String(row.address),name:f.hookAt(row.address).arkdpsName})),
  report:run('pure',{owned:true,sharedHandle:h})};
}
result.legacy_counterfactual_node_substitution=require('./tests/event_probe_shield_total_action_array_fixture').run('mixed',
 {owned:true,arrayKind:'switch_effect',arrayFault:'node_substitution'});
const steps=[['zero',{}],['zero',{zeroEmptyAction:true}],...Array.from({length:40},()=>['zero',{}]),
 ...Array.from({length:10},(_,i)=>['zero',{preFailureArrayCount:i+1}]),
 ...Array.from({length:24},(_,i)=>['pure',{outerSuffixCount:i}])];
result.quota=runSession(steps,{owned:true});
result.availability_after_truncation=runSession([['edge_capacity',{}],['pure',{}]],{owned:true});
result.availability_after_missing_parent=runSession([['pure',{missingNativeParent:true}],['pure',{}]],{owned:true});
process.stdout.write(JSON.stringify(result));
"""
    result=subprocess.run(['node','-e',script,json.dumps(CONFIGS)],cwd=ROOT,check=True,capture_output=True,encoding='utf-8',timeout=120)
    return json.loads(result.stdout)


def checked(reports,key,owned=True):
    report=reports[f'{str(owned).lower()}:{key}']
    assert report['mark']['error']is None and report['mark']['active']==0
    if owned:
        replay=report['replay'];assert all(replay['complete'])and replay['late_live_reads']==0
        assert replay['owned_read_failures']==replay['projection_failures']==[]
    return report


def note(report):
    result,=report['batch']['hp_context']
    return result


def edge(trace,role,side='entry',index=0):
    return [row for row in trace['edges']if row['role']==role and row['edge']==side][index]


def business(report,hp=0,shield=40):
    before=deepcopy(report['events']);_,_,fact,canonical,decision=resolve(report)
    assert canonical==hp and decision.nominal==40 and decision.shield==shield
    if shield:
        assert decision.shield_total_authority is None and 'shield_total'not in fact
    observer,capture,records=ordinary(report)
    assert_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'],nominal=40,hp=hp,shield=shield,overkill=0)
    assert observer.acknowledged==report['mark']['sequence']and report['events']==before
    return fact


@pytest.mark.parametrize('capability',['missing','missing_field','0','2','throws','1'])
def test_real_async_installer_requires_exact_observer_capability_without_affecting_authority(reports,capability):
    # Only prepareCaptureHook is a mechanical stub during this first actual
    # installer call. Metadata resolution, availability, readiness and each
    # Interceptor registration remain production code, with no ready override.
    cases=reports['observer_install'];case=cases[capability];capable=cases['1']
    observer='Total.block_damage_observer.73b470';expected=capability=='1'
    assert case['ready']is True and case['reason']is None
    assert case['observer_ready']is expected
    assert case['actual_observer']==(observer if expected else None)
    assert case['actual_authority']==capable['actual_authority']
    assert all(row['operation']=='attach'for row in case['interceptor_operations'])
    assert len(case['interceptor_operations'])==len(capable['interceptor_operations'])-(not expected)
    prepared=[row['name']for row in case['prepared']]
    assert (observer in prepared)is expected
    assert [name for name in prepared if name!=observer]==[row['name']for row in capable['prepared']if row['name']!=observer]
    report=case['report'];assert report['mark']['error']is None
    assert all(report['replay']['complete'])and report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]
    assert report['observer_installed']is expected
    business(report)


@pytest.mark.parametrize('owned',[False,True])
def test_sparse_legacy_schedule_preserves_diagnostics_without_inventing_native_support(reports,owned):
    report=checked(reports,'pure',owned);shadow=note(report);trace=shadow['shield_total_trace']
    assert trace['domain']=='instrumented_edges_only'and trace['version']==1
    assert trace['status']==('complete'if owned else'unavailable')and trace['observer_ready']is True
    # This deliberately sparse legacy driver has no Context/Core/support
    # schedule. The first refusal must be readiness, before the old Assign
    # expectation. Complete trace retention does not provide those missing facts.
    assert shadow['shield_total_capture']['reason']=='readiness_unavailable'and shadow['shield_total_capture']['stage']=='block'
    assert trace['selection']['reason']=='readiness_unavailable'and trace['selection']['stage']=='block'
    assert trace['selection']['positive_block']is True and trace['selected']is True
    business(report)


def test_assign_pre_copy_post_local_event54_and_copyback_are_separate_observations(reports):
    report=checked(reports,'pure');trace=note(report)['shield_total_trace'];raw40=str(40<<32)
    assign=edge(trace,'assign');leave=edge(trace,'assign','leave');observer=edge(trace,'block_damage_observer')
    outer=edge(trace,'action_util');nested=edge(trace,'action_util',index=1)
    assert assign['observed']['extra_bits']==leave['observed']['extra_bits']=='0'
    assert assign['observed']['resource_bits']==str(50<<32)and assign['observed']['absorbed_bits']==raw40
    assert assign['observed']['dynamic_value']==50 and leave['observed']['dynamic_value']==10
    assert assign['observed']['fixed_value']is None and leave['observed']['fixed_value']is None
    assert observer['observed']['extra_bits']==nested['observed']['extra_bits']==raw40
    assert outer['observed']['extra_bits']=='0'and edge(trace,'block','leave')['observed']['extra_bits']==raw40
    assert edge(trace,'apply','leave')['observed']['extra_bits']==raw40
    holders={edge(trace,'apply')['observed']['modifier'],outer['observed']['modifier'],assign['observed']['modifier'],observer['observed']['modifier']}
    assert len(holders)==4 and nested['observed']['modifier']not in holders
    assert assign['order']<observer['order']<nested['order']<edge(trace,'block','leave')['order']
    block=edge(trace,'block');getters=[row for row in trace['edges']if row['role']=='getter'and row['edge']=='entry']
    assert len(getters)==2 and all(row['parent']==block['invocation']for row in getters)
    assert all(row['order']>edge(trace,'block_damage_observer','leave')['order']for row in getters)
    assert observer['parent']==block['invocation']and assign['parent']==block['invocation']
    assert nested['parent']==observer['invocation']
    internal=[row for row in trace['edges']if row['role']=='cancel'and row['edge']=='entry'and row['observed']['modifier']==observer['observed']['modifier']]
    assert len(internal)==1 and internal[0]['observed']['cancel']==0 and internal[0]['observed']['delta_type']==1
    internal_return=[row for row in trace['edges']if row['invocation']==internal[0]['invocation']and row['edge']=='leave'][0]
    assert internal_return['observed']['return_al']==0
    assert observer['observed']['cancel']==3 and observer['observed']['delta_type']==0


def test_trace_owns_cached_and_fresh_uid_fields_and_all_twenty_seven_nil_slots(reports):
    trace=note(checked(reports,'pure'))['shield_total_trace'];block=edge(trace,'block')['observed']
    assert block['cached_source_uid']==block['source_uid']==10
    assert block['cached_target_uid']==block['target_uid']==501
    assert len(block['hotfixes'])==27 and set(block['hotfixes'].values())=={False}
    drift=note(checked(reports,'fresh_uid'))['shield_total_trace'];actual=edge(drift,'block_damage_observer')['observed']
    assert actual['cached_source_uid']==10 and actual['source_uid']==99
    assert actual['cached_target_uid']==actual['target_uid']==501
    business(checked(reports,'fresh_uid'))


def test_block_argument_two_is_selected_by_actual_owned_mask_and_observed_without_a_sentinel(reports):
    report=checked(reports,'source3');trace=note(report)['shield_total_trace']
    assert report['replay']['native_arg_masks']['BlockDamage.Execute']==15
    actual=[row['observed']['source_type']for row in trace['edges']if row['role']in('block','action_util','action_dispatch')]
    assert actual and set(actual)=={3}
    business(report)


@pytest.mark.parametrize('byte',[0,2,128,255])
def test_trace_preserves_return_low_byte_even_when_it_is_not_a_boolean(reports,byte):
    report=checked(reports,f'al:{byte}');trace=note(report)['shield_total_trace']
    assert edge(trace,'block','leave')['observed']['return_al']==byte
    business(report)


@pytest.mark.parametrize('key',['missing_parent','missing_observer','missing_observer_fields','missing:trace.node','missing:trace.modifier',
                              'missing:trace.source_uid','missing:trace.hotfix.Modifier'])
def test_missing_optional_trace_evidence_stays_explicit_without_touching_canonical_axes(reports,key):
    report=checked(reports,key);trace=note(report)['shield_total_trace']
    assert trace['status']=='unavailable'and trace['domain']=='instrumented_edges_only'
    if key=='missing_parent':assert all(row['parent']is None for row in trace['edges'])
    if key=='missing_observer':
        assert trace['observer_ready']is False and report['mark']['atomic_shield_total_ready']is True
        assert not any(row['role']=='block_damage_observer'for row in trace['edges'])
    if key=='missing_observer_fields':
        assert trace['observer_ready']is True
        assert all(row['capture']=='unavailable'for row in trace['edges']if row['role']=='block_damage_observer')
    business(report)


@pytest.mark.parametrize('key,text',[('empty',''),('dynamic','dynamic'),('limit','x'*200)])
def test_predicate_utf16_is_actually_owned_with_empty_and_two_hundred_unit_boundaries(reports,key,text):
    report=checked(reports,'predicate:'+key);trace=note(report)['shield_total_trace']
    assert trace['status']=='complete'
    predicates=[row for row in trace['edges']if row['role']=='action_dispatch'and'predicate_key'in row['observed']]
    assert len(predicates)==2 and all(row['observed']['predicate_key']==text for row in predicates)
    assert all(row['observed']['predicate_value']==(10 if key=='dynamic'else None)for row in predicates)
    assert report['replay'].get('trace_projection_failures',[])==[]
    business(report)


@pytest.mark.parametrize('key',['predicate:over','predicate_fault:class','predicate_fault:negative_length',
                              'predicate_fault:oversized_length','predicate_fault:missing_var'])
def test_bad_optional_string_geometry_is_diagnostic_unavailable_with_no_late_reads(reports,key):
    report=checked(reports,key);trace=note(report)['shield_total_trace']
    assert trace['status']=='unavailable'
    failures=report['replay']['trace_projection_failures'];assert len(failures)==2
    assert all(row['name']=='trace.predicate'for row in failures)
    assert not any(row['observed'].get('predicate_key')for row in trace['edges']if row['role']=='action_dispatch')
    business(report)


@pytest.mark.parametrize('fault',['duplicate','string'])
def test_duplicate_or_string_blackboard_slot_is_not_reconstructed_as_numeric_zero(reports,fault):
    report=checked(reports,'bb:'+fault);trace=note(report)['shield_total_trace']
    assert trace['status']=='unavailable'
    predicates=[row for row in trace['edges']if row['role']=='action_dispatch'and'predicate_key'in row['observed']]
    assert len(predicates)==2 and all(row['observed']['predicate_value']is None for row in predicates)
    assert all(row['observed']['dynamic_value']is None for row in predicates)
    business(report)


def test_legacy_counterfactual_missing_authority_copy_is_isolated_from_basic_statistics(reports):
    # The legacy mixed fixture is intentionally retained as a consumer/guard
    # counterfactual; it is NOT counted as a reachable native numeric branch
    # or an effective node-substitution guard mutation. It lacks the current
    # opening authority-copy contract and must refuse at that earlier boundary.
    report=reports['legacy_counterfactual_node_substitution'];replay=report['replay']
    assert replay['projection_failures']==replay['owned_read_failures']==[]and replay['late_live_reads']==0
    assert len(replay['trace_projection_failures'])==2
    shadow=note(report);assert shadow['shield_total_trace']['status']=='unavailable'
    assert shadow['shield_total_capture']['reason']=='capture_unavailable'
    assert shadow['shield_total_capture']['stage']=='apply'
    # The incomplete combined group cannot identify one specific static
    # slot. Preserve the actual failed capture point instead of guessing it.
    assert shadow['shield_total_capture']['gate'] is None
    witness=shadow['shield_total_trace']['failure_witness']
    assert witness['check']=='capture_missing'and witness['status']=='unavailable'
    assert witness['role']=='apply'and witness['point']=='entry'
    assert witness['facts']==dict(requested_role='total.gates.Entity',status='unreadable',
                                checkpoint=0,group_count=1,group_status=None)
    business(report,hp=30,shield=10)


def test_byte_and_edge_capacity_are_explicit_and_never_serialize_native_pointers(reports):
    report=checked(reports,'edge_capacity');trace=note(report)['shield_total_trace']
    assert trace['status']=='truncated'and trace['selected']is True
    assert len(trace['edges'])<=512 and trace['bytes']<=256*1024
    assert len(json.dumps(trace,ensure_ascii=False,separators=(',',':')).encode('utf-8'))<=256*1024
    assert trace['retention']=='head_failure_tail'
    assert trace['omitted_edges']==trace['edges'][-1]['order']-len(trace['edges'])>0
    assert trace['aliases']<=4096 and all(1<=row['invocation']<=2048 for row in trace['edges'])
    assert '0x'not in json.dumps(trace)
    business(report)


def test_root_quotas_reserve_positive_observations_after_many_zero_and_failed_roots(reports):
    report=reports['quota'];replay=report['replay']
    assert report['mark']['error']is None and all(replay['complete'])and replay['late_live_reads']==0
    assert replay['owned_read_failures']==replay['projection_failures']==[]
    traces=[row['shield_total_trace']for row in report['batch']['hp_context']if'shield_total_trace'in row]
    selected=[trace for trace in traces if trace['selected']]
    marker=[trace for trace in traces if not trace['selected']]
    assert len(selected)==32 and len(marker)==1 and marker[0]['edges']==[]and marker[0]['status']=='truncated'
    assert sum(row['selection']['positive_block']for row in selected)==22
    assert sum(not row['selection']['positive_block']and row['selection']['reason']is not None for row in selected)==8
    assert sum(row['selection']['reason']is None for row in selected)==2
    assert marker[0]['root_dropped']>=1
    assert all(row['domain']=='instrumented_edges_only'and len(row['edges'])<=256 and row['bytes']<=65536 for row in traces)


@pytest.mark.parametrize('case,initial',[('availability_after_truncation','truncated'),
                                       ('availability_after_missing_parent','unavailable')])
def test_incomplete_observation_cannot_deduplicate_a_later_complete_same_failure_pattern(reports,case,initial):
    report=reports[case];assert report['mark']['error']is None
    assert all(report['replay']['complete'])and report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]
    traces=[row['shield_total_trace']for row in report['batch']['hp_context']if'shield_total_trace'in row]
    assert len(traces)==2 and all(trace['selected']for trace in traces)
    assert [trace['status']for trace in traces]==[initial,'complete']
    assert traces[0]['selection']==traces[1]['selection']


@pytest.mark.parametrize('key',['predicate:dynamic','predicate:limit','missing_parent','missing_observer','edge_capacity','quota'])
def test_actual_producer_trace_crosses_projection_without_losing_observed_fields_or_shadow(reports,key):
    report=reports[key]if key=='quota'else checked(reports,key)
    batch=report['batch'];before=deepcopy(batch);events=deepcopy(report['events'])
    expected=[row['shield_total_trace']for row in batch['hp_context']if'shield_total_trace'in row]
    projected=_shadow_diagnostics(batch,limit=100)
    actual=[row['shield_total_trace']for row in projected if'shield_total_trace'in row]
    assert actual==expected and expected
    baseline=deepcopy(batch)
    for row in baseline['hp_context']:row.pop('shield_total_trace',None)
    detached=deepcopy(projected)
    for row in detached:row.pop('shield_total_trace',None)
    assert detached==_shadow_diagnostics(baseline,limit=100)
    assert batch==before and report['events']==events


def test_disabling_diagnostics_in_memory_does_not_change_one_raw_money_or_mark_field(reports):
    actual,control=checked(reports,'pure'),checked(reports,'disabled')
    assert actual['events']==control['events']and actual['mark']==control['mark']
    clean=deepcopy(actual['batch'])
    for row in clean['hp_context']:row.pop('shield_total_trace',None)
    assert clean==control['batch']
    assert 'shield_total_trace'not in note(control)


@pytest.mark.parametrize('key',['pure','missing_parent','missing_observer'])
def test_only_diagnostics_change_while_skill_ack_saved_history_and_raw_replay_stay_exact(reports,tmp_path,key):
    saved=history_roundtrip(checked(reports,key),tmp_path)
    assert_lane(saved['rows'][ROOT_CID]['settled_damage'],nominal=40,hp=0,shield=40,overkill=0)


@pytest.mark.parametrize('owned',[False,True])
def test_default_capability_five_producer_report_is_exact_to_frozen_candidate(tmp_path,owned):
    head='6d8b5bd640ad6709ff7e7c64562d588e99c35715'
    for name in ('event_probe_runtime.js','event_probe_native_pc.js','event_probe_autochess.js','event_probe_store.js','event_probe_android2791.js'):
        (tmp_path/name).write_bytes(subprocess.check_output(['git','show',head+':'+name],cwd=ROOT))
    # dev.29 ran on a host accepting bigint pointers. The current strict
    # Frida host must still reject its old probe. Replay the original host
    # from the same frozen commit with the identical modern input schedule.
    for name in ('event_probe_shield_total_trace_fixture.js','event_probe_shield_total_fixture.js',
                 'native_pc_owned_field_fixture.js','native_pc_autochess_context_fixture.js',
                 'fixtures/atomic/shield-total-trace-native-metadata.json'):
        dst=tmp_path/'tests'/name
        dst.parent.mkdir(parents=True,exist_ok=True)
        dst.write_bytes((ROOT/'tests'/name).read_bytes())
    host='tests/native_pc_frida_probe_fixture.js'
    (tmp_path/host).write_bytes(subprocess.check_output(['git','show',head+':'+host],cwd=ROOT))
    script="const r=require(process.argv[1]).run('pure',{owned:"+str(owned).lower()+",newFlag:false});process.stdout.write(JSON.stringify({mark:r.mark,batch:r.batch,replay:r.replay}));"
    def run(host_root,probe_root):
        fixture=host_root/'tests/event_probe_shield_total_trace_fixture.js'
        env=os.environ.copy()
        if probe_root==ROOT:
            env.pop('ARKDPS_PROBE_FIXTURE_ROOT',None)  # research fixture loads the archived writer
        else:
            env['ARKDPS_PROBE_FIXTURE_ROOT']=str(probe_root)
        return json.loads(subprocess.run(['node','-e',script,str(fixture)],cwd=ROOT,env=env,check=True,
                                         capture_output=True,encoding='utf-8',timeout=30).stdout)
    rejected=run(ROOT,tmp_path)
    assert rejected['mark']['retry'] is True and rejected['batch']['events']==[]
    assert rejected['mark']['autochess_binding_diagnostic']==dict(
        status='unavailable',step='root_identity',reason='Error: expected a pointer')
    current=run(ROOT,ROOT)
    baseline=run(tmp_path,tmp_path)
    assert baseline['mark']['error'] is None and not baseline['batch']['retry']
    assert [e['kind'] for e in baseline['batch']['events']]==[
        'skill_start','damage_settlement','atomic_hp_commit','skill_end']
    assert current==baseline and current['mark']['atomic_hp_settlement_version']==5
    assert all('shield_total_trace'not in row for row in current['batch']['hp_context'])
