"""Single-file dispatch for the package worker, including delayed archives."""
import json
from io import StringIO

import pytest

from capture_battles import replay
from test_replay_terminal_outcome import successor_scenario


def journals(confirmed):
    rows = successor_scenario(confirmed)
    keys = {'lifecycle_header': 'header', 'lifecycle_observation': 'observation',
            'archive_ready': 'archive_ready', 'lifecycle_summary': 'summary'}
    snapshots = [{keys[row['kind']]: (dict(samples=3, archives=1, last_state=row['data'])
                  if row['kind'] == 'lifecycle_summary' else row['data'])} for row in rows]
    return [rows, snapshots]


def lines(rows):
    return ''.join(json.dumps(row) + '\n' for row in rows)


@pytest.mark.parametrize('confirmed', [True, False])
@pytest.mark.parametrize('style', [0, 1])
def test_single_journal_replays_only_the_supplied_stream(tmp_path, style, confirmed):
    from capture_battles import replay_journal
    rows = journals(confirmed)[style]
    path = tmp_path / 'capture.jsonl'
    path.write_text(lines(rows), encoding='utf-8')
    with path.open(encoding='utf-8') as stream:
        report = replay_journal(stream)
    assert replay(path) == report
    assert (report['samples'], report['archives']) == (3, 1)
    ack, = report['recorded_terminal_acks']
    assert ack['status'] == ('confirmed' if confirmed else 'pending')
    assert ack['generation'] == 1 and ack['transport_verified_by_replay'] is False
    assert 'terminal_ack_status' not in report['last_state']['metadata']


@pytest.mark.parametrize('style', [0, 1])
@pytest.mark.parametrize('change', ['duplicate', 'mixed', 'truncated', 'ambiguous'])
def test_reject_journals_with_conflicting_envelopes_or_incomplete_end(tmp_path, style, change):
    data = journals(True)
    rows = data[style]
    if change == 'duplicate':
        rows.append(rows[-1])
    elif change == 'mixed':
        rows.insert(1, data[1 - style][1])
    elif change == 'ambiguous':
        rows[0] = {**data[0][0], **data[1][0]}
    else:
        rows.pop()
    path = tmp_path / 'capture.jsonl'
    path.write_text(lines(rows), encoding='utf-8')
    with pytest.raises(ValueError):
        replay(path)


def test_allow_legitimate_product_trailer(tmp_path):
    data = journals(True)[0]
    data.extend([dict(kind='coverage_closed', data={}), dict(kind='stopped', data={})])
    path = tmp_path / 'capture.jsonl'
    path.write_text(lines(data), encoding='utf-8')
    assert replay(path)['archives'] == 1


@pytest.mark.parametrize('field', ['header', 'observation', 'archive_ready'])
@pytest.mark.parametrize('confirmed', [True, False])
def test_reject_snapshot_summary_hidden_in_another_record(field, confirmed):
    from capture_battles import replay_journal
    rows = journals(confirmed)[1]
    row = next(row for row in rows if field in row)
    row['summary'] = dict(rows[-1]['summary'], archives=99)
    # Keep the valid final summary: the earlier, contradictory claim must fail.
    with pytest.raises(ValueError):
        replay_journal(StringIO(lines(rows)))


@pytest.mark.parametrize('primary,extra', [
    (primary, extra)
    for primary in ('header', 'observation', 'archive_ready', 'summary')
    for extra in ('header', 'observation', 'event_capture_segment', 'archive_ready', 'summary')
    if primary != extra
])
def test_snapshot_record_fields_are_exclusive_even_when_empty(primary, extra):
    from capture_battles import replay_journal
    rows = journals(True)[1]
    row = next(row for row in rows if primary in row)
    row[extra] = None
    with pytest.raises(ValueError, match='conflicting snapshot record fields'):
        replay_journal(StringIO(lines(rows)))


@pytest.mark.parametrize('confirmed', [True, False])
def test_snapshot_allows_auxiliary_fields_and_diagnostic_lines(confirmed):
    from capture_battles import replay_journal
    rows = journals(confirmed)[1]
    expected = replay_journal(StringIO(lines(rows)))
    rows[0]['connection'] = 'connected'
    observation = next(row for row in rows if 'observation' in row)
    observation['connection'] = 'connected'
    observation['retry'] = 'recorded mapping diagnostic'
    rows.insert(1, {'connection': 'connected'})
    rows.insert(-1, {'retry': 'recorded transport diagnostic'})
    rows.insert(-1, {'error': 'recorded read diagnostic'})
    assert replay_journal(StringIO(lines(rows))) == expected
