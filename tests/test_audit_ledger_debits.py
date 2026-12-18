"""Observe C8 writers independently of release counters and payment eligibility."""
from copy import deepcopy
from runpy import run_path

import pytest

from atomic_hp import atomic_settlement_resolutions, unverified_debit_conflicts
from test_atomic_accumulator import ROOT, node


tool = run_path(str(ROOT / 'tools/audit_ledger_coverage.py'))


@pytest.fixture(scope='module')
def samples():
    return node("""
const {tree}=require('./tests/ledger_owner_roles_fixture');
const hit=[1,true,1,10];
const cases={
  split:[0,true,1,3,[0,false,4,-25],0,7],
  withheld:[0,true,1,10,[1,false,71,[0,true,1,10]],hit],
  mixed:[0,true,1,10,[1,false,71,-3,2],hit],
  two:[0,true,1,10,[1,false,71,2,0,3],hit],
  remote:[0,false,1,25,hit],
  local:[0,false,1,[0,true,1,10],25],
};
const out={};
for(const [key,plan] of Object.entries(cases)){
 const {batch,mark}=tree(plan);
 out[key]={...batch,after:0,through:mark.sequence,sequence:mark.sequence};
}
const shield=require('./tests/event_probe_atomic_shield_copy_fixture');
const {batch,mark}=shield.run('partial',{owned:true,hitEvidence:true,variant:'rebase_extra'});
out.rebase={...batch,after:0,through:mark.sequence,sequence:mark.sequence};
console.log(JSON.stringify(out));
""")


def review(batch):
    audit = tool['LedgerAudit']()
    audit.add(batch)
    return dict(audit.report(), history=None)


@pytest.mark.parametrize('case, paid, writes, denied, missing, count', [
    ('split', 10, 2, 0, 0, 0),
    ('rebase', 30, 1, 0, 0, 0),
    ('withheld', 20, 2, 10, 0, 0),
    ('mixed', 10, 1, 10, 2, 1),
    ('two', 10, 1, 10, 5, 2),
    ('remote', 10, 1, 0, 25, 1),
    ('local', 0, 0, 10, 25, 1),
])
def test_partition_by_real_writes_and_original(samples, case, paid, writes, denied, missing, count):
    report = review(samples[case])
    totals = report['observed_debits']
    assert totals['verified'] == report['totals']['hp'] == paid
    assert totals['verified_writes'] == writes
    assert totals['withheld'] == denied
    assert totals['withheld_writes'] == int(denied > 0)
    assert totals['without_original'] == totals['reported_unassigned'] == missing
    assert totals['without_original_writes'] == count
    assert totals['without_original_targets'] == totals['reported_unassigned_targets'] == int(count > 0)
    assert report['issues'].get('unassigned_debit_targets', 0) == int(count > 0)
    if count:
        example, = totals['examples']
        event = samples[case]['events'][example['commit'] - 1]
        body = event['proof']['atomic_hp_commit']
        assert body['transfers'][example['first_unlinked_write']][0] == example['frame']
        assert example['observed']['without_original'] == missing
        assert not tool['reconciled'](report)
    else:
        assert not totals['examples']


def silence(batch):
    batch['ledger_coverage'].update(orphan_targets=0, orphan_hp=0)
    batch.update(unbound_hp_frames=0, enemy_damage_unknown=0, damage_settlement_unlocalized_unknown=0)


@pytest.mark.parametrize('case', ['mixed', 'remote', 'local', 'two'])
def test_cleared_summaries_cannot_hide_a_writer(samples, case):
    batch = deepcopy(samples[case])
    baseline = review(batch)
    silence(batch)
    body = batch['events'][-1]['proof']['atomic_hp_commit']
    for target in body['targets']:
        target['unbound_hp_debit'] = target['unattributed_hp_debit'] = 0
    report = review(batch)
    assert report['totals'] == baseline['totals']
    seen = report['observed_debits']
    assert seen['reported_unassigned'] == 0
    assert seen['without_original'] == baseline['observed_debits']['without_original'] > 0
    assert report['issues']['unassigned_debit_targets'] == 1
    assert not tool['reconciled'](report)


@pytest.mark.parametrize('key, value, issue', [
    ('total_hp_debit', 12, 'target_debit_mismatch'),
    ('total_hp_debit', None, 'target_debit_mismatch'),
    ('unattributed_hp_debit', 2, 'unassigned_debit_targets'),
    ('unbound_hp_debit', -1, 'missing_debit_allocation'),
    ('unbound_hp_debit', None, 'missing_debit_allocation'),
    ('attributed_hp_debit', None, 'owner_debit_mismatch'),
    ('attributed_hp_debit', 9.999999, 'owner_debit_mismatch'),
    ('event_bound_hp_debit', 0, 'bound_debit_mismatch'),
    ('event_bound_hp_debit', 10.000001, 'bound_debit_mismatch'),
    ('event_bound_hp_debit', -1, 'bound_debit_mismatch'),
    ('event_bound_hp_debit', None, 'bound_debit_mismatch'),
])
def test_summary_cannot_generate_a_write_or_hide_a_discrepancy(samples, key, value, issue):
    batch = deepcopy(samples['withheld'])
    silence(batch)
    original = atomic_settlement_resolutions(batch['events'], 8, 8)
    before = review(batch)
    assert tool['reconciled'](before)
    body = batch['events'][-1]['proof']['atomic_hp_commit']
    target, = [t for t in body['targets'] if not t['verified']]
    target[key] = value
    report = review(batch)
    assert report['totals'] == before['totals']
    assert not report['observed_debits']['without_original']
    assert report['observed_debits']['withheld'] == 10
    assert report['issues'][issue] == 1
    assert not tool['reconciled'](report)
    assert atomic_settlement_resolutions(batch['events'], 8, 8) == original


def test_exchanging_denied_frame_claims_cannot_preserve_an_apparent_reconciliation(samples):
    batch = deepcopy(samples['withheld'])
    silence(batch)
    before = review(batch)
    body = batch['events'][-1]['proof']['atomic_hp_commit']
    frames = [f for f in body['frames'] if not body['targets'][f['target_index']]['verified']]
    assert [f['hp_loss'] for f in frames] == [0, 10]
    frames[0]['hp_loss'], frames[1]['hp_loss'] = 10, 0
    changed = review(batch)
    assert changed['totals'] == before['totals']
    assert changed['observed_debits']['withheld'] == 10
    assert changed['issues']['frame_debit_mismatch'] == 1
    assert not tool['reconciled'](changed)


def test_missing_original_limits_what_can_have_been_bound(samples):
    batch = deepcopy(samples['mixed'])
    before = review(batch)
    body = batch['events'][-1]['proof']['atomic_hp_commit']
    target, = [t for t in body['targets'] if not t['verified']]
    assert target['attributed_hp_debit'] == 12 and target['event_bound_hp_debit'] == 10
    assert not before['issues']['bound_debit_mismatch']
    target.update(event_bound_hp_debit=12, unbound_hp_debit=0)
    r = review(batch)
    assert r['totals'] == before['totals']
    assert r['issues']['bound_debit_mismatch'] == 1
    assert r['observed_debits']['without_original'] == 2


def test_owner_order_is_distinct_from_transfer_order_and_binding_may_be_denied():
    small = 2.0 ** -32
    amounts = {2: small, 3: small, 1: 2.0 ** 21}
    owners = [dict(frame_id=k, event_sequence=k, hp_loss=amounts[k], target_index=0) for k in (1, 2, 3)]
    owned = 0.0
    for frame in owners:
        owned += frame['hp_loss']
    assert (small + small) + amounts[1] != owned
    denied = dict(verified=False, attributed_hp_debit=owned, event_bound_hp_debit=owned, unbound_hp_debit=0)
    body = dict(targets=[denied], frames=owners)
    assert not unverified_debit_conflicts(body, amounts.__getitem__)
    denied.update(event_bound_hp_debit=0, unbound_hp_debit=owned)
    assert not unverified_debit_conflicts(body, amounts.__getitem__)
