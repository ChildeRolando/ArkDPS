"""Private support selections cannot silently become money or public defaults."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from native_pc import legacy_profiles as entry, native_hook_source
from test_atomic_ledger_build_flag import cli_without_profile, embedded_smoke, package, standard_package
from test_atomic_nominal_result_activation import installed_manifest

ROOT=Path(__file__).resolve().parents[1]
CAPABILITIES=dict(atomic_hp_main=True,atomic_nominal_result=True,atomic_shield_total=True)
CATALOG=json.loads(entry.ATOMIC_SUPPORT_CATALOG.read_text(encoding='utf-8'))
NAMES=[row['name']for row in CATALOG]
PREFIX='globalThis.arkdpsAtomicSupportBatch = '


def selection(count=28):
    return dict(version=1,universe_sha256=entry.ATOMIC_SUPPORT_UNIVERSE_SHA256,selected_names=NAMES[:count])


def profile(**kwargs):
    return dict(dev_build_label='33',atomic_support_batch=selection(),
                atomic_support_batch_collection_only=True,**CAPABILITIES,**kwargs)


@pytest.fixture(autouse=True)
def isolated_flags(monkeypatch):
    for name in ('ARKDPS_ATOMIC_HP_MAIN','ARKDPS_ATOMIC_LEDGER_WIRE','ARKDPS_ATOMIC_NOMINAL_RESULT',
                 'ARKDPS_ATOMIC_SHIELD_TOTAL','ARKDPS_ATOMIC_DIAGNOSTICS','ARKDPS_ATOMIC_SUPPORT_BATCH'):
        monkeypatch.delenv(name,raising=False)


@pytest.mark.parametrize('count',[0,1,7,14,28,56])
def test_explicit_stable_selection_and_copy(count):
    value=selection(count)
    result=entry.validate_atomic_support_batch(value)
    assert result==value and result is not value and result['selected_names']is not value['selected_names']


@pytest.mark.parametrize('fault',['bool_version','version','unknown_key','universe','missing','not_dict',
    'not_list','bool_name','unknown_name','duplicate','order','too_many'])
def test_invalid_selection_is_rejected(fault):
    value=selection()
    if fault=='bool_version':value['version']=True
    elif fault=='version':value['version']=2
    elif fault=='unknown_key':value['budget']={}
    elif fault=='universe':value['universe_sha256']='0'*64
    elif fault=='missing':del value['version']
    elif fault=='not_dict':value=[]
    elif fault=='not_list':value['selected_names']=tuple(NAMES[:2])
    elif fault=='bool_name':value['selected_names']=[True]
    elif fault=='unknown_name':value['selected_names']=['Chain.unknown.1234']
    elif fault=='duplicate':value['selected_names']=[NAMES[0],NAMES[0]]
    elif fault=='order':value['selected_names']=[NAMES[1],NAMES[0]]
    elif fault=='too_many':value['selected_names']=NAMES+[NAMES[0]]
    with pytest.raises(ValueError):entry.validate_atomic_support_batch(value)


def test_catalog_is_pinned_and_matches_real_production_registry(tmp_path):
    encoded=json.dumps(CATALOG,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
    assert hashlib.sha256(encoded).hexdigest()==entry.ATOMIC_SUPPORT_UNIVERSE_SHA256
    assert len(NAMES)==len(set(NAMES))==56
    assert [int(row['rva'],16)for row in CATALOG]==sorted(int(row['rva'],16)for row in CATALOG)
    caps=tmp_path/'caps.json';output=tmp_path/'plans.json'
    caps.write_text(json.dumps(dict(version=1,raw_collection='all',diagnostic_observer_version=1,
        support_observer_version=1,projection_leaf_byte_array_version=1,
        lowered_projections=['live_scope_guards','same_point_class_ancestry','open_parent_checkpoint',
            'token_host_and_character_form','full_native_binding','current_buff_and_blackboard_keys',
            'consumer_edge_evidence'])),encoding='utf-8')
    run=subprocess.run(['node','tests/native_support_production_plan_fixture.js',str(caps),str(output)],
        cwd=ROOT,capture_output=True,timeout=45)
    assert run.returncode==0,run.stderr.decode('utf-8',errors='replace')
    plans=json.loads(output.read_text(encoding='utf-8'))['plans']
    actual={plan['name']for plan in plans if plan['profile']=='support_observer'}
    assert actual==set(NAMES)


def test_changed_catalog_is_rejected(tmp_path,monkeypatch):
    path=tmp_path/'catalog.json';rows=deepcopy(CATALOG);rows[0]['name']='Chain.unknown.1234'
    path.write_text(json.dumps(rows),encoding='utf-8');monkeypatch.setattr(entry,'ATOMIC_SUPPORT_CATALOG',path)
    with pytest.raises(ValueError,match='fingerprint'):entry.validate_atomic_support_batch(selection())


def test_no_environment_activation_and_no_default_marker(tmp_path,monkeypatch):
    monkeypatch.setenv('ARKDPS_ATOMIC_SUPPORT_BATCH',json.dumps(selection()))
    assert entry.atomic_support_batch(tmp_path)is None
    root=installed_manifest(tmp_path,version='1.0.0-rc.55')
    assert entry.atomic_support_batch(root)is None


@pytest.mark.parametrize('fault',['no_label','bad_label','no_main','no_nominal','no_shield',
    'no_collection_marker','integer_marker','diagnostics','diagnostic_environment','null_batch'])
def test_runtime_rejects_public_incomplete_or_diagnostic_profiles(tmp_path,monkeypatch,fault):
    value=profile()
    if fault=='no_label':del value['dev_build_label']
    elif fault=='bad_label':value['dev_build_label']='033'
    elif fault=='no_main':value['atomic_hp_main']=False
    elif fault=='no_nominal':value['atomic_nominal_result']=False
    elif fault=='no_shield':value['atomic_shield_total']=False
    elif fault=='no_collection_marker':del value['atomic_support_batch_collection_only']
    elif fault=='integer_marker':value['atomic_support_batch_collection_only']=1
    elif fault=='diagnostics':value['atomic_diagnostics']=True
    elif fault=='diagnostic_environment':monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS','1')
    elif fault=='null_batch':value['atomic_support_batch']=None
    root=installed_manifest(tmp_path,**value)
    with pytest.raises(ValueError):entry.atomic_support_batch(root)


def test_standalone_collection_marker_is_invalid(tmp_path):
    root=installed_manifest(tmp_path,atomic_support_batch_collection_only=True)
    with pytest.raises(ValueError):entry.atomic_support_batch(root)


def test_no_support_profile_overrides_pc_writer(tmp_path, monkeypatch):
    root = installed_manifest(tmp_path, **profile())
    assert entry.atomic_support_batch(root) == selection()
    assert entry.atomic_diagnostics(root) is False
    for mode in ('0', '1'):
        monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', mode)
        with pytest.raises(ValueError, match='C8 manifest'):
            native_hook_source._native_source(root)
    with pytest.raises(ValueError, match='forbids'):
        entry.atomic_support_batch(root)


@pytest.mark.parametrize('options',[
    {},{'dev_label':'33'},dict(dev_label='33',atomic_hp_main=True),
    dict(dev_label='33',**CAPABILITIES,atomic_diagnostics=True),
    *[dict(dev_label='33',**CAPABILITIES,**variant)for variant in
      ({'with_events':False},{'internal_backend':True},{'with_native_events':True},{'with_native_hooks':True})],
])
def test_invalid_package_rejected_before_inputs(tmp_path,monkeypatch,options):
    monkeypatch.setattr(package,'candidate_head',lambda _:pytest.fail('build reached'))
    with pytest.raises(TypeError, match="unexpected keyword argument 'atomic_support_batch'"):
        package.build(tmp_path/'out',version='1.0.0',atomic_support_batch=selection(),**options)
    assert not(tmp_path/'out').exists()


def test_standard_build_excludes_private_catalog_and_support_profile(tmp_path, monkeypatch):
    bundle = standard_package(tmp_path, monkeypatch, '33', atomic_support_batch=selection(), **CAPABILITIES)
    assert '分批观测' not in (bundle / 'README.txt').read_text(encoding='utf-8-sig')


def test_embedded_smoke_refuses_explicit_support_profile(tmp_path, monkeypatch):
    embedded_smoke(tmp_path, monkeypatch, expected_atomic_support_batch=selection())


def test_cli_rejects_support_profile_including_oversize_json(tmp_path, monkeypatch):
    path = tmp_path / 'batch.json'
    for payload in (json.dumps(selection()).encode(), b' ' * 65537):
        path.write_bytes(payload)
        cli_without_profile(tmp_path, monkeypatch, True, '--atomic-support-batch', str(path))


def test_repeated_json_keys_and_diagnostic_environment_are_not_a_hidden_override(tmp_path, monkeypatch):
    path = tmp_path / 'batch.json'
    path.write_text('{"version":0,' + json.dumps(selection())[1:], encoding='utf-8')
    with monkeypatch.context() as cli:
        cli_without_profile(tmp_path, cli, True, '--atomic-support-batch', str(path))
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS', '1')
    monkeypatch.setattr(package, 'candidate_head', lambda _: pytest.fail('build reached'))
    with pytest.raises(TypeError, match="unexpected keyword argument 'atomic_support_batch'"):
        package.build(tmp_path/'out',version='1.0.0',dev_label='33',atomic_support_batch=selection(),**CAPABILITIES)


@pytest.mark.parametrize('native_pc',[False,True])
def test_frida_transports_refuse_batch_before_import_or_attach(tmp_path,monkeypatch,native_pc):
    import event_observer
    root=installed_manifest(tmp_path,**profile())
    monkeypatch.setattr(event_observer,'__file__',str(root/'event_observer.py'))
    observer=(event_observer.NativePcFridaObserver(SimpleNamespace(),root=root)if native_pc
              else event_observer.FridaEventObserver(SimpleNamespace(),'owned-remote'))
    monkeypatch.setattr(observer,'_attach_session',lambda *_:pytest.fail('batch attached Frida'))
    with pytest.raises(ValueError,match='C8 manifest'):observer.start()
    assert observer.status==event_observer.ObserverStatus.STOPPED and observer.session is None
    if native_pc:
        assert not observer._attempted


@pytest.mark.parametrize('prepared',[False,True])
def test_arkpie_refuses_retired_manifest_before_process_or_prepared_claim(tmp_path,prepared):
    root=installed_manifest(tmp_path,**profile())
    material=SimpleNamespace(_claim=lambda *_:pytest.fail('claimed a prepared session')) if prepared else None
    observer=native_hook_source.NativeHookEventProbe(SimpleNamespace(),root=root,prepared=material)
    with pytest.raises(ValueError,match='C8 manifest'):
        observer.start()
    assert not observer._attempted and observer.status==native_hook_source.ObserverStatus.STOPPED


@pytest.mark.parametrize('variant',['frida','feed','override'])
def test_pc_source_refuses_alternate_batch_paths_before_watcher_or_feed(tmp_path,monkeypatch,variant):
    from native_pc import event_source
    root=installed_manifest(tmp_path,**profile())
    factory=(lambda *_:pytest.fail('override used'))if variant=='override'else None
    source=event_source.PcEventSource(tmp_path/'state',collector_root=root,observer_factory=factory)
    for name in ('_native_pc_hook_runtime','_native_pc_frida_runtime'):
        monkeypatch.setattr(event_source,name,lambda *a,**kw:pytest.fail('runtime created'))
    options=dict(enabled=True,backend='native',game_root=tmp_path/'game')
    if variant=='frida':options['backend']='frida'
    if variant=='feed':options['feed_path']=tmp_path/'must-not-open.jsonl'
    with pytest.raises(ValueError,match='C8 manifest'):source.select(**options)
    assert source.runtime is None
    assert not(tmp_path/'state').exists()and not(tmp_path/'must-not-open.jsonl').exists()


def test_only_valid_ledger_can_start_native_path_and_disabled_can_stop(tmp_path,monkeypatch):
    from native_pc import event_source
    root=installed_manifest(tmp_path,**profile())
    calls=[]
    runtime=SimpleNamespace(start=lambda:calls.append('start'),close=lambda:calls.append('close'),observer_factory=object())
    monkeypatch.setattr(event_source,'_native_pc_hook_runtime',lambda *a,**kw:runtime)
    source=event_source.PcEventSource(tmp_path/'state',collector_root=root)
    with pytest.raises(ValueError, match='C8 manifest'):
        source.select(enabled=True,backend='native',game_root=tmp_path/'game')
    assert not calls
    (root.parent / 'metadata/release.json').write_text('{"pc_settlement_version":8}', encoding='utf-8')
    assert source.select(enabled=True,backend='native',game_root=tmp_path/'game')is runtime.observer_factory
    assert calls==['start']
    assert source.select(enabled=False,backend='frida',feed_path='ignored.jsonl')is None
    assert calls==['start','close']and source.runtime is None


def test_nonbatch_override_and_feed_selection_remain_available(tmp_path):
    from native_pc.event_source import PcEventSource
    override=lambda *_:None
    source=PcEventSource(tmp_path/'state',collector_root=tmp_path/'collector',observer_factory=override)
    assert source.select(enabled=True,backend='native',feed_path=tmp_path/'feed.jsonl')is override
    feed_source=PcEventSource(tmp_path/'other-state',collector_root=tmp_path/'collector')
    assert callable(feed_source.select(enabled=True,backend='native',feed_path=tmp_path/'feed.jsonl'))
