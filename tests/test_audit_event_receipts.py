"""Sequence-bearing replies, replayed from isolated native journal rows."""
import json
from pathlib import Path
from runpy import run_path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
audit = run_path(str(TOOLS / 'audit_capture_budget.py'))['audit']
EventReceipts = run_path(str(TOOLS / 'audit_event_receipts.py'))['EventReceipts']


def batch(a, b):
    return dict(after=a, through=b, events=[dict(sequence=s) for s in range(a + 1, b + 1)])


def observe(i, a, b, generation=1, **fields):
    return ('lifecycle_observation', dict(feed='feed', generation=generation, sequence=i, kind='preparing',
            events={**dict(sequence=b, drain=batch(a, b)), **fields}))


def reply(a, b, **fields):
    return ('native_hook_request_timing', {**dict(op='ack', outcome='success', ack_version=1,
            ack_cursor=1, ack_same_cursor=True, ack_previous=a, ack_requested=b,
            ack_returned=b, ack_reply_matches=True), **fields})


def check(*rows):
    receipts = EventReceipts()
    receipts.start_part('wpf-one-part-000001.jsonl')
    for number, (kind, data) in enumerate(rows, 2):
        receipts.ingest(kind, data, number)
    return receipts.report()


def split():
    tail = dict(version=1, after=0, window_pages=[dict(batch=batch(0, 1)), dict(batch=batch(1, 5))])
    return [observe(1, 0, 2, scope_successor_tail=tail), reply(0, 2),
            observe(2, 2, 5, generation=2, drain=None,
                    scope_successor_head=dict(version=1, after=2, observation=1)), reply(2, 5)]


def test_split_ack_and_terminal_across_parts_with_deduplicated_copies(tmp_path):
    rows = [*split(), observe(3, 5, 6, generation=2, read_after=5, terminal_tail_version=1, after={'sequence': 6}),
            reply(5, 6)]
    header = dict(kind='log_header', data=dict(source='desktop_capture', desktop_run_id='run', build={'head': 'test'}))
    for root in (tmp_path, tmp_path / 'supplement'):
        root.mkdir(exist_ok=True)
        for index, part in enumerate((rows[:1], rows[1:]), 1):
            entries = [header] + [dict(kind=k, data=d) for k, d in part]
            (root / f'wpf-one-part-{index:06}.jsonl').write_text(
                ''.join(json.dumps(row) + '\n' for row in entries), encoding='utf-8')
    assert 'event_receipts' not in audit(tmp_path)
    report = audit(tmp_path, [tmp_path / 'supplement'], event_receipts=True)['event_receipts']
    assert report['status'] == 'observed_prefix_confirmed'
    assert report['through'] == report['confirmed_through'] == 6
    assert report['by_source'] == {'drain': 3, 'successor_head': 3}
    assert report['replies'] == report['batches'] == 3
    old, new = report['generations']
    assert old['last_reply'] == '2:2' and old['covered_through'] == new['after'] == 2
    assert new['first_batch'] == '2:3' and new['covered_through'] == 6
    assert new['terminal_tail'] == dict(where='2:5', through=6)
    (tmp_path / 'wpf-one-part-000002.jsonl').write_text('\n', encoding='utf-8')
    assert audit(tmp_path, event_receipts=True)['event_receipts']['status'] == 'incomplete'


def decision(confirmed=True, **fields):
    return ('terminal_ack_decision', {**dict(version=1, feed='feed', generation=1,
            observation=2, through=3, confirmed=confirmed), **fields})


def test_zero_length_tail_needs_a_local_decision_but_no_second_reply():
    prefix = (observe(1, 0, 3), reply(0, 3),
              observe(2, 3, 3, read_after=3, terminal_tail_version=1, after={'sequence': 3}))
    assert check(*prefix)['terminal_review'] == [1]
    report = check(*prefix, decision())
    assert report['status'] == 'observed_prefix_confirmed'
    assert report['terminal_review'] == [] and report['replies'] == 1
    assert report['generations'][0]['terminal_confirmed'] is True
    for fields in ({'version': True}, {'feed': 'other'}, {'generation': 2},
                   {'observation': 1}, {'through': 2}, {'confirmed': 1}):
        assert check(*prefix, decision(**fields))['status'] == 'incomplete'
    assert check(*prefix, decision(), decision())['status'] == 'incomplete'
    assert 'advance_after_terminal' in check(*prefix, decision(), observe(3, 3, 4), reply(3, 4))['issues']


def test_local_decision_never_substitutes_for_a_producer_receipt():
    records = (observe(1, 0, 1), reply(0, 1),
               observe(2, 1, 3, terminal_tail_version=1, read_after=1, after={'sequence': 3}))
    false_success = check(*records, decision(), reply(1, 3))
    assert 'missing_terminal_reply' in false_success['issues']
    assert false_success['terminal_review'] == [1]
    assert check(*records, decision(False))['terminal_review'] == [1]
    report = check(*records, decision(False), reply(1, 3), decision())
    assert report['status'] == 'observed_prefix_confirmed' and report['terminal_review'] == []
    assert report['generations'][0]['terminal_decisions'] == 2


def test_cached_round_prefix_only_counts_new_events():
    drain = dict(batch(5, 5), autochess_round_start_events_complete=True,
                 autochess_round_start_events=batch(1, 5)['events'])
    result = check(observe(1, 0, 3), reply(0, 3), observe(2, 3, 5, generation=2, drain=drain),
                   reply(3, 5), observe(3, 5, 5, generation=2))
    assert result['status'] == 'observed_prefix_confirmed'
    assert result['by_source'] == {'drain': 3, 'autochess_round_start_events': 2}
    drain['autochess_round_start_events'][2]['sequence'] = 3
    assert check(observe(1, 0, 3), reply(0, 3), observe(2, 3, 5, generation=2, drain=drain),
                 reply(3, 5))['status'] == 'incomplete'


def test_cumulative_retry_matches_the_new_prefix_once():
    retry = reply(0, 2, outcome='retry', ack_returned=None, ack_reply_matches=False)
    result = check(observe(1, 0, 2), retry, observe(2, 2, 4), reply(0, 4))
    assert result['status'] == 'observed_prefix_confirmed'
    assert result['retries'] == result['replies'] == result['generations'][0]['cumulative'] == 1
    assert result['confirmed_through'] == 4
    assert check(observe(1, 0, 2), retry)['issues']['unconfirmed_batches'] == 1
    assert check(observe(1, 0, 2), retry, reply(0, 2))['status'] == 'observed_prefix_confirmed'


@pytest.mark.parametrize('overrides', [
    dict(ack_previous=1), dict(ack_previous=True), dict(ack_requested=3), dict(ack_requested=None),
    dict(ack_cursor=2), dict(ack_returned=3), dict(ack_returned=True), dict(ack_reply_matches=False),
    dict(ack_same_cursor=False), dict(ack_same_cursor=1), dict(ack_version=True), dict(ack_version=2),
    dict(outcome='binding_error'), dict(outcome='retry'), dict(ack_requested=2**53),
])
def test_bad_or_replaced_receipt_is_not_confirmed(overrides):
    result = check(observe(1, 0, 2), reply(0, 2), observe(2, 2, 4), reply(2, 4, **overrides))
    assert result['status'] == 'incomplete' and result['confirmed_through'] == 2


def test_old_timing_is_not_a_sequenced_reply():
    result = check(observe(1, 0, 2), ('native_hook_request_timing', dict(op='ack', outcome='success')))
    assert result['unsequenced'] == 1 and result['confirmed_through'] == 0
    assert result['status'] == 'incomplete'


@pytest.mark.parametrize('fault', ['drop', 'duplicate', 'gap', 'wrong_content', 'head_ref', 'new_feed',
                                    'part_gap', 'missing_sequence', 'bad_sequence', 'bad_page', 'empty',
                                    'segment', 'bad_terminal', 'early', 'late'])
def test_ambiguous_stream_is_incomplete(fault):
    rows = split()
    if fault == 'drop':
        rows = rows[:2]
    if fault == 'duplicate':
        rows.append(rows[-1])
    if fault == 'gap':
        rows[2][1]['sequence'] += 1
    if fault == 'wrong_content':
        rows[0][1]['events']['drain']['events'][1]['kind'] = 'other'
    if fault == 'head_ref':
        rows[2][1]['events']['scope_successor_head']['observation'] = 7
    if fault == 'new_feed':
        rows[2][1]['feed'] = 'replacement'
    if fault == 'part_gap':
        rec = EventReceipts()
        rec.start_part('wpf-a-part-000002.jsonl')
        for i, row in enumerate(rows):
            rec.ingest(*row, i + 2)
        assert rec.report()['status'] == 'incomplete'
        return
    if fault == 'missing_sequence':
        del rows[0][1]['events']['sequence']
    if fault == 'bad_sequence':
        rows[0][1]['events']['drain']['events'][0]['sequence'] = True
    if fault == 'bad_page':
        rows[0][1]['events']['scope_successor_tail']['window_pages'][1]['batch']['after'] = 2
    if fault == 'empty':
        rows = []
    if fault == 'segment':
        rows.append(('event_capture_segment', {}))
    if fault == 'bad_terminal':
        rows.append(observe(3, 5, 5, generation=2, terminal_tail_version=1, read_after=5, after={'sequence': 4}))
    if fault == 'early':
        rows[0:2] = rows[0:2][::-1]
    if fault == 'late':
        rows[1:3] = rows[1:3][::-1]
    assert check(*rows)['status'] == 'incomplete'


def frida(end, **changes):
    return ('native_pc_request_timing', {**dict(op='ack', outcome='success', error_type=None,
        acknowledgement='confirmed', ack_sequence=end), **changes})


def test_frida_order_matches_without_inventing_cursor_or_terminal_receipt():
    batch_rows = [observe(1, 0, 1), frida(1), observe(2, 1, 3, read_after=1,
        terminal_tail_version=1, after={'sequence': 3}), frida(3)]
    result = check(*batch_rows)
    assert result['frida_ordered']['terminal_review'] == [1]
    result = check(*batch_rows, decision())
    assert result['frida_ordered'] == dict(status='matched', rows=2, replies=2,
        matched_through=3, cursor_verified=False, terminal_review=[])
    assert result['status'] == 'incomplete' and result['terminal_review'] == [1]
    assert result['replies'] == result['confirmed_through'] == 0
    assert result['issues']['frida_ack_cursor_not_recorded'] == 2


@pytest.mark.parametrize('change', [
    dict(acknowledgement='unknown'), dict(acknowledgement='rejected'), dict(acknowledgement=None),
    dict(ack_sequence=True), dict(ack_sequence=2), dict(ack_sequence=None), dict(ack_returned=1),
    dict(error_type='RuntimeError'), dict(outcome='error')])
def test_frida_requires_unambiguous_success_matching_observed_sequence(change):
    result = check(observe(1, 0, 1), frida(1, **change))
    assert result['frida_ordered']['status'] == 'incomplete'
    assert result['frida_ordered']['replies'] == 0


def test_frida_sequence_rejects_ambiguous_owner_and_late_missing_or_duplicate_replies():
    first = observe(1, 0, 1)
    last = observe(2, 1, 3, read_after=1, terminal_tail_version=1, after={'sequence': 3})
    owner = dict(pid=7, process_created_filetime=1000, queue_epoch=1)
    for rows in ([first, frida(1), last], [first, last, frida(3)], [first, frida(1), frida(1)],
                 [first, frida(1), last, decision(), frida(3)], [first, frida(1), last, reply(1, 3)],
                 [first, reply(0, 1), last, frida(3)], [first, frida(1), ('observer_ready', {}), last, frida(3)],
                 [first, frida(1), ('event_capture_segment', {}), last, frida(3)],
                 [('native_source_diagnostics', owner), first, frida(1),
                  ('native_source_diagnostics', dict(owner, queue_epoch=2)), last, frida(3)]):
        result = check(*rows)
        assert result['frida_ordered']['status'] == result['status'] == 'incomplete'
