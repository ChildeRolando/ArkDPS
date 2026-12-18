"""One accepted C8 commit, distinct player projections and no invented hit."""
from copy import deepcopy

import pytest

from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_accumulator import node
from test_atomic_hp_main_integration import quality
from test_multiplayer_native_context import PLAYERS, consume, context, member, player


@pytest.fixture(scope='module')
def reports():
    return node("""
const {run}=require('./tests/ledger_resource_identity_fixture');
const shield=require('./tests/event_probe_atomic_shield_copy_fixture');
console.log(JSON.stringify({
  paid:shield.run('partial',{variant:'rebase',hitEvidence:true,owned:true}),
  hp:run('char_peer',{type:71}),
  shield:run('char_peer',{type:71,move:0,layers:[25]}),
  token:run('token_pet',{type:71}),
  device:run('trap_stage'),
  unknown:run('other_unit'),
  interrupted:run('trap_stage',{fault:'balance'}),
}));
""")


def play(report, members, *, before=None, mode='all', foreign=False):
    events = deepcopy(report['events'])
    event, = events
    stamp = event['native_autochess_scope']
    stamp['collection_mode'] = mode
    def native(when, roster):
        return dict(context(when, root=stamp['scope_key'], phase=stamp['phase'],
                            native_round=stamp['round'] + int(foreign), members=roster),
                    collection_mode=mode)
    declared = quality(report, capability=8)
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0, members if before is None else before), quality=declared)
    snapshot = native(1, members)
    result = consume(meter, 1, events, native=snapshot, quality=declared)
    assert meter._sequence == 1 and meter._received[1] == event
    assert consume(meter, 1, deepcopy(events), native=snapshot, quality=declared) == result
    players = {uid: p.statistics for uid, p in meter._players.items()}
    for stats in players.values():
        assert not stats.settled and not stats.settlement_unassigned['hits']
        assert stats.resource_coverage['commits'] == int(not foreign)
    return players


@pytest.mark.parametrize('case', ['hp', 'shield', 'token'])
@pytest.mark.parametrize('index,mode', [(2, 'all'), (2, 'local'), (3, 'local')])
def test_member_and_host_follow_account_not_side_or_name(reports, case, index, mode):
    # Same prefab on another account, identical side, another actor on this
    # account and a data UID matching the source's deployment UID.
    uid = PLAYERS[index - 1]['uid']
    actor_uid = 232 if case == 'token' else 101
    members = [member(index, uid=actor_uid, cid='char_peer', side=1),
               member(index, uid=231, cid='char_teammate', side=1),
               member(1, uid=11, cid='char_peer', side=1)]
    if case == 'token':
        members.append(member(index, uid=101, cid='token_pet', side=1, is_token=True,
                              host_key='char_peer', host_uid=actor_uid))
    players = play(reports[case], members, mode=mode)
    assert set(players) == ({PLAYERS[2]['uid']} if mode == 'local' else {p['uid'] for p in PLAYERS})
    for account, stats in players.items():
        assert not stats.settlement_stream_incomplete
        expected = {f'{uid}:char_peer#{actor_uid}'} if account == uid else set()
        assert stats.settlement_source_incomplete == expected
        assert stats.resource_coverage['outside_player'] == int(account != uid)


@pytest.mark.parametrize('case', ['changed_account', 'unknown', 'missing_member', 'device_claim', 'interrupted'])
def test_unproved_exclusion_and_broken_journals_stay_unknown(reports, case):
    source = member(2, uid=101, cid='char_peer')
    members = [source]
    prior = None
    if case == 'changed_account':
        prior = [dict(source, player_index=1)]
    if case == 'device_claim':
        members.append(member(3, uid=301, cid='trap_stage'))
    if case == 'missing_member':
        members = [member(1, uid=11, cid='char_peer')]
    report = reports[{'device_claim':'device', 'changed_account':'hp', 'missing_member':'hp'}.get(case, case)]
    for stats in play(report, members, before=prior).values():
        assert stats.settlement_stream_incomplete and not stats.settlement_source_incomplete
        assert stats.resource_coverage['unresolved'] == 1


def test_device_and_foreign_round_have_different_resource_effects(reports):
    members = [member(3)]
    for stats in play(reports['device'], members).values():
        assert stats.resource_coverage['outside_player'] == 1
        assert not stats.settlement_stream_incomplete and not stats.settlement_source_incomplete
    for stats in play(reports['hp'], members, foreign=True).values():
        assert stats.resource_coverage['outside_player'] == 0
        assert not stats.settlement_stream_incomplete and not stats.settlement_source_incomplete


@pytest.mark.parametrize('account', [1, 2])
def test_zero_originals_for_one_actor_still_affects_its_account_not_the_paid_actor(reports, account):
    paid = reports['paid']
    stamp = paid['events'][0]['native_autochess_scope']
    members = [member(account, uid=101, cid='char_peer'), member(2, uid=301, cid='char_4082_qiubai')]

    def native(t):
        return dict(context(t, root=stamp['scope_key'], phase=stamp['phase'],
                            native_round=stamp['round'], members=members), collection_mode='all')

    meter = MultiplayerBattleStatistics()
    declared = quality(paid, capability=8)
    consume(meter, 0, native=native(0), quality=declared)
    before = consume(meter, 1, paid['events'], native=native(1), quality=declared)
    assert player(before, 2)['coverage_complete']
    observation, = deepcopy(reports['hp']['events'])
    observation['sequence'] = meter._sequence + 1
    for item in (observation, observation['native_autochess_scope']):
        item.update(frame=60, game_time=2)
    after = consume(meter, 2, [observation], native=native(2), quality=declared)
    result = player(after, 2)
    assert result['observed_damage'] == 40
    assert result['coverage_complete'] is (account != 2)
    actors = {r['unique_id']: r['ledger'] for r in result['actor_ledgers']}
    assert actors[301]['complete'] and actors[301]['observed_hits'] == 1
    missing, = (r['ledger'] for r in player(after, account)['actor_ledgers'] if r['unique_id'] == 101)
    assert not missing['complete'] and missing['observed_hits'] == 0
