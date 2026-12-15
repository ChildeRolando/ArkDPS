"""Local SK-5 QA exit policy. Read-only, never changes a host receipt or launches a client.

ARK-41 evaluates each complete capture independently. The seal/adjudicate commands
retain the separate historical rc58 restart audit, never required for SK-5 acceptance.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import sys
from uuid import UUID

ZERO = "0x00000000"
ACCESS_VIOLATION = "0xC0000005"
SDK = "PlatformProcess.exe"
GAME = "Arknights.exe"
WEB = "QtWebEngineProcess.exe"
BUSINESS = ("normal_owned_game_workflow", "measurement_complete", "local_network_consumed",
            "synthetic_sdk_consumed", "u8_completed", "game_login_consumed", "game_sync_consumed",
            "player_ready", "home_requested", "business_order")
CLIENT_SET = "7d69fa453efaa850b1a7c4d9fbce735e672ecac60b1743cf361ffe620427b932"
OWNER_DIAGNOSTIC = "host_process_check: host_process_ownership_check_failed"
TICKS = 10_000_000
EPOCH = 11644473600
HOST_PIN = "9633b1b611b56fa6621387fe2d9984cee401a62fe032d8994ba901d87fd7b90c"
CONTROLLER_ENTRY = "collector/acceptance/local_runtime/coexistence.py"
# Controller approval is scoped to a candidate, not its shared version label.
# Other candidates require an independently frozen identity before admission.
CONTROLLER_PINS = {
    ("b0b2e7a4e6e31944a82a6e5226d8537334e03b84",
     "8daa50b657ead1178dd76e693c505ba580f05e09b4d81928df76cf38499f8f42"): {
        None: "7039197a109c5d3bc418331f59a66d152bdbef415f4a0acfe38643bb19d2e3b9",
        10: "ec49c69f4f206ed180e7795351b5814072bf07c2a0fdbc086c03821f53be6350",
    },
    # Offline comparison only. See next_battle_candidate.retained_controller_identity.
    ("17594bacd12d8f6dc7acd282050dc0f484f42e43",
     "85c44300437276c0d8280b880a8b4673236fdd7c42472003c0d3b4918ab2261d"): {
        None: "bbd03606fc4b785ac1cc67fd4333ffb851a034902306f808ab64f5a95101863d",
        10: "0bd6935ff3eb218890fc4bd4f580b8fced17eeacad308fa408cf8fd37e8f8e65",
    },
}
# Retained 17594ba records from the separate 120 s host. No launch authority.
TIMED_HOST = "72176ce02d17a9bb74d00aac255a2fcb1f89b6e7522c88ccbe69bdc44fcd27d7"
TIMED_PROFILE = ("17594bacd12d8f6dc7acd282050dc0f484f42e43",
                 "85c44300437276c0d8280b880a8b4673236fdd7c42472003c0d3b4918ab2261d")
TIMED_COMPONENTS = {
    None: {
        "coexistence.py": "ccd74f666e662f7ab425b15a70bebc1333593492cef2ef5834955f80e8e08cf6",
        "sdk_route_client.py": "34f40937c618021627fa02f4500f6170ebccb5a4a64d9f364c06486dafa36346",
        "sdk_route_observer.py": "e1f9832d2ced0535dd3dcb4aa055a2eb16f3193fe9b96809666b0963da6dc4fa",
    },
    10: {
        "coexistence.py": "e8df7e4c21aefdcbcb011188742fe7bbc1fe4e0a747875e8de8c0bac5a9faffd",
        "sdk_route_client.py": "22fe624f9effa132627d752ae88c7fcd33cf9c23314e7ec574ed6305366b7c6a",
        "sdk_route_observer.py": "b468f2230a6f58b121075a3eb248bcd1fc13f0f5a1c1642bf45b56e7a0340b7c",
    },
}
TIMED_CLOCK = "917bc7c1719d57820718405bf0a1affda7e9907373f9b0098f336c3d584f47ab"
MANIFEST = "7a5a871211f06f0e5372b895d0a8780c383ff518f4b495676466c174a2a00a23"
PLUGIN_HASHES = {
    "BetterBattle.dll": "20cdeeb331d02405c3e059a14a8f8c42283332a4aa8bd86d20130ffbeb9c094e",
    "web_bridge.dll": "37c21cfdf58fc6360bbe1baa244c5934813074d502525f74d0fdffb1729518d1",
}


class Refusal(ValueError):
    """Only diagnostic codes, never raw request data or paths."""


def require(value, code):
    if not value:
        raise Refusal(code)


def sha(path):
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate_key")
    return result


def read(path, *, exact_clocks=False):
    from .sk5_data_audit import preserve_clock_fields
    raw = path.read_text(encoding="utf-8-sig")
    decoded = json.loads(raw, object_pairs_hook=_unique)
    return preserve_clock_fields(raw, decoded) if exact_clocks else decoded


def integer(value):
    return type(value) is int and value > 0


def process_identity(record):
    """Read a Windows DWORD PID and 64-bit FILETIME from host or controller JSON."""
    if (not isinstance(record, dict) or not integer(record.get("pid"))
            or record["pid"] > 0xFFFFFFFF):
        return None
    births = []
    for field in ("birth_filetime", "created"):
        if field not in record:
            continue
        birth = record[field]
        if isinstance(birth, str) and re.fullmatch(r"[0-9]+", birth):
            birth = birth.lstrip("0") or "0"
            if len(birth) > 20:
                return None
            birth = int(birth)
        if not integer(birth) or birth > 0xFFFFFFFFFFFFFFFF:
            return None
        births.append(birth)
    return (record["pid"], births[0]) if len(set(births)) == 1 else None


def birth_matches(record, root):
    identity = process_identity(record)
    return identity is not None and identity == process_identity(root)


def valid_window(proc, folder, name):
    require(proc["in_copy"] is True and proc["image_source"] == "native_handle"
            and PureWindowsPath(proc["image"]) == folder / name and process_identity(proc) is not None
            and integer(proc["birth_filetime"]) and integer(proc["exit_filetime"])
            and proc["birth_filetime"] < proc["exit_filetime"] <= 0xFFFFFFFFFFFFFFFF,
            "unverified_process")


def classify_tree(host, game_folder):
    """Reconstruct the actual job tree independently of the old aggregate rejection."""
    root, children = host["root"], host["processes"]
    folder = PureWindowsPath(game_folder)
    valid_window(root, folder, GAME)
    require(root["exit_code_hex"] == ZERO and host["forced_root_termination"] is False
            and host["window_close"]["requested"] is True and host["window_close"]["status"] == "exited"
            and host["root_only_stop"] == "exit_confirmed", "unclean_game")
    require(not host["first_error"] and not any(host.get(name) for name in (
        "readback_error", "cleanup_error", "process_start_error", "sdk_route_cleanup_error",
        "coexistence_cleanup_error")) and host["product_backup"]["complete"] is True, "host_error")
    cov, shut = host["process_start_coverage"], host["process_shutdown"]
    require(isinstance(children, list) and cov["source"] == "job_completion_port_and_accounting"
            and cov["complete"] is True and cov["root_pid"] == root["pid"]
            and str(cov["root_birth_filetime"]) == str(root["birth_filetime"])
            and 0 < int(cov["armed_filetime"]) < root["birth_filetime"]
            and type(cov["active_processes"]) is int and cov["active_processes"] == 0
            and cov["total_processes"] == cov["observed_starts"] == len(children) + 1
            and host["unresolved_descendants"] == {} and host["unregistered_descendants"] == {}
            and shut["reclamation_confirmed"] is True, "incomplete_reclamation")
    sdk = [p for p in children if PureWindowsPath(p["image"]).name == SDK]
    require(len(sdk) == 1, "unexpected_sdk_count")
    child = sdk[0]
    valid_window(child, folder, SDK)
    require(integer(child["parent_pid"]) and child["parent_pid"] == root["pid"]
            and root["birth_filetime"] < child["birth_filetime"]
            < root["exit_filetime"], "wrong_sdk_parent")
    ids = {root["pid"], child["pid"]}
    require(len(ids) == 2, "duplicate_process")
    for other in children:
        if other is child:
            continue
        valid_window(other, folder, WEB)
        require(other["pid"] not in ids and other["parent_pid"] == child["pid"] and
                child["birth_filetime"] < other["birth_filetime"] < other["exit_filetime"]
                <= child["exit_filetime"] and other["exit_code_hex"] == ZERO, "other_child_failure")
        ids.add(other["pid"])
    # The pinned host records both forms via FromFileTimeUtc(...).ToString('o').
    # Check them before trusting the order, preserving all seven fractional digits.
    for proc in (root, *children):
        for field in ("birth", "exit"):
            stamp = proc.get(field + "_utc")
            require(isinstance(stamp, str), "inconsistent_process_utc")
            try:
                ticks = utc_ticks(stamp)
            except (ValueError, OverflowError):
                raise Refusal("inconsistent_process_utc") from None
            require(ticks == proc[field + "_filetime"], "inconsistent_process_utc")
    bad = shut["abnormal_processes"]
    if child["exit_code_hex"] == ZERO:
        require(shut["status"] == "clean_exit" and shut["lossless_exit_verified"] is True and bad == [],
                "contradictory_shutdown")
        return "clean"
    require(child["exit_code_hex"] == ACCESS_VIOLATION and child["exit_filetime"] > root["exit_filetime"],
            "different_or_early_sdk_failure")
    require(shut["status"] == "abnormal_exit" and shut["lossless_exit_verified"] is False
            and bad == [{"pid": child["pid"], "exit_code_hex": ACCESS_VIOLATION}], "unexpected_abnormality")
    return "late_sdk_only"


def shutdown_facts(host):
    """Retain both native timestamps at FILETIME precision, including the failed exit."""
    root = host["root"]
    child = next(p for p in host["processes"] if PureWindowsPath(p["image"]).name == SDK)
    fields = ("pid", "birth_filetime", "exit_filetime", "exit_code_hex")
    return dict(main={k: root[k] for k in fields},
                sdk=dict({k: child[k] for k in fields}, parent_pid=child["parent_pid"], exe=SDK),
                sdk_delay_ticks=child["exit_filetime"] - root["exit_filetime"],
                shutdown_status=host["process_shutdown"]["status"],
                forced_root_termination=host["forced_root_termination"])


def utc_ticks(value):
    # PowerShell timestamps are precise to 100 ns. Keep their final digit on Python 3.10.
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,7}))?(?:Z|\+00:00)", value)
    require(match, "invalid_utc")
    seconds = int(datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc).timestamp())
    return (seconds + EPOCH) * TICKS + int((match[2] or "").ljust(7, "0"))


def attempt_path(runs, key):
    require(str(UUID(key)) == key, "invalid_id")
    directory = runs / ("host-direct-normal-" + key)
    require(directory.resolve().parent == runs.resolve(), "outside_runs")
    return directory


def read_attempt(directory):
    row = read(directory / "attempt.json")
    require(directory.name == "host-direct-normal-" + row["run_id"], "attempt_identity")
    return utc_ticks(row["reserved_utc"]), row["run_id"]


def next_attempt(runs, key):
    """All reserved client launches count, including those without an exit receipt."""
    start = read_attempt(attempt_path(runs, key))[0]
    candidates = []
    for directory in runs.glob("host-direct-normal-*"):
        if not directory.is_dir():
            continue
        if not (directory / "attempt.json").is_file():
            require(not (directory / "private/root-created.json").exists() and
                    not (directory / "private/host-bootstrap.json").exists(), "missing_reservation")
            continue
        timestamp, other = read_attempt(directory)
        if other != key and timestamp >= start:
            candidates.append((timestamp, other))
    candidates.sort()
    require(not candidates or (candidates[0][0] > start and
            (len(candidates) == 1 or candidates[1][0] > candidates[0][0])), "ambiguous_next_attempt")
    return candidates[0][1] if candidates else None


def check_business(directory, key, root, sdk):
    ready = read(directory / "private/coexistence-business-ready.json")
    require(ready["run_id"] == key and birth_matches(ready["root"], root), "business_identity")
    require(all(ready["business"][k] is True and sdk["local_ready"][k] is True for k in BUSINESS),
            "incomplete_start")
    require(sdk["first_error"] is None and not sdk.get("script_error") and
            sdk["observer_start_timing"]["deadline_fired"] is False and
            sdk["coverage"]["measurement_complete"] is True and sdk["observation"]["ready"] is True
            and sdk["observation"]["failed"] is None and sdk["observation"]["run_id"] == key
            and sdk["observation"]["pid"] == root["pid"], "controller_not_ready")


def check_service(directory, services, key, plan_hash, plan):
    log = Path(plan["coexistence"]["service_access_log"])
    require(log.is_absolute() and log.name == "first-hop-access.log" and log.parent.name == "private"
            and log.is_file() and log.resolve().parents[3] == services.resolve(), "unexpected_service")
    service = log.parent.parent
    ref = read(service.parent / "frozen-test.json")
    require(ref["run"] == key and Path(ref["dir"]).resolve() == directory.resolve()
            and ref["sha"] == plan_hash and ref["service"] == service.parent.name
            and re.fullmatch("session-[a-f0-9]{32}", ref["service"]), "service_binding")
    path = service / "service-receipt.json"
    receipt = read(path)
    require(receipt["service_healthy"] is True and receipt["local_account_verified"] is True
            and receipt["test_account_profile"]["database_verified"] is True
            and receipt["test_account_profile"]["sync_verified"] is True
            and receipt["protocol_fixture"]["pass"] is True
            and receipt["advertised_windows_client"] == "2.8.01"
            and receipt["advertised_windows_resources"] == "26-12-04-09-50-50-85827892"
            and receipt["served_resource_manifest_sha256"] == MANIFEST, "service_unhealthy")
    exits = receipt["owned_process_exit_codes"]
    require(receipt["cleanup_confirmed"] is True and receipt["hold_stop_requested"] is True
            and receipt["owned_listeners_after_exit"] == {"database": [], "service": []}
            and set(exits) == {"service", "database"} and all(type(x) is int for x in exits.values())
            and exits["database"] == 0 and exits["service"] in (0, 1) and not receipt.get("error"),
            "service_cleanup")
    return path, receipt


ORDERED_COORDINATOR = "f4787cf2e1f32fb4f02f3f2550491c8043291bfc87a4b225450de1f4538453e1"


UTC_CLOCK = "a1f16679f7087f156f6697aa065044c570ed09a4885b1a28b3c7292dc2d9ba6e"
TIMELINE_CONTROLLER = "88f006f627dc28f67c1947309eb024006fe63e450347e731469a5e7bd9eade7b"


def check_first_capture(d, co):
    proof = co["first_timeline_capture"]
    hit, leave = co["rounds"][0], co["sandbox_leaves"][0]
    status = hit["hit_status"]
    path = d / "coexistence/capture/first-timeline.json"
    raw = read(path)
    for field in ("revision", "checks", "source_ns", "status_ns", "saved_ns", "frame"):
        require(integer(proof[field]), "invalid_timeline_clock")
    require(proof["battle_id"] == hit["battle_id"] == leave["battle_id"]
            and proof["native_session"] == hit["native_session"]
            and proof["battle"] == status["damage"]["battle"]
            and proof["checks"] > 0 and proof["revision"] == raw["revision"]
            and proof["sha256"] == sha(path)
            and hit["started_ns"] < proof["source_ns"] <= proof["saved_ns"] <= leave["issued_ns"]
            and status["mtime_ns"] <= proof["status_ns"] <= proof["saved_ns"]
            and status["frame"] <= proof["frame"] <= leave["status"]["frame"]
            and raw["active"] is True and raw["recording"] is True
            and type(proof["hits"]) is int and proof["hits"] in (1, 2)
            and len(raw["damage_hits"]) == proof["hits"]
            and [v["frame"] for v in raw["damage_hits"]] == [769, 804][:proof["hits"]]
            and all(v["value"] == 153 for v in raw["damage_hits"])
            and proof["hits"] == sum(frame <= proof["frame"] for frame in (769, 804))
            and int(status["damage"]["events"]) <= proof["hits"] <= int(leave["status"]["damage"]["events"]),
            "first_timeline_capture_mismatch")


def check_local_components(d, key, root, files, digests):
    """Verify component order and return the exact lobby confirmation clock."""
    names = ("private/coexistence-preloaded.json", "coexistence/capture/framework-loader.json")
    for label in (*names, "private/local-components-ready.json", "private/startup-progress.jsonl"):
        path = d / label
        require(path.is_file() and path.resolve(strict=True) == d.resolve(strict=True) / label,
                "local_component_path")
        files[label], digests[label] = path, sha(path)
    proof = read(files["private/local-components-ready.json"])
    origin = read(files["private/root-created.json"])
    require(proof["run_id"] == key and birth_matches(proof, root)
            and proof["receipts"] == {n: digests[n] for n in names}, "local_component_binding")
    event = read(files[names[0]])
    require(event["run_id"] == key and event["root"] == origin and birth_matches(event["root"], root)
            and event["root"]["in_copy"] is True, "local_component_identity")
    co = read(files["coexistence-result.json"], exact_clocks=True)
    frame = read(files[names[1]])
    require(frame["pid"] == root["pid"] and frame["creation_time"] == root["birth_filetime"]
            and frame["watch"] is False and frame["stage"] == "framework_ready" and frame["success"] is True
            and frame["phase"] == 4 and frame == co["framework_loader"],
            "local_framework_identity")
    order = [files[n].stat().st_mtime_ns for n in names]
    require(order == sorted(order) and
            (root["birth_filetime"] - EPOCH * TICKS) * 100 <= order[0] <= order[-1] <
            (root["exit_filetime"] - EPOCH * TICKS) * 100, "out_of_order_receipts")
    first, last = proof["started_ns"], proof["ready_ns"]
    confirmed = co["game_startup"].get("confirmed_at")
    require(integer(first) and integer(last)
            and (root["birth_filetime"] - EPOCH * TICKS) * 100 <= first <= last
            and last - first <= 12_000_000_000
            and last < (root["exit_filetime"] - EPOCH * TICKS) * 100
            and order[-1] <= last
            and type(confirmed) in (int, Decimal) and Decimal(confirmed).is_finite()
            and confirmed > 0 and Decimal(last) / 1_000_000_000 <= confirmed,
            "local_component_times")
    timeline = files["private/startup-progress.jsonl"].read_bytes().splitlines()
    require(timeline and json.loads(timeline[0]) == {"phase": "prepare", "state": "entered", "ns": 0}
            and json.loads(timeline[-1]).get("state") == "completed" and
            json.loads(timeline[-1]).get("phase") == "startup", "local_component_progress")
    return confirmed


def timed_files(directory, plan, candidate, idle):
    """Verify both the plan inventory and the on-disk files as one configuration."""
    cfg, sdk = plan["coexistence"], plan["sdk_route"]
    require((candidate["head"], candidate["sha256"]) == TIMED_PROFILE and idle in TIMED_COMPONENTS,
            "different_controller")
    budgets = (cfg.get("game_start_seconds"), cfg.get("observation_seconds"),
               sdk.get("observation_seconds"), sdk.get("owner_deadline_seconds"))
    require(all(type(v) is int for v in budgets) and budgets == (120, 245, 245, 255),
            "wrong_startup_budget")
    base = "collector/acceptance/local_runtime/"
    require(sdk.get("entry") == base + "sdk_route_client.py" and cfg["framework_method"] == "remote-thread",
            "wrong_timed_entry")
    parts = {**TIMED_COMPONENTS[idle], "game_startup.py": TIMED_CLOCK,
             "sdk_route_probe.js": "0ca52fb184522e2e43875b15e8466a222d0bf88e9ec929e601090496aa7b1961"}
    if cfg["preload_order"] == "native-first":
        require(idle is None, "different_controller")
        parts["sdk_route_client.py"] = ORDERED_COORDINATOR
        parts["coexistence.py"] = TIMELINE_CONTROLLER
        parts["game_startup.py"] = UTC_CLOCK
    expected = {base + name: digest for name, digest in parts.items()}
    expected["host_direct_observation.ps1"] = TIMED_HOST
    inventory = sdk.get("bundle_files")
    require(isinstance(inventory, dict), "timed_bundle_mismatch")
    # The preparer writes Windows separators. Do not let an alias mask a mismatch.
    for name, digest in expected.items():
        keys = [key for key in inventory if PureWindowsPath(key) == PureWindowsPath(name)]
        require(len(keys) == 1 and keys[0] in (name, str(PureWindowsPath(name)))
                and inventory[keys[0]] == digest, "timed_bundle_mismatch")
        path = directory / name
        require(path.is_file() and path.resolve(strict=True) == directory.resolve(strict=True) / name
                and sha(path) == digest, "timed_file_mismatch")
    return expected


def check_timed_receipt(profile, co, sdk, root, read_summary):
    if "timed_files" not in profile:
        return
    lobby = co.get("game_startup")
    wait = sdk.get("observer_start_timing")
    require(isinstance(lobby, dict) and lobby.get("state") == "ready"
            and type(lobby.get("limit_s")) is int and lobby["limit_s"] == 120
            and type(lobby.get("elapsed_ms")) is int and 0 <= lobby["elapsed_ms"] <= 120000
            and isinstance(wait, dict) and type(wait.get("limit_s")) is int and wait["limit_s"] == 120
            and wait.get("deadline_fired") is False and type(wait.get("elapsed_ms")) is int
            and 0 <= wait["elapsed_ms"] <= lobby["elapsed_ms"], "unverified_timed_startup")
    # The frozen GameStartup clock measures from client birth and rounds to ms.
    # Lobby confirmation precedes capture startup in the frozen controller;
    # capture must in turn precede the first replay command.
    birth = (root["birth_filetime"] - EPOCH * TICKS) * 100
    end = (root["exit_filetime"] - EPOCH * TICKS) * 100
    stages, rounds = co.get("stages"), co.get("rounds")
    require(isinstance(stages, list) and len(stages) >= 2 and isinstance(stages[1], dict)
            and isinstance(rounds, list) and rounds and isinstance(rounds[0], dict),
            "contradictory_startup_order")
    start = stages[1].get("issued_ns")
    require(type(start) is int and stages[1].get("command") == "replay start scenario.json"
            and type(rounds[0].get("started_ns")) is int and start == rounds[0]["started_ns"]
            and birth < start < end
            and lobby["elapsed_ms"] * 1_000_000 <= start - birth + 500_000,
            "contradictory_startup_order")
    ready = co.get("arkpie_ready")
    ready_start = ready.get("started_at") if isinstance(ready, dict) else None
    # Failed startup may never create a summary; retain its original refusal above.
    summary = read_summary()
    capture = summary.get("started_at") if isinstance(summary, dict) else None
    # READY and summary inherit the same production metadata, without rounding.
    require(type(ready_start) in (int, float, Decimal) and type(capture) in (int, float, Decimal)
            and Decimal(str(ready_start)).is_finite() and Decimal(str(capture)).is_finite()
            and Decimal(str(ready_start)) == Decimal(str(capture)), "contradictory_startup_order")
    capture = Decimal(str(capture))
    # Compare in the timestamp's seconds domain before converting to integral ns.
    # This also rejects bool, NaN and infinities, including before rounding.
    require(Decimal(birth) / 1_000_000_000 < capture < Decimal(start) / 1_000_000_000,
            "contradictory_startup_order")
    # Preserve JSON decimal seconds at epoch scale, especially the 0.5 ms boundary.
    capture_ns = round(Decimal(str(capture)) * 1_000_000_000)
    require(lobby["elapsed_ms"] * 1_000_000 <= capture_ns - birth + 500_000,
            "contradictory_startup_order")
    if profile["timed_files"].get("collector/acceptance/local_runtime/game_startup.py") == UTC_CLOCK:
        confirmed = lobby.get("confirmed_at")
        initial = lobby.get("initial_wall_ns")
        mono = lobby.get("monotonic_elapsed_ns")
        require(type(confirmed) in (int, float, Decimal)
                and Decimal(str(confirmed)).is_finite()
                and Decimal(birth) / 1_000_000_000 < Decimal(str(confirmed)) <= Decimal(str(capture))
                and type(initial) is int and type(mono) is int and 0 < mono < 120_000_000_000,
                "contradictory_startup_order")
        confirmed_ns = round(Decimal(str(confirmed)) * 1_000_000_000)
        require(birth <= initial <= confirmed_ns <= capture_ns and confirmed_ns - birth < 120_000_000_000
                and lobby["elapsed_ms"] == round((confirmed_ns - birth) / 1_000_000),
                "contradictory_startup_order")


def check_profile(directory, game, plan, build="rc58"):
    from . import sk5_data_audit as data
    cfg = plan["coexistence"]
    candidate = data.sk5_candidate(build)
    require(plan["variant"] == "normal-window" and plan["observe_sdk"] is True and len(plan["files"]) == 17
            and hashlib.sha256(json.dumps(plan["files"], sort_keys=True).encode()).hexdigest() == CLIENT_SET
            and cfg["variant"] == "minimal" and ((cfg["framework_phase"], cfg["preload_order"]) == ("with-client", "concurrent") or
                 ((cfg["framework_phase"], cfg["preload_order"]) == ("after-arkpie", "native-first")
                  and build == "ark41-next-battle" and plan["observer_sha256"] == TIMED_HOST
                  and "post_capture_idle_s" not in cfg))
            and cfg["require_checkin"] is True
            and "diagnostic" not in cfg and cfg["candidate_sha256"] == candidate["sha256"]
            and cfg["framework_sha256"] == data.FRAMEWORK and cfg["scenario_sha256"] == data.SCENARIO,
            "not_supported_profile")
    require(Path(plan["sdk_route"]["game_root"]).resolve() == game.resolve()
            and sha(directory / "host_direct_observation.ps1") == plan["observer_sha256"]
            and plan["observer_sha256"] in (HOST_PIN, TIMED_HOST),
            "unexpected_host")
    plugins = directory / "coexistence/framework/plugins"
    require({p.name: sha(p) for p in plugins.glob("*.dll")} == PLUGIN_HASHES, "plugin_mismatch")
    idle = cfg.get("post_capture_idle_s")
    require(idle is None or type(idle) is int, "different_controller")
    require(cfg.get("entry") == CONTROLLER_ENTRY, "different_controller_entry")
    controller_path = directory / cfg["entry"]
    require(controller_path.is_file()
            and controller_path.resolve(strict=True) == directory.resolve(strict=True) / CONTROLLER_ENTRY,
            "different_controller_entry")
    controller = sha(controller_path)
    valid_controllers = CONTROLLER_PINS.get((candidate["head"], candidate["sha256"]))
    require(valid_controllers is not None, "missing_approved_controller")
    timed = {}
    if plan["observer_sha256"] == TIMED_HOST:
        timed["timed_files"] = timed_files(directory, plan, candidate, idle)
        approved = timed["timed_files"][CONTROLLER_ENTRY]
    else:
        require("game_start_seconds" not in cfg and cfg.get("observation_seconds", 145) == 145
                and plan["sdk_route"].get("observation_seconds", 145) == 145
                and plan["sdk_route"].get("owner_deadline_seconds", 155) == 155, "wrong_startup_budget")
        approved = valid_controllers.get(idle)
    require(approved == controller and plan["sdk_route"]["script_sha256"] ==
            "0ca52fb184522e2e43875b15e8466a222d0bf88e9ec929e601090496aa7b1961", "different_controller")
    return dict(controller=controller, **timed) | {name: cfg[name] for name in ("variant", "candidate_sha256", "framework_sha256", "scenario_sha256",
                                         "preload_order", "framework_phase", "framework_method")}


def check_controller(host, sdk, mode):
    require(host["coexistence_exit_confirmed"] is True and type(host["coexistence_controller_exit"]) is int
            and host["coexistence_controller_exit"] == 0 and sdk["root_exit_confirmed_before_release"] is True
            and sdk["local_ready"]["owned_root_released"] is True, "controller_cleanup")
    verdict = sdk["host_process_check"]
    require(all(verdict[k] == host[k] for k in ("root", "root_only_stop", "unresolved_descendants",
                "unregistered_descendants", "process_shutdown", "process_start_coverage")), "verdict_disagreement")
    code = 1 if mode == "late_sdk_only" else 0
    require(type(host["sdk_route_controller_exit"]) is int and type(verdict["exit_code"]) is int
            and host["sdk_route_controller_exit"] == verdict["exit_code"] == code,
            "independent_controller_failure")
    if code:
        # The pinned host uses this composite error for child exit failures as well.
        # The caller has independently bound the full PID/start/exit accounting.
        require(sdk["cleanup_errors"] == [OWNER_DIAGNOSTIC] and sdk["runtime_ready"] is False,
                "other_cleanup_failure")
    else:
        require(sdk["cleanup_errors"] == [] and sdk["runtime_ready"] is True, "sdk_not_ready")


def evidence_fingerprint(material, build):
    """Keep the historical rc.58 seal format while checking the log on every audit."""
    if build == "rc58":
        from .sk5_data_audit import FRAMEWORK_LOG
        material = {name: digest for name, digest in material.items() if name != FRAMEWORK_LOG}
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def inspect(runs, services, key, build="rc58", *, restart_only=False):
    """Reject incomplete/failed work before considering the process exit exception."""
    from . import sk5_data_audit as data
    require(not restart_only or build == "rc58", "restart_exception_not_applicable")
    d = attempt_path(runs, key)
    reserved, _ = read_attempt(d)
    if restart_only:
        require((d / "private/coexistence-business-ready.json").is_file(), "restart_not_ready")
    files = {name: d / name for name in (
        "plan.json", "attempt.json", "coexistence-result.json", "sdk-route-summary.json",
        "private/host-bootstrap.json", "private/host-process-check.json",
        "private/coexistence-business-ready.json", "private/root-created.json",
        "private/sdk-route-stop-request.json")}
    digests = {name: sha(path) for name, path in files.items()}
    plan = read(files["plan.json"])
    profile = check_profile(d, runs.parent / "game", plan, build)
    if build != "rc58":
        # Bind the external controller to the new record fingerprint without
        # changing the fingerprints of already sealed historical records.
        files[CONTROLLER_ENTRY] = d / CONTROLLER_ENTRY
        digests[CONTROLLER_ENTRY] = profile["controller"]
    for name, digest in profile.get("timed_files", {}).items():
        files[name], digests[name] = d / name, digest
    co = read(files["coexistence-result.json"], exact_clocks=True)
    if profile.get("timed_files", {}).get("collector/acceptance/local_runtime/sdk_route_client.py") == ORDERED_COORDINATOR:
        co["game_startup"]["confirmed_at"] = check_local_components(
            d, key, read(files["private/host-bootstrap.json"])["root"], files, digests)
        check_first_capture(d, co)
    sdk = read(files["sdk-route-summary.json"])
    host = read(files["private/host-bootstrap.json"])
    check = read(files["private/host-process-check.json"])
    root = host["root"]
    stop = read(files["private/sdk-route-stop-request.json"])
    require(host["run_id"] == sdk["run_id"] == co["run_id"] == plan["run_id"] == check["run_id"] == key
            and co["plan_sha256"] == sdk["plan_sha256"] == check["plan_sha256"] == digests["plan.json"]
            and digests["sdk-route-summary.json"] == host["sdk_route_summary_sha256"].lower()
            and digests["private/host-process-check.json"] == sdk["host_process_check_sha256"]
            and check == sdk["host_process_check"], "evidence_binding")
    require(reserved <= root["birth_filetime"] and all(birth_matches(item, root) for item in
            (co["root"], sdk["root"], read(files["private/root-created.json"]), stop))
            and stop["run_id"] == key, "wrong_execution")
    mode = classify_tree(host, runs.parent / "game")
    if "timed_files" in profile:
        def read_summary():
            name = "coexistence/capture/summary.json"
            files[name] = d / name
            digests[name] = sha(files[name])
            return read(files[name], exact_clocks=True)
        check_timed_receipt(profile, co, sdk, root, read_summary)
    check_business(d, key, root, sdk)
    check_controller(host, sdk, mode)
    ready = read(d / "coexistence/capture/READY.json", exact_clocks=True)
    require(data.ready_matches(ready, co["arkpie_ready"]), "ready_mismatch")
    require(co["error"] is None and co["capture_errors"] == [] and not co.get("cleanup_error")
            and co["capture_thread_stopped"] is True and co["framework_loader"]["success"] is True
            and co["framework_loader"]["phase"] == 4 and co["normal_terminal"] == "unverified"
            and co["sandbox_leave_observed"] is True and not (d / "scene-paired").exists(),
            "coexistence_incomplete")
    verify_execution(co, root, build)
    path, receipt = check_service(d, services, key, digests["plan.json"], plan)
    account = receipt["test_account_profile"]
    require(account["profile"] == "cn-2.8.01-max-test-account-v1"
            and re.fullmatch("[a-fA-F0-9]{64}", account["uid_sha256"]), "wrong_test_profile")
    profile["fixture"] = account["uid_sha256"].lower()
    digests["service"] = sha(path)
    proof = data.audit(key, run_dir=d, profile=build) if not restart_only else verify_started(co, root, key)
    require((restart_only or proof["data_intact"] is True) and proof["run_id"] == key and len(proof["rounds"]) == 2,
            "data_not_verified")
    if not restart_only and plan["coexistence"].get("post_capture_idle_s") is not None:
        idle = co["post_capture_idle"]
        history = sorted(v for k, v in proof["digests"].items() if k.startswith(data.HISTORY + "/"))
        require(plan["coexistence"]["post_capture_idle_s"] == 10 and idle["elapsed_ms"] >= 10000
                and len(history) == 2 and idle["history_sha256"] == history, "post_capture_changed")
    require(all(sha(path) == digests[k] for k, path in files.items()), "evidence_changed")
    latest = max([root["exit_filetime"], *(c["exit_filetime"] for c in host["processes"]),
                  path.stat().st_mtime_ns // 100 + EPOCH * TICKS])
    require(sha(path) == digests["service"] and all(digests[k] == proof["digests"][k]
            for k in digests.keys() & proof["digests"].keys()), "evidence_changed")
    material = {**digests, **proof["digests"]}
    return dict(run_id=key, reserved=reserved, pid=root["pid"], birth=root["birth_filetime"],
                closed=latest, restart_only=restart_only, exit=mode, shutdown=shutdown_facts(host),
                profile=profile, client=plan["files"],
                service=path.parent.parent.name, rounds=proof["rounds"], evidence=material,
                fingerprint=evidence_fingerprint(material, build))


def verify_execution(co, root, build="rc58"):
    from . import sk5_data_audit as data
    loader, ready = co["framework_loader"], co["arkpie_ready"]
    require(co["variant"] == "minimal" and loader["pid"] == ready["pid"] == root["pid"]
            and str(loader["creation_time"]) == str(root["birth_filetime"]) and loader["error"] == 0
            and ready["status"] == "observer_ready" and ready["event_status"] == "ready"
            and ready["event_error"] is None and ready["process_instance"] == [root["pid"], root["birth_filetime"]]
            and ready["stage"] == "SK-5" and ready["head"] == data.sk5_candidate(build)["head"]
            and ready["platform"] == "native_pc" and ready["native_pc_event_backend"] == "native"
            and ready["event_observation"] is True and ready["require_events"] is True, "wrong_ready_identity")
    hits, leaves, steps = co["rounds"], co["sandbox_leaves"], co["stages"]
    require(len(hits) == len(leaves) == 2 and len(steps) == 5 and
            len({r["native_session"] for r in hits}) == len({r["battle_id"] for r in hits}) ==
            len({r["hit_status"]["damage"]["battle"] for r in hits}) == 2, "repeated_round")
    require(steps[0] == dict(loaded="ArkFramework.dll",
            sha256="6d27f54192aeea534cb08856f73d19d33f9250ec1914eb24f683f05a5a71e7d1")
            and [s["command"] for s in steps[1:]] == ["replay start scenario.json", "leave"] * 2
            and [s["issued_ns"] for s in steps[1:]] ==
            [n for h, l in zip(hits, leaves) for n in (h["started_ns"], l["issued_ns"])]
            and (root["birth_filetime"] - data.EPOCH) * 100 < ready["started_at"] * 1_000_000_000
            < hits[0]["started_ns"] < leaves[0]["issued_ns"] < leaves[0]["status"]["mtime_ns"]
            < hits[1]["started_ns"] < leaves[1]["issued_ns"] < leaves[1]["status"]["mtime_ns"]
            < (root["exit_filetime"] - data.EPOCH) * 100, "command_mismatch")


def verify_started(co, root, key):
    """Prove fresh business and a real replay, without crediting this run's data."""
    from . import sk5_data_audit as data
    hits, leaves = co["rounds"], co["sandbox_leaves"]
    require(len(hits) == len(leaves) == 2, "restart_scenario_incomplete")
    for i, (hit, leave) in enumerate(zip(hits, leaves), 1):
        require(hit["round"] == leave["round"] == i and hit["native_session"].startswith(
            f"{root['pid']}:{root['birth_filetime']}:") and
            (root["birth_filetime"] - data.EPOCH) * 100 < hit["started_ns"] < leave["issued_ns"]
            < (root["exit_filetime"] - data.EPOCH) * 100, "restart_not_fresh")
        data.check_snapshot(hit, leave)
    return dict(run_id=key, rounds=[1, 2], digests={})


def seal(runs, services, key, record):
    """Take an exclusive pre-restart snapshot. Do not issue retrospective passes."""
    proof = inspect(runs, services, key)
    require(next_attempt(runs, key) is None, "successor_already_reserved")
    now = datetime.now(timezone.utc).isoformat()
    require(utc_ticks(now) >= proof["closed"], "not_yet_closed")
    stamp = dict(run_id=key, fingerprint=proof["fingerprint"], verified_utc=now)
    with record.open("x", encoding="utf-8") as out:
        json.dump(stamp, out, sort_keys=True)
    return dict(state="awaiting_immediate_restart", run_id=key, exit=proof["exit"],
                warning_allowed=False, normal_terminal_pass=False)


def evaluate_pair(before, after, stamp, next_key):
    """Validate both sides, including all failed or missing intermediate attempts."""
    require(before["restart_only"] is False and after["restart_only"] is True, "wrong_proof_scope")
    require(before["run_id"] == stamp["run_id"] and before["fingerprint"] == stamp["fingerprint"],
            "pre_restart_evidence_changed")
    require(before["run_id"] != next_key and after["run_id"] == next_key, "wrong_successor")
    require(before["profile"] == after["profile"] and before["client"] == after["client"],
            "different_configuration")
    require(before["closed"] <= utc_ticks(stamp["verified_utc"]) < after["reserved"] <= after["birth"]
            and before["birth"] < after["birth"] and before["service"] != after["service"],
            "restart_overlap_or_reuse")
    require(before["exit"] in ("clean", "late_sdk_only") and after["exit"] in ("clean", "late_sdk_only"),
            "other_exit_error")
    warn = before["exit"] == "late_sdk_only"
    return dict(state="sdk_shutdown_warning" if warn else "clean", scope="minimal_rc58_sk5_previous_only",
                run_id=before["run_id"], next_run_id=next_key, exit=before["exit"],
                sdk_code=ACCESS_VIOLATION if warn else ZERO, warning_allowed=warn,
                lossless_exit_verified=not warn, restart_verified=True, data_intact=True,
                rounds=[dict(damage=x["damage"], observed_hits=x["observed_hits"]) for x in before["rounds"]],
                next_run_accepted=False, normal_terminal_pass=False, fingerprint=before["fingerprint"])


def adjudicate(runs, services, key, record):
    """Never let a later success replace the first attempted restart."""
    stamp = read(record)
    following = next_attempt(runs, key)
    require(following is not None, "awaiting_immediate_restart")
    after = inspect(runs, services, following, restart_only=True)
    before = inspect(runs, services, key)
    return evaluate_pair(before, after, stamp, next_attempt(runs, key))


def main(argv):
    from .sk5_data_audit import Refused
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("seal", "adjudicate"))
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--services", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--record", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        operation = seal if args.operation == "seal" else adjudicate
        result = operation(args.runs.resolve(), args.services.resolve(), args.run_id, args.record)
    except (Refusal, Refused, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            RecursionError, ArithmeticError, RuntimeError) as exc:
        reason = str(exc) if isinstance(exc, (Refusal, Refused)) else "missing_or_invalid_evidence"
        print(json.dumps(dict(state="blocked", reason=reason, warning_allowed=False, normal_terminal_pass=False)))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0 if args.operation == "adjudicate" else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
