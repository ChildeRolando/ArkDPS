"""Independent stop-evidence boundary checks; no tail enters business reads."""
from copy import deepcopy
import json
from types import SimpleNamespace
import pytest

from capture_cli import json_value
from collection_session import CollectionSession
from desktop_audit import DesktopCaptureJournal
from native_pc.native_hook_source import retained_atomic_diagnostic_tail,unadmitted_atomic_diagnostic
from test_atomic_diagnostic_tail import probe,tail,source_endpoint_report


@pytest.mark.parametrize('fault',['tuple','row_bool','row_acked','row_too_far','row_trace_bool',
    'extra_row','row_nan','row_surrogate','tail_payload_budget','note_count'])
def test_retained_inspection_rejects_malformed_or_unbounded_owned_evidence(tail,fault):
    bad=deepcopy(tail);row=bad['contexts'][0]
    if fault=='tuple':bad['contexts']=tuple(bad['contexts'])
    elif fault=='row_bool':row['eventSequence']=True
    elif fault=='row_acked':row['eventSequence']=bad['acknowledged']
    elif fault=='row_too_far':row['eventSequence']=bad['sequence']+2
    elif fault=='row_trace_bool':row['context']['shield_total_trace']=True
    elif fault=='extra_row':row['component_amount']=123
    elif fault=='row_nan':row['context']['shield_total_trace']['invalid']=float('nan')
    elif fault=='row_surrogate':row['context']['shield_total_trace']['invalid']='\ud800'
    elif fault=='tail_payload_budget':row['context']['shield_total_trace']['invalid']='x'*(3*1024*1024)
    elif fault=='note_count':bad['contexts']*=34;bad['eligible']=34
    assert retained_atomic_diagnostic_tail(bad)is None


@pytest.mark.parametrize('fault',['bool_version','bool_sequence','domain','admission','trace_bool','nan','payload_budget'])
def test_unadmitted_rescue_is_bounded_and_cannot_claim_a_business_admission(tail,fault):
    bad=dict(version=1,domain='unadmitted_trace',admission='byte_budget',sequence=3,
             context=deepcopy(tail['contexts'][0]['context']))
    if fault=='bool_version':bad['version']=True
    elif fault=='bool_sequence':bad['sequence']=True
    elif fault=='domain':bad['domain']='canonical_commit'
    elif fault=='admission':bad['admission']='acknowledged'
    elif fault=='trace_bool':bad['context']['shield_total_trace']=False
    elif fault=='nan':bad['context']['shield_total_trace']['invalid']=float('inf')
    elif fault=='payload_budget':bad['context']['shield_total_trace']['invalid']='x'*(256*1024)
    assert unadmitted_atomic_diagnostic(bad)is None


@pytest.mark.parametrize('active,quiet',[(False,True),(0,1),(1,True)])
def test_tail_annotation_requires_exact_native_quiet_zero(active,quiet,tail):
    owner,events=probe(dict(native_quiet=quiet,active=active,atomic_diagnostic_tail=tail))
    with pytest.raises(RuntimeError):owner.stop()
    assert events==['reset','release']


@pytest.mark.parametrize('detailed',[True,False])
def test_actual_session_journal_retains_both_debug_domains_and_no_business_ack(tail,tmp_path,detailed):
    unadmitted=dict(version=1,domain='unadmitted_trace',admission='count_budget',sequence=3,
                    context=deepcopy(tail['contexts'][0]['context']))
    owner,events=probe(dict(native_quiet=True,active=0,atomic_diagnostic_tail=tail,
                           atomic_diagnostic_unadmitted=unadmitted))
    requests=[];request=owner._pipe.request
    def observe_request(operation,**kwargs):
        requests.append(operation);return request(operation,**kwargs)
    owner._pipe.request=observe_request
    warnings=[]
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=warnings.append,debug_mode=detailed)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:detailed)
        collector=SimpleNamespace(close=lambda:events.append('collector_closed'))
        session=CollectionSession(None,None,collector=collector,audit=journal.write)
        session.observer=owner;session.close()
        assert session.closed and not session.cleanup_errors and events==['reset','release','collector_closed']
    assert requests==['stop']and warnings==[]
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    retained=[r for r in rows if r.get('kind')=='atomic_diagnostic_tail']
    rescue=[r for r in rows if r.get('kind')=='atomic_diagnostic_unadmitted']
    assert len(retained)==len(rescue)==int(detailed)
    if detailed:
        assert retained[0]['data']==dict(native_quiet=True,active=0,tail=tail)
        assert rescue[0]['data']==dict(native_quiet=True,active=0,unadmitted=unadmitted)
        assert retained[0]['data']['tail']['sequence']==4 and retained[0]['data']['tail']['contexts'][0]['eventSequence']==5
    assert not any(r.get('kind')in ('drain','lifecycle_observation','coverage_closed','published')for r in rows)


SOURCE_BAD_VALUES=[
    ('kind','damage_settlement'),('diagnostic_version',True),('diagnostic_version',1.0),
    ('hook','Unit.OnTakeDamage'),('point','entry'),('source','char_1040_blaze2'),
    ('reason','canonical_source'),('frame',True),('frame',1.5),('frame',-1),('frame',1<<53),
    ('game_time',True),('game_time',float('nan')),('game_time',float('inf')),('game_time',-1),
    ('target',True),('target','x'*201),('target','\ud800'),('hp_identity_verified',1),
    ('entry_native_present',0),('return_native_present',1),
    ('observed_hp_drop',float('inf')),('hp_before',10**400),
] + [(key,value)for key in ('target_uid','entry_cached_uid','entry_fresh_uid','return_cached_uid','return_fresh_uid')
     for value in (True,'501',1.5,-1,1<<32)] + [
    (key,value)for key in ('hp_before','hp_current','observed_hp_drop')for value in (True,'30',float('nan'))]


@pytest.mark.parametrize('domain',['retained','unadmitted'])
@pytest.mark.parametrize('key,value',SOURCE_BAD_VALUES)
def test_source_endpoint_schema_rejects_bad_types_and_values(source_endpoint_report,domain,key,value):
    point=deepcopy(source_endpoint_report['tail']['contexts'][0]['context']);point[key]=value
    if domain=='retained':
        raw=deepcopy(source_endpoint_report['tail']);raw['contexts'][0]['context']=point
        assert retained_atomic_diagnostic_tail(raw)is None
    else:
        raw=dict(version=1,domain='unadmitted_trace',admission='count_budget',sequence=0,context=point)
        assert unadmitted_atomic_diagnostic(raw)is None


@pytest.mark.parametrize('domain',['retained','unadmitted'])
@pytest.mark.parametrize('change',['missing','extra','wrong_nullable'])
def test_source_endpoint_schema_never_accepts_extra_or_missing_keys(source_endpoint_report,domain,change):
    point=deepcopy(source_endpoint_report['tail']['contexts'][0]['context'])
    if change=='missing':point.pop('entry_native_present')
    elif change=='extra':point['shield_total_trace']={}
    else:point['hp_identity_verified']=None
    if domain=='retained':
        raw=deepcopy(source_endpoint_report['tail']);raw['contexts'][0]['context']=point
        assert retained_atomic_diagnostic_tail(raw)is None
    else:
        assert unadmitted_atomic_diagnostic(dict(version=1,domain='unadmitted_trace',admission='stopped',
                                                sequence=0,context=point))is None


@pytest.mark.parametrize('reason',['source_cached_uid','source_unity_invalid','source_null','source_evidence_unavailable'])
def test_source_endpoint_accepts_its_explicit_nullable_domain(source_endpoint_report,reason):
    raw=deepcopy(source_endpoint_report['tail']);point=raw['contexts'][0]['context']
    point['reason']=reason;point['target']=None;point['hp_identity_verified']=False
    for key in ('target_uid','hp_before','hp_current','observed_hp_drop','entry_cached_uid',
                'entry_fresh_uid','return_cached_uid','return_fresh_uid',
                'entry_native_present','return_native_present'):
        point[key]=None
    assert retained_atomic_diagnostic_tail(raw)==raw
    assert unadmitted_atomic_diagnostic(dict(version=1,domain='unadmitted_trace',admission='stopped',
                                            sequence=0,context=point))is not None


def test_source_endpoint_tail_keeps_the_existing_shared_33_note_bound(source_endpoint_report):
    raw=deepcopy(source_endpoint_report['tail']);raw['contexts']*=33;raw['eligible']=33
    assert retained_atomic_diagnostic_tail(raw)==raw
    raw['contexts'].append(deepcopy(raw['contexts'][0]));raw['eligible']=34
    assert retained_atomic_diagnostic_tail(raw)is None


@pytest.mark.parametrize('key,value',[('hp_before',None),('hp_current',None),
                                    ('target_uid',None),('observed_hp_drop',999)])
def test_source_identity_boolean_is_transport_only_and_cannot_certify_hp(source_endpoint_report,key,value):
    from atomic_hp import atomic_settlement_resolutions
    from desktop_bridge import _shadow_diagnostics

    raw=deepcopy(source_endpoint_report['tail']);point=raw['contexts'][0]['context']
    assert point['hp_identity_verified'] is True
    point[key]=value
    # The producer's identity flag is not a monetary certificate. Preserve a
    # typed partial/inconsistent debug row as supplied, without interpreting
    # its Boolean as proof of available endpoints or of the claimed amount.
    assert retained_atomic_diagnostic_tail(raw)==raw
    assert _shadow_diagnostics({'hp_context':[point]},limit=1)==[]
    # Stop evidence is never inserted into this business input. In particular
    # the host has not created an original hit or a root receipt from the flag.
    assert atomic_settlement_resolutions([],8,6)==({}, {})


@pytest.mark.parametrize('check',['unconfigured','getter_unavailable','getter_replaced',
    'reference_unavailable','lineage_unavailable','valid','source_null','source_cached_uid','source_unity_invalid'])
@pytest.mark.parametrize('domain',['retained','unadmitted'])
def test_source_check_pair_accepts_only_its_finite_enum_and_preserves_legacy(source_endpoint_report,check,domain):
    raw=deepcopy(source_endpoint_report['tail']);point=raw['contexts'][0]['context']
    for key in ['entry_source_check','return_source_check']:point.pop(key,None)
    assert retained_atomic_diagnostic_tail(raw)==raw  # Original20-key debug row remains supported.
    point['entry_source_check']=check;point['return_source_check']=check
    if domain=='retained':assert retained_atomic_diagnostic_tail(raw)==raw
    else:
        rescue=dict(version=1,domain='unadmitted_trace',admission='stopped',sequence=0,context=point)
        assert unadmitted_atomic_diagnostic(rescue)==rescue


@pytest.mark.parametrize('fault',['entry_only','return_only','entry_bool','return_null','entry_list','unknown','extra'])
@pytest.mark.parametrize('domain',['retained','unadmitted'])
def test_source_check_pair_rejects_partial_or_unregistered_schema(source_endpoint_report,fault,domain):
    raw=deepcopy(source_endpoint_report['tail']);point=raw['contexts'][0]['context']
    point.update(entry_source_check='getter_replaced',return_source_check='getter_unavailable')
    if fault=='entry_only':del point['return_source_check']
    elif fault=='return_only':del point['entry_source_check']
    elif fault=='entry_bool':point['entry_source_check']=True
    elif fault=='return_null':point['return_source_check']=None
    elif fault=='entry_list':point['entry_source_check']=[]
    elif fault=='unknown':point['return_source_check']='somebody_guessed'
    else:point['source_check_pointer']='0x123'
    if domain=='retained':assert retained_atomic_diagnostic_tail(raw)is None
    else:
        assert unadmitted_atomic_diagnostic(dict(version=1,domain='unadmitted_trace',admission='count_budget',
                                                sequence=0,context=point))is None
