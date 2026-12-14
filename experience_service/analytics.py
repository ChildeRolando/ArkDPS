"""Read the private store once. Only release aggregates leave this module."""
from array import array
from itertools import groupby
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from statistics import median

from .store import RULES, expire, today
from .insights import Adoption, Compatibility, Growth, feedback_summary, release_health

MIN_SUBJECTS = 10
VERSION_LIMIT = 12
INCIDENTS = ('unsupported', 'observer_error', 'connection_failed', 'history_error', 'event_gap',
             'coverage_incomplete', 'stale', 'check_failed', 'stage_failed', 'transport_recovery')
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


class Distinct:
    """The SQL cursor is sorted by subject. Keep a single key, not a set of all keys."""
    __slots__ = ('last', 'total')

    def __init__(self):
        self.last, self.total = None, 0

    def add(self, person):
        if person != self.last:
            self.last = person
            self.total += 1

    def __len__(self):
        return self.total


class Sample:
    def __init__(self):
        self.people = Distinct()
        self.counts = Counter()
        self.contributors = defaultdict(Distinct)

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
        if 'performance' in groups and outcome == 'complete':
            self.contributors['performance_observed'].add(person)
            self.counts['performance_observed'] += 1
            self.counts['stalled_sessions'] += int(bool(counts.get('stale')))
        for incident in INCIDENTS:
            if counts.get(incident):
                self.contributors['affected:' + incident].add(person)
        if outcome == 'unconfirmed':
            self.contributors['affected:unconfirmed'].add(person)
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
        if 'performance_observed' in sizes:
            values.update({k: self.counts[k] for k in ('performance_observed', 'stalled_sessions')})
        return dict(values=values, sizes=sizes)


def summarize(db, *, now=None):
    """Consume one subject at a time. Only aggregated metrics persist between subjects."""
    now = now or today()
    with db:
        expire(db, now)
    # Limit high-cardinality version breakdowns on the shared host. The totals
    # still include every valid version, even when a breakdown is suppressed.
    popular = db.execute('''SELECT version FROM reports WHERE day BETWEEN ? AND ? GROUP BY version
                            HAVING COUNT(DISTINCT subject) >= ?
                            ORDER BY COUNT(DISTINCT subject) DESC, version LIMIT ?''',
                         ((now - timedelta(days=29)).isoformat(), now.isoformat(), MIN_SUBJECTS, VERSION_LIMIT))
    versions = sorted((v for v, in popular), key=version_key, reverse=True)
    by_release = {v: Sample() for v in versions}
    by_platform = defaultdict(Sample)
    recent = Sample()
    daily = Counter()
    activity = Counter()
    growth = Growth(now, MIN_SUBJECTS, versions)
    adoption = Adoption(now, MIN_SUBJECTS, versions, version_key)
    compatibility = Compatibility()
    paired = defaultdict(lambda: array('d'))
    breakdown, incidents = Counter(), Counter()
    rows = db.execute(
        'SELECT subject, day, version, entry, outcome, groups_json, labels_json, counts_json '
        'FROM reports WHERE day <= ? ORDER BY subject, day', (now.isoformat(),))
    for person, records in groupby(rows, key=lambda row: row[0]):
        days, history, evidence = set(), defaultdict(set), {}
        observed, affected = set(), set()
        weekly_seen, weekly_affected = set(), set()
        first, starts, saves, errors = None, 0, 0, 0
        setup = defaultdict(Counter)
        for _, raw_day, v, entry, outcome, raw_groups, raw_labels, raw_counts in records:
            day = date.fromisoformat(raw_day)
            days.add(day)
            enroll = first is None and entry in ('new', 'existing')
            age = (now - day).days
            if age >= 30 and not enroll:
                continue
            groups, labels, counts = map(json.loads, (raw_groups, raw_labels, raw_counts))
            if enroll:
                first = (day, v, entry, outcome, groups, labels, counts)
            if age >= 30:
                continue
            starts += 1
            saves += counts.get('history_saved', 0)
            errors += counts.get('check_failed', 0)
            if outcome == 'complete' and 'quality' in groups and v in by_release:
                evidence[v, day] = evidence.get((v, day), False) or bool(counts.get('history_saved'))
            recent.add(person, groups, labels, counts, entry, outcome)
            if v in by_release:
                by_release[v].add(person, groups, labels, counts, entry, outcome)
            if 'updates' in groups:
                # Two different versions already make this day unordered.
                if len(history[day]) < 2:
                    history[day].add(v)
            platform = labels.get('platform')
            if platform not in ('native_pc', 'mumu'):
                continue
            by_platform[platform].add(person, groups, labels, counts, entry, outcome)
            compatibility.add(weekly_seen, weekly_affected, platform, age, outcome, counts)
            if v not in by_release:
                continue
            backend = labels.get('backend', 'unknown')
            game = labels.get('game', 'unknown')
            cluster = (v, platform, backend, game)
            observed.add(cluster)
            for item in INCIDENTS:
                if counts.get(item):
                    affected.add((cluster, item))
            if (v in versions[:4] and outcome == 'complete' and 'performance' in groups
                    and game in ('2.7.91', '2.8.01') and backend not in ('unknown', 'mixed')):
                prefix = 'pc_fps_' if platform == 'native_pc' else 'mumu_fps_'
                valid = sum(counts.get(prefix + bucket, 0) for bucket in ('low', 'mid', 'high'))
                series = setup[platform, backend, game]
                series[v, 'valid'] += valid
                series[v, 'low'] += counts.get(prefix + 'low', 0)
        daily.update(days)
        for period in (1, 7, 30):
            activity[period] += int((now - max(days)).days < period)
        growth.observe(days, first, starts, saves, errors)
        adoption.observe(history, evidence)
        compatibility.finish(weekly_seen, weekly_affected)
        breakdown.update(observed)
        incidents.update(affected)
        for current, previous in zip(versions[:4], versions[1:4]):
            for spec, values in setup.items():
                if min(values[previous, 'valid'], values[current, 'valid']) >= 60:
                    paired[(previous, current, *spec)].append(100 * (
                        values[current, 'low'] / values[current, 'valid'] - values[previous, 'low'] / values[previous, 'valid']))

    def count(n):
        return n if n >= MIN_SUBJECTS else None

    releases = {v: sample.public() for v, sample in by_release.items()}
    health = release_health(releases)
    health['compatibility'] = compatibility.public(MIN_SUBJECTS)
    health['clusters'] = [
        dict(version=spec[0], platform=spec[1], backend=spec[2], game=spec[3],
             item=item, affected=n, observed=breakdown[spec])
        for (spec, item), n in sorted(incidents.items(), key=lambda pair: (-pair[1], pair[0]))
        if n >= MIN_SUBJECTS][:24]
    return {
        'through': now.isoformat(), 'minimum': MIN_SUBJECTS, 'version_limit': VERSION_LIMIT,
        'daily': [[day.isoformat(), count(daily[day])] for day in
                  (now - timedelta(days=i) for i in reversed(range(30)))],
        'activity': [count(activity[p]) for p in (1, 7, 30)],
        'retention': {str(d): v if v[1] >= MIN_SUBJECTS else None for d, v in growth.retention.items()},
        'growth': growth.public(), 'adoption': adoption.public(), 'health': health,
        'feedback': feedback_summary(db, now, MIN_SUBJECTS),
        'recent': recent.public(), 'releases': releases,
        'platforms': {p: value.public() for p, value in by_platform.items() if len(value.people) >= MIN_SUBJECTS},
        'moves': [[before, after, n] for (before, after), n in sorted(adoption.flows.items()) if n >= MIN_SUBJECTS],
        'pairs': [[*spec, len(changes), round(median(changes), 2)] for spec, changes in sorted(paired.items())
                  if len(changes) >= MIN_SUBJECTS],
    }
