"""Windows x64 regression for both PC interceptors over owned native children."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Queue
import secrets
import shutil
import socket
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path.insert(0, str(ROOT))
import capture_demand_dll_source as fixture
from native_owned_transport import select_owned_recovery
from native_transport_recovery_owned import check_rejection
from capture_demand_engine_bundle import damage_bundle
from native_pc.frida_runtime import DEFAULT_ASSET, FRIDA_VERSION, GADGET_SHA256
from native_pc.native_event_runtime.build import DEFAULT_OUTPUT, JSON_FILES
from native_pc.native_event_runtime.smoke import Fixture
from native_pc.native_hook_source import NativePipe


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def once(text, marker, replacement):
    if text.count(marker) != 1:
        raise RuntimeError(f'Owned fixture setup changed at {marker!r}')
    return text.replace(marker, replacement)


def ledger_bundle(root, options):
    text = damage_bundle(root, dict(options, atomic_pressure=True, hit_evidence=True,
                                    source_reference=True, shared_store=True, callbacks=True,
                                    buff_pairs=0))
    # Use existing owned exports reserved for two unneeded formula variants.
    # Callback bodies, contracts, replay, C8 and publication are unmodified.
    marker = 'const addresses=hooks.map'
    text = once(text, marker, """
hookIds[6]=22;hooks[6]=f.callback('Execute',f.blockDamage);
hookIds[10]=23;hooks[10]=f.callback('OnDestroy',f.controllerClass);
""" + marker)
    marker = '// Serialize the same owned fixture'
    return once(text, marker, (TESTS / 'pc_async_owned.js').read_text(encoding='utf-8') + '\n' + marker)


def source(helper, *, missing=False):
    with patch.object(fixture, 'damage_bundle', ledger_bundle):
        return fixture.source(ROOT, helper, missing=missing)


def build(directory, cache):
    assert digest(cache / 'json.hpp') == JSON_FILES[0][2]
    helper = directory / 'CaptureDemandFixture.dll'
    command = ['g++', '-std=c++17', '-shared', '-O2', '-static', '-DNOMINMAX',
               '-I' + str(cache), str(TESTS / 'pc_async_owned.cpp'), '-o', str(helper)]
    subprocess.run(command, check=True, timeout=90, creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    return helper


def install(helper, world):
    ranges = world['ranges']
    start = min(int(r['address'], 0) for r in ranges) & ~65535
    end = (max(int(r['address'], 0) + len(r['bytes']) for r in ranges) + 65535) & ~65535
    assert 65536 <= start < end and end - start <= 64 * 1024 * 1024
    alloc = ctypes.WinDLL('kernel32').VirtualAlloc
    alloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
    alloc.restype = ctypes.c_void_p
    assert alloc(start, end - start, 0x3000, 4) == start, 'fixed owned mapping unavailable'
    for span in ranges:
        address, data = int(span['address'], 0), bytes(span['bytes'])
        assert start <= address <= end - len(data)
        ctypes.memmove(address, data, len(data))
    write(Path('recipe.json'), {'routes': world['routes']})
    helper.DemandInstall.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_size_t]
    assert helper.DemandInstall(b'recipe.json', start, end) == 0, helper.DemandError()
    return {'mapped': end - start, 'edges': [len(r) for r in world['routes']]}


def child(backend):
    kernel = ctypes.WinDLL('kernel32')
    times = [wintypes.FILETIME() for _ in range(4)]
    assert kernel.GetProcessTimes(wintypes.HANDLE(-1), *(ctypes.byref(t) for t in times))
    helper = ctypes.WinDLL(str(Path('CaptureDemandFixture.dll').resolve()))
    helper.DemandError.restype = ctypes.c_char_p
    helper.RunBatch.argtypes = [ctypes.c_uint, ctypes.c_uint, *([ctypes.POINTER(ctypes.c_uint64)] * 2)]
    print(json.dumps({'pid': os.getpid(), 'created': times[0].dwHighDateTime << 32 | times[0].dwLowDateTime}), flush=True)
    library = None
    for line in sys.stdin:
        command = json.loads(line)
        op = command['operation']
        if op == 'exit':
            return
        if op == 'load' and library is None:
            target = 'fixture.dll' if backend == 'frida' else DEFAULT_OUTPUT.name
            library = ctypes.WinDLL(str(Path(target).resolve()))
            reply = {'loaded': True}
        elif op == 'install':
            reply = install(helper, command['world'])
        elif op == 'batch':
            cycles, ns = ctypes.c_uint64(), ctypes.c_uint64()
            edges = helper.RunBatch(command['route'], command['count'], ctypes.byref(cycles), ctypes.byref(ns))
            assert edges > 0, helper.DemandError()
            reply = dict(edges=edges, cycles=cycles.value, ns=ns.value)
        else:
            raise ValueError('Unknown owned fixture command')
        print(json.dumps(reply), flush=True)


class CaptureHost(Fixture):
    def stage_gadget(self):
        if self.backend == 'frida':
            assert digest(DEFAULT_ASSET) == GADGET_SHA256
            shutil.copyfile(DEFAULT_ASSET, self.root / 'fixture.dll')
            with socket.socket() as s:
                s.bind(('127.0.0.1', 0))
                port = s.getsockname()[1]
            self.endpoint = f'127.0.0.1:{port}'
            self.secret = secrets.token_urlsafe(32)
            write(self.root / 'fixture.config', {
                'interaction': {'type': 'listen', 'address': '127.0.0.1', 'port': port,
                                'token': self.secret, 'on_load': 'resume', 'on_port_conflict': 'fail'},
                'teardown': 'full', 'runtime': 'qjs'})

    def load_components(self):
        self.command('load')

    @contextmanager
    def loaded(self, script):
        self.configure(source=script)
        if self.backend == 'arkpie':
            self.load_components()
            yield
            return
        import frida
        from native_pc.frida_capture import capture_script
        assert frida.__version__ == FRIDA_VERSION
        config = self.binary.with_suffix('.json')
        write(config, dict(json.loads(config.read_bytes()), interceptor='frida'))
        self.load_components()
        manager = frida.get_device_manager()
        device = manager.add_remote_device(self.endpoint, token=self.secret)
        try:
            assert [p.pid for p in device.enumerate_processes()] == [self.process.pid]
            session = device.attach(self.process.pid, realm='native')
            try:
                messages = Queue()
                adapter = session.create_script(capture_script(self.binary), runtime='qjs')
                adapter.on('message', lambda msg, _: messages.put(msg))
                adapter.load()
                try:
                    msg = messages.get(timeout=10)
                    hello = msg.get('payload', {})
                    assert hello.get('frida_capture') == 1 and hello['pid'] == self.process.pid, msg
                    self.adapter = adapter
                    yield
                    assert messages.empty(), messages.get_nowait()
                finally:
                    if not adapter.is_destroyed:
                        adapter.unload()
            finally:
                session.detach()
        finally:
            manager.remove_remote_device(self.endpoint)


class Host(CaptureHost):
    def __init__(self, root, backend, binary, helper):
        self.root, self.backend = root, backend
        self.binary = root / DEFAULT_OUTPUT.name
        shutil.copyfile(binary, self.binary)
        shutil.copyfile(helper, root / helper.name)
        self.stage_gadget()
        self.process = subprocess.Popen(
            [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--child', backend],
            cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
            creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW)
        self.lines = Queue()

        def reader():
            for line in self.process.stdout:
                self.lines.put(line)
            self.lines.put(None)

        Thread(target=reader, daemon=True).start()
        self.identity = self.receive()
        assert self.identity['pid'] == self.process.pid
        self.token = secrets.token_urlsafe(48)
        self.pipe_name = r'\\.\pipe\ArkDPS.NativeEvents.' + secrets.token_hex(16)


@contextmanager
def connected(host, script):
    try:
        with host.loaded(script):
            pipe = NativePipe(host.pipe_name, host.process.pid, timeout=15)
            try:
                hello = pipe.request('initialize', token=host.token, timeout=15)
                ready = hello['ready']
                assert 'fixture_setup_error' not in ready, ready
                assert ready['interceptor'] == host.backend
                if host.backend == 'frida':
                    assert host.adapter.exports_sync.retired() is False
                select_owned_recovery(pipe, hello)
                layout = host.command('install', world=ready['world'])
                assert layout['edges'] == [14, 54, 20, 14, 2], layout
                yield pipe, ready
            finally:
                pipe.close()
    finally:
        host.close()
        assert host.process.returncode == 0, host.process.returncode


def mark(pipe, kind='fresh', *, timing=None):
    options = dict(sampling=kind, native_publication_version=1)
    if timing is not None:
        options['native_timing'] = dict(version=1, enabled=timing, snapshot=True)
    deadline = time.monotonic() + 10
    while True:
        reply = pipe.request('mark', **options)
        assert not reply.get('error') and not reply.get('stopped')
        if not reply.get('retry'):
            return reply
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Timed out in {kind} mark: {reply.get('mark_retry_reason')}")
        options['sample_request'] = reply['native_sample_request']
        time.sleep(.02)


def request_counts(pipe, enabled, kind='fresh'):
    result = mark(pipe, kind, timing=enabled)
    assert result['native_timing_control']['enabled'] is enabled
    snapshot = result['native_timing']
    assert snapshot['enabled'] is enabled and snapshot['cumulative'] and not snapshot['thread_overflow']
    assert not snapshot['skipped_busy_cells'] and not snapshot['omitted_cells']
    counts = Counter()
    for row in snapshot['rows']:
        counts[row['kind']] += row['calls']
    return counts


def check_edges(result, expected):
    state = result['native_async_capture']
    assert not state['failure_code'] and state['active'] == 0
    for field in 'reserved_ticket processed_ticket published_ticket closed_ticket'.split():
        assert state[field] == expected, (field, state[field], expected)
    lane, = state['lane_metrics']
    assert lane['captured_records'] == lane['consumed_records'] == expected
    assert lane['captured_bytes'] == lane['consumed_bytes']
    assert lane['counter_snapshot_consistent'] and lane['capture_uncertain_records'] == 0
    return (state['replayed_snapshot_bytes'], lane['captured_bytes'])


def read(pipe, result, after, *, terminal=False):
    operation = 'terminal_read' if terminal else 'read'
    reply = pipe.request(operation, after=after, through=result['sequence'],
                         publication_token=result['native_publication']['token'])
    assert not reply.get('retry') and not reply.get('error')
    if terminal:
        assert reply['terminal_only'] and reply['terminal_boundary'] == result['terminal_boundary']
    events = reply['events']
    assert [e['sequence'] for e in events] == list(range(after + 1, result['sequence'] + 1))
    return events


def check_hits(events, routes):
    iterator = iter(events)
    for route in routes:
        if route != 3:
            hit = next(iterator)
            assert hit['kind'] == 'damage_settlement' and hit['amount'] == 0
            assert (hit['source'], hit['target'], hit['source_instance_uid'], hit['target_uid']) == (
                'char_shared', 'enemy_mixed_demand', 301, '302')
        entry = next(iterator)
        assert entry['kind'] == 'atomic_hp_commit'
        ledger = entry['proof']['atomic_hp_commit']
        assert ledger['version'] == 8 and ledger['complete'] is True
        target, = ledger['targets']
        frame, = ledger['frames']
        paid = 30 if route == 2 else 40
        assert ledger['transfers'] == [[ledger['root_frame_id'], 'hp', 50, 50 - paid, None]]
        assert target['total_hp_debit'] == paid and target['target_uid'] == '302'
        if route == 3:
            assert not ledger['components'] and ledger['observations'][0]['source_status'] == 'conflict'
            assert frame['event_sequence'] is None and target['unattributed_hp_debit'] == 40
            continue
        assert frame['event_sequence'] == hit['sequence'] and target['attributed_hp_debit'] == paid
        part, = ledger['components']
        assert part['nominal']['amount'] == 40 and part['mitigation'] == [str(80 << 32), str(40 << 32)]
        if route == 2:
            layer, = part['shield_layers']
            assert [layer[k] for k in ('before', 'after', 'absorbed')] == [10, 0, 10]
        else:
            assert part['shield_layers'] is None
    assert next(iterator, None) is None


class Trial:
    def __init__(self, host, connection):
        self.host = host
        self.pipe, ready = connection
        assert ready['initial_sequence'] == 1
        self.after = self.edges = 0
        self.payload = self.queued = 0
        paused = self.pipe.request('capture_control', paused=True, revision=1)
        assert paused['native_quiet'] and paused['paused']
        assert host.command('batch', route=0, count=2)['edges'] == 28
        resumed = self.pipe.request('capture_control', paused=False, revision=2)
        assert resumed['native_quiet'] and not resumed['paused']

    def run(self, route, count):
        row = self.host.command('batch', route=route, count=count)
        self.edges += row['edges']
        result = mark(self.pipe)
        payload, queued = check_edges(result, self.edges)
        events = read(self.pipe, result, self.after)
        if not self.after:
            assert events[0]['kind'] == 'enemy_enter'
        check_hits(events if self.after else events[1:], [route] * count)
        self.after = result['sequence']
        reply = self.pipe.request('ack', sequence=self.after)
        assert reply['acknowledged'] == self.after
        row.update(route=route, count=count, snapshot_bytes=payload - self.payload,
                   queue_bytes=queued - self.queued, ack=self.after,
                   events_sha256=sha256(json.dumps(events, sort_keys=True).encode()).hexdigest())
        self.payload, self.queued = payload, queued
        return row

    def finish(self, *, verify_timing=False):
        if verify_timing:
            # Enable only after all measured batches. Resume must keep the
            # same table and a disabled interval must not change its counts.
            assert not request_counts(self.pipe, False)
            request_counts(self.pipe, True)
            assert self.pipe.request('capture_status')['paused'] is False
        routes = [0, 1, 2, 3, 0]
        for route in routes:
            self.edges += self.host.command('batch', route=route, count=1)['edges']
        result = mark(self.pipe)
        check_edges(result, self.edges)
        assert result['enemy_damage_unknown'] is True and result['sequence'] == self.after + 9
        check_rejection(self.pipe, 'ack', 'request_rejected', sequence=result['sequence'])
        # Drop the transport between mark and read. No new process or listener
        # is created. A false ACK claim must not skip the undelivered tail.
        self.pipe.close()
        pipe = NativePipe(self.host.pipe_name, self.host.process.pid, timeout=5)
        try:
            check_rejection(pipe, 'resume', 'resume_rejected', token=self.host.token,
                            queue_epoch=1, ack_lower=self.after + 1, ack_upper=self.after + 1)
            resume = pipe.request('resume', token=self.host.token, queue_epoch=1,
                                  ack_lower=self.after, ack_upper=self.after)
            assert resume['acknowledged'] == resume['delivered'] == self.after
            events = read(pipe, result, self.after)
            check_hits(events, routes)
            if verify_timing:
                before = request_counts(pipe, False)
                assert before['request_mark'] and before['request_other'] == before['request_read'] == 1
                assert not before['request_ack']
                assert read(pipe, result, self.after) == events
                assert request_counts(pipe, True) == before
            self.edges += self.host.command('batch', route=4, count=1)['edges']
            final = mark(pipe, 'terminal')
            payload, queued = check_edges(final, self.edges)
            assert final['native_publication']['terminal_verified']
            assert final['terminal_boundary']['native_frame'] == 30
            assert final['sequence'] == result['sequence']
            for _ in range(2):
                assert read(pipe, final, self.after, terminal=True) == events
            ack = pipe.request('ack', sequence=final['sequence'])
            assert ack['acknowledged'] == final['sequence']
            if verify_timing:
                after = request_counts(pipe, True, 'terminal')
                assert after['request_read'] == 3 and after['request_ack'] == 1
                assert after['transport_parse'] > before['transport_parse']
            stop = pipe.request('stop')
            assert stop['native_quiet'] and stop['active'] == 0
            # A lost stop response must remain retrievable after retiring
            # the producer. No old token may reopen the event cursor.
            pipe.close()
            pipe = NativePipe(self.host.pipe_name, self.host.process.pid, timeout=5)
            check_rejection(pipe, 'resume', 'resume_rejected', token=self.host.token,
                            queue_epoch=1, ack_lower=final['sequence'], ack_upper=final['sequence'])
            pipe.close()
            pipe = NativePipe(self.host.pipe_name, self.host.process.pid, timeout=5)
            assert pipe.request('stop', token=self.host.token) == stop
            if self.host.backend == 'frida':
                assert self.host.adapter.exports_sync.retired() is True
                assert self.host.command('batch', route=0, count=1)['edges'] == 14
            return dict(events=events, terminal=final['terminal_boundary'], resume=resume,
                        rejected_early_ack=True, rejected_false_resume=True, quiet_stop=True, repeated_stop=True,
                        ack=ack['acknowledged'], edges=self.edges, snapshot_bytes=payload,
                        queue_bytes=queued)
        finally:
            pipe.close()


def missing_evidence(host, script):
    with connected(host, script) as (pipe, ready):
        assert ready['missing']['field']['offset'] == 48
        assert host.command('batch', route=0, count=1)['edges'] == 14
        try:
            mark(pipe)
        except RuntimeError as exc:
            assert 'native capture failed: code=6' in str(exc) and pipe._poisoned
            try:
                pipe.request('ack', sequence=1)
            except RuntimeError:
                if host.backend == 'frida':
                    deadline = time.monotonic() + 5
                    while host.adapter.exports_sync.retired() is not True:
                        assert time.monotonic() < deadline, 'failed worker did not retire'
                        time.sleep(.02)
                return str(exc)
        raise AssertionError('Missing required evidence allowed a publication or ACK')


def lose_listener(host, script):
    """A script unload must invalidate the apparently healthy pipe and old mark."""
    with connected(host, script) as (pipe, _):
        assert host.command('batch', route=2, count=1)['edges'] == 20
        result = mark(pipe)
        assert result['sequence'] == 3
        host.adapter.unload()
        assert host.adapter.is_destroyed
        try:
            read(pipe, result, 0)
        except RuntimeError as exc:
            assert 'native capture failed: code=5' in str(exc) and pipe._poisoned
            return str(exc)
        raise AssertionError('Lost Frida listeners still authorized the retained publication')


def paired(binary, helper, directory, pairs, count):
    script = source(helper)
    methods = ('arkpie', 'frida')
    rows = []
    trials = {}
    with ExitStack() as stack:
        for name in methods:
            host_root = Path(stack.enter_context(TemporaryDirectory(dir=directory)))
            host = Host(host_root, name, binary, helper)
            trials[name] = Trial(host, stack.enter_context(connected(host, script)))
        for pair in range(-1, pairs):
            for route in (0, 1, 2):
                order = methods if pair % 2 == 0 else methods[::-1]
                row = {'pair': pair, 'order': order}
                for name in order:
                    row[name] = trials[name].run(route, 4 if pair < 0 else count)
                for field in ('edges', 'ack', 'snapshot_bytes', 'queue_bytes', 'events_sha256'):
                    assert row['arkpie'][field] == row['frida'][field], (field, row)
                rows.append(row)
            print(f'Completed pair {pair}', flush=True)
        tail = {name: trials[name].finish(verify_timing=True) for name in methods}
        assert tail['arkpie'] == tail['frida'], 'Final events, boundary, recovery or counters differ'
    errors = {}
    for name in methods:
        with TemporaryDirectory(dir=directory) as td:
            errors[name] = missing_evidence(Host(Path(td), name, binary, helper),
                                             source(helper, missing=True))
    with TemporaryDirectory(dir=directory) as td:
        lost = lose_listener(Host(Path(td), 'frida', binary, helper), script)
    summary = {}
    for route, label in enumerate(('direct', 'buff20', 'shield')):
        runs = [r for r in rows if r['pair'] >= 0 and r['arkpie']['route'] == route]
        summary[label] = {name: {field: median(r[name][field] for r in runs)
                                for field in ('edges', 'snapshot_bytes', 'queue_bytes', 'cycles', 'ns')}
                          for name in methods}
    return dict(rows=rows, summary=summary, final=tail, missing_evidence=errors,
                lost_listener=lost, script_sha256=sha256(script.encode()).hexdigest())


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('--cache', type=Path, default=DEFAULT_OUTPUT.parent / 'dependencies')
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--pairs', type=int, choices=(2, 4, 6, 8), default=4)
    parser.add_argument('--count', type=int, default=64)
    args = parser.parse_args()
    if not __debug__ or not 1 <= args.count <= 256:
        raise ValueError('Assertions required. Set --count between 1 and 256.')
    if args.receipt.exists():
        raise FileExistsError(args.receipt)
    args.receipt.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=args.receipt.resolve().parent) as temporary:
        directory = Path(temporary)
        helper = build(directory, args.cache.resolve())
        # Freeze one copy so both providers use exactly the same bytes.
        binary = directory / DEFAULT_OUTPUT.name
        shutil.copyfile(args.binary, binary)
        result = paired(binary, helper, directory, args.pairs, args.count)
        files = [Path(__file__).resolve(), TESTS / 'pc_async_owned.cpp', TESTS / 'pc_async_owned.js',
                 TESTS / 'capture_demand_dll_helper.cpp', ROOT / 'native_pc/frida_capture.py']
        result.update(sources={str(p.relative_to(ROOT).as_posix()): digest(p) for p in files},
                      binary_sha256=digest(binary), helper_sha256=digest(helper),
                      gadget_sha256=digest(DEFAULT_ASSET), frida_version=FRIDA_VERSION,
                      native_compiler=subprocess.check_output(['g++', '--version'], text=True).splitlines()[0],
                      owned_only=True, pairs=args.pairs, count=args.count)
        write(args.receipt, result)
        print(json.dumps(result['summary'], indent=2))


if __name__ == '__main__':
    if sys.argv[1:2] == ['--child']:
        if not __debug__ or sys.argv[2:] not in (['arkpie'], ['frida']):
            raise ValueError('Invalid owned child arguments')
        child(sys.argv[2])
    else:
        main()
