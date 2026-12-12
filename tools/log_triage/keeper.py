"""Glue: evaluate factory rules over newly ingested records and keep matches.

Factory rules run as records are written, so a hit is copied into ``kept``
before the 30-minute raw expiry could delete it. That ordering matters: the
shipped journal deletes whole files without warning, so anything not copied at
ingest time can vanish before an agent ever sees it.

A hit immediately keeps the matching position and available neighbours. A durable
cursor fills in following context as later records arrive.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import db as _db
import rules as _rules
import fps


class RuleSink:
    """Callable sink for ``Tailer``: keeps every record a factory rule matches."""

    def __init__(self, database, rules, *, before=None, after=None, on_error=None):
        self.db = database
        self.rules = rules
        self.before = _db.CONTEXT_BEFORE_DEFAULT if before is None else before
        self.after = _db.CONTEXT_AFTER_DEFAULT if after is None else after
        self.on_error = on_error
        self.kept_total = 0
        self.fps_rule = next((r for r in rules if r.enabled and r.detector == fps.RULE_ID), None)

    def __call__(self, inserted):
        """Keep every record a rule matched, in one merged pass.

        Grouping matters: keeping record by record lets an earlier record's
        context window swallow a later rule hit, which would then be recorded as
        anonymous context. Collecting all hits first makes attribution exact.
        """
        seeds = []
        labels = {}
        fps_hits = {}
        fps_states = {}
        for raw_id, row in inserted:
            data = row['record'].get('data')
            if not isinstance(data, dict):
                data = {}
            if row['kind'] == 'log_header':
                self.remember_header(row)
            if row['kind'] == 'game_fps' and self.fps_rule:
                source = row['part'].rpartition('/')[0]
                state_key = 'fps_cursor:' + source + '/' + row['run']
                if state_key not in fps_states:
                    fps_states[state_key] = json.loads(self.db._get_state(state_key, '{}'))
                reason = fps.advance(fps_states[state_key], data,
                                     part=row['part'], line_no=row['line_no'])
                if reason and self.fps_rule.matches(row['record']):
                    scale = '单窗口低于 30 FPS' if reason == 'severe' else '连续窗口低于 45 FPS'
                    fps_hits[raw_id] = (fps.RULE_ID, self.fps_rule.note + ' ' + scale)

            hits = _rules.matched_rules(self.rules, row['record'])
            if not hits:
                continue
            rule = self._strongest(hits)
            seeds.append(raw_id)
            labels[raw_id] = (rule.id, '; '.join(h.note for h in hits if h.note) or None)
        try:
            kept = self.db.keep_ids(seeds, before=self.before, after=self.after, labels=labels)
            if fps_hits:
                kept += self.db.keep_ids(fps_hits, before=fps.CONTEXT_ROWS,
                                         after=fps.CONTEXT_ROWS, labels=fps_hits)
                for raw_id in fps_hits:
                    self.db.keep_fps_context(raw_id)
            for key, state in fps_states.items():
                self.db._set_state(key, json.dumps(state, separators=(',', ':')))
            # A tailer batch is one part. Other callers can pass several streams.
            for run, part in {(row['run'], row['part']) for _, row in inserted}:
                kept += self.db.extend_context(run, part)
        except Exception as exc:
            self._report(exc)
            raise  # Roll back ingestion so this position can be retried.
        if kept:
            self.db.bump('kept_records', kept)
        self.kept_total += kept
        return kept

    def remember_header(self, row):
        if self.fps_rule:
            self.db.remember_header(row)

    def refresh_fps_context(self):
        if self.fps_rule is None:
            return 0
        kept = self.db.refresh_fps_context()
        self.kept_total += kept
        return kept

    @staticmethod
    def _strongest(hits):
        """Prefer a root-cause rule when several matched the same record."""
        for candidate in hits:
            if candidate.severity == 'root-cause':
                return candidate
        return hits[0]

    def _report(self, exc):
        if self.on_error is not None:
            try:
                self.on_error(exc)
                return
            except Exception:
                pass
        print('rules: %s: %s' % (type(exc).__name__, exc), flush=True)
