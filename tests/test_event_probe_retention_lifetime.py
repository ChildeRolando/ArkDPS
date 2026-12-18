"""Production callback ownership across rounds, frames and delayed consumers."""
import json
from pathlib import Path
import subprocess

import pytest


@pytest.mark.parametrize("platform", ["native_pc", "android"])
def test_retained_caches_retire_without_changing_events_or_ack(platform):
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run(
        ["node", str(root / "tests/event_probe_retention_lifetime_fixture.js"), platform],
        cwd=root, capture_output=True, text=True, timeout=30,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    report = json.loads(run.stdout)
    assert report == dict(
        status="PASS_RETENTION_LIFETIME", platform=platform, rounds=100,
        canonical_events=200, delayed_formula_consumers=True,
        inflight_batch_preserved=True, pointer_reuse_isolated=True,
        diagnostics_pure=True, journal_counters=True, reset_interruption_idempotent=True, eager_reset=True,
    )


def test_native_queue_discard_retires_uncommitted_atomic_hits_without_ack():
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run(
        ["node", str(root / "tests/event_probe_atomic_queue_reset_fixture.js")],
        cwd=root, capture_output=True, text=True, timeout=30,
    )
    assert run.returncode == 0, run.stdout + run.stderr


def test_c8_has_no_frame_shield_cache_and_preserves_friendly_and_unclocked_observations():
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run(
        ["node", str(root / "tests/ledger_shield_retention_fixture.js")],
        cwd=root, capture_output=True, text=True, timeout=30,
    )
    assert run.returncode == 0, run.stdout + run.stderr
