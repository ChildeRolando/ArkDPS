"""Exercise queue recovery on a built DLL in a fresh, self-owned test child."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from native_owned_event_store import empty_store_source
from event_probe import ObserverReadRetry
from native_pc.native_event_runtime.smoke import Fixture, export_offsets
from native_pc.native_hook_source import NativePipe, NativeRequestRejected


def recovery_source(binary):
    text = empty_store_source().replace('new ArkdpsEventStore()', 'new ArkdpsEventStore({maxEvents:1})')
    return text + r'''
const address=Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(OFFSET);
const contract={schema_version:1,complete:true,name:'owned.queue.recovery',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:[],fields:[],max_bytes:1024,max_reads:16,required_projections:[]};
let emitNext=false;
const hook=Interceptor.attach(address,{arkdpsName:'owned.queue.recovery',arkdpsCaptureContract:contract,onEnter(){},onLeave(){
 if(!emitNext)return;
 emitNext=false;
 try{ownedCanonicalStore.append({sequence:ownedCanonicalStore.sequence+1});}
 catch(error){
  if(!(error instanceof ArkdpsEventCapacityError)||!__nativeQueueRetentionExhausted())throw error;
 }
}});
ownedCanonicalStore.append({sequence:1});
globalThis.__arkdpsResetCaptureQueue=()=>{
 const floor=ownedCanonicalStore.discardRetained();
 __arkdpsPublicationJournal.resetRetained(floor);
 return floor;
};
globalThis.__arkdpsOnClosedRecord=record=>{
 const sequence=ownedCanonicalStore.sequence, after=__arkdpsPublicationJournal.publishedThrough;
 const snapshot=ownedCanonicalStore.snapshot(after,sequence);
 const mark={sequence,epoch:1,frame:1,game_time:1/30,active:0,active_hooks:[],error:null,stopped:false,
  native_capture_scope_mode_epoch:record.facts.scope_mode_epoch};
 return {mark,acknowledged:ownedCanonicalStore.acknowledged,events_after:after,events_through:sequence,
  events:snapshot.events,hp_context:snapshot.hp_context,read_fields:{frame:1},terminal_read:null};
};
rpc.exports={stop(){hook.detach();return {stopped:true};},ackEvents:n=>ownedCanonicalStore.ack(n),
 captureControlStatus(){emitNext=true;return {ready:true};}};
globalThis.__arkdpsPublicationServed=n=>ownedCanonicalStore.served(n);
send({ready:true,fixture:'owned-queue-recovery'});
'''.replace('OFFSET', str(export_offsets(binary)['ArkDpsTestInteger']))


def observe(pipe, fixture, executor):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        reply = executor.submit(pipe.request, 'mark')
        time.sleep(.02)
        assert fixture.command('benchmark', count=1)['total'] == 650
        mark = reply.result(timeout=5)
        if not mark.get('retry') or mark.get('mark_retry_reason') == 'native_queue_recovery_required':
            return mark
    raise AssertionError('no publication from the owned test callback')


def lose_reset_reply(pipe):
    original_io = pipe._io

    def lose_read(operation, buffer, size, deadline):
        count = original_io(operation, buffer, size, deadline)
        if operation == 'ReadFile' and count:
            # The producer applied the real request. Lose the reply at the
            # simulated client boundary before it can adopt the new cursor.
            raise ObserverReadRetry('test-only lost reset reply')
        return count

    pipe._io = lose_read
    try:
        pipe.request('queue_reset', generation=1)
    except ObserverReadRetry:
        pass
    else:
        raise AssertionError('the old pipe received a reset receipt')
    finally:
        pipe._io = original_io


def run(binary):
    with TemporaryDirectory(prefix='arkdps-queue-recovery-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        pipe = None
        try:
            fixture.configure(source=recovery_source(binary))
            original = fixture.command('load')['code']
            pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
            initialized = pipe.request('initialize', token=fixture.token)
            assert initialized['queue_epoch'] == 1
            assert fixture.command('snapshot')['code'] != original
            with ThreadPoolExecutor(max_workers=1) as executor:
                old = observe(pipe, fixture, executor)
                token = old['native_publication']['token']
                before = pipe.request('read', publication_token=token, after=0, through=1)
                assert [event['sequence'] for event in before['events']] == [1]
                assert pipe.request('capture_status')['ready']
                gap = observe(pipe, fixture, executor)
                assert gap['mark_retry_reason'] == 'native_queue_recovery_required'
                assert gap['native_queue_generation'] == 1
                assert fixture.command('snapshot')['code'] != original
                lose_reset_reply(pipe)
                pipe.close()
                pipe = NativePipe(fixture.pipe_name, fixture.identity['pid'])
                resumed = pipe.request('resume', token=fixture.token, queue_epoch=1, ack_lower=0, ack_upper=0)
                assert resumed == {'transport_resume_version': 1, 'queue_epoch': 2,
                                   'acknowledged': 0, 'delivered': 1, 'sequence_floor': 1}
                reset = pipe.request('queue_reset', generation=1)['native_queue_reset']
                assert reset == {'version': 1, 'generation': 2, 'sequence': 1}
                assert pipe.request('queue_reset', generation=1)['native_queue_reset'] == reset
                try:
                    pipe.request('ack', sequence=1)
                except NativeRequestRejected:
                    pass
                else:
                    raise AssertionError('discarded data was acknowledged')
                assert pipe.request('capture_status')['ready']
                new = observe(pipe, fixture, executor)
                missing = pipe.request('read', publication_token=token, after=0, through=1)
                assert missing['mark_retry_reason'] == 'native_publication_token_expired'
                batch = pipe.request('read', publication_token=new['native_publication']['token'], after=1, through=2)
                assert [event['sequence'] for event in batch['events']] == [2]
                assert pipe.request('ack', sequence=2)['acknowledged'] == 2
            assert fixture.command('snapshot')['code'] != original
            assert pipe.request('stop')['native_quiet']
        finally:
            if pipe is not None:
                pipe.close()
            fixture.close()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    run(parser.parse_args().binary.resolve())
    print('PASS owned native queue overflow/reset/continued ACK without stopping capture')
