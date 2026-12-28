"""Single-file dispatch for the package worker, including delayed archives."""
import json
from io import StringIO

import pytest

from capture_battles import replay
from test_replay_terminal_outcome import successor_scenario


@pytest.mark.parametrize('version', [None, True, 2.0, 0, 3, '1'])
def test_invalid_publication_version_cannot_select_compatibility(version):
    from capture_battles import ProductReplay
    with pytest.raises(ValueError, match='unsupported publication version'):
        ProductReplay().ingest(dict(kind='lifecycle_header', data={'feed': 'fixture', 'publication_version': version}))


def test_old_live_rate_windows_do_not_relax_any_ledger_or_archive_check():
    from capture_battles import _published_statistics, _same_statistics
    row = dict(observed_damage=12, short_damage_window=[7, 9], recent_damage_window=None)
    now = dict(atomic_hp_settlement_version=8, rows={'owner': row})
    old = dict(now, rows={'owner': dict(observed_damage=12, recent_damage_window=None)})
    assert _published_statistics(now, old, 1)
    assert not _published_statistics(now, old, 2)
    assert not _same_statistics(now, old)
    for change in [dict(short_damage_window=[8, 9]), dict(observed_damage=13), dict(recent_damage_window=[7, 9])]:
        wrong = dict(old, rows={'owner': dict(old['rows']['owner'], **change)})
        assert not _published_statistics(now, wrong, 1)
        assert not _published_statistics(now, wrong, 2)
    assert now['rows']['owner']['short_damage_window'] == [7, 9]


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


def repeated_field(row, field, first):
    # Build the original JSON text: a dict would erase the duplicate under test.
    return '{' + ','.join(json.dumps(key) + ':' + json.dumps(value)
                          for key, value in [(field, first), *row.items()]) + '}\n'


@pytest.mark.parametrize('style', [0, 1])
@pytest.mark.parametrize('bad_first', [True, False])
def test_single_file_rejects_conflicting_summary_keys(tmp_path, style, bad_first):
    rows = journals(True)[style]
    field = 'data' if style == 0 else 'summary'
    good = rows[-1][field]
    bad = dict(good, state='invalid') if style == 0 else dict(good, archives=99)
    row = dict(rows[-1], **{field: good if bad_first else bad})
    text = lines(rows[:-1]) + repeated_field(row, field, bad if bad_first else good)
    path = tmp_path / 'capture.jsonl'
    path.write_text(text, encoding='utf-8')
    with pytest.raises(ValueError, match='duplicate JSON field'):
        replay(path)


@pytest.mark.parametrize('style', [0, 1])
@pytest.mark.parametrize('kind', ['header', 'observation', 'archive_ready', 'summary'])
def test_single_journal_rejects_equal_duplicate_record_fields(style, kind):
    from capture_battles import replay_journal
    rows = journals(True)[style]
    product_kind = dict(header='lifecycle_header', observation='lifecycle_observation',
                        archive_ready='archive_ready', summary='lifecycle_summary')[kind]
    index = next(i for i, row in enumerate(rows)
                 if (row['kind'] == product_kind if style == 0 else kind in row))
    field = 'data' if style == 0 else kind
    text = (lines(rows[:index]) + repeated_field(rows[index], field, rows[index][field])
            + lines(rows[index + 1:]))
    with pytest.raises(ValueError, match='duplicate JSON field'):
        replay_journal(StringIO(text))


@pytest.mark.parametrize('style', [0, 1])
@pytest.mark.parametrize('escaped', [True, False])
def test_single_journal_rejects_nested_duplicate_summary_fields(style, escaped):
    from capture_battles import replay_journal
    rows = journals(True)[style]
    field = 'data' if style == 0 else 'summary'
    nested = 'state' if style == 0 else 'archives'
    raw = repeated_field(rows[-1][field], nested, 'invalid' if style == 0 else 99).strip()
    if escaped:
        raw = raw.replace(json.dumps(nested), '"\\u%04x%s"' % (ord(nested[0]), nested[1:]), 1)
    summary = '{' + ','.join(json.dumps(key) + ':' + (raw if key == field else json.dumps(value))
                             for key, value in rows[-1].items()) + '}\n'
    with pytest.raises(ValueError, match='duplicate JSON field'):
        replay_journal(StringIO(lines(rows[:-1]) + summary))


@pytest.mark.parametrize('style', [0, 1])
def test_single_journal_rejects_duplicates_in_diagnostics_or_trailer(style):
    from capture_battles import replay_journal
    rows = journals(True)[style]
    if style == 0:
        text = lines(rows) + repeated_field(dict(kind='stopped', data={}), 'kind', 'coverage_closed')
    else:
        text = lines(rows[:-1]) + '{"retry":"first","retry":"second"}\n' + lines(rows[-1:])
    with pytest.raises(ValueError, match='duplicate JSON field'):
        replay_journal(StringIO(text))


def test_retained_segment_rejects_duplicate_fields(tmp_path):
    path = tmp_path / ('wpf-20261213-000000-000000-' + '0' * 32 + '-part-000002.jsonl')
    row = dict(kind='stopped', data={})
    path.write_text(lines([row]), encoding='utf-8')
    assert replay(path)['coverage'] == 'retained_only'
    path.write_text(repeated_field(row, 'kind', 'coverage_closed'), encoding='utf-8')
    with pytest.raises(ValueError, match='duplicate JSON field'):
        replay(path)
