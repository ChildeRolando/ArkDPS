"""Synthetic inputs exercise template inventory in isolation from any live game."""
from copy import deepcopy
from hashlib import sha256
import json
import struct

import pytest

from acceptance.local_runtime import siege_read_receipt as receipt
from acceptance.local_runtime import siege_template as t


def u16(value):
    return struct.pack("!H", value)


def string(value):
    return u16(len(value)) + value


def initial(players=4, opaque=b"private-initial", bad_entry=False):
    prefix = string(b"private-room") * 4 + bytes(6) + b"\x02" + string(b"private-band") * 2
    result = prefix + u16(players)
    for i in range(players):
        actors = [b"char_100_alpha", f"char_10{i}_actor".encode()]
        if bad_entry and i == 1:
            actors[1] = b"private-field"
        result += string(b"private-player") + bytes(1) + u16(len(actors))
        for actor in actors:
            result += string(b"private-entry") + string(actor) + string(b"skin") * 4
            result += bytes(4) + b"\x02" + string(b"private-other") * 2 + b"\xff"
        result += string(b"private-name") * 7 + bytes(5) + string(b"backdrop") + b"\x01" + string(b"ac")
        result += u16(2) + string(b"a") + u16(2) + u16(0) + u16(1) + string(b"b") + u16(0)
    return result + opaque


def sample(payload, tail=(310, 6, 310, 302)):
    frames = []
    data = bytearray()
    segments = [dict(tcp_sequence=100, flags=2, payload_bytes=0, capture_ns=1)]
    for i, op in enumerate((2, 300, *tail), 1):
        offset = len(data)
        block = payload if op == 300 else b"private-message"
        data.extend(struct.pack("!II", op, len(block)) + block)
        frames.append(dict(wire_offset=offset, opcode=op, payload_bytes=len(block),
                           first_byte_capture_ns=i * 1000, last_byte_capture_ns=i * 1000))
        segments.append(dict(tcp_sequence=101 + offset, flags=16,
                             payload_bytes=len(data) - offset, capture_ns=i * 1000))
    timing = dict(schema=1, frames=frames, segments=segments, tcp_fin_seen=True)
    return bytes(data), sha256(data).hexdigest(), json.dumps(timing).encode()


def test_inventory_has_only_game_content_and_no_player_or_profile():
    msg = initial()
    inv = t.inventory(msg)
    assert inv["initial_bytes"] == len(b"private-initial")
    assert inv["initial_sha256"] == sha256(b"private-initial").hexdigest()
    assert inv["bands"] == 2
    assert [s["seat"] for s in inv["seats"]] == [1, 2, 3, 4]
    assert "private-" not in json.dumps(inv)


def test_summary_does_not_promote_data_to_gameplay():
    data, expected, ts = sample(initial())
    out = t.describe(data, expected, ts)
    assert out["recording_sha256"] == expected
    assert out["timings_sha256"] == sha256(ts).hexdigest()
    assert out["entries_by_seat"] == [2] * 4 and out["distinct_characters"] == 5
    assert out["unrecognised_entries"] == 0 and out["four_player"]
    assert out["initialization_ordinal"] == 2
    assert out["first_step_ordinal"] == 6
    assert out["board_status_between"] == out["retained_messages_between"] == 2
    assert out["initial_semantics"] == "opaque"
    assert not out["world_played"] and out["combat_rounds_verified"] == 0
    assert out["go_configurations"] == []
    assert "private-" not in json.dumps(out) and "char_" not in json.dumps(out)


def test_unrecognised_fields_are_counted_but_not_returned():
    out = t.describe(*sample(initial(bad_entry=True)))
    assert out["unrecognised_entries"] == 1
    assert out["distinct_characters"] == 4
    assert "private-" not in json.dumps(out)


@pytest.mark.parametrize("players", [0, 1, 2, 3, 5])
def test_wrong_seat_count(players):
    with pytest.raises(ValueError, match="expected_four_players"):
        t.describe(*sample(initial(players=players)))


def test_boundary_between_rosters_and_snapshot():
    with pytest.raises(ValueError, match="no_initial_snapshot"):
        t.inventory(initial(opaque=b""))
    with pytest.raises(ValueError, match="incomplete_initialization"):
        t.inventory(initial(opaque=b"")[:-1])
    with pytest.raises(ValueError, match="incomplete_initialization"):
        t.inventory(b"\xff\xff\x00")


def test_size_limit_and_type():
    for bad in (None, bytearray(b"foo"), bytes(2**20 + 1)):
        with pytest.raises(ValueError, match="invalid_initialization"):
            t.inventory(bad)


def test_wrong_recording_or_sidecar():
    raw, expected, ts = sample(initial())
    with pytest.raises(ValueError, match="recording_sha256_mismatch"):
        t.describe(raw, "f" * 64, ts)
    with pytest.raises(ValueError, match="timing_raw_bytes_required"):
        t.describe(raw, expected, json.loads(ts))
    wrong = json.loads(ts)
    wrong["frames"][1]["opcode"] = 301
    with pytest.raises(ValueError, match="timing_frame_mismatch"):
        t.describe(raw, expected, json.dumps(wrong).encode())


def test_missing_or_multiple_templates():
    with pytest.raises(ValueError, match="missing_step"):
        t.describe(*sample(initial(), (310,)))
    with pytest.raises(ValueError, match="initialization_count"):
        t.describe(*sample(initial(), (302, 300, 302)))


def retained_reader():
    data, expected, side = sample(initial())
    game = dict(pid=1, birth_filetime=15, in_copy=True, exit_code_hex="0x00000001")
    key = dict(run_id="private-run")
    plan = json.dumps(key).encode()
    bound = dict(**key, plan_sha256=sha256(plan).hexdigest())
    descendants = {"5": ["unmatched"]}
    check = dict(**bound, root=deepcopy(game), unresolved_descendants=descendants)
    route = dict(**bound, root=dict(pid=1, created="15"),
                 host_process_check_sha256=sha256(json.dumps(check).encode()).hexdigest())
    host = dict(**key, root=game, unresolved_descendants=descendants, forced_root_termination=True,
                process_shutdown=dict(reclamation_confirmed=False), process_start_coverage=dict(active_processes=0))
    lobby = dict(**bound, pid=1, created="15", lobby=dict(state="ready", elapsed_ms=634))
    inputs = [dict(op=300, bytes=list(initial())), dict(op=302, bytes=list(b"private-message"))]
    parsed = [dict(opcode=300, parsed=True, remaining=0),
              dict(opcode=302, parsed=False, stage="read", error="system error")]
    reader = dict(pid=1, rows=parsed, all_parsed=False, world_replay_executed=False)
    co = dict(**bound, root=deepcopy(game), reader_probe=deepcopy(reader), reader_failed_row=2,
              decoder_rows_complete=False, rounds=[], world_replay_executed=False, capture_outcome="not_started",
              error=dict(message="reader_row_failed_2"))
    docs = dict(zip(receipt.FILES, (key, route, host, check, lobby, inputs, reader, co)))
    return docs, data, expected, side


def read_result(docs, data):
    return receipt.failed_read(docs, data, sha256(json.dumps(docs["plan.json"]).encode()).hexdigest(),
                               sha256(json.dumps(docs["private/host-process-check.json"]).encode()).hexdigest())


def test_first_step_rejection_only():
    docs, data, _, _ = retained_reader()
    result = read_result(docs, data)
    assert result["decision"] == "no_go_direct_reader"
    assert result["confirmed"] == 1 and result["attempted"] == 2 and result["unattempted"] == 0
    assert result["recording_ordinal"] == 6 and result["reader_ordinal"] == 2
    assert result["forced"] and not result["reclaimed"]
    assert not result["eligible_for_next_game"] and not result["world_replay_executed"]
    assert "private-" not in json.dumps(result)


@pytest.mark.parametrize("which,field,value", [
    (1, "run_id", "other"), (2, "forced_root_termination", False),
    (2, "unresolved_descendants", {}), (4, "created", "9"), (4, "pid", True),
    (4, "plan_sha256", "changed"), (6, "all_parsed", True), (6, "pid", 99),
    (7, "world_replay_executed", True), (7, "rounds", [1]), (7, "reader_failed_row", 3),
])
def test_changed_or_conflicting_receipt(which, field, value):
    docs, data, _, _ = retained_reader()
    docs[receipt.FILES[which]][field] = value
    with pytest.raises(ValueError):
        read_result(docs, data)


@pytest.mark.parametrize("kind", ["short", "byte", "opcode", "bool", "reorder"])
def test_held_input_matches_the_exact_recording(kind):
    docs, data, _, _ = retained_reader()
    selected = docs["private-inputs/siege-frames.json"]
    if kind == "short":
        selected.pop()
    elif kind == "byte":
        selected[1]["bytes"][0] ^= 1
    elif kind == "opcode":
        selected[0]["op"] = 302
    elif kind == "bool":
        selected[0]["bytes"][0] = False
    else:
        selected.reverse()
    with pytest.raises(ValueError):
        read_result(docs, data)


def test_repeated_keys_rejected():
    with pytest.raises(ValueError, match="duplicate_receipt_field"):
        json.loads('{"pid":2,"pid":2}', object_pairs_hook=receipt.unique)


def test_local_audit_anchors_the_complete_input_set(tmp_path, monkeypatch):
    docs, data, expected, side = retained_reader()
    for name, doc in docs.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(json.dumps(doc).encode())
    service = tmp_path / "service.json"
    service.write_bytes(b"{}")
    _, anchor = receipt.manifest(tmp_path, service)
    recording = tmp_path / "sample.bin"
    timing = tmp_path / "timing.json"
    recording.write_bytes(data)
    timing.write_bytes(side)

    def fake_audit(root, pin, local):
        assert root == tmp_path and pin == docs["private/reader-lobby.json"]["plan_sha256"] and local == service
        return dict(service_cleanup_confirmed=True, service_exit_codes=dict(service=1, database=0),
                    service_remaining_listener_counts=dict(service=0, database=0), recorded_rounds=0, active_processes=0)

    monkeypatch.setattr(receipt.startup, "audit_run", fake_audit)
    args = recording, timing, expected, tmp_path, service, anchor
    result = receipt.audit(*args)
    assert result["go_configurations"] == [] and "private-" not in json.dumps(result)
    assert result["reading"]["confirmed"] == 1 and result["service_reclaimed"]
    service.write_bytes(b"{ }")
    with pytest.raises(ValueError, match="different_manifest"):
        receipt.audit(*args)
