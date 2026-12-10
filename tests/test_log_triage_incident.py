"""Symptom-first performance triage.

These tests pin the frontline contract: one player sentence resolves an event-
time window, a three-second frozen frame is separated from ordinary dips, and
the evidence names the part/line while admitting which cause it cannot prove.
"""
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL_DIR = ROOT / "tools" / "log_triage"


def _load(name):
    if str(TOOL_DIR) not in sys.path:
        sys.path.insert(0, str(TOOL_DIR))
    path = TOOL_DIR / (name + ".py")
    spec = importlib.util.spec_from_file_location("_incident_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


db = _load("db")
discovery = _load("discovery")
gui = _load("gui")
incident = _load("incident")
keeper = _load("keeper")
rules_mod = _load("rules")
tailer = _load("tailer")

T = 1796903683.0
RUN = "wpf-20261210-112951-486191-" + "3d" * 16
PID = 40272
CREATED = 134413944496437447


def iso(at):
    return datetime.fromtimestamp(float(at), tz=timezone.utc).isoformat(
        timespec="milliseconds")


def _record(kind, data):
    return {"kind": kind, "data": data}


def fps(at, value, *, part="p1", line=1):
    return tailer.make_row(
        json.dumps(_record("game_fps", {
            "status": "ok", "fps": value, "frame_count": value,
            "observed_at_utc": iso(at), "window_start_utc": iso(at - 1),
            "window_end_utc": iso(at), "duration_ms": 1000,
            "pid": PID, "process_created_filetime": CREATED,
        })).encode("utf-8"),
        run=RUN, part=part, line_no=line)


def sample(at, frame, *, round_no=10, paused=False, part="p1", line=1):
    return tailer.make_row(
        json.dumps(_record("lifecycle_observation", {
            "kind": "sample", "generation": 95,
            "sample": {"frame": frame, "observed_at": at, "paused": paused,
                       "autochess_context": {"round": round_no,
                                             "phase": "battle"}},
        })).encode("utf-8"),
        run=RUN, part=part, line_no=line)


def health(at, phase, *, age_ms=None, gap_ms=None, part="p1", line=1):
    return tailer.make_row(
        json.dumps(_record("capture_health", {
            "utc": iso(at), "phase": phase, "age_ms": age_ms,
            "gap_ms": gap_ms, "retry_count": 7, "code": "observer_retry",
            "generation": 95,
        })).encode("utf-8"),
        run=RUN, part=part, line_no=line)


def pressure(at, backlog, *, kind="native_capture_pressure", part="p1", line=1):
    return tailer.make_row(
        json.dumps(_record(kind, {
            "utc": iso(at),
            "async_capture": {"captured_prefix_lag_records": backlog,
                              "failure_code": 0, "pid": PID,
                              "process_created_filetime": CREATED},
        })).encode("utf-8"),
        run=RUN, part=part, line_no=line)


def header(at, *, part="p1", line=1):
    return tailer.make_row(
        json.dumps(_record("log_header", {
            "utc": iso(at), "source": "game_fps",
            "desktop_run_id": "desktop-run",
            "build": {"version": "1.0.0-rc.60",
                      "head": "117afdcd2b6acb3797940c858c807168f00e2ac8",
                      "protocol": 1, "frida": "17.26.1"},
        })).encode("utf-8"),
        run=RUN, part=part, line_no=line)


@pytest.fixture()
def incident_db(tmp_path):
    database = db.TriageDB(tmp_path / "t.db", raw_seconds=10 ** 9,
                           alert_bytes=4096, limit_bytes=10 ** 9)
    rows = [header(T - 600, line=1)]
    line = 2
    # Ordinary 60 FPS, one single-second dip, then the 3 s frozen frame.
    for offset in range(160, 164):
        rows.append(fps(T + offset, 60.0, line=line)); line += 1
    rows.append(fps(T + 160, 44.0, line=line)); line += 1
    for offset, value in ((164, 10.0), (165, 0.0), (166, 0.0), (167, 0.0),
                          (168, 33.0)):
        rows.append(fps(T + offset, value, line=line)); line += 1
    # The game frame does not advance for 3.7 s, fourteen samples.
    for index in range(14):
        rows.append(sample(T + 164.5 + index * 0.28, 1770, line=line))
        line += 1
    # Stale/recovered pair while the frames stand still.
    rows.append(health(T + 161, "stale", age_ms=2313, line=line)); line += 1
    rows.append(health(T + 163, "recovered", age_ms=1219, gap_ms=7718, line=line))
    line += 1
    rows.append(pressure(T + 170, 21844, line=line)); line += 1
    # The acceptance's largest backlog lives in native_performance_timing.
    rows.append(pressure(T + 171, 66604, kind="native_performance_timing",
                         line=line)); line += 1
    # Post-round tail: still low FPS after the last round sample.
    rows.append(fps(T + 185, 1.0, line=line)); line += 1
    # Round 11 starts far enough away that the tail clamp is tested.
    rows.append(sample(T + 400, 1800, round_no=11, line=line)); line += 1
    database.ingest(rows)
    yield database
    database.close()


# --------------------------------------------------------------- primitives

def test_parse_query_maps_player_words_and_round():
    parsed = incident.parse_query("第10回合卡顿，数据已过期，采集积压")
    assert parsed["rounds"] == [10]
    assert parsed["fps"] and parsed["health"] and parsed["pressure"]

    english = incident.parse_query("round 13 dropped frames")
    assert english["rounds"] == [13]
    assert english["fps"] is True

    # An unrecognised sentence shows the whole performance picture, not nothing.
    everything = incident.parse_query("帮我看看")
    assert everything["fps"] and everything["health"] and everything["pressure"]


def _window(samples, threshold=45.0):
    items = []
    for index, (at, value) in enumerate(samples, 1):
        items.append({"kind": "game_fps", "at": at, "id": index,
                      "part": "p", "line_no": index,
                      "data": {"status": "ok", "fps": value,
                               "duration_ms": 1000}})
    return incident.fps_windows(items, threshold)


def test_sustained_windows_exclude_single_normal_dips():
    windows = _window([(T, 44.0), (T + 20, 31.0), (T + 21, 29.0), (T + 22, 33.0),
                       (T + 40, 41.0), (T + 41, 42.0), (T + 42, 43.0)])
    assert [window["sustained"] for window in windows] == [False, True, False]
    assert windows[1]["seconds"] == 3
    assert windows[1]["below_30"] == 1


def test_a_zero_frame_second_is_immediately_sustained():
    windows = _window([(T, 0.0)])
    assert len(windows) == 1
    assert windows[0]["sustained"] is True
    assert windows[0]["zero"] is True


def test_acceptance_round15_eight_seconds_and_post_archive():
    # FPS lines 3053-3060 in the 117afdc acceptance: 8 s below 45, min 23.
    round15 = [47, 31, 33, 29, 33, 23, 33, 35, 42, 51]
    windows = _window([(T + index, value)
                       for index, value in enumerate(round15)])
    assert len(windows) == 1
    assert windows[0]["seconds"] == 8
    assert windows[0]["min_fps"] == 23
    assert windows[0]["sustained"] is True

    # FPS lines 3133-3140 after archive: 8 s below 30, min 1.
    after_archive = [3, 1, 1, 1, 15, 1, 8, 1, 35]
    windows = _window([(T + index, value)
                       for index, value in enumerate(after_archive)])
    assert len(windows) == 1
    assert windows[0]["below_30"] == 8
    assert windows[0]["min_fps"] == 1
    assert windows[0]["sustained"] is True


def test_health_pairs_and_frame_stalls():
    items = [
        {"kind": "capture_health", "at": 100.0, "id": 1,
         "data": {"phase": "stale", "age_ms": 2313}},
        {"kind": "capture_health", "at": 102.0, "id": 2,
         "data": {"phase": "recovered", "age_ms": 375, "gap_ms": 7718}},
    ]
    pairs = incident.health_pairs(items)
    assert len(pairs) == 1
    assert pairs[0]["gap_ms"] == 7718
    assert pairs[0]["stale_id"] == 1 and pairs[0]["recovered_id"] == 2

    samples = [
        {"kind": "lifecycle_observation", "at": 200.0 + index * 0.28, "id": index,
         "data": {"kind": "sample",
                  "sample": {"frame": 1770, "paused": False}, "generation": 59}}
        for index in range(14)
    ]
    stalls = incident.frame_stalls(samples)
    assert len(stalls) == 1
    assert stalls[0]["frame"] == 1770
    assert stalls[0]["samples"] == 14
    assert stalls[0]["duration_seconds"] == pytest.approx(3.64, abs=0.05)

    paused = [dict(item, data=dict(item["data"],
                                   sample={"frame": 1770, "paused": True}))
              for item in samples]
    assert incident.frame_stalls(paused) == []


def test_producer_low_fps_episode_is_used():
    items = [{
        "kind": "game_fps_low_episode", "at": T, "id": 1,
        "data": {"run": "r", "pid": 1, "process_created_filetime": 2,
                 "episode_start_seq": 3, "state": "end",
                 "window_start_utc": iso(T), "window_end_utc": iso(T + 12),
                 "minimum_fps": 18, "below_30": 3, "below_45": 9,
                 "reference_fps": 60, "worst_window_start_utc": iso(T + 4),
                 "worst_window_seq": 5, "worst_line": 6},
    }]
    episodes = incident.low_fps_episodes(items)
    assert len(episodes) == 1
    assert episodes[0]["minimum_fps"] == 18
    assert episodes[0]["below_30"] == 3
    assert episodes[0]["states"] == ["end"]
    assert episodes[0]["seconds"] == 12


def test_pressure_reads_both_native_record_kinds():
    items = [
        {"kind": "native_capture_pressure", "at": 1.0, "id": 1,
         "data": {"async_capture": {"captured_prefix_lag_records": 21844}}},
        {"kind": "native_performance_timing", "at": 2.0, "id": 2,
         "data": {"async_capture": {"captured_prefix_lag_records": 66604}}},
        {"kind": "game_fps", "at": 3.0, "id": 3,
         "data": {"async_capture": {"captured_prefix_lag_records": 99999}}},
    ]
    spikes = incident.pressure_spikes(items, 10000)
    assert [spike["backlog"] for spike in spikes] == [21844, 66604]


# ---------------------------------------------------------------- incident

def test_one_query_resolves_round_freeze_and_evidence(incident_db):
    result = incident.build_incident(incident_db, "第10回合 卡顿 数据已过期")

    assert result["window"]["source"] == "round"
    assert result["query"]["rounds"] == [10]
    summary = result["summary"]
    assert summary["verdict"] == "freeze"
    assert summary["confirmed_frame_stalls"] == 1
    assert summary["stale_pairs"] >= 1
    assert summary["max_gap_ms"] == 7718
    # 66,604 is only visible through native_performance_timing.
    assert summary["max_backlog"] == 66604

    frozen = [window for window in result["fps_windows"]
              if window["min_fps"] == 0.0]
    assert frozen and frozen[0]["seconds"] >= 3
    assert frozen[0]["sustained"] is True
    # The 44 FPS second stays an ordinary record, not a fault window.
    assert summary["transient_dips"] >= 1

    stall = result["frame_stalls"][0]
    assert stall["frame"] == 1770
    assert stall["fps_overlap"] is True
    assert stall["raw_ids"]

    # The post-round FPS sample is inside the 30 s tail, before round 11.
    assert result["window"]["until"] == pytest.approx(T + 168.22 + 30, abs=0.1)
    assert any(item["fps"] == 1.0 for item in result["timeline"])

    # Proven freeze, unproven blocking function.
    assert any("具体阻塞在哪个游戏函数" in gap for gap in result["gaps"])
    assert not any("FPS 下降时采样帧仍在推进" in gap for gap in result["gaps"])


def test_a_named_round_that_is_absent_does_not_answer_elsewhere(incident_db):
    result = incident.build_incident(incident_db, "第13回合 卡顿")
    assert result["summary"] is None
    assert result["window"] is None
    gap = result["gaps"][0]
    assert "第 13 回合" in gap
    assert "可用回合" in gap and "10" in gap and "11" in gap


def test_record_keeps_one_based_part_line(incident_db):
    rows = incident_db.event_range(T + 164, T + 165, kinds=["game_fps"],
                                   table="raw")
    item = rows[0]
    assert item["log_time"] == pytest.approx(T + 164, abs=1e-6)
    assert item["utc"] == iso(T + 164)
    # The row carries the original text and a verifiable hash.
    assert json.loads(item["text"])["kind"] == "game_fps"
    record = gui.build_record(incident_db, item["id"])
    assert record["verified"] is True
    assert record["line_no"] >= 1
    assert record["part_name"] == item["part"]


def test_event_time_of_prefers_the_record_clock():
    record = {
        "kind": "game_fps",
        "data": {"observed_at_utc": iso(T), "window_end_utc": iso(T + 1)},
    }
    assert db.event_time_of(record) == pytest.approx(T, abs=1e-6)
    metrics = db.metrics_of("native_performance_timing", {
        "async_capture": {"captured_prefix_lag_records": 66604,
                          "failure_code": 0}})
    assert metrics["backlog"] == 66604
    assert metrics["failure_code"] == 0


# ------------------------------------------------------------------- rules

def test_rule_accepts_a_kind_list_and_numeric_threshold(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"rules": [{
        "id": "pressure-high",
        "kind": ["native_capture_pressure", "native_performance_timing"],
        "before": 5, "after": 5, "cluster_seconds": 8,
        "where": [{"path": "data.async_capture.captured_prefix_lag_records",
                   "cmp": "gte", "value": 10000}],
    }]}, ensure_ascii=False), encoding="utf-8")
    rule = rules_mod.load_rules(path)[0]
    assert rule.matches({"kind": "native_performance_timing",
                         "data": {"async_capture":
                                  {"captured_prefix_lag_records": 66604}}})
    assert rule.matches({"kind": "native_capture_pressure",
                         "data": {"async_capture":
                                  {"captured_prefix_lag_records": 10000}}})
    assert not rule.matches({"kind": "game_fps",
                             "data": {"async_capture":
                                      {"captured_prefix_lag_records": 66604}}})
    assert rule.before == 5 and rule.after == 5
    assert rule.cluster_seconds == 8


def test_keeper_clusters_one_low_fps_episode(tmp_path):
    """A >=3 s low-FPS run becomes one window seed; an isolated dip is context."""
    database = db.TriageDB(tmp_path / "k.db", raw_seconds=10 ** 9)
    rules = rules_mod.load_rules(TOOL_DIR / "rules.json")
    rows = [fps(T, 20.0, line=1), fps(T + 1, 21.0, line=2),
            fps(T + 2, 22.0, line=3), fps(T + 20, 23.0, line=4)]
    inserted = database.ingest(rows)
    sink = keeper.RuleSink(database, rules, before=0, after=0)
    kept = sink(inserted)
    kept += sink.flush()
    assert kept == 4  # 3 s window: seed + 2 context; isolated dip: context
    seeds = database.connection.execute(
        "SELECT rule, note FROM kept WHERE seed = 1"
    ).fetchall()
    assert len(seeds) == 1
    assert seeds[0][0] == "game-fps-critical"
    assert "FPS 窗口 3 秒" in (seeds[0][1] or "")
    context = database.connection.execute(
        "SELECT COUNT(*) FROM kept WHERE kind = 'game_fps' AND seed = 0"
    ).fetchone()[0]
    assert context == 3
    database.close()


# ------------------------------------------------------------- live / GUI

def test_live_status_names_build_process_and_history(incident_db):
    status = gui.build_status(incident_db, {"database": str(incident_db.path)},
                              [], captures=[], watching=False, read_only=True)
    live = status["live"]
    assert live["build"]["version"] == "1.0.0-rc.60"
    assert live["build"]["head"].startswith("117afdcd")
    assert live["process"]["pid"] == PID
    assert live["records"] > 0
    assert live["last_event_utc"]
    assert status["read_only"] is True
    assert live["warning"]["code"] == "history"

    idle = gui.build_status(incident_db, {"database": str(incident_db.path)},
                            [], captures=[], watching=False)
    assert idle["read_only"] is False
    assert idle["live"]["warning"]["code"] == "not-watching"

    empty = db.TriageDB(incident_db.path.parent / "empty.db")
    status = gui.build_status(empty, {"database": str(empty.path)}, [])
    assert status["live"]["warning"]["code"] == "no-data"
    empty.close()


def test_default_roots_include_the_redirected_desktop(tmp_path, monkeypatch):
    desktop = tmp_path / "redirected-desktop"
    desktop.mkdir()
    monkeypatch.setattr(discovery, "shell_desktop", lambda: desktop)
    values = discovery._default_root_values()
    assert str(desktop) in values

    monkeypatch.setattr(discovery, "DEFAULT_ROOTS", (str(desktop), str(desktop)))
    roots = discovery.default_roots()
    assert roots == [desktop]
