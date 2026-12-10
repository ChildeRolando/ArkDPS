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
import time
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
        # FPS samples are one-second windows, so the declarative rule would
        # create one seed per second. Keep the run instead; close it on a
        # normal sample or after the stream goes quiet.
        self._fps_window = None
        self._fps_kept = 0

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
            if row.get('kind') == 'game_fps':
                self._observe_fps(raw_id, row)
                continue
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
            return self._take_fps_kept()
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
        return kept + self._take_fps_kept()

    @staticmethod
    def _strongest(hits):
        """Prefer a root-cause rule when several matched the same record."""
        for candidate in hits:
            if candidate.severity == 'root-cause':
                return candidate
        return hits[0]

    def _observe_fps(self, raw_id, row):
        """Buffer one ``game_fps`` sample into a low-FPS window."""
        record = row.get('record') or {}
        data = record.get('data') if isinstance(record.get('data'), dict) else {}
        fps = row.get('fps')
        stamp = row.get('log_time')
        if (fps is None or stamp is None or data.get('status') != 'ok'):
            self._close_fps()
            return
        try:
            fps = float(fps)
            stamp = float(stamp)
        except (TypeError, ValueError):
            self._close_fps()
            return
        if fps > 30.0:
            self._close_fps()
            return
        window = self._fps_window
        if (window is not None and window['run'] == row.get('run')
                and stamp - window['last'] <= 2.5):
            window['ids'].append(raw_id)
            window['values'].append(fps)
            window['last'] = stamp
            return
        self._close_fps()
        self._fps_window = {'run': row.get('run'), 'last': stamp,
                            'ids': [raw_id], 'values': [fps]}

    def _close_fps(self):
        """Keep the current low-FPS run as one seed, or as context if short."""
        window = self._fps_window
        self._fps_window = None
        if not window:
            return 0
        ids, values = window['ids'], window['values']
        span = max(0, ids[-1] - ids[0]) if ids else 0
        if len(ids) < 3:
            # A one- or two-second dip is an ordinary record. Retain it as
            # context so raw expiry does not erase the evidence, but do not
            # open an event group for it.
            self._fps_kept += self.db.keep_ids(
                ids, rule='game-fps-critical', before=0, after=span,
                as_seed=False)
            return 0
        minimum = min(values)
        note = ('FPS 窗口 %.0f 秒，最低 %.1f FPS，低于 30 的 %d 秒%s'
                % (len(ids), minimum, sum(1 for value in values if value < 30.0),
                   '，含零帧' if minimum <= 0 else ''))
        kept = self.db.keep_ids([ids[0]], rule='game-fps-critical', before=0,
                                after=span,
                                labels={ids[0]: ('game-fps-critical', note)})
        if kept:
            self.db.bump('errors_found', 1)
            self.kept_total += kept
            self._fps_kept += kept
        return kept

    def tick(self):
        """Close a quiet FPS window; called after each poll."""
        window = self._fps_window
        if window is not None and time.time() - window['last'] > 5.0:
            self._close_fps()
        return None

    def flush(self):
        """Close the current FPS window, for a one-shot import."""
        self._close_fps()
        return self._take_fps_kept()

    def _take_fps_kept(self):
        kept, self._fps_kept = self._fps_kept, 0
        return kept

    def _report(self, exc):
        if self.on_error is not None:
            try:
                self.on_error(exc)
                return
            except Exception:
                pass
        print('rules: %s: %s' % (type(exc).__name__, exc), flush=True)
