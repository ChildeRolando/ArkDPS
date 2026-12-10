"""Glue: evaluate factory rules over newly ingested records and keep matches.

Factory rules run as records are written, so a hit is copied into ``kept``
before the 30-minute raw expiry could delete it. That ordering matters: the
shipped journal deletes whole files without warning, so anything not copied at
ingest time can vanish before an agent ever sees it.

A hit keeps the matching record plus a window of raw rows around it. The window
is copied at the same moment for the same reason.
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
        self.pending = []
        self.kept_total = 0
        self._last_seed = {}

    def __call__(self, inserted):
        """Keep every record a rule matched, in one merged pass.

        Grouping matters: keeping record by record lets an earlier record's
        context window swallow a later rule hit, which would then be recorded as
        anonymous context. Collecting all hits first makes attribution exact.
        """
        seeds = []
        labels = {}
        by_window = {}
        for raw_id, row in inserted:
            hits = _rules.matched_rules(self.rules, row['record'])
            if not hits:
                continue
            rule = self._strongest(hits)
            stamp = row.get('log_time')
            cluster = rule.cluster_seconds
            if cluster and stamp is not None:
                previous = self._last_seed.get(rule.id)
                if previous is not None and 0 <= stamp - previous < cluster:
                    # Part of the episode already seeded a moment ago. It is
                    # inside that seed's context window, so it is kept as
                    # context without becoming a second event group.
                    continue
                self._last_seed[rule.id] = stamp
            seeds.append(raw_id)
            before = self.before if rule.before is None else int(rule.before)
            after = self.after if rule.after is None else int(rule.after)
            by_window.setdefault((before, after), []).append(raw_id)
            labels[raw_id] = (rule.id, '; '.join(h.note for h in hits if h.note) or None)
        if not seeds:
            return 0
        self.db.bump('errors_found', len(seeds))
        kept = 0
        try:
            # Rules may carry their own context size. Each group is one merged
            # pass, so a run of low-FPS seconds becomes one episode instead of
            # one copy per second.
            for (before, after), group in by_window.items():
                kept += self.db.keep_ids(group, before=before, after=after,
                                         labels=labels)
        except Exception as exc:
            self._report(exc)
            return 0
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

    def tick(self):
        """Called after each poll; nothing to flush, kept rows are committed."""
        return None

    def _report(self, exc):
        if self.on_error is not None:
            try:
                self.on_error(exc)
                return
            except Exception:
                pass
        print('rules: %s: %s' % (type(exc).__name__, exc), flush=True)
