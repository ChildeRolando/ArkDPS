"""Reproduce the local-service evidence for one archived SK-5 series. No live entry."""
import argparse
import json
from pathlib import Path

from . import coexistence, sdk_exit_policy as policy, serve, sk5_data_audit as data
from .sdk_exit_policy import require

REFERENCE = Path(__file__).with_name("evidence") / "ark43-local-20261217.json"
SERIES = "168dc1c0-fcd4-4389-be8e-16ecad63b68d"
RUNS = ("b25769c1-d0c5-4d54-987c-354e304231fe",
        "48f80def-f91a-414c-94cb-1e862efac19b",
        "de3ab1de-0708-4928-86ef-a64716efe1fa")
LOGIN = ("account/login", "account/syncData", "account/syncStatus", "user/checkIn")


def link_access(path, root, controller):
    """Match only the game's lifetime. Service self-tests include earlier logins."""
    birth_ns = (root["birth_filetime"] - 116444736000000000) * 100
    end_ns = (root["exit_filetime"] - 116444736000000000) * 100
    lobby = controller["game_startup"]
    chain = coexistence.loopback_receipts(path, birth_ns, LOGIN)
    require(chain and chain == controller["service_clock_s"] and lobby["state"] == "ready"
            and chain[-1] + 3 <= lobby["confirmed_at"], "login_chain")
    previous = lobby["confirmed_at"] * 10**9
    rounds = controller["rounds"]
    leaves = controller["sandbox_leaves"]
    require(len(rounds) == len(leaves) == 2 and controller["sandbox_leave_observed"] is True
            and controller["normal_terminal"] == "unverified" and controller["error"] is None, "missing_rounds")
    witnessed = []
    for i, (battle, leave) in enumerate(zip(rounds, leaves), 1):
        start, active, end = battle["start_status"], battle["hit_status"], leave["status"]
        require(battle["round"] == leave["round"] == i and battle["battle_id"] == leave["battle_id"]
                and battle["battle_id"] == battle["session"] == leave["session"]
                and all(s["ok"] is True and s["stage_input"] == "wk_armor_5" and s["phase"] == "replay"
                        for s in (start, active))
                and start["frame"] == 0 < active["frame"] <= end["frame"]
                and end["ok"] is True and end["phase"] == "ended" and end["replay"]["active"] == "0",
                "scene_identity")
        sync = coexistence.loopback_receipts(path, leave["issued_ns"], ("account/syncStatus",))
        require(sync == [end["home_sync_s"]] and
                previous < battle["started_ns"] < leave["issued_ns"] < sync[0] * 10**9 < end_ns,
                "return_sync")
        previous = sync[0] * 10**9
        witnessed.append({"battle_id": battle["battle_id"], "last_frame": end["frame"], "home_sync_s": sync[0]})
    return chain, witnessed


def describe(runs, services, key):
    directory = policy.attempt_path(runs, key)
    records = data.Evidence(directory)
    plan = records.obj("plan.json")
    host = records.obj("private/host-bootstrap.json")
    sdk = records.obj("sdk-route-summary.json")
    controller = records.obj("coexistence-result.json")
    root = host["root"]
    records.read("private/coexistence-business-ready.json")
    plan_sha = records.digests["plan.json"]
    require(key == plan["run_id"] == host["run_id"] == controller["run_id"] == sdk["run_id"]
            and sdk["plan_sha256"] == controller["plan_sha256"] == plan_sha
            and host["sdk_route_summary_sha256"].lower() == records.digests["sdk-route-summary.json"]
            and all(policy.birth_matches(item["root"], root) for item in (sdk, controller)), "run_binding")
    policy.check_profile(directory, runs.parent / "game", plan, "ark41-next-battle")
    policy.check_business(directory, key, root, sdk)
    mode = policy.classify_tree(host, runs.parent / "game")
    policy.check_controller(host, sdk, mode)

    log = Path(plan["coexistence"]["service_access_log"])
    require(log.is_absolute() and log.resolve(strict=True) == log and log.parents[3] == services, "service_path")
    local = data.Evidence(log.parents[2])
    local.read("frozen-test.json")
    prefix = log.parents[1].name + "/"
    local.read(prefix + "service-receipt.json")
    local.read(prefix + "private/first-hop-access.log")
    _, service = policy.check_service(directory, services, key, plan_sha, plan)
    require(service["localarknights_commit"] == serve.PIN and service["upstream_jar_sha256"] == serve.JAR_SHA
            and service["test_profile_slot_verified"] is True and all(
                policy.utc_ticks(service[k]["created_utc"]) < root["birth_filetime"]
                and service[k]["listeners"] == [service[k + "_target"].removeprefix("http://")]
                and service[k]["listeners"][0].startswith("127.0.0.1:") for k in ("service", "database")),
            "service_build")
    chain, rounds = link_access(log, root, controller)
    records.verify_unchanged()
    local.verify_unchanged()
    return dict(run_id=key, pid=root["pid"], birth=root["birth_filetime"], exit=root["exit_filetime"],
                receipt_sha256=records.digests, service_sha256={Path(k).name: v for k, v in local.digests.items()},
                login_chain_s=chain, lobby_ms=controller["game_startup"]["elapsed_ms"], rounds=rounds,
                service_exit=service["owned_process_exit_codes"], listeners_released=service["cleanup_confirmed"],
                root_exit=root["exit_code_hex"], sdk_exit=host["processes"][0]["exit_code_hex"],
                exit_class=mode, original_runtime_ready=sdk["runtime_ready"])


def reproduce(runs, services):
    rows = [describe(runs, services, key) for key in RUNS]
    require(all(a["exit"] < b["birth"] for a, b in zip(rows, rows[1:]))
            and len({b["battle_id"] for r in rows for b in r["rounds"]}) == 6
            and len({r["service_sha256"]["frozen-test.json"] for r in rows}) == 3, "reused_window")
    return dict(series=SERIES, scope="retained_local_client_service", actual_client_executions=0,
                client="CN PC 2.8.01", service_commit=serve.PIN, resource_sha256=policy.MANIFEST,
                client_files_sha256=policy.CLIENT_SET, scenario_sha256=data.SCENARIO,
                candidate=data.sk5_candidate("ark41-next-battle")["head"], evidence=rows,
                ending="sandbox_leave", normal_terminal_pass=False, network_isolation="unverified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runs", "services"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        actual = reproduce(args.runs.resolve(strict=True), args.services.resolve(strict=True))
        require(json.dumps(actual, sort_keys=True, allow_nan=False) ==
                json.dumps(policy.read(REFERENCE), sort_keys=True, allow_nan=False), "changed_evidence")
    except (policy.Refusal, data.Refused, ValueError, TypeError, KeyError, OSError, IndexError, AttributeError):
        print("ARK-43 retained evidence missing, invalid or different")
        return 1
    print("ARK-43 retained local series matched: 3 clients, 6 sandbox leaves, 0 new launches")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
