"""Exercise ArkPie transport replacement against an explicitly self-owned process."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from native_owned_event_store import empty_store_source
from native_owned_transport import select_owned_recovery
from event_probe import ObserverReadRetry
from native_pc.native_event_runtime.smoke import Fixture, export_offsets
from native_pc.native_hook_source import NativePipe, NativeRequestRejected


def fixture_source(binary):
    source = empty_store_source() + r'''
const address = Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(OFFSET);
const plan = {schema_version:1,complete:true,name:'owned.transport.recovery',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:[],fields:[],
 max_bytes:1024,max_reads:16,required_projections:[]};
const listener = Interceptor.attach(address, {arkdpsName:'owned.transport.recovery',
 arkdpsCaptureContract:plan,onEnter(){},onLeave(){}});
for(let sequence=1;sequence<=12;sequence++)
 ownedCanonicalStore.append({sequence,payload:'x'.repeat(768*1024)});
globalThis.__arkdpsOnClosedRecord = record => {
 const sequence=ownedCanonicalStore.sequence, after=ownedCanonicalStore.retainedFloor;
 const mark={sequence,epoch:1,frame:1,game_time:1/30,active:0,active_hooks:[],error:null,stopped:false,
  native_capture_scope_mode_epoch:record.facts.scope_mode_epoch};
 return {mark,acknowledged:ownedCanonicalStore.acknowledged,events_after:after,events_through:sequence,
  ...ownedCanonicalStore.snapshot(after,sequence),read_fields:{frame:1},terminal_read:null};
};
globalThis.__arkdpsPublicationServed = sequence => ownedCanonicalStore.served(sequence);
let paused=false, revision=0, stopCalls=0;
function status(){return {capture_pause_version:1,capture_generation:revision,sequence:ownedCanonicalStore.sequence,
 epoch:1,active:0,active_hooks:[],paused,revision,error:null};}
rpc.exports = {
 ackEvents: sequence => ownedCanonicalStore.ack(sequence),
 captureControlStatus: status,
 setCapturePaused(target,next){paused=target;revision=next;return status();},
 stop(){listener.detach();return {stopped:true,stop_calls:++stopCalls};}
};
send({ready:true,fixture:'owned-transport-recovery'});
'''
    return source.replace('OFFSET', str(export_offsets(binary)['ArkDpsTestInteger']))


def publish_mark(pipe, fixture):
    with ThreadPoolExecutor(max_workers=1) as pool:
        mark = pool.submit(pipe.request, 'mark')
        while not mark.done():
            fixture.command('benchmark', count=1)
            time.sleep(.01)
        result = mark.result()
    assert result['sequence'] == 12 and not result.get('retry'), result
    return result['native_publication']['token']


def check_rejection(pipe, operation, expected, **request):
    try:
        pipe.request(operation, **request)
    except NativeRequestRejected as rejection:
        assert rejection.code == expected and not pipe._poisoned
    else:
        raise AssertionError(f'{operation} did not reject the request')


def stop_without_reading_reply(pipe):
    original_io = pipe._io

    def drop_reply(operation, buffer, size, deadline):
        if operation == 'ReadFile':
            raise ObserverReadRetry('self-owned client lost its stop response')
        return original_io(operation, buffer, size, deadline)

    pipe._io = drop_reply
    try:
        pipe.request('stop')
    except ObserverReadRetry:
        assert pipe._poisoned
    else:
        raise AssertionError('stop response was not dropped')


def check_unselected_connection(binary, scenario):
    """Keep the legacy first-read and rejected selection paths on their own child."""
    with TemporaryDirectory(prefix='arkdps-native-unselected-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        pipe = None
        try:
            fixture.configure(source=fixture_source(binary))
            original = fixture.command('load')['code']
            pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
            hello = pipe.request('initialize', token=fixture.token)
            selection_version = hello.get('transport_resume_select_version')
            assert type(selection_version) is int and selection_version == 1, hello
            assert fixture.command('snapshot')['code'] != original
            if scenario == 'omitted':
                publication = publish_mark(pipe, fixture)
                first = pipe.request('read', publication_token=publication, after=0, through=1)
                assert [event['sequence'] for event in first['events']] == [1], first
                operation = 'read'
                arguments = dict(publication_token=publication, after=0, through=12)
                expected_error = 'response_too_large'
            else:
                if scenario == 'late':
                    publish_mark(pipe, fixture)
                operation = 'select_transport_resume'
                arguments = dict(transport_resume_version=2 if scenario == 'wrong-version' else 1,
                                 queue_epoch=2 if scenario == 'wrong-epoch' else 1)
                expected_error = 'invalid transport recovery selection'
            try:
                pipe.request(operation, **arguments)
            except RuntimeError as error:
                failure = error.native_pipe_failure
                assert failure['stage'] == 'server' and failure['reason'] == 'runtime_error', failure
                assert str(error).startswith(expected_error), error
                assert pipe._poisoned
            else:
                raise AssertionError(f'unselected connection accepted {scenario}')
            deadline = time.monotonic() + 4
            while fixture.command('snapshot')['code'] != original:
                assert time.monotonic() < deadline, f'unselected connection kept hooks after {scenario}'
                time.sleep(.01)
            assert fixture.process.poll() is None
            return dict(error_envelope='top_level', disconnected=True, retired=True,
                        ordinary_read_succeeded=scenario == 'omitted')
        finally:
            if pipe is not None:
                pipe.close()
            fixture.close()


def run(binary):
    unselected = {scenario: check_unselected_connection(binary, scenario)
                  for scenario in ('omitted', 'late', 'wrong-version', 'wrong-epoch')}
    with TemporaryDirectory(prefix='arkdps-native-transport-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        pipe = None
        try:
            fixture.configure(source=fixture_source(binary))
            original = fixture.command('load')['code']
            pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
            hello = pipe.request('initialize', token=fixture.token)
            assert hello['transport_resume_version'] == 1 and hello['queue_epoch'] == 1
            original_io=pipe._io
            def drop_selection_reply(operation, buffer, size, deadline):
                if operation=='ReadFile':
                    raise ObserverReadRetry('self-owned client lost its selection response')
                return original_io(operation,buffer,size,deadline)
            pipe._io=drop_selection_reply
            try:
                select_owned_recovery(pipe,hello)
            except ObserverReadRetry:
                assert pipe._poisoned
            else:
                raise AssertionError('selection response was not dropped')
            pipe.close()
            pipe=NativePipe(fixture.pipe_name,fixture.identity['pid'])
            selection=pipe.request('resume',token=fixture.token,queue_epoch=1,ack_lower=0,ack_upper=0)
            assert selection['queue_epoch']==1 and selection['acknowledged']==0 and selection['sequence_floor']==0,selection
            assert fixture.command('snapshot')['code'] != original
            check_rejection(pipe, 'initialize', 'request_rejected', token=fixture.token)
            assert fixture.command('snapshot')['code'] != original

            publication = publish_mark(pipe, fixture)
            check_rejection(pipe, 'read', 'response_too_large', publication_token=publication, after=0, through=12)
            check_rejection(pipe, 'ack', 'request_rejected', sequence=12)
            check_rejection(pipe, 'read', 'request_rejected', publication_token=publication, after=7, through=8)
            page = pipe.request('read', publication_token=publication, after=0, through=2)
            assert [event['sequence'] for event in page['events']] == [1, 2]
            assert pipe.request('ack', sequence=2)['acknowledged'] == 2

            paused = pipe.request('capture_control', paused=True, revision=1)
            assert paused['native_quiet'] is True and paused['paused'] is True, paused
            assert fixture.command('snapshot')['code'] == original
            time.sleep(16)
            resumed = pipe.request('capture_control', paused=False, revision=2)
            assert resumed['native_quiet'] is True and resumed['paused'] is False, resumed
            assert fixture.command('snapshot')['code'] != original

            pipe.close()
            pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
            check_rejection(pipe, 'resume', 'resume_rejected', token=fixture.token,
                            ack_lower=3, ack_upper=3, queue_epoch=1)
            receipt = pipe.request('resume', token=fixture.token, ack_lower=0, ack_upper=2, queue_epoch=1)
            assert receipt['transport_resume_version'] == 1 and receipt['queue_epoch'] == 1, receipt
            selection_version = receipt.get('transport_resume_select_version')
            assert type(selection_version) is int and selection_version == 1, receipt
            assert receipt['acknowledged'] == receipt['delivered'] == 2, receipt
            assert fixture.command('snapshot')['code'] != original
            # The retained source's ACK and publication views survive a replacement pipe.
            assert pipe.request('ack', sequence=2)['acknowledged'] == 2
            next_page = pipe.request('read', publication_token=publication, after=2, through=3)
            assert [event['sequence'] for event in next_page['events']] == [3]
            assert pipe.request('ack', sequence=3)['acknowledged'] == 3
            stop_without_reading_reply(pipe)
            deadline = time.monotonic() + 4
            while fixture.command('snapshot')['code'] != original:
                assert time.monotonic() < deadline, 'first stop did not disable the self-owned hook'
                time.sleep(.01)
            pipe.close()
            pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
            stop = pipe.request('stop', token=fixture.token)
            assert stop['native_quiet'] is True and stop['active'] == 0 and stop['stop_calls'] == 1, stop
            assert fixture.command('snapshot')['code'] == original
            check_rejection(pipe, 'hello', 'request_rejected')
            pipe.close()
            pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
            assert pipe.request('stop', token=fixture.token) == stop
            return dict(oversized_reply_rejected=True, unsent_ack_rejected=True, skipped_read_rejected=True,
                        paused_for_seconds=16, transport_selection=selection,
                        lost_selection_reply_recovered=True,
                        same_source_resume=receipt, lost_stop_reply_recovered=True,
                        unselected_transport=unselected)
        finally:
            if pipe is not None:
                pipe.close()
            fixture.close()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.binary.resolve()), indent=2))
