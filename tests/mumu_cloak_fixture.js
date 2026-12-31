'use strict';
// Exercises mumu/cloak.js orchestration against a mocked Frida runtime. The C
// filter itself is only linked by TCC inside the agent; this verifies the JS
// wiring, the registry-based decision rule and the absence of name matching.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(process.argv[2], 'utf8');

class MemView {
    constructor(bytes, offset = 0) { this.bytes = bytes; this.offset = offset; }
    add(n) { return new MemView(this.bytes, this.offset + n); }
    readU16() { return this.bytes[this.offset] | (this.bytes[this.offset + 1] << 8); }
    readU32() {
        const b = this.bytes, o = this.offset;
        return (b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)) >>> 0;
    }
    writeU32(value, offset = 0) {
        const b = this.bytes, o = this.offset + offset, v = value >>> 0;
        b[o] = v & 0xff; b[o + 1] = (v >>> 8) & 0xff; b[o + 2] = (v >>> 16) & 0xff; b[o + 3] = (v >>> 24) & 0xff;
    }
    readCString() {
        let out = '';
        for (let i = this.offset; i < this.bytes.length && this.bytes[i] !== 0; i++) out += String.fromCharCode(this.bytes[i]);
        return out;
    }
}

class Ptr {
    constructor(name) { this.name = name || null; }
    isNull() { return this.name === null; }
    equals(other) { return !!other && this.name === other.name; }
    toString() { return this.name === null ? '0x0' : this.name; }
}

function dirents(buffer, names) {
    const b = buffer.bytes;
    let offset = 0;
    for (const name of names) {
        const raw = Buffer.from(name + '\0');
        assert(19 + raw.length <= 512);
        const reclen = Math.ceil((19 + raw.length) / 8) * 8;
        b[offset + 16] = reclen & 0xff;
        b[offset + 17] = (reclen >>> 8) & 0xff;
        for (let i = 0; i < raw.length; i++) b[offset + 19 + i] = raw[i];
        offset += reclen;
    }
    const total = offset;
    for (let i = total; i < b.length; i++) b[i] = 0;
    return total;
}

function evaluate(options) {
    const cloaked = new Set(options.cloaked || []);
    const raw = options.raw || ['.', '..'];
    const listed = options.listed || ['.', '..'];
    const attached = [], modules = [], callbacks = [];
    let flushed = 0, openatResult = options.openatResult === undefined ? 42 : options.openatResult;
    const aliases = {
        opendir: new Ptr('opendir'), closedir: new Ptr('closedir'),
        readdir: new Ptr('readdir'),
        readdir64: options.readdir64Distinct ? new Ptr('readdir64') : new Ptr('readdir'),
        readdir_r: options.readdirRMissing ? new Ptr(null) : new Ptr('readdir_r'),
        readdir64_r: options.readdir64RDistinct ? new Ptr('readdir64_r') : new Ptr('readdir_r'),
        openat: new Ptr('openat'), close: new Ptr('close'), syscall: new Ptr('syscall'),
    };
    const dirs = {
        '/proc/self/task': (options.listed || ['.', '..']).slice(),
    };
    let rawServed = false;
    function makeDir(entries) {
        let index = 0;
        return {
            isNull: () => false,
            next() {
                if (index >= entries.length) return { isNull: () => true, add: () => ({ readCString: () => '' }) };
                const name = entries[index++];
                return { isNull: () => false, add: () => ({ readCString: () => name }) };
            },
        };
    }
    const libc = {
        getExportByName(name) { assert(aliases[name], 'unexpected libc export ' + name); return aliases[name]; },
        findExportByName(name) { return aliases[name] === undefined ? new Ptr(null) : aliases[name]; },
    };
    const context = {
        rpc: {},
        Process: {
            id: options.pid || 123, arch: 'arm64', platform: 'linux', pointerSize: 8,
            getModuleByName(name) { assert.equal(name, 'libc.so'); return libc; },
        },
        Memory: {
            alloc(size) { return new MemView(new Uint8Array(size)); },
            allocUtf8String(text) { return { __path: text, readUtf8String: () => text }; },
        },
        Cloak: { hasThread: tid => cloaked.has(tid >>> 0) },
        NativeCallback: function (fn, result, args) {
            callbacks.push({ fn, result, args });
            return new Ptr('callback:' + (callbacks.length - 1));
        },
        NativeFunction: function (pointer, result, args) {
            return (...callArgs) => {
                switch (pointer.name) {
                case 'opendir': {
                    const entries = dirs[callArgs[0].__path];
                    return entries ? makeDir(entries) : new Ptr(null);
                }
                case 'readdir': return callArgs[0].next();
                case 'closedir': return 0;
                case 'openat': return openatResult;
                case 'close': return 0;
                case 'syscall': {
                    assert.equal(callArgs[0], 61);
                    if (rawServed) return 0;
                    rawServed = true;
                    return dirents(callArgs[2], raw);
                }
                default: throw new Error('unexpected import ' + pointer.name);
                }
            };
        },
        CModule: class {
            constructor(code, imports) {
                this.source = code;
                this.imports = imports;
                modules.push(this);
                for (const match of code.matchAll(/void\s+(\w+)\s*\(GumInvocationContext/g))
                    this[match[1]] = new Ptr(match[1]);
            }
        },
        Interceptor: {
            attach(pointer, callbacksObject) {
                attached.push({ name: pointer.name, callbacks: callbacksObject });
                return { detach() {} };
            },
            flush() { flushed += 1; },
        },
    };
    vm.runInNewContext(source, context);
    return { context, attached, modules, callbacks, aliases, flushed: () => flushed };
}

// A fresh process installs the registry filter once, before any hook exists.
{
    const run = evaluate({ cloaked: [200, 201], raw: ['.', '..', '123', '124', '200', '201'],
                           listed: ['.', '..', '123', '124', '200', '201'] });
    assert.deepEqual(run.attached.map(hook => hook.name), ['opendir', 'closedir', 'readdir', 'readdir_r']);
    assert.ok(run.attached[0].callbacks.onEnter === run.modules[0].opendir_enter);
    assert.ok(run.attached[0].callbacks.onLeave === run.modules[0].opendir_leave);
    assert.ok(run.attached[1].callbacks.onEnter === run.modules[0].closedir_enter);
    assert.equal(run.attached[1].callbacks.onLeave, undefined);
    assert.equal(run.flushed(), 1);
    assert.equal(run.modules.length, 1);
    const module = run.modules[0];
    assert.deepEqual(Object.keys(module.imports).sort(), ['ark_cloaked', 'g_track']);
    assert.ok(module.imports.ark_cloaked === new Ptr('callback:0') || module.imports.ark_cloaked.name === 'callback:0');
    assert.deepEqual(run.callbacks.map(cb => [cb.result, Array.from(cb.args)]), [['int', ['uint']]]);
    assert.equal(run.callbacks[0].fn(200), 1);
    assert.equal(run.callbacks[0].fn(201), 1);
    assert.equal(run.callbacks[0].fn(123), 0);
    assert.ok(run.context.arkdpsCloak.filter === module && run.context.arkdpsCloak.hooks.length === 4);
    assert.equal(run.context.arkdpsCloak.isCloaked, module.imports.ark_cloaked);
    assert.deepEqual({ ...run.context.rpc.exports.status() }, { kind: 'arkdps-cloak', installed: true, already: false, cloaked: 2 });
    assert.ok(module.source.includes('"/proc/self/task"'));
    assert.ok(module.source.includes('"/proc/123/task"'));
    assert.ok(module.source.includes('ark_cloaked (tid)'));
    assert.ok(module.source.includes('is_task_dir'));
    // The filter rule is the runtime registry, never thread-name text.
    assert.ok(!/gmain|gdbus|gum-js|pool-spawner|frida-agent|pool-\d/i.test(source));
    assert.ok(!source.includes('enumerateThreads'));
    assert.ok(!/setInterval|setTimeout/.test(source));
}

// An earlier eternalized installer already hides this registry: no second filter.
{
    const run = evaluate({ cloaked: [200], raw: ['.', '..', '123', '200'], listed: ['.', '..', '123'] });
    assert.equal(run.attached.length, 0);
    assert.equal(run.modules.length, 0);
    assert.equal(run.context.arkdpsCloak, undefined);
    assert.deepEqual({ ...run.context.rpc.exports.status() }, { kind: 'arkdps-cloak', installed: false, already: true, cloaked: 1 });
}

// Distinct aliases are each hooked; aliases sharing an address are skipped.
{
    const run = evaluate({ cloaked: [200], raw: ['200', '123'], listed: ['200', '123'],
                           readdir64Distinct: true, readdir64RDistinct: true });
    assert.deepEqual(run.attached.map(hook => hook.name), ['opendir', 'closedir', 'readdir', 'readdir64', 'readdir_r', 'readdir64_r']);
}
{
    const run = evaluate({ cloaked: [], raw: ['123'], listed: ['123'], readdirRMissing: true });
    assert.deepEqual(run.attached.map(hook => hook.name), ['opendir', 'closedir', 'readdir']);
    assert.deepEqual({ ...run.context.rpc.exports.status() }, { kind: 'arkdps-cloak', installed: true, already: false, cloaked: 0 });
}

// Without the raw syscall the script still installs; it cannot claim "already".
{
    const run = evaluate({ cloaked: [200], raw: ['200'], listed: ['200'], openatResult: -1 });
    assert.deepEqual(run.attached.map(hook => hook.name), ['opendir', 'closedir', 'readdir', 'readdir_r']);
    assert.deepEqual({ ...run.context.rpc.exports.status() }, { kind: 'arkdps-cloak', installed: true, already: false, cloaked: 0 });
    assert.equal(run.callbacks[0].fn(200), 1);
}
process.stdout.write('ok\n');
