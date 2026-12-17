"""Check the retained first-STEP failure of a four-player reader, offline only.

The command consumes the original local files. It emits an aggregate with no
player identifiers, payloads, endpoints, machine names, process IDs or paths.
It cannot open a client or grant a gameplay capability.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from . import audit_startup_receipts as startup
from . import inspect_siege_replay as framing
from .siege_template import describe, require


FILES = (
    "plan.json", "sdk-route-summary.json", "private/host-bootstrap.json",
    "private/host-process-check.json", "private/reader-lobby.json",
    "private-inputs/siege-frames.json", "siege-decode-result.json", "coexistence-result.json",
)


def unique(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate_receipt_field")
    return result


def digest(data):
    return sha256(data).hexdigest()


def read_fixed(path):
    require(path.is_file() and 0 < path.stat().st_size <= framing.MAX_BYTES, "missing_or_large_input")
    value = path.read_bytes()
    require(len(value) <= framing.MAX_BYTES, "large_input")
    return value


def manifest(root, service):
    blobs = {name: read_fixed(root / name) for name in FILES}
    blobs["service"] = read_fixed(service)
    pins = {name: digest(value) for name, value in blobs.items()}
    return blobs, digest(json.dumps(pins, sort_keys=True, separators=(",", ":")).encode("ascii"))


def compare_inputs(rows, data):
    source = [(idx, off, op, size) for idx, (off, op, size) in enumerate(framing.decode(data), 1)
              if op in (300, 302)]
    require(isinstance(rows, list) and len(rows) == len(source) >= 2, "wrong_reader_input_count")
    for row, (_, offset, opcode, size) in zip(rows, source):
        require(type(row["op"]) is int and row["op"] == opcode, "reader_opcode_mismatch")
        fields = row["bytes"]
        require(isinstance(fields, list) and len(fields) == size
                and all(type(x) is int and 0 <= x <= 255 for x in fields)
                and bytes(fields) == data[offset+8:offset+8+size], "reader_payload_mismatch")
    return len(source), source[1][0]


def failed_read(docs, data, plan_sha, proc_sha):
    plan, route, host, check, lobby, rows, decode, co = (docs[name] for name in FILES)
    game = host["root"]
    require(isinstance(plan["run_id"], str) and plan["run_id"]
            and all(x["run_id"] == plan["run_id"] for x in (route, host, check, lobby, co))
            and all(x["plan_sha256"] == plan_sha for x in (route, check, lobby, co))
            and route["host_process_check_sha256"] == proc_sha, "wrong_receipt_set")
    require(type(game["pid"]) is int and game["pid"] > 0 and game["in_copy"] is True
            and type(game["birth_filetime"]) is int and game["birth_filetime"] > 0
            and all(type(x["pid"]) is int and x["pid"] == game["pid"]
                    for x in (route["root"], check["root"], lobby, co["root"], decode))
            and check["root"] == game and game["birth_filetime"] == co["root"]["birth_filetime"]
            and str(game["birth_filetime"]) == lobby["created"] == str(route["root"]["created"]),
            "wrong_reader_identity")
    elapsed = lobby["lobby"]["elapsed_ms"]
    require(lobby["lobby"]["state"] == "ready" and type(elapsed) is int and elapsed >= 0,
            "missing_lobby")
    planned, ordinal = compare_inputs(rows, data)
    expected = [
        dict(opcode=300, parsed=True, remaining=0),
        dict(opcode=302, parsed=False, stage="read", error="system error"),
    ]
    require(json.dumps(decode, sort_keys=True) == json.dumps(co["reader_probe"], sort_keys=True)
            and decode["all_parsed"] is False
            and json.dumps(decode["rows"], sort_keys=True) == json.dumps(expected, sort_keys=True)
            and type(co["reader_failed_row"]) is int and co["reader_failed_row"] == 2
            and co["decoder_rows_complete"] is False and co["error"]["message"] == "reader_row_failed_2"
            and co["rounds"] == [] and co["capture_outcome"] == "not_started"
            and all(x["world_replay_executed"] is False for x in (co, decode)), "different_reader_outcome")
    unresolved = host["unresolved_descendants"]
    require(host["forced_root_termination"] is True and game["exit_code_hex"] == "0x00000001"
            and host["process_shutdown"]["reclamation_confirmed"] is False
            and type(host["process_start_coverage"]["active_processes"]) is int
            and host["process_start_coverage"]["active_processes"] == 0
            and isinstance(unresolved, dict) and unresolved and unresolved == check["unresolved_descendants"]
            and all(k.isdecimal() and isinstance(v, list) for k, v in unresolved.items()), "different_exit")
    return dict(lobby_ms=elapsed, planned=planned, attempted=2, confirmed=1, unattempted=planned-2,
                first_failure=expected[-1], reader_ordinal=2, recording_ordinal=ordinal,
                unresolved_descendants=len(host["unresolved_descendants"]), forced=True, reclaimed=False,
                world_replay_executed=False, decision="no_go_direct_reader", eligible_for_next_game=False)


def audit(recording, timing, expected, root, service, pin):
    require(type(pin) is str and re.fullmatch("[a-f0-9]{64}", pin), "invalid_manifest")
    blobs, anchor = manifest(root, service)
    require(pin == anchor, "different_manifest")
    data = read_fixed(recording)
    summary = describe(data, expected, read_fixed(timing))
    docs = {k: json.loads(v.decode("utf-8-sig"), object_pairs_hook=unique) for k, v in blobs.items()}
    plan = digest(blobs["plan.json"])
    result = failed_read(docs, data, plan, digest(blobs["private/host-process-check.json"]))
    require(result["recording_ordinal"] == summary["first_step_ordinal"], "different_step")
    bound = startup.audit_run(root, plan, service)
    require(bound["service_cleanup_confirmed"] is True
            and all(type(v) is int for v in bound["service_exit_codes"].values())
            and bound["service_exit_codes"] == {"service": 1, "database": 0}
            and bound["service_remaining_listener_counts"] == {"service": 0, "database": 0}
            and bound["recorded_rounds"] == 0 and bound["active_processes"] == 0
            and manifest(root, service)[1] == anchor, "service_or_inputs_changed")
    return dict(schema="arkdps.four-player-reader/1", template=summary, reading=result,
                receipts_sha256=anchor, service_reclaimed=True, cause="unknown", go_configurations=[])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--recording", type=Path, required=True)
    cli.add_argument("--timings", type=Path, required=True)
    cli.add_argument("--sha256", required=True)
    cli.add_argument("--run-root", type=Path, required=True)
    cli.add_argument("--service-receipt", type=Path, required=True)
    cli.add_argument("--receipts-sha256", required=True)
    args = cli.parse_args()
    report = audit(args.recording, args.timings, args.sha256, args.run_root,
                   args.service_receipt, args.receipts_sha256)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
