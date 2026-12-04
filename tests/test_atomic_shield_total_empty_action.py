"""An exact empty stock action list is a closed no-op, never a shield sum."""
from copy import deepcopy
import json
import subprocess

import pytest

from test_atomic_shield_total_integration import ROOT, ROOT_CID, POSITIVE_AMOUNTS, ordinary, resolve, assert_lane
from shield_consumer_wire_overlay import with_consumer_totals

FAULTS = ('nonempty_outside_buff','header_changed','count_changed','class_changed','closing_class_changed','temporary_scope','snapshot_changed',
          'opening_snapshot_mismatch','missing_close','prior_failure','bad_return','hotfix')


@pytest.fixture(scope='module')
def reports():
    driver = """
const {run}=require('./tests/shield_native_contract_variant_fixture');
const result={};
for(const owned of [false,true]){
 for(const mode of ['mixed','multilayer','zero_block'])
  result[owned+':'+mode]=run(mode,{owned});
 for(const emptyActionFault of %s)
  result[owned+':'+emptyActionFault]=run('mixed',{owned,emptyActionFault});
}
for(const owned of[false,true])for(const mode of['pure','zero_lethal'])result[owned+':'+mode]=require('./tests/event_probe_shield_total_empty_action_fixture').run(mode,{owned});
process.stdout.write(JSON.stringify(result));
""" % json.dumps(FAULTS)
    completed = subprocess.run(['node','-e',driver],cwd=ROOT,check=True,capture_output=True,
                               text=True,encoding='utf-8',timeout=60)
    output=json.loads(completed.stdout)
    for owned in ('false','true'):
        for mode in ('pure','zero_lethal'):
            output[owned+':'+mode]=with_consumer_totals(output[owned+':'+mode],
                {ROOT_CID:POSITIVE_AMOUNTS[mode]},block_counts={ROOT_CID:0 if mode=='zero_lethal'else 1})
    return output


@pytest.mark.parametrize('owned',[False,True])
@pytest.mark.parametrize('mode',('mixed','multilayer','zero_block'))
def test_empty_event_one_native_interval_closes_without_creating_a_block_or_changing_money(reports, owned, mode):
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
    empty_snapshots=[row for row in report['snapshots']if row['event']==1]
    assert empty_snapshots and all(row['context_extra']=='0'for row in empty_snapshots)
    action = max(i for i,x in enumerate(report['trace']) if x['label']=='action_util' and x['event']=='entry')
    unit = next(i for i,x in enumerate(report['trace']) if x['label']=='unit' and x['event']=='entry')
    unit_end=next(i for i,x in enumerate(report['trace'])if x['label']=='unit'and x['event']=='leave')
    assert unit < action < unit_end
    observer, capture, _ = ordinary(report)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert_lane(lane,nominal=nominal,hp=hp,shield=shield,overkill=overkill)
    assert observer.acknowledged == report['mark']['sequence'] and report['events'] == raw
    if owned:
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        assert report['replay']['owned_read_failures'] == report['replay']['projection_failures'] == []


@pytest.mark.parametrize('owned',[False,True])
@pytest.mark.parametrize('mode',('pure','zero_lethal'))
def test_historical_unbound_prefix_is_only_a_consumer_contract(reports,owned,mode):
    report=reports[f'{str(owned).lower()}:{mode}']
    assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    nominal,hp,shield,terminal,overkill=POSITIVE_AMOUNTS[mode]
    observer,capture,_=ordinary(report)
    assert_lane(capture.sample()['rows'][ROOT_CID]['settled_damage'],nominal=nominal,hp=hp,shield=shield,overkill=overkill)
    assert observer.acknowledged==report['mark']['sequence']


@pytest.mark.parametrize('owned',[False,True])
@pytest.mark.parametrize('fault',FAULTS)
def test_zero_action_interval_cannot_hide_an_unclosed_or_changed_owner(reports, owned, fault):
    _,_,control,_,decision=resolve(reports[f'{str(owned).lower()}:mixed'])
    assert control['version']==3 and decision.shield_total_authority=='modifier_extra_data'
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
