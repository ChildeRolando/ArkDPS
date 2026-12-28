"""Post-consume ACK outcomes in both product and snapshot journals, offline only."""
from copy import deepcopy
from dataclasses import asdict
import json

import pytest

import capture_battles as replay
from collection_session import CollectionSession
from test_native_pc_terminal_tail import owned_battle, damage, pending_atomic_battle


def scenario(confirmed, *, delayed=False):
    current, runtime, observer, events, _, closed = owned_battle()
    rows = [dict(kind='lifecycle_header', data={'feed': runtime.feed.id})]
    runtime.record = lambda obs: rows.append(dict(kind='lifecycle_observation', data=asdict(obs)))
    runtime.poll(current, observer)
    events.append(damage(1, 20.))
    current.advance(time=11., frame=31, damage=20.)
    runtime.poll(current, observer)
    current.lifecycle['state'] = 3
    runtime.poll(current, observer)
    events.append(damage(2, 3.))
    closed[0] = True
    current.lifecycle['battle'] = None
    if not confirmed or delayed:
        observer.commit_events = lambda sequence: False
    runtime.poll(current, observer)
    if delayed:
        observer.commit_events = lambda sequence: True
        runtime.poll(current, observer)
    archived, = runtime.sessions.pop_archives()
    rows.append(dict(kind='archive_ready', data=archived))
    rows.append(dict(kind='lifecycle_summary', data=runtime.sessions.live()))
    return json.loads(json.dumps(rows, default=sorted))


def run(rows, style):
    lines = [json.dumps(row) for row in rows]
    if style == 'product':
        return replay.replay_product(lines)
    keys = {'lifecycle_header': 'header', 'lifecycle_observation': 'observation',
            'archive_ready': 'archive_ready', 'lifecycle_summary': 'summary'}
    samples = sum(row['kind'] == 'lifecycle_observation' and row['data']['kind'] == 'sample'
                  for row in rows)
    archives = sum(row['kind'] == 'archive_ready' for row in rows)
    records = [{keys[row['kind']]: (dict(samples=samples, archives=archives, last_state=row['data'])
                if row['kind'] == 'lifecycle_summary' else row['data'])} for row in rows]
    return replay._replay_snapshots(map(json.dumps, records))


@pytest.mark.parametrize('capability', [1, 4, 8])
def test_ledger_archive_cannot_replace_dropped_ack_even_before_the_contract_marker(capability):
    current, runtime, observer, _, _, closed, observations = pending_atomic_battle(capability)
    decisions = []
    runtime.record_terminal_ack = decisions.append
    current.lifecycle['battle'] = None
    closed[0] = True
    runtime.poll(current, observer)
    archive, = runtime.sessions.pop_archives()
    decision, = decisions
    assert archive['statistics']['damage_settlement_version'] == 8
    rows = [dict(kind='lifecycle_header', data={'feed': runtime.feed.id})]
    rows.extend(dict(kind='lifecycle_observation', data=asdict(obs)) for obs in observations)
    rows.extend([dict(kind='terminal_ack_decision', data=decision),
                 dict(kind='archive_ready', data=archive),
                 dict(kind='lifecycle_summary', data=runtime.sessions.live())])
    rows = json.loads(json.dumps(rows, default=sorted))
    assert run(rows, 'product')['archives'] == 1
    with pytest.raises(ValueError, match='archive differs'):
        run([row for row in rows if row['kind'] != 'terminal_ack_decision'], 'product')


@pytest.mark.parametrize('marker', [True, 2, None, 1])
def test_declared_ack_contract_never_accepts_archive_as_a_decision(marker):
    rows = scenario(True)
    end, = [r['data'] for r in rows if r['kind'] == 'lifecycle_observation' and r['data']['kind'] == 'end']
    end['events']['terminal_ack_decision_version'] = marker
    expected = 'archive differs' if type(marker) is int and marker == 1 else 'invalid terminal ACK contract'
    with pytest.raises(ValueError, match=expected):
        run(rows, 'product')


def successor_scenario(confirmed):
    """Use the production poll/drain order with one retained source observer."""
    current, runtime, observer, events, _, closed = owned_battle()
    # The in-memory pipe stands in for the same live owned transport on both polls.
    observer.has_live_owned_transport = lambda: True
    observer.can_retry_owned_ack = lambda sequence: sequence == 2
    rows = [dict(kind='lifecycle_header', data={'feed': runtime.feed.id})]
    runtime.record = lambda obs: rows.append(dict(kind='lifecycle_observation', data=asdict(obs)))
    session = CollectionSession.__new__(CollectionSession)
    session.runtime, session.history = runtime, None
    session.audit = lambda kind, data: rows.append(dict(kind=kind, data=deepcopy(data)))

    def poll():
        result = runtime.poll(current, observer)
        session._drain_archives()
        return result

    poll()
    events.append(damage(1, 20.))
    current.advance(time=11., frame=31, damage=20.)
    poll()
    current.lifecycle['state'] = 3
    poll()
    events.append(damage(2, 3.))
    closed[0] = True
    current.lifecycle['battle'] = None
    commit = observer.commit_events
    observer.commit_events = lambda sequence: False
    poll()
    assert runtime.pending_terminal_archive is not None
    assert not any(row['kind'] == 'archive_ready' for row in rows)

    observer.commit_events = commit if confirmed else lambda sequence: False
    closed[0] = False
    current.lifecycle.update(battle=(100, 300), state=2)
    current.sample['battle_identity'] = (100, 300)
    current.advance(time=0., frame=0, damage=0.)
    next_sample = poll()
    assert next_sample.kind == 'sample' and next_sample.generation == 2
    archive_rows = [row for row in rows if row['kind'] == 'archive_ready']
    assert len(archive_rows) == 1
    assert archive_rows[0]['data']['generation'] == 1
    assert archive_rows[0]['data']['metadata']['terminal_ack_status'] == (
        'confirmed' if confirmed else 'pending')
    rows.append(dict(kind='lifecycle_summary', data=runtime.sessions.live()))
    return json.loads(json.dumps(rows, default=sorted))


@pytest.mark.parametrize('style', ['snapshot', 'product'])
@pytest.mark.parametrize('confirmed', [False, True])
def test_previous_archive_after_successor_sample_keeps_successor_state(style, confirmed):
    rows = successor_scenario(confirmed)
    before = deepcopy(rows)
    report = run(rows, style)
    assert report['samples'] == 3 and report['archives'] == 1
    assert report['last_state'] == rows[-1]['data']
    assert report['last_state']['battle_id'] != rows[-2]['data']['battle_id']
    assert report['last_state']['statistics']['rows']['a']['damage'] == 0.
    assert 'terminal_ack_status' not in report['last_state']['metadata']
    assert report['recorded_terminal_acks'] == [dict(
        generation=1, sequence=2, status='confirmed' if confirmed else 'pending',
        source='archive_ready', transport_verified_by_replay=False)]
    assert rows == before


@pytest.mark.parametrize('style', ['snapshot', 'product'])
@pytest.mark.parametrize('confirmed,delayed', [(False, False), (True, True), (True, False)])
def test_journal_replays_transport_outcome_after_reducing_tail(style, confirmed, delayed):
    rows = scenario(confirmed, delayed=delayed)
    original = deepcopy(rows)
    report = run(rows, style)
    assert report['samples'] == 2 and report['archives'] == 1
    assert report['last_state']['event_status'] == ('finished' if confirmed else 'gap')
    assert report['recorded_terminal_acks'] == [
        dict(generation=rows[-2]['data']['generation'], sequence=2,
             status='confirmed' if confirmed else 'pending', source='archive_ready',
             transport_verified_by_replay=False)]
    assert rows == original


@pytest.mark.parametrize('style', ['snapshot', 'product'])
@pytest.mark.parametrize('successor', [False, True])
@pytest.mark.parametrize('change', [
    'ack_missing', 'ack_bool', 'pending', 'status', 'error', 'battle', 'generation',
    'marker', 'prefix', 'counter', 'stats', 'sample', 'summary', 'duplicate', 'missing'])
def test_recorded_outcome_cannot_replace_archive_validation(change, successor, style):
    rows = successor_scenario(True) if successor else scenario(True)
    record = rows[-2]['data']
    meta = record['metadata']
    if change == 'ack_missing':
        del meta['terminal_ack_status']
    elif change == 'ack_bool':
        meta['terminal_ack_status'] = True
    elif change == 'pending':
        meta['terminal_ack_status'] = 'pending'
    elif change == 'status':
        record['event_status'] = 'gap'
    elif change == 'error':
        record['event_error'] = 'unexpected'
    elif change == 'battle':
        record['battle_id'] += '-other'
    elif change == 'generation':
        record['generation'] += 1
    elif change == 'marker':
        meta['event_source_final_watermark']['sequence'] += 1
    elif change == 'prefix':
        meta['event_source_prefix_complete'] = False
    elif change == 'counter':
        meta['native_counter_watermark']['frame'] += 1
    elif change == 'stats':
        record['statistics']['rows']['a']['damage'] = -1
    elif change == 'sample':
        record['last_sample']['native_session'] = 'other'
    elif change == 'summary':
        rows[-1]['data']['metadata']['terminal_ack_status'] = 'pending'
    elif change == 'duplicate':
        rows.insert(-1, deepcopy(rows[-2]))
    else:
        del rows[-2]
    with pytest.raises(ValueError, match='archive|summary'):
        run(rows, style)
