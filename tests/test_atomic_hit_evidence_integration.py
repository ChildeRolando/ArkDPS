"""Exercise production callbacks, detached fields, bounded read, final ACK and history."""
import json
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from test_atomic_hp_interval_integration import ROOT, ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(['node', '-e', """
const {run}=require('./tests/event_probe_atomic_shield_copy_fixture.js');
const result={};
for(const variant of ['cross_good','cross_change','cross_writer','rebase','rebase_extra','rebase_heal']){
 const mode=variant.startsWith('cross_')?'full':'partial';
 const report=run(mode,{variant,hitEvidence:true,owned:true});
 const direct=run(mode,{variant,hitEvidence:true});
 require('node:assert/strict').equal(JSON.stringify(report.events),JSON.stringify(direct.events));
 result[variant]=report;
}
console.log(JSON.stringify(result));"""], cwd=ROOT, check=True, text=True, encoding='utf8', capture_output=True,
                            timeout=60)
    return json.loads(result.stdout)


@pytest.mark.parametrize('case', ['cross_good', 'cross_change', 'cross_writer', 'rebase', 'rebase_extra', 'rebase_heal'])
def test_held_callbacks_own_both_endpoints_or_withhold_coverage(reports, case):
    report = reports[case]
    events, replay = report['events'], report['replay']
    assert report['ack'] == dict(acknowledged=len(events), error=None)
    assert report['mark']['atomic_hp_settlement_version'] == report['batch']['atomic_hp_settlement_version'] == 7
    assert replay['late_live_reads'] == 0 and all(replay['complete']) and all(replay['parent_complete'])
    assert len(replay['complete']) == 6 and len(replay['parent_complete']) >= 8
    hp, parts = atomic_settlement_resolutions(events, 8, 7, baseline_sequence=0)
    if case.startswith('cross_'):
        assert parts[1].shield == 40 and hp[2] == 5
        if case == 'cross_good':
            assert hp[1] == 0 and parts[1].terminal == 'alive' and parts[1].shield_total_known
        else:
            assert hp[1] is None and parts[1].terminal is None and not parts[1].shield_total_known
    else:
        assert parts[2].shield == 10
        assert parts[2].nominal == (None if case == 'rebase_heal' else 40)
        if case == 'rebase':
            assert hp[2] == 30 and parts[2].terminal == 'alive'
        else:
            assert parts[2].terminal is None


@pytest.mark.parametrize('case', ['cross_good', 'rebase'])
def test_fresh_and_terminal_coverage_agree_after_reread_and_persistence(case, reports, tmp_path):
    report = reports[case]
    _, _, capture, _ = ordinary(report, 'native_pc', capability=7)
    active = capture.sample()
    assert capture.sample() == active
    saved = terminal_history_roundtrip(report, tmp_path, capability=7)
    for stats in (active, saved):
        assert stats['atomic_hp_settlement_version'] == 7
        lane = stats['rows'][ROOT_CID]['settled_damage']
        assert lane['hp_evidence']['legacy_complete_hits'] == lane['hp_evidence']['unverified_hits'] == 0
        assert lane['hp_evidence']['canonical_hits'] == (2 if case == 'cross_good' else 1)
        assert lane['known_hp_damage'] == (5 if case == 'cross_good' else 30)
        assert lane['known_shield_damage'] == (40 if case == 'cross_good' else 10)
