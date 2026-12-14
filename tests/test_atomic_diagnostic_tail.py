"""Stop-only debug evidence never upgrades future context into a served event."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import pytest

from event_observer import ObserverStatus
from collection_session import CollectionSession
from capture_cli import json_value
from desktop_audit import DesktopCaptureJournal
from native_pc.native_hook_source import NativeHookEventProbe, retained_atomic_diagnostic_tail, unadmitted_atomic_diagnostic

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def tail():
    node=shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for actual owned context retention')
    result=subprocess.run([node,str(ROOT/'tests/atomic_diagnostic_tail_fixture.js')],cwd=ROOT,
                          check=True,capture_output=True,text=True,timeout=15)
    report=json.loads(result.stdout)
    assert report['unchanged_money_watermarks']and report['released_only_after_actual_event_read_and_ack']
    return report['tail']


@pytest.fixture(scope='module')
def source_endpoint_report():
    """Use the actual producer row and stop selector, never an authored result."""
    node=shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for actual source endpoint retention')
    result=subprocess.run([node,str(ROOT/'tests/source_identity_diagnostic_tail_fixture.js')],cwd=ROOT,
                          check=True,capture_output=True,text=True,encoding='utf-8',timeout=20)
    report=json.loads(result.stdout)
    assert report['readonly_future_eof'] is True and report['events']==[]
    assert report['before']==report['after'] and report['source_before']==report['source_after']
    return report


@pytest.fixture(scope='module')
def source_check_report():
    node=shutil.which('node')
    if node is None:pytest.skip('Node is required for actual source-check diagnostics')
    result=subprocess.run([node,'tests/source_identity_check_fixture.js'],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert result.returncode==0,result.stderr[-6000:]
    return json.loads(result.stdout)


def test_future_context_is_a_detached_inspection_and_stays_future(tail):
    original=deepcopy(tail);actual=retained_atomic_diagnostic_tail(original)
    assert actual==tail and actual['sequence']==actual['acknowledged']==actual['read_through']==4
    assert actual['contexts'][0]['eventSequence']==5
    original['contexts'][0]['context']['shield_total_trace']['edges'].append({'fake':True})
    assert actual==tail


def test_actual_source_only_future_eof_is_retained_without_serving(source_endpoint_report):
    raw=deepcopy(source_endpoint_report['tail']);before=deepcopy(raw)
    actual=retained_atomic_diagnostic_tail(raw)
    assert actual==raw and actual['sequence']==actual['acknowledged']==actual['read_through']==0
    row,=actual['contexts'];assert row['eventSequence']==1
    point=row['context']
    assert point['source'] is None and type(point['target_uid']) is int and point['target_uid']==501
    assert (point['hp_before'],point['hp_current'],point['observed_hp_drop'])==(100,70,30)
    assert point['hp_identity_verified'] is True
    assert (point['entry_cached_uid'],point['entry_fresh_uid'])==(10,11)
    raw['contexts'][0]['context']['hp_current']=0
    assert actual==before  # Host owns a detached copy; it issues no business fact.


def test_actual_stop_selector_keeps_both_recognized_debug_rows(source_endpoint_report):
    raw=source_endpoint_report['producer_stop_tail']
    assert retained_atomic_diagnostic_tail(raw)==raw
    assert {row['context']['kind']for row in raw['contexts']}=={
        'source_identity_hp_endpoints','atomic_settlement_shadow'}


@pytest.mark.parametrize('admission',['count_budget','byte_budget','stopped'])
def test_source_endpoint_unadmitted_rescue_stays_a_debug_domain(source_endpoint_report,admission):
    point=source_endpoint_report['tail']['contexts'][0]['context']
    raw=dict(version=1,domain='unadmitted_trace',admission=admission,sequence=0,context=deepcopy(point))
    actual=unadmitted_atomic_diagnostic(raw)
    assert actual==raw
    raw['context']['hp_current']=0
    assert actual['context']==point


@pytest.mark.parametrize('key,value',[('version',True),('sequence',True),('acknowledged',5),
    ('read_through',5),('domain','canonical_commit'),('eligible',2),('bytes',3145729),('pointer','0xbad')])
def test_invalid_tail_never_becomes_debug_evidence(tail,key,value):
    invalid=deepcopy(tail);invalid[key]=value
    assert retained_atomic_diagnostic_tail(invalid)is None


def probe(reply,enabled=True,sink_error=False):
    events=[];owner=NativeHookEventProbe(SimpleNamespace())
    owner.hook_disable_confirmed=False
    owner.binding=SimpleNamespace(reset=lambda:events.append('reset'))
    owner._confirmed_owned_process_exit=lambda:False
    owner._started=True;owner.status=ObserverStatus.READY;owner.cleanup_errors={}
    owner._pipe=SimpleNamespace(request=lambda *a,**k:deepcopy(reply))
    owner._release=lambda:events.append('release')
    def sink(kind,value):
        events.append((kind,value))
        if sink_error:raise OSError('controlled debug writer failure')
    owner._timing_sink=sink;owner._timing_enabled=lambda:enabled
    return owner,events


def test_stop_logs_tail_only_after_native_quiet_and_before_release(tail):
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail))
    owner.stop()
    assert owner.hook_disable_confirmed is True and owner.status==ObserverStatus.STOPPED
    kind,value=events[1];assert kind=='atomic_diagnostic_tail'and value['tail']==tail
    assert value['native_quiet']is True and value['active']==0 and events[-1]=='release'


@pytest.mark.parametrize('enabled,sink_error',[(False,False),(True,True)])
def test_optional_debug_disabled_or_writer_failure_cannot_break_confirmed_stop(tail,enabled,sink_error):
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail),enabled,sink_error)
    owner.stop();assert owner.hook_disable_confirmed is True and events[-1]=='release'
    if not enabled:assert events==['reset','release']


def test_unconfirmed_stop_cannot_stamp_tail_as_native_quiet(tail):
    owner,events=probe(dict(native_quiet=False,active=0,atomic_diagnostic_tail=tail))
    with pytest.raises(RuntimeError):owner.stop()
    assert events==['reset','release']


def test_unadmitted_rescue_has_a_separate_non_authoritative_domain(tail):
    raw=dict(version=1,domain='unadmitted_trace',admission='count_budget',sequence=4,
             context=deepcopy(tail['contexts'][0]['context']))
    assert unadmitted_atomic_diagnostic(raw)==raw
    raw['admission']='canonical_commit';assert unadmitted_atomic_diagnostic(raw)is None


@pytest.mark.parametrize('detailed',[True,False])
def test_actual_session_close_flushes_stop_only_evidence_to_raw_journal(tail,tmp_path,detailed):
    """Use the real session and file writer, not a replacement close procedure."""
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail))
    notices=[]
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=notices.append,debug_mode=detailed) as journal:
        owner._timing_sink=journal.write;owner._timing_enabled=lambda:detailed
        collector=SimpleNamespace(close=lambda:events.append('collector_closed'))
        session=CollectionSession(None,None,collector=collector,audit=journal.write)
        session.observer=owner
        session.close()
        assert session.closed and session.cleanup_errors=={} and owner.hook_disable_confirmed
        assert events==['reset','release','collector_closed']
    assert notices==[]
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    diagnostics=[row for row in rows if row.get('kind')=='atomic_diagnostic_tail']
    assert len(diagnostics)==int(detailed),rows
    if detailed:
        assert diagnostics[0]['data']['tail']==tail
        assert diagnostics[0]['data']['tail']['contexts'][0]['eventSequence']==5
        assert diagnostics[0]['data']['tail']['sequence']==4
    assert any(row.get('kind')=='stopped'for row in rows)


@pytest.mark.parametrize('detailed',[True,False])
@pytest.mark.parametrize('tail_key',['tail','producer_stop_tail'])
def test_actual_session_journal_keeps_source_endpoints_without_business_requests(
        source_endpoint_report,tmp_path,detailed,tail_key):
    tail=source_endpoint_report[tail_key]
    point=source_endpoint_report['tail']['contexts'][0]['context']
    rescue=dict(version=1,domain='unadmitted_trace',admission='byte_budget',sequence=0,context=deepcopy(point))
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail,
                           atomic_diagnostic_unadmitted=rescue))
    operations=[];request=owner._pipe.request
    def observe_request(operation,**kwargs):
        operations.append(operation);return request(operation,**kwargs)
    owner._pipe.request=observe_request
    notices=[]
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=notices.append,debug_mode=detailed)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:detailed)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:events.append('collector_closed')),
                                  audit=journal.write)
        session.observer=owner;session.close()
        assert session.closed and not session.cleanup_errors and owner.hook_disable_confirmed
        assert events==['reset','release','collector_closed']
    assert operations==['stop'] and notices==[]  # No read, publication or ACK request.
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    retained=[row for row in rows if row.get('kind')=='atomic_diagnostic_tail']
    unadmitted=[row for row in rows if row.get('kind')=='atomic_diagnostic_unadmitted']
    assert len(retained)==len(unadmitted)==int(detailed)
    if detailed:
        assert retained[0]['data']==dict(native_quiet=True,active=0,tail=tail)
        assert unadmitted[0]['data']==dict(native_quiet=True,active=0,unadmitted=rescue)
        kept=[row for row in retained[0]['data']['tail']['contexts']
              if row['context']['kind']=='source_identity_hp_endpoints']
        assert kept==[dict(eventSequence=1,context=point)]
        assert retained[0]['data']['tail']['sequence']==retained[0]['data']['tail']['acknowledged']==0
    assert not any(row.get('kind')in ('drain','lifecycle_observation','coverage_closed','published')for row in rows)
    assert any(row.get('kind')=='stopped'for row in rows)


@pytest.mark.parametrize('check',['getter_replaced','getter_unavailable'])
@pytest.mark.parametrize('debug',[True,False])
def test_actual_source_check_failures_stay_distinct_in_quiet_stop_journal(source_check_report,tmp_path,check,debug):
    report=source_check_report[check];tail=report['tail'];point=report['point']
    assert report['events']==[]and report['before']==report['after']
    assert retained_atomic_diagnostic_tail(tail)==tail
    assert point['entry_source_check']==point['return_source_check']==check
    assert point['source']is None and (point['hp_before'],point['hp_current'],point['observed_hp_drop'])==(100,70,30)
    rescue=dict(version=1,domain='unadmitted_trace',admission='count_budget',sequence=0,context=point)
    assert unadmitted_atomic_diagnostic(rescue)==rescue
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail,atomic_diagnostic_unadmitted=rescue))
    operations=[];request=owner._pipe.request
    def observe(operation,**kwargs):
        operations.append(operation);return request(operation,**kwargs)
    owner._pipe.request=observe
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=lambda message:pytest.fail(message),debug_mode=debug)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:debug)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:None),audit=journal.write)
        session.observer=owner;session.close();assert session.closed and not session.cleanup_errors
    assert operations==['stop']and events==['reset','release']
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    logs=[row for row in rows if row['kind']=='atomic_diagnostic_tail']
    assert len(logs)==int(debug)
    if debug:
        assert logs[0]['data']['tail']==tail
        kept=next(row['context']for row in logs[0]['data']['tail']['contexts']if row['context']['kind']=='source_identity_hp_endpoints')
        assert kept==point
    assert not any(row['kind']in('drain','published','coverage_closed','lifecycle_observation')for row in rows)
