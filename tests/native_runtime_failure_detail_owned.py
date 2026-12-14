"""Actual-engine finite runtime failure sidecars; owned callbacks only, no game/IPC."""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--dependencies', type=Path, required=True)
    parser.add_argument('--compiler', default='D:/msys64/ucrt64/bin/g++.exe')
    parser.add_argument('--compiler-helper', type=Path)
    parser.add_argument('--candidate-baseline', action='store_true',
                        help='Assert the observed failure pattern when built with the original candidate engine.')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    deps = args.dependencies.resolve()
    binary = output / 'runtime-failure-detail.exe'
    source = ROOT / 'tests/native_runtime_failure_detail_owned.cpp'
    engine = ROOT / 'native_pc/native_event_runtime/engine.cpp'
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    tracked = [source, engine, *sorted(engine.parent.glob('*.h')), Path(__file__)]
    frozen = {str(p.relative_to(ROOT)): sha(p) for p in tracked}
    command = [args.compiler, '-std=c++17', '-static', '-O2', '-pthread', '-Wall', '-Wextra', '-Werror',
               '-Wno-unused-function', '-I', str(engine.parent), '-isystem', str(deps), str(source),
               str(engine.parent / 'native_capture.cpp'),
               *[str(deps / name) for name in ['quickjs.o', 'dtoa.o', 'libregexp.o', 'libunicode.o', 'cutils.o']],
               '-lpsapi', '-o', str(binary)]
    if args.compiler_helper:
        command.insert(1, '-B' + args.compiler_helper.resolve().as_posix() + '/')
    (output / 'command.json').write_text(json.dumps(command, indent=2), encoding='utf-8')
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
    (output / 'build.log').write_text(result.stdout + result.stderr, encoding='utf-8')
    assert result.returncode == 0, result.stderr[-2000:]
    cases = []
    for mode in ['normal', 'gap', 'receiver', 'poison', 'poison_gap', 'bad_alloc', 'unprintable_js',
                 'throw_null', 'throw_undefined', 'stack_getter', 'missing_pending', 'stack_overflow',
                 'heap_oversize', 'heap_no_headroom', 'heap_prepare', 'parser']:
        case_command = [str(binary), mode]
        if args.candidate_baseline:
            case_command.append('candidate-baseline')
        result = subprocess.run(case_command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=20)
        (output / (mode + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
        assert result.returncode == 0, (mode, result.returncode, result.stderr[-2000:])
        cases.append(json.loads(result.stdout))
    assert frozen == {str(p.relative_to(ROOT)): sha(p) for p in tracked}
    receipt = {'result': 'PASS', 'candidate_baseline': args.candidate_baseline,
               'source_sha256': frozen, 'binary_sha256': sha(binary),
               'dependency_sha256': {p.name: sha(p) for p in deps.iterdir() if p.is_file()}, 'cases': cases,
               'scope': 'actual engine prepare/drain/finalize over owned bytes, including controlled QuickJS heap and stack limits',
               'excluded': ['game', 'detours', 'IPC', 'incident root cause', 'FPS']}
    (output / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print('PASS_RUNTIME_FAILURE_DETAILS', output / 'receipt.json')


if __name__ == '__main__':
    main()
