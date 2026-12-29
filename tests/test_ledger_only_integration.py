"""The ledger owns amounts from original registration through final ACK and history."""
from copy import deepcopy

import pytest

from atomic_components import LedgerHit
from atomic_hp import atomic_settlement_resolutions, preflight_settlements
from capture_battles import _same_statistics
from event_probe import StreamGap
from event_stream import reducer_input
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


def test_only_preflight_pays_the_original_without_changing_the_wire(reports, monkeypatch):
    from stats_core import Statistics
    def retired(*args, **kwargs):
        pytest.fail('a C8 hit visited a retired amount path')
    monkeypatch.setattr(Statistics, 'record_damage_settlement', retired)
    monkeypatch.setattr(Statistics, '_legacy_components', retired)
    monkeypatch.setattr('event_stream.atomic_hp_provenance', retired)
    monkeypatch.setattr('event_probe._replace_legacy_hp', retired)
    _, observer, capture, raw = ordinary(reports['rebase'], 'native_pc', capability=8)
    original = deepcopy(raw)
    batch = preflight_settlements(raw, 8, 8)
    hit, = [record for record in raw if record['kind'] == 'damage_settlement']
    flag, decision, payload = reducer_input(hit, batch, 8)
    assert flag is None and type(decision) is LedgerHit
    assert payload['amount'] == hit['amount'] == 0 and decision.hp == 30
    assert decision.components.shield == 10 and decision.target_uid == hit['target_uid']
    assert capture.sample()['rows'][ROOT_CID]['settled_damage']['effective_damage'] == 40
    assert raw == original and observer.acknowledged == len(raw)


@pytest.mark.parametrize('fault', ['sequence', 'source_instance_uid', 'target_uid', 'damage_type',
                                   'old_flag', 'placeholder', 'dictionary', 'missing', 'capability'])
def test_ledger_payment_cannot_be_rebound_or_borrowed(reports, fault, monkeypatch):
    _, observer, capture, raw = ordinary(reports['rebase'], 'native_pc', capability=8)
    stream = capture.adapter.event_stream
    hit, = [event for event in raw if event['kind'] == 'damage_settlement']

    def corrupt(event, batch, capability):
        flag, decision, payload = reducer_input(event, batch, capability)
        if event['kind'] != 'damage_settlement':
            return flag, decision, payload
        assert hit['sequence'] == stream.sequence + 1 and type(decision) is LedgerHit
        if fault == 'capability':
            stream.statistics.atomic_hp_settlement_version = 7
        elif fault == 'old_flag':
            flag = True
        elif fault == 'placeholder':
            payload['amount'] = decision.hp
        elif fault == 'dictionary':
            decision = decision._asdict()
        elif fault == 'missing':
            decision = None
        else:
            decision = decision._replace(**{fault: '99999' if fault == 'target_uid' else 99999})
        return flag, decision, payload

    monkeypatch.setattr('event_capture.reducer_input', corrupt)
    with pytest.raises(StreamGap, match='invalid consumer ledger hit'):
        capture.sample()
    assert not stream.statistics.settled and stream.sequence == hit['sequence'] - 1
    assert observer.acknowledged == 0


@pytest.mark.parametrize('case,hp,shield,total,overkill', [
    ('rebase', 30, 10, True, 0),
    ('rebase_copy_change', 30, 10, False, 0),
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


@pytest.mark.parametrize('case,child_hp', [('cross_good', 0), ('cross_writer', 0), ('during_finish_splash', 5)])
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


def nested_after_ep(kind, *, direct=False):
    return node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const h=harness({main:true,hitEvidence:true,shieldExecute:true}),{f,source,apply,spawn,writeHp}=h;
const t=h.enemy('enemy_burst',501);
f.write(t.add(0x40),100n<<32n);
const bar=f.modifier(source,t,8,0,0);f.write(bar.add(0x60),5);
const b=spawn(bar,t);
const m=f.modifier(source,t,9,0,KIND);
if(!DIRECT){f.write(m,f.ptr(0));f.write(m.add(8),0);}
const u=spawn(m,t);
writeHp(t,91);
apply.onLeave.call(u);apply.onLeave.call(b);
const mark=f.mark(),batch=f.context.rpc.exports.readEvents(0,mark.sequence);
console.log(JSON.stringify({mark,batch,events:batch.events}));
""".replace("KIND", str(kind)).replace("DIRECT", str(direct).lower()))


@pytest.mark.parametrize('kind,direct', [(1, False), (2, False), (3, False), (5, False), (5, True)])
def test_nested_ep_preserves_the_debit_without_a_second_payout(kind, direct, tmp_path):
    report = nested_after_ep(kind, direct=direct)
    events = report['events']
    assert [e['kind'] for e in events] == ['damage_settlement', 'atomic_hp_commit']
    assert events[0]['source'] == (ROOT_CID if direct else None) and events[0]['damage_type'] == kind
    hp, components = atomic_settlement_resolutions(events, 8, 8)
    assert hp == {1: 9}
    if direct:
        assert set(components) == {1} and components[1].terminal == 'alive' and components[1].nominal is None
    else:
        assert components == {}
    # Only the direct-source positive control can be assigned to the actor.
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
    assert observer.acknowledged == 2
    observer.records = deepcopy(raw)
    assert capture.sample() == result and observer.acknowledged == 2
    saved = terminal_history_roundtrip(report, tmp_path, capability=8)
    for stats in (result, saved):
        lane = stats['rows'][ROOT_CID]['settled_damage']
        assert lane['nominal_hits'] == 0
        gap = stats['settlement_unassigned']
        if direct:
            assert lane['observed_hits'] == 1 and lane['known_hp_damage'] == 9
            assert not lane['complete']
            assert gap['hits'] == gap['hp'] == 0
        else:
            assert gap['hits'] == gap['unscoped_hits'] == 1 and gap['hp'] == 9
            assert stats['overkill_coverage_complete'] is False and stats['overkill_damage'] is None
            assert lane['observed_hits'] == lane['known_hp_damage'] == 0
            assert not stats['rows'][ROOT_CID]['burst_count'] and not stats['rows'][ROOT_CID]['burst_damage']
            assert stats['source_policy'] == 'direct_source_only_without_element_bar'


def test_unknown_damage_operation_keeps_resource_evidence_without_inventing_a_hit():
    from atomic_hp import preflight_settlements
    events = nested_after_ep(99)['events']
    assert [event['kind'] for event in events] == ['atomic_hp_commit']
    batch = preflight_settlements(events, 8, 8)
    assert batch.hp == {} and batch.resources[1].hp_reconciled and batch.gaps[1].hp


def test_old_bar_cannot_allocate_a_ledger_hit_even_in_the_same_tick():
    from stats_core import Statistics
    for uid in (101, 301):
        stats = Statistics('same-tick', 0, event_coverage=True)
        stats.damage_settlement_version = stats.atomic_hp_settlement_version = 8
        stats.record_settlement_bar('501', 'enemy_burst', 'same', 'local', ROOT_CID, uid,
                                    sequence=1, frame=30, game_time=1)
        assert not stats.settlement_bars and not stats.settlement_bar_origins
        for seq, kind in enumerate((1, 2, 3, 5), 2):
            stats.record_ledger_hit(1, 'local', ROOT_CID, uid, None, 'enemy_burst',
                                    LedgerHit(seq, None, '501', kind, 9, None))
        assert not stats.settled and not stats.settled_boss and not stats.settlement_supplements
        assert stats.settlement_unassigned == {'hits': 4, 'hp': 36, 'shield': 0}


@pytest.mark.parametrize('direct', [False, True])
def test_multiplayer_unresolved_debit_belongs_to_one_round_not_each_account(direct):
    report = nested_after_ep(2, direct=direct)
    events = report['events']
    identity = events[0]['native_autochess_scope']
    # Keep an eligible actor for the empty-source case. For the named case
    # neither of the same-name actors has the observed UID.
    members = [member(3, uid=777 if direct else 301, cid=ROOT_CID), member(1, uid=999, cid=ROOT_CID)]

    def native(when):
        return dict(context(when, root=identity['scope_key'], phase=identity['phase'],
                            native_round=identity['round'], members=members), collection_mode='all')

    meter = MultiplayerBattleStatistics()
    declared = quality(report, capability=8)
    consume(meter, 0, native=native(0), quality=declared)
    result = consume(meter, 1, events, native=native(1), quality=declared)
    assert consume(meter, 1, events, native=native(1), quality=declared) == result
    item, = result['unknown_attribution']
    assert item['reason'] == ('source_uid_unmapped' if direct else 'direct_source_empty')
    assert item['events'] == 1
    assert item['observed_resources'] == {'hp': 9, 'hp_hits': 1, 'shield_hits': 0, 'shield_total_hits': 0}
    for p in meter._players.values():
        assert not p.statistics.settled and not p.statistics.settlement_unassigned['hits']
        assert p.stream.sequence == 2
    assert not player(result, 3)['coverage_complete'] and not player(result, 1)['coverage_complete']


@pytest.mark.parametrize('case, hits, hp, shield, total_hits', [
    ('rebase', 1, 30, 10, 1), ('rebase_copy_change', 1, 30, 10, 0),
    ('cross_good', 2, 5, 40, 1)])
def test_shared_resource_totals_count_zero_hp_and_partial_shield_independently(
        reports, case, hits, hp, shield, total_hits):
    report = reports[case]
    events = deepcopy(report['events'])
    scope = events[0]['native_autochess_scope']
    members = [member(3, uid=777, cid=ROOT_CID), member(1, uid=999, cid=ROOT_CID)]

    def native(when):
        return dict(context(when, root=scope['scope_key'], phase=scope['phase'],
                            native_round=scope['round'], members=members), collection_mode='all')

    meter = MultiplayerBattleStatistics()
    declared = quality(report, capability=8)
    consume(meter, 0, native=native(0), quality=declared)
    result = consume(meter, 1, events, native=native(1), quality=declared)
    item, = result['unknown_attribution']
    assert item['events'] == hits
    assert item['observed_resources'] == dict(hp=hp, hp_hits=hits, shield=shield,
                                               shield_hits=1, shield_total_hits=total_hits)
    assert all(not p.statistics.settlement_unassigned['hits'] and not p.statistics.settled
               for p in meter._players.values())
    assert all(p.stream.sequence == events[-1]['sequence'] for p in meter._players.values())
    assert consume(meter, 1, events, native=native(1), quality=declared) == result

    # The exact same physical facts cannot become a receipt of a different scope.
    wrong = MultiplayerBattleStatistics()
    consume(wrong, 0, native=dict(native(0), collection_mode='local'), quality=declared)
    other = consume(wrong, 1, events, native=dict(native(1), collection_mode='local'), quality=declared)
    assert any(x['reason'] == 'event_scope_mismatch' for x in other['unknown_attribution'])
    assert all('observed_resources' not in x for x in other['unknown_attribution'])


def test_each_extra_hit_returns_to_its_original_actor_across_players_and_orders():
    """Six separate attackers each trigger the same source. Never infer that source from topology."""
    cases = node("""
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const assert=require('node:assert/strict');
const reports=[];
for(const triggerFirst of [true,false]) for(const split of [true,false]){
 const {f,apply,writeHp,enemy,spawn}=harness({main:true,hitEvidence:true,shieldExecute:true});
 const uids=[101,201,301,401,102,202,303];
 const actors=uids.map((uid,i)=>{
   const unit=f.unit(i===6?'char_assist':i<4?'char_shared':'char_extra',20+i);
   f.write(unit.add(0x538).readPointer().add(0x6c),uid);
   f.write(unit.add(0x10),f.alloc());
   return unit;
 });
 const targets=[enemy('enemy_1',501),enemy('enemy_2',502)],balances=[1000,1000];
 targets.forEach(t=>writeHp(t,1000));
 const take=f.callback('OnTakeDamage',f.unitClass);
 function open(index,targetIndex,amount,type){
   const target=targets[targetIndex],mod=f.modifier(actors[index],target,amount,0,type);
   const owner=spawn(mod,target),call={threadId:1};
   take.onEnter.call(call,[target,mod,f.ptr(0)]);take.onLeave.call(call);
   return {
     post(){writeHp(target,balances[targetIndex]-=amount);f.write(mod.add(0x48),-BigInt(amount)<<32n);},
     close(){apply.onLeave.call(owner);}
   };
 }
 const vm=require('node:vm');
 const skill=kind=>vm.runInContext("record('char_assist',"+JSON.stringify(kind)+",1,time(),"+
   "{method:'Character.OnSkillCastSucceed'},{skill_key:'assist',source_instance_uid:26},303)",f.context);
 skill('skill_start');
 for(let i=0;i<6;i++){
   const index=split?i%2:0, action=open(i,index,10+i,1);
   if(!triggerFirst)action.post();
   const trigger=open(6,split?1-index:0,2+i,3);
   trigger.post();trigger.close();
   // The third child already returned. The root has not yet committed.
   if(i===2)skill('skill_end');
   if(triggerFirst)action.post();
   action.close();
 }
 const mark=f.mark(), batch=f.context.rpc.exports.readEvents(0,mark.sequence);
 assert.equal(mark.error,null);
 assert.equal(mark.ledger_coverage.hits,12);
 assert.equal(mark.ledger_coverage.orphan_targets,0);
 assert.equal(f.context.rpc.exports.ackEvents(mark.sequence).acknowledged,20);
 reports.push({split,batch,events:batch.events});
}
console.log(JSON.stringify(reports));
""")
    assert len(cases) == 4
    uids = (101, 201, 301, 401, 102, 202, 303)
    members = [member(uid // 100, uid=uid, cid='char_shared' if i < 4 else 'char_extra' if i < 6 else 'char_assist')
               for i, uid in enumerate(uids)]
    for report in cases:
        events = report['events']
        hp, facts = atomic_settlement_resolutions(events, 8, 8)
        assert len(hp) == len(facts) == 12
        assert all(f.shield_total_known and f.shield == 0 and f.terminal == 'alive' for f in facts.values())
        assert [e['kind'] for e in events[7:11]] == [
            'damage_settlement', 'skill_end', 'damage_settlement', 'atomic_hp_commit']
        receipts = [e for e in events if not e['kind'].startswith('skill_')]
        for i in range(6):
            trigger, action, commit = receipts[3*i:3*i+3]
            assert (trigger['source_character_uid'], hp[trigger['sequence']]) == (303, 2+i)
            assert (action['source_character_uid'], hp[action['sequence']]) == (uids[i], 10+i)
            assert (trigger['target_uid'] != action['target_uid']) is report['split']
            assert len(commit['proof']['atomic_hp_commit']['transfers']) == 2
        scope = events[0]['native_autochess_scope']

        def native(when):
            return dict(context(when, root=scope['scope_key'], phase=scope['phase'],
                                native_round=scope['round'], members=members), collection_mode='all')

        meter = MultiplayerBattleStatistics()
        declared = quality(report, capability=8)
        consume(meter, 0, native=native(0), quality=declared)
        state = consume(meter, 1, events, native=native(1), quality=declared)
        assert consume(meter, 1, events, native=native(1), quality=declared) == state
        by_actor = {(i, a['actor_uid']): a['ledger'] for i in range(1, 5) for a in player(state, i)['actor_ledgers']}
        assert len(by_actor) == 7
        for i, uid in enumerate(uids):
            ledger = by_actor[uid // 100, uid]
            assert ledger['observed_hits'] == (6 if i == 6 else 1)
            assert ledger['known_hp_damage'] == ledger['effective_damage'] == (27 if i == 6 else 10+i)
            assert ledger['effective_evidence']['complete'] and not ledger['nominal_hits']
        assert sum(x['known_hp_damage'] for x in by_actor.values()) == 102
        assisted = by_actor[3, 303]
        assert assisted['skill_split_effective_complete']
        assert assisted['observed_skill_damage_effective'] == 9
        assert assisted['observed_non_skill_damage_effective'] == 18
