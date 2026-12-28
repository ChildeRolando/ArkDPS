"""A later ordinary zero uses its own scope and global event watermark."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleObservation, BattleSessions
from capture_battles import observation_from_json
from event_capture import LiveEventCapture, read_event_batch
from event_probe import NATIVE_PC_CONTRACT, StreamGap, native_battle_start_boundary, verified_native_battle_start
from roster import CharacterEntry, RosterSnapshot

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producer():
    process=subprocess.run(['node','tests/native_pc_repeated_boundary_fixture.js'],cwd=ROOT,
        capture_output=True,text=True,encoding='utf-8',timeout=30,check=True)
    return json.loads(process.stdout)


@pytest.fixture(scope='module')
def c4_producer():
    # 9272b92, native_pc_repeated_boundary_fixture.run(null), four consumed
    # fields per battle. C5/C6 fixtures may upgrade C4, never relabel C8.
    valid=json.loads((ROOT/'tests/fixtures/repeated_start_c4.json').read_bytes())
    assert all(entry['mark']['atomic_hp_settlement_version']==4 for entry in valid.values())
    return dict(valid=valid)


class Observer:
    contract=NATIVE_PC_CONTRACT

    def __init__(self):
        self._committed_sequence=0
        self.calls=[]

    def configure(self,batch,records):
        self.batch,self.records=deepcopy(batch),deepcopy(records)

    def read_baseline(self,sequence):
        self.calls.append(('baseline',sequence))
        return deepcopy(self.batch)

    def read_through(self,sequence):
        raise AssertionError('explicit retained range owns prefix acquisition')

    def read_round_start_range(self,after,through):
        self.calls.append(('prefix',after,through))
        return dict(deepcopy(self.batch),events=deepcopy([r for r in self.records if after<r['sequence']<=through]))

    def commit_events(self,sequence):
        self.calls.append(('ack',sequence))
        self._committed_sequence=sequence
        self.records=[r for r in self.records if r['sequence']>sequence]


def envelope(report,generation):
    # Guarded host snapshots are independent synthetic inputs; all money,
    # root receipts and zero certificates come from real production callbacks.
    mark=deepcopy(report['mark'])
    roots=mark['native_identity']
    pid,birth=mark['native_process_pid'],888
    identity=sha256(struct.pack('<6Q',*[int(roots[k],16) for k in ('controller','native','logger','stats','level')],generation)).hexdigest()
    native_session=f'{pid}:{birth}:{identity}'
    bindings=dict(native_session=native_session,source_build='owned-repeated-build')
    mark.update(bindings)
    mark.pop('terminal_boundary',None)
    record=next(r for r in report['events'] if r['kind']=='damage_settlement')
    cid,uid,damage=record['source'],record['source_character_uid'],record['amount']
    point=dict(native_identity=deepcopy(roots),frame=mark['frame'],native_fixed_time=mark['native_fixed_time'],stage_id=mark['native_stage_id'])
    sample=dict(session=f'repeated:{generation}',native_session=native_session,battle_identity=[identity],
        state=2,frame=mark['frame'],game_time=mark['game_time'],rows=[dict(id=cid,damage=damage,healing=0)],
        global_total=damage,global_heal=0,presence_duration_supported=True,
        battle_metadata=dict(platform='native_pc',stage_id=mark['native_stage_id'],source_build=bindings['source_build']),
        native_window_guard=dict(version=1,source='native_pc_guarded_read',before=point,after=deepcopy(point),
            source_build=bindings['source_build'],battle_serial=generation,
            process_instance_before=[pid,birth],process_instance_after=[pid,birth]))
    batch=dict(deepcopy(report['batch']),**bindings,events=[],probe_contract=NATIVE_PC_CONTRACT.describe())
    terminal=dict(deepcopy(report['terminal_mark']),**bindings)
    roster=RosterSnapshot(mark['frame'],(CharacterEntry(cid,uid,False,False,None,None,0),),frozenset({uid}),True,0)
    return sample,batch,mark,terminal,roster


def test_recorded_c4_roundtrips_without_schema_conversion(c4_producer, tmp_path):
    test_two_actual_ordinary_transitions_share_one_observer_and_roundtrip_history(c4_producer, tmp_path)


def test_two_actual_ordinary_transitions_share_one_observer_and_roundtrip_history(producer,tmp_path):
    observer=Observer()
    sessions=BattleSessions('repeated')
    observations=[]
    archives=[]
    original=deepcopy(producer['valid'])
    for generation,name in enumerate(('first','second'),1):
        report=producer['valid'][name]
        sample,batch,mark,terminal,roster=envelope(report,generation)
        observer.configure(batch,report['events'])
        acquired=read_event_batch(observer,mark['sequence'],baseline=True)
        point,records=verified_native_battle_start(sample,acquired,mark)
        assert point['version']==generation
        assert point['sequence']==(0 if generation==1 else 2)
        assert [r['sequence'] for r in records]==([1,2] if generation==1 else [3,4])
        sample_observation=BattleObservation('repeated',generation*2-1,generation,'sample',sample,roster,
            events=dict(before=mark,after=mark,sequence=mark['sequence'],drain=acquired))
        assert sessions.consume(sample_observation)
        observer.commit_events(mark['sequence'])
        result=sessions.adapter.result()
        lane=result['rows']['char_owned_source']['settled_damage']
        assert result['coverage_start']==0 and result['game_time']==1
        assert lane['observed_hits']==1 and lane['known_hp_damage']==generation*10
        assert lane['hp_evidence']['canonical_hits']==1
        assert sessions.adapter.event_stream.baseline_sequence==point['sequence']
        end=BattleObservation('repeated',generation*2,generation,'end',reason='battle_absent',
            events=dict(terminal_boundary=terminal))
        assert sessions.consume(end)
        archive,=sessions.pop_archives()
        assert archive['event_status']=='finished'
        archives.append(archive)
        observations.extend((sample_observation,end))
    assert observer.calls==[('baseline',2),('prefix',0,2),('ack',2),('baseline',4),('prefix',2,4),('ack',4)]
    assert producer['valid']==original
    history=BattleHistory(tmp_path)
    for archive in archives:
        record=BattleRecord.from_archive(archive)
        assert history.save(record).written
        restored,=history.get(record.battle_id).records
        assert restored.to_dict()==record.to_dict()
    replay=BattleSessions('repeated')
    replayed=[]
    for observation in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(observation),default=sorted))))
        replayed.extend(replay.pop_archives())
    canonical=lambda v:json.dumps(v,sort_keys=True,separators=(',',':'),default=sorted)
    assert [canonical(a['statistics']) for a in archives]==[canonical(a['statistics']) for a in replayed]


@pytest.mark.parametrize('case,reason',[('unacked','events_precede_initial_boundary'),
    ('event_inside_transition','events_precede_initial_boundary'),('clock','not_frame_zero'),
    ('closing_epoch','initial_observation_changed')])
def test_owned_later_zero_rejects_missing_ack_events_during_transition_and_changed_edges(producer,case,reason):
    report=producer[case]['second']
    assert report['zero']['initial_boundary'] is None
    assert report['zero']['initial_boundary_diagnostics']['last_rejection']==reason


def test_v7_actual_later_transition_keeps_its_existing_unknown_origin():
    # Retain the original two pre-C8 zero marks without linking the old writer.
    report=json.loads((ROOT/'tests/fixtures/repeated_start_v7.json').read_bytes())
    assert report['first']['zero']['initial_boundary']['version']==1
    assert report['second']['zero']['partial_damage_version']==7
    assert report['second']['zero']['initial_boundary'] is None
    assert report['second']['zero']['initial_boundary_diagnostics']['last_rejection']=='events_precede_initial_boundary'


@pytest.mark.parametrize('version,capability',[(7,None),(8,1),(8,2),(8,3),(8,None),(8,True)])
def test_v2_structure_cannot_authorize_other_damage_modes(producer,version,capability):
    sample,batch,mark,_,_=envelope(producer['valid']['second'],2)
    for wire in (batch,mark):
        wire['partial_damage_version']=version
        if capability is None:wire.pop('atomic_hp_settlement_version',None)
        else:wire['atomic_hp_settlement_version']=capability
    observer=Observer();observer._committed_sequence=2
    observer.configure(batch,producer['valid']['second']['events'])
    acquired=read_event_batch(observer,mark['sequence'],baseline=True)
    assert native_battle_start_boundary(mark) is not None
    with pytest.raises(StreamGap):verified_native_battle_start(sample,acquired,mark)
    assert observer._committed_sequence==2


@pytest.mark.parametrize('fault',['ack','old_generation','old_scope','sequence_bool','generation_type','extra'])
def test_later_certificate_cannot_claim_an_unacknowledged_or_unchanged_scope(producer,fault):
    point=deepcopy(producer['valid']['second']['zero']['initial_boundary'])
    if fault=='ack':point['acknowledged_sequence']-=1
    elif fault=='old_generation':point['previous_native_generation']=point['native_generation']
    elif fault=='old_scope':point['previous_damage_settlement_scope']=point['damage_settlement_scope']
    elif fault=='sequence_bool':point['sequence']=True
    elif fault=='generation_type':point['native_generation']='3'
    else:point['unknown_extra']=0
    assert native_battle_start_boundary({'initial_boundary':point}) is None


@pytest.mark.parametrize('fault',['old_record','old_scope','wrong_commit','read_floor','missing','epoch','clock','identity','hp_floor'])
def test_later_prefix_is_preflighted_before_any_money_or_ack(producer,fault):
    report=producer['valid']['second']
    sample,batch,mark,_,roster=envelope(report,2)
    observer=Observer();observer._committed_sequence=2
    observer.configure(batch,report['events'])
    acquired=read_event_batch(observer,mark['sequence'],baseline=True)
    if fault=='old_record':acquired['native_battle_start_events'][0]=deepcopy(producer['valid']['first']['events'][0])
    elif fault=='old_scope':acquired['native_battle_start_events'][0]['damage_settlement_scope']=1
    elif fault=='wrong_commit':acquired['native_battle_start_committed_sequence']=0
    elif fault=='read_floor':acquired['native_battle_start_read_after']=0
    elif fault=='missing':acquired['native_battle_start_events'].pop()
    elif fault=='epoch':mark['epoch']=mark['initial_boundary']['epoch']-1
    elif fault=='clock':acquired['native_battle_start_events'][0]['game_time']=2
    elif fault=='hp_floor':
        body=acquired['native_battle_start_events'][-1]['proof']['atomic_hp_commit']
        body['components'][0]['entry_sequence']=1
    else:mark['native_identity']['level']='0x90000'
    capture=LiveEventCapture(None)
    capture.adapter.update(sample,roster)
    with pytest.raises(StreamGap):capture.ingest(sample,roster,mark['sequence'],acquired,mark=mark)
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream is None and observer._committed_sequence==2


def test_internal_nonzero_origin_cannot_be_selected_by_a_wire_keyword(producer):
    sample,_,mark,_,roster=envelope(producer['valid']['second'],2)
    capture=LiveEventCapture(None);capture.adapter.update(sample,roster)
    with pytest.raises(TypeError):
        capture.adapter.start_events(session=sample['session'],frame=sample['frame'],sequence=2,
            retained_zero_origin=True,zero_origin_sequence=2)
    with pytest.raises(ValueError):
        capture.adapter.start_events(session=sample['session'],frame=sample['frame'],sequence=2,retained_zero_origin=True)
    assert capture.adapter.event_stream is None and not capture.adapter.statistics.event_coverage


def test_acknowledged_later_current_prefix_is_not_backdated_again(producer):
    sample,batch,mark,_,_=envelope(producer['valid']['second'],2)
    observer=Observer();observer._committed_sequence=3
    observer.configure(batch,producer['valid']['second']['events'])
    acquired=read_event_batch(observer,mark['sequence'],baseline=True)
    assert observer.calls==[('baseline',4)]
    assert verified_native_battle_start(sample,acquired,mark) is None


def test_relative_prefix_still_requires_a_safe_absolute_mark_sequence(producer):
    sample,batch,mark,_,_=envelope(producer['valid']['second'],2)
    observer=Observer();observer._committed_sequence=2
    observer.configure(batch,producer['valid']['second']['events'])
    acquired=read_event_batch(observer,mark['sequence'],baseline=True)
    start=9007199254740990
    for wire in (acquired,mark):
        wire['initial_boundary']['sequence']=start
        wire['initial_boundary']['acknowledged_sequence']=start
    mark['sequence']=9007199254740992
    acquired.update(native_battle_start_read_after=start,native_battle_start_committed_sequence=start,
                    native_battle_start_read_through=mark['sequence'])
    with pytest.raises(StreamGap,match='producer fence'):
        verified_native_battle_start(sample,acquired,mark)


@pytest.mark.parametrize('fault',[None,'late_page_scope','late_page_gap'])
def test_later_large_global_sequence_uses_a_relative_bounded_paged_prefix(producer,fault):
    sample,batch,mark,_,_=envelope(producer['valid']['second'],2)
    start=10**9
    for wire in (batch,mark):
        wire['initial_boundary']['sequence']=start
        wire['initial_boundary']['acknowledged_sequence']=start
        wire['sequence']=start+2050
    records=[dict(sequence=start+i+1,frame=0,game_time=0,kind='enemy_enter',source=None,amount=0,
        target='enemy_owned_target',target_instance=str(501+i),hp_after=100) for i in range(2050)]
    observer=Observer();observer._committed_sequence=start
    observer.configure(batch,records)
    read=observer.read_round_start_range
    def read_page(after,through):
        page=read(after,through)
        if after>start and fault=='late_page_scope':page['damage_settlement_scope']+=1
        if after>start and fault=='late_page_gap':page['events'].pop()
        return page
    observer.read_round_start_range=read_page
    if fault:
        with pytest.raises(StreamGap):read_event_batch(observer,mark['sequence'],baseline=True)
    else:
        acquired=read_event_batch(observer,mark['sequence'],baseline=True)
        point,prefix=verified_native_battle_start(sample,acquired,mark)
        assert point['sequence']==start and len(prefix)==2050
        assert prefix==records
    assert observer.calls==[('baseline',start+2050),('prefix',start,start+2048),('prefix',start+2048,start+2050)]
    assert observer._committed_sequence==start



def test_atomic_transition_is_not_the_sk5_previous_terminal(producer):
    from acceptance.local_runtime import sk5_data_audit as audit

    report = producer['valid']['second']
    sample, batch, mark, _, _ = envelope(report, 2)
    observer = Observer()
    observer._committed_sequence = 2
    observer.configure(batch, report['events'])
    drain = read_event_batch(observer, mark['sequence'], baseline=True)
    point, records = verified_native_battle_start(sample, drain, mark)
    assert len(records) == 2 and point['acknowledged_sequence'] == 2
    assert 'previous_terminal' not in point
    drain.update(after=mark['sequence'], through=mark['sequence'])
    entry = dict(kind='sample', sample=sample, events=dict(drain=drain, after=mark))
    metadata = dict(terminal_ack_status='confirmed', terminal_pending=False)
    with pytest.raises(audit.Refused, match='missing_previous_terminal'):
        audit.bound_prefix(entry, sample['native_session'], 2, ({}, metadata, 'prior'), mark['sequence'])
    assert observer._committed_sequence == 2
