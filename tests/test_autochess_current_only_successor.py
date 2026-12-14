"""A certified current-only suffix proves there is no unread old-scope tail."""
from copy import deepcopy
from dataclasses import asdict

import pytest

from battle_lifecycle import BattleSessions
from capture_battles import observation_from_json
from event_probe import reset_probe_cursor, StreamGap, verified_partial_scope_prefix
from event_capture import CaptureRetry
from test_autochess_scope_end import OwnedScopeEnd, old_local
from test_pc_serial_clock_reset_end import CollectorClockBattle


@pytest.fixture(params=['native_pc', 'android'])
def case(request, monkeypatch):
    import test_autochess_scope_end

    class Source(CollectorClockBattle):
        def __init__(self):
            super().__init__()
            reset_probe_cursor(self.observer)

    monkeypatch.setattr(test_autochess_scope_end, 'CrossingPcBattle', Source)
    value = OwnedScopeEnd(request.param, phase=4, mode='all')
    source = value.fixture
    queue = source.queue if value.platform == 'native_pc' else source.events
    calls = []

    def read_range(after, through):
        calls.append((after, through))
        batch = source.batch(through) if value.platform == 'native_pc' else source.read_through(through)
        return dict(batch, events=deepcopy([e for e in queue if after < e['sequence'] <= through]))

    source.observer.read_round_start_range = read_range
    return value, calls


def replay(records):
    sessions = BattleSessions(records[0].feed)
    for record in records:
        assert sessions.consume(observation_from_json(asdict(record)))
    return sessions


def test_current_only_suffix_closes_old_scope_without_transferring_damage_or_clock(case):
    value, calls = case
    source = value.fixture
    old_sample = deepcopy(source.runtime.sessions.latest_sample)
    value.advance(1.5, phase=4, next_round=True, amount=75)
    result = source.poll()
    assert result.kind == 'sample' and 'partial_scope_prefix' in result.events
    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished' and archive['event_error'] is None
    # Finalization updates retained multiplayer coverage/rates, never the
    # accepted source sample, scope, clock or snapshot counters.
    assert {k: v for k, v in archive['last_sample'].items() if k != 'multiplayer'} == {
        k: v for k, v in old_sample.items() if k != 'multiplayer'}
    assert old_local(archive)['observed_damage'] == 300
    assert old_local(archive)['observed_window'] == [0, 1]
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    assert max(source.commits) == 2 and calls == [(1, 2)]
    reconstructed = replay(value.records)
    assert list(reconstructed.pop_archives()) == [archive]
    assert reconstructed.multiplayer.result() == source.runtime.sessions.multiplayer.result()


def test_successor_output_between_marks_still_proves_old_scope_closure(case, monkeypatch):
    value, calls = case
    source = value.fixture
    value.advance(1.5, phase=4, next_round=True, amount=25)
    mark = source.observer.mark

    def opening_mark():
        opening = mark()
        monkeypatch.setattr(source.observer, 'mark', mark)
        value.advance(1.5, amount=50)
        return opening

    monkeypatch.setattr(source.observer, 'mark', opening_mark)
    result = source.poll()
    assert result.kind == 'sample'
    assert result.autochess_successor['before']['sequence'] == 2
    assert result.autochess_successor['after']['sequence'] == 3
    assert result.events['partial_scope_prefix']['after'] == 1
    assert calls == [(1, 3)]

    archive, = source.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'finished'
    assert old_local(archive)['observed_damage'] == 300
    assert archive['last_sample']['game_time'] == 1
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75
    assert source.commits[-1] == 3
    assert list(replay(value.records).pop_archives()) == [archive]


@pytest.mark.parametrize('fault', [
    'missing_proof', 'missing_page', 'foreign_event', 'sequence', 'source', 'active', 'before_old_cursor',
])
def test_current_suffix_cannot_certify_old_retirement_without_its_exact_raw_proof(case, fault):
    value, _ = case
    source = value.fixture
    prior = list(value.records)
    value.advance(1.5, phase=4, next_round=True, amount=75)
    result = source.poll()
    raw = asdict(result)
    events = raw['events']
    if fault == 'missing_proof':
        events.pop('partial_scope_prefix')
    elif fault == 'missing_page':
        events['partial_scope_prefix']['pages'] = []
    elif fault == 'foreign_event':
        events['partial_scope_prefix']['pages'][0]['batch']['events'][0]['native_autochess_scope']['scope_key'] += ':foreign'
    elif fault == 'sequence':
        raw['autochess_successor']['sequence'] -= 1
    elif fault == 'source':
        raw['autochess_successor']['before']['native_generation'] += 1
    elif fault == 'active':
        raw['autochess_successor']['after']['active'] = 1
    elif fault == 'before_old_cursor':
        for opening in (events['before'], raw['autochess_successor']['before']):
            opening.update(sequence=0, epoch=opening['epoch'] - 1)
        assert verified_partial_scope_prefix(raw['sample'], events, previous_sequence=1) is not None
    sessions = replay(prior)
    try:
        sessions.consume(observation_from_json(raw))
    except (StreamGap, CaptureRetry):
        pass
    assert not any(a['event_status'] == 'finished' for a in sessions.pop_archives())


def test_current_only_suffix_never_repairs_a_late_old_baseline(case):
    value, _ = case
    # The fourth live gap is a late-start fragment. Source closure cannot
    # turn its missing beginning into full-scope coverage.
    stream = value.fixture.runtime.sessions.adapter.event_stream
    stream.baseline_frame = 1
    value.fixture.runtime.sessions.adapter.statistics.event_coverage_start = .05
    value.advance(1.5, phase=4, next_round=True, amount=75)
    value.fixture.poll()
    archive, = value.fixture.runtime.sessions.pop_archives()
    assert archive['event_status'] == 'gap'
    assert old_local(archive)['observed_damage'] == 300
