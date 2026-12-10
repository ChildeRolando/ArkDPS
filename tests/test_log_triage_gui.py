"""The local web console: payload builders and the HTTP surface.

The frontend itself is not executed here. What is tested is the contract it
depends on: filters, pagination, the verdict/evidence decode, capture health,
static serving, and the one write action (mark resolved).
"""
import http.client
import importlib.util
import json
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


def test_episode_and_issue_collections_are_independent(triage):
    database, seed_ids = triage
    episodes = gui.build_episodes(database)
    assert episodes["total"] == 1
    episode = episodes["items"][0]
    assert episode["seed_count"] == 2
    assert isinstance(episode["tags"], dict)

    issues = gui.build_issues(database)
    assert issues["total"] == 2
    by_rule = {item["rule"]: item for item in issues["items"]}
    assert by_rule["battle-object-class-mismatch"]["seed_count"] == 1
    assert by_rule["gap-without-readable-error"]["seed_count"] == 1

    detail = gui.build_episode(database, episode["id"])
    assert detail is not None
    assert {item["id"] for item in detail["seeds"]} == set(seed_ids)
    assert {item["rule"] for item in detail["issues"]} == {
        "battle-object-class-mismatch", "gap-without-readable-error"}
    assert len(detail["games"]) == 1
    game = detail["games"][0]
    assert game["label"] == "game 未定位"
    assert game["seed_count"] == 2
    assert {seed["id"] for seed in detail["seeds"] if seed["game_id"] == game["id"]} \
        == set(seed_ids)
    game_payload = gui.build_game(database, game["id"])
    assert game_payload is not None
    assert {item["id"] for item in game_payload["seeds"]} == set(seed_ids)
    assert game_payload["episode"]["id"] == episode["id"]

    issue_id = by_rule["battle-object-class-mismatch"]["id"]
    issue_detail = gui.build_issue(database, issue_id)
    assert issue_detail is not None
    assert [item["id"] for item in issue_detail["seeds"]] == [seed_ids[0]]
    assert issue_detail["issue"]["episode_count"] == 1

    seed_payload = gui.build_seed(database, seed_ids[0], before=1, after=1)
    assert seed_payload["groups"]["episode"]["id"] == episode["id"]
    assert seed_payload["groups"]["issue"]["id"] == issue_id
    assert seed_payload["groups"]["game"]["id"] == game["id"]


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
    assert status["groups"] == {"episodes": 1, "games": 1, "issues": 2}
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


def test_console_clamps_query_parameters(console):
    _database, _seeds, host, port = console
    listing = get_json(host, port, "/api/seeds?limit=99999&offset=-4")
    assert listing["filters"]["limit"] <= 1000
    assert listing["filters"]["offset"] == 0


@pytest.fixture()
def incident_console(tmp_path):
    """A tiny round-10 low-FPS run for the symptom and raw-record endpoints."""
    from datetime import datetime, timezone
    from urllib.parse import quote

    def stamp(at):
        return datetime.fromtimestamp(at, tz=timezone.utc).isoformat(
            timespec="milliseconds")

    base = 1796903683.0
    run = "wpf-20261208-100000-000000-" + "ef" * 16

    def row(kind, data, at, line):
        record = {"kind": kind, "data": data}
        raw = json.dumps(record, ensure_ascii=False).encode("utf-8")
        return {
            "sha": db.line_sha(raw), "run": run, "part": "p1",
            "line_no": line, "kind": kind, "signal": kind,
            "utc": stamp(at), "log_time": at, "raw": raw, "record": record,
        }

    records = [
        row("log_header", {
            "utc": stamp(base - 100), "source": "game_fps",
            "build": {"version": "1.0.0-rc.60",
                      "head": "117afdcd2b6acb3797940c858c807168f00e2ac8"},
        }, base - 100, 1),
        row("lifecycle_observation", {
            "kind": "sample", "generation": 95,
            "sample": {"frame": 1000, "observed_at": base, "paused": False,
                       "autochess_context": {"round": 10}},
        }, base, 2),
    ]
    line = 3
    for offset, fps in ((10, 60.0), (20, 20.0), (21, 20.0), (22, 20.0)):
        records.append(row("game_fps", {
            "status": "ok", "fps": fps, "observed_at_utc": stamp(base + offset),
            "duration_ms": 1000, "pid": 40272,
            "process_created_filetime": 134413944496437447,
        }, base + offset, line))
        line += 1
    records.append(row("lifecycle_observation", {
        "kind": "sample", "generation": 95,
        "sample": {"frame": 1100, "observed_at": base + 30, "paused": False,
                   "autochess_context": {"round": 10}},
    }, base + 30, line))
    records[1]["round"] = 10
    records[-1]["round"] = 10

    database = db.TriageDB(tmp_path / "incident.db", raw_seconds=10 ** 9)
    database.ingest(records)
    runtime = gui.Runtime({"database": str(database.path)}, database, [],
                          captures=[], tailer=None, analyser=None)
    runtime.allow_watch = False
    server = gui.ConsoleServer(("127.0.0.1", 0), gui.ConsoleHandler, runtime)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield database, host, port, base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        database.close()


def test_console_incident_and_raw_record(incident_console):
    from urllib.parse import quote
    _database, host, port, _base = incident_console

    incident = get_json(host, port,
                        "/api/incident?q=" + quote("第10回合 低帧"))
    assert incident["summary"]["verdict"] == "low-fps"
    assert incident["summary"]["low_fps_windows"] == 1
    assert incident["window"]["source"] == "round"
    sustained = [item for item in incident["fps_windows"] if item["sustained"]]
    assert sustained and sustained[0]["seconds"] == 3
    record_id = sustained[0]["raw_ids"][0]

    record = get_json(host, port, "/api/records/%d?table=raw" % record_id)
    assert record["kind"] == "game_fps"
    assert record["verified"] is True
    assert record["line_no"] >= 1
    assert json.loads(record["text"])["data"]["fps"] == 20.0

    status = get_json(host, port, "/api/status")
    assert status["live"]["build"]["version"] == "1.0.0-rc.60"
    assert status["live"]["warning"]["code"] == "history"

    status, _kind, _data = request(host, port, "/api/records/999999")
    assert status == 404
    status, _kind, _data = request(host, port, "/api/records/1?table=nope")
    assert status == 200  # unknown table falls back to raw, not an error path


def test_discovery_payload_shows_configured_and_extras(tmp_path, monkeypatch):
    discovered = tmp_path / "build-a" / "captures"
    configured = tmp_path / "build-b" / "captures"
    discovered.mkdir(parents=True)
    configured.mkdir(parents=True)

    def fake_discover(roots, *, budget_seconds=8.0, truncated_roots=None, **_):
        return ([{
            "path": str(discovered), "build": "build-a", "bytes": 100,
            "parts": 2, "runs": ["run-a"], "newest": "part-1",
            "last_write": time.time() - 60,
        }], False)

    monkeypatch.setattr(gui._discovery, "discover", fake_discover)
    payload = gui.discovery_payload(
        {"discover_roots": [str(tmp_path)], "discover_seconds": 1.0},
        [str(configured)])

    by_path = {item["path"]: item for item in payload["items"]}
    assert by_path[str(discovered)]["discovered"] is True
    assert by_path[str(discovered)]["configured"] is False
    assert by_path[str(configured)]["configured"] is True
    assert by_path[str(configured)]["discovered"] is False
    assert payload["configured"] == [str(configured)]
    assert payload["roots"] == [str(tmp_path)]


def test_runtime_set_captures_persists_and_restarts(tmp_path):
    config_path = tmp_path / "triage.config.json"
    config_path.write_text(json.dumps({"captures": [], "keep": 1}),
                           encoding="utf-8")
    chosen = tmp_path / "captures"
    chosen.mkdir()
    database = db.TriageDB(tmp_path / "t.db", raw_seconds=10 ** 9)
    runtime = gui.Runtime({"_path": str(config_path), "captures": []},
                          database, [], captures=[], tailer=None)
    runtime.allow_watch = True
    calls = []
    runtime.stop_watching = lambda: calls.append(("stop",))
    runtime.start_watching = lambda paths: calls.append(("start", list(paths)))

    clean = runtime.set_captures([str(chosen), str(chosen)])
    assert clean == [str(chosen.resolve())]
    assert calls == [("stop",), ("start", [str(chosen.resolve())])]
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["captures"] == clean
    assert saved["keep"] == 1  # unrelated keys are preserved

    with pytest.raises(ValueError):
        runtime.set_captures([str(tmp_path / "missing")])
    database.close()


def test_read_only_runtime_refuses_capture_selection(tmp_path):
    database = db.TriageDB(tmp_path / "t.db", raw_seconds=10 ** 9)
    runtime = gui.Runtime({"_path": str(tmp_path / "c.json"), "captures": []},
                          database, [], captures=[], tailer=None)
    runtime.allow_watch = False
    server = gui.ConsoleServer(("127.0.0.1", 0), gui.ConsoleHandler, runtime)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        status, _kind, data = request(
            host, port, "/api/captures", method="POST",
            body={"captures": [str(tmp_path)]})
        assert status == 409
        assert "只读" in json.loads(data.decode("utf-8"))["error"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        database.close()
