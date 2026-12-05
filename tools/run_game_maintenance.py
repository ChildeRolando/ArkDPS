"""Run one maintainer-requested layout and game asset maintenance transaction.

No scheduler, runtime activation or publication is performed by this tool.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
from http.client import HTTPException
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from game_assets import read_snapshot
from game_assets_update import update_game_assets

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
COMMIT = re.compile(r'[0-9a-f]{40}')
CHECK_ENVIRONMENT = (
    'PYTEST_ADDOPTS', 'PYTEST_PLUGINS', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD',
    'PYTHONPATH', 'PYTHONHOME', 'PYTHONHASHSEED', 'PYTHONUTF8', 'PYTHONIOENCODING',
    'ARKDPS_GAME_ASSETS_ROOT', 'ARKDPS_GAME_ASSET_MANIFESTS',
)
DEFAULT_TESTS = [
    'tests/test_game_maintenance.py', 'tests/test_check_mumu_update.py',
    'tests/test_game_assets_update.py',
    'tests/test_game_assets_stage_receipts.py', 'tests/test_game_assets.py',
    'tests/test_stage_names.py', 'tests/test_native_pc_probe.py', 'tests/test_no_legacy_tk.py',
]


def _json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'duplicate JSON key: {key}')
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding='utf-8-sig'), object_pairs_hook=unique)


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + '\n').encode('utf-8')


def _digest(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def _file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _file_state(path):
    try:
        return _file(path)
    except OSError as error:
        return dict(unavailable=type(error).__name__, errno=error.errno)


def _tree(path):
    """Hash opaque asset files, without duplicating the asset module's rules."""
    root = Path(path)
    if not root.exists():
        return {'missing': True}
    result = {}
    for file in sorted(root.rglob('*')):
        if file.is_symlink():
            raise ValueError(f'symlink in snapshot: {file}')
        if file.is_file():
            result[file.relative_to(root).as_posix()] = _file_state(file)
    return result


def _save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(_bytes(value))
    os.replace(temporary, path)


def _candidate_commit():
    values = []
    for args in (['rev-parse', 'HEAD'], ['status', '--porcelain']):
        # Regular files also work in the restricted Windows author environment.
        with tempfile.TemporaryFile() as log:
            result = subprocess.run(['git', *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=log, timeout=30, creationflags=NO_WINDOW)
            log.seek(0)
            output = log.read().decode('utf-8', errors='replace').strip()
        if result.returncode:
            raise ValueError(f'candidate Git identity check failed: {output}')
        values.append(output)
    if values[1]:
        raise ValueError('candidate checkout must be clean; commit the implementation first')
    return values[0]


def _pc_inputs(root):
    return {name: _file_state(root / name) if (root / name).is_file() else None for name in (
        'Arknights.exe', 'GameAssembly.dll',
        'Arknights_Data/il2cpp_data/Metadata/global-metadata.dat')}


def _layout(request):
    if request['platform'] == 'mumu':
        # Load the existing tool by file: its vendor "tools" namespace is separate.
        spec = importlib.util.spec_from_file_location(
            'maintenance_android_check', ROOT / 'tools' / 'check_mumu_update.py')
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        report, code = check.check_update()
        return dict(report, exit_code=code)
    from native_pc.probe_native_pc import (
        BILIBILI_BUILD_ID, BILIBILI_2801_BUILD_ID, verify_build)
    build, _ = verify_build(Path(request['game_root']))
    bilibili = build.get('source_build') in (BILIBILI_BUILD_ID, BILIBILI_2801_BUILD_ID)
    channel_matches = build['known_build'] and bilibili == (request['channel'] == 'bilibili')
    return dict(build, status='known_layout' if channel_matches else 'layout_review_needed',
                channel_matches=channel_matches)


def _resource_coverage(request):
    """Admit an expected list only when its provenance names this resource target."""
    revision = request['target'].get('resource_revision')
    evidence = request.get('resource_evidence') or {}
    source = evidence.get('expected_source') or {}
    expected = _digest(request['expected']) if request.get('expected') is not None else None
    named = lambda value: isinstance(value, str) and bool(value.strip())
    missing = []
    if not named(revision):
        missing.append('target.resource_revision')
    if not named(evidence.get('provider')) or evidence.get('revision') != revision:
        missing.append('resource_evidence provider/revision matching the resource target')
    if (not named(source.get('provider')) or not named(source.get('revision'))
            or expected is None or source.get('sha256') != expected):
        missing.append('expected_source provider/revision and matching expected-list sha256')
    return dict(status='unverified' if missing else 'provided',
                resource_revision=revision, expected_sha256=expected, missing=missing)


def _check_environment(check, environment=None):
    environment = os.environ if environment is None else environment
    return {key: environment.get(key) for key in sorted(
        set(CHECK_ENVIRONMENT) | set(check['environment_inputs']))}


def _prepare(request):
    request = deepcopy(request)
    if request.get('platform') not in ('mumu', 'pc'):
        raise ValueError('platform must be mumu or pc')
    channels = ('official',) if request['platform'] == 'mumu' else ('official', 'bilibili')
    if request.get('channel') not in channels:
        raise ValueError('unsupported platform/channel')
    if not isinstance(request.get('target'), dict) or not request['target'].get('version'):
        raise ValueError('target.version is required')
    evidence = request.get('resource_evidence')
    if evidence is not None and (not isinstance(evidence, dict) or (
            evidence.get('expected_source') is not None
            and not isinstance(evidence['expected_source'], dict))):
        raise ValueError('resource_evidence and expected_source must be objects when provided')
    for key in ('platform', 'channel'):
        if key in request['target'] and request['target'][key] != request[key]:
            raise ValueError(f'target {key} conflicts with maintenance target')
        request['target'][key] = request[key]
    if not COMMIT.fullmatch(request.get('candidate_commit', '')):
        raise ValueError('candidate_commit must be a full commit SHA')
    if request['candidate_commit'] != _candidate_commit():
        raise ValueError('candidate_commit differs from clean checkout HEAD')
    if not isinstance(request.get('sources'), list):
        raise ValueError('sources must be a locked list (empty explicitly permits old assets)')
    if request['platform'] == 'pc':
        request['game_root'] = str(Path(request['game_root']).resolve())
    if request.get('previous_root') is not None:
        request['previous_root'] = str(Path(request['previous_root']).resolve())
    for source in request['sources']:
        if source.get('local_path') is not None:
            source['local_path'] = str(Path(source['local_path']).resolve())
    request.setdefault('checks', [dict(name='affected-offline', kind='offline', required=True,
        command=[sys.executable, '-m', 'pytest', '-q', *DEFAULT_TESTS], timeout=300)])
    names = set()
    for check in request['checks']:
        name = check.get('name', '')
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', name) or name in names:
            raise ValueError('check names must be unique simple filenames')
        names.add(name)
        if check.get('kind') not in ('offline', 'live'):
            raise ValueError('check kind must be offline or live')
        if (not isinstance(check.get('command'), list) or not check['command']
                or not all(isinstance(arg, str) and arg for arg in check['command'])):
            raise ValueError('check command must be a nonempty argument list')
        check.setdefault('required', True)
        check.setdefault('timeout', 300)
        check.setdefault('environment_inputs', [])
        if (not isinstance(check['environment_inputs'], list) or not all(
                isinstance(key, str) and re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*', key)
                for key in check['environment_inputs'])):
            raise ValueError('environment_inputs must list environment variable names')
        if os.name == 'nt':
            check['environment_inputs'] = [key.upper() for key in check['environment_inputs']]
        if not isinstance(check['required'], bool) or not 1 <= check['timeout'] <= 1800:
            raise ValueError('invalid check requirement or timeout')
        if check['kind'] == 'live' and request.get('isolated_test_instance') is not True:
            raise ValueError('live checks require an explicitly isolated test instance')
    if not any(c['kind'] == 'offline' and c['required'] for c in request['checks']):
        raise ValueError('at least one required offline check is necessary')
    if request.get('live_required', False):
        if not any(c['kind'] == 'live' and c['required'] for c in request['checks']):
            raise ValueError('runtime evidence required: provide an isolated required live check')
    elif not request.get('live_reason'):
        raise ValueError('record why live checks are unnecessary in live_reason')
    request.setdefault('uncovered', [])
    if not isinstance(request['uncovered'], list) or not all(
            isinstance(item, str) for item in request['uncovered']):
        raise ValueError('uncovered must list unverified mechanisms')
    return request


def _inputs(request, layout):
    source_files = {}
    for source in request['sources']:
        path = source.get('local_path')
        if path is not None:
            source_files[path] = _file_state(path)
    check_files = {}
    for check in request['checks']:
        for arg in check['command']:
            path = Path(arg)
            if not path.is_absolute():
                path = ROOT / path
            if path.is_file():
                check_files[str(path.resolve())] = _file(path)
    for name in request.get('check_inputs', []):
        path = Path(name).resolve()
        check_files[str(path)] = _file(path)
    previous = request.get('previous_root')
    return dict(schema_version=1, request=request, layout=layout, source_files=source_files,
                previous_snapshot=_tree(Path(previous) / 'assets') if previous else {'absent': True},
                revisions=_digest(request.get('revisions')),
                expected=_digest(request['expected']) if 'expected' in request else 'absent',
                # Bind layout to the bytes verify_build actually checked, not a later read.
                binary_files={item['file']: item.get('sha256') for item in layout.get('files', [])}
                    if request['platform'] == 'pc' else None,
                check_files=check_files, python=sys.version,
                check_environments={check['name']: _check_environment(check)
                                    for check in request['checks']})


def _block_validation(state, path, phase):
    # Checks may have observed changed bytes even if the original input is later restored.
    for receipt in state['checks'].values():
        receipt['invalidated_by'] = phase
    state.update(phase=phase, automation_status='blocked')
    _save(path, state)


def _verify_pc_inputs(request, inputs, state, path):
    if (request['platform'] == 'pc' and inputs['layout'].get('files')
            and _pc_inputs(Path(request['game_root'])) != inputs['binary_files']):
        _block_validation(state, path, 'inputs_changed')
        raise ValueError('PC inputs changed after layout validation; rerun to verify current files')


def _valid_assets(state, directory):
    receipt = state.get('assets')
    if not receipt or receipt['status'] == 'failed':
        return False
    try:
        candidate = directory / state['asset_directory']
        if _tree(candidate) != state['asset_files']:
            return False
        relative = Path(receipt['path']).relative_to(candidate)
        if read_snapshot(candidate, relative.as_posix()).version != receipt['manifest_sha256']:
            return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _cached_assets(state, directory):
    # Transient unverified sources are retried even if their fallback was valid.
    return (state.get('asset_input_verification') == 'verified'
        and _valid_assets(state, directory) and not any(
            w['code'] == 'source_unverified' for w in state['assets']['warnings']))


def _verify_validation_inputs(request, layout, inputs, state, path):
    try:
        unchanged = (_inputs(request, layout) == inputs
                     and _candidate_commit() == request['candidate_commit'])
    except (OSError, ValueError):
        _block_validation(state, path, 'inputs_changed')
        raise
    if not unchanged:
        _block_validation(state, path, 'inputs_changed')
        raise ValueError('inputs changed during maintenance; rerun with current inputs')
    if state['assets']['status'] != 'failed' and not _valid_assets(state, path.parent):
        _block_validation(state, path, 'candidate_changed')
        raise ValueError('asset candidate changed during validation; rerun to regenerate')
    _verify_pc_inputs(request, inputs, state, path)


def _verify_asset_inputs(request, layout, inputs, state, path):
    _verify_validation_inputs(request, layout, inputs, state, path)
    fallback = state['assets']['fallback']
    if fallback.get('path'):
        # T02 may have read a replacement snapshot that was restored before our recheck.
        try:
            relative = Path(fallback['path']).relative_to(
                Path(request['previous_root']) / 'assets').as_posix()
            digest = inputs['previous_snapshot'].get(relative)
            matches = (digest is not None and fallback['manifest_sha256'] == digest
                       and fallback['version'] == digest)
        except (KeyError, TypeError, ValueError):
            matches = False
        if not matches:
            _block_validation(state, path, 'inputs_changed')
            raise ValueError('asset generation inputs changed: previous snapshot receipt mismatch')


def _cached_check(receipt, directory):
    return (receipt.get('input_verification') == 'verified'
            and not receipt.get('invalidated_by') and receipt.get('status') == 'passed'
            and bool(receipt.get('logs')) and all(
                (directory / name).is_file() and _file(directory / name) == digest
                for name, digest in receipt['logs'].items()))


def _check(check, directory, attempt):
    logs = {}
    environment = os.environ.copy()
    receipt = dict(name=check['name'], kind=check['kind'], required=check['required'],
                   command=check['command'], timeout=check['timeout'],
                   environment=_check_environment(check, environment), status='failed', exit_code=None,
                   input_verification='pending')
    for suffix in ('stdout', 'stderr'):
        name = f"{check['name']}-{attempt}.{suffix}.log"
        logs[suffix] = directory / name
    try:
        with logs['stdout'].open('xb') as stdout, logs['stderr'].open('xb') as stderr:
            result = subprocess.run(check['command'], cwd=ROOT, stdin=subprocess.DEVNULL,
                                    stdout=stdout, stderr=stderr, timeout=check['timeout'],
                                    creationflags=NO_WINDOW, env=environment)
        receipt.update(exit_code=result.returncode,
                       status='passed' if result.returncode == 0 else 'failed')
    except (OSError, subprocess.SubprocessError) as error:
        receipt['error'] = f'{type(error).__name__}: {error}'
    receipt['logs'] = {path.name: _file(path) for path in logs.values() if path.is_file()}
    return receipt


def run(request, output):
    request = _prepare(request)
    resource_coverage = _resource_coverage(request)
    output = Path(output).resolve()
    previous = request.get('previous_root')
    if output.is_relative_to(ROOT) and not output.is_relative_to(ROOT / 'runtime'):
        raise ValueError('keep evidence outside the checkout or under runtime')
    if previous and output.is_relative_to(Path(previous) / 'assets'):
        raise ValueError('maintenance output must not modify the old asset snapshot')
    try:
        layout = _layout(request)
    except (OSError, ValueError, EOFError, RuntimeError, NotImplementedError,
            HTTPException, zipfile.BadZipFile, zlib.error) as error:
        layout = dict(status='check_failed', error=f'{type(error).__name__}: {error}')
    inputs = _inputs(request, layout)
    identity = _digest(inputs)
    directory = output / identity
    directory.mkdir(parents=True, exist_ok=True)
    # Exclusive ownership prevents duplicate runs from racing over recovery state.
    lock = directory / 'running.lock'
    with lock.open('x', encoding='ascii') as stream:
        stream.write(str(os.getpid()))
    try:
        path = directory / 'state.json'
        try:
            state = _json(path)
            if state.get('identity') != identity or state.get('inputs') != inputs:
                raise ValueError('maintenance state identity mismatch')
        except FileNotFoundError:
            state = dict(identity=identity, inputs=inputs, checks={}, attempt=0)
        state['attempt'] += 1
        for name in ('report.json', 'report.md'):
            old_report = directory / name
            if old_report.exists():
                old_report.rename(directory / f"previous-{state['attempt']}-{name}")
        state.update(phase='assets', automation_status='running',
                     review_status='pending_review', publication_status='not_published')
        _save(path, state)
        _verify_pc_inputs(request, inputs, state, path)
        if not _cached_assets(state, directory):
            # Keep interrupted or rejected directories for inspection; never patch them.
            candidate = directory / f"assets-{state['attempt']}"
            state.pop('assets', None)
            state['checks'] = {}
            _save(path, state)
            result = update_game_assets(request['target'], request['sources'], candidate,
                expected=request.get('expected') if resource_coverage['status'] == 'provided' else None,
                previous_root=previous,
                revisions=request.get('revisions'))
            state.update(assets=result, asset_directory=candidate.name, asset_files=_tree(candidate),
                         asset_input_verification='pending')
            _save(path, state)
            _verify_asset_inputs(request, layout, inputs, state, path)
            state['asset_input_verification'] = 'verified'
            _save(path, state)
        state['phase'] = 'validation'
        _save(path, state)
        for check in request['checks']:
            cached = state['checks'].get(check['name'], {})
            if not _cached_check(cached, directory):
                state['checks'][check['name']] = _check(check, directory, state['attempt'])
                _save(path, state)
                # Verify before another check can restore bytes used by this result.
                # Keep it pending until the final atomic save also succeeds.
                _verify_validation_inputs(request, layout, inputs, state, path)
        _verify_validation_inputs(request, layout, inputs, state, path)
        assets = state['assets']
        # New receipts remain pending on disk until the final atomic state save.
        # An interrupted attempt must never turn an unchecked exit 0 into cached success.
        for receipt in state['checks'].values():
            receipt['input_verification'] = 'verified'
        validation = 'passed' if all(
            state['checks'][c['name']]['status'] == 'passed'
            for c in request['checks'] if c['required']) else 'failed'
        stop = ('layout' if layout['status'] != 'known_layout' else
                'assets' if assets['status'] == 'failed' else
                'validation' if validation != 'passed' else None)
        warnings = bool(assets['warnings']) or assets['coverage']['status'] != 'verified' or any(
            c['status'] != 'passed' for c in state['checks'].values())
        status = 'blocked' if stop else 'completed_with_warnings' if warnings else 'completed'
        state.update(phase=stop or 'complete', automation_status=status)
        maintenance_warnings = ['Resource coverage unconfirmed: ' + item
                                for item in resource_coverage['missing']]
        report = dict(schema_version=1, identity=identity, candidate_commit=request['candidate_commit'],
            target=request['target'], platform=request['platform'], channel=request['channel'],
            resource_evidence=request.get('resource_evidence'), inputs=inputs,
            resource_coverage_evidence=resource_coverage, maintenance_warnings=maintenance_warnings,
            layout_status=layout['status'], layout=layout, asset_status=assets['status'],
            asset_coverage=assets['coverage'], assets=assets, validation_status=validation,
            checks=list(state['checks'].values()), automation_status=status, stop_stage=stop,
            review_status='pending_review', publication_status='not_published',
            warning_audience='developer_maintainer_only', uncovered=request['uncovered'],
            live_validation=dict(required=request.get('live_required', False),
                                 reason=request.get('live_reason'),
                                 executed=[c['name'] for c in state['checks'].values() if c['kind'] == 'live']),
            recommendation='review_candidate' if not stop else 'resolve_stopped_stage',
            evidence_directory=str(directory))
        _save(path, state)
        _save(directory / 'report.json', report)
        lines = ['# Game update maintenance candidate', '',
                 f"Target: {request['target']['version']} / {request['platform']} / {request['channel']}",
                 f"Candidate: {request['candidate_commit']}", f'Identity: {identity}', '',
                 '| Gate | Result |', '| --- | --- |']
        for key in ('layout_status', 'asset_status', 'validation_status', 'automation_status',
                    'review_status', 'publication_status'):
            lines.append(f'| {key} | {report[key]} |')
        lines.extend(['', f"Asset coverage: {assets['coverage']['status']}",
                      '', 'Full source, binary, snapshot, difference, fallback and check evidence: report.json',
                      '', 'Warnings (maintainers only):',
                      *['- ' + warning for warning in maintenance_warnings],
                      *['- ' + json.dumps(w, ensure_ascii=False) for w in assets['warnings']],
                      '', 'Uncovered mechanisms:', *['- ' + item for item in request['uncovered']],
                      '', 'Automation completion means a reviewable candidate, not publication.'])
        (directory / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        return report
    finally:
        lock.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request', type=Path, help='Pinned maintenance JSON; paths relative to this file')
    parser.add_argument('output', type=Path, help='Evidence and isolated candidate directory')
    args = parser.parse_args(argv)
    try:
        request = _json(args.request)
        for key in ('game_root', 'previous_root'):
            if request.get(key) is not None:
                request[key] = str(args.request.parent / request[key])
        for source in request['sources']:
            if source.get('local_path') is not None:
                source['local_path'] = str(args.request.parent / source['local_path'])
        request['check_inputs'] = [str(args.request.parent / p) for p in request.get('check_inputs', [])]
        report = run(request, args.output)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        print(f'{type(error).__name__}: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True, sort_keys=True, indent=2))
    return 1 if report['automation_status'] == 'blocked' else 0


if __name__ == '__main__':
    raise SystemExit(main())
