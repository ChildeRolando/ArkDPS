"""Exact-point byte-array reads preserve real producer evidence and old DLLs."""
import json
from pathlib import Path
import subprocess
import shutil
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def reports():
    run=subprocess.run(['node','tests/shield_reentry_bulk_fixture.js'],cwd=ROOT,capture_output=True,
                       text=True,encoding='utf-8',timeout=45)
    assert run.returncode==0,run.stderr[-6000:]
    return json.loads(run.stdout)


def semantic(report):
    return {key:value for key,value in report.items()if key not in ('reentryReads','reentryBulkInput')}


@pytest.mark.parametrize('mode',['legacy','missing','boolean','text','nil','throws','old_js_new_layout'])
def test_capability_requires_numeric_one_and_all_old_new_combinations_keep_full_evidence(reports,mode):
    modern,other=reports['modern'],reports[mode]
    assert semantic(modern)==semantic(other)
    assert modern['reentryReads']['calls']==other['reentryReads']['calls']>0
    assert modern['reentryReads']['ownedReads']<other['reentryReads']['ownedReads']
    assert modern['reentryReads']['readSizes']['112']>0
    assert '112'not in other['reentryReads']['readSizes']
    assert other['mark']['atomic_shield_total_ready']is True
    assert other['mark']['atomic_shield_chain_ready']is True
    commit=next(event for event in other['events']if event['kind']=='atomic_hp_commit')
    component,=commit['proof']['atomic_hp_commit']['components']
    assert component['shield_total']['amount']==10
    assert component['shield_total']['return_bits']==str(10<<32)
    capture,=[row['shield_total_capture']for row in other['batch']['hp_context']if'shield_total_capture'in row]
    assert capture['status']=='verified'and capture['amount']==10
    replay=other['replay']
    assert all(replay['complete'])and replay['late_live_reads']==0
    assert replay['owned_read_failures']==replay['projection_failures']==[]


@pytest.mark.parametrize('fault',['negative_count','large_count','content','unreadable'])
def test_bad_array_length_content_or_owned_source_preserves_original_refusal(reports,fault):
    modern,legacy=reports['modern:'+fault],reports['legacy:'+fault]
    assert semantic(modern)==semantic(legacy)
    assert modern['reentryBulkInput']['changed']is True
    trace,=[row['shield_total_trace']for row in modern['batch']['hp_context']if'shield_total_trace'in row]
    witness=trace['failure_witness']
    if fault=='negative_count':
        assert witness['check']=='reentry_state'
        assert witness['facts']['entry_count']==-1
    elif fault=='large_count':
        # The capture tree rejects 129 before handing the body to the JS
        # helper; the preserved witness names that original boundary.
        assert witness['check']=='capture_missing'
        assert witness['facts']['requested_role']=='body'and witness['facts']['status']=='unreadable'
        failure,=modern['replay']['projection_failures']
        assert failure['name']=='support.reentry_depth'and'Projection array bound'in failure['error']
    elif fault=='content':
        assert witness['check']=='reentry_state'
        assert witness['facts']['requested_role']=='support.reentry_depth'
        assert witness['facts']['entry_depth']==0 and witness['facts']['return_depth']==1
    else:
        assert witness['check']=='capture_missing'
        assert witness['facts']['status']=='unreadable'
    replay=modern['replay']
    assert all(replay['complete'])and replay['late_live_reads']==0
    assert replay['owned_read_failures']==[]
    commit=next(e for e in modern['events']if e['kind']=='atomic_hp_commit')
    assert all('shield_total'not in c for c in commit['proof']['atomic_hp_commit']['components'])


def test_bad_length_then_bad_content_in_one_vm_retains_both_first_refusals(reports):
    modern,legacy=reports['sameVmModern'],reports['sameVmLegacy']
    assert semantic(modern['first'])==semantic(legacy['first'])
    assert semantic(modern['second'])==semantic(legacy['second'])
    second=modern['second']
    assert len(second['events'])==4
    assert second['replay']['late_live_reads']==0 and all(second['replay']['complete'])
    witnesses=[row['shield_total_trace']['failure_witness']for row in second['batch']['hp_context']if'shield_total_trace'in row]
    assert len(witnesses)==2
    assert witnesses[0]['facts']['entry_count']==-1
    assert witnesses[1]['facts']['requested_role']=='support.reentry_depth'


def test_real_quickjs_owned_reentry_reduces_calls_without_changing_any_byte(tmp_path):
    stage=ROOT/'runtime/atomic-ledger-dev30-offline/native-build-v2/cached-stage'
    if not shutil.which('g++')or not all((stage/f'object-{i}.o').is_file()for i in range(5)):
        pytest.skip('requires existing compiler and pinned cached QuickJS objects; no download')
    run=subprocess.run([sys.executable,str(ROOT/'tests/run_shield_reentry_quickjs.py'),'--output',str(tmp_path)],
                       cwd=ROOT,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90)
    assert run.returncode==0,run.stdout+run.stderr
    receipt=json.loads((tmp_path/'receipt.json').read_text(encoding='utf-8'))
    rows=receipt['reports']['new']['result'];assert len(rows)==6
    for row in rows:
        assert row['count']==3000 and row['warmup_per_mode']==500
        assert row['group_unchanged']is True and row['owned_status']==0
        assert row['scalar_calls']==(18000 if row['optimized']else 690000)
        assert row['bytes_calls']==(6000 if row['optimized']else 0)
