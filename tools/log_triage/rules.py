"""Factory rules for selecting log records worth keeping.

A rule is a small declarative object so it can live in JSON and be edited
without touching code:

    {"id": "gap", "kind": "lifecycle_observation", "where": {"kind": "gap"}, "note": "..."}

``where`` matches dotted field paths. ``cmp`` selects the comparison:

    eq      value equals the literal (default)
    in      literal list contains the value
    contains  value (a string) contains the literal
    re      value matches the literal regex
    exists  value is present and not None
    absent  value is missing or None

Path segments that are all digits index a list:
``events.drain.events.0.kind``.

The rules here are the signatures confirmed by the disconnect investigation on
real captures. A rule matching a record means "keep this"; it never means "this
is definitely a bug".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from fps import RULE_ID as LOW_FPS_RULE

DEFAULT_RULES_PATH = Path(__file__).resolve().parent / 'rules.json'

_MISSING = object()


def _walk(record, path):
    value = record
    for segment in path.split('.'):
        if value is _MISSING or value is None:
            return _MISSING
        if isinstance(value, dict):
            value = value.get(segment, _MISSING)
        elif isinstance(value, list) and segment.isdigit():
            index = int(segment)
            value = value[index] if index < len(value) else _MISSING
        else:
            return _MISSING
    return value


def _compare(actual, cmp, expected):
    if cmp == 'exists':
        return actual is not _MISSING and actual is not None
    if cmp == 'absent':
        return actual is _MISSING or actual is None
    if actual is _MISSING or actual is None:
        return False
    if cmp == 'eq':
        return actual == expected
    if cmp == 'in':
        return actual in expected
    if cmp == 'contains':
        return isinstance(actual, str) and str(expected) in actual
    if cmp == 're':
        return isinstance(actual, str) and re.search(str(expected), actual) is not None
    raise ValueError('unknown comparison: %r' % (cmp,))


class Rule:
    __slots__ = ('id', 'kind', 'where', 'note', 'severity', 'enabled', 'detector')

    def __init__(self, source):
        self.id = source['id']
        self.kind = source.get('kind')
        self.note = source.get('note', '')
        self.severity = source.get('severity', 'signal')
        self.enabled = source.get('enabled', True)
        self.detector = source.get('detector')
        if self.detector is not None and (self.detector != LOW_FPS_RULE or self.id != LOW_FPS_RULE
                                          or self.kind != 'game_fps'):
            raise ValueError('invalid rule detector: %r' % (self.detector,))
        self.where = []
        for item in source.get('where', []):
            cmp = item.get('cmp', 'eq')
            if cmp not in ('eq', 'in', 'contains', 're', 'exists', 'absent'):
                raise ValueError('rule %s: unknown cmp %r' % (self.id, cmp))
            self.where.append((item['path'], cmp, item.get('value')))

    def matches(self, record):
        if not self.enabled:
            return False
        if self.kind is not None and record.get('kind') != self.kind:
            return False
        for path, cmp, expected in self.where:
            if not _compare(_walk(record, path), cmp, expected):
                return False
        return True

    def describe(self):
        return {'id': self.id, 'kind': self.kind, 'note': self.note,
                'severity': self.severity, 'enabled': self.enabled}


def load_rules(path=None):
    path = Path(path) if path is not None else DEFAULT_RULES_PATH
    data = json.loads(path.read_text(encoding='utf-8'))
    rules = [Rule(item) for item in data.get('rules', [])]
    seen = set()
    for rule in rules:
        if rule.id in seen:
            raise ValueError('duplicate rule id: %s' % rule.id)
        seen.add(rule.id)
    return rules


def matched_rules(rules, record):
    return [rule for rule in rules if rule.detector is None and rule.matches(record)]
