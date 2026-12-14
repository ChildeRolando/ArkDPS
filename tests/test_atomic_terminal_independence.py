"""Own terminal facts do not depend on optional nominal or legacy output proof."""
from copy import deepcopy
import json
import subprocess

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_hp import atomic_hp_provenance
from event_probe import event_processing_payload
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_component_integration import root_fact, root_lane
from test_atomic_hp_interval_integration import ROOT, ROOT_CID, INTERVAL_CID, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_atomic_shield_copy_independent import returns
from test_multiplayer_native_context import consume, context, member, player


@pytest.fixture(scope='module')
def terminals():
    script = """
const {run}=require('./tests/event_probe_component_fixture.js');
const result={};
for(const platform of ['native_pc','mumu','owned'])
 for(const mode of ['own_finishes','formula_gap'])
  for(const terminalFault of ['cancel','legacy_ambiguous','optional_amount','missing_finish']){
  result[platform+':'+(mode==='formula_gap'?'alive:':'')+terminalFault]=run(mode,
   {platform:platform==='mumu'?'mumu':'native_pc',owned:platform==='owned',terminalFault});
 }
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True,
                            text=True, encoding='utf-8', check=True, timeout=60)
    return json.loads(result.stdout)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('mode', ['partial', 'full'])
@pytest.mark.parametrize('variant', ['late_unknown', 'old_ambiguity', 'optional_amount_unavailable'])
def test_owned_alive_closure_survives_an_unrelated_nominal_axis_failure(returns, platform, mode, variant):
    report = returns[f'{platform}:{mode}:{variant}']
    _, facts = atomic_settlement_resolutions(report['events'], 8, 4)
    fact, = facts.values()
    assert fact.terminal == 'alive'
    assert fact.nominal is fact.mitigation is None


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('fault', ['cancel', 'legacy_ambiguous', 'optional_amount'])
def test_owned_finish_closure_survives_an_unrelated_nominal_axis_failure(terminals, platform, fault):
    report = terminals[f'{platform}:{fault}']
    fact = root_fact(report)
    assert fact['terminal']['state'] == 'finished'
    assert fact['nominal'] is fact['mitigation'] is None
    hp, components = atomic_settlement_resolutions(report['events'], 8, 4)
    event = next(e for e in report['events'] if e['kind'] == 'damage_settlement' and e['source'] == ROOT_CID)
    assert hp[event['sequence']] == 30
    assert components[event['sequence']].terminal == 'finished'
    # Independently captured terminal does not replace or erase the retained
    # old shield certificate. The optional-read fault happens after that
    # immutable complete hit already exists.
    assert components[event['sequence']].shield_total_known is (fault == 'optional_amount')
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
def test_a_zero_own_endpoint_without_real_finish_remains_unknown(terminals, platform):
    report = terminals[f'{platform}:missing_finish']
    assert root_fact(report)['terminal'] is None


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('fault', ['cancel', 'legacy_ambiguous', 'optional_amount'])
def test_terminal_fact_does_not_invent_nominal_shield_total_or_positive_overkill(terminals, platform, fault):
    report = terminals[f'{platform}:{fault}']
    _, observer, capture, records = ordinary(report, 'mumu' if platform == 'mumu' else 'native_pc')
    frozen = deepcopy(records)
    lane = root_lane(capture.sample())
    assert lane['known_hp_damage'] == 30
    assert lane['observed_hits'] == 1
    assert lane['observed_damage'] == (40 if fault == 'optional_amount' else None)
    assert lane['observed_overkill_damage'] == (10 if fault == 'optional_amount' else None)
    assert lane['overkill_coverage_complete'] is (fault == 'optional_amount')
    assert lane['complete'] is (fault == 'optional_amount')
    assert lane['observed_skill_damage_effective'] == 30
    observer.records = deepcopy(records)
    assert root_lane(capture.sample()) == lane
    assert records == frozen and observer.acknowledged == report['mark']['sequence']


@pytest.mark.parametrize('fault', ['cancel', 'legacy_ambiguous', 'optional_amount'])
def test_terminal_fact_reaches_actual_history_without_widening_other_axes(terminals, tmp_path, fault):
    report = terminals[f'native_pc:{fault}']
    result = terminal_history_roundtrip(report, tmp_path)
    lane = root_lane(result)
    assert lane['known_hp_damage'] == 30
    assert lane['observed_damage'] == (40 if fault == 'optional_amount' else None)
    assert lane['observed_overkill_damage'] == (10 if fault == 'optional_amount' else None)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu', 'owned'])
@pytest.mark.parametrize('fault', ['cancel', 'legacy_ambiguous', 'optional_amount'])
def test_independent_alive_zero_reaches_the_original_skill_hit(terminals, platform, fault):
    report = terminals[f'{platform}:alive:{fault}']
    fact = root_fact(report)
    assert fact['nominal'] is fact['mitigation'] is None
    assert fact['terminal'] == dict(state='alive', finish_sequence=None)
    _, observer, capture, records = ordinary(report, 'mumu' if platform == 'mumu' else 'native_pc')
    before = deepcopy(records)
    lane = root_lane(capture.sample())
    assert lane['known_hp_damage'] == 30 and lane['observed_hits'] == 1
    assert lane['observed_damage'] is None and lane['mitigation_matched_hits'] == 0
    assert lane['observed_overkill_damage'] == lane['overkill_damage'] == 0
    assert lane['overkill_matched_hits'] == 1 and lane['overkill_coverage_complete'] is True
    assert lane['complete'] is False
    assert lane['observed_skill_damage_effective'] == 30
    assert lane['observed_non_skill_damage_effective'] == 0
    assert records == before and observer.acknowledged == report['mark']['sequence']
    if platform == 'owned':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete'])


@pytest.mark.parametrize('fault', ['cancel', 'legacy_ambiguous', 'optional_amount'])
def test_independent_alive_zero_roundtrips_the_full_saved_archive(terminals, tmp_path, fault):
    result = terminal_history_roundtrip(terminals[f'native_pc:alive:{fault}'], tmp_path)
    lane = root_lane(result)
    assert lane['known_hp_damage'] == 30 and lane['observed_overkill_damage'] == 0
    assert lane['observed_damage'] is None and lane['complete'] is False


@pytest.mark.parametrize('mode', ['local', 'all'])
@pytest.mark.parametrize('owner', [1, 3])
@pytest.mark.parametrize('state,fault', [
    ('alive:', 'cancel'), ('alive:', 'legacy_ambiguous'), ('alive:', 'optional_amount'),
    ('', 'cancel'), ('', 'legacy_ambiguous'), ('', 'optional_amount'),
])
def test_terminal_decision_keeps_exact_player_role_and_skill_order(terminals, mode, owner, state, fault):
    report = terminals[f'native_pc:{state}{fault}']
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    for event in events:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [member(owner, uid=301, cid=ROOT_CID), member(3, uid=101, cid=INTERVAL_CID),
               member(3 if owner == 1 else 1, uid=999, cid=ROOT_CID)]
    native = lambda when: dict(context(when, root=identity['scope_key'], phase=identity['phase'],
        native_round=identity['round'], members=members), collection_mode=mode)
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=quality(report))
    result = consume(meter, 1, events, native=native(1), quality=quality(report))
    actors = {(index, row['actor_uid']): row['ledger'] for index in (1, 2, 3, 4)
              for row in player(result, index)['actor_ledgers']}
    if mode == 'all' or owner == 3:
        lane = actors[owner, 301]
        assert lane['known_hp_damage'] == 30 and lane['observed_hits'] == 1
        assert lane['observed_skill_damage_effective'] == 30
        assert lane['observed_non_skill_damage_effective'] == 0
        expected = 0 if state else 10 if fault == 'optional_amount' else None
        assert lane['observed_overkill_damage'] == expected
    else:
        assert not any(lane['known_hp_damage'] for key, lane in actors.items() if key[1] == 301)
    assert all(lane['observed_hits'] == 0 for key, lane in actors.items() if key[1] == 999)
    assert consume(meter, 1, events, native=native(1), quality=quality(report)) == result


@pytest.mark.parametrize('fault', ['cancel', 'legacy_ambiguous', 'optional_amount'])
def test_shared_world_receives_the_verified_terminal_without_player_money(terminals, monkeypatch, fault):
    report = terminals[f'native_pc:{fault}']
    _, _, capture, _ = ordinary(report, 'native_pc')
    adapter = capture.adapter
    stats = adapter.statistics
    stats.advance(1)
    identity = report['events'][0]['native_autochess_scope']
    adapter._events_only = True
    adapter._world_context = context(1, root=identity['scope_key'], phase=identity['phase'],
        native_round=identity['round'], members=[member(3, uid=301, cid=ROOT_CID),
                                               member(3, uid=101, cid=INTERVAL_CID)])
    adapter._world_previous_context = None
    adapter._world_actor_lookup = adapter._world_previous_actor_lookup = None
    adapter._world_identity = (identity['scope_key'], identity['phase'], identity['round'])
    observed = []
    original = stats.record_damage_settlement
    def receive(*args, **kwargs):
        observed.append((kwargs['world_only'], kwargs['damage_components'].terminal))
        return original(*args, **kwargs)
    monkeypatch.setattr(stats, 'record_damage_settlement', receive)
    hp, components = atomic_settlement_resolutions(report['events'], 8, 4)
    for event in report['events']:
        adapter.accept_event(atomic_hp_provenance(event, hp), components.get(event['sequence']),
            session=stats.session, replay_record=event, **event_processing_payload(event, atomic_hp=hp))
    assert set(observed) == {(True, 'alive'), (True, 'finished')}
    assert not stats.settled and not stats.settled_boss
    assert sum(row['amount'] for row in stats.result()['enemy_damage']['by_uid'].values()) == 35
    assert adapter.event_stream.sequence == report['mark']['sequence']
