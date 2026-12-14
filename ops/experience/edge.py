"""Add or roll back only the ArkDPS ingest paths on one Windows Caddy site.

Run on the host. Never print or transport a copy of the shared configuration.
The live JSON must match the on-disk Caddyfile, including all unrelated apps.
"""
import argparse
import ctypes
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

PREFIX = '/arkdps/experience'
UPSTREAM = '127.0.0.1:9086'
ADMIN = '127.0.0.1:2019'


class Refuse(RuntimeError):
    pass


def require(condition, reason):
    if not condition:
        raise Refuse(reason)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def insert(original, host, snippet):
    require(re.fullmatch(r'[a-zA-Z0-9.-]+', host), 'invalid site name')
    text = original.decode('utf-8')
    marker = re.compile(r'(?m)^' + re.escape(host) + r'[ \t]+\{[ \t]*(\r?\n)')
    matches = list(marker.finditer(text))
    require(len(matches) == 1 and PREFIX not in text and UPSTREAM not in text,
            'expected one site without an existing receiver')
    match = matches[0]
    nl = match.group(1)
    block = ''.join('    ' + line + nl for line in snippet.splitlines())
    return (text[:match.end()] + block + text[match.end():]).encode('utf-8')


def verify_delta(before, after):
    """Removing only the new routes must yield the previous runtime JSON."""
    added = []
    def normalize(node, groups, strip):
        if isinstance(node, list):
            output = []
            for obj in node:
                if strip and isinstance(obj, dict) and obj.get('match') == [{'path': [PREFIX, PREFIX + '/*']}]:
                    added.append(obj)
                else:
                    output.append(normalize(obj, groups, strip))
            return output
        if isinstance(node, dict):
            result = {}
            for name, value in sorted(node.items()):
                if name == 'group' and isinstance(value, str) and re.fullmatch(r'group[0-9]+', value):
                    result[name] = groups.setdefault(value, len(groups))
                else:
                    result[name] = normalize(value, groups, strip)
            return result
        return node
    require(normalize(before, {}, False) == normalize(after, {}, True),
            'unrelated effective configuration would change')
    require(len(added) in (1, 2), 'expected only the ingest and log_skip routes')
    def fields(node, key):
        if isinstance(node, list):
            for value in node:
                yield from fields(value, key)
        elif isinstance(node, dict):
            for name, value in node.items():
                if name == key:
                    yield value
                yield from fields(value, key)
    require(list(fields(added, 'dial')) == [UPSTREAM], 'unexpected upstream')
    require(list(fields(added, 'method')) == [['POST']], 'unexpected verbs')
    require(list(fields(added, 'max_size')) == [32768], 'unexpected request limit')
    require(list(fields(added, 'strip_path_prefix')) == [PREFIX], 'unexpected forwarding path')
    routes = [p for p in fields(added, 'path') if PREFIX not in p]
    require(routes == [[PREFIX + '/v1/' + p for p in ('reports', 'feedback', 'forget')]],
            'unexpected public paths')
    require(list(fields(added, 'log_skip')) == [True],
            'access logging exclusion missing')


def active():
    client = HTTPConnection(ADMIN, timeout=5)
    try:
        client.request('GET', '/config/')
        response = client.getresponse()
        require(response.status == 200, 'cannot verify running configuration')
        return json.loads(response.read())
    finally:
        client.close()


def check_http(host):
    for verb, path, status in (('POST', '/v1/reports', b'400'), ('POST', '/v1/feedback', b'400'),
                               ('POST', '/v1/forget', b'400'), ('GET', '/dashboard', b'404'),
                               ('GET', '/v1/reports', b'404')):
        args = ['curl.exe', '-q', '--silent', '--max-time', '8', '--noproxy', '*',
                '--resolve', host + ':443:127.0.0.1', '--request', verb, '--output', 'NUL',
                '--write-out', '%{http_code}', 'https://' + host + PREFIX + path]
        if verb == 'POST':
            args.extend(['--header', 'Content-Type: application/json', '--data', '{}'])
        proc = subprocess.run(args, capture_output=True, timeout=10)
        require(proc.returncode == 0 and proc.stdout == status, 'local TLS route check failed')


def replace_file(path, blob, backup, expected):
    require(not backup.exists(), 'backup already exists')
    # ReplaceFileW retains the original ACL and atomically keeps the previous
    # config in the same directory. No intermediate data leaves this machine.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix='.arkdps-') as tmp:
        staged = Path(tmp.name)
        tmp.write(blob)
    try:
        require(path.read_bytes() == expected and not backup.exists(), 'concurrent file change')
        replace = ctypes.WinDLL('kernel32', use_last_error=True).ReplaceFileW
        replace.argtypes = [ctypes.c_wchar_p] * 3 + [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
        replace.restype = ctypes.c_int
        if not replace(str(path), str(staged), str(backup), 0, None, None):
            raise Refuse('Windows file replacement failed, check host ACLs')
    finally:
        staged.unlink(missing_ok=True)

def run(args):
    path, exe = args.config.resolve(strict=True), args.exe.resolve(strict=True)
    original = path.read_bytes()
    require(digest(original) == args.expected.lower(), 'on-disk digest changed')
    snippet = Path(__file__).with_name('Caddyfile.inc').read_text(encoding='utf-8')
    if args.action == 'rollback':
        require(args.previous and re.fullmatch('[0-9a-f]{64}', args.previous), 'provide the previous SHA256')
        candidate = path.with_name(path.name + '.pre-arkdps-' + args.previous[:12]).read_bytes()
        require(digest(candidate) == args.previous and insert(candidate, args.host, snippet) == original,
                'backup does not exactly reverse this change')
    else:
        candidate = insert(original, args.host, snippet)

    def caddy(command, blob):
        argv = [exe, command, '--config', '-', '--adapter', 'caddyfile']
        if command == 'reload':
            argv.extend(['--address', ADMIN])
        else:
            argv.append('--validate')
        proc = subprocess.run(argv, input=blob, capture_output=True, timeout=25, cwd=path.parent)
        require(proc.returncode == 0, 'Caddy ' + command + ' failed')
        return json.loads(proc.stdout) if command == 'adapt' else None

    old = caddy('adapt', original)
    new = caddy('adapt', candidate)
    require(active() == old, 'on-disk configuration differs from the running one')
    if args.action == 'rollback':
        verify_delta(new, old)
    else:
        verify_delta(old, new)
    print('Verified unchanged neighboring routes, isolated POSTs, body cap and log exclusion.')
    print('Candidate SHA256', digest(candidate))
    if args.action == 'check':
        return
    require(active() == old, 'running config changed before apply')
    backup = path.with_name(path.name + '.pre-arkdps-' + digest(original)[:12])
    replace_file(path, candidate, backup, original)
    try:
        require(path.read_bytes() == candidate and backup.read_bytes() == original and active() == old,
                'unexpected change during apply')
        caddy('reload', candidate)
        time.sleep(0.4)
        require(active() == new, 'live config verification failed')
        if args.action == 'apply':
            check_http(args.host)
    except Exception:
        current = active()
        require(current in (old, new), 'another admin changed the live config, manual review required')
        replace_file(path, original, path.with_name(path.name + '.failed-arkdps-' + digest(candidate)[:12]), candidate)
        if current != old:
            caddy('reload', original)
        require(active() == old, 'reversal needs manual review')
        print('Restored and verified the previous configuration.')
        raise
    print('ARKDPS-EDGE-OK', args.action)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('check', 'apply', 'rollback'))
    p.add_argument('--config', required=True, type=Path)
    p.add_argument('--exe', required=True, type=Path)
    p.add_argument('--host', required=True)
    p.add_argument('--expected', required=True)
    p.add_argument('--previous')
    try:
        run(p.parse_args())
    except Refuse as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit('Edge operation failed: ' + type(exc).__name__)
