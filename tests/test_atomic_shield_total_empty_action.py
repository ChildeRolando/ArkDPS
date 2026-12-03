"""An exact empty stock action list is a closed no-op, never a shield sum."""
from copy import deepcopy
import json
import subprocess

import pytest

from test_atomic_shield_total_integration import ROOT, ROOT_CID, POSITIVE_AMOUNTS, ordinary, resolve, assert_lane

FAULTS = ('nonempty_outside_buff','header_changed','count_changed','class_changed','closing_class_changed','temporary_scope','snapshot_changed',
          'opening_snapshot_mismatch','missing_close','prior_failure','bad_return','hotfix')


@pytest.fixture(scope='module')
def reports():
    driver = """
const {run}=require('./tests/event_probe_shield_total_empty_action_fixture');
const result={};
for(const owned of [false,true]){
 for(const mode of ['mixed','pure','multilayer','zero_block','zero_lethal'])
  result[owned+':'+mode]=run(mode,{owned});
 for(const emptyActionFault of %s)
  result[owned+':'+emptyActionFault]=run('mixed',{owned,emptyActionFault});
}
process.stdout.write(JSON.stringify(result));
""" % json.dumps(FAULTS)
    completed = subprocess.run(['node','-e',driver],cwd=ROOT,check=True,capture_output=True,
                               text=True,encoding='utf-8',timeout=60)
    return json.loads(completed.stdout)


@pytest.mark.parametrize('owned',[False,True])
@pytest.mark.parametrize('mode',POSITIVE_AMOUNTS)
def test_empty_native_prefix_closes_without_creating_a_block_or_changing_money(reports, owned, mode):
    report = reports[f'{str(owned).lower()}:{mode}']
    raw = deepcopy(report['events'])
    nominal, expected_hp, shield, terminal, overkill = POSITIVE_AMOUNTS[mode]
    _, _, fact, hp, decision = resolve(report)
    assert fact['version'] == 3 and decision.shield_total_authority == 'modifier_extra_data'
    assert decision.shield_total_known and decision.shield == shield and hp == expected_hp
    assert decision.nominal == nominal and decision.terminal == terminal
    expected_blocks = 0 if mode=='zero_lethal' else 2 if mode=='multilayer' else 1
    assert fact['shield_total']['block_count'] == expected_blocks
    assert sum(int(x['absorbed_bits']) for x in fact['shield_total']['layer_bits']) == int(fact['shield_total']['return_bits'])
    action = next(i for i,x in enumerate(report['trace']) if x['label']=='action_util' and x['event']=='entry')
    unit = next(i for i,x in enumerate(report['trace']) if x['label']=='unit' and x['event']=='entry')
    assert action < unit
    observer, capture, _ = ordinary(report)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert_lane(lane,nominal=nominal,hp=hp,shield=shield,overkill=overkill)
    assert observer.acknowledged == report['mark']['sequence'] and report['events'] == raw
    if owned:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        assert report['replay']['owned_read_failures'] == report['replay']['projection_failures'] == []


@pytest.mark.parametrize('owned',[False,True])
@pytest.mark.parametrize('fault',FAULTS)
def test_zero_action_interval_cannot_hide_an_unclosed_or_changed_owner(reports, owned, fault):
    report = reports[f'{str(owned).lower()}:{fault}']
    _, _, fact, hp, decision = resolve(report)
    if owned:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        assert report['replay']['owned_read_failures'] == report['replay']['projection_failures'] == []
    note = report['batch']['hp_context'][0]['shield_total_capture']
    if fault=='temporary_scope':
        # Observing a genuine intermediate foreign round also invalidates
        # root event binding; restoring the bytes cannot repair that gap.
        assert fact is None and decision is None and hp is None
        assert note['reason'] == 'clock_changed' and note['stage'] == 'action_util'
        return
    assert 'shield_total' not in fact and decision.shield_total_authority is None
    assert hp == 30 and fact['shield_layers'] and fact['nominal']['amount'] == 40
    assert note['status'] == 'unverified' and note['reason'] is not None
    if fault=='prior_failure':
        assert note['reason'] == 'writer_observed' and note['stage'] == 'lua'
    if fault=='hotfix':
        assert note['gate'] == 'ActionUtil.__Hotfix0_RunActions'
    observer, capture, _ = ordinary(report)
    assert_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'],nominal=40,hp=30,shield=10,overkill=0)
    assert observer.acknowledged == report['mark']['sequence']
