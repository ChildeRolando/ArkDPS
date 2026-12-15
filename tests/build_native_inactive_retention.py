"""Run production JS lifetime cases in the same pinned/patched QuickJS as the DLL."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CASES = ('cold-inactive', 'warm-inactive', 'prepared-hp', 'sampling-publication', 'active-owned')


def between(source, first, following):
    start = source.index(first)
    return source[start:source.index(following, start)]


def adapter_helpers(source):
    # Exact production bodies. Native memory/graph acquisition is supplied by
    # the owned fixture; permission and lifetime decisions remain production.
    declarations = [
        'const nativeCaptureModeHistory=new Map([[0,"all"]]);',
        'const nativeCaptureColdBindings=new WeakMap();',
        'const nativeCaptureValidatedClockSamples=new WeakMap();',
        'const nativeInactiveRecords=new WeakMap(),nativeInactiveSamples=new WeakMap();',
        'const nativeCaptureScopes=new Map();',
        'let nativeCaptureColdRebuilding=false,nativeCaptureColdScope=null;',
        'let nativeAutoStage=null,nativeAutoScope=null,nativeAutoEffective=null,nativeLastBinding=null,nativeAutoCache=null;',
    ]
    bodies = [
        between(source, 'function nativeInactivePointAllowed(', '// Activity needs no retired'),
        between(source, 'function captureValidatedClockSample(', 'function noteCapturedScopeRejection('),
        between(source, 'function capturedNativeScopePoint(', 'function capturedActorDataPoint('),
        source[source.index('function prepareCapturedColdBinding('):].strip(),
    ]
    return '\n'.join([*declarations, *bodies])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--compiler', default='g++')
    args = parser.parse_args()
    stage, output = args.stage.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    deps = output / 'dependencies'
    deps.mkdir(exist_ok=True)
    names = ['quickjs.o', 'dtoa.o', 'libregexp.o', 'libunicode.o', 'cutils.o']
    objects = [stage / name for name in names]
    if not all(path.is_file() for path in objects):
        objects = [stage / f'object-{i}.o' for i in range(5)]
    headers = stage / 'quickjs-headers' if (stage / 'quickjs-headers/quickjs.h').is_file() else stage
    inputs = [*objects, headers / 'quickjs.h']
    for source, name in zip(inputs, [*names, 'quickjs.h']):
        shutil.copyfile(source, deps / name)
    tracked = ['event_probe_native_pc.js', 'event_probe_store.js', 'native_pc/native_event_runtime/bridge.js',
               'native_pc/native_event_runtime/publication.js', 'tests/native_inactive_retention_fixture.js',
               'tests/native_inactive_retention_test.cpp', 'tests/build_native_inactive_retention.py']
    digest = lambda path: sha256(path.read_bytes()).hexdigest()
    hashes = {name: digest(ROOT / name) for name in tracked}
    source = (ROOT / 'event_probe_native_pc.js').read_text(encoding='utf-8')
    helper = output / 'production-inactive.js'
    helper.write_text(adapter_helpers(source), encoding='utf-8')
    binary = output / 'native-inactive-retention.exe'
    command = [args.compiler, '-std=c++17', '-O2', '-static', '-pthread', '-Wall', '-Wextra', '-Werror',
               '-isystem', str(deps), str(ROOT / 'tests/native_inactive_retention_test.cpp'),
               *[str(deps / name) for name in names], '-o', str(binary)]
    build = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=60)
    (output / 'build.log').write_text(build.stdout + build.stderr, encoding='utf-8')
    assert build.returncode == 0, build.stdout + build.stderr
    cases = []
    shared = [ROOT / 'native_pc/native_event_runtime/bridge.js', helper, ROOT / 'event_probe_store.js',
              ROOT / 'native_pc/native_event_runtime/publication.js', ROOT / 'tests/native_inactive_retention_fixture.js']
    for name in CASES:
        run = subprocess.run([str(binary), name, *map(str, shared)], cwd=ROOT,
                             capture_output=True, text=True, timeout=60)
        (output / (name + '.stdout.json')).write_text(run.stdout, encoding='utf-8')
        (output / (name + '.stderr.txt')).write_text(run.stderr, encoding='utf-8')
        assert run.returncode == 0, (name, run.stdout, run.stderr)
        row = json.loads(run.stdout)
        assert row['case'] == name and row['pass'] is True
        cases.append(row)
    # Restore the actual former value -> key edge in an isolated source copy.
    old = helper.read_text(encoding='utf-8')
    target = 'nativeInactiveRecords.set(record,{...point,token})'
    assert old.count(target) == 2
    old = old.replace(target, 'nativeInactiveRecords.set(record,{...point,record,token})')
    negative = output / 'old-backref.js'
    negative.write_text(old, encoding='utf-8')
    negative_shared = [shared[0], negative, *shared[2:]]
    run = subprocess.run([str(binary), 'cold-inactive', *map(str, negative_shared)], cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    (output / 'old-backref.stdout.txt').write_text(run.stdout, encoding='utf-8')
    (output / 'old-backref.stderr.txt').write_text(run.stderr, encoding='utf-8')
    assert run.returncode != 0 and 'retained objects grew after explicit GC' in run.stderr, (run.returncode, run.stderr)
    assert hashes == {name: digest(ROOT / name) for name in tracked}, 'Sources changed during validation'
    result = dict(version=1, suite='inactive-retention', pass_=True, rounds=100, records_per_round=1000,
                  cases=cases, source_sha256=hashes, binary_sha256=digest(binary),
                  dependency_sha256={str(path): digest(path) for path in inputs},
                  negative_control=dict(pass_=True, exit_code=run.returncode, detected_growth=True),
                  exclusions=['game access', 'native lease issuance', 'IPC', 'live attribution', 'FPS'])
    result['pass'] = result.pop('pass_')
    result['negative_control']['pass'] = result['negative_control'].pop('pass_')
    (output / 'receipt.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print('PASS_NATIVE_INACTIVE_RETENTION', output / 'receipt.json')


if __name__ == '__main__':
    main()
