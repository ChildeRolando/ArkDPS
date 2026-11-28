"""A measured output interval survives a later unrelated HP debit, never authorizes it."""
import json
from pathlib import Path
import subprocess
from copy import deepcopy

import pytest
from acceptance.verify_live_events import _single_settlement_event


@pytest.fixture(scope="module")
def reports():
    completed = subprocess.run(
        ["node", str(Path(__file__).with_name("event_probe_closed_output_fixture.js"))],
        capture_output=True, encoding="utf-8", timeout=30, check=True,
    )
    return json.loads(completed.stdout)


@pytest.mark.parametrize("platform", ["native_pc", "android"])
def test_only_closed_output_interval_is_attributed(reports, platform):
    report = reports["live"][platform][0]
    assert report["endpoint"]["hp_before"] == 100
    assert report["endpoint"]["hp_after"] == 80
    event, = report["events"]
    assert event["kind"] == "damage_settlement"
    assert event["amount"] == 20
    assert event["settlement_complete"] is True
    assert (event["hp_before"], event["hp_after"], event["real_delta"]) == (100, 80, -20)
    proof = event["proof"]
    assert proof["evidence_method"] == "Entity.OnAfterOutputDamage+Entity.ApplyModifier"
    checkpoint = proof["output_callback_checkpoint"]
    assert checkpoint == {
        "version": 1, "method": "Entity.OnAfterOutputDamage", "returned": True,
        "source": event["source"], "source_character_uid": event["source_character_uid"],
        "target_uid": event["target_uid"], "frame": event["frame"], "game_time": event["game_time"],
        "hp_before": 100, "hp_after": 80, "real_delta": -20,
    }
    assert report["failures"] == []
    assert _single_settlement_event(event) is True


@pytest.mark.parametrize('fault', ['missing', 'method', 'returned', 'source', 'source_character_uid',
    'target_uid', 'frame', 'game_time', 'hp_before', 'hp_after', 'real_delta', 'boolean_uid', 'extra',
    'target_version', 'modifier_version'])
def test_independent_auditor_rechecks_closed_output_receipt(reports, fault):
    event = deepcopy(reports['live']['native_pc'][0]['events'][0])
    proof = event['proof']
    checkpoint = proof['output_callback_checkpoint']
    if fault == 'missing':
        proof.pop('output_callback_checkpoint')
    elif fault == 'method':
        proof['evidence_method'] = 'Unit.OnTakeDamage+Entity.ApplyModifier'
    elif fault == 'returned':
        checkpoint['returned'] = False
    elif fault in ('source', 'target_uid'):
        checkpoint[fault] += '_other'
    elif fault == 'boolean_uid':
        checkpoint['source_character_uid'] = True
    elif fault == 'extra':
        checkpoint['unowned'] = True
    elif fault == 'target_version':
        proof['target_callback_checkpoint']['version'] = True
    elif fault == 'modifier_version':
        proof['native_modifier_observation']['version'] = True
    else:
        checkpoint[fault] += 1
    with pytest.raises(ValueError, match='closed output checkpoint'):
        _single_settlement_event(event)


@pytest.mark.parametrize("platform", ["native_pc", "android"])
@pytest.mark.parametrize("index", range(1, 16))
def test_missing_or_unstable_output_interval_stays_unverified(reports, platform, index):
    report = reports["live"][platform][index]
    assert not any(event.get("settlement_complete") is True for event in report["events"]), report["fault"]
    if report["fault"] in {"calculated_fallback", "no_output"}:
        assert "endpoint" not in report


def test_actual_native_capture_contract_requires_no_late_read(reports):
    valid, source_changed, clock_changed, missing_checkpoint = reports["owned"]
    assert all(item["late_live_reads"] == 0 for item in reports["owned"])
    assert all(valid["completeness"])
    event, = valid["events"]
    assert event["amount"] == 20
    assert event["settlement_complete"] is True
    for report in [source_changed, clock_changed, missing_checkpoint]:
        assert not any(event.get("settlement_complete") is True for event in report["events"])
    assert "endpoint" not in missing_checkpoint
    assert False in missing_checkpoint["completeness"]
