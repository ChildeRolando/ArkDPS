"""Actual shared callbacks preserve lethal parent HP without inventing child damage."""
import json
from pathlib import Path
import subprocess

import pytest


@pytest.fixture(scope="module")
def reports():
    result = subprocess.run(
        ["node", str(Path(__file__).with_name("event_probe_lethal_parent_zero_child_fixture.js"))],
        capture_output=True, encoding="utf-8", timeout=30, check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("platform", ["native_pc", "android"])
def test_lethal_parent_and_complete_zero_child_preserve_only_actual_hp(reports, platform):
    report = reports[platform]["lethal_zero_child"]
    event, = report["events"]
    assert event["settlement_complete"] is True
    assert (event["amount"], event["hp_before"], event["hp_after"]) == (20, 20, 0)
    assert event["real_delta"] == -20
    assert event["nominal_amount"] == 30
    assert event["killed"] is True
    assert report["failures"] == []


@pytest.mark.parametrize("platform", ["native_pc", "android"])
def test_existing_scalar_and_nonlethal_children_still_conserve_hp(reports, platform):
    assert reports[platform]["no_child"]["known"] == 20
    report = reports[platform]["nonlethal_child"]
    assert report["known"] == 21
    assert all(event["settlement_complete"] for event in report["events"])


@pytest.mark.parametrize("platform", ["native_pc", "android"])
@pytest.mark.parametrize("fault", [
    "raw_overkill", "child_fake_delta", "shield_unknown", "parent_cancel",
    "source_uid", "target_uid", "clock", "multiwriter", "cross_thread", "revival",
])
def test_zero_child_cannot_clear_unverified_interference(reports, platform, fault):
    report = reports[platform][fault]
    assert not any(event["settlement_complete"] for event in report["events"]), fault
    assert report["failures"], fault
