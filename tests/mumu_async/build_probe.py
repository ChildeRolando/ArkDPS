"""Build the fixed arithmetic APK locally, without an emulator or ADB."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from build_apk import SOURCE, RUNTIME, LIBRARY
from worker_build import compile_vm
from worker_bundle import bundle

NDK_BIN = RUNTIME / 'mumu-async/android-ndk-r25c/toolchains/llvm/prebuilt/windows-x86_64/bin'
NATIVE = RUNTIME.parent / 'native_pc/native_event_runtime'
APK = 'ark-owned-armprobe.apk'


def build(destination, cache):
    dest = destination.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, TEMP=str(dest), TMP=str(dest))

    def command(*argv):
        subprocess.run(argv, check=True, env=env, timeout=120)

    flags = ['--target=aarch64-linux-android24', '-fPIC', '-O2', '-fvisibility=hidden',
             '-Wall', '-Wextra', '-Werror']
    scripts = dest / 'owned_bundle.js'
    code = bundle()
    scripts.write_bytes(code.encode('utf-8'))
    if ')arkdps"' in code or '\0' in code:
        raise ValueError('invalid JS literal')
    (dest / 'owned_bundle.h').write_bytes(
        ('static const char owned_bundle[] = R"arkdps(' + code + ')arkdps";\n').encode('utf-8'))
    qjs, objects = compile_vm(dest, cache, NDK_BIN / 'clang.exe', flags[:4])
    obj = dest / 'fixture.o'
    lib = dest / LIBRARY
    apk = dest / APK
    command(NDK_BIN / 'clang.exe', *flags, '-c', SOURCE / 'fixture.c', '-o', obj)
    command(NDK_BIN / 'clang++.exe', *flags, '-std=c++17', '-Wno-error=unused-private-field',
            '-static-libstdc++', '-shared', '-Wl,--exclude-libs,ALL', '-Wl,-z,max-page-size=16384',
            '-Wl,-soname,' + LIBRARY, SOURCE / 'probe.cpp', SOURCE / 'owned_hp.cpp',
            '-I', dest, '-isystem', qjs, SOURCE / 'worker.cpp', *objects,
            NATIVE / 'native_capture.cpp', '-Wl,--no-undefined', '-lm',
            obj, '-o', lib)
    command(sys.executable, '-B', SOURCE / 'build_apk.py', '--library', lib, '--output', apk)
    files = [lib, apk, SOURCE / 'probe.js', scripts]
    hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in files}
    (dest / 'manifest.json').write_text(json.dumps(hashes, indent=2) + '\n', encoding='utf-8')
    print(hashes)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--cache', type=Path, required=True, help='PC QuickJS source archive directory')
    args = parser.parse_args()
    build(args.destination, args.cache)
