"""Symptom-first incident reconstruction.

The frontline trial started from a player report — "round 10 stutters, data is
expired" — and found that the store could answer only after the operator had
guessed internal terms (``capture_health``), the right table, and a time base.
This module turns that report into one query:

* map Chinese/English symptoms to record kinds,
* resolve the incident window by round (``autochess_context.round``) or by the
  anomalies themselves,
* read records by their own event clock (``log_time``), never import time,
* group them into low-FPS windows, stale/recovered pairs, backlog spikes and
  stalled game frames,
* state what is proven and what the logs cannot prove.

Everything here is read-only and works offline. It returns a plain dict so the
CLI, the web console and tests share the same answer.
"""
from __future__ import annotations

import json
import re
import statistics
from datetime import datetime, timezone

INCIDENT_KINDS = ('game_fps', 'game_fps_low_episode', 'capture_health',
                  'native_capture_pressure', 'native_performance_timing',
                  'lifecycle_observation', 'lifecycle_state', 'capture_retry',
                  'native_source_diagnostics', 'log_header')
PRESSURE_KINDS = ('native_capture_pressure', 'native_performance_timing')

DEFAULT_FPS_THRESHOLD = 45.0
DEFAULT_BACKLOG_THRESHOLD = 10000
DEFAULT_STALE_AGE_MS = 1500
DEFAULT_RECOVERED_GAP_MS = 2000
ROUND_TAIL_SECONDS = 30.0

_FPS_TERMS = ('卡顿', '掉帧', '低帧', '帧率', 'fps', '停帧', '零帧', '卡死')
_HEALTH_TERMS = ('过期', '不新鲜', 'stale', '数据已过期', '数据过期', '数据不同步')
_PRESSURE_TERMS = ('积压', 'backlog', '排队', '队列')

_ISO = '%Y-%m-%dT%H:%M:%S.%f+00:00'


def iso(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(timespec='milliseconds')


def _epoch(text):
    if not isinstance(text, str) or not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def parse_time(value):
    """Accept an ISO stamp or epoch seconds from CLI/API callers."""
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return _epoch(str(value))


def parse_query(text):
    """Map a player's sentence to kinds and round numbers."""
    text = text or ''
    lower = text.lower()
    wants = {
        'fps': any(term in lower for term in _FPS_TERMS),
        'health': any(term in lower for term in _HEALTH_TERMS),
        'pressure': any(term in lower for term in _PRESSURE_TERMS),
    }
    rounds = [int(value) for value in re.findall(r'第\s*(\d+)\s*回合', text)]
    rounds += [int(value) for value in re.findall(r'round\s*(\d+)', lower)]
    if not any(wants.values()):
        # No recognised symptom: show the whole performance picture rather than
        # answering "no result".
        wants = {'fps': True, 'health': True, 'pressure': True}
    return {
        'text': text,
        'fps': wants['fps'],
        'health': wants['health'],
        'pressure': wants['pressure'],
        'rounds': sorted(set(rounds)),
    }


def _decode(item):
    try:
        record = json.loads(item.get('text') or '{}')
    except ValueError:
        record = {}
    item = dict(item)
    item['record'] = record if isinstance(record, dict) else {}
    item['data'] = item['record'].get('data') if isinstance(item['record'], dict) else None
    item['at'] = item.get('log_time')
    return item


def _number(value):
    if isinstance(value, bool):
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _brief(value):
    return '-' if value is None else value


def fps_windows(items, threshold=DEFAULT_FPS_THRESHOLD):
    """Consecutive seconds below ``threshold``, with their envelope."""
    samples = []
    for item in items:
        data = item.get('data')
        if item.get('kind') != 'game_fps' or not isinstance(data, dict):
            continue
        fps = _number(data.get('fps'))
        at = _number(item.get('at'))
        if fps is None or at is None or data.get('status') != 'ok':
            continue
        duration = _number(data.get('duration_ms')) or 1000.0
        samples.append({'at': at, 'end': at + duration / 1000.0, 'fps': fps,
                        'frame_count': data.get('frame_count'), 'id': item.get('id'),
                        'part': item.get('part'), 'line_no': item.get('line_no')})
    samples.sort(key=lambda row: row['at'])
    windows = []
    current = None
    for sample in samples:
        if sample['fps'] < threshold:
            if current and sample['at'] - current['samples'][-1]['at'] <= 2.5:
                current['samples'].append(sample)
            else:
                if current:
                    windows.append(current)
                current = {'samples': [sample]}
        elif current:
            windows.append(current)
            current = None
    if current:
        windows.append(current)
    result = []
    for window in windows:
        rows = window['samples']
        values = [row['fps'] for row in rows]
        minimum = min(values)
        result.append({
            'start': rows[0]['at'],
            'end': rows[-1]['end'],
            'start_utc': iso(rows[0]['at']),
            'end_utc': iso(rows[-1]['end']),
            'seconds': len(rows),
            'min_fps': minimum,
            'median_fps': round(statistics.median(values), 1),
            'max_fps': max(values),
            'below_30': sum(1 for value in values if value < 30.0),
            'zero': minimum <= 0,
            # A one-second normal dip is an ordinary record. A run becomes an
            # incident window at three seconds only when it is clearly below
            # the 45 FPS threshold (not a 41-44 FPS wobble), or immediately at
            # zero/near-zero frames, where one second is already a frozen game.
            'sustained': minimum <= 5.0 or (len(rows) >= 3 and minimum <= 40.0),
            'samples': len(rows),
            'raw_ids': [row['id'] for row in rows if row['id'] is not None],
        })
    return result


def low_fps_episodes(items):
    """Merge the producer's ``game_fps_low_episode`` open/ongoing/end records.

    Newer collectors detect sustained moderate drops themselves (reference
    median + 50% / 80% / 90% rules) and write an episode with its worst window,
    below-30/below-45 counts and process identity. Re-deriving that from raw
    one-second windows is only a fallback for older journals.
    """
    groups = {}
    for item in items:
        data = item.get('data')
        if item.get('kind') != 'game_fps_low_episode' or not isinstance(data, dict):
            continue
        key = (data.get('run'), data.get('pid'),
               str(data.get('process_created_filetime')),
               data.get('episode_start_seq'))
        group = groups.setdefault(key, {
            'start': None, 'end': None, 'minimum_fps': None,
            'below_30': 0, 'below_45': 0, 'reference_fps': None,
            'states': [], 'raw_ids': [],
            'run': data.get('run'), 'pid': data.get('pid'),
            'worst': None,
        })
        start = _epoch(data.get('window_start_utc'))
        end = _epoch(data.get('window_end_utc'))
        if start is not None:
            group['start'] = start if group['start'] is None else min(group['start'], start)
        if end is not None:
            group['end'] = end if group['end'] is None else max(group['end'], end)
        minimum = _number(data.get('minimum_fps'))
        if minimum is not None:
            group['minimum_fps'] = (minimum if group['minimum_fps'] is None
                                    else min(group['minimum_fps'], minimum))
        group['below_30'] = max(group['below_30'], int(data.get('below_30') or 0))
        group['below_45'] = max(group['below_45'], int(data.get('below_45') or 0))
        if data.get('reference_fps') is not None:
            group['reference_fps'] = data.get('reference_fps')
        state = data.get('state')
        if state and state not in group['states']:
            group['states'].append(state)
        if item.get('id') is not None:
            group['raw_ids'].append(item['id'])
        worst_start = _epoch(data.get('worst_window_start_utc'))
        worst = {
            'at': worst_start,
            'at_utc': data.get('worst_window_start_utc'),
            'fps': minimum,
            'seq': data.get('worst_window_seq'),
            'line': data.get('worst_line'),
        }
        if worst_start is not None and (group['worst'] is None
                                        or (minimum is not None
                                            and minimum <= (group['worst']['fps'] or 1e9))):
            group['worst'] = worst
    result = []
    for group in groups.values():
        group['start_utc'] = iso(group['start'])
        group['end_utc'] = iso(group['end'])
        group['seconds'] = None
        if group['start'] is not None and group['end'] is not None:
            group['seconds'] = round(group['end'] - group['start'], 3)
        group['zero'] = (group['minimum_fps'] is not None
                         and group['minimum_fps'] <= 0)
        group['min_fps'] = group['minimum_fps']
        result.append(group)
    result.sort(key=lambda row: row['start'] or 0)
    return result



def health_pairs(items, *, stale_age_ms=DEFAULT_STALE_AGE_MS,
                 recovered_gap_ms=DEFAULT_RECOVERED_GAP_MS):
    """Stale records paired with the recovery that ends the gap."""
    rows = []
    for item in items:
        data = item.get('data')
        if item.get('kind') != 'capture_health' or not isinstance(data, dict):
            continue
        at = _number(item.get('at'))
        if at is None:
            continue
        rows.append({'at': at, 'phase': data.get('phase'), 'code': data.get('code'),
                     'age_ms': _number(data.get('age_ms')),
                     'gap_ms': _number(data.get('gap_ms')),
                     'retry_count': data.get('retry_count'),
                     'generation': data.get('generation'),
                     'id': item.get('id'), 'part': item.get('part'),
                     'line_no': item.get('line_no')})
    rows.sort(key=lambda row: row['at'])
    stale = [row for row in rows if row['phase'] == 'stale'
             and (row['age_ms'] or 0) >= stale_age_ms]
    recovered = [row for row in rows if row['phase'] == 'recovered'
                 and (row['gap_ms'] or 0) >= recovered_gap_ms]
    pairs = []
    used = set()
    for start in stale:
        match = None
        for index, end in enumerate(recovered):
            if index in used or end['at'] < start['at']:
                continue
            if end['at'] - start['at'] <= 60:
                match = (index, end)
                break
        entry = {
            'start': start['at'], 'start_utc': iso(start['at']),
            'end': match[1]['at'] if match else None,
            'end_utc': iso(match[1]['at']) if match else None,
            'duration_seconds': round(match[1]['at'] - start['at'], 3) if match else None,
            'max_age_ms': max(start['age_ms'] or 0,
                              (match[1]['age_ms'] or 0) if match else 0),
            'gap_ms': (match[1]['gap_ms'] if match else None),
            'retry_count': (match[1]['retry_count'] if match else start['retry_count']),
            'generation': start['generation'],
            'stale_id': start['id'],
            'recovered_id': match[1]['id'] if match else None,
        }
        if match:
            used.add(match[0])
        pairs.append(entry)
    return pairs


def pressure_spikes(items, threshold=DEFAULT_BACKLOG_THRESHOLD):
    spikes = []
    for item in items:
        data = item.get('data')
        if item.get('kind') not in PRESSURE_KINDS or not isinstance(data, dict):
            continue
        capture = data.get('async_capture')
        if not isinstance(capture, dict):
            continue
        backlog = _number(capture.get('captured_prefix_lag_records'))
        failure = capture.get('failure_code')
        if (backlog is None or backlog < threshold) and not failure:
            continue
        spikes.append({
            'at': _number(item.get('at')),
            'at_utc': iso(item.get('at')),
            'backlog': int(backlog or 0),
            'failure_code': failure,
            'reserved': capture.get('reserved_ticket'),
            'processed': capture.get('processed_ticket'),
            'published': capture.get('published_ticket'),
            'id': item.get('id'), 'part': item.get('part'),
            'line_no': item.get('line_no'),
        })
    spikes.sort(key=lambda row: row['at'] or 0)
    return spikes


def frame_stalls(items, *, min_samples=2, min_duration=0.5, max_gap=2.5):
    """Runs of samples where the game frame did not advance while unpaused."""
    samples = []
    for item in items:
        data = item.get('data')
        if item.get('kind') != 'lifecycle_observation' or not isinstance(data, dict):
            continue
        if data.get('kind') != 'sample':
            continue
        sample = data.get('sample')
        if not isinstance(sample, dict):
            continue
        frame = sample.get('frame')
        at = _number(item.get('at'))
        if not isinstance(frame, int) or at is None or sample.get('paused'):
            continue
        samples.append({'at': at, 'frame': frame,
                        'generation': data.get('generation'),
                        'session': sample.get('session'),
                        'id': item.get('id'), 'part': item.get('part'),
                        'line_no': item.get('line_no')})
    samples.sort(key=lambda row: row['at'])
    stalls = []
    current = []
    for sample in samples:
        if current:
            previous = current[-1]
            same = (sample['frame'] == previous['frame']
                    and sample['generation'] == previous['generation'])
            close = sample['at'] - previous['at'] <= max_gap
            if same and close:
                current.append(sample)
                continue
            if len(current) >= min_samples and current[-1]['at'] - current[0]['at'] >= min_duration:
                stalls.append(_stall(current))
        current = [sample]
    if len(current) >= min_samples and current[-1]['at'] - current[0]['at'] >= min_duration:
        stalls.append(_stall(current))
    return stalls


def _stall(rows):
    return {
        'frame': rows[0]['frame'],
        'generation': rows[0]['generation'],
        'start': rows[0]['at'],
        'end': rows[-1]['at'],
        'start_utc': iso(rows[0]['at']),
        'end_utc': iso(rows[-1]['at']),
        'duration_seconds': round(rows[-1]['at'] - rows[0]['at'], 3),
        'samples': len(rows),
        'raw_ids': [row['id'] for row in rows if row['id'] is not None],
    }


def _overlap(start, end, other_start, other_end):
    if start is None or end is None or other_start is None or other_end is None:
        return False
    return start <= other_end and other_start <= end


def _summary(item):
    kind = item.get('kind')
    data = item.get('data') or {}
    if kind == 'game_fps':
        return 'fps=%s status=%s frame_count=%s' % (
            data.get('fps'), data.get('status'), data.get('frame_count'))
    if kind == 'game_fps_low_episode':
        return 'low-fps episode state=%s min=%s below30=%s below45=%s worst_seq=%s' % (
            data.get('state'), data.get('minimum_fps'), data.get('below_30'),
            data.get('below_45'), data.get('worst_window_seq'))
    if kind == 'capture_health':
        return 'phase=%s age=%s gap=%s retry=%s code=%s' % (
            data.get('phase'),
            '-' if data.get('age_ms') is None else '%sms' % data.get('age_ms'),
            '-' if data.get('gap_ms') is None else '%sms' % data.get('gap_ms'),
            data.get('retry_count'), data.get('code'))
    if kind in PRESSURE_KINDS:
        capture = data.get('async_capture') or {}
        return 'backlog=%s failure=%s processed=%s published=%s' % (
            _brief(capture.get('captured_prefix_lag_records')),
            _brief(capture.get('failure_code')),
            _brief(capture.get('processed_ticket')),
            _brief(capture.get('published_ticket')))
    if kind == 'lifecycle_observation':
        if data.get('kind') == 'sample':
            sample = data.get('sample') or {}
            context = sample.get('autochess_context') or {}
            return 'sample frame=%s round=%s gen=%s paused=%s' % (
                sample.get('frame'), context.get('round'), data.get('generation'),
                sample.get('paused'))
        detail = data.get('read_error') or {}
        return '%s %s %s' % (data.get('kind'), data.get('reason'), detail.get('type') or '')
    if kind == 'lifecycle_state':
        return 'state=%s' % data.get('state')
    if kind == 'capture_retry':
        return 'retry code=%s' % data.get('code')
    return item.get('signal') or ''


def _timeline(items, threshold, windows=(), backlog_threshold=DEFAULT_BACKLOG_THRESHOLD):
    """Only the rows an operator would act on, not the 80k-record firehose."""
    spans = [(window['start'], window['end']) for window in windows
             if window.get('sustained') and window.get('start') is not None
             and window.get('end') is not None]
    rows = []
    for item in items:
        kind = item.get('kind')
        data = item.get('data') or {}
        keep = False
        if kind == 'game_fps':
            fps = _number(data.get('fps'))
            keep = fps is not None and fps < threshold
        elif kind == 'game_fps_low_episode':
            keep = True
        elif kind == 'capture_health':
            keep = data.get('phase') in ('stale', 'recovered')
        elif kind in PRESSURE_KINDS:
            capture = data.get('async_capture') or {}
            keep = ((_number(capture.get('captured_prefix_lag_records')) or 0)
                    >= backlog_threshold
                    or bool(capture.get('failure_code')))
        elif kind == 'lifecycle_observation':
            if data.get('kind') == 'gap':
                keep = True
            elif data.get('kind') == 'sample':
                # Show whether the game frame advanced while FPS was low.
                at = _number(item.get('at'))
                keep = at is not None and any(
                    start <= at <= end for start, end in spans)
        elif kind in ('lifecycle_state', 'capture_retry'):
            keep = True
        if not keep:
            continue
        at = _number(item.get('at'))
        rows.append({
            'at': at,
            'at_utc': iso(at),
            'kind': kind,
            'round': item.get('round'),
            'frame': item.get('frame'),
            'fps': item.get('fps'),
            'summary': _summary(item),
            'id': item.get('id'),
            'part': item.get('part'),
            'line_no': item.get('line_no'),
            'table': item.get('table', 'raw'),
        })
    rows.sort(key=lambda row: row['at'] or 0)
    return rows[:500]


def _resolve_window(database, parsed, since, until, *, fps_threshold,
                    backlog_threshold):
    if since is not None or until is not None:
        return since, until, 'explicit'
    with database._locked():
        db = database.connection
        if parsed['rounds']:
            starts, ends = [], []
            for number in parsed['rounds']:
                for table in ('raw', 'kept'):
                    row = db.execute(
                        'SELECT MIN(log_time) AS a, MAX(log_time) AS b FROM %s '
                        'WHERE round = ?' % table, (number,)).fetchone()
                    if row and row['a'] is not None:
                        starts.append(row['a'])
                        ends.append(row['b'])
                        break
            if starts:
                low = min(starts)
                high = max(ends)
                # The last FPS/backlog samples can trail the last lifecycle
                # sample of a round (archive, post-round stall). Keep a short
                # tail, but never cross into the next round.
                tail = high + ROUND_TAIL_SECONDS
                newest = max(parsed['rounds'])
                nxt = db.execute(
                    'SELECT MIN(log_time) FROM raw WHERE round > ? AND round IS NOT NULL',
                    (newest,)).fetchone()
                if nxt is None or nxt[0] is None:
                    nxt = db.execute(
                        'SELECT MIN(log_time) FROM kept WHERE round > ? AND round IS NOT NULL',
                        (newest,)).fetchone()
                if nxt is not None and nxt[0] is not None and high < nxt[0] < tail:
                    tail = nxt[0]
                return low - 5.0, tail, 'round'
            # A named round that is absent must not silently fall back to an
            # unrelated anomaly window elsewhere in the store.
            return None, None, 'round-missing'
        candidates = []
        row = db.execute(
            "SELECT MIN(log_time), MAX(log_time) FROM raw WHERE kind = 'game_fps' "
            "AND fps IS NOT NULL AND fps < ?", (fps_threshold,)).fetchone()
        if row and row[0] is not None:
            candidates.append((row[0], row[1]))
        row = db.execute(
            "SELECT MIN(log_time), MAX(log_time) FROM raw WHERE kind = 'capture_health' "
            "AND (age_ms >= ? OR gap_ms >= ?)",
            (DEFAULT_STALE_AGE_MS, DEFAULT_RECOVERED_GAP_MS)).fetchone()
        if row and row[0] is not None:
            candidates.append((row[0], row[1]))
        row = db.execute(
            "SELECT MIN(log_time), MAX(log_time) FROM raw "
            "WHERE kind IN ('native_capture_pressure', 'native_performance_timing') "
            "AND (backlog >= ? OR failure_code > 0)",
            (backlog_threshold,)).fetchone()
        if row and row[0] is not None:
            candidates.append((row[0], row[1]))
        if candidates:
            return (min(item[0] for item in candidates) - 5.0,
                    max(item[1] for item in candidates) + 5.0, 'anomaly')
        row = db.execute('SELECT MIN(log_time), MAX(log_time) FROM raw').fetchone()
        if row and row[1] is not None:
            return max(row[0] or row[1], row[1] - 300.0), row[1], 'recent'
    return None, None, 'empty'


def build_incident(database, text='', *, since=None, until=None,
                   fps_threshold=DEFAULT_FPS_THRESHOLD,
                   backlog_threshold=DEFAULT_BACKLOG_THRESHOLD):
    """One symptom query -> windows, evidence and a timeline."""
    parsed = parse_query(text)
    since, until, source = _resolve_window(
        database, parsed, since, until, fps_threshold=fps_threshold,
        backlog_threshold=backlog_threshold)
    if since is None or until is None:
        if source == 'round-missing':
            with database._locked():
                db = database.connection
                rows = db.execute(
                    'SELECT DISTINCT round FROM raw WHERE round IS NOT NULL '
                    'UNION SELECT DISTINCT round FROM kept WHERE round IS NOT NULL '
                    'ORDER BY round').fetchall()
            rounds = [row[0] for row in rows]
            wanted = '、'.join('第 %s 回合' % number
                               for number in parsed['rounds'])
            available = ('可用回合：%s。' % '、'.join(str(number) for number in rounds)
                         if rounds else '库内还没有任何带回合号的样本。')
            gap = ('数据库中没有 %s 的记录；%s请导入对应采集目录，'
                   '或显式给出 --since/--until。' % (wanted, available))
        else:
            gap = '数据库为空：没有可用的原始记录。'
        return {'query': parsed, 'window': None, 'summary': None,
                'timeline': [], 'gaps': [gap]}

    # A player report is a symptom, not a schema. Pull every performance
    # signal so one query produces one combined timeline; the words only
    # choose the window when no round was named.
    kinds = ['game_fps', 'game_fps_low_episode', 'capture_health',
             'native_capture_pressure', 'native_performance_timing',
             'lifecycle_observation', 'lifecycle_state', 'capture_retry']
    items = [_decode(item) for item in
             database.event_range(since, until, kinds=kinds,
                                  table='raw', limit=6000)]
    table = 'raw'
    if not items:
        items = [_decode(item) for item in
                 database.event_range(since, until, kinds=kinds,
                                      table='kept', limit=6000)]
        table = 'kept'
    truncated = len(items) >= 6000

    windows = fps_windows(items, fps_threshold)
    episodes = low_fps_episodes(items)
    pairs = health_pairs(items)
    spikes = pressure_spikes(items, backlog_threshold)
    stalls = frame_stalls(items)

    for stall in stalls:
        stall['fps_overlap'] = any(
            _overlap(stall['start'], stall['end'], window['start'], window['end'])
            for window in windows + episodes)
    for window in windows + episodes:
        window['stale_overlap'] = any(
            _overlap(window['start'], window['end'], pair['start'], pair['end'])
            for pair in pairs)
        window['backlog_overlap'] = any(
            spike['at'] is not None and
            _overlap(window['start'], window['end'], spike['at'], spike['at'] + 1.0)
            for spike in spikes)
    for pair in pairs:
        pair['fps_overlap'] = any(
            _overlap(pair['start'], pair['end'], window['start'], window['end'])
            for window in windows)

    zero = [window for window in windows + episodes if window['zero']]
    sustained = [window for window in windows if window.get('sustained')] + episodes
    transient = [window for window in windows if not window.get('sustained')]
    confirmed_stall = [stall for stall in stalls if stall['fps_overlap']]
    max_backlog = max((spike['backlog'] for spike in spikes), default=None)
    max_gap = max((pair['gap_ms'] or 0 for pair in pairs), default=0)

    if confirmed_stall or zero:
        verdict = 'freeze'
        headline = '游戏停帧已证实：FPS 与采样帧同时停住'
    elif episodes:
        verdict = 'low-fps'
        headline = '采集端已上报持续低帧区间'
    elif sustained:
        verdict = 'low-fps'
        headline = '持续低帧已证实'
    elif pairs:
        verdict = 'capture-stale'
        headline = '采集样本过期已证实'
    else:
        verdict = 'insufficient'
        headline = '窗口内证据不足'

    gaps = []
    has_fps = any(item.get('kind') == 'game_fps' for item in items)
    if not has_fps and not episodes:
        gaps.append('窗口内没有 game_fps 记录，无法判断游戏是否停帧；'
                    '需要把 performance/fps 目录一起导入。')
    elif not sustained:
        if transient:
            gaps.append('检测到 %d 段单秒回落（低于 %.0f FPS），未达到持续异常门槛；'
                        '只作为普通记录保留。' % (len(transient), fps_threshold))
        else:
            gaps.append('有 FPS 记录但没有持续低于 %.0f FPS 的窗口。' % fps_threshold)
    if sustained and not confirmed_stall and not stalls:
        gaps.append('FPS 下降时采样帧仍在推进：更像呈现/渲染问题，不是战斗采样停住。')
    if not pairs:
        gaps.append('窗口内没有达到过期门槛的 capture_health 记录'
                    '（age>=1500ms 或 gap>=2000ms）；不能据此说采集链路中断。')
    if sustained and spikes:
        if any(window['backlog_overlap'] for window in sustained):
            gaps.append('采集积压与低帧同窗，但积压是否导致掉帧仍需对照。')
        else:
            gaps.append('低帧窗口内积压不高：不能用采集积压解释这次掉帧。')
    if sustained and not spikes:
        gaps.append('窗口内没有高积压记录，采集队列不是已证据化的原因。')
    if truncated:
        gaps.append('时间窗内记录达到 6000 条上限，时间线可能截断；'
                    '请用 --since/--until 缩小范围。')
    gaps.append('日志覆盖采集/桥接层与游戏帧计数；具体阻塞在哪个游戏函数，'
                '现有记录无法确定。')
    if table == 'kept':
        gaps.append('raw 已过期，本结果来自 kept 留存副本；时间线可能不完整。')

    summary = {
        'verdict': verdict,
        'headline': headline,
        'fps_threshold': fps_threshold,
        'backlog_threshold': backlog_threshold,
        'low_fps_windows': len(sustained),
        'low_fps_seconds': sum(window.get('seconds') or 0 for window in sustained),
        'low_fps_below_30_seconds': sum(window.get('below_30') or 0
                                        for window in sustained),
        'transient_dips': len(transient),
        'fps_episodes': len(episodes),
        'episode_min_fps': min((item['minimum_fps'] for item in episodes
                                if item['minimum_fps'] is not None), default=None),
        'episode_below_30': max((item['below_30'] for item in episodes), default=0),
        'episode_below_45': max((item['below_45'] for item in episodes), default=0),
        'zero_fps_windows': len(zero),
        'min_fps': min((window['min_fps'] for window in sustained), default=None),
        'transient_min_fps': min((window['min_fps'] for window in transient),
                                 default=None),
        'frame_stalls': len(stalls),
        'confirmed_frame_stalls': len(confirmed_stall),
        'stale_pairs': len(pairs),
        'max_gap_ms': int(max_gap),
        'max_backlog': max_backlog,
        'records': len(items),
        'table': table,
    }
    return {
        'query': parsed,
        'window': {'since': since, 'until': until,
                   'since_utc': iso(since), 'until_utc': iso(until),
                   'source': source},
        'summary': summary,
        'fps_windows': windows,
        'fps_episodes': episodes,
        'frame_stalls': stalls,
        'health_pairs': pairs,
        'pressure': spikes,
        'timeline': _timeline(items, fps_threshold, sustained, backlog_threshold),
        'gaps': gaps,
    }
