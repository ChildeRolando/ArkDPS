'use strict';
// A sealed provider supplies the same owned source to the scalar and packet
// paths. A caught business error must not certify or publish a broken edge.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const read = path => fs.readFileSync(path, 'utf8');
const bridge = read('native_pc/native_event_runtime/bridge.js');
const cold = read('native_pc/native_event_runtime/cold_plan.js');
const runtime = read('event_probe_runtime.js'), adapter = read('event_probe_native_pc.js');
function section(source, start, end) {
 const first = source.indexOf(start), last = source.indexOf(end, first);
 assert(first >= 0 && last > first, start);
 return source.slice(first, last);
}
const probe = [
 "const probeAdapter={moduleName:'GameAssembly.dll',",
 section(adapter, ' captureAuthorityRead(role,read){', ' captureTraceRead(role,read){'),
 section(adapter, ' captureClassLineage(klass){', ' captureImmutableMetadata(address,size){'),
 '};',
 section(runtime, 'const traceHpContext=', 'const traceNestedParent='),
 section(runtime, 'function immutableClassParent(', 'function captureInvocationRead('),
 section(runtime, 'let atomicSourceReferenceClasses=', 'function atomicUseSourceReference('),
].join('\n');

function exercise() {
 const {fault,leave,legacy,noGroup} = options;
 const klass = fault === 'unknown' ? 0x6018n : fault === 'foreign' ? 0x7000n : 0x6008n;
 atomicSourceReferenceClasses = {Modifier: ptr(0x1000), Entity: ptr(0x6000)};
 __arkdpsSealClassHierarchy(new Map([['0x6000','0x0'], ['0x6008','0x6000'], ['0x7000','0x0']]));
 const hit = options.hit === true, packet = new ArrayBuffer(hit ? 48 : 40), view = new DataView(packet);
 view.setUint32(0, fault === 'version' ? (hit ? 1 : 2) : (hit ? 2 : 1), true);
 view.setUint32(4, fault === 'zero_uid' ? 0 : 301, true);
 view.setBigUint64(8, fault === 'null_source' ? 0n : 0x5000n, true);
 view.setBigUint64(16, fault === 'null_class' ? 0n : klass, true);
 view.setBigUint64(24, fault === 'null_native' ? 0n : 0x8000n, true);
 view.setUint32(32, fault === 'uid' ? 302 : fault === 'zero_uid' ? 0 : 301, true);
 view.setUint32(36, fault === 'reserved' ? (hit ? 2 : 1) : hit && fault !== 'missing' && fault !== 'extra' ? 1 : 0, true);
 if (hit) view.setBigInt64(40, BigInt(options.bits ?? '0'), true);
 const values = new Map([[0x10b8,0x2000n], [0x20e8,0n], [0x4000,0x5000n], [0x4008,301],
                         [0x5000,klass], [0x5018,301], [0x5010,0x8000n]]);
 let packets = 0, scalars = 0, published = 0, caught = false, value = null;
 const provider = Object.assign(Object.create(null), {
  version: 1, __nativeOwnedNumericAddress: true, __nativeOwnedLease: ticket => ticket === '17',
  __nativeOwnedStatus: () => 0, __nativeOwnedPoint: () => 1 << 24,
  __nativeOwnedRead() { throw Error('unexpected byte read'); },
  __nativeOwnedScalar(role, checkpoint, field, address) {
   scalars++;
   if (checkpoint !== 0 || field !== -1 ||
       role !== (address < 0x4000 ? 'total.source_getter' : 'total.source_reference')) throw Error('wrong role');
   return values.get(address);
  },
 });
 if (!noGroup) provider.__nativeOwnedGroupStatus = () => (1 << 24) | 1;
 if (!legacy) provider.__nativeOwnedSourceReference = (modifier, ownerClass, includeHit) => {
  if (includeHit !== (hit ? true : undefined)) throw Error('wrong field request');
  packets++;
  if (modifier !== 0x4000 || ownerClass !== 0x1000) throw Error('wrong source root');
  if (fault === 'miss') return null;
  if (fault === 'short') return packet.slice(0, 39);
  if (fault === 'type') return view;
  // Passes instanceof, but its byteLength getter has no backing buffer.
  if (fault === 'prototype') return Object.create(ArrayBuffer.prototype);
  return packet;
 };
 Object.defineProperty(globalThis, '__nativeOwnedProvider', {value: Object.freeze(provider)});
 const header = new ArrayBuffer(176), words = new DataView(header), args = new ArrayBuffer(16);
 words.setBigUint64(0, 17n, true);
 words.setBigUint64(8, 7n, true);
 words.setBigUint64(18*8, leave ? 1n : 0n, true);
 words.setBigUint64(19*8, leave ? 1n : 0n, true);
 new DataView(args).setBigUint64(8, 0x4000n, true);
 const decodeError = Error('test decode exception');
 function callback(argument) {
  const modifier = leave ? this.mod : argument[1];
  const original = DataView.prototype.getBigUint64;
  if (fault === 'decode') DataView.prototype.getBigUint64 = function() { throw decodeError; };
  try {
   value = __arkdpsReplayPoint('body', () => atomicReadSourceReference(modifier, hit));
  } catch (error) {
   caught = true; // Model the callback's best-effort source read.
  } finally {
   DataView.prototype.getBigUint64 = original;
  }
 }
 const reply = __arkdpsReplayDispatch(header, callback, {mod: ptr(0x4000)}, leave ? 0n : args,
                                      3, () => ++published, 0n);
 return {accepted: reply[2], structural: reply[7] === true, role: reply[4]?.role,
         caught, packets, scalars, published,
         ...(hit && value ? {accumulator: value.hitAccumulator === null ? null : String(value.hitAccumulator)} : {}),
         result: value && [value.status, value.check, value.candidate?.toString(), value.cached,
                           value.klass?.toString(), value.fresh, value.nativeObject?.toString()]};
}

function run(leave, options = {}) {
 const context = vm.createContext({options: {leave, ...options}, __pid: () => 1, __nativeActive: () => 0,
  __nativeReplayHealthy: () => true, arkdpsAtomicHpMain: true, arkdpsAtomicNominalResult: true,
  arkdpsNativeAsyncCapture: true, arkdpsAtomicHitEvidence: options.hit === true, arkdpsAtomicShieldTotal: !!options.total, arkdpsTraceHpContext: !!options.trace});
 for (const script of [bridge, cold, probe]) vm.runInContext(script, context);
 return JSON.parse(JSON.stringify(vm.runInContext('(' + exercise.toString() + ')()', context)));
}

for (const leave of [false, true]) {
 const scalar = run(leave, {legacy: true}), fast = run(leave);
 assert(scalar.accepted && !scalar.caught && scalar.scalars === 7);
 assert.deepEqual(scalar.result, ['valid','valid','0x5000',301,'0x6008',301,'0x8000']);
 assert.deepEqual(fast, {...scalar, packets: 1, scalars: 0});
 assert.equal(fast.published, Number(leave));
 assert.deepEqual(run(leave, {trace: true}), scalar);
 // The retired total-shield flag cannot change a PC capture path.
 assert.deepEqual(run(leave, {total: true}), fast);
 assert.deepEqual(run(leave, {fault: 'miss'}), {...scalar, packets: 1});
 for (const bits of ['0', '-1', '42949672960', '9223372036854775807', '-9223372036854775808']) {
  assert.deepEqual(run(leave, {hit:true, bits}), {...fast, accumulator:bits});
 }
 assert.deepEqual(run(leave, {hit:true, fault:'missing'}), {...fast, accumulator:null});
 for (const fault of ['type','prototype','short','version','reserved','extra','uid','zero_uid','null_source','null_class','null_native','decode']) {
  const r = run(leave, {hit:true, fault, bits:'42949672960'});
  assert(r.caught && r.structural && !r.accepted && !r.published && r.packets === 1 && !r.scalars, fault);
 }
 const missing = run(leave, {noGroup: true});
 assert.deepEqual(missing, run(leave, {noGroup: true, legacy: true}));
 assert(!missing.accepted && missing.structural && missing.packets === 0);
 const unknown = run(leave, {fault: 'unknown'});
 assert(!unknown.accepted && unknown.structural && unknown.role === 'total.source_reference');
 assert.equal(unknown.role, run(leave, {fault: 'unknown', legacy: true}).role);
 const foreign = run(leave, {fault: 'foreign'});
 assert(foreign.accepted && foreign.result[1] === 'lineage_unavailable');
 assert.deepEqual(foreign.result, run(leave, {fault: 'foreign', legacy: true}).result);
 for (const fault of ['type','prototype','short','version','reserved','uid','zero_uid','null_source','null_class','null_native','decode']) {
  const r = run(leave, {fault});
  assert(r.caught && r.structural && !r.accepted && !r.published && r.packets === 1 && !r.scalars, fault);
  if (fault === 'decode') assert.equal(r.role, 'total.source_reference');
 }
}
console.log('PASS_SOURCE_REFERENCE_PACKET');
