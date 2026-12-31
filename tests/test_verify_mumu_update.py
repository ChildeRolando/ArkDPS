import json
from pathlib import Path

import pytest

from acceptance.verify_mumu_update import verify
from battle_history import BattleHistory
from test_battle_history import record


HEAD = '7' * 40
VERSION = '2.8.01'
STAGE = 'Obt/Weekly/level_weekly_killcost_5'


def test_ark49_static_evidence_does_not_credit_pc_or_historical_runs():
    from acceptance import prepare_ark41
    from acceptance.local_runtime import ark41_offline, serve

    path = Path(__file__).resolve().parents[1] / 'acceptance/local_runtime/evidence/ark49-android-maa-20261215.json'
    report = json.loads(path.read_bytes())
    empty = ark41_offline.aggregate([])
    assert {key: report[key] for key in empty} == empty
    assert report['exit_code'] != 0 and report['decision'] == 'no_go' and not report['go_configurations']
    assert report['candidate']['head'] == prepare_ark41.NEXT_BATTLE_CANDIDATE['head']
    assert report['candidate']['archive_sha256'] == prepare_ark41.NEXT_BATTLE_CANDIDATE['sha256']
    assert report['server']['archive_sha256'] == serve.SERVER_ZIP_SHA
    assert report['server']['android']['clientVersion'] == report['official']['reference_version']
    assert report['server']['android']['resVersion'] != report['official']['version_id']
    assert report['historical']['head'] != report['candidate']['head']
    assert report['historical']['ended'] is False


@pytest.fixture
def smoke(tmp_path):
    archive = record(stage_id=STAGE, outcome='victory', platform='android',
                     source_build=f'android:{VERSION}').to_dict()
    archive['event_status'] = 'finished'
    battle = archive['battle_id']
    actor = 'char_smoke'
    seed = archive['last_sample']['rows'][0]
    seed['id'] = actor
    stats = archive['statistics']
    row = stats['rows'].pop('a')
    stats['rows'][actor] = dict(row, sources=[actor], event_coverage_complete=True)
    base = dict(battle_id=battle, session=battle, native_session='smoke', statistics_complete=True,
                battle_metadata=archive['metadata'])
    first = dict(base, frame=3, game_time=3, event_status='recording',
                 event_watermark={'sequence': 10},
                 native_rows=[dict(seed, damage=222.0, physical=222.0)],
                 statistics={'rows': {actor: dict(row, damage=222.0, sources=[actor])}})
    last = dict(base, frame=12, game_time=12, event_status='finished',
                event_watermark={'sequence': 12}, native_rows=[seed], statistics=stats)
    birth = dict(sequence=11, frame=4, game_time=4, source=actor, kind='character_born', amount=0,
                 proof={'method': 'Character.Born'}, source_character_uid=23, source_instance_uid=5,
                 actor_lifecycle=dict(version=1, frame=4, game_time=4, state='born', fixed=str(4 << 32),
                                      data_uid=23, instance_uid=5))
    damage = dict(sequence=12, frame=6, game_time=6, kind='damage', source=actor, target='enemy_smoke',
                  damage_type=1, amount=8)
    events = [birth, damage]
    process = dict(pid=42, process_instance=['boot', 100])
    manifest = dict(process, head=HEAD, game_version=VERSION, frida_remote='127.0.0.1:27043', require_events=True)
    ready = dict(manifest, status='observer_ready', event_status='ready', event_error=None)
    summary = dict(manifest, samples=2, error=None, last_sample=last, final_statistics=stats)
    journal = [
        ('metadata', {'head': HEAD}),
        ('connected', dict(process, diagnostics=dict(platform='mumu', connection_ok=True,
                                                     version_status='compatible', version_actual=VERSION))),
        ('observer_game_init_ready', {'pid': 42}),
        ('observer_ready', {'remote': manifest['frida_remote']}),
        ('lifecycle_observation', dict(kind='waiting', lifecycle=dict(target='home', battle=None, transiting=False))),
        ('published', first),
        ('lifecycle_observation', {'events': {'drain': {'events': events}}}),
        ('published', last),
        ('archive_ready', archive),
        ('history_saved', dict(battle_id=battle, written=True, diagnostics=[])),
        ('lifecycle_summary', dict(archive, state='ended')),
        ('coverage_closed', stats),
    ]

    def write():
        (tmp_path / 'capture.jsonl').write_text(''.join(json.dumps(dict(kind=kind, data=data)) + '\n'
                                                       for kind, data in journal), encoding='utf-8')
        for filename, value in [('READY.json', ready), ('summary.json', summary)]:
            (tmp_path / filename).write_text(json.dumps(value), encoding='utf-8')
        BattleHistory(tmp_path).path_for(battle).write_text(json.dumps(archive), encoding='utf-8')

    return write, journal, events, archive


def verify_smoke(tmp_path):
    return verify(tmp_path, history_dir=tmp_path, expect_head=HEAD, game_version=VERSION, stage=STAGE)


def test_nonzero_published_baseline_verifies_birth_native_damage_and_saved_victory(tmp_path, smoke):
    write, _, _, _ = smoke
    write()
    result = verify_smoke(tmp_path)
    assert result['status'] == 'passed' and result['outcome'] == 'victory'
    assert result['frames'] == [3, 12] and result['sequence_watermarks'] == [10, 12]
    assert result['character_birth_sequences'] == [11]
    assert result['positive_attributed_damage_sources'] == ['char_smoke']
    assert result['native_counter_checks'] == 10 and result['native_from_zero_verified'] is False


@pytest.mark.parametrize('kind', ['drain', 'lifecycle_observation'])
def test_victory_cannot_hide_an_event_beyond_the_final_publication(tmp_path, smoke, kind):
    write, journal, events, _ = smoke
    tail = {'events': [dict(events[-1], sequence=13, frame=12, game_time=12)]}
    journal.insert(7, (kind, tail if kind == 'drain' else {'events': {'drain': tail}}))
    write()
    with pytest.raises(ValueError, match='final watermark'):
        verify_smoke(tmp_path)


@pytest.mark.parametrize(('fault', 'message'), [
    ('no_lobby', 'stable lobby'), ('event_gap', 'missing raw events'),
    ('birth_clock', 'invalid character birth'), ('unwritten', 'did not save'),
    ('defeat', 'not a victory'),
])
def test_smoke_rejects_incomplete_or_mismatching_evidence(tmp_path, smoke, fault, message):
    write, journal, events, archive = smoke
    if fault == 'no_lobby':
        lobby = next(data for kind, data in journal if kind == 'lifecycle_observation')
        lobby['lifecycle']['target'] = 'battle_loader'
    elif fault == 'event_gap':
        events.pop()
    elif fault == 'birth_clock':
        events[0]['actor_lifecycle']['fixed'] = '0'
    elif fault == 'unwritten':
        saved = next(data for kind, data in journal if kind == 'history_saved')
        saved['written'] = False
    else:
        archive['metadata']['outcome'] = 'defeat'
    write()
    with pytest.raises(ValueError, match=message):
        verify_smoke(tmp_path)


@pytest.mark.parametrize('change', [None, 'amount', 'sequence', 'source', 'session', 'playing', 'first'])
def test_terminal_poll_can_only_repeat_unchanged_fact_without_a_new_read(change):
    from acceptance.verify_mumu_c8 import _verified_publications
    from copy import deepcopy

    sample = dict(rows=[dict(id='a', damage=4)], session='b', frame=17, game_time=.5,
                  native_session='n', battle_metadata=dict(stage_id='s'))
    visible = dict(sample, native_rows=sample['rows'], event_watermark=dict(sequence=5),
                   statistics=dict(hp_settlement_basis='atomic_hp_v8_ledger_only', damage=4))
    records = [dict(kind='lifecycle_observation', data=dict(kind='terminal', sample=sample, events=dict(sequence=5))),
               dict(kind='published', data=visible)]
    repeated = deepcopy(records)
    observation, refresh = (item['data'] for item in repeated)
    observation.update(events=None)
    refresh['statistics']['snapshot_revision'] = 2
    refresh['read_ms'] = observation['sample']['read_ms'] = 1
    if change == 'amount':
        refresh['statistics']['damage'] = 6
    elif change == 'sequence':
        refresh['event_watermark']['sequence'] = 6
    elif change == 'source':
        refresh['native_rows'][0]['id'] = 'b'
    elif change == 'session':
        observation['sample']['native_session'] = refresh['native_session'] = 'm'
    elif change == 'playing':
        observation['kind'] = 'sample'
    elif change == 'first':
        records = []
    if change:
        with pytest.raises(ValueError):
            _verified_publications(records + repeated, 'b', 's')
    else:
        assert _verified_publications(records + repeated, 'b', 's') == set()
