"""Rejected scope diagnostics never authorize an unknown event or advance ACK."""
import json
import os
from pathlib import Path
import subprocess

import pytest

import event_probe as probe
from test_partial_prefix_failure_context import held_case, rejected


def diagnostic():
    return dict(version=1, stage=3, revision=5, mode_epoch=1, graph_status=8, graph_index=17)


def test_native_guard_failure_uses_existing_slot_without_accepting_combat_cleanup():
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, ARKDPS_WARM_FINISH_TYPED='1')
    result = subprocess.run(['node', 'tests/native_pc_warm_noncombat_finish_fixture.js'], cwd=root,
                            env=env, capture_output=True, text=True, check=True, timeout=30)
    rows = {row['name']: row for row in json.loads(result.stdout)['rows']}
    unknown = rows['combat_unknown']
    assert unknown['sequence'] == 1 and unknown['events'][0]['scope'] == 'unknown'
    assert unknown['allowed'] is False and unknown['late_live_reads'] == 0
    failure = unknown['events'][0]['rejection']
    assert probe.sanitize_scope_rejection(failure) == failure
    assert failure['stage'] == 3 and failure['graph_status'] == 8 and failure['graph_index'] >= 0
    # Successful independent noncombat proof still omits before sequence; the
    # failure label cannot create a noncombat permission.
    assert rows['members_prepare']['sequence'] == 0 and rows['members_prepare']['allowed'] is True


def test_rejected_partial_prefix_keeps_owned_scope_slot_but_never_acks(monkeypatch):
    source, sample, evidence = held_case(monkeypatch, 'scope_stamp_invalid')
    evidence['partial_scope_prefix']['pages'][0]['batch']['events'][1]['native_autochess_scope']['rejection'] = diagnostic()
    error, context = rejected(sample, evidence)
    assert context['partial_prefix']['scope_rejection'] == diagnostic()
    assert probe.sanitize_partial_prefix_failure(context['partial_prefix']) == context['partial_prefix']
    assert source.commits == [0, 1]


@pytest.mark.parametrize('change', [dict(version=True), dict(stage=7), dict(revision=-1),
    dict(mode_epoch='1'), dict(graph_status=11), dict(graph_index=4096), dict(path='PRIVATE')])
def test_scope_failure_rejects_unbounded_or_private_fields(change):
    assert probe.sanitize_scope_rejection(dict(diagnostic(), **change)) is None
