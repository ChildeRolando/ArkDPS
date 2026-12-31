"""Real byref -> snapshot -> byvalue shield copies through producer and reader."""
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_hp_interval_integration import terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary
from test_atomic_hp_main_integration import quality
from test_multiplayer_native_context import consume, context, member, player
from copy import deepcopy

ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture(scope='module')
def produced():
    result=subprocess.run(['node','tests/event_probe_atomic_shield_copy_fixture.js'],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8',check=True,timeout=60)
    return json.loads(result.stdout)

@pytest.mark.parametrize('platform',['native_pc','mumu','owned'])
@pytest.mark.parametrize('case',['partial','full','quantized','no_assign','hidden_ui','source_null'])
def test_closed_snapshot_copy_uses_real_blackboard_and_original_modifier(produced,platform,case):
    report=produced[platform+':'+case]
    assert report['copies_distinct']
    assert report['mark']['atomic_shield_copy_ready'] is True
    hp,facts=atomic_settlement_resolutions(report['events'],8,4)
    proof,=facts.values()
    assert proof.nominal==40
    assert proof.shield==pytest.approx(report['inputs']['shield'],abs=.001)
    assert list(hp.values())==pytest.approx([report['inputs']['hp']],abs=.001)
    assert report['mark']['atomic_shield_copy_diagnostics']['linked_layers']==1
    _,_,capture,raw=ordinary(report,'mumu' if platform=='mumu' else 'native_pc')
    result=capture.sample()
    lane=result['rows']['char_4082_qiubai']['settled_damage']
    assert lane['observed_damage']==40
    assert lane['known_shield_damage']==pytest.approx(report['inputs']['shield'],abs=.001)
    if platform=='owned':
        assert report['replay']['late_live_reads']==0
        assert all(report['replay']['complete'])

@pytest.mark.parametrize('platform',['native_pc','mumu'])
@pytest.mark.parametrize('case',['writeback','snapshot_amount','snapshot_source','snapshot_buff','node_class','buff_uid','buff_source_changed','thread','nested_apply','overlap','nested_buff','missing_clock'])
def test_copy_without_its_own_closed_writeback_cannot_supply_shield(produced,platform,case):
    report=produced[platform+':'+case]
    hp,facts=atomic_settlement_resolutions(report['events'],8,4)
    assert sum(hp.values())==30
    # Retained legacy zero is not a new positive copied-layer authorization.
    assert all(proof.shield in (None,0) for proof in facts.values())
    diag=report['mark']['atomic_shield_copy_diagnostics']
    assert diag['skipped_unowned']>0 if case=='thread' else diag['rejections']>0

def test_diagnostics_are_bounded_and_do_not_authorize_a_fact(produced):
    for name,report in produced.items():
        if name=='legacy' or name.endswith(':layout'):
            continue
        diag=report['mark']['atomic_shield_copy_diagnostics']
        assert diag['pending_buff_windows']==int(name.endswith(':unclosed'))
        assert len(diag['samples'])<=16
        assert len(diag['reasons'])<=16
        assert all(set(sample)=={'reason','frame','game_time','target_uid','frame_id','incoming','before','after'}
                   for sample in diag['samples'])

@pytest.mark.parametrize('platform',['native_pc','mumu'])
def test_unclosed_buff_has_no_layer_authorization_and_keeps_hook_barrier_busy(produced,platform):
    report=produced[platform+':unclosed']
    assert report['mark']['active']==1
    assert report['mark']['active_hooks']==['Buff.OnTakeDamage']
    assert report['mark']['atomic_shield_copy_diagnostics']['pending_buff_windows']==1
    assert all(not fact['shield_layers'] for event in report['events'] if event['kind']=='atomic_hp_commit'
               for fact in event['proof']['atomic_hp_commit']['components'])

@pytest.mark.parametrize('kind',['friendly','owned_friendly','own_friendly','owned_own_friendly'])
def test_unowned_friendly_shield_keeps_legacy_absorption_and_does_not_fill_rejection_samples(produced,kind):
    report=produced[kind]
    diag=report['mark']['atomic_shield_copy_diagnostics']
    assert diag['skipped_unowned']==1 and diag['rejections']==0 and diag['samples']==[]
    events=[event for event in report['events'] if event['kind']=='shield_absorbed']
    assert len(events)==1 and events[0]['amount']==10
    assert events[0]['source']=='char_147_shining' and events[0]['source_character_uid']==301
    assert not any(event['kind']=='atomic_hp_commit' for event in report['events'])
    if report.get('replay'):
        assert report['replay']['late_live_reads']==0 and all(report['replay']['complete'])

@pytest.mark.parametrize('case',['partial','full','no_assign','hidden_ui','source_null','quantized'])
def test_copy_layer_survives_terminal_ack_history_and_raw_observation_replay(produced,tmp_path,case):
    report=produced['native_pc:'+case]
    result=terminal_history_roundtrip(report,tmp_path)
    lane=result['rows']['char_4082_qiubai']['settled_damage']
    assert lane['observed_damage']==40
    assert lane['known_shield_damage']==pytest.approx(report['inputs']['shield'],abs=.001)

@pytest.mark.parametrize('mode',['local','all'])
@pytest.mark.parametrize('owner',[1,3])
@pytest.mark.parametrize('case',['partial','full','hidden_ui','source_null'])
def test_copy_layer_keeps_player_uid_and_replay_identity(produced,mode,owner,case):
    report=produced['native_pc:'+case]
    records=deepcopy(report['events'])
    identity=records[0]['native_autochess_scope']
    for event in records:
        event['native_autochess_scope']['collection_mode']=mode
    members=[member(owner,uid=301,cid='char_4082_qiubai'),member(3,uid=101,cid='char_1040_blaze2'),
             member(3 if owner==1 else 1,uid=999,cid='char_4082_qiubai')]
    native=lambda when:dict(context(when,root=identity['scope_key'],phase=identity['phase'],
                                   native_round=identity['round'],members=members),collection_mode=mode)
    meter=MultiplayerBattleStatistics()
    consume(meter,0,native=native(0),quality=quality(report))
    result=consume(meter,1,records,native=native(1),quality=quality(report))
    actors={(index,row['actor_uid']):row['ledger'] for index in (1,2,3,4)
            for row in player(result,index)['actor_ledgers']}
    if mode=='all' or owner==3:
        lane=actors[owner,301]
        assert lane['observed_damage']==40
        assert lane['known_shield_damage']==report['inputs']['shield']
    else:
        assert not any(ledger['known_shield_damage'] for actor,ledger in actors.items() if actor[1]==301)
    assert all(ledger['observed_hits']==0 for actor,ledger in actors.items() if actor[1]==999)
    assert consume(meter,1,records,native=native(1),quality=quality(report))==result

@pytest.mark.parametrize('count,unicode,expected_shield',[(8192,False,8192),(8193,False,None),(8192,True,None)])
def test_bounded_copy_windows_keep_hp_when_layers_overflow_or_components_are_omitted(count,unicode,expected_shield):
    script="const {capacity}=require('./tests/event_probe_atomic_shield_copy_fixture.js');process.stdout.write(JSON.stringify(capacity(JSON.parse(process.argv[1]))));"
    report=json.loads(subprocess.run(['node','-e',script,json.dumps(dict(count=count,unicode=unicode))],cwd=ROOT,
                                    capture_output=True,text=True,encoding='utf-8',check=True,timeout=60).stdout)
    hp,facts=atomic_settlement_resolutions(report['events'],8,4)
    assert list(hp.values())==[5]
    assert report['mark']['atomic_shield_copy_diagnostics']['pending_buff_windows']==0
    assert report['mark']['atomic_shield_copy_diagnostics']['positive_layers']<=8192
    assert report['mark']['atomic_shield_copy_diagnostics']['linked_layers']<=8192
    if expected_shield is not None:
        proof,=facts.values()
        assert proof.shield==expected_shield and proof.nominal==10000
    else:
        assert not any(proof.shield for proof in facts.values())
    body=next(event['proof']['atomic_hp_commit'] for event in report['events'] if event['kind']=='atomic_hp_commit')
    assert body['complete'] is True
    assert body['component_omitted']==int(unicode)

def test_layout_is_verified_and_legacy_does_not_install_copy_bridge(produced):
    for platform in ['native_pc','mumu']:
        mark=produced[platform+':layout']['mark']
        assert mark['atomic_shield_copy_ready'] is False
        assert 'unsupported layout' in mark['atomic_shield_copy_error']
    assert 'atomic_shield_copy_ready' not in produced['legacy']['mark']
    assert produced['legacy']['execute_installed'] is False

def test_capture_plan_owns_the_full_return_clock_and_snapshot_geometry():
    script="""
// This isolated plan-geometry check has no configured source-reference plan.
const fs=require('fs'),vm=require('vm'),c=vm.createContext({nativeSourceReferenceMetadata:null,captureAbi:'win64-gp'});
const t=fs.readFileSync('event_probe_native_pc.js','utf8');vm.runInContext(t.slice(t.indexOf('function nativeCapturePlan(')),c);
const m={clock:{toString:()=> '0x1'},string_class:'0x2',classes:{},immutable_class_parents:true};
const make=(name,copy)=>c.nativeCapturePlan(name,{toString:()=> '0x3'},{...m,atomic_shield_copy:copy});
process.stdout.write(JSON.stringify([make('Buff.OnTakeDamage',false),make('Buff.OnTakeDamage',true),make('BlockDamage.Execute',true)]));
"""
    legacy,buff,execute=json.loads(subprocess.run(['node','-e',script],cwd=ROOT,capture_output=True,
                                                text=True,encoding='utf-8',check=True).stdout)
    assert legacy['arg_count']==1 and legacy['arg_mask']==1
    assert all(field.get('tier')=='publication' for field in legacy['fields'] if field['phase']=='leave')
    assert buff['arg_count']==2 and buff['arg_mask']==3
    assert all('tier' not in field for field in buff['fields'] if field['name'].startswith('clock_'))
    assert execute['profile']=='shield' and execute['arg_count']==4 and execute['arg_mask']==11
    for phase in ['entry','leave']:
        fields=[field for field in execute['fields'] if field['phase']==phase]
        assert any(field['name']=='shield.node' and field['root_index']==0 and field['offset']==0 for field in fields)
        assert any(field['name']=='shield.snapshot_buff' and field['root_index']==3 and field['offset']==0x10 for field in fields)
        assert {field['offset'] for field in fields if field['name']=='shield.modifier'}=={0x20,0x30,0x50,0x80,0x88,0x90}
