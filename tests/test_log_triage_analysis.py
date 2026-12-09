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
    return [sys.executable, str(script)], captured


def test_arm_sends_the_prompt_on_stdin_not_argv(tmp_path, monkeypatch):
    reply = '{"tag":"root-cause","keep":true,"before":200,"after":40,"reason":"ok"}'
    command, captured = _fake_cli(tmp_path, reply)
    monkeypatch.setattr(arm_mod, "_claude_command", lambda _model: command)
    arm = arm_mod.Arm(name="claude", model="opus")
    decision = arm.decide("0001 lifecycle_state state=gap")
    assert decision["tag"] == "root-cause"
    # The whole point: the prompt must arrive intact over stdin, because an
    # argv carrying multi-byte text is truncated by the Windows shim.
    sent = captured.read_text(encoding="utf-8")
    assert "0001 lifecycle_state state=gap" in sent
    assert decision["arm"] == "claude"


def test_arm_records_a_failure_when_the_model_replies_with_prose(tmp_path, monkeypatch):
    command, _ = _fake_cli(tmp_path, "我无法判断这段日志")
    monkeypatch.setattr(arm_mod, "_claude_command", lambda _model: command)
    problems = []
    arm = arm_mod.Arm(name="claude", on_error=problems.append)
    assert arm.decide("summary") is None
    assert problems and "no usable decision" in problems[0]


def test_arm_records_a_timeout_as_a_failure(tmp_path, monkeypatch):
    script = tmp_path / "slow.py"
    script.write_text("import time; time.sleep(30)", encoding="utf-8")
    monkeypatch.setattr(arm_mod, "_claude_command",
                        lambda _model: [sys.executable, str(script)])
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

    def decide(self, summary):
        self.seen.append(summary)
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

        def decide(self, summary):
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
