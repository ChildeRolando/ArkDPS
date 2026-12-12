"""Run the first-hop contract with Windows processes and a real HTTP listener."""

from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import socket
import sys
import threading

import pytest

from acceptance.local_runtime import first_hop
from acceptance.local_runtime.serve import CORE_TARGETS, WINDOWS_BOOTSTRAP, write_json


pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='uses Windows process creation identity')
ORIGINAL_URL = 'https://game-config.hypergryph.com/api/remote_config/1/prod/default/Windows/network_config'
VERSION_TEMPLATE = '/owned-fixture/config/{0}/version'
VERSION_PATH = '/owned-fixture/config/Windows/version'


@contextmanager
def loopback_server(*, override=None, redirect=False):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status = 200
            if self.path == WINDOWS_BOOTSTRAP:
                base = f'http://127.0.0.1:{self.server.server_port}'
                reply = {'funcVer': 'V080', **dict.fromkeys(CORE_TARGETS, base),
                         'hv': base + VERSION_TEMPLATE}
                reply.update(override or {})
                if redirect:
                    status = 302
            elif self.path == VERSION_PATH:
                reply = {'clientVersion': '2.8.01'}
            else:
                status, reply = 404, {}
            body = json.dumps(reply).encode('utf-8')
            requests.append({'path': self.path, 'peer': list(self.client_address), 'status': status,
                             'trace': self.headers.get(first_hop.TRACE_HEADER), 'response': reply,
                             'body_sha256': hashlib.sha256(body).hexdigest()})
            self.send_response(status)
            if status == 302:
                self.send_header('Location', 'http://bootstrap.example.invalid/redirect')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    requests = []
    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        thread.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            thread.join()


def save(tmp_path, result, requests):
    write_json(tmp_path / 'receipt.json', {**result, 'server_requests': requests})


def test_registered_process_routes_original_url_then_uses_advertised_version_url(tmp_path, monkeypatch):
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('NO_PROXY', '')
    with loopback_server() as (port, requests):
        result = first_hop.run_fixture(port, request_url=ORIGINAL_URL)
    save(tmp_path, result, requests)

    client = result['client']
    assert result['client_exit_code'] == 0
    assert result['real_client_verified'] is result['runtime_ready'] is False
    assert client['config_accepted'] is True
    assert client['bootstrap_route'] == {'requested_url': ORIGINAL_URL,
                                        'resolved_url': f'http://127.0.0.1:{port}{WINDOWS_BOOTSTRAP}'}
    assert client['process'] == client['registration']['process']
    assert client['process']['creation_filetime'] > 0
    assert client['process']['fixture_sha256'] == first_hop.sha256(first_hop.SCRIPT)
    assert client['config'] == requests[0]['response']
    assert client['advertised_client'] == requests[1]['response']['clientVersion']
    assert client['attempted_paths'] == [WINDOWS_BOOTSTRAP, VERSION_PATH]
    assert len(requests) == len(client['http']) == 2
    for request, connection in zip(requests, client['http']):
        assert request['trace'] == client['registration']['trace']
        assert request['peer'] == connection['local']
        assert connection['peer'] == ['127.0.0.1', port]
        assert request['body_sha256'] == connection['body_sha256']


@pytest.mark.parametrize(('key', 'value', 'reason'), [
    ('pid', 0, 'process_identity_mismatch'),
    ('creation_filetime', 1, 'process_identity_mismatch'),
    ('image', 'other.exe', 'process_identity_mismatch'),
    ('image_sha256', '0' * 64, 'build_identity_mismatch'),
    ('fixture_sha256', '0' * 64, 'build_identity_mismatch'),
    ('expires_ns', 1, 'expired_or_invalid_registration'),
    (None, None, 'unregistered_process'),
])
def test_registration_rejections_before_network(tmp_path, monkeypatch, key, value, reason):
    original = first_hop.register

    def change_registration(*args):
        registration = original(*args)
        if key is None:
            return None
        if key == 'expires_ns':
            registration[key] = value
        else:
            registration['process'][key] = value
        return registration

    monkeypatch.setattr(first_hop, 'register', change_registration)
    with loopback_server() as (port, requests):
        result = first_hop.run_fixture(port)
    save(tmp_path, result, requests)
    assert result['client_exit_code'] == 1
    assert result['client']['failure'] == reason
    assert result['client']['attempted_paths'] == requests == []
    assert 'bootstrap_route' not in result['client']


def test_registration_cannot_be_replayed_into_another_process(tmp_path, monkeypatch):
    with loopback_server() as (port, requests):
        first = first_hop.run_fixture(port)
        assert first['client_exit_code'] == 0
        monkeypatch.setattr(first_hop, 'register', lambda *args: first['client']['registration'])
        second = first_hop.run_fixture(port)
    save(tmp_path, {'registered': first, 'replayed': second}, requests)
    assert second['client_exit_code'] == 1
    assert second['client']['process']['creation_filetime'] != first['client']['process']['creation_filetime']
    assert second['client']['failure'] == 'process_identity_mismatch'
    assert second['client']['attempted_paths'] == []
    assert len(requests) == 2


def test_missing_local_listener_fails_without_fallback(tmp_path):
    # Reserve the exact port without listening so another process cannot take it.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
        reserved.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        reserved.bind(('127.0.0.1', 0))
        result = first_hop.run_fixture(reserved.getsockname()[1])
    save(tmp_path, result, [])
    assert result['client_exit_code'] == 1
    assert '10061' in result['client']['failure']
    assert result['client']['bootstrap_route']['requested_url'] == ORIGINAL_URL
    assert result['client']['attempted_paths'] == [WINDOWS_BOOTSTRAP]
    assert result['client']['http'] == []


@pytest.mark.parametrize('target', [
    'https://unknown.example.invalid' + WINDOWS_BOOTSTRAP,
    'https://ak-conf.hypergryph.com/config/prod/official/network_config',
    ORIGINAL_URL.replace('network_config', 'remote_config'),
    ORIGINAL_URL + '?extra=1',
    'http://127.0.0.1:1' + WINDOWS_BOOTSTRAP,
], ids=['unknown-host', 'embedded-legacy-route', 'sdk-route', 'query', 'direct-loopback'])
def test_unrecognized_bootstrap_target_is_rejected_before_network(tmp_path, target):
    with loopback_server() as (port, requests):
        result = first_hop.run_fixture(port, request_url=target)
    save(tmp_path, {**result, 'input_url': target}, requests)
    assert result['client_exit_code'] == 1
    assert result['client']['failure'] == 'unrecognized_bootstrap_target'
    assert 'bootstrap_route' not in result['client']
    assert result['client']['attempted_paths'] == result['client']['http'] == requests == []


@pytest.mark.parametrize(('override', 'redirect', 'reason'), [
    ({'hv': 'http://bootstrap.example.invalid/version'}, False, 'endpoint_outside_approved_origin'),
    ({'gs': 'http://192.0.2.1/'}, False, 'endpoint_outside_approved_origin'),
    ({'u8': 'http://[2001:db8::1]/u8'}, False, 'endpoint_outside_approved_origin'),
    ({'hu': 'http://127.0.0.1:1/assets'}, False, 'endpoint_outside_approved_origin'),
    ({'funcVer': 'V079'}, False, 'unexpected_bootstrap_version'),
    ({}, True, 'unexpected_http_status_302'),
])
def test_rejects_unsafe_or_incompatible_server_choices(tmp_path, override, redirect, reason):
    with loopback_server(override=override, redirect=redirect) as (port, requests):
        result = first_hop.run_fixture(port)
    save(tmp_path, result, requests)
    assert result['client_exit_code'] == 1
    assert result['client']['failure'] == reason
    assert result['client']['attempted_paths'] == [WINDOWS_BOOTSTRAP]
    assert [request['path'] for request in requests] == [WINDOWS_BOOTSTRAP]
