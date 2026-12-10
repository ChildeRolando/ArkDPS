"""Episode and issue collections: independent links over the same seeds.

An episode is a 卫戍 大局 (capture feed within a desktop session); an issue is
the mechanism the agent identified. A seed belongs to one of each, but the two
partitions are independent: an issue can span episodes and an episode can hold
several issues.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL_DIR = ROOT / "tools" / "log_triage"
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import db as triage_db
import tailer

RUN = "wpf-20260101-000000-000001-" + "ab" * 16


def _record(kind, data):
    return {"kind": kind, "data": data}


def _gap(feed, generation, actual, expected, *, observed=None):
    data = {
        "feed": feed,
        "generation": generation,
        "kind": "gap",
        "reason": "read_unavailable",
        "read_error": {
            "type": "SnapshotGap",
            "message": "PC 采样暂不可用（battle_object_class_mismatch）",
            "diagnostic": {
                "actual_class": actual,
                "expected_class": expected,
                "state": 2,
            },
        },
    }
    return _record("lifecycle_observation", data)


def _sample(feed, generation, observed):
    return _record("lifecycle_observation", {
        "feed": feed,
        "generation": generation,
        "kind": "preparing",
        "sample": {"session": "%s:%s" % (feed, generation),
                   "frame": 1, "observed_at": observed},
    })


def _round_sample(feed, generation, observed, round_no, phase, stage=None):
    sample = {"session": "%s:%s" % (feed, generation),
              "frame": 1, "observed_at": observed,
              "autochess_context": {"phase_name": phase, "round": round_no},
              "native_window_guard": {"battle_serial": round_no}}
    if stage:
        sample["battle_metadata"] = {"stage_id": stage}
    return _record("lifecycle_observation", {
        "feed": feed, "generation": generation, "kind": "sample",
        "sample": sample,
    })


def _fps(observed, value):
    return _record("game_fps", {
        "status": "ok", "fps": value, "frame_count": value,
        "duration_ms": 1000, "observed_at_utc": observed,
    })


def _ingest(database, records):
    rows = []
    for index, record in enumerate(records, start=1):
        raw = json.dumps(record, ensure_ascii=False).encode("utf-8")
        row = tailer.make_row(raw, run=RUN, part="part-000001.jsonl",
                              line_no=index)
        assert row is not None
        rows.append(row)
    inserted = database.ingest(rows)
    return {raw_id: row for raw_id, row in inserted}


def _keep(database, raw_id, rule, *, before=0, after=0):
    database.keep_ids([raw_id], rule=rule, before=before, after=after,
                      labels={raw_id: (rule, None)})
    return database.connection.execute(
        "SELECT id FROM kept WHERE sha = "
        "(SELECT sha FROM raw WHERE id = ?)", (raw_id,)).fetchone()["id"]


def _annotate(database, seed_id, tag, *, cause="", related=None):
    database.annotate(seed_id, {
        "tag": tag, "keep": True, "before": 200, "after": 40,
        "reason": "test", "arm": "test", "confidence": 0.8,
        "cause": cause, "related_ids": related or [],
        "evidence": [{"source": "test", "note": "fixture"}],
    })


@pytest.fixture()
def database(tmp_path):
    store = triage_db.TriageDB(tmp_path / "triage.db", raw_seconds=10 ** 9,
                               alert_bytes=4096, limit_bytes=10 ** 9)
    yield store
    store.close()


def test_schema_has_the_two_collection_links(database):
    kept = {row["name"] for row in database.connection.execute(
        "PRAGMA table_info(kept)")}
    assert {"feed", "generation", "episode_id", "issue_id"} <= kept
    tables = {row["name"] for row in database.connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"episode", "issue"} <= tables


def test_one_issue_spans_two_episodes(database):
    inserted = _ingest(database, [
        _gap("feedA", 1, 105, 104),
        _gap("feedB", 1, 1001, 1000),
    ])
    first = _keep(database, next(iter(inserted)), "battle-object-class-mismatch")
    second = _keep(database, list(inserted)[1], "battle-object-class-mismatch")
    _annotate(database, first, "root-cause", cause="expected|1",
              related=[first, second])

    result = database.derive_groups()
    assert result["episodes"] == 2
    assert result["issues"] == 1
    episodes = database.episodes()["items"]
    assert {item["feed"] for item in episodes} == {"feedA", "feedB"}
    issue = database.issues()["items"][0]
    assert issue["seed_count"] == 2
    assert issue["episode_count"] == 2
    assert issue["judged_count"] == 1
    assert issue["pending_count"] == 1
    assert issue["severity"] == "root-cause"
    assert json.loads(issue["signature"])["delta"] == 1


def test_same_episode_can_hold_two_independent_issues(database):
    inserted = _ingest(database, [
        _gap("feedA", 1, 105, 104),
        _gap("feedA", 2, 107, 104),
    ])
    first = _keep(database, next(iter(inserted)), "battle-object-class-mismatch")
    second = _keep(database, list(inserted)[1], "battle-object-class-mismatch")
    _annotate(database, first, "signal", cause="delta one")
    _annotate(database, second, "signal", cause="delta three")

    result = database.derive_groups()
    assert result["episodes"] == 1
    assert result["issues"] == 2
    deltas = {json.loads(item["signature"])["delta"]
              for item in database.issues()["items"]}
    assert deltas == {1, 3}
    assert database.issues()["items"][0]["episode_count"] == 1


def test_related_ids_do_not_merge_across_families(database):
    inserted = _ingest(database, [
        _gap("feedA", 1, 105, 104),
        _record("native_capture_pressure", {
            "phase": "steady", "generation": 1,
            "async_capture": {"failure_code": 0,
                              "captured_prefix_lag_records": 21000}}),
    ])
    class_seed = _keep(database, next(iter(inserted)),
                       "battle-object-class-mismatch")
    pressure_seed = _keep(database, list(inserted)[1],
                          "capture-pressure-high")
    _annotate(database, class_seed, "root-cause", cause="class tag",
              related=[class_seed, pressure_seed])

    database.derive_groups()
    issues = database.issues()["items"]
    assert len(issues) == 2
    by_rule = {item["rule"]: item for item in issues}
    assert by_rule["battle-object-class-mismatch"]["seed_count"] == 1
    assert by_rule["capture-pressure-high"]["seed_count"] == 1
    assert by_rule["capture-pressure-high"]["severity"] == "pending"


def test_fps_windows_are_segmented_not_one_seed_per_second(database):
    records = []
    for second, fps in ((0, 10), (1, 0), (2, 12), (3, 60),
                        (10, 8), (11, 9)):
        records.append(_record("game_fps", {
            "status": "ok", "fps": fps, "frame_count": fps,
            "duration_ms": 1000,
            "observed_at_utc": "2026-01-01T00:00:%02d+00:00" % second,
        }))
    inserted = _ingest(database, records)
    for raw_id, record in inserted.items():
        if record['kind'] == 'game_fps' and record['fps'] <= 30:
            _keep(database, raw_id, "game-fps-critical")

    result = database.merge_fps_windows(min_seconds=3, gap_seconds=2.5)
    assert result == {"windows": 1, "demoted": 4}
    seed_count = database.connection.execute(
        "SELECT COUNT(*) FROM kept WHERE rule = 'game-fps-critical' AND seed = 1"
    ).fetchone()[0]
    context_count = database.connection.execute(
        "SELECT COUNT(*) FROM kept WHERE rule = 'game-fps-critical' AND seed = 0"
    ).fetchone()[0]
    assert seed_count == 1
    assert context_count == 4
    note = database.connection.execute(
        "SELECT note FROM kept WHERE rule = 'game-fps-critical' AND seed = 1"
    ).fetchone()['note']
    assert "FPS 窗口 3 秒" in note
    assert "含零帧" in note


def test_health_stale_and_recovered_share_an_issue(database):
    inserted = _ingest(database, [
        _record("capture_health", {
            "phase": "stale", "generation": 9, "age_ms": 2100,
            "utc": "2026-01-01T00:00:01+00:00"}),
        _record("capture_health", {
            "phase": "recovered", "generation": 9, "age_ms": 400,
            "gap_ms": 3000, "utc": "2026-01-01T00:00:02+00:00"}),
    ])
    stale = _keep(database, next(iter(inserted)), "capture-health-stale")
    recovered = _keep(database, list(inserted)[1], "capture-health-recovered")
    _annotate(database, recovered, "noise", cause="自愈")

    database.derive_groups()
    issues = database.issues()["items"]
    assert len(issues) == 1
    assert issues[0]["seed_count"] == 2
    assert issues[0]["severity"] == "noise"
    episode_id = database.seed_groups(stale)["episode"]["id"]
    detail = database.episode_detail(episode_id)
    assert len(detail["seeds"]) == 2
    assert {item["rule"] for item in detail["issues"]} == {"capture-health"}


def test_fps_seed_uses_the_feed_event_window(database):
    inserted = _ingest(database, [
        _sample("feedA", 1, 1767225600.0),
        _record("game_fps", {
            "status": "ok", "fps": 8, "frame_count": 8,
            "duration_ms": 1000,
            "observed_at_utc": "2026-01-01T00:00:05+00:00"}),
        _record("game_fps", {
            "status": "ok", "fps": 9, "frame_count": 9,
            "duration_ms": 1000,
            "observed_at_utc": "2026-01-01T00:00:06+00:00"}),
        _record("game_fps", {
            "status": "ok", "fps": 10, "frame_count": 10,
            "duration_ms": 1000,
            "observed_at_utc": "2026-01-01T00:00:07+00:00"}),
    ])
    fps_raw = list(inserted)[1:]
    for raw_id in fps_raw:
        _keep(database, raw_id, "game-fps-critical", before=1, after=0)

    database.derive_groups()
    representative = database.connection.execute(
        "SELECT id FROM kept WHERE rule = 'game-fps-critical' AND seed = 1"
    ).fetchone()['id']
    groups = database.seed_groups(representative)
    assert groups["episode"]["feed"] == "feedA"
    issue = groups["issue"]
    assert issue["rule"] == "game-fps-critical"
    assert issue["severity"] == "pending"


def test_derive_is_idempotent(database):
    inserted = _ingest(database, [
        _gap("feedA", 1, 105, 104),
        _gap("feedA", 2, 107, 104),
    ])
    first = _keep(database, next(iter(inserted)), "battle-object-class-mismatch")
    second = _keep(database, list(inserted)[1], "battle-object-class-mismatch")
    _annotate(database, first, "root-cause", cause="delta one",
              related=[first, second])

    database.derive_groups()
    before = {
        "episodes": [item["id"] for item in database.episodes()["items"]],
        "issues": [item["id"] for item in database.issues()["items"]],
        "links": [tuple(row) for row in database.connection.execute(
            "SELECT id, episode_id, issue_id FROM kept WHERE seed = 1 ORDER BY id")],
    }
    database.derive_groups()
    after = {
        "episodes": [item["id"] for item in database.episodes()["items"]],
        "issues": [item["id"] for item in database.issues()["items"]],
        "links": [tuple(row) for row in database.connection.execute(
            "SELECT id, episode_id, issue_id FROM kept WHERE seed = 1 ORDER BY id")],
    }
    assert before == after


def test_episode_splits_into_games_by_round_and_mode(database):
    base = "2026-01-01T00:01:%02d+00:00"
    inserted = _ingest(database, [
        _round_sample("feedA", 1, 1767225600.0, 1, "BATTLE"),
        _gap("feedA", 1, 105, 104),
        _round_sample("feedA", 1, 1767225660.0, 2, "HELP_BATTLE"),
        _gap("feedA", 1, 107, 104),
        _fps(base % 62, 8),
    ])
    raw_ids = list(inserted)
    first = _keep(database, raw_ids[1], "battle-object-class-mismatch",
                  before=1)
    second = _keep(database, raw_ids[3], "battle-object-class-mismatch",
                   before=1)
    fps_seed = _keep(database, raw_ids[4], "game-fps-critical")

    result = database.derive_groups()
    assert result["episodes"] == 1
    assert result["games"] == 2
    episode = database.episodes()["items"][0]
    detail = database.episode_detail(episode["id"])
    games = {item["label"]: item for item in detail["games"]}
    assert set(games) == {"D1", "A2"}
    assert games["D1"]["seed_count"] == 1
    assert set(games["D1"]["seeds"]) == {first}
    assert games["A2"]["seed_count"] == 2
    assert set(games["A2"]["seeds"]) == {second, fps_seed}
    assert games["D1"]["mode"] == "D" and games["D1"]["round"] == 1
    assert games["A2"]["mode"] == "A" and games["A2"]["round"] == 2
    assert games["D1"]["episode_id"] == episode["id"]

    groups = database.seed_groups(fps_seed)
    assert (groups["game"]["mode"], groups["game"]["round"]) == ("A", 2)
    game_detail = database.game_detail(groups["game"]["id"])
    assert game_detail["game"]["seed_count"] == 2
    assert len(game_detail["seeds"]) == 2
    assert game_detail["episode"]["id"] == episode["id"]


def test_fps_only_episode_gets_one_unlocated_game(database):
    inserted = _ingest(database, [
        _fps("2026-01-01T00:00:01+00:00", 8),
        _fps("2026-01-01T00:00:02+00:00", 9),
        _fps("2026-01-01T00:00:03+00:00", 10),
    ])
    for raw_id in inserted:
        _keep(database, raw_id, "game-fps-critical")

    result = database.derive_groups()
    assert result["episodes"] == 1
    assert result["games"] == 1
    detail = database.episode_detail(database.episodes()["items"][0]["id"])
    game = detail["games"][0]
    assert game["serial"] is None
    assert game["label"] == "game 未定位"
    assert game["seed_count"] == 3


def test_round_reset_starts_a_new_episode(database):
    inserted = _ingest(database, [
        _round_sample("feedA", 1, 1767225600.0, 1, "BATTLE"),
        _round_sample("feedA", 1, 1767225660.0, 2, "BATTLE"),
        _round_sample("feedA", 1, 1767225720.0, 1, "BATTLE"),
    ])
    raw_ids = list(inserted)
    seeds = [_keep(database, raw_id, "lifecycle-entered-gap")
             for raw_id in raw_ids]

    result = database.derive_groups()
    assert result["episodes"] == 2
    assert result["games"] == 3
    episodes = database.episodes()["items"]
    assert len({episode["label"] for episode in episodes}) == 2
    details = [database.episode_detail(episode["id"]) for episode in episodes]
    labels = sorted(game["label"] for detail in details
                    for game in detail["games"])
    assert labels == ["D1", "D1", "D2"]
    for detail in details:
        game_labels = [game["label"] for game in detail["games"]]
        assert len(set(game_labels)) == len(game_labels)
    members = [seed for detail in details for game in detail["games"]
               for seed in game["seeds"]]
    assert sorted(members) == sorted(seeds)


def test_feed_spanning_two_runs_becomes_two_episodes(database):
    stage_a = "Activities/ACT3AUTOCHESS/level_act3autochess_m03"
    stage_b = "Activities/ACT3AUTOCHESS/level_act3autochess_m10"
    inserted = _ingest(database, [
        _round_sample("feedA", 1, 1767225600.0, 15, "BOSS_BATTLE", stage_a),
        _gap("feedA", 1, 105, 104),
        _round_sample("feedA", 1, 1767226200.0, 1, "BATTLE", stage_b),
        _gap("feedA", 1, 107, 104),
    ])
    raw_ids = list(inserted)
    first = _keep(database, raw_ids[1], "battle-object-class-mismatch")
    second = _keep(database, raw_ids[3], "battle-object-class-mismatch")

    result = database.derive_groups()
    assert result["episodes"] == 2
    episodes = {episode["stage"]: episode
                for episode in database.episodes()["items"]}
    assert set(episodes) == {stage_a, stage_b}
    assert episodes[stage_a]["seed_count"] == 1
    assert episodes[stage_b]["seed_count"] == 1
    assert database.seed_groups(first)["episode"]["id"] == episodes[stage_a]["id"]
    assert database.seed_groups(second)["episode"]["id"] == episodes[stage_b]["id"]
    labels_a = [game["label"] for game in
                database.episode_detail(episodes[stage_a]["id"])["games"]]
    labels_b = [game["label"] for game in
                database.episode_detail(episodes[stage_b]["id"])["games"]]
    assert labels_a == ["D15"]
    assert labels_b == ["D1"]
    # the same 局号 may repeat across episodes, never inside one episode
    assert len(set(labels_a)) == len(labels_a)
    assert len(set(labels_b)) == len(labels_b)
