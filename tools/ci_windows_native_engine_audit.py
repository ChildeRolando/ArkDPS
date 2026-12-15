"""Validate the ArkPie engine with pinned dependencies from the packager cache."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile, which
from subprocess import CalledProcessError, STDOUT, TimeoutExpired, run
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from native_pc.native_event_runtime import build as hook_build

ENGINE_CASE_COUNTS = {'bounded': 58}
SAMPLING_CASES = frozenset(('normal', '--gap', '--receipt', '--receipt-type',
                            '--publication-budget', '--parse-resource', '--journal-resource',
                            '--mode-commit', '--retire-ack', '--mark-backlog', '--idle-projection'))
REQUIRED_DIAGNOSTIC_CASES = {'provider-diagnostic-identity', 'worker-retention-diagnostics',
                             'worker-dispatch-ownership', 'provider-secondary-recovery',
                             'provider-secondary-structural', 'queue-reset-ledger'}
INACTIVE_RETENTION_CASES = {'cold-inactive', 'warm-inactive', 'prepared-hp', 'sampling-publication', 'active-owned'}


def validate_engine_receipt(suite, path):
    report = json.loads(path.read_text(encoding='utf-8'))
    cases = report.get('cases')
    if suite == 'sampling':
        # Every arm must be present and proven, not merely the right number of them.
        if (not isinstance(cases, list) or any(not isinstance(row, dict) or row.get('pass') is not True
                                              or not isinstance(row.get('case'), str) for row in cases)
                or {row.get('case') for row in cases} != SAMPLING_CASES
                or len(cases) != len(SAMPLING_CASES)):
            raise ValueError('Native engine case receipt is incomplete: ' + suite)
        return len(cases)
    if (not isinstance(cases, list) or len(cases) != ENGINE_CASE_COUNTS[suite]
            or any(not isinstance(row, dict) or row.get('pass') is not True
                   or not isinstance(row.get('case'), str) or not row['case'] for row in cases)):
        raise ValueError('Native engine case receipt is incomplete: ' + suite)
    names = {row['case'] for row in cases}
    if len(names) != len(cases) or not REQUIRED_DIAGNOSTIC_CASES <= names:
        raise ValueError('Native engine case identities differ: ' + suite)
    return len(cases)


def validate_inactive_retention_receipt(path):
    report = json.loads(path.read_text(encoding='utf-8'))
    cases = report.get('cases')
    negative = report.get('negative_control')
    if (type(report.get('version')) is not int or report['version'] != 1
            or report.get('suite') != 'inactive-retention'
            or report.get('pass') is not True
            or type(report.get('rounds')) is not int or report['rounds'] != 100
            or type(report.get('records_per_round')) is not int or report['records_per_round'] != 1000
            or not isinstance(cases, list) or len(cases) != len(INACTIVE_RETENTION_CASES)
            or any(not isinstance(row, dict) or row.get('pass') is not True
                   or not isinstance(row.get('case'), str) for row in cases)
            or {row['case'] for row in cases} != INACTIVE_RETENTION_CASES
            or not isinstance(negative, dict) or negative.get('pass') is not True
            or type(negative.get('exit_code')) is not int or negative['exit_code'] == 0
            or negative.get('detected_growth') is not True):
        raise ValueError('Native inactive retention receipt is incomplete')
    fields = ('malloc_size', 'memory_used_size', 'malloc_count', 'object_count',
              'shape_count', 'array_count', 'atom_count', 'string_count')
    for row in cases:
        if row.get('rounds') != 100 or row.get('records_per_round') != 1000:
            raise ValueError('Native inactive retention workload differs')
        for key in ('baseline', 'last_after_gc', 'max_after_gc'):
            memory = row.get(key)
            if (not isinstance(memory, dict) or any(type(memory.get(field)) is not int
                    or not 0 <= memory[field] <= 2**53 - 1 for field in fields)
                    or memory['object_count'] == 0):
                raise ValueError('Native inactive retention measurements are missing')
        if row['case'] == 'active-owned':
            # The normal post-GC plateau cannot detect per-dispatch garbage
            # that survives until the next sweep. These are separate maxima.
            peak = row.get('peak_before_gc')
            for field, slack in (('malloc_size', 65536), ('object_count', 128)):
                baseline = row['baseline'][field]
                if (not isinstance(peak, dict) or type(peak.get(field)) is not int
                        or not baseline <= peak[field] <= baseline + slack):
                    raise ValueError('Native inactive retention active window is unmeasured or growing')
        for key in ('last_after_gc', 'max_after_gc'):
            memory = row[key]
            if (memory['malloc_size'] > row['baseline']['malloc_size'] + 65536
                    or memory['object_count'] > row['baseline']['object_count'] + 128):
                raise ValueError('Native inactive retention did not reach a plateau')
    return len(cases)


def stage_inputs(cache, stage, compiler, env, log):
    for archive in hook_build.ARCHIVES:
        hook_build.extract_archive(hook_build.dependency(cache, archive, offline=True), stage)
    (stage / 'json.hpp').write_bytes(hook_build.dependency(cache, hook_build.JSON_FILES[0], offline=True))
    quickjs = stage / hook_build.QUICKJS_DIRECTORY
    minhook_include = stage / hook_build.MINHOOK_DIRECTORY / 'include'
    patch = (hook_build.SOURCE / hook_build.QUICKJS_PATCH).read_bytes()
    hook_build.apply_quickjs_patch(quickjs, patch)
    copyfile(quickjs / 'quickjs.h', stage / 'quickjs.h')
    flags = hook_build.native_c_flags(quickjs, minhook_include)
    for source in hook_build.quickjs_c_sources(quickjs):
        run([compiler, *flags, '-c', str(source), '-o', str(stage / f'{source.stem}.o')],
            env=env, stdout=log, stderr=STDOUT, check=True, timeout=90)
    return minhook_include / 'MinHook.h', sha256(patch).hexdigest()


def run_suite(command, log_path, env):
    with log_path.open('wb') as log:
        try:
            return run(command, cwd=hook_build.ROOT, env=env, stdout=log, stderr=STDOUT, timeout=180).returncode
        except TimeoutExpired:
            log.write(b'\nFixture runner timed out.\n')
            return 124


def validate_quickjs_lazy(stage, output, compiler, env, patch_hash):
    source_name = 'tests/quickjs_lazy_retry_test.cpp'
    source = hook_build.ROOT / source_name
    source_hash = sha256(source.read_bytes()).hexdigest()
    binary = stage / 'quickjs-lazy-test.exe'
    objects = [str(stage / f'{path.stem}.o') for path in hook_build.quickjs_c_sources(stage)]
    command = [compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-static', '-pthread',
               '-isystem', str(stage), str(source), *objects, '-o', str(binary)]
    output.mkdir(exist_ok=True)
    status = run_suite(command, output / 'build.log', env)
    if status:
        return status
    log = output / 'fixture.log'
    status = run_suite([str(binary)], log, env)
    if status:
        return status
    if ('PASS_QUICKJS_LAZY_RETRY cases=4' not in log.read_text(encoding='utf-8').splitlines()
            or sha256(source.read_bytes()).hexdigest() != source_hash):
        return 1
    receipt = {'pass': True, 'case_count': 4, 'source_sha256': {source_name: source_hash},
               'binary_sha256': sha256(binary.read_bytes()).hexdigest(), 'quickjs_patch_sha256': patch_hash,
               'command': command}
    (output / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    return 0


def validate(cache, output, receipt):
    compiler = which('g++')
    if compiler is None:
        raise ValueError('C++ compiler not found: g++')
    c_compiler = Path(compiler).with_name('gcc.exe')
    if not c_compiler.is_file():
        raise ValueError('matching C compiler not found')
    receipt['compiler'] = compiler
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    env['PATH'] = str(c_compiler.parent) + os.pathsep + env.get('PATH', '')
    runner = hook_build.ROOT / 'tests/build_owned_bounded_replay.py'
    with TemporaryDirectory(prefix='arkpie-engine-') as directory:
        stage = Path(directory)
        with (output / 'stage.log').open('wb') as log:
            minhook, receipt['quickjs_patch_sha256'] = stage_inputs(cache, stage, str(c_compiler), env, log)
        env['ARKDPS_NATIVE_JSON_HEADER'] = str(stage / 'json.hpp')
        receipt['case_counts'] = {}
        for suite in ('bounded', 'sampling'):
            command = [sys.executable, '-B', str(runner), '--fixture', suite, '--stage', str(stage),
                       '--minhook-header', str(minhook), '--output', str(output / suite), '--compiler', compiler,
                       '--optimization','O2']
            receipt['suites'][suite] = run_suite(command, output / f'{suite}.log', env)
            if receipt['suites'][suite] == 0:
                receipt['case_counts'][suite] = validate_engine_receipt(suite, output / suite / 'receipt.json')
        junit = output / 'config-allocation.xml'
        command = [sys.executable, '-B', '-m', 'pytest', 'tests/test_native_capture_config_allocation.py',
                   '-q', '-rs', '--assert=plain','--junitxml',str(junit)]
        receipt['suites']['config-allocation'] = run_suite(command, output / 'config-allocation.log', env)
        if receipt['suites']['config-allocation']==0:
            cases=ET.parse(junit).findall('.//testcase')
            passed=len(cases)==1 and all(not any(case.find(tag) is not None
                for tag in ('skipped','failure','error')) for case in cases)
            receipt['config_allocation']={'tests':len(cases),'executed_and_passed':passed}
            if not passed:receipt['suites']['config-allocation']=1
        receipt['suites']['quickjs-lazy'] = validate_quickjs_lazy(
            stage, output / 'quickjs-lazy', compiler, env, receipt['quickjs_patch_sha256'])
        command = [sys.executable, '-B', str(hook_build.ROOT / 'tests/build_native_inactive_retention.py'),
                   '--stage', str(stage), '--output', str(output / 'inactive-retention'),
                   '--compiler', compiler]
        receipt['suites']['inactive-retention'] = run_suite(command, output / 'inactive-retention.log', env)
        if receipt['suites']['inactive-retention'] == 0:
            receipt['inactive_retention_cases'] = validate_inactive_retention_receipt(
                output / 'inactive-retention/receipt.json')
    return int(any(receipt['suites'].values()))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--cache', default=Path('runtime/native-hook-cache'), type=Path)
    parser.add_argument('--output', default=Path('runtime/ci-native-engine-audit'), type=Path)
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('requires Windows')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    receipt = {'workflow_sha': os.environ.get('GITHUB_SHA'), 'suites': {}}
    try:
        return validate(args.cache.resolve(), output, receipt)
    except (OSError, ValueError, ET.ParseError, CalledProcessError, TimeoutExpired) as error:
        receipt['error'] = str(error)
        return 1
    finally:
        report = json.dumps(receipt, indent=2)
        (output / 'results.json').write_text(report + '\n', encoding='utf-8')
        print(report, flush=True)


if __name__ == '__main__':
    sys.exit(main())
