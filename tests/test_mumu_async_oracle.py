"""Check complete, ordered, self-owned batches without a runtime or device."""
import json

import pytest

from mumu_async.oracle import validate


def batch(first=0, count=1):
    # Simulate the individual C operations using a mutable pair and a call
    # stack. The oracle instead derives the exact edges from closed formulas.
    records, stack = [], []
    calls = total = 0

    def enter(kind, *args):
        nonlocal calls
        calls += 1
        stack.append((kind, calls, stack[-1][1] if stack else 0))
        records.append([len(records) + 1, kind, 0, calls, stack[-1][2], len(stack), *args])

    def leave(*values):
        kind, call, parent = stack.pop()
        records.append([len(records) + 1, kind, 1, call, parent, len(stack) + 1, *values])

    pair = [0, 0]
    for n in range(first, first + count):
        args = list(range(n, n + 12))
        enter(1, *args)
        weighted = sum(i * value for i, value in enumerate(args, 1))
        leave(weighted)
        enter(2, n)
        quad = args[:4]
        leave(*quad)
        a, b = n + .25, 1.5
        enter(3, int(4 * a), int(4 * b))
        fp = 2 * a + b
        leave(int(4 * fp))
        pair[:] = [n + 31, n + 32]
        enter(4, n, *pair)
        enter(5, n, *pair)
        pair[1] += 1
        child = n + sum(pair)
        leave(child, *pair)
        leave(child + 1, *pair)
        pair[:] = [(1 << 64) - 1] * 2
        total += weighted + sum(quad) + int(fp) + child + 1
    return records, first, count, total % (1 << 64)


@pytest.mark.parametrize('first,count', [(17, 0), (0, 1), (1, 3), (0xfffffffe, 257)])
def test_independent_batches_match_fixture(first, count):
    data = batch(first, count)
    original = json.dumps(data)
    for _ in range(2):
        stats = validate(*data)
        assert json.loads(json.dumps(stats)) == dict(first=first, count=count, calls=count * 5,
                                                   records=count * 10, last_ticket=count * 10, total=data[-1])
        assert json.dumps(data) == original


@pytest.mark.parametrize('edge', range(10))
def test_missing_or_duplicate_edge_cannot_be_hidden_by_total(edge):
    records, *args = batch(17, 2)
    with pytest.raises(ValueError):
        validate(records[:edge] + records[edge + 1:], *args)
    with pytest.raises(ValueError):
        validate(records[:edge + 1] + records[edge:], *args)
    records[edge] = records[edge + 1].copy()
    records[edge][0] = edge + 1
    with pytest.raises(ValueError):
        validate(records, *args)


@pytest.mark.parametrize('edge', range(10))
def test_every_header_and_value_is_checked_even_on_last_iteration(edge):
    records, *args = batch(23, 2)
    row = records[10 + edge]
    for column in range(len(row)):
        row[column] += 1
        with pytest.raises(ValueError, match=f'edge {11 + edge} '):
            validate(records, *args)
        row[column] -= 1


@pytest.mark.parametrize('left,right', [(0, 2), (6, 7), (8, 9), (9, 10)])
def test_bad_order_even_when_tickets_are_contiguous(left, right):
    records, *args = batch(0, 2)
    records[left][1:], records[right][1:] = records[right][1:], records[left][1:]
    with pytest.raises(ValueError):
        validate(records, *args)


def test_child_cannot_be_reparented_to_a_closed_invocation():
    records, *args = batch(0, 2)
    for edge in (17, 18):
        records[edge][4] = records[6][3]
    with pytest.raises(ValueError, match='parent'):
        validate(records, *args)


@pytest.mark.parametrize('stale', [[31, 33], [32, 33], [(1 << 64) - 1] * 2])
def test_reject_exit_next_iteration_or_poison_in_entry_snapshot(stale):
    records, *args = batch(0, 2)
    records[6][-2:] = stale
    with pytest.raises(ValueError, match='edge 7'):
        validate(records, *args)


@pytest.mark.parametrize('edge,column', [(0, 14), (10, 6), (13, 9), (15, 6), (19, 6)])
def test_reject_narrowed_stack_register_and_return_values(edge, column):
    records, *args = batch(0xffffffff, 2)
    assert records[edge][column] >> 32
    records[edge][column] &= 0xffffffff
    with pytest.raises(ValueError):
        validate(records, *args)


def test_final_ticket_does_not_prove_parent_return_or_batch_total():
    records, first, count, total = batch(1, 3)
    assert total == 2457
    with pytest.raises(ValueError, match='total'):
        validate(records, first, count, total + 1)
    records[-1][6:] = records[-2][6:]
    with pytest.raises(ValueError, match='edge 30'):
        validate(records, first, count, total)


def test_no_extra_or_missing_return_fields_even_when_total_matches():
    records, *args = batch()
    records[-1].append(0)
    with pytest.raises(ValueError):
        validate(records, *args)
    del records[-1][-2:]
    with pytest.raises(ValueError):
        validate(records, *args)


def test_empty_batch_cannot_acknowledge_a_previous_call():
    records, _, _, total = batch()
    with pytest.raises(ValueError):
        validate(records, 0, 0, 0)
    with pytest.raises(ValueError):
        validate([], 0, 0, total)


@pytest.mark.parametrize('field,bad', [(0, None), (0, {}), (1, False), (1, -1), (1, 1 << 32),
                                       (2, True), (2, -1), (2, 1 << 32), (3, 645.), (3, 645 + (1 << 64))])
def test_strict_batch_types_and_ranges(field, bad):
    data = list(batch())
    data[field] = bad
    with pytest.raises(ValueError):
        validate(*data)


@pytest.mark.parametrize('bad', [None, {}, (), [], [1], True, 1., '1'])
def test_invalid_row_or_noninteger_ticket(bad):
    records, *args = batch()
    if isinstance(bad, (bool, float, str)):
        records[0][0] = bad
    else:
        records[0] = bad
    with pytest.raises(ValueError):
        validate(records, *args)
