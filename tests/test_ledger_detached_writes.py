"""An observed setter can lack an Apply on its own enemy. Never borrow another hit."""
from copy import deepcopy

import pytest

from atomic_hp import ResourceGap, preflight_settlements
from atomic_resources import replay_resources, resource_journal
from event_stream import StreamGap
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary
from test_ledger_resource_coverage import audit, silent


@pytest.fixture(scope='module')
def cases():
    return node("""
const {run}=require('./tests/ledger_detached_fixture');
const mix=[['write',90],['write',100],['write',100]];
const plan={
 mix:[mix], solo:[mix,{pay:false}], wrap:[mix,{pay:false,wrap:true}],
 heal:[[['write',115],['write',115]]], zero:[[['write',100]],{pay:false}],
 rebase:[[['rebase',75]]], finish:[[['finish',0]]],
 alias:[[['write',90]],{alias:true}],
 two:[[['write',90],['other',80],['write',95]]],
 inter:[[['apply',90],['write',80],['apply',70]]],
 first:[[['write',90],['apply',80]]],
 reuse:[[['write',90],['switch',599],['write',70]]],
 reuse_alias:[[['write',90],['switch',511],['write',70]]],
 after_finish:[[['finish',0],['write',0]]],
 no_owner:[[['unpaid',90]],{pay:false,alias:true}],
 recycled:[[['unpaid',90],['switch',599],['unpaid',80]],{pay:false}],
 mixed:[[['unpaid',90],['switch',599],['unpaid',80]]],
};
for(const edge of ['entry','exit','round','stale'])plan[edge]=[mix,{pay:false,edge}];
const results={};
for(const [k,[steps,options]]of Object.entries(plan))
 results[k]=[false,true].map(held=>run(steps,{...options,held}));
console.log(JSON.stringify(results));
""")


def body(report):
    return report['events'][-1]['proof']['atomic_hp_commit']


def trace(report):
    raw = deepcopy(body(report))
    # Replay the resource journal without any damage or actor payload.
    for frame in raw['frames']:
        for key in ('source', 'source_character_uid', 'damage_type', 'hp_loss'):
            del frame[key]
    return replay_resources(resource_journal(raw))


def review(report):
    events = report['events']
    checker = audit['LedgerAudit']()
    checker.add(dict(report['batch'], events=events, after=0, sequence=len(events), through=len(events)))
    return dict(checker.report(), history=None)


def test_same_callbacks_from_owned_snapshots_need_no_late_reads(cases):
    for direct, held in cases.values():
        assert direct['events'] == held['events'] == held['batch']['events']
        assert direct['ack'] == held['ack']
        assert held['replay']['late_live_reads'] == 0 and all(held['replay']['parent_complete'])


@pytest.mark.parametrize('case', ['mix', 'solo', 'wrap'])
def test_unowned_movement_does_not_disappear_or_pay_an_ancestor(cases, case):
    report = cases[case][1]
    paid = case == 'mix'
    events = report['events']
    assert [e['kind'] for e in events] == ['damage_settlement'] * paid + ['atomic_hp_commit']
    assert report['ack'] == dict(acknowledged=len(events), error=None)
    assert len(body(report)['frames']) == 1 and 'observations' not in body(report)
    raw = trace(report)
    assert raw.writes[:3] == [(None, 1, 'hp', x, y, None) for x, y in ((100, 90), (90, 100), (100, 100))]
    assert raw.unchanged == {2} and len(raw.writes) == 3 + paid
    assert set(raw.detached) == {0, 1, 2}
    assert all(w['target_cid'] == 'enemy_repeat' and w['target_uid'] == '512' for w in raw.detached.values())
    assert raw.debits == ({1: 5} if paid else {}) and raw.recoveries == {}
    assert 1 in raw.withheld
    batch = preflight_settlements(events, 8, 8)
    assert batch.hp == raw.debits and batch.gaps == {len(events): ResourceGap(len(events), True, False)}
    result = review(report)
    assert result['totals']['hp'] == 5 * paid and result['totals']['hits'] == paid
    assert result['totals']['detached_writes'] == result['totals']['unassigned_writes'] == 3
    counts = result['observed_debits']
    assert counts['without_original'] == counts['reported_unassigned'] == 10
    assert counts['examples'][0]['writer'] == raw.detached[0]
    assert counts['examples'][0]['frame'] is None
    assert 'target_debit_mismatch' not in result['issues'] and not audit['reconciled'](result)


@pytest.mark.parametrize('case,kind,debit', [
    ('heal', 'hp', 0), ('zero', 'hp', 0), ('rebase', 'rebase', 0), ('finish', 'finish', 100),
])
def test_resource_kind_controls_debits_without_creating_a_claim(cases, case, kind, debit):
    report = cases[case][0]
    raw = trace(report)
    assert raw.writes[0][:3] == (None, 1, kind)
    batch = preflight_settlements(report['events'], 8, 8)
    assert bool(batch.gaps) is bool(debit)
    assert list(batch.hp.values()) == ([] if case == 'zero' else [5])
    if kind != 'hp':
        assert raw.writes[0][-1] == raw.detached[0]['sequence'] == 1
    checked = review(report)
    assert checked['observed_debits']['without_original'] == debit
    assert checked['totals'].get('retirement_writers', 0) == 0
    assert checked['totals']['unassigned_writes'] == len(raw.detached)


def test_target_instances_and_tree_order_are_independent(cases):
    raw = trace(cases['two'][1])
    assert [(i, w['target_uid']) for i, w in raw.detached.items()] == [(0, '512'), (1, '513'), (2, '512')]
    result = review(cases['two'][1])['observed_debits']
    assert result['without_original_targets'] == 2 and result['without_original'] == 30
    for case, denied in (('inter', 2), ('first', 1)):
        report = cases[case][1]
        hp = preflight_settlements(report['events'], 8, 8).hp
        assert hp == {i: (None if i <= denied else 5) for i in range(1, denied + 2)}
        counts = review(report)['observed_debits']
        assert (counts['verified'], counts['withheld'], counts['without_original']) == (5, 10 * denied, 10)
    alias = cases['alias'][0]
    assert trace(alias).withheld == {0, 1}
    assert preflight_settlements(alias['events'], 8, 8).hp == {1: None}
    reused = trace(cases['reuse'][0])
    assert reused.breaks[1] == (1, 'identity')
    assert [x['target_uid'] for x in reused.detached.values()] == ['512', '599']
    assert preflight_settlements(cases['reuse_alias'][0]['events'], 8, 8).hp == {1: None}
    retired = trace(cases['after_finish'][1])
    assert retired.breaks[1] == (1, 'write_after_finish') and retired.unchanged == {1}


@pytest.mark.parametrize('case,count', [('no_owner', 1), ('recycled', 2)])
def test_lost_identity_blocks_payment_but_retains_the_physical_writes(cases, case, count):
    report = cases[case][0]
    assert report['ack'] == dict(acknowledged=1, error=None)
    assert 'observations' not in body(report) and 'omitted_frames' not in body(report)
    batch = preflight_settlements(report['events'], 8, 8)
    assert not batch.hp and batch.gaps == {1: ResourceGap(1, True, False)}
    raw = trace(report)
    assert len(raw.writes) == count and not raw.detached and raw.withheld == {0, 1}
    assert review(report)['observed_debits']['without_original'] == 10 * count


def test_later_uid_in_a_denied_frame_cannot_alias_a_verified_owner(cases):
    report = deepcopy(cases['mixed'][0])
    assert preflight_settlements(report['events'], 8, 8).hp == {1: 5}
    body(report)['frames'][-1]['target_uid'] = '511'
    with pytest.raises(ValueError, match='ambiguous resource instance'):
        trace(report)
    with pytest.raises(ValueError, match='ambiguous resource instance'):
        preflight_settlements(report['events'], 8, 8)


@pytest.mark.parametrize('case', ['entry', 'exit', 'round', 'stale'])
def test_unowned_write_still_requires_a_closed_root(cases, case):
    report = cases[case][1]
    assert not report['events'] and report['ack']['acknowledged'] == 0
    assert report['ack']['error'] == report['batch']['error'] and 'atomic HP' in report['batch']['error']


@pytest.mark.parametrize('field,value', [
    ('version', True), ('target_index', 0), ('target_index', True), ('target_instance', 'wrong'),
    ('target_cid', ''), ('target_uid', '0'), ('target_uid', 512), ('target_uid', '511'),
    ('target_uid', '4294967296'), ('sequence', True), ('extra', 0),
])
def test_untrusted_witness_cannot_attach_to_a_paid_target(cases, field, value):
    report = deepcopy(cases['mix'][0])
    body(report)['transfers'][0][4][field] = value
    with pytest.raises(ValueError):
        trace(report)
    with pytest.raises(ValueError):
        preflight_settlements(report['events'], 8, 8)


@pytest.mark.parametrize('case', ['rebase', 'finish'])
@pytest.mark.parametrize('field,value', [('target_uid', '513'), ('target_cid', 'different'), ('sequence', 2)])
def test_wrong_link_is_atomic_no_ack_no_credit(cases, case, field, value):
    report = deepcopy(cases[case][0])
    body(report)['transfers'][0][4][field] = value
    _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
    with pytest.raises(StreamGap, match='atomic HP'):
        capture.sample()
    assert not capture.adapter.statistics.settled and not observer.acknowledged


@pytest.mark.parametrize('case,complete', [('mix', False), ('heal', True), ('rebase', True), ('finish', False)])
def test_no_producer_summary_can_change_the_resource_fact(cases, tmp_path, case, complete):
    report = silent(cases[case][1], clear_target=True)
    _, observer, capture, records = ordinary(report, 'native_pc', capability=8)
    sample = capture.sample()
    assert observer.acknowledged == len(records)
    saved = terminal_history_roundtrip(report, tmp_path, capability=8)
    for result in (sample, saved):
        lane = result['rows'][ROOT_CID]['settled_damage']
        assert lane['known_hp_damage'] == 5 and lane['observed_hits'] == 1
        assert lane['effective_evidence']['stream_complete'] is complete
        assert result['enemy_damage']['complete'] is complete


@pytest.mark.parametrize('size,pay', [(8192, False), (8193, False), (8192, True)])
def test_truncated_stationary_suffix_cannot_close_coverage(size, pay, tmp_path):
    report = node("""
const {run}=require('./tests/ledger_detached_fixture');
const x=run(Array.from({length:%d},()=>['write',100]),{held:false,pay:%s});
delete x.batch.events;
console.log(JSON.stringify(x));
""" % (size, str(pay).lower()))
    complete = size + pay <= 8192
    assert body(report)['complete'] is complete and len(body(report)['transfers']) == 8192
    assert report['ack'] == dict(acknowledged=1 + pay, error=None)
    assert not any(t['verified'] for t in body(report)['targets'])
    batch = preflight_settlements(report['events'], 8, 8)
    assert batch.hp == ({1: None} if pay else {})
    assert bool(batch.gaps) is not complete
    if not complete:
        assert batch.gaps[1 + pay].hp
    if pay:
        report = silent(report, clear_target=True)
        _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
        current = capture.sample()
        assert observer.acknowledged == 2
        saved = terminal_history_roundtrip(report, tmp_path, capability=8)
        for result in (current, saved):
            assert not result['enemy_damage']['complete']
            assert not result['rows'][ROOT_CID]['settled_damage']['effective_evidence']['stream_complete']


def test_missing_detail_does_not_remove_a_write_from_unassigned_counts():
    report = node("""
const {run}=require('./tests/ledger_owner_roles_fixture');
console.log(JSON.stringify(run({move:15,fault:'omit_observation'})));
""")
    assert not body(report).get('observations') and body(report)['omitted_frames'] == [1]
    checked = review(report)
    assert checked['totals']['unassigned_writes'] == 1
    assert checked['totals'].get('detached_writes', 0) == 0
    assert checked['observed_debits']['without_original'] == 15
