"""Verify the recovery DLL's fatal reply and stop receipt in owned processes."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time


from native_owned_transport import HISTORICAL_RECOVERY, select_owned_recovery, verify_fixture_pair


def verify_binary(baseline, binary):
    manifest = json.loads(binary.with_suffix('.build.json').read_text(encoding='utf-8'))
    digest = sha256(binary.read_bytes()).hexdigest()
    sources = manifest['sources']
    native = baseline / 'native_pc/native_event_runtime'
    if not {'engine.cpp', 'server.cpp', 'hooks.S', 'bridge.js', 'publication.js'} <= sources.keys():
        raise ValueError('Incomplete runtime build manifest')
    if any(Path(name).name != name for name in sources):
        raise ValueError('Expected flat runtime source paths')
    if manifest['sha256'] != digest or any(
            manifest['sources'][name] != sha256((native / name).read_bytes()).hexdigest()
            for name in sources):
        raise ValueError('DLL and checked-out runtime sources do not match the build manifest')
    return digest


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f'Recovery fixture changed near {old!r}')
    return source.replace(old, new)


def wait_for(predicate, message, *, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(message)
        time.sleep(.005)


def intercept_reply(pipe, before_read, *, drop):
    from event_probe import ObserverReadRetry

    original_io = pipe._io
    capture = bytearray()
    receipt = {}

    def io(operation, buffer, size, deadline):
        if operation != 'ReadFile':
            return original_io(operation, buffer, size, deadline)
        if not capture:
            before_read()
        count = original_io(operation, buffer, size, deadline)
        capture.extend(buffer.raw[:count])
        if b'\n' in capture:
            line, _, tail = capture.partition(b'\n')
            assert not tail
            receipt.update(json.loads(line))
            assert receipt['id'] == pipe._id
            if drop:
                raise ObserverReadRetry('owned client discarded a complete reply before decoding')
        return count

    pipe._io = io
    return receipt


def fatal_case(fixture, binary, *, drop, historical=False):
    from event_probe import ObserverReadRetry
    from native_pc.native_hook_source import NativePipe
    from native_transport_recovery_owned import fixture_source

    source = replace_once(fixture_source(binary), 'sequence<=12', 'sequence<=0')
    source = replace_once(source, 'const sequence=ownedCanonicalStore.sequence',
                          "throw TypeError('ark33-private-fixture-text');\n const sequence=ownedCanonicalStore.sequence")
    fixture.configure(source=source)
    original = fixture.command('load')['code']
    pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
    try:
        ready = pipe.request('initialize', token=fixture.token)
        assert ready['transport_resume_version'] == 1
        selection = select_owned_recovery(pipe, ready, historical=historical)
        assert fixture.command('snapshot')['code']['Integer'] != original['Integer']
        wire = intercept_reply(pipe, lambda: fixture.command('benchmark', count=8), drop=drop)
        try:
            pipe.request('mark')
        except ObserverReadRetry as exc:
            assert drop and not hasattr(exc, 'runtime_failure')
        except RuntimeError as exc:
            from metrics import sanitize_native_runtime_failure
            # Owned fixture labels are intentionally outside the product hook
            # allowlist. Compare the same finite diagnostic the client admits.
            assert not drop and exc.runtime_failure == sanitize_native_runtime_failure(wire['runtime_failure'])
        else:
            raise AssertionError('a fatal projection produced a successful mark')
        first = wire['runtime_failure']
        assert first['version'] == 1 and first['stage'] > 0
        assert 'ark33-private-fixture-text' not in json.dumps(wire)
        wait_for(lambda: fixture.command('snapshot')['code'] == original, 'fatal cleanup did not disable hooks')
        assert fixture.command('benchmark', count=1)['total'] == 650
        assert fixture.process.poll() is None
    finally:
        pipe.close()
    return {'transport_selection': selection,
            'first_cause_at_wire_boundary': first, 'host_received_first_reply': not drop,
            'physical_disable_observed': True, 'quiet_receipt_observed': False}


def stop_source(binary):
    from native_pc.native_event_runtime.smoke import export_offsets

    offset = export_offsets(binary)['ArkDpsTestSlow']
    return r'''
const address = Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(OFFSET);
const plan = {schema_version:1,complete:true,name:'owned.shutdown.slow',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:[],fields:[],
 max_bytes:1024,max_reads:16,required_projections:[]};
let entries=0, leaves=0, stopCalls=0;
const listener = Interceptor.attach(address, {arkdpsName:plan.name,arkdpsCaptureContract:plan,
 onEnter(){++entries;},onLeave(){++leaves;}});
globalThis.__arkdpsOnClosedRecord = () => ({});
rpc.exports = {
 captureControlStatus(){return {ready:true};},
 stop(){listener.detach();return {stopped:true,stop_calls:++stopCalls,entries,leaves};}
};
send({ready:true,fixture:'owned-shutdown-slow'});
'''.replace('OFFSET', str(offset))


def stop_case(fixture, binary, *, historical=False):
    from event_probe import ObserverReadRetry
    from native_pc.native_hook_source import NativePipe

    fixture.configure(source=stop_source(binary))
    original = fixture.command('load')['code']
    pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
    try:
        ready = pipe.request('initialize', token=fixture.token)
        selection = select_owned_recovery(pipe, ready, historical=historical)
        assert ready['ready']['fixture'] == 'owned-shutdown-slow'
        assert fixture.command('snapshot')['code']['Slow'] != original['Slow']
        duration_ms = 1500
        started = time.monotonic()
        assert fixture.command('start-threads', function='Slow', milliseconds=duration_ms) == {'started': 4}
        active_before_stop = 0

        def all_calls_active():
            nonlocal active_before_stop
            status = pipe.request('capture_status', timeout=.5)['native_async_capture']
            assert status['failure_code'] == 0
            active_before_stop = status['active']
            return active_before_stop == 4

        wait_for(all_calls_active, 'native runtime did not observe all four in-flight calls', timeout=.5)
        disabled_after_ms = None

        def check_before_reply():
            nonlocal disabled_after_ms
            wait_for(lambda: fixture.command('snapshot')['code'] == original,
                     'stop did not restore instructions during the in-flight calls', timeout=.8)
            disabled_after_ms = (time.monotonic() - started) * 1000
            # The original waits inside Sleep for duration_ms after entry. Use
            # time before launching the threads and leave room for timer granularity.
            assert disabled_after_ms < duration_ms - 200, (disabled_after_ms, duration_ms)

        wire = intercept_reply(pipe, check_before_reply, drop=True)
        try:
            pipe.request('stop')
        except ObserverReadRetry:
            assert pipe._poisoned
        else:
            raise AssertionError('first stop receipt reached the client')
        stopped = wire['result']
        assert stopped['native_quiet'] is True and type(stopped['active']) is int and stopped['active'] == 0
        assert stopped['stop_calls'] == 1 and stopped['entries'] == stopped['leaves'] == 4
        assert stopped['native_async_capture']['failure_code'] == 0
        assert fixture.command('join-threads') == {'results': [duration_ms + 123] * 4}
    finally:
        pipe.close()
    for _ in range(2):
        pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
        try:
            assert pipe.request('stop', token=fixture.token) == stopped
        finally:
            pipe.close()
    return {'transport_selection': selection,
            'physical_disable_while_in_flight': True, 'first_receipt_discarded': True,
            'active_before_stop': active_before_stop, 'disabled_after_ms': disabled_after_ms,
            'owned_call_duration_ms': duration_ms, 'successful_repeat_reads': 2, 'stop_receipt': stopped}


def main():
    from argparse import ArgumentDefaultsHelpFormatter

    parser = ArgumentParser(description=__doc__, formatter_class=ArgumentDefaultsHelpFormatter)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--binary', required=True, type=Path)
    parser.add_argument('case', choices=['fatal', 'fatal-dropped', 'stop'])
    args = parser.parse_args()
    baseline, binary = args.baseline.resolve(), args.binary.resolve()
    revision = verify_fixture_pair(baseline, __file__)
    historical = revision == HISTORICAL_RECOVERY
    digest = verify_binary(baseline, binary)
    sys.path[:0] = [str(baseline), str(baseline / 'tests')]
    from native_pc.native_event_runtime.smoke import Fixture

    with TemporaryDirectory(prefix='ark33-owned-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        try:
            if args.case == 'stop':
                evidence = stop_case(fixture, binary, historical=historical)
            else:
                evidence = fatal_case(fixture, binary, drop=args.case == 'fatal-dropped', historical=historical)
        finally:
            fixture.close()
    print(json.dumps({'case': args.case, 'baseline': revision, 'dll_sha256': digest,
                      'fixture_sha256': sha256(Path(__file__).read_bytes()).hexdigest(), **evidence}, indent=2))


if __name__ == '__main__':
    main()
