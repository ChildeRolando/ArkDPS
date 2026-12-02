"""Measure terminal cancellation and the next sample using the recovery DLL in an owned child."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace


IO_INCOMPLETE = 996
IO_PENDING = 997


class CancellationTrace:
    """Observe the actual client I/O without deciding whether it may be released."""

    def __init__(self, kernel, started):
        self.started = started
        self.submitted = Event()
        self.rows = []
        self.pending = {}
        read = kernel.ReadFile
        cancel = kernel.CancelIoEx
        wait = kernel.WaitForSingleObject
        self.get_result = kernel.GetOverlappedResult

        def read_file(*arguments):
            ok = read(*arguments)
            error = ctypes.get_last_error()
            if not ok and error == IO_PENDING:
                self.submitted.set()
            ctypes.set_last_error(error)
            return ok

        def cancel_io(handle, overlap):
            ok = cancel(handle, overlap)
            error = ctypes.get_last_error()
            row = dict(cancel_return_ms=self.elapsed(), cancel_error=0 if ok else error)
            row['first_completion_query'] = self.query(handle, overlap, row)
            if row['first_completion_query'] == IO_INCOMPLETE:
                self.pending[overlap._obj.hEvent] = (handle, overlap, row)
            self.rows.append(row)
            ctypes.set_last_error(error)
            return ok

        def wait_for_event(event, timeout):
            result = wait(event, timeout)
            error = ctypes.get_last_error()
            if result == 0 and event in self.pending:
                handle, overlap, row = self.pending[event]
                self.query(handle, overlap, row)
                if 'completion_observed_ms' in row:
                    del self.pending[event]
            ctypes.set_last_error(error)
            return result

        kernel.ReadFile = read_file
        kernel.CancelIoEx = cancel_io
        kernel.WaitForSingleObject = wait_for_event

    def elapsed(self):
        return round((time.perf_counter() - self.started) * 1000, 3)

    def query(self, handle, overlap, row):
        transferred = wintypes.DWORD()
        ok = self.get_result(handle, overlap, ctypes.byref(transferred), False)
        status = 0 if ok else ctypes.get_last_error()
        if status != IO_INCOMPLETE:
            row.update(completion_observed_ms=self.elapsed(), completion_status=status,
                       completed_bytes=transferred.value)
        return status


def fixture_script(binary, original_source, export_offsets):
    source = original_source(binary)
    callback = 'onEnter(){},onLeave(){}'
    seed = 'sequence<=12'
    assert source.count(callback) == source.count(seed) == 1
    source = source.replace(seed, 'sequence<=2')
    status = 'function status(){return {capture_pause_version:1'
    assert source.count(status) == 1
    source = source.replace(status, 'function status(){return {acknowledged:ownedCanonicalStore.acknowledged,'
                            'capture_pause_version:1')
    source = 'let stallStarted=false, stallFinished=false, nextRecorded=false;\n' + source.replace(
        callback, """onEnter(){},onLeave(){
 if (stallFinished && !nextRecorded) {
  ownedCanonicalStore.append({sequence:ownedCanonicalStore.sequence+1, phase:'next'});
  nextRecorded=true;
 }
}""")
    # The child invokes this export itself only after the client submits its
    # terminal read. The delay keeps the native worker occupied across 500 ms.
    slow_offset = export_offsets(binary)['ArkDpsTestSlow']
    return source + r"""
const slowAddress=Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(SLOW_OFFSET);
const slowListener=Interceptor.attach(slowAddress, {arkdpsName:'owned.transport.terminal-delay',
 arkdpsCaptureContract:{...plan,name:'owned.transport.terminal-delay',address:slowAddress.toString()},
 onEnter(){
  if (stallStarted) return;
  stallStarted=true;
  const until=Date.now()+900;
  while (Date.now()<until) {}
  stallFinished=true;
 },
 onLeave(){}});
const stopOwnedTransport=rpc.exports.stop;
rpc.exports.stop=()=>{slowListener.detach();return stopOwnedTransport();};
""".replace('SLOW_OFFSET', str(slow_offset))


def publish(pipe, fixture):
    with ThreadPoolExecutor(max_workers=1) as worker:
        mark = worker.submit(pipe.request, 'mark')
        while not mark.done():
            fixture.command('benchmark', count=1)
            time.sleep(.01)
        result = mark.result()
    assert not result.get('retry') and result['queue_epoch'] == 1, result
    return result


def reject_retired_requests(requests, old, current):
    old_id, current_id = old._id, current._id
    rejected = {}
    for operation, request in requests.items():
        try:
            request()
        except RuntimeError as error:
            detail = getattr(error, 'native_pipe_failure', {})
            assert detail.get('reason') == 'unavailable' and detail.get('stage') == 'admission', detail
            rejected[operation] = detail['stage']
        else:
            raise AssertionError(f'retired {operation} returned a business result')
    assert (old._id, current._id) == (old_id, current_id), 'a retired operation sent a frame'
    return rejected


def run(binary, baseline):
    sys.path[:0] = [str(baseline), str(baseline / 'tests')]
    from event_observer import ObserverStatus
    from event_probe import ObserverReadRetry
    from native_pc.native_event_runtime.smoke import Fixture, export_offsets
    from native_pc.native_hook_source import NativeHookEventProbe, NativePipe
    from native_transport_recovery_owned import check_rejection, fixture_source

    class RecoveryPipe(NativePipe):
        def request(self, operation, **arguments):
            result = super().request(operation, **arguments)
            if operation == 'resume':
                self.resume = result
            return result

    with TemporaryDirectory(prefix='arkdps-native-terminal-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        old = replacement = trace = None
        receipt = dict(dll_sha256=sha256(binary.read_bytes()).hexdigest(), process=fixture.identity)
        try:
            fixture.configure(source=fixture_script(binary, fixture_source, export_offsets))
            original_code = fixture.command('load')['code']
            old = NativePipe(fixture.pipe_name, fixture.identity['pid'])
            hello = old.request('initialize', token=fixture.token)
            assert hello['transport_resume_version'] == hello['queue_epoch'] == 1, hello
            source_build = 'owned-terminal-handoff'
            process = SimpleNamespace(pid=fixture.identity['pid'],
                                      process_instance=(fixture.identity['pid'], fixture.identity['created']),
                                      process_alive=lambda: fixture.process.poll() is None)
            collector = SimpleNamespace(process=process, diagnostics=SimpleNamespace(version_actual=source_build))
            probe = NativeHookEventProbe(collector, pipe_factory=RecoveryPipe)
            probe._pipe = old
            probe._owned_process_instance = process.process_instance
            probe._transport_endpoint = (fixture.pipe_name, fixture.token, source_build)
            probe._native_queue_generation = hello['queue_epoch']
            probe.status = ObserverStatus.READY
            probe.reconnect_timeout = 2.0
            lifetime = probe._cursor_lifetime
            hooked_code = fixture.command('snapshot')['code']
            assert hooked_code['Integer'] != original_code['Integer']
            assert hooked_code['Slow'] != original_code['Slow']
            opening = publish(old, fixture)
            assert opening['sequence'] == 2, opening
            opening_token = opening['native_publication']['token']
            page = probe._read_wire_range('read', publication_token=opening_token, after=0, through=2)
            receipt['previous_prefix'] = [event['sequence'] for event in page['events']]
            assert receipt['previous_prefix'] == [1, 2]
            assert probe.commit_events(2)
            # Bind the deferred work to the connection that owns the original window.
            stale = dict(read=partial(old.request, 'read', publication_token=opening_token, after=0, through=2),
                         ack=partial(old.request, 'ack', sequence=3))

            trace = CancellationTrace(old.kernel, time.perf_counter())

            def terminal_mark():
                try:
                    probe._raw_request('mark', sampling='terminal', native_publication_version=1,
                                       timeout=probe.terminal_mark_timeout)
                except ObserverReadRetry:
                    return trace.elapsed()
                raise AssertionError('the terminal reply arrived before the client deadline')

            with ThreadPoolExecutor(max_workers=1) as worker:
                terminal = worker.submit(terminal_mark)
                assert trace.submitted.wait(1), 'terminal read did not enter overlapped I/O'
                fixture.command('start-threads', function='Slow', milliseconds=1)
                receipt.update(terminal_return_ms=terminal.result(timeout=4), terminal_outcome='unknown')
            assert trace.rows, 'terminal request returned without an observed CancelIoEx'
            assert old._poisoned and old.handle is not None
            receipt['retired_before_resume'] = reject_retired_requests(stale, old, old)

            receipt['first_recovery_attempt_ms'] = trace.elapsed()
            assert probe._restore_transport(old), 'the product probe did not restore the owned transport'
            replacement = probe._pipe
            assert replacement is not old and old.handle is None
            assert probe._cursor_lifetime is lifetime and probe.has_live_owned_transport()
            assert not probe._restore_transport(old), 'the retired pipe reclaimed transport ownership'
            resume = replacement.resume
            assert resume['transport_resume_version'] == resume['queue_epoch'] == 1, resume
            assert resume['acknowledged'] == resume['delivered'] == 2, resume
            receipt['resume'] = resume
            check_rejection(replacement, 'ack', 'request_rejected', sequence=3)
            fixture.command('join-threads')
            assert fixture.command('snapshot')['code'] == hooked_code
            next_mark = publish(replacement, fixture)
            assert next_mark['sequence'] == 3, next_mark
            page = probe._read_wire_range('read', publication_token=next_mark['native_publication']['token'],
                                          after=2, through=3)
            assert page['events'] == [{'sequence': 3, 'phase': 'next'}], page
            receipt['first_valid_next_sample_ms'] = trace.elapsed()
            receipt['next_event'] = page['events'][0]
            # ACK 3 is now valid on the new pipe. A misrouted old ACK would
            # advance the producer watermark before the new owner commits.
            receipt['retired_after_delivery'] = reject_retired_requests(stale, old, replacement)
            receipt['ack_after_retired_requests'] = probe._raw_request('capture_status')['acknowledged']
            assert receipt['ack_after_retired_requests'] == probe._acknowledged_sequence == 2
            assert probe.commit_events(3)
            receipt['next_ack'] = probe._raw_request('capture_status')['acknowledged']
            assert receipt['next_ack'] == 3
            stopped = replacement.request('stop')
            assert stopped['native_quiet'] is True and stopped['active'] == 0, stopped
            receipt['status'] = 'pass'
        finally:
            if trace is not None:
                receipt['old_client_io'] = trace.rows
            print(json.dumps(receipt, indent=2), flush=True)
            try:
                for pipe in (replacement, old):
                    if pipe is not None:
                        pipe.close()
            finally:
                fixture.close()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--binary', type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != 'win32' or not __debug__:
        parser.error('requires Windows and assertions')
    run(args.binary.resolve(), args.baseline.resolve())


if __name__ == '__main__':
    main()
