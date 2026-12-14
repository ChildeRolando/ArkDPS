"""Exercise a receiver with disposable synthetic reports, always requesting deletion."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection
import json
from secrets import token_hex
import ssl
from urllib.parse import urlsplit


def check(origin, *, cafile=None):
    url = urlsplit(origin)
    local = url.scheme == 'http' and url.hostname == '127.0.0.1'
    if (not (local or url.scheme == 'https') or not url.hostname or url.username is not None
            or url.password is not None or url.query or url.fragment or not url.path.endswith('/')):
        raise ValueError('Use a private loopback or HTTPS service base URL ending in /')
    client = (HTTPConnection(url.hostname, url.port, timeout=10) if local else
              HTTPSConnection(url.hostname, url.port, timeout=10, context=ssl.create_default_context(cafile=cafile)))

    def send(method, route, payload, expected):
        body = json.dumps(payload, separators=(',', ':')).encode('utf-8')
        client.request(method, url.path + route, body=body, headers={'Content-Type': 'application/json'})
        response = client.getresponse()
        empty = not response.read(4096)
        if response.status != expected:
            raise RuntimeError(f'{method} {route} gave {response.status}, expected {expected}')
        if expected != 404 and (not empty or response.getheader('Cache-Control') != 'no-store'):
            raise RuntimeError('Check the response body and caching policy')
        client.close()

    def identifier(key):
        return sha256(bytes.fromhex(key)).hexdigest()[:32]

    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    first, second = token_hex(32), token_hex(32)
    record = dict(report_id=token_hex(16), day=today, version='0.0.0', entry='unknown',
                  groups=['updates'], outcome='complete', labels={'launch': 'selected'}, counts={'check_ok': 1})
    plan = dict(schema=1, experience_id=identifier(first), reports=[record])
    ticket = dict(schema=1, day=today, version='0.0.0', ticket=identifier(second), issue='other',
                  platform='unknown', status='unknown', fps='unknown', note='Synthetic service check',
                  trace=[dict(ago=10, event='stale', detail='read_failed'),
                         dict(ago=0, event='recovered', detail='5_to_10s')])
    try:
        send('POST', 'v1/reports', {}, 400)
        send('POST', 'v1/feedback', dict(ticket, trace=[dict(ago=0, event='invalid', detail='other')]), 400)
        for path, payload, key in [('v1/reports', plan, first), ('v1/feedback', ticket, second)]:
            try:
                send('POST', path, payload, 204)
                send('POST', path, payload, 204)
                if path == 'v1/feedback':
                    send('POST', path, dict(payload, note='Changed synthetic check'), 409)
            finally:
                send('POST', 'v1/forget', dict(schema=1, secret=key), 204)
            send('POST', path, payload, 410)
            print(f'PASS {path} accepted, retried, erased and late delivery rejected')
        if not local:
            send('GET', 'v1/reports', {}, 404)
            send('GET', 'dashboard', {}, 404)
    finally:
        client.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--cafile', help='Optional trusted CA bundle, e.g. python -m certifi')
    args = parser.parse_args()
    check(args.origin, cafile=args.cafile)
