"""Derive the two independent seed collections.

``episode`` groups seeds by the 卫戍 大局: the capture feed, keyed together
with the desktop session (the ``wpf-YYYYMMDD-HHMMSS`` prefix shared by the
capture and FPS logs of one launch). ``issue`` groups seeds by the mechanism
the agent identified. The two dimensions are deliberately independent: one
issue can span several episodes, and one episode can contain several issues.

Nothing here is authoritative. ``kept`` rows remain the evidence atoms;
``episode_id`` and ``issue_id`` on a seed are links into derived tables. A
rebuild replaces the derived tables but never edits or deletes a seed.
"""
from __future__ import annotations

import hashlib
import json
import time
import zlib
from collections import Counter

GROUPS_VERSION = 3


def _loads(blob):
    try:
        return json.loads(zlib.decompress(blob).decode('utf-8', 'replace'))
    except (TypeError, ValueError, zlib.error):
        return {}


def _as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip('-').isdigit():
            return int(text)
    return None


def session_key(run):
    """The launch-level key shared by capture, FPS and health logs.

    ``wpf-20261208-151924-637689-<hex>`` and
    ``wpf-20261208-151924-642692-<hex>`` are two files from the same desktop
    launch; the first three dash-separated parts identify that launch.
    """
    text = str(run or '')
    parts = text.split('-')
    if len(parts) >= 3 and parts[0] == 'wpf':
        return '-'.join(parts[:3])
    return text


def feed_generation(record):
    """Extract the capture feed and generation from a record body."""
    data = record.get('data') if isinstance(record, dict) else None
    if not isinstance(data, dict):
        return None, None
    feed = data.get('feed')
    generation = data.get('generation')
    sample = data.get('sample')
    if isinstance(sample, dict):
        session = sample.get('session')
        if isinstance(session, str):
            head, sep, tail = session.rpartition(':')
            if sep and tail.isdigit():
                if not isinstance(feed, str) or not feed:
                    feed = head
                if _as_int(generation) is None:
                    generation = int(tail)
    if not isinstance(feed, str) or not feed:
        feed = None
    return feed, _as_int(generation)


def battle_serial(record):
    """The game instance serial a lifecycle sample was read in.

    ``native_window_guard.battle_serial`` increments when the guarded roots,
    stage or clock change, so one serial is one 小局 (game) inside the larger
    卫戍大局. Other record kinds do not carry it; they are placed by time.
    """
    data = record.get('data') if isinstance(record, dict) else None
    data = data if isinstance(data, dict) else {}
    sample = data.get('sample') if isinstance(data.get('sample'), dict) else {}
    guard = sample.get('native_window_guard') or data.get('native_window_guard')
    if not isinstance(guard, dict):
        return None
    serial = _as_int(guard.get('battle_serial'))
    return serial if serial is not None and serial >= 1 else None


def episode_id(session, feed, start=None):
    raw = '%s\x00%s\x00%s' % (
        session or '', feed or '',
        '' if start is None else '%.6f' % start)
    return hashlib.sha1(raw.encode('utf-8', 'replace')).hexdigest()[:16]


def stage_of(record):
    """The native stage id carried by a lifecycle sample."""
    data = record.get('data') if isinstance(record, dict) else None
    data = data if isinstance(data, dict) else {}
    sample = data.get('sample') if isinstance(data.get('sample'), dict) else {}
    meta = sample.get('battle_metadata') if isinstance(
        sample.get('battle_metadata'), dict) else {}
    stage = meta.get('stage_id')
    if not isinstance(stage, str) or not stage:
        guard = sample.get('native_window_guard')
        guard = guard if isinstance(guard, dict) else {}
        stage = guard.get('stage_id')
        if not isinstance(stage, str) or not stage:
            for edge in ('before', 'after'):
                point = guard.get(edge)
                if isinstance(point, dict) and isinstance(point.get('stage_id'), str):
                    stage = point['stage_id']
                    break
    return stage if isinstance(stage, str) and stage else None


def native_round(record):
    """The native 局号, including preparation/loading samples."""
    data = record.get('data') if isinstance(record, dict) else None
    data = data if isinstance(data, dict) else {}
    sample = data.get('sample') if isinstance(data.get('sample'), dict) else {}
    context = sample.get('autochess_context')
    context = context if isinstance(context, dict) else {}
    return _as_int(context.get('round'))


def short_stage(stage):
    """A compact stage name for labels: ``...level_act3autochess_m10`` → ``m10``."""
    if not stage:
        return ''
    tail = str(stage).rstrip('/').rsplit('/', 1)[-1]
    if '_' in tail:
        return tail.rsplit('_', 1)[-1]
    return tail


def _run_segments(samples):
    """Split one feed's lifecycle samples into 卫戍大局 runs.

    A run ends when the native stage changes or the round counter resets
    (decreases). The captured feed can span the tail of one run and a whole
    next run, which is why one feed may contain two ``D15`` games. Each sample
    dict is annotated with its run so line/id maps can be built afterwards.
    """
    ordered = sorted(samples, key=lambda item: (
        item.get('stamp') is None, item.get('stamp') or 0.0,
        item.get('id') or 0))
    runs = []
    for sample in ordered:
        run = runs[-1] if runs else None
        stage, number = sample.get('stage'), sample.get('round')
        split = (
            run is None
            or (run['stage'] and stage and run['stage'] != stage)
            or (run['round'] is not None and number is not None
                and number < run['round'])
        )
        if split:
            run = {'stage': stage, 'round': number,
                   'rounds': set(), 'stages': set(),
                   'first': sample.get('stamp'), 'last': sample.get('stamp'),
                   'first_utc': sample.get('utc'), 'last_utc': sample.get('utc'),
                   'samples': 0}
            runs.append(run)
        else:
            if stage and not run['stage']:
                run['stage'] = stage
            if number is not None:
                run['round'] = number
            stamp = sample.get('stamp')
            if stamp is not None:
                run['first'] = stamp if run['first'] is None else min(run['first'], stamp)
                run['last'] = stamp if run['last'] is None else max(run['last'], stamp)
            if sample.get('utc'):
                run['last_utc'] = sample['utc']
        if stage:
            run['stages'].add(stage)
        if number is not None:
            run['rounds'].add(number)
        run['samples'] += 1
        sample['run'] = run
    for index, run in enumerate(runs, start=1):
        run['index'] = index
        run['start'] = run['first']
        run['end'] = runs[index]['first'] if index < len(runs) else None
    return runs


def _run_for_time(runs, stamp):
    if not runs:
        return None
    if stamp is None:
        return None
    chosen = runs[0]
    for run in runs:
        if run['start'] is not None and run['start'] <= stamp:
            chosen = run
        elif run['start'] is not None and run['start'] > stamp:
            break
    return chosen


def _run_for_row(row, record, runs, run_lines=(), run_ids=()):
    """Place a record into a run: own stage/round, event time, line, then id."""
    if not runs:
        return None
    stage, number = stage_of(record), native_round(record)
    if stage is not None or number is not None:
        matches = [run for run in runs
                   if (stage is None or stage in run['stages'])
                   and (number is None or number in run['rounds'])]
        if matches:
            stamp = _event_stamp(row)
            if stamp is not None:
                return min(matches, key=lambda run: _game_distance(run, stamp))
            return matches[0]
    stamp = _event_stamp(row)
    if stamp is not None:
        return _run_for_time(runs, stamp)
    line = _as_int(row.get('line_no'))
    part = row.get('part')
    if part in run_lines and line is not None:
        return min(run_lines[part],
                   key=lambda item: (abs(item[0] - line), item[0]))[1]
    row_id = _as_int(row.get('id'))
    if row_id is not None and run_ids:
        return min(run_ids,
                   key=lambda item: (abs(item[0] - row_id), item[0]))[1]
    return runs[0]


def game_id(episode, mode, number, first):
    raw = '%s\x00%s\x00%s\x00%s' % (
        episode or '', mode or 'none',
        'none' if number is None else number,
        '' if first is None else '%.6f' % first)
    return hashlib.sha1(raw.encode('utf-8', 'replace')).hexdigest()[:16]


# Phase names and numeric phase ids that denote the two SSS modes. Boss rounds
# are the tail of 防御, so they share the D prefix.
_PHASE_MODE = {4: 'D', 5: 'A', 6: 'D',
               'BATTLE': 'D', 'BOSS_BATTLE': 'D', 'HELP_BATTLE': 'A'}


def game_point(record):
    """Return ``(mode, round)`` for a lifecycle sample, or ``None``.

    The mode is ``A`` for 协防 (HELP_BATTLE) and ``D`` for 防御 (BATTLE and
    BOSS_BATTLE); the round is the native 局号. Preparation and loading
    samples carry no game point and only extend the neighbouring game.
    """
    data = record.get('data') if isinstance(record, dict) else None
    data = data if isinstance(data, dict) else {}
    sample = data.get('sample') if isinstance(data.get('sample'), dict) else {}
    context = sample.get('autochess_context')
    context = context if isinstance(context, dict) else {}
    phase = context.get('phase_name') or context.get('phase')
    number = _as_int(context.get('round'))
    mode = _PHASE_MODE.get(phase)
    if mode is None or number is None or number < 1:
        return None
    return mode, number


def _game_segments(samples):
    """Split ordered ``(stamp, mode, round, serial, utc)`` samples into games.

    A game is one 局号 inside its episode. Labels are therefore not unique:
    ``D3`` can appear in two episodes, or twice in one episode when the game
    process restarts and the round counter resets. The segment keeps the
    first/last sample time so seed placement stays deterministic.
    """
    ordered = sorted(samples, key=lambda item: (item[0], item[1], item[2]))
    segments = []
    for stamp, mode, number, serial, utc in ordered:
        if (segments and segments[-1]['mode'] == mode
                and segments[-1]['round'] == number):
            segments[-1]['last'] = max(segments[-1]['last'], stamp)
            if serial is not None and segments[-1]['serial'] is None:
                segments[-1]['serial'] = serial
            if utc:
                segments[-1]['last_utc'] = utc
            continue
        segments.append({'mode': mode, 'round': number, 'serial': serial,
                         'first': stamp, 'last': stamp,
                         'first_utc': utc, 'last_utc': utc})
    return segments


def _game_distance(segment, stamp):
    if stamp < segment['first']:
        return segment['first'] - stamp
    if stamp > segment['last']:
        return stamp - segment['last']
    return 0.0


def _pick_segment(matches, stamp):
    """Choose among same-label segments; labels repeat when rounds reset."""
    if not matches:
        return None
    if stamp is None:
        return matches[0]
    return min(matches, key=lambda segment: _game_distance(segment, stamp))


def _choose_game(segments, stamp, point, *, sample_id=None, sample_ids=()):
    """Pick the game a seed belongs to: its own 局号, time, then row order.

    Some gap records have no event time at all (``sample`` is null), so
    import time would put every one of them in the same game. Their row id is
    contiguous with the lifecycle samples from the same file, which gives a
    deterministic position even for those records. Labels are not unique, so
    same-label candidates are narrowed by the nearest sample's clock.
    """
    if not segments:
        return None
    nearest = None
    if sample_id is not None and sample_ids:
        nearest = min(sample_ids,
                      key=lambda item: (abs(item[0] - sample_id), item[0]))
    if point is not None:
        matches = [segment for segment in segments
                   if (segment['mode'], segment['round']) == point]
        if matches:
            if stamp is not None:
                return _pick_segment(matches, stamp)
            if nearest is not None and (nearest[1], nearest[2]) == point:
                return _pick_segment(matches, nearest[3])
            return matches[0]
    if stamp is not None:
        inside = [segment for segment in segments
                  if segment['first'] <= stamp <= segment['last']]
        if inside:
            return inside[0]
        return min(segments, key=lambda segment: _game_distance(segment, stamp))
    if nearest is not None:
        matches = [segment for segment in segments
                   if (segment['mode'], segment['round'])
                   == (nearest[1], nearest[2])]
        if matches:
            return _pick_segment(matches, nearest[3])
    return segments[0]


def issue_id(key):
    return hashlib.sha1(str(key).encode('utf-8', 'replace')).hexdigest()[:16]


def signature(rule, record):
    """A deterministic mechanism signature for one seed.

    The free-text agent ``cause`` is not used as a key: it contains addresses
    and timings. Structured fields make the class-tag issue one issue across
    runs and ASLR layouts, while a different delta or failure code stays a
    separate issue.
    """
    data = record.get('data') if isinstance(record, dict) else None
    data = data if isinstance(data, dict) else {}
    rule = rule or (record.get('kind') if isinstance(record, dict) else None) or 'unknown'

    if rule == 'battle-object-class-mismatch':
        read_error = data.get('read_error')
        diagnostic = read_error.get('diagnostic') if isinstance(read_error, dict) else None
        diagnostic = diagnostic if isinstance(diagnostic, dict) else {}
        actual = _as_int(diagnostic.get('actual_class'))
        expected = _as_int(diagnostic.get('expected_class'))
        sig = {'rule': rule}
        if actual is not None and expected is not None:
            sig['delta'] = actual - expected
            sig['expected_align'] = expected % 8
            sig['state'] = _as_int(diagnostic.get('state'))
            sig['expected_zero'] = expected == 0
        else:
            sig['diagnostic'] = 'missing'
        return sig

    if rule in ('capture-health-stale', 'capture-health-recovered'):
        # stale/recovered are two sides of one capture-health episode.
        return {'family': 'capture-health'}

    if rule == 'capture-pressure-high':
        async_capture = data.get('async_capture')
        async_capture = async_capture if isinstance(async_capture, dict) else {}
        return {
            'rule': rule,
            'failure_code': _as_int(async_capture.get('failure_code')),
            'phase': data.get('phase'),
        }

    if rule in ('gap-without-readable-error', 'lifecycle-entered-gap'):
        return {'rule': rule, 'reason': data.get('reason')}

    return {'rule': rule}


def issue_key(rule, sig):
    family = issue_family(rule, sig)
    return family + '|' + json.dumps(sig, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False)


# Rules that describe the same mechanism under different names. ``related_ids``
# may only union seeds inside one family: an agent often lists nearby events as
# "related", and merging a pressure spike or a clean stop into the class-tag
# issue would destroy exactly the independence these collections exist to keep.
_FAMILY = {
    'capture-health-stale': 'capture-health',
    'capture-health-recovered': 'capture-health',
    'capture-pressure-high': 'capture-pressure',
    'capture-pressure-failed': 'capture-pressure',
    'game-fps-critical': 'game-fps',
    'game-fps-low-episode': 'game-fps',
}


def issue_family(rule, sig):
    return sig.get('family') or _FAMILY.get(rule, rule)


def _key_quality(key):
    """Prefer a diagnostic-bearing key over a ``diagnostic: missing`` one.

    A union driven by ``related_ids`` can pull a record whose body lacks the
    structured diagnostic into a real mechanism. The issue key should stay the
    informative one; otherwise the issue would be labelled "missing" forever.
    """
    try:
        sig = json.loads(key.split('|', 1)[1])
    except (IndexError, TypeError, ValueError):
        return (0, 0, key)
    missing = 1 if sig.get('diagnostic') == 'missing' else 0
    return (missing, -len(sig), key)


_HUMAN = {
    'battle-object-class-mismatch': '战斗对象类字低 tag 位被精确比较拒绝',
    'capture-pressure-high': '原生采集积压峰值',
    'capture-health-stale': '采集健康 stale',
    'capture-health-recovered': '采集健康 recovered',
    'capture-health': '采集健康 stale/recovered',
    'gap-without-readable-error': '无 read_error 的 gap',
    'lifecycle-entered-gap': '生命周期进入 gap',
    'game-fps-critical': '低帧率窗口',
    'game-fps-low-episode': '低帧率持续区间',
}


def human_label(rule):
    return _HUMAN.get(rule, rule or '未命名机理')


def _evidence(row):
    raw = row.get('agent_evidence')
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _stamp(row):
    value = row.get('log_time')
    if value is None:
        value = row.get('ingested')
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _event_stamp(row):
    """Event time only; ``None`` must not fall back to import time here."""
    value = row.get('log_time')
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _utc(row):
    value = row.get('utc')
    return str(value) if isinstance(value, str) and value else None


def _new_episode(session, feed, *, run=None, stage=None, run_index=None,
                 run_total=1, start=None, first=None, last=None,
                 first_utc=None, last_utc=None):
    parts = [session or run or '未知会话',
             ('feed ' + feed[:8]) if feed else '未定位 feed']
    if stage:
        parts.append(short_stage(stage))
    if feed and run_total > 1 and run_index:
        parts.append('run %d' % run_index)
    return {
        'id': episode_id(session, feed, start),
        'session_key': session,
        'run': run,
        'feed': feed,
        'stage': stage,
        'label': ' / '.join(parts),
        'first': first,
        'last': last,
        'first_utc': first_utc,
        'last_utc': last_utc,
        'generations': set(),
        'seeds': [],
        'issues': set(),
        'tags': Counter(),
    }


def _ensure_episode(episodes, session, feed, run, row, feed_runs):
    start = run['start'] if run is not None else None
    key = (session, feed, start)
    item = episodes.get(key)
    if item is None:
        stamp = _event_stamp(row)
        item = _new_episode(
            session, feed, run=row.get('run'),
            stage=run['stage'] if run is not None else None,
            run_index=run['index'] if run is not None else None,
            run_total=len(feed_runs), start=start,
            first=stamp, last=stamp,
            first_utc=_utc(row), last_utc=_utc(row))
        episodes[key] = item
    return key, item


def _bump_episode(item, stamp, utc):
    if stamp is not None:
        item['first'] = stamp if item['first'] is None else min(item['first'], stamp)
        item['last'] = stamp if item['last'] is None else max(item['last'], stamp)
    if utc:
        item['first_utc'] = utc if item['first_utc'] is None else min(item['first_utc'], utc)
        item['last_utc'] = utc if item['last_utc'] is None else max(item['last_utc'], utc)


def _choose_episode(row, episodes, gen_feed, feed_part, runs, run_lines,
                    run_ids):
    session = session_key(row.get('run'))
    record = _loads(row.get('body'))
    feed, generation = feed_generation(record)
    feed = feed or row.get('feed')
    if generation is None:
        generation = _as_int(row.get('generation'))

    if not feed and generation is not None:
        feed = gen_feed.get((session, generation))
    if not feed:
        found = feed_part.get(row.get('part'))
        if found and found[0] == session:
            feed = found[1]

    if isinstance(feed, str) and feed:
        feed_runs = runs.get((session, feed), [])
        run = _run_for_row(row, record, feed_runs,
                           run_lines.get((session, feed), {}),
                           run_ids.get((session, feed), []))
        key, item = _ensure_episode(episodes, session, feed, run, row, feed_runs)
        _bump_episode(item, _event_stamp(row), _utc(row))
        return key

    stamp = _event_stamp(row)
    if stamp is None:
        stamp = _stamp(row)
    if stamp is not None:
        inside = [key for key, item in episodes.items()
                  if key[0] == session and item['first'] is not None
                  and item['first'] <= stamp <= item['last']]
        if inside:
            return min(inside, key=lambda key: abs(
                (episodes[key]['first'] or stamp) - stamp))
        nearest = [key for key in episodes if key[0] == session
                   and episodes[key]['first'] is not None]
        if nearest:
            return min(nearest, key=lambda key: min(
                abs((episodes[key]['first'] or stamp) - stamp),
                abs((episodes[key]['last'] or stamp) - stamp)))

    key = (session, None, None)
    if key not in episodes:
        item = _new_episode(session, None, run=row.get('run'),
                            first=stamp, last=stamp,
                            first_utc=_utc(row), last_utc=_utc(row))
        episodes[key] = item
    return key


def derive(connection, *, now=None, version=GROUPS_VERSION):
    """Rebuild ``episode``/``issue`` and the links on seed rows.

    Caller holds the database lock. Seeds, episodes and issues are read from
    ``kept``; ``raw`` is also consulted for recent lifecycle samples so game
    windows keep their battle serials. The function updates derived tables and
    the link columns, and never touches a seed's body, rule or agent verdict.
    """
    now = time.time() if now is None else float(now)
    lifecycle = [dict(row) for row in connection.execute(
        "SELECT id, run, feed, generation, part, line_no, log_time, utc, "
        "ingested, body FROM kept WHERE kind = 'lifecycle_observation' "
        "ORDER BY id")]
    # Raw lifecycle samples are still available for recent captures and give
    # the game windows better coverage than retained context alone. They are
    # only read for their serial; their ids never update a kept row.
    raw_lifecycle = [dict(row) for row in connection.execute(
        "SELECT run, feed, part, line_no, log_time, utc, body FROM raw "
        "WHERE kind = 'lifecycle_observation' ORDER BY id")]
    seeds = [dict(row) for row in connection.execute(
        "SELECT id, run, feed, generation, part, line_no, log_time, utc, "
        "ingested, kind, rule, body, agent_tag, agent_at, agent_confidence, "
        "agent_evidence FROM kept WHERE seed = 1 ORDER BY id")]

    episodes = {}
    gen_feed = {}
    feed_part = {}
    game_samples = {}
    game_sample_ids = {}
    lifecycle_updates = []

    # First pass: collect lifecycle samples per feed and split the feed into
    # 卫戍大局 runs. A feed can keep capturing across a run boundary, so one
    # feed may hold the tail of one run and the whole next run.
    feed_samples = {}
    kept_run = {}
    for source, rows in (('kept', lifecycle), ('raw', raw_lifecycle)):
        for row in rows:
            record = _loads(row.get('body'))
            feed, _generation = feed_generation(record)
            feed = feed or row.get('feed')
            if not feed:
                continue
            session = session_key(row.get('run'))
            stage = stage_of(record)
            number = native_round(record)
            if stage is None and number is None:
                continue
            sample = {
                'stamp': _event_stamp(row), 'stage': stage, 'round': number,
                'part': row.get('part'), 'line': _as_int(row.get('line_no')),
                'id': row.get('id') if source == 'kept' else None,
                'utc': _utc(row), 'feed': feed, 'session': session,
            }
            feed_samples.setdefault((session, feed), []).append(sample)
            if source == 'kept' and row.get('id') is not None:
                kept_run[row['id']] = sample

    runs = {key: _run_segments(samples)
            for key, samples in feed_samples.items()}

    # Line and kept-row-id maps let clock-less records land in the right run.
    run_lines = {}
    run_ids = {}
    for (session, feed), samples in feed_samples.items():
        for sample in samples:
            run = sample.get('run')
            if run is None:
                continue
            part = sample.get('part')
            if part:
                feed_part.setdefault(part, (session, feed))
                if sample.get('line') is not None:
                    run_lines.setdefault((session, feed), {}).setdefault(
                        part, []).append((sample['line'], run))
            if sample.get('id') is not None:
                run_ids.setdefault((session, feed), []).append(
                    (sample['id'], run))
    for row in lifecycle:
        session = session_key(row['run'])
        record = _loads(row['body'])
        feed, generation = feed_generation(record)
        feed = feed or row.get('feed')
        if generation is None:
            generation = _as_int(row.get('generation'))
        stamp, utc = _stamp(row), _utc(row)
        if feed:
            feed_runs = runs.get((session, feed), [])
            sample = kept_run.get(row['id'])
            run = sample.get('run') if sample is not None else None
            if run is None:
                run = _run_for_row(row, record, feed_runs,
                                   run_lines.get((session, feed), {}),
                                   run_ids.get((session, feed), []))
            key, item = _ensure_episode(episodes, session, feed, run, row,
                                        feed_runs)
            _bump_episode(item, stamp, utc)
            if generation is not None:
                item['generations'].add(generation)
                gen_feed.setdefault((session, generation), feed)
            point = game_point(record)
            if point is not None:
                game_sample_ids.setdefault(key, []).append(
                    (row['id'], point[0], point[1], stamp))
                if stamp is not None:
                    game_samples.setdefault(key, []).append(
                        (stamp, point[0], point[1], battle_serial(record), utc))
        if feed != row.get('feed') or generation != row.get('generation'):
            lifecycle_updates.append((feed, generation, row['id']))

    for row in raw_lifecycle:
        session = session_key(row.get('run'))
        record = _loads(row.get('body'))
        feed, _generation = feed_generation(record)
        feed = feed or row.get('feed')
        if not feed:
            continue
        stamp = _event_stamp(row)
        point = game_point(record)
        if point is None or stamp is None:
            continue
        feed_runs = runs.get((session, feed), [])
        run = _run_for_row(row, record, feed_runs,
                           run_lines.get((session, feed), {}),
                           run_ids.get((session, feed), []))
        key, _item = _ensure_episode(episodes, session, feed, run, row,
                                     feed_runs)
        game_samples.setdefault(key, []).append(
            (stamp, point[0], point[1], battle_serial(record), _utc(row)))

    seed_episode = {}
    seed_updates = []
    for row in seeds:
        key = _choose_episode(row, episodes, gen_feed, feed_part,
                              runs, run_lines, run_ids)
        seed_episode[row['id']] = key
        item = episodes[key]
        item['seeds'].append(row['id'])
        _bump_episode(item, _event_stamp(row), _utc(row))
        item['tags'][row.get('agent_tag') or 'unjudged'] += 1
        record = _loads(row.get('body'))
        feed, generation = feed_generation(record)
        feed = feed or row.get('feed')
        generation = _as_int(row.get('generation')) if generation is None else generation
        if feed != row.get('feed') or generation != row.get('generation'):
            seed_updates.append((feed, generation, row['id']))

    # Game membership: one game per battle serial window inside the episode.
    # Lifecycle seeds carry their own serial; FPS, health and pressure records
    # are placed by time. An episode without lifecycle coverage still gets one
    # explicit "未定位" game so the hierarchy never drops a seed.
    seed_rows = {row['id']: row for row in seeds}
    game_segments = {}
    for key, item in episodes.items():
        if not item['seeds']:
            continue
        segments = _game_segments(game_samples.get(key, []))
        if not segments:
            stamps = [stamp for stamp in (_stamp(seed_rows[seed_id])
                                          for seed_id in item['seeds'])
                      if stamp is not None]
            segments = [{'mode': None, 'round': None, 'serial': None,
                         'first': min(stamps) if stamps else None,
                         'last': max(stamps) if stamps else None,
                         'first_utc': None, 'last_utc': None}]
        game_segments[key] = segments

    seed_game = {}
    for key, item in episodes.items():
        segments = game_segments.get(key)
        if not segments:
            continue
        sample_ids = game_sample_ids.get(key, [])
        for seed_id in item['seeds']:
            row = seed_rows[seed_id]
            record = _loads(row.get('body'))
            segment = _choose_game(segments, _event_stamp(row),
                                   game_point(record),
                                   sample_id=row['id'], sample_ids=sample_ids)
            if segment is not None:
                seed_game[seed_id] = (item['id'], segment)

    # Issue membership: deterministic signature groups, then the agent's
    # explicit related_ids union them. Pending seeds are included so the issue
    # is a complete mechanism collection; judged_count/pending_count show how
    # much of it the agent has filtered.
    info = {}
    for row in seeds:
        rule = row.get('rule') or row.get('kind') or 'unknown'
        record = _loads(row.get('body'))
        sig = signature(rule, record)
        key = issue_key(rule, sig)
        info[row['id']] = {'key': key, 'rule': rule, 'sig': sig, 'row': row}

    parent = {item['key']: item['key'] for item in info.values()}

    def find(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(left, right):
        left, right = find(left), find(right)
        if left != right:
            if right < left:
                left, right = right, left
            parent[right] = left

    for row in seeds:
        item = info.get(row['id'])
        if item is None:
            continue
        for related in _evidence(row).get('related_ids') or ():
            other = info.get(related) if isinstance(related, int) else None
            if other is not None and (
                    issue_family(item['rule'], item['sig'])
                    == issue_family(other['rule'], other['sig'])):
                union(item['key'], other['key'])

    grouped = {}
    for seed_id, item in info.items():
        grouped.setdefault(find(item['key']), []).append(seed_id)

    by_key = {}
    for members in grouped.values():
        canonical = min((info[seed_id]['key'] for seed_id in members),
                        key=_key_quality)
        by_key.setdefault(canonical, []).extend(members)

    issues = {}
    seed_issue = {}
    rank = {'root-cause': 0, 'signal': 1, 'unknown': 2, 'noise': 3, None: 4}

    for key, members in by_key.items():
        rep = min(members, key=lambda seed_id: (
            rank.get(info[seed_id]['row'].get('agent_tag'), 4),
            -(info[seed_id]['row'].get('agent_confidence') or 0.0),
            seed_id))
        rep_info = info[rep]
        canonical_info = next((info[seed_id] for seed_id in members
                               if info[seed_id]['key'] == key), rep_info)
        issue_rule = canonical_info['sig'].get('family') or canonical_info['rule']
        rep_row = rep_info['row']
        evidence = _evidence(rep_row)
        cause = evidence.get('cause')
        if isinstance(cause, str):
            cause = ' '.join(cause.split())[:240]
        tags = Counter(info[seed_id]['row'].get('agent_tag') or 'unjudged'
                       for seed_id in members)
        if tags.get('root-cause'):
            severity = 'root-cause'
        elif tags.get('signal'):
            severity = 'signal'
        elif tags.get('unknown'):
            severity = 'unknown'
        elif tags.get('noise'):
            severity = 'noise'
        else:
            severity = 'pending'
        stamps = [stamp for stamp in (_stamp(info[seed_id]['row']) for seed_id in members)
                  if stamp is not None]
        utcs = [utc for utc in (_utc(info[seed_id]['row']) for seed_id in members) if utc]
        episode_ids = {episode_id(*seed_episode[seed_id]) for seed_id in members}
        judged = sum(1 for seed_id in members
                     if info[seed_id]['row'].get('agent_at') is not None)
        issue = {
            'id': issue_id(key),
            'key': key,
            'rule': issue_rule,
            'label': cause or human_label(issue_rule),
            'signature': json.dumps(canonical_info['sig'], ensure_ascii=False,
                                    sort_keys=True, separators=(',', ':')),
            'severity': severity,
            'seed_count': len(members),
            'judged_count': judged,
            'pending_count': len(members) - judged,
            'episode_count': len(episode_ids),
            'first': min(stamps) if stamps else None,
            'last': max(stamps) if stamps else None,
            'first_utc': min(utcs) if utcs else None,
            'last_utc': max(utcs) if utcs else None,
            'tags': json.dumps(dict(tags), ensure_ascii=False, sort_keys=True),
            'seeds': list(members),
        }
        issues[issue['id']] = issue
        for seed_id in members:
            seed_issue[seed_id] = issue['id']

    games = {}
    for seed_id, (episode, segment) in seed_game.items():
        gid = game_id(episode, segment['mode'], segment['round'],
                      segment['first'])
        game = games.get(gid)
        if game is None:
            game = {
                'id': gid,
                'episode_id': episode,
                'label': ('%s%d' % (segment['mode'], segment['round'])
                          if segment['mode'] is not None else 'game 未定位'),
                'mode': segment['mode'],
                'round': segment['round'],
                'serial': segment['serial'],
                'first': segment['first'],
                'last': segment['last'],
                'first_utc': segment['first_utc'],
                'last_utc': segment['last_utc'],
                'seeds': [],
                'issues': set(),
                'tags': Counter(),
            }
            games[gid] = game
        game['seeds'].append(seed_id)
        row = seed_rows[seed_id]
        _bump_episode(game, _event_stamp(row), _utc(row))
        game['tags'][row.get('agent_tag') or 'unjudged'] += 1
        if seed_issue.get(seed_id):
            game['issues'].add(seed_issue[seed_id])

    for game in games.values():
        game['seed_count'] = len(game['seeds'])
        game['issue_count'] = len(game['issues'])
        game['tags_json'] = json.dumps(dict(game['tags']), ensure_ascii=False,
                                       sort_keys=True)

    for item in episodes.values():
        counts = Counter(seed_issue.get(seed_id) for seed_id in item['seeds']
                         if seed_issue.get(seed_id))
        item['issues'] = set(counts)
        item['issue_count'] = len(counts)
        item['seed_count'] = len(item['seeds'])
        item['tags_json'] = json.dumps(dict(item['tags']), ensure_ascii=False,
                                       sort_keys=True)
        item['generations_json'] = json.dumps(sorted(item['generations']))

    # Only episodes that hold seeds are seed collections. Feed windows without
    # a retained seed are still used for assignment above, but are not listed.
    listed = {key: item for key, item in episodes.items() if item['seeds']}

    db = connection
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('DELETE FROM episode')
        db.execute('DELETE FROM game')
        db.execute('DELETE FROM issue')
        if listed:
            db.executemany(
                'INSERT INTO episode (id, session_key, run, feed, stage, label, '
                'first_log_time, last_log_time, first_utc, last_utc, generations, '
                'seed_count, issue_count, tags, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [(item['id'], item['session_key'], item['run'], item['feed'],
                  item['stage'], item['label'], item['first'], item['last'],
                  item['first_utc'], item['last_utc'], item['generations_json'],
                  item['seed_count'], item['issue_count'], item['tags_json'], now)
                 for item in listed.values()])
        if games:
            db.executemany(
                'INSERT INTO game (id, episode_id, label, mode, round, serial, '
                'first_log_time, last_log_time, first_utc, last_utc, seed_count, '
                'issue_count, tags, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [(item['id'], item['episode_id'], item['label'], item['mode'],
                  item['round'], item['serial'], item['first'], item['last'],
                  item['first_utc'], item['last_utc'], item['seed_count'],
                  item['issue_count'], item['tags_json'], now)
                 for item in games.values()])
        if issues:
            db.executemany(
                'INSERT INTO issue (id, key, rule, label, signature, severity, '
                'seed_count, judged_count, pending_count, episode_count, '
                'first_log_time, last_log_time, first_utc, last_utc, tags, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [(item['id'], item['key'], item['rule'], item['label'],
                  item['signature'], item['severity'], item['seed_count'],
                  item['judged_count'], item['pending_count'], item['episode_count'],
                  item['first'], item['last'], item['first_utc'], item['last_utc'],
                  item['tags'], now)
                 for item in issues.values()])
        if seed_updates:
            db.executemany('UPDATE kept SET feed = ?, generation = ? WHERE id = ?',
                           seed_updates)
        if lifecycle_updates:
            db.executemany('UPDATE kept SET feed = ?, generation = ? WHERE id = ?',
                           lifecycle_updates)
        db.executemany(
            'UPDATE kept SET episode_id = ?, issue_id = ?, game_id = ? WHERE id = ?',
            [(episode_id(*seed_episode[seed_id]), seed_issue.get(seed_id),
              game_id(seed_game[seed_id][0], seed_game[seed_id][1]['mode'],
                      seed_game[seed_id][1]['round'],
                      seed_game[seed_id][1]['first'])
              if seed_id in seed_game else None, seed_id)
             for seed_id in seed_episode])
        db.execute("INSERT INTO state (name, value) VALUES ('groups_dirty', '0') "
                   "ON CONFLICT(name) DO UPDATE SET value = '0'")
        db.execute("INSERT INTO state (name, value) VALUES ('groups_updated_at', ?) "
                   "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                   (str(now),))
        db.execute("INSERT INTO state (name, value) VALUES ('groups_version', ?) "
                   "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                   (str(version),))
        db.execute('COMMIT')
    except Exception:
        db.execute('ROLLBACK')
        raise

    return {
        'episodes': len(listed),
        'games': len(games),
        'issues': len(issues),
        'seeds': len(seeds),
        'updated_at': now,
    }
