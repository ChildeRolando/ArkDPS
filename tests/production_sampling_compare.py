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


def script(source):
    setup, split, _ = sampling_bundle(source).partition('const first=sample(31)')
    assert split
    # Setup needs these fixture copies to populate its synthetic world. Do
    # not time extra JS clones on replay. The native compiler is still called.
    for kind in ('Scope', 'Publication'):
        clone = f'c.published{kind}=JSON.parse(JSON.stringify(graph));'
        assert setup.count(clone) == 1
        setup = setup.replace(clone, 'if(!__arkdpsReplayActive())' + clone)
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--source-root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    binary_hash = digest(args.binary.read_bytes())
    assert binary_hash == json.loads((args.binary.parent / 'build-receipt.json').read_bytes())['binary_sha256']
    paths, times = {}, {}
    for name, root in [('baseline', args.baseline), ('candidate', args.source_root)]:
        paths[name] = args.output / (name + '.js')
        paths[name].write_text(script(root), encoding='utf8')
        times[name] = {'cold': [], 'warm': []}
    expected = None
    for trial in range(3):
        for name in reversed(paths) if trial % 2 else paths:
            raw = subprocess.check_output([str(args.binary.resolve()), str(paths[name])], timeout=60)
            (args.output / f'{name}-{trial}.json').write_bytes(raw)
            result = json.loads(raw)
            assert len(result['times']) == len(result['rows']) == len(result['revisions']) == 24
            # Include every mark, token, request, read count and watermark.
            rows = json.dumps(result['rows'], separators=(',', ':'))
            if expected is None:
                expected = rows
            assert expected == rows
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
