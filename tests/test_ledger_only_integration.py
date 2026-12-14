"""The ledger owns amounts from original registration through final ACK and history."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from capture_battles import _same_statistics
from event_probe import StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import ROOT_CID, INTERVAL_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_independent_effective_coverage import view
from test_multiplayer_native_context import consume, context, member, player


def test_interleaved_and_nested_owners_never_call_a_retired_resolver():
    batches = node("""
const {run} = require('./tests/ledger_only_order_fixture');
const result = [];
for (const parentFirst of [true, false]) for (const count of [1, 6, 9])
  for (const split of [true, false]) for (const element of [true, false])
    result.push({count, split, element, events:run(parentFirst, count, split, element)});
console.log(JSON.stringify(result));
""")
    assert len(batches) == 24
    for batch in batches:
        events, count = batch['events'], batch['count']
        assert len(events) == count + 2
        hp, _ = atomic_settlement_resolutions(events, 8, 8)
        # The parent owns its two writes, even when it returns last.
        assert [hp[n] for n in range(1, count + 2)] == [2] * count + [20]
        assert events[-2]['damage_type'] == 1 and events[-2]['source_character_uid'] == 301
        for i, event in enumerate(events[:-2]):
            assert event['damage_type'] == (5 if batch['element'] else 3)
            assert event['source_character_uid'] == (101 if i % 2 else 301)
            assert event['target_uid'] == ('502' if i % 2 and batch['split'] else '501')
        for event in events[:-1]:
            assert event['amount'] == 0
            assert set(event['proof']) == {'method', 'settlement_wire_version', 'atomic_hp_pending'}
            assert not {'shield_absorbed', 'killed', 'nominal_amount', 'settlement_complete'} & event.keys()


@pytest.fixture(scope='module')
def reports():
    return node("""
const {run} = require('./tests/event_probe_atomic_shield_copy_fixture');
const nested = require('./tests/event_probe_component_fixture');
const cases = {};
for (const variant of ['rebase', 'rebase_copy_change', 'lethal_positive', 'cross_good', 'cross_writer',
                       'during_finish', 'during_finish_splash', 'during_finish_no_formula']) {
  const options = {hitEvidence:true, owned:true, variant, terminalFault:variant};
  cases[variant] = variant.startsWith('during') ? nested.run('own_finishes', options)
    : run(variant.startsWith('cross') ? 'full' : 'partial', options);
}
console.log(JSON.stringify(cases));
""")


@pytest.mark.parametrize('case,hp,shield,total,overkill', [
    ('rebase', 30, 10, True, None),
    ('rebase_copy_change', 30, 10, False, None),
    ('lethal_positive', 20, 10, True, 10),
    ('during_finish', 30, 0, True, 10),
    ('during_finish_no_formula', 30, 0, True, None),
])
def test_live_consumer_history_and_projection_agree(reports, case, hp, shield, total, overkill, tmp_path):
    report = reports[case]
    _, observer, capture, raw = ordinary(report, 'native_pc', capability=8)
    active = capture.sample()
    observer.records = deepcopy(raw)
    assert capture.sample() == active
    assert observer.acknowledged == len(raw)
    persisted = terminal_history_roundtrip(report, tmp_path, capability=8)
    for stats in (active, persisted):
        assert stats['hp_settlement_basis'] == 'atomic_hp_v8_ledger_only'
        lane = stats['rows'][ROOT_CID]['settled_damage']
        assert lane['hp_evidence']['canonical_hits'] == lane['observed_hits'] == 1
        assert lane['hp_evidence']['legacy_complete_hits'] == 0
        assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == shield
        assert lane['effective_evidence']['verified_hits'] == int(total)
        assert lane['overkill_damage'] == overkill
        row = next(r for r in view(stats)['entries'] if r['owner_id'] == ROOT_CID)
        assert row['value'] == hp + shield and row['incomplete'] is not total
        altered = deepcopy(stats)
        del altered['rows'][ROOT_CID]['settled_damage']['hp_evidence']
        assert not _same_statistics(stats, altered)


@pytest.mark.parametrize('fault', ['pending', 'legacy', 'payout', 'downgrade', 'one_sided', 'missing_commit'])
def test_invalid_batch_has_no_partial_money_and_no_ack(reports, fault):
    report = deepcopy(reports['during_finish_splash'])
    events = report['events']
    hit = next(e for e in events if e['kind'] == 'damage_settlement')
    commit = next(e for e in events if e['kind'] == 'atomic_hp_commit')
    body = commit['proof']['atomic_hp_commit']
    if fault == 'pending':
        del hit['proof']['atomic_hp_pending']
    elif fault == 'legacy':
        hit.update(settlement_complete=True, killed=True, shield_absorbed=70, nominal_amount=100)
    elif fault == 'payout':
        hit['amount'] = 5
    elif fault == 'downgrade':
        body['version'] = 7
    elif fault == 'one_sided':
        body['components'][0]['hit_accumulator']['unit_return_bits'] = '1'
    else:
        events.remove(commit)
    _, observer, capture, _ = ordinary(report, 'native_pc', capability=8)
    with pytest.raises(StreamGap):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == observer.acknowledged == 0


@pytest.mark.parametrize('case,child_hp', [('cross_good', 0), ('cross_writer', None), ('during_finish_splash', 5)])
def test_multiplayer_reduces_at_the_original_role_without_nominal_backfill(reports, case, child_hp):
    report = reports[case]
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    members = [member(3, uid=301, cid=ROOT_CID), member(3, uid=101, cid=INTERVAL_CID),
               member(1, uid=999, cid=INTERVAL_CID)]

    def native(when):
        return dict(context(when, root=identity['scope_key'], phase=identity['phase'],
                            native_round=identity['round'], members=members), collection_mode='all')

    meter = MultiplayerBattleStatistics()
    declared = quality(report, capability=8)
    consume(meter, 0, native=native(0), quality=declared)
    result = consume(meter, 1, events, native=native(1), quality=declared)
    assert consume(meter, 1, events, native=native(1), quality=declared) == result
    local = player(result, 3)
    actors = {a['actor_uid']: a['ledger'] for a in local['actor_ledgers']}
    assert not local['coverage_complete']
    assert actors[301]['known_hp_damage'] == (30 if case == 'during_finish_splash' else 5)
    assert actors[101]['known_hp_damage'] == (child_hp or 0)
    if case.startswith('cross'):
        # Both the parent and the shielded child belong to the same actor.
        assert actors[301]['known_shield_damage'] == 40 and actors[301]['observed_hits'] == 2
        assert actors[301]['hp_evidence']['unverified_hits'] == int(child_hp is None)
        assert not actors[101]['observed_hits']
    else:
        assert actors[101]['hp_evidence']['unverified_hits'] == 0
        assert actors[101]['observed_hits'] >= 1 and actors[101]['nominal_hits'] == 0
    assert all(not a['ledger']['observed_hits'] for a in player(result, 1)['actor_ledgers'])


def test_unavailable_ledger_cannot_become_a_legacy_feed():
    from event_capture import LiveEventCapture
    from event_probe import NATIVE_PC_CONTRACT
    from test_event_probe_parity import CanonicalCollector, BoundedObserver, declared_quality, first_window

    class Declared(BoundedObserver):
        def mark(self):
            return dict(super().mark(), **self.quality)

    declared = dict(declared_quality(), partial_damage_version=8, atomic_hp_settlement_version=8,
                    enemy_damage_ready=False, damage_settlement_ready=False)
    collector = CanonicalCollector('native_pc')
    observer = Declared(collector, NATIVE_PC_CONTRACT, declared)
    capture = LiveEventCapture(collector, observer)
    capture.sample()
    stats = capture.adapter.statistics
    assert not stats.legacy_observation_mode and stats.settlement_stream_incomplete
    collector.frame, collector.game_time, collector.damage = 30, 1, 20
    observer.append(first_window()[1:2])
    with pytest.raises(StreamGap, match='legacy damage event'):
        capture.sample()
    assert observer.ack_calls == [0] and not stats.settled

    meter = MultiplayerBattleStatistics()
    consume(meter, 0, quality=declared)
    assert meter._players and all(not p.statistics.legacy_observation_mode for p in meter._players.values())
    result = consume(meter, 1, observer.records, quality=declared)
    assert 'atomic HP: legacy damage event in ledger stream' in result['reasons']


def test_elemental_bar_precedes_its_sourceless_child_without_a_second_payout():
    report = node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const h=harness({main:true,hitEvidence:true,shieldExecute:true}),{f,source,apply,spawn,writeHp}=h;
const t=h.enemy('enemy_burst',501);
f.write(t.add(0x40),100n<<32n);
const bar=f.modifier(source,t,8,0,0);f.write(bar.add(0x60),5);
const b=spawn(bar,t);
const m=f.modifier(source,t,9,0,5);
f.write(m,f.ptr(0));f.write(m.add(8),0);
const u=spawn(m,t);
writeHp(t,91);
apply.onLeave.call(u);apply.onLeave.call(b);
const mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
console.log(JSON.stringify({mark,batch,events:batch.events}));
""")
    events = report['events']
    assert [e['kind'] for e in events] == ['elemental_bar', 'damage_settlement', 'atomic_hp_commit']
    assert events[1]['source'] is None and events[1]['damage_type'] == 5
    assert atomic_settlement_resolutions(events, 8, 8) == ({2: 9}, {})
    # Use the actual certified owner of the bar in the ordinary-stage roster.
    from test_event_probe_parity import CanonicalCollector, BoundedObserver
    from event_capture import LiveEventCapture
    from event_probe import NATIVE_PC_CONTRACT

    collector = CanonicalCollector('native_pc')
    collector.cid, collector.uid = ROOT_CID, 301
    observer = BoundedObserver(collector, NATIVE_PC_CONTRACT, quality(report, capability=8))
    mark = observer.mark
    observer.mark = lambda: dict(mark(), partial_damage_version=8, atomic_hp_settlement_version=8)
    capture = LiveEventCapture(collector, observer)
    capture.sample()
    collector.frame, collector.game_time = 30, 1
    raw = deepcopy(events)
    for event in raw:
        event.pop('native_autochess_scope', None)
    observer.append(raw)
    result = capture.sample()
    lane = result['rows'][ROOT_CID]['settled_damage']
    assert lane['observed_hits'] == 1 and lane['known_hp_damage'] == 9
    assert lane['nominal_hits'] == 0 and not lane['complete']
    assert observer.acknowledged == 3
