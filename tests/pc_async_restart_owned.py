"""Restart the Windows Frida observer in one long-lived fixture process.

Run after the standard DLL build with the matching Gadget and Python Frida
package. No PID argument. Only the synthetic target, game discovery and clock
binding inputs are substituted. All script, DLL, transport and cursor lifetimes
are real, including the dedicated native worker.
"""
from argparse import ArgumentParser
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import patch

from pc_async_owned import (ROOT, DEFAULT_ASSET, DEFAULT_OUTPUT, FRIDA_VERSION, Host,
                            build, check_hits, digest, once, source, write)
from connection import VersionStatus
from event_probe import ObserverReadRetry, ObserverStatus
from native_pc import frida_runtime, native_hook_source as hooks
from native_pc.frida_runtime import NativePcFridaRuntime, RuntimeState, _GadgetObserver
from native_pc.probe_native_pc import ProcessEntry, WindowsApi


class MemoryCounters(ctypes.Structure):
    # PROCESS_MEMORY_COUNTERS_EX (Windows x64).
    _fields_ = [('cb', wintypes.DWORD), ('faults', wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in (
            'peak_ws', 'ws', 'peak_paged', 'paged', 'peak_nonpaged',
            'nonpaged', 'pagefile', 'peak_pagefile', 'private')]


class ChildMeasurements:
    def __init__(self, host, report):
        self.api = WindowsApi()
        self.process = host.process
        self.pid = self.process.pid
        self.created = host.identity['created']
        assert self.pid == host.identity['pid'] and self.alive()
        self.started = time.monotonic()
        self.samples = report['samples'] = []
        self.info = self.api.psapi.GetProcessMemoryInfo
        self.info.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
        self.info.restype = wintypes.BOOL
        self.mutex = self.api.kernel.OpenMutexW
        self.mutex.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        self.mutex.restype = wintypes.HANDLE

    def alive(self):
        return (self.process.poll() is None
                and self.api.process_times(self.process._handle)[0] == self.created)

    def threads(self):
        snapshot = self.api.kernel.CreateToolhelp32Snapshot(2, 0)
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = ProcessEntry(dwSize=ctypes.sizeof(ProcessEntry))
            found = self.api.kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while found:
                if entry.th32ProcessID == self.pid:
                    return entry.cntThreads
                found = self.api.kernel.Process32NextW(snapshot, ctypes.byref(entry))
            raise RuntimeError('Own process missing from thread census')
        finally:
            self.api.close(snapshot)

    def marker_exists(self):
        # Open by the owned birth, without creating, acquiring or waiting.
        name = f'Local\\ArkDPS.NativeEvents.{self.pid}.{self.created}'
        handle = self.mutex(0x00100000, False, name)
        if handle:
            self.api.close(handle)
            return True
        code = ctypes.get_last_error()
        if code != 2:  # ERROR_FILE_NOT_FOUND
            raise ctypes.WinError(code)
        return False

    def record(self, label, *, owned):
        assert self.alive()
        memory = MemoryCounters(cb=ctypes.sizeof(MemoryCounters))
        if not self.info(self.process._handle, ctypes.byref(memory), memory.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        row = dict(phase=label, seconds=time.monotonic() - self.started,
                   private_bytes=memory.private, threads=self.threads(),
                   mutex_present=self.marker_exists())
        self.samples.append(row)
        assert row['mutex_present'] is owned, row
        assert row['private_bytes'] > 0 and row['threads'] > 0, row


@contextmanager
def owned_runtime(host, measurements):
    # Start at discovery of the already loaded fixture Gadget. Keep real
    # endpoint registration, authentication, PID validation and retirement.
    runtime = NativePcFridaRuntime(host.root, runtime_dir=host.root)
    record = dict(host.identity, status='ready', source_build=hooks.BUILD_ID)
    birth = host.process.pid, host.identity['created']
    address, port = host.endpoint.split(':')
    assert frida_runtime.ADDRESS == address == '127.0.0.1'

    def alive(lease):
        return runtime._birth(lease) == birth and measurements.alive()

    def credentials(lease):
        assert alive(lease)
        return int(port), host.secret

    runtime._alive = runtime._module_present = alive
    runtime._credentials = credentials
    runtime._state(RuntimeState.STARTING)
    runtime._state(RuntimeState.AUTHENTICATING, lease=record, loaded=True)
    try:
        runtime._verify_endpoint(record)
        assert runtime._endpoint_owner.address == host.endpoint
        runtime._authenticated_birth = birth
        runtime._state(RuntimeState.READY)
        yield runtime
    finally:
        runtime.close()
    assert runtime.status == RuntimeState.CLOSED and runtime._endpoint_owner is None


def owned_collector(host, measurements):
    def bind(**data):
        assert data['native_process_pid'] == host.process.pid and measurements.alive()
        assert data['frame'] == 30 and data['game_time'] == 1 and data['native_fixed_time'] == str(1 << 32)
        assert data['native_stage_id'] == 'Activities/ACT3AUTOCHESS/level_act3autochess_m01'
        assert set(data['native_identity']) == {'controller', 'level', 'native', 'stats', 'logger'}
        return dict(native_session='owned-observer', source_build=hooks.BUILD_ID)

    process = SimpleNamespace(pid=host.process.pid, handle=host.process._handle,
                              process_instance=(host.process.pid, host.identity['created']),
                              process_alive=measurements.alive, observer_boot_ready=measurements.alive)
    diagnostics = SimpleNamespace(connection_ok=True, version_status=VersionStatus.COMPATIBLE,
                                  version_actual=hooks.BUILD_ID)
    return SimpleNamespace(process=process, observer_binding=bind, diagnostics=diagnostics)


def mark(observer):
    deadline = time.monotonic() + 5
    while True:
        try:
            result = observer.mark()
            assert result['sequence'] == 7 and result['native_session'] == 'owned-observer'
            return result
        except ObserverReadRetry:
            if time.monotonic() > deadline:
                raise
            time.sleep(.02)


def exercise(host, helper, report):
    measurements = ChildMeasurements(host, report)
    measurements.record('before_start', owned=False)
    collector = owned_collector(host, measurements)
    text = once(source(helper), 'id: 1234,', f'id: {host.process.pid},')
    text = once(text, 'send({ready:true,fixture:', "send({ready:true,arch:Process.arch,fixture:")
    report['source_sha256'] = sha256(text.encode()).hexdigest()

    def fixture_source(original, source_build):
        assert source_build == hooks.BUILD_ID and 'attachEventHook' in original
        return text

    installed = None
    send = hooks.PcLedgerPipe.request

    def trace(pipe, operation, **options):
        nonlocal installed
        answer = send(pipe, operation, **options)
        row = dict(operation=operation)
        for key in ('queue_epoch', 'sequence', 'acknowledged', 'through', 'after',
                    'native_quiet', 'active', 'retry', 'atomic_hp_settlement_version'):
            if key in answer:
                row[key] = answer[key]
        report['trials'][-1]['calls'].append(row)
        if operation == 'initialize':
            ready = answer['ready']
            assert ready['interceptor'] == 'frida' and ready['arch'] == 'x64'
            row.update(interceptor=ready['interceptor'], provider=answer['provider'])
            # The child still owns the same synthetic heap across script loss.
            # Reuse it only when all routes and starting bytes match exactly.
            world = ready['world']
            if installed is None:
                row.update(host.command('install', world=world))
                installed = world
            else:
                assert world['routes'] == installed['routes'] and world['ranges'] == installed['ranges']
                row.update(reused_owned_world=True)
        if operation == 'mark' and not answer.get('retry'):
            assert answer['atomic_hp_settlement_version'] == 8
            state = answer['native_async_capture']
            for key in ('reserved_ticket', 'processed_ticket', 'closed_ticket', 'published_ticket'):
                assert state[key] == 88
                row[key] = state[key]
            assert state['failure_code'] == 0 and state['replayed_snapshot_bytes'] > 0
            row.update(snapshot_bytes=state['replayed_snapshot_bytes'])
        return answer

    def trial(name, *, lose_script=False):
        run = dict(name=name, calls=[])
        report['trials'].append(run)
        observer = runtime.observer_factory(collector, None)
        assert type(observer) is _GadgetObserver
        measurements.record(name + '_starting', owned=False)
        try:
            observer.start()
            measurements.record(name + '_started', owned=True)
            script, session, pipe = observer.script, observer.session, observer._pipe
            assert observer.status == ObserverStatus.READY and observer.has_live_owned_transport()
            assert observer.probe_modes['probe_source']['dll_sha256'] == report['dll_sha256']
            assert observer in runtime._observers and not observer.script_error and observer._config is None
            assert observer._committed_sequence == observer._acknowledged_sequence == 0
            routes = [0, 1, 2]
            run['edges'] = [host.command('batch', route=i, count=1)['edges'] for i in routes]
            assert run['edges'] == [14, 54, 20]
            result = mark(observer)
            if lose_script:
                script.unload()
                assert script.is_destroyed and not observer.has_live_owned_transport()
                assert not observer.can_restore_owned_transport()
                try:
                    observer.read_through(result['sequence'])
                except RuntimeError as exc:
                    run['stale_read_rejected'] = str(exc)
                else:
                    raise AssertionError('An unloaded script still authorized its old publication')
                assert observer._committed_sequence == observer._acknowledged_sequence == 0
            else:
                page = observer.read_through(result['sequence'])
                assert page['native_session'] == 'owned-observer'
                assert page['events'][0]['kind'] == 'enemy_enter'
                check_hits(page['events'][1:], routes)
                run['events'] = page['events']
                assert observer.commit_events(result['sequence']) is True
                assert observer._acknowledged_sequence == 7
                measurements.record(name + '_stopping', owned=True)
            run['ack'] = observer._acknowledged_sequence
        finally:
            observer.stop()
        measurements.record(name + '_stopped', owned=False)
        assert observer.status == ObserverStatus.STOPPED and not observer.cleanup_errors
        assert not runtime._observers and not observer._reserved
        assert pipe.handle is None and script.is_destroyed and session.is_detached
        assert observer.script is None and observer.session is None and observer._pipe is None
        run.update(owners_released=True, hook_disable_confirmed=observer.hook_disable_confirmed,
                   retirement_confirmed=observer.frida_retirement_confirmed)
        # A vanished script cannot authorize automatic producer replacement.
        assert observer.frida_retirement_confirmed is (not lose_script)
        if lose_script:
            assert not any(row.get('native_quiet') or row['operation'] == 'ack' for row in run['calls'])
            assert not observer.hook_disable_confirmed
        else:
            assert run['calls'][-1]['native_quiet'] and observer.hook_disable_confirmed
        return run

    with (owned_runtime(host, measurements) as runtime,
          patch.object(hooks, 'native_pc_event_source', fixture_source),
          patch.object(hooks.PcLedgerPipe, 'request', trace)):
        first = trial('initial')
        second = trial('immediate_restart')
        assert first['events'] == second['events']
        trial('script_loss', lose_script=True)
        recovered = trial('after_loss')
        assert recovered['events'] == first['events']
    report['endpoint_released'] = True


def main():
    import frida
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=DEFAULT_OUTPUT.parent / 'dependencies')
    parser.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or frida.__version__ != FRIDA_VERSION:
        raise RuntimeError('Assertions and the pinned Python Frida module are required')
    if args.receipt.exists():
        raise FileExistsError(args.receipt)
    args.receipt.parent.mkdir(exist_ok=True, parents=True)
    binary = hooks.native_hook_binary(ROOT)
    report = dict(owned_only=True, success=False, trials=[], frida=frida.__version__,
                  gadget_sha256=digest(DEFAULT_ASSET), dll_sha256=digest(binary),
                  test_sha256=digest(Path(__file__)))
    try:
        with TemporaryDirectory(dir=args.receipt.resolve().parent) as temp:
            directory = Path(temp)
            helper = build(directory, args.cache.resolve())
            report['helper_sha256'] = digest(helper)
            root = directory / 'child'
            root.mkdir()
            host = Host(root, 'frida', binary, helper)
            try:
                report['birth'] = host.identity
                host.load_components()
                exercise(host, helper, report)
            finally:
                host.close()
                report['exit_code'] = host.process.returncode
            assert report['exit_code'] == 0
        report['success'] = True
    finally:
        write(args.receipt, report)
    print('Same-process Frida restart and script-loss recovery passed', args.receipt)


if __name__ == '__main__':
    main()
