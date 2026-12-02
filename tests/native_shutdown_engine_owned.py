"""Build the owned engine-only shutdown fixture from the verified recovery baseline."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import which
import subprocess
import sys

from native_shutdown_receipts_owned import BASELINE, verify_revision


def build_fixture(baseline, cache, output, compiler):
    sys.path.insert(0, str(baseline))
    from native_pc.native_event_runtime.build import ARCHIVES, JSON_FILES, SOURCE, dependency, extract_archive

    cpp = Path(compiler).resolve()
    cc = cpp.with_name('gcc.exe')
    environment = dict(os.environ)
    environment['PATH'] = str(cpp.parent) + os.pathsep + environment['PATH']

    def compile_source(*arguments):
        subprocess.run(arguments, env=environment, check=True, timeout=180)

    for artifact in ARCHIVES:
        extract_archive(dependency(cache, artifact, offline=True), output)
    quickjs = output / 'quickjs-2025-09-13'
    minhook = output / 'minhook-1.3.4'
    headers = output / 'headers'
    headers.mkdir()
    for header in quickjs.glob('*.h'):
        (headers / header.name).write_bytes(header.read_bytes())
    (headers / 'json.hpp').write_bytes(dependency(cache, JSON_FILES[0], offline=True))
    for name, delimiter in [('bridge', 'ARKDPS_BRIDGE'), ('publication', 'ARKDPS_PUB'), ('cold_plan', 'ARKDPS_COLD')]:
        source = (SOURCE / (name + '.js')).read_text(encoding='utf-8')
        (headers / (name + '_source.h')).write_text(
            f'static constexpr const char* arkdps_{name}_source = R"{delimiter}({source}){delimiter}";\n',
            encoding='utf-8',
        )
    sources = [quickjs / (name + '.c') for name in ('quickjs', 'dtoa', 'libregexp', 'libunicode', 'cutils')]
    sources += [minhook / 'src' / name for name in ('buffer.c', 'hook.c', 'trampoline.c', 'hde/hde64.c')]
    sources.append(SOURCE / 'hooks.S')
    objects = []
    for source in sources:
        target = output / (source.stem + '.o')
        compile_source(cc, '-O2', '-fwrapv', '-D_GNU_SOURCE', '-D__USE_MINGW_ANSI_STDIO',
                       '-DCONFIG_VERSION="2025-09-13"', '-I', minhook / 'include', '-c', source, '-o', target)
        objects.append(target)
    fixture = Path(__file__).with_suffix('.cpp')
    binary = output / 'native-shutdown-engine.exe'
    compile_source(cpp, '-std=c++17', '-O2', '-Wall', '-Wextra', '-static', '-I', SOURCE,
                   '-isystem', headers, '-I', minhook / 'include', fixture,
                   SOURCE / 'engine.cpp', SOURCE / 'native_capture.cpp', *objects,
                   '-lpsapi', '-lwinpthread', '-o', binary)
    return binary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--dependencies', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--compiler', default='g++')
    args = parser.parse_args()
    baseline = args.baseline.resolve()
    verify_revision(baseline)
    compiler = which(args.compiler)
    if compiler is None:
        parser.error('MinGW-w64 g++ was not found')
    output = args.output.resolve()
    output.mkdir(parents=True)
    binary = build_fixture(baseline, args.dependencies.resolve(), output, compiler)
    cases = {}
    for mode in ('fatal', 'stop', 'stop-timeout'):
        result = subprocess.check_output([binary, mode], text=True, timeout=15)
        cases[mode] = json.loads(result)
    receipt = {'baseline': BASELINE, 'fixture_sha256': sha256(Path(__file__).with_suffix('.cpp').read_bytes()).hexdigest(),
               'binary_sha256': sha256(binary.read_bytes()).hexdigest(), 'cases': cases}
    serialized = json.dumps(receipt, indent=2) + '\n'
    (output / 'receipt.json').write_text(serialized, encoding='utf-8')
    print(serialized, end='')


if __name__ == '__main__':
    main()
