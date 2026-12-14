"""Exercise the production C++ compiler/pipeline against owned memory only."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]

def test_diagnostic_observer_never_borrows_business_graphs_or_publication_claim(tmp_path):
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
               '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread','-Wl,--stack,16777216']
              if clang.is_file() else [shutil.which('g++')] if shutil.which('g++') else None)
    headers=[Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER',str(ROOT/'runtime/async-build/stage/json.hpp'))),
             ROOT/'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header=next((path for path in headers if path.is_file()),None)
    if compiler is None or header is None:
        pytest.skip('requires compiler and pinned cached JSON header; no download')
    assert sha256(header.read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    native=ROOT/'native_pc/native_event_runtime';binary=tmp_path/'diagnostic-observer.exe'
    build=subprocess.run([*compiler,'-std=c++17','-static','-O2','-pthread','-Wall','-Wextra','-Werror',
        '-I',str(native),'-I',str(header.parent),str(ROOT/'tests/native_diagnostic_observer_owned.cpp'),
        str(native/'native_capture.cpp'),'-o',str(binary)],capture_output=True,text=True,timeout=60)
    assert build.returncode==0,build.stdout+build.stderr
    result=subprocess.run([str(binary)],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,(result.returncode,result.stdout,result.stderr)
    assert 'PASS diagnostic observer: 17 forbidden contracts' in result.stdout
