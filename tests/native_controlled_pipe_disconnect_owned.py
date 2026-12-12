"""Disconnect one real pipe in a self-owned DLL child, then use host recovery.

No game/worker PID is accepted. The target is minted only from Fixture's child;
the disconnect utility receives exact process birth/images and one NT endpoint.
"""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from event_observer import ObserverStatus
from event_probe import ObserverReadRetry
from native_owned_event_store import empty_store_source
from native_owned_transport import select_owned_recovery
from native_pc.native_event_runtime.smoke import Fixture, export_offsets
from native_pc.native_hook_source import BUILD_ID, NativeHookEventProbe, NativePipe


def fixture_source(binary):
    return empty_store_source() + r'''
const address=Process.getModuleByName('ArkDPS.NativeEvents.dll').base.add(OFFSET);
const contract={schema_version:1,complete:true,name:'owned.controlled.disconnect',address:address.toString(),
 abi:'win64-gp',profile:'owned',arg_count:1,arg_mask:1,globals:[],fields:[],
 max_bytes:1024,max_reads:16,required_projections:[]};
const listener=Interceptor.attach(address,{arkdpsName:'owned.controlled.disconnect',
 arkdpsCaptureContract:contract,onEnter(){},onLeave(value){
  ownedCanonicalStore.append({sequence:ownedCanonicalStore.sequence+1,
   type:'self_owned_hook_leave',source:'ArkDpsTestInteger',value:value.value.toString()});
 }});
globalThis.__arkdpsOnClosedRecord=record=>{
 const sequence=ownedCanonicalStore.sequence,after=__arkdpsPublicationJournal.publishedThrough;
 const mark={sequence,epoch:1,frame:sequence*30,game_time:sequence,active:0,active_hooks:[],error:null,stopped:false,
  native_capture_scope_mode_epoch:record.facts.scope_mode_epoch};
 return {mark,acknowledged:ownedCanonicalStore.acknowledged,events_after:after,events_through:sequence,
  ...ownedCanonicalStore.snapshot(after,sequence),read_fields:{frame:mark.frame},terminal_read:null};
};
globalThis.__arkdpsPublicationServed=n=>ownedCanonicalStore.served(n);
rpc.exports={ackEvents:n=>ownedCanonicalStore.ack(n),
 captureControlStatus:()=>({ready:true,sequence:ownedCanonicalStore.sequence,acknowledged:ownedCanonicalStore.acknowledged}),
 stop(){listener.detach();return {stopped:true};}};
send({ready:true,fixture:'self-owned-controlled-pipe-disconnect'});
'''.replace('OFFSET', str(export_offsets(binary)['ArkDpsTestInteger']))


class RecordingPipe(NativePipe):
    """Record real protocol receipts; I/O and parsing remain NativePipe's."""
    def __init__(self, name, pid, *, trace, timeout=5):
        super().__init__(name, pid, timeout=timeout)
        self.trace = trace

    def request(self, operation, *, timeout=5, **arguments):
        result = super().request(operation, timeout=timeout, **arguments)
        # Tokens and raw configuration are deliberately absent from receipts.
        keys = ('transport_resume_version', 'transport_resume_select_version',
                'queue_epoch', 'acknowledged', 'delivered', 'sequence_floor')
        self.trace.append(dict(operation=operation,
            result={key: result[key] for key in keys if key in result}))
        return result


def make_probe(fixture, pipe, factory):
    process = SimpleNamespace(pid=fixture.identity['pid'],
        process_instance=(fixture.identity['pid'], fixture.identity['created']),
        process_alive=lambda: fixture.process.poll() is None)
    collector = SimpleNamespace(process=process,
        diagnostics=SimpleNamespace(version_actual=BUILD_ID))
    probe = NativeHookEventProbe(collector, pipe_factory=factory)
    probe._pipe = pipe
    probe._transport_endpoint = (fixture.pipe_name, fixture.token, BUILD_ID)
    probe._owned_process_instance = process.process_instance
    probe._native_queue_generation = 1
    probe._started = True
    probe.hook_disable_confirmed = False
    probe.status = ObserverStatus.READY
    return probe


def observe(probe, fixture, executor, *, after=0):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        pending = executor.submit(probe._raw_request, 'mark')
        time.sleep(.02)
        assert fixture.command('benchmark', count=1)['total'] == 650
        mark = pending.result(timeout=5)
        if not mark.get('retry'):
            assert not mark.get('error') and not mark.get('stopped'), mark
            if mark['sequence'] > after:
                return mark
    raise AssertionError('real self-owned callback did not produce a publication')


def read_and_ack(probe, mark, after):
    through = mark['sequence']
    assert type(through) is int and through > after, mark
    read = probe._raw_request('read', publication_token=mark['native_publication']['token'],
                              after=after, through=through)
    assert [event['sequence'] for event in read['events']] == list(range(after + 1, through + 1)), read
    assert all(event['type'] == 'self_owned_hook_leave' and event['source'] == 'ArkDpsTestInteger'
               and event['value'] == '650' for event in read['events']), read
    assert probe.commit_events(through) is True
    assert probe._committed_sequence == probe._acknowledged_sequence == through
    return dict(after=after, through=through, event_count=len(read['events']),
                acknowledged=probe._acknowledged_sequence)


def run(binary, *, expected_sha256=None):
    inputs = ('tools/trigger_native_pipe_disconnect.py',
              'tests/native_controlled_pipe_disconnect_owned.py',
              'native_pc/native_hook_source.py', 'event_probe_store.js',
              'tests/native_owned_event_store.py', 'tests/native_owned_transport.py',
              'native_pc/native_event_runtime/smoke.py')
    fingerprints = {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in inputs}
    # Probe setup imports vendor's unrelated ``tools`` package. Bind this
    # utility to the absolute repository file, independently of import order.
    name = 'arkdps_owned_disconnect_utility'
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools/trigger_native_pipe_disconnect.py')
    utility = importlib.util.module_from_spec(spec)
    sys.modules[name] = utility
    spec.loader.exec_module(utility)
    Target, disconnect_target = utility.Target, utility.disconnect_target
    binary = Path(binary).resolve()
    digest = sha256(binary.read_bytes()).hexdigest()
    if expected_sha256 is not None:
        assert digest == expected_sha256, (digest, expected_sha256)
    trace, audits = [], []
    with TemporaryDirectory(prefix='arkdps-controlled-disconnect-') as temporary:
        fixture = Fixture(Path(temporary), binary)
        probe = pipe = None
        try:
            # Match the production endpoint grammar while the PID remains
            # exclusively the freshly spawned, self-owned Fixture child.
            fixture.pipe_name = r'\\.\pipe\ArkDPS.NativeEvents.' + str(fixture.identity['pid']) + '-' + secrets.token_hex(16)
            fixture.configure(source=fixture_source(binary))
            original = fixture.command('load')['code']
            factory = lambda name, pid, timeout=5: RecordingPipe(name, pid, trace=trace, timeout=timeout)
            pipe = factory(fixture.pipe_name, fixture.identity['pid'])
            hello = pipe.request('initialize', token=fixture.token)
            assert hello['transport_resume_version'] == hello['queue_epoch'] == 1, hello
            selection = select_owned_recovery(pipe, hello)
            installed = fixture.command('snapshot')['code']
            assert installed != original
            probe = make_probe(fixture, pipe, factory)
            probe.set_request_timing_audit(lambda kind, data: audits.append(dict(kind=kind, data=data)),
                                          enabled=lambda: False)
            lifetime = probe._cursor_lifetime
            with ThreadPoolExecutor(max_workers=1) as executor:
                before = read_and_ack(probe, observe(probe, fixture, executor), 0)
                # The utility cuts this exact live server connection. Neither
                # NativePipe.close nor a fabricated transport exception is used.
                endpoint = '\\Device\\NamedPipe\\' + fixture.pipe_name.rsplit('\\', 1)[1]
                target = Target(fixture.identity['pid'], fixture.identity['created'],
                                Path(sys.executable), Path(sys.executable), (endpoint,), 1)
                dry_run = disconnect_target(target)
                assert dry_run['status'] == 'eligible' and dry_run['action_state'] == 'not_requested', dry_run
                assert dry_run['candidate_objects'] == 1 and dry_run['pid'] == fixture.identity['pid'], dry_run
                assert dry_run['server_image_verified'] and dry_run['client_image_verified'], dry_run
                disconnected = disconnect_target(target, execute=True)
                assert disconnected['status'] == 'disconnected' and disconnected['action_state'] == 'completed', disconnected
                assert disconnected['candidate_objects'] == 1 and disconnected['pid'] == fixture.identity['pid'], disconnected
                try:
                    probe._raw_request('capture_status')
                except ObserverReadRetry as error:
                    cause = error.__cause__
                    failure = getattr(cause, 'native_pipe_failure', None)
                    assert failure is not None and failure['stage'] != 'server', failure
                else:
                    raise AssertionError('controlled utility did not break the real live pipe')
                assert pipe._poisoned and probe.status is ObserverStatus.READY
                assert probe._transport_failure is None
                assert fixture.command('snapshot')['code'] == installed
                deadline = time.monotonic() + 5
                while True:
                    try:
                        status = probe._raw_request('capture_status')
                        break
                    except ObserverReadRetry:
                        assert time.monotonic() < deadline, 'normal host resume did not complete'
                        time.sleep(.05)
                assert status['ready'] and status['acknowledged'] == before['acknowledged'], status
                assert probe._pipe is not pipe and probe._cursor_lifetime is lifetime
                assert probe._native_queue_generation == 1 and probe.queue_recovery_generation is None
                assert fixture.process.poll() is None and fixture.command('snapshot')['code'] == installed
                after = read_and_ack(probe, observe(probe, fixture, executor,
                                                  after=before['acknowledged']), before['acknowledged'])
                recovery = dict(probe._diagnostic_recovery)
                assert recovery['transport_attempts'] == recovery['transport_successes'] == 1, recovery
                assert recovery['transport_failures'] == 0 and recovery['transport_retries'] >= 1, recovery
                assert all(recovery[key] == 0 for key in recovery if key.startswith('queue_')), recovery
                resume, = [row['result'] for row in trace if row['operation'] == 'resume']
                assert resume['queue_epoch'] == 1 and resume['acknowledged'] == before['acknowledged'], resume
                assert len([row for row in trace if row['operation'] == 'initialize']) == 1
                assert fixture.command('snapshot')['code'] == installed
                final_ack = probe._raw_request('ack', sequence=after['acknowledged'])
                assert final_ack['acknowledged'] == after['acknowledged'] > before['acknowledged']
                stop = probe._raw_request('stop')
                assert stop.get('stopped') is True and stop.get('native_quiet') is True, stop
            deadline = time.monotonic() + 3
            while fixture.command('snapshot')['code'] != original:
                assert time.monotonic() < deadline, 'final explicit stop did not retire the self-owned hook'
                time.sleep(.01)
            assert fingerprints == {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in inputs}, \
                'owned disconnect inputs changed during the run'
            return dict(version=1, status='pass', binary_sha256=digest,
                source_sha256=fingerprints,
                fixture_process=fixture.identity, queue_epoch_before=1, queue_epoch_after=1,
                same_hook_code=True, cursor_lifetime_preserved=True, initialize_calls=1,
                before=before, after=after, final_actual_ack=final_ack, selection=selection,
                disconnect_dry_run=dry_run, disconnect=disconnected,
                actual_pipe_failure=failure, actual_resume=resume, recovery=recovery,
                audit=audits, protocol_operations=[r['operation'] for r in trace],
                exclusions=['self-owned Python DLL fixture only; no game acquisition or worker/UI',
                            'raw mark/read with production ACK and host transport recovery; no game binding acceptance'])
        finally:
            current = probe._pipe if probe is not None else pipe
            if current is not None:
                current.close()
            fixture.close()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--output', type=Path)
    arguments = parser.parse_args()
    result = run(arguments.binary, expected_sha256=arguments.expected_sha256)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(text, encoding='utf-8')
    print(text)
