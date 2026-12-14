"""Real modifier/HP callbacks, synthetic host envelopes, production consumers."""

from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess

import pytest

from battle_history import BattleHistory, BattleRecord
from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_stream import StreamGap
from multiplayer_battle import MultiplayerBattleStatistics
from native_pc.pc_runtime_layout import PC_2801_LAYOUT
from roster import CharacterEntry
from test_atomic_hp_interval_protocol import _prefix
from test_atomic_hp_main_integration import ordinary, quality
from test_multiplayer_native_context import consume, context, member, player
from test_native_pc_terminal_tail import owned_battle


ROOT = Path(__file__).resolve().parents[1]
ROOT_CID = 'char_4082_qiubai'
INTERVAL_CID = 'char_1040_blaze2'


@pytest.fixture(scope='module')
def interval_reports():
    script = """
    const {crossTargetFinish} = require('./tests/event_probe_atomic_finish_fixture.js');
    const layout = JSON.parse(process.argv[1]);
    const options = {legacySibling: true, skill: true};
    const cases = ['valid', 'after_child', 'leave_nonzero', 'inside_setter',
        'recycle_before_finish', 'untracked_foreign_overlap', 'untracked_same_target_parent'];
    const result = Object.fromEntries(cases.map(
        name => [name, crossTargetFinish(layout, name, options)]));
    result.mumu = crossTargetFinish(null, 'valid', {...options, platform: 'mumu'});
    console.log(JSON.stringify(result));
    """
    output = subprocess.run(
        ['node', '-e', script, json.dumps(PC_2801_LAYOUT.event_layout())],
        cwd=ROOT, encoding='utf-8', capture_output=True, timeout=30, check=True,
    )
    return json.loads(output.stdout)


def raw_commit(records):
    control, = (event for event in records if event['kind'] == 'atomic_hp_commit')
    return control, control['proof']['atomic_hp_commit']


def assert_damage(result, interval_hp):
    outer = result['rows'][ROOT_CID]['settled_damage']
    inner = result['rows'][INTERVAL_CID]['settled_damage']
    assert outer['known_hp_damage'] == 30 and outer['observed_hits'] == 1
    assert inner['known_hp_damage'] == 40 + interval_hp and inner['observed_hits'] == 2
    assert inner['observed_skill_damage_effective'] == interval_hp
    assert inner['observed_non_skill_damage_effective'] == 40
    assert {uid: row['amount'] for uid, row in result['enemy_damage']['by_uid'].items()} == {
        '501': 30, '502': 40 + interval_hp,
    }


@pytest.mark.parametrize('case', ['valid', 'after_child', 'mumu'])
def test_interval_receipt_adopts_through_ordinary_capture_without_shadow_notes(interval_reports, case):
    report = interval_reports[case]
    if case != 'mumu':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    _, observer, capture, records = ordinary(report, 'mumu' if case == 'mumu' else 'native_pc')
    control, body = raw_commit(records)
    assert report['mark']['atomic_hp_settlement_version'] == body['version'] == 4
    interval, = (item for item in body['intervals'] if item['version'] == 1)
    direct, = (item for item in body['intervals'] if item['version'] == 2)
    assert direct['hp_before'] == 120 and direct['hp_after'] == 80 and direct['hp_debit'] == 40
    assert direct['finish_sequence'] is None and direct['zero_child_frame_ids'] == []
    assert interval['hp_before'] == interval['hp_debit'] == 80 and interval['hp_after'] == 0
    frames = {frame['frame_id']: frame for frame in body['frames']}
    frame = frames[interval['frame_id']]
    assert body['targets'][frame['target_index']]['verified'] is False
    lethal = records[frame['event_sequence'] - 1]
    finish = records[interval['finish_sequence'] - 1]
    assert finish['kind'] == 'enemy_finish' and lethal['amount'] == 0
    assert interval['entry_sequence'] < finish['sequence'] < lethal['sequence']
    assert lethal['sequence'] <= interval['exit_sequence'] < control['sequence']
    assert records[0]['amount'] == 40
    assert 'hp_context' not in observer.read_through(observer.sequence)
    raw = deepcopy(records)
    first = capture.sample()
    assert_damage(first, 80)
    observer.records = deepcopy(records)
    second = capture.sample()
    assert second == first and records == raw
    assert observer.acknowledged == control['sequence']


@pytest.mark.parametrize('case', [
    'leave_nonzero', 'inside_setter', 'recycle_before_finish',
    'untracked_foreign_overlap', 'untracked_same_target_parent',
])
def test_interval_rejection_leaves_legacy_sibling_and_root_hp(interval_reports, case):
    report = interval_reports[case]
    _, observer, capture, records = ordinary(report, 'native_pc')
    control, body = raw_commit(records)
    assert all(item['version'] == 2 and item['hp_debit'] == 40 for item in body['intervals'])
    assert_damage(capture.sample(), 0)
    assert observer.acknowledged == control['sequence']


def test_invalid_canonical_interval_cannot_adopt_a_valid_shadow_or_advance_ack(interval_reports):
    report = interval_reports['valid']
    _, observer, capture, records = ordinary(report, 'native_pc')
    control, body = raw_commit(records)
    interval, = (item for item in body['intervals'] if item['version'] == 1)
    interval['hp_after'] = 1
    assert any(note.get('target_hp_interval', {}).get('hp_debit') == 80 and
               note['target_hp_interval']['issue'] is None for note in report['notes'])
    bounded_read = observer.read_through
    observer.read_through = lambda sequence: dict(
        bounded_read(sequence), hp_context=deepcopy(report['notes']),
    )
    with pytest.raises(StreamGap, match='atomic HP'):
        capture.sample()
    assert not capture.adapter.statistics.settled
    assert capture.adapter.event_stream.sequence == 0
    assert observer.ack_calls == [0]
    assert observer.acknowledged < control['sequence']


@pytest.mark.parametrize('entry_sequence', [0, 1], ids=['before-accepted', 'at-accepted'])
def test_ordinary_interval_entry_is_bounded_by_the_previously_acknowledged_prefix(entry_sequence):
    events, body, interval = _prefix()
    interval['entry_sequence'] = entry_sequence
    # Leave a genuine target observation in the earlier acknowledged batch,
    # without a pending hit to carry over from that batch.
    body['frames'].pop(1)
    target = body['targets'][1]
    target.update(hp_before=8, total_hp_debit=8, attributed_hp_debit=8, event_bound_hp_debit=8)
    events[0] = dict(sequence=1, frame=30, game_time=1, source=None, kind='enemy_enter', amount=0,
                     target=interval['target_cid'], target_instance=target['target_uid'], hp_after=8,
                     proof={'method': 'Born'})
    report = dict(events=events, mark=dict(frame=30, game_time=1, sequence=5),
                  batch=dict(partial_damage_version=8, atomic_hp_settlement_version=2,
                             quality_contract_version=1, source_attribution_version=1))
    _, observer, capture, records = ordinary(report, 'native_pc')
    observer.records = records[:1]
    observer.sequence = 1
    capture.sample()
    assert observer.ack_calls == [0, 1]
    assert capture.adapter.event_stream.sequence == 1
    assert not capture.adapter.statistics.settled

    observer.records = records[1:]
    observer.sequence = 5
    if entry_sequence == 0:
        with pytest.raises(StreamGap, match='interval entry precedes the fresh prefix'):
            capture.sample()
        assert not capture.adapter.statistics.settled
        assert capture.adapter.event_stream.sequence == observer.acknowledged == 1
        assert observer.ack_calls == [0, 1]
    else:
        result = capture.sample()
        settled = result['rows']['char_test']['settled_damage']
        assert settled['known_hp_damage'] == 13 and settled['observed_hits'] == 2
        assert capture.adapter.event_stream.sequence == observer.acknowledged == 5
        assert observer.ack_calls == [0, 1, 5]


@pytest.mark.parametrize('mode', ['all', 'local'])
@pytest.mark.parametrize('interval_owner', [3, 1])
def test_interval_adoption_stays_with_exact_player_and_role_uid(interval_reports, mode, interval_owner):
    report = interval_reports['valid']
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    # Model each host's already-certified mode without regenerating any HP
    # evidence or sequence in the real producer records.
    for event in events:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [
        member(3, uid=301, cid=ROOT_CID),
        member(interval_owner, uid=101, cid=INTERVAL_CID),
        member(1 if interval_owner == 3 else 3, uid=999, cid=INTERVAL_CID),
    ]

    def native(when):
        return dict(context(when, root=identity['scope_key'], phase=identity['phase'],
                            native_round=identity['round'], members=members),
                    collection_mode=mode)

    meter = MultiplayerBattleStatistics()
    declared = quality(report)
    consume(meter, 0, native=native(0), quality=declared)
    result = consume(meter, 1, events, native=native(1), quality=declared)
    actors = {(index, row['actor_uid']): row['ledger']
              for index in (1, 2, 3, 4) for row in player(result, index)['actor_ledgers']}
    root = actors[3, 301]
    assert root['known_hp_damage'] == 30 and root['observed_hits'] == 1
    expected_damage = {(3, 301): 30}
    if interval_owner == 3 or mode == 'all':
        owner = (interval_owner, 101)
        interval = actors[owner]
        assert interval['known_hp_damage'] == 120 and interval['observed_hits'] == 2
        assert interval['observed_skill_damage_effective'] == 80
        assert interval['observed_non_skill_damage_effective'] == 40
        expected_damage[owner] = 120
    assert {actor: row['known_hp_damage'] for actor, row in actors.items()
            if row['known_hp_damage']} == expected_damage
    assert all(row['observed_hits'] == 0 for actor, row in actors.items() if actor[1] == 999)
    assert consume(meter, 1, events, native=native(1), quality=declared) == result


def check_hit_journal(observations, directory, expected):
    from capture_cli import json_value
    from desktop_audit import DesktopAuditReader, DesktopCaptureJournal

    warnings = []
    with DesktopCaptureJournal(directory, encoder=json_value, warn=warnings.append,
                               debug_mode=True, segment_bytes=1) as journal:
        for record in observations:
            journal.write('lifecycle_observation', record)
    assert warnings == []
    reader = DesktopAuditReader()
    recovered = []
    parts = sorted(directory.glob('*.jsonl'))
    assert len(parts) == len(observations) > 1
    for part in parts:
        for line in part.read_bytes().splitlines():
            row = reader.restore(json.loads(line))
            if row['kind'] == 'lifecycle_observation':
                recovered.append(observation_from_json(row['data']))
    assert len(recovered) == len(observations)
    assert recovered[-1].events['drain']['events'] == observations[-1].events['drain']['events']
    assert [point for record in recovered
            for point in ((record.events or {}).get('drain') or {}).get('hp_context', [])] == expected


def terminal_history_roundtrip(report, tmp_path, *, capability=None):
    collector, runtime, observer, records, calls, closed = owned_battle(
        atomic_hp_version=report['mark']['atomic_hp_settlement_version'])
    producer_quality = quality(report, capability=capability)
    request = observer._pipe.request

    def declared_request(operation, **arguments):
        response = request(operation, **arguments)
        if operation in ('mark', 'read', 'terminal_read'):
            response.update(producer_quality)
        if capability in (7, 8) and operation in ('read', 'terminal_read'):
            response['hp_context'] = [deepcopy(point) for point in report['batch']['hp_context']
                                      if arguments['after'] < point['commit_sequence'] <= arguments['through']]
        return response

    observer._pipe.request = declared_request
    collector.advance(time=0., frame=0, damage=0.)
    collector.sample['rows'] = [
        dict(collector.sample['rows'][0], id=cid, name=cid)
        for cid in (ROOT_CID, INTERVAL_CID)
    ]
    collector.roster = replace(
        collector.roster,
        entries=tuple(CharacterEntry(cid, uid, False, False, None, None, 0)
                      for cid, uid in ((ROOT_CID, 301), (INTERVAL_CID, 101))),
        present_unique_ids=frozenset({301, 101}),
        local_player_side=0,
    )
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
    if capability in (7, 8):
        assert end.events['drain']['hp_context'] == report['batch']['hp_context']
        check_hit_journal(observations, tmp_path / 'captures', report['batch']['hp_context'])
    assert end.events['terminal_raw_mark']['atomic_hp_settlement_version'] == report['mark']['atomic_hp_settlement_version']
    assert [call for call in calls if call[0] == 'ack'] == [('ack', len(records))]
    archive, = runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert archive['metadata']['terminal_ack_status'] == 'confirmed'

    history = BattleHistory(tmp_path)
    saved = BattleRecord.from_archive(archive)
    assert history.save(saved).written
    persisted, = BattleHistory(tmp_path).get(saved.battle_id).records
    assert persisted.statistics == saved.statistics

    replay = BattleSessions(end.feed)
    for sealed in observations:
        replay.consume(observation_from_json(json.loads(json.dumps(asdict(sealed), default=sorted))))
    replayed, = replay.pop_archives()
    assert replayed['event_status'] == 'finished'
    assert replayed['statistics'] == archive['statistics']
    return persisted.statistics


def test_arkpie_destroy_tail_adopts_interval_and_roundtrips_history_and_replay(interval_reports, tmp_path):
    assert_damage(terminal_history_roundtrip(interval_reports['valid'], tmp_path), 80)
