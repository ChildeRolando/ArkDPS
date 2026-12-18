"""Audit C8 release totals and compare retained observations to their own receipts.

These samples are capped and selected by the producer. They can describe an
amount change between observed endpoints, not the cause or a payable amount.
"""
from collections import Counter, defaultdict
from math import isfinite


_ACCUMULATOR = {
    'unit_before': 'unit_input', 'unit_after': 'unit_output',
    'apply_entry': 'apply_entry_bits', 'apply_leave': 'apply_return_bits',
    'unit_entry': 'unit_entry_bits', 'unit_leave': 'unit_return_bits',
}


def _finite(value):
    return type(value) is int or type(value) is float and isfinite(value)


def _matches(value, expected):
    if type(expected) in (float, int):
        return _finite(value) and value == expected
    return type(value) is type(expected) and value == expected


def _conflicts(hit, fact, note, indices):
    # Missing fields in older observations supply no comparison. Type
    # matters for identities and cursors, e.g. True must not match UID 1.
    expected = dict(frame=hit['frame'], source_instance_uid=hit.get('source_instance_uid'),
                    first_debit=indices[0], last_debit=indices[1])
    match = (fact.get('nominal') or {}).get('match')
    if match:
        expected['formula_bound'] = True
        if 'unit_return_at' in match:
            expected['unit_return_at'] = match['unit_return_at']
        for key, raw in (('formula', 'formula_bits'), ('apply_amount', 'return_bits')):
            if key in note and not _matches(note[key], int(match[raw]) / 2**32):
                yield key
    for key, value in expected.items():
        if key in note and (type(note[key]) is not type(value) or note[key] != value):
            yield key
    if 'game_time' in note and not _matches(note['game_time'], hit['game_time']):
        yield 'game_time'
    accumulator = fact.get('hit_accumulator')
    if accumulator:
        for field, canonical in _ACCUMULATOR.items():
            if field in note and not _matches(note[field], accumulator[canonical]):
                yield field


def _changes(note, paired):
    # Only use Unit amounts that are also present on the actual transaction.
    # The diagnostic formula and Apply return remain observations, even if
    # the producer reported a match. Equal endpoints say nothing in between.
    if not paired or note.get('formula_bound') is not True:
        return None
    amounts = [note.get(k) for k in ('formula', 'unit_before', 'unit_after', 'apply_amount')]
    if not all(_finite(v) and v >= 0 for v in amounts):
        return None
    return [k for k, before, after in zip(
        ('before_unit', 'inside_unit', 'after_unit'), amounts, amounts[1:]) if before != after]


class NominalBounds:
    """Intersect release counts without allocating a reason to an individual hit."""

    _FIELDS = ('unit_changed', 'unit_equal', 'unit_missing', 'effective_known',
               'positive_hp_zero_shield', 'output_equals_hp', 'output_above_hp')

    def __init__(self):
        self.pending = Counter()
        self.observed = Counter()
        self.lower = defaultdict(Counter)
        self.upper = defaultdict(Counter)
        self.batches = self.mixed = 0

    def observe(self, accumulator, hp):
        # Only called for a counted original with no nominal receipt.
        counts = self.pending
        counts['hits'] += 1
        if accumulator is None:
            counts['unit_missing'] += 1
            return
        output = accumulator['unit_output']
        counts['unit_equal' if accumulator['unit_input'] == output else 'unit_changed'] += 1
        if hp is not None:
            counts['effective_known'] += 1
            if hp > 0 and accumulator['apply_return_bits'] == '0':
                counts['positive_hp_zero_shield'] += 1
                counts['output_equals_hp'] += int(output == hp)
                counts['output_above_hp'] += int(output > hp)

    def close(self, causes):
        n = self.pending['hits']
        if sum(causes.values()) != n:
            raise ValueError('nominal counts outside release')
        if not n:
            return
        self.batches += 1
        self.mixed += int(len(causes) > 1)
        self.observed.update(self.pending)
        for cause, k in causes.items():
            # Of the k hits with this reason, at most n - m can lack
            # a property seen m times. Each interval stands on its own.
            for field in self._FIELDS:
                m = self.pending[field]
                self.lower[cause][field] += max(0, k + m - n)
                self.upper[cause][field] += min(k, m)
        self.pending.clear()

    def report(self):
        bounds = {cause: {field: [low[field], self.upper[cause][field]] for field in self._FIELDS}
                  for cause, low in sorted(self.lower.items())}
        counts = {k: self.observed[k] for k in ('hits', *self._FIELDS)}
        return dict(batches=self.batches, mixed_batches=self.mixed, observed=counts, by_cause=bounds)


class ObservationAudit:
    def __init__(self):
        self.pairs = self.conflicts = self.incomplete = 0
        self.nominal = defaultdict(Counter)
        self.examples = []

    def add(self, hit, fact, note, indices):
        accumulator = fact.get('hit_accumulator')
        mismatch = list(_conflicts(hit, fact, note, indices))
        paired = accumulator is not None and all(k in note for k in _ACCUMULATOR)
        if mismatch:
            self.conflicts += 1
        elif paired:
            self.pairs += 1
        else:
            self.incomplete += 1
        cause = (note.get('gaps') or {}).get('nominal')
        if cause:
            group = self.nominal[cause]
            group['sampled'] += 1
            if mismatch:
                group['conflicts'] += 1
            else:
                edges = _changes(note, paired)
                if edges is None:
                    group['insufficient'] += 1
                else:
                    group['compared'] += 1
                    group.update(edges or ['same_endpoints'])
        if mismatch and len(self.examples) < 32:
            self.examples.append(dict(sequence=hit['sequence'], commit=note['commit_sequence'],
                                      fields=mismatch))
        return not mismatch

    def report(self, reasons):
        nominal = {}
        for key, total in sorted(reasons.items()):
            axis, _, cause = key.partition('.')
            if axis == 'nominal':
                seen = self.nominal.get(cause, {})
                sampled = seen.get('sampled', 0)
                nominal[cause] = dict(seen, total=total, sampled=sampled, unsampled=total - sampled)
        return dict(matched_accumulators=self.pairs, incomplete=self.incomplete, conflicts=self.conflicts,
                    examples=list(self.examples), nominal=nominal)
