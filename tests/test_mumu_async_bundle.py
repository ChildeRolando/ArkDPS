"""Run the actual owned C++ scene in isolated, host-free JavaScript globals."""
from copy import deepcopy
import json
import subprocess

import pytest

from atomic_hp import preflight_settlements
from mumu_async import owned_ledger, worker_bundle
from test_mumu_async_ledger import scene


# Only the driver reads stdin. All data, including the input rows, is created
# inside a fresh realm. The sole context hook mirrors global-mode JS_Eval.
_DRIVER = r"""
const vm = require('node:vm'), assert = require('node:assert/strict');
const {code, rows, fault} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const context = vm.createContext(Object.create(null), {codeGeneration:{strings:false, wasm:false}});
const run = source => vm.runInContext(source, context);
let calls = 0, armed = false;
context.__ownedEval = source => {
  const result = run(source);
  if (!armed && context.rpc?.exports?.ackEvents) {
    armed = true;
    const ack = context.rpc.exports.ackEvents;
    context.rpc.exports.ackEvents = through => {
      ++calls;
      if (fault === 'lost') return undefined;
      if (fault === 'wrong') return {acknowledged:through - 1, error:null};
      if (fault === 'error') return {acknowledged:through, error:'denied'};
      return ack(through);
    };
  }
  return result;
};
run(code);
assert(run("['process','require','module','Buffer','read','load'].every(k=>!(k in globalThis))"));
const invoke = () => run('replayOwnedHp(' + JSON.stringify(rows) + ')');
if (fault) {
  assert.throws(invoke);
  assert.equal(calls, fault === 'frame' ? 0 : 1);
} else {
  const result = invoke();
  assert.equal(calls, 1);
  assert.equal(result.ack, run('eventStore.acknowledged'));
  assert.throws(invoke, /fresh VM/);
  process.stdout.write(JSON.stringify(result));
}
"""


def _run(rows, fault=None):
    request = json.dumps(dict(code=worker_bundle.bundle(), rows=rows, fault=fault))
    result = subprocess.run(['node', '-e', _DRIVER], input=request, capture_output=True,
                            encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stderr[-1800:]
    return json.loads(result.stdout) if not fault else None


@pytest.mark.parametrize('frame', [30, 12, 93])
def test_worker_bundle_replays_all_events_and_real_ack(scene, frame):
    rows = deepcopy(scene['records'])
    for row in rows:
        row[7] = frame
    result = _run(rows)
    assert result == owned_ledger._replay(rows)
    assert result['ack'] == result['terminal_sequence'] == 3
    assert result['late_live_reads'] == 0
    assert {event['frame'] for event in result['events']} == {frame}
    assert preflight_settlements(result['events'], 8, 8).hp == {1: 7, 2: 20}
    if frame != 30:
        with pytest.raises(ValueError, match='invalid edge'):
            owned_ledger.validate(dict(scene, records=rows))


@pytest.mark.parametrize('fault', ['lost', 'wrong', 'error', 'frame'])
def test_unproven_prefix_cannot_return_a_receipt(scene, fault):
    rows = deepcopy(scene['records'])
    if fault == 'frame':
        rows[-1][7] += 1
    _run(rows, fault)
