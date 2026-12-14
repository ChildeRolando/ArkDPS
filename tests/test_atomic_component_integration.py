"""Real component callbacks through normal capture, player roles and archives.

Inputs are owned synthetic memory and native envelopes, never live evidence.
Each assertion concerns an independently observed component of the same hit.
"""
from copy import deepcopy
import json
import subprocess

import pytest

from event_stream import StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from native_pc.pc_runtime_layout import PC_2801_LAYOUT
from test_atomic_hp_interval_integration import ROOT, ROOT_CID, INTERVAL_CID, raw_commit, terminal_history_roundtrip
from test_atomic_hp_main_integration import ordinary, quality
from test_multiplayer_native_context import consume, context, member, player


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(
        ['node', 'tests/event_probe_component_fixture.js', json.dumps(PC_2801_LAYOUT.event_layout())],
        cwd=ROOT, encoding='utf-8', capture_output=True, timeout=60, check=True,
    )
    return json.loads(result.stdout)


def test_component_budget_uses_exact_wire_bytes_at_the_limit_and_between_frames():
    # Use Node's encoder as an independent oracle, including JSON escapes,
    # lone surrogates and true pairs. Early acceptance is safe only for one frame.
    script = r"""
const vm = require('node:vm'), assert = require('node:assert/strict');
const {harness} = require('./tests/event_probe_atomic_ledger_fixture.js');
const {f} = harness({main:true});
const budget = vm.runInContext('atomicComponentBudgetAfter', f.context);
const cap = 2 * 1024 * 1024;
for (const prefix of ['a', '中', '😀', '\ud800', '\udfff', '"\n\\', '中'.repeat(2048)]) {
  const base = Buffer.byteLength(JSON.stringify({prefix, tail:''}));
  for (const delta of [-1, 0, 1]) {
    const fact = {prefix, tail:'a'.repeat(cap - 2 - base + delta)};
    const wire = Buffer.byteLength(JSON.stringify([fact]));
    assert.equal(wire, cap + delta);
    assert.equal(budget(fact, 2, true), wire);
    assert.equal(budget(fact, 2, false), wire);
  }
  const small = {prefix}, first = budget(small, 2, false);
  assert.equal(first, Buffer.byteLength(JSON.stringify([small])));
  assert.ok(budget(small, 2, true) >= first && budget(small, 2, true) <= cap);
  const rest = 'x'.repeat(cap - first - 3);
  assert.equal(budget(rest, first + 1, false), cap);
  assert.equal(budget(rest + 'x', first + 1, false), cap + 1);
}
"""
    subprocess.run(['node', '-e', script], cwd=ROOT, timeout=60, check=True)


def root_lane(result):
    return result['rows'][ROOT_CID]['settled_damage']


def root_fact(report):
    if not any(event['kind'] == 'atomic_hp_commit' for event in report['events']):
        return None
    _, body = raw_commit(report['events'])
    root = next(frame for frame in body['frames'] if frame['parent_frame_id'] == 0)
    return next((fact for fact in body['components'] if fact['frame_id'] == root['frame_id']), None)


def assert_root(lane, *, hp=30, nominal=40, shield=0, mitigation=True, complete=False):
    assert lane['known_hp_damage'] == hp
    assert lane['known_shield_damage'] == shield
    assert lane['observed_damage'] == nominal
    assert lane['nominal_hits'] == (nominal is not None)
    assert lane['mitigation_matched_hits'] == int(mitigation)
    assert lane['observed_mitigation_before'] == (80 if mitigation else None)
    assert lane['observed_mitigation_after'] == (40 if mitigation else None)
    assert lane['complete'] is complete and lane['unverified_hits'] == int(not complete)
    assert lane['hp_evidence']['canonical_hits'] == 1
    assert lane['hp_evidence']['canonical_hp_damage'] == hp


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('case', ['formula_gap', 'parent_gap'])
def test_components_reach_original_hit_without_mutating_raw_or_whole_quality(reports, platform, case):
    report = reports[platform][case]
    _, body = raw_commit(report['events'])
    assert report['mark']['atomic_hp_settlement_version'] == body['version'] == 4
    fact = root_fact(report)
    assert fact['nominal'] == dict(method='formula_matched_return', amount=40, cancel_reason=0)
    assert fact['mitigation'] == dict(before=80, after=40)
    assert fact['shield_layers'] is None
    assert fact['terminal'] == (None if case == 'parent_gap' else dict(state='alive', finish_sequence=None))
    if platform == 'native_pc':
        assert report['replay']['late_live_reads'] == 0
        assert all(report['replay']['complete']) is (case != 'parent_gap')
        if case == 'parent_gap':
            raw_root = next(event for event in report['events'] if event['kind'] == 'damage_settlement'
                            and event['source'] == ROOT_CID)
            assert raw_root['proof']['nested_settlement_detail']['reason'] == 'missing_parent_checkpoint'
            assert raw_root['settlement_complete'] is False
    _, observer, capture, records = ordinary(report, platform)
    control, _ = raw_commit(records)
    raw = deepcopy(records)
    result = capture.sample()
    assert_root(root_lane(result))
    lane = root_lane(result)
    assert lane['observed_overkill_damage'] == (None if case == 'parent_gap' else 0)
    assert lane['overkill_matched_hits'] == (0 if case == 'parent_gap' else 1)
    assert lane['observed_skill_damage'] == 40
    assert lane['observed_skill_damage_effective'] == 30
    assert result['rows'][ROOT_CID]['damage'] == 2000
    assert result['rows'][ROOT_CID]['settled_damage']['complete'] is False
    assert records == raw and report['events'] != []
    observer.records = deepcopy(records)
    assert capture.sample() == result
    assert observer.acknowledged == report['mark']['sequence'] >= control['sequence']


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('case,hp,shield', [('partial_shield', 30, 10), ('full_shield', 0, 40),
                                        ('full_shield_cancel3', 0, 40), ('multi_shield', 10, 30)])
def test_positive_shield_incoming_proves_nominal_independent_of_final_value(reports, platform, case, hp, shield):
    report = reports[platform][case]
    fact = root_fact(report)
    assert fact['nominal'] == dict(method='shield_incoming', amount=40, cancel_reason=0)
    assert fact['mitigation'] is None
    assert [(layer['incoming'], layer['absorbed']) for layer in fact['shield_layers']] == (
        [(40, 10), (30, 20)] if case == 'multi_shield' else [(40, shield)])
    raw_root = next(event for event in report['events'] if event.get('source') == ROOT_CID
                    and event['kind'] == 'damage_settlement')
    assert raw_root['proof']['native_modifier_observation']['amount'] == 40 - shield
    _, _, capture, records = ordinary(report, platform)
    raw = deepcopy(records)
    assert_root(root_lane(capture.sample()), hp=hp, shield=shield, mitigation=False,
                complete=case.startswith('full_shield'))
    assert records == raw


@pytest.mark.parametrize('case', ['no_formula', 'bare_final', 'formula_ambiguous'])
@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_a_positive_native_return_without_independent_pair_stays_nominal_unknown(reports, platform, case):
    report = reports[platform][case]
    fact = root_fact(report)
    assert fact is None or fact['nominal'] is fact['mitigation'] is None
    _, _, capture, _ = ordinary(report, platform)
    assert_root(root_lane(capture.sample()), nominal=None, mitigation=False)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_zero_native_return_without_a_real_shield_receipt_cannot_create_zero_nominal(reports, platform):
    report = reports[platform]['zero_without_layer']
    fact = root_fact(report)
    assert fact['nominal'] is fact['mitigation'] is fact['shield_layers'] is None
    _, _, capture, _ = ordinary(report, platform)
    assert_root(root_lane(capture.sample()), hp=0, nominal=None, mitigation=False)


@pytest.mark.parametrize('case', ['cancel', 'reuse', 'source_uid', 'target_uid', 'source_cid', 'clock', 'extra_output'])
@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_legacy_cancel_and_common_identity_failure_withhold_their_own_axes(reports, platform, case):
    report = reports[platform][case]
    fact = root_fact(report)
    if case == 'extra_output':
        # These two output callbacks have identical values/identity and the
        # producer treats them as one selected output, not an ambiguity.
        assert fact['nominal'] == dict(method='formula_matched_return', amount=40, cancel_reason=0)
        assert fact['mitigation'] == dict(before=80, after=40)
        assert fact['shield_layers'] is None
        assert fact['terminal'] == dict(state='alive', finish_sequence=None)
    elif case == 'cancel':
        assert fact['nominal'] is fact['mitigation'] is fact['shield_layers'] is None
        assert fact['terminal'] == dict(state='alive', finish_sequence=None)
    else:
        assert fact is None or all(fact[field] is None for field in ('nominal', 'mitigation', 'shield_layers', 'terminal'))


@pytest.mark.parametrize('case', ['nominal_below_hp', 'nominal_below_hp_shield'])
def test_producer_discards_contradictory_nominal_without_discarding_independent_hp_or_shield(reports, case):
    report = reports['native_pc'][case]
    fact = root_fact(report)
    assert fact['nominal'] is fact['mitigation'] is None
    _, observer, capture, _ = ordinary(report, 'native_pc')
    result = capture.sample()
    assert_root(root_lane(result), hp=40 if case.endswith('shield') else 30, nominal=None,
                shield=10 if case.endswith('shield') else 0, mitigation=False)
    assert observer.acknowledged == report['mark']['sequence']


@pytest.mark.parametrize('fault', ['source_instance_uid', 'extra', 'contradictory_nominal'])
def test_corrupt_later_fact_rejects_the_batch_without_partial_application(reports, fault):
    report = deepcopy(reports['native_pc']['formula_gap'])
    fact = root_fact(report)
    if fault == 'source_instance_uid':
        fact['source_instance_uid'] += 1
    elif fault == 'extra':
        fact['derived_total_shield'] = 0
    else:
        fact['nominal']['amount'] = fact['mitigation']['after'] = 20
    _, observer, capture, records = ordinary(report, 'native_pc')
    raw = deepcopy(records)
    with pytest.raises(StreamGap, match='atomic'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == 0 and observer.ack_calls == [0]
    assert records == raw


@pytest.mark.parametrize('mode', ['all', 'local'])
@pytest.mark.parametrize('owner', [1, 3])
@pytest.mark.parametrize('case', ['formula_gap', 'own_finishes'])
def test_components_and_skill_classification_keep_the_exact_player_role_uid(reports, mode, owner, case):
    report = reports['native_pc'][case]
    records = deepcopy(report['events'])
    identity = records[0]['native_autochess_scope']
    for event in records:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [member(owner, uid=301, cid=ROOT_CID), member(3, uid=101, cid=INTERVAL_CID),
               member(3 if owner == 1 else 1, uid=999, cid=ROOT_CID)]
    native = lambda when: dict(context(when, root=identity['scope_key'], phase=identity['phase'],
                                      native_round=identity['round'], members=members), collection_mode=mode)
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=quality(report))
    result = consume(meter, 1, records, native=native(1), quality=quality(report))
    actors = {(index, row['actor_uid']): row['ledger'] for index in (1, 2, 3, 4)
              for row in player(result, index)['actor_ledgers']}
    if mode == 'all' or owner == 3:
        assert_root(actors[owner, 301], complete=case == 'own_finishes')
        assert actors[owner, 301]['observed_skill_damage'] == 40
        assert actors[owner, 301]['observed_overkill_damage'] == (10 if case == 'own_finishes' else 0)
    else:
        assert not any(ledger['known_hp_damage'] for actor, ledger in actors.items() if actor[1] == 301)
    assert all(ledger['observed_hits'] == 0 for actor, ledger in actors.items() if actor[1] == 999)
    assert consume(meter, 1, records, native=native(1), quality=quality(report)) == result


def test_a_same_target_child_finish_does_not_certify_the_parent_kill(reports):
    report = reports['native_pc']['child_finishes']
    fact = root_fact(report)
    assert fact is None or fact['terminal'] is None
    _, _, capture, _ = ordinary(report, 'native_pc')
    result = capture.sample()
    assert root_lane(result)['known_hp_damage'] == 30
    assert root_lane(result)['observed_overkill_damage'] is None
    assert result['rows'][INTERVAL_CID]['settled_damage']['known_hp_damage'] == 70


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_the_hits_own_finish_and_complete_shield_allow_positive_overkill(reports, platform):
    report = reports[platform]['own_finishes']
    fact = root_fact(report)
    assert fact['terminal']['state'] == 'finished'
    sequence = fact['terminal']['finish_sequence']
    assert report['events'][sequence - 1]['kind'] == 'enemy_finish'
    _, _, capture, _ = ordinary(report, platform)
    lane = root_lane(capture.sample())
    assert_root(lane, complete=True)
    assert lane['observed_overkill_damage'] == 10 and lane['overkill_matched_hits'] == 1


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_zero_hp_then_heal_cannot_certify_nonlethal_overkill_zero(reports, platform):
    report = reports[platform]['healing_write']
    _, body = raw_commit(report['events'])
    assert body['targets'][0]['total_hp_debit'] == body['targets'][0]['total_hp_heal'] == 100
    fact = root_fact(report)
    assert fact['nominal']['amount'] == 150 and fact['mitigation'] == dict(before=200, after=150)
    assert fact['terminal'] is None
    _, _, capture, _ = ordinary(report, platform)
    lane = root_lane(capture.sample())
    assert lane['known_hp_damage'] == 100 and lane['observed_damage'] == 150
    assert lane['observed_overkill_damage'] is None and lane['overkill_matched_hits'] == 0


@pytest.mark.parametrize('case', ['formula_gap', 'partial_shield', 'full_shield', 'full_shield_cancel3', 'multi_shield',
                                'own_finishes'])
def test_destroy_tail_ack_history_and_raw_observation_replay_preserve_each_component(reports, tmp_path, case):
    result = terminal_history_roundtrip(reports['native_pc'][case], tmp_path)
    assert_root(root_lane(result), hp=0 if case.startswith('full_shield') else 10 if case == 'multi_shield' else 30,
                shield={'partial_shield': 10, 'full_shield': 40, 'full_shield_cancel3': 40,
                        'multi_shield': 30}.get(case, 0), mitigation=case in ('formula_gap', 'own_finishes'),
                complete=case.startswith('full_shield') or case == 'own_finishes')
    if case == 'own_finishes':
        assert root_lane(result)['observed_overkill_damage'] == 10


@pytest.mark.parametrize('capability', [1, 2, 3])
def test_capabilities_one_two_three_keep_hp_and_legacy_shapes_without_component_adoption(reports, capability):
    report = deepcopy(reports['native_pc']['formula_gap'])
    _, body = raw_commit(report['events'])
    body['version'] = capability
    body.pop('components'); body.pop('component_omitted')
    if capability == 1:
        body.pop('intervals')
    elif capability == 2:
        body['intervals'] = [interval for interval in body['intervals'] if interval['version'] == 1]
    report['mark']['atomic_hp_settlement_version'] = capability
    report['batch']['atomic_hp_settlement_version'] = capability
    _, _, capture, _ = ordinary(report, 'native_pc')
    lane = root_lane(capture.sample())
    assert lane['known_hp_damage'] == 30 and lane['observed_damage'] is None
    assert lane['mitigation_matched_hits'] == 0 and lane['known_shield_damage'] == 0
    assert lane['observed_overkill_damage'] is None
    assert ('hp_evidence' in lane) is (capability == 3)
