"""Actual detached failure bytes survive the real close/writer, without cash changes."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import pytest
from capture_cli import json_value
from collection_session import CollectionSession
from desktop_audit import DesktopCaptureJournal
from desktop_bridge import _project_shield_total_trace
from native_pc.native_hook_source import retained_atomic_diagnostic_tail
from test_atomic_diagnostic_tail import probe

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def raw_failures():
    node=shutil.which('node')
    if node is None:pytest.skip('Node is required for actual owned producer failures')
    result=subprocess.run([node,'tests/shield_failure_witness_journal_fixture.js'],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8',timeout=45)
    assert result.returncode==0,result.stderr[-6000:]
    reports=json.loads(result.stdout)
    for report in reports.values():
        assert report['events']==report['control_events']and len(report['events'])==4
        assert report['business_exact']and report['writes']==1
        assert report['replay']['late_live_reads']==0
        assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]
        assert report['before']==report['after']and report['futureBefore']==report['futureAfter']
    return reports


def raw_witness(tail):
    assert retained_atomic_diagnostic_tail(tail)==tail
    notes=[row for row in tail['contexts']if row['context'].get('shield_total_trace',{}).get('failure_witness')]
    assert len(notes)==1
    trace=notes[0]['context']['shield_total_trace']
    assert _project_shield_total_trace(trace)==trace
    return trace['failure_witness']


@pytest.mark.parametrize('name,changed',[('origin_atk',0x84),('origin_value',0x8c)])
def test_actual_distinct_failures_keep_complete_deaddressed_copies(raw_failures,name,changed):
    report=raw_failures[name];witness=raw_witness(report['tail']);comparison=witness['comparison']
    assert witness['check']=='root_closing'and witness['role']=='apply'and witness['point']=='leave'
    assert witness['status']=='available'and comparison['layout']=='modifier'
    expected=bytes.fromhex(comparison['expected']['hex']);actual=bytes.fromhex(comparison['actual']['hex'])
    assert len(expected)==len(actual)==0x98
    assert [i for i,(left,right)in enumerate(zip(expected,actual))if left!=right]==[changed]
    assert comparison['expected']['aliases']==comparison['actual']['aliases']
    for offset in [0,0x10,0x20,0x58]:assert expected[offset:offset+8]==actual[offset:offset+8]==b'\0'*8
    assert int.from_bytes(actual[report['offset']:report['offset']+8],'little')==123<<32
    future=report['future'];assert future['sequence']==future['read_through']==future['acknowledged']==0
    assert future['contexts'][0]['eventSequence']==1
    assert raw_witness(future)==witness


@pytest.mark.parametrize('debug',[True,False])
@pytest.mark.parametrize('tail_key',['tail','future'])
@pytest.mark.parametrize('name',['origin_atk','origin_value'])
def test_actual_stop_session_journal_keeps_raw_witness_with_no_business_request(
        raw_failures,tmp_path,name,tail_key,debug):
    tail=deepcopy(raw_failures[name][tail_key]);expected=deepcopy(raw_witness(tail))
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail))
    operations=[];request=owner._pipe.request
    def observe(operation,**kwargs):
        operations.append(operation);return request(operation,**kwargs)
    owner._pipe.request=observe;notices=[]
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=notices.append,debug_mode=debug)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:debug)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:events.append('collector_closed')),
                                  audit=journal.write)
        session.observer=owner;session.close()
        assert session.closed and not session.cleanup_errors and owner.hook_disable_confirmed
    assert operations==['stop']and events==['reset','release','collector_closed']and notices==[]
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    logs=[row for row in rows if row['kind']=='atomic_diagnostic_tail']
    assert len(logs)==int(debug)
    if debug:
        assert logs[0]['data']['tail']==tail
        assert raw_witness(logs[0]['data']['tail'])==expected
    assert not any(row['kind']in('drain','published','coverage_closed','lifecycle_observation')for row in rows)


def test_first_refusal_bytes_remain_distinct_after_persistence_preflight(raw_failures):
    assert raw_witness(raw_failures['origin_atk']['tail'])!=raw_witness(raw_failures['origin_value']['tail'])


@pytest.fixture(scope='module')
def same_vm_failures():
    node=shutil.which('node')
    if node is None:pytest.skip('Node is required for same-probe diagnostic admission')
    result=subprocess.run([node,'tests/shield_native_failure_witness_fixture.js','same_vm_two_causes'],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8',timeout=45)
    assert result.returncode==0,result.stderr[-6000:]
    report=json.loads(result.stdout);meta=report['sameVmWitness']
    assert meta['oneVm']and meta['oneStore']and meta['changed']==[True,True]
    assert meta['firstSequence']==2 and meta['secondSequence']==4
    assert meta['targetHpAfterFirst']==70 and meta['targetHpAfterSecond']==40
    assert len(report['events'])==4 and report['mark']['sequence']==4
    assert report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]
    assert report['stopEvidence']['before']==report['stopEvidence']['after']
    tail=report['stopEvidence']['reply']['atomic_diagnostic_tail']
    assert retained_atomic_diagnostic_tail(tail)==tail
    notes=[row for row in tail['contexts']if row['context'].get('shield_total_trace',{}).get('failure_witness')]
    assert len(notes)==2
    changed=[]
    for note in notes:
        trace=note['context']['shield_total_trace'];assert _project_shield_total_trace(trace)==trace
        witness=trace['failure_witness'];assert witness['check']=='sp_unchanged'
        assert witness['status']=='available'and witness['comparison']['layout']=='modifier'
        pair=witness['comparison'];expected=bytes.fromhex(pair['expected']['hex']);actual=bytes.fromhex(pair['actual']['hex'])
        changed.append([i for i,(left,right)in enumerate(zip(expected,actual))if left!=right])
    assert changed==[[0x80],[0x88]]
    return report


@pytest.mark.parametrize('debug',[True,False])
def test_same_probe_distinct_first_failure_patterns_both_survive_journal(same_vm_failures,tmp_path,debug):
    tail=same_vm_failures['stopEvidence']['reply']['atomic_diagnostic_tail']
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail))
    operations=[];request=owner._pipe.request
    def observe(operation,**kwargs):
        operations.append(operation);return request(operation,**kwargs)
    owner._pipe.request=observe
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=lambda message:pytest.fail(message),debug_mode=debug)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:debug)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:events.append('collector_closed')),audit=journal.write)
        session.observer=owner;session.close()
        assert session.closed and not session.cleanup_errors and owner.hook_disable_confirmed
    assert operations==['stop']and events==['reset','release','collector_closed']
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    logs=[row for row in rows if row['kind']=='atomic_diagnostic_tail']
    assert len(logs)==int(debug)
    if debug:
        assert logs[0]['data']['tail']==tail
        witnesses=[row['context']['shield_total_trace']['failure_witness']for row in logs[0]['data']['tail']['contexts']
                   if row['context'].get('shield_total_trace',{}).get('failure_witness')]
        assert len(witnesses)==2 and witnesses[0]!=witnesses[1]


def test_same_probe_same_logical_field_with_a_byte_carry_does_not_spend_another_pattern():
    result=subprocess.run(['node','tests/shield_failure_witness_journal_fixture.js','same_field'],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8',timeout=45)
    assert result.returncode==0,result.stderr[-6000:]
    report=json.loads(result.stdout)
    assert len(report['events'])==4 and report['mark']['sequence']==4
    assert report['sameVmWitness']['changed']==[True,True]
    assert report['sameVmWitness']['targetHpAfterFirst']==70 and report['sameVmWitness']['targetHpAfterSecond']==40
    assert report['replay']['late_live_reads']==0
    assert report['replay']['owned_read_failures']==report['replay']['projection_failures']==[]
    assert report['stopEvidence']['before']==report['stopEvidence']['after']
    tail=report['stopEvidence']['reply']['atomic_diagnostic_tail']
    assert retained_atomic_diagnostic_tail(tail)==tail
    notes=[row for row in tail['contexts']if row['context'].get('shield_total_trace',{}).get('failure_witness')]
    assert len(notes)==1  # originAtk+80=1 and+80=256 are one logical field.
    assert _project_shield_total_trace(notes[0]['context']['shield_total_trace'])is not None


def test_block_node_monitor_pointer_is_masked_but_its_alias_survives_actual_journal(tmp_path):
    result=subprocess.run(['node','tests/shield_failure_witness_journal_fixture.js','block_monitor'],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8',timeout=45)
    assert result.returncode==0,result.stderr[-6000:]
    report=json.loads(result.stdout);assert report['business_exact']and len(report['events'])==4
    assert report['stopEvidence']['before']==report['stopEvidence']['after']
    tail=report['stopEvidence']['reply']['atomic_diagnostic_tail'];witness=raw_witness(tail)
    assert witness['check']=='block_node_unchanged'and witness['comparison']['layout']=='block_node'
    comparison=witness['comparison'];expected=bytes.fromhex(comparison['expected']['hex']);actual=bytes.fromhex(comparison['actual']['hex'])
    assert len(expected)==len(actual)==0x38
    for offset in [0,8,0x20]:assert expected[offset:offset+8]==actual[offset:offset+8]==b'\0'*8
    assert [i for i,(left,right)in enumerate(zip(expected,actual))if left!=right]==[0x1c]
    assert len(comparison['expected']['aliases'])==len(comparison['actual']['aliases'])==3
    assert comparison['expected']['aliases'][1]==comparison['actual']['aliases'][1]>0
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail));operations=[];request=owner._pipe.request
    def observe(operation,**kwargs):
        operations.append(operation);return request(operation,**kwargs)
    owner._pipe.request=observe
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=lambda text:pytest.fail(text),debug_mode=True)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:True)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:None),audit=journal.write)
        session.observer=owner;session.close();assert session.closed and not session.cleanup_errors
    assert operations==['stop']and events==['reset','release']
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    saved,=[row['data']['tail']for row in rows if row['kind']=='atomic_diagnostic_tail']
    assert raw_witness(saved)==witness
