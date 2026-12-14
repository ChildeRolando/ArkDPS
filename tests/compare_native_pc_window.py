"""Time guarded PC samples against independent, synthetic inputs only.

Run this driver from the repository root. --baseline points to another
checkout (or a git archive of native_pc/, acceptance/ and tests/).
"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time
from types import SimpleNamespace


def measure(source, count):
    sys.path[:0] = [str(source), str(source / 'tests')]
    import pytest
    import test_native_pc_battle_probe as battle
    import test_probe_native_pc_flow as flow
    from native_pc import probe_native_pc_flow as schema

    mem, _, fields = flow.fixture.__wrapped__(SimpleNamespace())
    with pytest.MonkeyPatch.context() as patch:
        root, api, _ = battle.runtime.__wrapped__(patch, Path('synthetic-only'))
        api.memory.update(mem.memory)
        slot = api.base + battle.battle.CLASS_DEFINITION_TABLE_RVA
        api.put(slot, '<Q', fields['table'])
        pages = {}
        for offset, value in api.memory.items():
            key = offset >> 12
            if key not in pages:
                pages[key] = bytearray(4096)
            pages[key][offset & 4095] = value
        # Exclude synthetic per-byte dictionary overhead. No OS calls.
        def read(_handle, address, size):
            start = address & 4095
            assert start + size <= 4096
            return bytes(pages[address >> 12][start:start + size])

        api.read = read
        context = () if not hasattr(schema, 'FlowPlan') else (schema.FlowPlan(),)

        def capture(reader, current):
            return schema.capture_game_flow(reader, current, *context)

        scene = fields['object'] + 0x20
        output = {}
        with battle.battle.NativePcBattleProbe(root, api) as probe:
            for scenario in ('core', 'stable', 'changing'):
                callback = None if scenario == 'core' else capture
                durations = []
                digest = hashlib.sha256()
                for i in range(count + 24):
                    active = i % 2 if scenario == 'changing' else 1
                    pages[scene >> 12][scene & 4095] = active
                    start = time.perf_counter_ns()
                    report = probe.sample(extra_reader=callback)
                    elapsed = time.perf_counter_ns() - start
                    assert report['status'] == 'sample_available', report
                    sample = report['sample']
                    if callback:
                        assert sample['game_flow']['transiting'] == bool(active)
                    if i >= 24:
                        durations.append(elapsed)
                        digest.update(json.dumps(sample, sort_keys=True).encode())
                output[scenario] = dict(median_us=statistics.median(durations) / 1000,
                                        calls=probe.reader.calls, size=probe.reader.bytes_requested,
                                        digest=digest.hexdigest())
        return output


def main():
    args = argparse.ArgumentParser()
    args.add_argument('--source', type=Path)
    args.add_argument('--baseline', type=Path)
    args.add_argument('--count', type=int, default=400)
    args.add_argument('--output', type=Path)
    options = args.parse_args()
    if options.source:
        print(json.dumps(measure(options.source.resolve(), options.count)))
        return
    if not options.baseline or not options.output or options.count < 1:
        args.error('a baseline, a new output path and a positive count are required')
    sources = dict(base=options.baseline, candidate=Path(__file__).resolve().parents[1])
    trials = {name: [] for name in sources}
    for index in range(5):
        for name in reversed(sources) if index % 2 else sources:
            command = [sys.executable, '-B', __file__, '--source', str(sources[name]),
                       '--count', str(options.count)]
            trials[name].append(json.loads(subprocess.check_output(command)))
    summary = {}
    for scenario in trials['base'][0]:
        reference = trials['base'][0][scenario]
        summary[scenario] = {}
        for name, runs in trials.items():
            assert all(run[scenario]['digest'] == reference['digest'] and
                       run[scenario]['size'] == reference['size'] and
                       run[scenario]['calls'] <= reference['calls'] for run in runs)
            summary[scenario][name] = dict(
                median_us=statistics.median(run[scenario]['median_us'] for run in runs),
                calls=runs[0][scenario]['calls'], size=reference['size'])
    with options.output.open('x', encoding='utf8') as out:
        json.dump(dict(summary=summary, trials=trials, count=options.count, game_connected=False),
                  out, indent=2)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
