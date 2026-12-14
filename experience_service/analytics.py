"""Read the private store once. Only release aggregates leave this module."""
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from statistics import median

from .store import RULES, expire, today

MIN_SUBJECTS = 10
# Each metric needs enough distinct contributors to its denominator. Ten
# performance opt-ins with one PC sample don't constitute a publishable PC group.
BASES = {
    'pc_fps': ('pc_fps_low', 'pc_fps_mid', 'pc_fps_high'),
    'mumu_fps': ('mumu_fps_low', 'mumu_fps_mid', 'mumu_fps_high'),
    'coverage': ('coverage_complete', 'coverage_incomplete'),
    'archived': ('history_saved',), 'reviewed': ('history_reviewed',),
    'finished': ('event_finished',), 'stalls': ('stale',),
    'checks': ('check_failed', 'check_ok'), 'delta': ('stage_delta', 'stage_fallback'),
    'layouts': ('layout_seen',),
}
EXTRA = {
    'pc_fps': ('pc_fps_unknown',), 'mumu_fps': ('mumu_fps_unknown',),
    'reviewed': ('mapping_conflict',), 'finished': ('shield_unknown',),
    'stalls': ('stale_busy', 'stale_read', 'recovered', 'recovered_10s'),
    'checks': ('update_found',),
    'layouts': ('side_enabled', 'multiplayer_enabled', 'hud_configured'),
}


def version_key(value):
    version, _, rc = value.partition('-rc.')
    return (*(int(v) for v in version.split('.')), not rc, int(rc or 0))


class Sample:
    def __init__(self):
        self.people = set()
        self.counts = Counter()
        self.contributors = defaultdict(set)

    def add(self, person, groups, labels, counts, entry, outcome):
        self.people.add(person)
        self.counts.update(counts)
        self.counts[outcome] += 1
        self.counts['reports'] += 1
        for g in groups:
            self.contributors[g].add(person)
            self.counts['reports_' + g] += 1
        for base, keys in BASES.items():
            if any(counts.get(k) for k in keys):
                self.contributors[base].add(person)
        if entry == 'new' and 'connection' in groups:
            self.contributors['new'].add(person)
            first_result = labels.get('first_result', 'unknown')
            self.counts['new_' + first_result] += 1
            if first_result != 'unknown':
                self.contributors['known_first'].add(person)
            if ('quality' in groups and outcome == 'complete' and counts.get('worker_started')
                    and counts.get('worker_stopped') and not counts.get('user_pause')):
                self.contributors['new_observed'].add(person)
                self.counts['new_observed'] += 1
                if counts.get('connected') and counts.get('history_saved'):
                    self.counts['new_saved'] += 1
        for label in ('theme', 'platform', 'backend', 'game', 'launch', 'units', 'memory', 'cores', 'connect_time'):
            if label in labels:
                self.contributors[label + ':' + labels[label]].add(person)

    def public(self):
        if len(self.people) < MIN_SUBJECTS:
            return None
        values = {'active': len(self.people), 'reports': self.counts['reports'],
                  'partial': self.counts['partial'], 'unconfirmed': self.counts['unconfirmed']}
        for group, fields in RULES['groups'].items():
            if len(self.contributors[group]) < MIN_SUBJECTS:
                continue
            values['reports_' + group] = self.counts['reports_' + group]
            values.update({name: self.counts[name] for name in fields['counters']})
        sizes = {k: len(v) for k, v in self.contributors.items() if len(v) >= MIN_SUBJECTS}
        for base, keys in BASES.items():
            if base not in sizes:
                for k in keys + EXTRA.get(base, ()):
                    values.pop(k, None)
        if 'new' in sizes:
            values['new_unknown'] = self.counts['new_unknown']
        if 'known_first' in sizes:
            values.update({k: self.counts[k] for k in ('new_connected', 'new_failed')})
        if 'new_observed' in sizes:
            values.update({k: self.counts[k] for k in ('new_observed', 'new_saved')})
        return dict(values=values, sizes=sizes)


def summarize(db, *, now=None):
    now = now or today()
    with db:
        expire(db, now)
    by_release = defaultdict(Sample)
    by_platform = defaultdict(Sample)
    recent = Sample()
    days = defaultdict(set)
    activity = defaultdict(set)
    joined = {}
    setup = defaultdict(Counter)
    # Compare the same authorized environment on the same known platform,
    # backend and game version. Exclude days where the order cannot be known.
    versions_by_day = defaultdict(lambda: defaultdict(set))
    for key, day, v, entry, outcome, raw_groups, raw_labels, raw_counts in db.execute(
            'SELECT subject, day, version, entry, outcome, groups_json, labels_json, counts_json '
            'FROM reports WHERE day <= ? ORDER BY day', (now.isoformat(),)):
        day = date.fromisoformat(day)
        days[day].add(key)
        activity[key].add(day)
        if entry == 'new':
            joined.setdefault(key, day)
        if (now - day).days >= 30:
            continue
        groups, labels, counts = map(json.loads, (raw_groups, raw_labels, raw_counts))
        for sample in (by_release[v], recent):
            sample.add(key, groups, labels, counts, entry, outcome)
        platform = labels.get('platform')
        if platform in ('native_pc', 'mumu'):
            by_platform[platform].add(key, groups, labels, counts, entry, outcome)
        if 'updates' in groups:
            versions_by_day[key][day].add(v)
        backend = labels.get('backend')
        game = labels.get('game')
        if (outcome == 'complete' and 'performance' in groups and 'connection' in groups
                and platform in ('native_pc', 'mumu') and game in ('2.7.91', '2.8.01')
                and backend not in (None, 'mixed')):
            prefix = 'pc_fps_' if platform == 'native_pc' else 'mumu_fps_'
            valid = sum(counts.get(prefix + bucket, 0) for bucket in ('low', 'mid', 'high'))
            key2 = (key, platform, backend, game)
            setup[key2][v, 'valid'] += valid
            setup[key2][v, 'low'] += counts.get(prefix + 'low', 0)

    def count(n):
        return n if n >= MIN_SUBJECTS else None

    def active(period):
        return count(sum((now - max(v)).days < period for v in activity.values()))

    def retention(offset):
        # Last 7 days may still arrive. Do not treat incomplete observation as churn.
        cohort = [(key, first) for key, first in joined.items()
                  if (now - first).days >= offset + RULES['pending_days']]
        if len(cohort) < MIN_SUBJECTS:
            return None
        returns = sum(first + timedelta(days=offset) in activity[key] for key, first in cohort)
        return [returns, len(cohort)]

    versions = sorted((v for v, sample in by_release.items() if len(sample.people) >= MIN_SUBJECTS),
                      key=version_key, reverse=True)
    flows = defaultdict(set)
    for person, day_versions in versions_by_day.items():
        prior = None
        for day in sorted(day_versions):
            current = next(iter(day_versions[day])) if len(day_versions[day]) == 1 else None
            if prior and current and prior != current:
                flows[prior, current].add(person)
            prior = current
    pairs = []
    for current, previous in zip(versions[:4], versions[1:4]):
        delta = defaultdict(dict)
        for (person, platform, backend, game), values in setup.items():
            if min(values[previous, 'valid'], values[current, 'valid']) < 60:
                continue
            series = (platform, backend, game)
            delta[series][person] = 100 * (
                values[current, 'low'] / values[current, 'valid'] - values[previous, 'low'] / values[previous, 'valid'])
        for (platform, backend, game), changes in delta.items():
            if len(changes) >= MIN_SUBJECTS:
                pairs.append([previous, current, platform, backend, game, len(changes),
                              round(median(changes.values()), 2)])
    return {
        'through': now.isoformat(),
        'minimum': MIN_SUBJECTS,
        'daily': [[d.isoformat(), count(len(days[d]))] for d in
                  (now - timedelta(days=i) for i in reversed(range(30)))],
        'activity': [active(p) for p in (1, 7, 30)],
        'retention': {str(day): retention(day) for day in (1, 7, 30, 90)},
        'recent': recent.public(),
        'releases': {v: by_release[v].public() for v in versions},
        'platforms': {p: value.public() for p, value in by_platform.items() if len(value.people) >= MIN_SUBJECTS},
        'moves': [[before, after, len(people)] for (before, after), people in sorted(flows.items())
                  if len(people) >= MIN_SUBJECTS],
        'pairs': pairs
    }
