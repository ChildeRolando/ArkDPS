'use strict';
// Control plane only. Native Gum callbacks enter the common capture core.
if (Frida.version !== '17.26.1' || Process.arch !== 'arm64' || Process.platform !== 'linux' ||
    Process.pointerSize !== 8 || Process.id !== captureConfig.pid)
    throw Error('MuMu requires its verified ARM64 session');
if (!/^\/data\/local\/tmp\/arkdps-c8-[0-9a-f]{32}\/libarkdps_events\.so$/.test(capturePath) ||
    Checksum.compute('sha256',File.readAllBytes(capturePath)) !== captureDigest)
    throw Error('Android worker bytes do not match the application');
// Android's loader owns the handle. Translated sessions may not publish a
// newly loaded object in Frida's module list. Resolve only our fixed ABI.
const linker = Process.getModuleByName('libdl.so');
const loadWorker = new NativeFunction(linker.getExportByName('dlopen'), 'pointer', ['pointer','int']);
const resolveWorker = new NativeFunction(linker.getExportByName('dlsym'), 'pointer', ['pointer','pointer']);
const loaderError = new NativeFunction(linker.getExportByName('dlerror'), 'pointer', []);
const worker = loadWorker(Memory.allocUtf8String(capturePath), 2); // RTLD_NOW | RTLD_LOCAL
if (worker.isNull()) {
    const error = loaderError();
    throw Error(error.isNull() ? 'Android worker could not be loaded' : error.readUtf8String());
}
const symbol = name => {
    const fn = resolveWorker(worker, Memory.allocUtf8String('ArkDps' + name));
    if (fn.isNull()) throw Error('Missing Android worker entry ' + name);
    return fn;
};
const native = (name, result, args) => new NativeFunction(symbol(name), result, args);
const importName = native('AndroidImportName', 'pointer', ['uint']);
const startWorker = native('AndroidStartBound', 'int', ['pointer','pointer','uint']);
const readyWorker = native('AndroidReady', 'pointer', []);
const requestWorker = native('AndroidRequest', 'pointer', ['pointer']);
const completeReply = native('AndroidComplete', 'void', ['int']);
const closeWorker = native('AndroidClose', 'void', []);
const workerThreads = native('AndroidWorkerThreads', 'uint', []);
const takeWorkerThreads = native('AndroidTakeThreads', 'uint', ['pointer','uint']);
const releaseWorkerThreads = native('AndroidReleaseThreads', 'void', []);
const beginThreadCloak = native('AndroidCloakBegin', 'void', []);
const pending = native('FridaPending', 'int', []);
const target = native('FridaTarget', 'pointer', ['uint']);
const installed = native('FridaInstalled', 'int', ['uint']);
const retired = native('FridaRetired', 'int', []);
const callbacks = new CModule(`
#include <gum/guminterceptor.h>
extern unsigned int capture_enter(unsigned int index, gpointer *frame);
extern void capture_leave(unsigned int mode, gpointer result);
void incoming(GumInvocationContext *ic) {
    unsigned int *mode = GUM_IC_GET_INVOCATION_DATA(ic, unsigned int);
    gpointer frame[3];
    frame[0] = (gpointer) ic->cpu_context->x;
    frame[1] = (gpointer) ic->cpu_context->sp;
    frame[2] = gum_invocation_context_get_return_address(ic);
    *mode = capture_enter(GPOINTER_TO_UINT(gum_invocation_context_get_listener_function_data(ic)), frame);
}
void outgoing(GumInvocationContext *ic) {
    unsigned int *mode = GUM_IC_GET_INVOCATION_DATA(ic, unsigned int);
    capture_leave(*mode, gum_invocation_context_get_return_value(ic));
}
`, { capture_enter: symbol('FridaEnter'), capture_leave: symbol('FridaLeave') });

// Gum keeps the callback addresses, not the JavaScript CModule owner.
// Keep both reachable through the stop/dispose closures even after poll ends.
const owner = { callbacks, listeners: [] };
let closed = false, attached = false, receipt = null;
function dispose() {
    if (closed) return;
    closed = true;
    closeWorker();
    for (const handle of owner.listeners.splice(0)) handle.detach();
    Interceptor.flush();
}

function deliver(command, sendReply) {
    let sent = 0;
    const ptr = requestWorker(Memory.allocUtf8String(JSON.stringify(command)));
    try {
        if (ptr.isNull()) throw Error('Android capture channel unavailable');
        const result = JSON.parse(ptr.readUtf8String());
        if (result.native_channel_failed === true) throw Error('Android native capture failed');
        sendReply(result);
        sent = 1;
    } finally { completeReply(sent); }
}

rpc.exports.stop = function () {
    if (receipt !== null) return receipt;
    try {
        deliver({operation:'stop'}, result => {
            if (result.native_quiet !== true || result.active !== 0 || result.error || !retired())
                throw Error('Android native stop was not confirmed');
            receipt = result;
        });
        return receipt;
    } finally { dispose(); }
};
rpc.exports.dispose = dispose;

function receive() {
    recv('arkdps-event-request', request => {
        if (closed) return;
        const {id,type,...command} = request;
        try {
            if (!Number.isSafeInteger(id) || id < 1 || command.operation === 'stop')
                throw Error('invalid Android observer request');
            deliver(command, result => send({kind:'arkdps-event-response',id,result}));
        } catch (error) { dispose(); throw error; }
        receive();
    });
}
const deadline = Date.now() + 60000;
function poll() {
    if (closed) return;
    try {
        if (!attached) {
            const count = pending();
            if (count > 512) throw Error('invalid Android capture plan');
            if (count > 0) {
                for (let i=0; i<count; ++i) {
                    const p = target(i);
                    if (p.isNull()) throw Error('missing Android capture target');
                    owner.listeners.push(Interceptor.attach(p, {
                        onEnter:owner.callbacks.incoming, onLeave:owner.callbacks.outgoing
                    }, ptr(i)));
                }
                Interceptor.flush();
                if (installed(count) !== 1) throw Error('Android capture plan expired');
                attached = true;
            }
        }
        const p = readyWorker();
        if (!p.isNull()) {
            const hello = JSON.parse(p.readUtf8String());
            if (!attached || hello.ready !== true || hello.arch !== 'arm64' ||
                hello.native_process_pid !== Process.id || hello.native_writer_sha256 !== captureConfig.writer)
                throw Error(hello.error || 'Android native observer identity mismatch');
            receive();
            send(hello);
            return;
        }
        if (Date.now() >= deadline) throw Error('Android capture initialization timed out');
        setTimeout(poll, 10);
    } catch (error) { dispose(); throw error; }
}

// Resolve public imports with the same module API that owns this session.
// The table stays local. Nothing is supplied by desktop requests or callbacks.
function metadataImports() {
    const names = [];
    for (let index = 0; ; ++index) {
        const p = importName(index);
        if (p.isNull()) break;
        const name = p.readUtf8String();
        if (!/^il2cpp_[a-zA-Z0-9_]+$/.test(name)) throw Error('Invalid metadata import');
        names.push(name);
    }
    if (!names.length) return {table:ptr(0), count:0};
    const image = Process.getModuleByName('libil2cpp.so');
    const table = Memory.alloc(names.length * Process.pointerSize);
    for (let i = 0; i < names.length; ++i)
        table.add(i * Process.pointerSize).writePointer(image.findExportByName(names[i]) || ptr(0));
    return {table, count:names.length};
}
const metadata = metadataImports();
beginThreadCloak();
if (startWorker(Memory.allocUtf8String(JSON.stringify(captureConfig)), metadata.table, metadata.count) !== 1)
    throw Error('Android capture owner unavailable');
// The startup and engine worker threads are created by our own native library,
// outside GLib, so Gum.Cloak does not track them. Register their ids before
// they run any initialization, then let them proceed.
const workerThreadCount = workerThreads();
const workerThreadIds = Memory.alloc(workerThreadCount * 4);
const parkedThreads = takeWorkerThreads(workerThreadIds, workerThreadCount);
try {
    for (let i = 0; i < parkedThreads; ++i)
        Cloak.addThread(workerThreadIds.add(i * 4).readU32());
} finally { releaseWorkerThreads(); }
// Script loss invalidates any outstanding read. Explicit stop retains the
// quiet receipt only in its owning session until the script is unloaded.
Script.bindWeak(owner,() => closeWorker());
setImmediate(poll);
