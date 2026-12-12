"""Exercise pre-transport bootstrap routing in an owned Windows process."""

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit


SCRIPT = Path(__file__).resolve()
if __package__ in (None, ''):
    sys.path.insert(0, str(SCRIPT.parents[2]))

from acceptance.local_runtime.serve import CORE_TARGETS, WINDOWS_BOOTSTRAP, sha256, write_json
from native_pc.probe_native_pc import ApiFailure, WindowsApi


LEASE_NS = 15 * 10**9
BODY_LIMIT = 128 * 1024
TRACE_HEADER = 'X-ArkDPS-Fixture'
VERSION = '2.8.01'
# The installed build includes this dynamic config service base. The Windows route
# below is the candidate served by LocalArknights, pending a client trace.
DYNAMIC_BOOTSTRAP_URL = f'https://game-config.hypergryph.com{WINDOWS_BOOTSTRAP}'


def process_identity(pid, handle):
    api = WindowsApi()
    image = Path(api.image_path(handle)).resolve(strict=True)
    return {'pid': pid, 'creation_filetime': api.process_times(handle)[0],
            'image': str(image), 'image_sha256': sha256(image), 'fixture_sha256': sha256(SCRIPT)}


def register(process, image, port, image_hash, fixture_hash):
    observed = process_identity(process.pid, int(process._handle))
    return {
        'process': {**observed, 'image': str(image), 'image_sha256': image_hash,
                    'fixture_sha256': fixture_hash},
        'port': port,
        'expires_ns': time.monotonic_ns() + LEASE_NS,
        'trace': secrets.token_hex(16),
    }


def check_lease(registration):
    now = time.monotonic_ns()
    expires = registration.get('expires_ns')
    if type(expires) is not int or not now < expires <= now + LEASE_NS:
        raise ValueError('expired_or_invalid_registration')


def route_bootstrap(request_url, registration, observed):
    """Resolve the one Windows bootstrap candidate before opening a socket."""
    if not isinstance(registration, dict) or not isinstance(registration.get('process'), dict):
        raise ValueError('invalid_registration')
    expected = registration['process']
    if any(expected.get(key) != observed[key] for key in ('pid', 'creation_filetime', 'image')):
        raise ValueError('process_identity_mismatch')
    if any(expected.get(key) != observed[key] for key in ('image_sha256', 'fixture_sha256')):
        raise ValueError('build_identity_mismatch')
    check_lease(registration)
    port, trace = registration.get('port'), registration.get('trace')
    if (type(port) is not int or not 1 <= port <= 65535
            or not isinstance(trace, str) or not re.fullmatch('[0-9a-f]{32}', trace)):
        raise ValueError('invalid_registration')
    if request_url != DYNAMIC_BOOTSTRAP_URL:
        raise ValueError('unrecognized_bootstrap_target')
    return f'http://127.0.0.1:{port}{WINDOWS_BOOTSTRAP}'


def local_path(url, port):
    if not isinstance(url, str) or any(ord(char) <= 32 or char in '\\?#' for char in url):
        raise ValueError('endpoint_outside_approved_origin')
    parts = urlsplit(url)
    if parts.scheme != 'http' or parts.netloc != f'127.0.0.1:{port}' or parts.path.startswith('//'):
        raise ValueError('endpoint_outside_approved_origin')
    return parts.path or '/'


def get_local_json(path, port, trace, receipt):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(3)
        receipt['attempted_paths'].append(path)
        connection.connect(('127.0.0.1', port))
        attempt = {'path': path, 'peer': list(connection.getpeername()),
                   'local': list(connection.getsockname())}
        receipt['http'].append(attempt)
        client = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
        client.sock = connection
        try:
            client.request('GET', path, headers={TRACE_HEADER: trace})
            with client.getresponse() as response:
                attempt['status'] = response.status
                if response.status != 200:
                    raise ValueError(f'unexpected_http_status_{response.status}')
                body = response.read(BODY_LIMIT + 1)
                if len(body) > BODY_LIMIT:
                    raise ValueError('http_body_too_large')
            attempt['body_sha256'] = hashlib.sha256(body).hexdigest()
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError('invalid_json_object')
            return payload
        finally:
            client.close()


def run_client():
    receipt = {'process': None, 'attempted_paths': [], 'http': [], 'config_accepted': False}
    try:
        api = WindowsApi()
        pid = os.getpid()
        handle = api.open_process(pid, 0x1000)  # PROCESS_QUERY_LIMITED_INFORMATION
        try:
            receipt['process'] = process_identity(pid, handle)
        finally:
            api.close(handle)
        raw = sys.stdin.buffer.read(8193)
        if not raw:
            raise ValueError('unregistered_process')
        if len(raw) > 8192:
            raise ValueError('invalid_registration')
        request = json.loads(raw)
        if not isinstance(request, dict) or not isinstance(request.get('registration'), dict):
            raise ValueError('invalid_registration')
        registration = request['registration']
        receipt['registration'] = registration
        request_url = request.get('request_url')
        local_url = route_bootstrap(request_url, registration, receipt['process'])
        receipt['bootstrap_route'] = {'requested_url': request_url, 'resolved_url': local_url}
        port, trace = registration['port'], registration['trace']
        config = get_local_json(local_path(local_url, port), port, trace, receipt)
        if config.get('funcVer') != 'V080':
            raise ValueError('unexpected_bootstrap_version')
        targets = {role: config.get(role) for role in CORE_TARGETS}
        paths = {role: local_path(url, port) for role, url in targets.items()}
        receipt['config'] = {'funcVer': config['funcVer'], **targets}
        check_lease(registration)
        version_path = paths['hv'].replace('{0}', 'Windows')
        version = get_local_json(version_path, port, trace, receipt)
        receipt['advertised_client'] = version.get('clientVersion')
        if receipt['advertised_client'] != VERSION:
            raise ValueError('unexpected_advertised_client')
        check_lease(registration)
        receipt['config_accepted'] = True
    except (ApiFailure, OSError, ValueError, http.client.HTTPException) as error:
        receipt['failure'] = str(error)
    print(json.dumps(receipt), flush=True)
    return 0 if receipt['config_accepted'] else 1


def run_fixture(port, *, request_url=DYNAMIC_BOOTSTRAP_URL):
    image = Path(sys.executable).resolve(strict=True)
    image_hash, fixture_hash = sha256(image), sha256(SCRIPT)
    with subprocess.Popen([str(image), '-I', '-B', '-S', str(SCRIPT), '--client'], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW) as child:
        try:
            registration = register(child, image, port, image_hash, fixture_hash)
            request = {'registration': registration, 'request_url': request_url}
            raw = json.dumps(request).encode('utf-8') if registration is not None else b''
            stdout, stderr = child.communicate(raw, timeout=12)
        except BaseException:
            child.kill()
            child.communicate()
            raise
    if not stdout:
        raise RuntimeError(f'Fixture child exited with {child.returncode}: {stderr.decode(errors="replace")}')
    return {'client_exit_code': child.returncode, 'client': json.loads(stdout),
            'real_client_verified': False, 'runtime_ready': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--port', type=int, help='Dedicated LocalArknights loopback listener port')
    parser.add_argument('--output', type=Path, help='Write the fixture-only receipt here')
    args = parser.parse_args()
    if args.client:
        sys.exit(run_client())
    if args.port is None or not 1 <= args.port <= 65535 or args.output is None:
        parser.error('--port (1–65535) and --output are required')
    result = run_fixture(args.port)
    write_json(args.output, result)
    sys.exit(result['client_exit_code'])
