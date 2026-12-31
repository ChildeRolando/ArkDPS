"""Exercise the owned probe RPC lifetime with no Frida runtime or device."""
import json
from pathlib import Path
import subprocess


def test_owned_probe_lifetime():
    probe = Path(__file__).with_name('mumu_async') / 'probe.js'
    script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm');
const rpc = {}, live = new Set();
let pins = 0, disposals = 0, answer = '{"error":0}';
let during = () => {}, failAttach = '', failDetach = '', failFlush = false, stale = false;
const lib = {
    name:'libark_owned_probe.so', path:'/org.arkdps.owned.armprobe-test/lib',
    getExportByName(name) { return {name, readByteArray() {return [Number(stale)]}}; }
};
const context = {
    rpc, Frida:{version:'17.26.1'}, ptr: x => x, Memory:{alloc:()=>({})},
    Process:{arch:'arm64',platform:'linux',getModuleByName:()=>lib},
    Script:{pin(){assert.equal(++pins,1)},unpin(){assert.equal(--pins,0)}},
    NativeFunction: function() {
        return () => {
            during();
            return {readUtf8String(){during(); return answer;}};
        };
    },
    CModule: class { dispose(){assert.equal(live.size,0); ++disposals;} },
    Interceptor:{
        attach({name}) {
            if (name === failAttach) throw Error('attach failure');
            assert(!live.has(name));
            live.add(name);
            return {detach() {
                if (name === failDetach) throw Error('detach failure');
                assert(live.delete(name));
            }};
        },
        flush(){if (failFlush) throw Error('flush failure')}
    }
};
vm.runInNewContext(require('node:fs').readFileSync(process.argv[1], 'utf8'), context);
const api = rpc.exports, run = () => api.run(0,1,1,16);
assert.throws(() => api.measure('native',0,1,1,16), /warmup failed/);
assert.equal(live.size,0);
answer = '{"error":0,"published":40}';
const sample = api.measure('native',0,4,1,64);
assert.equal(sample.restored,true);
assert.equal(sample.listeners,5);
assert.equal(sample.result.published,40);
assert.equal(live.size,0);
disposals = 0;
answer = '{"error":0}';
assert.equal(api.select('native'),5);
let checks = 0;
during = () => {
    assert.equal(pins,1);
    for (const op of [run, api.finish, api.dispose, () => api.select('js')])
        assert.throws(op,/busy/);
    assert.equal(live.size,5);
    ++checks;
};
assert.equal(run().error,0);
assert.equal(checks,2);
during = () => {};
answer = '{}';
assert.throws(run,/Invalid owned/);
assert.equal(pins,0);
failDetach = 'mumu_quad';
assert.throws(api.finish,/detach failure/);
assert.deepEqual([...live],['mumu_quad']);
assert.throws(run,/cleanup pending/);
failDetach = '';
failFlush = true;
assert.throws(api.finish,/flush failure/);
failFlush = false;
stale = true;
assert.equal(api.finish(),false);
assert.equal(disposals,0);
assert.throws(run,/cleanup pending/);
stale = false;
assert.equal(api.finish(),true);
assert.equal(disposals,1);

failAttach = 'owned_set';
failDetach = 'owned_apply';
assert.throws(() => api.select('hp'),/attach failure.*detach failure/);
assert.equal(disposals,1);
failAttach = failDetach = '';
assert.equal(api.dispose(),true);
assert.equal(disposals,2);
assert.equal(api.select('hp'),2);
answer = '{"error":3}';
assert.equal(api.run(0,1,5,16).error,3);
assert.equal(api.select('js'),5);
assert.equal(api.select('plain'),0);
assert.equal(api.finish(),true);
assert.equal(pins,0);
assert.equal(disposals,3);
"""
    subprocess.run(['node', '-e', script, str(probe)], check=True, timeout=10)


def test_sealed_imports_match_worker_and_are_resolved_once_before_start(tmp_path):
    import re
    from event_probe import assemble_probe_source
    from mumu.native.build import embed_writer

    writer = assemble_probe_source('mumu')
    embed_writer(tmp_path, writer)
    header = (tmp_path / 'android_writer.h').read_text('utf8').splitlines()[0]
    names = re.findall(r'\{"(\w+)"\}', header)
    assert names and names == sorted(set(re.findall(r'\bil2cpp_\w+', writer.source)))
    bridge = (Path(__file__).resolve().parents[1] / 'mumu/arm64.js').read_text('utf8')
    resolver = bridge[bridge.index('function metadataImports()'):bridge.index('const metadata = metadataImports();')]
    script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm');
const {names, resolver} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
let moduleCalls = 0;
const slots = [], calls = [];
const context = {
  ptr: v => v,
  importName: i => ({isNull: () => i === names.length, readUtf8String: () => names[i]}),
  Process: {pointerSize:8, getModuleByName(key) {
    ++moduleCalls;
    assert.equal(key, 'libil2cpp.so');
    return {findExportByName(name) {calls.push(name);return calls.length === 1 ? null : calls.length;}};
  }},
  Memory: {alloc(bytes) {
    assert.equal(bytes, names.length * 8);
    return {add: offset => ({writePointer: p => {slots[offset / 8] = p;}})};
  }}
};
const resolve = vm.runInNewContext(resolver + '\nmetadataImports', context);
assert.equal(resolve().count, names.length);
assert.deepEqual(calls, names);
assert.deepEqual(slots, names.map((_,i) => i === 0 ? 0 : i+1));
names[0] = 'unrelated';
assert.throws(resolve, /Invalid metadata import/);
names.length = 0;
assert.equal(resolve().count, 0);
assert.equal(moduleCalls, 1);
"""
    subprocess.run(['node', '-e', script], check=True, input=json.dumps(dict(names=names, resolver=resolver)),
                   text=True)
