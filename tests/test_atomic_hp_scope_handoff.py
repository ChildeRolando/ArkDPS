"""Synthetic v8 records through the real old-tail/current-prefix acquisition owner."""
from copy import deepcopy
from dataclasses import asdict

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_probe import reset_probe_cursor, StreamGap
from test_autochess_scope_end import OwnedScopeEnd, old_local
from test_pc_serial_clock_reset_end import CollectorClockBattle
from test_atomic_hp_protocol import prefix


@pytest.fixture(params=[1,2,3,4,5,6])
def case(monkeypatch,request):
    return atomic_scope_case(monkeypatch, request.param)


def atomic_scope_case(monkeypatch, capability, *, phase=4):
    import test_autochess_scope_end
    class Source(CollectorClockBattle):
        def __init__(self):
            super().__init__();reset_probe_cursor(self.observer)
        def quality(self):
            return dict(super().quality(),partial_damage_version=8,atomic_hp_settlement_version=capability)
        def advance(self,when,events=(),**kwargs):
            expanded=[]
            for original in events:
                e=deepcopy(original);e['sequence']=self.sequence+len(expanded)+1
                root=e['sequence'];hp=e['amount']
                e['proof']={'atomic_hp_pending':dict(version=1,root_frame_id=root,frame_id=root)}
                control=deepcopy(prefix()[-1]);control.update(sequence=e['sequence']+1,frame=e['frame'],game_time=e['game_time'])
                control['native_autochess_scope']=deepcopy(e['native_autochess_scope'])
                body=control['proof']['atomic_hp_commit'];body['root_frame_id']=root
                if capability >= 2:
                    body.update(version=capability, intervals=[])
                if capability >= 4:
                    body.update(components=[], component_omitted=0)
                body['targets']=[dict(target_instance=e['target_instance'],target_uid=e['target_uid'],verified=True,
                    hp_before=1000,hp_after=1000-hp,total_hp_debit=hp,total_hp_heal=0,total_maxhp_rebase=0,
                    attributed_hp_debit=hp,event_bound_hp_debit=hp,unattributed_hp_debit=0,unbound_hp_debit=0)]
                # The handoff fixture is synthetic data. It does not test the
                # real producer's marker derivation; the owned JS fixture does.
                body['frames']=[dict(frame_id=root,parent_frame_id=0,target_index=0,event_sequence=e['sequence'],
                    source=e['source'],source_character_uid=e['source_character_uid'],target_uid=e['target_uid'],
                    damage_type=e['damage_type'],hp_loss=hp)]
                expanded.extend([e,control])
                # The real producer derives these IDs from its own frames, not
                # from the fixture's sequence counter. Verify that binding.
                assert e['proof']['atomic_hp_pending']['frame_id']==root
                assert body['frames'][0]['frame_id']==root==body['root_frame_id']
                assert e['proof']['atomic_hp_pending']['root_frame_id']==root
            super().advance(when,expanded,**kwargs)
    monkeypatch.setattr(test_autochess_scope_end,'CrossingPcBattle',Source)
    value=OwnedScopeEnd('native_pc',phase=phase,mode='all');source=value.fixture
    source.observer.read_round_start_range=lambda after,through:dict(source.batch(through),events=deepcopy([
        e for e in source.queue if after<e['sequence']<=through]))
    return value


@pytest.mark.parametrize('has_old',[False,True])
def test_commits_stay_with_their_own_scope_before_ack_and_archive(case,has_old):
    source=case.fixture
    assert source.runtime.sessions.adapter.event_stream.sequence==2
    if has_old:case.advance(1.25,amount=75)
    case.advance(1.5,phase=4,next_round=True,amount=50)
    result=source.poll()
    if has_old:
        assert result.kind=='preparing' and source.commits[-1]==4
        assert source.runtime.sessions.adapter.event_stream.sequence==4
        result=source.poll()
    assert result.kind=='sample'
    archive,=source.runtime.sessions.pop_archives()
    assert archive['event_status']=='finished'
    assert old_local(archive)['observed_damage']==(375 if has_old else 300)
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage']==50
    assert source.commits[-1]==(6 if has_old else 4) and source.queue==[]
    replay=BattleSessions(source.runtime.feed.id)
    for record in case.records:assert replay.consume(observation_from_json(asdict(record)))
    assert list(replay.pop_archives())==[archive]
    assert replay.multiplayer.result()==source.runtime.sessions.multiplayer.result()


def test_corrupt_old_commit_cannot_advance_the_old_hp_or_ack(case):
    source=case.fixture
    case.advance(1.25,amount=75)
    source.queue[-1]['proof']['atomic_hp_commit']['targets'][0]['hp_after']=850
    case.advance(1.5,phase=4,next_round=True,amount=50)
    with pytest.raises(StreamGap):source.poll()
    assert source.commits[-1]==2 and len(source.queue)==4
    world=source.runtime.sessions.adapter.statistics.result()['enemy_damage']['by_uid']
    assert sum(row['amount'] for row in world.values())==300
    assert source.runtime.sessions.adapter.event_stream.sequence==2
