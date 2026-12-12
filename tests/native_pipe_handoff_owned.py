"""Measure Windows pipe retirement on a self-owned, outbound-only fixture."""

from argparse import ArgumentParser
from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

if sys.platform == 'win32':
    import _winapi as win
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    disconnect = kernel.DisconnectNamedPipe
    disconnect.argtypes = [wintypes.HANDLE]
    disconnect.restype = wintypes.BOOL


TERMINAL_MS = 500
TERMINAL_TOLERANCE_MS = 150
RECOVERY_MS = 2000
IO_MS = 1000
PAUSE_SECONDS = 16
WAIT_TIMEOUT = 258
PIPE_BUSY = 231
IO_ABORTED = 995
IO_INCOMPLETE = 996
IO_PENDING = 997


def completion(operation, timeout=IO_MS):
    if win.WaitForSingleObject(operation.event, timeout) != 0:
        raise TimeoutError('overlapped operation did not complete')
    count, error = operation.GetOverlappedResult(False)
    assert error != IO_INCOMPLETE
    return count, error


def clean_operation(operation):
    operation.cancel()
    try:
        completion(operation)
    except TimeoutError:
        # This process owns only fixture handles. Keep the operation and its
        # Python-owned buffer alive through exit if the kernel never completes.
        print('fixture I/O did not retire after cleanup', file=sys.stderr, flush=True)
        os._exit(2)


def create_listener(stack, name, instances, *, first=False):
    flags = 0x40000002  # FILE_FLAG_OVERLAPPED | PIPE_ACCESS_OUTBOUND
    if first:
        flags |= 0x00080000  # FILE_FLAG_FIRST_PIPE_INSTANCE
    server = win.CreateNamedPipe(name, flags, 0x8,  # PIPE_REJECT_REMOTE_CLIENTS
                                 instances, 4096, 4096, IO_MS, 0)
    stack.callback(win.CloseHandle, server)
    return server


def open_client(name):
    return win.CreateFile(name, 0x80000000, 0, 0, 3, 0x40000000, 0)


def connect(stack, name, server):
    listening = win.ConnectNamedPipe(server, True)
    stack.callback(clean_operation, listening)
    client = open_client(name)
    stack.callback(win.CloseHandle, client)
    assert completion(listening) == (0, 0)
    return client


def read(stack, client, size):
    operation, status = win.ReadFile(client, size, True)
    assert status in (0, IO_PENDING)
    stack.callback(clean_operation, operation)
    return operation


def write(stack, server, payload):
    operation, status = win.WriteFile(server, payload, True)
    assert status in (0, IO_PENDING)
    stack.callback(clean_operation, operation)
    return operation


def frame(source, battle, sequence):
    # Request 1 deliberately recurs on every connection.
    return json.dumps(dict(id=1, source=source, queue_epoch=1, battle=battle,
                           sequence=sequence)).encode('utf-8') + b'\n'


def exchange(stack, server, client, payload):
    pending = read(stack, client, 512)
    assert completion(write(stack, server, payload)) == (len(payload), 0)
    assert completion(pending) == (len(payload), 0)
    return pending.getbuffer()


class Source:
    """Fixture ledger and a single revocable admission token."""

    def __init__(self):
        self.identity = uuid4().hex
        self.owner = None
        self.ledger = []
        self.ack = 0

    def grant(self):
        assert self.owner is None
        self.owner = object()
        return self.owner

    def admit(self, lease, *, battle=None, reply=None, ack=None):
        if self.owner is None or lease is not self.owner:
            return False
        if ack is not None:
            assert ack == self.ledger[-1][1]
            self.ack = ack
        else:
            expected = len(self.ledger) + 1
            assert reply == frame(self.identity, battle, expected)
            self.ledger.append((battle, expected))
        return True


def open_fixture(stack, instances):
    name = pipe_name()
    server = create_listener(stack, name, instances, first=True)
    client = connect(stack, name, server)
    source = Source()
    old = source.grant()
    prefix = exchange(stack, server, client, frame(source.identity, 'previous', 1))
    assert source.admit(old, battle='previous', reply=prefix)
    assert source.admit(old, ack=1)
    return name, server, client, source, old


def pipe_name():
    return r'\\.\pipe\ArkDPS.PipeHandoff.' + uuid4().hex


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 3)


def expire_terminal(event, start, source):
    assert win.WaitForSingleObject(event, TERMINAL_MS) == WAIT_TIMEOUT
    returned = elapsed(start)
    assert TERMINAL_MS - TERMINAL_TOLERANCE_MS <= returned <= TERMINAL_MS + TERMINAL_TOLERANCE_MS
    source.owner = None
    return returned


def first_next_sample(stack, server, client, source, old):
    assert source.ledger == [('previous', 1)] and source.ack == 1
    next_payload = frame(source.identity, 'next', 2)
    assert not source.admit(None, ack=2)
    assert not source.admit(old, battle='next', reply=next_payload)
    assert not source.admit(old, ack=2)
    new = source.grant()
    assert not source.admit(old, ack=2)
    assert source.admit(new, battle='next', reply=exchange(stack, server, client, next_payload))
    assert source.ack == 1
    assert source.admit(new, ack=2)
    assert source.ledger == [('previous', 1), ('next', 2)] and source.ack == 2


def run_blocked_write(instances):
    with ExitStack() as stack:
        name, server, _, source, old = open_fixture(stack, instances)
        start = time.perf_counter()
        blocked = write(stack, server, b'x' * (1024 * 1024))
        assert blocked.GetOverlappedResult(False)[1] == IO_INCOMPLETE
        terminal = expire_terminal(blocked.event, start, source)
        first_recovery = elapsed(start)
        busy = None
        if instances == 1:
            try:
                unexpected = open_client(name)
            except OSError as exc:
                assert exc.winerror == PIPE_BUSY
                busy = exc.winerror
            else:
                win.CloseHandle(unexpected)
                raise AssertionError('old connection should occupy the only instance')
        else:
            next_server = create_listener(stack, name, instances)
            next_client = connect(stack, name, next_server)
            first_next_sample(stack, next_server, next_client, source, old)
            next_sample = elapsed(start)
            assert blocked.GetOverlappedResult(False)[1] == IO_INCOMPLETE

        cancel_requested = elapsed(start)
        blocked.cancel()
        _, after_cancel = blocked.GetOverlappedResult(False)
        assert after_cancel in (IO_INCOMPLETE, IO_ABORTED)
        assert completion(blocked)[1] == IO_ABORTED
        old_completed = elapsed(start)
        if instances == 1:
            if not disconnect(server):
                raise ctypes.WinError(ctypes.get_last_error())
            next_client = connect(stack, name, server)
            first_next_sample(stack, server, next_client, source, old)
            next_sample = elapsed(start)
            assert old_completed <= next_sample
        else:
            assert next_sample <= old_completed
        assert next_sample - terminal <= RECOVERY_MS
        return dict(terminal_ms=terminal, terminal_outcome='unknown',
                    recovery_attempt_ms=first_recovery, first_open_error=busy,
                    cancel_requested_ms=cancel_requested, first_poll_after_cancel=after_cancel,
                    old_io_completed_ms=old_completed, old_io_result=IO_ABORTED,
                    first_next_sample_ms=next_sample, ack_after_terminal=1, final_ack=source.ack)


def run_late_reply(*, shared_name):
    with ExitStack() as stack:
        name, server, client, source, old = open_fixture(stack, 2 if shared_name else 1)
        start = time.perf_counter()
        pending = read(stack, client, 512)
        terminal = expire_terminal(pending.event, start, source)
        first_recovery = elapsed(start)
        if not shared_name:
            name = pipe_name()
        next_server = create_listener(stack, name, 2 if shared_name else 1, first=not shared_name)
        next_client = connect(stack, name, next_server)
        first_next_sample(stack, next_server, next_client, source, old)
        next_sample = elapsed(start)
        assert pending.GetOverlappedResult(False)[1] == IO_INCOMPLETE
        late = frame(source.identity, 'previous', 2)
        assert completion(write(stack, server, late)) == (len(late), 0)
        assert completion(pending) == (len(late), 0)
        old_completed = elapsed(start)
        assert pending.getbuffer() == late
        assert not source.admit(old, battle='previous', reply=pending.getbuffer())
        assert not source.admit(old, ack=2)
        assert source.ledger == [('previous', 1), ('next', 2)] and source.ack == 2
        assert next_sample <= old_completed and next_sample - terminal <= RECOVERY_MS
        return dict(terminal_ms=terminal, terminal_outcome='unknown',
                    recovery_attempt_ms=first_recovery, first_next_sample_ms=next_sample,
                    old_io_completed_ms=old_completed, old_io_result=0,
                    same_pipe_name=shared_name, late_reply_admitted=False, late_ack_admitted=False)


def run_pause():
    with ExitStack() as stack:
        _, server, client, source, lease = open_fixture(stack, 1)
        start = time.perf_counter()
        time.sleep(PAUSE_SECONDS)
        pause = elapsed(start)
        reply = exchange(stack, server, client, frame(source.identity, 'next', 2))
        assert source.admit(lease, battle='next', reply=reply)
        assert source.admit(lease, ack=2)
        return dict(idle_ms=pause, first_next_sample_ms=elapsed(start), same_lease=True)


def run_delayed_cancel():
    """Exercise the actual Python wait and release code with a controlled kernel."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from native_pc import native_hook_source as native

    class DelayedKernel:
        def __init__(self):
            self.now_ms = 0
            self.waits = []
            self.closed = []
            self.cancellations = []
            self.completed = False

        def CreateEventW(self, *_):
            return 2

        def ReadFile(self, *_):
            ctypes.set_last_error(IO_PENDING)
            return False

        def CancelIoEx(self, handle, overlap):
            self.cancellations.append((handle, overlap._obj))
            return True

        def WaitForSingleObject(self, event, timeout):
            assert event == 2
            if self.completed:
                return 0
            self.waits.append(timeout)
            self.now_ms += timeout
            return WAIT_TIMEOUT

        def CloseHandle(self, handle):
            assert self.completed
            self.closed.append(handle)

    pipe = native.NativePipe.__new__(native.NativePipe)
    kernel = pipe.kernel = DelayedKernel()
    pipe.handle, pipe._pending = 1, None
    pipe._lock = native.Lock()
    pipe._poisoned = False
    buffer = ctypes.create_string_buffer(64)

    with patch.object(native, 'time', SimpleNamespace(monotonic=lambda: kernel.now_ms / 1000)):
        try:
            pipe._io('ReadFile', buffer, len(buffer), TERMINAL_MS / 1000)
        except native.ObserverReadRetry:
            assert pipe._poisoned and pipe._pending[0] is buffer
        else:
            raise AssertionError('an incomplete read should time out')
        returned = kernel.now_ms
        pending = pipe._pending
        _, overlap, event, transferred = pending
        assert returned == TERMINAL_MS and event == 2 and transferred.value == 0 and kernel.closed == []
        try:
            pipe.close()
        except RuntimeError:
            assert pipe._pending is pending and pipe.handle == 1
        else:
            raise AssertionError('cannot finish closing before completion')
        first_close_return = kernel.now_ms
        assert first_close_return == returned and kernel.waits == [TERMINAL_MS, 0]
        assert kernel.closed == [] and kernel.cancellations == [(1, overlap)]
        kernel.completed = True
        pipe.close()
    assert pipe._pending is None and pipe.handle is None and kernel.closed == [2, 1]
    return dict(simulated=True, terminal_budget_ms=TERMINAL_MS, terminal_io_return_ms=returned,
                first_close_return_ms=first_close_return, pre_completion_waits_ms=kernel.waits,
                closed_before_completion=False, handles_closed_after_completion=len(kernel.closed))


def main():
    cases = {'single': lambda: run_blocked_write(1), 'multiple': lambda: run_blocked_write(2),
             'late': lambda: run_late_reply(shared_name=False),
             'late-shared': lambda: run_late_reply(shared_name=True),
             'pause': run_pause, 'delayed-cancel': run_delayed_cancel}
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=cases)
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('requires Windows named pipes')
    if not __debug__:
        parser.error('requires assertions')
    print(json.dumps(dict(case=args.case, fixture_pid=os.getpid(), **cases[args.case]()), sort_keys=True))


if __name__ == '__main__':
    main()
