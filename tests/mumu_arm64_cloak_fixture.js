'use strict';
// Runs the worker bridge's startup against a mocked Frida environment and
// checks that the two native worker threads are registered in Gum.Cloak
// before the native gate is released and before any poll is scheduled.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(process.argv[2], 'utf8');
const events = [];
const cloaked = [];
let releaseCalls = 0;

class Ptr {
    constructor(name, value) { this.name = name || null; this.value = value; }
    isNull() { return this.name === null; }
    equals(other) { return !!other && this.name === other.name; }
    readUtf8String() { return this.value; }
    readU32() { return this.value; }
    add() { throw new Error('unused'); }
}

class Mem {
    constructor(size) { this.values = new Array(size / 4).fill(0); }
    add(offset) {
        const index = offset / 4, values = this.values;
        return { readU32: () => values[index] };
    }
}

const workerTids = [501, 502];
let takeCalls = 0;
const context = {
    Frida: { version: '17.26.1' },
    Process: {
        arch: 'arm64', platform: 'linux', pointerSize: 8, id: 77,
        getModuleByName(name) {
            assert.equal(name, 'libdl.so');
            return { getExportByName: exportName => new Ptr(exportName) };
        },
    },
    captureConfig: { pid: 77, writer: 'writer-hash' },
    capturePath: '/data/local/tmp/arkdps-c8-0123456789abcdef0123456789abcdef/libarkdps_events.so',
    captureDigest: 'digest',
    Checksum: { compute: () => 'digest' },
    File: { readAllBytes: () => [] },
    Memory: {
        alloc: size => new Mem(size),
        allocUtf8String: text => new Ptr('str', text),
    },
    ptr: value => new Ptr('ptr', value),
    CModule: class {
        constructor() { this.incoming = new Ptr('incoming'); this.outgoing = new Ptr('outgoing'); }
    },
    Script: { bindWeak() {} },
    rpc: { exports: {} },
    Cloak: { addThread(tid) { cloaked.push(tid); events.push('add:' + tid); } },
    setImmediate(callback) { events.push('scheduled'); context.poll = callback; },
    recv() {},
    send() {},
    NativeFunction: function (pointer) {
        const name = pointer.name;
        return (...args) => {
            switch (name) {
            case 'dlopen': return new Ptr('worker');
            case 'dlsym': return new Ptr(args[1].readUtf8String());
            case 'ArkDpsAndroidImportName': return new Ptr(null);
            case 'ArkDpsAndroidStartBound': events.push('start'); return 1;
            case 'ArkDpsAndroidCloakBegin': events.push('begin'); return undefined;
            case 'ArkDpsAndroidWorkerThreads': events.push('count'); return workerTids.length;
            case 'ArkDpsAndroidTakeThreads': {
                takeCalls += 1;
                const buffer = args[0];
                for (let i = 0; i < workerTids.length; ++i) buffer.values[i] = workerTids[i];
                events.push('take');
                return workerTids.length;
            }
            case 'ArkDpsAndroidReleaseThreads': releaseCalls += 1; events.push('release'); return undefined;
            default: throw new Error('unexpected call ' + name);
            }
        };
    },
};
vm.runInNewContext(source, context);
assert.deepEqual(cloaked, [501, 502]);
assert.equal(releaseCalls, 1);
assert.equal(takeCalls, 1);
assert.deepEqual(events, ['begin', 'start', 'count', 'take', 'add:501', 'add:502', 'release', 'scheduled']);
assert.equal(typeof context.poll, 'function');
process.stdout.write('ok\n');
