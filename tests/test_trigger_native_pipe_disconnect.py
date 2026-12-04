"""Safety boundaries of the standalone injector; every OS action is faked."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


TOOL_PATH = Path(__file__).resolve().parents[1] / "tools" / "trigger_native_pipe_disconnect.py"
SPEC = importlib.util.spec_from_file_location("_arkdps_disconnect_tool_under_test", TOOL_PATH)
tool = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = tool
SPEC.loader.exec_module(tool)

GAME_PID = 12001
CLIENT_PID = 12002
BIRTH = 134407632423856450
FAKE_INSTALL = Path(__file__).resolve().parents[1] / "runtime" / "fake-disconnect-install"
GAME_IMAGE = str(FAKE_INSTALL / "game" / "Endfield.exe")
CLIENT_IMAGE = str(FAKE_INSTALL / "collector" / "ArkDPS.Collector.exe")
ENDPOINT = rf"\Device\NamedPipe\ArkDPS.NativeEvents.{GAME_PID}-" + "a" * 32
REMOTE = 0x44
OBJECT = 0xABC001


def valid_target(**changes):
    values = dict(pid=GAME_PID, created_filetime=BIRTH, game_image=Path(GAME_IMAGE),
                  client_image=Path(CLIENT_IMAGE), endpoints=(ENDPOINT,), queue_epoch=1)
    values.update(changes)
    return tool.Target(**values)


@dataclass(frozen=True)
class LocalHandle:
    kind: str
    serial: int
    value: int


class FakeAPI:
    """Opaque local ownership distinguishes close(dup) from close(remote value)."""

    before_disconnect = None
    action_started = None

    def __init__(self):
        self.identities = {
            GAME_PID: dict(pid=GAME_PID, created_filetime=BIRTH, image=GAME_IMAGE, alive=True),
            CLIENT_PID: dict(pid=CLIENT_PID, created_filetime=BIRTH + 1, image=CLIENT_IMAGE, alive=True),
        }
        self.inventory = [dict(handle=REMOTE, object=OBJECT, access=0x12019F)]
        self.objects = {REMOTE: OBJECT}
        self.local_objects = {}
        self.duplicate_counts = Counter()
        self.duplicate_object_changes = {}
        self.same_object_changes = {}
        self.names = {REMOTE: ENDPOINT}
        self.pipes = {REMOTE: dict(server_end=True, server_pid=GAME_PID, client_pid=CLIENT_PID)}
        self.counts = Counter()
        self.identity_counts = Counter()
        self.failures = {}
        self.identity_changes = {}
        self.name_changes = {}
        self.pipe_changes = {}
        self.opened = []
        self.closed = []
        self.remote_close_attempts = []
        self.disconnected = []
        self.forbidden_calls = []

    def _call(self, method):
        self.counts[method] += 1
        error = self.failures.get((method, self.counts[method]))
        if error is not None:
            raise error

    def _local(self, kind, value):
        handle = LocalHandle(kind, len(self.opened) + 1, value)
        self.opened.append(handle)
        return handle

    def open_process(self, pid, *, duplicate=False):
        self._call("open_process")
        if pid not in self.identities:
            raise OSError(87, "unbound fake process")
        return self._local("process", pid)

    def process_identity(self, handle):
        self._call("process_identity")
        self.identity_counts[handle.value] += 1
        value = dict(self.identities[handle.value])
        value.update(self.identity_changes.get((handle.value, self.identity_counts[handle.value]), {}))
        return value

    def enumerate_handles(self, pid):
        self._call("enumerate_handles")
        if pid != GAME_PID:
            raise AssertionError("enumerated an unbound process")
        return [dict(item) for item in self.inventory]

    def duplicate_handle(self, process, remote):
        self._call("duplicate_handle")
        if process.kind != "process" or process.value != GAME_PID:
            raise AssertionError("unbound duplicate source")
        handle = self._local("dup", remote)
        self.duplicate_counts[remote] += 1
        self.local_objects[handle] = self.duplicate_object_changes.get(
            (remote, self.duplicate_counts[remote]), self.objects[remote])
        return handle

    def same_object(self, first, second):
        self._call("same_object")
        return self.same_object_changes.get(self.counts["same_object"],
            self.local_objects[first] == self.local_objects[second])

    def pipe_name(self, handle):
        self._call("pipe_name")
        return self.name_changes.get(self.counts["pipe_name"], self.names.get(handle.value))

    def pipe_identity(self, handle):
        self._call("pipe_identity")
        value = dict(self.pipes[handle.value])
        value.update(self.pipe_changes.get(self.counts["pipe_identity"], {}))
        return value

    def disconnect(self, handle):
        self._call("disconnect")
        if handle not in self.opened or handle.kind != "dup":
            raise AssertionError("disconnect did not use an owned local duplicate")
        self.disconnected.append(handle)

    def close(self, handle):
        if not isinstance(handle, LocalHandle) or handle not in self.opened:
            self.remote_close_attempts.append(handle)
            raise AssertionError("attempted close of a remote or unowned handle")
        if handle in self.closed:
            raise AssertionError("closed a local handle twice")
        self.closed.append(handle)

    def __getattr__(self, name):
        def forbidden(*_args, **_kwargs):
            self.forbidden_calls.append(name)
            raise AssertionError("unexpected OS capability: " + name)
        return forbidden

    def add_match(self, remote, object_id):
        self.inventory.append(dict(handle=remote, object=object_id, access=0x12019F))
        self.objects[remote] = object_id
        self.names[remote] = ENDPOINT
        self.pipes[remote] = dict(self.pipes[REMOTE])


def check_cleanup(api):
    assert Counter(api.closed) == Counter(api.opened)
    assert not api.remote_close_attempts
    assert not api.forbidden_calls


def refuse(api, target=None):
    with pytest.raises(tool.SafetyError):
        tool.disconnect_target(target or valid_target(), api=api, execute=True)
    assert api.counts["disconnect"] == 0
    assert not api.disconnected
    check_cleanup(api)


@pytest.mark.parametrize("execute", [False, True])
def test_exact_bound_target_is_inspected_and_only_execute_disconnects(execute):
    api = FakeAPI()
    tool.disconnect_target(valid_target(), api=api, execute=execute)
    assert api.counts["disconnect"] == int(execute)
    assert len(api.disconnected) == int(execute)
    check_cleanup(api)


def test_alias_handles_to_one_kernel_object_do_not_disconnect_twice():
    api = FakeAPI()
    api.add_match(0x48, OBJECT)
    tool.disconnect_target(valid_target(), api=api, execute=True)
    assert api.counts["disconnect"] == 1
    check_cleanup(api)


def test_windows_inventory_can_hide_all_kernel_object_addresses_as_zero():
    api = FakeAPI()
    api.inventory[0]["object"] = 0
    tool.disconnect_target(valid_target(), api=api, execute=True)
    assert api.counts["disconnect"] == 1
    assert api.counts["same_object"] >= 1
    check_cleanup(api)


def test_aliases_are_compared_by_owned_handles_when_inventory_object_addresses_are_hidden():
    api = FakeAPI()
    api.add_match(0x48, OBJECT)
    for entry in api.inventory:
        entry["object"] = 0
    tool.disconnect_target(valid_target(), api=api, execute=True)
    assert api.counts["disconnect"] == 1
    check_cleanup(api)


@pytest.mark.parametrize("changes", [
    {"pid": True}, {"pid": 0}, {"created_filetime": True}, {"created_filetime": 0},
    {"queue_epoch": True}, {"queue_epoch": 0}, {"endpoints": ()},
    {"endpoints": (r"\Device\NamedPipe\OtherProduct.pipe",)},
    {"endpoints": (rf"\Device\NamedPipe\ArkDPS.NativeEvents.{GAME_PID + 1}-" + "a" * 32,)},
    {"endpoints": (rf"\\.\pipe\ArkDPS.NativeEvents.{GAME_PID}-" + "a" * 32,)},
    {"game_image": "Endfield.exe"}, {"client_image": "ArkDPS.Collector.exe"},
])
def test_invalid_target_binding_is_refused_without_os_action(changes):
    api = FakeAPI()
    with pytest.raises(tool.SafetyError):
        tool.disconnect_target(valid_target(**changes), api=api, execute=True)
    assert api.counts["disconnect"] == 0
    check_cleanup(api)


@pytest.mark.parametrize("field,value", [
    ("pid", GAME_PID + 1), ("created_filetime", BIRTH + 1),
    ("image", r"C:\AnotherGame\Endfield.exe"), ("alive", False),
])
def test_source_process_identity_mismatch_cannot_disconnect(field, value):
    api = FakeAPI()
    api.identities[GAME_PID][field] = value
    refuse(api)


@pytest.mark.parametrize("field,value", [
    ("server_end", False), ("server_pid", GAME_PID + 1), ("client_pid", 0),
])
def test_exact_endpoint_still_requires_server_end_and_both_peer_identities(field, value):
    api = FakeAPI()
    api.pipes[REMOTE][field] = value
    refuse(api)


@pytest.mark.parametrize("field,value", [
    ("pid", CLIENT_PID + 1), ("image", r"C:\OtherInstall\ArkDPS.Collector.exe"), ("alive", False),
])
def test_client_basename_or_pid_alone_does_not_authorize_disconnect(field, value):
    api = FakeAPI()
    api.identities[CLIENT_PID][field] = value
    refuse(api)


@pytest.mark.parametrize("name", [ENDPOINT + "-extra", ENDPOINT.replace("a" * 32, "b" * 32), None])
def test_endpoint_matching_is_exact_not_a_prefix_or_general_arkdps_name(name):
    api = FakeAPI()
    api.names[REMOTE] = name
    refuse(api)


@pytest.mark.parametrize("hidden_object_addresses", [False, True])
def test_two_distinct_matching_pipe_objects_are_ambiguous(hidden_object_addresses):
    api = FakeAPI()
    api.add_match(0x48, OBJECT + 1)
    if hidden_object_addresses:
        for entry in api.inventory:
            entry["object"] = 0
    refuse(api)


def test_remote_handle_reuse_after_inventory_cannot_authorize_a_different_object():
    api = FakeAPI()
    api.duplicate_object_changes[(REMOTE, 2)] = OBJECT + 1
    refuse(api)


def test_raw_handle_reuse_is_rejected_even_when_inventory_object_addresses_are_hidden():
    api = FakeAPI()
    api.inventory[0]["object"] = 0
    api.duplicate_object_changes[(REMOTE, 2)] = OBJECT + 1
    refuse(api)


@pytest.mark.parametrize("pid,changes", [
    (GAME_PID, {"created_filetime": BIRTH + 1}), (GAME_PID, {"alive": False}),
    (CLIENT_PID, {"created_filetime": BIRTH + 2}), (CLIENT_PID, {"alive": False}),
    (CLIENT_PID, {"image": r"C:\OtherInstall\ArkDPS.Collector.exe"}),
])
def test_identity_is_rechecked_after_discovery_before_any_disconnect(pid, changes):
    api = FakeAPI()
    api.identity_changes[(pid, 2)] = changes
    refuse(api)


def test_connection_replacement_between_initial_and_final_peer_query_is_refused():
    api = FakeAPI()
    api.identities[CLIENT_PID + 1] = dict(api.identities[CLIENT_PID], pid=CLIENT_PID + 1)
    api.pipe_changes[2] = {"client_pid": CLIENT_PID + 1}
    refuse(api)


def test_final_endpoint_recheck_cannot_be_replaced_by_an_earlier_name_match():
    api = FakeAPI()
    api.name_changes[2] = ENDPOINT + "-changed"
    refuse(api)


@pytest.mark.parametrize("method,nth", [
    ("open_process", 1), ("process_identity", 1), ("enumerate_handles", 1),
    ("duplicate_handle", 1), ("same_object", 1), ("pipe_name", 1),
    ("pipe_identity", 1), ("pipe_name", 2), ("pipe_identity", 2),
])
def test_access_denial_or_missing_identity_proof_never_escalates_to_disconnect(method, nth):
    api = FakeAPI()
    api.failures[(method, nth)] = OSError(5, "controlled metadata refusal")
    refuse(api)


def test_already_disconnected_pipe_is_not_treated_as_a_live_injection_target():
    api = FakeAPI()
    api.failures[("pipe_identity", 1)] = OSError(233, "controlled pipe not connected")
    refuse(api)


def test_unrelated_unnameable_pipe_is_skipped_without_broadening_the_match():
    api = FakeAPI()
    api.inventory.insert(0, dict(handle=0x48, object=OBJECT + 1, access=0x12019F))
    api.objects[0x48] = OBJECT + 1
    api.names[0x48] = None
    tool.disconnect_target(valid_target(), api=api, execute=True)
    assert api.counts["disconnect"] == 1
    assert api.disconnected[0].value == REMOTE
    check_cleanup(api)


@pytest.mark.parametrize("changed", ["source_birth", "client_birth", "endpoint", "client_pid"])
def test_last_binding_check_runs_after_the_pre_action_package_hook(changed):
    api = FakeAPI()
    def change_binding():
        if changed == "source_birth":
            api.identities[GAME_PID]["created_filetime"] += 1
        elif changed == "client_birth":
            api.identities[CLIENT_PID]["created_filetime"] += 1
        elif changed == "endpoint":
            api.names[REMOTE] += "-changed"
        else:
            api.pipes[REMOTE]["client_pid"] += 1
    api.before_disconnect = change_binding
    refuse(api)


def test_pre_action_package_rebinding_failure_is_still_unattempted():
    api = FakeAPI()
    def failed_binding():
        raise OSError(5, "controlled package binding failure")
    api.before_disconnect = failed_binding
    refuse(api)


def test_dry_run_never_enters_the_pre_action_hook():
    api = FakeAPI()
    def unexpected_action_hook():
        raise AssertionError("dry run reached an action hook")
    api.before_disconnect = unexpected_action_hook
    tool.disconnect_target(valid_target(), api=api, execute=False)
    assert not api.disconnected
    check_cleanup(api)


def test_disconnect_api_failure_is_attempted_unknown_and_is_not_retried():
    api = FakeAPI()
    api.failures[("disconnect", 1)] = OSError(233, "controlled disconnect outcome unknown")
    with pytest.raises(tool.DisconnectError) as error:
        tool.disconnect_target(valid_target(), api=api, execute=True)
    assert error.value.reason == "disconnect_result_unknown"
    assert api.counts["disconnect"] == 1
    check_cleanup(api)


def test_windows_action_marker_failure_does_not_enter_disconnect_named_pipe():
    class Kernel:
        calls = 0
        def DisconnectNamedPipe(self, _handle):
            self.calls += 1
            raise AssertionError("the C API must not be entered after marker failure")
    api = object.__new__(tool.WindowsAPI)  # No WinDLL loading or process access.
    api.k = Kernel()
    def failed_marker():
        raise OSError(109, "controlled output-marker failure")
    api.action_started = failed_marker
    with pytest.raises(OSError):
        api.disconnect(123)
    assert api.k.calls == 0


def test_python_optimization_cannot_remove_binding_or_final_identity_guards():
    code = r'''
import importlib.util, pathlib, sys
path=pathlib.Path(sys.argv[1])
spec=importlib.util.spec_from_file_location('_disconnect_negative_helpers_optimized',path)
m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
cases=[]
cases.append((m.FakeAPI(),dict(pid=True)))
a=m.FakeAPI();a.identities[m.GAME_PID]['created_filetime']+=1;cases.append((a,{}))
a=m.FakeAPI();a.identities[m.CLIENT_PID]['image']=r'C:\OtherInstall\ArkDPS.Collector.exe';cases.append((a,{}))
a=m.FakeAPI();a.add_match(0x48,m.OBJECT+1);cases.append((a,{}))
a=m.FakeAPI();a.identity_changes[(m.CLIENT_PID,2)]={'alive':False};cases.append((a,{}))
a=m.FakeAPI();a.inventory[0]['object']=0;a.duplicate_object_changes[(m.REMOTE,2)]=m.OBJECT+1;cases.append((a,{}))
for api,changes in cases:
 try:m.tool.disconnect_target(m.valid_target(**changes),api=api,execute=True)
 except m.tool.SafetyError:pass
 else:raise RuntimeError('unsafe target accepted with -O')
 if api.counts['disconnect'] or api.disconnected or api.forbidden_calls:raise RuntimeError('OS action attempted with -O')
 if m.Counter(api.closed)!=m.Counter(api.opened):raise RuntimeError('local resource leaked with -O')
print('PASS_OPTIMIZED_REFUSAL_6')
'''
    result = subprocess.run([sys.executable, "-O", "-B", "-c", code, str(Path(__file__).resolve())],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "PASS_OPTIMIZED_REFUSAL_6"


def _diagnostic(utc):
    return dict(version=1, pid=GAME_PID, process_created_filetime=BIRTH, queue_epoch=1, utc=utc)


def test_rotation_checkpoint_remains_available_when_debug_tail_exceeds_byte_budget(tmp_path):
    diagnostic = _diagnostic("2026-12-03T10:01:00+00:00")
    rows = [dict(kind="log_header", data={}),
            dict(kind="native_source_diagnostics_checkpoint", data=diagnostic),
            dict(kind="lifecycle_observation", data={"synthetic_blob": "x" * (3 * 1024 * 1024)})]
    (tmp_path / "wpf-owned-part-000002.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    assert tool._latest_diagnostic(tmp_path) == diagnostic


def test_diagnostic_utc_not_file_mtime_decides_the_latest_observation(tmp_path):
    newer = _diagnostic("2026-12-03T10:01:00+00:00")
    older = _diagnostic("2026-12-03T10:00:00+00:00")
    first = tmp_path / "wpf-owned-part-000001.jsonl"
    second = tmp_path / "wpf-owned-part-000002.jsonl"
    for path, value in ((first, newer), (second, older)):
        path.write_text(json.dumps(dict(kind="native_source_diagnostics", data=value)) + "\n", encoding="utf-8")
    os.utime(first, (100, 100))
    os.utime(second, (200, 200))
    assert tool._latest_diagnostic(tmp_path) == newer


def _discovery_package(tmp_path):
    package = tmp_path / "package"
    game = tmp_path / "game"
    paths = [package / "metadata", package / "python", game,
             package / "collector/runtime/captures",
             package / "collector/runtime/native-hook-sessions" / ("a" * 32)]
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)
    (game / "Arknights.exe").write_bytes(b"owned fake game, never executed")
    (package / "python/python.exe").write_bytes(b"owned fake client, never executed")
    dll = b"owned fake component, never loaded"
    (paths[-1] / "ArkDPS.NativeEvents.dll").write_bytes(dll)
    (package / "metadata/release.json").write_text(json.dumps(dict(
        native_pc_native_hooks=dict(sha256=hashlib.sha256(dll).hexdigest()))), "utf-8")
    (package / "collector/runtime/connection.json").write_text(
        json.dumps(dict(native_game_root=str(game))), "utf-8")
    return package, package / "collector/runtime/captures"


def test_fresh_diagnostic_buried_by_busy_debug_tail_is_found_without_relaxing_age(tmp_path):
    package, captures = _discovery_package(tmp_path)
    old = _diagnostic("2026-12-03T23:11:00+00:00")
    fresh = _diagnostic("2026-12-03T23:16:18.235902+00:00")
    rows = [dict(kind="log_header", data={}),
            dict(kind="native_source_diagnostics_checkpoint", data=old),
            dict(kind="native_source_diagnostics", data=fresh),
            dict(kind="lifecycle_observation", data={"synthetic_blob": "x" * (6 * 1024 * 1024)})]
    (captures / "wpf-owned-part-000001.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", "utf-8")
    assert tool._latest_diagnostic(captures) == fresh
    now = datetime(2026, 12, 3, 23, 16, 24, tzinfo=timezone.utc)
    assert tool.discover_target(package, now=now).created_filetime == BIRTH
    with pytest.raises(tool.SafetyError) as error:
        tool.discover_target(package, now=datetime(2026, 12, 3, 23, 17, 19, tzinfo=timezone.utc))
    assert error.value.reason == "diagnostics_stale"


def test_diagnostic_row_crossing_reverse_chunk_boundary_is_not_lost(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "_DIAGNOSTIC_SCAN_CHUNK", 32768)
    monkeypatch.setattr(tool, "_DIAGNOSTIC_ROW_LIMIT", 1024)
    diagnostic = _diagnostic("2026-12-03T23:16:18+00:00")
    row = json.dumps(dict(kind="native_source_diagnostics", data=diagnostic)).encode()
    # Put the diagnostic's middle on the second logical chunk boundary,
    # outside the checkpoint prefix and the first tail chunk's overlap.
    tail = b"x" * (2 * tool._DIAGNOSTIC_SCAN_CHUNK - len(row) // 2) + b"\n"
    (tmp_path / "wpf-owned.jsonl").write_bytes(b"x\n" * 9000 + row + b"\n" + tail)
    assert tool._latest_diagnostic(tmp_path) == diagnostic


def test_reverse_scan_has_shared_io_budget_and_does_not_decode_large_debug_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "_DIAGNOSTIC_SCAN_CHUNK", 4096)
    monkeypatch.setattr(tool, "_DIAGNOSTIC_SCAN_BUDGET", 12288)
    monkeypatch.setattr(tool, "_DIAGNOSTIC_ROW_LIMIT", 1024)
    checkpoint = _diagnostic("2026-12-03T23:11:00+00:00")
    hidden = _diagnostic("2026-12-03T23:16:18+00:00")
    prefix = json.dumps(dict(kind="native_source_diagnostics_checkpoint", data=checkpoint)).encode() + b"\n"
    (tmp_path / "wpf-owned.jsonl").write_bytes(
        prefix + b"x\n" * 9000
        + json.dumps(dict(kind="native_source_diagnostics", data=hidden)).encode() + b"\n"
        + b'native_source_diagnostics' + b"x" * 50000 + b"\n")
    original_open, original_json = Path.open, tool._json
    read_amounts, decoded_sizes = [], []

    class CountedFile:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            self.stream.__enter__()
            return self
        def __exit__(self, *args):
            return self.stream.__exit__(*args)
        def seek(self, *args):
            return self.stream.seek(*args)
        def read(self, amount=-1):
            assert amount >= 0, "unbounded reads are not permitted"
            read_amounts.append(amount)
            return self.stream.read(amount)

    def counted_json(text):
        decoded_sizes.append(len(text))
        return original_json(text)

    monkeypatch.setattr(Path, "open", lambda self, *args, **kwargs: CountedFile(original_open(self, *args, **kwargs)))
    monkeypatch.setattr(tool, "_json", counted_json)
    assert tool._latest_diagnostic(tmp_path) == checkpoint
    assert sum(read_amounts) == 16384 + tool._DIAGNOSTIC_SCAN_BUDGET
    assert decoded_sizes and max(decoded_sizes) <= tool._DIAGNOSTIC_ROW_LIMIT
