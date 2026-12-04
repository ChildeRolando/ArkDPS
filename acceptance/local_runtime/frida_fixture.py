"""Validate Frida timing against a native fixture that opts into observation."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import socket
import struct
import subprocess
import sys
from threading import Thread, Timer
import time


SOURCE = Path(__file__).resolve()
if __package__ in (None, ''):
    sys.path.insert(0, str(SOURCE.parents[2]))

from acceptance.local_runtime.serve import sha256, write_json
from native_pc.frida_runtime import FRIDA_VERSION, GADGET_NAME, GADGET_SHA256
from native_pc.probe_native_pc import WindowsApi, same_path


CYCLE_COUNT = 32
HTTP_BODY = b'{"fixture":"ark50","ready":true}\n'


@contextmanager
def http_fixture(expected_path):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.client_address[0] != '127.0.0.1' or self.path not in ((expected_path,) if isinstance(expected_path,str) else expected_path):
                self.send_error(404)
                return
            requests.append({'method': self.command, 'path': self.path, 'status': 200, 'bytes': len(HTTP_BODY)})
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(HTTP_BODY)))
            self.end_headers()
            self.wfile.write(HTTP_BODY)

        def log_message(self, *_):
            pass

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .05})
        thread.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def rpc(frida):
    cancel = frida.Cancellable()
    timer = Timer(8, cancel.cancel)
    timer.start()
    try:
        with cancel:
            yield
    finally:
        timer.cancel()
        timer.join()


def read_fixture_line(process, path, number):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        rows = path.read_bytes().splitlines(keepends=True)
        if len(rows) > number and rows[number].endswith(b'\n'):
            record = json.loads(rows[number])
            if 'load_error' in record:
                raise RuntimeError(f"Owned LoadLibraryW returned Win32 {record['load_error']}")
            return record
        if process.poll() is not None:
            raise RuntimeError(f'Owned fixture exited with code {process.returncode} before record {number}')
        time.sleep(.02)
    raise TimeoutError(f'Owned fixture record {number} timed out')


def verify(observed, child_record, frequency, plan, requests):
    cycles = child_record['cycles']
    events = observed['events']
    if (observed['invalid'] or child_record['nonce'] != plan['nonce'] or frequency <= 0
            or len(cycles) != CYCLE_COUNT or len(events) != CYCLE_COUNT * 3 + 1):
        raise RuntimeError(f"Incomplete owned fixture event stream: {len(cycles)} native cycles, "
                           f"{len(events)} Frida records, rejected_input={observed['invalid']}")
    under_millisecond = 0
    for index, cycle in enumerate(cycles):
        if cycle['cycle'] != index or cycle['bytes'] != len(plan['nonce']) or cycle['ticks'] < 0:
            raise RuntimeError('Native fixture cycle did not prove the expected read')
        identity = {'cycle': index, 'handle': cycle['handle']}
        expected = [
            {'operation': 'open', **identity, 'file': plan['filename']},
            {'operation': 'read', **identity, 'bytes': cycle['bytes']},
            {'operation': 'close', **identity, 'succeeded': True},
        ]
        if events[index * 3:index * 3 + 3] != expected:
            raise RuntimeError(f'Frida file events did not correlate with native cycle {index}')
        if cycle['ticks'] * 1000 < frequency:
            under_millisecond += 1
    status = {'status': 200, 'bytes': len(HTTP_BODY)}
    if (child_record['http'] != status
            or events[-1] != {'operation': 'http', 'method': 'GET', 'url': plan['url'], **status}
            or requests != [{'method': 'GET', 'path': '/ark50-fixture/' + plan['nonce'], **status}]):
        raise RuntimeError('Frida HTTP event did not match the native client and loopback server')
    if not under_millisecond:
        raise RuntimeError('No independently measured native cycle was below 1 ms')
    return under_millisecond


def run(package, compiler, root):
    import frida

    gadget = package / 'collector' / 'vendor' / 'frida' / FRIDA_VERSION / GADGET_NAME
    if (os.name != 'nt' or struct.calcsize('P') != 8 or sys.version_info[:3] != (3, 12, 10)
            or not same_path(sys.executable, package / 'python' / 'python.exe')
            or frida.__version__ != FRIDA_VERSION or sha256(gadget) != GADGET_SHA256):
        raise ValueError('Use the prepared x64 Python 3.12.10 and matching pinned Frida assets')

    root.mkdir(parents=True, exist_ok=True)
    # The controlled workspace's Windows ACL also admits the restricted runner SID.
    work = root / ('owned-frida-' + secrets.token_hex(8))
    work.mkdir()
    print(f'Owned fixture artifacts: {work}', flush=True)
    executable = work / 'ark50-owned-fixture.exe'
    native_source = SOURCE.with_suffix('.cpp')
    script_path = SOURCE.with_suffix('.js')
    local_gadget = work / 'ark50-owned-gadget.dll'
    config = local_gadget.with_suffix('.config')
    receipt = {'fixture_pass': False, 'real_client_verified': False, 'runtime_ready': False,
               'python': '3.12.10', 'frida': FRIDA_VERSION, 'gadget_sha256': GADGET_SHA256,
               'native_source_sha256': sha256(native_source), 'script_sha256': sha256(script_path), 'phase': 'compile'}
    child = None
    token = secrets.token_urlsafe(32)
    nonce = secrets.token_hex(16)
    try:
        env = {**os.environ, 'PATH': str(compiler.parent) + os.pathsep + os.environ['PATH']}
        subprocess.run([str(compiler), '-std=c++17', '-O2', '-static', '-municode', str(native_source),
                        '-o', str(executable), '-lwinhttp'], env=env, check=True, timeout=40)
        exe_hash = sha256(executable)
        shutil.copyfile(gadget, local_gadget)
        if sha256(local_gadget) != GADGET_SHA256:
            raise RuntimeError('Staged fixture Gadget digest changed')

        receipt['phase'] = 'self_load_gadget'
        relative = '/ark50-fixture/' + nonce
        with http_fixture(relative) as (http_port, requests):
            with socket.socket() as reservation:
                reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                reservation.bind(('127.0.0.1', 0))
                port = reservation.getsockname()[1]
                write_json(config, {'interaction': {'type': 'listen', 'address': '127.0.0.1', 'port': port,
                                                      'on_load': 'resume', 'on_port_conflict': 'fail', 'token': token}})
            output = work / 'native.jsonl'
            with output.open('wb') as stream, (work / 'native.stderr').open('wb') as errors:
                child = subprocess.Popen([str(executable), str(local_gadget), nonce, str(http_port)], cwd=work,
                                         stdin=subprocess.PIPE, stdout=stream, stderr=errors,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
                identity = read_fixture_line(child, output, 0)
                api = WindowsApi()
                handle = int(child._handle)
                born, _ = api.process_times(handle)
                if (child.poll() is not None or child.pid != identity['pid'] or born != identity['birth_filetime']
                        or not same_path(api.image_path(handle), executable) or sha256(executable) != exe_hash):
                    raise RuntimeError('Owned launch handle disagrees with fixture PID, birth or image')
                receipt['process'] = {**identity, 'image': executable.name, 'image_sha256': exe_hash}
                address = f'127.0.0.1:{port}'
                manager = frida.get_device_manager()
                plan = {'pid': child.pid, 'nonce': nonce, 'cycles': CYCLE_COUNT, 'filename': f'ark50-{nonce}.fixture',
                        'url': f'http://127.0.0.1:{http_port}{relative}'}

                receipt['phase'] = 'authenticate_owned_gadget'
                with rpc(frida):
                    device = manager.add_remote_device(address, token=token)
                try:
                    with rpc(frida):
                        pids = [row.pid for row in device.enumerate_processes()]
                        if pids != [child.pid] or child.poll() is not None:
                            raise RuntimeError('Authenticated Gadget did not identify the owned fixture')
                        session = device.attach(child.pid)
                    try:
                        receipt['phase'] = 'create_and_load_owned_script'
                        source = 'const fixtureIdentity = ' + json.dumps(plan) + ';\n'
                        source += script_path.read_text(encoding='utf-8')
                        messages = queue.Queue()
                        with rpc(frida):
                            script = session.create_script(source, name='ark50-owned-fixture')
                            script.on('message', lambda message, _: messages.put(message))
                            script.load()
                        ready = messages.get(timeout=5)
                        if ready != {'type': 'send', 'payload': {'type': 'owned_fixture_ready',
                                                                  'pid': child.pid, 'nonce': nonce}}:
                            raise RuntimeError('Owned script did not return the matching READY event')
                        receipt['phase'] = 'measure_after_ready'
                        child.stdin.write(b'R')
                        child.stdin.flush()
                        result = read_fixture_line(child, output, 1)
                        with rpc(frida):
                            observations = script.exports_sync.receipt()
                            script.unload()
                        if not messages.empty():
                            raise RuntimeError('Owned script emitted unexpected messages during the fixture')
                    finally:
                        with rpc(frida):
                            session.detach()
                finally:
                    with rpc(frida):
                        manager.remove_remote_device(address)

                receipt['phase'] = 'correlate_native_and_frida'
                receipt['evidence'] = {'qpc': result, 'frida': observations, 'server': requests,
                                       'response_fields': sorted(json.loads(HTTP_BODY))}
                count = verify(observations, result, identity['qpc_frequency'], plan, requests)
                child.stdin.write(b'Q')
                child.stdin.flush()
                if child.wait(timeout=5) != 0:
                    raise RuntimeError(f'Owned fixture cleanup returned {child.returncode}')
                receipt.update(fixture_pass=True, phase='complete', under_one_ms=count, cycles=CYCLE_COUNT)
    except Exception as error:
        receipt['error'] = {'type': type(error).__name__, 'detail': str(error).replace(token, '[redacted]')}
        raise
    finally:
        if child is not None:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            child.stdin.close()
            receipt['child_exit_code'] = child.returncode
        config.unlink(missing_ok=True)
        write_json(work / 'receipt.json', receipt)
    print(f'{count}/{CYCLE_COUNT} complete native cycles below 1 ms, plus correlated loopback HTTP', flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--package', type=Path, required=True)
    cli.add_argument('--compiler', type=Path, required=True, help='64-bit MinGW g++.exe')
    cli.add_argument('--run-root', type=Path, required=True)
    options = cli.parse_args()
    run(options.package.resolve(strict=True), options.compiler.resolve(strict=True), options.run_root.resolve())
