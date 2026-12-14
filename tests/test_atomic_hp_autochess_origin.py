"""Existing zero-origin authority also carries the explicit v8 capability."""
from copy import deepcopy
import pytest

from autochess_context import normalize_native_autochess
from event_capture import LiveEventCapture, source_attribution_batch
from event_probe import verified_autochess_round_start
from multiplayer_battle import MultiplayerBattleStatistics
from roster import RosterSnapshot
from test_atomic_hp_protocol import prefix
from test_event_probe_round_start_contract import inputs


@pytest.mark.parametrize('platform',['native_pc','android'])
@pytest.mark.parametrize('capability',[1,2,3,4])
def test_v8_retained_zero_origin_reaches_both_world_and_player_owners(platform,capability):
    records=prefix()
    for e in records:
        e['sequence']+=41
        if e['kind']=='damage_settlement':e['source']='char_zero';e['source_character_uid']=301
    body=records[-1]['proof']['atomic_hp_commit']
    if capability in (2, 3, 4):
        body.update(version=capability, intervals=[])
    if capability == 4:
        body.update(components=[], component_omitted=0)
    for node in body['frames']:
        node['event_sequence']+=41;node['source']='char_zero';node['source_character_uid']=301
    sample,drained,mark=inputs(platform,events=records)
    mark['native_autochess_context']['memberships'][0]['cid']='char_zero'
    sample['autochess_context']=normalize_native_autochess(mark['native_autochess_context'],
        expected_frame=30,expected_game_time=1,expected_scope_key=mark['native_autochess_context']['scope_key'])
    for envelope in (drained,mark,drained['autochess_round_start']['quality']):
        envelope.update(partial_damage_version=8,atomic_hp_settlement_version=capability)
    raw_scope=drained['autochess_round_start']['native_autochess_context']
    for e in records:
        e['native_autochess_scope']={k:deepcopy(raw_scope[k]) for k in (
            'protocol_version','status','verified_same_frame','scope_key','phase','round','collection_mode')}
        e['native_autochess_scope'].update(frame=30,game_time=1)
    drained['autochess_round_start_events']=records
    before=deepcopy((sample,drained,mark))
    zero,opening,empty,replay=verified_autochess_round_start(sample,drained,mark)
    assert empty['partial_damage_version']==replay['partial_damage_version']==8
    assert empty['atomic_hp_settlement_version']==replay['atomic_hp_settlement_version']==capability
    cap=LiveEventCapture(None)
    for value,watermark,batch,fence in [(zero,41,empty,opening),(sample,44,replay,mark)]:
        roster=RosterSnapshot(value['frame'])
        cap.adapter.update(value,roster,**source_attribution_batch(batch,cap.adapter.event_stream.sequence
            if cap.adapter.event_stream else watermark,watermark,sample=value,mark=fence))
        result=cap.ingest(value,roster,watermark,batch,mark=fence)
    assert result['enemy_damage']['by_uid']['501']['amount']==12
    assert cap.adapter.event_stream.sequence==44
    meter=MultiplayerBattleStatistics()
    meter.consume(zero,RosterSnapshot(0),41,empty,mark=opening)
    meter.consume(sample,RosterSnapshot(30),44,replay,mark=mark)
    assert sum(a['ledger']['known_hp_damage'] for p in meter.result()['players'] for a in p['actor_ledgers'])==12
    assert (sample,drained,mark)==before
