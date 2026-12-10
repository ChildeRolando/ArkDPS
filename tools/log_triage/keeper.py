"""Glue: evaluate factory rules over newly ingested records and keep matches.

Factory rules run as records are written, so a hit is copied into ``kept``
before the 30-minute raw expiry could delete it. That ordering matters: the
shipped journal deletes whole files without warning, so anything not copied at
ingest time can vanish before an agent ever sees it.

A hit immediately keeps the matching position and available neighbours. A durable
cursor fills in following context as later records arrive.
"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import db as _db
import rules as _rules


class RuleSink:
    """Callable sink for ``Tailer``: keeps every record a factory rule matches."""

    def __init__(self, database, rules, *, before=None, after=None, on_error=None):
        self.db = database
        self.rules = rules
        self.before = _db.CONTEXT_BEFORE_DEFAULT if before is None else before
        self.after = _db.CONTEXT_AFTER_DEFAULT if after is None else after
        self.on_error = on_error
        self.kept_total = 0

    def __call__(self, inserted):
        """Keep every record a rule matched, in one merged pass.

        Grouping matters: keeping record by record lets an earlier record's
        context window swallow a later rule hit, which would then be recorded as
        anonymous context. Collecting all hits first makes attribution exact.
        """
        seeds = []
        labels = {}
        for raw_id, row in inserted:
            hits = _rules.matched_rules(self.rules, row['record'])
            if not hits:
                continue
            rule = self._strongest(hits)
            seeds.append(raw_id)
            labels[raw_id] = (rule.id, '; '.join(h.note for h in hits if h.note) or None)
        try:
            kept = self.db.keep_ids(seeds, before=self.before, after=self.after, labels=labels)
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
