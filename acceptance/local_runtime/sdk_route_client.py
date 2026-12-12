"""Own one SDK-only Frida session for the normal-UAC host's newly created root."""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from acceptance.local_runtime.sdk_route_observer import RuntimeSdkRouteSession, public_receipt, validate_synthetic_identity
from native_pc.frida_runtime import NativePcFridaRuntime, RuntimeState, FRIDA_VERSION
from native_pc.probe_native_pc import WindowsApi, ApiFailure, PC_2801_BUILD_ID, same_path, verify_build
from native_pc.windows_dll_loader import WindowsDllLoader


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def write_new(path, value):
    # Atomic publication: readers never parse a partial JSON receipt.
    temporary = path.with_suffix('.writing')
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    if path.exists():
        raise FileExistsError(path)
    temporary.rename(path)


def validate_frozen(run_root, expected):
    plan_path = run_root / 'plan.json'
    if sha256(plan_path) != expected:
        raise ValueError('plan_hash_mismatch')
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    route = plan['sdk_route']
    if time.time() * 1000 >= route['expires_unix_ms']:
        raise ValueError('expired_sdk_route_configuration')
    for relative, digest in route['bundle_files'].items():
        path = run_root / relative
        if path.is_symlink() or sha256(path) != digest:
            raise ValueError('frozen_bundle_hash_mismatch: ' + relative)
    for filename, digest in route['python_files'].items():
        if sha256(Path(filename)) != digest:
            raise ValueError('prepared_python_hash_mismatch')
    for relative, digest in plan['files'].items():
        if sha256(Path(route['game_root']) / relative) != digest:
            raise ValueError('frozen_game_input_mismatch: ' + relative)
    if len(plan['files']) != 17 or not (run_root / 'attempt.json').is_file():
        raise ValueError('normal_host_reservation_missing')
    return plan


def read_native_record(path):
    if os.name != 'nt':
        return path.read_text(encoding='utf-8-sig')
    # CRT open() maps sharing violations and access denied to the same errno 13.
    # Preserve GetLastError from the actual read handle; never retry arbitrary EACCES.
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        close(handle)
        raise
    with os.fdopen(descriptor, 'r', encoding='utf-8-sig') as stream:
        return stream.read()


def wait_native_record(path, deadline):
    last_publication_error = None
    while time.monotonic() < deadline:
        try:
            return json.loads(read_native_record(path))
        except (FileNotFoundError, json.JSONDecodeError) as error:
            last_publication_error = error
        except OSError as error:
            if getattr(error, 'winerror', None) != 32:  # ERROR_SHARING_VIOLATION
                raise
            last_publication_error = error
        time.sleep(min(.02, max(0, deadline - time.monotonic())))
    code = getattr(last_publication_error, 'winerror', None)
    detail = ' winerror=' + str(code) if code is not None else ''
    raise TimeoutError('normal_host_native_launch_record timeout' + detail) from last_publication_error


def measurement_coverage(observed):
    entries = observed.get('entries', [])
    events = observed.get('events', [])
    def covered(entry):
        installed, first = entry.get('installed_sequence'), entry.get('first_call_sequence')
        return (entry.get('target_verified') is True and entry.get('coverage') == 'covered'
                and isinstance(installed, int) and isinstance(first, int) and 0 < installed < first)
    called = [entry for entry in entries if entry.get('first_call_sequence') is not None]
    def returned(kind, return_kind):
        return any(row['kind'] == kind and any(covered(entry) and entry.get('return_kind') == return_kind
            and row.get('name') == entry['name'] and row.get('module', '').lower() == entry['module'].lower()
            and row['sequence'] > entry['first_call_sequence'] for entry in entries) for row in events)
    flags = {
        'watcher_armed': observed.get('watcher_armed') is True,
        'all_target_hooks_ready': (observed.get('ready') is True and observed.get('pending') == []
            and bool(observed.get('modules')) and all(row.get('stage') == 'installed' for row in observed['modules'])),
        'early_sdk_entry_observed': any(entry.get('sdk_init') is True and covered(entry) for entry in entries),
        'observed_entry_calls_covered': bool(called) and all(covered(entry) for entry in called)
            and not observed.get('coverage_gaps'),
        'configuration_return_observed': returned('configuration', 'configuration'),
        'first_version_return_observed': returned('version_url', 'url'),
        'no_recorded_failure': observed.get('failed') is None,
    }
    return {**flags, 'measurement_complete': all(flags.values()),
            'unobserved_entries': [entry['module'] + '!' + entry['name'] for entry in entries
                                   if entry.get('first_call_sequence') is None],
            'coverage_gaps': observed.get('coverage_gaps', []),
            'scope': 'First observed calls after each verified hook; not proof of loader/static initialization before module notification.'}


def host_process_verified(receipt):
    """Only the retained-handle host can finish the process ownership check."""
    check = receipt.get('host_process_check') or {}
    root, checked_root = receipt.get('root') or {}, check.get('root') or {}
    plan_hash = receipt.get('plan_sha256')
    coverage = check.get('process_start_coverage') or {}
    armed, born = coverage.get('armed_filetime'), root.get('created')
    return (isinstance(plan_hash, str) and len(plan_hash) == 64
            and check.get('plan_sha256') == plan_hash
            and bool(receipt.get('run_id')) and check.get('run_id') == receipt['run_id']
            and type(root.get('pid')) is int and checked_root.get('pid') == root['pid']
            and bool(root.get('created')) and str(checked_root.get('birth_filetime')) == root['created']
            and check.get('root_only_stop') == 'exit_confirmed'
            and check.get('unresolved_descendants') == {}
            and check.get('unregistered_descendants') == {}
            and coverage.get('source') == 'job_completion_port_and_accounting'
            and coverage.get('complete') is True
            and isinstance(armed, str) and armed.isdecimal() and isinstance(born, str) and born.isdecimal()
            and 0 < int(armed) < int(born)
            and coverage.get('root_pid') == root['pid']
            and coverage.get('root_birth_filetime') == root['created']
            and type(coverage.get('total_processes')) is int and coverage['total_processes'] > 0
            and type(coverage.get('observed_starts')) is int and coverage['observed_starts'] == coverage['total_processes']
            and type(coverage.get('active_processes')) is int and coverage['active_processes'] == 0
            and type(check.get('exit_code')) is int and check['exit_code'] == 0)


def local_ready_evidence(receipt, *, normal_game_startup):
    """Project observed business consumption; this does not make replay a game run."""
    observed = receipt.get('observation', {})
    events = observed.get('events', [])
    def last(kind, **fields):
        return next((row for row in reversed(events) if row.get('kind') == kind
                     and all(row.get(key) == value for key, value in fields.items())), {})
    network = last('network_response')
    sdk = last('managed_sdk_login_result')
    u8 = last('u8_auth_completed')
    login = last('game_response_consumed', boundary='game_login_response')
    sync = last('game_response_consumed', boundary='game_sync_response')
    player, home = last('game_local_player_ready'), last('game_home_requested')
    sequence = [row.get('sequence', 0) for row in (network, sdk, u8, login, sync, player, home)]
    flags = {
        'normal_owned_game_workflow': normal_game_startup is True,
        'measurement_complete': measurement_coverage(observed)['measurement_complete'],
        'local_network_consumed': network.get('returned') is True
            and network.get('synthetic_game_network_ready') is True,
        'synthetic_sdk_consumed': sdk.get('accepted') is True
            and sdk.get('code_matches_synthetic') is True,
        'u8_completed': u8.get('accepted') is True,
        'game_login_consumed': login.get('accepted') is True,
        'game_sync_consumed': sync.get('accepted') is True,
        'player_ready': player.get('login_accepted') is True and player.get('sync_accepted') is True,
        'home_requested': home.get('login_accepted') is True and home.get('sync_accepted') is True,
        'business_order': all(type(value) is int and value > 0 for value in sequence)
            and all(a < b for a, b in zip(sequence, sequence[1:])),
        'owned_root_released': receipt.get('root_exit_confirmed_before_release') is True,
        'owned_process_tree_verified': host_process_verified(receipt),
        'no_controller_failure': receipt.get('first_error') is None
            and receipt.get('script_error') is None and receipt.get('cleanup_errors') == [],
    }
    return {**flags, 'runtime_ready': all(flags.values()),
            'scope': 'M1 local player ready and home requested; no rendered lobby, battle, M2 isolation or terminal result claim.'}


class BasicProcess(ctypes.Structure):
    _fields_ = [(name, ctypes.c_void_p) for name in ('exit', 'peb', 'affinity', 'priority', 'pid', 'parent')]


class OwnedRootApi:
    """Discovery exposes only the root received from this controller's native parent."""
    def __init__(self, game_root):
        self.api = WindowsApi()
        self.game_root, self.pid, self.birth = game_root, None, None

    def __getattr__(self, name):
        return getattr(self.api, name)

    def named_processes(self):
        return [] if self.pid is None else [self.pid]

    def open_process(self, pid, rights):
        if pid != self.pid:
            raise RuntimeError('foreign_process_rejected')
        return self.api.open_process(pid, rights)

    def bind(self, root, armed):
        if self.pid is not None or root['owner_pid'] != os.getppid() or root['birth_filetime'] <= armed:
            raise RuntimeError('unowned_or_preexisting_root')
        handle = self.api.open_process(root['pid'], 0x1000)
        try:
            born, _ = self.api.process_times(handle)
            if (born != root['birth_filetime'] or self.api.exit_code(handle) != 259
                    or not same_path(self.api.image_path(handle), self.game_root / 'Arknights.exe')):
                raise RuntimeError('native_root_identity_mismatch')
            query = ctypes.WinDLL('ntdll').NtQueryInformationProcess
            query.argtypes = [wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
                              ctypes.POINTER(wintypes.ULONG)]
            query.restype = ctypes.c_long
            basic, returned = BasicProcess(), wintypes.ULONG()
            status = query(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic), ctypes.byref(returned))
            if status != 0:
                error = RuntimeError('NtQueryInformationProcess: 0x%08x' % (status & 0xffffffff))
                error.operation, error.status = 'NtQueryInformationProcess', status & 0xffffffff
                raise error
            if basic.pid != root['pid'] or basic.parent != os.getppid():
                raise RuntimeError('native_launch_parent_mismatch')
            self.pid, self.birth = root['pid'], born
        finally:
            self.api.close(handle)

    def alive(self):
        if self.pid is None:
            return False
        handle = None
        try:
            handle = self.open_process(self.pid, 0x1000)
            return self.api.process_times(handle)[0] == self.birth and self.api.exit_code(handle) == 259
        except ApiFailure as error:
            if error.code == 87:
                return False
            raise
        finally:
            if handle is not None: self.api.close(handle)


def observed_root_exit(previous):
    # Never erase the last successfully read SDK evidence when a native root dies.
    previous=dict(previous or {})
    return {**previous,'ready':False,'failed':previous.get('failed') or 'root_exited','root_exited':True}


def run(run_root, expected):
    import frida
    if sys.version_info[:3] != (3, 12, 10) or frida.__version__ != FRIDA_VERSION:
        raise ValueError('prepared_python_frida_abi_mismatch')
    plan = validate_frozen(run_root, expected)
    route, private = plan['sdk_route'], run_root / 'private'
    binding = json.loads((run_root / route['binding_file']).read_text(encoding='utf-8'))
    root_path = private / 'root-created.json'
    api = OwnedRootApi(Path(route['game_root']))
    receipt = {'runtime_ready': False, 'run_id': plan['run_id'], 'plan_sha256': expected, 'stage': 'arm_owned_watcher',
               'input_count': len(plan['files']), 'first_error': None, 'cleanup_errors': []}
    session = None
    root = None
    def build_check(game):
        # Do not replace the core three-file admission table with newly observed hashes.
        for relative, digest in plan['files'].items():
            if sha256(game / relative) != digest:
                raise ValueError('frozen_game_input_mismatch: ' + relative)
        report, layout = verify_build(game)
        if report.get('source_build') != PC_2801_BUILD_ID:
            raise ValueError('sdk_route_unsupported_build')
        return report, layout
    def loader(pid, **kwargs):
        if pid != api.pid or not api.alive():
            raise RuntimeError('foreign_loader_birth_rejected')
        return WindowsDllLoader(pid, **kwargs)
    class ObservedSdkRuntime(NativePcFridaRuntime):
        def _connect(self, frida, record):
            try:
                return super()._connect(frida, record)
            except Exception as error:
                cause = error.__cause__
                # Exception text can contain connection material. Retain its
                # type and digest, never credentials or arbitrary error text.
                receipt['endpoint_failure'] = {
                    'code': getattr(error, 'code', None),
                    'cause_type': type(cause).__name__ if cause else None,
                    'cause_sha256': hashlib.sha256(str(cause).encode('utf-8')).hexdigest() if cause else None,
                }
                raise

    runtime = ObservedSdkRuntime(api.game_root, runtime_dir=private / 'runtime', api=api,
        loader_factory=loader, build_check=build_check)
    try:
        runtime.start()
        deadline = time.monotonic() + 12
        while runtime.status != RuntimeState.WAITING_PROCESS or runtime._armed is None:
            if runtime.is_failed:
                raise RuntimeError(str(runtime.describe()))
            if time.monotonic() >= deadline:
                raise TimeoutError('NativePcFridaRuntime.arm timeout')
            time.sleep(.02)
        write_new(private / 'sdk-route-armed.json', {'run_id': plan['run_id'], 'armed_filetime': runtime._armed})
        receipt['stage'] = 'await_native_launch_record'
        root = wait_native_record(root_path, time.monotonic() + 12)
        if plan.get('coexistence') and plan['coexistence'].get('preload_order', 'native-first') == 'native-first':
            preload = wait_native_record(private / 'coexistence-preloaded.json', time.monotonic() + 12)
            if (preload['run_id'] != plan['run_id'] or preload['root']['pid'] != root['pid']
                    or preload['root']['birth_filetime'] != root['birth_filetime']):
                raise ValueError('coexistence_preload_identity_mismatch')
        api.bind(root, runtime._armed)
        receipt['root'] = {'pid': api.pid, 'created': str(api.birth)}
        if plan.get('coexistence') and plan['coexistence'].get('preload_order') == 'sdk-first':
            receipt['stage'] = 'ordinary_sdk_preload_before_ArkPie'
            runtime.wait_ready(12)
            write_new(private / 'coexistence-sdk-preloaded.json', {
                'run_id': plan['run_id'], 'root': receipt['root']})
            preload = wait_native_record(private / 'coexistence-preloaded.json', time.monotonic() + 12)
            if (preload['run_id'] != plan['run_id'] or preload['root']['pid'] != api.pid
                    or preload['root']['birth_filetime'] != api.birth):
                raise ValueError('coexistence_preload_identity_mismatch')
        if plan.get('coexistence') and plan['coexistence']['framework_phase'] == 'after-preloads':
            receipt['stage'] = 'ordinary_sdk_preload_before_framework'
            runtime.wait_ready(12)
            if not (private / 'coexistence-sdk-preloaded.json').exists():
                write_new(private / 'coexistence-sdk-preloaded.json', {
                    'run_id': plan['run_id'], 'root': receipt['root']})
            loaded = wait_native_record(private / 'coexistence-framework-loaded.json', time.monotonic() + 12)
            if (loaded['run_id'] != plan['run_id'] or loaded['root']['pid'] != api.pid
                    or loaded['root']['birth_filetime'] != api.birth):
                raise ValueError('coexistence_framework_identity_mismatch')
        binding.update(script_sha256=route['script_sha256'], pid=api.pid, created=str(api.birth), image_path=str(api.game_root / 'Arknights.exe'),
                       run_id=plan['run_id'])
        if 'synthetic_identity_file' in binding:
            identity_spec=binding['synthetic_identity_file']
            identity_path=run_root/'private-inputs'/'synthetic-account.json'
            if (identity_spec['path']!='private-inputs/synthetic-account.json' or sha256(identity_path)!=identity_spec['sha256']):
                raise ValueError('private_synthetic_identity_hash_mismatch')
            binding['private_synthetic_identity']=validate_synthetic_identity(json.loads(identity_path.read_text(encoding='utf-8')))
        deadline = time.monotonic() + route['observation_seconds']
        journal_path=private/'sdk-events.jsonl'
        with journal_path.open('x',encoding='utf-8'): pass
        binding['private_journal_path']=str(journal_path)
        receipt['stage'] = 'ordinary_loader_authenticate_create_script_load_armed'
        session = RuntimeSdkRouteSession(runtime, binding)
        order = (plan.get('coexistence') or {}).get('preload_order')
        concurrent = order in ('concurrent', 'session-first')
        observer = session.start(concurrent=concurrent or
                                 (plan.get('coexistence') or {}).get('framework_phase') == 'after-arkpie')
        if order == 'session-first':
            if not observer.armed:
                raise ValueError('expected_armed_sdk_session')
            write_new(private / 'sdk-session-started.json', {'run_id': plan['run_id'], 'root': root})
        receipt['stage'] = 'await_target_modules_ready'
        observer.wait_ready(deadline)
        if concurrent:
            # Both observers may start from the host receipt. The business
            # marker still requires a matching production observer lease.
            preload = wait_native_record(private / 'coexistence-preloaded.json', min(deadline, time.monotonic() + 12))
            if (preload['run_id'] != plan['run_id'] or preload['root']['pid'] != api.pid
                    or preload['root']['birth_filetime'] != api.birth):
                raise ValueError('coexistence_preload_identity_mismatch')
        receipt['stage'] = 'observe_covered_sdk_and_version_returns'
        while api.alive() and time.monotonic() < deadline:
            observed = observer.receipt()
            receipt['observation']=observed
            if observed['failed'] is not None or observer.fatal.is_set():
                break
            if plan.get('coexistence') or plan.get('replay_control') == 'local-sk5':
                business = local_ready_evidence(receipt, normal_game_startup=binding.get('normal_game_startup'))
                live_flags = [value for key, value in business.items()
                              if key not in ('owned_root_released', 'owned_process_tree_verified',
                                             'runtime_ready', 'scope')]
                marker = private / 'coexistence-business-ready.json'
                if all(live_flags) and not marker.exists():
                    write_new(marker, {'run_id': plan['run_id'], 'root': receipt['root'],
                                       'business': business})
                if (run_root / 'coexistence-result.json').exists():
                    break
            time.sleep(.1)
        receipt['observation'] = observer.receipt() if api.alive() else observed_root_exit(receipt.get('observation'))
        receipt['script_error'] = observer.script_error
    except BaseException as error:
        receipt['startup_runtime'] = runtime.describe()
        receipt['first_error'] = {'type': type(error).__name__, 'detail': str(error),
            'api': getattr(error, 'operation', None), 'code': getattr(error, 'code', None),
            'win32_error': (error.code if isinstance(error, ApiFailure) else getattr(error, 'winerror', None)),
            'ntstatus': getattr(error, 'status', None)}
        if session is not None and session.observer is not None:
            try:
                receipt['observation'] = session.observer.receipt()
            except Exception as read_error:
                receipt['observation_read_error'] = str(read_error)
                if session.last_receipt is not None: receipt['observation'] = session.last_receipt
            receipt['script_error'] = session.observer.script_error
    finally:
        if session is not None:
            receipt['sdk_session_stage'] = getattr(session, 'start_phase', 'not_started')
            receipt['sdk_script_stage'] = getattr(session.observer, 'start_phase', None)
            receipt['observer_start_timing'] = getattr(session.observer, 'start_timing', None)
        # Ask only the parent holding the original launch handle to stop its root.
        # A blocked native ReadFile can keep an onLeave alive; process exit precedes unload.
        if root is not None:
            try:
                write_new(private / 'sdk-route-stop-request.json', {'run_id': plan['run_id'],
                    'pid': root['pid'], 'birth_filetime': root['birth_filetime']})
                deadline = time.monotonic() + 12
                while api.alive() and time.monotonic() < deadline: time.sleep(.05)
                receipt['root_exit_confirmed_before_release'] = api.pid is not None and not api.alive()
            except Exception as error:
                receipt['cleanup_errors'].append('root_exit: ' + str(error))
        try:
            if session is not None: session.close()
        except Exception as error:
            receipt['cleanup_errors'].append('session_release: ' + str(error))
        try: runtime.close()
        except Exception as error: receipt['cleanup_errors'].append('runtime_release: ' + str(error))
        journal=private/'sdk-events.jsonl'
        if journal.exists():
            receipt['event_journal']=[]
            if journal.stat().st_size<=512*1024:
                for line in journal.read_text(encoding='utf-8').splitlines():
                    try:
                        row=json.loads(line)
                        if row['pid']!=api.pid or row['run_id']!=plan['run_id']: raise ValueError('journal_identity_mismatch')
                        receipt['event_journal'].append(row)
                    except (ValueError,KeyError): receipt['journal_incomplete']=True
            else: receipt['journal_incomplete']=True
        receipt['runtime'] = runtime.describe()
        receipt['startup_diagnostic'] = {key: receipt['runtime'].get(key) for key in ('loader', 'module_query', 'code')}
        if root is not None:
            try:
                check_path = private / 'host-process-check.json'
                receipt['host_process_check'] = wait_native_record(check_path, time.monotonic() + 12)
                receipt['host_process_check_sha256'] = sha256(check_path)
                if not host_process_verified(receipt):
                    raise ValueError('host_process_ownership_check_failed')
            except Exception as error:
                receipt['cleanup_errors'].append('host_process_check: ' + str(error))
        receipt['coverage'] = measurement_coverage(receipt.get('observation', {}))
        receipt['local_ready'] = local_ready_evidence(receipt, normal_game_startup=binding.get('normal_game_startup'))
        receipt['runtime_ready'] = receipt['local_ready']['runtime_ready']
        write_new(private / 'sdk-route-private.json', receipt)
        public = dict(receipt)
        if 'observation' in public: public['observation'] = public_receipt(public['observation'])
        # Runtime leases contain no authentication token, but remain private ownership data.
        public.pop('runtime', None)
        write_new(run_root / 'sdk-route-summary.json', public_receipt(public))
    observed = receipt.get('observation', {})
    return 0 if receipt['first_error'] is None and receipt.get('script_error') is None and not receipt['cleanup_errors'] and observed.get('failed') is None and observed.get('ready') and receipt['coverage']['measurement_complete'] and host_process_verified(receipt) else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-root', type=Path, required=True)
    parser.add_argument('--plan-sha256', required=True)
    args = parser.parse_args()
    raise SystemExit(run(args.run_root.resolve(strict=True), args.plan_sha256))
