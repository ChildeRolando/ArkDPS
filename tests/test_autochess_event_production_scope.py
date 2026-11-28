"""Actual shared event-production boundary with owned capture-time scope stamps."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('scenario', ['preparation', 'combat', 'uncertain', 'cycles', 'zero'])
def test_autochess_event_production_scope(platform, scenario):
    if not shutil.which('node'):
        pytest.skip('Node.js required for owned shared source fixture')
    result = subprocess.run(
        ['node', str(ROOT / 'tests/event_probe_production_scope_fixture.js'), platform, scenario],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = json.loads(result.stdout.splitlines()[-1])
    assert receipt['result'] == 'PASS'
    assert receipt['platform'] == platform and receipt['scenario'] == scenario
    assert receipt['realSharedRuntime'] is True and receipt['ownedStamps'] is True
    assert receipt['noGame'] is True and receipt['noNativeInactiveProofClaim'] is True


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('fault', ['unknown', 'wrong_clock', 'wrong_mode', 'fake_inactive'])
def test_uncertain_retained_scope_still_fails_strict_admission_without_ack(monkeypatch, platform, fault):
    from copy import deepcopy
    from event_probe import verified_partial_scope_prefix
    from event_stream import StreamGap
    from test_retained_partial_scope_prefix import acquired

    source, sample, _, evidence = acquired(monkeypatch, platform)
    record = evidence['partial_scope_prefix']['pages'][0]['batch']['events'][0]
    scope = record['native_autochess_scope']
    if fault in ('unknown', 'fake_inactive'):
        scope.update(status='unknown', verified_same_frame=False)
    elif fault == 'wrong_clock':
        scope['frame'] += 1
    else:
        scope['collection_mode'] = 'invalid'
    if fault == 'fake_inactive':
        record['native_inactive_witness'] = dict(version=1, state=0, verified=True)
    evidence['drain']['events'] = deepcopy(evidence['partial_scope_prefix']['pages'][0]['batch']['events'])
    before = list(source.commits)
    with pytest.raises(StreamGap, match='retained partial event'):
        verified_partial_scope_prefix(sample, evidence, previous_sequence=1)
    assert source.commits == before
