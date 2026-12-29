"""Main-path adoption is a separate explicit development capability."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from native_pc.legacy_profiles import atomic_hp_main, atomic_ledger_wire
from native_pc import native_hook_source
from test_atomic_ledger_build_flag import _inputs, package
from test_native_hooks_package import fake_build_environment

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('value,expected', [(True,True),(False,False),(1,False),('true',False),(None,False)])
def test_manifest_requires_literal_main_boolean(tmp_path,monkeypatch,value,expected):
    monkeypatch.delenv('ARKDPS_ATOMIC_HP_MAIN',raising=False)
    monkeypatch.delenv('ARKDPS_ATOMIC_LEDGER_WIRE',raising=False)
    root=tmp_path/'install'/'collector';root.mkdir(parents=True)
    metadata=root.parent/'metadata';metadata.mkdir()
    (metadata/'release.json').write_text(json.dumps({'atomic_hp_main':value}),encoding='utf-8')
    assert atomic_hp_main(root) is expected
    assert atomic_ledger_wire(root) is expected


def test_env_main_implies_ledger_without_changing_the_frozen_native_environment(monkeypatch):
    monkeypatch.delenv('ARKDPS_ATOMIC_HP_MAIN',raising=False)
    before=native_hook_source._effective_native_environment()
    _,off=native_hook_source._native_source(ROOT,None)
    assert not off.startswith('globalThis.arkdpsAtomicHpMain = true;')
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN','1')
    _,on=native_hook_source._native_source(ROOT,None)
    assert on.startswith('globalThis.arkdpsAtomicLedgerWire = true;\nglobalThis.arkdpsAtomicHpMain = true;\n')
    assert native_hook_source._effective_native_environment()==before


def test_frida_submits_the_same_explicit_main_flag(monkeypatch):
    import event_observer as module
    monkeypatch.setenv('ARKDPS_ATOMIC_HP_MAIN','1')
    monkeypatch.setitem(sys.modules,'frida',SimpleNamespace(__version__='17.26.1'))
    seen=[]
    class Script:
        def on(self,kind,callback):self.callback=callback
        def load(self):self.callback({'type':'send','payload':{'ready':True}},None)
    class Session:
        is_detached = False

        def on(self,*args):pass
        def create_script(self,source):seen.append(source);return Script()
    diagnostics=SimpleNamespace(connection_ok=True,version_status=module.VersionStatus.COMPATIBLE)
    observer=module.FridaEventObserver(SimpleNamespace(diagnostics=diagnostics),None)
    monkeypatch.setattr(observer,'_attach_session',lambda _:Session())
    monkeypatch.setattr(observer,'_probe_source',lambda:'// owned fixture')
    observer.start()
    assert 'globalThis.arkdpsAtomicHpMain = true;' in seen[0]
    assert 'globalThis.arkdpsAtomicLedgerWire = true;' in seen[0]


@pytest.mark.parametrize('changes', [{},{'with_events':False},{'internal_backend':True},
                                      {'with_native_hooks':True},{'with_native_events':True}])
def test_main_mode_cannot_be_an_unlabeled_or_other_backend_release(tmp_path,changes):
    options=dict(version='1.0.0',atomic_hp_main=True)
    if changes:options['dev_label']='11'
    options.update(changes)
    with pytest.raises(ValueError,match='development build'):package.build(tmp_path/'out',**options)


def test_labeled_main_package_declares_both_gates_and_runs_matching_offline_check(tmp_path,monkeypatch):
    env=fake_build_environment(tmp_path,monkeypatch)
    wheel,server,license_file=_inputs(tmp_path)
    (env.root/'vendor/frida/COPYING').write_text('owned license',encoding='utf-8')
    monkeypatch.setattr(package,'pinned_input',lambda path,**kwargs:path)
    monkeypatch.setattr(package,'check',lambda *args:None)
    def gadget(destination,**kwargs):
        destination.mkdir(parents=True);(destination/'FridaGadget.dll').write_bytes(b'owned-gadget')
    monkeypatch.setattr(package,'stage_gadget',gadget)
    seen={}
    monkeypatch.setattr(package,'verify_native_hooks_release',lambda *a,**kw:seen.update(kw) or {'verified':True})
    bundle=package.build(tmp_path/'out',version='1.0.0',dev_label='11',atomic_hp_main=True,
        python_zip=env.python_zip,frida_wheel=wheel,frida_server=server,frida_server_license=license_file,
        native_hook_dll=env.dll)
    manifest=json.loads((bundle/'metadata/release.json').read_text(encoding='utf-8'))
    assert manifest['atomic_hp_main'] is manifest['atomic_ledger_wire'] is True
    assert manifest['dev_build_label']=='11' and 'update_protocol' not in manifest
    assert seen=={'expected_atomic':True,'expected_atomic_hp_main':True}
    assert (bundle/'collector/atomic_hp.py').is_file()
    assert (bundle/'collector/atomic_resources.py').is_file()
