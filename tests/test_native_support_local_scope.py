"""Native local support mechanics and real C ingress/QuickJS packed replay, no game."""
from hashlib import sha256
from pathlib import Path
import json
import os
import shutil
import subprocess
import pytest

from native_ledger_quickjs import dependency_cache, native_ledger_stage

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('engine',[False,True])
def test_native_local_support_has_own_proof_without_shared_scope_claims(tmp_path,engine,tmp_path_factory):
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
        '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread']if os.name=='nt'and clang.is_file()
        else [shutil.which('g++')]if shutil.which('g++')else None)
    if compiler is None:pytest.skip('requires existing compiler; no download')
    native=ROOT/'native_pc/native_event_runtime'
    cache = dependency_cache()
    headers = [Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER', str(ROOT/'runtime/async-build/stage/json.hpp'))),
               cache / 'json.hpp']
    header=next((p for p in headers if p.is_file()),None)
    if header is None:pytest.skip('requires pinned cached JSON header; no download')
    assert sha256(header.read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    source=ROOT/'tests'/('native_support_local_scope_engine.cpp'if engine else'native_support_local_scope.cpp')
    binary=tmp_path/'support-local.exe'
    command=[*compiler,'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror','-Wno-unused-function',
        '-I',str(native),'-isystem',str(header.parent)]
    if os.name=='nt':command+=['-Wl,--stack,16777216']
    dependencies=[]
    if engine:
        stage = native_ledger_stage(tmp_path_factory.getbasetemp())
        dependencies = [stage / f'object-{i}.o' for i in range(5)]
        dirs = (stage, stage/'quickjs-headers')
        command +=[part for path in sorted(dirs)for part in('-isystem',str(path))]
    command +=[str(source),str(native/'native_capture.cpp'),*map(str,dependencies)]
    if engine:command+=['-lpsapi']
    command+=['-o',str(binary)]
    inputs=[source,ROOT/'tests/native_support_observer_owned.cpp',ROOT/'tests/native_support_gate_engine.cpp',
        *native.glob('*.h'),*native.glob('quickjs-*.json'),native/'build.py',native/'native_capture.cpp',native/'engine.cpp',native/'bridge.js',
        native/'publication.js', ROOT/'event_probe_store.js', *dependencies]
    digest=lambda p:sha256(p.read_bytes()).hexdigest()
    pins={str(p):digest(p)for p in inputs}
    compiled=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=90)
    assert compiled.returncode==0,f'{command!r}\n{compiled.stdout}{compiled.stderr}'
    run=subprocess.run([str(binary)],cwd=ROOT,capture_output=True,text=True,timeout=20)
    if engine:
        # The included gate fixture exercises ingress closing while a filtered
        # observer is returning. Its real leave must retain the lane owner.
        gate = subprocess.run([str(binary), 'suppressed_fresh'], cwd=ROOT, capture_output=True,
                              text=True, timeout=20)
        assert gate.returncode == 0 and 'PASS_ACTUAL_SUPPORT_GATE' in gate.stdout, (gate.stdout, gate.stderr)
    assert pins=={str(p):digest(p)for p in inputs},'source drift during native test'
    (tmp_path/'receipt.json').write_text(json.dumps({'scope':'C++ compiler/walker and actual C ingress/packed replay with MinHook/assembly stubs; no game',
        'engine':engine,'command':command,'source_sha256':pins,'binary_sha256':digest(binary),'stdout':run.stdout,'stderr':run.stderr,'exit_code':run.returncode},indent=2),encoding='utf-8')
    assert run.returncode==0,(run.returncode,run.stdout,run.stderr)
    assert ('PASS_ACTUAL_SUPPORT_LOCAL_SCOPE'if engine else'PASS support local scope:')in run.stdout
    print(run.stdout.strip())
