"""Real producer receipts through both consumers, with synthetic host envelopes.

The fixtures supply independent ordinary/native-player snapshots and transport
binding, as existing parity tests do. They are not live game replay evidence.
"""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_hp_resolutions
from event_capture import LiveEventCapture
from event_probe import MUMU_CONTRACT, NATIVE_PC_CONTRACT, event_processing_payload
from event_stream import EventStream, StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from roster import CharacterEntry, RosterSnapshot
from stats_core import Statistics
from test_event_probe_parity import BoundedObserver
from test_multiplayer_native_context import consume, context, member, player, stamp

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producer():
    r=subprocess.run(['node','tests/event_probe_atomic_hp_main_fixture.js'],cwd=ROOT,
                     text=True,capture_output=True,encoding='utf-8',timeout=60,check=True)
    return json.loads(r.stdout)


def quality(report, *, capability=None):
    raw=report['batch']
    assert type(raw['partial_damage_version']) is int and raw['partial_damage_version']==8
    assert type(raw['atomic_hp_settlement_version']) is int and raw['atomic_hp_settlement_version'] in (
        (1,2,3,4) if capability is None else (capability,))
    fields=('quality_contract_version','source_attribution_version','partial_damage_version',
            'enemy_damage_ready','enemy_damage_unknown','damage_unknown','engagement_unknown',
            'shield_unknown','skill_unknown','mitigation_ready','mitigation_unknown',
            'unknown_sources','engagement_unknown_sources','atomic_hp_settlement_version')
    return {k:deepcopy(raw[k]) for k in fields if k in raw}


def ordinary(report, platform, *, capability=None):
    identities={e['source']:e['source_character_uid'] for e in report['events'] if e['kind']=='damage_settlement'}
    class Collector:
        session='atomic-main-fixture'
        frame=0
        game_time=0
        def read(self):
            return dict(session=self.session,native_session=self.session,state=2,frame=self.frame,game_time=self.game_time,
                battle_metadata=dict(platform=platform,source_build='synthetic-build'),
                rows=[dict(id=cid,damage=2000 if self.frame else 0,healing=0,physical=0,arts=0,true=0,elemental=0)
                      for cid in identities])
        def read_roster(self):
            return RosterSnapshot(self.frame,tuple(CharacterEntry(cid,uid,False,False,None,None,0)
                for cid,uid in identities.items()),frozenset(identities.values()) if self.frame else frozenset(),True,0)
    collector=Collector()
    declared=quality(report, capability=capability)
    observer=BoundedObserver(collector,MUMU_CONTRACT if platform=='mumu' else NATIVE_PC_CONTRACT,declared)
    mark=observer.mark
    observer.mark=lambda:dict(mark(),partial_damage_version=8,
                              atomic_hp_settlement_version=declared['atomic_hp_settlement_version'])
    capture=LiveEventCapture(collector,observer)
    capture.sample()
    # Explicit ordinary-stage envelope for the same producer receipt data.
    records=deepcopy(report['events'])
    for e in records:e.pop('native_autochess_scope',None)
    collector.frame=report['mark']['frame'];collector.game_time=report['mark']['game_time']
    observer.records=records;observer.sequence=report['mark']['sequence']
    return collector,observer,capture,records


@pytest.mark.parametrize('platform',['native_pc','mumu'])
@pytest.mark.parametrize('scenario',['gravel','etlchi'])
def test_main_component_reaches_statistics_without_touching_raw_or_native_totals(producer,platform,scenario):
    report=producer[platform][scenario]['adopted'];before=deepcopy(report['events'])
    assert quality(report)['atomic_hp_settlement_version']==4
    resolved=atomic_hp_resolutions(report['events'],8,4)
    assert all(v is not None for v in resolved.values())
    collector,observer,capture,records=ordinary(report,platform)
    raw=deepcopy(records);result=capture.sample()
    assert result['damage_settlement_version']==8
    assert result['atomic_hp_settlement_version']==4
    assert result['hp_settlement_basis']=='atomic_hp_v4_or_legacy_fallback'
    expected={}
    for e in records:
        if e['kind']=='damage_settlement':expected[e['source']]=expected.get(e['source'],0)+resolved[e['sequence']]
    for cid,hp in expected.items():
        lane=result['rows'][cid]['settled_damage']
        assert lane['known_hp_damage']==pytest.approx(hp)
        assert lane['effective_damage']==pytest.approx(hp)
        assert result['rows'][cid]['effective_damage']==pytest.approx(hp)
        assert lane['observed_damage'] is None and lane['overkill_damage'] is None
        assert result['rows'][cid]['damage']==2000
        assert lane['unverified_hits']>0  # No fake shield/nominal completion.
    assert sum(x['amount'] for x in result['enemy_damage']['by_uid'].values())==pytest.approx(sum(expected.values()))
    hits=sum(m.hits for m in capture.adapter.statistics.settled.values())
    observer.records=deepcopy(records)
    assert capture.sample()['rows']==result['rows']
    assert sum(m.hits for m in capture.adapter.statistics.settled.values())==hits==len(resolved)
    assert records==raw and report['events']==before


@pytest.mark.parametrize('platform',['native_pc','mumu'])
@pytest.mark.parametrize('scenario',['gravel','etlchi'])
def test_failed_root_retains_legacy_components_instead_of_guessing_hp(producer,platform,scenario):
    report=producer[platform][scenario]['fallback']
    assert set(atomic_hp_resolutions(report['events'],8,4).values())=={None}
    _,_,capture,records=ordinary(report,platform)
    result=capture.sample()
    assert sum(m.hp for m in capture.adapter.statistics.settled.values())==pytest.approx(
        sum(e['amount'] for e in records if e['kind']=='damage_settlement'))
    assert all(not r['settled_damage']['complete'] for r in result['rows'].values())


@pytest.mark.parametrize('platform',['native_pc','mumu'])
def test_bad_or_missing_commit_fails_before_hp_application_and_ack(producer,platform):
    report=producer[platform]['gravel']['adopted']
    for missing in (False,True):
        _,observer,capture,records=ordinary(report,platform)
        if missing:records.pop()
        else:records[-1]['proof']['atomic_hp_commit']['targets'][0]['hp_after']=50
        observer.records=records
        with pytest.raises(StreamGap):capture.sample()
        assert not capture.adapter.statistics.settled
        assert observer.ack_calls==[0]


@pytest.mark.parametrize('mark_cap,drain_cap', [(1,1),(1,2),(2,1),(2,3),(2,2.0),(3,2),(3,4),(3,3.0),(3,True),
                                             (4,3),(4,5),(4,4.0),(4,True)])
def test_ordinary_v8_rejects_capability_changes_even_without_hits(producer,mark_cap,drain_cap):
    report=producer['native_pc']['gravel']['adopted']
    _,observer,capture,_=ordinary(report,'native_pc')
    observer.sequence=0
    observer.records=[]
    mark=observer.mark
    observer.mark=lambda:dict(mark(),atomic_hp_settlement_version=mark_cap)
    observer.quality['atomic_hp_settlement_version']=drain_cap
    with pytest.raises(StreamGap,match='atomic HP'):
        capture.sample()
    assert observer.ack_calls==[0]


@pytest.mark.parametrize('platform',['native_pc','mumu'])
@pytest.mark.parametrize('mode',['all','local'])
@pytest.mark.parametrize('foreign_child',[False,True])
def test_native_player_scopes_share_one_commit_without_same_cid_peer_leak(producer,platform,mode,foreign_child):
    report=producer[platform]['gravel']['adopted'];records=deepcopy(report['events'])
    identities={e['source']:e['source_character_uid'] for e in records if e['kind']=='damage_settlement'}
    members=[member(1 if foreign_child and cid=='char_4064_mlynar' else 3,uid=uid,cid=cid)
             for cid,uid in identities.items()]
    members += [member(1,uid=99999,cid=next(iter(identities)))]
    native=lambda t:dict(context(t,members=members),collection_mode=mode)
    meter=MultiplayerBattleStatistics();q=quality(report)
    consume(meter,0,native=native(0),quality=q)
    for e in records:e['native_autochess_scope']=stamp(when=e['game_time'],frame=e['frame'],collection_mode=mode)
    before=deepcopy(records)
    result=consume(meter,1,records,native=native(1),quality=q)
    own=player(result,3)
    assert sum(a['ledger']['known_hp_damage'] for a in own['actor_ledgers'])==pytest.approx(
        387.36101100454107 if foreign_child else 1555)
    assert sum(a['ledger']['observed_hits'] for a in own['actor_ledgers'])==(1 if foreign_child else 2)
    peer=player(result,1)['actor_ledgers']
    assert sum(a['ledger']['known_hp_damage'] for a in peer)==pytest.approx(
        1167.638988995459 if foreign_child and mode=='all' else 0)
    assert all(a['ledger']['known_hp_damage']==0 for a in peer if a['actor_uid']==99999)
    assert consume(meter,1,records,native=native(1),quality=q)==result
    assert records==before


@pytest.mark.parametrize('before,after', [(before,after) for before in (1,2,3,4)
                                        for after in (1,2,3,4) if before != after])
def test_multiplayer_v8_rejects_a_unanimous_capability_change_without_hits(before,after):
    meter=MultiplayerBattleStatistics()
    declared=dict(partial_damage_version=8,atomic_hp_settlement_version=before)
    consume(meter,0,quality=declared)
    result=consume(meter,1,quality=dict(declared,atomic_hp_settlement_version=after))
    assert meter._closed and meter._sequence==0
    assert 'atomic HP capability changed within a capture' in result['reasons']


def test_root_commit_keeps_canonical_read_publication_and_ack_immutable(producer):
    report=producer['owned']['interleaved']
    assert report['unchanged'] is True
    assert report['publication']==dict(stable=True,same=True,version=8,commit_version=4,page_version=1,
                                       pending=0,acknowledged=3,retained=0,contexts=0)
    assert report['replay']['late_live_reads']==0 and all(report['replay']['complete'])
    with pytest.raises(ValueError):atomic_hp_resolutions(report['early']['events'],8,4)
    assert atomic_hp_resolutions(report['batch']['events'],8,4)=={1:7,2:5}
    assert producer['stale']['mark']['error']=='atomic HP root did not close'


def test_control_receipt_does_not_reduce_money_twice_or_skip_a_hit():
    from test_atomic_hp_protocol import prefix
    events=prefix();child,parent,commit=events
    for e in (child,parent):
        e['source']='char_actor';e['source_character_uid']=1;e['source_instance_uid']=11
    for f in commit['proof']['atomic_hp_commit']['frames']:
        f['source']='char_actor';f['source_character_uid']=1
    start=dict(sequence=1,frame=30,game_time=1,source='char_actor',kind='skill_start',amount=1,
               source_character_uid=1,source_instance_uid=11,skill_key='skill',
               proof={'method':'Character.OnSkillCastSucceed'})
    child['sequence']=2;parent['sequence']=3;commit['sequence']=4
    child['proof']['atomic_hp_pending']['frame_id']=2
    body=commit['proof']['atomic_hp_commit'];body['frames'][0]['event_sequence']=3;body['frames'][1]['event_sequence']=2
    records=[start,child,parent,commit];resolved=atomic_hp_resolutions(records,8,1)
    s=Statistics('commit-order',0,event_coverage=True);s.partial_damage_enabled=s.settlement_enabled=True
    s.damage_settlement_version=8;s.register_source('char_actor','owner')
    s.snapshot(0,{'char_actor':{'damage':0,'healing':0}})
    stream=EventStream(s,session=s.session,baseline_frame=0,baseline_sequence=0)
    s.advance(1)
    for e in records:
        stream.accept(session=s.session,settlement_identity=('local','owner',1),replay_record=e,
                      **event_processing_payload(e,atomic_hp=resolved))
    assert s.settled['owner'].hp==12 and s.settled['owner'].hits==2
    # A double-recorded control path would double the money or lose a hit;
    # assert both remain exact even if the control record is also reduced.


def test_same_time_skill_end_stays_between_the_original_hits_not_before_both():
    from test_atomic_hp_protocol import prefix
    events=prefix();child,parent,commit=events
    child['sequence']=2;parent['sequence']=4;commit['sequence']=5
    body=commit['proof']['atomic_hp_commit'];body['frames'][0]['event_sequence']=4;body['frames'][1]['event_sequence']=2
    for e in (child,parent):
        e['source']='char_actor';e['source_character_uid']=1;e['source_instance_uid']=11
    for f in body['frames']:f['source']='char_actor';f['source_character_uid']=1
    start=dict(sequence=1,frame=30,game_time=1,source='char_actor',kind='skill_start',amount=1,
               source_character_uid=1,source_instance_uid=11,skill_key='skill',proof={'method':'Character.OnSkillCastSucceed'})
    end=dict(start,sequence=3,kind='skill_end',proof={'method':'Character.OnSkillFinish'})
    records=[start,child,end,parent,commit];resolved=atomic_hp_resolutions(records,8,1)
    s=Statistics('skill-order',0,event_coverage=True);s.partial_damage_enabled=s.settlement_enabled=True
    s.damage_settlement_version=8;s.register_source('char_actor','owner')
    s.snapshot(0,{'char_actor':{'damage':0,'healing':0}})
    stream=EventStream(s,session=s.session,baseline_frame=0,baseline_sequence=0)
    s.advance(1)
    for e in records:
        stream.accept(session=s.session,settlement_identity=('local','owner',1),replay_record=e,
                      **event_processing_payload(e,atomic_hp=resolved))
    assert s.settled['owner'].hp==12 and s.settled['owner'].hits==2
    assert s.settled['owner'].skill==7 and s.settled['owner'].non_skill==5


@pytest.mark.parametrize('scenario,edges,hp,frame_ids',[
    ('gravel',10,1555,{1,2}),('etlchi',12,497.17000552266836,{1})])
def test_owned_main_commits_use_only_the_existing_capture_fields(producer,scenario,edges,hp,frame_ids):
    report=producer['owned'][scenario]
    assert report['replay']=={'complete':[True]*edges,'late_live_reads':0}
    resolved=atomic_hp_resolutions(report['events'],8,4)
    assert sum(resolved.values())==pytest.approx(hp)
    # Producer-issued markers must reference the real tracked frames, not the
    # fixture's sequence counter. Without them no root could bind to a hit.
    markers={e['sequence']:e['proof']['atomic_hp_pending'] for e in report['events']
             if e['kind']=='damage_settlement'}
    assert set(markers)==set(resolved)
    # Frames may settle out of order inside one root; all references must bind
    # to the same producer-issued root, never to the fixture's sequence counter.
    assert {m['root_frame_id'] for m in markers.values()}=={1}
    assert {m['frame_id'] for m in markers.values()}==frame_ids
