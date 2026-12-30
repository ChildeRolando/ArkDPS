// Local harness dependencies only. The host supplies one fresh global context
// for the worker, its captured field plans and the terminal reader.
const sourcePath = 'event_probe_native_pc.js';
const process = {env: {}, argv: []};
const vm = {
  runInContext(source, context) {
    if (context !== globalThis || typeof source !== 'string') throw Error('invalid owned VM');
    return __ownedEval(source);
  }
};

function assert(ok, message) {
  if (!ok) throw Error(message || 'owned replay assertion failed');
}
assert.equal = (actual, expected, message) => {
  assert(Object.is(actual, expected), message || ('expected ' + expected + ', got ' + actual));
};
// Fixture comparisons only involve plain data and ordered arrays. Preserve
// strict value types and absent properties, including explicit undefined.
assert.deepEqual = function compare(left, right) {
  if (Object.is(left, right)) return;
  assert(left && right && typeof left === 'object' && typeof right === 'object');
  assert(Array.isArray(left) === Array.isArray(right));
  if (Array.isArray(left)) assert.equal(left.length, right.length);
  const keys = Object.keys(left);
  assert.equal(keys.length, Object.keys(right).length);
  for (const key of keys) {
    assert(Object.hasOwn(right, key), 'missing ' + key);
    compare(left[key], right[key]);
  }
};

let used = false;
globalThis.replayOwnedHp = function replayOwnedHp(rows) {
  assert(!used, 'a fresh VM is required for every scene');
  used = true;
  return replay(rows);
};
