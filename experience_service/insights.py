"""Longitudinal calculations. No per-environment timeline is returned to callers."""
from collections import Counter, defaultdict
from datetime import timedelta

from .store import RULES


class Growth:
    """Fold one consented environment at a time. Dates never leave the reducer."""
    def __init__(self, now, minimum, versions):
        self.now, self.k, self.versions = now, minimum, versions
        self.counts = Counter()
        self.cohort = defaultdict(lambda: defaultdict(Counter))
        self.funnels = defaultdict(Counter)
        self.spans = Counter()
        self.retention = {offset: [0, 0] for offset in (1, 3, 7, 14, 30, 90)}

    def observe(self, days, first, starts, saves, errors):
        if starts:
            self.counts['active'] += 1
            self.counts['starts'] += starts
            self.counts['saves'] += saves
            self.counts['writers'] += int(saves > 0)
            self.counts['repeated'] += int(errors >= 2)
            ordered = sorted(days)
            # A gap of 15 calendar dates means 14 whole inactive days.
            if any((b - a).days >= 15 and RULES['pending_days'] <= (self.now - b).days < 30
                   for a, b in zip(ordered, ordered[1:])):
                self.counts['returned'] += 1
            if first:
                self.spans[(max(days) - first[0]).days + 1] += 1
        if not first:
            return
        day, version, entry, outcome, groups, labels, counts = first
        age = (self.now - day).days
        if age < 30:
            self.counts[entry] += 1
            self.counts['enrolled'] += 1
        if entry != 'new':
            return
        if (age < 30 and outcome == 'complete' and {'connection', 'quality'} <= set(groups)
                and counts.get('worker_started') and counts.get('worker_stopped') and not counts.get('user_pause')):
            for name in (('all', version) if version in self.versions else ('all',)):
                self.funnels[name][0] += 1
                for index, metric in enumerate(('connection_attempt', 'connected', 'sample_seen', 'history_saved'), 1):
                    if not counts.get(metric):
                        break
                    self.funnels[name][index] += 1

        segments = []
        if labels.get('first_result') in ('connected', 'failed'):
            segments.append('first_' + labels['first_result'])
        if counts.get('layout_seen'):
            segments.append('hud_on' if counts.get('hud_configured') else 'hud_off')
            segments.append('side_on' if counts.get('side_enabled') else 'side_off')
        if outcome == 'complete' and 'performance' in groups:
            segments.append('stall' if counts.get('stale') else 'no_stall')
        if outcome == 'unconfirmed':
            segments.append('unconfirmed')
        for offset, totals in self.retention.items():
            if age < offset + RULES['pending_days']:
                continue  # Allow delayed uploads before treating an absence as a non-return.
            back = int(day + timedelta(days=offset) in days)
            totals[0] += back
            totals[1] += 1
            if offset in (7, 30):
                for name in segments:
                    row = self.cohort[name][str(offset)]
                    row['n'] += 1
                    row['back'] += back

    def public(self):
        def enough(n):
            return n if n >= self.k else None

        def span_median():
            n = sum(self.spans.values())
            if n < self.k:
                return None
            seen = 0
            values = []
            for days, count in sorted(self.spans.items()):
                for index in ((n - 1) // 2, n // 2):
                    if seen <= index < seen + count:
                        values.append(days)
                seen += count
            return sum(values) / 2

        segments = {}
        for name, periods in self.cohort.items():
            row = {label: [v['back'], v['n']] for label, v in periods.items() if v['n'] >= self.k}
            if row:
                segments[name] = row
        paths = {name: [enough(row[i]) for i in range(5)]
                 for name, row in self.funnels.items() if row[0] >= self.k}
        c = self.counts
        return {
            'new': enough(c['new']), 'existing': enough(c['existing']),
            'enrolled': enough(c['enrolled']), 'returned': enough(c['returned']),
            'battle_active': enough(c['writers']),
            'starts_per_active': round(c['starts'] / c['active'], 2) if c['active'] >= self.k else None,
            'saves_per_active_writer': round(c['saves'] / c['writers'], 2) if c['writers'] >= self.k else None,
            'observed_span': span_median(), 'repeat_check_errors': enough(c['repeated']),
            'segments': segments, 'funnel': paths,
        }


class Adoption:
    """Use only one-version days. The two seven-day periods exclude the retry tail."""
    def __init__(self, now, k, versions, key_fn):
        self.now, self.k, self.versions, self.key_fn = now, k, versions, key_fn
        self.current, self.by_day = Counter(), defaultdict(Counter)
        self.movements, self.after_upgrade = defaultdict(Counter), defaultdict(Counter)
        self.flows = Counter()

    def observe(self, history, evidence):
        if not history:
            return
        series = sorted((day, next(iter(vs)) if len(vs) == 1 else None) for day, vs in history.items())
        if series[-1][1]:
            self.current[series[-1][1] if series[-1][1] in self.versions else 'other'] += 1
        end = self.now - timedelta(days=RULES['pending_days'])
        cut = end - timedelta(days=7)
        old_week = [(d, v) for d, v in series if 0 <= (cut - d).days < 7]
        next_week = [(d, v) for d, v in series if cut < d <= end]
        if old_week and old_week[-1][1] in self.versions:
            baseline = old_week[-1][1]
            bucket = self.movements[baseline]
            bucket['base'] += 1
            if not next_week:
                bucket['missing'] += 1
            elif not next_week[-1][1]:
                bucket['ambiguous'] += 1
            else:
                target = next_week[-1][1]
                bucket['n'] += 1
                if baseline != target:
                    bucket['up' if self.key_fn(target) > self.key_fn(baseline) else 'down'] += 1
        upgraded, moves = set(), set()
        for i, (day, version) in enumerate(series):
            if not version:
                continue
            self.by_day[day][version if version in self.versions else 'other'] += 1
            prior = series[i - 1][1] if i else None
            if not prior or version not in self.versions or prior == version:
                continue
            if prior in self.versions:
                moves.add((prior, version))
            if self.key_fn(version) <= self.key_fn(prior) or version in upgraded:
                continue
            upgraded.add(version)
            if (self.now - day).days < 7 + RULES['pending_days']:
                continue
            # Require a complete quality observation on the actual upgrade day.
            # An unrelated or partial session cannot put someone in the denominator.
            if (version, day) not in evidence:
                continue
            target = self.after_upgrade[version]
            target['n'] += 1
            if any(evidence.get((version, day + timedelta(days=i))) for i in range(8)):
                target['saved'] += 1
        self.flows.update(moves)

    def public(self):
        rows = []
        for version in self.versions:
            counts, later = self.movements[version], self.after_upgrade[version]
            latest = [self.current[version], sum(self.current.values())] if self.current[version] >= self.k else None
            reach = []
            for threshold in (50, 80, 95):
                date = next((day for day, n in sorted(self.by_day.items())
                             if (self.now-day).days >= RULES['pending_days'] and n[version] >= self.k and
                             n[version] * 100 >= sum(n.values()) * threshold), None)
                reach.append(date.isoformat() if date else None)
            rows.append(dict(version=version, current=latest, milestones=reach,
                             absent=[counts['missing'], counts['base']] if counts['base'] >= self.k else None,
                             ambiguous=[counts['ambiguous'], counts['base']] if counts['base'] >= self.k else None,
                             up=[counts['up'], counts['n']] if counts['n'] >= self.k else None,
                             down=[counts['down'], counts['n']] if counts['n'] >= self.k else None,
                             saved=[later['saved'], later['n']] if later['n'] >= self.k else None))
        return rows


def feedback_summary(db, now, k):
    """Denominator is single-use tickets, not identities. No join to reports."""
    first = (now - timedelta(days=RULES['feedback_days'] - 1)).isoformat()
    issues = db.execute('''SELECT issue, COUNT(*), sum(fps='low'), sum(fps!='unknown'),
                           sum(status='stale'), sum(status!='unknown')
                           FROM feedback WHERE day BETWEEN ? AND ?
                           GROUP BY issue HAVING count(*) >= ? ORDER BY count(*) DESC, issue''',
                        (first, now.isoformat(), k))
    return [dict(issue=name, tickets=n, low=[low, valid] if valid >= k else None,
                 stale=[stale, known] if known >= k else None)
            for name, n, low, valid, stale, known in issues]


# Compare adjacent observation periods even when ArkDPS has not shipped a new version.
# Each denominator is a distinct set of environments with usable evidence.
WATCH = {
    'unsupported': ('版本不支持', '核对已观察游戏版本和支持列表，再复测版本提示。'),
    'connection_failed': ('连接失败', '核对首次连接、重试与恢复，以及新旧游戏版本的连接结果。'),
    'observer_error': ('逐次统计异常', '复测逐次统计启动和降级到快照的路径。'),
    'event_gap': ('事件缺口', '使用固定回放复核事件覆盖、跨局切换和暂停恢复。'),
    'stale': ('统计停更', '核对忙碌、读取失败及恢复计数，排除重复告警。'),
    'history_error': ('战绩保存异常', '检查已有保存回执、待保存队列和退出时重试。'),
}
WATCH_MINIMUM = 20
WATCH_LIMIT = 5


class Compatibility:
    """Early review prompts only. Late receipts can change either window."""
    def __init__(self):
        self.observed = Counter()
        self.affected = Counter()

    def add(self, seen, affected, platform, age, outcome, counts):
        if age >= 10 or outcome != 'complete':
            return
        window = 'recent' if age < 3 else 'previous'
        for name in WATCH:
            has_sample = name in ('event_gap', 'stale', 'history_error')
            evidence = 'sample_seen' if has_sample else 'connection_attempt'
            if counts.get(evidence):
                key = (platform, name, window)
                seen.add(key)
                if counts.get(name):
                    affected.add(key)

    def finish(self, seen, affected):
        self.observed.update(seen)
        self.affected.update(affected)

    def public(self, minimum):
        rows = []
        for platform in ('native_pc', 'mumu'):
            for item, (title, action) in WATCH.items():
                keys = [(platform, item, p) for p in ('previous', 'recent')]
                if min(self.observed[k] for k in keys) < WATCH_MINIMUM:
                    continue
                a, b = ([self.affected[k], self.observed[k]] for k in keys)
                change = 100 * (b[0] * a[1] - a[0] * b[1]) / (a[1] * b[1])
                rows.append(dict(platform=platform, item=item, title=title, action=action,
                                 previous=a, recent=b, change=round(change, 2), threshold=WATCH_LIMIT,
                                 review=b[0] >= minimum and change >= WATCH_LIMIT))
        return sorted(rows, key=lambda r: (not r['review'], -r['recent'][0], -r['change']))


# These are review triggers, not a significance test or an automatic rollback.
# Each denominator has already passed the distinct-subject rule in Sample.public.
RULE_SET = {
    'coverage': ('coverage_incomplete', ('coverage_complete', 'coverage_incomplete'), 100, 3,
                 '逐次事件覆盖缺口', '按平台核对可判定战绩比例，使用固定回放复测事件完整性。'),
    'checks': ('check_failed', ('check_ok', 'check_failed'), 100, 5,
               '检查更新失败', '复测受控更新源的正常返回、超时和增量转全包路径。'),
    'stalled': ('stalled_sessions', ('performance_observed',), 100, 5,
                '出现停更的会话', '核对战斗中首次停更、重复告警合并和同一代恢复。'),
    'first': ('new_failed', ('new_failed', 'new_connected'), 30, 5,
              '新环境首连失败', '分别回放 PC 和 MuMu 的首次识别、版本提示及重连流程。'),
    'pc_fps': ('pc_fps_low', ('pc_fps_low', 'pc_fps_mid', 'pc_fps_high'), 600, 5,
               'PC 低帧窗口', '查看同环境配对结果，核对平台、游戏版本和负载差异。'),
    'mumu_fps': ('mumu_fps_low', ('mumu_fps_low', 'mumu_fps_mid', 'mumu_fps_high'), 600, 5,
                 'MuMu 低帧窗口', '检查模拟器帧率未知窗口和同环境配对样本。'),
    'unconfirmed': ('unconfirmed', ('reports',), 100, 3,
                    '退出未确认', '复测退出超时、系统关机和下次启动回执，不将缺少回执计为崩溃。'),
}


def release_health(releases):
    alerts, incidents = [], []
    versions = list(releases)[:8]
    for version in versions:
        for name, affected in releases[version]['sizes'].items():
            if name.startswith('affected:'):
                incidents.append(dict(version=version, item=name.split(':')[1], affected=affected))
    for metric, (field, bases, minimum, limit, title, action) in RULE_SET.items():
        results = {}
        for version in versions:
            values = releases[version]['values']
            if field not in values or any(k not in values for k in bases):
                continue
            den = sum(values[k] for k in bases)
            if den >= minimum:
                results[version] = [values[field], den]
        for i, (target, before) in enumerate(zip(versions, versions[1:])):
            if target not in results or before not in results:
                continue
            a, b = results[before], results[target]
            change = 100 * (b[0] * a[1] - a[0] * b[1]) / (a[1] * b[1])
            if change < limit:
                continue
            next_version = versions[i - 1] if i else None
            follow = results.get(next_version)
            state = 'pending'
            if follow:
                diff = 100 * (follow[0] / follow[1] - a[0] / a[1])
                state = 'near_baseline' if diff <= 1 else 'watch' if diff < limit else 'persists'
            alerts.append(dict(key=f'arkdps/{metric}/{before}/{target}', metric=metric, title=title, action=action,
                               before=before, target=target, reference=a, result=b,
                               threshold=limit, change=round(change, 2), next_version=next_version,
                               follow=follow, state=state))
    return {'alerts': sorted(alerts, key=lambda a: (versions.index(a['target']), -a['change'])),
            'incidents': sorted(incidents, key=lambda i: (-i['affected'], i['item']))}
