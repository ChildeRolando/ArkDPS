"""Allocation is a consequence of accepted writes, not a quality counter."""
from copy import deepcopy
from pathlib import Path
from runpy import run_path

import pytest

from atomic_hp import ResourceGap, preflight_settlements
from atomic_resources import replay_resources, resource_journal
from autochess_context import native_autochess_event_identity
from event_probe import StreamGap, event_processing_payload
from event_stream import EventStream
from multiplayer_battle import MultiplayerBattleStatistics
from snapshot_adapter import BattleStatisticsAdapter
from stats_core import Statistics
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_multiplayer_native_context import consume, context, member, player


audit = run_path(str(Path(__file__).resolve().parents[1] / 'tools/audit_ledger_coverage.py'))


@pytest.fixture(scope='module')
def records():
    # Same named player, separate target. No extra observations supplied by the test.
    cases = node("""
const {run,tree}=require('./tests/ledger_owner_roles_fixture');
const cases={};
for (const [key,options] of Object.entries({
  hp:{}, shield:{move:0,layers:[3,4]}, bound:{move:0,layers:[3,4],fault:'source'},
  both:{move:6,layers:[3,4]}, recovery:{move:-5,type:4,unit:false}, zero:{move:0},
  no_setter:{move:0,write:false,layers:[3,4]}, unknown:{type:71,move:0,layers:[3,4]},
  no_debit:{move:0,write:false},
})) cases[key]=run({...options,outer:'cross'});
cases.single=run({move:0,write:false,layers:[3,4]});
cases.deduction=run({});
cases.heal=run({move:-5,type:4,unit:false});
cases.withheld=tree([0,true,1,10,[1,false,71,[0,true,1,10]],[1,true,1,10]]);
console.log(JSON.stringify(cases));
""")
    conflicting = cases['inconsistent'] = deepcopy(cases['no_debit'])
    for rows in (conflicting['events'], conflicting['batch']['events']):
        target = rows[-1]['proof']['atomic_hp_commit']['targets'][1]
        assert not target['verified'] and target['event_bound_hp_debit'] == 0
        target['event_bound_hp_debit'] = 17
    return cases


def silent(report, *, clear_target=False):
    report = deepcopy(report)
    for data in (report['batch'], report['mark']):
        data.update(enemy_damage_unknown=False, damage_settlement_unknown=False,
                    damage_settlement_unlocalized_unknown=False, unbound_hp_frames=0)
        if 'ledger_coverage' in data:
            data['ledger_coverage'].update(orphan_targets=0, orphan_hp=0)
    if clear_target:
        for target in report['events'][-1]['proof']['atomic_hp_commit']['targets']:
            target.update(unattributed_hp_debit=0, unbound_hp_debit=0)
    return report


@pytest.mark.parametrize('case, hp_gap, shield_gap', [
    ('hp', True, False), ('shield', False, True), ('bound', False, True),
    ('both', True, True), ('recovery', False, False), ('zero', False, False),
    ('no_setter', False, True), ('unknown', False, True),
])
def test_silent_summaries_cannot_upgrade_coverage_or_move_money(records, case, hp_gap, shield_gap):
    report = silent(records[case], clear_target=True)
    body = report['events'][-1]['proof']['atomic_hp_commit']
    trace = replay_resources(resource_journal(body))
    assert (trace.debits.get(2, 0) > 0) is hp_gap
    assert (trace.absorption.get(2, 0) > 0) is shield_gap
    _, observer, capture, raw = ordinary(report, 'native_pc', capability=8)
    original = deepcopy(raw)
    result = capture.sample()
    assert observer.acknowledged == len(raw)
    assert result['enemy_damage']['complete'] is (not hp_gap)
    assert sum(t['amount'] for t in result['enemy_damage']['by_uid'].values()) == 10
    assert result['settlement_unassigned']['hits'] == 0
    lane = result['rows'][ROOT_CID]['settled_damage']
    assert lane['observed_hits'] == lane['effective_evidence']['verified_hits'] == 1
    assert lane['effective_damage'] == lane['known_hp_damage'] == 10
    assert lane['known_shield_damage'] == 0
    assert lane['effective_evidence']['stream_complete'] is not (hp_gap or shield_gap)
    observer.records = deepcopy(raw)
    assert capture.sample() == result and raw == original


@pytest.mark.parametrize('case', ['hp', 'shield', 'bound', 'both', 'single', 'recovery', 'withheld', 'inconsistent'])
def test_scoped_commit_affects_coverage_once_and_never_counts_a_hit(records, case):
    report = silent(records[case])
    events = report['events']
    stamp = events[-1]['native_autochess_scope']
    roster = [member(3, uid=301, cid=ROOT_CID), member(1, uid=999, cid=ROOT_CID)]

    def native(t):
        return dict(context(t, root=stamp['scope_key'], phase=stamp['phase'],
                            native_round=stamp['round'], members=roster), collection_mode='all')

    meter = MultiplayerBattleStatistics()
    declared = quality(report, capability=8)
    consume(meter, 0, native=native(0), quality=declared)
    result = consume(meter, 1, events, native=native(1), quality=declared)
    assert meter._sequence == len(events)
    expected = case not in ('recovery', 'withheld')
    assert all(p.statistics.settlement_stream_incomplete is expected for p in meter._players.values())
    assert all(not a['ledger']['observed_hits'] for a in player(result, 1)['actor_ledgers'])
    paid, = player(result, 3)['actor_ledgers']
    assert paid['ledger']['known_hp_damage'] == (0 if case == 'single' else 20 if case == 'withheld' else 10)
    assert paid['ledger']['known_shield_damage'] == 0
    assert consume(meter, 1, deepcopy(events), native=native(1), quality=declared) == result


@pytest.mark.parametrize('case', ['hp', 'shield', 'bound', 'recovery', 'inconsistent'])
def test_tail_and_saved_history_agree_with_open_capture(records, case, tmp_path):
    report = silent(records[case])
    saved = terminal_history_roundtrip(report, tmp_path, capability=8)
    lane = saved['rows'][ROOT_CID]['settled_damage']
    assert lane['observed_hits'] == lane['effective_evidence']['verified_hits'] == 1
    assert lane['effective_evidence']['stream_complete'] is (case == 'recovery')
    assert lane['known_hp_damage'] == 10 and lane['known_shield_damage'] == 0


@pytest.mark.parametrize('case, closed, lower', [
    ('shield', 7, 0), ('bound', 0, 7), ('both', 7, 0), ('no_setter', 7, 0),
    ('single', 7, 0), ('zero', 0, 0), ('recovery', 0, 0),
])
def test_audit_keeps_unclaimed_layers_separate_from_payments(records, case, closed, lower):
    report = silent(records[case])
    review = audit['LedgerAudit']()
    events = report['events']
    review.add(dict(report['batch'], events=events, after=0, sequence=len(events), through=len(events)))
    result = dict(review.report(), history=None)
    assert result['totals']['shield'] == 0
    if closed or lower:
        outside = result['unassigned_shields']
        assert outside['complete_amount'] == closed and outside['lower_bound_amount'] == lower
        assert outside['complete_frames'] + outside['lower_bound_frames'] == 1
        assert outside['targets'] == 1 and outside['examples'][0]['commit'] == len(events)
        assert result['issues']['unassigned_shield_targets'] == 1
        assert not audit['reconciled'](result)
    else:
        assert 'unassigned_shields' not in result and 'unassigned_shield_targets' not in result['issues']


def test_bad_suffix_has_no_partial_credit_or_ack(records):
    report = silent(records['both'])
    _, observer, capture, events = ordinary(report, 'native_pc', capability=8)
    events[-1]['proof']['atomic_hp_commit']['observations'][0]['shield_layers'][-1]['absorbed'] += 1
    with pytest.raises(StreamGap, match='atomic HP'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert observer.acknowledged == capture.adapter.event_stream.sequence == 0


@pytest.mark.parametrize('before,after', [('deduction', 'heal'), ('heal', 'deduction'), ('single', 'single')])
def test_retained_and_accepted_prefix_gaps_do_not_leak_between_scopes(records, before, after):
    old, = deepcopy(records[before]['events'])
    new, = deepcopy(records[after]['events'])
    new['sequence'] = 2
    new['native_autochess_scope']['round'] += 1
    expected = {} if after == 'heal' else {2: ResourceGap(2, after == 'deduction', after == 'single')}
    retained = preflight_settlements([old, new], 8, 8, retained_after=0, baseline_sequence=1)
    replay = preflight_settlements([old, new], 8, 8, accepted_sequence=1, receipts={1: deepcopy(old)})
    assert retained.gaps == replay.gaps == expected
    assert retained.hp == replay.hp == retained.components == replay.components == {}
    # The retained transaction is still verified, even when its decisions are discarded.
    old['proof']['atomic_hp_commit']['frames'][0]['hp_span'][1] += 1
    with pytest.raises(ValueError, match='atomic HP'):
        preflight_settlements([old, new], 8, 8, retained_after=0, baseline_sequence=1)


@pytest.mark.parametrize('case', ['deduction', 'single', 'heal'])
@pytest.mark.parametrize('foreign', [False, True])
def test_world_coverage_follows_scope_without_charging_players(records, case, foreign):
    event, = deepcopy(records[case]['events'])
    adapter = BattleStatisticsAdapter()
    stats = adapter.statistics = Statistics('world', 0, event_coverage=True)
    stats.snapshot(0, {})
    stats.damage_settlement_version = stats.atomic_hp_settlement_version = 8
    stats.settlement_enabled = True
    stats.observe_enemy_damage(complete=True)
    stream = adapter.event_stream = EventStream(stats, session='world', baseline_frame=0, baseline_sequence=0)
    adapter._events_only = True
    adapter._world_identity = native_autochess_event_identity(event)
    adapter._world_context = context(0)
    if foreign:
        event['native_autochess_scope']['round'] += 1
    batch = preflight_settlements([event], 8, 8)
    payload = event_processing_payload(event, atomic_hp=batch.hp, capability=8)
    adapter.accept_event(None, batch.decision(event), session='world', refresh_result=False,
                         replay_record=event, **payload)
    assert stream.sequence == 1 and not stats.settled and not stats.enemy_damage
    assert stats.enemy_damage_incomplete is (case == 'deduction' and not foreign)


@pytest.mark.parametrize('fault', ['earlier', 'swapped', 'wire', 'capability'])
def test_gap_is_consumer_only_and_cannot_be_borrowed(records, fault):
    _, observer, capture, events = ordinary(silent(records['hp']), 'native_pc', capability=8)
    stream = capture.adapter.event_stream
    stream.statistics.damage_settlement_version = 8
    stream.statistics.atomic_hp_settlement_version = 7 if fault == 'capability' else 8
    decision = ResourceGap(2 if fault == 'earlier' else 1, True, False)
    if fault == 'wire':
        decision = vars(decision)
    with pytest.raises(StreamGap, match='invalid consumer'):
        stream.accept(None, (), False, False, False, None, decision,
                      session=stream.session, frame=30, game_time=1, sequence=1, source=None,
                      kind='damage_settlement' if fault == 'swapped' else 'atomic_hp_commit', amount=0)
    assert stream.sequence == observer.acknowledged == 0 and not stream.statistics.settled


@pytest.mark.parametrize('field, value', [('total_hp_debit', 27), ('total_hp_debit', None),
                                         ('unbound_hp_debit', 5), ('unattributed_hp_debit', None)])
def test_counter_conflict_can_withhold_coverage_but_cannot_create_a_debit(records, field, value):
    events = deepcopy(records['withheld']['events'])
    before = preflight_settlements(events, 8, 8)
    assert not before.gaps
    body = events[-1]['proof']['atomic_hp_commit']
    target, = (t for t in body['targets'] if not t['verified'])
    target[field] = value
    after = preflight_settlements(events, 8, 8)
    assert after.hp == before.hp and after.components == before.components
    assert after.gaps == {len(events): ResourceGap(len(events), True, False)}


@pytest.mark.parametrize('field', ['attributed_hp_debit', 'event_bound_hp_debit', 'hp_loss'])
@pytest.mark.parametrize('amount', [None, 17, 0.000001])
def test_unverified_claim_cannot_close_coverage_or_suppress_another_target(records, field, amount):
    report = silent(records['no_debit'])
    events = report['events']
    body = events[-1]['proof']['atomic_hp_commit']
    target = body['targets'][1]
    assert not target['verified'] and target['total_hp_debit'] == 0
    baseline = preflight_settlements(events, 8, 8)
    assert not baseline.gaps and baseline.hp == {1: 10}
    if field == 'hp_loss':
        body['frames'][1][field] = amount
    else:
        target[field] = amount
    changed = preflight_settlements(events, 8, 8)
    assert changed.hp == baseline.hp and changed.components == baseline.components
    assert changed.gaps == {2: ResourceGap(2, True, False)}
    _, observer, capture, raw = ordinary(report, 'native_pc', capability=8)
    result = capture.sample()
    assert observer.acknowledged == len(raw)
    assert not result['enemy_damage']['complete']
    lane = result['rows'][ROOT_CID]['settled_damage']
    assert lane['known_hp_damage'] == 10 and lane['observed_hits'] == 1
    assert not lane['effective_evidence']['stream_complete']
    assert result['settlement_unassigned']['hits'] == 0


def test_clean_unverified_zero_still_does_not_block_coverage(records):
    report = silent(records['no_debit'])
    _, observer, capture, raw = ordinary(report, 'native_pc', capability=8)
    result = capture.sample()
    assert observer.acknowledged == len(raw) and result['enemy_damage']['complete']
    lane = result['rows'][ROOT_CID]['settled_damage']
    assert lane['known_hp_damage'] == 10 and lane['effective_evidence']['stream_complete']
