"""Same-publication successor heads must retain their own v8 interval floor."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from event_probe import StreamGap, verified_partial_scope_prefix
from test_atomic_hp_scope_handoff import atomic_scope_case
from test_boss_round_transition_tail import checkpoint_handoff, local_damage, assert_replay


def _cross_target_interval(hit, commit):
    body = commit['proof']['atomic_hp_commit']
    root = body['root_frame_id']
    child = root + 1
    number = hit['sequence']
    debit = hit['amount']
    hit['proof']['atomic_hp_pending']['frame_id'] = child
    target, = body['targets']
    target.update(verified=False, hp_after=None)
    body['targets'].append(dict(target, target_instance='0x77770', target_uid='777777',
                                total_hp_debit=0, attributed_hp_debit=0, event_bound_hp_debit=0))
    original, = body['frames']
    body['frames'] = [dict(original, target_index=1, event_sequence=None, target_uid='777777', hp_loss=0),
                      dict(original, frame_id=child, parent_frame_id=root)]
    body['intervals'] = [dict(version=2, frame_id=child, entry_sequence=number - 1,
                              exit_sequence=number, finish_sequence=None, target_cid=hit['target'],
                              hp_before=1000, hp_after=1000 - debit, hp_debit=debit, zero_child_frame_ids=[])]
    hit['amount'] = 0


def _handoff(case, monkeypatch, *, backdate_head=False):
    source = case.fixture
    advance = case.advance

    def with_interval(when, **kwargs):
        advance(when, **kwargs)
        _cross_target_interval(*source.queue[-2:])
        if backdate_head and kwargs.get('next_round'):
            source.queue[-1]['proof']['atomic_hp_commit']['intervals'][0]['entry_sequence'] -= 1

    with monkeypatch.context() as tx:
        tx.setattr(case, 'advance', with_interval)
        return checkpoint_handoff(case)


def _assert_hp(source, expected):
    sessions = source.runtime.sessions
    world = sessions.adapter.statistics.result()['enemy_damage']['by_uid']
    assert sum(row['amount'] for row in world.values()) == expected
    players = sessions.multiplayer.result()['players']
    assert sum(actor['ledger']['known_hp_damage'] for player in players
               for actor in player['actor_ledgers']) == expected


@pytest.mark.parametrize('capability', [3, 4, 5, 6])
@pytest.mark.parametrize('page_size', [1, 512])
def test_checkpoint_accepts_distinct_interval_floors_per_round(capability, page_size, monkeypatch):
    monkeypatch.setattr('event_probe._PENDING_SCOPE_PAGE_SIZE', page_size)
    case = atomic_scope_case(monkeypatch, capability, phase=6)
    source = case.fixture
    held = _handoff(case, monkeypatch)
    assert held.kind == 'preparing' and source.commits[-1] == 4 and local_damage(source) == 375
    _assert_hp(source, 375)
    case.advance(2, phase=101)
    head = source.poll()
    assert head.kind == 'sample' and source.commits[-1] == 6
    assert set(head.events) == {'scope_successor_head', 'sequence'}
    assert local_damage(source) == 25
    _assert_hp(source, 25)
    assert_replay(source, case.records)


def test_checkpoint_rejects_cross_round_interval_without_advancing_any_ack(monkeypatch):
    case = atomic_scope_case(monkeypatch, 6, phase=6)
    source = case.fixture
    held = _handoff(case, monkeypatch, backdate_head=True)
    assert held.kind == 'preparing' and source.commits[-1] == 4
    with pytest.raises(StreamGap):
        source.poll()
    assert source.commits[-1] == 4
    assert source.runtime.sessions.adapter.event_stream.sequence == 4
    assert [event['sequence'] for event in source.queue] == [5, 6]
    assert local_damage(source) == 375
    _assert_hp(source, 375)


def test_retained_preflight_validates_old_intervals_but_only_adopts_new_decisions(monkeypatch):
    case = atomic_scope_case(monkeypatch, 6, phase=6)
    _handoff(case, monkeypatch)
    _, head = case.fixture.runtime.sessions.capture.scope_successor_window['head']
    original = deepcopy(head['drain']['events'])
    assert atomic_settlement_resolutions(original, 8, 6,
        baseline_sequence=4, retained_after=2) == ({5: 25}, {})
    for index in (1, 3):
        records = deepcopy(original)
        records[index]['proof']['atomic_hp_commit']['intervals'][0]['entry_sequence'] -= 1
        with pytest.raises(ValueError, match='interval entry precedes'):
            atomic_settlement_resolutions(records, 8, 6, baseline_sequence=4, retained_after=2)
    for split in (2, 3, 5, 6):
        with pytest.raises(ValueError):
            atomic_settlement_resolutions(original, 8, 6, baseline_sequence=split, retained_after=2)


@pytest.mark.parametrize('fault', ['page_declaration', 'drain_declaration', 'record_scalar'])
def test_checkpoint_rejects_unbound_v8_page_or_scalar(monkeypatch, fault):
    monkeypatch.setattr('event_probe._PENDING_SCOPE_PAGE_SIZE', 1)
    case = atomic_scope_case(monkeypatch, 6, phase=6)
    held = _handoff(case, monkeypatch)
    _, head = deepcopy(case.fixture.runtime.sessions.capture.scope_successor_window['head'])
    pages = head['partial_scope_prefix']['pages']
    if fault == 'page_declaration':
        pages[0]['batch']['atomic_hp_settlement_version'] = 5
    elif fault == 'drain_declaration':
        head['drain']['atomic_hp_settlement_version'] = 5
    else:
        # Python's ordinary dict equality treats False as numeric zero.
        head['drain']['events'] = deepcopy(head['drain']['events'])
        head['drain']['events'][1]['proof']['atomic_hp_commit']['targets'][0]['verified'] = 0
    with pytest.raises(StreamGap):
        verified_partial_scope_prefix(held.sample, head)
