"""A lagging open prefix closes only with an independent owned final counter."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleSessions, _terminal_boundary
from capture_battles import observation_from_json
from snapshot_adapter import BattleStatisticsAdapter
from event_capture import LiveEventCapture
from roster import CharacterEntry, RosterSnapshot
from test_native_pc_terminal_binding import ROOTS
from test_native_pc_terminal_tail import owned_battle
from test_terminal_counters import packet, producers


def finish_lagging(producers, *, capability=6, change=None, closed_capture=False,
                   skill_windows=False, initial_damage=0., event_gap=False, physical_guard=None):
    current,runtime,observer,records,calls,closed=owned_battle(atomic_hp_version=capability)
    current.sample['rows'][0]['healing']=0.
    current.sample['rows'][0]['damage']=initial_damage
    if physical_guard is not None:
        # Opaque old read metadata in the fake collector, never an authority.
        current.sample['native_window_guard']=deepcopy(physical_guard)
    if skill_windows:
        current.roster=replace(current.roster,local_player_side=0)
        initial_request=observer._pipe.request
        def source_ready(operation,**arguments):
            result=initial_request(operation,**arguments)
            if operation in ('mark','read','terminal_read'):
                result.update(source_attribution_version=1,source_character_uid_ready=True,
                              skill_ready=True,skill_unknown=False)
            return result
        observer._pipe.request=source_ready
    observations=[]
    runtime.record=observations.append
    runtime.poll(current,observer)
    old=deepcopy(runtime.sessions.latest_sample)
    old_cache=deepcopy(observer.binding._terminal_cache)
    if closed_capture:
        runtime.sessions.capture.close()
    if event_gap:
        runtime.sessions._close_event_gap('owned existing gap')
    records.extend(dict(sequence=i,frame=30+i,game_time=10.+i,source='a',kind='skill_end',amount=1,
                        proof=dict(method='Character.OnSkillFinish'))for i in (1,2,3))
    if skill_windows:
        for record in records:record.update(source_character_uid=1,skill_key='owned-skill',skill_id='skill_fixture')
        for i in (0,2):records[i].update(kind='skill_start',proof=dict(method='Character.OnSkillStart'))
    request=observer._pipe.request
    def response(operation,**arguments):
        raw=request(operation,**arguments)
        if operation in ('mark','read','terminal_read'):
            raw.update(terminal_counter_snapshot_version=1)
            if closed[0]:
                clock=dict(frame=60,game_time=20.,native_frame=60,native_fixed_time=str(20<<32))
                fence=dict(raw['terminal_boundary'],**clock,native_generation=7,native_process_pid=42,
                    native_identity=deepcopy(ROOTS),native_stage_id='owned-stage')
                # Source rows come from the real owned production Destroy fixture.
                fence['terminal_counter_snapshot']=packet(fence,producers['valid']['boundary']['terminal_counter_snapshot']['rows'])
                raw.update(clock,terminal_boundary=fence)
                if change is not None:change(operation,raw)
        return raw
    observer._pipe.request=response
    closed[0]=True
    current.lifecycle['battle']=None
    final=runtime.poll(current,observer)
    assert observer.binding._terminal_cache==old_cache
    archive,=runtime.sessions.pop_archives()
    return archive,final,runtime,observations,calls,old


@pytest.mark.parametrize('capability',[4,5,6])
def test_lagging_open_prefix_uses_real_fresh_counter_without_relabelling_old_sample(producers,capability,tmp_path,monkeypatch):
    original=BattleStatisticsAdapter.update
    calls=[]
    def update(self,*args,**kwargs):
        calls.append('update')
        return original(self,*args,**kwargs)
    monkeypatch.setattr(BattleStatisticsAdapter,'update',update)
    archive,final,runtime,observations,requests,old=finish_lagging(producers,capability=capability)
    assert archive['event_status']=='finished',archive
    assert archive['metadata']['terminal_ack_status']=='confirmed'
    assert archive['metadata']['final_counter_status']=='verified_at_final_watermark'
    assert archive['metadata']['native_counter_watermark']['frame']==60
    assert archive['metadata']['native_counter_watermark']['game_time']==20.
    assert runtime.sessions.latest_sample==old
    assert runtime.sessions.capture.last_sample==old
    assert old['frame']==30 and old['game_time']==10.
    assert runtime.sessions.adapter.last_roster.frame==30
    assert archive['statistics']['rows']['a']['damage']==55
    assert archive['statistics']['game_time']==20.
    assert runtime.sessions.adapter.statistics.end_time==20.
    assert runtime.sessions.adapter.statistics.sources['a']['values']==dict(damage=55,healing=7)
    assert runtime.sessions.adapter.event_stream.sequence==3
    assert runtime.sessions.adapter.event_stream.game_time==20.
    assert [call for call in requests if call[0]=='ack']==[('ack',3)]
    assert len(calls)==1  # Original baseline only; no cached-row update at final clock.
    record=BattleRecord.from_archive(archive)
    assert record.to_dict()['duration']==20.
    assert record.to_dict()['last_sample']['frame']==30
    history=BattleHistory(tmp_path)
    assert history.save(record).written
    restored,=history.get(record.battle_id).records
    assert restored.to_dict()==record.to_dict()
    replay=BattleSessions(final.feed)
    for observation in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(observation),default=sorted))))
    replayed,=replay.pop_archives()
    assert replayed['statistics']==archive['statistics']
    assert replay.capture.last_sample==json.loads(json.dumps(old))
    assert replayed['metadata']['terminal_ack_status']=='pending'
    assert {k:v for k,v in replayed['metadata'].items()if k!='terminal_ack_status'}=={
        k:v for k,v in archive['metadata'].items()if k!='terminal_ack_status'}


@pytest.mark.parametrize('change',[
    lambda op,r:r['terminal_boundary'].pop('terminal_counter_snapshot'),
    lambda op,r:r['terminal_boundary']['terminal_counter_snapshot'].update(global_total=float('inf')),
    lambda op,r:r['terminal_boundary']['terminal_counter_snapshot']['rows'][0].update(damage=999),
    lambda op,r:r['terminal_boundary']['terminal_counter_snapshot'].update(native_generation=8),
    lambda op,r:r['terminal_boundary']['terminal_counter_snapshot'].update(frame=61),
    lambda op,r:r.update(native_frame=61),
    lambda op,r:r.update(atomic_hp_settlement_version=5),
    lambda op,r:r['terminal_boundary'].update(damage_settlement_scope=3),
    lambda op,r:r['terminal_boundary'].update(native_identity=dict(ROOTS,level='0x60000')),
    lambda op,r:r.update(native_process_created_filetime=101),
    lambda op,r:r.update(active=1),
    lambda op,r:r.update(error='unavailable'),
    lambda op,r:r.update(native_generation=8),
    lambda op,r:r.update(native_process_pid=43),
    lambda op,r:r.update(source_build='another-build'),
    lambda op,r:r.update(native_session='another-session'),
    lambda op,r:r.update(terminal_counter_snapshot_version=True),
    lambda op,r:r['terminal_boundary']['terminal_counter_snapshot']['rows'][0].update(physical=-1),
    lambda op,r:r['terminal_boundary']['terminal_counter_snapshot']['rows'].append(
        dict(r['terminal_boundary']['terminal_counter_snapshot']['rows'][0])),
])
def test_bad_new_clock_certificate_never_consumes_skill_counter_or_ack(producers,change):
    archive,_,runtime,_,calls,_=finish_lagging(producers,change=change)
    assert archive['event_status']!='finished'
    assert archive['metadata'].get('terminal_ack_status')!='confirmed'
    assert runtime.sessions.adapter.event_stream.sequence==0
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==0
    assert [call for call in calls if call[0]=='ack']==[]


@pytest.mark.parametrize('fault',['gap','backward_clock','wrong_page_cap','changed_fence'])
def test_tail_preflight_and_two_destroy_fences_precede_any_commit(producers,fault):
    count=[0]
    def change(operation,raw):
        if fault=='gap' and operation=='terminal_read':raw['events'].pop(0)
        if fault=='wrong_page_cap' and operation=='terminal_read':raw['atomic_hp_settlement_version']=5
        if fault=='backward_clock':
            raw.update(frame=20,game_time=5.,native_frame=20,native_fixed_time=str(5<<32))
            raw['terminal_boundary'].update(frame=20,game_time=5.,native_frame=20,native_fixed_time=str(5<<32))
        if fault=='changed_fence' and operation=='mark':
            count[0]+=1
            if count[0]>1:raw['terminal_boundary']['terminal_counter_snapshot']['global_total']=56
    archive,_,runtime,_,calls,_=finish_lagging(producers,change=change)
    assert archive['event_status']!='finished'
    assert runtime.sessions.adapter.event_stream.sequence==0
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==0
    assert [call for call in calls if call[0]=='ack']==[]


def test_already_closed_capture_cannot_be_repaired_by_a_fresh_packet(producers):
    archive,_,runtime,_,calls,_=finish_lagging(producers,closed_capture=True)
    assert archive['event_status']!='finished'
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==0
    assert [call for call in calls if call[0]=='ack']==[]


@pytest.mark.parametrize('capability',[None,1,2,3])
def test_old_capability_has_no_later_clock_counter_authority(producers,capability):
    archive,_,runtime,_,calls,_=finish_lagging(producers,capability=capability)
    assert archive['event_status']!='finished'
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==0
    assert [call for call in calls if call[0]=='ack']==[]


def test_entire_batch_preflight_precedes_skill_or_counter_mutation(producers,monkeypatch):
    accepted=[]
    revised=[]
    accept=BattleStatisticsAdapter.accept_event
    revise=BattleStatisticsAdapter.revise_terminal_counters
    def observed(self,*args,**kwargs):
        accepted.append(kwargs['sequence'])
        return accept(self,*args,**kwargs)
    def counter(self,*args):
        revised.append(True)
        return revise(self,*args)
    monkeypatch.setattr(BattleStatisticsAdapter,'accept_event',observed)
    monkeypatch.setattr(BattleStatisticsAdapter,'revise_terminal_counters',counter)
    def broken(operation,raw):
        if operation=='terminal_read':
            raw['events'][0].update(kind='skill_start',proof=dict(method='Character.OnSkillStart'))
            raw['events'][1]['sequence']=999
    archive,_,runtime,_,calls,_=finish_lagging(producers,change=broken)
    assert archive['event_status']!='finished'
    assert accepted==revised==[]
    assert runtime.sessions.adapter.event_stream.sequence==0
    assert [call for call in calls if call[0]=='ack']==[]


def test_new_terminal_time_closes_actual_skill_fsm_and_history_duration(producers):
    archive,_,runtime,_,calls,old=finish_lagging(producers,skill_windows=True)
    assert archive['event_status']=='finished'
    assert archive['statistics']['game_time']==20.
    assert runtime.sessions.adapter.statistics.end_time==20.
    assert archive['statistics']['rows']['a']['skill_active_seconds']==8.
    assert not runtime.sessions.adapter.statistics.skill_active
    assert archive['statistics']['rows']['a']['skill_window_count']==2
    assert archive['last_sample']==old and old['game_time']==10.
    saved=BattleRecord.from_archive(archive).to_dict()
    assert saved['duration']==20. and saved['last_sample']['game_time']==10.
    assert saved['metadata']['native_counter_watermark']['game_time']==20.
    assert [call for call in calls if call[0]=='ack']==[('ack',3)]


@pytest.mark.parametrize('failure',['counter_decreased','existing_gap'])
def test_rejected_counter_revision_or_existing_gap_preserves_original_business_state(producers,failure):
    archive,_,runtime,_,calls,_=finish_lagging(producers,skill_windows=True,
        initial_damage=60. if failure=='counter_decreased' else 0.,event_gap=failure=='existing_gap')
    assert archive['event_status']!='finished'
    assert runtime.sessions.adapter.event_stream.sequence==0
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==(60. if failure=='counter_decreased' else 0.)
    assert not runtime.sessions.adapter.statistics.skill_active
    assert runtime.sessions.adapter.statistics.result()['rows']['a']['skill_window_count']==0
    assert [call for call in calls if call[0]=='ack']==[]


def test_actual_later_destroy_packet_is_not_resigned_by_the_host(tmp_path):
    report=json.loads(subprocess.check_output(['node','tests/native_terminal_later_clock_fixture.js'],
        cwd=Path(__file__).resolve().parents[1],encoding='utf-8'))
    assert report['complete']==[True,True] and report['late_live_reads']==0
    boundary=deepcopy(report['boundary'])
    original_packet=deepcopy(boundary['terminal_counter_snapshot'])
    capability=report['initial']['atomic_hp_settlement_version']
    assert capability==8 and report['initial']['partial_damage_version']==8
    current,runtime,observer,_,calls,closed=owned_battle(atomic_hp_version=capability)
    current.process.pid=boundary['native_process_pid']
    current.process.process_instance=(boundary['native_process_pid'],100)
    key=original_packet['rows'][0]['id']
    actor=report['events'][0]['source_character_uid']
    current.sample['rows'][0].update(id=key,damage=0.,healing=0.,physical=0.)
    current.roster=RosterSnapshot(30,(CharacterEntry(key,actor,False,False,None,None,0),),
        frozenset({actor}),True,local_player_side=0)
    def request(operation,**arguments):
        if operation=='ack':
            calls.append(('ack',arguments['sequence']))
            return dict(acknowledged=arguments['sequence'])
        if not closed[0]:
            result=deepcopy(report['initial'])
            if operation=='read':result.update(after=arguments['after'],through=arguments['through'],events=[],hp_context=[])
            return result
        result=deepcopy(boundary)
        result.update(terminal_boundary=deepcopy(boundary),retry=operation=='mark',active_hooks=[],
            error=None,stopped=False,terminal_read_version=1,partial_damage_version=8,atomic_hp_settlement_version=capability,
            **report['quality'])
        if operation=='terminal_read':
            after,through=arguments['after'],arguments['through']
            result.update(terminal_only=True,after=after,through=through,
                events=deepcopy(report['events'][after:through]),hp_context=[],retry=False)
        return result
    observer._pipe.request=request
    observations=[]
    runtime.record=observations.append
    runtime.poll(current,observer)
    old_sample=deepcopy(runtime.sessions.latest_sample)
    closed[0]=True
    current.lifecycle['battle']=None
    final=runtime.poll(current,observer)
    archive,=runtime.sessions.pop_archives()
    assert archive['event_status']=='finished',archive
    assert archive['metadata']['terminal_ack_status']=='confirmed'
    assert archive['metadata']['native_counter_watermark']['terminal_counter_snapshot']==original_packet
    assert final.events['terminal_raw_mark']['terminal_counter_snapshot']==original_packet
    assert report['boundary']==boundary
    assert archive['statistics']['rows'][key]['damage']==55
    assert archive['statistics']['rows'][key]['skill_active_seconds']==8.
    assert archive['statistics']['game_time']==20.
    assert archive['last_sample']==old_sample and old_sample['frame']==30
    assert runtime.sessions.latest_sample==runtime.sessions.capture.last_sample==old_sample
    assert runtime.sessions.capture.last_sample['rows']==old_sample['rows']
    assert runtime.sessions.capture.last_sample.get('native_window_guard')==old_sample.get('native_window_guard')
    assert runtime.sessions.adapter.last_roster.frame==30
    assert [call for call in calls if call[0]=='ack']==[('ack',boundary['sequence'])]
    saved=BattleRecord.from_archive(archive)
    assert saved.to_dict()['duration']==20.
    history=BattleHistory(tmp_path)
    assert history.save(saved).written
    restored,=history.get(saved.battle_id).records
    assert restored.to_dict()==saved.to_dict()
    replay=BattleSessions(final.feed)
    for observation in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(observation),default=sorted))))
    replayed,=replay.pop_archives()
    assert replayed['statistics']==archive['statistics']
    assert replay.capture.last_sample==json.loads(json.dumps(old_sample))


def test_private_later_clock_carrier_contains_no_old_physical_payload(producers,monkeypatch):
    original=LiveEventCapture.ingest
    carriers=[]
    def observed(self,sample,*args,**kwargs):
        if sample.get('frame')==60:
            carriers.append(deepcopy(sample))
            assert set(sample)=={'session','native_session','battle_metadata','frame','game_time'}
            assert 'rows' not in sample and 'native_window_guard' not in sample
        return original(self,sample,*args,**kwargs)
    monkeypatch.setattr(LiveEventCapture,'ingest',observed)
    old_guard=dict(source='owned-physical-read',frame=30,game_time=10.,
                   before=dict(frame=30),after=dict(frame=30))
    archive,_,runtime,_,_,old=finish_lagging(producers,skill_windows=True,physical_guard=old_guard)
    assert archive['event_status']=='finished' and carriers
    assert runtime.sessions.capture.last_sample==runtime.sessions.latest_sample==old
    assert runtime.sessions.capture.last_sample['rows']==old['rows']
    assert runtime.sessions.capture.last_sample.get('native_window_guard')==old.get('native_window_guard')
    assert runtime.sessions.capture.last_sample['native_window_guard']==old_guard
    assert runtime.sessions.capture.last_sample['frame']==30
    assert runtime.sessions.adapter.event_stream.frame==60
    assert runtime.sessions.adapter.event_stream.game_time==runtime.sessions.adapter.statistics.end_time==20.


def test_old_cap4_observer_without_tail_api_keeps_same_clock_endpoint():
    current,runtime,observer,_,calls,closed=owned_battle(atomic_hp_version=4)
    runtime.poll(current,observer)
    observer.read_terminal_tail=None
    closed[0]=True
    current.lifecycle['battle']=None
    final=runtime.poll(current,observer)
    archive,=runtime.sessions.pop_archives()
    assert final.events['terminal_boundary']['frame']==30
    assert final.events['terminal_diagnostic']['status']=='verified'
    assert archive['event_status']=='finished'
    assert archive['statistics']['game_time']==10.
    assert [call for call in calls if call[0]=='ack']==[]


@pytest.mark.parametrize('capability',[4,5,6])
def test_open_same_clock_source_with_tail_api_uses_original_terminal_endpoint(capability):
    current,runtime,observer,_,calls,closed=owned_battle(atomic_hp_version=capability)
    runtime.poll(current,observer)
    assert callable(observer.read_terminal_tail)
    reads=[]
    tail=observer.read_terminal_tail
    def observed(*args,**kwargs):
        reads.append(True)
        return tail(*args,**kwargs)
    observer.read_terminal_tail=observed
    closed[0]=True
    current.lifecycle['battle']=None
    final=runtime.poll(current,observer)
    archive,=runtime.sessions.pop_archives()
    assert final.events['terminal_boundary']['frame']==30
    assert final.events['terminal_diagnostic']['status']=='verified'
    assert archive['event_status']=='finished'
    assert archive['statistics']['game_time']==10.
    assert reads==[]
    assert [call for call in calls if call[0]=='ack']==[]


def test_old_mark_only_observer_without_tail_api_can_supply_bound_same_clock_fence():
    current,runtime,source,_,_,closed=owned_battle(atomic_hp_version=4)
    runtime.poll(current,source)
    closed[0]=True
    raw=source._pipe.request('mark')
    bound=source.binding.bind_terminal_mark(raw)
    observer=SimpleNamespace(mark=lambda:deepcopy(bound))
    evidence=_terminal_boundary(observer,runtime.sessions.capture)
    assert evidence['terminal_boundary']==bound['terminal_boundary']
    assert evidence['terminal_boundary']['frame']==30
    assert evidence['terminal_diagnostic']['status']=='verified'


def test_pending_cap4_prefix_without_tail_api_still_refuses_plain_mark_fallback():
    current,runtime,observer,_,calls,closed=owned_battle(atomic_hp_version=4)
    runtime.poll(current,observer)
    current.lifecycle['state']=3
    runtime.poll(current,observer)
    assert runtime.sessions.capture.terminal_pending
    observer.read_terminal_tail=None
    observer.read_terminal_mark=lambda:pytest.fail('pending prefix must not fall back to a plain mark')
    closed[0]=True
    current.lifecycle['battle']=None
    final=runtime.poll(current,observer)
    archive,=runtime.sessions.pop_archives()
    assert final.events['terminal_diagnostic']['status']=='rejected'
    assert 'cannot read its final prefix' in final.events['terminal_diagnostic']['reason']
    assert archive['event_status']!='finished'
    assert [call for call in calls if call[0]=='ack']==[]


def test_old_cap4_observer_without_tail_api_cannot_admit_later_clock_without_packet():
    current,runtime,observer,_,calls,closed=owned_battle(atomic_hp_version=4)
    runtime.poll(current,observer)
    observer.read_terminal_tail=None
    request=observer._pipe.request
    def later(operation,**arguments):
        raw=request(operation,**arguments)
        if closed[0] and operation=='mark':
            raw.update(frame=60,game_time=20.,native_frame=60,native_fixed_time=str(20<<32))
            raw['terminal_boundary'].update(frame=60,game_time=20.,native_frame=60,native_fixed_time=str(20<<32))
        return raw
    observer._pipe.request=later
    closed[0]=True
    current.lifecycle['battle']=None
    final=runtime.poll(current,observer)
    archive,=runtime.sessions.pop_archives()
    assert final.events['terminal_diagnostic']['status']=='rejected'
    assert archive['event_status']!='finished'
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==0
    assert [call for call in calls if call[0]=='ack']==[]
