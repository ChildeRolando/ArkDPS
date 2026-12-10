"""Local web console for the log triage service.

A developer tool, not the product UI: a read-mostly browser view over the same
SQLite file the watcher writes, started with one command.

    python tools\\log_triage\\gui.py --open
    python tools\\log_triage\\gui.py --no-watch --port 8765   # inspect an old DB

One process, two jobs:

* the same tailer + analyser loop as ``cli.py watch`` (unless ``--no-watch``),
* a threaded HTTP server on loopback that serves ``static/`` and JSON.

The frontend is plain HTML/CSS/JS with no build step and no external assets, so
it works offline. It polls; there is no websocket, because a 2.5 s status tick
is cheap enough and a broken connection must not leave stale pixels claiming to
be live.
"""
from __future__ import annotations

import argparse
import errno
import json
import mimetypes
import re
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import cli as _cli
import discovery as _discovery
import incident as _incident
import rules as _rules
import tailer as _tailer
from analyser import analyser_from_config

STATIC_DIR = _HERE / 'static'
DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8765
FRESH_SECONDS = 120.0
LIVE_STALE_SECONDS = 120.0


# --------------------------------------------------------------- payloads
#
# These are built from the database only, so they can be unit tested without a
# socket and reused by any future frontend (or by the MCP server).

def capture_health(roots, *, now=None):
    """Part count, size and freshness for each watched capture directory.

    Listing the directory is the only way to know this; the tailer's counters
    are cumulative and say nothing about whether the game is writing right now.
    """
    now = time.time() if now is None else now
    entries = []
    for root in roots:
        path = Path(root)
        entry = {'path': str(path), 'name': path.name, 'exists': path.is_dir(),
                 'parts': 0, 'bytes': 0, 'newest_epoch': None,
                 'age_seconds': None, 'fresh': False}
        if entry['exists']:
            newest = None
            try:
                for item in path.iterdir():
                    if (not item.is_file()
                            or _tailer.CAPTURE_NAME.fullmatch(item.name) is None):
                        continue
                    try:
                        stat = item.stat()
                    except OSError:
                        continue
                    entry['parts'] += 1
                    entry['bytes'] += stat.st_size
                    if newest is None or stat.st_mtime > newest:
                        newest = stat.st_mtime
            except OSError:
                pass
            if newest is not None:
                entry['newest_epoch'] = newest
                entry['age_seconds'] = max(0.0, now - newest)
                entry['fresh'] = entry['age_seconds'] < FRESH_SECONDS
        entries.append(entry)
    return entries


def _record_data(database, record_id):
    item = database.record(record_id)
    if item is None:
        return None, None
    try:
        body = json.loads(item.get('text') or '{}')
    except (TypeError, ValueError):
        return item, None
    return item, body if isinstance(body, dict) else None


def live_status(database, captures=(), *, shell_desktop=None, watching=False,
                now=None):
    """Current package, run, process and last event time.

    The first question at the front line was "which build is this, is the game
    still writing?" — not "which rule fired". This block answers it from the
    store and the watched directories, and says plainly when the current run
    has no data instead of letting an old archive look live.
    """
    now = time.time() if now is None else now
    with database._locked():
        db = database.connection
        totals = db.execute(
            'SELECT COUNT(*) AS records, MAX(log_time) AS last_event, '
            'MAX(ingested) AS last_ingest FROM raw').fetchone()
        header = db.execute(
            "SELECT id, run, log_time, part, line_no FROM raw "
            "WHERE kind = 'log_header' "
            "ORDER BY (log_time IS NULL), log_time DESC, id DESC LIMIT 1").fetchone()
        runs = db.execute(
            'SELECT run, COUNT(*) AS records, MIN(log_time) AS first_event, '
            'MAX(log_time) AS last_event FROM raw '
            'WHERE run IS NOT NULL AND log_time IS NOT NULL '
            'GROUP BY run ORDER BY last_event DESC LIMIT 5').fetchall()
        process_rows = db.execute(
            "SELECT id, kind, log_time, utc, part, line_no FROM raw "
            "WHERE kind IN ('game_fps', 'native_capture_pressure', "
            "'native_performance_timing') "
            "ORDER BY (log_time IS NULL), log_time DESC, id DESC LIMIT 12").fetchall()
        fps_row = db.execute(
            'SELECT log_time, utc, fps FROM raw '
            'WHERE kind = \'game_fps\' AND fps IS NOT NULL '
            'ORDER BY log_time DESC LIMIT 1').fetchone()
        health_row = db.execute(
            'SELECT log_time, utc, age_ms, gap_ms FROM raw '
            "WHERE kind = 'capture_health' ORDER BY log_time DESC LIMIT 1").fetchone()
        backlog_row = db.execute(
            'SELECT log_time, utc, backlog, failure_code FROM raw '
            'WHERE backlog IS NOT NULL ORDER BY log_time DESC LIMIT 1').fetchone()

    build = None
    if header is not None:
        item, body = _record_data(database, header['id'])
        data = (body or {}).get('data') or {}
        info = data.get('build') or {}
        build = {
            'run': header['run'],
            'version': info.get('version'),
            'head': info.get('head'),
            'protocol': info.get('protocol'),
            'frida': info.get('frida'),
            'desktop_run_id': data.get('desktop_run_id'),
            'source': data.get('source'),
            'utc': data.get('utc') or (item or {}).get('utc'),
            'part': header['part'],
            'line_no': header['line_no'],
        }

    process = None
    for process_row in process_rows:
        item, body = _record_data(database, process_row['id'])
        data = (body or {}).get('data') or {}
        capture = data.get('async_capture') or {}
        pid = data.get('pid', capture.get('pid'))
        created = data.get('process_created_filetime',
                           capture.get('process_created_filetime'))
        if pid is not None or created is not None:
            process = {'pid': pid, 'created_filetime': created,
                       'kind': process_row['kind'],
                       'utc': (item or {}).get('utc'),
                       'part': process_row['part'],
                       'line_no': process_row['line_no']}
            break

    last_event = totals['last_event'] if totals else None
    last_ingest = totals['last_ingest'] if totals else None
    records = int(totals['records'] or 0) if totals else 0
    age = None if last_event is None else max(0.0, now - float(last_event))
    session = [{
        'run': row['run'],
        'records': int(row['records'] or 0),
        'first_event': row['first_event'],
        'last_event': row['last_event'],
        'last_event_utc': _incident.iso(row['last_event']),
        'active': bool(watching and row['last_event'] is not None
                       and now - float(row['last_event']) < LIVE_STALE_SECONDS),
    } for row in runs]

    warning = None
    fresh_captures = [entry for entry in captures if entry.get('fresh')]
    if not records:
        warning = {'code': 'no-data',
                   'message': '数据库还没有任何记录：当前没有可排查的运行数据。'
                              '确认游戏和采集端已经启动，并检查下方采集目录。'}
    elif not watching:
        when = _incident.iso(last_event) or '未知时间'
        warning = {'code': 'history',
                   'message': '只读模式：这是历史数据，最后一条事件在 %s。'
                              '要跟踪当前运行，请用一键启动脚本重新打开控制台。' % when}
    elif age is not None and age > LIVE_STALE_SECONDS:
        warning = {'code': 'stale',
                   'message': '当前运行已 %.0f 秒没有写入新事件（最后一条在 %s）；'
                              '可能游戏已退出或采集端断开。'
                              % (age, _incident.iso(last_event))}
    elif captures and not fresh_captures:
        warning = {'code': 'capture-stale',
                   'message': '采集目录存在，但没有任何分片在最近 %d 秒内写入；'
                              '当前运行没有数据。' % int(FRESH_SECONDS)}

    return {
        'build': build,
        'run': (build or {}).get('run') or (session[0]['run'] if session else None),
        'process': process,
        'records': records,
        'last_event': last_event,
        'last_event_utc': _incident.iso(last_event),
        'last_event_age_seconds': age,
        'last_ingest': last_ingest,
        'last_ingest_utc': _incident.iso(last_ingest),
        'sessions': session,
        'shell_desktop': str(shell_desktop) if shell_desktop else None,
        'latest_fps': ({'at': fps_row['log_time'], 'at_utc': _incident.iso(fps_row['log_time']),
                        'fps': fps_row['fps']} if fps_row is not None else None),
        'latest_health': ({'at': health_row['log_time'],
                           'at_utc': _incident.iso(health_row['log_time']),
                           'age_ms': health_row['age_ms'],
                           'gap_ms': health_row['gap_ms']}
                          if health_row is not None else None),
        'latest_backlog': ({'at': backlog_row['log_time'],
                            'at_utc': _incident.iso(backlog_row['log_time']),
                            'backlog': backlog_row['backlog'],
                            'failure_code': backlog_row['failure_code']}
                           if backlog_row is not None else None),
        'warning': warning,
    }


def _agent_payload(analyser):
    if analyser is None:
        return None
    arm = analyser.arm
    busy = analyser.busy()
    thread = getattr(analyser, 'thread', None)
    return {
        'running': bool(thread is not None and thread.is_alive()),
        'available': bool(arm is not None and getattr(arm, 'available', False)),
        'arm': getattr(arm, 'name', None),
        'model': getattr(arm, 'model', None),
        'timeout_seconds': getattr(arm, 'timeout', None),
        'error': getattr(arm, 'resolve_error', None),
        'busy': None if busy is None else {'seed': int(busy[0]),
                                           'elapsed_seconds': round(busy[1], 1)},
        'interval_seconds': analyser.interval,
        'batch': analyser.batch,
        'only_rules': list(analyser.only_severity or []),
        'counts': dict(analyser.counts),
    }


def build_status(database, config, rules, analyser=None, *, captures=(),
                 watching=False, started_at=None, shell_desktop=None):
    """Everything the dashboard shows, in one JSON object."""
    rule_ids = [getattr(rule, 'id', rule) for rule in (rules or [])]
    analyse_rules = None
    if analyser is not None:
        analyse_rules = analyser.only_severity or None
    snap = database.status(rule_ids=rule_ids, analyse_rules=analyse_rules)
    budget = dict(snap['budget'])
    limit = max(int(budget['kept_limit_bytes']), 1)
    alert = int(budget['kept_alert_bytes'])
    used = int(budget['kept_bytes'])
    level = 'limit' if used >= limit else 'alert' if used >= alert else 'ok'
    db_path = Path(database.path)
    try:
        size_bytes = db_path.stat().st_size
        db_exists = True
    except OSError:
        size_bytes, db_exists = 0, False
    uptime = None if started_at is None else max(0.0, time.monotonic() - started_at)
    capture_entries = capture_health(captures) if captures else []
    return {
        'generated_at': time.time(),
        'uptime_seconds': uptime,
        'watching': bool(watching),
        'database': {'path': str(db_path), 'exists': db_exists,
                     'size_bytes': size_bytes},
        'counters': dict(snap['counters']),
        'budget': budget,
        'level': level,
        'percent': 100.0 * used / limit,
        'seeds': {
            'total': int(snap['seeds_total']),
            'pending': int(snap['seeds_unjudged']),
            'excluded': int(snap['seeds_excluded']),
            'resolved': int(snap['kept_resolved']),
        },
        'tags': dict(snap['agent_tags']),
        'rules_hit': dict(snap['rules_hit']),
        'agent': _agent_payload(analyser),
        'captures': capture_entries,
        'capture_roots': [str(root) for root in captures],
        'shell_desktop': str(shell_desktop) if shell_desktop else None,
        'live': live_status(database, capture_entries, shell_desktop=shell_desktop,
                            watching=watching),
    }


def build_seeds(database, *, tag=None, rule=None, query=None, limit=100, offset=0):
    """One page of the investigation list plus the filter vocabulary."""
    result = database.seeds(limit=limit, offset=offset, tag=tag, rule=rule,
                            query=query)
    return {
        'total': result['total'],
        'items': result['items'],
        'rules': database.seed_rules(),
        'tags': database.annotation_stats(),
        'filters': {'tag': tag or 'all', 'rule': rule or '',
                    'q': query or '', 'limit': int(limit), 'offset': int(offset)},
    }


def build_seed(database, kept_id, *, before=40, after=40, max_chars=4000,
                around=12):
    """One seed: stored verdict, compact episode, and the original records."""
    row = database.seed(kept_id)
    if row is None:
        return None
    evidence = None
    if row.get('agent_evidence'):
        try:
            evidence = json.loads(row['agent_evidence'])
        except (TypeError, ValueError):
            evidence = {'raw': row['agent_evidence']}
    return {
        'seed': row,
        'evidence': evidence,
        'summary': database.seed_summary(kept_id, around=around),
        'context': database.kept_context(kept_id, before=before, after=after,
                                         max_chars=max_chars),
        'params': {'before': int(before), 'after': int(after),
                   'max_chars': int(max_chars)},
    }


def build_record(database, record_id, *, table='raw'):
    """One raw record with its original text, for evidence expansion."""
    item = database.record(record_id, table=table)
    if item is None:
        return None
    item['part_name'] = Path(item['part']).name
    return item


class Runtime:
    """What the request handler reads; built once in ``main``."""

    def __init__(self, config, database, rules, *, captures=(), tailer=None,
                 analyser=None, shell_desktop=None):
        self.config = config
        self.database = database
        self.rules = rules
        self.captures = [str(path) for path in captures]
        self.tailer = tailer
        self.analyser = analyser
        self.watching = tailer is not None
        self.shell_desktop = shell_desktop
        self.started_at = time.monotonic()

    def status(self):
        return build_status(self.database, self.config, self.rules,
                            self.analyser, captures=self.captures,
                            watching=self.watching, started_at=self.started_at,
                            shell_desktop=self.shell_desktop)

    def rules_payload(self):
        return {'rules': [rule.describe() for rule in self.rules]}


# ----------------------------------------------------------------- server

def _int_param(params, name, default, *, low=None, high=None):
    try:
        value = int(params.get(name, [default])[0])
    except (TypeError, ValueError):
        value = int(default)
    if low is not None:
        value = max(low, value)
    if high is not None:
        value = min(high, value)
    return value


def _str_param(params, name, default='', *, limit=200):
    value = str(params.get(name, [default])[0]).strip()
    return value[:limit]


def _float_param(params, name, default, *, low=None, high=None):
    try:
        value = float(params.get(name, [default])[0])
    except (TypeError, ValueError):
        value = float(default)
    if low is not None:
        value = max(low, value)
    if high is not None:
        value = min(high, value)
    return value


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, runtime):
        super().__init__(address, handler)
        self.runtime = runtime


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = 'ArkDPSTriage/1.0'
    quiet = True

    @property
    def runtime(self):
        return self.server.runtime

    def log_message(self, fmt, *args):  # noqa: A003 - stdlib name
        if not self.quiet:
            super().log_message(fmt, *args)

    def do_GET(self):  # noqa: N802 - stdlib name
        self._dispatch('GET')

    def do_POST(self):  # noqa: N802 - stdlib name
        self._dispatch('POST')

    # ----------------------------------------------------------- dispatch

    def _dispatch(self, method):
        try:
            parsed = urlsplit(self.path)
            route = parsed.path
            params = parse_qs(parsed.query, keep_blank_values=True)
            if method == 'GET':
                if route in ('/', '/index.html'):
                    return self._static('index.html')
                if route.startswith('/static/'):
                    return self._static(route[len('/static/'):])
                if route == '/api/health':
                    return self._json({'ok': True, 'version': 1,
                                       'database': self.runtime.config['database']})
                if route == '/api/status':
                    return self._json(self.runtime.status())
                if route == '/api/rules':
                    return self._json(self.runtime.rules_payload())
                if route == '/api/incident':
                    return self._json(_incident.build_incident(
                        self.runtime.database,
                        _str_param(params, 'q', limit=500),
                        since=_incident.parse_time(_str_param(params, 'since')),
                        until=_incident.parse_time(_str_param(params, 'until')),
                        fps_threshold=_float_param(params, 'fps', 45.0,
                                                   low=1.0, high=1000.0),
                        backlog_threshold=_int_param(params, 'backlog', 10000,
                                                     low=1, high=10 ** 9)))
                match = re.fullmatch(r'/api/records/(\d+)', route)
                if match:
                    table = _str_param(params, 'table', 'raw')
                    if table not in ('raw', 'kept'):
                        table = 'raw'
                    payload = build_record(self.runtime.database,
                                           int(match.group(1)), table=table)
                    if payload is None:
                        return self._json({'ok': False, 'error': '没有这条记录'}, 404)
                    return self._json(payload)
                if route == '/api/seeds':
                    return self._json(build_seeds(
                        self.runtime.database,
                        tag=_str_param(params, 'tag') or None,
                        rule=_str_param(params, 'rule') or None,
                        query=_str_param(params, 'q') or None,
                        limit=_int_param(params, 'limit', 100, low=1, high=1000),
                        offset=_int_param(params, 'offset', 0, low=0)))
                match = re.fullmatch(r'/api/seeds/(\d+)', route)
                if match:
                    payload = build_seed(
                        self.runtime.database, int(match.group(1)),
                        before=_int_param(params, 'before', 40, low=0, high=500),
                        after=_int_param(params, 'after', 40, low=0, high=500),
                        max_chars=_int_param(params, 'max_chars', 4000,
                                             low=0, high=10 ** 9))
                    if payload is None:
                        return self._json({'ok': False, 'error': '没有这个事件组'}, 404)
                    return self._json(payload)
            else:
                match = re.fullmatch(r'/api/seeds/(\d+)/resolved', route)
                if match:
                    return self._resolve(int(match.group(1)))
            return self._json({'ok': False, 'error': '未知路径'}, 404)
        except Exception as exc:  # pragma: no cover - last-resort guard
            traceback.print_exc()
            try:
                self._json({'ok': False, 'error': '%s: %s'
                            % (type(exc).__name__, exc)}, 500)
            except Exception:
                pass

    # ------------------------------------------------------------- actions

    def _resolve(self, kept_id):
        try:
            length = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(length) or b'{}') if length else {}
        except (ValueError, OSError):
            return self._json({'ok': False, 'error': '请求体不是 JSON'}, 400)
        resolved = bool(body.get('resolved', True))
        changed = self.runtime.database.mark([kept_id], resolved)
        self._json({'ok': True, 'changed': int(changed or 0),
                    'resolved': resolved})

    # -------------------------------------------------------------- output

    def _json(self, payload, status=200):
        # 'replace' only matters for a lone surrogate that reached SQLite through
        # a JSON escape; without it one bad stored string would take down every
        # endpoint that returns it.
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8', 'replace')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def _static(self, name):
        candidate = (STATIC_DIR / name).resolve()
        if STATIC_DIR.resolve() not in candidate.parents or not candidate.is_file():
            return self._json({'ok': False, 'error': '未知静态文件'}, 404)
        data = candidate.read_bytes()
        kind = mimetypes.guess_type(str(candidate))[0] or 'application/octet-stream'
        if kind.startswith('text/') or kind in ('application/javascript',
                                               'application/json'):
            kind += '; charset=utf-8'
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)


def bind(host, port, runtime, *, attempts=10):
    last = None
    for candidate in range(port, port + attempts):
        try:
            return ConsoleServer((host, candidate), ConsoleHandler, runtime), candidate
        except OSError as exc:
            last = exc
            if getattr(exc, 'errno', None) not in (errno.EADDRINUSE, 10048):
                break
    raise SystemExit('无法在 %s:%d 监听：%s' % (host, port, last))


# ------------------------------------------------------------------- main

def build_parser():
    parser = argparse.ArgumentParser(
        prog='log_triage_gui', description='ArkDPS 日志分诊本地控制台')
    parser.add_argument('--config', help='配置文件路径（默认在工具目录下）')
    parser.add_argument('--host', default=DEFAULT_HOST,
                        help='监听地址，默认 127.0.0.1（只接受本机访问）')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT,
                        help='监听端口，默认 %d；占用时自动顺延' % DEFAULT_PORT)
    parser.add_argument('--open', action='store_true', help='启动后打开浏览器')
    parser.add_argument('--no-watch', action='store_true',
                        help='只读模式：不启动采集监视和分析器，查看已有数据库')
    parser.add_argument('--verbose', action='store_true', help='打印每条 HTTP 请求')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    config = _cli.load_config(args.config)
    rules = _rules.load_rules(config['rules'])
    captures, tailer, analyser = [], None, None
    desktop = _discovery.shell_desktop()

    if args.no_watch:
        # Read-only mode still shows the configured or discovered directories'
        # health (including the redirected desktop), but never watches them.
        captures = [path for path in
                    _cli.resolve_captures(config, interactive=False)
                    if Path(path).is_dir()]
        print('只读模式：不启动采集监视和分析器。', flush=True)
    else:
        captures = [path for path in
                    _cli.resolve_captures(config, interactive=False)
                    if Path(path).is_dir()]
        if not captures:
            print('没有可监视的采集目录，控制台以只读方式运行。'
                  '用 `python tools\\log_triage\\cli.py discover` 查看自动发现结果，'
                  '或在 %s 里配置 captures。' % config['_path'], flush=True)
        else:
            print('监视 %d 个目录：' % len(captures), flush=True)
            for path in captures:
                print('  %s' % path, flush=True)

    with _cli.open_db(config) as database:
        if captures and not args.no_watch:
            tailer, _sink, rules = _cli.build_tailer(config, database,
                                                     captures=captures)
        if not args.no_watch:
            analyser = analyser_from_config(
                config, database,
                on_error=lambda message: print(message, flush=True))

        runtime = Runtime(config, database, rules, captures=captures,
                          tailer=tailer, analyser=analyser,
                          shell_desktop=desktop)
        server, port = bind(args.host, args.port, runtime)
        ConsoleHandler.quiet = not args.verbose
        url = 'http://%s:%d/' % (args.host, port)
        print('数据库 %s' % config['database'], flush=True)
        if analyser is not None:
            arm = analyser.arm
            if getattr(arm, 'available', False):
                print('分析手臂 %s/%s，每 %.0f s 取 %d 条'
                      % (arm.name, arm.model, analyser.interval, analyser.batch),
                      flush=True)
            else:
                print('分析器未启用：%s；规则仍会留存证据，只是不带标签'
                      % (getattr(arm, 'resolve_error', None) or '手臂关闭'),
                      flush=True)
        print('控制台 %s  按 Ctrl+C 停止。' % url, flush=True)
        if args.host not in ('127.0.0.1', 'localhost', '::1'):
            print('注意：控制台没有登录校验，只应监听本机回环地址。', flush=True)

        if analyser is not None:
            analyser.start()
        if tailer is not None:
            threading.Thread(target=tailer.watch, name='triage-tailer',
                             daemon=True).start()
        threading.Thread(target=server.serve_forever, name='triage-http',
                         daemon=True).start()
        if args.open:
            webbrowser.open(url)
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            print('\n已停止。', flush=True)
        finally:
            server.shutdown()
            server.server_close()
            if analyser is not None:
                analyser.stop()
            if tailer is not None:
                tailer.stop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
