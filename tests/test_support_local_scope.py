"""Receiver-only authority is admitted by own effect preconditions, never borrowed scope."""
import json
import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess

import pytest

ROOT=Path(__file__).resolve().parents[1]
EFFECTS=ROOT/'tests/fixtures/atomic/support-receiver-effects.json'


def test_effect_white_list_is_bound_to_pinned_source_fields_and_metadata():
    """Runs in normal CI, including machines without the game or disassembler."""
    effect=json.loads(EFFECTS.read_text(encoding='utf-8'))
    runtime=subprocess.check_output(['node','-e',
        "process.stdout.write(require('./tests/legacy_probe_inputs').archivedProbe('event_probe_runtime.js'))"],
        cwd=ROOT, encoding='utf-8', timeout=15)
    body=re.search(r'const ATOMIC_SHIELD_RECEIVER_LOCAL=\{(.*?)\n\};',runtime,re.S).group(1)
    actual={role:{key:int(value,0)for key,value in re.findall(r'(\w+):(0x[0-9a-f]+|\d+)',values)}
            for role,values in re.findall(r'(\w+):\{([^}]+)\}',body)}
    assert actual=={row['role']:row['descriptor']for row in effect['roles']}
    metadata=json.loads((ROOT/'tests/fixtures/atomic/shield-native-chain-metadata.json').read_text(encoding='utf-8'))
    assert effect['game_assembly_sha256']==metadata['game_assembly_sha256']
    assert effect['metadata_sha256']==metadata['metadata_sha256']
    host=(ROOT/'native_pc/probe_native_pc.py').read_text(encoding='utf-8')
    assert effect['game_assembly_sha256']in host and effect['metadata_sha256']in host
    for row in effect['roles']:
        klass=next(c for c in metadata['classes']if c['key']==row['key'])
        assert any(m['name']==row['method']and int(m['rva'])==row['descriptor']['rva']for m in klass['methods'])
        assert any(f['name']==row['hotfix']['field']and int(f['offset'])==row['hotfix']['static_offset']for f in klass['fields'])
        assert row['application_write_set']==row['global_battle_scope_read_set']==[]
        assert re.fullmatch('[0-9a-f]{64}',row['code_sha256'])
    # The effect descriptor alone cannot certify a reducer that starts reading
    # different receiver fields. Pin each admitted input/result expression too.
    helper=re.search(r'function atomicShieldChainHelperExit\(call,result\)\{(.*?)\n\}',runtime,re.S).group(1)
    guard=re.search(r'function atomicShieldChainLocalGuard\(call\)\{(.*?)\n\}',runtime,re.S).group(1)
    for role,expression in {
        'buff_uid':'expected=r.add(0x218).readU32()',
        'buff_is_enabled':'enabled=r.add(0x1fe).readU8()',
        'buff_is_finished':'finished=r.add(0x1fa).readU8()',
        'container_owner':"role==='buff_owner'?call.chainChildOwner:r.add(0x10).readPointer()",
    }.items():
        assert expression in helper,role
    assert "d.role==='buff_is_finished'&&call.chainReceiver.add(0x1f9).readU8()!==0"in guard
    assert "container=call.chainReceiver.add(0x10).readPointer()"in guard
    assert "container.isNull()||call.chainLocalContainer&&!container.equals(call.chainLocalContainer)"in guard


def test_optional_disk_getter_code_hashes_match_the_effect_authority():
    """Disk bytes only; no process, game launch, attach, network or dependencies."""
    path=Path(os.environ.get('ARKDPS_GAMEASSEMBLY_PATH',
              'D:/games/Hypergryph Launcher/games/Arknights/GameAssembly.dll'))
    if not path.is_file():
        pytest.skip('pinned GameAssembly.dll is absent; static contract checks still run')
    effect=json.loads(EFFECTS.read_text(encoding='utf-8'))
    with path.open('rb')as file:
        digest=hashlib.sha256()
        for chunk in iter(lambda:file.read(1024*1024),b''):
            digest.update(chunk)
        digest=digest.hexdigest()
        if digest!=effect['game_assembly_sha256']:
            pytest.skip('installed game is a different fingerprint; this effect proof is not admitted for it')
        file.seek(0x3c);pe=struct.unpack('<I',file.read(4))[0]
        file.seek(pe);assert file.read(4)==b'PE\0\0'
        coff=file.read(20);sections=struct.unpack_from('<H',coff,2)[0];optional=struct.unpack_from('<H',coff,16)[0]
        file.seek(optional,1);table=[file.read(40)for _ in range(sections)]
        for row in effect['roles']:
            rva=row['descriptor']['rva']
            section=next(s for s in table if struct.unpack_from('<I',s,12)[0]<=rva<
                         struct.unpack_from('<I',s,12)[0]+struct.unpack_from('<I',s,16)[0])
            at=struct.unpack_from('<I',section,20)[0]+rva-struct.unpack_from('<I',section,12)[0]
            file.seek(at);code=file.read(row['code_bytes'])
            assert hashlib.sha256(code).hexdigest()==row['code_sha256'],row['role']


@pytest.fixture(scope='module')
def reports():
    result=subprocess.run(['node','tests/support_local_scope_fixture.js'],cwd=ROOT,capture_output=True,
                          text=True,encoding='utf-8',timeout=60)
    assert result.returncode==0,result.stderr[-8000:]
    return json.loads(result.stdout)


@pytest.mark.parametrize('mode',['zero','missing','boolean','text','nil','throws'])
def test_only_numeric_capability_one_admits_local_and_old_dll_keeps_complete_business(reports,mode):
    modern,legacy=reports['modern'],reports[mode]
    assert modern['result']==legacy['result']
    assert modern['capture']['status']=='verified'and modern['capture']['amount']==10
    assert modern['counts']['localEdges']>0
    assert modern['counts']['localScopeFields']==0
    assert legacy['counts']['localEdges']==0
    assert legacy['counts']['fullScopeFields']>modern['counts']['fullScopeFields']
    assert len(modern['plans'])==5
    assert {p['name']for p in modern['plans']}=={
        'Chain.buff_uid.6cfdc0','Chain.buff_is_finished.6cff40','Chain.buff_is_enabled.6cfe30',
        'Chain.buff_owner.6d0430','Chain.container_owner.6f2f00'}


@pytest.mark.parametrize('fault',['init_zero','init_two','cctor_zero','class_slot','hotfix','missing_fact',
    'false_fact','concurrent','mode','parent','missing_init','unreadable_init','clock_frame','clock_fixed',
    'return','receiver_mutation','uid_mutation','key_pointer','executing','owner_init','container_init','container_child','container_mutation'])
def test_missing_precondition_or_bad_local_fact_withdraws_the_total_without_fallback(reports,fault):
    report=reports[fault]
    assert report['fault']['changed']is True
    assert report['capture']['status']!='verified'
    assert report['capture']['amount']is None
    commit=next(e for e in report['result']['events']if e['kind']=='atomic_hp_commit')
    assert all('shield_total'not in c for c in commit['proof']['atomic_hp_commit']['components'])


def test_effect_proven_ambient_aba_expands_only_the_pure_receiver_domain(reports):
    modern,legacy,full=reports['ambient_local'],reports['ambient_legacy'],reports['ambient_full']
    assert modern['fault']['changed']and modern['fault']['restored']
    assert modern['fault']['uidBefore']==modern['fault']['uidAfter']==700
    assert modern['capture']['status']=='verified'and modern['capture']['amount']==10
    for key in ['events','batch','mark','inputs']:
        assert modern['result'][key]==reports['modern']['result'][key]
    assert legacy['capture']['status']!='verified'and legacy['capture']['reason']=='clock_changed'
    assert full['capture']['status']!='verified'and full['capture']['reason']=='clock_changed'
    assert reports['owner_ambient']['capture']['status']=='verified'
    assert reports['owner_ambient']['capture']['amount']==10


def test_typed_local_inputs_keep_diagnostics_independent_and_content_outside_the_getter_read_set(reports):
    modern,off,legacy=reports['modern'],reports['modern_off'],reports['legacy_off']
    assert off['result']==legacy['result']
    assert off['result']['events']==modern['result']['events']
    assert modern['counts']['localTraceFields']>0 and off['counts']['localTraceFields']==0
    for plan in modern['plans']:
        fields=plan['fields']
        assert not any(f['name'].startswith('support.buff')for f in fields)
        assert not any(f['role']=='body'and f['kind']=='utf16'for f in fields)
        if 'container_owner'not in plan['name']:
            assert any(f['name']=='support.local.key_pointer'and f['offset']==0x208 and f['bytes']==8 for f in fields)
            assert any(f['role']=='trace.buff_key'and f['kind']=='utf16'for f in fields)
    content=reports['key_content']
    assert content['fault']['changed']and content['fault']['restored']
    assert content['capture']['status']=='verified'and content['capture']['amount']==10
    assert content['result']['events']==modern['result']['events']
    assert reports['key_content_legacy']['capture']['status']!='verified'


def test_typed_callback_never_reads_poisoned_live_cells_with_diagnostics_on_or_off(reports):
    assert reports['poison_local']['result']==reports['modern']['result']
    assert reports['poison_local_off']['result']==reports['modern_off']['result']
    for name in ['poison_local','poison_local_off']:
        assert reports[name]['capture']['status']=='verified'
        replay=reports[name]['result']['replay']
        assert replay['owned_read_failures']==[]and replay['late_live_reads']==0


def test_inherited_base_getter_fields_preserve_the_existing_receiver_class_domain(reports):
    derived,full=reports['derived_local'],reports['derived_full']
    assert derived['derivedApplied']and full['derivedApplied']
    assert derived['capture']['status']=='verified'and derived['capture']['amount']==10
    assert derived['result']==full['result']
    # Neither old full scope nor a base field getter proves a concrete class.
    # A change before the entire child interval is an existing domain, while
    # receiver_mutation above changes it between own entry and leave and fails.
    local_interval,full_interval=reports['class_interval_local'],reports['class_interval_full']
    assert local_interval['result']==full_interval['result']
    assert local_interval['capture']['status']=='verified'


@pytest.mark.parametrize('case',['modern','pure','zero_resource','negative','layers'])
def test_full_real_producer_business_is_positive_and_matches_the_independent_amount_oracle(reports,case):
    result=reports[case]['result']
    assert result['mark']['atomic_shield_total_ready']is True
    assert result['mark']['atomic_shield_chain_ready']is True
    assert reports[case]['capture']['status']=='verified'
    assert reports[case]['capture']['amount']==result['inputs']['shield']


def test_all_observations_are_owned_and_every_root_finishes(reports):
    for name,report in reports.items():
        replay=report['result']['replay']
        assert all(replay['complete']),name
        assert replay['late_live_reads']==0,name
        assert replay['owned_read_failures']==replay['projection_failures']==[],name
