"""Owned production callbacks expose the narrow v4 shield/pair coupling.

The shared input fixture is extended in memory with real formula callbacks;
production JavaScript and existing fixtures are never edited. This is an owned
counterexample, not an additional live-game observation.
"""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_hp_provenance, atomic_settlement_resolutions
from event_probe import event_processing_payload
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_multiplayer_native_context import consume, context, member, player


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = r"""
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {createRequire}=require('node:module');
const {createHash}=require('node:crypto');
const filename=path.resolve('tests/event_probe_atomic_shield_copy_fixture.js');
const raw=fs.readFileSync(filename,'utf8');
const digest=text=>createHash('sha256').update(text).digest('hex');
const marker=' const mod=f.modifier(source,target,40,0,2),root=';
if(raw.split(marker).length!==2)throw Error('fixture insertion point changed');
const skill=kind=>`\n vm.runInContext("record('char_4082_qiubai','${kind}',1,time(),"+
 "{method:'Character.${kind==='skill_start'?'OnSkillCastSucceed':'OnSkillFinish'}'},"+
 "{skill_key:'shield-pair-skill',source_instance_uid:10},301)",f.context);\n`;
const returnMarker=' apply.onLeave.call(root);';
if(raw.indexOf(returnMarker)<raw.indexOf(marker)||raw.indexOf(returnMarker)>raw.indexOf('function capacity('))
 throw Error('fixture return point changed');
const reports={};
for(const platform of ['native_pc','mumu','owned']){
 for(const before of [20,80,null]){
  const formula=before===null?'':`
 f.installSyntheticMitigation();
 const formulaPlan=f.context.syntheticMitigationPlan,attack=f.alloc();
 f.write(attack.add(formulaPlan.damageType),2);
 const formulaOuter=f.hookAt(formulaPlan.outer),formulaFinal=f.hookAt(formulaPlan.final);
 const formulaA={threadId:1},formulaB={threadId:1};
 formulaOuter.onEnter.call(formulaA,[target,source,f.ptr(1),f.ptr(0),attack]);
 formulaFinal.onEnter.call(formulaB,[attack]);
 formulaFinal.onLeave.call(formulaB,f.ptr(fixed(${before})));
 formulaOuter.onLeave.call(formulaA,f.ptr(fixed(40)));
`;
  const input=raw.replace(marker,skill('skill_start')+formula+marker)
    .replace(returnMarker,returnMarker+skill('skill_end')),module={exports:{}};
  const wrapper=vm.runInThisContext('(function(require,module,exports,__filename,__dirname){'+input+'\n})',
    {filename:filename+'#owned-formula-input'});
  wrapper(createRequire(filename),module,module.exports,filename,path.dirname(filename));
  reports[platform+':'+before]=module.exports.run('partial',
    {platform:platform==='mumu'?'mumu':'native_pc',owned:platform==='owned'});
 }
}
if(digest(fs.readFileSync(filename,'utf8'))!==digest(raw))throw Error('shared fixture changed');
const componentFilename=path.resolve('tests/event_probe_component_fixture.js');
const componentRaw=fs.readFileSync(componentFilename,'utf8');
const beforeMarker="const formulaBefore = mode === 'healing_write' ? 200 : 80;";
if(componentRaw.split(beforeMarker).length!==2)throw Error('formula control input changed');
const componentInput=componentRaw.replace(beforeMarker,
  "const formulaBefore = mode === 'healing_write' ? 200 : 20;");
for(const platform of ['native_pc','mumu','owned']){
 const module={exports:{}},wrapper=vm.runInThisContext(
  '(function(require,module,exports,__filename,__dirname){'+componentInput+'\n})',
  {filename:componentFilename+'#owned-amplification-input'});
 wrapper(createRequire(componentFilename),module,module.exports,componentFilename,path.dirname(componentFilename));
 const options={platform:platform==='mumu'?'mumu':'native_pc',owned:platform==='owned'};
 reports[platform+':unshielded_amp']=module.exports.run('formula_gap',options);
 reports[platform+':contradictory_budget']=module.exports.run('nominal_below_hp_shield',options);
}
if(digest(fs.readFileSync(componentFilename,'utf8'))!==digest(componentRaw))throw Error('component fixture changed');
process.stdout.write(JSON.stringify({shared_input_sha256:digest(raw),reports}));
"""


@pytest.fixture(scope='module')
def owned_reports():
    result = subprocess.run(['node','-e',SCRIPT],cwd=ROOT,text=True,encoding='utf-8',
                            capture_output=True,timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)['reports']


def resolve(report):
    before = deepcopy(report['events'])
    hp, components = atomic_settlement_resolutions(report['events'],8,4)
    assert report['events'] == before
    return hp,next(iter(components.values()))


def root_decision(report):
    hp,components = atomic_settlement_resolutions(report['events'],8,4)
    body = next(event['proof']['atomic_hp_commit'] for event in report['events'] if event['kind']=='atomic_hp_commit')
    root = next(frame for frame in body['frames'] if frame['frame_id']==body['root_frame_id'])
    return hp[root['event_sequence']],components[root['event_sequence']]


@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
def test_owned_amplifying_formula_does_not_destroy_the_closed_shield_or_hp(owned_reports,platform):
    report = owned_reports[platform+':20']
    hp, decision = resolve(report)
    assert list(hp.values()) == [30]
    assert decision.shield == 10 and decision.terminal == 'alive'
    assert report['mark']['atomic_shield_copy_diagnostics']['linked_layers'] == 1
    if platform=='owned':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])


@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
def test_desired_narrow_fix_keeps_proven_shield_nominal_when_pair_direction_is_ineligible(owned_reports,platform):
    _, decision = resolve(owned_reports[platform+':20'])
    assert decision.nominal == 40 and decision.mitigation is None


@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
def test_existing_valid_pair_and_formula_absence_are_independent_controls(owned_reports,platform):
    _, matched = resolve(owned_reports[platform+':80'])
    _, absent = resolve(owned_reports[platform+':null'])
    assert matched.nominal == absent.nominal == 40
    assert matched.mitigation == (80,40) and absent.mitigation is None


@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
def test_current_v4_wire_already_accepts_owned_shield_nominal_without_a_pair(owned_reports,platform):
    # This is only a schema counterfactual on an owned synthetic record. It is
    # not a producer fix, reconstructed live fact, or change to the raw report.
    original = owned_reports[platform+':20']; events = deepcopy(original['events'])
    fact = next(event['proof']['atomic_hp_commit'] for event in events if event['kind']=='atomic_hp_commit')['components'][0]
    layer, = fact['shield_layers']
    assert layer['incoming'] == 40 and layer['absorbed'] == 10
    fact['nominal'] = dict(method='shield_incoming',amount=layer['incoming'],cancel_reason=0)
    fact['mitigation'] = None
    hp, decisions = atomic_settlement_resolutions(events,8,4)
    decision, = decisions.values()
    assert list(hp.values()) == [30]
    assert decision.nominal == 40 and decision.shield == 10 and decision.mitigation is None
    assert next(iter(resolve(original)[0].values())) == 30
    counterfactual = deepcopy(original); counterfactual['events'] = events
    _,_,capture,_ = ordinary(counterfactual,'mumu' if platform=='mumu' else 'native_pc')
    assert_recovered_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'])


@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
def test_unshielded_formula_amplification_keeps_the_strict_v4_pair_requirement(owned_reports,platform):
    report = owned_reports[platform+':unshielded_amp']
    hp,decision = root_decision(report)
    assert report['inputs']['formula_before'] == 20 and report['inputs']['nominal'] == 40
    assert hp == 30 and decision.nominal is decision.mitigation is None
    assert decision.shield in (None,0)
    assert report['mark']['atomic_hp_settlement_version'] == 4


@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
def test_owned_shield_incoming_cannot_survive_a_contradictory_effective_amount_budget(owned_reports,platform):
    hp,decision = root_decision(owned_reports[platform+':contradictory_budget'])
    assert hp == 40 and decision.shield == 10
    assert decision.nominal is decision.mitigation is None


def assert_recovered_lane(lane):
    assert lane['known_hp_damage'] == 30 and lane['known_shield_damage'] == 10
    assert lane['observed_damage'] == 40 and lane['nominal_hits'] == lane['observed_hits'] == 1
    assert lane['observed_skill_damage'] == lane['observed_skill_damage_effective'] == 40
    assert lane['observed_non_skill_damage'] == lane['observed_non_skill_damage_effective'] == 0
    assert lane['mitigation_matched_hits'] == 0
    assert lane['observed_mitigation_before'] is lane['observed_mitigation_after'] is None
    assert lane['complete'] is False and lane['unverified_hits'] == 1
    assert lane['observed_overkill_damage'] == 0 and lane['hp_evidence']['canonical_hits'] == 1


@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
def test_recovered_nominal_reaches_the_original_skill_without_clearing_whole_unknown(owned_reports,platform):
    report = owned_reports[platform+':20']
    _,observer,capture,records = ordinary(report,'mumu' if platform=='mumu' else 'native_pc')
    raw = deepcopy(records)
    assert_recovered_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'])
    assert observer.acknowledged == report['mark']['sequence']
    assert records == raw


def test_recovered_nominal_and_skill_roundtrip_destroy_ack_history_and_observation_replay(owned_reports,tmp_path):
    result = terminal_history_roundtrip(owned_reports['native_pc:20'],tmp_path)
    assert_recovered_lane(result['rows'][ROOT_CID]['settled_damage'])


@pytest.mark.parametrize('mode',['all','local'])
@pytest.mark.parametrize('owner',[1,3])
def test_recovered_nominal_stays_with_the_exact_native_player_and_role(owned_reports,mode,owner):
    report = owned_reports['native_pc:20']; records = deepcopy(report['events'])
    identity = records[0]['native_autochess_scope']
    for event in records:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [member(owner,uid=301,cid=ROOT_CID),member(3 if owner==1 else 1,uid=999,cid=ROOT_CID)]
    native = lambda when: dict(context(when,root=identity['scope_key'],phase=identity['phase'],
        native_round=identity['round'],members=members),collection_mode=mode)
    meter = MultiplayerBattleStatistics()
    consume(meter,0,native=native(0),quality=quality(report))
    result = consume(meter,1,records,native=native(1),quality=quality(report))
    actors = {(index,row['actor_uid']):row['ledger'] for index in (1,2,3,4)
              for row in player(result,index)['actor_ledgers']}
    if mode=='all' or owner==3:
        assert_recovered_lane(actors[owner,301])
    else:
        assert all(not lane['known_hp_damage'] for key,lane in actors.items() if key[1]==301)
    assert all(lane['observed_hits']==0 for key,lane in actors.items() if key[1]==999)
    assert consume(meter,1,records,native=native(1),quality=quality(report)) == result


def test_world_accepts_recovered_nominal_without_adding_player_money(owned_reports,monkeypatch):
    report = owned_reports['native_pc:20']; raw = deepcopy(report['events'])
    _,_,capture,_ = ordinary(report,'native_pc'); adapter = capture.adapter; stats = adapter.statistics
    stats.advance(1); identity = report['events'][0]['native_autochess_scope']
    adapter._events_only = True
    adapter._world_context = context(1,root=identity['scope_key'],phase=identity['phase'],
        native_round=identity['round'],members=[member(3,uid=301,cid=ROOT_CID)])
    adapter._world_previous_context = None
    adapter._world_actor_lookup = adapter._world_previous_actor_lookup = None
    adapter._world_identity = (identity['scope_key'],identity['phase'],identity['round'])
    observed = []; original = stats.record_damage_settlement
    def receive(*args,**kwargs):
        observed.append((kwargs['world_only'],kwargs['damage_components'].nominal,
                         kwargs['damage_components'].mitigation))
        return original(*args,**kwargs)
    monkeypatch.setattr(stats,'record_damage_settlement',receive)
    hp,components = atomic_settlement_resolutions(report['events'],8,4)
    for event in report['events']:
        adapter.accept_event(atomic_hp_provenance(event,hp),components.get(event['sequence']),
            session=stats.session,replay_record=event,**event_processing_payload(event,atomic_hp=hp))
    assert observed == [(True,40,None)]
    assert not stats.settled and not stats.settled_boss
    assert sum(row['amount'] for row in stats.result()['enemy_damage']['by_uid'].values()) == 30
    assert adapter.event_stream.sequence == report['mark']['sequence']
    assert report['events'] == raw
