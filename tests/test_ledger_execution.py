"""The resource movements, Unit and Apply are three independent observations."""
from copy import deepcopy

import pytest

from atomic_hp import preflight_settlements
from event_probe import StreamGap
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary


@pytest.fixture(scope='module')
def roots():
    return node("""
const assert=require('node:assert/strict'),{run}=require('./tests/ledger_resource_flow_fixture');
const examples={};
for(const type of [1,2,3])for(const hp of [25,40,90])for(const mode of ['plain','order','absorb','copy']){
 const retirement=mode==='order'?'tree':mode==='absorb'?'rewrite':mode==='copy'?'writer_zero':null;
 const layers=mode==='absorb'?[2,3]:[],chunks=mode==='plain'?[]:[1,2,3];
 const opts={type,hp,retirement,layers,chunks,returnCode:1,fault:'no_formula'};
 const a=run(opts), b=run({...opts,owned:false});
 assert.equal(a.replay.late_live_reads,0);
 assert.equal(JSON.stringify(a.events),JSON.stringify(b.events));
 assert.equal(a.mark.error,null);
 examples[[type,hp,mode].join('.')]=a;
}
for(const [key,opt] of Object.entries({
 good:{}, fraction:{hp:25.125,base:40.5}, cancelled:{returnCode:0}, invalid:{returnCode:2}, unsigned:{returnCode:undefined},
 sign:{outcomeBits:25n<<32n}, mismatch:{outcomeBits:-(25n<<32n)+1n}, absent:{outcomeBits:0n},
 late:{fault:'late_change'}, early:{fault:'early_debit'},
 ...Object.fromEntries(['tree_change','tree_lost','writer_uid','writer_changed','writer_open','concurrent',
                         'tree_limit','tree_cross','tree_recycle','repeat','fake','reborn','recycle'].map(k=>[k,{retirement:k}]))
}))examples[key]=run({returnCode:1,hp:25,retirement:'tree',...opt});
for(const incoming of [15,45,55.125])for(const layers of [[],[3,4]])for(const hp of [6,100]){
 const options={base:40,incoming,layers,hp,returnCode:1,retirement:'tree'};
 const id=[incoming,layers.length,hp].join('/');
 examples['bound'+id]=run(options);
 examples['free'+id]=run({...options,fault:'no_formula'});
}
console.log(JSON.stringify(examples));
""")


def data(report):
    return report['events'][-1]['proof']['atomic_hp_commit']


@pytest.mark.parametrize('kind,school', [(1,'physical'), (2,'arts'), (3,'true')])
@pytest.mark.parametrize('balance', [25,40,90])
@pytest.mark.parametrize('mode', ['plain','order','absorb','copy'])
def test_amount_survives_writer_partition_and_receipt_order(roots, kind, school, balance, mode):
    report = roots[f'{kind}.{balance}.{mode}']
    _, observer, capture, raw = ordinary(report, 'native_pc', capability=8)
    before = deepcopy(raw)
    stats = capture.sample()
    shield = 5 if mode == 'absorb' else 0
    hp = min(balance, 40 - shield)
    lane, = [row['settled_damage'] for row in stats['rows'].values()]
    assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == shield
    assert lane['observed_damage'] == 40
    assert lane['effective_damage'] == hp + shield
    assert lane['effective_damage_by_type'] == {school: hp + shield}
    assert lane['mitigation_matched_hits'] == 0
    assert lane['overkill_damage'] == 40 - hp - shield
    observer.records = deepcopy(raw)
    assert capture.sample() == stats and raw == before and observer.acknowledged == len(raw)


@pytest.mark.parametrize('case,hp,amount', [('good',25,40), ('fraction',25.125,40.5)])
def test_aggregate_and_history_preserve_money_and_keep_target_discontinuity(roots, tmp_path, case, hp, amount):
    report = roots[case]
    assert data(report)['targets'][0]['verified'] is False
    assert data(report)['interruptions']
    batch = preflight_settlements(report['events'],8,8)
    assert batch.hp == {2:hp} and not batch.gaps
    assert not batch.resources[3].hp_reconciled
    saved = terminal_history_roundtrip(report, tmp_path, capability=8)
    owner, = [e['source'] for e in report['events'] if e['kind'] == 'damage_settlement']
    row = saved['rows'][owner]
    assert row['settled_damage']['observed_damage'] == amount
    assert row['settled_damage']['overkill_damage'] == amount - hp


@pytest.mark.parametrize('case', ['cancelled','invalid','unsigned','sign','mismatch','absent','early',
    'tree_change','tree_lost','writer_uid','writer_changed','writer_open','concurrent','tree_limit',
    'tree_cross','tree_recycle','repeat','fake','reborn','recycle'])
def test_unbound_execution_never_creates_a_payment(roots, case):
    batch = preflight_settlements(roots[case]['events'],8,8)
    assert not any(v is not None for v in batch.hp.values())
    assert all('execution' not in row for row in data(roots[case])['components'])


@pytest.mark.parametrize('incoming', [15,45,55.125])
@pytest.mark.parametrize('layers,shield', [(0,0), (2,7)])
@pytest.mark.parametrize('hp', [6,100])
def test_consumed_amount_uses_unit_output_or_first_layer_never_the_offer(roots, incoming, layers, shield, hp):
    key = f'{incoming}/{layers}/{hp}'
    for kind in ('bound','free'):
        report = roots[kind + key]
        _, _, capture, _ = ordinary(report,'native_pc',capability=8)
        row, = capture.sample()['rows'].values()
        lane = row['settled_damage']
        paid = min(hp, incoming-shield)
        assert lane['known_hp_damage'] == paid and lane['known_shield_damage'] == shield
        assert lane['observed_damage'] == incoming
        assert lane['effective_damage'] == paid + shield
        assert lane['overkill_damage'] == incoming - paid - shield
        if kind == 'free':
            assert lane['mitigation_matched_hits'] == 0


def test_conflicting_amount_does_not_erase_an_independent_hp_payment(roots):
    batch = preflight_settlements(roots['late']['events'],8,8)
    assert batch.hp[2] == 25
    assert batch.components[2].nominal is None


@pytest.mark.parametrize('field,bad', [
    ('version',True), ('completed',1), ('cancel',False), ('unit_return_at',1), ('signed_open','-1'),
    ('signed_close','-25'), ('offer','171798691841'), ('remainder','0'), ('unknown',0)])
def test_changed_input_not_acknowledged(roots, field, bad):
    report = deepcopy(roots['2.25.order'])
    data(report)['components'][0]['execution'][field] = bad
    _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
    with pytest.raises(StreamGap):
        capture.sample()
    assert observer.acknowledged == 0
    assert not capture.adapter.event_stream.statistics.settled


@pytest.mark.parametrize('field,value', [
    ('target_instance','wrong'), ('target_uid','999'), ('total_hp_debit',26),
    ('event_bound_hp_debit',0), ('unattributed_hp_debit',1)])
def test_independent_original_cannot_override_inconsistent_physical_evidence(roots, field, value):
    report = deepcopy(roots['2.25.order'])
    data(report)['targets'][0][field] = value
    _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
    with pytest.raises(StreamGap):
        capture.sample()
    assert not observer.acknowledged


def test_final_quality_retains_counts_and_not_transport_data(roots, tmp_path, monkeypatch):
    import test_atomic_hp_interval_integration as integration
    import json

    quality = integration.quality
    report = roots['1.25.order']
    coverage = deepcopy(report['batch']['ledger_coverage'])
    coverage['gaps']['unrecognized.text'] = 1
    coverage['non_enemy_samples'] = ['private value']
    monkeypatch.setattr(integration, 'quality', lambda *args, **kw:
                        dict(quality(*args, **kw), ledger_coverage=coverage))
    stats = terminal_history_roundtrip(report, tmp_path, capability=8)
    assert stats['rows']
    saved, = tmp_path.glob('*.json')
    record = json.loads(saved.read_text(encoding='utf-8'))
    checks = record['metadata']['pc_settlement_checks']
    assert checks['sequence'] == len(report['events'])
    assert checks['hits'] == 1 and checks['execution'] == {'hp':1, 'amount':1}
    assert checks['gaps']['nominal.formula_missing'] == 1
    assert checks['gaps']['hp.post_finish_hp_setter'] == 1
    assert 'unrecognized.text' not in checks['gaps'] and 'non_enemy_samples' not in checks


def test_foreign_or_invalid_counters_are_never_used_for_history(roots):
    from battle_lifecycle import _pc_settlement_checks
    fence = roots['good']['mark']
    sample = {'battle_metadata': {'platform':'native_pc','stage_id':fence['native_stage_id']}}
    seq = fence['sequence']
    assert _pc_settlement_checks(sample, fence, fence, seq)['hits'] == 1
    from battle_lifecycle import _pc_tail_checks
    legacy = deepcopy(fence)
    del legacy['ledger_coverage']['history_version']
    assert _pc_settlement_checks(sample, legacy, legacy, seq) is None
    assert _pc_tail_checks(sample, fence, legacy, fence, seq) is None
    assert _pc_tail_checks(sample, fence, dict(fence,sequence=seq-1), fence, seq) is None
    mismatch = deepcopy(fence)
    mismatch['ledger_coverage']['gaps']['hp.identity'] = 1
    assert _pc_tail_checks(sample, fence, fence, mismatch, seq) is None
    for changed in (dict(sequence=0), dict(native_identity={}), dict(atomic_hp_settlement_version=7),
                    dict(ledger_coverage=dict(version=1,hits=False)),
                    dict(ledger_coverage=dict(version=1,hits=1,gaps={'hp.identity':2}))):
        assert _pc_settlement_checks(sample, fence, dict(fence, **changed), seq) is None


def test_nested_payments_do_not_borrow_endpoints_or_consume_another_owners_budget():
    reports = node("""
const {tree}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict'), vm=require('node:vm');
const plan=[0,true,1,4,[1,true,2,4,5],[1,true,3,6],3];
let installed=false;
function limit({f}){
 if(installed)return;
 installed=true;
 vm.runInContext(`
  const costBeforeTest=atomicComponentBudgetAfter;
  atomicComponentBudgetAfter=(fact,used,sole)=>fact.execution?atomicComponentLimit+1:costBeforeTest(fact,used,sole);
 `,f.context);
}
const full=tree(plan,true,null,null,1), live=tree(plan,false,null,null,1);
assert.deepEqual(JSON.stringify(full.events),JSON.stringify(live.events));
const limited=tree(plan,true,null,limit,1), old=tree(plan);
assert.equal(JSON.stringify(limited.events),JSON.stringify(old.events));
console.log(JSON.stringify([full,limited,tree([0,true,1,4,[0,true,2,5],3],true,null,null,1)]));
""")
    full, limited, shared = reports
    for report in (full, limited):
        batch = preflight_settlements(report['events'],8,8)
        assert sorted(batch.hp.values()) == [6,7,9]
        assert data(report)['component_omitted'] == 0
        for key, component in batch.components.items():
            assert component.nominal == (batch.hp[key] if report is full else None)
    # Nested writers on the same target: the outer interval contains a
    # debit that does not belong to it. Never price the outer offer from it.
    batch = preflight_settlements(shared['events'],8,8)
    assert sorted(batch.hp.values()) == [5,7]
    assert [x.nominal for x in batch.components.values() if x.nominal is not None] == [5]


@pytest.mark.parametrize('case', ['good','1.25.plain','2.25.order','3.25.absorb','3.90.order',
                                  'tree_change','free45/0/6','bound45/2/6'])
def test_offline_replay_separates_missing_payment_from_scope_observation(roots,case):
    from pathlib import Path
    from runpy import run_path
    audit = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))
    report = roots[case]
    n = len(report['events'])
    batch = dict(report['batch'],after=0,through=n,sequence=n)
    ledger = audit['LedgerAudit']()
    ledger.add(batch)
    summary = ledger.report(include_observations=True)
    assert not summary['issues']
    if case == 'tree_change':
        assert summary['gaps']['hp'] == 1 and summary['totals']['effective'] == 0
        return
    assert all(summary['gaps'][k] == 0 for k in ('hp','nominal','shield','terminal'))
    assert summary['totals']['effective'] > 0
    if case == '2.25.order':
        assert summary['totals']['overkill'] == 15
        assert summary['diagnostic_totals']['gaps']['hp.post_finish_hp_setter'] == 1
    altered = deepcopy(batch)
    altered['ledger_coverage'].setdefault('execution',dict(hp=0,amount=0))['amount'] += 1
    with pytest.raises(ValueError,match='independent receipt counts disagree'):
        audit['LedgerAudit']().add(altered)
