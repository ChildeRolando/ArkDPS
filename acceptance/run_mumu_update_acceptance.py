"""Run one pinned Copilot job against an isolated MuMu acceptance instance."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SHA256 = re.compile(r'[a-f0-9]{64}')
COMMIT = re.compile(r'[a-f0-9]{40}')
LOOPBACK = re.compile(r'127\.0\.0\.1:([0-9]{1,5})')


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _write(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def _check_ready(ready, expected):
    _require(ready.get('status') == 'observer_ready' and ready.get('event_status') == 'ready',
             'Product capture did not report observer_ready')
    for key, value in expected.items():
        _require(ready.get(key) == value, f'Product READY identity mismatch: {key}')


def _wait_ready(capture, path, expected, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _require(capture.poll() is None, 'Product capture exited before observer readiness')
        try:
            value = _json(path)
        except (FileNotFoundError, json.JSONDecodeError):
            # READY.json can appear before the writer has flushed the whole file.
            time.sleep(.2)
            continue
        _check_ready(value, expected)
        return
    raise TimeoutError('Timed out waiting for product observer readiness')


def _wait_job(task, capture, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _require(capture.poll() is None, 'Product capture exited before MAA completed')
        result = task.poll()
        if result is not None:
            _require(result == 0, f'MAA failed with status {result}. See maa.log and callbacks.')
            return
        time.sleep(.2)
    raise TimeoutError('Timed out running the MAA Copilot job')


def _wait_capture_record(capture, journal, kind, accepts, timeout):
    deadline = time.monotonic() + timeout
    prefix = f'{{"kind": "{kind}",'.encode()
    with journal.open('rb') as stream:
        while time.monotonic() < deadline:
            _require(capture.poll() is None, f'Product capture exited while waiting for {kind}')
            offset = stream.tell()
            line = stream.readline()
            if not line.endswith(b'\n'):
                stream.seek(offset)
                time.sleep(.2)
                continue
            # Most capture records carry large event/sample payloads.
            if line.startswith(prefix):
                data = json.loads(line)['data']
                if accepts(data):
                    return data
    raise TimeoutError(f'No qualifying {kind} record before the capture timeout')


def _wait_battle(task, capture, journal, receipt, job_timeout, archive_timeout):
    # Copilot completes its actions independently of the game clock. Keep a
    # single budget for play, then time persistence from the archive handoff.
    deadline = time.monotonic() + job_timeout
    _wait_job(task, capture, job_timeout)
    receipt['phase'] = 'battle'
    archive = _wait_capture_record(capture, journal, 'archive_ready',
                                   lambda row: bool(row.get('battle_id')), deadline - time.monotonic())
    receipt['phase'] = 'history'
    _wait_capture_record(capture, journal, 'history_saved',
                         lambda row: row.get('battle_id') == archive['battle_id'] and row.get('written') is True,
                         archive_timeout)


def _stable_lobby(record):
    scene = record.get('lifecycle') or {}
    return (record.get('kind') == 'waiting' and scene.get('target') == 'home'
            and scene.get('battle') is None and scene.get('transiting') is False)


def _launch(command, log, cwd):
    with log.open('xb') as stream:
        return subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stream,
                                stderr=subprocess.STDOUT, creationflags=NO_WINDOW)


def _stop(process, stop_file):
    if process is None or process.poll() is not None:
        return
    stop_file.touch(exist_ok=True)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _check_job_stage(maa, label, expected_stage):
    overview = _json(maa / 'resource' / 'Arknights-Tile-Pos' / 'overview.json')
    _require(isinstance(overview, dict), 'MAA stage overview is invalid')
    label = label.casefold()
    stages = {stage['levelId'].casefold() for stage in overview.values()
              if isinstance(stage, dict) and isinstance(stage.get('levelId'), str)
              and any(isinstance(value, str) and value.casefold() == label
                      for value in (stage.get(key) for key in ('code', 'name', 'stageId', 'levelId')))}
    _require(stages == {expected_stage.casefold()},
             'Copilot stage is ambiguous or differs from the expected native stage in MAA resources')


def _verify_target(adb, serial, frida_remote):
    sys.path.insert(0, str(ROOT))
    from connection import detect_instances

    result = detect_instances(str(adb), register_mumu=False)
    matches = [instance for instance in result.instances
               if instance.accessible and instance.certified and serial in instance.serials]
    _require(len(matches) == 1, 'Explicit ADB serial is not one accessible, certified MuMu instance')
    port = frida_remote.rsplit(':', 1)[1]
    forwards = subprocess.run([str(adb), 'forward', '--list'], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding='utf-8', timeout=8,
                              check=True, creationflags=NO_WINDOW)
    rows = (line.split() for line in forwards.stdout.splitlines())
    bindings = [row for row in rows if len(row) == 3 and row[1] == f'tcp:{port}']
    _require(len(bindings) == 1 and bindings[0][0] in matches[0].serials
             and bindings[0][2].startswith('tcp:'),
             'The Frida endpoint must be an existing ADB forward to the chosen test instance')
    return matches[0].instance_id


def _maa_worker(config_path):
    from threading import Event

    config = _json(config_path)
    output = config_path.parent
    ready = output / 'capture' / 'READY.json'
    stop = output / 'stop-maa'
    _check_ready(_json(ready), config['ready_identity'])
    _require(not stop.exists(), 'MAA was cancelled before startup')
    _require(_verify_target(config['adb'], config['serial'], config['frida_remote']) == config['instance_id'],
             'MuMu instance identity changed after capture started')

    maa = Path(config['maa_root'])
    sys.path.insert(0, str(maa / 'Python'))
    from asst.asst import Asst
    from asst.utils import InstanceOptionType, Message

    failed, completed = Event(), Event()
    with (output / 'maa-callbacks.jsonl').open('x', encoding='utf-8', buffering=1) as journal:
        @Asst.CallBackType
        def callback(message, detail, _):
            try:
                data = json.loads(detail.decode('utf-8'))
                journal.write(json.dumps({'message': message, 'detail': data}, ensure_ascii=False) + '\n')
                if message == Message.AllTasksCompleted.value:
                    completed.set()
                if message in (Message.InternalError.value, Message.InitFailed.value,
                               Message.TaskChainError.value, Message.TaskChainStopped.value):
                    failed.set()
                if message == Message.ConnectionInfo.value and data.get('what') in (
                        'ConnectFailed', 'Disconnected', 'Reconnecting'):
                    failed.set()
            except (AttributeError, OSError, UnicodeError, ValueError):
                failed.set()

        user_dir = output / 'maa-state'
        user_dir.mkdir()
        _require(Asst.load(maa, user_dir=user_dir), 'MaaCore or required resources failed to load')
        instance = Asst(callback)
        try:
            print('MaaCore', instance.get_version(), flush=True)
            _require(instance.set_instance_option(InstanceOptionType.kill_on_adb_exit, '0')
                     and instance.set_instance_option(InstanceOptionType.adblite_enabled, '1'),
                     'MaaCore did not accept isolated connection settings')
            _require(instance.connect(config['adb'], config['serial'], 'General'), 'MaaCore connection failed')
            _require(not (stop.exists() or failed.is_set()), 'MAA was cancelled or disconnected')
            job = output / 'copilot.json'
            _require(hashlib.sha256(job.read_bytes()).hexdigest() == config['job_sha256'],
                     'Copied Copilot job changed after capture started')
            params = {'formation': False, 'support_unit_usage': 0, 'use_sanity_potion': False}
            if config['stage_detail_ready']:
                params.update(filename=str(job), loop_times=1)
            else:
                # MaaCore's list mode navigates to the stage in the pinned job
                # and observes the end of battle, even with just one job.
                params['copilot_list'] = [{'filename': str(job), 'is_raid': False}]
            task = instance.append_task('Copilot', params)
            _require(task and instance.start(), 'MaaCore failed to start the pinned Copilot job')
            while instance.running() and not (stop.exists() or failed.is_set()):
                time.sleep(.2)
            _require(completed.wait(2) and not (stop.exists() or failed.is_set()),
                     'MaaCore did not confirm task completion')
        finally:
            instance.stop()
            del instance


def run(args):
    _require(args.isolated_test_instance, 'Confirm the explicitly configured isolated MuMu test instance')
    _require(COMMIT.fullmatch(args.expect_head) is not None, 'Expected HEAD must be the full commit SHA')
    _require(SHA256.fullmatch(args.job_sha256) is not None, 'Supply the pinned Copilot SHA-256')
    for endpoint in (args.serial, args.frida_remote):
        match = LOOPBACK.fullmatch(endpoint)
        _require(match is not None and 0 < int(match[1]) <= 65535, 'Use explicit local IPv4 endpoints')
    candidate = args.candidate_root.resolve()
    output = args.output.resolve()
    adb, python, maa = args.adb.resolve(), args.python.resolve(), args.maa_root.resolve()
    for file in (adb, python, maa / 'MaaCore.dll', maa / 'Python' / 'asst' / 'asst.py', candidate / 'app.py'):
        _require(file.is_file(), f'Required file is missing: {file}')
    _require((maa / 'resource').is_dir(), 'MAA resource directory is missing')
    _require(not output.is_relative_to(candidate) or output.is_relative_to(candidate / 'runtime'),
             'Keep evidence outside the candidate worktree or under its runtime directory')
    job = args.copilot.read_bytes()
    _require(hashlib.sha256(job).hexdigest() == args.job_sha256, 'Copilot job SHA-256 mismatch')
    job_metadata = json.loads(job.decode('utf-8-sig'))
    _require(isinstance(job_metadata, dict) and isinstance(job_metadata.get('stage_name'), str)
             and bool(job_metadata['stage_name'].strip()) and isinstance(job_metadata.get('actions'), list)
             and bool(job_metadata['actions']), 'Copilot job must declare one stage and a nonempty action sequence')
    _check_job_stage(maa, job_metadata['stage_name'], args.stage)

    output.mkdir(parents=True, exist_ok=False)
    capture_dir = output / 'capture'
    capture_stop, maa_stop = output / 'stop-capture', output / 'stop-maa'
    receipt = {'status': 'failed', 'head': args.expect_head, 'game_version': args.expect_version,
               'stage': args.stage, 'job_sha256': args.job_sha256, 'phase': 'preflight'}
    capture = task = None
    try:
        instance_id = _verify_target(adb, args.serial, args.frida_remote)
        _require(bool(instance_id), 'MuMu did not expose a stable instance identity')
        check = subprocess.run([str(python), '-B', '-c',
            "import frida; raise SystemExit(frida.__version__ != '17.26.1')"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=10, creationflags=NO_WINDOW)
        _require(check.returncode == 0, 'Capture Python does not load Frida 17.26.1')

        pinned_job = output / 'copilot.json'
        pinned_job.write_bytes(job)
        ready_identity = {'head': args.expect_head, 'game_version': args.expect_version,
                          'serial': args.serial, 'stage': args.stage, 'maa_job_sha256': args.job_sha256}
        config = output / 'maa-run.json'
        _write(config, {'adb': str(adb), 'serial': args.serial, 'maa_root': str(maa),
                        'instance_id': instance_id, 'ready_identity': ready_identity,
                        'frida_remote': args.frida_remote,
                        'job_sha256': args.job_sha256, 'stage_detail_ready': args.stage_detail_ready})
        receipt['phase'] = 'capture_readiness'
        # Embeddable Python's ._pth omits the script directory. Pin source imports
        # to this candidate even when reusing Python/Frida from a different ZIP.
        bootstrap = ('import runpy, sys; from pathlib import Path; '
                     'sys.argv.pop(0); app = sys.argv[0]; '
                     'sys.path.insert(0, str(Path(app).parent)); runpy.run_path(app, run_name="__main__")')
        capture = _launch([str(python), '-B', '-c', bootstrap, str(candidate / 'app.py'), '--platform', 'mumu',
            '--adb', str(adb), '--serial', args.serial, '--frida-remote', args.frida_remote,
            '--capture-seconds', str(args.job_timeout + args.archive_timeout + 30),
            '--wait-battle-seconds', str(args.ready_timeout), '--baseline-timeout', str(args.job_timeout),
            '--require-events', '--require-progress', '--expect-head', args.expect_head, '--stage', args.stage,
            '--output-dir', str(capture_dir), '--stop-file', str(capture_stop), '--maa-job', str(pinned_job),
            '--maa-log', str(output / 'maa-callbacks.jsonl')], output / 'capture-process.log', candidate)
        _wait_ready(capture, capture_dir / 'READY.json', ready_identity, args.ready_timeout)
        journal = capture_dir / 'capture.jsonl'
        _wait_capture_record(capture, journal, 'lifecycle_observation', _stable_lobby, args.ready_timeout)
        receipt['phase'] = 'copilot'
        task = _launch([sys.executable, '-B', str(Path(__file__).resolve()), '--maa-worker', str(config)],
                       output / 'maa.log', ROOT)
        _wait_battle(task, capture, journal, receipt, args.job_timeout, args.archive_timeout)
        _stop(capture, capture_stop)
        _require(capture.returncode == 0, 'Product capture failed during finalization')
        receipt['phase'] = 'verification'
        with (output / 'verification.log').open('xb') as log:
            verification = subprocess.run([sys.executable, '-B', str(ROOT / 'acceptance' / 'verify_mumu_update.py'),
                str(capture_dir), '--history-dir', str(candidate / 'runtime' / 'history'),
                '--expect-head', args.expect_head, '--game-version', args.expect_version, '--stage', args.stage,
                '--output', str(output / 'verification.json')], cwd=ROOT, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, timeout=120, creationflags=NO_WINDOW)
        _require(verification.returncode == 0, 'Battle acceptance failed. See verification.log.')
        receipt.update(status='passed', phase='complete')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        receipt['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        try:
            _stop(task, maa_stop)
        finally:
            try:
                _stop(capture, capture_stop)
            finally:
                _write(output / 'run-receipt.json', receipt)
    return output / 'verification.json'


def _positive(value):
    seconds = int(value)
    if not 1 <= seconds <= 1800:
        raise argparse.ArgumentTypeError('seconds must be between 1 and 1800')
    return seconds


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == '--maa-worker':
        _maa_worker(Path(argv[1]))
        return 0
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        'Use a dedicated test account in the authenticated lobby with the chosen roster prepared, '
        'and an existing ADB forward to the local Frida endpoint. The runner submits one Copilot job.'))
    parser.add_argument('--isolated-test-instance', action='store_true')
    parser.add_argument('--adb', required=True, type=Path)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--python', required=True, type=Path, help='Capture Python with Frida 17.26.1')
    parser.add_argument('--maa-root', required=True, type=Path)
    parser.add_argument('--copilot', required=True, type=Path)
    parser.add_argument('--job-sha256', required=True)
    parser.add_argument('--stage', required=True, help='Exact native stage ID for verification')
    parser.add_argument('--expect-head', required=True)
    parser.add_argument('--expect-version', required=True)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--candidate-root', type=Path, default=ROOT, help='Clean candidate checkout')
    parser.add_argument('--frida-remote', default='127.0.0.1:27043')
    parser.add_argument('--stage-detail-ready', action='store_true',
                        help='Use single-file mode when the pinned stage detail screen is already open')
    parser.add_argument('--ready-timeout', type=_positive, default=180)
    parser.add_argument('--job-timeout', type=_positive, default=360,
                        help='Total seconds for Copilot and battle completion, including play after the last action')
    parser.add_argument('--archive-timeout', type=_positive, default=45,
                        help='Seconds for history persistence after the battle archive is ready')
    try:
        print(run(parser.parse_args(argv)))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print(str(exc) or type(exc).__name__, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
