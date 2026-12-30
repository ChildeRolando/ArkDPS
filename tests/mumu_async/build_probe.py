"""Build the fixed arithmetic APK locally, without an emulator or ADB."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from build_apk import SOURCE, RUNTIME, LIBRARY

NDK_BIN = RUNTIME / 'mumu-async/android-ndk-r25c/toolchains/llvm/prebuilt/windows-x86_64/bin'
NATIVE = RUNTIME.parent / 'native_pc/native_event_runtime'
APK = 'ark-owned-armprobe.apk'


def build(destination):
    dest = destination.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, TEMP=str(dest), TMP=str(dest))

    def command(*argv):
        subprocess.run(argv, check=True, env=env, timeout=120)

    flags = ['--target=aarch64-linux-android24', '-fPIC', '-O2', '-fvisibility=hidden',
             '-Wall', '-Wextra', '-Werror']
    obj = dest / 'fixture.o'
    lib = dest / LIBRARY
    apk = dest / APK
    command(NDK_BIN / 'clang.exe', *flags, '-c', SOURCE / 'fixture.c', '-o', obj)
    command(NDK_BIN / 'clang++.exe', *flags, '-std=c++17', '-Wno-error=unused-private-field',
            '-static-libstdc++', '-shared', '-Wl,--exclude-libs,ALL', '-Wl,-z,max-page-size=16384',
            '-Wl,-soname,' + LIBRARY, SOURCE / 'probe.cpp', SOURCE / 'owned_hp.cpp',
            NATIVE / 'native_capture.cpp',
            obj, '-o', lib)
    command(sys.executable, '-B', SOURCE / 'build_apk.py', '--library', lib, '--output', apk)
    files = [lib, apk, SOURCE / 'probe.js']
    hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in files}
    (dest / 'manifest.json').write_text(json.dumps(hashes, indent=2) + '\n', encoding='utf-8')
    print(hashes)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    build(parser.parse_args().destination)
