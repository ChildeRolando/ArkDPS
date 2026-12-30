"""Actual production support builder/finalizer -> C++ compiler -> byte walker."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]

# Independent pinned native inventory: these helpers are either inline CLR
# predicates or unused getters in the admitted stock path, not installed hooks.
_UNHOOKED_PINNED_RVAS={0x52cd30,0x6b69d0,0x953b20,0x953c30,0x625fb0}
_CLOSED_HELPER_RVAS={0x5d8a470,0x4bef3e0,0x4bef5e0,0x4bef240,0x5d8b720,0x5b148c0,0x10fecc0,0x10fdeb0}
_ORDINARY_PLAN_NAMES=frozenset(('AttackInfo.GetFinalAtk','BObject.OnRecycle','BattleController.Destroy',
    'BattleController.OnCharacterFinished','BattleController.set_state','BattleFormula.CalculateDamage',
    'BattleFormula.CalculateDamageInternal','BlockDamage.Execute','BlockDamage._AssignDynamicVar','Buff.OnTakeDamage',
    'Character.OnAfterSkill','Character.OnSkillFinish','Character.OnSkillStart','Enemy.Born','Enemy.DoFakeDeath',
    'Enemy.DoReborn','Enemy.OnFinish','Enemy._UpdatePlayerSideAndMapLayer','Entity.ApplyModifier',
    'Entity.OnAfterOutputDamage','Entity.OnAttributeDirty','Entity.OnTakeDamage','Entity.SetHpInternal',
    'Entity.SetHpInternalDirectly','Total.action_dispatch','Total.action_util.1299800','Total.animator.625ab0',
    'Total.animator.62f560','Total.animator.645370','Total.assign_modifier.9513c0','Total.buff_container.6ebed0',
    'Total.cancel.954e20','Total.constructor.954200','Total.constructor.954390','Total.container_getter.745ab0',
    'Total.getter.b4c9e0','Total.lua.a4b670','Total.mode_finalize.ce7b70','Total.mode_pre.ce7ae0',
    'Total.reset_action.11799f0','Total.sp.766220','Total.unknown_action_util.12995c0','Unit.OnTakeDamage'))

@pytest.fixture(scope='module')
def walker(tmp_path_factory):
    return _build_walker(tmp_path_factory.mktemp('ledger-plans'))


def _build_walker(tmp_path, *, historical=False):
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
               '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread','-Wl,--stack,16777216']
              if clang.is_file()else[shutil.which('g++')]if shutil.which('g++')else None)
    candidates=[Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER',str(ROOT/'runtime/async-build/stage/json.hpp'))),
                ROOT/'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header=next((p for p in candidates if p.is_file()),None);node=shutil.which('node')
    if compiler is None or header is None or node is None:pytest.skip('requires cached compiler/JSON and Node; no download')
    assert sha256(header.read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    native=ROOT/'native_pc/native_event_runtime';binary=tmp_path/'all-support-plans.exe'
    includes=[]
    if historical:
        # The v5 fixture uses the last mixed adapter from legacy_probe_inputs.js.
        # Only its plan decoder differs. Keep the byte walker and inputs intact.
        path='9272b9271786672fb9980710ccedb8d5ad540688:native_pc/native_event_runtime/engine_capture_plan.h'
        (tmp_path/'engine_capture_plan.h').write_bytes(subprocess.check_output(['git','show',path], cwd=ROOT))
        includes=['-I',str(tmp_path)]
    build=subprocess.run([*compiler,'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror',
        *includes,'-I',str(native),'-I',str(header.parent),str(ROOT/'tests/native_support_production_plan_walk.cpp'),
        str(native/'native_capture.cpp'),'-o',str(binary)],capture_output=True,text=True,timeout=60)
    assert build.returncode==0,build.stdout+build.stderr
    caps=tmp_path/'capabilities.json';caps.write_bytes(subprocess.check_output([str(binary)],timeout=10))
    return node, binary, caps


def test_all_actual_support_contracts_and_both_native_walks_keep_their_bounds(tmp_path, walker):
    node, binary, caps = walker
    plan_file=tmp_path/'actual-plans.json'
    generated=subprocess.run([node,str(ROOT/'tests/native_support_production_plan_fixture.js'),str(caps),str(plan_file)],
                             cwd=ROOT,capture_output=True,text=True,timeout=45)
    assert generated.returncode==0,generated.stdout+generated.stderr
    fixture=json.loads(plan_file.read_text(encoding='utf-8'))
    native_inventory=json.loads((ROOT/'tests/fixtures/atomic/shield-native-chain-metadata.json').read_text(encoding='utf-8'))
    expected_support=({row['rva']for row in native_inventory['chain_hooks']}-_UNHOOKED_PINNED_RVAS)|_CLOSED_HELPER_RVAS
    support_plans=[plan for plan in fixture['plans']if plan['profile']=='support_observer']
    assert len(expected_support)==56 and len(_ORDINARY_PLAN_NAMES)==43
    module_base=int(next(plan for plan in fixture['plans']if plan['name']=='Entity.ApplyModifier')['address'],0)-0x733590
    assert {int(plan['address'],0)-module_base for plan in support_plans}==expected_support
    assert len(fixture['inventory'])==len(fixture['plans'])==len(expected_support)+len(_ORDINARY_PLAN_NAMES)
    assert {plan['name']for plan in fixture['plans']if plan['profile']!='support_observer'}==_ORDINARY_PLAN_NAMES
    assert len(fixture['observations'])>=2*len(expected_support)
    for row in fixture['reports']:
        replay=row['replay'];assert all(replay['complete'])and replay['late_live_reads']==0
        assert replay['owned_read_failures']==replay['projection_failures']==[]
    def walk(data,path):
        path.write_text(json.dumps(data),encoding='utf-8')
        return subprocess.run([str(binary),str(path)],capture_output=True,text=True,timeout=20)
    positive=walk(fixture,tmp_path/'positive.json');assert positive.returncode==0,positive.stdout+positive.stderr
    report=json.loads(positive.stdout);assert report['result']=='PASS_COMPILE_AND_AVAILABLE_OWNED_WALKS'
    assert report['missing_support_both_phase_walks']==[]
    assert all(row['native_read_errors']==0 for row in report['walks']if not row['fixture_incomplete'])
    support={plan['name']for plan in fixture['plans']if plan['profile']=='support_observer'}
    assert sum(row['name']in support for row in report['walks'])>=2*len(expected_support)
    assert all(not row['fixture_incomplete']for row in report['walks']if row['name']in support)
    assert len(report['compile_only_plans'])==22 and not support.intersection(report['compile_only_plans'])
    assert report['partial_fixture_walks']and all(not row['patched_role_errors']for row in report['partial_fixture_walks'])
    fields=[field for row in report['walks']for field in row['new_roles']]
    assert fields and all(field['status']==field.get('isolated_native_read_errors',0)==0 for field in fields)
    assert any(field['role'].startswith('total.raw_')for field in fields)
    assert any(field['role'].startswith('total.gates.')for field in fields)
    assert any(field['role']=='total.source_reference'for field in fields)
    assert any(field['role']=='total.source_getter'for field in fields)
    assert any(field['kind']=='required_key_geometry'for field in fields)
    state_plan=next(plan for plan in fixture['plans']if plan['name']=='Chain.state_contains.5b148c0')
    assert any(field['name']=='support.state_default'and len(field['pointer_offsets'])==11
               and field['kind']=='projection_tree'for field in state_plan['fields'])
    # Optional source evidence must remain strict even on an old fixture row
    # that declares a field missing. Remove actual bytes from every overlap;
    # leave the rest of the pointer graph and the compile contract unchanged.
    for role in ['total.source_reference','total.source_getter']:
        mutant=deepcopy(fixture)
        source_plan=next(plan for plan in mutant['plans']if plan['name']=='Entity.ApplyModifier')
        source_field=next(field for field in source_plan['fields']if field['role']==role and field['phase']=='entry')
        row=next(row for row in mutant['observations']if row['name']=='Entity.ApplyModifier'and row['phase']=='entry')
        owned={int(segment['address'],0)+i:byte for segment in row['memory']for i,byte in enumerate(segment['bytes'])}
        def pointer(at):
            return int.from_bytes(bytes(owned[at+i]for i in range(8)),'little')
        if role=='total.source_reference':
            assert source_field['root']=='arg'and source_field['root_index']==1
            candidate=pointer(int(row['args'][1],0));assert candidate
            at=candidate+0x18
        else:
            assert source_field['root']=='global_slot'
            at=int(source_plan['globals'][source_field['root_index']],0)
            for offset in source_field['pointer_offsets']:at=pointer(at+offset)
            at+=source_field['offset']
        assert at in owned
        segments=[];removed=0
        for segment in row['memory']:
            begin=int(segment['address'],0);index=at-begin
            if 0<=index<len(segment['bytes']):
                if index:segments.append(dict(address=hex(begin),bytes=segment['bytes'][:index]))
                if index+1<len(segment['bytes']):segments.append(dict(address=hex(at+1),bytes=segment['bytes'][index+1:]))
                removed+=1
            else:segments.append(segment)
        assert removed
        row['memory']=segments
        row['fixture_missing_fields'].append(source_field['field_id'])
        rejected=walk(mutant,tmp_path/('missing-'+role+'.json'))
        assert rejected.returncode==3,(role,rejected.stdout,rejected.stderr)
        failure=json.loads(rejected.stderr)
        assert failure['name']=='Entity.ApplyModifier'and failure['missing_reads']>0
        assert any(field['role']==role for field in failure['field_errors'])
    # The actual eleven-hop closed comparer projection is support evidence,
    # not an old partial basic-field fixture. A missing class-name byte must
    # fail even if the input falsely declares every field "fixture missing".
    mutant=deepcopy(fixture)
    row=next(row for row in mutant['observations']if row['name']=='Chain.state_contains.5b148c0'and row['phase']=='entry')
    state=next(plan for plan in mutant['plans']if plan['name']=='Chain.state_contains.5b148c0')
    field=next(field for field in state['fields']if field['name']=='support.state_default'and field['phase']=='entry')
    owned={int(segment['address'],0)+i:byte for segment in row['memory']for i,byte in enumerate(segment['bytes'])}
    def state_pointer(at):
        return int.from_bytes(bytes(owned[at+i]for i in range(8)),'little')
    at=int(row['args'][field['root_index']],0)
    for offset in field['pointer_offsets']:at=state_pointer(at+offset)
    comparer=at;assert comparer
    comparer_class=state_pointer(comparer);assert comparer_class
    at=state_pointer(comparer_class+0x10);assert at in owned
    segments=[];removed=0
    for segment in row['memory']:
        begin=int(segment['address'],0);index=at-begin
        if 0<=index<len(segment['bytes']):
            if index:segments.append(dict(address=hex(begin),bytes=segment['bytes'][:index]))
            if index+1<len(segment['bytes']):segments.append(dict(address=hex(at+1),bytes=segment['bytes'][index+1:]))
            removed+=1
        else:segments.append(segment)
    assert removed
    row['memory']=segments
    row['fixture_missing_fields']=[field['field_id']for field in state['fields']if field['phase']=='entry']
    rejected=walk(mutant,tmp_path/'missing-deep-comparer-owned-name.json')
    assert rejected.returncode==3,(rejected.stdout,rejected.stderr)
    failure=json.loads(rejected.stderr)
    assert failure['name']=='Chain.state_contains.5b148c0'and failure['missing_reads']>0 and failure['field_errors']
    # The current native scalar field owner reports a declared NULL root as
    # missing_root before entering its allow_null projection. This is explicit
    # ABI NULL/no read, not a discarded failing read or fabricated owned bytes.
    nullable=[row for row in report['walks']if row['declared_null_projection_states']]
    assert {row['name']for row in nullable}=={'Chain.effect.655970','Chain.effect_direction.655af0'}
    assert all(item['error']==4 for row in nullable for item in row['declared_null_projection_states'])
    mutant=deepcopy(fixture);changed=0
    for plan in mutant['plans']:
        if plan['name']in ('Chain.buff_actions.6ce230','Chain.buff_core.6cddb0'):
            for projection in plan['projections']:
                if projection.get('kind')=='array':
                    assert projection['max_count']==128;projection['max_count']=512;changed+=1
    assert changed==8
    rejected=walk(mutant,tmp_path/'oversized-reentry.json')
    assert rejected.returncode==5 and 'Chain.buff_actions.6ce230: capture plan integer out of bounds'in rejected.stderr
    mutant=deepcopy(fixture)
    row=next(row for row in mutant['observations']if row['label']=='layout_only_unknown_createbuff'and row['phase']=='entry')
    at=int(row['args'][3],0)+0xf0;removed=0
    for segment in row['memory']:
        begin=int(segment['address'],0);end=begin+len(segment['bytes'])
        if begin<=at<end:
            # Keep each prefix only: no address shifting or accidental repair
            # by another overlapping pre-replay snapshot segment.
            segment['bytes']=segment['bytes'][:at-begin];removed+=1
    assert removed>0
    rejected=walk(mutant,tmp_path/'missing-createbuff-owned-bytes.json')
    assert rejected.returncode==3 and 'Chain.unknown_action_execute.10fdeb0'in rejected.stderr
    failure=json.loads(rejected.stderr);assert failure['missing_reads']>0 and failure['field_errors']
    mutant=deepcopy(fixture)
    row=next(row for row in mutant['observations']if row['name']=='Chain.effect.655970'and row['phase']=='entry')
    assert int(row['args'][3],0)==0;row['args'][3]='0xdeadbeef'
    rejected=walk(mutant,tmp_path/'nonnull-unreadable-effect-source.json')
    assert rejected.returncode==3
    failure=json.loads(rejected.stderr)
    assert failure['name']=='Chain.effect.655970'and failure['missing_reads']>0 and failure['field_errors']
    for fault in ['name','arg_mask','root_index','path','count','element_pointer']:
        mutant=deepcopy(fixture)
        assign=next(plan for plan in mutant['plans']if plan['name']=='BlockDamage._AssignDynamicVar')
        if fault=='name':assign['name']+='Unverified'
        elif fault=='arg_mask':assign['arg_mask']=30
        else:
            entries=[field for field in assign['fields']if field['name']=='blackboard.entries'and field['phase']=='leave']
            assert len(entries)==1
            field=entries[0]
            if fault=='root_index':field['root_index']=0
            elif fault=='path':field['pointer_offsets']=[0x18]
            elif fault=='count':field['max_count']=127
            else:field['element_pointer_offset']=8
        rejected=walk(mutant,tmp_path/('assign-geometry-'+fault+'.json'))
        assert rejected.returncode==5,(fault,rejected.stdout,rejected.stderr)
        refusal=json.loads(rejected.stdout)
        assert refusal['result']=='PRODUCTION_COMPILE_REJECTED'
        assert any(error['name'].startswith('BlockDamage._AssignDynamicVar')for error in refusal['errors'])


def test_native_hp_core_has_no_total_graph_but_keeps_original_sources_and_receipts(tmp_path, walker):
    from test_atomic_shield_total_integration import ordinary, resolve, history_roundtrip

    node, binary, caps = walker
    fixture = tmp_path / 'hp.json'
    subprocess.run([node, str(ROOT/'tests/native_support_production_plan_fixture.js'), str(caps), str(fixture), 'hp', '--edges=apply'],
                   cwd=ROOT, capture_output=True, timeout=45, check=True)
    inputs = json.loads(fixture.read_bytes())
    assert len(inputs['plans']) == 24
    assert all(p['profile'] != 'support_observer' and not p['name'].startswith(('Total.', 'Chain.'))
               for p in inputs['plans'])
    assert not any(f['role'].startswith(('total.raw_', 'total.gates.', 'trace.', 'support.'))
                   for p in inputs['plans'] for f in p['fields'])
    # The current PC collector must fail closed for an archived v1 Buff plan.
    buff=next(p for p in inputs['plans'] if p['name']=='Buff.OnTakeDamage')
    assert buff['buff_identity_demand']==1 and len(buff['fields'])==42
    rejected=subprocess.run([str(binary), str(fixture)], capture_output=True, timeout=20)
    assert rejected.returncode==5
    assert json.loads(rejected.stdout)=={'result':'PRODUCTION_COMPILE_REJECTED','errors':[
        {'name':'Buff.OnTakeDamage','error':'unsupported Buff identity demand'}]}
    _, binary, _ = _build_walker(tmp_path, historical=True)
    result = json.loads(subprocess.check_output([str(binary), str(fixture)], timeout=20))
    assert result['result'] == 'PASS_COMPILE_AND_AVAILABLE_OWNED_WALKS'
    assert len(result['walks']) == len(inputs['observations']) == 58
    roles = {r['role'] for row in result['walks'] for r in row['new_roles'] if r['status'] == 0}
    assert {'total.source_reference', 'total.source_getter'} <= roles

    assert {r['name'] for r in inputs['reports']} == {'pure', 'mixed', 'negative'}
    for report in inputs['reports']:
        assert report['mark']['atomic_source_reference_ready'] is True
        assert 'atomic_shield_total_ready' not in report['mark']
        assert not report['batch'].get('hp_context') and report['mark']['atomic_hp_pending_frames'] == 0
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        hit, commit, fact, hp, decision = resolve(report)
        assert commit['version'] == 5 and 'shield_total' not in fact
        assert hit['source'] == 'char_4082_qiubai' and decision.shield_total_authority is None
        assert (hp, decision.shield, decision.nominal) == ((0, 40, 40) if report['name'] == 'pure' else (30, 10, 40))
        assert decision.shield_total_known is (report['name'] == 'pure')
        observer, capture, _ = ordinary(report)
        lane = capture.sample()['rows'][hit['source']]['settled_damage']
        assert lane['hp_evidence']['canonical_hits'] == lane['observed_hits'] == 1
        assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == decision.shield
        assert lane['observed_skill_damage'] == 40 and observer.acknowledged == report['mark']['sequence']
        history = history_roundtrip(report, tmp_path / report['name'], capability=5)
        persisted = history['rows'][hit['source']]['settled_damage']
        for key in ('hp_evidence', 'known_hp_damage', 'known_shield_damage', 'observed_skill_damage'):
            assert persisted[key] == lane[key]

    _assert_source_controls(inputs, 5)


def test_native_full_shield_source_identity_and_nested_receipts(tmp_path, walker):
    from test_atomic_shield_total_integration import resolve

    node, _, caps = walker
    fixture = tmp_path / 'full-sources.json'
    subprocess.run([node, str(ROOT/'tests/native_support_production_plan_fixture.js'), str(caps), str(fixture),
                    'full-sources', '--edges=apply'], cwd=ROOT, capture_output=True, timeout=45, check=True)
    inputs = json.loads(fixture.read_bytes())
    assert len(inputs['plans']) == 99 and len(inputs['observations']) == 798
    assert sum(p['profile'] == 'support_observer' for p in inputs['plans']) == 56
    assert [r['name'] for r in inputs['reports']] == ['pure', 'mixed', 'negative']
    for report in inputs['reports']:
        _assert_owned_replay(report, 6)
        hit, commit, _, hp, decision = resolve(report)
        assert commit['version'] == 6 and hit['source'] == 'char_4082_qiubai'
        assert (hp, decision.shield, decision.nominal) == ((0, 40, 40) if report['name'] == 'pure' else (30, 10, 40))
        assert decision.shield_total_known and decision.shield_total_authority == 'modifier_extra_data'
    _assert_source_controls(inputs, 6)


def _assert_owned_replay(report, version):
    mark, replay = report['mark'], report['replay']
    assert mark['atomic_hp_settlement_version'] == version and mark['atomic_source_reference_ready']
    assert mark['error'] is None and mark['atomic_hp_pending_frames'] == 0
    if version == 6:
        assert mark['atomic_shield_total_ready'] and mark['atomic_shield_chain_ready']
    assert replay['complete'] and all(replay['complete']) and replay['late_live_reads'] == 0
    assert not replay['owned_read_failures'] and not replay['projection_failures']


def _assert_source_controls(inputs, version):
    from test_atomic_shield_total_integration import resolve
    from test_shield_stale_source_review import fixed_roster_consumer

    output = inputs['outputControl']
    _assert_owned_replay(output, version)
    hit, receipt, _, hp, decision = resolve(output)
    assert receipt['version'] == version
    assert decision.shield_total_authority == ('modifier_extra_data' if version == 6 else None)
    assert hit['source'] == 'char_4082_qiubai' and (hp, decision.shield, decision.nominal) == (30, 10, 40)

    # Even a rejected frame travels in a sibling's commit. Its debit belongs
    # to the target only. The other character retains the independent hit.
    for edge, root_hp, child_hp in [('none', 30, 5), ('apply', 0, 5), ('unknown_child_apply', 30, 0)]:
        report = inputs['nested'][edge]
        _assert_owned_replay(report, version)
        commit, = (e['proof']['atomic_hp_commit'] for e in report['events'] if e['kind'] == 'atomic_hp_commit')
        assert commit['version'] == version
        target, = commit['targets']
        assert target['verified'] is (edge == 'none')
        assert target['total_hp_debit'] == 35 and target['unattributed_hp_debit'] == 35 - root_hp - child_hp
        assert target['attributed_hp_debit'] == target['event_bound_hp_debit'] == root_hp + child_hp
        observer, capture, _ = fixed_roster_consumer(report)
        sample = capture.sample()
        assert len(commit['frames']) == 2 and observer.acknowledged == report['mark']['sequence']
        for frame, actor, amount in zip(commit['frames'], ('char_4082_qiubai', 'char_1040_blaze2'), (root_hp, child_hp)):
            assert frame['hp_loss'] == amount and frame['source'] == (actor if amount else None)
            assert (frame['source_character_uid'] is None) == (frame['event_sequence'] is None) == (amount == 0)
            if version == 6 and not amount:
                assert all(fact['frame_id'] != frame['frame_id'] for fact in commit['components'])
                _assert_rejected_shadow(report, 35 - root_hp - child_hp, frame['frame_id'])
        # Attribution alone is insufficient for a same-target HP certificate.
        # The child has independent legacy HP evidence. The parent has only
        # nominal and observed shield evidence if the child becomes unknown.
        root = sample['rows']['char_4082_qiubai']['settled_damage']
        child = sample['rows']['char_1040_blaze2']['settled_damage']
        assert root['known_hp_damage'] == (30 if edge == 'none' else 0)
        assert child['known_hp_damage'] == child_hp
        assert root['hp_evidence']['unverified_hits'] == int(edge == 'unknown_child_apply')
        assert child['hp_evidence']['legacy_complete_hits'] == int(edge == 'apply')
        assert root['hp_evidence']['canonical_hits'] == child['hp_evidence']['canonical_hits'] == int(edge == 'none')
        assert root['known_shield_damage'] == (10 if root_hp else 0)
        assert root['observed_damage'] == (40 if root_hp else None)
        assert child['observed_damage'] == (5 if child_hp else None)

    _assert_source_rejections(inputs['faults'], version, ('apply_leave',), {'stale', 'replaced', 'invalid'})


@pytest.mark.parametrize('profile,group', [
    ('hp', 'unit'), ('hp', 'output'),
    ('full-sources', 'unit_entry'), ('full-sources', 'unit_leave'),
    ('full-sources', 'output_entry'), ('full-sources', 'output_leave'),
])
def test_native_hp_callback_source_changes_cannot_reassign_cash(tmp_path, walker, profile, group):
    # V6 executes the whole support chain, so run entry and leave separately.
    node, _, caps = walker
    fixture = tmp_path / f'{profile}-{group}.json'
    subprocess.run([node, str(ROOT/'tests/native_support_production_plan_fixture.js'), str(caps), str(fixture),
                    profile, f'--edges={group}'], cwd=ROOT, capture_output=True, timeout=45, check=True)
    edges = (f'{group}_entry', f'{group}_leave') if profile == 'hp' else (group,)
    _assert_source_rejections(json.loads(fixture.read_bytes())['faults'], 5 if profile == 'hp' else 6, edges)


def _assert_rejected_shadow(report, unattributed_hp, frame_id=None):
    # A rejected frame may retain a diagnostic trace, never a successful
    # HP or shield certificate. A sibling's independent facts are separate.
    note, = (row for row in report['batch']['hp_context']
             if row['kind'] == 'atomic_settlement_shadow' and (frame_id is None or row['frame_id'] == frame_id))
    assert note['source'] is note['source_character_uid'] is note['event_sequence'] is None
    assert note['hp_verified'] is note['frame_attribution_verified'] is note['shield_verified'] is False
    assert note['ledger']['unattributed_hp_debit'] == unattributed_hp
    total = note['shield_total_capture']
    assert total['status'] == 'unverified' and total['amount'] is None


def _assert_source_rejections(faults, version, edges, initial=()):
    from test_shield_stale_source_review import fixed_roster_consumer

    expected = set(initial)
    for edge in edges:
        fields = ['cached_uid', 'fresh_uid', 'both_uids', 'candidate', 'unity', 'getter', 'unity_change', 'class_change']
        if edge != 'unit_leave':
            fields.extend(['character_uid', 'entity_id', 'identity'])
        expected.update(f'{edge}_{field}' for field in fields)
    assert set(faults) == expected
    for name, rejected in faults.items():
        _assert_owned_replay(rejected, version)
        assert rejected['mark']['damage_settlement_unlocalized_unknown'], name
        assert [row['kind'] for row in rejected['events']] == ['skill_start', 'skill_end'], name
        if version == 6:
            _assert_rejected_shadow(rejected, 30)
        observer, capture, _ = fixed_roster_consumer(rejected)
        sample = capture.sample()
        assert not capture.adapter.statistics.settled and observer.acknowledged == rejected['mark']['sequence'], name
        for row in sample['rows'].values():
            lane = row.get('settled_damage') or {}
            for key in ('known_hp_damage', 'known_shield_damage', 'observed_damage', 'observed_skill_damage'):
                assert lane.get(key) in (None, 0), (name, key)
