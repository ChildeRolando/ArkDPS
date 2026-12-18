"""A full optional component budget cannot erase a C8 resource transaction."""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from atomic_resources import replay_resources, resource_journal
from event_probe import StreamGap
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary
from test_ledger_resource_coverage import audit, silent


@pytest.fixture(scope='module')
def capacity():
    return node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict');
const rows={};
for(const [key,config] of Object.entries({
  hp:{move:25},shield:{move:0,write:false,layers:[3,4]},heal:{move:-5,type:4,unit:false},
  mixed:{outer:'cross',move:0,write:false,layers:[3,4]},
  hit:{outer:'cross',move:-5,type:4,unit:false,fault:'omit_hit'},
  both:{outer:'cross',move:8,layers:[3,4],fault:'omit_all'},
  present:{outer:'cross',move:0,layers:[3,4],fault:''},
})){
  const options={fault:'omit_observation',...config};
  const sample=run(options),direct=run({...options,owned:false});
  assert.equal(JSON.stringify(sample.events),JSON.stringify(direct.events));
  assert.equal(sample.replay.late_live_reads,0);
  for(const r of [sample,direct]){
    assert.equal(r.mark.error,null);
    assert.equal(r.batch.transactions_open,0);
    assert.equal(r.ack.acknowledged,r.events.length);
  }
  rows[key]=sample;
}
console.log(JSON.stringify(rows));
""")


def analyze(report):
    records = report['events']
    instance = audit['LedgerAudit']()
    instance.add(dict(report['batch'], events=records, after=0, sequence=len(records), through=len(records)))
    return instance.report()


def test_real_utf8_budget_keeps_hp_when_the_only_layer_payload_is_too_large():
    # Use an ordinary supported identifier length and the real 2 MiB budget.
    # There is no budget override and no pre-existing player event in this root.
    report = node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
console.log(JSON.stringify(run({move:25,owned:false,layers:Array(2400).fill(1),keyPrefix:'盾'.repeat(196)})));
""")
    copy = report['mark']['atomic_shield_copy_diagnostics']
    assert report['mark']['error'] is None and copy['rejections'] == 0
    assert copy['positive_layers'] == copy['linked_layers'] == 2400
    assert report['ack']['acknowledged'] == 1
    event, = report['events']
    body = event['proof']['atomic_hp_commit']
    assert body['omitted_frames'] == [1] and body['component_omitted'] == 1
    trace = replay_resources(resource_journal(body))
    assert trace.writes == [(1, 0, 'hp', 100, 75, None)]
    assert trace.withheld == {0} and not trace.absorption
    batch = preflight_settlements([event], 8, 8)
    assert not batch.hp and not batch.components
    assert batch.gaps[1].hp and batch.gaps[1].missing_observation


@pytest.mark.parametrize('case,change', [('hp', 25), ('shield', None), ('heal', -5)])
def test_no_original_still_releases_the_root_and_actual_transfers(capacity, case, change):
    report = silent(capacity[case])
    event, = report['events']
    assert event['kind'] == 'atomic_hp_commit' and event['amount'] == 0
    body = event['proof']['atomic_hp_commit']
    assert body['component_omitted'] == 1 and body['omitted_frames'] == [1]
    assert not body.get('observations') and not body['components']
    assert all(not t['verified'] for t in body['targets'])
    trace = replay_resources(resource_journal(body))
    assert not trace.absorption and not trace.complete_shields
    assert trace.writes == ([] if change is None else [(1, 0, 'hp', 100, 100-change, None)])
    batch = preflight_settlements([event], 8, 8)
    loss = batch.losses[event['sequence']]
    assert loss.owners == (1,) and loss.may_hide_observation
    assert not batch.hp and not batch.components
    gap = batch.gaps[event['sequence']]
    assert gap.hp is (change == 25) and not gap.shield and gap.missing_observation
    review = analyze(report)
    assert review['issues']['omitted_component_frames'] == 1
    assert review['component_loss_examples'][0]['frames'] == [1]
    assert 'unassigned_shields' not in review


@pytest.mark.parametrize('case,missing', [('hit', [1]), ('mixed', [2]), ('both', [1, 2])])
def test_only_omitted_observations_raise_an_unassigned_gap(capacity, case, missing):
    report = silent(capacity[case])
    body = report['events'][-1]['proof']['atomic_hp_commit']
    assert body['omitted_frames'] == missing and body['component_omitted'] == len(missing)
    replay_resources(resource_journal(body))
    batch = preflight_settlements(report['events'], 8, 8)
    loss, = batch.losses.values()
    assert loss.may_hide_observation is (case != 'hit')
    assert loss.owners == tuple(missing)
    assert list(batch.hp.values()) == [10]
    assert bool(batch.gaps) is (case != 'hit')
    if batch.gaps:
        gap, = batch.gaps.values()
        assert gap.missing_observation and not gap.shield and gap.hp is (case == 'both')
    result = analyze(report)
    assert result['issues']['omitted_component_frames'] == len(missing)
    assert result['component_loss_examples'][0]['frames'] == missing


@pytest.mark.parametrize('legacy', [False, True])
def test_unknown_capacity_loss_cannot_create_zero_or_a_complete_stream(capacity, tmp_path, legacy):
    report = silent(capacity['mixed'])
    if legacy:
        del report['events'][-1]['proof']['atomic_hp_commit']['omitted_frames']
    _, observer, capture, raw = ordinary(report, 'native_pc', capability=8)
    live = capture.sample()
    assert observer.acknowledged == len(raw)
    observer.records = deepcopy(raw)
    assert capture.sample() == live
    for stats in (live, terminal_history_roundtrip(report, tmp_path, capability=8)):
        lane = stats['rows'][ROOT_CID]['settled_damage']
        assert lane['effective_damage'] == lane['known_hp_damage'] == 10
        assert lane['observed_hits'] == lane['effective_evidence']['verified_hits'] == 1
        assert not lane['effective_evidence']['stream_complete']
        assert stats['enemy_damage']['complete']
    review = analyze(report)
    sample, = review['component_loss_examples']
    assert sample['frames'] == (None if legacy else [2])
    assert sample['may_hide_observation'] and 'unassigned_shields' not in review
    assert not audit['reconciled'](dict(review, history=None))


@pytest.mark.parametrize('case,reference', [
    ('mixed', [1]), ('mixed', [True]), ('mixed', []), ('mixed', None), ('mixed', [0]),
    ('mixed', [2.0]), ('mixed', [3]), ('mixed', [1, 2]), ('hit', [2]), ('both', [2, 2]),
    ('present', []), ('present', [1]),
])
def test_missing_detail_cannot_also_be_a_retained_or_foreign_owner(capacity, case, reference):
    _, observer, capture, events = ordinary(capacity[case], 'native_pc', capability=8)
    body = events[-1]['proof']['atomic_hp_commit']
    body['omitted_frames'] = reference
    with pytest.raises(ValueError, match='atomic HP'):
        replay_resources(resource_journal(body))
    with pytest.raises(StreamGap, match='atomic HP'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert observer.acknowledged == capture.adapter.event_stream.sequence == 0


@pytest.mark.parametrize('fault', ['count_only', 'identity', 'payment', 'amount'])
def test_empty_receipt_or_omission_alone_grants_no_authority(capacity, fault):
    event, = deepcopy(capacity['shield']['events'])
    body = event['proof']['atomic_hp_commit']
    if fault == 'count_only':
        del body['omitted_frames']
    elif fault == 'identity':
        body['frames'][0]['target_uid'] = '2'
    elif fault == 'payment':
        body['targets'][0]['verified'] = True
    else:
        event['amount'] = 7
    with pytest.raises(ValueError, match='atomic HP'):
        preflight_settlements([event], 8, 8)
