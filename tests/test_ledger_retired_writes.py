"""Diagnostics for a denied finish are never a second resource movement."""
from copy import deepcopy
from pathlib import Path
from runpy import run_path

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_resources import replay_resources, resource_journal
from test_atomic_accumulator import node


@pytest.fixture(scope='module')
def writes():
    return node("""
const {run}=require('./tests/ledger_resource_flow_fixture');
const assert=require('node:assert/strict');
const batches={};
for(const retirement of ['writer_changed','writer_open','writer_uid','writer_zero','returned',
                          'rewrite','rewrite_restore','concurrent','notify']){
 const cfg={base:60,hp:25,retirement}, held=run(cfg), direct=run({...cfg,owned:false});
 assert.equal(held.replay.late_live_reads,0);
 assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events));
 assert.equal(JSON.stringify(held.batch.hp_context),JSON.stringify(direct.batch.hp_context));
 assert.equal(held.ack.acknowledged,held.events.length);
 const batch=held.batch;
 batches[retirement]={...batch,after:0,through:held.mark.sequence,sequence:held.mark.sequence};
}
console.log(JSON.stringify(batches));
""")


def audit(batch):
    tool = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))
    ledger = tool['LedgerAudit']()
    ledger.add(batch)
    return ledger.report()


@pytest.mark.parametrize('case,phase,before,after', [
    ('writer_changed', 'writer', 0, 7), ('writer_open', 'writer', 0, None),
    ('writer_uid', 'writer', 0, None), ('writer_zero', 'writer', 0, 0),
    ('returned', 'returned', 0, 0), ('rewrite', 'notification', 0, 0),
    ('rewrite_restore', 'notification', 0, 0), ('concurrent', 'foreign', None, None),
])
def test_rejected_writer_is_not_a_receipt(writes, case, phase, before, after):
    batch = writes[case]
    report = audit(batch)
    assert report['diagnostic_totals']['retired_writes'] == {phase: 1}
    row, = report['retired_writes']['samples']
    assert (row['phase'], row['before'], row['after']) == (phase, before, after)
    assert report['totals']['hp_hits'] == report['totals']['effective_hits'] == 0
    assert report['totals']['writes'] == (2 if case == 'returned' else 1)
    body = batch['events'][-1]['proof']['atomic_hp_commit']
    trace = replay_resources(resource_journal(body))
    assert trace.breaks == {0: (1, 'post_finish_hp_setter')} and trace.withheld == {0}
    assert trace.unchanged == ({1} if case == 'returned' else set())
    assert not report['retired_writes']['unsampled']
    assert 'retired_writes' not in audit(writes['notify'])


def test_lost_diagnostic_is_not_a_zero_or_a_transfer(writes):
    batch = deepcopy(writes['writer_zero'])
    del batch['hp_context'][:]
    assert audit(batch)['retired_writes'] == {'samples': [], 'unsampled': 1}


@pytest.mark.parametrize('field,value', [('frame_id', 99), ('finish_sequence', 22),
                                        ('after', True), ('phase', 'foreign'), ('phase', 'returned')])
def test_wrong_retry_correspondence_cannot_change_hp(writes, field, value):
    batch = deepcopy(writes['rewrite'])
    batch['hp_context'][0]['retired_write'][field] = value
    with pytest.raises(ValueError):
        audit(batch)
    hp, _ = atomic_settlement_resolutions(batch['events'], 8, 8)
    assert list(hp.values()) == [None]


def test_missing_boundary_is_not_an_interruption_at_cursor_zero(writes):
    batch = deepcopy(writes['writer_zero'])
    body = batch['events'][-1]['proof']['atomic_hp_commit']
    original = audit(batch)
    assert 'withheld_without_boundary' not in original
    del batch['hp_context'][:]
    (_, _, _, reason), = body.pop('interruptions')
    body.pop('write_windows', None)
    result = audit(batch)
    row, = result['withheld_without_boundary']
    assert row == dict(commit=batch['events'][-1]['sequence'], target=0,
                       target_uid=body['targets'][0]['target_uid'], writes=[0],
                       frames=[f['frame_id'] for f in body['frames']])
    assert 'resource_breaks' not in result
    expected = original['totals'].copy()
    assert expected.pop(reason) == 1
    assert result['totals'] == expected
    assert result['totals']['hp_hits'] == 0
