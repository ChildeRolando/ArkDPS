"""Canonical commits, never hp_context notes, may resolve a version-eight hit."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_hp_resolutions
from event_probe import event_processing_payload


def prefix():
    def hit(seq, frame, source, uid, kind):
        return dict(sequence=seq,frame=30,game_time=1,source=source,source_character_uid=uid,
                    kind='damage_settlement',amount=0,settlement_complete=False,shield_absorbed=None,
                    target='enemy_fixture',target_uid='501',target_instance='0x10000',damage_type=kind,
                    proof={'atomic_hp_pending':{'version':1,'root_frame_id':1,'frame_id':frame}})
    child=hit(1,2,'char_child',101,3)
    parent=hit(2,1,'char_parent',301,1)
    target=dict(target_instance='0x10000',target_uid='501',verified=True,hp_before=100,hp_after=88,
                total_hp_debit=12,total_hp_heal=0,total_maxhp_rebase=0,attributed_hp_debit=12,
                event_bound_hp_debit=12,unattributed_hp_debit=0,unbound_hp_debit=0)
    frames=[dict(frame_id=1,parent_frame_id=0,target_index=0,event_sequence=2,source='char_parent',
                 source_character_uid=301,target_uid='501',damage_type=1,hp_loss=5),
            dict(frame_id=2,parent_frame_id=1,target_index=0,event_sequence=1,source='char_child',
                 source_character_uid=101,target_uid='501',damage_type=3,hp_loss=7)]
    commit=dict(sequence=3,frame=30,game_time=1,source=None,kind='atomic_hp_commit',amount=0,
                proof={'method':'atomic_hp_commit','atomic_hp_commit':dict(version=1,root_frame_id=1,
                       complete=True,targets=[target],frames=frames)})
    return [child,parent,commit]


def resolve(events):
    return atomic_hp_resolutions(events,8,1)


def test_same_hit_resolution_preserves_all_raw_records():
    events=prefix();before=deepcopy(events)
    assert resolve(events)=={1:7,2:5}
    assert events==before


def test_rejected_target_is_explicit_legacy_fallback_not_zero_hp():
    events=prefix();body=events[-1]['proof']['atomic_hp_commit']
    body['complete']=False;body['targets'][0]['verified']=False;body['targets'][0]['hp_after']=None
    assert resolve(events)=={1:None,2:None}


@pytest.mark.parametrize('fault', ['missing_commit','missing_hit','duplicate_ref','duplicate_frame','cycle',
                                  'bad_parent','frame_bool','frame_sum','endpoint','unattributed_tiny',
                                  'unbound_tiny','source','uid','type','target','clock','flag','nan','extra','oversize'])
def test_invalid_receipt_never_produces_any_adoptable_component(fault):
    events=prefix();body=events[-1]['proof']['atomic_hp_commit'];t=body['targets'][0];f=body['frames'][1]
    if fault=='missing_commit':events.pop()
    elif fault=='missing_hit':events.pop(0)
    elif fault=='duplicate_ref':f['event_sequence']=2
    elif fault=='duplicate_frame':f['frame_id']=1
    elif fault=='cycle':f['parent_frame_id']=2
    elif fault=='bad_parent':f['parent_frame_id']=99
    elif fault=='frame_bool':body['frames'][0]['parent_frame_id']=False
    elif fault=='frame_sum':f['hp_loss']=8
    elif fault=='endpoint':t['hp_after']=87
    elif fault=='unattributed_tiny':t['unattributed_hp_debit']=.001
    elif fault=='unbound_tiny':t['unbound_hp_debit']=.001
    elif fault=='source':f['source']='char_other'
    elif fault=='uid':f['source_character_uid']=999
    elif fault=='type':f['damage_type']=1
    elif fault=='target':t['target_uid']='502'
    elif fault=='clock':events[-1]['frame']=31
    elif fault=='flag':t['verified']=1
    elif fault=='nan':f['hp_loss']=float('nan')
    elif fault=='extra':t['authority']='diagnostic'
    elif fault=='oversize':body['frames']*=33
    with pytest.raises(ValueError):resolve(events)


@pytest.mark.parametrize('version,declared', [(7,None),(8,None),(8,True),(8,2),(8,3)])
def test_atomic_input_requires_its_explicit_capability(version,declared):
    with pytest.raises(ValueError):atomic_hp_resolutions(prefix(),version,declared)


def test_no_cross_read_event_cache_can_supply_a_missing_hit_or_commit():
    events=prefix()
    with pytest.raises(ValueError):resolve(events[:2])
    with pytest.raises(ValueError):resolve(events[2:])
    assert resolve(events)=={1:7,2:5}
    assert resolve(events)=={1:7,2:5}


def test_duplicate_raw_replay_is_not_another_hp_application():
    events=prefix()
    assert resolve([events[0],deepcopy(events[0]),*events[1:]])=={1:7,2:5}


def test_open_roots_are_bounded():
    events=[]
    for index in range(9):
        e=deepcopy(prefix()[0]);e['sequence']=index+1
        e['proof']['atomic_hp_pending'].update(root_frame_id=index+1,frame_id=index+1)
        events.append(e)
    with pytest.raises(ValueError,match='bounds'):resolve(events)


def test_normalization_adopts_only_hp_and_keeps_shield_nominal_and_completion_unknown():
    events=prefix();raw=deepcopy(events[0]);r=resolve(events)
    value=event_processing_payload(events[0],atomic_hp=r)
    assert value['amount']==7 and value['settlement_complete'] is False
    assert value['shield_absorbed'] is None and value.get('nominal_amount') is None
    assert events[0]==raw


def test_pending_hit_cannot_be_normalized_without_its_canonical_receipt():
    with pytest.raises(ValueError):event_processing_payload(prefix()[0])


def test_null_pending_marker_cannot_turn_a_v8_hit_into_a_legacy_hit():
    hit = prefix()[0]
    hit['proof']['atomic_hp_pending'] = None
    with pytest.raises(ValueError, match='invalid pending marker'):
        resolve([hit])
    with pytest.raises(ValueError, match='no validated canonical root receipt'):
        event_processing_payload(hit)


def test_huge_json_integer_is_a_protocol_rejection_not_an_overflow_exception():
    events=prefix()
    events[-1]['proof']['atomic_hp_commit']['targets'][0]['total_hp_debit']=10**400
    with pytest.raises(ValueError,match='invalid target number'):resolve(events)
