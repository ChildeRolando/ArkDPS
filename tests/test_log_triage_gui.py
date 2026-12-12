"""The local web console: payload builders and the HTTP surface.

The frontend itself is not executed here. What is tested is the contract it
depends on: filters, pagination, the verdict/evidence decode, capture health,
static serving, and the one write action (mark resolved).
"""
import http.client
import importlib.util
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL_DIR = ROOT / "tools" / "log_triage"


def _load(name):
    if str(TOOL_DIR) not in sys.path:
        sys.path.insert(0, str(TOOL_DIR))
    path = TOOL_DIR / (name + ".py")
    spec = importlib.util.spec_from_file_location("_triage_" + name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


db = _load("db")
rules_mod = _load("rules")
gui = _load("gui")

RUN = "wpf-20261208-100000-000000-" + "ab" * 16


@pytest.fixture()
def triage(tmp_path):
    """Two rules, two judged seeds, and raw context rows around each."""
    database = db.TriageDB(tmp_path / "t.db", raw_seconds=10 ** 9,
                           alert_bytes=4096, limit_bytes=10 ** 9)
    rows = []
    for index in range(1, 9):
        record = {"kind": "lifecycle_observation",
                  "data": {"kind": "gap", "index": index, "pad": "x" * 400}}
        raw = json.dumps(record, ensure_ascii=False).encode("utf-8")
        rows.append({
            "sha": db.line_sha(raw), "run": "run-a", "part": "p1",
            "line_no": index, "kind": "lifecycle_observation",
            "signal": "lifecycle_observation read_unavailable gap index=%d" % index,
            "utc": "2026-12-08 10:00:0%d" % index, "raw": raw, "record": record,
        })
    database.ingest(rows)
    database.keep_ids([2], rule="battle-object-class-mismatch", before=1, after=1)
    database.keep_ids([6], rule="gap-without-readable-error", before=1, after=1)
    seed_ids = [row["id"] for row in database.connection.execute(
        "SELECT id FROM kept WHERE seed = 1 ORDER BY id")]
    database.annotate(seed_ids[0], {
        "tag": "root-cause", "keep": True, "before": 1, "after": 1,
        "reason": "固定相差一位", "cause": "战斗对象类不匹配",
        "confidence": 0.87, "evidence": ["tools/log_triage/rules.json"],
        "related_ids": [], "arm": "claude", "model": "opus",
        "elapsed_seconds": 42.5,
    })
    yield database, seed_ids
    database.close()


def uuid_run():
    return RUN


# ------------------------------------------------------------------ payloads

def test_build_seeds_filters_and_pagination(triage):
    database, seed_ids = triage
    everything = gui.build_seeds(database)
    assert everything["total"] == 2
    assert [item["id"] for item in everything["items"]] == sorted(seed_ids, reverse=True)
    assert everything["filters"]["tag"] == "all"

    judged = gui.build_seeds(database, tag="root-cause")
    assert judged["total"] == 1
    assert judged["items"][0]["id"] == seed_ids[0]

    pending = gui.build_seeds(database, tag="pending")
    assert pending["total"] == 1
    assert pending["items"][0]["id"] == seed_ids[1]

    by_rule = gui.build_seeds(database, rule="gap-without-readable-error")
    assert by_rule["total"] == 1
    assert by_rule["items"][0]["rule"] == "gap-without-readable-error"

    by_text = gui.build_seeds(database, query="index=6")
    assert by_text["total"] == 1

    first = gui.build_seeds(database, limit=1, offset=0)
    second = gui.build_seeds(database, limit=1, offset=1)
    assert first["total"] == second["total"] == 2
    assert [item["id"] for item in first["items"] + second["items"]] == \
        [item["id"] for item in everything["items"]]

    rules = {row["rule"]: row["n"] for row in everything["rules"]}
    assert rules == {"battle-object-class-mismatch": 1,
                     "gap-without-readable-error": 1}
    assert everything["tags"]["root-cause"] == 1


def test_build_seed_decodes_the_evidence_json(triage):
    database, seed_ids = triage
    payload = gui.build_seed(database, seed_ids[0], before=1, after=1)
    seed = payload["seed"]
    assert seed["rule"] == "battle-object-class-mismatch"
    assert seed["agent_tag"] == "root-cause"
    assert seed["agent_confidence"] == pytest.approx(0.87)
    assert payload["evidence"]["cause"] == "战斗对象类不匹配"
    assert "confidence" not in payload["evidence"]  # stored in its own column
    assert payload["evidence"]["evidence"] == ["tools/log_triage/rules.json"]
    assert payload["evidence"]["elapsed_seconds"] == pytest.approx(42.5)
    assert payload["context"]["source"] == "raw"
    assert payload["context"]["seed"] == seed_ids[0]
    assert len(payload["context"]["records"]) == 3
    assert any(record["is_seed"] for record in payload["context"]["records"])
    assert gui.build_seed(database, 999999) is None


def test_context_can_be_returned_untruncated(triage):
    database, seed_ids = triage
    payload = gui.build_seed(database, seed_ids[0], before=1, after=1, max_chars=0)
    text = payload["context"]["records"][0]["text"]
    assert "…（已截断）" not in text

    narrow = gui.build_seed(database, seed_ids[0], before=1, after=1, max_chars=10)
    assert narrow["context"]["records"][0]["text"].endswith("…（已截断）")


def test_build_status_reports_budget_seeds_and_agent(triage, tmp_path):
    database, seed_ids = triage
    captures = tmp_path / "captures"
    captures.mkdir()
    part = captures / (RUN + "-part-000001.jsonl")
    part.write_text("{}\n", encoding="utf-8")

    status = gui.build_status(database, {"database": str(database.path)}, [],
                              None, captures=[captures], watching=True,
                              started_at=time.monotonic() - 30)
    assert status["watching"] is True
    assert status["agent"] is None
    assert status["seeds"] == {"total": 2, "pending": 1, "excluded": 0, "resolved": 0}
    assert status["budget"]["kept_records"] == 6
    assert status["level"] == "ok"
    assert 0 <= status["percent"] < 100
    assert status["captures"][0]["parts"] == 1
    assert status["captures"][0]["fresh"] is True
    assert status["uptime_seconds"] >= 30

    database.mark([seed_ids[0]], True)
    status = gui.build_status(database, {"database": str(database.path)}, [])
    assert status["seeds"]["resolved"] == 1


def test_capture_health_marks_a_quiet_directory_stale(tmp_path):
    captures = tmp_path / "quiet"
    captures.mkdir()
    part = captures / ("wpf-20261208-100000-000000-" + "cd" * 16 + "-part-000001.jsonl")
    part.write_text("{}\n", encoding="utf-8")
    old = time.time() - 900
    import os
    os.utime(part, (old, old))

    entry = gui.capture_health([captures])[0]
    assert entry["parts"] == 1
    assert entry["fresh"] is False
    assert entry["age_seconds"] >= 800

    missing = gui.capture_health([tmp_path / "nope"])[0]
    assert missing["exists"] is False
    assert missing["parts"] == 0


def test_capture_health_includes_recent_fps_with_no_combat_journal(tmp_path):
    captures = tmp_path / "captures"
    fps = tmp_path / "performance" / "fps"
    fps.mkdir(parents=True)
    (fps / (RUN + "-part-000001.jsonl")).write_bytes(b"{}\n")
    for selection in (captures, fps):
        entry, = gui.capture_health([selection])
        assert entry["exists"] and entry["fresh"]
        assert (entry["parts"], entry["bytes"]) == (1, 3)
        assert not entry["streams"]["captures"]["exists"]
        assert entry["streams"]["fps"]["fresh"]
    captures.mkdir()
    import os
    old = captures / (RUN + "-part-000001.jsonl")
    old.write_bytes(b"{}\n")
    os.utime(old, (time.time() - 900,) * 2)
    entry, = gui.capture_health([captures])
    assert entry["fresh"] and entry["parts"] == 2
    assert entry["streams"]["captures"]["exists"]
    assert not entry["streams"]["captures"]["fresh"]
    assert entry["streams"]["fps"]["fresh"]


@pytest.mark.parametrize("watch", [True, False])
def test_gui_keeps_the_configured_root_if_only_fps_exists(tmp_path, monkeypatch, watch):
    captures = tmp_path / "captures"
    (tmp_path / "performance" / "fps").mkdir(parents=True)
    config = tmp_path / "config.json"
    config.write_text(json.dumps(dict(captures=[str(captures)], database="t.db")), encoding="utf-8")

    def check_runtime(host, port, runtime):
        assert runtime.captures == [str(captures)]
        assert runtime.watching is watch
        raise SystemExit("before starting HTTP")

    monkeypatch.setattr(gui, "bind", check_runtime)
    with pytest.raises(SystemExit, match="before starting HTTP"):
        gui.main(["--config", str(config)] + ([] if watch else ["--no-watch"]))


# -------------------------------------------------------------------- server

@pytest.fixture()
def console(triage):
    database, seed_ids = triage
    rules = rules_mod.load_rules(TOOL_DIR / "rules.json")
    runtime = gui.Runtime({"database": str(database.path)}, database, rules,
                          captures=[], tailer=None, analyser=None)
    server = gui.ConsoleServer(("127.0.0.1", 0), gui.ConsoleHandler, runtime)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield database, seed_ids, host, port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def request(host, port, path, *, method="GET", body=None):
    connection = http.client.HTTPConnection(host, port, timeout=10)
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode("utf-8")
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response.status, response.getheader("Content-Type") or "", data


def get_json(host, port, path):
    status, kind, data = request(host, port, path)
    assert status == 200, data
    assert "application/json" in kind
    return json.loads(data.decode("utf-8"))


def test_console_serves_the_page_and_static_files(console):
    _database, _seeds, host, port = console
    status, kind, data = request(host, port, "/")
    assert status == 200
    assert "text/html" in kind
    assert "日志分诊" in data.decode("utf-8")

    status, kind, data = request(host, port, "/static/app.js")
    assert status == 200
    assert "javascript" in kind
    assert b"'use strict'" in data

    status, kind, _data = request(host, port, "/static/app.css")
    assert status == 200
    assert "text/css" in kind


def test_console_rejects_static_path_traversal(console):
    _database, _seeds, host, port = console
    status, _kind, _data = request(host, port, "/static/../gui.py")
    assert status == 404


def test_open_fps_journal_growth_counts_as_activity_even_with_a_frozen_mtime(tmp_path):
    import os
    captures = tmp_path / 'captures'
    fps = tmp_path / 'performance' / 'fps'
    fps.mkdir(parents=True)
    part = fps / (RUN + '-part-000001.jsonl')
    activity = {}
    for size, now, fresh in [(1, 1000, False), (2, 1001, True), (2, 1002, True), (2, 1300, False)]:
        part.write_bytes(b'{}\n' * size)
        os.utime(part, (100, 100))
        info, = gui.capture_health([captures], now=now, activity=activity)
        assert info['streams']['fps']['fresh'] == fresh
        assert not info['streams']['captures']['fresh']


def test_console_status_and_seed_endpoints(console):
    _database, seed_ids, host, port = console
    status = get_json(host, port, "/api/status")
    assert status["watching"] is False
    assert status["seeds"]["total"] == 2
    assert status["agent"] is None
    assert "generated_at" in status

    listing = get_json(host, port, "/api/seeds?limit=10")
    assert listing["total"] == 2

    pending = get_json(host, port, "/api/seeds?tag=pending&limit=10")
    assert pending["total"] == 1

    detail = get_json(host, port, "/api/seeds/%d?before=1&after=1" % seed_ids[0])
    assert detail["seed"]["id"] == seed_ids[0]
    assert detail["seed"]["agent_confidence"] == pytest.approx(0.87)
    assert detail["evidence"]["cause"] == "战斗对象类不匹配"
    assert detail["context"]["source"] == "raw"

    status, _kind, _data = request(host, port, "/api/seeds/999999")
    assert status == 404

    status, _kind, _data = request(host, port, "/api/nowhere")
    assert status == 404

    rules = get_json(host, port, "/api/rules")
    assert any(rule["id"] == "battle-object-class-mismatch"
               for rule in rules["rules"])
    assert rules["rules"][0]["severity"]


@pytest.mark.parametrize("config_options", [[], ["--config"]])
def test_http_and_mcp_expose_same_session_frame_rate_evidence(console, tmp_path, config_options):
    from test_log_triage_low_fps import CAPTURE_RUN, DESKTOP_RUN, FPS_RUN, timestamp, window, write

    database, _, host, port = console
    captures = tmp_path / "captures"
    captures.mkdir()
    fps = tmp_path / "performance" / "fps"
    fps.mkdir(parents=True)
    write(captures / (CAPTURE_RUN + "-part-000001.jsonl"), [
        ("log_header", dict(source="desktop_capture", desktop_run_id=DESKTOP_RUN)),
        ("native_performance_timing", dict(utc=timestamp(2), detail="定时采样")),
    ])
    write(fps / (FPS_RUN + "-part-000001.jsonl"), [
        ("log_header", dict(source="game_fps", desktop_run_id=DESKTOP_RUN)),
        ("game_fps", window(1, 23)), ("game_fps", window(100, 15)),
    ])
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(dict(captures=[str(captures)], database=str(database.path),
                                           rules=str(TOOL_DIR / "rules.json"))), encoding="utf-8")
    cli = gui._cli
    tailer, _, _ = cli.build_tailer(cli.load_config(config_path), database)
    assert tailer.read_new()[0] == 5
    seeds = get_json(host, port, "/api/seeds?rule=low-fps")["items"]
    empty, hit = sorted(seeds, key=lambda item: item["id"], reverse=True)
    detail = get_json(host, port, f"/api/seeds/{hit['id']}")["context"]["related_capture"]
    assert (detail["status"], detail["desktop_run_id"]) == ("matched", DESKTOP_RUN)
    record, = detail["records"]
    assert record["verified"] and record["kind"] == "native_performance_timing"
    gap = get_json(host, port, f"/api/seeds/{empty['id']}")["context"]["related_capture"]
    assert gap["status"] == "no_capture_evidence" and gap["records"] == []

    message = dict(jsonrpc="2.0", id=1, method="tools/call",
                   params=dict(name="episode", arguments=dict(
                       id=hit["id"], before=0, after=0, max_text_bytes=16)))
    response = subprocess.run([sys.executable, "-B", str(TOOL_DIR / "mcp_server.py"),
                               *config_options, str(config_path)],
                              input=json.dumps(message).encode() + b"\n", capture_output=True,
                              check=True, timeout=15)
    episode = json.loads(json.loads(response.stdout)["result"]["content"][0]["text"])
    seed, = episode["records"]
    linked, = episode["related_capture"]["records"]
    assert seed["verified"] and seed["kind"] == "game_fps" and seed["truncated"]
    assert linked["verified"] and linked["sha256"] == record["sha256"]
    assert linked["truncated"] and len(linked["text"].encode()) <= 16


def test_console_marks_a_seed_resolved(console):
    database, seed_ids, host, port = console
    status, _kind, data = request(
        host, port, "/api/seeds/%d/resolved" % seed_ids[0],
        method="POST", body={"resolved": True})
    assert status == 200
    assert json.loads(data.decode("utf-8"))["changed"] == 1
    row = database.connection.execute(
        "SELECT resolved FROM kept WHERE id = ?", (seed_ids[0],)).fetchone()
    assert row["resolved"] == 1

    detail = get_json(host, port, "/api/seeds/%d" % seed_ids[0])
    assert detail["seed"]["resolved"] == 1


def test_console_requires_explicit_boolean_resolution(console):
    _database, seed_ids, host, port = console
    path = "/api/seeds/%d" % seed_ids[0]
    for body, code in ((None, 415), ({}, 400), ({"resolved": "false"}, 400)):
        status, _, _ = request(host, port, path + "/resolved", method="POST", body=body)
        assert status == code
    assert get_json(host, port, path)["seed"]["resolved"] == 0


def test_console_clamps_query_parameters(console):
    _database, _seeds, host, port = console
    listing = get_json(host, port, "/api/seeds?limit=99999&offset=-4")
    assert listing["filters"]["limit"] <= 1000
    assert listing["filters"]["offset"] == 0
