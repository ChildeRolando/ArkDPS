"""Time actual on_enter/on_leave pairs on owned frames, outside replay or game sessions."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from shutil import which
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from native_pc.native_event_runtime.build import compile_thread_birth_tls

CASES = ('hp', 'hp_timed', 'ordinary', 'ordinary_timed')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(root, deps, output, compiler, tls_compiler):
    native = root / 'native_pc/native_event_runtime'
    driver = ROOT / 'tests/owned_callback_budget.cpp'
    binary = output / 'callback.exe'
    tls = output / 'thread_birth_tls.o'
    output.mkdir(parents=True, exist_ok=True)
    inputs = [driver, driver.with_name('owned_hp_observation_test.cpp'), Path(__file__),
              native / 'engine.cpp', native / 'native_capture.cpp', native / 'thread_birth_tls.c',
              *sorted(native.glob('*.h')), *sorted(deps.glob('*.h')), *sorted(deps.glob('*.o'))]
    hashes = {str(path): digest(path) for path in inputs}
    tls_build = compile_thread_birth_tls(native / 'thread_birth_tls.c', tls, tls_compiler)
    objects = [deps / f'{name}.o' for name in ('quickjs', 'dtoa', 'libregexp', 'libunicode', 'cutils')]
    command = [compiler, '-std=c++17', '-static', '-O2', '-pthread', '-DNOMINMAX',
               '-DARKDPS_NATIVE_THREAD_BIRTH_TLS=1', '-I', str(native), '-isystem', str(deps),
               str(driver), str(native / 'native_capture.cpp'), str(tls), *map(str, objects), '-lpsapi',
               '-o', str(binary)]
    env = dict(os.environ, PATH=str(Path(compiler).parent) + os.pathsep + os.environ['PATH'])
    subprocess.run(command, check=True, timeout=180, env=env)
    if not all(hashes[str(path)] == digest(path) for path in inputs):
        raise RuntimeError('source or dependency changed during build')
    return dict(command=command, tls=tls_build, binary=str(binary), binary_sha256=digest(binary),
                input_sha256=hashes, compiler=subprocess.check_output([compiler, '--version'], text=True).splitlines()[0])


def measure(build, candidate):
    binary = Path(build['binary'])
    if digest(binary) != build['binary_sha256']:
        raise RuntimeError('binary changed before measurement')
    run = json.loads(subprocess.check_output([binary], timeout=60))
    for phase, reads in (('enter', 3), ('leave', 1)):
        values = run['ordinary_timed'][phase]
        if values['sampled_reads'] != reads * values['samples']:
            raise RuntimeError(f'ordinary {phase} lost a required read')
        hp = run['hp_timed'][phase]
        if hp['sampled_reads'] != (0 if candidate or phase == 'leave' else hp['samples']):
            raise RuntimeError(f'planned HP {phase} read count mismatch')
    return run


def summarize(runs, name):
    # Quantiles of batch averages, never single-callback tail latency or game FPS.
    windows = [ticks * 1e9 / run['frequency'] / run[name]['batch_pairs']
               for run in runs for ticks in run[name]['window_ticks']]
    return dict(windows=len(windows), pairs=sum(len(r[name]['window_ticks']) * r[name]['batch_pairs'] for r in runs),
                median_ns=round(statistics.median(windows), 2),
                p95_ns=round(statistics.quantiles(windows, n=20, method='inclusive')[18], 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, help='Optional source tree before empty HP ABI read removal')
    parser.add_argument('--dependencies', required=True, type=Path, help='Owned engine QuickJS objects and headers')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--compiler', default='g++')
    parser.add_argument('--tls-compiler', default='clang')
    parser.add_argument('--rounds', type=int, default=6)
    args = parser.parse_args()
    compiler = which(args.compiler)
    if not compiler or not 1 <= args.rounds <= 64:
        parser.error('a C++ compiler and 1..64 rounds are required')
    roots = {'baseline': args.baseline.resolve()} if args.baseline else {}
    roots['candidate'] = ROOT
    out = args.output.resolve()
    builds = {name: build(root, args.dependencies.resolve(), out / name, compiler, args.tls_compiler)
              for name, root in roots.items()}
    runs = {name: [] for name in roots}
    for index in range(args.rounds):
        for name in (reversed(roots) if index % 2 else roots):
            runs[name].append(measure(builds[name], name == 'candidate'))
    summary = {name: {case: summarize(rows, case) for case in CASES} for name, rows in runs.items()}
    receipt = dict(scope=__doc__, excluded=['assembly', 'replay', 'game FPS'], builds=builds,
                   order='alternating per round', metric='ns per pair, quantiles across window means',
                   summary=summary, runs=runs)
    (out / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
