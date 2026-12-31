"""Run the unmodified PC store and journal against owned arithmetic edges only."""
import json
from pathlib import Path
import subprocess

from mumu_async.oracle import validate
from test_mumu_async_oracle import batch


ROOT = Path(__file__).resolve().parents[1]
DRIVER = r"""
const fs = require('node:fs'), vm = require('node:vm');
const files = ['event_probe_store.js', 'native_pc/native_event_runtime/publication.js',
               'tests/mumu_async/journal.js'];
const context = vm.createContext({});
vm.runInContext(files.map(p => fs.readFileSync(p, 'utf8')).join('\n'), context);
const reports = JSON.parse(fs.readFileSync(0, 'utf8')).map(rows => {
    const original = JSON.stringify(rows);
    let result;
    try { result = context.verifyOwnedJournal(rows); }
    catch (e) { result = {error: e.message}; }
    if (JSON.stringify(rows) !== original) throw Error('journal modified source edges');
    return result;
});
process.stdout.write(JSON.stringify(reports));
"""


def run_batches(rows):
    result = subprocess.run(['node', '-e', DRIVER], input=json.dumps(rows),
                            text=True, encoding='utf-8', capture_output=True, cwd=ROOT, timeout=30, check=True)
    return json.loads(result.stdout)


def test_owned_prefix_ack_and_terminal_are_scoped_to_each_batch():
    # Reuse the same JavaScript context. Each independent owned run begins at
    # ticket 1, including one iteration with a split inside that iteration.
    batches = [batch(0, 1), batch(17, 3), batch(0xffffffff, 512), batch(17, 3)]
    reports = run_batches([data[0] for data in batches])
    assert len(reports) == len(batches)
    for data, report in zip(batches, reports):
        info = validate(*data)
        rows, first, count, total = data
        prefix = next(row[0] for row in rows if row[0] >= len(rows) / 2 and row[2] == row[5] == 1)
        assert report == dict(domain='owned_arithmetic', first=first, calls=info['calls'],
                              records=info['records'], total=total, prefix=prefix,
                              repeated_read=True, unserved_ack_rejected=True, old_prefix_retired=True,
                              terminal_verified=True, acknowledged=info['last_ticket'], retained_bytes=0)
        assert 0 < prefix < 10 * count


def test_refuse_empty_incomplete_and_out_of_budget_batches():
    rows = batch(17, 2)[0]
    invalid = [None, {}, [], rows[:-1], rows[1:], rows + [rows[-1]], batch(0, 513)[0]]
    assert run_batches(invalid) == [{'error': 'owned arithmetic journal: invalid batch size'}] * len(invalid)


def test_refuse_bad_edges_even_after_an_otherwise_publishable_prefix():
    rows = batch(11, 2)[0]
    invalid, expected = [], []
    for index in range(10, len(rows)):
        for field in range(len(rows[index])):
            changed = [row.copy() for row in rows]
            changed[index][field] += 1
            invalid.append(changed)
            expected.append({'error': f'owned arithmetic journal: invalid edge {index + 1}'})
    # Contiguous tickets alone do not prove that the nested leaves are closed.
    changed = [row.copy() for row in rows]
    changed[-1][1:], changed[-2][1:] = changed[-2][1:], changed[-1][1:]
    invalid.append(changed)
    expected.append({'error': 'owned arithmetic journal: invalid edge 19'})
    assert run_batches(invalid) == expected
