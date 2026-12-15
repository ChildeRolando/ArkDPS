"""Offline refusal boundaries for local SK-5 SDK shutdown attribution."""
import copy
import hashlib
import json
from unittest.mock import patch
from uuid import uuid4

import pytest

from acceptance.local_runtime import sdk_exit_policy as policy


def test_replay_seed_binding_preserves_rc58_seals_and_binds_current_log():
    from acceptance.prepare_ark41 import NEXT_BATTLE_PROFILE

    original = {"coexistence/framework/scenario.json": "a" * 64, "plan.json": "b" * 64}
    sealed = hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest()
    log = "coexistence/framework/logs/ArkFramework.log"
    current = original | {log: "c" * 64}
    assert policy.evidence_fingerprint(current, "rc58") == sealed
    assert current[log] == "c" * 64
    assert policy.evidence_fingerprint(current | {"plan.json": "d" * 64}, "rc58") != sealed
    assert policy.evidence_fingerprint(current, NEXT_BATTLE_PROFILE) != policy.evidence_fingerprint(
        current | {log: "d" * 64}, NEXT_BATTLE_PROFILE)


def process(name, pid, ppid, start, end, code=policy.ZERO):
    return dict(image="C:/game/" + name, in_copy=True, image_source="native_handle",
                pid=pid, parent_pid=ppid, birth_filetime=start, exit_filetime=end, exit_code_hex=code)


def example():
    host = dict(
        root=process(policy.GAME, 1, 9, 5, 100), forced_root_termination=False,
        window_close=dict(requested=True, status="exited"), root_only_stop="exit_confirmed",
        first_error=[], product_backup=dict(complete=True),
        processes=[process(policy.SDK, 2, 1, 10, 110, policy.ACCESS_VIOLATION),
                   process(policy.WEB, 3, 2, 15, 95)],
        process_start_coverage=dict(source="job_completion_port_and_accounting", complete=True,
            root_pid=1, root_birth_filetime=5, armed_filetime=2, active_processes=0,
            total_processes=3, observed_starts=3),
        unresolved_descendants={}, unregistered_descendants={},
        process_shutdown=dict(reclamation_confirmed=True, status="abnormal_exit",
            lossless_exit_verified=False, abnormal_processes=[dict(pid=2, exit_code_hex=policy.ACCESS_VIOLATION)]))
    for proc in (host["root"], *host["processes"]):
        for field in ("birth", "exit"):
            proc[field + "_utc"] = f"1601-01-01T00:00:00.{proc[field + '_filetime']:07d}Z"
    return host


def test_classifies_late_without_rewriting_failure():
    data = example()
    original = copy.deepcopy(data)
    assert policy.classify_tree(data, "C:/game") == "late_sdk_only"
    facts = policy.shutdown_facts(data)
    assert facts['main']['exit_filetime'] == 100 and facts['main']['exit_code_hex'] == policy.ZERO
    assert facts['sdk'] == dict(exe=policy.SDK, pid=2, parent_pid=1, exit_filetime=110,
                                birth_filetime=10, exit_code_hex=policy.ACCESS_VIOLATION)
    assert facts['sdk_delay_ticks'] == 10 and facts['shutdown_status'] == 'abnormal_exit'
    assert original == data
    data["processes"][0]["exit_code_hex"] = policy.ZERO
    with pytest.raises(policy.Refusal):
        policy.classify_tree(data, "C:/game")
    data["process_shutdown"].update(status="clean_exit", lossless_exit_verified=True, abnormal_processes=[])
    assert policy.classify_tree(data, "C:/game") == "clean"


@pytest.mark.parametrize("pid", [2**32, 2**64])
def test_late_sdk_rejects_pid_outside_windows_dword(pid):
    data = example()
    data["processes"][0]["pid"] = pid
    data["processes"][1]["parent_pid"] = pid
    data["process_shutdown"]["abnormal_processes"][0]["pid"] = pid
    with pytest.raises(policy.Refusal, match="unverified_process"):
        policy.classify_tree(data, "C:/game")


def test_late_sdk_rejects_exit_outside_windows_filetime():
    data = example()
    data["processes"][0]["exit_filetime"] = 2**64
    with pytest.raises(policy.Refusal, match="unverified_process"):
        policy.classify_tree(data, "C:/game")


@pytest.mark.parametrize("birth,end", [(2**64, 2**64 + 1), (10, 2**64)])
def test_process_window_rejects_ordered_but_overflowing_filetimes(birth, end):
    proc = process(policy.SDK, 2, 1, birth, end)
    with pytest.raises(policy.Refusal, match="unverified_process"):
        policy.valid_window(proc, policy.PureWindowsPath("C:/game"), policy.SDK)


@pytest.mark.parametrize("field", ["pid", "birth_filetime", "exit_filetime"])
@pytest.mark.parametrize("value", [0, -1, True, None, "20", 20.0])
def test_process_window_keeps_strict_native_integer_types(field, value):
    proc = process(policy.SDK, 2, 1, 10, 110)
    proc[field] = value
    with pytest.raises(policy.Refusal, match="unverified_process"):
        policy.valid_window(proc, policy.PureWindowsPath("C:/game"), policy.SDK)


def test_process_window_accepts_native_type_upper_bounds():
    proc = process(policy.SDK, 2**32 - 1, 1, 2**64 - 2, 2**64 - 1)
    policy.valid_window(proc, policy.PureWindowsPath("C:/game"), policy.SDK)


@pytest.mark.parametrize("ticks", [99, 100, 109, 110, 111])
def test_sdk_exit_utc_must_match_exact_native_tick(ticks):
    host = example()
    host["processes"][0]["exit_utc"] = f"1601-01-01T00:00:00.{ticks:07d}Z"
    if ticks == 110:
        assert policy.classify_tree(host, "C:/game") == "late_sdk_only"
    else:
        with pytest.raises(policy.Refusal, match="inconsistent_process_utc"):
            policy.classify_tree(host, "C:/game")


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("field", ["birth_utc", "exit_utc"])
@pytest.mark.parametrize("value", [None, "2026-02-30T00:00:00Z", "1601-01-01T00:00:00.0000001Z"])
def test_host_time_pairs_are_required_for_each_process(index, field, value):
    host = example()
    proc = (host["root"], *host["processes"])[index]
    if value is None:
        del proc[field]
    else:
        proc[field] = value
    with pytest.raises(policy.Refusal, match="inconsistent_process_utc"):
        policy.classify_tree(host, "C:/game")


@pytest.mark.parametrize("change", [
    lambda t: t["processes"][0].update(exit_filetime=100, exit_utc="1601-01-01T00:00:00.0000100Z"),
    lambda t: t["processes"][0].update(exit_filetime=99, exit_utc="1601-01-01T00:00:00.0000099Z"),
    lambda t: t["processes"][0].update(exit_code_hex="0x00000002"),
    lambda t: t["processes"][0].update(image="D:/game/" + policy.SDK),
    lambda t: t["processes"][0].update(parent_pid=7),
    lambda t: t["processes"][0].update(parent_pid=True),
    lambda t: t["processes"][1].update(exit_code_hex=policy.ACCESS_VIOLATION),
    lambda t: t["processes"][1].update(exit_filetime=111, exit_utc="1601-01-01T00:00:00.0000111Z"),
    lambda t: t["root"].update(exit_code_hex=policy.ACCESS_VIOLATION),
    lambda t: t.update(forced_root_termination=True),
    lambda t: t.update(first_error=["timeout"]),
    lambda t: t.update(unregistered_descendants={"7": True}),
    lambda t: t["process_start_coverage"].update(active_processes=1),
    lambda t: t["process_start_coverage"].update(observed_starts=2),
    lambda t: t["process_shutdown"].update(reclamation_confirmed=False),
    lambda t: t["process_shutdown"].update(lossless_exit_verified=True),
    lambda t: t["process_shutdown"].update(abnormal_processes=[]),
    lambda t: t.update(cleanup_error="timeout"),
])
def test_never_demote_other_failures(change):
    data = example()
    change(data)
    with pytest.raises(policy.Refusal):
        policy.classify_tree(data, "C:/game")


@pytest.mark.parametrize('change', [
    {'cleanup_confirmed': False}, {'hold_stop_requested': False},
    {'owned_process_exit_codes': {'database': 2, 'service': 0}},
    {'owned_listeners_after_exit': {'database': [], 'service': [1]}},
    {'error': 'shutdown failed'},
])
def test_late_exit_cannot_waive_service_cleanup(tmp_path, change):
    assert policy.classify_tree(example(), 'C:/game') == 'late_sdk_only'
    key = str(uuid4())
    folder = tmp_path / ('session-' + uuid4().hex)
    log = folder / 'service/private/first-hop-access.log'
    log.parent.mkdir(parents=True)
    log.touch()
    plan = {'coexistence': {'service_access_log': str(log)}}
    (folder / 'frozen-test.json').write_text(json.dumps(
        dict(run=key, dir=str(tmp_path), sha='digest', service=folder.name)))
    path = folder / 'service/service-receipt.json'
    receipt = dict(service_healthy=True, local_account_verified=True,
                   test_account_profile=dict(database_verified=True, sync_verified=True),
                   protocol_fixture={'pass': True}, advertised_windows_client='2.8.01',
                   advertised_windows_resources='26-12-04-09-50-50-85827892',
                   served_resource_manifest_sha256=policy.MANIFEST,
                   cleanup_confirmed=True, hold_stop_requested=True,
                   owned_process_exit_codes=dict(database=0, service=0),
                   owned_listeners_after_exit=dict(database=[], service=[]))
    path.write_text(json.dumps(receipt))
    assert policy.check_service(tmp_path, tmp_path, key, 'digest', plan) == (path, receipt)
    path.write_text(json.dumps(receipt | change))
    with pytest.raises(policy.Refusal, match='service_cleanup'):
        policy.check_service(tmp_path, tmp_path, key, 'digest', plan)


def attempt(runs, index):
    key = str(uuid4())
    d = policy.attempt_path(runs, key)
    d.mkdir()
    (d / "attempt.json").write_text(json.dumps(dict(
        run_id=key, reserved_utc=f"2026-12-12T20:00:00.000000{index}Z")))
    return key


def test_failed_attempt_must_not_be_skipped(tmp_path):
    key = attempt(tmp_path, 1)
    failed = attempt(tmp_path, 2)
    attempt(tmp_path, 3)
    assert policy.next_attempt(tmp_path, key) == failed
    record = tmp_path / "stamp.json"
    record.write_text("{}")
    with pytest.raises(policy.Refusal, match="restart_not_ready"):
        policy.adjudicate(tmp_path, tmp_path, key, record)
    attempt(tmp_path, 2)
    with pytest.raises(policy.Refusal, match="ambiguous_next"):
        policy.next_attempt(tmp_path, key)


def test_removed_reservation_is_not_a_non_attempt(tmp_path):
    key = attempt(tmp_path, 1)
    d = policy.attempt_path(tmp_path, str(uuid4())) / "private"
    d.mkdir(parents=True)
    (d / "root-created.json").write_text("{}")
    with pytest.raises(policy.Refusal, match="missing_reservation"):
        policy.next_attempt(tmp_path, key)


def pair():
    mark = "2026-12-12T20:00:00.0000002Z"
    stamp = dict(verified_utc=mark, run_id="a", fingerprint="original")
    t = policy.utc_ticks(mark)
    first = dict(run_id="a", fingerprint="original", birth=t-20, closed=t-1, service="first",
                 profile="minimal", client="one", exit="late_sdk_only", restart_only=False,
                 rounds=[dict(damage=153, observed_hits=1), dict(damage=306, observed_hits=2)])
    second = dict(run_id="b", reserved=t+1, birth=t+2, service="second", profile="minimal",
                  client="one", exit="late_sdk_only", restart_only=True)
    return first, second, stamp, "b"


def test_pair_is_not_a_terminal_or_a_pass_for_second_attempt():
    result = policy.evaluate_pair(*pair())
    assert result["state"] == "sdk_shutdown_warning" and result["warning_allowed"]
    assert result["restart_verified"] and result["data_intact"]
    assert not result["lossless_exit_verified"] and not result["normal_terminal_pass"]
    assert not result["next_run_accepted"] and result["run_id"] == "a"
    assert result["sdk_code"] == policy.ACCESS_VIOLATION


@pytest.mark.parametrize("index,change", [
    (0, dict(fingerprint="changed")), (0, dict(restart_only=True)), (1, dict(service="first")),
    (1, dict(profile="other")), (1, dict(client="unknown")), (1, dict(run_id="c")),
    (1, dict(reserved=1)), (1, dict(exit="timeout")), (2, dict(run_id="b")),
    (2, dict(verified_utc="2026-12-12T20:00:00.0000004Z")),
])
def test_pair_rejects_mismatches(index, change):
    args = pair()
    args[index].update(change)
    with pytest.raises(policy.Refusal):
        policy.evaluate_pair(*args)


def test_no_retroactive_seal_no_double_write_and_no_provisional_pass(tmp_path):
    key = attempt(tmp_path, 1)
    record = tmp_path / "seal"
    first = dict(run_id=key, closed=1, exit="late_sdk_only", fingerprint="test")
    with patch.object(policy, "inspect", return_value=first):
        pending = policy.seal(tmp_path, tmp_path, key, record)
        assert not pending["warning_allowed"]
        with pytest.raises(FileExistsError):
            policy.seal(tmp_path, tmp_path, key, record)
        with pytest.raises(policy.Refusal, match="awaiting_immediate_restart"):
            policy.adjudicate(tmp_path, tmp_path, key, record)
        attempt(tmp_path, 2)
        with pytest.raises(policy.Refusal, match="successor_already_reserved"):
            policy.seal(tmp_path, tmp_path, key, tmp_path / "retroactive")


def test_cli_fails_closed_on_untrusted_input(tmp_path, capsys):
    assert policy.main(["adjudicate", "--runs", str(tmp_path), "--services", str(tmp_path),
                        "--record", str(tmp_path / "private"), "--run-id", "bad"]) == 1
    line = capsys.readouterr().out
    assert "private" not in line
    assert not json.loads(line)["warning_allowed"]


def execution():
    from acceptance.local_runtime import sk5_data_audit as data
    root = dict(pid=10, birth_filetime=data.EPOCH+1, exit_filetime=data.EPOCH+1000)
    ready = dict(pid=10, status="observer_ready", event_status="ready", event_error=None,
                 process_instance=[10, data.EPOCH+1], head=data.HEAD, stage="SK-5", platform="native_pc",
                 native_pc_event_backend="native", event_observation=True, require_events=True, started_at=.000001)
    loader = dict(pid=10, creation_time=data.EPOCH+1, error=0)
    hits = [dict(native_session=f"n{i}", battle_id=f"b{i}", hit_status=dict(damage=dict(battle=i)),
                 started_ns=2000*i) for i in (1, 2)]
    leaves = [dict(issued_ns=2000*i+500, status=dict(mtime_ns=2000*i+600)) for i in (1, 2)]
    stages = [dict(loaded="ArkFramework.dll",
                   sha256="6d27f54192aeea534cb08856f73d19d33f9250ec1914eb24f683f05a5a71e7d1")]
    for h, l in zip(hits, leaves):
        stages.extend([dict(command="replay start scenario.json", issued_ns=h["started_ns"]),
                       dict(command="leave", issued_ns=l["issued_ns"])])
    return dict(variant="minimal", framework_loader=loader, arkpie_ready=ready,
                rounds=hits, sandbox_leaves=leaves, stages=stages), root


@pytest.mark.parametrize("mutate", [
    lambda co: co["rounds"][1].update(native_session="n1"),
    lambda co: co["rounds"][1].update(battle_id="b1"),
    lambda co: co["rounds"][1]["hit_status"]["damage"].update(battle=1),
    lambda co: co["stages"][2].update(issued_ns=1),
    lambda co: co["framework_loader"].update(creation_time=9999),
    lambda co: co["arkpie_ready"].update(pid=11),
    lambda co: co["arkpie_ready"].update(event_status="failed"),
    lambda co: co.update(variant="statistics"),
])
def test_real_launch_needs_current_identity_and_distinct_ordered_rounds(mutate):
    co, root = execution()
    policy.verify_execution(co, root)
    mutate(co)
    with pytest.raises(policy.Refusal):
        policy.verify_execution(co, root)
