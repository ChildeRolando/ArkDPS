"""Compile the real plan parser/walker and exercise only owned memory."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_native_inline_array_owns_slots_and_rejects_incomplete_or_changing_trees(tmp_path):
    clang = Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler = ([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
                 '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread'] if clang.is_file() else
                [shutil.which('g++')] if shutil.which('g++') else None)
    headers = [Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER', str(ROOT/'runtime/async-build/stage/json.hpp'))),
               ROOT/'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header = next((path for path in headers if path.is_file()),None)
    if compiler is None or header is None:
        pytest.skip('owned C++ test requires a compiler and pinned cached JSON header')
    assert sha256(header.read_bytes()).hexdigest() == '9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    source = ROOT/'native_pc/native_event_runtime'
    binary = tmp_path/'inline-array.exe'
    build = subprocess.run([*compiler,'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror',
        '-I',str(source),'-I',str(header.parent),str(ROOT/'tests/native_capture_inline_array.cpp'),
        str(source/'native_capture.cpp'),'-o',str(binary)],capture_output=True,text=True,timeout=90)
    assert build.returncode == 0,build.stdout+build.stderr
    result = subprocess.run([str(binary)],capture_output=True,text=True,timeout=15)
    assert result.returncode == 0,result.stdout+result.stderr
    assert 'PASS inline array:' in result.stdout
    print(result.stdout.strip())
