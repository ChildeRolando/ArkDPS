"""Actual owned native controls and explicitly separate consumer wire contracts.

Old synthetic amount/order traces remain counterfactual rejection inputs.
Only the independent native schedule supplies producer-positive examples;
nested/multiple-root compatibility overlays are labelled consumer-only.
"""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess

import pytest

from atomic_hp import atomic_hp_provenance, atomic_settlement_resolutions
from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_capture import LiveEventCapture
from event_probe import MUMU_CONTRACT, NATIVE_PC_CONTRACT, event_processing_payload
from event_stream import StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from roster import CharacterEntry, RosterSnapshot
from test_event_probe_parity import BoundedObserver
from test_multiplayer_native_context import consume, context, member, player
from test_native_pc_terminal_tail import owned_battle
from test_atomic_hp_direct_interval_protocol import direct_prefix
from shield_consumer_wire_overlay import with_consumer_totals


ROOT = Path(__file__).resolve().parents[1]
ROOT_CID = 'char_4082_qiubai'
CHILD_CID = 'char_1040_blaze2'
ENVIRONMENTS = ('consumer_wire', 'owned')
NEGATIVES = ('entry_carry', 'drop_close', 'missing_tail', 'unknown_mode', 'nonresource', 'unowned_execute',
    'hotfix', 'unit_override', 'animator_override', 'lua_setter', 'zero_lua', 'ctor_reset', 'assign_reset',
    'zero_reset', 'recalc_reset', 'zero_recalc', 'copy_extra_mismatch', 'assign_copy_mismatch', 'parent_copy_mismatch',
    'negative_total', 'overflow_total', 'arg_same_float', 'unknown_action', 'source_uid', 'clock', 'scope', 'cancel',
    'ordinary_flags', 'apply_override', 'allowed_override', 'condition_override', 'action_hotfix')
POSITIVE_AMOUNTS = {
    'mixed': (40, 30, 10, 'alive', 0),
    'pure': (40, 0, 40, 'alive', 0),
    'multilayer': (100, 70, 30, 'alive', 0),
    'zero_block': (40, 40, 0, 'alive', 0),
    'zero_lethal': (40, 30, 0, 'finished', 10),
}


def quality(report):
    batch = report['batch']
    assert batch['partial_damage_version'] == 8
    assert type(batch['atomic_hp_settlement_version']) is int
    assert batch['atomic_hp_settlement_version'] in (4, 5, 6)
    fields = ('quality_contract_version', 'source_attribution_version', 'partial_damage_version',
        'enemy_damage_ready', 'enemy_damage_unknown', 'damage_unknown', 'engagement_unknown',
        'shield_unknown', 'skill_unknown', 'mitigation_ready', 'mitigation_unknown',
        'unknown_sources', 'engagement_unknown_sources', 'atomic_hp_settlement_version')
    return {key: deepcopy(batch[key]) for key in fields if key in batch}


def ordinary(report, platform='native_pc'):
    identities = {event['source']: event['source_character_uid'] for event in report['events']
                  if event['kind'] == 'damage_settlement' and event['source'] is not None}

    class Collector:
        session = 'shield-total-owned'
        frame = 0
        game_time = 0

        def read(self):
            return dict(session=self.session, native_session=self.session, state=2, frame=self.frame,
                game_time=self.game_time, battle_metadata=dict(platform=platform, source_build='synthetic-build'),
                rows=[dict(id=cid, damage=2000 if self.frame else 0, healing=0,
                    physical=0, arts=0, true=0, elemental=0) for cid in identities])

        def read_roster(self):
            return RosterSnapshot(self.frame, tuple(CharacterEntry(cid, uid, False, False, None, None, 0)
                for cid, uid in identities.items()), frozenset(identities.values()) if self.frame else frozenset(), True, 0)

    collector = Collector()
    declared = quality(report)
    observer = BoundedObserver(collector, MUMU_CONTRACT if platform == 'mumu' else NATIVE_PC_CONTRACT, declared)
    mark = observer.mark
    observer.mark = lambda: dict(mark(), partial_damage_version=8,
        atomic_hp_settlement_version=declared['atomic_hp_settlement_version'])
    capture = LiveEventCapture(collector, observer)
    capture.sample()
    records = deepcopy(report['events'])
    for event in records:
        event.pop('native_autochess_scope', None)
    collector.frame = report['mark']['frame']
    collector.game_time = report['mark']['game_time']
    observer.records = records
    observer.sequence = report['mark']['sequence']
    return observer, capture, records


def root(report):
    hit = next(event for event in report['events'] if event['kind'] == 'damage_settlement'
               and event['source'] == ROOT_CID)
    pending = hit['proof']['atomic_hp_pending']
    commit = next(event['proof']['atomic_hp_commit'] for event in report['events']
                  if event['kind'] == 'atomic_hp_commit'
                  and event['proof']['atomic_hp_commit']['root_frame_id'] == pending['root_frame_id'])
    fact = next((fact for fact in commit['components'] if fact['frame_id'] == pending['frame_id']), None)
    return hit, commit, fact


def resolve(report):
    before = deepcopy(report['events'])
    hp, decisions = atomic_settlement_resolutions(report['events'], 8,
        report['mark']['atomic_hp_settlement_version'])
    assert report['events'] == before
    hit, commit, fact = root(report)
    return hit, commit, fact, hp[hit['sequence']], decisions.get(hit['sequence'])


def history_roundtrip(report, tmp_path, *, capability=6):
    collector, runtime, observer, records, calls, closed = owned_battle(atomic_hp_version=capability)
    request = observer._pipe.request
    declared = quality(report)

    def declared_request(operation, **arguments):
        response = request(operation, **arguments)
        if operation in ('mark', 'read', 'terminal_read'):
            response.update(declared)
        return response

    observer._pipe.request = declared_request
    identities = {event['source']: event['source_character_uid'] for event in report['events']
                  if event['kind'] == 'damage_settlement' and event['source'] is not None}
    collector.advance(time=0., frame=0, damage=0.)
    collector.sample['rows'] = [dict(collector.sample['rows'][0], id=cid, name=cid) for cid in identities]
    collector.roster = replace(collector.roster,
        entries=tuple(CharacterEntry(cid, uid, False, False, None, None, 0) for cid, uid in identities.items()),
        present_unique_ids=frozenset(identities.values()), local_player_side=0)
    observations = []
    runtime.record = observations.append
    runtime.poll(collector, observer)
    collector.advance(time=1., frame=30, damage=0.)
    collector.lifecycle['state'] = 3
    assert runtime.poll(collector, observer).kind == 'terminal'
    assert runtime.sessions.capture.terminal_pending
    records.extend(deepcopy(report['events']))
    for event in records:
        event.pop('native_autochess_scope', None)
    raw = deepcopy(records)
    closed[0] = True
    collector.lifecycle['battle'] = None
    end = runtime.poll(collector, observer)
    assert end.events['drain']['events'] == raw and records == raw
    assert end.events['terminal_raw_mark']['atomic_hp_settlement_version'] == capability
    assert [call for call in calls if call[0] == 'ack'] == [('ack', len(records))]
    archive, = runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert archive['metadata']['terminal_ack_status'] == 'confirmed'
    saved = BattleRecord.from_archive(archive)
    history = BattleHistory(tmp_path)
    assert history.save(saved).written
    persisted, = BattleHistory(tmp_path).get(saved.battle_id).records
    assert persisted.statistics == saved.statistics
    replay = BattleSessions(end.feed)
    for observed in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(observed), default=sorted))))
    replayed, = replay.pop_archives()
    assert replayed['statistics'] == archive['statistics'] and replayed['event_status'] == 'finished'
    return persisted.statistics


@pytest.fixture(scope='module')
def reports():
    script = """
const {run}=require('./tests/event_probe_shield_total_order_fixture.js'),result={};
const native=require('./tests/event_probe_shield_native_chain_fixture');
const negativeModes=JSON.parse(process.argv[1]);
for(const environment of ['consumer_wire','owned']){
 const options={platform:'native_pc',owned:environment==='owned'};
 for(const mode of ['mixed','pure','multilayer','zero_block','zero_lethal','nested_fresh','nested_inherit',...negativeModes])
  result[environment+':'+mode]=run(mode,options);
 result[environment+':two_roots']=run('mixed',{...options,rootCount:2});
 result[environment+':v5']=run('mixed',{...options,newFlag:false});
}
for(const [mode,[name,options]]of Object.entries({mixed:['mixed',{}],pure:['pure',{}],
 multilayer:['mixed',{resources:[10,20]}],zero_block:['zero_resource',{}],
 zero_lethal:['zero_resource',{lethal:true}]}))result['owned:'+mode]=native.run(name,{owned:true,...options});
result.mumu=run('mixed',{platform:'mumu'});
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(['node', '-e', script, json.dumps(NEGATIVES)], cwd=ROOT, capture_output=True,
                            encoding='utf-8', check=True, timeout=90)
    reports=json.loads(result.stdout)
    for mode,amounts in POSITIVE_AMOUNTS.items():
        reports['consumer_wire:'+mode]=with_consumer_totals(reports['consumer_wire:'+mode],{ROOT_CID:amounts},
            block_counts={ROOT_CID:2 if mode=='multilayer'else 1 if mode!='zero_lethal'else 0})
    for environment in ENVIRONMENTS:
        for mode in ('nested_fresh','nested_inherit'):
            reports[environment+':'+mode]=with_consumer_totals(reports[environment+':'+mode],
                {ROOT_CID:(40,30,10,'alive',0),CHILD_CID:(8,8,0,'alive',0)},
                omit_sources=(CHILD_CID,)if mode=='nested_inherit'else())
        reports[environment+':two_roots']=with_consumer_totals(reports[environment+':two_roots'],
            {ROOT_CID:(40,30,10,'alive',0)})
    return reports


def assert_lane(lane, *, nominal, hp, shield, overkill):
    assert lane['known_hp_damage'] == hp and lane['known_shield_damage'] == shield
    assert lane['observed_hits'] == lane['nominal_hits'] == 1
    assert lane['observed_damage'] == nominal
    assert lane['observed_skill_damage'] == nominal
    assert lane['observed_skill_damage_effective'] == hp + shield
    assert lane['observed_non_skill_damage'] == lane['observed_non_skill_damage_effective'] == 0
    assert lane['observed_overkill_damage'] == overkill
    assert lane['hp_evidence']['canonical_hits'] == 1
    assert lane['hp_evidence']['canonical_hp_damage'] == hp


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('mode', POSITIVE_AMOUNTS)
def test_owned_native_or_explicit_wire_total_has_exact_bits_links_and_version(reports, environment, mode):
    report = reports[environment + ':' + mode]
    assert ('consumer_wire_overlay'in report)is(environment=='consumer_wire')
    nominal, expected_hp, shield, terminal, _ = POSITIVE_AMOUNTS[mode]
    hit, commit, fact, hp, decision = resolve(report)
    assert report['mark']['error'] is None
    assert report['mark']['atomic_hp_settlement_version'] == commit['version'] == 6
    assert hp == expected_hp
    assert fact['version'] == 3
    total = fact['shield_total']
    assert total.keys() == {'method', 'entry_bits', 'return_bits', 'amount', 'block_count', 'layer_bits'}
    assert total['method'] == 'modifier_extra_data' and total['entry_bits'] == '0'
    assert int(total['return_bits']) == round(shield * (1 << 32))
    assert total['amount'] == shield
    layers = fact['shield_layers'] or []
    assert total['layer_bits'] == [dict(layer_id=layer['layer_id'], entry_order=layer['entry_order'],
        absorbed_bits=str(round(layer['absorbed'] * (1 << 32)))) for layer in layers]
    assert sum(int(layer['absorbed_bits']) for layer in total['layer_bits']) == int(total['return_bits'])
    assert 0 <= total['block_count'] <= 8192 and total['block_count'] >= len(layers)
    assert decision.shield_total_authority == 'modifier_extra_data'
    assert decision.shield_total_known is True and decision.shield == shield
    assert decision.nominal == nominal and decision.terminal == terminal
    assert fact['source_instance_uid'] == hit['source_instance_uid']
    if environment == 'owned':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
        assert report['replay']['owned_read_failures'] == report['replay']['projection_failures'] == []
    if mode == 'zero_block':
        assert total['block_count'] == 1 and total['layer_bits'] == []


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('mode', NEGATIVES)
def test_legacy_counterfactual_faults_cannot_grant_total_from_endpoint_or_missing_layers(reports, environment, mode):
    # A broken loader/disabled flag/all-unknown producer is not a successful
    # negative: the same initialized environment must first grant the control.
    *_, control = resolve(reports[environment + ':mixed'])
    assert control.shield_total_authority == 'modifier_extra_data'
    report = reports[environment + ':' + mode]
    assert report['inputs']['fault'] == mode
    assert report['mark']['atomic_hp_settlement_version'] == 6
    facts = [fact for event in report['events'] if event['kind'] == 'atomic_hp_commit'
             for fact in event['proof']['atomic_hp_commit']['components']]
    assert all(fact.get('shield_total') is None for fact in facts)
    if report['mark'].get('error') or report['mark']['active']:
        assert mode in ('drop_close', 'clock', 'scope')
    else:
        raw = deepcopy(report['events'])
        _, decisions = atomic_settlement_resolutions(report['events'], 8, 6)
        assert all(decision.shield_total_authority is None for decision in decisions.values())
        assert report['events'] == raw
    if environment == 'owned':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    if mode == 'arg_same_float':
        assert float(int(report['roots'][0]['return_bits'])) / (1 << 32) == report['inputs']['shield']
        assert int(report['roots'][0]['return_bits']) != sum(map(int, report['roots'][0]['actual_assignment_bits']))


@pytest.mark.parametrize('mode',[mode for mode in NEGATIVES if mode not in ('source_uid','clock')])
def test_legacy_counterfactual_business_contracts_still_consume_hp_nominal_skill_and_ack(reports,mode):
    # source_uid/clock cannot construct a trustworthy roster baseline. Their
    # original denial tests remain above; this additional consumer matrix uses
    # the legacy cases that do have a valid baseline and actual input events.
    report=reports['owned:'+mode]
    observer,capture,records=ordinary(report);before=deepcopy(records)
    lane=capture.sample()['rows'][ROOT_CID]['settled_damage']
    hp=0 if mode=='scope'else 40 if mode in ('zero_lua','zero_reset','zero_recalc')else 30
    nominal=None if mode in ('scope','cancel')else 30 if mode in ('drop_close','unknown_mode','nonresource')else 10000000 if mode=='arg_same_float'else 40
    assert lane['known_hp_damage']==hp
    assert lane['observed_damage']==lane['observed_skill_damage']==nominal
    assert observer.acknowledged==report['mark']['sequence']and records==before
    _,_,fact,_,decision=resolve(report)
    assert fact is None or 'shield_total'not in fact
    assert decision is None or decision.shield_total_authority is None


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('mode', ['nested_fresh', 'nested_inherit'])
def test_consumer_wire_parent_and_child_never_merge_or_authorize_inherited_shield(reports, environment, mode):
    report = reports[environment + ':' + mode]
    assert report['consumer_wire_overlay']['domain']=='consumer_contract_only_not_native_authority'
    raw = deepcopy(report['events'])
    hp, decisions = atomic_settlement_resolutions(report['events'], 8, 6)
    hits = {event['source']: event for event in report['events'] if event['kind'] == 'damage_settlement'}
    parent, child = hits[ROOT_CID], hits[CHILD_CID]
    assert hp[parent['sequence']] == 30 and hp[child['sequence']] == 8
    assert parent['source_instance_uid'] == 10 and child['source_instance_uid'] == 11
    assert parent['source_character_uid'] == 301 and child['source_character_uid'] == 101
    assert parent['proof']['atomic_hp_pending']['root_frame_id'] == child['proof']['atomic_hp_pending']['root_frame_id']
    assert decisions[parent['sequence']].shield == 10
    assert decisions[parent['sequence']].shield_total_authority == 'modifier_extra_data'
    child_decision = decisions.get(child['sequence'])
    if mode == 'nested_fresh':
        assert child_decision.shield == 0 and child_decision.shield_total_authority == 'modifier_extra_data'
    else:
        assert child_decision is None or child_decision.shield_total_authority is None
        child_input,=[row for row in report['roots']if row.get('child')]
        assert child_input['entry_bits']==child_input['return_bits']==str(10*(1<<32))
        assert child_input['actual_assignment_bits']==[]
        # Original strict-capture diagnostics are retained by the explicit
        # wire overlay. They may reject before reading this inherited counter;
        # consumer refusal cannot borrow their old first-failure string.
    observer, capture, records = ordinary(report)
    result = capture.sample()
    parent_lane, child_lane = (result['rows'][cid]['settled_damage'] for cid in (ROOT_CID, CHILD_CID))
    assert parent_lane['known_hp_damage'] == 30 and parent_lane['known_shield_damage'] == 10
    assert child_lane['known_hp_damage'] == 8 and child_lane['known_shield_damage'] == 0
    assert observer.acknowledged == report['mark']['sequence'] and report['events'] == raw
    assert records == [{key: value for key, value in event.items() if key != 'native_autochess_scope'} for event in raw]
    if environment == 'owned':
        assert all(report['replay']['complete']) and report['replay']['late_live_reads'] == 0
        # This nested report is explicitly a consumer-wire overlay over the
        # legacy capture, whose strict current native fields can be unavailable.
        # Preserve that failure evidence; native controls above must still have
        # zero owned/projection failures and are tested separately.
        assert report['replay']['projection_failures']==[]
        assert report['replay']['owned_read_failures']==report['consumer_wire_overlay']['original_owned_read_failures']


@pytest.mark.parametrize('environment', ENVIRONMENTS)
@pytest.mark.parametrize('mode', POSITIVE_AMOUNTS)
def test_native_total_reaches_original_skill_hit_once_and_preserves_whole_unknown(reports, environment, mode):
    report = reports[environment + ':' + mode]
    nominal, hp, shield, _, overkill = POSITIVE_AMOUNTS[mode]
    observer, capture, records = ordinary(report)
    raw = deepcopy(records)
    result = capture.sample()
    assert_lane(result['rows'][ROOT_CID]['settled_damage'], nominal=nominal, hp=hp,
                shield=shield, overkill=overkill)
    hit, _, _ = root(report)
    if hit['settlement_complete'] is False:
        assert result['rows'][ROOT_CID]['settled_damage']['complete'] is False
    assert observer.acknowledged == report['mark']['sequence']
    assert capture.sample() == result and records == raw


@pytest.mark.parametrize('mode', POSITIVE_AMOUNTS)
def test_total_and_lethal_excess_survive_final_ack_history_and_raw_replay(reports, tmp_path, mode):
    nominal, hp, shield, _, overkill = POSITIVE_AMOUNTS[mode]
    result = history_roundtrip(reports['owned:' + mode], tmp_path)
    assert result['atomic_hp_settlement_version'] == 6
    assert_lane(result['rows'][ROOT_CID]['settled_damage'], nominal=nominal, hp=hp,
                shield=shield, overkill=overkill)


@pytest.mark.parametrize('old_shield', [None, 0, 5, 50])
def test_real_new_authority_overrides_a_synthetic_legacy_wire_amount_without_double_count(reports, old_shield):
    # Only the legacy event fields are overlaid. Capability, native-generated
    # commit, total bits and positive layer receipts stay byte-for-byte intact.
    report = deepcopy(reports['owned:mixed'])
    hit, commit, _ = root(report)
    native_commit = deepcopy(commit)
    hit['shield_absorbed'] = old_shield
    hit['settlement_complete'] = old_shield is not None
    hit['nominal_amount'] = 80
    hit['mitigation_before'] = 100
    hit['mitigation_after'] = 80
    raw = deepcopy(report['events'])
    _, _, _, hp, decision = resolve(report)
    assert hp == 30 and decision.shield == 10 and decision.shield_total_known
    assert decision.shield_total_authority == 'modifier_extra_data'
    observer, capture, records = ordinary(report)
    raw_records = deepcopy(records)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert_lane(lane, nominal=40, hp=30, shield=10, overkill=0)
    assert lane['complete'] is False and lane['unverified_hits'] == 1
    assert report['events'] == raw and records == raw_records
    assert commit == native_commit
    assert observer.acknowledged == report['mark']['sequence']


@pytest.mark.parametrize('old_shield', [0, 5, 50])
def test_changed_total_discards_old_nominal_and_pair_when_no_independent_replacement_exists(reports, old_shield):
    report = deepcopy(reports['owned:mixed'])
    hit, _, fact = root(report)
    # A valid component can lack the two independent optional axes. Withhold
    # them explicitly instead of forging a new authority or changing raw bits.
    fact['nominal'] = fact['mitigation'] = None
    hit.update(shield_absorbed=old_shield, settlement_complete=True, nominal_amount=80,
               mitigation_before=100, mitigation_after=80)
    _, capture, records = ordinary(report)
    raw = deepcopy(records)
    lane = capture.sample()['rows'][ROOT_CID]['settled_damage']
    assert lane['known_hp_damage'] == 30 and lane['known_shield_damage'] == 10
    assert lane['observed_damage'] is None and lane['nominal_hits'] == 0
    assert lane['observed_mitigation_before'] is lane['observed_mitigation_after'] is None
    assert lane['mitigation_matched_hits'] == 0
    assert lane['complete'] is False and lane['unverified_hits'] == 1
    assert records == raw


@pytest.mark.parametrize('capability', [4, 5])
def test_a_new_total_receipt_cannot_be_adopted_by_relabelling_an_older_capability(reports, capability):
    report = deepcopy(reports['owned:mixed'])
    _, commit, _ = root(report)
    commit['version'] = report['batch']['atomic_hp_settlement_version'] = capability
    report['mark']['atomic_hp_settlement_version'] = capability
    observer, capture, records = ordinary(report)
    raw = deepcopy(records)
    with pytest.raises(StreamGap, match='atomic'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == 0 and observer.ack_calls == [0]
    assert records == raw


@pytest.mark.parametrize('fault', ['low_bit', 'layer_id', 'order', 'negative', 'entry_carry', 'sum'])
def test_corrupt_new_total_rejects_the_entire_batch_before_money_or_ack(reports, fault):
    report = deepcopy(reports['owned:mixed'])
    _, _, fact = root(report)
    total = fact['shield_total']
    if fault == 'low_bit':
        total['layer_bits'][0]['absorbed_bits'] = str(int(total['layer_bits'][0]['absorbed_bits']) + 1)
    elif fault == 'layer_id':
        total['layer_bits'][0]['layer_id'] = '0xdead'
    elif fault == 'order':
        total['layer_bits'][0]['entry_order'] += 1
    elif fault == 'negative':
        total['return_bits'] = '-1'
    elif fault == 'entry_carry':
        total['entry_bits'] = '1'
    else:
        total['return_bits'] = str(int(total['return_bits']) + 1)
    observer, capture, records = ordinary(report)
    raw = deepcopy(records)
    with pytest.raises(StreamGap, match='atomic'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == 0 and observer.ack_calls == [0]
    assert records == raw


@pytest.mark.parametrize('fault', ['bits', 'reference', 'budget', 'duplicate'])
def test_last_bad_root_cannot_partially_apply_a_valid_earlier_root_or_skill_event(reports, fault):
    report = deepcopy(reports['owned:two_roots'])
    hp, decisions = atomic_settlement_resolutions(report['events'], 8, 6)
    assert list(hp.values()) == [30, 30]
    assert len(decisions) == 2
    assert all(decision.shield_total_authority == 'modifier_extra_data' for decision in decisions.values())
    commits = [event['proof']['atomic_hp_commit'] for event in report['events'] if event['kind'] == 'atomic_hp_commit']
    assert len(commits) == 2 and commits[0]['root_frame_id'] != commits[1]['root_frame_id']
    last = commits[-1]
    fact = next(fact for fact in last['components'] if fact['frame_id'] == last['root_frame_id'])
    if fault == 'bits':
        fact['shield_total']['return_bits'] = str(int(fact['shield_total']['return_bits']) + 1)
    elif fault == 'reference':
        fact['shield_total']['layer_bits'][0]['layer_id'] = '0xdead'
    elif fault == 'budget':
        fact['nominal'] = dict(method='formula_matched_return', amount=20, cancel_reason=0)
        fact['mitigation'] = dict(before=80, after=20)
    else:
        last['components'].append(deepcopy(fact))
    observer, capture, records = ordinary(report)
    stats = capture.adapter.statistics
    skill_fields = ('skill_windows', 'skill_seen', 'settlement_skill_active', 'completed_skill_cast_invocations')
    skill_before = {name: deepcopy(getattr(stats, name)) for name in skill_fields}
    raw = deepcopy(records)
    with pytest.raises(StreamGap, match='atomic'):
        capture.sample()
    assert not stats.settled and not stats.settled_boss
    assert all(getattr(stats, name) == value for name, value in skill_before.items())
    assert capture.adapter.event_stream.sequence == 0 and observer.ack_calls == [0]
    assert records == raw


def test_old_capability_three_hp_window_does_not_acquire_any_new_component():
    events, _, interval = direct_prefix(terminal=True)
    raw = deepcopy(events)
    hp, decisions = atomic_settlement_resolutions(events, 8, 3)
    assert hp[events[-3]['sequence']] == interval['hp_debit']
    assert not decisions and events == raw


def test_frozen_capability_four_shields_keep_their_old_authority_and_unknowns():
    path = ROOT / 'tests/fixtures/atomic/dev25-tw8-components.json'
    cases = json.loads(path.read_text(encoding='utf-8'))['cases']
    for case in cases:
        raw = deepcopy(case['events'])
        _, decisions = atomic_settlement_resolutions(case['events'], 8, 4,
            baseline_sequence=case['baseline_sequence'])
        assert all(decision.shield_total_authority is None for decision in decisions.values())
        assert case['events'] == raw


@pytest.mark.parametrize('environment', ENVIRONMENTS)
def test_feature_off_retains_capability_five_without_a_total_field(reports, environment):
    report = reports[environment + ':v5']
    _, commit, _, _, decision = resolve(report)
    assert report['mark']['atomic_hp_settlement_version'] == commit['version'] == 5
    assert all(fact['version'] in (1, 2) and 'shield_total' not in fact for fact in commit['components'])
    assert decision is None or decision.shield_total_authority is None


def test_mumu_preserves_its_existing_numeric_layers_without_claiming_pc_stock_authority(reports):
    report = reports['mumu']
    hit, commit, fact, hp, decision = resolve(report)
    assert report['mark']['error'] is None and commit['version'] == 6
    assert fact['version'] in (1, 2) and 'shield_total' not in fact
    assert hp == 30 and decision.nominal == 40 and decision.shield == 10
    assert decision.shield_total_authority is None and decision.shield_total_known is False
    assert all(row['shield_total_capture']['reason'] == 'platform_unverified' for row in report['batch']['hp_context'])


@pytest.mark.parametrize('collection_mode', ['all', 'local'])
@pytest.mark.parametrize('owner', [1, 3])
@pytest.mark.parametrize('mode', POSITIVE_AMOUNTS)
def test_total_preserves_exact_player_role_uid_and_skill_classification(reports, collection_mode, owner, mode):
    report = reports['owned:' + mode]
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    for event in events:
        event['native_autochess_scope']['collection_mode'] = collection_mode
    members = [member(owner, uid=301, cid=ROOT_CID),
               member(3 if owner == 1 else 1, uid=999, cid=ROOT_CID)]
    native = lambda when: dict(context(when, root=identity['scope_key'], phase=identity['phase'],
        native_round=identity['round'], members=members), collection_mode=collection_mode)
    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=quality(report))
    result = consume(meter, 1, events, native=native(1), quality=quality(report))
    actors = {(index, row['actor_uid']): row['ledger'] for index in (1, 2, 3, 4)
              for row in player(result, index)['actor_ledgers']}
    if collection_mode == 'all' or owner == 3:
        nominal, hp, shield, _, overkill = POSITIVE_AMOUNTS[mode]
        assert_lane(actors[owner, 301], nominal=nominal, hp=hp, shield=shield, overkill=overkill)
    else:
        assert all(lane['observed_hits'] == 0 for actor, lane in actors.items() if actor[1] == 301)
    assert all(lane['observed_hits'] == 0 for actor, lane in actors.items() if actor[1] == 999)
    assert consume(meter, 1, events, native=native(1), quality=quality(report)) == result


@pytest.mark.parametrize('mode', POSITIVE_AMOUNTS)
def test_total_keeps_native_world_hp_separate_from_player_shield_amounts(reports, monkeypatch, mode):
    report = reports['owned:' + mode]
    _, capture, _ = ordinary(report)
    adapter, stats = capture.adapter, capture.adapter.statistics
    stats.advance(1)
    identity = report['events'][0]['native_autochess_scope']
    adapter._events_only = True
    adapter._world_context = context(1, root=identity['scope_key'], phase=identity['phase'],
        native_round=identity['round'], members=[member(3, uid=301, cid=ROOT_CID)])
    adapter._world_previous_context = None
    adapter._world_actor_lookup = adapter._world_previous_actor_lookup = None
    adapter._world_identity = (identity['scope_key'], identity['phase'], identity['round'])
    seen, original = [], stats.record_damage_settlement

    def receive(*args, **kwargs):
        decision = kwargs['damage_components']
        seen.append((kwargs['world_only'], args[4], decision.shield_total_authority if decision else None))
        return original(*args, **kwargs)

    monkeypatch.setattr(stats, 'record_damage_settlement', receive)
    hp, decisions = atomic_settlement_resolutions(report['events'], 8, 6)
    raw = deepcopy(report['events'])
    for event in report['events']:
        adapter.accept_event(atomic_hp_provenance(event, hp), decisions.get(event['sequence']), session=stats.session,
            replay_record=event, **event_processing_payload(event, atomic_hp=hp))
    assert seen == [(True, ROOT_CID, 'modifier_extra_data')]
    assert not stats.settled and not stats.settled_boss
    assert sum(item['amount'] for item in stats.result()['enemy_damage']['by_uid'].values()) == POSITIVE_AMOUNTS[mode][1]
    assert adapter.event_stream.sequence == report['mark']['sequence'] and report['events'] == raw
