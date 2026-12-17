"""Clock/identity controls use a tiny artificial log. They never count as client runs."""
from datetime import datetime, timezone
import json

import pytest

from acceptance.local_runtime import ark43_evidence as proof


def test_published_scope():
    saved = json.loads(proof.REFERENCE.read_bytes())
    assert saved["series"] == proof.SERIES
    assert saved["actual_client_executions"] == 0
    assert saved["normal_terminal_pass"] is False and saved["network_isolation"] == "unverified"
    assert saved["ending"] == "sandbox_leave"
    assert tuple(r["run_id"] for r in saved["evidence"]) == proof.RUNS
    assert len({b["battle_id"] for r in saved["evidence"] for b in r["rounds"]}) == 6
    for record in saved["evidence"]:
        assert record["root_exit"] == "0x00000000" and record["listeners_released"]
        assert record["sdk_exit"] == "0xC0000005" and record["original_runtime_ready"] is False
        assert record["service_exit"] == {"database": 0, "service": 1}
        assert len(record["receipt_sha256"]) == 5 and len(record["service_sha256"]) == 3


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "log"
    origin = 116444736000000000
    root = dict(birth_filetime=origin + 10**7, exit_filetime=origin + 50 * 10**7)
    co = dict(game_startup=dict(state="ready", confirmed_at=10), service_clock_s=[3, 4, 5, 6],
              rounds=[], sandbox_leaves=[], normal_terminal="unverified", sandbox_leave_observed=True, error=None)
    for n in (1, 2):
        identity = dict(battle_id=str(n), session=str(n), round=n)
        playing = dict(ok=True, stage_input="wk_armor_5", phase="replay")
        co["rounds"].append(dict(**identity, started_ns=(10*n+1)*10**9, start_status=dict(playing, frame=0),
                                 hit_status=dict(playing, frame=12)))
        ended = dict(ok=True, phase="ended", replay=dict(active="0"), home_sync_s=10*n+8, frame=13)
        co["sandbox_leaves"].append(dict(**identity, issued_ns=(10*n+7)*10**9, status=ended))
    entries = [*zip(co["service_clock_s"], proof.LOGIN), (18, "account/syncStatus"), (28, "account/syncStatus")]
    with path.open("w", encoding="utf8") as f:
        for t, route in entries:
            stamp = datetime.fromtimestamp(t, timezone.utc).strftime("%d/%b/%Y:%H:%M:%S %z")
            f.write(f"[{stamp}] 127.0.0.1 POST /{route} 200 100\n")
    return path, root, co


def test_paired_returns(sample):
    assert [r["home_sync_s"] for r in proof.link_access(*sample)[1]] == [18, 28]


@pytest.mark.parametrize("error,reason", [
    ("selftest", "login_chain"), ("missing_sync", "return_sync"), ("foreign", "scene_identity"),
    ("reordered", "return_sync"), ("wrong_stage", "scene_identity"), ("missing_lobby", "login_chain"),
    ("missing_end", "missing_rounds"), ("failed_login", "login_chain"), ("after_exit", "return_sync"),
])
def test_reject_unmatched_receipts(sample, error, reason):
    path, root, co = sample
    if error == "selftest":
        root["birth_filetime"] += 6 * 10**7
    elif error == "missing_sync":
        path.write_text("\n".join(path.read_text().splitlines()[:-1])+"\n")
    elif error == "foreign":
        co["sandbox_leaves"][1]["battle_id"] = "other"
    elif error == "reordered":
        co["rounds"][1]["started_ns"] = 16 * 10**9
    elif error == "wrong_stage":
        co["rounds"][0]["start_status"]["stage_input"] = "other"
    elif error == "missing_lobby":
        co["game_startup"]["state"] = "timeout"
    elif error == "missing_end":
        co["sandbox_leaves"].pop()
    elif error == "after_exit":
        root["exit_filetime"] -= 23 * 10**7
    else:
        path.write_text(path.read_text().replace("login 200", "login 500"))
    with pytest.raises(proof.policy.Refusal, match=reason):
        proof.link_access(*sample)
