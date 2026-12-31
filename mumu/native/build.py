"""Build the shared event worker for Android arm64-v8a. No running device is needed."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from native_pc.native_event_runtime import build as core
from event_probe import assemble_probe_source

NAME = 'libarkdps_events.so'
OUTPUT = ROOT / 'runtime/mumu/native' / NAME
TARGET = 'aarch64-linux-android24'
NDK_VERSION = '25.2.9519653'
NOTICE = 'Android-NDK-NOTICE.txt'
ANDROID_FILES = ('android_bridge.cpp', 'android_module.h', 'android_startup.h', 'android_presence.h', 'build.py')


def toolchain(ndk):
    ndk = Path(ndk)
    if (not (ndk / 'source.properties').is_file()
            or 'Pkg.Revision = ' + NDK_VERSION not in (ndk / 'source.properties').read_text('utf8').splitlines()):
        raise RuntimeError('Set ANDROID_NDK_HOME to Android NDK ' + NDK_VERSION)
    host = {'linux': 'linux-x86_64', 'win32': 'windows-x86_64', 'darwin': 'darwin-x86_64'}[sys.platform]
    tools = ndk / 'toolchains/llvm/prebuilt' / host / 'bin'
    ext = '.exe' if os.name == 'nt' else ''
    return [tools / (name + ext) for name in ('clang', 'clang++', 'llvm-strip')]


def embed_writer(stage, writer):
    # Ship a sealed, build-time program. Runtime requests are data only.
    if writer.assembly_version != 6 or ')ARKDPS_C8"' in writer.source or '\0' in writer.source:
        raise ValueError('invalid Android C8 source')
    # Generate the import surface from the exact program sealed below.
    imports = sorted(set(re.findall(r"['\"](il2cpp_[A-Za-z0-9_]+)['\"]", writer.source)))
    if not imports:
        raise ValueError("missing Android metadata imports")
    (stage / 'android_writer.h').write_bytes((
        'static arkdps::android::Import android_imports[]={' +
        ''.join('{"' + name + '"},' for name in imports) + '{nullptr}};\n' +
        'static constexpr char android_writer_hash[]="' + writer.assembled_sha256 + '";\n'
        'static constexpr char android_writer[]=R"ARKDPS_C8(' + writer.source + ')ARKDPS_C8";\n'
    ).encode('utf8'))


def build(output, cache, ndk, *, offline=True):
    cc, cxx, strip = toolchain(ndk)
    notice = (Path(ndk) / 'NOTICE').read_bytes()
    output = Path(output).resolve()
    if output.name != NAME:
        raise ValueError('unexpected Android worker filename')
    output.parent.mkdir(parents=True, exist_ok=True)
    deps = (core.ARCHIVES[0], *core.JSON_FILES)
    artifacts = {a[0]: core.dependency(cache, a, offline=offline) for a in deps}
    shared = {name: (core.SOURCE / name).read_bytes() for name in core.CORE_FILES}
    platform = {name: (HERE / name).read_bytes() for name in ANDROID_FILES}
    bridge = (HERE.parent / 'arm64.js').read_bytes()
    with TemporaryDirectory(prefix='android-arm64-', dir=output.parent) as temp:
        stage = Path(temp)
        for name, data in shared.items():
            (stage / name).write_bytes(data)
        for name, data in platform.items():
            if name != 'build.py':
                (stage / name).write_bytes(data)
        core.extract_archive(artifacts[deps[0][0]], stage)
        headers = core.prepare_worker_sources(stage, shared, artifacts)
        writer = assemble_probe_source('mumu')
        embed_writer(stage, writer)
        vm = stage / core.QUICKJS_DIRECTORY
        env = dict(os.environ, TEMP=temp, TMP=temp)
        flags = ['--target=' + TARGET, '-O2', '-fPIC', '-fvisibility=hidden', '-D_GNU_SOURCE']
        def run(*cmd):
            subprocess.run(cmd, env=env, cwd=stage, timeout=300, check=True)

        objects = []
        for source in core.quickjs_c_sources(vm):
            obj = stage / (source.stem + '.o')
            run(cc, *flags, '-fwrapv', '-DCONFIG_VERSION="2025-09-13"', '-c', source.relative_to(stage), '-o', obj)
            objects.append(obj)
        for name in ('native_capture', 'engine', 'android_bridge'):
            obj = stage / (name + '.o')
            run(cxx, *flags, '-std=c++17', '-Wall', '-Werror=return-type', '-isystem', headers.relative_to(stage),
                '-c', name + '.cpp', '-o', obj)
            objects.append(obj)
        binary = stage / NAME
        run(cxx, *flags, '-shared', '-static-libstdc++', '-Wl,-z,max-page-size=16384',
            '-Wl,-z,relro,-z,now,--no-undefined,--exclude-libs,ALL', '-Wl,-soname,' + NAME,
            *objects, '-ldl', '-lm', '-o', binary)
        run(strip, '--strip-unneeded', binary)
        sources = {'native_pc/native_event_runtime/' + name: data for name, data in shared.items()}
        sources.update({'mumu/native/' + name: data for name, data in platform.items()})
        manifest = dict(protocol=1, provider='arkdps-android-arm64', target=TARGET, ndk=NDK_VERSION,
                        notice_sha256=sha256(notice).hexdigest(),
                        writer=writer.audit(), bridge_sha256=sha256(bridge).hexdigest(),
                        sha256=sha256(binary.read_bytes()).hexdigest(),
                        sources={key: sha256(data).hexdigest() for key, data in sources.items()},
                        dependencies={name: sha256(data).hexdigest() for name, data in artifacts.items()})
        output.with_suffix('.build.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf8')
        output.with_name(NOTICE).write_bytes(notice)
        binary.replace(output)
    return output


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--ndk', type=Path, default=Path(os.environ.get('ANDROID_NDK_HOME', '.')))
    parser.add_argument('--cache', type=Path, default=core.DEFAULT_OUTPUT.parent / 'dependencies')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    print(build(args.output, args.cache.resolve(), args.ndk, offline=args.offline))
