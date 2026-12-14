"""Independent actual-producer/consumer/stop-journal source invalidation review."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import pytest
from atomic_hp import atomic_settlement_resolutions
from capture_cli import json_value
from collection_session import CollectionSession
from desktop_audit import DesktopCaptureJournal
from event_capture import LiveEventCapture
from event_probe import NATIVE_PC_CONTRACT
from event_stream import StreamGap
from native_pc.native_hook_source import retained_atomic_diagnostic_tail
from roster import CharacterEntry,RosterSnapshot
from test_atomic_diagnostic_tail import probe
from test_atomic_shield_total_integration import ordinary,quality
from test_event_probe_parity import BoundedObserver

ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture(scope='module')
def reports():
    code="const f=require('./tests/shield_stale_source_review_fixture');process.stdout.write(JSON.stringify(Object.fromEntries(['stale','stale_skill','known_root_unknown_child','source_getter_hotfix','valid_control'].map(n=>[n,f.report(n)]))));"
    run=subprocess.run(['node','-e',code],cwd=ROOT,capture_output=True,text=True,encoding='utf8',timeout=60)
    assert run.returncode==0,run.stderr[-5000:]
    return json.loads(run.stdout)

def fixed_roster_consumer(report):
    class Collector:
        session='stale-source-independent';frame=0;game_time=0
        def read(self):
            return dict(session=self.session,native_session=self.session,state=2,frame=self.frame,game_time=self.game_time,
                battle_metadata=dict(platform='native_pc',source_build='synthetic-build'),
                rows=[dict(id=cid,damage=2000 if self.frame else 0,healing=0,physical=0,arts=0,true=0,elemental=0)for cid in ('char_4082_qiubai','char_1040_blaze2')])
        def read_roster(self):
            return RosterSnapshot(self.frame,tuple(CharacterEntry(cid,uid,False,False,None,None,0)for cid,uid in [('char_4082_qiubai',301),('char_1040_blaze2',101)]),
                frozenset((301,101))if self.frame else frozenset(),True,0)
    collector=Collector();observer=BoundedObserver(collector,NATIVE_PC_CONTRACT,quality(report));mark=observer.mark
    observer.mark=lambda:dict(mark(),partial_damage_version=8,atomic_hp_settlement_version=report['mark']['atomic_hp_settlement_version'])
    capture=LiveEventCapture(collector,observer);capture.sample()
    collector.frame=report['mark']['frame'];collector.game_time=report['mark']['game_time']
    records=deepcopy(report['events'])
    for event in records:event.pop('native_autochess_scope',None)
    observer.records=records;observer.sequence=report['mark']['sequence']
    return observer,capture,records

def test_valid_source_control_still_has_independent_hp_shield_skill_and_ack(reports):
    report=reports['valid_control'];observer,capture,_=ordinary(report)
    lane=capture.sample()['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_hp_damage']==30 and lane['known_shield_damage']==10
    assert lane['observed_damage']==lane['observed_skill_damage']==40
    assert observer.acknowledged==report['mark']['sequence']
    assert not any(v['context']['kind']=='source_identity_hp_endpoints'for v in report['stopEvidence']['reply']['atomic_diagnostic_tail']['contexts'])

@pytest.mark.parametrize('name',['stale','stale_skill'])
def test_stale_objectptr_has_no_actor_or_skill_money_or_fake_top_commit(reports,name):
    report=reports[name]
    assert not report['replay']['owned_read_failures']and not report['replay']['projection_failures']and report['replay']['late_live_reads']==0
    assert report['nativePreconditions']['sourceAtApply']==dict(uid=11,modifierCachedUid=10,buffCachedUid=10,nativeGetterExpected=None)
    assert not any(e['kind']in ('damage_settlement','atomic_hp_commit')for e in report['events'])
    observer,capture,records=fixed_roster_consumer(report);before=deepcopy(records)
    sample=capture.sample()
    for row in sample['rows'].values():
        lane=row.get('settled_damage')
        if lane:
            for field in ('known_hp_damage','effective_damage','observed_skill_damage_effective','observed_skill_damage'):
                assert lane.get(field)in (None,0)
    assert not capture.adapter.statistics.settled
    assert observer.acknowledged==report['mark']['sequence']and records==before
    if name=='stale':assert observer.acknowledged==report['mark']['sequence']==0

@pytest.mark.parametrize('name',['stale','stale_skill'])
def test_actual_apply_closing_hp_endpoints_are_stop_only_without_business_watermark_changes(reports,name):
    report=reports[name];evidence=report['stopEvidence'];tail=evidence['reply']['atomic_diagnostic_tail']
    assert evidence['before']==evidence['after']and evidence['reply']['active']==0
    assert retained_atomic_diagnostic_tail(tail)==tail
    rows=[v for v in tail['contexts']if v['context']['kind']=='source_identity_hp_endpoints']
    assert len(rows)==1;row=rows[0]['context']
    assert row['source']is None and row['reason']=='source_cached_uid'and row['target_uid']==501
    assert (row['hp_before'],row['hp_current'],row['observed_hp_drop'])==(100,70,30)
    assert row['hp_identity_verified']is True and row['entry_cached_uid']==row['return_cached_uid']==10
    assert row['entry_fresh_uid']==row['return_fresh_uid']==11
    assert 0<rows[0]['eventSequence']<=tail['sequence']+1
    if name=='stale':
        # With no legitimate business events, the diagnostic stays future.
        assert rows[0]['eventSequence']==tail['sequence']+1
        assert not any(v.get('kind')=='source_identity_hp_endpoints'for v in report['batch']['hp_context'])
    else:
        # Existing skill events may already provide this range; the endpoint
        # note remains detached and allocates no additional business sequence.
        assert report['mark']['sequence']==len(report['events'])==2

@pytest.mark.parametrize('detailed',[True,False])
def test_real_session_stop_writes_actual_endpoint_tail_to_raw_journal_only(reports,tmp_path,detailed):
    report=reports['stale'];evidence=report['stopEvidence'];tail=evidence['reply']['atomic_diagnostic_tail']
    owner,events=probe(dict(native_quiet=True,**evidence['reply']));requests=[];request=owner._pipe.request
    def recording_request(operation,**kwargs):requests.append(operation);return request(operation,**kwargs)
    owner._pipe.request=recording_request;warnings=[]
    with DesktopCaptureJournal(tmp_path,encoder=json_value,warn=warnings.append,debug_mode=detailed)as journal:
        owner.set_request_timing_audit(journal.write,enabled=lambda:detailed)
        session=CollectionSession(None,None,collector=SimpleNamespace(close=lambda:events.append('collector_closed')),audit=journal.write)
        session.observer=owner;session.close()
        assert session.closed and not session.cleanup_errors
    assert requests==['stop']and not warnings and events==['reset','release','collector_closed']
    rows=[json.loads(line)for path in tmp_path.glob('wpf-*.jsonl')for line in path.read_text(encoding='utf8').splitlines()]
    retained=[r for r in rows if r.get('kind')=='atomic_diagnostic_tail']
    assert len(retained)==int(detailed)
    if detailed:
        assert retained[0]['data']['tail']==tail
        endpoint=next(v['context']for v in retained[0]['data']['tail']['contexts']if v['context']['kind']=='source_identity_hp_endpoints')
        assert (endpoint['hp_before'],endpoint['hp_current'],endpoint['observed_hp_drop'])==(100,70,30)
    assert not any(r.get('kind')in ('drain','lifecycle_observation','coverage_closed','published')for r in rows)
    assert evidence['before']==evidence['after']and evidence['after']['sequence']==evidence['after']['acknowledged']==0

def test_known_pending_root_keeps_unknown_child_hp_unattributed_and_refuses_hp_authority(reports):
    report=reports['known_root_unknown_child']
    hit,=filter(lambda v:v['kind']=='damage_settlement',report['events'])
    commit,=filter(lambda v:v['kind']=='atomic_hp_commit',report['events']);commit=commit['proof']['atomic_hp_commit']
    target,=commit['targets']
    assert (target['hp_before'],target['hp_after'],target['total_hp_debit'])==(100,65,35)
    assert target['verified']is False and target['attributed_hp_debit']==target['event_bound_hp_debit']==30
    assert target['unattributed_hp_debit']==5 and target['unbound_hp_debit']==0
    assert not any(e.get('source')=='char_1040_blaze2'for e in report['events'])
    hp,_=atomic_settlement_resolutions(report['events'],8,6)
    assert hp.get(hit['sequence'])is None
    observer,capture,_=ordinary(report);sample=capture.sample()
    lane=sample['rows']['char_4082_qiubai']['settled_damage']
    assert lane['known_hp_damage']==0
    assert observer.acknowledged==report['mark']['sequence']
    # Relabelling this same target as verified cannot make an unattributed
    # child debit cash or ACK a prefix.
    bad=deepcopy(report);bad_commit=next(e['proof']['atomic_hp_commit']for e in bad['events']if e['kind']=='atomic_hp_commit');bad_commit['targets'][0]['verified']=True
    observer,capture,_=ordinary(bad)
    with pytest.raises(StreamGap):capture.sample()
    assert not capture.adapter.statistics.settled and observer.acknowledged==0

def test_source_getter_alternative_body_cannot_leave_base_actor_or_skill_cash(reports):
    report=reports['source_getter_hotfix']
    # This mutates an observed stock nil premise. The unknown Lua body is not
    # simulated and its raw pointer cannot authorize any character attribution.
    assert not report['replay']['owned_read_failures']and report['replay']['late_live_reads']==0
    assert not any(e['kind']in ('damage_settlement','atomic_hp_commit')for e in report['events'])
    observer,capture,_=fixed_roster_consumer(report);sample=capture.sample()
    assert not capture.adapter.statistics.settled
    for row in sample['rows'].values():
        lane=row.get('settled_damage')
        if lane:
            assert lane['known_hp_damage']in (None,0)
            assert lane['observed_skill_damage_effective']in (None,0)
    assert observer.acknowledged==report['mark']['sequence']
    tail=retained_atomic_diagnostic_tail(report['stopEvidence']['reply']['atomic_diagnostic_tail'])
    assert tail is not None
    endpoint,=[item['context']for item in tail['contexts']if item['context']['kind']=='source_identity_hp_endpoints']
    assert endpoint['reason']=='source_evidence_unavailable'and endpoint['source']is None
    assert (endpoint['hp_before'],endpoint['hp_current'],endpoint['observed_hp_drop'])==(100,70,30)

@pytest.mark.parametrize('field,value',[('target_uid',True),('source','char_1040_blaze2'),('money',30)])
def test_stop_endpoint_transport_cannot_smuggle_an_actor_or_cash_field(reports,field,value):
    tail=deepcopy(reports['stale']['stopEvidence']['reply']['atomic_diagnostic_tail'])
    note=next(item['context']for item in tail['contexts']if item['context']['kind']=='source_identity_hp_endpoints')
    note[field]=value
    assert retained_atomic_diagnostic_tail(tail)is None
