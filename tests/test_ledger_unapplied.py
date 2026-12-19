"""An attempted calculation can close without entering damage settlement."""
from copy import deepcopy
import json
from pathlib import Path
from runpy import run_path

import pytest

from atomic_hp import atomic_settlement_resolutions
from battle_history import BattleRecord
from event_probe import StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import ROOT_CID, INTERVAL_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_multiplayer_native_context import consume, context, member, player


@pytest.fixture(scope='module')
def reports():
    return node("""
const assert = require('node:assert/strict');
const {run} = require('./tests/ledger_unapplied_fixture');
const configs = {
  none: {}, zero: {type:3,fault:'missing_pre'}, empty: {hp:0,value:27,type:2},
  mixed: {nested:true,mixed:true,value:15,type:2}, live: {value:34},
  alone: {outputObserver:false}, repeat: {repeats:42,type:2},
  returned: {takeUnit:true,value:29}, cancelled: {takeUnit:true,value:31,type:2,cancelReason:1},
  unrelated: {takeUnit:true,value:25,type:3,children:2},
  friendly: {takeUnit:true,value:33,friendly:true},
  independent: {takeUnit:true,value:26,type:1,children:1,outputObserver:false},
  cancelled_dirty: {takeUnit:true,value:28,cancelReason:1,fault:'delta_return'},
  invalid_cancel: {takeUnit:true,value:36,cancelReason:-1},
  fractional: {takeUnit:true,value:8.375 + 2**-32,hp:31.25,friendly:true},
  limited: {takeUnit:true,value:47,debit:16,hp:17}, crossed: {takeUnit:true,value:31,children:1,fault:'same_subject'},
  indirect_same: {takeUnit:true,value:29,children:1,grandchild:'root'},
  indirect_other: {takeUnit:true,value:29,children:1,grandchild:'other'},
  uncertain: {takeUnit:true,value:31,children:1,fault:'delta_return'},
};
for(const fault of ['dirty_entry','dirty_return','delta_entry','delta_return','writer','hidden_debit',
                    'changed','missing_formula','missing_observer','unit_changed','twice','duplicate'])
  configs['unit_'+fault]={fault,takeUnit:true,value:39};
for(const fault of ['dirty_entry','dirty_return','delta_entry','delta_return','cancel','missing_formula',
                    'changed','seen_unit','duplicate','missing_observer','writer','hidden_debit','nested'])
  configs[fault]={fault};
const cases = {};
for(const [key,options] of Object.entries(configs)){
  const held=run(options),direct=run({...options,owned:false});
  assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events),key);
  assert.equal(held.replay.late_live_reads,0,key);
  assert.equal(held.mark.error,null,key);
  assert.equal(held.ack.acknowledged,held.events.length,key);
  cases[key]=held;
}
console.log(JSON.stringify(cases));
""")


def resolve(report):
    return atomic_settlement_resolutions(report['events'], 8, 8, baseline_sequence=0)


def bodies(report):
    return [e['proof']['atomic_hp_commit'] for e in report['events'] if e['kind'] == 'atomic_hp_commit']


def fact(report):
    one, = bodies(report)[-1]['components']
    return one


@pytest.mark.parametrize('key,value', [('none', 0), ('zero', 0), ('empty', 27), ('alone', 0)])
def test_observed_unapplied_call_keeps_identity_without_monetary_fields(reports, key, value):
    report = reports[key]
    raw = fact(report)
    assert set(raw) == {'version', 'frame_id', 'entry_sequence', 'exit_sequence', 'target_cid',
                        'source_instance_uid', 'unapplied'}
    assert raw['version'] == 7
    assert raw['unapplied']['match']['formula_bits'] == str(value << 32)
    hp, decisions = resolve(report)
    assert hp == {1: 0}
    assert decisions[1].formula_bits == value << 32
    assert report['mark']['ledger_coverage']['unapplied'] == 1
    assert not report['mark']['ledger_coverage']['gaps']
    assert report['events'][0]['kind'] == 'damage_settlement'


@pytest.mark.parametrize('key', ['dirty_entry', 'dirty_return', 'delta_entry', 'delta_return', 'cancel',
                                 'missing_formula', 'changed', 'seen_unit', 'duplicate', 'missing_observer',
                                 'live', 'writer', 'hidden_debit'])
def test_missing_disputed_or_consumed_evidence_never_removes_an_original(reports, key):
    report = reports[key]
    hp, parts = resolve(report)
    assert list(hp) == [1] and hp[1] == (1 if key == 'hidden_debit' else 0)
    assert 'unapplied' not in report['mark']['ledger_coverage']
    assert not hasattr(parts.get(1), 'formula_bits')
    assert report['mark']['ledger_coverage']['gaps']
    if key == 'live':
        assert parts[1].nominal is parts[1].mitigation is None


@pytest.mark.parametrize('key,amount,children,code', [
    ('returned', 29, 0, 0), ('cancelled', 31, 0, 1), ('unrelated', 25, 2, 0), ('independent', 26, 1, 0),
])
def test_returned_offer_without_payment_needs_its_own_stationary_evidence(reports, key, amount, children, code):
    report = reports[key]
    raw = fact(report)
    assert raw['version'] == 7 and 'nominal' not in raw and 'mitigation' not in raw
    receipt = raw['unapplied']
    assert receipt['child_calls'] == children and receipt['cancel_reason'] == code
    assert receipt['unit_attempts'] == 1 and receipt['unit_return_at'] == 0
    assert receipt['unit']['unit_input'] == receipt['unit']['unit_output'] == amount
    assert receipt['unit']['blocks'] == []
    hp, decisions = resolve(report)
    assert hp == {1: 0} and decisions[1].formula_bits == amount << 32
    assert report['mark']['ledger_coverage']['unapplied'] == 1
    assert not report['mark']['ledger_coverage']['gaps']


@pytest.mark.parametrize('key', [
    'unit_dirty_entry', 'unit_dirty_return', 'unit_writer', 'unit_changed', 'unit_missing_formula',
    'unit_duplicate', 'unit_delta_entry', 'unit_delta_return', 'unit_missing_observer', 'unit_unit_changed',
    'unit_twice', 'uncertain', 'crossed', 'cancelled_dirty', 'invalid_cancel',
])
def test_unverified_unit_attempts_prove_neither_payment_nor_absence(reports, key):
    report = reports[key]
    hp, parts = resolve(report)
    assert hp == {1: 0} and parts[1].nominal is parts[1].mitigation is None
    assert 'unapplied' not in report['mark']['ledger_coverage']
    if key in ('cancelled_dirty', 'uncertain', 'unit_delta_return'):
        assert report['mark']['ledger_coverage']['gaps']['nominal.delta_return'] == 1


@pytest.mark.parametrize('key,loss,amount', [('limited', 16, 47), ('unit_hidden_debit', 1, 39)])
def test_actual_debit_retains_the_full_offer_even_after_healing_or_an_hp_floor(reports, key, loss, amount):
    hp, parts = resolve(reports[key])
    assert hp == {1: loss} and parts[1].nominal == amount and parts[1].terminal == 'alive'
    assert parts[1].mitigation == (80, amount) and parts[1].shield == 0


def test_indirect_return_to_original_target_retains_hit_and_other_targets_stay_independent(reports):
    for case, uid, expected_hits in [('indirect_same', '501', 1), ('indirect_other', '600', 0)]:
        report = reports[case]
        body, = bodies(report)
        assert [(n['parent_frame_id'], n['target_uid']) for n in body['frames']] == [
            (0, '501'), (1, '510'), (2, uid)]
        hp, decisions = resolve(report)
        assert hp == {1: 0}
        if expected_hits:
            assert decisions[1].nominal is decisions[1].mitigation is None
            assert report['mark']['ledger_coverage']['gaps']['nominal.nested_activity'] == 1
        else:
            assert decisions[1].formula_bits == 29 << 32
            assert fact(report)['unapplied']['child_calls'] == 1
        _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
        stats = capture.sample()
        assert sum((r.get('settled_damage') or {}).get('observed_hits', 0)
                   for r in stats['rows'].values()) == expected_hits
        assert stats.get('unapplied_modifiers', 0) == 1 - expected_hits
        assert observer.acknowledged == 2


def test_stationary_receipt_contradicted_by_grandchild_rejected_before_ack(reports):
    report = deepcopy(reports['indirect_same'])
    bodies(report)[0]['components'][0] = deepcopy(fact(reports['indirect_other']))
    with pytest.raises(ValueError, match='invalid stationary Unit scope'):
        resolve(report)
    _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
    with pytest.raises(StreamGap):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == observer.acknowledged == 0


def test_old_paid_and_unapplied_receipts_stay_replayable_but_new_payment_needs_a_resource(reports):
    for key in ('none', 'empty', 'limited'):
        old = deepcopy(reports[key])
        fact(old)['version'] = 6
        assert resolve(old) == resolve(reports[key])
    stationary = deepcopy(reports['returned'])
    item = fact(stationary)
    proof = item.pop('unapplied')
    item.update(hit_accumulator=proof['unit'], shield_layers=None, mitigation=[str(80 << 32), str(29 << 32)],
                nominal=dict(method='formula_matched_result', amount=29, cancel_reason=0, match=proof['match']),
                terminal=dict(state='alive', finish_sequence=None, transfer_index=None))
    with pytest.raises(ValueError, match='without HP payment'):
        resolve(stationary)
    item['version'] = 6
    assert resolve(stationary)[1][1].nominal == 29


@pytest.mark.parametrize('field,value', [
    ('unit_attempts', True), ('unit_attempts', 0), ('executions', 1), ('assignments', 1),
    ('cancel_reason', -1), ('cancel_reason', 2**31), ('cancel_reason', False), ('child_calls', 1),
    ('unit_return_at', False), ('unit_return_at', 1), ('child_calls', True), ('delta_entry_bits', '-1'),
    ('delta_return_bits', 0), ('unit', None), ('unit.unit_input', 0), ('unit.unit_output', 26),
    ('unit.apply_entry_bits', '1'), ('unit.apply_return_bits', '1'), ('unit.unit_return_bits', '1'),
    ('unit.unit_entry_bits', '1'), ('unit.blocks', [dict(entry_bits='0', return_bits='0')]),
    ('match.entry_bits', '0'), ('match.target_uid', '510'), ('match.source_instance_uid', 11),
    ('match.damage_type', 1), ('downgrade', 6), ('same_target', '501'), ('orphaned', None),
])
def test_invalid_unit_receipt_is_rejected_before_money_history_or_ack(reports, field, value):
    sample = deepcopy(reports['unrelated'])
    item, body = fact(sample), bodies(sample)[0]
    if field == 'downgrade':
        item['version'] = value
    elif field in ('same_target', 'orphaned'):
        body['frames'][1]['target_uid'] = value
        body['targets'][1].update(verified=False, target_uid=value)
    else:
        owner = item['unapplied']
        if '.' in field:
            key, field = field.split('.')
            owner = owner[key]
        owner[field] = value
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(sample)
    _, observer, capture, _ = ordinary(sample, 'native_pc', capability=8)
    with pytest.raises(StreamGap):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == observer.acknowledged == 0


def test_offer_keeps_the_lowest_fractional_bit_on_owned_replay(reports):
    report = reports['fractional']
    bits = (8 << 32) + (3 << 29) + 1
    assert fact(report)['unapplied']['match']['formula_bits'] == str(bits)
    assert resolve(report)[1][1].formula_bits == bits


def test_different_subject_outside_enemy_ledger_cannot_supply_or_spend_the_offer(reports):
    report = reports['friendly']
    body, = bodies(report)
    assert [t['verified'] for t in body['targets']] == [True, False]
    assert body['frames'][1]['event_sequence'] is None and not body['transfers']
    assert fact(report)['unapplied']['child_calls'] == 1
    assert resolve(report)[1][1].formula_bits == 33 << 32


def test_enclosing_call_cannot_borrow_its_childs_stationary_scope(reports):
    report = reports['nested']
    hp, decisions = resolve(report)
    assert hp == {1: 0, 2: 0} and decisions[1].formula_bits == 0
    assert not hasattr(decisions.get(2), 'formula_bits')
    assert report['mark']['ledger_coverage']['unapplied'] == 1


@pytest.mark.parametrize('case,cause', [
    ('dirty_entry', 'shield_endpoints'), ('dirty_return', 'shield_endpoints'),
    ('delta_entry', 'delta_entry'), ('delta_return', 'delta_return'),
    ('writer', 'resource_write'), ('live', 'available_input_and_hp'),
    ('seen_unit', 'unit_or_block_activity'), ('missing_observer', 'observer_unbound'),
    ('nested', 'nested_activity'),
])
def test_unresolved_calls_explain_the_first_failed_condition_without_inferring_payment(reports, case, cause):
    report = reports[case]
    assert report['mark']['ledger_coverage']['gaps']['nominal.' + cause] == 1
    note, = [p for p in report['batch']['hp_context'] if p.get('gaps', {}).get('nominal') == cause]
    if cause.startswith('delta_'):
        assert note[cause] == '-1'
    assert note['gaps']['shield'] and 'unapplied' not in note


@pytest.mark.parametrize('fault', ['unit_attempts', 'executions', 'assignments', 'cancel_reason',
                                   'delta_entry_bits', 'delta_return_bits', 'apply_entry_bits', 'apply_return_bits',
                                   'identity', 'target', 'changed', 'type', 'drop', 'paid', 'legacy', 'scope',
                                   'moved', 'positive_live', 'bool', 'rounded', 'forged_terminal'])
def test_an_unpaid_claim_must_be_bound_and_consistent_before_any_reduction_or_ack(reports, fault):
    report = deepcopy(reports['mixed'])
    body, item = bodies(report)[-1], fact(report)
    proof = item['unapplied']
    if fault in ('unit_attempts', 'executions', 'assignments', 'cancel_reason'):
        proof[fault] = 1
    elif fault.endswith('_bits'):
        proof[fault] = '1'
    elif fault == 'identity':
        proof['match']['source_instance_uid'] += 1
    elif fault == 'target':
        proof['match']['target_uid'] = '502'
    elif fault == 'changed':
        proof['match']['return_bits'] = '0'
    elif fault == 'type':
        proof['match']['damage_type'] = 1
    elif fault == 'drop':
        del proof['apply_entry_bits']
    elif fault == 'paid':
        item['nominal'] = {'amount': 15}
    elif fault == 'legacy':
        item['version'] = 5
    elif fault == 'scope':
        item['entry_sequence'] -= 1
    elif fault == 'moved':
        body['frames'][0]['hp_span'][1] = 1
        body['transfers'].append([item['frame_id'], 'hp', 0, 0, None])
    elif fault == 'positive_live':
        body['targets'][0].update(hp_before=40, hp_after=40)
        body['frames'][0]['hp_endpoints'] = [40, 40]
    elif fault == 'bool':
        proof['unit_attempts'] = False
    elif fault == 'rounded':
        for k in ('formula_bits', 'entry_bits', 'return_bits'):
            proof['match'][k] = str(2**53+1)
    else:
        item['terminal'] = None
    with pytest.raises(ValueError, match='atomic HP'):
        resolve(report)
    _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
    with pytest.raises(StreamGap):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == observer.acknowledged == 0


@pytest.mark.parametrize('case,attempts,hits', [
    ('mixed', 2, 1), ('repeat', 42, 0), ('returned', 1, 0), ('cancelled', 1, 0), ('unrelated', 1, 0),
    ('friendly', 1, 0),
])
def test_originals_equal_unapplied_plus_settlement_in_replay_and_history(reports, case, attempts, hits, tmp_path):
    report = reports[case]
    recorded = deepcopy(report['events'])
    stats = terminal_history_roundtrip(report, tmp_path, capability=8)
    assert recorded == report['events']
    assert stats['unapplied_modifiers'] == attempts
    assert stats['settlement_unassigned']['hits'] == 0
    lane = stats['rows'][ROOT_CID]['settled_damage']
    assert lane['observed_hits'] == lane['nominal_hits'] == lane['hp_evidence']['canonical_hits'] == hits
    assert lane['known_hp_damage'] == 60 * hits and lane['known_shield_damage'] == 0
    assert (lane['observed_damage'] or 0) == 68 * hits
    assert (lane['observed_overkill_damage'] or 0) == 8 * hits
    assert stats['rows'][INTERVAL_CID]['settled_damage']['observed_hits'] == 0
    if hits:
        assert lane['effective_evidence']['complete'] and lane['mitigation_complete']
    archived = json.loads(next(tmp_path.glob('*.json')).read_bytes())
    audit = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))
    ledger = audit['LedgerAudit']()
    end = len(recorded)
    host = {k: archived['metadata']['event_source_final_watermark'][k] for k in audit['IDENTITY']}
    batch = dict(report['batch'], after=0, through=end, sequence=end, **host)
    ledger.add(batch)
    result = ledger.report()
    assert not result['issues'] and not result['gaps']
    assert result['totals']['hits'] == hits and result['totals']['unapplied'] == attempts
    assert result['totals']['stationary_units'] == int(case in ('returned', 'cancelled', 'unrelated', 'friendly'))
    assert result['diagnostic_totals']['hits'] == hits + attempts
    assert result['by_target_uid']['501']['unapplied'] == attempts
    assert not audit['compare_history'](ledger, archived)['assigned_minus_original']
    corrupt = deepcopy(batch)
    corrupt['ledger_coverage']['unapplied'] -= 1
    with pytest.raises(ValueError, match='coverage'):
        audit['LedgerAudit']().add(corrupt)
    archived['statistics']['unapplied_modifiers'] += 1
    with pytest.raises(ValueError, match='unapplied'):
        audit['compare_history'](ledger, archived)
    archived['statistics']['unapplied_modifiers'] = True
    with pytest.raises(ValueError, match='unapplied'):
        BattleRecord.from_dict(archived)


@pytest.mark.parametrize('case,hits', [('mixed', 1), ('unrelated', 0), ('cancelled', 0)])
def test_multiplayer_receipts_keep_unapplied_children_out_of_both_players(reports, case, hits):
    report = reports[case]
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    members = [member(3, uid=301, cid=ROOT_CID), member(1, uid=101, cid=INTERVAL_CID)]

    def native(when):
        return dict(context(when, root=identity['scope_key'], phase=identity['phase'],
                            native_round=identity['round'], members=members), collection_mode='all')

    meter = MultiplayerBattleStatistics()
    declared = quality(report, capability=8)
    consume(meter, 0, native=native(0), quality=declared)
    result = consume(meter, 1, events, native=native(1), quality=declared)
    assert consume(meter, 1, events, native=native(1), quality=declared) == result
    for side, count in [(3, hits), (1, 0)]:
        actor, = player(result, side)['actor_ledgers']
        assert actor['ledger']['observed_hits'] == count
        assert actor['ledger']['known_hp_damage'] == 60 * count


@pytest.mark.parametrize('case', ['cancelled', 'unrelated'])
def test_unresolved_unapplied_calls_never_become_shared_debits(reports, case):
    report = reports[case]
    events = deepcopy(report['events'])
    stamp = events[0]['native_autochess_scope']

    def native(when):
        return dict(context(when, root=stamp['scope_key'], phase=stamp['phase'],
                            native_round=stamp['round'], members=[member(1, uid=999, cid=ROOT_CID)]),
                    collection_mode='all')

    meter = MultiplayerBattleStatistics()
    declared = quality(report, capability=8)
    consume(meter, 0, native=native(0), quality=declared)
    result = consume(meter, 1, events, native=native(1), quality=declared)
    assert result['status'] == 'observing' and not result['unknown_attribution']
    assert all(p.stream.sequence == events[-1]['sequence'] and not p.statistics.unapplied_modifiers
               and not p.statistics.settlement_unassigned['hits'] for p in meter._players.values())
