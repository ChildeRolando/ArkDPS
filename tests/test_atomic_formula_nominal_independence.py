"""Explicit formula-result certificates through actual callbacks and consumers.

Native inputs are owned fixtures. New declarations are never applied to frozen
old observations, and a nominal result never clears whole-hit unknowns.
"""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_hp_provenance, atomic_settlement_resolutions
from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_capture import LiveEventCapture
from event_probe import MUMU_CONTRACT, NATIVE_PC_CONTRACT, event_processing_payload
from multiplayer_battle import MultiplayerBattleStatistics
from roster import CharacterEntry, RosterSnapshot
from test_event_probe_parity import BoundedObserver
from test_multiplayer_native_context import consume, context, member, player
from test_native_pc_terminal_tail import owned_battle


ROOT = Path(__file__).resolve().parents[1]
ROOT_CID = 'char_4082_qiubai'
CHILD_CID = 'char_1040_blaze2'
POSITIVES = ('ordinary','amplified','missing_before','before_type')
NEGATIVES = ('no_formula','formula_ambiguous','entry_mismatch','closing_remainder',
    'final_bit_mismatch','formula_source_uid','formula_target_uid','reused_source_uid',
    'reused_target_uid','source_uid','target_uid','formula_type','return_type',
    'cancel','optional_read','wrong_return_lease','flags','optional_pair_below_hp')
ENVIRONMENTS = ('native_pc','mumu','owned')


@pytest.fixture(scope='module')
def reports():
    script = """
const {run}=require('./tests/event_probe_formula_nominal_fixture.js');
const modes=JSON.parse(process.argv[1]),result={};
for(const environment of ['native_pc','mumu','owned']){
 const options={platform:environment==='mumu'?'mumu':'native_pc',owned:environment==='owned'};
 for(const mode of modes)result[environment+':'+mode]=run(mode,options);
 result[environment+':v4_ordinary']=run('ordinary',{...options,newFlag:false});
 result[environment+':v4_amplified']=run('amplified',{...options,newFlag:false});
 result[environment+':legacy']=run('ordinary',{...options,main:false,newFlag:true});
}
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(['node','-e',script,json.dumps(POSITIVES+NEGATIVES+('optional_pair','legacy_ambiguous'))],cwd=ROOT,
        capture_output=True,text=True,encoding='utf-8',timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def quality(report):
    batch = report['batch']
    assert batch['partial_damage_version'] == 8
    assert batch['atomic_hp_settlement_version'] in (4,5)
    fields = ('quality_contract_version','source_attribution_version','partial_damage_version',
        'enemy_damage_ready','enemy_damage_unknown','damage_unknown','engagement_unknown',
        'shield_unknown','skill_unknown','mitigation_ready','mitigation_unknown',
        'unknown_sources','engagement_unknown_sources','atomic_hp_settlement_version')
    return {key:deepcopy(batch[key]) for key in fields if key in batch}


def ordinary(report,platform):
    """Same production capture as the v4 helper, with an explicit v5 declaration."""
    identities = {event['source']:event['source_character_uid'] for event in report['events']
                  if event['kind']=='damage_settlement'}
    class Collector:
        session='formula-nominal-owned'; frame=0; game_time=0
        def read(self):
            return dict(session=self.session,native_session=self.session,state=2,frame=self.frame,
                game_time=self.game_time,battle_metadata=dict(platform=platform,source_build='synthetic-build'),
                rows=[dict(id=cid,damage=2000 if self.frame else 0,healing=0,
                    physical=0,arts=0,true=0,elemental=0) for cid in identities])
        def read_roster(self):
            return RosterSnapshot(self.frame,tuple(CharacterEntry(cid,uid,False,False,None,None,0)
                for cid,uid in identities.items()),frozenset(identities.values()) if self.frame else frozenset(),True,0)
    collector = Collector(); declared = quality(report)
    observer = BoundedObserver(collector,MUMU_CONTRACT if platform=='mumu' else NATIVE_PC_CONTRACT,declared)
    mark = observer.mark
    observer.mark = lambda: dict(mark(),partial_damage_version=8,
        atomic_hp_settlement_version=declared['atomic_hp_settlement_version'])
    capture = LiveEventCapture(collector,observer); capture.sample()
    records = deepcopy(report['events'])
    for event in records:
        event.pop('native_autochess_scope',None)
    collector.frame = report['mark']['frame']; collector.game_time = report['mark']['game_time']
    observer.records = records; observer.sequence = report['mark']['sequence']
    return observer,capture,records


def resolve(report):
    raw = deepcopy(report['events'])
    hp,components = atomic_settlement_resolutions(report['events'],report['mark']['partial_damage_version'],
        report['mark']['atomic_hp_settlement_version'])
    assert report['events'] == raw
    return hp,components


def root_fact(report):
    for event in report['events']:
        if event['kind']!='atomic_hp_commit':
            continue
        body = event['proof']['atomic_hp_commit']
        root = next(frame for frame in body['frames'] if frame['frame_id']==body['root_frame_id'])
        fact = next((value for value in body['components'] if value['frame_id']==root['frame_id']),None)
        return body,root,fact
    return None,None,None


def assert_root_lane(lane,mode):
    assert lane['known_hp_damage'] == 30 and lane['known_shield_damage'] == 0
    assert lane['observed_hits'] == lane['nominal_hits'] == 1 and lane['observed_damage'] == 40
    assert lane['observed_skill_damage'] == 40 and lane['observed_skill_damage_effective'] == 30
    assert lane['observed_non_skill_damage'] == lane['observed_non_skill_damage_effective'] == 0
    assert lane['complete'] is False and lane['unverified_hits'] == 1
    assert lane['hp_evidence']['canonical_hits'] == 1
    assert lane['observed_overkill_damage'] == 0
    assert lane['mitigation_matched_hits'] == int(mode=='ordinary')
    assert lane['observed_mitigation_before'] == (80 if mode=='ordinary' else None)
    assert lane['observed_mitigation_after'] == (40 if mode=='ordinary' else None)


@pytest.mark.parametrize('environment',ENVIRONMENTS)
@pytest.mark.parametrize('mode',POSITIVES)
def test_owned_formula_result_is_independent_of_pair_direction_or_missing_before(reports,environment,mode):
    report = reports[environment+':'+mode]
    assert report['mark']['atomic_hp_settlement_version'] == report['batch']['atomic_hp_settlement_version'] == 5
    hp,components = resolve(report); body,root,fact = root_fact(report)
    hit = next(event for event in report['events'] if event['sequence']==root['event_sequence'])
    assert body['version'] == 5 and fact['version'] == 2
    nominal = fact['nominal']; match = nominal['match']
    assert nominal['method'] == 'formula_matched_result' and nominal['amount'] == 40 and nominal['cancel_reason'] == 0
    assert match['formula_bits'] == match['entry_bits'] == match['return_bits'] == str(40*(1<<32))
    assert match['source_instance_uid'] == hit['source_instance_uid'] == 10
    assert match['target_uid'] == hit['target_uid'] == '501'
    assert match['damage_type'] == hit['damage_type'] == 1
    assert hp[hit['sequence']] == 30 and components[hit['sequence']].nominal == 40
    assert components[hit['sequence']].mitigation == ((80,40) if mode=='ordinary' else None)
    assert hit['settlement_complete'] is False and hit.get('nominal_amount') is None
    if environment=='owned':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])


@pytest.mark.parametrize('environment',ENVIRONMENTS)
@pytest.mark.parametrize('mode',NEGATIVES)
def test_missing_or_conflicting_formula_identity_raw_or_return_never_grants_nominal(reports,environment,mode):
    report = reports[environment+':'+mode]
    _,components = resolve(report)
    assert all(value.nominal is None for value in components.values())
    assert not any(fact.get('nominal',{}).get('method')=='formula_matched_result'
        for event in report['events'] if event['kind']=='atomic_hp_commit'
        for fact in event['proof']['atomic_hp_commit']['components'] if fact.get('nominal'))
    if mode=='final_bit_mismatch':
        assert report['inputs']['formula_bits'] != report['inputs']['return_bits']
        assert int(report['inputs']['formula_bits'])/(1<<32) == int(report['inputs']['return_bits'])/(1<<32)


@pytest.mark.parametrize('environment',ENVIRONMENTS)
def test_legacy_output_ambiguity_keeps_its_unknown_without_erasing_the_v5_match(reports,environment):
    report = reports[environment+':legacy_ambiguous']
    hp,components = resolve(report); _,root,fact = root_fact(report)
    decision = components[root['event_sequence']]
    assert hp[root['event_sequence']] == 30
    assert decision.nominal == 40 and decision.mitigation is None
    assert fact['nominal']['method'] == 'formula_matched_result'
    assert fact['nominal']['match']['formula_bits'] == str(40*(1<<32))
    hit = next(event for event in report['events'] if event['sequence']==root['event_sequence'])
    assert hit['settlement_complete'] is False and hit.get('nominal_amount') is None
    observer,capture,records = ordinary(report,'mumu' if environment=='mumu' else 'native_pc')
    raw = deepcopy(records)
    assert_root_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'],'legacy_ambiguous')
    assert observer.acknowledged == report['mark']['sequence'] and records == raw


@pytest.mark.parametrize('environment',ENVIRONMENTS)
def test_explicit_feature_opt_in_preserves_old_v4_and_requires_main(reports,environment):
    normal = reports[environment+':v4_ordinary']; amplified = reports[environment+':v4_amplified']
    for report in (normal,amplified):
        assert report['mark']['atomic_hp_settlement_version'] == 4
        body,_,_ = root_fact(report)
        assert body['version'] == 4 and all(fact['version']==1 for fact in body['components'])
    _,root,_ = root_fact(normal)
    assert resolve(normal)[1][root['event_sequence']].nominal == 40
    _,root,_ = root_fact(amplified)
    assert resolve(amplified)[1][root['event_sequence']].nominal is None
    legacy = reports[environment+':legacy']
    assert legacy['mark']['partial_damage_version'] == 7
    assert 'atomic_hp_settlement_version' not in legacy['mark']
    assert not any(event['kind']=='atomic_hp_commit' for event in legacy['events'])


@pytest.mark.parametrize('environment',ENVIRONMENTS)
def test_optional_pair_failure_preserves_the_separately_matched_nominal(reports,environment):
    report = reports[environment+':optional_pair']
    hp,components = resolve(report); _,root,fact = root_fact(report)
    assert hp[root['event_sequence']] == 30
    assert fact['nominal']['method']=='formula_matched_result'
    assert components[root['event_sequence']].nominal==40
    assert components[root['event_sequence']].mitigation is None
    observer,capture,records = ordinary(report,'mumu' if environment=='mumu' else 'native_pc')
    raw = deepcopy(records)
    assert_root_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'],'optional_pair')
    assert observer.acknowledged == report['mark']['sequence'] and records==raw


@pytest.mark.parametrize('environment',ENVIRONMENTS)
def test_missing_return_lease_keeps_hp_and_terminal_but_cannot_authorize_nominal(reports,environment):
    report = reports[environment+':wrong_return_lease']
    hp,components = resolve(report); _,root,_ = root_fact(report)
    assert hp[root['event_sequence']] == 30
    decision = components[root['event_sequence']]
    assert decision.nominal is decision.mitigation is None and decision.terminal=='alive'
    _,capture,_ = ordinary(report,'mumu' if environment=='mumu' else 'native_pc')
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert lane['known_hp_damage']==30 and lane['observed_damage'] is None
    assert lane['complete'] is False and lane['unverified_hits']==1 and lane['observed_overkill_damage']==0


@pytest.mark.parametrize('environment',ENVIRONMENTS)
def test_changed_target_flags_leave_the_root_unbound_instead_of_guessing_an_original_hit(reports,environment):
    report = reports[environment+':flags']
    resolve(report); _,root,fact = root_fact(report)
    assert report['mark']['error'] is None and report['mark']['unbound_hp_frames']==1
    assert root['event_sequence'] is None and root['hp_loss']==30 and fact is None
    assert not any(event['kind']=='damage_settlement' and event.get('source')==ROOT_CID for event in report['events'])


@pytest.mark.parametrize('environment',ENVIRONMENTS)
def test_optional_pair_exception_cannot_skip_the_known_hp_nominal_budget(reports,environment):
    report = reports[environment+':optional_pair_below_hp']
    hp,components = resolve(report); _,root,_ = root_fact(report)
    assert report['inputs']['nominal']==20 and hp[root['event_sequence']]==30
    decision = components[root['event_sequence']]
    assert decision.nominal is decision.mitigation is None and decision.terminal=='alive'
    _,capture,_ = ordinary(report,'mumu' if environment=='mumu' else 'native_pc')
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert lane['known_hp_damage']==30 and lane['observed_damage'] is None and lane['nominal_hits']==0
    assert lane['complete'] is False and lane['unverified_hits']==1


@pytest.mark.parametrize('environment',ENVIRONMENTS)
@pytest.mark.parametrize('mode',POSITIVES)
def test_new_nominal_drives_the_original_skill_business_amount_and_ack(reports,environment,mode):
    report = reports[environment+':'+mode]
    observer,capture,records = ordinary(report,'mumu' if environment=='mumu' else 'native_pc')
    raw = deepcopy(records); result = capture.sample()
    assert_root_lane(result['rows'][ROOT_CID]['settled_damage'],mode)
    assert result['rows'][CHILD_CID]['settled_damage']['known_hp_damage'] == 5
    assert observer.acknowledged == report['mark']['sequence']
    assert capture.sample() == result and records == raw


def history_roundtrip(report,tmp_path):
    collector,runtime,observer,records,calls,closed = owned_battle(atomic_hp_version=5)
    request = observer._pipe.request; declared = quality(report)
    def declared_request(operation,**arguments):
        response = request(operation,**arguments)
        if operation in ('mark','read','terminal_read'):
            response.update(declared)
        return response
    observer._pipe.request = declared_request
    collector.advance(time=0.,frame=0,damage=0.)
    collector.sample['rows'] = [dict(collector.sample['rows'][0],id=cid,name=cid) for cid in (ROOT_CID,CHILD_CID)]
    collector.roster = replace(collector.roster,
        entries=tuple(CharacterEntry(cid,uid,False,False,None,None,0) for cid,uid in ((ROOT_CID,301),(CHILD_CID,101))),
        present_unique_ids=frozenset({301,101}),local_player_side=0)
    observations = []; runtime.record = observations.append
    runtime.poll(collector,observer)
    collector.advance(time=1.,frame=30,damage=0.); collector.lifecycle['state'] = 3
    assert runtime.poll(collector,observer).kind == 'terminal'
    assert runtime.sessions.capture.terminal_pending
    records.extend(deepcopy(report['events']))
    for event in records:
        event.pop('native_autochess_scope',None)
    raw = deepcopy(records); closed[0] = True; collector.lifecycle['battle'] = None
    end = runtime.poll(collector,observer)
    assert end.events['drain']['events'] == raw and records == raw
    assert end.events['terminal_raw_mark']['atomic_hp_settlement_version'] == 5
    assert [call for call in calls if call[0]=='ack'] == [('ack',len(records))]
    archive, = runtime.sessions.pop_archives()
    assert archive['event_status']=='finished' and archive['metadata']['terminal_ack_status']=='confirmed'
    saved = BattleRecord.from_archive(archive); history = BattleHistory(tmp_path)
    assert history.save(saved).written
    persisted, = BattleHistory(tmp_path).get(saved.battle_id).records
    assert persisted.statistics == saved.statistics
    replay = BattleSessions(end.feed)
    for observed in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(observed),default=sorted))))
    replayed, = replay.pop_archives()
    assert replayed['statistics'] == archive['statistics'] and replayed['event_status']=='finished'
    return persisted.statistics


@pytest.mark.parametrize('mode',POSITIVES)
def test_new_nominal_and_unknown_pair_roundtrip_destroy_history_and_raw_replay(reports,tmp_path,mode):
    result = history_roundtrip(reports['owned:'+mode],tmp_path)
    assert_root_lane(result['rows'][ROOT_CID]['settled_damage'],mode)


@pytest.mark.parametrize('mode',['all','local'])
@pytest.mark.parametrize('owner',[1,3])
@pytest.mark.parametrize('formula_mode',POSITIVES)
def test_new_nominal_keeps_the_exact_player_role_and_skill_window(reports,mode,owner,formula_mode):
    report = reports['owned:'+formula_mode]; events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    for event in events:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [member(owner,uid=301,cid=ROOT_CID),member(3,uid=101,cid=CHILD_CID),
               member(3 if owner==1 else 1,uid=999,cid=ROOT_CID)]
    native = lambda when: dict(context(when,root=identity['scope_key'],phase=identity['phase'],
        native_round=identity['round'],members=members),collection_mode=mode)
    meter = MultiplayerBattleStatistics()
    consume(meter,0,native=native(0),quality=quality(report))
    result = consume(meter,1,events,native=native(1),quality=quality(report))
    actors = {(index,row['actor_uid']):row['ledger'] for index in (1,2,3,4)
              for row in player(result,index)['actor_ledgers']}
    if mode=='all' or owner==3:
        assert_root_lane(actors[owner,301],formula_mode)
    else:
        assert all(not value['known_hp_damage'] for key,value in actors.items() if key[1]==301)
    assert all(value['observed_hits']==0 for key,value in actors.items() if key[1]==999)
    assert consume(meter,1,events,native=native(1),quality=quality(report)) == result


@pytest.mark.parametrize('mode',POSITIVES)
def test_world_receives_the_new_nominal_without_player_money(reports,monkeypatch,mode):
    report = reports['owned:'+mode]; raw = deepcopy(report['events'])
    _,capture,_ = ordinary(report,'native_pc'); adapter = capture.adapter; stats = adapter.statistics
    stats.advance(1); identity = report['events'][0]['native_autochess_scope']
    adapter._events_only = True
    adapter._world_context = context(1,root=identity['scope_key'],phase=identity['phase'],native_round=identity['round'],
        members=[member(3,uid=301,cid=ROOT_CID),member(3,uid=101,cid=CHILD_CID)])
    adapter._world_previous_context = None
    adapter._world_actor_lookup = adapter._world_previous_actor_lookup = None
    adapter._world_identity = (identity['scope_key'],identity['phase'],identity['round'])
    observed = []; original = stats.record_damage_settlement
    def receive(*args,**kwargs):
        component = kwargs['damage_components']
        observed.append((kwargs['world_only'],args[4],component.nominal if component else None))
        return original(*args,**kwargs)
    monkeypatch.setattr(stats,'record_damage_settlement',receive)
    hp,components = resolve(report)
    for event in report['events']:
        adapter.accept_event(atomic_hp_provenance(event,hp),components.get(event['sequence']),
            session=stats.session,replay_record=event,**event_processing_payload(event,atomic_hp=hp))
    assert sorted(observed,key=lambda value:value[1]) == [(True,CHILD_CID,None),(True,ROOT_CID,40)]
    assert not stats.settled and not stats.settled_boss
    assert sum(value['amount'] for value in stats.result()['enemy_damage']['by_uid'].values()) == 35
    assert adapter.event_stream.sequence == report['mark']['sequence']
    assert report['events'] == raw
