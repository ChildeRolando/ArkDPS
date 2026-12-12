"""MCP server over the triage database.

Hand-rolled stdio JSON-RPC (one JSON message per line), matching the server
already running on this machine. No MCP SDK is installed anywhere here, and the
shipped embedded interpreter must stay free of third-party packages, so the
framing is done by hand rather than by a library.

Tools are read-only except ``promote`` (which copies raw rows into kept) and
``mark`` (which flips a kept record between unresolved and resolved). Budget
cleanup is deliberately not exposed: it runs on its own in the watcher.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import traceback
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import db as _db  # noqa: E402
from cli import load_config, open_db  # noqa: E402

SERVER_NAME = 'arkdps-log-triage'
SERVER_VERSION = '1.0.0'
PROTOCOL_VERSION = '2025-06-18'

_stdout_lock = threading.Lock()


def send(message):
    payload = json.dumps(message, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    with _stdout_lock:
        sys.stdout.write(payload + b'\n')
        sys.stdout.flush()


def read_message():
    """One JSON-RPC message per line. None on EOF, {} on a blank line."""
    line = sys.stdin.readline()
    if not line:
        return None
    text = line.decode('utf-8', errors='replace').strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except ValueError:
        return {}


def error(request_id, code, message):
    return {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': code, 'message': message}}


TOOLS = [
    {
        'name': 'search',
        'description': ('Full-text search over kept evidence (default) or the recent raw window. '
                        'Use low-fps or 卡顿 for retained game FPS triggers. '
                        'Matches the short signal projection: record kind, error code, reason, '
                        'read_error message and class mismatch values.'),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': 'FTS5 query, e.g. battle_object_class_mismatch'},
                'table': {'type': 'string', 'enum': ['kept', 'raw'], 'default': 'kept'},
                'limit': {'type': 'integer', 'default': 50, 'maximum': 500},
            },
            'required': ['query'],
        },
    },
    {
        'name': 'episode',
        'description': ('Return the records around one row. Use the same table as search '
                        '(default kept). IDs are table-specific. Each record '
                        'carries its SHA-256 and a verified flag, so you can prove nothing was '
                        'altered. A kept low-FPS seed also includes related_capture with '
                        'same-session timed evidence or its absence reason. Related records '
                        'with raw_retained=false contain only the original hash and locator.'),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'id': {'type': 'integer'},
                'table': {'type': 'string', 'enum': ['raw', 'kept'], 'default': 'kept'},
                'before': {'type': 'integer', 'default': 200},
                'after': {'type': 'integer', 'default': 40},
                'max_text_bytes': {'type': 'integer', 'default': 4000,
                                   'description': 'Truncate each record text; 0 means no truncation.'},
            },
            'required': ['id'],
        },
    },
    {
        'name': 'timeline',
        'description': ('Rows ordered and filtered by storage time (kept_at or ingested, '
                        'Unix seconds). For game event time inspect utc and FPS windows.'),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'table': {'type': 'string', 'enum': ['kept', 'raw'], 'default': 'kept'},
                'since': {'type': 'number'},
                'until': {'type': 'number'},
                'limit': {'type': 'integer', 'default': 200, 'maximum': 2000},
            },
        },
    },
    {
        'name': 'stats',
        'description': ('Current byte usage of both tables, kept rows grouped by record kind, and '
                        'the alert level. Use this before deciding to keep anything large.'),
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'promote',
        'description': ('Copy raw rows (and their context) into kept evidence. This is the only '
                        'way to make a hit survive the raw window. Returns how many rows were added.'),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'ids': {'type': 'array', 'items': {'type': 'integer'},
                        'description': 'raw row ids, as returned by search/episode'},
                'note': {'type': 'string', 'description': 'Why this was kept.'},
                'before': {'type': 'integer', 'default': 200},
                'after': {'type': 'integer', 'default': 40},
            },
            'required': ['ids'],
        },
    },
    {
        'name': 'mark',
        'description': ('Set kept evidence to resolved or unresolved. Cleanup deletes resolved '
                        'evidence first, so marking correctly directly protects what still matters.'),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'ids': {'type': 'array', 'items': {'type': 'integer'},
                        'description': 'kept row ids'},
                'resolved': {'type': 'boolean', 'default': True},
            },
            'required': ['ids'],
        },
    },
    {
        'name': 'alerts',
        'description': 'Read the last budget alert (level, bytes, thresholds, when it fired).',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
]


def _text(payload):
    return {'content': [{'type': 'text',
                         'text': json.dumps(payload, ensure_ascii=False, indent=2)}]}


def _error_text(message):
    return {'content': [{'type': 'text', 'text': json.dumps(
        {'error': message}, ensure_ascii=False)}], 'isError': True}


class ToolHandler:
    def __init__(self, config):
        self.config = config

    def open(self):
        return open_db(self.config)

    def call(self, name, args):
        args = args or {}
        with self.open() as database:
            if name == 'search':
                return _text(database.search(
                    str(args['query']), limit=int(args.get('limit', 50)),
                    table=args.get('table', 'kept')))
            if name == 'episode':
                seed = int(args['id'])
                table = args.get('table', 'kept')
                result = database.episode(
                    seed, before=int(args.get('before', 200)),
                    after=int(args.get('after', 40)), table=table)
                if result is None:
                    return _error_text('没有 id=%s' % args['id'])
                cap = int(args.get('max_text_bytes', 4000))
                records = list(result['records'])
                if table == 'kept':
                    related = database.related_capture(seed, max_chars=max(0, cap))
                    if related is not None:
                        result['related_capture'] = related
                        records.extend(related['records'])
                if cap > 0:
                    for record in records:
                        text = record.get('text') or ''
                        if len(text.encode('utf-8')) > cap:
                            record['text'] = text.encode('utf-8')[:cap].decode('utf-8', 'ignore')
                            record['truncated'] = True
                return _text(result)
            if name == 'timeline':
                return _text(database.timeline(
                    since=args.get('since'), until=args.get('until'),
                    limit=int(args.get('limit', 200)), table=args.get('table', 'kept')))
            if name == 'stats':
                return _text(database.stats())
            if name == 'promote':
                ids = [int(i) for i in args.get('ids') or []]
                if not ids:
                    return _error_text('ids 不能为空')
                count = database.keep_ids(
                    ids, rule='agent', note=args.get('note'),
                    before=int(args.get('before', 200)),
                    after=int(args.get('after', 40)))
                database.check_alert()
                return _text({'promoted': count, 'budget': database.budget()})
            if name == 'mark':
                ids = [int(i) for i in args.get('ids') or []]
                if not ids:
                    return _error_text('ids 不能为空')
                changed = database.mark(ids, resolved=bool(args.get('resolved', True)))
                return _text({'updated': changed})
            if name == 'alerts':
                return _text(database.alerts())
        return None


def handle_call(request, handler):
    params = request.get('params') or {}
    name = params.get('name')
    args = params.get('arguments') or {}
    try:
        result = handler.call(name, args)
    except KeyError as exc:
        return error(request.get('id'), -32602, 'missing argument: %s' % exc)
    except (ValueError, TypeError) as exc:
        return error(request.get('id'), -32602, str(exc))
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        return error(request.get('id'), -32603, '%s: %s' % (type(exc).__name__, exc))
    if result is None:
        return error(request.get('id'), -32601, 'unknown tool: %s' % name)
    return {'jsonrpc': '2.0', 'id': request.get('id'), 'result': result}


def dispatch(request, handler):
    request_id = request.get('id')
    method = request.get('method', '')
    params = request.get('params') or {}
    if request_id is None:
        return None  # notification: no reply
    if method == 'initialize':
        return {'jsonrpc': '2.0', 'id': request_id, 'result': {
            'protocolVersion': params.get('protocolVersion') or PROTOCOL_VERSION,
            'capabilities': {'tools': {}},
            'serverInfo': {'name': SERVER_NAME, 'version': SERVER_VERSION},
        }}
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': request_id, 'result': {}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': request_id, 'result': {'tools': TOOLS}}
    if method == 'tools/call':
        return handle_call(request, handler)
    return error(request_id, -32601, 'method not found: %s' % method)


def configure_stdio():
    # Binary, unbuffered stdio: the transport is UTF-8 bytes, one message a line,
    # and Windows text mode would translate newlines underneath us.
    sys.stdout = open(sys.stdout.fileno(), 'wb', buffering=0, closefd=False)
    sys.stdin = open(sys.stdin.fileno(), 'rb', buffering=0, closefd=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description='ArkDPS 日志分诊 MCP 服务')
    paths = parser.add_mutually_exclusive_group()
    paths.add_argument('config_path', nargs='?', help='配置文件路径')
    paths.add_argument('--config', help='配置文件路径')
    args = parser.parse_args(argv)
    config = load_config(args.config or args.config_path)
    handler = ToolHandler(config)
    configure_stdio()
    while True:
        message = read_message()
        if message is None:
            break
        if not message:
            continue
        try:
            reply = dispatch(message, handler)
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            reply = error(message.get('id'), -32603, str(exc))
        if reply is not None:
            send(reply)
    return 0


if __name__ == '__main__':
    sys.exit(main())
