"""Finite first-refusal facts must survive the actual close, not a generic label."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import pytest
from capture_cli import json_value
from collection_session import CollectionSession
from desktop_audit import DesktopCaptureJournal
from desktop_bridge import _project_shield_total_trace
from native_pc.native_hook_source import retained_atomic_diagnostic_tail
from test_atomic_diagnostic_tail import probe
from test_shield_native_chain import CID,ordinary,resolve

ROOT=Path(__file__).resolve().parents[1]
CASES={'array_header':'action_array','helper_result':'finish_state','reentry_count':'reentry_state',
       'duplicate_key':'blackboard_state','resource_argument':'blackboard_state'}


@pytest.fixture(scope='module')
def reports():
    driver="const f=require('./tests/shield_native_failure_facts_fixture');process.stdout.write(JSON.stringify(Object.fromEntries(['control',...Object.keys(JSON.parse(process.argv[1]))].map(n=>[n,f.report(n)]))));"
    result=subprocess.run(['node','-e',driver,json.dumps(CASES)],cwd=ROOT,capture_output=True,
                          text=True,encoding='utf-8',timeout=30)
    assert result.returncode==0,result.stderr[-6000:]
    return json.loads(result.stdout)


@pytest.mark.parametrize('name',CASES)
def test_known_finite_refusal_keeps_original_facts_without_late_reads_or_cash(reports,name):
    *_,control=resolve(reports['control'])
    assert control.shield==10 and control.shield_total_authority=='modifier_extra_data'
    report=reports[name];_,_,fact,hp,decision=resolve(report)
    assert hp==30 and 'shield_total'not in fact and decision.shield_total_authority is None
    replay=report['replay'];assert all(replay['complete'])and replay['late_live_reads']==0
    assert replay['owned_read_failures']==replay['projection_failures']==[]
    trace,=[item['shield_total_trace']for item in report['batch']['hp_context']if'shield_total_trace'in item]
    assert _project_shield_total_trace(trace)==trace
    witness=trace['failure_witness'];assert witness['check']==CASES[name]and witness['status']=='available'
    facts=witness['facts'];assert facts['requested_role']!='authority.action_util'
    if name=='array_header':
        assert facts['entry_sync_alias']==0 and facts['return_sync_alias']>0
        assert facts['entry_count']==facts['return_count']==0
    elif name=='helper_result':assert facts['return_result']==2
    elif name=='reentry_count':assert facts['entry_count']==-1
    elif name=='duplicate_key':assert facts['entry_keys']==['dynamic']and(facts['expected_key'],facts['actual_key'])==(0,1)
    else:assert facts['expected_bits']==str(10<<32)and facts['actual_bits']==str(11<<32)
    observer,capture,_=ordinary(report);lane=capture.sample()['rows'][CID]['settled_damage']
    assert lane['known_hp_damage']==30 and lane['hp_evidence']['canonical_hits']==1
    if name in ('duplicate_key','resource_argument'):
        # These faults also break the independent resource/layer proof. HP30
        # survives; neither a total nor a replacement nominal40 is invented.
        assert decision.nominal is decision.shield is None and lane['known_shield_damage']==0
        assert lane['observed_damage']==lane['observed_skill_damage']==30
    else:
        assert lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']


@pytest.mark.parametrize('name',CASES)
def test_first_scalar_facts_reach_real_quiet_stop_session_and_journal(reports,name,tmp_path):
    report=reports[name];evidence=report['stopEvidence'];assert evidence['before']==evidence['after']
    tail=deepcopy(evidence['reply']['atomic_diagnostic_tail']);assert retained_atomic_diagnostic_tail(tail)==tail
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail))
    operations=[];request=owner._pipe.request
    def observe(operation,**kwargs):operations.append(operation);return request(operation,**kwargs)
    owner._pipe.request=observe
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=lambda message:pytest.fail(message),debug_mode=True)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:True)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:events.append('collector_closed')),audit=journal.write)
        session.observer=owner;session.close();assert session.closed and not session.cleanup_errors
    assert operations==['stop']and events==['reset','release','collector_closed']
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    saved,=[row['data']['tail']for row in rows if row['kind']=='atomic_diagnostic_tail']
    assert saved==tail
    trace,=[item['context']['shield_total_trace']for item in saved['contexts']if item['context'].get('shield_total_trace')]
    assert _project_shield_total_trace(trace)==trace and trace['failure_witness']['check']==CASES[name]


def test_readiness_distinguishes_outer_plan_chain_and_independent_source_without_battle():
    driver="""
const {setup}=require('./tests/event_probe_shield_total_fixture'),vm=require('node:vm');
const selected=mark=>Object.fromEntries(Object.entries(mark).filter(([k])=>['atomic_shield_total_ready','atomic_shield_chain_ready','atomic_shield_chain_reason','atomic_source_reference_ready'].includes(k)));
const on=setup(),off=setup({newFlag:false});
const sanitized=vm.runInContext("atomicShieldReadinessReason(new Error('support denied 0x1234 123456789012345 '+ 'x'.repeat(250)))",on.f.context);
process.stdout.write(JSON.stringify({on:selected(on.f.mark()),off:selected(off.f.mark()),sanitized}));
"""
    run=subprocess.run(['node','-e',driver],cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=20)
    assert run.returncode==0,run.stderr[-6000:]
    row=json.loads(run.stdout)
    assert row['on']['atomic_shield_total_ready']is True
    assert row['on']['atomic_shield_chain_ready']is False
    assert row['on']['atomic_source_reference_ready']is True
    assert 0<len(row['on']['atomic_shield_chain_reason'])<=200
    assert row['off']=={}and len(row['sanitized'])==200
    assert'0x1234'not in row['sanitized']and'123456789012345'not in row['sanitized']


@pytest.mark.parametrize('name,count',[('same_vm_headers',2),('same_vm_same_header',1)])
def test_header_pattern_uses_the_changed_logical_lane_instead_of_pointer_values(name,count):
    run=subprocess.run(['node','tests/shield_native_failure_facts_fixture.js',name],cwd=ROOT,
                       capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert run.returncode==0,run.stderr[-6000:]
    report=json.loads(run.stdout);assert report['mark']['sequence']==4 and len(report['events'])==4
    assert report['headerPatternInput']['firstSequence']==2
    assert report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]
    evidence=report['stopEvidence'];assert evidence['before']==evidence['after']
    tail=evidence['reply']['atomic_diagnostic_tail'];assert retained_atomic_diagnostic_tail(tail)==tail
    traces=[item['context']['shield_total_trace']for item in tail['contexts']if item['context'].get('shield_total_trace')]
    assert len(traces)==count and all(_project_shield_total_trace(trace)==trace for trace in traces)
    facts=[trace['failure_witness']['facts']for trace in traces]
    assert facts[0]['entry_sync_alias']==0 and facts[0]['return_sync_alias']>0
    if count==2:
        assert facts[1]['entry_bounds_alias']==0 and facts[1]['return_bounds_alias']>0
        assert facts[1]['entry_sync_alias']==facts[1]['return_sync_alias']==0
