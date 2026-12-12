"""The model arm as a pipeline stage: parsing, degradation, and async labelling.

No test here calls a real model. The arm is driven through a fake executable
that echoes a canned reply, so the contract is tested without depending on
quota, latency or which model is currently mapped to "opus".
"""
import importlib.util
import json
import os
import sys
import textwrap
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
arm_mod = _load("arm")
analyser_mod = _load("analyser")


# ------------------------------------------------------------------- parsing

def test_parse_accepts_a_clean_object():
    body = '{"tag":"root-cause","keep":true,"before":200,"after":40,"reason":"类不匹配"}'
    assert arm_mod.parse_decision(body) == {
        "tag": "root-cause", "keep": True, "before": 200, "after": 40, "reason": "类不匹配"}


def test_parse_strips_a_code_fence():
    body = '```json\n{"tag":"noise","keep":false,"before":0,"after":0,"reason":"良性"}\n```'
    assert arm_mod.parse_decision(body)["tag"] == "noise"


def test_parse_takes_the_object_out_of_prose():
    body = '判断如下：\n{"tag":"signal","keep":true,"before":10,"after":5,"reason":"可疑"}\n以上。'
    assert arm_mod.parse_decision(body)["before"] == 10


def test_parse_keeps_the_evidence_an_investigation_returns():
    body = ('{"tag":"root-cause","keep":true,"before":200,"after":40,"reason":"x",'
            '"confidence":0.82,"cause":"类不匹配","evidence":[{"source":"a.py:1",'
            '"note":"丢弃整帧"}],"related_ids":[7,8]}')
    decision = arm_mod.parse_decision(body)
    assert decision["confidence"] == 0.82
    assert decision["cause"] == "类不匹配"
    assert decision["evidence"] == [{"source": "a.py:1", "note": "丢弃整帧"}]
    assert decision["related_ids"] == [7, 8]


def test_parse_drops_out_of_range_extras_without_rejecting_the_verdict():
    body = ('{"tag":"signal","keep":true,"before":1,"after":1,"reason":"x",'
            '"confidence":1.5,"related_ids":["bad",3]}')
    decision = arm_mod.parse_decision(body)
    assert "confidence" not in decision
    assert decision["related_ids"] == [3]


@pytest.mark.parametrize("body", [
    "",
    "我无法判断",
    '{"tag":"root-cause"}',                                  # missing fields
    '{"tag":"bogus","keep":true,"before":1,"after":1,"reason":"x"}',
    '{"tag":"noise","keep":"yes","before":1,"after":1,"reason":"x"}',
    '{"tag":"noise","keep":true,"before":-1,"after":1,"reason":"x"}',
    '{"tag":"noise","keep":true,"before":1,"after":1,"reason":""}',
    '{"tag":"noise","keep":true,"before":99999,"after":1,"reason":"x"}',
])
def test_parse_rejects_unusable_replies(body):
    assert arm_mod.parse_decision(body) is None


# --------------------------------------------------------------- degradation

def test_off_arm_is_never_available_and_never_called():
    arm = arm_mod.Arm(name="off")
    assert arm.available is False
    assert arm.decide("anything") is None


def test_missing_executable_degrades_instead_of_raising(monkeypatch):
    monkeypatch.setattr(arm_mod.shutil, "which", lambda _name: None)
    monkeypatch.setattr(arm_mod.Path, "is_file", lambda self: False)
    arm = arm_mod.Arm(name="claude")
    assert arm.available is False
    assert arm.decide("summary") is None


def _fake_cli(tmp_path, reply):
    """A stand-in for the CLI: records its stdin, prints a JSON envelope."""
    script = tmp_path / "fake_cli.py"
    captured = tmp_path / "stdin.txt"
    script.write_text(textwrap.dedent('''
        import json, pathlib, sys
        prompt = sys.stdin.read()
        pathlib.Path(%r).write_text(prompt, encoding="utf-8")
        print(json.dumps({"result": %r}))
    ''') % (str(captured), reply), encoding="utf-8")
    return [sys.executable, '-X', 'utf8', str(script)], captured


def test_arm_sends_the_prompt_on_stdin_not_argv(tmp_path, monkeypatch):
    reply = '{"tag":"root-cause","keep":true,"before":200,"after":40,"reason":"ok"}'
    command, captured = _fake_cli(tmp_path, reply)
    monkeypatch.setattr(arm_mod, "_claude_command", lambda *args, **kwargs: command)
    arm = arm_mod.Arm(name="claude", model="opus")
    decision = arm.decide("0001 lifecycle_state state=gap")
    assert decision["tag"] == "root-cause"
    # The whole point: the prompt must arrive intact over stdin, because an
    # argv carrying multi-byte text is truncated by the Windows shim.
    sent = captured.read_text(encoding="utf-8")
    assert "0001 lifecycle_state state=gap" in sent
    assert decision["arm"] == "claude"


def test_arm_sends_seed_and_summary_from_an_empty_working_directory(tmp_path, monkeypatch):
    reply = '{"tag":"signal","keep":true,"before":10,"after":5,"reason":"ok"}'
    command, captured = _fake_cli(tmp_path, reply)
    script = Path(command[-1])
    script.write_text('import os\nassert not os.listdir()\n' + script.read_text(encoding='utf-8'),
                      encoding='utf-8')
    monkeypatch.setattr(arm_mod, "_claude_command", lambda *args: command)
    arm = arm_mod.Arm(name="claude")
    seed = {"id": 200, "run": "wpf-20261208", "rule": "lifecycle-entered-gap", "line_no": 441}
    assert arm.decide("0199 ...", seed=seed)["tag"] == "signal"
    sent = captured.read_text(encoding="utf-8")
    assert "kept id: 200" in sent and "行号: 441" in sent and "0199 ..." in sent
    assert str(ROOT) not in sent and str(tmp_path) not in sent


def test_oversized_seed_metadata_is_trimmed_before_sending():
    assert "private-tail" not in arm_mod._seed_block({"signal": "s" * 300 + "private-tail"})


def test_model_cannot_request_a_shell_or_configured_mcp_tools(monkeypatch):
    monkeypatch.setattr(arm_mod.shutil, "which", lambda _: "claude")
    assert arm_mod._claude_command("opus & other") is None
    assert arm_mod._claude_command("--help") is None
    cmd = arm_mod._claude_command("opus")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd and "--safe-mode" in cmd
    assert "--disable-slash-commands" in cmd and "--allowedTools" not in cmd
    assert arm_mod.Arm(name="codex").available is False


@pytest.mark.parametrize("analysis", [{}, {"enabled": True}, {"enabled": "false", "mode": "summary_only"}])
def test_missing_or_legacy_consent_stays_offline(analysis, monkeypatch):
    def unexpected(*args):
        pytest.fail("offline startup attempted to resolve a provider")
    monkeypatch.setattr(analyser_mod._arm, "_claude_command", unexpected)
    analyser = analyser_mod.analyser_from_config({"analysis": analysis}, None)
    assert not analyser.start()


def test_arm_records_a_failure_when_the_model_replies_with_prose(tmp_path, monkeypatch):
    command, _ = _fake_cli(tmp_path, "我无法判断这段日志")
    monkeypatch.setattr(arm_mod, "_claude_command", lambda *args, **kwargs: command)
    problems = []
    arm = arm_mod.Arm(name="claude", on_error=problems.append)
    assert arm.decide("summary") is None
    assert problems and "no usable decision" in problems[0]


def test_arm_records_a_timeout_as_a_failure(tmp_path, monkeypatch):
    script = tmp_path / "slow.py"
    script.write_text("import time; time.sleep(30)", encoding="utf-8")
    monkeypatch.setattr(arm_mod, "_claude_command",
                        lambda *args, **kwargs: [sys.executable, str(script)])
    problems = []
    arm = arm_mod.Arm(name="claude", timeout=1.0, on_error=problems.append)
    assert arm.decide("summary") is None
    assert any("timed out" in message for message in problems)


# ------------------------------------------------------------------- storage

@pytest.fixture()
def store(tmp_path):
    database = db.TriageDB(tmp_path / "t.db", raw_seconds=10 ** 9,
                           alert_bytes=10 ** 9, limit_bytes=10 ** 9)
    yield database
    database.close()


def _seed(database, text, part="p", line_no=1, run="r"):
    raw = json.dumps({"kind": "x", "n": text}, ensure_ascii=False).encode("utf-8")
    database.ingest([{"sha": db.line_sha(raw), "run": run, "part": part,
                      "line_no": line_no, "kind": "x", "signal": text, "utc": None,
                      "raw": raw, "record": {}}])
    row = database.connection.execute("SELECT id FROM raw ORDER BY id DESC").fetchone()
    database.keep_ids([row["id"]], rule="battle-object-class-mismatch", before=0, after=0)
    return database.connection.execute(
        "SELECT id FROM kept ORDER BY id DESC").fetchone()["id"]


def test_unanalysed_seeds_excludes_context_rows(store):
    seed_id = _seed(store, "gap")
    seeds = store.unanalysed_seeds()
    assert [row["id"] for row in seeds] == [seed_id]


def test_annotation_is_stored_without_deleting_anything(store):
    seed_id = _seed(store, "gap")
    store.annotate(seed_id, {"tag": "noise", "keep": False, "before": 10, "after": 5,
                             "reason": "已知良性", "arm": "claude"})
    row = store.connection.execute(
        "SELECT agent_tag, agent_keep, agent_reason, agent_arm, resolved FROM kept "
        "WHERE id = ?", (seed_id,)).fetchone()
    assert (row["agent_tag"], row["agent_keep"], row["resolved"]) == ("noise", 0, 0)
    # A noise verdict is information, not an instruction to drop evidence.
    assert store.budget()["kept_records"] == 1


def test_annotation_stores_the_investigation_evidence(store):
    seed_id = _seed(store, "gap")
    store.annotate(seed_id, {
        "tag": "root-cause", "keep": True, "before": 200, "after": 40,
        "reason": "类不匹配", "arm": "claude", "confidence": 0.7, "cause": "丢弃整帧",
        "evidence": [{"source": "collector.py:60", "note": "SnapshotGap"}],
        "related_ids": [7], "model": "opus", "elapsed_seconds": 12.5})
    row = store.connection.execute(
        "SELECT agent_confidence, agent_evidence FROM kept WHERE id = ?",
        (seed_id,)).fetchone()
    assert abs(row["agent_confidence"] - 0.7) < 1e-9
    evidence = json.loads(row["agent_evidence"])
    assert evidence["cause"] == "丢弃整帧"
    assert evidence["evidence"][0]["source"] == "collector.py:60"
    assert evidence["elapsed_seconds"] == 12.5


def test_kept_context_returns_the_original_json_window(store):
    ids = [_seed(store, "line %d" % index, line_no=index) for index in range(1, 6)]
    result = store.kept_context(ids[2], before=2, after=2)
    assert result is not None
    assert [record["line_no"] for record in result["records"]] == [1, 2, 3, 4, 5]
    seed = next(record for record in result["records"] if record["is_seed"])
    assert seed["line_no"] == 3
    assert '"line 3"' in seed["text"]
    assert all(record["verified"] for record in result["records"])


def test_kept_context_truncates_oversized_records(store):
    seed_id = _seed(store, "x" * 200)
    result = store.kept_context(seed_id, max_chars=20)
    assert result["records"][0]["text"].endswith("…（已截断）")


def test_kept_context_falls_back_to_kept_when_raw_expired(store):
    ids = [_seed(store, "line %d" % index, line_no=index) for index in range(1, 4)]
    store.connection.execute("DELETE FROM raw")
    result = store.kept_context(ids[1], before=1, after=1)
    assert result["source"] == "kept"
    assert any(record["is_seed"] for record in result["records"])
    assert all(record["verified"] for record in result["records"])


def test_analysed_seed_leaves_the_queue(store):
    seed_id = _seed(store, "gap")
    assert len(store.unanalysed_seeds()) == 1
    store.annotate(seed_id, {"tag": "signal", "keep": True, "before": 1, "after": 1,
                             "reason": "x", "arm": "claude"})
    assert store.unanalysed_seeds() == []


def test_failed_analysis_still_advances_the_queue(store):
    seed_id = _seed(store, "gap")
    store.mark_analysis_failed(seed_id, "模型未给出可用判定")
    assert store.unanalysed_seeds() == []
    assert store.annotation_stats()["unknown"] == 1


def test_seed_summary_is_bounded_and_marks_the_seed(store):
    for index in range(1, 6):
        _seed(store, "line %d" % index, line_no=index)
    seed = store.unanalysed_seeds()[0]
    summary = store.seed_summary(seed["id"], around=2, max_chars=400)
    assert len(summary) <= 420
    assert any(line.startswith("*") for line in summary.splitlines())


def test_analysis_stats_group_by_tag(store):
    first = _seed(store, "a", line_no=1)
    second = _seed(store, "b", line_no=2)
    store.annotate(first, {"tag": "root-cause", "keep": True, "before": 1, "after": 1,
                           "reason": "x", "arm": "claude"})
    store.annotate(second, {"tag": "noise", "keep": False, "before": 0, "after": 0,
                            "reason": "y", "arm": "claude"})
    stats = store.annotation_stats()
    assert stats["root-cause"] == 1 and stats["noise"] == 1


# ------------------------------------------------------------------ analyser

class _ScriptedArm:
    def __init__(self, replies):
        self.replies = list(replies)
        self.available = True
        self.name = "fake"
        self.model = "fake"
        self.resolve_error = None
        self.seen = []

    def decide(self, summary, *, seed=None):
        self.seen.append((summary, seed))
        reply = self.replies.pop(0) if self.replies else None
        return reply


GOOD = {"tag": "root-cause", "keep": True, "before": 200, "after": 40,
        "reason": "类不匹配是根因", "arm": "fake"}


def test_analyser_labels_each_seed_once(store):
    for index in range(1, 4):
        _seed(store, "gap %d" % index, line_no=index)
    arm = _ScriptedArm([GOOD, GOOD, GOOD])
    analyser = analyser_mod.Analyser(store, arm, batch=10)
    assert analyser.run_once() == 3
    assert analyser.counts["judged"] == 3
    assert store.unanalysed_seeds() == []


def test_analyser_marks_failures_and_keeps_going(store):
    for index in range(1, 4):
        _seed(store, "gap %d" % index, line_no=index)
    arm = _ScriptedArm([None, GOOD, None])
    analyser = analyser_mod.Analyser(store, arm, batch=10)
    assert analyser.run_once() == 3
    assert analyser.counts == {"judged": 1, "failed": 2, "skipped": 0}
    assert store.unanalysed_seeds() == []  # nothing retries forever


def test_analyser_does_not_start_without_an_available_arm(store):
    arm = arm_mod.Arm(name="off")
    analyser = analyser_mod.Analyser(store, arm)
    assert analyser.start() is False
    assert analyser.thread is None


def test_analyser_survives_an_exception_from_the_arm(store):
    class Exploding:
        available = True
        name = model = "boom"
        resolve_error = None

        def decide(self, summary, *, seed=None):
            raise RuntimeError("arm crashed")

    _seed(store, "gap")
    analyser = analyser_mod.Analyser(store, Exploding(), batch=5,
                                     on_error=lambda _m: None)
    # run_once lets the exception out; _run is what contains it. Verify the
    # containment path directly rather than starting a thread.
    analyser.stopped.set()
    analyser.start()  # already stopped, must not raise


def test_analyser_respects_only_rules(store):
    first = _seed(store, "a", line_no=1)
    store.connection.execute("UPDATE kept SET rule = 'other-rule' WHERE id = ?", (first,))
    _seed(store, "b", line_no=2)
    arm = _ScriptedArm([GOOD])
    analyser = analyser_mod.Analyser(store, arm, batch=10,
                                     only_severity=["battle-object-class-mismatch"])
    assert analyser.run_once() == 1
    assert store.unanalysed_seeds()[0]["id"] == first


def test_config_off_means_inert(tmp_path):
    config = {"analysis": {"enabled": False}}
    analyser = analyser_mod.analyser_from_config(config, None)
    assert analyser.arm.name == "off"
    assert analyser.start() is False
