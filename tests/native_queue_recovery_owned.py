"""Exercise consecutive ArkPie queue resets against self-owned Windows processes."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from native_owned_event_store import empty_store_source
from native_owned_transport import select_owned_recovery
from native_transport_recovery_owned import check_rejection
from event_probe import ObserverReadRetry
from native_pc.native_event_runtime.smoke import Fixture, export_offsets
from native_pc.native_hook_source import NativePipe, NativeRequestRejected


FAULT_CODES = {'raw': 4, 'retained': 10}
ORDERS = (('retained', 'raw'), ('raw', 'retained'))


def recovery_source(binary, order):
    text = empty_store_source().replace('new ArkdpsEventStore()', 'new ArkdpsEventStore({maxEvents:1})')
    return text + r'''
const address=Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(OFFSET);
const contract={schema_version:1,complete:true,name:'owned.queue.recovery',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:[],fields:[],max_bytes:1024,max_reads:16,required_projections:[]};
const commands=COMMANDS;
let commandIndex=0, emitNext=false, structuralFailure=false;
const hook=Interceptor.attach(address,{arkdpsName:'owned.queue.recovery',arkdpsCaptureContract:contract,onEnter(){},onLeave(){
 if(structuralFailure) __read(0n,1);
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
 captureControlStatus(){
  const command=commands[commandIndex++];
  if(command==='raw'){
   // Hold the sole consumer while the child fills the actual ingress queues.
   const until=Date.now()+3000;
   while(Date.now()<until){}
  }else if(command==='structural'){
   structuralFailure=true;
  }else if(command==='emit'||command==='retained'){
   emitNext=true;
  }else{
   throw new Error('unexpected owned status request');
  }
  return {ready:true};
 }};
globalThis.__arkdpsPublicationServed=n=>ownedCanonicalStore.served(n);
send({ready:true,fixture:'owned-queue-recovery'});
'''.replace('OFFSET', str(export_offsets(binary)['ArkDpsTestInteger'])).replace(
        'COMMANDS', json.dumps(['emit', order[0], 'emit', 'emit', order[1], 'emit', 'structural']))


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


def lose_reset_reply(pipe, generation):
    original_io = pipe._io

    def lose_read(operation, buffer, size, deadline):
        count = original_io(operation, buffer, size, deadline)
        if operation == 'ReadFile' and count:
            raise ObserverReadRetry('test-only lost reset reply')
        return count

    pipe._io = lose_read
    try:
        reply = pipe.request('queue_reset', generation=generation)
    except ObserverReadRetry:
        assert pipe._poisoned
    else:
        raise AssertionError(f'the old pipe received a reset receipt: {reply}')
    finally:
        pipe._io = original_io


def open_pipe(fixture):
    return NativePipe(fixture.pipe_name, fixture.identity['pid'])


def resume(pipe, fixture, epoch, ack, accepted=None):
    return pipe.request('resume', token=fixture.token, queue_epoch=epoch, ack_lower=ack,
                        ack_upper=ack if accepted is None else accepted)


def read_one(pipe, mark, sequence):
    publication = mark['native_publication']['token']
    assert mark['sequence'] == sequence
    page = pipe.request('read', publication_token=publication, after=sequence - 1, through=sequence)
    assert [event['sequence'] for event in page['events']] == [sequence]
    return publication


def trigger_fault(pipe, fixture, executor, fault):
    if fault == 'raw':
        status = executor.submit(pipe.request, 'capture_status', timeout=6)
        time.sleep(.05)
        count = 50_000
        while not status.done():
            assert fixture.command('benchmark', count=count)['total'] == 650 * count
        reply = status.result()
        if reply.get('mark_retry_reason') == 'native_queue_recovery_required':
            return reply
        assert reply['ready']
    else:
        assert pipe.request('capture_status')['ready']
    return observe(pipe, fixture, executor)


def check_old_ack(pipe, sequence, old_epoch, new_epoch, acknowledged_before_reset):
    try:
        reply = pipe.request('ack', sequence=sequence)
    except NativeRequestRejected as rejection:
        assert rejection.code == 'request_rejected' and not pipe._poisoned
    else:
        watermarks = ('acknowledged', 'queue_epoch')
        raise AssertionError(json.dumps(dict(sequence=sequence, old_epoch=old_epoch, new_epoch=new_epoch,
            acknowledged_before_reset={key: acknowledged_before_reset.get(key) for key in watermarks},
            old_ack_reply={key: reply.get(key) for key in watermarks})))


def run_order(binary, order):
    with TemporaryDirectory(prefix='arkdps-queue-recovery-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        pipe = None
        evidence = []
        old_windows = []
        try:
            fixture.configure(source=recovery_source(binary, order))
            original = fixture.command('load')['code']
            pipe = open_pipe(fixture)
            initialized = pipe.request('initialize', token=fixture.token, event_queue_memory_mib=512)
            assert initialized['queue_epoch'] == 1
            select_owned_recovery(pipe, initialized)
            installed = fixture.command('snapshot')['code']
            assert installed != original
            with ThreadPoolExecutor(max_workers=1) as executor:
                current = observe(pipe, fixture, executor)
                for epoch, fault in enumerate(order, 1):
                    sequence = 2 * epoch - 1
                    floor = sequence + 1
                    token = read_one(pipe, current, sequence)
                    ack = pipe.request('ack', sequence=sequence)
                    assert ack['acknowledged'] == sequence and ack['queue_epoch'] == epoch
                    old_windows.append((epoch, token, sequence, ack))
                    assert pipe.request('capture_status')['ready']
                    read_one(pipe, observe(pipe, fixture, executor), floor)
                    gap = trigger_fault(pipe, fixture, executor, fault)
                    assert gap['mark_retry_reason'] == 'native_queue_recovery_required', gap
                    assert gap['native_queue_generation'] == epoch and not gap['stopped'], gap
                    assert fixture.command('snapshot')['code'] == installed
                    lose_reset_reply(pipe, epoch)
                    pipe.close()
                    pipe = open_pipe(fixture)
                    before_receipt = resume(pipe, fixture, epoch, sequence)
                    expected = dict(transport_resume_version=1, transport_resume_select_version=1,
                                    queue_epoch=epoch + 1, acknowledged=sequence, delivered=floor,
                                    sequence_floor=floor)
                    assert before_receipt == expected, before_receipt
                    if epoch == 2:
                        check_rejection(pipe, 'hello', 'request_rejected')
                        check_rejection(pipe, 'queue_reset', 'request_rejected', generation=1)
                    reset = pipe.request('queue_reset', generation=epoch)['native_queue_reset']
                    assert reset == dict(version=1, generation=epoch + 1, sequence=floor), reset
                    assert pipe.request('queue_reset', generation=epoch)['native_queue_reset'] == reset
                    for old_epoch, old_token, old_sequence, old_ack in old_windows:
                        check_old_ack(pipe, old_sequence, old_epoch, epoch + 1, old_ack)
                        stale = pipe.request('read', publication_token=old_token,
                                             after=old_sequence - 1, through=old_sequence)
                        assert stale.get('mark_retry_reason') == 'native_publication_token_expired', stale
                    check_old_ack(pipe, floor, epoch, epoch + 1, ack)
                    evidence.append(dict(fault=fault, code=gap.get('native_queue_failure_code'), receipt=reset,
                                         ack=ack['acknowledged'], continued=before_receipt, same_installed_hook=True))
                    pipe.close()
                    pipe = open_pipe(fixture)
                    check_rejection(pipe, 'resume', 'resume_rejected', token=fixture.token,
                                    queue_epoch=epoch + 1, ack_lower=floor, ack_upper=floor)
                    check_rejection(pipe, 'resume', 'resume_rejected', token=fixture.token,
                                    queue_epoch=epoch + 1, ack_lower=sequence, ack_upper=floor + 1)
                    if epoch == 2:
                        check_rejection(pipe, 'resume', 'resume_rejected', token=fixture.token,
                                        queue_epoch=1, ack_lower=1, ack_upper=1)
                    assert resume(pipe, fixture, epoch + 1, sequence) == expected
                    assert pipe.request('capture_status')['ready']
                    current = observe(pipe, fixture, executor)
                    assert current['sequence'] == floor + 1, current
                final = len(order) * 2 + 1
                read_one(pipe, current, final)
                final_ack = pipe.request('ack', sequence=final)
                assert final_ack['acknowledged'] == final
                assert pipe.request('ack', sequence=final) == final_ack
                assert fixture.command('snapshot')['code'] == installed
                assert pipe.request('capture_status')['ready']
                fixture.command('benchmark', count=1)
                try:
                    pipe.request('queue_reset', generation=3)
                except RuntimeError as failure:
                    assert not isinstance(failure, (ObserverReadRetry, NativeRequestRejected)), repr(failure)
                    structural_diagnostic = getattr(failure, 'runtime_failure', None)
                    assert structural_diagnostic is not None, repr(failure)
                    assert structural_diagnostic['stage'] == 6, structural_diagnostic
                    assert structural_diagnostic['record']['edge'] == 1, structural_diagnostic
                else:
                    raise AssertionError('structural failure accepted as a reset')
                deadline = time.monotonic() + 4
                while fixture.command('snapshot')['code'] != original:
                    assert time.monotonic() < deadline, 'fatal replay fault left the hook installed'
                    time.sleep(.01)
            assert [row['code'] for row in evidence] == [FAULT_CODES[fault] for fault in order], evidence
            return dict(order=order, process=fixture.identity, transitions=evidence, final_ack=final_ack['acknowledged'],
                        structural_failure=structural_diagnostic)
        finally:
            if pipe is not None:
                pipe.close()
            fixture.close()


def capacity_source(binary, function):
    source = empty_store_source() + r'''
const address=Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(OFFSET);
const contract={schema_version:1,complete:true,name:'owned.capacity.recovery',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:[],fields:[],max_bytes:1024,max_reads:16,required_projections:[]};
let emitNext=false;
const hook=Interceptor.attach(address,{arkdpsName:'owned.capacity.recovery',arkdpsCaptureContract:contract,
 onEnter(){},onLeave(){if(emitNext){emitNext=false;ownedCanonicalStore.append({sequence:ownedCanonicalStore.sequence+1});}}});
ownedCanonicalStore.append({sequence:1});
globalThis.__arkdpsResetCaptureQueue=()=>{
 const floor=ownedCanonicalStore.discardRetained();
 __arkdpsPublicationJournal.resetRetained(floor);
 emitNext=false;
 return floor;
};
globalThis.__arkdpsOnClosedRecord=record=>{
 const sequence=ownedCanonicalStore.sequence,after=__arkdpsPublicationJournal.publishedThrough;
 const snapshot=ownedCanonicalStore.snapshot(after,sequence);
 return {mark:{sequence,epoch:1,frame:1,game_time:1/30,active:0,active_hooks:[],error:null,stopped:false,
  native_capture_scope_mode_epoch:record.facts.scope_mode_epoch},acknowledged:ownedCanonicalStore.acknowledged,
  events_after:after,events_through:sequence,events:snapshot.events,hp_context:snapshot.hp_context,
  read_fields:{frame:1},terminal_read:null};
};
globalThis.__arkdpsPublicationServed=n=>ownedCanonicalStore.served(n);
rpc.exports={stop(){hook.detach();return {stopped:true};},ackEvents:n=>ownedCanonicalStore.ack(n),
 captureControlStatus(){emitNext=true;return {ready:true};}};
send({ready:true,fixture:'owned-capacity-recovery'});
'''
    return source.replace('OFFSET', str(export_offsets(binary)['ArkDpsTest' + function]))


def observe_capacity(pipe, fixture, executor, function, *, fresh_thread=False):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        pending = executor.submit(pipe.request, 'mark')
        time.sleep(.02)
        command, fields = ('call-recursive', {'depth': 0}) if function == 'Recursive' else ('call-slow', {'milliseconds': 1})
        if function == 'Slow':
            fields['fresh_thread'] = fresh_thread
        result = fixture.command(command, **fields)
        assert result['result'] == (1 if function == 'Recursive' else 124), result
        mark = pending.result(timeout=5)
        if not mark.get('retry') or mark.get('mark_retry_reason') == 'native_queue_recovery_required':
            return mark
    raise AssertionError('no publication after owned capacity recovery')


def run_capacity(binary, kind):
    function, fault = ('Recursive', 3) if kind == 'depth' else ('Slow', 2)
    with TemporaryDirectory(prefix='arkdps-capacity-recovery-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        pipe = None
        try:
            fixture.configure(source=capacity_source(binary, function))
            original = fixture.command('load')['code']
            pipe = open_pipe(fixture)
            hello = pipe.request('initialize', token=fixture.token, event_queue_memory_mib=512)
            select_owned_recovery(pipe, hello)
            installed = fixture.command('snapshot')['code']
            assert installed[function] != original[function]
            with ThreadPoolExecutor(max_workers=1) as executor:
                first = observe_capacity(pipe, fixture, executor, function)
                old_token = read_one(pipe, first, 1)
                first_ack = pipe.request('ack', sequence=1)
                assert first_ack['acknowledged'] == 1 and first_ack['queue_epoch'] == 1
                if kind == 'depth':
                    # depth=256 invokes 257 actual hooked entries/returns.
                    result = fixture.command('call-recursive', depth=256)
                    assert result == dict(depth=256, result=1 + 256 * 257 // 2), result
                else:
                    assert fixture.command('start-capacity-threads', count=17) == dict(started=17)
                deadline = time.monotonic() + 5
                while True:
                    gap = pipe.request('mark')
                    if gap.get('mark_retry_reason') == 'native_queue_recovery_required':
                        break
                    assert time.monotonic() < deadline, gap
                    time.sleep(.01)
                assert gap['native_queue_failure_code'] == fault and gap['native_queue_generation'] == 1, gap
                assert not gap['stopped'] and fixture.command('snapshot')['code'] == installed
                pending_reset = None
                if kind == 'threads':
                    during = fixture.command('capacity-thread-status')
                    assert during['live'] == 17, during
                    # Scheduling can delay the test driver until all Slow
                    # calls returned. Always prove live-owner reset; also
                    # validate the in-flight wait when that window is open.
                    if during['completed'] < 17:
                        pending_reset = pipe.request('queue_reset', generation=1)
                        if 'native_queue_reset' in pending_reset:
                            # The last caller can leave between status and
                            # reset. Its success is a valid quiescent result.
                            reset = pending_reset['native_queue_reset']
                            pending_reset = None
                        else:
                            assert pending_reset.get('mark_retry_reason') == 'native_queue_recovery_required', pending_reset
                    while True:
                        after = fixture.command('capacity-thread-status')
                        if after['completed'] == 17:
                            break
                        assert time.monotonic() < deadline, after
                        time.sleep(.01)
                    assert after['live'] == 17, after
                reset = pipe.request('queue_reset', generation=1)['native_queue_reset']
                assert reset == dict(version=1, generation=2, sequence=1), reset
                assert pipe.request('queue_reset', generation=1)['native_queue_reset'] == reset
                check_old_ack(pipe, 1, 1, 2, first_ack)
                stale = pipe.request('read', publication_token=old_token, after=0, through=1)
                assert stale.get('mark_retry_reason') == 'native_publication_token_expired', stale
                assert pipe.request('capture_status')['ready']
                # The fresh caller never owned a Slow lane, while all 17 old
                # background callers remain alive. Only owner reset can make
                # a lane available; terminated-thread reclaim cannot help.
                resumed = observe_capacity(pipe, fixture, executor, function, fresh_thread=kind == 'threads')
                read_one(pipe, resumed, 2)
                final_ack = pipe.request('ack', sequence=2)
                assert final_ack['acknowledged'] == 2 and final_ack['queue_epoch'] == 2
                if kind == 'threads':
                    assert fixture.command('capacity-thread-status') == dict(completed=17, live=17)
                    returned = fixture.command('release-capacity-threads')['results']
                    assert returned == [873] * 17, returned
                assert fixture.command('snapshot')['code'] == installed
                stopped = pipe.request('stop')
                assert stopped['stopped'], stopped
                deadline = time.monotonic() + 4
                while fixture.command('snapshot')['code'] != original:
                    assert time.monotonic() < deadline
                    time.sleep(.01)
                return dict(process=fixture.identity, entries=257 if kind == 'depth' else 17,
                            failure_code=fault, receipt=reset, final_ack=final_ack['acknowledged'],
                            unchanged_hook=True, original_returns=True,
                            live_callers_during_recovery=17 if kind == 'threads' else 0,
                            reset_waited_for_admitted_returns=pending_reset is not None)
        finally:
            if pipe is not None:
                pipe.close()
            fixture.close()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    binary = parser.parse_args().binary.resolve()
    scenarios = {}
    for order in ORDERS:
        name = '-then-'.join(order)
        try:
            scenarios[name] = dict(exit_code=0, **run_order(binary, order))
        except Exception:
            traceback.print_exc()
            scenarios[name] = dict(exit_code=1)
    for kind in ('depth', 'threads'):
        try:
            scenarios[kind + '-capacity'] = dict(exit_code=0, **run_capacity(binary, kind))
        except Exception:
            traceback.print_exc()
            scenarios[kind + '-capacity'] = dict(exit_code=1)
    print(json.dumps(scenarios, indent=2))
    sys.exit(int(any(case['exit_code'] for case in scenarios.values())))
