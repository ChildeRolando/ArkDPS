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
from test_atomic_ledger_build_flag import _inputs, package
from test_atomic_nominal_result_activation import installed_manifest
from test_native_hooks_package import fake_build_environment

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


def test_source_prefix_is_explicit_and_default_bytes_are_unchanged(tmp_path,monkeypatch):
    monkeypatch.setattr(native_hook_source,'assemble_probe_source',
        lambda *args,**kwargs:SimpleNamespace(source='// existing owned source'))
    root=installed_manifest(tmp_path,dev_build_label='33',**CAPABILITIES)
    _,full=native_hook_source._native_source(root)
    manifest=json.loads((root.parent/'metadata/release.json').read_text(encoding='utf-8'))
    manifest.update(atomic_support_batch=selection(),atomic_support_batch_collection_only=True)
    (root.parent/'metadata/release.json').write_text(json.dumps(manifest),encoding='utf-8')
    _,batch=native_hook_source._native_source(root)
    line=PREFIX+json.dumps(selection(),ensure_ascii=True,separators=(',',':'))+';\n'
    assert batch.count(line)==1 and batch.replace(line,'',1)==full
    assert entry.atomic_diagnostics(root)is False
    assert 'globalThis.arkdpsAtomicDiagnostics = true;\n'not in batch
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS','1')
    with pytest.raises(ValueError,match='forbids'):native_hook_source._native_source(root)


@pytest.mark.parametrize('options',[
    {},{'dev_label':'33'},dict(dev_label='33',atomic_hp_main=True),
    dict(dev_label='33',**CAPABILITIES,atomic_diagnostics=True),
    *[dict(dev_label='33',**CAPABILITIES,**variant)for variant in
      ({'with_events':False},{'internal_backend':True},{'with_native_events':True},{'with_native_hooks':True})],
])
def test_invalid_package_rejected_before_inputs(tmp_path,monkeypatch,options):
    monkeypatch.setattr(package,'candidate_head',lambda _:pytest.fail('build reached'))
    with pytest.raises(ValueError):package.build(tmp_path/'out',version='1.0.0',atomic_support_batch=selection(),**options)
    assert not(tmp_path/'out').exists()


def test_batch_readme_manifest_catalog_and_embedded_expected_profile(tmp_path,monkeypatch):
    env=fake_build_environment(tmp_path,monkeypatch)
    shutil_catalog=env.root/'native_pc/atomic_support_catalog.json'
    shutil_catalog.write_bytes(entry.ATOMIC_SUPPORT_CATALOG.read_bytes())
    wheel,server,license_file=_inputs(tmp_path)
    (env.root/'vendor/frida/COPYING').write_text('owned license')
    monkeypatch.setattr(package,'pinned_input',lambda path,**kwargs:path)
    monkeypatch.setattr(package,'check',lambda *args:None)
    def gadget(destination,**kwargs):
        destination.mkdir(parents=True);(destination/'FridaGadget.dll').write_bytes(b'owned-gadget')
    monkeypatch.setattr(package,'stage_gadget',gadget)
    seen={};monkeypatch.setattr(package,'verify_native_hooks_release',lambda *a,**kw:seen.update(kw)or{'verified':True})
    batch=selection()
    bundle=package.build(tmp_path/'out',version='1.0.0',dev_label='33',atomic_support_batch=batch,
        **CAPABILITIES,python_zip=env.python_zip,frida_wheel=wheel,frida_server=server,
        frida_server_license=license_file,native_hook_dll=env.dll)
    manifest=json.loads((bundle/'metadata/release.json').read_text(encoding='utf-8'))
    assert manifest['atomic_support_batch']==batch and manifest['atomic_support_batch_collection_only']is True
    assert manifest['atomic_diagnostics']is False
    assert 'collector/native_pc/atomic_support_catalog.json'in manifest['files']
    assert (bundle/'collector/native_pc/atomic_support_catalog.json').read_bytes()==entry.ATOMIC_SUPPORT_CATALOG.read_bytes()
    assert 'SUPPORT BATCH COLLECTION ONLY'in(bundle/'README.txt').read_text(encoding='utf-8-sig')
    assert 'Shield totals use independently closed'not in(bundle/'README.txt').read_text(encoding='utf-8-sig')
    assert entry.atomic_support_batch(bundle/'collector')==batch
    assert seen['expected_atomic_support_batch']==batch


def test_embedded_smoke_checks_exact_batch(tmp_path,monkeypatch):
    calls=[]
    def run(command,**kwargs):
        calls.append(command)
        replies=[dict(kind='hello',ok=True,result=dict(frida=package.FRIDA_VERSION)),
            dict(kind='snapshot',ok=True,state=dict(effective_connection_config=dict(platform='native_pc',native_pc_event_backend='native'))),
            dict(kind='bye',ok=True)]
        return SimpleNamespace(stdout='\n'.join(json.dumps(x)for x in replies),returncode=0)
    monkeypatch.setattr(package.subprocess,'run',run)
    value=selection(0)
    receipt=package.verify_native_hooks_release(tmp_path/'bundle',tmp_path/'inputs',{},expected_atomic_support_batch=value)
    assert 'assert atomic_support_batch(Path.cwd() / "collector") == '+repr(value)+'\n'in calls[0][-1]
    assert receipt['atomic_support_batch']==value and receipt['atomic_support_batch_collection_only']is True


def test_cli_reads_only_explicit_json_and_passes_canonical_object(tmp_path,monkeypatch):
    path=tmp_path/'batch.json';path.write_text(json.dumps(selection()),encoding='utf-8')
    calls=[];monkeypatch.setattr(package,'build',lambda *a,**kw:calls.append(kw))
    monkeypatch.setattr(sys,'argv',['package_windows.py','--atomic-support-batch',str(path),
        '--dev-label','33','--atomic-hp-main','--atomic-nominal-result','--atomic-shield-total'])
    package.main()
    assert calls[0]['atomic_support_batch']==selection()
    path.write_bytes(b' '*65537)
    with pytest.raises(ValueError,match='limit'):package.read_atomic_support_batch(path)


def test_repeated_json_keys_and_diagnostic_environment_are_not_a_hidden_override(tmp_path,monkeypatch):
    path=tmp_path/'batch.json'
    path.write_text('{"version":0,'+json.dumps(selection())[1:],encoding='utf-8')
    with pytest.raises(ValueError,match='duplicate'):package.read_atomic_support_batch(path)
    monkeypatch.setenv('ARKDPS_ATOMIC_DIAGNOSTICS','1')
    monkeypatch.setattr(package,'candidate_head',lambda _:pytest.fail('build reached'))
    with pytest.raises(ValueError,match='without diagnostics'):
        package.build(tmp_path/'out',version='1.0.0',dev_label='33',atomic_support_batch=selection(),**CAPABILITIES)


@pytest.mark.parametrize('native_pc',[False,True])
def test_frida_transports_refuse_batch_before_import_or_attach(tmp_path,monkeypatch,native_pc):
    import event_observer
    root=installed_manifest(tmp_path,**profile())
    monkeypatch.setattr(event_observer,'__file__',str(root/'event_observer.py'))
    observer=(event_observer.NativePcFridaObserver(SimpleNamespace())if native_pc
              else event_observer.FridaEventObserver(SimpleNamespace(),'owned-remote'))
    monkeypatch.setattr(observer,'_attach_session',lambda *_:pytest.fail('batch attached Frida'))
    with pytest.raises(RuntimeError,match='分批观测包仅支持'):observer.start()
    assert observer.status==event_observer.ObserverStatus.STOPPED and observer.session is None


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
    with pytest.raises(RuntimeError,match='分批观测包仅支持'):source.select(**options)
    assert source.runtime is None
    assert not(tmp_path/'state').exists()and not(tmp_path/'must-not-open.jsonl').exists()


def test_batch_native_path_starts_normally_and_disabled_can_stop(tmp_path,monkeypatch):
    from native_pc import event_source
    root=installed_manifest(tmp_path,**profile())
    calls=[]
    runtime=SimpleNamespace(start=lambda:calls.append('start'),close=lambda:calls.append('close'),observer_factory=object())
    monkeypatch.setattr(event_source,'_native_pc_hook_runtime',lambda *a,**kw:runtime)
    source=event_source.PcEventSource(tmp_path/'state',collector_root=root)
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
