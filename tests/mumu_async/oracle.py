"""Exact edge oracle for the self-owned arithmetic batch in fixture.c."""

_U64 = (1 << 64) - 1
_HEADER = ('ticket', 'kind', 'phase', 'id', 'parent', 'depth')


def _iteration(n, base):
    # Derive identities from the iteration, never from a potentially corrupt
    # entry. Each edge includes its own copy of the transient pair.
    args, quad, fp, parent, child = range(base + 1, base + 6)
    yield [1, 0, args, 0, 1, *range(n, n + 12)]
    yield [1, 1, args, 0, 1, 78 * n + 572]
    yield [2, 0, quad, 0, 1, n]
    yield [2, 1, quad, 0, 1, n, n + 1, n + 2, n + 3]
    yield [3, 0, fp, 0, 1, 4 * n + 1, 6]
    yield [3, 1, fp, 0, 1, 8 * n + 8]
    yield [4, 0, parent, 0, 1, n, n + 31, n + 32]
    yield [5, 0, child, parent, 2, n, n + 31, n + 32]
    yield [5, 1, child, parent, 2, 3 * n + 64, n + 31, n + 33]
    yield [4, 1, parent, 0, 1, 3 * n + 65, n + 31, n + 33]


def validate(records, first, count, total):
    """Validate exactly one complete batch, returning JSON-compatible counts."""
    for name, value, bits in (('first', first, 32), ('count', count, 32), ('total', total, 64)):
        if type(value) is not int or not 0 <= value < (1 << bits):
            raise ValueError(f'{name} must be a uint{bits}')
    if type(records) is not list or len(records) != 10 * count:
        raise ValueError(f'expected exactly {10 * count} edge records')
    ticket = 0
    for i in range(count):
        for fields in _iteration(first + i, 5 * i):
            ticket += 1
            record = records[ticket - 1]
            if type(record) is not list or len(record) != len(fields) + 1:
                raise ValueError(f'edge {ticket} must have {len(fields) + 1} integers')
            for j, expected in enumerate([ticket, *fields]):
                actual = record[j]
                if type(actual) is not int or actual != expected:
                    field = _HEADER[j] if j < len(_HEADER) else f'values[{j - len(_HEADER)}]'
                    raise ValueError(f'edge {ticket} {field} must equal {expected}')

    # Check the function return independently of the recorded return edges.
    sum_n = count * first + count * (count - 1) // 2
    expected_total = (87 * sum_n + 645 * count) & _U64
    if total != expected_total:
        raise ValueError(f'batch total must equal {expected_total}')
    return dict(first=first, count=count, calls=5 * count, records=len(records),
                last_ticket=ticket, total=total)
