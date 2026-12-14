"""Drive broad splash roots through the real probe callbacks and v8 reader."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import MAX_FRAMES, MAX_TARGETS, atomic_hp_resolutions
from native_pc.pc_runtime_layout import PC_2801_LAYOUT
from test_atomic_hp_main_integration import ordinary


ROOT = Path(__file__).resolve().parents[1]
ROOT_HP = 144.70000061322935


def run_case(case, limit=None):
    args = [
        "node",
        "tests/event_probe_atomic_capacity_fixture.js",
        case,
        json.dumps(PC_2801_LAYOUT.event_layout()),
    ]
    if limit is not None:
        args.append(str(limit))
    result = subprocess.run(
        args, cwd=ROOT, text=True, capture_output=True, encoding="utf-8", timeout=60
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def root_commit(events):
    commit, = (event for event in events if event["kind"] == "atomic_hp_commit")
    return commit["proof"]["atomic_hp_commit"]


def check_splash(report, target_count):
    events = report["events"]
    hits = {event["sequence"]: event for event in events if event["kind"] == "damage_settlement"}
    hit_count = 1 + (target_count - 1) * 3
    settle = root_commit(events)
    assert report['mark']['atomic_hp_settlement_version'] == settle['version'] == 4
    assert report["mark"]["overflowed_transactions"] == 0
    assert report["mark"]["atomic_hp_pending_frames"] == 0
    assert len(hits) == len(settle["frames"]) == hit_count
    assert sum(event["kind"] == "enemy_finish" for event in events) == target_count
    assert settle["complete"] is True
    assert len(settle["targets"]) == target_count
    root, *children = settle["frames"]
    assert root["parent_frame_id"] == 0
    assert all(frame["parent_frame_id"] == root["frame_id"] for frame in children)
    root_seq = root["event_sequence"]
    assert hits[root_seq]["amount"] == 0
    assert hits[root_seq]["settlement_complete"] is False
    assert settle["targets"][root["target_index"]]["verified"] is True
    for index, target in enumerate(settle["targets"]):
        if index != root["target_index"]:
            assert target["verified"] is False
            assert target["hp_after"] is None
            assert target["total_hp_debit"] == pytest.approx(3)
            assert target["unattributed_hp_debit"] == target["unbound_hp_debit"] == 0
    before = deepcopy(events)
    resolved = atomic_hp_resolutions(events, 8, 4)
    assert resolved.keys() == hits.keys()
    assert resolved.pop(root_seq) == pytest.approx(ROOT_HP)
    assert resolved == {frame["event_sequence"]: 1 for frame in children}
    intervals = {interval["frame_id"]: interval for interval in settle["intervals"]}
    assert intervals.keys() == {frame["frame_id"] for frame in children}
    for offset, frame in enumerate(children):
        interval = intervals[frame["frame_id"]]
        hp_before = 3 - offset % 3
        assert interval["version"] == 2
        assert interval["hp_before"] == hp_before
        assert interval["hp_after"] == hp_before - 1
        assert interval["hp_debit"] == 1
        assert interval["zero_child_frame_ids"] == []
        assert (interval["finish_sequence"] is not None) is (hp_before == 1)
    assert events == before
    return hits, root_seq


@pytest.fixture(scope="module")
def owned_splash():
    return run_case("owned_splash")


def test_owned_ls4_shape_adopts_each_independent_cross_target_call(owned_splash):
    hits, root_seq = check_splash(owned_splash, 24)
    replay = owned_splash["replay"]
    assert replay["late_live_reads"] == 0
    assert all(replay["complete"])
    assert owned_splash["droppedContext"] == 0
    assert len(owned_splash["notes"]) == len(hits)
    assert {note["ledger"]["hp_issue"] for note in owned_splash["notes"]} == {
        None, "closing_hp_unavailable"
    }
    assert owned_splash["publication"] == {
        "canonical": True,
        "stable": True,
        "acknowledged": owned_splash["mark"]["sequence"],
        "retainedEvents": 0,
        "retainedContext": 0,
    }

    # Exercise the ordinary consumer against this same producer receipt, with
    # the ordinary transport envelope and roster supplied by the parity fixture.
    report = dict(owned_splash, batch=owned_splash["mark"])
    _, observer, capture, _ = ordinary(report, "native_pc")
    sample = capture.sample()
    row = sample["rows"][hits[root_seq]["source"]]["settled_damage"]
    assert row["observed_hits"] == len(hits)
    assert row["known_hp_damage"] == pytest.approx(
        ROOT_HP + len(hits) - 1
    )
    assert observer.acknowledged == owned_splash["mark"]["sequence"]


@pytest.mark.parametrize("target_count", [1024, MAX_TARGETS])
def test_large_roots_retain_every_business_receipt_with_bounded_diagnostics(target_count):
    report = run_case("large_splash", target_count)
    hits, root_seq = check_splash(report, target_count)
    assert all("native_autochess_scope" not in e for e in report["events"])
    assert len(report["notes"]) == 256
    assert report["droppedContext"] == len(hits) - len(report["notes"])
    root_note = next(note for note in report["notes"] if note["event_sequence"] == root_seq)
    assert root_note["hp_verified"] is True


@pytest.mark.parametrize(
    "case, limit, cause",
    [
        ("main_targets", MAX_TARGETS, "target_capacity"),
        ("main_frames", MAX_FRAMES, "frame_capacity"),
    ],
)
def test_v8_roots_beyond_capacity_keep_legacy_amounts(case, limit, cause):
    report = run_case(case, limit)
    events = report["events"]
    settle = root_commit(events)
    assert report["mark"]["overflowed_transactions"] == 1
    assert report["mark"]["atomic_hp_pending_frames"] == 0
    bound_field = "targets" if cause == "target_capacity" else "frames"
    assert len(settle[bound_field]) == limit
    assert settle["complete"] is False
    assert all(not target["verified"] for target in settle["targets"])
    assert any(
        event["kind"] == "damage_settlement" and "atomic_hp_pending" not in event["proof"]
        for event in events
    )
    assert report['mark']['atomic_hp_settlement_version'] == settle['version'] == 4
    resolved = atomic_hp_resolutions(events, 8, 4)
    assert resolved
    assert all(value is None for value in resolved.values())
    assert {note["ledger"]["transaction_incomplete_cause"] for note in report["notes"]} == {
        cause
    }


@pytest.mark.parametrize(
    "case, cause, retained_notes",
    [("shadow_targets", "target_capacity", 16), ("shadow_frames", "frame_capacity", 64)],
)
def test_shadow_only_capture_keeps_the_previous_capacity(case, cause, retained_notes):
    report = run_case(case)
    assert report["mark"]["overflowed_transactions"] == 1
    assert all(event["kind"] != "atomic_hp_commit" for event in report["events"])
    assert len(report["notes"]) == retained_notes
    assert all(note["hp_verified"] is False for note in report["notes"])
    assert {note["ledger"]["transaction_incomplete_cause"] for note in report["notes"]} == {
        cause
    }
