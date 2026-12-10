"""Bounded ARK-39 coordination around the packaged production capture."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import zipfile


CANDIDATE_SHA256 = '8daa50b657ead1178dd76e693c505ba580f05e09b4d81928df76cf38499f8f42'
FRAMEWORK_SHA256 = '34c498f95481f03084ee27bdf170284d571e7f05b564ae51b03f07ba6d490838'


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def freeze_inputs(run_root, spec):
    """Copy pinned material into this unused SDK round before hashing its plan."""
    if spec['variant'] not in ('minimal', 'statistics'):
        raise ValueError('unknown_coexistence_variant')
    phase = spec.get('framework_phase', 'after-business')
    method = spec.get('framework_method', 'window-hook')
    preload_order = spec.get('preload_order', 'native-first')
    if preload_order not in ('sdk-first', 'native-first'):
        raise ValueError('unsupported_preload_order')
    if phase not in ('after-business', 'after-preloads') or method not in ('window-hook', 'remote-thread'):
        raise ValueError('unsupported_framework_startup_order')
    target = run_root / 'coexistence'
    target.mkdir()
    for field, expected in (('candidate_archive', CANDIDATE_SHA256), ('framework_archive', FRAMEWORK_SHA256)):
        if digest(spec[field]) != expected:
            raise ValueError('coexistence_archive_mismatch: ' + field)
    with zipfile.ZipFile(spec['candidate_archive']) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            parts = Path(member.filename).parts
            if '..' in parts or Path(member.filename).is_absolute() or parts[0] != 'ArkDPS':
                raise ValueError('invalid_candidate_member')
            archive.extract(member, target / 'candidate')
    framework = target / 'framework'
    framework.mkdir()
    plugins = {'BetterBattle.dll', 'web_bridge.dll'}
    if spec['variant'] == 'statistics':
        plugins.add('damage_meter.dll')
    with zipfile.ZipFile(spec['framework_archive']) as archive:
        for member in archive.infolist():
            parts = Path(member.filename).parts
            root_dll = (len(parts) == 2 and parts[0] == 'ArkFramework'
                        and (parts[1].endswith('.dll') or parts[1] == 'ArkFrameworkLoader.exe'))
            plugin = len(parts) == 3 and parts[:2] == ('ArkFramework', 'plugins') and parts[2] in plugins
            if root_dll or plugin:
                destination = framework.joinpath(*parts[1:])
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(member))
    shutil.copyfile(spec['scenario'], framework / 'scenario.json')
    files = [path for path in target.rglob('*') if path.is_file()]
    return {
        'variant': spec['variant'], 'observation_seconds': 85,
        'framework_phase': phase, 'framework_method': method,
        'preload_order': preload_order,
        'python': str(target / 'candidate/ArkDPS/python/python.exe'),
        'entry': 'collector/acceptance/local_runtime/coexistence.py',
        'candidate_sha256': CANDIDATE_SHA256, 'framework_sha256': FRAMEWORK_SHA256,
        'scenario_sha256': digest(framework / 'scenario.json'),
    }, files


def publish(path, value):
    temporary = path.with_suffix('.writing')
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
    temporary.rename(path)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


LEAVE_RESULT_PREFIX = '已离开本地战斗，返回 '
REPLAY_RESULT_PREFIX = '录像回放已装载：scenario.json，'


def battle_status_after(framework, issued_ns):
    """Read the pinned plugin's main snapshot, never its damage battle counter."""
    path = framework / 'BetterBattle.status'
    try:
        with path.open('rb') as stream:
            before = os.fstat(stream.fileno())
            raw = stream.read()
            after = os.fstat(stream.fileno())
        version = lambda stat: (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        if (version(before) != version(after) or version(after) != version(path.stat())
                or len(raw) != after.st_size or after.st_mtime_ns <= issued_ns
                or (framework / 'BetterBattle.request').exists()):
            return None
        lines = raw.decode('utf-8').splitlines()
        if len(lines) < 3 or lines[0] not in ('ok=0', 'ok=1') or not raw.endswith(b'\n'):
            return None
        fields = dict(token.split('=', 1) for token in lines[2].split())
        if (not lines[2].startswith('battle=') or fields.get('battle') not in ('0', '1')
                or not fields.get('frame', '').isdecimal()):
            return None
        replay_lines = [line for line in lines[3:] if line.startswith('replay ')]
        replay = dict(token.split('=', 1) for token in replay_lines[0].split()[1:]) if len(replay_lines) == 1 else {}
        stage_lines = [line for line in lines[3:] if line.startswith('stage_input=')]
        stage_input = stage_lines[0].split()[0].partition('=')[2] if len(stage_lines) == 1 else ''
        return {'ok': lines[0] == 'ok=1', 'result': lines[1], 'battle': int(fields['battle']),
                'frame': int(fields['frame']), 'stage': fields.get('stage', ''), 'stage_input': stage_input,
                'phase': fields.get('phase'), 'replay': replay,
                'mtime_ns': after.st_mtime_ns, 'sha256': hashlib.sha256(raw).hexdigest()}
    except (OSError, UnicodeDecodeError, ValueError):
        # The upstream writer truncates in place; retry an incomplete read.
        return None


def sandbox_leave_after(framework, issued_ns):
    status = battle_status_after(framework, issued_ns)
    if (status and status['ok'] and status['result'].startswith(LEAVE_RESULT_PREFIX)
            and status['battle'] == 0):
        return status
    return None


def active_replay_after(framework, issued_ns, stage_id, level_id):
    status = battle_status_after(framework, issued_ns)
    if (status and status['ok'] and status['result'].startswith(REPLAY_RESULT_PREFIX)
            and status['battle'] == 1 and status['stage_input'] == stage_id and status['stage'] == level_id
            and status['phase'] == 'replay'
            and status['replay'].get('active') == '1' and status['replay'].get('file') == 'scenario.json'):
        return status
    return None


def publication_boundary(journal):
    """Freeze byte position and all prior scopes before issuing this round's command."""
    boundary = {'offset': 0, 'sessions': [], 'battles': []}
    if journal.exists():
        with journal.open('rb') as stream:
            for line in stream:
                boundary['offset'] = stream.tell()
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    continue
                if row.get('kind') == 'published':
                    data = row['data']
                    for field, key in (('session', 'sessions'), ('battle_id', 'battles')):
                        if data.get(field) and data[field] not in boundary[key]:
                            boundary[key].append(data[field])
    return boundary


def positive_publication(journal, boundary, issued_ns, first_status, current_status, root):
    """Only this birth, a new battle scope, and this replay's logical-frame window."""
    if not journal.exists():
        return None
    with journal.open('rb') as stream:
        stream.seek(boundary['offset'])
        while True:
            offset = stream.tell()
            line = stream.readline()
            if not line.endswith(b'\n'):
                return None
            try:
                row = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                continue
            if row.get('kind') != 'published':
                continue
            data = row['data']
            sample = positive_sample(data)
            if not sample:
                continue
            frame, mark = sample['frame'], sample['event_watermark'] or {}
            wall, observed = row.get('wall'), data.get('observed_at')
            birth = f"{root['pid']}:{root['birth_filetime']}:"
            if (not isinstance(sample['session'], str) or not sample['session'].startswith(birth)
                    or sample['session'] in boundary['sessions'] or not sample['battle_id']
                    or sample['battle_id'] in boundary['battles']
                    or type(frame) is not int or not first_status['frame'] <= frame <= current_status['frame']
                    or type(mark.get('frame')) is not int or not first_status['frame'] <= mark['frame'] <= frame
                    or type(mark.get('sequence')) is not int or mark['sequence'] <= 0
                    or any(type(value) not in (int, float) or not math.isfinite(value)
                           or value * 1e9 <= issued_ns for value in (wall, observed))):
                continue
            return dict(sample, publication={'offset': offset, 'end': stream.tell(), 'wall': wall,
                                             'observed_at': observed})


def run_sandbox_rounds(framework, output, command, wait_for, positive_publication, result):
    """Both rounds need their own active snapshot and acknowledged sandbox leave."""
    meta = read_json(framework / 'scenario.json')['meta']
    stage_id, level_id = meta['stage_id'], meta['start']['path']
    for round_number in (1, 2):
        boundary = publication_boundary(output / 'capture.jsonl')
        started_ns = command('replay start scenario.json')
        active = wait_for(lambda: active_replay_after(framework, started_ns, stage_id, level_id),
                          f'round {round_number} active battle timeout')

        def new_hit():
            current = active_replay_after(framework, started_ns, stage_id, level_id)
            if not current:
                return None
            item = positive_publication(boundary, started_ns, active, current)
            if (item and all(item['session'] != old['session'] and item['battle_id'] != old['battle_id']
                             for old in result['rounds'])):
                return dict(item, round=round_number, started_ns=started_ns, boundary=boundary,
                            start_status=active, hit_status=current)
            return None

        sample = wait_for(new_hit, f'round {round_number} real hit timeout')
        result['rounds'].append(sample)
        if round_number == 1:
            shutil.copyfile(framework / 'battle_operations.json', output / 'first-operations.json')
            shutil.copyfile(framework / 'battle_timeline.json', output / 'first-timeline.json')
        issued_ns = command('leave')
        status = wait_for(lambda: sandbox_leave_after(framework, issued_ns),
                          f'round {round_number} sandbox leave timeout')
        result.setdefault('sandbox_leaves', []).append(
            {'round': round_number, 'session': sample['session'], 'battle_id': sample['battle_id'],
             'hit_frame': sample.get('frame'), 'issued_ns': issued_ns, 'status': status})
    result['sandbox_leave_observed'] = True


def check_cancelled(private, run_id, expected):
    cancellation = read_json(private / 'coexistence-cancel.json')
    if cancellation is not None:
        if cancellation != {'run_id': run_id, 'plan_sha256': expected}:
            raise ValueError('coexistence_cancel_identity_mismatch')
        raise RuntimeError('coexistence_cancelled')


def positive_sample(sample):
    """A control trigger from event statistics, never a coexistence go certificate."""
    if sample.get('event_status') not in ('recording', 'finished'):
        return None
    rows = (sample.get('statistics') or {}).get('rows') or {}
    for row in rows.values():
        damage = row.get('observed_damage')
        if type(damage) in (int, float) and math.isfinite(damage) and damage > 0:
            return {key: sample.get(key) for key in
                    ('session', 'frame', 'game_time', 'event_status', 'battle_id', 'event_watermark')}
    return None


def run(run_root, expected):
    plan_path = run_root / 'plan.json'
    if digest(plan_path) != expected:
        raise ValueError('coexistence_plan_changed')
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    for relative, expected_hash in plan['sdk_route']['bundle_files'].items():
        if digest(run_root / relative) != expected_hash:
            raise ValueError('coexistence_bundle_changed: ' + relative)
    candidate = run_root / 'coexistence/candidate/ArkDPS'
    sys.path.insert(0, str(candidate / 'collector'))
    from app import _utf8_streams, parser_for
    from capture_cli import run_capture
    from native_pc.native_hook_runtime import NativeHookRuntime, RuntimeState
    from native_pc.probe_native_pc import ApiFailure, WindowsApi, same_path
    _utf8_streams()

    private = run_root / 'private'
    output = run_root / 'coexistence/capture'
    output.mkdir()
    framework = run_root / 'coexistence/framework'
    root_path = private / 'root-created.json'
    result = {'run_id': plan['run_id'], 'plan_sha256': expected, 'variant': plan['coexistence']['variant'],
              'normal_terminal': 'unverified', 'error': None, 'stages': [], 'rounds': []}

    class OwnedApi(WindowsApi):
        def named_processes(self):
            check_cancelled(private, plan['run_id'], expected)
            root = read_json(root_path)
            if root is None:
                return []
            if root['owner_pid'] != os.getppid():
                raise ValueError('coexistence_foreign_launch_record')
            if (plan['coexistence']['preload_order'] == 'sdk-first'
                    and not (private / 'coexistence-sdk-preloaded.json').exists()):
                return []
            return [root['pid']]

    api = OwnedApi()
    runtime = NativeHookRuntime(plan['sdk_route']['game_root'], runtime_dir=output,
                                collector_root=candidate / 'collector', api=api)
    capture_thread = None
    capture_errors = []
    deadline = time.monotonic() + plan['coexistence']['observation_seconds']

    def wait_for(check, label):
        while time.monotonic() < deadline:
            check_cancelled(private, plan['run_id'], expected)
            root = result.get('root')
            if root is not None:
                handle = None
                try:
                    handle = api.open_process(root['pid'], 0x1000)
                    if api.process_times(handle)[0] != root['birth_filetime'] or api.exit_code(handle) != 259:
                        raise RuntimeError('owned_root_exited_before_' + label)
                except ApiFailure as error:
                    if error.code == 87:
                        raise RuntimeError('owned_root_exited_before_' + label) from error
                    raise
                finally:
                    if handle is not None:
                        api.close(handle)
            value = check()
            if value:
                return value
            if runtime.is_failed:
                raise RuntimeError('ArkPie startup: ' + str(runtime.describe()))
            if capture_errors:
                raise RuntimeError('Packaged capture: ' + capture_errors[0])
            time.sleep(.05)
        raise TimeoutError(label)

    def command(text):
        path = framework / 'BetterBattle.request'
        if path.exists():
            raise RuntimeError('coexistence_command_slot_busy')
        temporary = path.with_suffix('.writing')
        with temporary.open('x', encoding='utf-8') as stream:
            stream.write(text + '\n')
        issued_ns = time.time_ns()
        temporary.rename(path)
        result['stages'].append({'command': text, 'monotonic': time.monotonic(), 'issued_ns': issued_ns})
        return issued_ns

    def load_framework(root):
        handle = api.open_process(root['pid'], 0x1000)
        try:
            if api.process_times(handle)[0] != root['birth_filetime'] or api.exit_code(handle) != 259:
                raise ValueError('framework_loader_birth_changed')
            expected_image = Path(plan['sdk_route']['game_root']) / 'Arknights.exe'
            if not same_path(api.image_path(handle), expected_image):
                raise ValueError('framework_target_changed')
            report_path = output / 'framework-loader.json'
            loaded = subprocess.run([str(framework / 'ArkFrameworkLoader.exe'), '--pid', str(root['pid']),
                '--method', plan['coexistence']['framework_method'],
                '--timeout-seconds', '10', '--report', str(report_path)], cwd=framework,
                capture_output=True, timeout=15)
            (output / 'framework-loader.stdout').write_bytes(loaded.stdout)
            (output / 'framework-loader.stderr').write_bytes(loaded.stderr)
            report = read_json(report_path)
            result['framework_loader'] = report
            if loaded.returncode != 0 or not report or report.get('success') is not True:
                raise RuntimeError('normal_framework_loader_failed: ' + str(loaded.returncode))
            result['stages'].append({'loaded': 'ArkFramework.dll', 'sha256': digest(framework / 'ArkFramework.dll')})
        finally:
            api.close(handle)

    try:
        runtime.start()
        wait_for(lambda: runtime.status == RuntimeState.WAITING_PROCESS, 'ArkPie arm timeout')
        publish(private / 'coexistence-armed.json', {'run_id': plan['run_id'], 'armed': runtime._armed})
        root = wait_for(lambda: read_json(root_path), 'owned root timeout')
        result['root'] = root
        wait_for(lambda: runtime.status == RuntimeState.READY, 'ArkPie preload timeout')
        lease = runtime.wait_ready(0)
        if (lease['pid'], lease['created']) != (root['pid'], root['birth_filetime']):
            raise ValueError('ArkPie_foreign_birth')
        publish(private / 'coexistence-preloaded.json', {'run_id': plan['run_id'], 'root': root})
        if plan['coexistence']['framework_phase'] == 'after-preloads':
            sdk_preload = wait_for(lambda: read_json(private / 'coexistence-sdk-preloaded.json'),
                                   'SDK ordinary preload timeout')
            if (sdk_preload['run_id'] != plan['run_id'] or sdk_preload['root']['pid'] != root['pid']
                    or sdk_preload['root']['created'] != str(root['birth_filetime'])):
                raise ValueError('SDK_preload_identity_mismatch')
            load_framework(root)
            publish(private / 'coexistence-framework-loaded.json', {'run_id': plan['run_id'], 'root': root})
        result['framework_load_order'] = plan['coexistence']['framework_phase']

        args = parser_for().parse_args([
            '--platform', 'native_pc', '--native-game-root', plan['sdk_route']['game_root'],
            '--native-pc-event-backend', 'native', '--stage', 'SK-5', '--capture-seconds', '70',
            '--wait-battle-seconds', '80', '--baseline-timeout', '40', '--require-events',
            '--require-progress', '--output-dir', str(output), '--stop-file', str(output / 'STOP'),
            '--expect-head', 'b0b2e7a4e6e31944a82a6e5226d8537334e03b84'])
        args.adb, args.serial, args.frida_remote = None, None, None

        def capture():
            try:
                run_capture(args, native_pc_observer_factory=runtime.observer_factory,
                            native_pc_bootstrap=runtime, state_dir=output / 'state')
            except Exception as error:
                capture_errors.append(str(error))

        capture_thread = threading.Thread(target=capture, name='ark39-packaged-capture')
        business = wait_for(lambda: read_json(private / 'coexistence-business-ready.json'), 'local business ready timeout')
        if (business['run_id'] != plan['run_id'] or business['root']['pid'] != root['pid']
                or business['root']['created'] != str(root['birth_filetime'])):
            raise ValueError('local_business_identity_mismatch')
        if plan['coexistence']['framework_phase'] == 'after-business':
            load_framework(root)
        wait_for(lambda: (framework / 'BetterBattle.status').exists(), 'BetterBattle status timeout')
        capture_thread.start()
        ready = wait_for(lambda: read_json(output / 'READY.json'), 'production ArkPie ready timeout')
        if ready['event_status'] != 'ready' or tuple(ready['process_instance']) != (root['pid'], root['birth_filetime']):
            raise ValueError('ArkPie_ready_identity_mismatch')
        result['arkpie_ready'] = ready
        run_sandbox_rounds(framework, output, command, wait_for,
                          lambda *args: positive_publication(output / 'capture.jsonl', *args, root), result)
    except Exception as error:
        result['error'] = {'type': type(error).__name__, 'message': str(error)}
    finally:
        (output / 'STOP').write_text('', encoding='utf-8')
        if capture_thread and capture_thread.ident is not None:
            capture_thread.join(timeout=8)
            result['capture_thread_stopped'] = not capture_thread.is_alive()
        result['capture_errors'] = capture_errors
        try:
            runtime.close()
        except Exception as error:
            result['cleanup_error'] = str(error)
        publish(run_root / 'coexistence-result.json', result)
    return 1 if (result['error'] or capture_errors or result.get('cleanup_error')
                 or result.get('capture_thread_stopped') is False) else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-root', type=Path, required=True)
    parser.add_argument('--plan-sha256', required=True)
    args = parser.parse_args()
    raise SystemExit(run(args.run_root, args.plan_sha256))
