"""Inspect or disconnect one verified ArkPie transport; never close remote handles.

The public CLI discovers identities from an existing package.  Internal children
only query a duplicate owned by their direct parent.  Importing this module does
not load Windows libraries or access any process.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time


@dataclass(frozen=True)
class Target:
    pid: int
    created_filetime: int
    game_image: Path
    client_image: Path
    endpoints: tuple[str, ...]
    queue_epoch: int = 1


class SafetyError(RuntimeError):
    def __init__(self, reason: str, *, win32_error: int | None = None):
        self.reason = reason
        self.win32_error = win32_error
        super().__init__(reason)


class DisconnectError(SafetyError):
    """The disconnect API was entered; its effect must not be called unattempted."""


def _require(ok, reason):
    if not ok:
        raise SafetyError(reason)


def _uint(value, maximum=2**64 - 1, minimum=1):
    return type(value) is int and minimum <= value <= maximum


def _image(path):
    return os.path.normcase(str(Path(path).resolve()))


def _validate_target(target):
    _require(isinstance(target, Target), 'invalid_target')
    _require(_uint(target.pid, 2**32 - 1) and _uint(target.created_filetime), 'invalid_process_identity')
    _require(_uint(target.queue_epoch, 2**53 - 1), 'invalid_queue_epoch')
    _require(isinstance(target.game_image, Path) and target.game_image.is_absolute()
             and isinstance(target.client_image, Path) and target.client_image.is_absolute(), 'invalid_image_path')
    _require(type(target.endpoints) is tuple and 1 <= len(target.endpoints) <= 128, 'invalid_endpoints')
    expression = re.compile(r'\\Device\\NamedPipe\\ArkDPS\.NativeEvents\.'
                            + str(target.pid) + r'-[0-9a-fA-F]{32}\Z', re.IGNORECASE)
    _require(all(type(x) is str and len(x) <= 256 and expression.fullmatch(x)
                 for x in target.endpoints), 'invalid_endpoints')
    _require(len({x.casefold() for x in target.endpoints}) == len(target.endpoints), 'duplicate_endpoints')


def _identity(api, handle, *, pid, image, created=None):
    value = api.process_identity(handle)
    _require(type(value) is dict and value.get('alive') is True
             and type(value.get('pid')) is int and value['pid'] == pid
             and _uint(value.get('created_filetime'))
             and isinstance(value.get('image'), (str, Path)), 'process_identity_unavailable')
    _require(_image(value['image']) == _image(image), 'process_image_mismatch')
    if created is not None:
        _require(value['created_filetime'] == created, 'process_birth_mismatch')
    return value['created_filetime']


def _pipe_identity(api, handle, target, *, client_pid=None):
    value = api.pipe_identity(handle)
    _require(type(value) is dict and value.get('server_end') is True
             and type(value.get('server_pid')) is int and value['server_pid'] == target.pid
             and _uint(value.get('client_pid'), 2**32 - 1), 'pipe_identity_mismatch')
    if client_pid is not None:
        _require(value['client_pid'] == client_pid, 'pipe_client_changed')
    return value['client_pid']


def _same_object(api, first, second):
    value = api.same_object(first, second)
    _require(type(value) is bool, 'invalid_object_comparison')
    return value


def disconnect_target(target: Target, api=None, execute=False) -> dict:
    """Keep local duplicates alive through revalidation and at most one action.

    Safety failures raise SafetyError; once disconnect() is entered, failures
    raise DisconnectError.  Only local handles returned by the API are closed.
    """
    _validate_target(target)
    _require(type(execute) is bool, 'invalid_execute')
    api = WindowsAPI() if api is None else api
    owned = []
    try:
        server = api.open_process(target.pid, duplicate=True)
        owned.append(server)
        _identity(api, server, pid=target.pid, image=target.game_image, created=target.created_filetime)
        entries = api.enumerate_handles(target.pid)
        _require(type(entries) in (list, tuple) and len(entries) <= 50000, 'invalid_handle_inventory')
        matches = []
        aliases = skipped = 0
        endpoint_set = {x.casefold() for x in target.endpoints}
        for entry in entries:
            _require(type(entry) is dict and _uint(entry.get('handle'))
                     and _uint(entry.get('object'), minimum=0) and _uint(entry.get('access'), 2**32 - 1, 0),
                     'invalid_handle_inventory')
            if entry['access'] & 3 != 3:
                continue  # The resident server is PIPE_ACCESS_DUPLEX.
            try:
                duplicate = api.duplicate_handle(server, entry['handle'])
            except OSError:
                continue  # An unrelated handle can close during inventory.
            owned.append(duplicate)
            retain = False
            try:
                name = api.pipe_name(duplicate)
                if name is None:
                    skipped += 1
                    continue
                if type(name) is not str or name.casefold() not in endpoint_set:
                    continue
                client_pid = _pipe_identity(api, duplicate, target)
                same = [x for x in matches if _same_object(api, duplicate, x['handle'])]
                _require(len(same) <= 1, 'invalid_object_comparison')
                if same:
                    previous = same[0]
                    _require(previous['client_pid'] == client_pid and previous['name'].casefold() == name.casefold(),
                             'pipe_alias_changed')
                    aliases += 1
                    continue
                client = api.open_process(client_pid, duplicate=False)
                owned.append(client)
                client_birth = _identity(api, client, pid=client_pid, image=target.client_image)
                matches.append(dict(handle=duplicate, remote_handle=entry['handle'], name=name,
                                    client_pid=client_pid, client=client, client_birth=client_birth))
                retain = True
            finally:
                if not retain:
                    owned.remove(duplicate)
                    api.close(duplicate)
        _require(len(matches) == 1, 'no_matching_pipe' if not matches else 'multiple_matching_pipes')
        selected = matches[0]
        if execute:
            before = getattr(api, 'before_disconnect', None)
            if before is not None:
                before()  # Rebind package before the final complete identity check.
        _identity(api, server, pid=target.pid, image=target.game_image, created=target.created_filetime)
        _identity(api, selected['client'], pid=selected['client_pid'], image=target.client_image,
                  created=selected['client_birth'])
        current = api.duplicate_handle(server, selected['remote_handle'])
        owned.append(current)
        _require(_same_object(api, selected['handle'], current), 'source_handle_reused')
        final_name = api.pipe_name(selected['handle'])
        _require(type(final_name) is str and final_name.casefold() == selected['name'].casefold(),
                 'pipe_endpoint_changed')
        _pipe_identity(api, selected['handle'], target, client_pid=selected['client_pid'])
        result = dict(version=1, status='eligible', action_state='not_requested',
                      pid=target.pid, created_filetime=str(target.created_filetime), queue_epoch=target.queue_epoch,
                      client_pid=selected['client_pid'], client_created_filetime=str(selected['client_birth']),
                      candidate_objects=1, aliases=aliases, skipped_name_queries=skipped,
                      server_image_verified=True, client_image_verified=True,
                      recovery_verified=False)
        if execute:
            try:
                api.disconnect(selected['handle'])
            except Exception as exc:
                raise DisconnectError('disconnect_result_unknown', win32_error=_error_code(exc)) from exc
            result.update(status='disconnected', action_state='completed')
        return result
    except SafetyError:
        raise
    except Exception as exc:
        raise SafetyError('identity_query_failed', win32_error=_error_code(exc)) from exc
    finally:
        for handle in reversed(owned):
            try:
                api.close(handle)
            except Exception:
                pass  # Never convert a known action result into an invented second action.


def _error_code(error):
    value = getattr(error, 'winerror', None)
    if value is None:
        value = getattr(error, 'errno', None)
    return value if type(value) is int and 0 <= value <= 2**32 - 1 else None


# Windows implementation and the package-only CLI are defined below.  WinDLL is
# intentionally loaded only when WindowsAPI is constructed.
class WindowsAPI:
    def __init__(self, *, before_disconnect=None, action_started=None):
        _require(os.name == 'nt', 'windows_required')
        import ctypes as C
        from ctypes import wintypes as W
        self.C, self.W = C, W
        self.k = C.WinDLL('kernel32', use_last_error=True)
        self.n = C.WinDLL('ntdll')
        self.base = C.WinDLL('kernelbase', use_last_error=True)
        self.base.CompareObjectHandles.argtypes = [W.HANDLE, W.HANDLE]
        self.base.CompareObjectHandles.restype = W.BOOL
        self.before_disconnect = before_disconnect
        self.action_started = action_started
        pointer = C.c_size_t

        class HandleEntry(C.Structure):
            _fields_ = [('Object', C.c_void_p), ('ProcessId', pointer), ('HandleValue', pointer),
                        ('GrantedAccess', W.ULONG), ('CreatorBackTraceIndex', W.USHORT),
                        ('ObjectTypeIndex', W.USHORT), ('HandleAttributes', W.ULONG), ('Reserved', W.ULONG)]

        class UnicodeString(C.Structure):
            _fields_ = [('Length', W.USHORT), ('MaximumLength', W.USHORT), ('Buffer', C.c_void_p)]

        self.HandleEntry, self.UnicodeString = HandleEntry, UnicodeString
        signatures = {
            'OpenProcess': ([W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            'CloseHandle': ([W.HANDLE], W.BOOL),
            'GetCurrentProcess': ([], W.HANDLE),
            'GetProcessId': ([W.HANDLE], W.DWORD),
            'GetProcessTimes': ([W.HANDLE] + [C.POINTER(W.FILETIME)] * 4, W.BOOL),
            'WaitForSingleObject': ([W.HANDLE, W.DWORD], W.DWORD),
            'QueryFullProcessImageNameW': ([W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)], W.BOOL),
            'DuplicateHandle': ([W.HANDLE, W.HANDLE, W.HANDLE, C.POINTER(W.HANDLE), W.DWORD, W.BOOL, W.DWORD], W.BOOL),
            'GetFileType': ([W.HANDLE], W.DWORD),
            'GetNamedPipeInfo': ([W.HANDLE] + [C.POINTER(W.DWORD)] * 4, W.BOOL),
            'GetNamedPipeServerProcessId': ([W.HANDLE, C.POINTER(W.ULONG)], W.BOOL),
            'GetNamedPipeClientProcessId': ([W.HANDLE, C.POINTER(W.ULONG)], W.BOOL),
            'DisconnectNamedPipe': ([W.HANDLE], W.BOOL),
            'CreateJobObjectW': ([C.c_void_p, W.LPCWSTR], W.HANDLE),
            'SetInformationJobObject': ([W.HANDLE, W.INT, C.c_void_p, W.DWORD], W.BOOL),
            'AssignProcessToJobObject': ([W.HANDLE, W.HANDLE], W.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.k, name)
            function.argtypes, function.restype = arguments, result
        self.n.NtQuerySystemInformation.argtypes = [W.ULONG, C.c_void_p, W.ULONG, C.POINTER(W.ULONG)]
        self.n.NtQuerySystemInformation.restype = W.LONG
        self.n.NtQueryObject.argtypes = [W.HANDLE, W.ULONG, C.c_void_p, W.ULONG, C.POINTER(W.ULONG)]
        self.n.NtQueryObject.restype = W.LONG
        _require(C.sizeof(C.c_void_p) == 8, 'windows_x64_required')

    def _check(self, value):
        if not value:
            raise self.C.WinError(self.C.get_last_error())
        return value

    def open_process(self, pid, *, duplicate=False):
        # Query/synchronize and optionally duplicate; never VM_READ/VM_WRITE.
        return self._check(self.k.OpenProcess(0x1000 | 0x100000 | (0x0040 if duplicate else 0), False, pid))

    def close(self, handle):
        self._check(self.k.CloseHandle(handle))

    def process_identity(self, handle):
        C, W = self.C, self.W
        a, b, c, d = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
        self._check(self.k.GetProcessTimes(handle, C.byref(a), C.byref(b), C.byref(c), C.byref(d)))
        size = W.DWORD(32768)
        image = C.create_unicode_buffer(size.value)
        self._check(self.k.QueryFullProcessImageNameW(handle, 0, image, C.byref(size)))
        state = self.k.WaitForSingleObject(handle, 0)
        if state == 0xffffffff:
            raise C.WinError(C.get_last_error())
        pid = self.k.GetProcessId(handle)
        self._check(pid)
        return dict(pid=pid, created_filetime=(a.dwHighDateTime << 32) | a.dwLowDateTime,
                    image=image.value, alive=state == 258)

    def enumerate_handles(self, pid):
        C, W = self.C, self.W
        required = W.ULONG()
        size = 1024 * 1024
        while size <= 64 * 1024 * 1024:
            buffer = C.create_string_buffer(size)
            status = self.n.NtQuerySystemInformation(64, buffer, size, C.byref(required))
            if status >= 0:
                count = C.c_size_t.from_buffer(buffer).value
                offset = 2 * C.sizeof(C.c_size_t)
                _require(offset + count * C.sizeof(self.HandleEntry) <= size, 'invalid_handle_inventory')
                result = []
                for i in range(count):
                    entry = self.HandleEntry.from_buffer(buffer, offset + i * C.sizeof(self.HandleEntry))
                    if entry.ProcessId == pid:
                        result.append(dict(handle=int(entry.HandleValue), object=int(entry.Object or 0),
                                           access=int(entry.GrantedAccess)))
                return result
            _require(status & 0xffffffff == 0xc0000004, 'handle_inventory_failed')
            size = max(size * 2, required.value + 65536)
        raise SafetyError('handle_inventory_too_large')

    def duplicate_handle(self, process, number):
        duplicate = self.W.HANDLE()
        self._check(self.k.DuplicateHandle(process, self.W.HANDLE(number), self.k.GetCurrentProcess(),
                                          self.C.byref(duplicate), 0, False, 2))
        return duplicate.value  # DUPLICATE_SAME_ACCESS only; never CLOSE_SOURCE.

    def same_object(self, first, second):
        # Win10 public API compares pinned local objects; no kernel-address access.
        return bool(self.base.CompareObjectHandles(first, second))

    def _object_name(self, handle):
        C, W = self.C, self.W
        required = W.ULONG()
        for size in (1024, 4096, 16384):
            buffer = C.create_string_buffer(size)
            status = self.n.NtQueryObject(handle, 1, buffer, size, C.byref(required))
            if status >= 0:
                value = self.UnicodeString.from_buffer(buffer)
                _require(value.Length <= 1024 and value.Length % 2 == 0, 'invalid_object_name')
                return C.wstring_at(value.Buffer, value.Length // 2) if value.Buffer else None
        return None

    def pipe_name(self, handle):
        if self.k.GetFileType(handle) != 3:
            return None
        parent = self.process_identity(self.k.GetCurrentProcess())
        payload = dict(parent_pid=os.getpid(), parent_birth=parent['created_filetime'], handle=handle)
        try:
            child = subprocess.run([sys.executable, str(Path(__file__).resolve()), '__query'],
                                   input=json.dumps(payload), capture_output=True, text=True, timeout=.75,
                                   creationflags=0x08000000)
        except subprocess.TimeoutExpired:
            return None
        if child.returncode != 0 or len(child.stdout) > 4096:
            return None
        try:
            value = _json(child.stdout)
        except (ValueError, TypeError):
            return None
        name = value.get('name') if type(value) is dict else None
        return name if type(name) is str and len(name) <= 512 else None

    def pipe_identity(self, handle):
        C, W = self.C, self.W
        flags, server, client = W.DWORD(), W.ULONG(), W.ULONG()
        self._check(self.k.GetNamedPipeInfo(handle, C.byref(flags), None, None, None))
        self._check(self.k.GetNamedPipeServerProcessId(handle, C.byref(server)))
        self._check(self.k.GetNamedPipeClientProcessId(handle, C.byref(client)))
        return dict(server_end=bool(flags.value & 1), server_pid=server.value, client_pid=client.value)

    def disconnect(self, handle):
        if self.action_started is not None:
            self.action_started()  # Fixed flushed marker immediately before native API entry.
        self._check(self.k.DisconnectNamedPipe(handle))

    def job_for_child(self, process):
        """The worker waits on stdin until this kill-on-close job is installed."""
        C, W = self.C, self.W

        class BasicLimits(C.Structure):
            _fields_ = [('PerProcessUserTimeLimit', C.c_longlong), ('PerJobUserTimeLimit', C.c_longlong),
                        ('LimitFlags', W.DWORD), ('MinimumWorkingSetSize', C.c_size_t),
                        ('MaximumWorkingSetSize', C.c_size_t), ('ActiveProcessLimit', W.DWORD),
                        ('Affinity', C.c_size_t), ('PriorityClass', W.DWORD), ('SchedulingClass', W.DWORD)]

        class IO(C.Structure):
            _fields_ = [(name, C.c_ulonglong) for name in ('ReadOperationCount', 'WriteOperationCount',
                        'OtherOperationCount', 'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]

        class Limits(C.Structure):
            _fields_ = [('BasicLimitInformation', BasicLimits), ('IoInfo', IO),
                        ('ProcessMemoryLimit', C.c_size_t), ('JobMemoryLimit', C.c_size_t),
                        ('PeakProcessMemoryUsed', C.c_size_t), ('PeakJobMemoryUsed', C.c_size_t)]

        limits = Limits()
        limits.BasicLimitInformation.LimitFlags = 0x2000
        job = self._check(self.k.CreateJobObjectW(None, None))
        try:
            self._check(self.k.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)))
            self._check(self.k.AssignProcessToJobObject(job, int(process._handle)))
            return job
        except Exception:
            self.close(job)
            raise


def _json(text):
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON field')
            result[key] = value
        return result

    def nonfinite(_value):
        raise ValueError('nonfinite JSON')

    return json.loads(text, object_pairs_hook=unique, parse_constant=nonfinite)


def _query_child():
    """Only duplicate a handle in this query's direct parent, never a raw target."""
    api = WindowsAPI()
    value = _json(sys.stdin.read(2048))
    _require(type(value) is dict and set(value) == {'parent_pid', 'parent_birth', 'handle'}
             and value['parent_pid'] == os.getppid() and _uint(value['parent_birth'])
             and _uint(value['handle']), 'invalid_query_parent')
    parent = duplicate = None
    try:
        parent = api.open_process(value['parent_pid'], duplicate=True)
        identity = api.process_identity(parent)
        _require(identity['alive'] is True and identity['created_filetime'] == value['parent_birth'],
                 'query_parent_changed')
        duplicate = api.duplicate_handle(parent, value['handle'])
        name = api._object_name(duplicate) if api.k.GetFileType(duplicate) == 3 else None
        print(json.dumps(dict(name=name)), flush=True)
        return 0
    finally:
        if duplicate is not None:
            api.close(duplicate)
        if parent is not None:
            api.close(parent)


def _read_json(path, limit=8 * 1024 * 1024):
    _require(path.is_file() and path.stat().st_size <= limit, 'package_file_unavailable')
    return _json(path.read_text(encoding='utf-8-sig'))


def _sha256(path):
    _require(path.is_file() and path.stat().st_size <= 64 * 1024 * 1024, 'component_unavailable')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(256 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


_DIAGNOSTIC_SCAN_CHUNK = 2 * 1024 * 1024
_DIAGNOSTIC_SCAN_BUDGET = 64 * 1024 * 1024
_DIAGNOSTIC_ROW_LIMIT = 64 * 1024


def _latest_diagnostic(captures):
    _require(captures.is_dir(), 'diagnostics_unavailable')
    files = sorted(captures.glob('wpf-*.jsonl'), key=lambda x: (x.stat().st_mtime_ns, x.name), reverse=True)[:8]
    budget = _DIAGNOSTIC_SCAN_BUDGET
    candidates = []

    def consider(rows):
        for row in rows:
            if len(row) > _DIAGNOSTIC_ROW_LIMIT or b'native_source_diagnostics' not in row:
                continue
            try:
                value = _json(row.decode('utf-8'))
            except (ValueError, UnicodeError):
                continue
            if (type(value) is not dict or value.get('kind') not in
                    ('native_source_diagnostics', 'native_source_diagnostics_checkpoint')):
                continue
            data = value.get('data')
            _require(type(data) is dict and type(data.get('utc')) is str, 'diagnostics_invalid')
            try:
                utc = datetime.fromisoformat(data['utc'].replace('Z', '+00:00'))
            except (ValueError, TypeError) as exc:
                raise SafetyError('diagnostics_invalid') from exc
            _require(utc.tzinfo is not None, 'diagnostics_invalid')
            candidates.append((utc, data))

    # Checkpoints cost at most8 *16KiB in addition to the shared tail budget.
    # A busy debug tail can exceed2MiB between the10-second VM diagnostics.
    for path in files:
        with path.open('rb') as stream:
            consider(stream.read(16384).splitlines()[:2])

    for path in files:
        size = path.stat().st_size
        end = size
        with path.open('rb') as stream:
            while end > 0 and budget > 0:
                # Overlap both edges by the finite diagnostic row limit. This
                # recovers records split across chunks without retaining or
                # decoding an arbitrarily large unrelated debug record.
                read_end = min(size, end + _DIAGNOSTIC_ROW_LIMIT)
                start = max(0, end - _DIAGNOSTIC_SCAN_CHUNK - _DIAGNOSTIC_ROW_LIMIT,
                            read_end - budget)
                stream.seek(start)
                amount = read_end - start
                data = stream.read(amount)
                budget -= amount
                rows = data.splitlines()
                if start > 0 and rows:
                    rows = rows[1:]
                if read_end < size and rows and not data.endswith(b'\n'):
                    rows = rows[:-1]
                before = len(candidates)
                consider(rows)
                if len(candidates) > before:
                    break
                end = max(0, end - _DIAGNOSTIC_SCAN_CHUNK)
    _require(bool(candidates), 'diagnostics_unavailable')
    return max(candidates, key=lambda x: x[0])[1]


def discover_target(package_root: Path, *, now=None) -> Target:
    """Discover only nonce endpoints belonging to a verified delivered DLL."""
    package = Path(package_root).resolve()
    release = _read_json(package / 'metadata' / 'release.json')
    _require(type(release) is dict and type(release.get('native_pc_native_hooks')) is dict,
             'release_component_unavailable')
    component = release['native_pc_native_hooks'].get('sha256')
    _require(type(component) is str and re.fullmatch(r'[0-9a-fA-F]{64}', component), 'release_component_invalid')
    collector = package / 'collector'
    connection = _read_json(collector / 'runtime' / 'connection.json', 1024 * 1024)
    _require(type(connection) is dict and type(connection.get('native_game_root')) is str
             and bool(connection['native_game_root']), 'native_game_root_unavailable')
    game_image = (Path(connection['native_game_root']) / 'Arknights.exe').resolve()
    client_image = (package / 'python' / 'python.exe').resolve()
    _require(game_image.is_file() and client_image.is_file(), 'package_image_unavailable')
    diagnostic = _latest_diagnostic(collector / 'runtime' / 'captures')
    _require(type(diagnostic.get('version')) is int and diagnostic['version'] == 1
             and _uint(diagnostic.get('pid'), 2**32 - 1)
             and _uint(diagnostic.get('process_created_filetime'))
             and _uint(diagnostic.get('queue_epoch'), 2**53 - 1)
             and type(diagnostic.get('utc')) is str, 'diagnostics_invalid')
    try:
        timestamp = datetime.fromisoformat(diagnostic['utc'].replace('Z', '+00:00'))
        _require(timestamp.tzinfo is not None, 'diagnostics_invalid')
        age = ((datetime.now(timezone.utc) if now is None else now) - timestamp).total_seconds()
    except (ValueError, TypeError, OverflowError) as exc:
        raise SafetyError('diagnostics_invalid') from exc
    _require(-2 <= age <= 60, 'diagnostics_stale')
    failure = diagnostic.get('last_runtime_failure')
    _require(failure is None or type(failure) is dict, 'diagnostics_invalid')
    if failure is not None and failure.get('terminal_failure_code') is not None:
        _require(type(failure['terminal_failure_code']) is int and failure['terminal_failure_code'] == 0,
                 'source_terminal_failure')
    pid = diagnostic['pid']
    endpoints = set()
    local = os.environ.get('LOCALAPPDATA')
    staging_root = (Path(local) / 'ArkDPS' / 'native-hook-sessions' if local
                    else Path.home() / 'AppData' / 'Local' / 'ArkDPS' / 'native-hook-sessions')
    for directory in (collector / 'runtime' / 'native-hook-sessions',
                      collector / 'runtime' / 'native-pc' / 'native-hook-sessions',
                      staging_root):
        if not directory.is_dir():
            continue
        for session in directory.iterdir():
            if not session.is_dir() or not re.fullmatch(r'[0-9a-fA-F]{32}', session.name):
                continue
            resolved = session.resolve()
            _require(resolved.is_relative_to(directory.resolve()), 'invalid_session_path')
            binary = session / 'ArkDPS.NativeEvents.dll'
            if not binary.is_file():
                continue
            _require(binary.resolve().is_relative_to(resolved), 'invalid_session_path')
            if _sha256(binary).casefold() == component.casefold():
                endpoints.add('\\Device\\NamedPipe\\ArkDPS.NativeEvents.' + str(pid) + '-' + session.name)
                _require(len(endpoints) <= 128, 'too_many_sessions')
    _require(bool(endpoints), 'verified_session_unavailable')
    result = Target(pid=pid, created_filetime=diagnostic['process_created_filetime'],
                    game_image=game_image, client_image=client_image,
                    endpoints=tuple(sorted(endpoints)), queue_epoch=diagnostic['queue_epoch'])
    _validate_target(result)
    return result


def _failure(error, *, execute):
    unknown = isinstance(error, DisconnectError)
    result = dict(version=1, status='action_unknown' if unknown else 'rejected',
                  action_state='unknown' if unknown else 'not_started', reason=error.reason,
                  execute=execute, recovery_verified=False)
    if _uint(error.win32_error, 2**32 - 1, 0):
        result['win32_error'] = error.win32_error
    return result


def _worker_child():
    api = WindowsAPI()
    payload = _json(sys.stdin.read(8192))  # A start gate: parent assigns job before writing.
    _require(type(payload) is dict and set(payload) == {'package_root', 'execute', 'parent_pid', 'parent_birth'}
             and type(payload['package_root']) is str and type(payload['execute']) is bool
             and payload['parent_pid'] == os.getppid() and _uint(payload['parent_birth']), 'invalid_worker_parent')
    parent = api.open_process(payload['parent_pid'])
    try:
        _identity(api, parent, pid=payload['parent_pid'], image=Path(sys.executable).resolve(),
                  created=payload['parent_birth'])
    finally:
        api.close(parent)
    execute = payload['execute']
    try:
        target = discover_target(Path(payload['package_root']))

        def rebind():
            _require(discover_target(Path(payload['package_root'])) == target, 'package_binding_changed')

        def action_started():
            print('{"phase":"disconnect_started"}', flush=True)

        api.before_disconnect = rebind
        api.action_started = action_started
        result = disconnect_target(target, api=api, execute=execute)
        result['execute'] = execute
    except SafetyError as error:
        result = _failure(error, execute=execute)
    except Exception as error:
        result = _failure(SafetyError('package_discovery_failed', win32_error=_error_code(error)), execute=execute)
    print(json.dumps(dict(phase='result', result=result), separators=(',', ':')), flush=True)
    return 0


def _run_bounded(package_root, execute):
    api = WindowsAPI()
    parent = api.process_identity(api.k.GetCurrentProcess())
    child = job = None
    output = ''
    timed_out = False
    try:
        child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '__worker'],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, creationflags=0x08000000)
        job = api.job_for_child(child)
        payload = dict(package_root=str(Path(package_root).resolve()), execute=execute,
                       parent_pid=os.getpid(), parent_birth=parent['created_filetime'])
        try:
            output, _stderr = child.communicate(json.dumps(payload), timeout=20)
        except subprocess.TimeoutExpired:
            timed_out = True
            api.close(job)  # Kill only this tool's own worker and query descendants.
            job = None
            output, _stderr = child.communicate(timeout=5)
    except SafetyError:
        raise
    except Exception as exc:
        raise SafetyError('worker_start_failed', win32_error=_error_code(exc)) from exc
    finally:
        if job is not None:
            api.close(job)
        if child is not None and child.poll() is None:
            child.kill()  # Only the Popen object created above, never a target PID.
            child.communicate(timeout=5)
    _require(len(output) <= 32768, 'invalid_worker_result')
    started = False
    result = None
    for row in output.splitlines():
        try:
            value = _json(row)
        except ValueError:
            continue
        if type(value) is dict and value.get('phase') == 'disconnect_started':
            started = True
        if type(value) is dict and value.get('phase') == 'result' and type(value.get('result')) is dict:
            result = value['result']
    if result is not None:
        return result
    return dict(version=1, status='action_unknown' if started else 'timeout_before_action' if timed_out else 'rejected',
                action_state='unknown' if started else 'not_started',
                reason='worker_timeout' if timed_out else 'worker_no_result', execute=execute,
                recovery_verified=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description='只核验或断开当前便携包的一条 ArkPie 管道；不重启游戏或 ArkDPS。')
    parser.add_argument('--package-root', required=True, type=Path, help='包含 metadata、collector、python 的 ArkDPS 目录')
    parser.add_argument('--disconnect', action='store_true', help='明确执行一次断管；默认只检查')
    parser.add_argument('--output', type=Path, help='将有限 JSON 回执另存到此文件')
    args = parser.parse_args(argv)
    receipt = stream = None
    preflight_error = None
    default_name = 'pipe-disconnect-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + secrets.token_hex(4) + '.json'
    requested = args.output if args.output is not None else Path(__file__).resolve().parent / default_name
    try:
        receipt = requested.resolve()
        receipt.parent.mkdir(parents=True, exist_ok=True)
        stream = receipt.open('x', encoding='utf-8')
    except FileExistsError:
        preflight_error = SafetyError('receipt_already_exists')
    except OSError as error:
        preflight_error = SafetyError('receipt_create_failed', win32_error=_error_code(error))
    if preflight_error is not None:
        # Refuse before any process access; preserve the refusal separately when possible.
        receipt = Path(__file__).resolve().parent / default_name
        try:
            stream = receipt.open('x', encoding='utf-8')
        except OSError:
            stream = None
            receipt = None
    if stream is not None:
        try:
            stream.write('{"version":1,"status":"in_progress","action_state":"not_confirmed","recovery_verified":false}\n')
            stream.flush()
        except OSError as error:
            preflight_error = SafetyError('receipt_write_failed', win32_error=_error_code(error))
            stream.close()
            stream = None
    try:
        if preflight_error is not None:
            raise preflight_error
        result = _run_bounded(args.package_root, args.disconnect)
    except SafetyError as error:
        result = _failure(error, execute=args.disconnect)
    except Exception as error:
        result = _failure(SafetyError('tool_failed', win32_error=_error_code(error)), execute=args.disconnect)
    messages = {'eligible': '身份核验通过；本次只检查，没有断管。',
                'disconnected': '已断开一条核验通过的管道；工具成功不代表事件已经恢复，请继续核对新事件与 ACK。',
                'rejected': '未执行断管：身份、环境或状态核验未通过。',
                'timeout_before_action': '检查超时，动作尚未开始。',
                'action_unknown': '动作阶段未取得确定回执；不能假定没有断过，请保留现场核对日志。'}
    print(messages.get(result.get('status'), '未取得有效回执，请保留现场。'), file=sys.stderr)
    written = False
    if stream is not None:
        try:
            stream.seek(0)
            stream.truncate()
            stream.write(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
            stream.flush()
            written = True
        except OSError:
            print('回执文件写入失败；下方终端 JSON 仍保留动作结果。', file=sys.stderr)
        finally:
            stream.close()
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    if receipt is not None:
        print(('回执：' if written else '回执未完整写入：') + str(receipt))
    return 0 if result.get('status') in ('eligible', 'disconnected') else 2


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['__query']:
            raise SystemExit(_query_child())
        if sys.argv[1:] == ['__worker']:
            raise SystemExit(_worker_child())
        raise SystemExit(main())
    except SafetyError:
        raise SystemExit(2)  # Internal IPC never exposes paths, endpoints, or arbitrary exception text.
