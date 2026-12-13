"""Post-consume ACK outcomes in both product and snapshot journals, offline only."""
from copy import deepcopy
from dataclasses import asdict
import json

import pytest

import capture_battles as replay
from test_native_pc_terminal_tail import owned_battle, damage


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
    records = [dict(header=rows[0]['data'])]
    records += [dict(observation=row['data']) for row in rows[1:-2]]
    records.append(dict(archive_ready=rows[-2]['data']))
    records.append(dict(summary=dict(samples=2, archives=1, last_state=rows[-1]['data'])))
    return replay._replay_snapshots(map(json.dumps, records))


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


@pytest.mark.parametrize('change', [
    'ack_missing', 'ack_bool', 'pending', 'status', 'error', 'battle', 'generation',
    'marker', 'prefix', 'counter', 'stats', 'sample', 'summary', 'duplicate', 'missing'])
def test_recorded_outcome_cannot_replace_archive_validation(change):
    rows = scenario(True)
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
        run(rows, 'product')
