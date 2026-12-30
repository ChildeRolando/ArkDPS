"""Retired shield helper + current C++ capture/QuickJS owned primitives; no game."""
from pathlib import Path
from hashlib import sha256
import json
import argparse
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);parser.add_argument('--legacy-source',type=Path)
parser.add_argument('--stage',type=Path,help='Pinned patched QuickJS stage from the current native build')
args=parser.parse_args();OUT=args.output.resolve();OUT.mkdir(parents=True,exist_ok=True)
native=ROOT/'native_pc/native_event_runtime'
if args.stage:
    stage=args.stage.resolve()
else:
    import sys
    sys.path.insert(0, str(ROOT))
    from native_ledger_quickjs import native_ledger_stage
    stage=native_ledger_stage(OUT)
assert sha256((stage/'json.hpp').read_bytes()).hexdigest()=='9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6'
# The retired full-shield observer is a test input, never part of the PC package.
# Keep its actual source and digest with the receipt alongside the current C++.
runtime_path=OUT/'archived_runtime.js'
runtime_path.write_bytes(subprocess.check_output(['node', '-e',
    "process.stdout.write(require('./tests/legacy_probe_inputs').archivedProbe('event_probe_runtime.js'))"], cwd=ROOT))
runtime=runtime_path.read_text(encoding='utf-8')
def extract(start,end):return runtime[runtime.index(start):runtime.index(end,runtime.index(start))]
helper=extract('function atomicShieldChainReentry(', 'function atomicShieldChainReentryEqual(')
bulk=extract('function atomicShieldChainBytes(', 'function atomicShieldCaptureReject(')
prelude=r'''
let reads=0,scalars=0;
function scalar(address,kind){scalars++;const value=__nativeOwnedScalar('body',0,-1,address,kind);if(value===undefined)throw Error('owned scalar missing');return value;}
class Pointer{
 constructor(value){this.value=Number(value);}add(offset){return new Pointer(this.value+offset);}
 isNull(){return this.value===0;}equals(other){return this.value===other.value;}
 readPointer(){return new Pointer(scalar(this.value,4));}readS32(){return scalar(this.value,3);}readU8(){return scalar(this.value,0);}
 readByteArray(size){reads++;const bytes=__nativeOwnedRead('body',0,-1,this.value,size);if(bytes===undefined)throw Error('owned bytes missing');return bytes;}
}
const atomicShieldTotalMethods={classes:{Buff:new Pointer(0x10000)}};
function atomicShieldScalarReject(){throw Error('Unexpected authority rejection');}
function atomicShieldWitnessAlias(){throw Error('Unexpected witness alias');}
function atomicShieldTotalReject(){throw Error('Unexpected total rejection');}
let atomicShieldLeafByteArrayAvailable=false;
'''
bench=r'''
const result=[],expected=Array.from({length:112},(_,i)=>i%5),buff=new Pointer(0x10400),group=__nativeOwnedGroupStatus('body',0);
if((group&65535)!==5||((group>>>16)&255)!==0)throw Error('invalid owned group');
let control;
for(const optimized of MODES){atomicShieldLeafByteArrayAvailable=optimized;for(let i=0;i<500;i++)atomicShieldChainReentry(buff,10);}
for(let trial=0;trial<3;trial++)for(const optimized of MODES){
 atomicShieldLeafByteArrayAvailable=optimized;scalars=reads=0;
 const start=__clockMs(),count=3000;let value;
 for(let i=0;i<count;i++)value=atomicShieldChainReentry(buff,10);
 const elapsed=__clockMs()-start,text=JSON.stringify(value);
 if(JSON.stringify(value.limits.bytes)!==JSON.stringify(expected)||JSON.stringify(value.depths.bytes)!==JSON.stringify(expected))throw Error('lost bytes');
 if(control===undefined)control=text;else if(control!==text)throw Error('changed full helper result');
 if(__nativeOwnedStatus()!==0||__nativeOwnedGroupStatus('body',0)!==group)throw Error('owned group changed or read failed');
 result.push({trial,optimized,count,warmup_per_mode:500,elapsed_ms:elapsed,scalar_calls:scalars,bytes_calls:reads,native_calls:scalars+reads,segments:capturedSegments,owned_status:0,group_unchanged:true});
}
print(JSON.stringify({result,full_helper_result:control}));
'''
objects=[stage/f'object-{i}.o'for i in range(5)]
sources={**({'old':args.legacy_source.resolve()}if args.legacy_source else{}),'new':native/'native_capture.cpp'}
reports={};commands={};inputs=[Path(__file__),ROOT/'tests/shield_reentry_quickjs.cpp',runtime_path,stage/'json.hpp',*objects,*(stage/'quickjs-headers').glob('*.h'),*native.glob('*.h')]
for name,capture in sources.items():
    script=OUT/f'{name}.js';script.write_text(prelude+bulk+helper+bench.replace('MODES','[false]'if name=='old'else'[false,true]'),encoding='utf-8')
    binary=OUT/f'{name}.exe'
    command=[shutil.which('g++'),'-std=c++17','-static','-O2','-Wall','-Wextra','-Werror','-Wl,--stack,16777216',
      '-I',str(native),'-I',str(stage),'-isystem',str(stage/'quickjs-headers'),str(ROOT/'tests/shield_reentry_quickjs.cpp'),str(capture),*[str(p)for p in objects],'-o',str(binary)]
    built=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=75);(OUT/f'{name}-build.log').write_text(built.stdout+built.stderr,encoding='utf-8')
    assert built.returncode==0,built.stdout+built.stderr
    run=subprocess.run([str(binary),str(script)],capture_output=True,text=True,timeout=45)
    assert run.returncode==0,(run.returncode,run.stdout,run.stderr)
    reports[name]=json.loads(run.stdout);commands[name]=command;inputs.extend([capture,script])
if'old'in reports:assert reports['old']['full_helper_result']==reports['new']['full_helper_result']
report=dict(scope=__doc__,game_opened=False,commands=commands,inputs_sha256={str(p.relative_to(ROOT)if p.is_relative_to(ROOT)else p):sha256(p.read_bytes()).hexdigest()for p in inputs},reports=reports)
(OUT/'receipt.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
for name,r in reports.items():
    for x in r['result']:print(name,x)
