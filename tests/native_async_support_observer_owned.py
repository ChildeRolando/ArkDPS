"""Actual DLL thunks, support-owned groups and production sampler in owned processes.

No game attach, ledger amount, performance or FPS claim. Sampling is installed
through the real mask-19 sampling_checkpoint/cold projection parser.
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from native_pc.native_event_runtime.smoke import Fixture,export_offsets
from native_pc.native_hook_source import NativePipe
from native_owned_event_store import empty_store_source

def source(binary,case):
    offsets=export_offsets(binary)
    adapter=(ROOT/'event_probe_native_pc.js').read_text(encoding='utf-8')
    begin=adapter.index(' captureAuthorityRead(role,read){')
    end=adapter.index(' captureTraceRead(role,read){',begin)
    authority=adapter[begin:end].strip().removesuffix(',')
    return empty_store_source()+'\nconst auditAdapter={'+authority+'};\n'+r'''
const mode=CASE,rawCase=mode.startsWith('ordinary_raw_'),gateCase=mode==='filtered_parent'||rawCase;
const base=Process.getModuleByName('ArkDPS.NativeEvents.dll').base;
const integer=base.add(INTEGER),nested=base.add(NESTED),other=base.add(FLOAT);
const clock=Memory.alloc(16),owned=Memory.alloc(24),klass=Memory.alloc(8),root=Memory.alloc(16);
clock.writeU64(30);clock.add(4).writeU64(30n<<32n);owned.writeU64(42n);owned.add(8).writeU64(73n);
root.writePointer(klass);root.add(8).writeU64(91n);
const fields=[],hooks=[],errors=[],seen=[],parents=new Set();let parentEntries=0,parentLeaves=0,supportEntries=0,supportLeaves=0,coldSamples=0,rawReads=0,bodyReads=0,lastBodyValue=null;
function eq(a,b,why){if(a!==b)errors.push(why+': '+String(a)+' != '+String(b));}
function field(id,role,phase,at,bytes,side='none',guard=0,required=false){return {field_id:id,role,phase,
 root:'absolute',absolute_address:at.toString(),pointer_offsets:[],offset:0,bytes,kind:'bytes',guard_id:guard,guard_side:side,required};}
function plan(at,profile,body){return {schema_version:1,complete:true,raw_collection:'all',name:'owned.'+profile,
 address:at.toString(),abi:'win64-gp',profile,arg_count:1,arg_mask:1,globals:[],fields:body,
 max_bytes:4096,max_reads:128,required_projections:[]};}
for(const [phase,start]of [['entry',0],['leave',4]]){
 fields.push(field(start+1,'clock_open',phase,clock,12,'before',1));
 if(mode!=='retained_missing'){
  fields.push(field(start+2,'body',phase,owned,8,'member',1));
  fields.push(field(start+3,'body',phase,mode==='retained_optional_bad'?ptr(1):owned.add(8),8,'member',1));
 }
 fields.push(field(start+4,'clock_close',phase,clock,12,'after',1));
}
const supportAddress=gateCase?nested:integer,parentAddress=gateCase?integer:nested;
const supportPlan=plan(supportAddress,'support_observer',fields);
supportPlan.ancestor_hooks=[(gateCase?other:nested).toString()];
if(!gateCase){
 __publishCaptureScope({version:1,revision:1,mode_epoch:0,raw_collection:'all',available:true,body_insertion_index:1,
  fields:[field(1,'scope.open','checkpoint',owned,8,'before',1,true),field(2,'scope.close','checkpoint',owned,8,'after',1,true)]});
 globalThis.__arkdpsRetireCaptureGraphs=()=>true;
}
function observe(edge){
 const r=__arkdpsReplayRecord(),group=__arkdpsNativeGroupStatus('body',0),missing=__arkdpsNativeGroupStatus('absent.body',0);
 eq(r.native_view,true,'native view');eq(r.facts.capture_concurrent,false,'same-thread concurrency');eq(missing,0,'absent group');
 if(gateCase){
  eq(r.parent_invocation_id,'0','filtered parent is not retained');
  eq(r.closed_after,false,'child cannot close physical observer');
  if(rawCase){
   const unavailable=auditAdapter.captureAuthorityRead('total.raw_modifier',()=>{rawReads++;return ptr(1).readByteArray(8);});
   eq(unavailable.available,false,'optional raw field must fail before read');eq(unavailable.value,null,'optional raw absent value');
   const rawGroup=__arkdpsNativeGroupStatus('total.raw_modifier',0);
   eq(rawGroup>>>24,mode==='ordinary_raw_missing'?0:1,'raw optional count');
   eq((rawGroup>>>16)&255,mode==='ordinary_raw_missing'?0:5,'raw optional unreadable');
   lastBodyValue=__arkdpsReplayPoint('body',()=>{bodyReads++;return Number(owned.readU64().toString());});
   eq(lastBodyValue,42,'original body still readable');
  }
 }else{
  eq(parents.has(r.parent_invocation_id),true,'real retained ancestor');
  eq(r.publication_request,'0','support publication request');eq(r.facts.publication_revision,undefined,'support publication');
  eq(r.facts.cold_revision,undefined,'support cold');eq(r.facts.parent_checkpoints.length,0,'support checkpoints');
  const expectedMissing=mode==='retained_missing',bad=mode==='retained_optional_bad';
  eq(group>>>24,expectedMissing?0:2,'body group kind');eq(group&65535,expectedMissing?0:2,'body group count');
  eq((group>>>16)&255,bad?8:0,'body optional status');
  eq(r.facts.scope_unavailable,bad,'own scope availability');eq(r.facts.scope_revision,bad?undefined:1,'own scope revision');
  if(!bad&&!expectedMissing)__arkdpsReplayPoint('body',()=>{eq(owned.readU64().toString(),'42','first owned body');eq(owned.add(8).readU64().toString(),'73','second owned body');});
 }
 seen.push({edge,invocation:r.invocation_id,parent:r.parent_invocation_id,depth:r.depth,concurrent:r.facts.capture_concurrent,
  closed_after:r.closed_after,active_after:r.active_after,group,missing,scope_unavailable:r.facts.scope_unavailable,
  scope_revision:r.facts.scope_revision??null,publication_request:r.publication_request});
}
const ordinaryFields=[];
if(rawCase)for(const[phase,start]of [['entry',0],['leave',2]]){
 ordinaryFields.push(field(start+1,'body',phase,owned,8,'none',0,true));
 if(mode!=='ordinary_raw_missing')ordinaryFields.push(field(start+2,'total.raw_modifier',phase,ptr(1),8));
}
hooks.push(Interceptor.attach(parentAddress,{arkdpsName:'owned.parent',arkdpsCaptureContract:plan(parentAddress,'owned',ordinaryFields),
 onEnter(){parentEntries++;parents.add(__arkdpsReplayRecord().invocation_id);if(gateCase)observe('entry');},
 onLeave(){parentLeaves++;if(gateCase)observe('leave');if(rawCase)ownedCanonicalStore.append({sequence:ownedCanonicalStore.sequence+1,kind:'owned_dll_control',value:lastBodyValue});}}));
hooks.push(Interceptor.attach(supportAddress,{arkdpsName:'owned.support',arkdpsCaptureContract:supportPlan,
 onEnter(){supportEntries++;observe('entry');},onLeave(){supportLeaves++;observe('leave');}}));
const coldFields=['cold.root_open','cold.body','cold.root_close'].map((role,index)=>({
 field_id:index+1,role,phase:'checkpoint',root:'absolute',absolute_address:root.toString(),root_index:0,
 pointer_offsets:[],offset:0,bytes:0,kind:'projection_tree',projection_root:0,
 guard_id:index===1?0:1,guard_side:index===0?'before':index===2?'after':'none',required:index!==1}));
const cold={version:1,max_bytes:4096,max_reads:128,fields:coldFields,
 projections:[{kind:'object',bytes:8,gate:'exact',expected_class:klass.toString(),child_begin:1,child_count:1},
  {kind:'object',offset:8,bytes:8}]};
globalThis.__arkdpsSamplingCapturePlan={schema_version:1,complete:true,profile:'sampling_checkpoint',name:'owned.real-sampler',
 raw_collection:'all',address:'0x0',abi:'win64-gp',arg_count:0,arg_mask:0,globals:[clock.toString()],max_bytes:4096,max_reads:128,
 required_projections:['live_scope_guards','same_point_class_ancestry','full_native_binding'],cold_plan:cold,
 fields:['clock_open','clock_close'].map((role,index)=>({field_id:index+1,role,phase:'checkpoint',root:'global_slot',root_index:0,
 pointer_offsets:[],offset:0,bytes:12,kind:'bytes',guard_id:1,guard_side:index?'after':'before',required:true}))};
globalThis.__arkdpsPublicationServed=n=>ownedCanonicalStore.served(n);
globalThis.__arkdpsOnClosedRecord=r=>{
 if(r.kind!=='sampling_checkpoint')return null;
 eq(__arkdpsVerifiedSamplingCheckpoint(r),true,'native sampling authority');
 const frame=__arkdpsReplayCheckpoint('clock_open',0,()=>clock.readU32());
 eq(__arkdpsReplayCheckpoint('clock_close',0,()=>clock.readU32()),frame,'independent sample clocks');
 if(r.facts.cold_revision){
  for(const role of ['cold.root_open','cold.body','cold.root_close'])__arkdpsReplayWitness(role,()=>eq(root.add(8).readU64().toString(),'91','real cold projection'));
  coldSamples++;
 }
 const through=ownedCanonicalStore.sequence,acknowledged=ownedCanonicalStore.acknowledged,after=__arkdpsPublicationJournal.publishedThrough,
  batch=ownedCanonicalStore.snapshot(after,through);
 return {mark:{sequence:through,epoch:0,frame,game_time:frame/30,active:0,active_hooks:[],error:null,stopped:false,
  parent_entries:parentEntries,parent_leaves:parentLeaves,support_entries:supportEntries,support_leaves:supportLeaves,
  seen:seen.slice(),assertion_errors:errors.slice(),cold_samples:coldSamples,raw_reads:rawReads,body_reads:bodyReads,
  native_capture_scope_mode_epoch:r.facts.scope_mode_epoch??r.facts.mode_epoch},
 acknowledged,events_after:after,events_through:through,events:batch.events,hp_context:batch.hp_context,read_fields:{frame},terminal_read:null};
};
rpc.exports={mark(){throw Error('legacy live mark');},readEvents(){throw Error('legacy live read');},
 ackEvents:n=>ownedCanonicalStore.ack(n),stop(){for(const hook of hooks)hook.detach();return {stopped:true};}};
send({ready:true,fixture:'owned-support-observer',case:mode,capture_capabilities:__nativeCaptureCapabilities()});
'''.replace('CASE',json.dumps(case)).replace('INTEGER',str(offsets['ArkDpsTestInteger'])).replace('NESTED',str(offsets['ArkDpsTestNested'])).replace('FLOAT',str(offsets['ArkDpsTestFloat']))

def run(binary,case):
    with TemporaryDirectory(prefix='arkdps-support-owned-')as tmp:
        fixture=Fixture(Path(tmp)/case,binary);pipe=None
        try:
            text=source(binary,case);fixture.configure(source=text);fixture.command('load')
            pipe=NativePipe(fixture.pipe_name,fixture.identity['pid'],timeout=5)
            hello=pipe.request('initialize',token=fixture.token)
            assert hello['ready']['capture_capabilities']['support_observer_version']==1,hello
            original=fixture.command('call-owned-hp',nested=True)
            assert original['results']==[original['expected']],original
            # No nudge: this request has to obtain its own sample after the
            # single, already-completed Nested -> Integer native call.
            mark=pipe.request('mark',sampling='fresh')
            assert not mark.get('retry')and not mark.get('error'),mark
            assert mark['assertion_errors']==[]and mark['parent_entries']==mark['parent_leaves']==1,mark
            state=mark['native_async_capture'];assert state['failure_code']==0 and state['active']==0,state
            assert mark['native_publication']['kind']=='sampling_checkpoint',mark
            if case=='filtered_parent'or case.startswith('ordinary_raw_'):
                assert mark['support_entries']==mark['support_leaves']==0 and len(mark['seen'])==2,mark
                assert state['processed_ticket']==state['reserved_ticket']==state['published_ticket']==2,state
                assert state['closed_ticket']==0 and state['activity_generation']==2,state
                assert mark['cold_samples']>=1,mark
            else:
                assert mark['support_entries']==mark['support_leaves']==1 and len(mark['seen'])==2,mark
                assert state['processed_ticket']==state['reserved_ticket']==4 and state['closed_ticket']==4,state
            second=pipe.request('mark',sampling='fresh')
            assert not second.get('retry')and not second.get('error')and second['native_async_capture']['failure_code']==0,second
            assert second['native_publication']['token']!=mark['native_publication']['token']
            assert second['native_async_capture']['reserved_ticket']==state['reserved_ticket']
            sequence=1 if case.startswith('ordinary_raw_')else 0
            batch=pipe.request('read',publication_token=second['native_publication']['token'],after=0,through=sequence)
            expected=[dict(sequence=1,kind='owned_dll_control',value=42)]if sequence else[]
            assert batch.get('error')is None and batch['events']==expected and batch['hp_context']==[],batch
            if sequence:assert mark['raw_reads']==second['raw_reads']==0 and mark['body_reads']==second['body_reads']==2
            ack=pipe.request('ack',sequence=sequence);assert ack.get('error')is None and ack['acknowledged']==sequence,ack
            stopped=pipe.request('stop');assert stopped['native_quiet']is True and stopped['active']==0,stopped
            return dict(result='PASS',identity=fixture.identity,source_sha256=sha256(text.encode()).hexdigest(),
                        native_call=original,mark=mark,second_mark=second,read=batch,ack=ack,stop=stopped,
                        calls_after_initial_nested=0,production_sampling_profile='sampling_checkpoint',required_projection_mask=19)
        finally:
            if pipe:pipe.close()
            fixture.close()

def main():
    parser=ArgumentParser();parser.add_argument('--binary',type=Path,required=True);parser.add_argument('--receipt',type=Path,required=True)
    cases=['filtered_parent','retained_positive','retained_missing','retained_optional_bad','ordinary_raw_unreadable','ordinary_raw_missing']
    parser.add_argument('--case',choices=['all',*cases],default='all')
    options=parser.parse_args();binary=options.binary.resolve()
    cases=cases if options.case=='all'else[options.case]
    receipt=dict(result='FAIL',binary_sha256=sha256(binary.read_bytes()).hexdigest(),script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                 adapter_sha256=sha256((ROOT/'event_probe_native_pc.js').read_bytes()).hexdigest(),scope=__doc__,cases={},game_connected=False)
    try:
        for case in cases:receipt['cases'][case]=run(binary,case)
        receipt['result']='PASS_REAL_DLL_SUPPORT_AND_PRODUCTION_SAMPLER'
    except BaseException as error:
        receipt.update(error_type=type(error).__name__,error=str(error));raise
    finally:
        options.receipt.parent.mkdir(parents=True,exist_ok=True)
        options.receipt.write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    print(receipt['result'],options.receipt)
if __name__=='__main__':main()
