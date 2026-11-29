"""Closed no-output callback activity inside an acquired window is not unread output."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from test_autochess_scope_end import OwnedScopeEnd, old_local
from test_pc_serial_clock_reset_end import reset_native_clock


@pytest.fixture(scope='module')
def producer_activity():
    result = subprocess.run(['node', str(Path(__file__).with_name('event_probe_no_output_epoch_fixture.js'))],
                            capture_output=True, text=True, encoding='utf-8', timeout=30, check=True)
    values = json.loads(result.stdout)
    for value in values.values():
        assert value['after']['epoch'] > value['before']['epoch']
        assert value['before']['sequence'] == value['after']['sequence']
        assert value['before']['active'] == value['after']['active'] == 0
        assert value['quality_unchanged'] is True
    return {platform: value['after']['epoch'] - value['before']['epoch'] for platform, value in values.items()}


def inside_window(case, delta):
    original = case.fixture.observer.mark
    calls = []

    def mark(*args, **kwargs):
        if len(calls) == 1:
            case.extra_epoch += delta
        value = original(*args, **kwargs)
        calls.append(deepcopy(value))
        return value

    case.fixture.observer.mark = mark
    return calls, lambda: setattr(case.fixture.observer, 'mark', original)


def replay_archives(case):
    replay = BattleSessions(case.records[0].feed)
    for record in case.records:
        wire = json.loads(json.dumps(asdict(record), default=sorted))
        assert replay.consume(observation_from_json(wire))
    return replay.pop_archives()


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
@pytest.mark.parametrize('phase,next_phase', [(4, 7), (5, 7), (6, 7), (4, 5)])
def test_real_callback_delta_inside_window_preserves_accepted_end(producer_activity, platform, phase, next_phase):
    case = OwnedScopeEnd(platform, phase=phase)
    cursor = list(case.fixture.commits)
    old = deepcopy(case.fixture.runtime.sessions.latest_sample)
    calls, restore = inside_window(case, producer_activity[platform])
    observation, archive = case.finish(phase=next_phase)
    restore()
    assert calls[-1]['epoch'] > calls[0]['epoch']
    assert calls[-1]['sequence'] == calls[0]['sequence'] == cursor[-1]
    assert archive['event_status'] == 'finished'
    assert archive['event_error'] is None
    assert old_local(archive)['observed_damage'] == 300
    assert archive['last_sample']['frame'] == old['frame']
    assert archive['last_sample']['game_time'] == archive['statistics']['game_time'] == old['game_time']
    assert archive['last_sample'].get('captured_monotonic') == old.get('captured_monotonic')
    assert max(case.fixture.commits) == cursor[-1]
    assert observation.autochess_successor['sequence'] == cursor[-1]
    replayed, = replay_archives(case)
    assert old_local(replayed)['observed_damage'] == 300
    assert replayed['event_status'] == 'finished'


def test_pc_serial_reset_allows_only_same_closed_no_output_activity(producer_activity):
    case = OwnedScopeEnd('native_pc', phase=4, mode='all')
    reset_native_clock(case)
    calls, restore = inside_window(case, producer_activity['native_pc'])
    observation = case.fixture.poll()
    restore()
    archive, = case.fixture.runtime.sessions.pop_archives()
    assert observation.kind == 'sample'
    assert calls[-1]['epoch'] > calls[0]['epoch']
    assert archive['event_status'] == 'finished'
    assert old_local(archive)['observed_damage'] == 300
    case.advance(.5, amount=75)
    case.fixture.poll()
    case.fixture.poll()
    assert case.fixture.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    assert max(case.fixture.commits) == 2
    replayed, = replay_archives(case)
    assert old_local(replayed)['observed_damage'] == 300


@pytest.mark.parametrize('kind', ['native_pc', 'android', 'reset_pc'])
@pytest.mark.parametrize('fault', ['sequence', 'unknown_quality', 'active', 'active_hooks',
                                 'epoch_back', 'epoch_bool', 'source', 'generation', 'missing_page_watermark'])
def test_activity_does_not_replace_full_prefix_and_identity_proof(producer_activity, kind, fault):
    platform = 'native_pc' if kind == 'reset_pc' else kind
    case = OwnedScopeEnd(platform, phase=4)
    if kind == 'reset_pc':
        reset_native_clock(case)
    else:
        case.advance(1.5, phase=7)
    _, restore = inside_window(case, producer_activity[platform])
    source = case.fixture
    observation = source.runtime._acquire(getattr(source, 'collector', source), source.observer)
    restore()
    evidence_name = 'round_reset' if kind == 'reset_pc' else 'autochess_successor'
    evidence = deepcopy(getattr(observation, evidence_name))
    after = evidence['after']
    if fault == 'sequence':
        after['sequence'] += 1
    elif fault == 'unknown_quality':
        after['enemy_damage_unknown'] = not after['enemy_damage_unknown']
    elif fault == 'active':
        after['active'] = 1
    elif fault == 'active_hooks':
        after['active_hooks'] = ['owned_still_active']
    elif fault == 'epoch_back':
        after['epoch'] = evidence['before']['epoch'] - 1
    elif fault == 'epoch_bool':
        after['epoch'] = True
    elif fault == 'source':
        after['native_identity'] = dict(after['native_identity'], controller='0x999999')
    elif fault == 'generation':
        after['native_generation'] += 1
    else:
        evidence['sequence'] += 1
    original_cursor = list(source.commits)
    replay = BattleSessions(observation.feed)
    for record in case.records:
        assert replay.consume(observation_from_json(json.loads(json.dumps(asdict(record), default=sorted))))
    assert replay.consume(replace(observation, **{evidence_name: evidence}))
    archive, = replay.pop_archives()
    assert archive['event_status'] == 'gap'
    assert old_local(archive)['observed_damage'] == 300
    assert source.commits == original_cursor


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_continuous_boss_rounds_same_source_never_double_count(producer_activity, platform):
    case = OwnedScopeEnd(platform, phase=6)
    observer = case.fixture.observer
    archives = []
    for round_index in range(3):
        if round_index:
            case.advance(2, phase=6, next_round=True)
            if platform == 'native_pc':
                reset_native_clock(case)
            else:
                case.advance(0)
            assert case.fixture.poll().kind == 'sample'
            case.advance(1, amount=75)
            case.fixture.poll()
            case.fixture.poll()
        _, restore = inside_window(case, producer_activity[platform])
        _, archive = case.finish(phase=7)
        restore()
        archives.append(archive)
        assert case.fixture.observer is observer
        assert archive['event_status'] == 'finished'
    assert [old_local(archive)['observed_damage'] for archive in archives] == [300, 75, 75]
    assert case.fixture.commits == sorted(case.fixture.commits)
    assert max(case.fixture.commits) == 3
    replayed = replay_archives(case)
    assert [old_local(archive)['observed_damage'] for archive in replayed] == [300, 75, 75]


@pytest.mark.parametrize('platform', ['native_pc', 'android'])
def test_assistance_stays_partial_while_defense_can_finish(producer_activity, platform):
    case = OwnedScopeEnd(platform, phase=4)
    _, restore = inside_window(case, producer_activity[platform])
    _, archive = case.finish(phase=5)
    restore()
    assert archive['event_status'] == 'finished'
    case.advance(2, amount=75)
    case.fixture.poll()
    case.fixture.poll()
    current = case.fixture.runtime.sessions.multiplayer.result()['players'][2]
    assert current['observed_damage'] == 75
    assert current['coverage_complete'] is False
    assert old_local(archive)['observed_damage'] == 300
    assert max(case.fixture.commits) == 2

