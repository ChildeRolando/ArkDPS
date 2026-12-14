"""Offline consecutive ordinary-PC battle prefixes with process-wide event IDs."""
import pytest

from event_capture import LiveEventCapture, read_event_batch, source_attribution_batch
from event_probe import (
    StreamGap, native_battle_start_boundary, sanitize_stream_gap_failure,
    stream_gap_failure_context, verified_native_battle_start,
)
from test_native_battle_start_prefix import Observer, fixture


def second_run(base=5, count=3):
    sample, batch, mark, events, roster = fixture()
    if count == 0:
        sample.update(rows=[], global_total=0, global_heal=0, presence=[])
    events = [dict(e, sequence=base + i) for i, e in enumerate(events[:count], 1)]
    for item in (batch, mark):
        item['sequence'] = base + len(events)
        point = item['initial_boundary']
        point.update(version=2, sequence=base, previous_terminal=dict(
            native_process_pid=point['native_process_pid'], native_stage_id=point['native_stage_id'],
            native_generation=point['native_generation'] - 1, epoch=98, sequence=base,
            damage_settlement_scope=point['damage_settlement_scope'] - 2, acknowledged=base))
    observer = Observer(batch, [None] * base + events)
    observer._committed_sequence = observer._acknowledged_sequence = base
    observer._cursor_lifetime = object()
    return sample, mark, roster, observer, events


def test_second_run_preserves_absolute_ids_physical_counter_history_and_replay_once():
    sample, mark, roster, obs, events = second_run()
    batch = read_event_batch(obs, 8, baseline=True)
    assert obs.calls == [('baseline', 8), ('prefix', 5, 8)]
    assert obs._committed_sequence == obs._acknowledged_sequence == 5
    assert verified_native_battle_start(sample, batch, mark)[1] == events
    attribution = source_attribution_batch(batch, 8, 8, sample=sample, mark=mark)
    attribution['source_events'] = list(attribution['source_events'])
    assert attribution['source_events'] == events
    c = LiveEventCapture(None)
    c.adapter.update(sample, roster, **attribution)
    result = c.ingest(sample, roster, 8, batch, mark=mark)
    assert c.baseline_sequence == 5 and c.adapter.event_stream.sequence == 8
    assert result['coverage_start'] == 0
    assert result['rows']['char_a']['observed_damage'] == 80
    assert result['rows']['char_a']['lifecycle_presence_complete'] is True
    assert c.adapter.statistics.sources['char_a']['history'][0] == (1, dict(damage=80, healing=0))
    assert c.adapter.last_frame == 30 and c.adapter.last_game_time == 1
    again = c.ingest(sample, roster, 8, dict(batch, events=events), mark=mark)
    assert again['rows']['char_a']['observed_damage'] == 80


def test_no_current_events_with_acknowledged_prior_terminal():
    sample, mark, _, obs, _ = second_run(count=0)
    batch = read_event_batch(obs, 5, baseline=True)
    assert obs.calls == [('baseline', 5)]
    point, records = verified_native_battle_start(sample, batch, mark)
    assert records == [] and point['sequence'] == 5
    assert batch['native_battle_start_read_after'] == batch['native_battle_start_read_through'] == 5


@pytest.mark.parametrize('field,bad', [
    ('acknowledged', 4), ('acknowledged', True), ('sequence', 0), ('epoch', 100),
    ('native_process_pid', 78), ('native_generation', 3), ('damage_settlement_scope', 5),
    ('native_stage_id', 'unrelated'), ('sequence', 6), ('extra', 'unsupported'),
])
def test_wrong_previous_terminal_never_extends_coverage(field, bad):
    sample, mark, _, obs, _ = second_run()
    for row in (mark, obs.batch):
        row['initial_boundary']['previous_terminal'][field] = bad
    assert native_battle_start_boundary(mark) is None
    batch = read_event_batch(obs, 8, baseline=True)
    assert verified_native_battle_start(sample, batch, mark) is None
    assert obs.calls == [('baseline', 8)]


@pytest.mark.parametrize('field,bad', [
    ('_committed_sequence', 4), ('_acknowledged_sequence', 4), ('_acknowledged_sequence', True),
    ('_committed_sequence', 6), ('_ack_error', 'failed'),
])
def test_prior_host_commit_or_ack_required(field, bad):
    sample, mark, _, obs, _ = second_run()
    setattr(obs, field, bad)
    batch = read_event_batch(obs, 8, baseline=True)
    assert verified_native_battle_start(sample, batch, mark) is None
    assert obs.calls == [('baseline', 8)]


@pytest.mark.parametrize('fault', ['replaced', 'prior_event', 'unconfirmed', 'later_ack', 'missing', 'epoch'])
def test_replay_tamper_cannot_qualify_a_second_run(fault):
    sample, mark, _, obs, events = second_run()
    batch = read_event_batch(obs, 8, baseline=True)
    if fault == 'replaced':
        batch['initial_boundary']['previous_terminal']['epoch'] -= 1
    elif fault == 'prior_event':
        batch['native_battle_start_events'][0]['sequence'] = 5
    elif fault == 'unconfirmed':
        batch.pop('native_battle_start_acknowledged_sequence')
    elif fault == 'later_ack':
        batch['native_battle_start_acknowledged_sequence'] = 6
    elif fault == 'missing':
        batch['native_battle_start_events'].pop()
    else:
        mark['initial_boundary']['epoch'] = 99
    with pytest.raises(StreamGap):
        verified_native_battle_start(sample, batch, mark)


@pytest.mark.parametrize('ack', [None, True, 0, 2, '1'])
def test_previous_terminal_requires_exact_ack_and_reports_the_gap(ack):
    sample, mark, _, obs, _ = second_run(base=1)
    batch = read_event_batch(obs, 4, baseline=True)
    field = 'native_battle_start_acknowledged_sequence'
    assert batch[field] == 1
    if ack is None:
        batch.pop(field)
    else:
        batch[field] = ack
    with pytest.raises(StreamGap) as caught:
        verified_native_battle_start(sample, batch, mark)
    context = stream_gap_failure_context(caught.value, 'acquire')
    assert context['reason'] == 'battle_start_ack'
    assert sanitize_stream_gap_failure(context) == context
    assert obs._committed_sequence == obs._acknowledged_sequence == 1


def test_replaced_stream_during_read_fails_closed():
    _, _, _, obs, _ = second_run()
    read = obs.read_round_start_range
    def change(after, through):
        page = read(after, through)
        obs._cursor_lifetime = object()
        return page
    obs.read_round_start_range = change
    with pytest.raises(StreamGap):
        read_event_batch(obs, 8, baseline=True)



@pytest.mark.parametrize('side', ['mark', 'drain', 'both'])
@pytest.mark.parametrize('change', ['version_only', 'atomic_fields', 'v8', 'mixed_point'])
def test_previous_terminal_cannot_be_used_as_an_atomic_transition(side, change):
    sample, mark, _, obs, _ = second_run()
    batch = read_event_batch(obs, 8, baseline=True)
    for name, wire in [('mark', mark), ('drain', batch)]:
        if side not in ('both', name):
            continue
        if change in ('version_only', 'v8'):
            wire['partial_damage_version'] = 8
        if change in ('atomic_fields', 'v8'):
            wire['atomic_hp_settlement_version'] = 4
        if change == 'mixed_point':
            wire['initial_boundary']['acknowledged_sequence'] = 5
    with pytest.raises(StreamGap):
        verified_native_battle_start(sample, batch, mark)
    assert obs._committed_sequence == obs._acknowledged_sequence == 5


def test_large_lifetime_sequence_is_not_a_large_pending_window():
    sample, mark, _, obs, events = second_run(base=100005)
    batch = read_event_batch(obs, 100008, baseline=True)
    assert obs.calls == [('baseline', 100008), ('prefix', 100005, 100008)]
    assert verified_native_battle_start(sample, batch, mark)[1] == events


def test_new_observer_cannot_reuse_range_proof_from_baseline_payload():
    sample, mark, _, observer, _ = second_run()
    saved = read_event_batch(observer, 8, baseline=True)
    other = Observer(saved, [])
    other._committed_sequence = 5
    other._acknowledged_sequence = 4
    other._cursor_lifetime = object()
    with pytest.raises(StreamGap):
        read_event_batch(other, 8, baseline=True)


def test_owned_producer_and_consumer_agree_on_late_second_snapshot():
    import hashlib
    import json
    from pathlib import Path
    import struct
    import subprocess
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run(['node', str(root / 'tests/native_pc_boundary_fixture.js'), '--next-window'],
                         cwd=root, capture_output=True, text=True, timeout=30, check=True)
    data = json.loads(run.stdout)
    mark, drain = data['mark'], data['drain']
    assert mark['initial_boundary'] == drain['initial_boundary']
    assert mark['frame'] == 4 and mark['game_time'] > 0 and mark['sequence'] == 1
    point = native_battle_start_boundary(mark)
    assert point['native_frame'] == 0 and point['sequence'] == 1 and point['native_generation'] == 2
    # Add the fixture host's physical read, process birth and transport identity.
    sample, _, _, _, _ = fixture()
    guard = sample['native_window_guard']
    stage = mark['native_stage_id']
    names = ('controller', 'native', 'logger', 'stats', 'level')
    roots = [int(mark['native_identity'][n], 16) for n in names]
    digest = hashlib.sha256(struct.pack('<6Q', *roots, guard['battle_serial'])).hexdigest()
    pid = mark['native_process_pid']
    for at in ('before', 'after'):
        guard['process_instance_' + at][0] = pid
        guard[at].update(stage_id=stage, frame=mark['frame'], native_identity=mark['native_identity'],
                         native_fixed_time=mark['native_fixed_time'])
    session = f"{pid}:{guard['process_instance_before'][1]}:{digest}"
    sample.update(native_session=session, battle_identity=[digest], frame=mark['frame'],
                  game_time=mark['game_time'], rows=[], global_total=0, presence=[])
    sample['battle_metadata']['stage_id'] = stage
    for row in mark, drain:
        row.update(native_session=session, source_build=guard['source_build'])
    obs = Observer(drain, [])
    obs._committed_sequence = obs._acknowledged_sequence = 1
    obs._cursor_lifetime = object()
    result = read_event_batch(obs, 1, baseline=True)
    assert verified_native_battle_start(sample, result, mark) == (point, [])


@pytest.mark.parametrize('location', ['after', 'through', 'baseline_after', 'baseline_through'])
def test_changed_second_range_never_attaches_previous_events(location):
    _, _, _, obs, _ = second_run()
    if location.startswith('baseline_'):
        obs.batch[location.replace('baseline_', '')] = 7
    else:
        read = obs.read_round_start_range
        def shifted(after, through):
            return dict(read(after, through), **{location: 4})
        obs.read_round_start_range = shifted
    with pytest.raises(StreamGap, match='range'):
        read_event_batch(obs, 8, baseline=True)
