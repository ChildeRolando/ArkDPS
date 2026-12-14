"""Actual producer recipe must pass the native compiler before any live run."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT=Path(__file__).resolve().parents[1]


def test_real_action_dispatch_trace_recipe_requires_its_native_count_guards(tmp_path):
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
               '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread','-Wl,--stack,16777216']
              if clang.is_file() else [shutil.which('g++')] if shutil.which('g++') else None)
    headers=[Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER',str(ROOT/'runtime/async-build/stage/json.hpp'))),
             ROOT/'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header=next((path for path in headers if path.is_file()),None)
    node=shutil.which('node')
    if compiler is None or header is None or node is None:
        pytest.skip('requires Node, compiler and pinned cached JSON header; no download')
    assert sha256(header.read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    native=ROOT/'native_pc/native_event_runtime';binary=tmp_path/'shield-trace-plan.exe'
    build=subprocess.run([*compiler,'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror',
        '-I',str(native),'-I',str(header.parent),str(ROOT/'tests/native_shield_trace_plan_compile.cpp'),
        str(native/'native_capture.cpp'),'-o',str(binary)],capture_output=True,text=True,timeout=60)
    assert build.returncode==0,build.stdout+build.stderr
    capabilities=tmp_path/'capabilities.json'
    result=subprocess.run([str(binary)],check=True,capture_output=True,timeout=10)
    capabilities.write_bytes(result.stdout)
    recipe=tmp_path/'actual-recipe.json'
    generated=subprocess.run([node,str(ROOT/'tests/native_shield_trace_plan_fixture.js'),str(capabilities),str(recipe)],
        cwd=ROOT,capture_output=True,text=True,timeout=30)
    assert generated.returncode==0,generated.stdout+generated.stderr
    original=recipe.read_bytes();plan=json.loads(original)
    assert plan['contract']['complete']is True and plan['contract']['profile']=='formula'
    assert 'not native initialization or gameplay proof' in plan['compiler_fixture_limits']['scope']
    checked=subprocess.run([str(binary),str(recipe)],capture_output=True,text=True,timeout=20)
    assert checked.returncode==0,checked.stdout+checked.stderr
    report=json.loads(checked.stdout)
    assert report['result']=='PASS'and report['plan']=='Total.action_dispatch'
    assert report['profile']=='formula'and report['cold_compiled']is True
    assert len(report['strict_guard_negatives'])==6
    assert all(row['rejected_by_real_compiler']is True for row in report['strict_guard_negatives'])
    assert recipe.read_bytes()==original
