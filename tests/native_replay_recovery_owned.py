"""Recover callback replay failures through the packaged DLL in owned processes."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from event_probe import ObserverReadRetry
from native_owned_event_store import empty_store_source
from native_owned_transport import select_owned_recovery
from native_queue_recovery_owned import check_old_ack, observe, open_pipe, read_one, resume
from native_pc.native_event_runtime.smoke import Fixture, export_offsets
from native_pc.native_hook_source import NativeRequestRejected
from metrics import sanitize_native_async_capture, sanitize_native_runtime_failure


CASES = ('error', 'null', 'unprintable', 'partial-append', 'provider-vm', 'provider-vm-swallowed',
         'provider-vm-secondary', 'dispatch-entry-vm')


def replay_source(binary, mode):
    runtime = (ROOT / 'event_probe_runtime.js').read_text(encoding='utf-8')
    start = runtime.index('function reportEventRecordFailure(')
    reporter = runtime[start:runtime.index('function omitNonCombatEvent(', start)]
    source = (empty_store_source() + '\nlet fatal=null;globalThis.arkdpsNativeAsyncCapture=true;\n'
              + reporter + r'''
const address=Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(OFFSET);
const providerMode=MODE.startsWith('provider-vm'),owned=providerMode?Memory.alloc(8192):null;
const ownedAddress=providerMode?Number(owned.value):0;
const fields=providerMode?[{field_id:1,phase:'leave',role:'body',root:'global_slot',root_index:0,
 pointer_offsets:[],offset:0,bytes:8192,kind:'bytes',guard_id:0,guard_side:'none',required:true}]:[];
const contract={schema_version:1,complete:true,name:'owned.replay.recovery',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:providerMode?[owned.toString()]:[],
 fields,max_bytes:16384,max_reads:16,required_projections:[]};
const commands=[MODE,'emit','emit','structural'];
let commandIndex=0,pending='none',providerWarmRead=false,providerReadThrew=false,providerReadReturned=false;
let providerPostFailureRead=false,heapFillBytes=0;
let secondaryAttempted=false,secondaryThrown=false;
let dispatchArmed=false,dispatchConstructorAttempted=false,dispatchConstructorSucceeded=false;
let dispatchCallbackEntered=false,dispatchEntryTicket=null;
if(MODE==='dispatch-entry-vm'){
 const packed=__arkdpsPackedCaptureRecord;
 __arkdpsPackedCaptureRecord=function(bytes){
  if(!dispatchArmed)return packed(bytes);
  const view=new DataView(bytes);
  if(__arkdpsPackedNumber(view,18)!==0)return packed(bytes);
  dispatchArmed=false;
  dispatchEntryTicket=view.getBigUint64(0,true).toString();
  const fillers=[],sizes=[1048576,65536,4096,256,64,16,8];
  // Establish cleanup before consuming the VM heap. No provider operation or
  // fabricated exception participates: the saved real constructor must fail.
  try{
   for(const size of sizes){
    for(;;){
     try{fillers.push(new ArrayBuffer(size));heapFillBytes+=size;}
     catch(limit){break;}
    }
   }
   dispatchConstructorAttempted=true;
   const record=packed(bytes);
   dispatchConstructorSucceeded=true;
   return record;
  }finally{fillers.length=0;}
 };
}
const hook=Interceptor.attach(address,{arkdpsName:'owned.replay.recovery',arkdpsCaptureContract:contract,
 onEnter(){if(pending==='dispatch-entry-vm')dispatchCallbackEntered=true;},onLeave(){
  const command=pending;pending='none';
  if(command.startsWith('provider-vm')){
   const warm=__nativeOwnedRead('body',0,1,ownedAddress,8192);
   providerWarmRead=warm instanceof ArrayBuffer&&warm.byteLength===8192;
   const fillers=[];
   try{
    for(const size of [1048576,65536,4096]){
     for(;;){
      try{fillers.push(new ArrayBuffer(size));heapFillBytes+=size;}
      catch(limit){break;}
     }
    }
    try{
     const result=command==='provider-vm-secondary'
      ?__arkdpsReplayPoint('body',()=>ptr(ownedAddress).readByteArray(8192))
      :__nativeOwnedRead('body',0,1,ownedAddress,8192);
     providerReadReturned=result instanceof ArrayBuffer;
    }catch(error){
     providerReadThrew=true;
     if(command==='provider-vm')throw error;
    }
   }finally{fillers.length=0;}
   if(command==='provider-vm-swallowed')
    providerPostFailureRead=__nativeOwnedScalar('body',0,1,ownedAddress,0)===0;
   if(command==='provider-vm-secondary'){
    secondaryAttempted=true;
    const secondary=new TypeError('owned secondary after native conversion');
    try{reportEventRecordFailure(secondary);}
    catch(error){secondaryThrown=error===secondary;throw error;}
   }
  }
  if(command==='emit'||command==='partial-append')
   ownedCanonicalStore.append({sequence:ownedCanonicalStore.sequence+1});
  if(command==='error'||command==='partial-append')throw new Error('owned callback failure');
  if(command==='null')throw null;
  if(command==='unprintable')throw {toString(){throw new Error('PRIVATE_CALLBACK_DETAIL');}};
  // Direct native reads violate the replay-owned boundary and poison ingress.
  if(command==='structural')__read(0n,1);
 }});
ownedCanonicalStore.append({sequence:1});
globalThis.__arkdpsResetCaptureQueue=()=>{
 if(fatal)throw Error('event producer cannot reset its queue');
 const floor=ownedCanonicalStore.discardRetained();
 __arkdpsPublicationJournal.resetRetained(floor);
 pending='none';
 return floor;
};
globalThis.__arkdpsOnClosedRecord=record=>{
 const sequence=ownedCanonicalStore.sequence,after=__arkdpsPublicationJournal.publishedThrough;
 const snapshot=ownedCanonicalStore.snapshot(after,sequence);
 const mark={sequence,epoch:1,frame:1,game_time:1/30,active:0,active_hooks:[],error:null,stopped:false,
  native_capture_scope_mode_epoch:record.facts.scope_mode_epoch};
 return {mark,acknowledged:ownedCanonicalStore.acknowledged,events_after:after,events_through:sequence,
  events:snapshot.events,hp_context:snapshot.hp_context,read_fields:{frame:1},terminal_read:null};
};
globalThis.__arkdpsPublicationServed=n=>ownedCanonicalStore.served(n);
globalThis.__arkdpsRetentionDiagnostics=()=>({version:1,
 event_count:ownedCanonicalStore.events.length,context_count:ownedCanonicalStore.contexts.length,
 event_bytes:ownedCanonicalStore.retainedBytes,journal_marks:__arkdpsPublicationJournal.marks.length,
 journal_metadata_bytes:__arkdpsPublicationJournal.metadataBytes});
rpc.exports={stop(){hook.detach();return {stopped:true};},ackEvents:n=>ownedCanonicalStore.ack(n),
 captureControlStatus(){
  if(commandIndex>=commands.length)throw new Error('unexpected owned status request');
  pending=commands[commandIndex++];
  if(pending==='dispatch-entry-vm')dispatchArmed=true;
  return {ready:true,providerWarmRead,providerReadThrew,providerReadReturned,providerPostFailureRead,heapFillBytes,
   secondaryAttempted,secondaryThrown,producerFatal:fatal!==null,
   dispatchConstructorAttempted,dispatchConstructorSucceeded,dispatchCallbackEntered,dispatchEntryTicket};
 }};
send({ready:true,fixture:'owned-replay-recovery'});
''')
    return source.replace('OFFSET', str(export_offsets(binary)['ArkDpsTestInteger'])).replace('MODE', json.dumps(mode))


def memory_evidence(mark, epoch, identity):
    """Verify the DLL's worker snapshot without treating a cached epoch as new."""
    state = mark['native_async_capture']
    memory, retained = state['vm_memory'], state['retained_state']
    assert state['queue_epoch'] == epoch, state
    assert memory['version'] == 1 and memory['available'] is True, memory
    assert type(memory['sample_id']) is int and memory['sample_id'] > 0, memory
    assert memory['qpc_frequency'] > 0 and memory['sampled_at_qpc'] > 0, memory
    assert memory['duration_us'] >= 0 and memory['malloc_limit'] == 512 * 1024 * 1024, memory
    assert 0 < memory['malloc_size'] < memory['malloc_limit'], memory
    assert memory['memory_used_size'] > 0 and memory['object_count'] > 0, memory
    assert retained['version'] == 1 and retained['js_available'] is True, retained
    assert retained['sample_id'] == memory['sample_id'], (memory, retained)
    assert retained['queue_epoch'] == memory['queue_epoch'] <= epoch, (memory, retained, epoch)
    assert all(type(retained[key]) is int and retained[key] >= 0 for key in
               ('event_count', 'context_count', 'event_bytes', 'journal_marks',
                'journal_metadata_bytes', 'configuration_count', 'role_count',
                'receiver_count', 'replay_depth')), retained
    sanitized = sanitize_native_async_capture(state, identity=(identity['pid'], identity['created']))
    assert sanitized['vm_memory'] == memory and sanitized['retained_state'] == retained, sanitized
    return dict(queue_epoch=epoch, vm_memory=memory, retained_state=retained)


def run_case(binary, mode):
    with TemporaryDirectory(prefix='arkdps-replay-recovery-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        pipe = None
        try:
            fixture.configure(source=replay_source(binary, mode))
            original = fixture.command('load')['code']
            pipe = open_pipe(fixture)
            hello = pipe.request('initialize', token=fixture.token)
            select_owned_recovery(pipe, hello)
            installed = fixture.command('snapshot')['code']
            assert installed != original
            with ThreadPoolExecutor(max_workers=1) as executor:
                first = observe(pipe, fixture, executor)
                opening_memory = memory_evidence(first, 1, fixture.identity)
                old_token = read_one(pipe, first, 1)
                first_ack = pipe.request('ack', sequence=1)
                assert first_ack['acknowledged'] == 1 and first_ack['queue_epoch'] == 1
                assert pipe.request('capture_status')['ready']
                failure = observe(pipe, fixture, executor)
                assert failure.get('mark_retry_reason') == 'native_queue_recovery_required', (mode, failure)
                assert failure['native_queue_failure_code'] == 11, failure
                if mode.startswith('provider-vm'):
                    diagnostic = failure['runtime_failure']
                    assert diagnostic.get('vm_failure') is True, failure
                    provider = diagnostic['provider_failure']
                    assert provider['version'] == 1 and provider['exception_kind'] == 1, provider
                    assert provider['operation'] == 4, provider  # Actual owned bytes-copy allocation.
                    assert provider['ticket'] == diagnostic['record']['ticket'], provider
                    assert int(provider['lease_nonce']) > 0, provider
                    assert provider['malloc_size'] > 500 * 1024 * 1024, provider
                    assert sanitize_native_runtime_failure(diagnostic)['provider_failure'] == provider
                elif mode != 'dispatch-entry-vm':
                    assert 'provider_failure' not in failure['runtime_failure'], failure
                if mode == 'dispatch-entry-vm':
                    diagnostic = failure['runtime_failure']
                    assert diagnostic.get('vm_exception_kind') == 1 and diagnostic.get('vm_failure') is True, failure
                    assert diagnostic['record']['edge'] == 0, failure
                    assert 'terminal_failure_code' not in diagnostic, failure
                assert failure['native_queue_generation'] == 1 and not failure['stopped'], failure
                assert fixture.command('snapshot')['code'] == installed
                reset = pipe.request('queue_reset', generation=1)['native_queue_reset']
                floor = 2 if mode == 'partial-append' else 1
                assert reset == dict(version=1, generation=2, sequence=floor), reset
                assert pipe.request('queue_reset', generation=1)['native_queue_reset'] == reset
                check_old_ack(pipe, floor, 1, 2, first_ack)
                stale = pipe.request('read', publication_token=old_token, after=0, through=1)
                assert stale.get('mark_retry_reason') == 'native_publication_token_expired', stale

                # Replacing the transport must retain the new queue generation
                # and last actual ACK, including a partial append discarded at reset.
                pipe.close()
                pipe = open_pipe(fixture)
                continued = resume(pipe, fixture, 2, 1)
                assert continued['queue_epoch'] == 2 and continued['sequence_floor'] == floor, continued
                assert continued['acknowledged'] == 1 and continued['delivered'] == floor, continued
                assert fixture.command('snapshot')['code'] == installed
                armed = pipe.request('capture_status')
                assert armed['ready']
                next_mark = observe(pipe, fixture, executor)
                resumed_memory = memory_evidence(next_mark, 2, fixture.identity)
                read_one(pipe, next_mark, floor + 1)
                next_ack = pipe.request('ack', sequence=floor + 1)
                assert next_ack['acknowledged'] == floor + 1 and next_ack['queue_epoch'] == 2, next_ack

                pipe.close()
                pipe = open_pipe(fixture)
                resumed = resume(pipe, fixture, 2, floor + 1)
                assert resumed['queue_epoch'] == 2 and resumed['acknowledged'] == floor + 1, resumed
                assert pipe.request('capture_status')['ready']
                last_mark = observe(pipe, fixture, executor)
                final_memory = memory_evidence(last_mark, 2, fixture.identity)
                assert final_memory['vm_memory']['sample_id'] >= opening_memory['vm_memory']['sample_id']
                read_one(pipe, last_mark, floor + 2)
                final_ack = pipe.request('ack', sequence=floor + 2)
                assert final_ack['acknowledged'] == floor + 2 and final_ack['queue_epoch'] == 2, final_ack
                assert fixture.command('snapshot')['code'] == installed
                if mode.startswith('provider-vm'):
                    assert armed['providerWarmRead'] and armed['providerReadThrew'], armed
                    assert not armed['providerReadReturned'] and armed['heapFillBytes'] > 500 * 1024 * 1024, armed
                    if mode == 'provider-vm-swallowed':
                        assert armed['providerPostFailureRead'], armed
                    if mode == 'provider-vm-secondary':
                        assert armed['secondaryAttempted'] and armed['secondaryThrown'], armed
                        assert armed['producerFatal'] is False, armed
                if mode == 'dispatch-entry-vm':
                    assert armed['dispatchConstructorAttempted'] and not armed['dispatchConstructorSucceeded'], armed
                    assert not armed['dispatchCallbackEntered'] and armed['heapFillBytes'] > 500 * 1024 * 1024, armed
                    assert armed['dispatchEntryTicket'] == failure['runtime_failure']['record']['ticket'], (armed, failure)
                    assert final_ack['acknowledged'] == 3

                # A proven live-access violation remains fatal after successful recovery.
                assert pipe.request('capture_status')['ready']
                fixture.command('benchmark', count=1)
                try:
                    pipe.request('queue_reset', generation=2)
                except RuntimeError as error:
                    assert not isinstance(error, (ObserverReadRetry, NativeRequestRejected)), repr(error)
                    fatal = getattr(error, 'runtime_failure', None)
                    assert fatal is not None and fatal['native_failure_code'] == 8, repr(error)
                    assert fatal['record']['edge'] == 1, fatal
                else:
                    raise AssertionError('native live replay access accepted as recoverable')
                deadline = time.monotonic() + 4
                while fixture.command('snapshot')['code'] != original:
                    assert time.monotonic() < deadline, 'fatal native violation left the hook installed'
                    time.sleep(.01)
            return dict(status='pass', process=fixture.identity, failure=failure, reset=reset,
                        last_actual_ack_before_reset=1, resumed_after_reset=continued,
                        resumed_same_epoch=resumed, final_ack=final_ack['acknowledged'],
                        same_installed_hook=True, structural_failure=fatal,
                        runtime_memory=dict(opening=opening_memory, after_reset=resumed_memory, final=final_memory),
                        provider_vm=armed if mode.startswith('provider-vm') else None,
                        dispatch_vm=armed if mode == 'dispatch-entry-vm' else None)
        finally:
            if pipe is not None:
                pipe.close()
            fixture.close()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    binary = parser.parse_args().binary.resolve()
    cases = {mode: run_case(binary, mode) for mode in CASES}
    print(json.dumps(dict(status='pass', dll_sha256=sha256(binary.read_bytes()).hexdigest(), cases=cases), indent=2))


if __name__ == '__main__':
    main()
