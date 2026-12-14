"""Real DLL/QuickJS observer replay in self-owned child processes, never a game."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from queue import Queue
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from native_pc.native_event_runtime.smoke import Fixture,export_offsets
from native_pc.native_hook_source import NativePipe
from native_owned_event_store import empty_store_source

def source(binary,case):
    offsets=export_offsets(binary)
    return empty_store_source()+r'''
const caseName=CASE,mask=caseName==='mask11'?11:15;
const base=Process.getModuleByName('ArkDPS.NativeEvents.dll').base,owned=Memory.alloc(8);owned.writeU64(42);
const edges=[],errors=[],sourceTypes=[],knownParents=new Set(),hooks=[];let observerEntries=0,observerLeaves=0,unavailable=0,parentLeaves=0;
function equal(a,b){if(a!==b)errors.push(String(a)+' != '+String(b));}
function field(id,role,phase,side,guard,address){return {field_id:id,role,phase,root:'absolute',root_index:0,
 absolute_address:address.toString(),pointer_offsets:[],offset:0,bytes:8,kind:'bytes',guard_id:guard,guard_side:side,required:false};}
const observerAddress=base.add(INTEGER),parentAddress=base.add(NESTED),fields=[];
for(const [phase,start]of [['entry',0],['leave',3]]){
 fields.push(field(start+1,'clock_open',phase,'before',1,owned));
 fields.push(field(start+2,'trace.body',phase,'member',1,caseName==='optional_unreadable'?ptr(1):owned));
 fields.push(field(start+3,'clock_close',phase,'after',1,owned));
}
function plan(address,profile,count,argMask,observations){return {schema_version:1,complete:true,raw_collection:'all',
 name:profile==='diagnostic_observer'?'owned.observer':'owned.parent',address:address.toString(),abi:'win64-gp',profile,
 arg_count:count,arg_mask:argMask,globals:[],fields:observations,max_bytes:1024,max_reads:32,required_projections:[]};}
hooks.push(Interceptor.attach(parentAddress,{arkdpsName:'owned.parent',arkdpsCaptureContract:plan(parentAddress,'owned',1,1,[]),
 onEnter(){const r=__arkdpsReplayRecord();knownParents.add(r.invocation_id);},onLeave(){parentLeaves++;}}));
function observe(edge){
 const r=__arkdpsReplayRecord();equal(r.native_view,true);equal(__nativeOwnedLease(r.ticket),true);
 equal(r.facts.scope_unavailable,true);equal(r.facts.scope_revision,undefined);equal(r.facts.publication_revision,undefined);
 equal(r.facts.cold_revision,undefined);equal(r.facts.parent_checkpoints.length,0);equal(r.publication_request,'0');
 if(r.parent_invocation_id!=='0')equal(knownParents.has(r.parent_invocation_id),true);
 const point=__nativeOwnedPoint('trace.body',0);let value=null;
 if((point>>>24)===1&&((point>>>16)&255)===0)value=__arkdpsReplayPoint('trace.body',()=>owned.readU64().toString());
 else unavailable++;
 if(caseName==='optional_unreadable')equal(value,null);else equal(value,'42');
 if(edges.length<256)edges.push({edge,invocation:r.invocation_id,parent:r.parent_invocation_id,point,available:value!==null,
  scope_unavailable:r.facts.scope_unavailable,publication_request:r.publication_request});
}
hooks.push(Interceptor.attach(observerAddress,{arkdpsName:'owned.observer',arkdpsCaptureContract:plan(observerAddress,'diagnostic_observer',4,mask,fields),
 onEnter(args){observerEntries++;observe('entry');this.sourceType=args[2].toInt32();sourceTypes.push(this.sourceType);equal(this.sourceType,3);},
 onLeave(){observerLeaves++;observe('leave');}}));
globalThis.__arkdpsPublicationServed=through=>ownedCanonicalStore.served(through);
globalThis.__arkdpsOnClosedRecord=r=>({mark:{sequence:0,epoch:observerEntries,frame:parentLeaves,game_time:parentLeaves/30,
 active:0,active_hooks:[],error:null,stopped:false,observer_entries:observerEntries,observer_leaves:observerLeaves,
 unavailable,parent_leaves:parentLeaves,edges:edges.slice(),assertion_errors:errors.slice(),source_types:sourceTypes.slice(),
 publication_owner_parent:r.invocation_id,native_capture_scope_mode_epoch:r.facts.scope_mode_epoch??r.facts.mode_epoch},
 acknowledged:0,events_after:0,events_through:0,events:[],hp_context:[],read_fields:{sequence:0,epoch:observerEntries},terminal_read:null});
rpc.exports={mark(){throw Error('legacy live mark');},readEvents(){throw Error('legacy live read');},
 ackEvents:sequence=>ownedCanonicalStore.ack(sequence),stop(){for(const h of hooks)h.detach();return{stopped:true};}};
send({ready:true,case:caseName,capture_capabilities:__nativeCaptureCapabilities()});
'''.replace('CASE',json.dumps(case)).replace('INTEGER',str(offsets['ArkDpsTestInteger'])).replace('NESTED',str(offsets['ArkDpsTestNested']))

def mark_after_real_parent(pipe,fixture):
    end=time.monotonic()+4
    while time.monotonic()<end:
        q=Queue()
        def request():
            try:q.put(pipe.request('mark'))
            except BaseException as error:q.put(error)
        thread=Thread(target=request);thread.start();time.sleep(.01)
        original=fixture.command('call');assert original['integer']==650 and original['nested']==687
        thread.join(timeout=4);assert not thread.is_alive()
        reply=q.get_nowait()
        if isinstance(reply,BaseException):raise reply
        if not reply.get('retry'):return reply
    raise AssertionError('ordinary parent never served publication')

def run(binary,case):
    with TemporaryDirectory(prefix='arkdps-owned-observer-')as tmp:
        fixture=Fixture(Path(tmp)/case,binary);pipe=None
        try:
            fixture.configure(source=source(binary,case));fixture.command('load')
            pipe=NativePipe(fixture.pipe_name,fixture.identity['pid']);ready=pipe.request('initialize',token=fixture.token)
            assert ready['ready']['capture_capabilities']['diagnostic_observer_version']==1
            if case=='mask11':
                fixture.command('call')
                try:
                    reply=pipe.request('mark')
                except RuntimeError as error:
                    if str(error)!='native runtime mark failed; error_type=Error':raise
                    reply={'exception_type':type(error).__name__,'exception':str(error)}
                else:
                    raise AssertionError(('expected exact native mark RuntimeError',reply))
                return dict(result='PASS_EXPECTED_UNCAPTURED_ARG_REJECTION',identity=fixture.identity,reply=reply,
                    note='The generic native mark error is accepted only by its exact observed RuntimeError text; its arg2 cause is inferred from the controlled mask11/mask15 difference, not directly reported by native diagnostics.')
            reply=mark_after_real_parent(pipe,fixture)
            assert not reply.get('error')and reply['native_async_capture']['failure_code']==0,reply
            assert reply['assertion_errors']==[]and reply['observer_entries']==reply['observer_leaves']>0,reply
            assert any(edge['parent']!='0'for edge in reply['edges'])and reply['source_types'] and all(value==3 for value in reply['source_types']),reply
            assert reply['parent_leaves']>0 and all(edge['publication_request']=='0'for edge in reply['edges'])
            if case=='optional_unreadable':assert reply['unavailable']==len(reply['edges'])>0
            else:assert reply['unavailable']==0
            ack=pipe.request('ack',sequence=0);assert ack.get('acknowledged')==0 and not ack.get('error'),ack
            return dict(result='PASS',identity=fixture.identity,mark=reply,ack=ack,
                actual_native_parent=True,scope_configuration_absent=True,real_quickjs_replay_begin_end_complete=True)
        finally:
            if pipe:pipe.close()
            fixture.close()

def main():
    parser=ArgumentParser();parser.add_argument('--binary',type=Path,required=True);parser.add_argument('--receipt',type=Path,required=True)
    options=parser.parse_args();binary=options.binary.resolve()
    receipt=dict(result='FAIL',binary_sha256=sha256(binary.read_bytes()).hexdigest(),cases={},game_connected=False,
        scope='Real DLL loaded only into three self-owned child processes; no ledger or authority extension.')
    try:
        for case in('positive','optional_unreadable','mask11'):receipt['cases'][case]=run(binary,case)
        receipt['result']='PASS'
    except BaseException as error:
        receipt.update(error_type=type(error).__name__,error=str(error));raise
    finally:
        options.receipt.write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    print('PASS real owned observer ReplayBegin/End; optional failures isolated; arg2 mask15 captured and mask11 rejected')
if __name__=='__main__':main()
