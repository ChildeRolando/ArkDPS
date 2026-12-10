"""Command line for the log triage service.

Run it directly; ``tools/`` is not a package:

    python tools\\log_triage\\cli.py watch
    python tools\\log_triage\\cli.py stats
    python tools\\log_triage\\cli.py search "battle_object_class_mismatch"
    python tools\\log_triage\\cli.py episode 1234
    python tools\\log_triage\\cli.py mark 12 13 --resolved
    python tools\\log_triage\\cli.py import
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import unicodedata
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import db as _db
import discovery
import incident
import rules as _rules
import selector
from analyser import analyser_from_config
from keeper import RuleSink
from tailer import Tailer

CONFIG_NAME = 'triage.config.json'

DEFAULT_CONFIG = {
    'captures': [],
    'discover_roots': None,
    'discover_seconds': 8.0,
    'workspace': None,
    'database': 'triage.db',
    'poll_seconds': 10.0,
    'raw_seconds': _db.RAW_SECONDS_DEFAULT,
    'alert_bytes': _db.ALERT_BYTES_DEFAULT,
    'limit_bytes': _db.LIMIT_BYTES_DEFAULT,
    'context_before': _db.CONTEXT_BEFORE_DEFAULT,
    'context_after': _db.CONTEXT_AFTER_DEFAULT,
    'rules': 'rules.json',
}


def load_config(explicit=None):
    """Read ``triage.config.json``; fall back to built-in defaults."""
    path = Path(explicit) if explicit else _HERE / CONFIG_NAME
    config = dict(DEFAULT_CONFIG)
    if path.is_file():
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError('配置文件必须是 JSON 对象：%s' % path)
        config.update({k: v for k, v in data.items() if v is not None})
        config['_path'] = str(path)
    else:
        config['_path'] = str(path)
    base = path.parent

    def resolve(value):
        if not value:
            return ''
        candidate = Path(value)
        return str(candidate if candidate.is_absolute() else base / candidate)

    # `captures` may be one path or a list; both are normalised to a list.
    raw_captures = config.get('captures') or []
    if isinstance(raw_captures, str):
        raw_captures = [raw_captures] if raw_captures.strip() else []
    config['captures'] = [resolve(item) for item in raw_captures if item]
    roots = config.get('discover_roots')
    if roots is None:
        config['discover_roots'] = None
    else:
        if isinstance(roots, str):
            roots = [roots]
        config['discover_roots'] = [resolve(item) for item in roots if item]
    config['database'] = resolve(config['database'])
    config['rules'] = resolve(config['rules'])
    if config.get('workspace'):
        config['workspace'] = resolve(config['workspace'])
    return config


def open_db(config):
    return _db.TriageDB(config['database'],
                        raw_seconds=float(config['raw_seconds']),
                        alert_bytes=int(config['alert_bytes']),
                        limit_bytes=int(config['limit_bytes']))


def build_tailer(config, database, rules_path=None, captures=None):
    rules = _rules.load_rules(rules_path or config['rules'])
    sink = RuleSink(database, rules, before=int(config['context_before']),
                    after=int(config['context_after']))
    roots = list(config['captures']) if captures is None else list(captures)
    tailer = Tailer(roots, database,
                    poll_seconds=float(config['poll_seconds']), sink=sink)
    return tailer, sink, rules


def require_captures(config):
    if not config['captures']:
        raise SystemExit(
            '未配置采集目录。在 %s 里写 "captures": ["<captures 目录>", ...]，'
            '或改用 discover_roots 让工具自动发现。' % config['_path'])
    missing = [path for path in config['captures'] if not Path(path).is_dir()]
    if missing:
        raise SystemExit('采集目录不存在：%s' % '、'.join(missing))


def resolve_captures(config, *, interactive=None):
    """Decide which directories to watch for this run.

    Interactive terminals get a menu built from discovery, because more than one
    build is usually installed and guessing would either miss evidence or drag
    in stale builds. Without a terminal the configured list is used as-is: a
    service must never block on a prompt.
    """
    if interactive is None:
        interactive = sys.stdin.isatty()
    configured = list(config['captures'])
    roots = config.get('discover_roots')
    if roots is None:
        roots = discovery.default_roots()
    if not interactive:
        return configured if configured else discovery_roots_only(roots, config)
    chosen, candidates = selector.choose_for_run(
        roots, configured=configured,
        budget_seconds=_discover_seconds(config))
    if chosen:
        return chosen
    return discovery_roots_only(roots, config)


def _discover_seconds(config):
    try:
        return float(config.get('discover_seconds') or 8.0)
    except (TypeError, ValueError):
        return 8.0


def discovery_roots_only(roots, config=None):
    """Everything discovery finds, for non-interactive runs with no config."""
    seconds = _discover_seconds(config) if config else 8.0
    entries, _truncated = discovery.discover(roots, budget_seconds=seconds)
    return [entry['path'] for entry in entries if entry.get('path')]


def status_line(config, database, rules, analyser=None):
    """The one-line status panel, safe to call from any thread."""
    analyse_rules = None
    if analyser is not None:
        analyse_rules = analyser.only_severity or None
    return database.status_line(rule_ids=[rule.id for rule in rules],
                                analyse_rules=analyse_rules)


def render_panel(database, rules, analyser, *, since=None):
    """A redrawn panel: cleared screen, figures, agent state, then history.

    Redrawing needs a terminal. When stdout is a pipe or a file (redirected to a
    log), the escape codes would fill it with junk, so the caller falls back to
    the line mode.
    """
    analyse_rules = None
    if analyser is not None:
        analyse_rules = analyser.only_severity or None
    snap = database.status(rule_ids=[rule.id for rule in rules],
                           analyse_rules=analyse_rules)
    counters, budget = snap['counters'], snap['budget']
    mib, gib = 1024 ** 2, 1024 ** 3
    tags = snap['agent_tags']

    def size(value):
        return ('%.1f MB' % (value / mib)) if value >= 100 * mib else ('%.0f KB' % (value / 1024))

    busy = analyser.busy() if analyser is not None else None
    if analyser is None:
        agent_state = '无分析器'
    elif not analyser.arm.available:
        agent_state = '未启用（%s）' % (analyser.arm.resolve_error or '手臂关闭')
    elif busy is not None:
        agent_state = '正在分析事件组 %d（%.0f 秒）' % busy
    else:
        agent_state = '空闲'

    pct = 100.0 * budget['kept_bytes'] / max(budget['kept_limit_bytes'], 1)
    bar_width = 28
    filled = min(bar_width, int(bar_width * pct / 100.0))
    bar = '█' * filled + '░' * (bar_width - filled)

    lines = [
        'ArkDPS 日志分诊',
        '─' * 72,
        '  已扫描日志   %10d 行' % counters['lines_scanned'],
        '  已入库       %10d 条' % counters['records_ingested'],
        '  发现错误     %10d 组' % counters['errors_found'],
        '  永久留存     %10d 条' % counters['kept_records'],
        '─' * 72,
        '  已分析       %10d 组   失败 %d' % (counters['analysed'],
                                              counters['analysis_failed']),
        '  待分析       %10d 组%s' % (
            snap['seeds_unjudged'],
            ('（另有 %d 组规则未启用）' % snap['seeds_excluded']
             if snap['seeds_excluded'] else '')),
        '  Agent        %s' % agent_state,
        '─' * 72,
        '  临时存储     %10s / %d 分钟窗口' % (size(budget['raw_bytes']),
                                            budget['raw_seconds'] // 60),
        '  永久存储     %10s  [%s] %.1f%% of %.0f GB'
        % (size(budget['kept_bytes']), bar, pct, budget['kept_limit_bytes'] / gib),
        '─' * 72,
        '  标签         ' + ('  '.join('%s %d' % (tag, count)
                                       for tag, count in sorted(tags.items()) if count)
                              or '（暂无）'),
    ]
    if since is not None:
        lines.append('  运行时长     %d 分 %02d 秒' % divmod(int(since), 60))
    return '\n'.join(lines)


def _char_width(char):
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1


def _fit(text, width):
    """Truncate ``text`` to ``width`` terminal columns so a line cannot wrap."""
    if width <= 0:
        return ''
    used = 0
    for index, char in enumerate(text):
        used += _char_width(char)
        if used > width:
            return text[:index]
    return text


def _display_width(text):
    return sum(_char_width(char) for char in text)


def _rows(text, width):
    """How many physical terminal rows ``text`` occupies at ``width`` columns."""
    if width <= 0:
        return 1
    total = 0
    for line in text.split('\n'):
        used = _display_width(line)
        total += max(1, -(-used // width))
    return total


class LivePanel:
    """Redraws one block in place instead of appending a new one each time.

    Interactive CLIs move the cursor back to the top of their block and rewrite
    the lines underneath. Appending a fresh screen (or clearing the whole
    terminal) makes a recorded session a wall of repeated frames and makes the
    scrollback useless.

    Three details that matter:

    * Each line is erased to end-of-line before being written, so a shorter
      replacement does not leave the tail of the longer one behind.
    * A frame identical to the previous one is not written at all. A panel that
      only redraws when a figure actually changes stays quiet when idle.
    * Every line is truncated to the terminal width first. A wrapped line
      occupies two physical rows, so the cursor-up count would no longer match
      the frame and old rows would be left behind — which is exactly how a
      banner holding 110-character capture paths left a column of stale
      "运行时长" lines. Stops counting code points, not columns: CJK labels are
      two columns wide.
    """

    def __init__(self, stream=None, width=None):
        self.stream = stream if stream is not None else sys.stdout
        self.fixed_width = width
        self.drawn = 0
        self.last = None

    def _width(self):
        if self.fixed_width:
            return int(self.fixed_width)
        try:
            return os.get_terminal_size(self.stream.fileno()).columns
        except (AttributeError, OSError, ValueError):
            return shutil.get_terminal_size((80, 24)).columns

    def draw(self, text):
        width = self._width()
        fitted = '\n'.join(_fit(line, width) for line in text.split('\n'))
        if fitted == self.last:
            return False
        lines = fitted.split('\n')
        out = []
        if self.drawn:
            # The cursor sits on the frame's last row, so reaching its first
            # row takes rows-1 steps, not rows. Moving up rows drifted the whole
            # block one row north on every tick until it hit the screen top,
            # leaving each frame's last line behind as a column of stale
            # "运行时长" rows.
            rows = _rows(self.last, width)
            if rows > 1:
                out.append('\x1b[%dA' % (rows - 1))
        for index, line in enumerate(lines):
            out.append('\r\x1b[2K' + line)
            if index < len(lines) - 1:
                out.append('\n')
        # Erase anything the new frame does not cover (shrunken frame, or rows
        # left over from an earlier drift), down to the end of the screen.
        out.append('\x1b[J')
        self.last = fitted
        self.drawn = len(lines)
        out.append('\r')
        self.stream.write(''.join(out))
        self.stream.flush()
        return True

    def finish(self, text=None):
        """Leave the block in its final state and let the cursor sit below it."""
        if text is not None:
            self.draw(text)
        self.stream.write('\n')
        self.stream.flush()
        self.drawn = 0
        self.last = None


def cmd_watch(args):
    config = load_config(args.config)
    captures = resolve_captures(config,
                                interactive=False if args.no_prompt else None)
    captures = [path for path in captures if Path(path).is_dir()]
    if not captures:
        raise SystemExit('没有可监视的采集目录。用 --discover-only 看看自动发现了什么，'
                         '或在 %s 里配置 captures。' % config['_path'])
    print('监视 %d 个目录：' % len(captures), flush=True)
    for path in captures:
        print('  %s' % path, flush=True)
    with open_db(config) as database:
        tailer, sink, rules = build_tailer(config, database, captures=captures)
        analyser = analyser_from_config(config, database,
                                        on_error=lambda message: print(message, flush=True))
        interactive = sys.stdout.isatty() and not args.once
        stop_panel = threading.Event()
        started = time.monotonic()
        panel = LivePanel() if interactive else None

        def frame():
            return render_panel(database, rules, analyser,
                                since=time.monotonic() - started)

        def banner():
            lines = ['监视 %d 个目录' % len(captures)]
            for path in captures:
                lines.append('  ' + path)
            lines.append('数据库 %s' % config['database'])
            lines.append('出厂规则 %d 条，轮询 %.1f s'
                         % (len(rules), tailer.poll_seconds))
            if analyser.arm is not None and analyser.arm.available:
                lines.append('分析手臂 %s/%s，每 %.0f s 取 %d 条'
                             % (analyser.arm.name, analyser.arm.model,
                                analyser.interval, analyser.batch))
            lines.append('面板每 %.0f s 刷新；按 Ctrl+C 停止。' % args.status_seconds)
            return '\n'.join(lines)

        if interactive:
            panel.draw(banner() + '\n\n' + frame())
        else:
            print(banner(), flush=True)
            if not args.once:
                print('输出被重定向，改用逐行状态。', flush=True)

        analyser.start()

        def paint():
            while not stop_panel.wait(args.status_seconds):
                try:
                    if interactive:
                        # Rewrite the same block in place. The frame includes the
                        # elapsed time, so it differs each tick; nothing is
                        # appended and the scrollback stays clean.
                        panel.draw(banner() + '\n\n' + frame())
                    else:
                        print(status_line(config, database, rules, analyser),
                              flush=True)
                except Exception as exc:
                    print('状态面板异常：%s: %s' % (type(exc).__name__, exc), flush=True)

        if not args.once:
            threading.Thread(target=paint, name='triage-panel', daemon=True).start()
        try:
            tailer.watch(once=args.once)
        except KeyboardInterrupt:
            pass
        finally:
            stop_panel.set()
            analyser.stop()
            if interactive:
                panel.finish(banner() + '\n\n' + frame() + '\n\n已停止。')
            else:
                print('\n已停止。最终状态：', flush=True)
                print(render_panel(database, rules, analyser,
                                   since=time.monotonic() - started), flush=True)
            if analyser.counts['judged'] or analyser.counts['failed']:
                print('本次分析：判定 %(judged)d，失败 %(failed)d，跳过 %(skipped)d'
                      % analyser.counts, flush=True)
    return 0


def cmd_discover(args):
    """List the capture directories discovery can see, with enough to choose."""
    config = load_config(args.config)
    roots = args.roots or config.get('discover_roots') or discovery.default_roots()
    cut = []
    entries, truncated = discovery.discover(
        roots, budget_seconds=_discover_seconds(config),
        on_error=lambda _e: None, truncated_roots=cut)
    if not entries:
        print('未发现采集目录。搜索范围：%s' % '、'.join(str(root) for root in roots))
        return 1
    configured = {str(Path(path)) for path in config['captures']}
    for index, entry in enumerate(entries, 1):
        mark = '*' if str(Path(entry['path'])) in configured else ' '
        print('%s%s' % (mark, selector._format_row(index, entry)))
        print('    %s' % entry['path'])
    if truncated:
        print('\n（搜索超时，未扫完：%s；用 --roots 缩小范围或调大 '
              'discover_seconds）' % '、'.join(str(root) for root in cut))
    print('\n* = 配置里已选。用 --roots 改搜索范围。')
    return 0


def cmd_status(args):
    config = load_config(args.config)
    rules = _rules.load_rules(config['rules'])
    section = config.get('analysis') or {}
    analyse_rules = section.get('only_rules') or None
    with open_db(config) as database:
        print(json.dumps(database.status(rule_ids=[rule.id for rule in rules],
                                         analyse_rules=analyse_rules),
                         indent=2, ensure_ascii=False))
    return 0


def cmd_analyse(args):
    """Judge unlabelled seeds once, on demand, and report what was decided."""
    config = load_config(args.config)
    with open_db(config) as database:
        analyser = analyser_from_config(config, database,
                                        on_error=lambda message: print(message, flush=True))
        if not analyser.arm.available:
            print('分析手臂不可用：%s' % (analyser.arm.resolve_error or '未启用'), flush=True)
            return 2
        analyser.interval = 0
        for _ in range(max(1, args.rounds)):
            worked = analyser.run_once()
            if not worked:
                break
        print(json.dumps(analyser.counts, ensure_ascii=False), flush=True)
    return 0


def cmd_annotations(args):
    config = load_config(args.config)
    with open_db(config) as database:
        print(json.dumps(database.annotation_stats(), indent=2, ensure_ascii=False))
    return 0


def cmd_group(args):
    """Rebuild the two independent seed collections and report the counts."""
    config = load_config(args.config)
    with open_db(config) as database:
        print(json.dumps(database.derive_groups(), indent=2, ensure_ascii=False))
    return 0


def cmd_seed_fps(args):
    """Repair a database whose FPS rule seeded one event group per second."""
    config = load_config(args.config)
    with open_db(config) as database:
        print(json.dumps(database.seed_fps_windows(), indent=2,
                         ensure_ascii=False))
    return 0


def cmd_episodes(args):
    config = load_config(args.config)
    with open_db(config) as database:
        print(json.dumps(database.episodes(limit=args.limit),
                         indent=2, ensure_ascii=False))
    return 0


def cmd_issues(args):
    config = load_config(args.config)
    with open_db(config) as database:
        print(json.dumps(database.issues(limit=args.limit),
                         indent=2, ensure_ascii=False))
    return 0


def cmd_import(args):
    config = load_config(args.config)
    captures = (resolve_captures(config, interactive=False) if args.discover
                else list(config['captures']))
    captures = [path for path in captures if Path(path).is_dir()]
    if not captures:
        raise SystemExit('没有可导入的采集目录。加 --discover 自动发现，或在 %s 里配置。'
                         % config['_path'])
    print('导入 %d 个目录：' % len(captures), flush=True)
    for path in captures:
        print('  %s' % path, flush=True)
    with open_db(config) as database:
        tailer, sink, rules = build_tailer(config, database, captures=captures)
        total, kept = tailer.read_new(rescan=args.rescan)
        kept += sink.flush()
        database.expire_raw()
        database.cleanup_kept()
        database.check_alert()
        print('导入 %d 条，保留 %d 条' % (total, kept), flush=True)
        print(json.dumps(database.budget(), indent=2, ensure_ascii=False))
    return 0


def cmd_search(args):
    config = load_config(args.config)
    with open_db(config) as database:
        rows = database.search(args.query, limit=args.limit, table=args.table)
    if not rows:
        print('无结果', flush=True)
        return 0
    for row in rows:
        print('%8d  %-22s %-28s %s' % (
            row['id'], (row['kind'] or '')[:22],
            (row['utc'] or '')[:28], (row['signal'] or '')[:120]), flush=True)
    return 0


def cmd_episode(args):
    config = load_config(args.config)
    with open_db(config) as database:
        result = database.episode(args.id, before=args.before, after=args.after,
                                  table=args.table)
    if result is None:
        print('没有 id=%s' % args.id, flush=True)
        return 1
    for record in result['records']:
        marker = '>' if record['id'] == result['seed'] else ' '
        intact = '' if record['verified'] else ' [SHA 不符]'
        print('%s %8d %-24s %s%s' % (marker, record['id'], (record['kind'] or '')[:24],
                                     (record['text'] or '')[:200], intact), flush=True)
    return 0


def cmd_context(args):
    """Print the original JSON window around a kept seed, not the projection."""
    config = load_config(args.config)
    with open_db(config) as database:
        result = database.kept_context(args.id, before=args.before,
                                       after=args.after, max_chars=args.max_chars)
    if result is None:
        print('没有 id=%s' % args.id, flush=True)
        return 1
    if not result['records']:
        print('id=%s 没有任何原始记录（raw 已过期且 kept 里也没有）' % args.id,
              flush=True)
        return 1
    if result['source'] == 'kept':
        print('（raw 已过期，以下为 kept 留存副本；ids 是 kept 序列）', flush=True)
    for record in result['records']:
        marker = '>' if record['is_seed'] else ' '
        intact = '' if record['verified'] else ' [SHA 不符]'
        print('%s %8d %-24s %s%s' % (
            marker, record['line_no'], (record['kind'] or '')[:24],
            record['text'], intact), flush=True)
    return 0


def _short_part(part):
    text = str(part or '')
    for separator in ('\\', '/'):
        if separator in text:
            text = text.rsplit(separator, 1)[-1]
    return text


def cmd_incident(args):
    """Player symptom / round -> one event-time incident timeline."""
    config = load_config(args.config)
    text = ' '.join(args.query).strip()
    with open_db(config) as database:
        result = incident.build_incident(
            database, text, since=incident.parse_time(args.since),
            until=incident.parse_time(args.until),
            fps_threshold=args.fps_threshold,
            backlog_threshold=args.backlog)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get('summary') else 1
    window = result.get('window') or {}
    summary = result.get('summary') or {}
    if not summary:
        print('查询 %s' % (text or '（全部）'), flush=True)
        for gap in result.get('gaps') or []:
            print('  - %s' % gap, flush=True)
        return 1
    print('查询 %s' % (text or '（全部）'), flush=True)
    print('窗口 %s – %s（%s，%s）' % (
        window.get('since_utc'), window.get('until_utc'),
        window.get('source'), summary.get('table')), flush=True)
    print('结论 %s：%s' % (summary.get('verdict'), summary.get('headline')), flush=True)
    print('  持续低帧 %s 段/%s 秒（<30 FPS：%s 秒）· 单秒回落 %s · '
          '采集端区间 %s · 过期对 %s · 最大 gap %s ms · 最大积压 %s · 帧停 %s' % (
              summary.get('low_fps_windows'), summary.get('low_fps_seconds'),
              summary.get('low_fps_below_30_seconds'), summary.get('transient_dips'),
              summary.get('fps_episodes'), summary.get('stale_pairs'),
              summary.get('max_gap_ms'), summary.get('max_backlog'),
              summary.get('frame_stalls')), flush=True)

    windows = result.get('fps_windows') or []
    sustained = [item for item in windows if item.get('sustained')]
    transient = [item for item in windows if not item.get('sustained')]
    if sustained:
        print('\n持续低帧窗口（< %s FPS）' % summary.get('fps_threshold'), flush=True)
        for item in sustained[:12]:
            print('  %s – %s  %ss  最低 %s  中位 %s  raw %s' % (
                item['start_utc'][11:23], item['end_utc'][11:23],
                item['seconds'], item['min_fps'], item['median_fps'],
                ','.join(str(value) for value in item['raw_ids'][:4])), flush=True)
    if transient:
        print('\n普通回落（未升级为异常窗口）', flush=True)
        for item in transient[:12]:
            print('  %s – %s  %ss  最低 %s  中位 %s  raw %s' % (
                item['start_utc'][11:23], item['end_utc'][11:23],
                item['seconds'], item['min_fps'], item['median_fps'],
                ','.join(str(value) for value in item['raw_ids'][:4])), flush=True)
    for item in (result.get('fps_episodes') or [])[:8]:
        print('  采集端区间 %s – %s  state=%s 最低 %s  below30=%s below45=%s' % (
            (item.get('start_utc') or '')[11:23], (item.get('end_utc') or '')[11:23],
            ','.join(item.get('states') or []), item.get('minimum_fps'),
            item.get('below_30'), item.get('below_45')), flush=True)

    for item in (result.get('frame_stalls') or [])[:6]:
        print('  帧停 %s – %s  frame=%s  %s 样本%s' % (
            (item.get('start_utc') or '')[11:23], (item.get('end_utc') or '')[11:23],
            item.get('frame'), item.get('duration_seconds'), item.get('samples')),
            flush=True)

    pairs = result.get('health_pairs') or []
    if pairs:
        print('\n采集过期', flush=True)
        for item in pairs[:12]:
            print('  %s → %s  age %s ms  gap %s ms  retry %s  raw %s → %s' % (
                (item.get('start_utc') or '')[11:23],
                (item.get('end_utc') or '未恢复')[11:23],
                item.get('max_age_ms'), item.get('gap_ms'), item.get('retry_count'),
                item.get('stale_id'), item.get('recovered_id')), flush=True)

    spikes = result.get('pressure') or []
    if spikes:
        print('\n采集积压', flush=True)
        for item in spikes[:8]:
            print('  %s  backlog=%s failure=%s  raw %s' % (
                (item.get('at_utc') or '')[11:23], item.get('backlog'),
                item.get('failure_code'), item.get('id')), flush=True)

    timeline = result.get('timeline') or []
    if timeline:
        print('\n时间线（事件时间，前 %d 条）' % min(40, len(timeline)), flush=True)
        for item in timeline[:40]:
            print('  %s %-30s %-52s raw %s %s:%s' % (
                (item.get('at_utc') or '')[11:23], (item.get('kind') or '')[:30],
                (item.get('summary') or '')[:52], item.get('id'),
                _short_part(item.get('part')), item.get('line_no')), flush=True)
        if len(timeline) > 40:
            print('  … 另有 %d 条，用 --json 取完整时间线' % (len(timeline) - 40),
                  flush=True)

    print('\n证据缺口', flush=True)
    for gap in result.get('gaps') or []:
        print('  - %s' % gap, flush=True)
    return 0


def cmd_stats(args):
    config = load_config(args.config)
    with open_db(config) as database:
        data = database.stats()
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


def cmd_alerts(args):
    config = load_config(args.config)
    with open_db(config) as database:
        print(json.dumps(database.alerts(), indent=2, ensure_ascii=False))
    return 0


def cmd_mark(args):
    config = load_config(args.config)
    with open_db(config) as database:
        changed = database.mark(args.ids, resolved=not args.unresolved)
    print('更新 %d 条' % changed, flush=True)
    return 0


def cmd_promote(args):
    config = load_config(args.config)
    with open_db(config) as database:
        count = database.keep_ids(args.raw_ids, rule='manual',
                                  note=args.note or 'agent',
                                  before=args.before, after=args.after)
        database.check_alert()
    print('提升 %d 条' % count, flush=True)
    return 0


def cmd_rules(args):
    rules = _rules.load_rules(args.rules)
    print(json.dumps([rule.describe() for rule in rules], indent=2, ensure_ascii=False))
    return 0


def cmd_budget(args):
    config = load_config(args.config)
    with open_db(config) as database:
        before = database.budget()
        freed = database.cleanup_kept()
        after = database.budget()
    print(json.dumps({'before': before, 'freed_bytes': freed, 'after': after},
                     indent=2, ensure_ascii=False))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog='log_triage', description='ArkDPS 日志筛选与留存服务')
    parser.add_argument('--config', help='配置文件路径（默认在工具目录下）')
    sub = parser.add_subparsers(dest='command', required=True)

    watch = sub.add_parser('watch', help='常驻监视采集目录')
    watch.add_argument('--once', action='store_true', help='只跑一轮')
    watch.add_argument('--status-seconds', type=float, default=5.0,
                       help='状态面板刷新间隔（秒），默认 5')
    watch.add_argument('--no-prompt', action='store_true',
                       help='不弹选择菜单，直接用配置里的目录')
    watch.set_defaults(func=cmd_watch)

    disc = sub.add_parser('discover', help='列出自动发现的采集目录')
    disc.add_argument('--roots', nargs='+',
                      help='搜索起点（默认 C/E 盘桌面、multica 工作目录、'
                           'E:\\文档\\ChatGPT\\ArkDPS）')
    disc.set_defaults(func=cmd_discover)

    status = sub.add_parser('status', help='打印一次当前状态（JSON）')
    status.set_defaults(func=cmd_status)

    imp = sub.add_parser('import', help='一次性导入现有采集文件')
    imp.add_argument('--rescan', action='store_true',
                     help='忽略已存偏移，从头重读所有文件（去重仍生效）')
    imp.add_argument('--discover', action='store_true',
                     help='导入自动发现的全部目录，而不是配置里那几个')
    imp.set_defaults(func=cmd_import)

    analyse = sub.add_parser('analyse', help='立即让模型判定未标注的事件组')
    analyse.add_argument('--rounds', type=int, default=1)
    analyse.set_defaults(func=cmd_analyse)

    annotations = sub.add_parser('annotations', help='标注统计')
    annotations.set_defaults(func=cmd_annotations)

    group = sub.add_parser(
        'group', help='重建 Episode（卫戍大局）、Game（小局）和 Issue（Agent 机理）关联')
    group.set_defaults(func=cmd_group)

    seed_fps = sub.add_parser(
        'seed-fps', help='从 raw FPS 样本重建「连续 ≥3 秒」低帧窗口 seed')
    seed_fps.set_defaults(func=cmd_seed_fps)

    episodes = sub.add_parser('episodes', help='列出 Episode 集合')
    episodes.add_argument('--limit', type=int, default=200)
    episodes.set_defaults(func=cmd_episodes)

    issues = sub.add_parser('issues', help='列出 Issue 集合')
    issues.add_argument('--limit', type=int, default=200)
    issues.set_defaults(func=cmd_issues)

    search = sub.add_parser('search', help='全文检索')
    search.add_argument('query')
    search.add_argument('--limit', type=int, default=50)
    search.add_argument('--table', choices=('kept', 'raw'), default='kept')
    search.set_defaults(func=cmd_search)

    episode = sub.add_parser('episode', help='取某条记录前后的上下文')
    episode.add_argument('id', type=int)
    episode.add_argument('--before', type=int, default=_db.CONTEXT_BEFORE_DEFAULT)
    episode.add_argument('--after', type=int, default=_db.CONTEXT_AFTER_DEFAULT)
    episode.add_argument('--table', choices=('kept', 'raw'), default='raw')
    episode.set_defaults(func=cmd_episode)

    context = sub.add_parser('context', help='按 seed 的分片和行号取原始记录全文窗口')
    context.add_argument('id', type=int)
    context.add_argument('--before', type=int, default=40)
    context.add_argument('--after', type=int, default=40)
    context.add_argument('--max-chars', type=int, default=4000,
                         help='单条原始记录的最大字符数，默认 4000')
    context.set_defaults(func=cmd_context)

    scene = sub.add_parser(
        'incident', help='从玩家症状/回合定位现场，按事件时间给出一条时间线')
    scene.add_argument('query', nargs='*',
                       help='例如：第10回合卡顿、数据已过期')
    scene.add_argument('--since', help='事件时间起点，ISO 或 epoch 秒')
    scene.add_argument('--until', help='事件时间终点，ISO 或 epoch 秒')
    scene.add_argument('--fps-threshold', type=float, default=45.0,
                       help='低帧阈值，默认 45')
    scene.add_argument('--backlog', type=int, default=10000,
                       help='积压阈值，默认 10000 条边界')
    scene.add_argument('--json', action='store_true', help='输出完整 JSON')
    scene.set_defaults(func=cmd_incident)

    stats = sub.add_parser('stats', help='体积与预算')
    stats.set_defaults(func=cmd_stats)

    alerts = sub.add_parser('alerts', help='读报警状态')
    alerts.set_defaults(func=cmd_alerts)

    mark = sub.add_parser('mark', help='标记已解决/未解决')
    mark.add_argument('ids', type=int, nargs='+')
    mark.add_argument('--resolved', action='store_true', default=True)
    mark.add_argument('--unresolved', action='store_true')
    mark.set_defaults(func=cmd_mark)

    promote = sub.add_parser('promote', help='把 raw 里的记录提升进留存')
    promote.add_argument('raw_ids', type=int, nargs='+')
    promote.add_argument('--note')
    promote.add_argument('--before', type=int, default=_db.CONTEXT_BEFORE_DEFAULT)
    promote.add_argument('--after', type=int, default=_db.CONTEXT_AFTER_DEFAULT)
    promote.set_defaults(func=cmd_promote)

    rule_cmd = sub.add_parser('rules', help='列出规则')
    rule_cmd.add_argument('--rules')
    rule_cmd.set_defaults(func=cmd_rules)

    budget = sub.add_parser('budget', help='立即执行一次预算清理')
    budget.set_defaults(func=cmd_budget)
    return parser


def configure_output():
    """Make stdout/stderr survive a console whose codepage lacks our characters.

    Record signals contain Chinese text on the PC backend, and a cp437 console
    would otherwise raise UnicodeEncodeError and abort a query that succeeded.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    configure_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, 'rules', None) is None and args.command == 'rules':
        args.rules = str(_HERE / 'rules.json')
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
