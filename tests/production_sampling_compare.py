"""Compare JS publication plans with one production-hp owned replay binary.

Use tests/build_owned_bounded_replay.py --fixture production-hp --build-only
--optimization O2. Pass its --binary, an archived --baseline source directory
and a fresh --output. No game, live callbacks, host request loop or IPC.
"""
from pathlib import Path
import argparse
import hashlib
import json
import statistics
import subprocess

from production_sampling_bundle import ROOT, sampling_bundle


def script(source, member_changes=False):
    setup, split, _ = sampling_bundle(source).partition('const first=sample(31)')
    assert split
    # Setup needs these fixture copies to populate its synthetic world. Do
    # not time extra JS clones on replay. The native compiler is still called.
    for kind in ('Scope', 'Publication'):
        clone = f'c.published{kind}=JSON.parse(JSON.stringify(graph));'
        assert setup.count(clone) == 1
        setup = setup.replace(clone, 'if(!__arkdpsReplayActive())' + clone)
    if member_changes:
        return setup + CHANGES
    return setup + r"""
const times=[],revisions=[];
for(let i=0;i<12;i++)for(const cold of [false,true]){
 const t=__monotonicMs(),row=sample(31+i,{cold});
 times.push(__monotonicMs()-t);
 assertion(row.accepted&&!row.failure&&row.mark.frame===31+i,row.retry_reason);
 revisions.push(f.vm.runInContext('nativeCapturePublicationRevision',f.context));
}
print(JSON.stringify({times,revisions,rows}));
"""


CHANGES = r"""
{
// All writes go to this executable's owned ranges. Each mutation must fail a
// stale warm proof, then succeed on both a fresh capture and the updated plan.
caps.publication_update_version=1;
const times={uid:[],address:[],size:[],warm:[]},retained=[],rejected=[];
const last=f.roleData.at(-1),nameAt=last.add(0x50),refs=f.roles[3][1];
const name=original.readPointer.call(nameAt),other=original.readPointer.call(f.roleData.at(-2).add(0x50));
assertion(!name.equals(other),'identical text needs two distinct owned references');
const put=(address,bits)=>__ownedPut(Number(address.value),BigInt(bits));
const publish=globalThis.__publishCapturePublication;
let latest=null;
globalThis.__publishCapturePublication=f.context.__publishCapturePublication=graph=>{
 retained.push(graph.chunks.filter(c=>c===null).length);
 publish(graph);latest=graph;
};
let frame=31;
for(let i=0;i<3;i++)for(const mode of ['uid','address','size'])for(const changed of [true,false]){
 const count=changed?(i===1?5:9):10;
 if(mode==='uid')put(last.add(0x6c),changed?555:194);
 if(mode==='address')put(nameAt,(changed?other:name).value);
 if(mode==='size')put(refs.add(0x18),1n<<32n|BigInt(count)); // size and unchanged version
 const previous=rows.at(-1),stale=sample(frame++);
 assertion(!stale.accepted&&!stale.failure&&stale.retry_reason==='sampling_projection_not_ready','stale member accepted');
 if(previous)assertion(stale.token===previous.token&&stale.completed_request===previous.request,'failed proof published');
 for(const cold of [true,false]){
  const start=__monotonicMs(),row=sample(frame++,{cold}),elapsed=__monotonicMs()-start;
  assertion(row.accepted&&!row.failure&&row.mark.frame===frame-1,row.retry_reason);
  const members=row.mark.native_autochess_context.memberships;
  assertion.equal(members.length,mode==='size'?31+count:41);
  assertion.equal(members.some(m=>m.data_uid===555),mode==='uid'&&changed);
  if(retained.length>1)times[cold?mode:'warm'].push(elapsed);
 }
}
if(latest.reuse_revision){
 // A failed patch must leave the previous graph serving warm proofs.
 const invalid=(label,mutate)=>{
  const copy=JSON.parse(JSON.stringify(latest));
  copy.reuse_revision=latest.revision;copy.revision++;
  mutate(copy);
  try{__ownedGraphPublish(true,copy);}catch(_){rejected.push(label);return;}
  throw Error('bad incremental graph accepted: '+label);
 };
 invalid('stale',g=>g.reuse_revision--);
 invalid('epoch',g=>g.mode_epoch++);
 invalid('missing',g=>g.chunks.push(null));
 invalid('empty',g=>g.chunks.fill(null));
 invalid('role',g=>g.chunks.find(Boolean).fields[0].role='wrong');
 invalid('guard',g=>g.chunks.find(Boolean).fields[0].guard_side='after');
 invalid('capacity',g=>g.guard_count=3073);
 invalid('truncated',g=>g.chunks.pop());
 invalid('tail',g=>g.guard_count--);
}
assertion(sample(frame++).accepted,'last valid graph must remain installed');
// Change a member in a retained block. The original bytes cannot be reused.
put(f.roleData[3].add(0x6c),777);
const old=sample(frame++);
assertion(!old.accepted&&!old.failure&&old.retry_reason==='sampling_projection_not_ready','retained block not verified');
delete caps.publication_update_version;
assertion(sample(frame++,{cold:true}).accepted,'legacy compiler recovery');
assertion.equal(retained.at(-1),0,'legacy compiler needs a complete graph');
assertion(sample(frame++).accepted,'restored warm plan');
print(JSON.stringify({times,retained,rows,rejected}));
}
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--source-root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--member-changes', action='store_true', help='exercise incremental updates and cold/warm fences')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    binary_hash = digest(args.binary.read_bytes())
    assert binary_hash == json.loads((args.binary.parent / 'build-receipt.json').read_bytes())['binary_sha256']
    paths, times = {}, {}
    for name, root in [('baseline', args.baseline), ('candidate', args.source_root)]:
        paths[name] = args.output / (name + '.js')
        paths[name].write_text(script(root, args.member_changes), encoding='utf8')
        groups = ('uid', 'address', 'size', 'warm') if args.member_changes else ('cold', 'warm')
        times[name] = {group: [] for group in groups}
    expected = None
    for trial in range(3):
        for name in reversed(paths) if trial % 2 else paths:
            raw = subprocess.check_output([str(args.binary.resolve()), str(paths[name])], timeout=60)
            (args.output / f'{name}-{trial}.json').write_bytes(raw)
            result = json.loads(raw)
            # Include every mark, token, request, read count and watermark.
            rows = json.dumps(result['rows'], separators=(',', ':'))
            if expected is None:
                expected = rows
            assert expected == rows
            if args.member_changes:
                assert len(result['rows']) == 58 and len(result['retained']) == 19
                if name == 'candidate':
                    assert all(result['retained'][1:-1]) and len(result['rejected']) == 9
                for group in groups:
                    times[name][group].extend(result['times'][group])
                continue
            assert len(result['times']) == len(result['rows']) == len(result['revisions']) == 24
            if name == 'candidate':
                assert len(set(result['revisions'][1:])) == 1
            # Omit initial warm setup and first cold installation.
            times[name]['warm'].extend(result['times'][2::2])
            times[name]['cold'].extend(result['times'][3::2])
    receipt = dict(binary_sha256=binary_hash, rows_sha256=digest(expected.encode()),
                   bundle_sha256={k: digest(v.read_bytes()) for k, v in paths.items()},
                   median_ms={k: {group: statistics.median(v) for group, v in samples.items()}
                              for k, samples in times.items()}, samples_ms=times)
    (args.output / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf8')
    print(receipt['median_ms'])


if __name__ == '__main__':
    main()
