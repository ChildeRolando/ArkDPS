"""A failed diagnostic-store append cannot spend the only useful sample."""
import json
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def reports():
    node=shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for the production trace admission fixture')
    result=subprocess.run([node,str(ROOT/'tests/shield_trace_admission_fixture.js')],
                          cwd=ROOT,check=True,capture_output=True,text=True,timeout=30)
    return json.loads(result.stdout)


@pytest.mark.parametrize('kind',['count','bytes'])
def test_backpressure_keeps_pattern_eligible_until_its_trace_is_actually_owned(reports,kind):
    result=reports[kind]
    assert result['first_events_unchanged']is True and result['second_events']==4
    assert result['first_traces']==[]and result['after_first']['dropped']>0
    assert result['after_first']['quota']['positive']==result['after_first']['patterns']==0
    assert result['after_ack']['contexts']==0
    assert len(result['second_traces'])==1 and result['second_traces'][0]['selected']is True
    assert result['after_second']['quota']['positive']==result['after_second']['patterns']==1


def test_future_trace_is_owned_and_exported_at_stop_without_creating_a_business_event(reports):
    result=reports['future']
    assert result['after']['sequence']==result['before']['sequence']
    assert result['after']['quota']['positive']==result['before']['quota']['positive']+1
    assert result['after']['patterns']==result['before']['patterns']+1
    assert result['notes']==[{'eventSequence':result['before']['sequence']+1,'hasTrace':True}]
    assert result['ordinary_read_traces']==[]
    assert result['before_stop']==result['after_stop']and result['same_owned_reference']is True
    tail=result['stop']['atomic_diagnostic_tail']
    assert tail['domain']=='retained_context_snapshot'and tail['omitted']==0
    assert tail['sequence']==tail['acknowledged']==tail['read_through']==result['before']['sequence']
    assert len(tail['contexts'])==1 and tail['contexts'][0]['eventSequence']==tail['sequence']+1
    assert tail['contexts'][0]['context']['shield_total_trace']['selected']is True
    assert 'atomic_diagnostic_unadmitted'not in result['stop']


@pytest.mark.parametrize('kind',['count','bytes'])
def test_stop_exports_one_explicitly_unadmitted_owned_rescue_without_consuming_quota(reports,kind):
    result=reports['rescue_'+kind]
    assert result['first_events_unchanged']is True and result['first_traces']==[]
    assert result['before']==result['after']
    assert result['after']['quota']['positive']==result['after']['patterns']==0
    rescue=result['unadmitted']
    assert rescue['domain']=='unadmitted_trace'and rescue['admission']==('count_budget'if kind=='count'else'byte_budget')
    assert [rescue['sequence']]==result['commit_sequences']
    assert rescue['context']['kind']=='atomic_settlement_shadow'
    assert rescue['context']['shield_total_trace']['selected']is True
