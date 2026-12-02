"""Direct child HP intervals through real callbacks and product consumers."""
from copy import deepcopy
import json
import subprocess

import pytest

from atomic_hp import atomic_hp_resolutions
from multiplayer_battle import MultiplayerBattleStatistics
from native_pc.pc_runtime_layout import PC_2801_LAYOUT
from test_atomic_hp_interval_integration import (
    ROOT, ROOT_CID, INTERVAL_CID, raw_commit, terminal_history_roundtrip,
)
from test_atomic_hp_main_integration import ordinary, quality
from test_multiplayer_native_context import consume, context, member, player


FAULTS = ('leave_uid', 'leave_class', 'leave_cid', 'leave_clock', 'leave_hp',
          'same_target_child', 'extra_writer', 'heal', 'foreign_writer',
          'rebase', 'recycle', 'reborn', 'fake_death', 'entry')


@pytest.fixture(scope='module')
def direct_reports():
    script = """
    const {crossTargetFinish,crossTargetDirect} = require('./tests/event_probe_atomic_finish_fixture.js');
    const layout = JSON.parse(process.argv[1]), cases = JSON.parse(process.argv[2]);
    const result = Object.fromEntries(['valid','after_child',...cases].map(
        name => [name,crossTargetDirect(layout,name)]));
    result.legacy = crossTargetDirect(layout,'valid',{legacy:true});
    result.mumu = crossTargetDirect(null,'valid',{platform:'mumu'});
    result.death = crossTargetFinish(layout,'valid',{legacySibling:true,skill:true,zeroChild:false});
    console.log(JSON.stringify(result));
    """
    result = subprocess.run(
        ['node', '-e', script, json.dumps(PC_2801_LAYOUT.event_layout()), json.dumps(FAULTS)],
        cwd=ROOT, encoding='utf-8', capture_output=True, timeout=30, check=True,
    )
    return json.loads(result.stdout)


def assert_direct_damage(result, case):
    root = result['rows'][ROOT_CID]['settled_damage']
    child = result['rows'][INTERVAL_CID]['settled_damage']
    assert (root['known_hp_damage'], root['observed_hits']) == (30, 1)
    assert (child['known_hp_damage'], child['observed_hits']) == ((120, 2) if case == 'death' else (40, 1))
    assert child['observed_skill_damage_effective'] == (80 if case == 'death' else 40)
    assert child['observed_non_skill_damage_effective'] == (40 if case == 'death' else 0)


@pytest.mark.parametrize('case', ['valid', 'after_child', 'legacy', 'mumu', 'death'])
def test_direct_interval_adopts_at_the_original_hit_without_shadow_or_raw_mutation(direct_reports, case):
    report = direct_reports[case]
    _, observer, capture, records = ordinary(report, 'mumu' if case == 'mumu' else 'native_pc')
    control, body = raw_commit(records)
    assert body['version'] == report['mark']['atomic_hp_settlement_version'] == 3
    assert len(body['intervals']) == (2 if case == 'death' else 1)
    assert all(interval['version'] == 2 and interval['zero_child_frame_ids'] == []
               for interval in body['intervals'])
    if case != 'mumu':
        assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    if case != 'death':
        interval, = body['intervals']
        assert (interval['hp_before'], interval['hp_after'], interval['hp_debit']) == (120, 80, 40)
        assert interval['finish_sequence'] is None
    else:
        terminal, = (interval for interval in body['intervals'] if interval['hp_after'] == 0)
        assert terminal['hp_before'] == terminal['hp_debit'] == 80
        assert records[terminal['finish_sequence'] - 1]['kind'] == 'enemy_finish'
    assert 'hp_context' not in observer.read_through(observer.sequence)
    raw = deepcopy(records)
    first = capture.sample()
    assert_direct_damage(first, case)
    assert first['hp_settlement_basis'] == 'atomic_hp_v3_or_legacy_fallback'
    observer.records = deepcopy(records)
    assert capture.sample() == first
    assert records == raw and observer.acknowledged == control['sequence']


@pytest.mark.parametrize('case', FAULTS)
def test_direct_owned_interval_rejects_identity_and_in_scope_changes(direct_reports, case):
    report = direct_reports[case]
    assert report['replay']['late_live_reads'] == 0 and all(report['replay']['complete'])
    commits = [event['proof']['atomic_hp_commit'] for event in report['events']
               if event['kind'] == 'atomic_hp_commit']
    assert not any(body['intervals'] for body in commits)
    if report['mark'].get('error'):
        assert not commits
    else:
        resolved = atomic_hp_resolutions(report['events'], 8, 3)
        child_hits = [event['sequence'] for event in report['events']
                      if event['kind'] == 'damage_settlement' and event.get('source') == INTERVAL_CID]
        assert all(resolved[number] is None for number in child_hits)


@pytest.mark.parametrize('case', ['valid', 'death'])
@pytest.mark.parametrize('mode', ['all', 'local'])
@pytest.mark.parametrize('owner', [1, 3])
def test_direct_interval_player_skill_and_same_cid_role_projection(direct_reports, case, mode, owner):
    report = direct_reports[case]
    events = deepcopy(report['events'])
    identity = events[0]['native_autochess_scope']
    for event in events:
        event['native_autochess_scope']['collection_mode'] = mode
    members = [member(3, uid=301, cid=ROOT_CID), member(owner, uid=101, cid=INTERVAL_CID),
               member(1 if owner == 3 else 3, uid=999, cid=INTERVAL_CID)]

    def native(when):
        return dict(context(when, root=identity['scope_key'], phase=identity['phase'],
                            native_round=identity['round'], members=members), collection_mode=mode)

    meter = MultiplayerBattleStatistics()
    consume(meter, 0, native=native(0), quality=quality(report))
    result = consume(meter, 1, events, native=native(1), quality=quality(report))
    actors = {(index, row['actor_uid']): row['ledger'] for index in (1, 2, 3, 4)
              for row in player(result, index)['actor_ledgers']}
    assert (actors[3, 301]['known_hp_damage'], actors[3, 301]['observed_hits']) == (30, 1)
    expected = {(3, 301): 30}
    if mode == 'all' or owner == 3:
        hp, hits = (120, 2) if case == 'death' else (40, 1)
        actual = actors[owner, 101]
        assert (actual['known_hp_damage'], actual['observed_hits']) == (hp, hits)
        assert actual['observed_skill_damage_effective'] == (80 if case == 'death' else 40)
        assert actual['observed_non_skill_damage_effective'] == (40 if case == 'death' else 0)
        expected[owner, 101] = hp
    assert {actor: ledger['known_hp_damage'] for actor, ledger in actors.items()
            if ledger['known_hp_damage']} == expected
    assert all(ledger['observed_hits'] == 0 for actor, ledger in actors.items() if actor[1] == 999)
    assert consume(meter, 1, events, native=native(1), quality=quality(report)) == result


@pytest.mark.parametrize('case', ['valid', 'death'])
def test_direct_interval_destroy_tail_history_and_observation_replay(direct_reports, tmp_path, case):
    assert_direct_damage(terminal_history_roundtrip(direct_reports[case], tmp_path), case)
