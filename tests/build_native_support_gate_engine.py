"""Actual C entry/leave and QuickJS sampler over owned memory, without a game.

Uses the root's single-build cached dependencies. Assembly/MinHook are stubbed;
the real-DLL smoke remains a separate required acceptance receipt.
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
def main():
    parser=ArgumentParser();parser.add_argument('--stage',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    stage=args.stage.resolve();output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    native=ROOT/'native_pc/native_event_runtime';source=ROOT/'tests/native_support_gate_engine.cpp'
    clang=Path('C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe')
    compiler=([str(clang),'--target=x86_64-w64-windows-gnu','--sysroot=C:/msys64/ucrt64',
               '-femulated-tls','-fuse-ld=lld','--rtlib=libgcc','-pthread','-Wl,--stack,16777216']
              if clang.is_file()else[shutil.which('g++')])
    # Root copies build stage layout verbatim. Locate only dependency files,
    # never select or execute the compiled engine/assembly/MinHook objects.
    find=lambda name:next(stage.rglob(name))
    quickjs=find('quickjs.h');json_header=find('json.hpp');minhook=find('MinHook.h')
    assert sha256(json_header.read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
    objects=[find(f'object-{i}.o')for i in range(5)]
    # QuickJS's source directory contains a text file named "version", which
    # would shadow the C++ <version> header. Expose only actual cached headers.
    quickjs_headers=output/'quickjs-headers';quickjs_headers.mkdir(exist_ok=True)
    for path in quickjs.parent.glob('*.h'):shutil.copyfile(path,quickjs_headers/path.name)
    include_dirs={stage,quickjs_headers,json_header.parent,minhook.parent,find('bridge_source.h').parent}
    binary=output/'actual-support-gate.exe'
    command=[*compiler,'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror','-Wno-unused-function',
             '-I',str(native),*[part for path in sorted(include_dirs)for part in ('-isystem',str(path))],
             str(source),str(native/'native_capture.cpp'),*map(str,objects),'-lpsapi','-o',str(binary)]
    inputs=[source,*native.glob('*.h'),native/'engine.cpp',native/'native_capture.cpp',
            native/'bridge.js',native/'publication.js',ROOT/'event_probe_store.js']
    digest=lambda path:sha256(path.read_bytes()).hexdigest()
    hashes={str(path.relative_to(ROOT)):digest(path)for path in inputs}
    build=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=90)
    (output/'build.log').write_text(build.stdout+build.stderr,encoding='utf-8')
    assert build.returncode==0,(build.returncode,build.stdout,build.stderr)
    assert hashes=={str(path.relative_to(ROOT)):digest(path)for path in inputs},'source drift during compilation'
    receipt={'scope':'actual C ingress/leave, owned replay, QuickJS sampling/publication; stubbed MinHook/assembly, no game',
             'source_sha256':hashes,'binary_sha256':digest(binary),'cases':{}}
    for mode in ['suppressed_fresh','suppressed_held','suppressed_terminal','suppressed_active_change','suppressed_stack']:
        result=subprocess.run([str(binary),mode],cwd=ROOT,capture_output=True,text=True,timeout=15)
        receipt['cases'][mode]={'exit_code':result.returncode,'stdout':result.stdout,'stderr':result.stderr}
        (output/(mode+'.log')).write_text(result.stdout+result.stderr,encoding='utf-8')
        assert result.returncode==0 and 'PASS_ACTUAL_SUPPORT_GATE'in result.stdout,receipt['cases'][mode]
    receipt['result']='PASS_ACTUAL_SUPPORT_GATE_ENGINE'
    (output/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    print(receipt['result'],output/'receipt.json')
if __name__=='__main__':main()
