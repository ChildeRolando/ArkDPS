"""Owned pure gate proof; actual DLL/QuickJS sampler has a separate receipt."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('mutation',[None,'discard_suppressed_depth','discard_quiet_proof'])
def test_support_gate_keeps_real_grace_concurrency_and_ordinary_sampling_evidence(tmp_path,mutation):
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
               '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread','-Wl,--stack,16777216']
              if clang.is_file() else [shutil.which('g++')] if shutil.which('g++') else None)
    candidates=[Path(os.environ.get('ARKDPS_NATIVE_JSON_HEADER',str(ROOT/'runtime/async-build/stage/json.hpp'))),
                ROOT/'runtime/atomic-ledger-formula-nominal/native/dependencies/json.hpp']
    header=next((p for p in candidates if p.is_file()),None)
    if compiler is None or header is None:pytest.skip('requires cached compiler/JSON header; no download')
    assert sha256(header.read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    native=ROOT/'native_pc/native_event_runtime';include=native
    if mutation:
        include=tmp_path/'mutant';include.mkdir()
        for source in native.glob('*.h'):shutil.copyfile(source,include/source.name)
        path=include/('engine_capture_lane.h'if mutation=='discard_suppressed_depth'else'engine_capture_pipeline.h')
        source=path.read_text(encoding='utf-8')
        old,new=(('const auto physical_depth=std::uint64_t(depth)+suppressed;',
                  '(void)suppressed;const auto physical_depth=std::uint64_t(depth);')if mutation=='discard_suppressed_depth'
                 else('return own_quiet_proof && replay_stacks_closed',
                      '(void)own_quiet_proof;return replay_stacks_closed'))
        assert old in source;path.write_text(source.replace(old,new),encoding='utf-8')
    binary=tmp_path/'support-gate.exe'
    build=subprocess.run([*compiler,'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror',
        '-I',str(include),'-I',str(header.parent),str(ROOT/'tests/native_support_gate_owned.cpp'),
        str(native/'native_capture.cpp'),'-o',str(binary)],capture_output=True,text=True,timeout=60)
    assert build.returncode==0,build.stdout+build.stderr
    result=subprocess.run([str(binary)],capture_output=True,text=True,timeout=15)
    assert 'VALID_EXECUTION owned gate setup'in result.stdout,(result.returncode,result.stdout,result.stderr)
    if mutation:
        assert result.returncode==7 and 'SEMANTIC_REJECTION'in result.stdout,result.stdout+result.stderr
        assert ('false concurrent entry'if mutation=='discard_suppressed_depth'else'laundered quiet proof')in result.stdout
    else:
        assert result.returncode==0 and 'PASS_SUPPORT_GATE'in result.stdout,result.stdout+result.stderr
