"""Behaviour of the log triage service: ingestion, keeping, budgets, MCP.

Every test builds its own capture directory and database, so nothing here
depends on the real captures on this machine.
"""
import importlib.util
import json
import sys
import zlib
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
tailer_mod = _load("tailer")
keeper_mod = _load("keeper")
mcp_mod = _load("mcp_server")
cli_mod = _load("cli")
arm_mod = _load("arm")
analyser_mod = _load("analyser")

RUN = "wpf-20261208-102028-704130-bbfd039f6fab4fc99affa5e503766aed"


def part_name(index):
    return "%s-part-%06d.jsonl" % (RUN, index)


def write_lines(directory, index, records):
    path = Path(directory) / part_name(index)
    with path.open("wb") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n")
    return path


def obs(kind, **data):
    payload = {"feed": "f", "sequence": 1, "generation": 1, "kind": kind,
               "sample": None, "roster": None, "reason": None, "events": None,
               "lifecycle": None, "round_reset": None, "read_error": None,
               "autochess_successor": None}
    payload.update(data)
    return {"kind": "lifecycle_observation", "data": payload}


def sample(n=1, size=50):
    return obs("sample", events={"drain": {"events": [{"i": i, "pad": "x" * size}
                                                    for i in range(n)]}})


@pytest.fixture()
def store(tmp_path):
    database = db.TriageDB(tmp_path / "t.db", raw_seconds=10 ** 9,
                           alert_bytes=1024, limit_bytes=4096)
    yield database
    database.close()


# --------------------------------------------------------------- db behaviour

def test_round_trip_preserves_original_bytes(store):
    raw = b'{"kind":"x","data":{"a":1}}'
    row = {"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
           "kind": "x", "signal": "x", "utc": None, "raw": raw, "record": {}}
    store.ingest([row])
    found = store.episode(1, before=0, after=0)
    assert found["records"][0]["text"].encode("utf-8") == raw
    assert found["records"][0]["verified"] is True
    assert found["records"][0]["sha256"] == db.line_sha(raw)


def test_ingest_is_idempotent_per_part_and_line(store):
    raw = b'{"kind":"x"}'
    row = {"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 7,
           "kind": "x", "signal": "x", "utc": None, "raw": raw, "record": {}}
    assert len(store.ingest([row])) == 1
    assert len(store.ingest([row])) == 0


def test_stored_bytes_are_compressed(store):
    raw = b'{"kind":"x","data":{"pad":"' + b"a" * 5000 + b'"}}'
    store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
                   "kind": "x", "signal": "x", "utc": None, "raw": raw, "record": {}}])
    body = store.connection.execute("SELECT body FROM raw").fetchone()["body"]
    assert len(body) < len(raw) / 4
    assert db.decompress(body) == raw


def test_expire_raw_keeps_kept_rows(store):
    raw = b'{"kind":"x"}'
    store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
                   "kind": "x", "signal": "x", "utc": None, "raw": raw, "record": {}}])
    store.keep_ids([1], rule="manual", before=0, after=0)
    store.connection.execute("UPDATE raw SET ingested = 0")
    assert store.expire_raw() == 1
    assert store.budget()["raw_records"] == 0
    assert store.budget()["kept_records"] == 1


def test_cleanup_deletes_resolved_before_unresolved(store):
    rows = []
    for i in range(1, 9):
        raw = ('{"kind":"x","n":%d}' % i).encode()
        rows.append({"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": i,
                     "kind": "x", "signal": "x", "utc": None, "raw": raw, "record": {}})
    store.ingest(rows)
    for i in range(1, 9):
        store.keep_ids([i], rule="manual", before=0, after=0)
    ids = [row["id"] for row in store.connection.execute(
        "SELECT id FROM kept ORDER BY id")]
    store.mark(ids[:4], resolved=True)
    store.cleanup_kept(limit_bytes=1)
    left = {row["resolved"] for row in store.connection.execute(
        "SELECT resolved FROM kept")}
    # Once everything fits nowhere, only the guard prevents infinite looping;
    # what matters is that resolved rows went first.
    assert store.budget()["kept_records"] < 8
    assert left in ({0}, set())


def test_alert_written_once_per_level_change(store, tmp_path):
    # Repeating bytes would compress below the threshold, so use random bytes
    # escaped as JSON: this test is about the budget rule, not the compressor.
    import os
    pad = os.urandom(3000).hex()
    raw = ('{"kind":"x","pad":"%s"}' % pad).encode()
    store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
                   "kind": "x", "signal": "x", "utc": None, "raw": raw, "record": {}}])
    store.keep_ids([1], rule="manual", before=0, after=0)
    state = store.check_alert()
    assert state["level"] == "alert"
    payload = json.loads((tmp_path / "ALERT.json").read_text(encoding="utf-8"))
    assert payload["level"] == "alert"
    assert payload["bytes"] >= 1024


def test_budget_reports_both_tables(store):
    budget = store.budget()
    assert set(budget) >= {"kept_records", "kept_bytes", "raw_records", "raw_bytes",
                           "kept_alert_bytes", "kept_limit_bytes"}


# ---------------------------------------------------------------- rule engine

def test_factory_rules_match_the_real_disconnect_signature():
    rules = rules_mod.load_rules(TOOL_DIR / "rules.json")
    record = obs("gap", reason="read_unavailable", read_error={
        "type": "SnapshotGap",
        "message": "PC 采样暂不可用（battle_object_class_mismatch）"})
    hits = [rule.id for rule in rules_mod.matched_rules(rules, record)]
    assert "battle-object-class-mismatch" in hits


def test_gap_without_error_matches_its_own_rule():
    rules = rules_mod.load_rules(TOOL_DIR / "rules.json")
    record = obs("gap", reason="capture_stopped", read_error=None)
    hits = [rule.id for rule in rules_mod.matched_rules(rules, record)]
    assert hits == ["gap-without-readable-error"]


def test_designed_retries_are_not_kept():
    rules = rules_mod.load_rules(TOOL_DIR / "rules.json")
    for code in ("native_clock_busy", "observer_retry", "event_barrier_busy"):
        record = {"kind": "capture_retry", "data": {"code": code, "error_type": "CaptureRetry"}}
        assert rules_mod.matched_rules(rules, record) == []


def test_rule_comparisons():
    rule = rules_mod.Rule({"id": "r", "where": [
        {"path": "a.b", "cmp": "contains", "value": "x"},
        {"path": "n", "cmp": "in", "value": [1, 2]},
        {"path": "l.1", "cmp": "eq", "value": "z"},
        {"path": "s", "cmp": "exists"},
        {"path": "gone", "cmp": "absent"},
    ]})
    assert rule.matches({"a": {"b": "qxq"}, "n": 2, "l": ["y", "z"], "s": 0})
    assert not rule.matches({"a": {"b": "qqq"}, "n": 2, "l": ["y", "z"], "s": 0})


# ------------------------------------------------------------------- tailing

def test_tailer_reads_incrementally_and_resumes(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    path = write_lines(captures, 1, [sample(1), obs("waiting")])
    tailer = tailer_mod.Tailer(captures, store)
    assert tailer.read_new() == (2, 0)
    assert store.budget()["raw_records"] == 2

    with path.open("ab") as handle:
        handle.write(json.dumps(sample(2), ensure_ascii=False).encode("utf-8") + b"\n")
    assert tailer.read_new() == (1, 0)
    assert store.budget()["raw_records"] == 3

    # A restart must not re-read what was already committed.
    again = tailer_mod.Tailer(captures, store)
    assert again.read_new() == (0, 0)


def test_tailer_ignores_a_partial_trailing_line(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    path = captures / part_name(1)
    complete = json.dumps(sample(1), ensure_ascii=False).encode("utf-8") + b"\n"
    path.write_bytes(complete + b'{"kind":"lifecycle_observ')
    tailer = tailer_mod.Tailer(captures, store)
    assert tailer.read_new() == (1, 0)

    path.write_bytes(complete + json.dumps(obs("waiting")).encode("utf-8") + b"\n")
    assert tailer.read_new() == (1, 0)
    assert store.budget()["raw_records"] == 2


def test_tailer_survives_a_part_file_disappearing(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    write_lines(captures, 1, [sample(1)])
    tailer = tailer_mod.Tailer(captures, store)
    tailer.read_new()
    (captures / part_name(1)).unlink()
    assert tailer.read_new() == (0, 0)


def test_tailer_skips_unknown_files(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    (captures / "notes.jsonl").write_text('{"kind":"x"}\n', encoding="utf-8")
    assert tailer_mod.Tailer(captures, store).read_new() == (0, 0)


# ---------------------------------------------------------------- attribution

def test_rule_attribution_survives_being_inside_another_window(tmp_path, store):
    """A hit reached by an earlier record's context must still be a seed."""
    records = [sample(1)] * 5
    records[2] = obs("gap", read_error={"type": "SnapshotGap",
                                        "message": "battle_object_class_mismatch"})
    path = write_lines(tmp_path, 1, records)
    tailer = tailer_mod.Tailer(tmp_path, store)
    tailer.read_new()
    inserted = store.connection.execute("SELECT id FROM raw ORDER BY id").fetchall()
    # Simulate the ordering hazard: keep the first row (a context window reaching
    # the gap), then keep the gap row itself.
    gap_row = inserted[2]["id"]
    store.keep_ids([inserted[0]["id"]], rule="other", before=2, after=2)
    store.keep_ids([gap_row], rule="gap-rule", before=2, after=2)
    row = store.connection.execute(
        "SELECT seed, rule FROM kept WHERE sha = ?",
        (db.line_sha(json.dumps(records[2], ensure_ascii=False).encode("utf-8")),)).fetchone()
    assert row["seed"] == 1
    assert row["rule"] == "gap-rule"


def test_keeper_marks_every_hit_in_one_pass(tmp_path, store):
    rules = rules_mod.load_rules(TOOL_DIR / "rules.json")
    sink = keeper_mod.RuleSink(store, rules, before=1, after=1)
    path = write_lines(tmp_path, 1, [
        obs("gap", read_error={"type": "SnapshotGap",
                               "message": "battle_object_class_mismatch"}),
        obs("waiting"),
    ])
    tailer = tailer_mod.Tailer(tmp_path, store, sink=sink)
    tailer.read_new()
    seeds = store.connection.execute(
        "SELECT rule FROM kept WHERE seed = 1 ORDER BY id").fetchall()
    assert [row["rule"] for row in seeds] == ["battle-object-class-mismatch"]


# ----------------------------------------------------------------------- MCP

class _NonClosing:
    """Proxy that forwards everything but suppresses close()."""

    def __init__(self, database):
        self._database = database

    def __getattr__(self, name):
        return getattr(self._database, name)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class FakeHandler(mcp_mod.ToolHandler):
    def __init__(self, database):
        self.database = database

    def open(self):
        # Hand back a non-closing view: the fixture owns the connection.
        return _NonClosing(self.database)


@pytest.fixture()
def handler(store):
    return FakeHandler(store)


def test_mcp_initialize_and_list(handler):
    reply = mcp_mod.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                              "params": {}}, handler)
    assert reply["result"]["serverInfo"]["name"] == "arkdps-log-triage"
    names = [tool["name"] for tool in
             mcp_mod.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                              handler)["result"]["tools"]]
    assert names == ["search", "episode", "timeline", "stats", "promote", "mark", "alerts"]


def test_mcp_notifications_get_no_reply(handler):
    assert mcp_mod.dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"},
                            handler) is None


def test_mcp_unknown_tool_is_an_error(handler):
    reply = mcp_mod.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                              "params": {"name": "nope", "arguments": {}}}, handler)
    assert reply["error"]["code"] == -32601


def test_mcp_promote_then_mark(handler, store):
    raw = b'{"kind":"x","pad":"' + b"a" * 100 + b'"}'
    store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
                   "kind": "x", "signal": "x", "utc": None, "raw": raw, "record": {}}])
    promoted = mcp_mod.dispatch(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "promote", "arguments": {"ids": [1], "before": 0, "after": 0}}},
        handler)
    assert json.loads(promoted["result"]["content"][0]["text"])["promoted"] == 1
    marked = mcp_mod.dispatch(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
         "params": {"name": "mark", "arguments": {"ids": [1], "resolved": True}}},
        handler)
    assert json.loads(marked["result"]["content"][0]["text"])["updated"] == 1
    assert store.connection.execute("SELECT resolved FROM kept").fetchone()[0] == 1


def test_mcp_search_finds_the_kept_signal(handler, store):
    raw = json.dumps(obs("gap", read_error={"type": "SnapshotGap",
                                            "message": "battle_object_class_mismatch"}),
                     ensure_ascii=False).encode("utf-8")
    store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
                   "kind": "lifecycle_observation", "signal": db.signal_of(
                       "lifecycle_observation", json.loads(raw)["data"]),
                   "utc": None, "raw": raw, "record": {}}])
    store.keep_ids([1], rule="r", before=0, after=0)
    reply = mcp_mod.dispatch(
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
         "params": {"name": "search",
                    "arguments": {"query": "battle_object_class_mismatch"}}}, handler)
    hits = json.loads(reply["result"]["content"][0]["text"])
    assert len(hits) == 1 and hits[0]["kind"] == "lifecycle_observation"


def test_search_and_episode_share_the_kept_id_space_by_default(
        handler, store, monkeypatch, capsys):
    for index, kind in enumerate(("pressure", "game_fps")):
        raw = json.dumps({"kind": kind}).encode()
        store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": index,
                       "kind": kind, "signal": kind, "utc": None, "raw": raw, "record": {}}])
    store.keep_ids([2], rule="low-fps", before=0, after=0)
    monkeypatch.setattr(cli_mod, "open_db", lambda config: _NonClosing(store))
    monkeypatch.delenv("ARKDPS_TRIAGE_CONFIG", raising=False)
    parser = cli_mod.build_parser()
    assert cli_mod.cmd_search(parser.parse_args(["search", "game_fps"])) == 0
    assert "[low-fps]" in capsys.readouterr().out
    hits = json.loads(handler.call("search", {"query": "game_fps"})["content"][0]["text"])
    assert hits[0]["id"] == 1
    for options, kind in (({}, "game_fps"), ({"table": "raw"}, "pressure")):
        args = dict(options, id=hits[0]["id"], before=0, after=0)
        episode = json.loads(handler.call("episode", args)["content"][0]["text"])
        assert [item["kind"] for item in episode["records"]] == [kind]
        argv = ["episode", "1", "--before", "0", "--after", "0"]
        if options:
            argv.extend(["--table", "raw"])
        assert cli_mod.cmd_episode(parser.parse_args(argv)) == 0
        assert kind in capsys.readouterr().out
    assert cli_mod.cmd_context(parser.parse_args(["context", "1"])) == 0
    assert next(line for line in capsys.readouterr().out.splitlines()
                if line.startswith(">")).split()[1] == "2"


# ---------------------------------------------------------------------- config

def test_config_resolves_relative_paths(tmp_path):
    config_path = tmp_path / "triage.config.json"
    config_path.write_text(json.dumps({"captures": "caps", "database": "x.db",
                                       "rules": "rules.json"}), encoding="utf-8")
    config = cli_mod.load_config(str(config_path))
    # A single string is normalised to a one-element list.
    assert config["captures"] == [str(tmp_path / "caps")]
    assert Path(config["database"]) == tmp_path / "x.db"


@pytest.mark.parametrize("via_env", [True, False])
def test_selected_missing_config_stops_before_opening_a_database(tmp_path, monkeypatch, via_env):
    missing = tmp_path / "missing.json"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    if via_env:
        monkeypatch.setenv("ARKDPS_TRIAGE_CONFIG", str(missing))
    with pytest.raises(SystemExit, match="missing.json"):
        cli_mod.load_config(None if via_env else missing)
    assert not (tmp_path / "ArkDPS-Triage").exists()


def test_shipped_config_uses_local_storage_and_discovers_captures(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    config = cli_mod.load_config(str(TOOL_DIR / "triage.config.json"))
    assert config["captures"] == []
    assert Path(config["database"]) == tmp_path / "ArkDPS-Triage" / "triage.db"
    assert config["analysis"]["enabled"] is False
    assert config["raw_seconds"] == 1800
    assert config["alert_bytes"] == 6 * 1024 ** 3
    assert config["limit_bytes"] == 10 * 1024 ** 3


# ------------------------------------------------------------------- status

def test_counters_are_persistent_and_cumulative(store):
    store.bump("lines_scanned", 5)
    store.bump("lines_scanned", 3)
    assert store.counter("lines_scanned") == 8
    # A fresh handle on the same file sees the same totals.
    again = db.TriageDB(store.path, raw_seconds=10 ** 9,
                        alert_bytes=10 ** 9, limit_bytes=10 ** 9)
    try:
        assert again.counter("lines_scanned") == 8
    finally:
        again.close()


def test_unknown_counter_reads_as_zero(store):
    assert store.counter("never_set") == 0


def test_counters_report_every_documented_name(store):
    assert set(store.counters()) == {
        "lines_scanned", "records_ingested", "errors_found", "kept_records",
        "analysed", "analysis_failed"}


def test_status_reports_both_storages_and_queue(store):
    raw = b'{"kind":"x","pad":"gap"}'
    store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
                   "kind": "lifecycle_observation", "signal": "gap", "utc": None,
                   "raw": raw, "record": {}}])
    store.keep_ids([1], rule="battle-object-class-mismatch", before=0, after=0)
    status = store.status(rule_ids=["battle-object-class-mismatch"])
    assert status["seeds_total"] == 1
    assert status["seeds_unjudged"] == 1
    assert status["rules_hit"] == {"battle-object-class-mismatch": 1}
    assert status["budget"]["raw_records"] == 1
    assert status["budget"]["kept_records"] == 1


def test_status_counts_only_the_seeds_the_analyser_will_pick_up(store):
    for line_no, rule in ((1, "battle-object-class-mismatch"),
                          (2, "lifecycle-entered-gap")):
        raw = ('{"kind":"x","line":%d}' % line_no).encode()
        store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p",
                       "line_no": line_no, "kind": "lifecycle_observation",
                       "signal": "gap", "utc": None, "raw": raw, "record": {}}])
        store.keep_ids([line_no], rule=rule, before=0, after=0)
    status = store.status(
        rule_ids=["battle-object-class-mismatch", "lifecycle-entered-gap"],
        analyse_rules=["battle-object-class-mismatch"])
    # One seed is waiting for the model; the other is filtered out by
    # only_rules, so the agent is right to be idle but the panel must say why.
    assert status["seeds_unjudged"] == 1
    assert status["seeds_excluded"] == 1


def test_status_line_names_the_seeds_outside_only_rules(store):
    raw = b'{"kind":"x","pad":"gap"}'
    store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p", "line_no": 1,
                   "kind": "lifecycle_observation", "signal": "gap", "utc": None,
                   "raw": raw, "record": {}}])
    store.keep_ids([1], rule="lifecycle-entered-gap", before=0, after=0)
    line = store.status_line(analyse_rules=["battle-object-class-mismatch"])
    assert "待分析 0" in line
    assert "另有 1 组未启用" in line


def test_status_line_contains_every_figure_an_operator_asks_for(store):
    store.bump("lines_scanned", 1200)
    store.bump("records_ingested", 900)
    store.bump("errors_found", 3)
    store.bump("kept_records", 40)
    store.bump("analysed", 25)
    line = store.status_line()
    for fragment in ("1200", "900", "40", "25", "临时", "永久", "待分析"):
        assert fragment in line, fragment


def test_tailer_advances_scan_and_ingest_counters(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    write_lines(captures, 1, [sample(1), obs("waiting"), obs("waiting")])
    tailer_mod.Tailer(captures, store).read_new()
    assert store.counter("lines_scanned") == 3
    assert store.counter("records_ingested") == 3
    # Re-reading the same file must not inflate the counters.
    tailer_mod.Tailer(captures, store).read_new()
    assert store.counter("lines_scanned") == 3


def test_keeper_advances_error_and_kept_counters(tmp_path, store):
    rules = rules_mod.load_rules(TOOL_DIR / "rules.json")
    sink = keeper_mod.RuleSink(store, rules, before=1, after=1)
    write_lines(tmp_path, 1, [
        obs("gap", read_error={"type": "SnapshotGap",
                               "message": "battle_object_class_mismatch"}),
        obs("waiting"),
    ])
    tailer_mod.Tailer(tmp_path, store, sink=sink).read_new()
    assert store.counter("errors_found") == 1
    assert store.counter("kept_records") >= 2


# ------------------------------------------------------- migration / rescan

def _old_schema_db(path):
    """A database exactly as an earlier build left it, without the newer columns."""
    import sqlite3
    connection = sqlite3.connect(str(path))
    connection.executescript(
        """
        CREATE TABLE raw (
            id INTEGER PRIMARY KEY, sha TEXT NOT NULL, run TEXT NOT NULL,
            part TEXT NOT NULL, line_no INTEGER NOT NULL, kind TEXT, signal TEXT,
            utc TEXT, ingested REAL NOT NULL, raw_bytes INTEGER NOT NULL,
            body BLOB NOT NULL, UNIQUE (part, line_no));
        CREATE TABLE kept (
            id INTEGER PRIMARY KEY, sha TEXT NOT NULL UNIQUE, run TEXT NOT NULL,
            part TEXT NOT NULL, line_no INTEGER NOT NULL, kind TEXT, signal TEXT,
            utc TEXT, ingested REAL NOT NULL, raw_bytes INTEGER NOT NULL,
            body BLOB NOT NULL, rule TEXT, note TEXT,
            resolved INTEGER NOT NULL DEFAULT 0, kept_at REAL NOT NULL);
        CREATE TABLE state (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
    connection.execute(
        "INSERT INTO kept (sha, run, part, line_no, kind, signal, ingested, "
        "raw_bytes, body, kept_at) VALUES ('x', 'r', 'p', 1, 'k', 's', 0, 3, ?, 0)",
        (zlib.compress(b'old'),))
    connection.commit()
    connection.close()


def test_opening_an_old_database_adds_columns_without_losing_rows(tmp_path):
    path = tmp_path / "old.db"
    _old_schema_db(path)
    database = db.TriageDB(path, raw_seconds=10 ** 9, alert_bytes=10 ** 9,
                           limit_bytes=10 ** 9)
    try:
        assert "log_time" in database._columns("raw")
        assert "agent_tag" in database._columns("kept")
        assert "seed" in database._columns("kept")
        assert database.budget()["kept_records"] == 1
        assert zlib.decompress(database.connection.execute(
            "SELECT body FROM kept").fetchone()[0]) == b"old"
    finally:
        database.close()


def test_migration_is_idempotent(tmp_path):
    path = tmp_path / "old.db"
    _old_schema_db(path)
    for _ in range(3):
        database = db.TriageDB(path, raw_seconds=10 ** 9, alert_bytes=10 ** 9,
                               limit_bytes=10 ** 9)
        database.close()
    database = db.TriageDB(path, raw_seconds=10 ** 9, alert_bytes=10 ** 9,
                           limit_bytes=10 ** 9)
    try:
        assert database.budget()["kept_records"] == 1
    finally:
        database.close()


def test_rescan_rereads_files_already_offset(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    write_lines(captures, 1, [sample(1), obs("waiting")])
    tailer = tailer_mod.Tailer(captures, store)
    assert tailer.read_new() == (2, 0)
    # A normal pass has nothing new.
    assert tailer.read_new() == (0, 0)
    # A rescan re-reads from zero; the unique constraint keeps it idempotent.
    assert tailer.read_new(rescan=True) == (2, 0)
    assert store.budget()["raw_records"] == 2


def test_rescan_finds_records_after_the_database_is_rebuilt(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    write_lines(captures, 1, [sample(1), sample(2), obs("waiting")])
    # The first tailer establishes offsets, then its database is discarded while
    # the files stay put — the case where offset-only tracking would skip them.
    tailer_mod.Tailer(captures, store).read_new()
    fresh = db.TriageDB(tmp_path / "rebuilt.db", raw_seconds=10 ** 9,
                        alert_bytes=10 ** 9, limit_bytes=10 ** 9)
    try:
        assert tailer_mod.Tailer(captures, fresh).read_new() == (3, 0)
    finally:
        fresh.close()


# ------------------------------------------------------------ log timestamps

def test_parse_log_time_reads_iso_utc():
    from datetime import datetime, timezone
    value = tailer_mod.parse_log_time("2026-12-08T13:05:45.209336+00:00")
    expected = datetime(2026, 12, 8, 13, 5, 45, 209336,
                        tzinfo=timezone.utc).timestamp()
    assert abs(value - expected) < 0.001


def test_parse_log_time_handles_z_suffix_and_garbage():
    assert tailer_mod.parse_log_time("2026-12-08T13:05:45Z") is not None
    assert tailer_mod.parse_log_time("not a timestamp") is None
    assert tailer_mod.parse_log_time(None) is None


def test_log_time_is_stored_on_ingest(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    record = obs("waiting")
    record["data"]["utc"] = "2026-12-08T13:05:45.209336+00:00"
    write_lines(captures, 1, [record])
    tailer_mod.Tailer(captures, store).read_new()
    stored = store.connection.execute("SELECT log_time FROM raw").fetchone()[0]
    assert stored is not None and stored > 0


# ----------------------------------------------------------------- the panel

def test_panel_shows_agent_state_when_idle(store):
    class IdleArm:
        available = True
        name = model = "fake"
        resolve_error = None

    analyser = analyser_mod.Analyser(store, IdleArm())
    text = cli_mod.render_panel(store, [], analyser, since=12)
    assert "Agent" in text
    assert "空闲" in text
    assert "已扫描日志" in text
    assert "永久存储" in text
    assert "12 秒" in text or "0 分 12 秒" in text


def test_panel_shows_which_episode_the_agent_is_on(store):
    class BusyArm:
        available = True
        name = model = "fake"
        resolve_error = None

    analyser = analyser_mod.Analyser(store, BusyArm())
    analyser.current_seed = 4242
    analyser.started_at = __import__("time").monotonic() - 3
    text = cli_mod.render_panel(store, [], analyser, since=10)
    assert "正在分析事件组 4242" in text


def test_panel_reports_a_disabled_arm(store):
    analyser = analyser_mod.Analyser(store, arm_mod.Arm(name="off"))
    text = cli_mod.render_panel(store, [], analyser, since=1)
    assert "未启用" in text


def test_panel_says_how_many_seeds_only_rules_filters_out(store):
    for line_no, rule in ((1, "battle-object-class-mismatch"),
                          (2, "lifecycle-entered-gap")):
        raw = ('{"kind":"x","line":%d}' % line_no).encode()
        store.ingest([{"sha": db.line_sha(raw), "run": "r", "part": "p",
                       "line_no": line_no, "kind": "lifecycle_observation",
                       "signal": "gap", "utc": None, "raw": raw, "record": {}}])
        store.keep_ids([line_no], rule=rule, before=0, after=0)

    class IdleArm:
        available = True
        name = model = "fake"
        resolve_error = None

    analyser = analyser_mod.Analyser(store, IdleArm(),
                                     only_severity=["battle-object-class-mismatch"])
    text = cli_mod.render_panel(store, [], analyser, since=1)
    pending = next(line for line in text.split("\n") if "待分析" in line)
    assert pending.split()[1] == "1"
    assert "另有 1 组规则未启用" in pending


# --------------------------------------------------- in-place panel drawing

class _Sink:
    def __init__(self):
        self.chunks = []

    def write(self, text):
        self.chunks.append(text)

    def flush(self):
        pass


def test_panel_redraw_moves_the_cursor_back_instead_of_appending():
    sink = _Sink()
    panel = cli_mod.LivePanel(sink)
    assert panel.draw("A1\nA2\nA3") is True
    before = len(sink.chunks)
    assert panel.draw("B1\nB2\nB3") is True
    frame = sink.chunks[-1]
    assert len(sink.chunks) == before + 1
    # The cursor sits on the last row, so the first row is two steps up.
    assert frame.startswith("\x1b[2A")
    assert frame.count("\x1b[2K") == 3
    # The new frame must not contain the old content: nothing is appended.
    assert "A1" not in frame
    # Clearing starts at the cursor and runs downwards; the screen above the
    # block (banner, scrollback) is never cleared.
    assert "\x1b[2J" not in frame


def test_panel_skips_an_unchanged_frame():
    sink = _Sink()
    panel = cli_mod.LivePanel(sink)
    panel.draw("same")
    before = len(sink.chunks)
    assert panel.draw("same") is False
    assert len(sink.chunks) == before


def test_panel_blanks_rows_when_the_frame_shrinks():
    sink = _Sink()
    panel = cli_mod.LivePanel(sink)
    panel.draw("A1\nA2\nA3")
    panel.draw("B1")
    frame = sink.chunks[-1]
    # One row up, the single new line, then everything below it erased.
    assert "\x1b[2A" in frame
    assert frame.count("\x1b[2K") == 1
    assert "\x1b[J" in frame
    assert panel.drawn == 1


def test_panel_finish_leaves_the_cursor_below_the_block():
    sink = _Sink()
    panel = cli_mod.LivePanel(sink)
    panel.draw("A1\nA2")
    panel.finish()
    assert sink.chunks[-1] == "\n"
    assert panel.drawn == 0
    assert panel.last is None


def test_panel_truncates_lines_so_they_never_wrap():
    sink = _Sink()
    panel = cli_mod.LivePanel(sink, width=10)
    panel.draw("x" * 100)
    frame = sink.chunks[-1]
    assert "x" * 10 in frame
    assert "x" * 11 not in frame


def test_panel_counts_cjk_labels_as_two_columns():
    sink = _Sink()
    panel = cli_mod.LivePanel(sink, width=10)
    panel.draw("中文中文中文")
    frame = sink.chunks[-1]
    assert "中文中文中" in frame
    assert "中文中文中文" not in frame


# ------------------------------------------------------- discovery & choosing

def _make_build(root, build_name, parts=1, records=3, run_suffix="a"):
    """Create a fake build tree with a capture directory."""
    import os
    captures = Path(root) / build_name / "collector" / "runtime" / "captures"
    captures.mkdir(parents=True)
    run = "wpf-20261210-070000-000000-" + run_suffix * 32
    for index in range(1, parts + 1):
        path = captures / ("%s-part-%06d.jsonl" % (run, index))
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            for n in range(records):
                handle.write(json.dumps(
                    {"kind": "lifecycle_observation",
                     "data": {"kind": "waiting", "sequence": n}},
                    ensure_ascii=False) + "\n")
    return captures


def test_discovery_finds_builds_by_directory_shape(tmp_path):
    discovery = _load("discovery")
    first = _make_build(tmp_path, "Build-A", parts=2)
    second = _make_build(tmp_path, "Build-B", parts=1)
    found, truncated = discovery.discover([str(tmp_path)])
    assert truncated is False
    paths = {entry["path"] for entry in found}
    assert str(first) in paths and str(second) in paths
    entry = next(item for item in found if item["path"] == str(first))
    assert entry["parts"] == 2
    assert entry["bytes"] > 0


def test_discovery_ignores_unrelated_directories(tmp_path):
    discovery = _load("discovery")
    stray = tmp_path / "random" / "captures"
    stray.mkdir(parents=True)
    found, _ = discovery.discover([str(tmp_path)])
    assert found == []


def test_discovery_respects_the_depth_cap(tmp_path):
    discovery = _load("discovery")
    deep = tmp_path
    for _ in range(12):
        deep = deep / "nested"
    target = deep / "B" / "collector" / "runtime" / "captures"
    target.mkdir(parents=True)
    found, _ = discovery.discover([str(tmp_path)], max_depth=4)
    assert found == []


def test_discovery_skips_heavy_unrelated_directories(tmp_path):
    discovery = _load("discovery")
    _make_build(tmp_path / "node_modules", "Build-C")
    found, _ = discovery.discover([str(tmp_path)])
    assert found == []


@pytest.mark.parametrize("redirected_exists", [True, False])
def test_default_roots_use_the_active_desktop_then_the_home_fallback(
        tmp_path, monkeypatch, redirected_exists):
    discovery = _load("discovery")
    redirected = tmp_path / "redirected" / "桌面"
    fallback = tmp_path / "Desktop"
    fallback.mkdir()
    if redirected_exists:
        redirected.mkdir(parents=True)
    monkeypatch.setattr(discovery, "_windows_desktop", lambda: redirected)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert discovery.default_roots() == [redirected if redirected_exists else fallback]


def test_discovery_lists_a_build_once_with_the_independent_fps_journal(tmp_path):
    discovery = _load("discovery")
    build = tmp_path / "ArkDPS-test"
    runtime = build / "collector" / "runtime"
    fps = runtime / "performance" / "fps"
    fps.mkdir(parents=True)
    name = "wpf-20261210-070000-000000-" + "b" * 32 + "-part-000001.jsonl"
    (fps / name).write_bytes(b"{}\n")
    entries, _ = discovery.discover([tmp_path])
    assert [(e["build"], e["path"], e["parts"]) for e in entries] == [
        (str(build), str(fps), 1)]
    captures = runtime / "captures"
    captures.mkdir()
    (captures / name).write_bytes(b"{}\n")
    entries, _ = discovery.discover([tmp_path])
    assert [(e["build"], e["path"], e["parts"], e["bytes"]) for e in entries] == [
        (str(build), str(captures), 2, 6)]


def test_one_dead_root_does_not_hide_a_live_one(tmp_path):
    discovery = _load("discovery")
    build = _make_build(tmp_path, "Build-A")
    found, truncated = discovery.discover(
        [str(tmp_path / "does-not-exist"), str(tmp_path)])
    assert truncated is False
    assert {entry["path"] for entry in found} == {str(build)}


def test_a_build_is_found_below_a_name_matched_container(tmp_path):
    discovery = _load("discovery")
    container = tmp_path / "arkdps-workspace"
    inner = container / "task" / "workdir"
    build = inner / "ArkDPS" / "collector" / "runtime" / "captures"
    build.mkdir(parents=True)
    run = "wpf-20261210-070000-000000-" + "a" * 32
    (build / ("%s-part-000001.jsonl" % run)).write_text(
        json.dumps({"kind": "lifecycle_observation"}) + "\n", encoding="utf-8")
    # The container matches by name at depth 0 and stops the shallow hunt;
    # the journal is several levels down, so stage two has to find it.
    found, _ = discovery.discover([str(tmp_path)])
    assert [entry["path"] for entry in found] == [str(build)]


def test_choice_parser_accepts_ranges_and_keywords():
    selector = _load("selector")
    assert selector.parse_choice("1,3", 4) == [0, 2]
    assert selector.parse_choice("1-3", 4) == [0, 1, 2]
    assert selector.parse_choice("all", 4) == [0, 1, 2, 3]
    assert selector.parse_choice("none", 4) == []
    assert selector.parse_choice("", 4) is None
    assert selector.parse_choice("9", 4) is None
    assert selector.parse_choice("abc", 4) is None
    assert selector.parse_choice("3-1", 4) is None


def test_menu_preselects_the_configured_directory(tmp_path):
    selector = _load("selector")
    discovery = _load("discovery")
    first = _make_build(tmp_path, "Build-A")
    _make_build(tmp_path, "Build-B")
    found, _ = discovery.discover([str(tmp_path)])
    out = __import__("io").StringIO()
    answers = iter([""])
    chosen = selector.choose(found, input_fn=lambda _p: next(answers),
                             output=out, configured=[str(first)])
    assert chosen == [str(first)]
    assert "*" in out.getvalue()


def test_menu_returns_the_directories_the_user_picked(tmp_path):
    selector = _load("selector")
    discovery = _load("discovery")
    _make_build(tmp_path, "Build-A")
    _make_build(tmp_path, "Build-B")
    found, _ = discovery.discover([str(tmp_path)])
    out = __import__("io").StringIO()
    answers = iter(["2"])
    chosen = selector.choose(found, input_fn=lambda _prompt: next(answers),
                             output=out, configured=[])
    assert len(chosen) == 1
    assert chosen[0] == found[1]["path"]


def test_empty_menu_selection_must_not_start_monitoring_discovered_builds(tmp_path, monkeypatch):
    first = _make_build(tmp_path, "Build-A")
    _make_build(tmp_path, "Build-B")
    monkeypatch.setattr(cli_mod.selector.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "none")
    config = {"captures": [str(first)], "discover_roots": [str(tmp_path)]}
    assert cli_mod.resolve_captures(config, interactive=True) == []


# ------------------------------------------------------- multi-directory tail

def test_two_builds_with_the_same_part_names_are_both_read(tmp_path):
    first = _make_build(tmp_path, "Build-A", records=3, run_suffix="a")
    second = _make_build(tmp_path, "Build-B", records=2, run_suffix="a")
    database = db.TriageDB(tmp_path / "multi.db", raw_seconds=10 ** 9,
                           alert_bytes=10 ** 9, limit_bytes=10 ** 9)
    try:
        tailer = tailer_mod.Tailer([first, second], database)
        assert tailer.read_new() == (5, 0)
        assert database.budget()["raw_records"] == 5
        # Each directory keeps its own offset, so neither steals the other's.
        assert tailer_mod.Tailer([first, second], database).read_new() == (0, 0)
        parts = [row[0] for row in database.connection.execute(
            "SELECT DISTINCT part FROM raw")]
        assert len(parts) == 2
    finally:
        database.close()


def test_single_directory_is_still_accepted(tmp_path, store):
    captures = tmp_path / "captures"
    captures.mkdir()
    write_lines(captures, 1, [sample(1)])
    assert tailer_mod.Tailer(captures, store).read_new() == (1, 0)


def test_config_accepts_a_list_or_a_single_string(tmp_path):
    single = tmp_path / "single.json"
    single.write_text(json.dumps({"captures": "caps"}), encoding="utf-8")
    assert cli_mod.load_config(str(single))["captures"] == [str(tmp_path / "caps")]

    many = tmp_path / "many.json"
    many.write_text(json.dumps({"captures": ["a", "b"]}), encoding="utf-8")
    assert cli_mod.load_config(str(many))["captures"] == [
        str(tmp_path / "a"), str(tmp_path / "b")]
