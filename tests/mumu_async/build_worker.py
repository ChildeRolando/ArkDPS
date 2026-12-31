"""Build a self-owned Android worker scenario without a device or a game client.

The test image has its own immutable program digest, additional test methods,
and no installation manifest. It cannot be selected by the shipped observer.
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE.parent)]
from event_probe import assemble_probe_source
from mumu.native import build as android
from native_pc.native_event_runtime import build as core
from pc_async_owned import fixture, once, source


def program(*, missing=False):
    with patch.object(fixture, 'export_offsets', lambda _: {'DemandHook' + str(i): i for i in range(12)}):
        original = source(None, missing=missing)
    writer = assemble_probe_source('mumu')
    files, _ = json.JSONDecoder().raw_decode(original.split('const __files=', 1)[1])
    for name in (writer.adapter_file, writer.runtime_file, writer.store_file, writer.context_file):
        if not files[name].endswith((ROOT / name).read_text(encoding='utf-8')):
            raise ValueError('the scenario did not embed the production module ' + name)
    # Only replace the fixture's fictitious OS and its module resolver. Leave
    # the writer and its unmodified metadata/callback code inside __files.
    script = once(original, """Process: {platform: platform === 'native_pc' ? 'windows' : 'linux',
      arch: platform === 'native_pc' ? 'x64' : 'arm64', id: 1234,""",
        """__androidArm64Worker: true, arkdpsAndroidBattleLayout: globalThis.arkdpsAndroidBattleLayout,
    Process: {platform: Process.platform, arch: Process.arch, id: Process.id,""")
    script = once(script, "const module = {name: platform === 'native_pc' ? 'GameAssembly.dll' : 'libil2cpp.so',",
                  "const module = {name: 'libil2cpp.so',")
    script = once(script, """const dllHelper=Process.getModuleByName("CaptureDemandFixture.dll");
const dllAddresses=[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map(offset=>dllHelper.base.add(offset));""", '')
    script = once(script, "send({ready:true,fixture:'delivered-DLL-real-damage-formula-consumers'",
                  "send({ready:true,arch:Process.arch,capture_pause_version:1,terminal_read_version:1,"
                  "owned_controller:f.controller.toString(),fixture:'owned-android-c8'")
    script = once(script, 'globalThis.__arkdpsSamplingCapturePlan=f.context.__arkdpsSamplingCapturePlan;',
                  'globalThis.__arkdpsSamplingCapturePlan=f.context.__arkdpsSamplingCapturePlan;\n'
                  "globalThis.__arkdpsAndroidPresence=f.vm.runInContext('__arkdpsAndroidPresence',f.context);")
    script = once(script, 'let next = 0x10000;', 'let next = globalThis.__ownedHeapBase;')
    # No source templating of any of the six production inputs.
    assert files == json.JSONDecoder().raw_decode(script.split('const __files=', 1)[1])[0]
    return script, writer


def stage_fixture(stage, *, missing=False):
    script, writer = program(missing=missing)
    if ')OWNED"' in script:
        raise ValueError('invalid test source delimiter')
    key = sha256(script.encode()).hexdigest()
    contents = ('#include "owned_worker.h"\nstatic constexpr char android_writer_hash[]="' + key
                + '";\nstatic constexpr char android_writer[]=R"OWNED(' + script + ')OWNED";\n')
    (stage / 'android_writer.h').write_bytes(contents.encode('utf-8'))
    (stage / 'owned_worker.h').write_bytes((HERE / 'owned_worker.h').read_bytes())
    methods = (HERE.parent / 'capture_demand_dll_helper.cpp').read_text('utf-8')
    methods = once(methods, '#include <windows.h>', '')
    methods = methods.replace('__declspec(dllexport)', '').replace('__declspec(noinline)', '__attribute__((noinline))')
    methods = once(methods, 'int DemandInstall(const char* file,', 'int DemandInstall(const J& input,')
    methods = once(methods, 'J input;std::ifstream(file)>>input;', '')
    (stage / 'fixture_methods.h').write_bytes(methods.encode('utf-8'))
    transport = (android.HERE / 'android_bridge.cpp').read_text('utf-8')
    transport = once(transport, 'if(!configuration ||', 'if(!owns_fixture() || !configuration ||')
    transport = once(transport, 'arkdps::initialize(source,budget,true);',
                     'arkdps::initialize(own_addresses()+source,budget,true);')
    transport = once(transport, '        adopt_locked();', '        own_world(ready);\n        adopt_locked();')
    transport = once(transport, '        c.retired=true;', '        unmap_fixture();\n        c.retired=true;')
    transport = once(transport, '    } catch (...) {\n        try { retire_locked();',
                     '    } catch (const std::exception& detail) {\n        try { retire_locked();')
    transport = once(transport, 'c.hello=R"({"ready":false,"error":"Android native worker initialization failed"})";',
                     'c.hello=Json{{"ready",false},{"error",std::string(detail.what()).substr(0,1000)}}.dump();')
    (stage / 'android_bridge.cpp').write_bytes(transport.encode('utf-8'))
    return key, writer


def build(stage, cache, ndk, *, missing=False):
    cc, cxx, strip = android.toolchain(ndk)
    stage = Path(stage).resolve()
    stage.mkdir(parents=True, exist_ok=True)
    deps = (core.ARCHIVES[0], *core.JSON_FILES)
    inputs = {a[0]: core.dependency(Path(cache), a, offline=True) for a in deps}
    shared = {name: (core.SOURCE / name).read_bytes() for name in core.CORE_FILES}
    common = dict(shared, **{name: (android.HERE / name).read_bytes()
                             for name in android.ANDROID_FILES if name.endswith('.h')})
    for name, data in common.items():
        (stage / name).write_bytes(data)
    marker = stage / 'inputs.sha256'
    source_key = sha256(b''.join([*common.values(), *inputs.values(),
                                   Path(__file__).read_bytes().split(b'def build(')[-1],
                                   str(ndk).encode()])).hexdigest()
    objects = []
    mode = 'missing' if missing else 'full'
    dest = stage / mode
    dest.mkdir(exist_ok=True)
    binary = dest / android.NAME
    env = dict(os.environ, TEMP=str(stage), TMP=str(stage))
    flags = ['--target=' + android.TARGET, '-O2', '-fPIC', '-fvisibility=hidden', '-D_GNU_SOURCE']

    def run(*argv):
        subprocess.run(argv, cwd=stage, env=env, check=True, timeout=600)

    key, writer = stage_fixture(stage, missing=missing)
    cached = marker.is_file() and marker.read_text('ascii') == source_key
    if not cached:
        # Use a fresh immutable input directory. The QuickJS patch must never
        # be applied twice to the same source.
        source_dir = stage / ('inputs-' + source_key[:16])
        source_dir.mkdir(exist_ok=True)
        core.extract_archive(inputs[deps[0][0]], source_dir)
        core.prepare_worker_sources(source_dir, shared, inputs)
        for name in ('cold_plan_source.h', 'bridge_source.h', 'publication_source.h', 'json.hpp'):
            (stage / name).write_bytes((source_dir / name).read_bytes())
    vm = stage / ('inputs-' + source_key[:16]) / core.QUICKJS_DIRECTORY
    headers = vm.parent / 'quickjs-headers'
    for c in core.quickjs_c_sources(vm):
        obj = stage / (c.stem + '.o')
        if not cached or not obj.exists():
            run(cc, *flags, '-fwrapv', '-DCONFIG_VERSION="2025-09-13"', '-c', c.relative_to(stage), '-o', obj)
        objects.append(obj)
    for name in ('native_capture', 'engine', 'android_bridge'):
        obj = stage / (name + '.o')
        if not cached or not obj.exists() or name == 'android_bridge':
            run(cxx, *flags, '-std=c++17', '-Wall', '-Werror=return-type', '-isystem', headers.relative_to(stage),
                '-c', name + '.cpp', '-o', obj)
        objects.append(obj)
        if name == 'engine':
            marker.write_text(source_key, encoding='ascii')
    run(cxx, *flags, '-shared', '-static-libstdc++', '-Wl,-z,max-page-size=16384',
        '-Wl,-z,relro,-z,now,--no-undefined,--exclude-libs,ALL', '-Wl,-soname,' + android.NAME,
        *objects, '-ldl', '-lm', '-o', binary)
    run(strip, '--strip-unneeded', binary)
    receipt = dict(kind='self-owned-fixture', writer=key, missing=missing, modules=writer.audit(),
                   worker=sha256(binary.read_bytes()).hexdigest(), core=source_key,
                   bridge=sha256((ROOT / 'mumu/arm64.js').read_bytes()).hexdigest())
    (dest / 'owned.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    return receipt


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--out', default=ROOT / 'runtime/m6/owned-worker', type=Path)
    parser.add_argument('--cache', default=core.DEFAULT_OUTPUT.parent / 'dependencies', type=Path)
    parser.add_argument('--missing', action='store_true')
    args = parser.parse_args()
    print(json.dumps(build(args.out, args.cache, os.environ['ANDROID_NDK_HOME'], missing=args.missing)))
