"""Serial Windows ABI, concurrent stop and interrupted queue reset in owned processes."""
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import reduce
import json
from operator import xor
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time

from pc_async_owned import (CaptureHost, DEFAULT_ASSET, DEFAULT_OUTPUT, FRIDA_VERSION, ROOT,
                            digest, once, select_owned_recovery)
from native_owned_event_store import empty_store_source
from native_pc.native_event_runtime.smoke import fixture_source, FULL_ARGUMENT_VALUES
import native_queue_recovery_owned as recovery


class SmokeHost(CaptureHost):
    nudges = 0

    def command(self, operation, **fields):
        if operation == 'benchmark':
            self.nudges += fields['count']
        return super().command(operation, **fields)

    def load_components(self):
        # The target methods belong to the test DLL itself. The smoke child
        # owns that DLL as its first library for both the before and after runs.
        self.before = self.command('load')['code']
        if self.backend == 'frida':
            self.command('load', binary=str(self.root / 'fixture.dll'))


def abi_source(binary):
    text = empty_store_source() + fixture_source(binary, slow=True)
    text = once(text, 'hooks.push(Interceptor.attach(base.add(offset), {', r"""
 const address=base.add(offset);
 const count={Integer:12,FullArguments:16,Sret:3,Nested:1,Float:0,Slow:1}[name];
 const fields=name==='Sret'?[{field_id:1,phase:'leave',role:'leave',root:'return_value',
   root_index:0,pointer_offsets:[],offset:0,bytes:32,kind:'bytes',guard_id:0,guard_side:'none',required:true}]:[];
 const plan={schema_version:1,complete:true,name,address:address.toString(),abi:'win64-gp',profile:'owned',
   arg_count:count,arg_mask:(1<<count)-1,globals:[],fields,max_bytes:65536,max_reads:4096,required_projections:[]};
 hooks.push(Interceptor.attach(address, {arkdpsName:name,arkdpsCaptureContract:plan,
""")
    # The old fixture used a shared activity flag. Here the native counters
    # supply evidence of concurrent active calls. No replay-time live reads.
    for value in (0, 1):
        text = once(text, f"if(name==='Slow')activity.writeU64({value});", '')
    text = once(text, "if(name==='Sret')record.values=",
                "if(name==='Sret')__arkdpsReplayRole('leave',0,1); if(name==='Sret')record.values=")
    text = once(text, "serial:this.serial,values", "serial:this.serial,values,thread:this.threadId")
    text = once(text, "serial:this.serial};", "serial:this.serial,thread:this.threadId};")
    return text + r"""
records.push=record=>{
 const sequence=ownedCanonicalStore.sequence+1;
 ownedCanonicalStore.append({...record,sequence});
 return Array.prototype.push.call(records,record);
};
globalThis.__arkdpsPublicationServed=n=>ownedCanonicalStore.served(n);
rpc.exports.ackEvents=n=>ownedCanonicalStore.ack(n);
rpc.exports.mark=rpc.exports.readEvents=()=>{throw Error('unexpected live probe dispatch');};
globalThis.__arkdpsOnClosedRecord=record=>{
 const sequence=ownedCanonicalStore.sequence, after=__arkdpsPublicationJournal.publishedThrough;
 const mark={sequence,epoch:1,frame:sequence,game_time:sequence/30,active:0,active_hooks:[],error:null,
  stopped:false,native_capture_scope_mode_epoch:record.facts.scope_mode_epoch,arguments16:retainedArgumentProof()};
 return {mark,acknowledged:ownedCanonicalStore.acknowledged,events_after:after,events_through:sequence,
   ...ownedCanonicalStore.snapshot(after,sequence),read_fields:{frame:sequence},terminal_read:null};
};
"""


def abi(host, pipe, executor):
    values = host.command('call')
    assert values == dict(integer=650, floating=62.5, sret=[17, 29, 46, 12], nested=687), values
    result = host.command('full-arguments')
    assert result == dict(result=reduce(xor, FULL_ARGUMENT_VALUES))
    assert host.command('threads')['results'] == [[650] * 5] * 4
    assert host.command('start-threads', function='Slow') == {'started': 4}
    assert host.command('join-threads')['results'] == [523] * 4
    current = recovery.observe(pipe, host, executor)
    assert 'native_publication' in current and current['native_async_capture']['failure_code'] == 0
    count = current['sequence']
    assert current['arguments16'] == dict(array=True, length=16, values=list(map(str, FULL_ARGUMENT_VALUES)),
        keys=list(map(str, range(16))), samePointer=True, shadowed=True, deleted=True)
    events = pipe.request('read', publication_token=current['native_publication']['token'],
                          after=0, through=count)['events']
    assert [event['sequence'] for event in events] == list(range(1, count + 1))
    # Every additional mark request above is driven by a single real integer call.
    starts = {e['serial']: e for e in events if e['phase'] == 'enter'}
    ends = {e['serial']: e for e in events if e['phase'] == 'leave'}
    assert len(starts) * 2 == count and starts.keys() == ends.keys()
    assert all((row['name'], row['thread']) == (ends[key]['name'], ends[key]['thread'])
               for key, row in starts.items())
    assert [(e['name'], e['phase']) for e in events[6:10]] == [
        ('Nested', 'enter'), ('Integer', 'enter'), ('Integer', 'leave'), ('Nested', 'leave')]
    assert events[7]['values'] == ['19', *map(str, range(2, 13))]
    assert events[8]['value'] == '668' and events[9]['value'] == '687'
    assert events[4]['values'] == ['17', '29'] and events[5]['values'] == list(map(str, values['sret']))
    integer = [row for row in starts.values() if row['name'] == 'Integer' and row['serial'] != events[7]['serial']]
    assert host.nudges >= 1 and len(integer) == 21 + host.nudges
    assert all(row['values'] == list(map(str, range(1, 13))) and ends[row['serial']]['value'] == '650'
               for row in integer)
    assert len({row['thread'] for row in starts.values() if row['name'] == 'Slow'}) == 4
    names = Counter(e['name'] for e in starts.values())
    assert names == dict(Integer=len(integer)+1, Slow=4, Nested=1, Float=1, FullArguments=1, Sret=1)
    assert pipe.request('ack', sequence=count)['acknowledged'] == count
    # The final four returns must remain admitted across the shutdown gate.
    assert host.command('start-threads', function='Slow', milliseconds=750) == {'started': 4}
    deadline = time.monotonic() + .5
    while True:
        busy = pipe.request('mark')
        if busy.get('retry') and busy['native_async_capture']['active'] == 4:
            break
        assert time.monotonic() < deadline, busy
        time.sleep(.005)
    stopped = pipe.request('stop')
    assert stopped['native_quiet'] is True and stopped['active'] == 0
    assert host.command('join-threads')['results'] == [873] * 4
    assert host.command('call') == values
    return dict(abi=values, arguments16=current['arguments16']['values'], counts=names, edges=count, mark_nudges=host.nudges,
                ack=count, busy=busy['native_async_capture']['active'], stopped_active=stopped['active'])


def reset(host, pipe, executor, stack):
    # Leave event 2 unacknowledged in a store limited to a single event.
    first = recovery.observe(pipe, host, executor)
    old_token = recovery.read_one(pipe, first, 1)
    ack = pipe.request('ack', sequence=1)
    assert ack['acknowledged'] == ack['queue_epoch'] == 1
    assert pipe.request('capture_status')['ready']
    recovery.read_one(pipe, recovery.observe(pipe, host, executor), 2)
    gap = recovery.trigger_fault(pipe, host, executor, 'retained')
    assert gap['mark_retry_reason'] == 'native_queue_recovery_required'
    assert gap['native_queue_generation'] == 1 and gap['native_queue_failure_code'] == 10
    recovery.lose_reset_reply(pipe, 1)
    pipe.close()
    pipe = recovery.open_pipe(host)
    stack.callback(pipe.close)
    resumed = recovery.resume(pipe, host, 1, 1)
    assert resumed == dict(transport_resume_version=1, transport_resume_select_version=1, queue_epoch=2,
                            acknowledged=1, delivered=2, sequence_floor=2)
    receipt = pipe.request('queue_reset', generation=1)['native_queue_reset']
    assert receipt == dict(version=1, generation=2, sequence=2)
    assert pipe.request('queue_reset', generation=1)['native_queue_reset'] == receipt
    for sequence in (1, 2):
        recovery.check_old_ack(pipe, sequence, 1, 2, ack)
    stale = pipe.request('read', publication_token=old_token, after=0, through=1)
    assert stale.get('mark_retry_reason') == 'native_publication_token_expired'
    assert pipe.request('capture_status')['ready']
    current = recovery.observe(pipe, host, executor)
    recovery.read_one(pipe, current, 3)
    final = pipe.request('ack', sequence=3)
    assert final['acknowledged'] == 3 and final['queue_epoch'] == 2
    stopped = pipe.request('stop')
    assert stopped['native_quiet'] is True and stopped['active'] == 0
    # The VM sampling clock and OS thread identity are process-specific.
    capture = final.pop('native_async_capture')
    assert capture['failure_code'] == 0 and capture['queue_epoch'] == 2
    assert capture['reserved_ticket'] == capture['processed_ticket'] == capture['closed_ticket']
    assert capture['published_event_sequence'] == capture['delivered_event_sequence'] == 3
    return dict(failure=gap['native_queue_failure_code'], lost_reset_reply=True, resumed=resumed,
                reset=receipt, stale=stale['mark_retry_reason'], rejected_acks=[1, 2], final=final)


def depth(host, pipe, executor):
    first = recovery.observe_capacity(pipe, host, executor, 'Recursive')
    old_token = recovery.read_one(pipe, first, 1)
    ack = pipe.request('ack', sequence=1)
    assert ack['acknowledged'] == ack['queue_epoch'] == 1
    # A bounded, deterministic overflow without spinning or flooding the worker.
    value = host.command('call-recursive', depth=256)
    assert value == dict(depth=256, result=1 + 256 * 257 // 2)
    deadline = time.monotonic() + 5
    while True:
        gap = pipe.request('mark')
        if gap.get('mark_retry_reason') == 'native_queue_recovery_required':
            break
        assert time.monotonic() < deadline, gap
        time.sleep(.01)
    assert gap['native_queue_generation'] == 1 and gap['native_queue_failure_code'] == 3
    receipt = pipe.request('queue_reset', generation=1)['native_queue_reset']
    assert receipt == dict(version=1, generation=2, sequence=1)
    recovery.check_old_ack(pipe, 1, 1, 2, ack)
    stale = pipe.request('read', publication_token=old_token, after=0, through=1)
    assert stale['mark_retry_reason'] == 'native_publication_token_expired'
    assert pipe.request('capture_status')['ready']
    second = recovery.observe_capacity(pipe, host, executor, 'Recursive')
    recovery.read_one(pipe, second, 2)
    final = pipe.request('ack', sequence=2)
    assert final['acknowledged'] == 2 and final['queue_epoch'] == 2
    stopped = pipe.request('stop')
    assert stopped['native_quiet'] is True and stopped['active'] == 0
    return dict(entries=257, original=value, failure=gap['native_queue_failure_code'], reset=receipt,
                stale=stale['mark_retry_reason'], final_ack=final['acknowledged'])


def run(binary, directory, backend, scenario):
    if scenario == 'abi':
        text = abi_source(binary)
    elif scenario == 'depth':
        text = recovery.capacity_source(binary, 'Recursive')
    else:
        text = recovery.recovery_source(binary, ('retained', 'raw'))
    host = SmokeHost(directory, binary)
    try:
        host.backend = backend
        host.stage_gadget()
        assert host.process.pid == host.identity['pid']
        with host.loaded(text), ThreadPoolExecutor(max_workers=1) as executor, ExitStack() as stack:
            pipe = recovery.open_pipe(host)
            stack.callback(pipe.close)
            hello = pipe.request('initialize', token=host.token, event_queue_memory_mib=512)
            assert hello['ready']['interceptor'] == backend
            select_owned_recovery(pipe, hello)
            method = 'Recursive' if scenario == 'depth' else 'Integer'
            assert host.command('snapshot')['code'][method] != host.before[method]
            if scenario == 'reset':
                result = reset(host, pipe, executor, stack)
            else:
                result = (abi if scenario == 'abi' else depth)(host, pipe, executor)
        assert host.command('snapshot')['code'] == host.before
        result['code_restored'] = True
        return result
    finally:
        host.close()
        assert host.process.returncode == 0, host.process.returncode


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or args.receipt.exists():
        raise ValueError('Enable assertions and use a new receipt path')
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    files = [Path(__file__).resolve(), ROOT / 'tests/pc_async_owned.py', Path(recovery.__file__).resolve(),
             ROOT / 'native_pc/native_event_runtime/smoke.py', ROOT / 'native_pc/frida_capture.py']
    with TemporaryDirectory(dir=DEFAULT_OUTPUT.parent) as temporary:
        root = Path(temporary).resolve()
        binary = root / DEFAULT_OUTPUT.name
        shutil.copyfile(DEFAULT_OUTPUT, binary)
        receipt = dict(owned_only=True, binary_sha256=digest(binary), gadget_sha256=digest(DEFAULT_ASSET),
                        frida_version=FRIDA_VERSION, sources={p.relative_to(ROOT).as_posix(): digest(p) for p in files})
        for backend in ('frida', 'arkpie'):
            receipt[backend] = {}
            for name in ('abi', 'reset', 'depth'):
                result = run(binary, root / f'{backend}-{name}', backend, name)
                receipt[backend][name] = result
                print(backend, name, json.dumps(result), flush=True)
        for name in ('reset', 'depth'):
            assert receipt['frida'][name] == receipt['arkpie'][name]
        for key in ('abi', 'arguments16', 'busy', 'stopped_active'):
            assert receipt['frida']['abi'][key] == receipt['arkpie']['abi'][key]
        with args.receipt.open('x', encoding='utf-8') as f:
            json.dump(receipt, f, indent=2)


if __name__ == '__main__':
    main()
