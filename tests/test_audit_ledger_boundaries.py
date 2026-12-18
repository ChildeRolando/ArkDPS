"""C8 boundary sightings must not change the original settlements."""
from pathlib import Path
from runpy import run_path

import pytest

from test_atomic_accumulator import node


tool = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))
BoundaryAudit, BoundaryBatch = tool['BoundaryAudit'], tool['BoundaryBatch']


@pytest.fixture(scope='module')
def receipts():
    return node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const {f,enemy,source,spawn,writeHp,apply}=harness({main:true,hitEvidence:true,shieldExecute:true});
const target=enemy('enemy_boundary',518);
f.write(target.add(0x25),0);f.write(target.add(0x360),f.alloc());f.write(target.add(0x40),100n<<32n);
const hook=f.callback('Born',f.bObject),birth={threadId:1};
hook.onEnter.call(birth,[target]);f.write(target.add(0x25),1);hook.onLeave.call(birth);
let after=0;
const releases=[];
function flush(){
 const mark=f.mark(),raw=f.context.rpc.exports.readEvents(after,mark.sequence);
 releases.push({...raw,after,through:mark.sequence,sequence:mark.sequence});
 after=f.context.rpc.exports.ackEvents(mark.sequence).acknowledged;
}
function hit(second,hp){
 f.clock(second*30,BigInt(second)<<32n);
 const call=spawn(f.modifier(source,target,1,0,1),target);
 writeHp(target,hp);apply.onLeave.call(call);flush();
}
hit(2,80);
writeHp(target,95);writeHp(target,90);
hit(3,88);
writeHp(target,81);
hit(4,77);
writeHp(target,73);writeHp(target,77);
hit(5,69);
console.log(JSON.stringify(releases));
""")


def test_real_lightweight_writer_has_no_fictitious_outside_debits(receipts):
    audit = tool['LedgerAudit']()
    for batch in receipts:
        audit.add(batch)
    report = audit.report(include_observations=True)
    assert report['through'] == 9 and not report['issues']
    assert report['totals']['hp'] == report['observed_debits']['verified'] == 34
    assert report['totals']['writes'] == report['totals']['hits'] == 4
    assert 'observed_boundaries' not in audit.report()
    seen = report['observed_boundaries']
    # 80 -> 95 -> 90, 88 -> 81 and 77 -> 73 -> 77 between calls.
    # Even the identical endpoint pair hides two real writes.
    assert seen['by_edge']['atomic_hp_commit/atomic_hp_commit'] == dict(higher=1, lower=1, equal=1)
    assert [(x['previous']['hp'], x['current']['hp']) for x in seen['examples']] == [(80, 90), (88, 81)]
    assert not seen['stops']


def entry(uid='7', address='0x14000', seq=1):
    target = 'enemy_shared'
    proof = dict(version=1, source_method='BObject.Born', target=target, target_uid=uid,
                 target_instance=address, sequence_before_born=seq-1, sequence_after_born=seq-1,
                 epoch_after_born=seq*2, frame=seq, game_time=seq, fixed=str(seq << 32))
    return dict(kind='enemy_enter', sequence=seq, frame=seq, game_time=seq, target=target, target_instance=uid,
                hp_after=100, proof=dict(native_enemy_birth=proof))


def root(seq, before=100, after=85, uid='7', address='0x14000', verified=True, complete=True):
    target = dict(target_uid=uid, target_instance=address, hp_before=before, hp_after=after, verified=verified)
    return dict(sequence=seq, kind='atomic_hp_commit', frame=seq, game_time=seq,
                proof=dict(atomic_hp_commit=dict(targets=[target], complete=complete)))


def event(seq=3, kind='enemy_hp'):
    return dict(sequence=seq, frame=seq, game_time=seq, kind=kind, target='enemy_shared', target_instance='7',
                source=None, amount=0, proof=dict(method='Entity.OnAttributeDirty'), hp_before=85, hp_after=60)


def observe(rows, bindings=None):
    audit = BoundaryAudit()
    audit.add(rows, bindings or BoundaryBatch())
    return audit.report()


def test_distinct_instances_and_unbound_hp_edges():
    rows = [entry(), root(2), event(), entry('8', '0x18000', 4), root(5, uid='8', address='0x18000'),
            root(6, before=60), root(7, before=94, uid='8', address='0x18000')]
    report = observe(rows)
    assert report['counts'] == dict(bound_entries=2, equal=4, higher=1)
    assert report['by_edge']['enemy_hp/atomic_hp_commit'] == {'equal': 1}
    assert report['by_edge']['atomic_hp_commit/enemy_hp'] == {'equal': 1}
    assert [i['target_uid'] for i in report['examples']] == ['8']


@pytest.mark.parametrize('barrier', [
    root(3, uid='8'), root(3, address='0x20000'), root(3, verified=False),
    root(3, complete=False), root(3, uid=None, verified=False),
    event(kind='enemy_finish'), event(kind='enemy_reborn'), event(kind='enemy_fake_death'), event(kind='unknown'),
    dict(event(), hp_before=None), dict(event(), hp_before=True), dict(event(), target='enemy_other'),
    dict(event(), target_instance=None), dict(event(), target_uid='66'), dict(event(), enemy_regen_ticks=2),
    dict(event(), frame=1), dict(event(), game_time=1), dict(event(), proof={}),
    dict(event(), native_autochess_scope={}), dict(event(), native_autochess_scope=None),
    dict(event(), native_autochess_scope=dict(protocol_version=1, status='available', verified_same_frame=True,
                                             scope_key='round', phase=4, round=1, collection_mode='local',
                                             frame=3, game_time=3)),
    entry('8', '0x14000', 3), entry('7', '0x18000', 3), dict(entry(seq=3), proof={}),
])
def test_no_comparison_across_barriers(barrier):
    r = observe([entry(), root(2), barrier, root(4, before=70)])
    assert r['stops'] and not r['examples']
    assert r['by_edge'] == {'enemy_enter/atomic_hp_commit': {'equal': 1}}


def test_reused_identity_comparison_starts_at_new_entry():
    report = observe([entry(), root(2), entry(seq=3), root(4)])
    assert report['counts'] == {'bound_entries': 2, 'equal': 2}
    assert report['stops'] == {'new_entry': 1}


@pytest.mark.parametrize('fault', ['missing', 'born_after_entry', 'crossed_identity', 'unaligned'])
def test_no_admission_without_original_birth(fault):
    born = entry()
    proof = born['proof']['native_enemy_birth']
    if fault == 'missing':
        born['proof'].clear()
    elif fault == 'born_after_entry':
        proof['sequence_after_born'] = 3
    elif fault == 'crossed_identity':
        proof['target_uid'] = '9'
    else:
        proof['target_instance'] = '0x14001'
    r = observe([born, root(2), root(3, before=10)])
    assert r['counts'] == {'unbound_entries': 1, 'excluded_targets': 2}
    assert not r['by_edge']


def test_bound_finish_compare_once_and_close_after_commit():
    bindings = BoundaryBatch()
    bindings.claims[3] = 4
    bindings.ends.add((4, 0))
    rows = [entry(), root(2), event(kind='enemy_finish'), root(4, 85, 0), root(5, 0, 0)]
    r = observe(rows, bindings)
    assert r['counts'] == dict(bound_entries=1, equal=2, excluded_targets=1)
    assert r['stops'] == {'terminal': 1}
    assert 'atomic_hp_commit/enemy_finish' not in r['by_edge']


def test_claimed_rebase_is_not_a_second_external_change():
    from types import SimpleNamespace
    bindings = BoundaryBatch()
    bindings.bind(4, dict(frames=[]), SimpleNamespace(writes=[(8, 0, 'rebase', 85, 60, 3)]))
    r = observe([entry(), root(2), event(), root(4, 85, 60), root(5, 60, 51)], bindings)
    assert r['by_edge'] == {'enemy_enter/atomic_hp_commit': {'equal': 1},
                            'atomic_hp_commit/atomic_hp_commit': {'equal': 2}}


def test_limit_on_live_bindings_cannot_evict_an_earlier_instance(monkeypatch):
    monkeypatch.setitem(BoundaryAudit._entry.__globals__, 'MAX_TARGETS', 1)
    rows = [entry(), entry('8', '0x18000', 2), root(3, uid='8', address='0x18000'), root(4)]
    r = observe(rows)
    assert r['counts'] == dict(bound_entries=1, unbound_entries=1, equal=1, excluded_targets=1)


def test_overlapping_claims_are_not_adjacent():
    bindings = BoundaryBatch()
    bindings.claims[3] = 5
    r = observe([entry(), root(2), event(), root(4, 80), root(5, 90)], bindings)
    assert r['stops'] == {'overlap': 1}
    assert r['counts']['excluded_targets'] == 2 and not r['examples']


def test_late_receipt_does_not_join_a_new_life_with_the_same_uid_and_address():
    bindings = BoundaryBatch()
    bindings.claims[3] = 5
    bindings.first[5, 0] = 3
    r = observe([entry(), root(2), event(kind='enemy_finish'), entry(seq=4), root(5, 85, 0)], bindings)
    assert r['stops'] == {'new_entry': 1, 'overlap': 1}
    assert r['counts']['excluded_targets'] == 1 and not r['examples']


def test_report_is_bounded_and_does_not_backfill_the_missing_endpoints():
    rows = [entry()] + [root(i, before=90) for i in range(2, 89)]
    r = observe(rows)
    assert len(r['examples']) == 32 and r['counts'] == {'bound_entries': 1, 'lower': 1, 'higher': 86}
    assert set(r) == {'counts', 'by_edge', 'stops', 'examples'}
    assert set(r['examples'][0]) == {'entry', 'previous', 'current', 'target_uid'}
