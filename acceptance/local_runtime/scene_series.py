"""Ordered, offline receipt contract for real-time local scene campaigns.

The controller owns the client and raw evidence. This module never launches a
game, starts a collector, or follows paths supplied by an index. Supply the
digest produced by the original export, not one computed from an untrusted copy.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import UUID

STATES = ["ready", "requested", "started", "running", "ended", "released", "reclaimed"]
DRILLS = ["baseline", "action_failure", "recovery", "external_timeout"]
EPOCH = 116444736000000000
CONFIRMATION_WAIT_FRAMES = 18  # Real-time controller's natural.lua.in


def require(value, reason):
    if not value:
        raise ValueError(reason)


def number(value, low=0):
    return type(value) is int and value >= low


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n"
    return sha256(data.encode()).hexdigest()


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate_key")
    return data


def uuid(value):
    require(type(value) is str and str(UUID(value)) == value and UUID(value).int, "invalid_uuid")


def cases(count, fault):
    require(number(count, 1) and count <= 30 and type(fault) is bool, "invalid_count")
    return (DRILLS if fault else []) + ["normal"] * count


def validate_trigger(action, receipt, earliest_frame):
    if "when_enemy" not in action:
        require("when_enemy" not in receipt and "trigger" not in receipt, "unexpected_trigger")
        return
    condition = action["when_enemy"]
    require(type(condition) is dict, "wrong_condition")
    interval = condition.get("interval", 3)
    require(
        action["op"] in ("skill", "ensure_skill")
        and condition.keys() - {"interval"} == {"id", "row", "col", "radius"}
        and type(condition["id"]) is str
        and re.fullmatch(r"enemy_[a-zA-Z0-9_]{1,90}", condition["id"])
        and number(condition["row"])
        and number(condition["col"])
        and number(condition["radius"])
        and condition["radius"] <= 128
        and number(interval, 1)
        and interval <= 60
        and digest(receipt.get("when_enemy")) == digest(condition),
        "wrong_condition",
    )
    # The real-time exporter attaches trigger evidence only to successful actions.
    if receipt["state"] not in ("confirmed", "already_active"):
        require("trigger" not in receipt, "unexpected_trigger")
        return
    trigger = receipt.get("trigger")
    last_frame = receipt["submitted"] or receipt["observed"]
    require(
        type(trigger) is dict
        and number(trigger.get("frame"), 1)
        and max(earliest_frame, action["frame"]) <= trigger["frame"] <= last_frame
        and trigger.get("enemy") == condition["id"]
        and number(trigger.get("uid"), 1)
        and number(trigger.get("row"))
        and number(trigger.get("col"))
        and abs(trigger["row"] - condition["row"]) + abs(trigger["col"] - condition["col"])
        <= condition["radius"],
        "invalid_trigger",
    )


def validate_actions(scene, row):
    expected = scene["battle"]["actions"]
    ids = row["action_ids"]
    require(
        len(expected) == len(ids) == len(set(ids)) and 1 <= len(ids) <= 80, "wrong_action_count"
    )
    for uid in ids:
        uuid(uid)
    if not row["command_sent"]:
        require(row["actions"] == [], "action_without_battle")
        return []
    pending = dict(zip(ids, expected))
    failures = []
    earliest_frame = row["lifecycle"][2]["frame"]  # started
    deployed = {}
    identities = set()
    for position, receipt in enumerate(row["actions"]):
        rid = receipt["id"]
        require(rid in pending and rid == ids[position], "unmatched_action")
        action = pending.pop(rid)
        require(
            action["op"] in ("deploy", "observe", "place", "skill", "ensure_skill", "withdraw")
            and all(receipt[k] == action[k] for k in ("op", "actor", "row", "col", "frame"))
            and receipt["optional"] is action.get("optional", False)
            and type(receipt["optional"]) is bool
            and receipt["window"] == action.get("window", 60),
            "wrong_action",
        )
        frame, window = action["frame"], receipt["window"]
        submitted, observed = receipt["submitted"], receipt["observed"]
        require(
            number(frame, 1)
            and number(window)
            and window <= 3600
            and number(receipt["frame"], 1)
            and number(receipt["row"])
            and number(receipt["col"])
            and number(receipt["source"])
            and number(receipt["uid"])
            and number(submitted)
            and number(observed)
            and earliest_frame <= (submitted or observed)
            and frame <= observed <= row["frame"],
            "invalid_action_clock",
        )
        validate_trigger(action, receipt, earliest_frame)
        earliest_frame = observed + 1
        if action["op"] in ("deploy", "place"):
            require("direction" in action, "missing_direction")
        if "direction" in action:
            require(
                number(receipt["direction"])
                and receipt["direction"]
                == ["up", "right", "down", "left"].index(action["direction"]),
                "wrong_direction",
            )
        state = receipt["state"]
        pos = (action["actor"], action["row"], action["col"])
        if state in ("confirmed", "already_active"):
            if action["op"] in ("deploy", "observe", "place"):
                require(receipt["uid"] not in identities, "reused_unit")
                identities.add(receipt["uid"])
                deployed[pos] = receipt["uid"]
            else:
                require(deployed.get(pos) == receipt["uid"], "different_unit")
                if state == "confirmed":
                    require(receipt["source"] == receipt["uid"], "different_unit")
                if action["op"] == "withdraw":
                    del deployed[pos]
        if state == "confirmed" and action["op"] != "observe":
            require(
                frame <= submitted <= frame + window
                and submitted < observed
                and number(receipt["uid"], 1)
                and number(receipt["source"], 1),
                "unconfirmed_action",
            )
        elif state == "already_active" or (state == "confirmed" and action["op"] == "observe"):
            require(
                (state != "already_active" or action["op"] == "ensure_skill")
                and receipt["source"] == 0
                and submitted == 0
                and observed <= frame + window
                and number(receipt["uid"], 1),
                "invalid_observation",
            )
        else:
            if state == "unavailable":
                require(
                    submitted == receipt["source"] == receipt["uid"] == 0
                    and observed > frame + window,
                    "invalid_unavailable_action",
                )
            else:
                require(state == "unconfirmed", "unexpected_action_state")
                require(
                    action["op"] != "observe"
                    and frame <= submitted <= frame + window
                    and receipt["source"] > 0
                    and receipt["uid"] == 0
                    and observed >= submitted + CONFIRMATION_WAIT_FRAMES,
                    "invalid_unconfirmed_action",
                )
                if action["op"] not in ("deploy", "place"):
                    require(deployed.get(pos) == receipt["source"], "different_unit")
            if not receipt["optional"]:
                failures.append(rid)
    require(
        all(a.get("optional") is True and a["frame"] > row["frame"] for a in pending.values()),
        "unconsumed_action",
    )
    return failures


def validate_slot(row, case, scene):
    require(
        row["case"] == case
        and row["config"] == digest(scene)
        and row["stage"] == scene["battle"]["stage"],
        "changed_configuration",
    )
    require(
        row["external_validation"] == "not_run"
        and row["service_reclaimed"] is True
        and row["process_reclaimed"] is True
        and row["process_exit"] in ("clean", "late_sdk_exit"),
        "unconfirmed_cleanup",
    )
    for key in ("run", "host_run"):
        uuid(row[key])
    require(
        re.fullmatch("[0-9a-f]{32}", row["request"])
        and re.fullmatch("session-[0-9a-f]{32}", row["service"])
        and number(row["birth"], EPOCH + 1)
        and number(row["exit"], row["birth"] + 1)
        and number(row["pid"], 1)
        and number(row["battle"]),
        "invalid_identity",
    )
    timeout = case == "external_timeout"
    expected = ["ready", "failed", "reclaimed"] if timeout else STATES
    events = row["lifecycle"]
    require([e["state"] for e in events] == row["states"] == expected, "wrong_event_order")
    for i, event in enumerate(events, 1):
        require(
            event["schema"] == "arkdps.lifecycle/1"
            and number(event["seq"])
            and event["seq"] == i
            and number(event["pid"], 1)
            and number(event["battle"])
            and all(event[k] == row[k] for k in ("run", "pid", "stage"))
            and event["birth_filetime"] == row["birth"]
            and event["battle"] == (0 if i <= 2 else row["battle"])
            and number(event["wall_ns"], 1),
            "different_battle",
        )
    ready, previous, end = events[0], events[-2], events[-1]
    require(
        number(row["sent_ns"], 1)
        and number(row["reclaimed_ns"], 1)
        and all(a["wall_ns"] <= b["wall_ns"] for a, b in zip(events, events[1:]))
        and row["sent_ns"] <= (row["birth"] - EPOCH) * 100 <= ready["wall_ns"]
        and previous["wall_ns"]
        <= (row["exit"] - EPOCH) * 100
        <= end["wall_ns"]
        == row["reclaimed_ns"],
        "invalid_event_time",
    )
    require(
        end["process_reclaimed"] is end["service_clean"] is True
        and end["host_run"] == row["host_run"]
        and end["root_exit"] == "0x00000000"
        and number(end["host_exit"])
        and number(row["host_exit"])
        and end["host_exit"] == row["host_exit"]
        and end["lossless"] is (row["process_exit"] == "clean"),
        "different_exit",
    )
    if row["process_exit"] == "late_sdk_exit":
        require(
            len(end["abnormal"]) == 1
            and end["abnormal"][0]["exit_code_hex"] == "0xC0000005"
            and number(end["abnormal"][0]["pid"], 1)
            and end["abnormal"][0]["pid"] != row["pid"],
            "wrong_sdk_exit",
        )
    else:
        require(end["abnormal"] == [] and row["host_exit"] == 0, "unclean_host")
    required = {
        "profile.json",
        "scene.json",
        "dispatched.json",
        "summary.json",
        "launch.json",
        "service/receipt.json",
        "host/plan.json",
        "host/attempt.json",
        "host/coexistence-result.json",
        "host/private/host-process-check.json",
        "host/private/host-bootstrap.json",
        "host/sdk-route-summary.json",
        *("lifecycle/" + s + ".json" for s in expected),
    }
    capture = {"capture/request.json", "capture/terminal.json", "result.json"}
    refs = row["raw"]
    require(
        required <= refs.keys()
        and all(
            refs[f"lifecycle/{event['state']}.json"]["sha256"] == digest(event) for event in events
        )
        and refs["profile.json"]["sha256"] == ready["profile"]
        and refs["launch.json"]["sha256"] == end["launch_sha256"]
        and refs["scene.json"]["sha256"] == row["config"]
        and all(
            re.fullmatch("[0-9a-f]{64}", r["sha256"]) and number(r["bytes"], 1)
            for r in refs.values()
        ),
        "missing_evidence",
    )
    if timeout:
        require(
            row["battle"] == 0
            and row["command_sent"] is False
            and row["submitted_ns"] is None
            and row["frame"] is None
            and row["outcome"] is None
            and row["speed"] is None
            and row["external_capture"] == "not_started"
            and "no_recorder_sha256" not in events[1]
            and "start_ns" not in row
            and not capture.intersection(refs)
            and "lifecycle/start.json" not in refs
            and scene["start"] == "external"
            and previous["retry"] is False
            and previous["error"] == "external_not_ready"
            and number(ready["start_by_ns"], 1)
            and ready["wall_ns"] < ready["start_by_ns"] <= previous["wall_ns"]
            and row["scenario_data"] == "no_battle"
            and row["execution"] == "external_not_ready",
            "not_a_ready_timeout",
        )
    else:
        require(
            row["battle"] > 0
            and row["command_sent"] is True
            and number(row["frame"], 1)
            and number(row["submitted_ns"], 1)
            and capture <= refs.keys()
            and ready["wall_ns"] <= row["submitted_ns"] <= events[1]["wall_ns"]
            and all(number(e["frame"]) for e in events[2:5])
            and all(number(s, 1) for s in (row["speed"], ready["speed"], events[3]["speed"]))
            and ready["speed"] == events[3]["speed"] == row["speed"] == scene["speed"]
            and 0 <= events[2]["frame"] <= events[3]["frame"] <= events[4]["frame"]
            and events[4]["natural"] is True
            and events[4]["frame"] == row["frame"]
            and previous["outcome"] == row["outcome"]
            and row["scenario_data"] == "recorded",
            "not_a_natural_battle",
        )
        if scene["start"] == "external":
            marker = dict(action="start", pid=row["pid"], run=row["run"])
            no_recorder = "no_recorder_sha256" in events[1]
            if no_recorder:
                marker.update(without_recorder=True, birth_filetime=row["birth"])
                require(events[1]["no_recorder_sha256"] == digest(marker), "wrong_external_start")
            require(
                "lifecycle/start.json" in refs
                and refs["lifecycle/start.json"]["sha256"] == digest(marker)
                and number(row.get("start_ns"), 1)
                and number(ready.get("start_by_ns"), 1)
                and ready["wall_ns"] <= row["start_ns"] <= row["submitted_ns"] < ready["start_by_ns"]
                and row["external_capture"] == ("not_requested" if no_recorder else "unknown"),
                "wrong_external_start",
            )
        else:
            require(
                "lifecycle/start.json" not in refs
                and "no_recorder_sha256" not in events[1]
                and "start_ns" not in row
                and "start_by_ns" not in ready
                and row["external_capture"] == "not_requested",
                "unexpected_external_start",
            )
    failures = validate_actions(scene, row)
    if case == "action_failure":
        require(failures and row["execution"] == "scene_failed", "no_action_failure")
    elif not timeout:
        require(not failures and row["execution"] == "completed", "incomplete_scene")


def review(index):
    require(
        index["schema"] == "arkdps.scene-series-index/1"
        and index["independent_runs_verified"] is True
        and index["product_validation"] == "not_run",
        "bad_index",
    )
    uuid(index["batch"])
    env = index["environment"]
    require(
        env["client"]
        and env["resources"]
        and all(
            re.fullmatch("[0-9a-f]{64}", h)
            for h in [
                index["input_sha256"],
                index["report_sha256"],
                env["client_hash"],
                env["resource_sha256"],
                env["sources"],
            ]
        ),
        "missing_environment",
    )
    normal, fault = index["scene"], index["fault"]
    require(
        normal["schema"] == "arkdps.battle-realtime/1"
        and (normal["start"] == "automatic" or (normal["start"] == "external" and fault is None))
        and normal["speed"] in (1, 2)
        and type(normal["speed"]) is int
        and normal["battle"]["finish"] == {"kind": "natural"}
        and normal["battle"]["watch"] is None,
        "invalid_scene",
    )
    if fault is not None:
        require(
            fault != normal
            and dict(fault, battle=dict(fault["battle"], actions=normal["battle"]["actions"]))
            == normal,
            "different_fixture",
        )
    count = index["counts"]["normal_planned"]
    order = cases(count, fault is not None)
    rows = index["attempts"]
    require(len(rows) == len(order), "missing_attempts")
    for field in ("run", "host_run", "request", "birth", "service"):
        require(len({r[field] for r in rows}) == len(rows), "reused_" + field)
    action_ids = [rid for r in rows for rid in r["action_ids"]]
    require(len(action_ids) == len(set(action_ids)), "reused_action")
    require(all(a["reclaimed_ns"] <= b["sent_ns"] for a, b in zip(rows, rows[1:])), "overlap")
    for i, (case, row) in enumerate(zip(order, rows), 1):
        require(row["slot"] == f"run-{i:03}", "different_slot")
        scene = (
            dict(normal, start="external")
            if case == "external_timeout"
            else fault
            if case == "action_failure"
            else normal
        )
        validate_slot(row, case, scene)
    drills = ["action_failure", "external_timeout"] if fault else []
    counts = dict(
        dispatched=len(rows),
        started=len(rows) - int(bool(fault)),
        reclaimed=len(rows),
        normal_planned=count,
        normal_completed=count,
        failed=len(drills),
        late_sdk=sum(r["process_exit"] == "late_sdk_exit" for r in rows),
    )
    require(
        counts == index["counts"]
        and all(number(v) for v in index["counts"].values())
        and index["resets"] == drills
        and index["first_failure"] == ("run-002" if drills else None),
        "inconsistent_totals",
    )
    return dict(
        schema="arkdps.scene-series-review/1",
        stage=normal["battle"]["stage"],
        speed=normal["speed"],
        counts=counts,
        recovered=drills,
        all_lossless=counts["late_sdk"] == 0,
        continuous_ten=count >= 10,
        reset_coverage=bool(drills),
        product_validation="not_run",
        new_client_starts=0,
    )


def reject_number(_):
    raise ValueError("nonfinite_number")


def read_pinned(path, expected_sha256):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == expected_sha256, "changed_index")
    return json.loads(data, object_pairs_hook=unique, parse_constant=reject_number)


def load(path, expected_sha256, *, require_campaign=False):
    result = review(read_pinned(path, expected_sha256))
    if require_campaign:
        require(result["continuous_ten"] and result["reset_coverage"], "incomplete_campaign")
    return result


def review_pair(ordinary, recovery):
    """Keep a full ten-run series separate from a complete recovery experiment."""
    first, second = review(ordinary), review(recovery)
    require(first["continuous_ten"] and not first["reset_coverage"], "missing_continuous_series")
    require(second["reset_coverage"], "missing_recovery_series")
    require(
        ordinary["batch"] != recovery["batch"]
        and ordinary["input_sha256"] != recovery["input_sha256"]
        and ordinary["report_sha256"] != recovery["report_sha256"],
        "same_series",
    )
    require(
        ordinary["environment"] == recovery["environment"]
        and digest(ordinary["scene"]) == digest(recovery["scene"]),
        "different_setup",
    )
    a, b = ordinary["attempts"], recovery["attempts"]
    require(
        a[-1]["reclaimed_ns"] <= b[0]["sent_ns"] or b[-1]["reclaimed_ns"] <= a[0]["sent_ns"],
        "overlapping_series",
    )
    for key in ("run", "host_run", "request", "birth", "service"):
        require({x[key] for x in a}.isdisjoint(x[key] for x in b), "reused_" + key)
    require(
        {i for x in a for i in x["action_ids"]}.isdisjoint(i for y in b for i in y["action_ids"]),
        "reused_action",
    )
    return dict(
        schema="arkdps.scene-series-pair/1",
        continuous=first,
        recovery=second,
        product_validation="not_run",
        new_client_starts=0,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("index", type=Path)
    cli.add_argument("--sha256", required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--recovery-index", type=Path, help="Separate complete recovery experiment.")
    cli.add_argument("--recovery-sha256")
    mode.add_argument(
        "--require-campaign",
        action="store_true",
        help="Require at least ten normal completions and both real recovery drills.",
    )
    args = cli.parse_args()
    if (args.recovery_index is None) != (args.recovery_sha256 is None):
        cli.error("--recovery-index and --recovery-sha256 must be supplied together")
    try:
        if args.recovery_index is None:
            output = load(args.index, args.sha256, require_campaign=args.require_campaign)
        else:
            output = review_pair(
                read_pinned(args.index, args.sha256),
                read_pinned(args.recovery_index, args.recovery_sha256),
            )
    except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
        cli.error(str(exc)[:140])
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
