"""Owned final counter observations, optional rejection and exact history replay."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from roster import CharacterEntry, RosterSnapshot
from snapshot_adapter import BattleStatisticsAdapter
from terminal_counters import ROW_FIELDS, SCOPE_FIELDS, TerminalCounterResolution, terminal_counter_resolution
from test_native_pc_terminal_tail import owned_battle
from test_native_pc_terminal_binding import ROOTS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def producers():
    output = subprocess.run(['node', 'tests/native_terminal_counters_fixture.js'], cwd=ROOT,
        capture_output=True, encoding='utf-8', check=True, timeout=60)
    return json.loads(output.stdout)


def row(key='a', physical=50, arts=5, healing=7):
    return dict(id=key, physical=physical, arts=arts, true=0, healing=healing, elemental=0,
                damage=physical+arts, raw_output=-(physical+arts+healing))


def packet(fence, rows=None):
    return dict(version=1, method='BattleController.Destroy.leave',
                **{key:deepcopy(fence[key]) for key in SCOPE_FIELDS},
                rows=deepcopy(rows if rows is not None else [row()]), global_total=55, global_heal=7)


def bound():
    fence = dict(frame=30, game_time=10., sequence=3, epoch=12, active=0, damage_settlement_scope=2,
                 native_frame=30, native_fixed_time=str(10<<32), native_generation=7, native_process_pid=42,
                 native_stage_id='owned-stage', native_identity=deepcopy(ROOTS))
    fence['terminal_counter_snapshot'] = packet(fence)
    envelope = dict(partial_damage_version=8, atomic_hp_settlement_version=4, terminal_counter_snapshot_version=1,
                    terminal_boundary=deepcopy(fence))
    sample = dict(battle_metadata=dict(platform='native_pc',stage_id='owned-stage'))
    return sample, fence, deepcopy(envelope), deepcopy(envelope)


@pytest.mark.parametrize('case', ['valid','null_singleton'])
def test_producer_owned_leave_reads_fresh_float32_rows_and_never_reads_later(producers, case):
    report = producers[case]
    assert report['complete'] == [True,True] and report['late_live_reads'] == 0
    cert = report['boundary']['terminal_counter_snapshot']
    assert cert['rows'] == [row()]
    assert cert['global_total'] == 55 and cert['global_heal'] == 7
    assert cert['sequence'] == report['boundary']['sequence']
    assert cert['method'] == 'BattleController.Destroy.leave'


@pytest.mark.parametrize('case', ['replacement_singleton','cleared_logger','replaced_stats','negative_typed',
                                  'missing_counter','same_count_array','metadata_missing'])
def test_missing_or_contradictory_owned_counter_never_authorizes_a_snapshot(producers,case):
    report=producers[case]
    assert report['boundary'] is not None
    assert 'terminal_counter_snapshot' not in report['boundary']
    assert report['complete'] == [True,True] and report['late_live_reads'] == 0
    diagnostics=report['quality']['terminal_counter_diagnostics']
    assert diagnostics['attempts']==diagnostics['rejected']==1 and diagnostics['captured']==0
    assert 0<len(diagnostics['last_rejection'])<=160


def test_v7_has_no_extra_counter_plan_or_certificate():
    # Frozen from 9272b92, native_terminal_counters_fixture.run('valid', {main:false}).
    report=json.loads((ROOT/'tests/fixtures/terminal_counters_v7.json').read_bytes())
    assert 'terminal_counter_snapshot' not in report['boundary']
    assert not any(field['name'].startswith('terminal.counter_') for field in report['plan']['fields'])
    assert report['quality']=={}


def test_owned_zero_size_row_list_is_explicit_not_missing_evidence(producers):
    report=producers['empty_rows']
    assert report['boundary']['terminal_counter_snapshot']['rows']==[]
    assert report['quality']['terminal_counter_diagnostics']['captured']==1
    assert report['complete']==[True,True] and report['late_live_reads']==0


@pytest.mark.parametrize('state',['ready','missing'])
def test_optional_counter_metadata_closure_preserves_base_source_on_missing_layout(state):
    result=subprocess.run(['node','tests/native_pc_cold_metadata_fixture.js'],cwd=ROOT,capture_output=True,
        encoding='utf-8',check=True,timeout=30,env=dict(os.environ,ARKDPS_CAPTURE_TERMINAL_COUNTERS_METADATA=state))
    report=json.loads(result.stdout)
    assert report['metadata_ready'] is True
    assert report['terminal_counter_ready'] is (state=='ready')
    assert report['replay_live_reads']==report['replay_native_calls']==0
    if state=='missing':assert 0<len(report['terminal_counter_setup_rejection'])<=160


@pytest.mark.parametrize('envelope',[2,3])
@pytest.mark.parametrize('field,value',[('true',False),('physical',50.),('arts',True)])
def test_raw_and_drained_counter_mirrors_compare_nested_json_types(envelope,field,value):
    arguments=list(bound())
    arguments[envelope]['terminal_boundary']['terminal_counter_snapshot']['rows'][0][field]=value
    with pytest.raises(ValueError,match='publication changed'):
        terminal_counter_resolution(*arguments)


@pytest.mark.parametrize('platform,stage,context',[
    ('mumu','owned-stage',None),('native_pc','Activities/ACT3AUTOCHESS/level_m01',None),
    ('native_pc','Activities/act3autochess/level_m01',{}),('native_pc','owned-stage',{'enabled':True})])
def test_missing_autochess_context_never_certifies_cid_player_totals(platform,stage,context):
    sample,fence,raw,drained=bound()
    sample.update(battle_metadata=dict(platform=platform,stage_id=stage),autochess_context=context)
    fence['native_stage_id']=stage
    with pytest.raises(ValueError):terminal_counter_resolution(sample,fence,raw,drained)


def finish_with_counter(producers, mutate=None, *, include=True):
    current,runtime,observer,records,calls,closed=owned_battle(atomic_hp_version=4)
    current.sample['rows'][0]['healing']=0.
    observations=[]
    runtime.record=observations.append
    runtime.poll(current,observer)
    current.lifecycle['state']=3
    assert runtime.poll(current,observer).kind=='terminal'
    records.extend(dict(sequence=i,frame=30,game_time=10.,source='a',kind='skill_end',amount=1,
                        proof=dict(method='Character.OnSkillFinish')) for i in (1,2,3))
    source=producers['valid']['boundary']['terminal_counter_snapshot']
    request=observer._pipe.request
    def declared(operation,**arguments):
        result=request(operation,**arguments)
        if operation in ('mark','read','terminal_read'):result['terminal_counter_snapshot_version']=1
        if closed[0] and 'terminal_boundary' in result and include:
            fence=dict(result['terminal_boundary'],frame=30,game_time=10.,native_frame=30,
                       native_fixed_time=str(10<<32),native_generation=7,native_process_pid=42,
                       native_identity=deepcopy(ROOTS),native_stage_id='owned-stage')
            cert=packet(fence,source['rows'])
            if mutate:mutate(cert)
            fence['terminal_counter_snapshot']=cert
            result['terminal_boundary']=fence
        return result
    observer._pipe.request=declared
    old_sample=deepcopy(runtime.sessions.latest_sample)
    closed[0]=True;current.lifecycle['battle']=None
    final=runtime.poll(current,observer)
    archive,=runtime.sessions.pop_archives()
    return archive,final,runtime,observations,calls,old_sample


def test_real_counter_values_differing_from_cache_revise_once_and_roundtrip(producers,tmp_path):
    archive,final,runtime,observations,calls,old_sample=finish_with_counter(producers)
    assert old_sample['rows'][0]['damage']==0
    assert runtime.sessions.latest_sample==old_sample
    assert runtime.sessions.adapter.statistics.sources['a']['values']==dict(damage=55,healing=7)
    assert archive['statistics']['rows']['a']['damage']==55
    assert archive['metadata']['final_counter_status']=='verified_at_final_watermark'
    assert archive['metadata']['native_counter_watermark']['sequence']==3
    assert archive['metadata']['terminal_counter_source']=='BattleController.Destroy.leave'
    assert archive['metadata']['terminal_ack_status']=='confirmed'
    assert archive['event_status']=='finished'
    assert [item for item in calls if item[0]=='ack']==[('ack',3)]
    history=BattleHistory(tmp_path)
    saved=BattleRecord.from_archive(archive)
    assert history.save(saved).written
    restored,=BattleHistory(tmp_path).get(saved.battle_id).records
    assert restored.to_dict()==saved.to_dict()
    replay=BattleSessions(final.feed)
    for observation in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(observation),default=sorted))))
    restored_archive,=replay.pop_archives()
    assert restored_archive['statistics']==archive['statistics']
    # Acquisition records the observation before its later producer ACK.
    assert restored_archive['metadata']['terminal_ack_status']=='pending'
    assert {k:v for k,v in restored_archive['metadata'].items() if k!='terminal_ack_status'}=={
        k:v for k,v in archive['metadata'].items() if k!='terminal_ack_status'}


@pytest.mark.parametrize('mutate',[
    lambda c:c['rows'][0].update(physical=-1),
    lambda c:c['rows'][0].update(damage=999),
    lambda c:c['rows'].clear(),
    lambda c:c['rows'].append(dict(c['rows'][0])),
    lambda c:c.update(sequence=0),lambda c:c.update(global_total=float('inf')),
    lambda c:c['rows'][0].update(true=False),lambda c:c.update(version=True)])
def test_stable_invalid_optional_snapshot_keeps_valid_events_ack_and_unknown(producers,mutate):
    archive,_,runtime,_,calls,_=finish_with_counter(producers,mutate)
    assert archive['event_status']=='finished' and archive['metadata']['terminal_ack_status']=='confirmed'
    assert archive['metadata']['final_counter_status']=='unknown'
    assert archive['metadata']['native_counter_watermark']['sequence']==0
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==0
    assert runtime.sessions.adapter.event_stream.sequence==3
    assert [item for item in calls if item[0]=='ack']==[('ack',3)]
    assert 'terminal_counter_error' in archive['metadata']


def test_missing_certificate_keeps_skill_only_tail_native_snapshot_unknown(producers):
    archive,_,runtime,_,calls,_=finish_with_counter(producers,include=False)
    assert archive['metadata']['final_counter_status']=='unknown'
    assert 'terminal_counter_error' not in archive['metadata']
    assert runtime.sessions.adapter.statistics.sources['a']['values']['damage']==0
    assert [item for item in calls if item[0]=='ack']==[('ack',3)]


def test_actual_native_projection_guards_fresh_rows_and_same_count_array(producers,tmp_path):
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
               '-fuse-ld=lld','--rtlib=libgcc'] if clang.is_file() else
              [shutil.which('g++')] if shutil.which('g++') else None)
    if compiler is None:pytest.skip('owned native projection requires a C++ compiler')
    report=producers['valid'];plan=report['plan']
    fields=[field for field in plan['fields'] if field['name'].startswith('terminal.counter_')]
    assert len(fields)==6 and [f['guard_id'] for f in fields]==[5,6,4,4,6,5]
    lines=[f"constexpr std::uintptr_t stats_address={report['addresses']['stats']},container_address={report['addresses']['container']},pairs_address={report['addresses']['pairs']};",
           f"constexpr unsigned counter_role=3,counter_field={fields[2]['field_id']};",
           'void load(HookCapturePlan& p,Context& c,Memory& m){',
           'p.schema_version=1;p.max_bytes=1048576;p.max_reads=65536;p.arg_count=1;p.arg_mask=1;',
           f"p.field_count={len(fields)};p.projection_count={len(plan['projections'])};",
           f"c.entry_refs[0]={report['addresses']['controller']};c.entry_valid=1;c.globals[0]={plan['globals'][0]};c.globals_valid=1;"]
    for index,field in enumerate(fields):
        for key,value in field.items():
            if key in {'role','name'}:continue
            if key=='pointer_offsets':
                lines.append(f'p.fields[{index}].depth={len(value)};')
                lines.extend(f'p.fields[{index}].pointer_offsets[{j}]={offset};' for j,offset in enumerate(value));continue
            if key=='field_id':key='id'
            elif key=='guard_side':key,value='guard',f'Guard::{value}'
            elif key in {'phase','root','kind'}:value=f'{dict(phase="Phase",root="Root",kind="Kind")[key]}::{value}'
            elif isinstance(value,bool):value=str(value).lower()
            lines.append(f'p.fields[{index}].{key}={value};')
        lines.append(f'p.fields[{index}].role={index+1};')
    for index,node in enumerate(plan['projections']):
        for key,value in node.items():
            if key=='pointer_offsets':
                lines.append(f'p.projections[{index}].depth={len(value)};')
                lines.extend(f'p.projections[{index}].pointer_offsets[{j}]={offset};' for j,offset in enumerate(value));continue
            if key=='kind':value=f'ProjectionKind::{value}'
            elif key=='gate':value=f'TypeGate::{value}'
            elif isinstance(value,bool):value=str(value).lower()
            lines.append(f'p.projections[{index}].{key}={value};')
    # Inputs are bytes copied from the owned synthetic objects, not a second
    # handwritten layout. The plan is the actual production JS output.
    for segment in report['capture_input']:
        lines.extend(f"m.put({segment['address']}+{i},{byte});" for i,byte in enumerate(segment['bytes']))
    lines.append('}')
    (tmp_path/'terminal_counter_plan_fixture.inc').write_text('\n'.join(lines),encoding='utf-8')
    source=ROOT/'native_pc/native_event_runtime';binary=tmp_path/'owned-terminal-counters.exe'
    build=subprocess.run([*compiler,'-std=c++17','-static','-pthread','-O2','-Wall','-Wextra','-Werror',
        '-I',str(source),'-I',str(tmp_path),str(ROOT/'tests/native_terminal_counters_owned.cpp'),
        str(source/'native_capture.cpp'),'-o',str(binary)],capture_output=True,text=True,timeout=60)
    assert build.returncode==0,build.stdout+build.stderr
    result=subprocess.run([str(binary)],capture_output=True,text=True,timeout=15)
    assert result.returncode==0,result.stdout+result.stderr
    assert 'fresh float32 captured; same-count pointer replacement rejected' in result.stdout


TW8_IDS = ('char_102_texas','char_222_bpipe','char_4228_closur','char_4145_ulpia','char_1045_svash2',
           'char_151_myrtle','token_10066_closur_ourbase','trap_014_tower','char_4082_qiubai',
           'char_1052_kalts2','char_4152_morphs','token_10073_morphs_ghost','char_4244_tocka')


def test_tw8_source_shape_reuses_normal_trap_exclusion_and_token_ownership():
    # Actual source keys from frozen dev.23 TW-8; values/UIDs are synthetic.
    chars=[cid for cid in TW8_IDS if cid.startswith('char_')]
    uid={cid:i+101 for i,cid in enumerate(chars)}
    entries=[CharacterEntry(cid,uid[cid],False,False,None,None,0) for cid in chars]
    entries.extend([CharacterEntry('token_10066_closur_ourbase',500,True,False,'char_4228_closur',uid['char_4228_closur'],0),
                    CharacterEntry('token_10073_morphs_ghost',501,True,False,'char_4152_morphs',uid['char_4152_morphs'],0)])
    roster=RosterSnapshot(0,tuple(entries))
    adapter=BattleStatisticsAdapter()
    sample=dict(session='owned',frame=0,game_time=0.,state=2,rows=[row(cid,0,0,0) for cid in TW8_IDS])
    adapter.update(sample,roster)
    adapter.update(dict(sample,state=3),roster,terminal=True,defer_finish=True)
    rows=[row(cid,1,0,0) for cid in (*TW8_IDS,'token_unknown')]
    resolution=TerminalCounterResolution(tuple(tuple(r[k] for k in ROW_FIELDS) for r in rows),13,0,0,0.,0,0)
    adapter.revise_terminal_counters(resolution)
    assert 'trap_014_tower' in adapter.non_team_sources
    assert 'trap_014_tower' not in adapter.statistics.sources
    assert 'token_unknown' in adapter.unknown_sources
    assert 'token_unknown' not in adapter.statistics.sources
    assert adapter.statistics.owners['token_10073_morphs_ghost']=='char_4152_morphs'
    assert adapter.statistics.owners['token_10066_closur_ourbase']=='char_4228_closur'


def test_counter_revision_cannot_relax_ordinary_same_clock_snapshot_rules():
    from snapshot_adapter import AdapterError
    adapter=BattleStatisticsAdapter()
    roster=RosterSnapshot(0,(CharacterEntry('a',1,False,False,None,None,0),))
    adapter.update(dict(session='owned',frame=0,game_time=0.,state=2,rows=[row('a',0,0,0)]),roster)
    before=deepcopy(adapter.statistics.sources)
    resolution=TerminalCounterResolution((tuple(row()[k] for k in ROW_FIELDS),),55,7,0,0.,0,0)
    with pytest.raises(AdapterError,match='待关闭端点'):adapter.revise_terminal_counters(resolution)
    assert adapter.statistics.sources==before and adapter._pending_terminal_clock is None


def test_raw_same_named_event_or_envelope_field_cannot_supply_counter_authority():
    sample,fence,raw,drained=bound()
    cert=fence.pop('terminal_counter_snapshot')
    raw['terminal_counter_snapshot']=cert
    drained['events']=[dict(kind='skill_end',source='a',amount=1,terminal_counter_snapshot=cert)]
    assert terminal_counter_resolution(sample,fence,raw,drained) is None


def test_packet_bound_precedes_publication_mirror_recursion():
    sample,fence,raw,drained=bound()
    fence['terminal_counter_snapshot']['rows']=[row(str(i)) for i in range(129)]
    with pytest.raises(ValueError,match='row bound'):
        terminal_counter_resolution(sample,fence,raw,drained)
