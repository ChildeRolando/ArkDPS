"""Real C++ leaf-byte capture and optional cached QuickJS; self-owned memory only."""
from pathlib import Path
from hashlib import sha256
import os
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('quickjs',[False,True])
def test_native_leaf_byte_array_bulk_capture_keeps_owned_guards(tmp_path,quickjs):
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
        '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread']if os.name=='nt'and clang.is_file()
        else [shutil.which('g++')]if shutil.which('g++')else None)
    if compiler is None:pytest.skip('requires cached clang GNU toolchain or existing g++')
    native=ROOT/'native_pc/native_event_runtime'
    headers=[Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER',str(ROOT/'runtime/async-build/stage/json.hpp'))),
        ROOT/'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header=next((p for p in headers if p.is_file()),None)
    if header is None:pytest.skip('requires pinned cached JSON header; no download')
    assert sha256(header.read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    stage=ROOT/'runtime/atomic-ledger-dev30-offline/native-build-v2/cached-stage'
    objects=[stage/f'object-{i}.o' for i in range(5)]
    if quickjs and not all(p.is_file()for p in objects):pytest.skip('requires cached QuickJS objects; no download')
    binary=tmp_path/'leaf-bytes.exe'
    command=[*compiler,'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror','-I',str(native),'-I',str(header.parent)]
    if os.name=='nt':command+=['-Wl,--stack,16777216']
    if quickjs:command+=['-DARKDPS_LEAF_QUICKJS','-isystem',str(stage/'quickjs-headers'),'-I',str(stage)]
    command +=[str(ROOT/'tests/native_capture_leaf_bytes.cpp'),str(native/'native_capture.cpp')]
    if quickjs:command +=[str(p)for p in objects]
    command +=['-o',str(binary)]
    build=subprocess.run(command,capture_output=True,text=True,timeout=90)
    assert build.returncode==0,f'build failed ({build.returncode}): {command!r}\n{build.stdout}{build.stderr}'
    run=subprocess.run([str(binary)],capture_output=True,text=True,timeout=15)
    assert run.returncode==0,(run.returncode,run.stdout,run.stderr)
    assert 'PASS leaf bytes:'in run.stdout
    if quickjs:assert 'actual QuickJS owned reads'in run.stdout
    print(run.stdout.strip())
