"""Only an independently closed v5 result survives unrelated old proof failures."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_hp_provenance, atomic_settlement_resolutions
from event_probe import event_processing_payload
from event_stream import StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from test_atomic_formula_nominal_independence import (
    ROOT_CID, CHILD_CID, ordinary, quality, history_roundtrip)
from test_multiplayer_native_context import consume, context, member, player


ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENTS = ('native_pc', 'mumu', 'owned')
POSITIVES = ('outputs', 'outputs_target', 'before_conflict', 'before_conflict_type')
NEGATIVES = ('outputs:final_bit_mismatch', 'outputs:source_uid', 'outputs:target_uid',
             'outputs:clock', 'outputs:cancel', 'outputs:wrong_return_lease', 'outputs:entry_mismatch',
             'outputs:closing_remainder', 'outputs:formula_ambiguous', 'outputs:optional_pair_below_hp',
             'before_conflict:formula_ambiguous', 'before_conflict:formula_source_uid',
             'before_conflict:formula_target_uid', 'before_conflict:formula_type')


@pytest.fixture(scope='module')
def uncoupled_reports():
    result = subprocess.run(['node', 'tests/event_probe_formula_nominal_uncoupled_fixture.js'], cwd=ROOT,
                            capture_output=True, encoding='utf-8', check=True, timeout=60)
    return json.loads(result.stdout)


def root(report):
    event = next(event for event in report['events'] if event['kind'] == 'damage_settlement'
                 and event['source'] == ROOT_CID)
    hp, decisions = atomic_settlement_resolutions(report['events'], 8, report['mark']['atomic_hp_settlement_version'])
    return event, hp[event['sequence']], decisions[event['sequence']]


def lane_is_independent(lane):
    assert lane['known_hp_damage'] == 30 and lane['observed_damage'] == 40
    assert lane['known_shield_damage'] == 0 and lane['nominal_hits'] == 1
    assert lane['mitigation_matched_hits'] == 0 and lane['observed_mitigation_before'] is None
    assert lane['observed_skill_damage'] == 40 and lane['observed_skill_damage_effective'] == 30
    assert lane['observed_non_skill_damage'] == lane['observed_non_skill_damage_effective'] == 0
    assert lane['complete'] is False and lane['unverified_hits'] == 1
    assert lane['observed_overkill_damage'] == 0


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('schedule', POSITIVES)
def test_closed_formula_result_does_not_depend_on_ambiguous_output_or_before(uncoupled_reports, environment, schedule):
    report = uncoupled_reports[environment + ':' + schedule]
    raw = deepcopy(report['events'])
    event, hp, decision = root(report)
    assert report['mark']['error'] is None
    assert hp == 30 and decision.nominal == 40 and decision.mitigation is None
    assert decision.terminal == 'alive' and decision.shield_total_known is False
    assert event['settlement_complete'] is False
    inputs, = report['callback_inputs']
    assert inputs['own_return_lease'] and inputs['canonical_original'] and inputs['nominal_direct']
    if schedule == 'outputs':
        assert inputs['settlement_ambiguous']
    elif schedule == 'outputs_target':
        assert inputs['output_ambiguous'] and not inputs['settlement_ambiguous']
    else:
        assert inputs['before_conflict'] and not inputs['before_known']
    if environment == 'owned':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    assert report['events'] == raw


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('schedule', NEGATIVES)
def test_real_result_identity_raw_cancel_clock_or_candidate_conflicts_still_withhold_nominal(
        uncoupled_reports, environment, schedule):
    report = uncoupled_reports[environment + ':' + schedule]
    _, decisions = atomic_settlement_resolutions(report['events'], 8, 5)
    assert all(decision.nominal is None for decision in decisions.values())
    if schedule == 'outputs:clock':
        assert report['mark']['error'] == 'atomic HP root crossed its clock or scope'
        observer, capture, _ = ordinary(uncoupled_reports[environment + ':outputs'],
                                        'mumu' if environment == 'mumu' else 'native_pc')
        mark = observer.mark
        observer.mark = lambda: dict(mark(), error=report['mark']['error'])
        with pytest.raises(StreamGap):
            capture.sample()
        assert observer.acknowledged == 0


@pytest.mark.parametrize('environment', ENVIRONMENTS)
def test_one_formula_candidate_cannot_be_reused_by_a_second_real_apply(uncoupled_reports, environment):
    report = uncoupled_reports[environment + ':two_applies']
    hp, decisions = atomic_settlement_resolutions(report['events'], 8, 5)
    hits = [event for event in report['events'] if event['kind'] == 'damage_settlement' and event['source'] == ROOT_CID]
    assert len(hits) == 2 and [hp[event['sequence']] for event in hits] == [30, 15]
    assert [decisions[event['sequence']].nominal for event in hits] == [40, None]
    assert hits[0]['proof']['atomic_hp_pending']['root_frame_id'] != hits[1]['proof']['atomic_hp_pending']['root_frame_id']
    observer, capture, _ = ordinary(report, 'mumu' if environment == 'mumu' else 'native_pc')
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert lane['known_hp_damage'] == 45 and lane['observed_hits'] == 2
    # The second hit has its own complete legacy amount. Its retained fallback
    # is not a second use of the first formula result or a merged hit.
    assert hits[1]['settlement_complete'] is True and hits[1]['nominal_amount'] == 40
    assert lane['observed_damage'] == 80 and lane['nominal_hits'] == 2
    assert observer.acknowledged == report['mark']['sequence']


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('schedule', POSITIVES)
def test_old_v4_ambiguity_and_before_rules_remain_unknown(uncoupled_reports, environment, schedule):
    report = uncoupled_reports[environment + ':v4:' + schedule]
    _, hp, decision = root(report)
    assert report['mark']['atomic_hp_settlement_version'] == 4
    assert hp == 30 and decision.nominal is decision.mitigation is None
    assert all(fact['version'] == 1 for event in report['events'] if event['kind'] == 'atomic_hp_commit'
               for fact in event['proof']['atomic_hp_commit']['components'])


@pytest.mark.parametrize('environment', ENVIRONMENTS)
def test_optional_shield_pair_exception_cannot_skip_the_common_amount_budget(uncoupled_reports, environment):
    report = uncoupled_reports[environment + ':v4:optional_shield_budget']
    _, hp, decision = root(report)
    assert hp == 40 and decision.shield == 10 and decision.terminal == 'alive'
    assert decision.nominal is decision.mitigation is None
    if environment == 'owned':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])


@pytest.mark.parametrize('environment', ENVIRONMENTS)
def test_retained_old_v4_contradictory_nominal_is_still_rejected(uncoupled_reports, environment):
    report = uncoupled_reports[environment + ':v4:optional_shield_budget']
    events = deepcopy(report['events'])
    body = next(event['proof']['atomic_hp_commit'] for event in events if event['kind'] == 'atomic_hp_commit')
    fact = next(fact for fact in body['components'] if fact['frame_id'] == body['root_frame_id'])
    fact['nominal'] = dict(method='shield_incoming', amount=40, cancel_reason=0)
    with pytest.raises(ValueError, match='contradicts known effective damage'):
        atomic_settlement_resolutions(events, 8, 4)
    assert report['events'] != events


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('schedule', POSITIVES)
def test_nominal_reaches_the_original_skill_hit_without_upgrading_whole_coverage(uncoupled_reports, environment, schedule):
    report = uncoupled_reports[environment + ':' + schedule]
    observer, capture, records = ordinary(report, 'mumu' if environment == 'mumu' else 'native_pc')
    raw = deepcopy(records)
    result = capture.sample()
    lane_is_independent(result['rows'][ROOT_CID]['settled_damage'])
    assert result['rows'][CHILD_CID]['settled_damage']['known_hp_damage'] == 5
    assert observer.acknowledged == report['mark']['sequence']
    assert capture.sample() == result and records == raw


@pytest.mark.parametrize('schedule', POSITIVES)
def test_independent_nominal_roundtrips_ack_history_and_observation_replay(uncoupled_reports, tmp_path, schedule):
    result = history_roundtrip(uncoupled_reports['owned:' + schedule], tmp_path)
    assert result['atomic_hp_settlement_version'] == 5
    lane_is_independent(result['rows'][ROOT_CID]['settled_damage'])


@pytest.mark.parametrize('mode', ['all', 'local'])
@pytest.mark.parametrize('owner', [1, 3])
@pytest.mark.parametrize('schedule', POSITIVES)
def test_new_nominal_preserves_player_role_uid_and_skill_ownership(uncoupled_reports, mode, owner, schedule):
    report = uncoupled_reports['owned:' + schedule]
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    for event in events:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [member(owner, uid=301, cid=ROOT_CID), member(3, uid=101, cid=CHILD_CID),
               member(3 if owner == 1 else 1, uid=999, cid=ROOT_CID)]
    native = lambda when: dict(context(when, root=identity['scope_key'], phase=identity['phase'],
        native_round=identity['round'], members=members), collection_mode=mode)
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=quality(report))
    result = consume(meter, 1, events, native=native(1), quality=quality(report))
    actors = {(index, row['actor_uid']): row['ledger'] for index in (1, 2, 3, 4)
              for row in player(result, index)['actor_ledgers']}
    if mode == 'all' or owner == 3:
        lane_is_independent(actors[owner, 301])
    else:
        assert all(not lane['known_hp_damage'] for actor, lane in actors.items() if actor[1] == 301)
    assert all(lane['observed_hits'] == 0 for actor, lane in actors.items() if actor[1] == 999)
    assert consume(meter, 1, events, native=native(1), quality=quality(report)) == result


@pytest.mark.parametrize('schedule', POSITIVES)
def test_world_uses_the_same_hp_without_writing_player_amounts(uncoupled_reports, monkeypatch, schedule):
    report = uncoupled_reports['owned:' + schedule]
    _, capture, _ = ordinary(report, 'native_pc')
    adapter, stats = capture.adapter, capture.adapter.statistics
    stats.advance(1)
    identity = report['events'][0]['native_autochess_scope']
    adapter._events_only = True
    adapter._world_context = context(1, root=identity['scope_key'], phase=identity['phase'], native_round=identity['round'],
        members=[member(3, uid=301, cid=ROOT_CID), member(3, uid=101, cid=CHILD_CID)])
    adapter._world_previous_context = None
    adapter._world_actor_lookup = adapter._world_previous_actor_lookup = None
    adapter._world_identity = (identity['scope_key'], identity['phase'], identity['round'])
    seen, original = [], stats.record_damage_settlement

    def receive(*args, **kwargs):
        decision = kwargs['damage_components']
        seen.append((kwargs['world_only'], args[4], decision.nominal if decision else None))
        return original(*args, **kwargs)

    monkeypatch.setattr(stats, 'record_damage_settlement', receive)
    hp, decisions = atomic_settlement_resolutions(report['events'], 8, 5)
    raw = deepcopy(report['events'])
    for event in report['events']:
        adapter.accept_event(atomic_hp_provenance(event, hp), decisions.get(event['sequence']), session=stats.session,
            replay_record=event, **event_processing_payload(event, atomic_hp=hp))
    assert sorted(seen, key=lambda item: item[1]) == [(True, CHILD_CID, None), (True, ROOT_CID, 40)]
    assert not stats.settled and not stats.settled_boss
    assert sum(item['amount'] for item in stats.result()['enemy_damage']['by_uid'].values()) == 35
    assert adapter.event_stream.sequence == report['mark']['sequence'] and report['events'] == raw
