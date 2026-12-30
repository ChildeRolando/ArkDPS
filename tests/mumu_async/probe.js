'use strict';
// The targets and the consumer are compiled into our own arithmetic APK.
if (Process.arch !== 'arm64' || Process.platform !== 'linux' || Frida.version !== '17.26.1')
    throw Error('Expected pinned Android arm64 agent');
const lib = Process.getModuleByName('libark_owned_probe.so');
if (!lib.path.includes('org.arkdps.owned.armprobe-'))
    throw Error('Unexpected arithmetic fixture path');
const address = name => lib.getExportByName(name);
const batch = new NativeFunction(address('owned_run'), 'pointer', ['uint','uint','uint','uint']);
const targets = ['mumu_args12','mumu_quad','mumu_fp','mumu_parent','mumu_child'].map(address);
const hpTargets = ['owned_apply','owned_set'].map(address);
const all = targets.concat(hpTargets);
const before = all.map(p => new Uint8Array(p.readByteArray(16)).join(','));
let glue = null;
const listeners = [];
let backend = 'plain';
let jsEdges = 0;
function installNative(hp) {
    glue = new CModule(`
#include <gum/guminterceptor.h>
extern void owned_edge (unsigned int kind, unsigned int phase, const guint64 *x,
                        const guint64 *stack, const double *first, const double *second);
static void capture (GumInvocationContext *ic, unsigned int phase) {
    GumCpuContext *c = ic->cpu_context;
    unsigned int kind = GPOINTER_TO_UINT(gum_invocation_context_get_listener_function_data(ic));
    owned_edge(kind, phase, c->x, (const guint64 *)c->sp,
               (const double *)&c->v[0], (const double *)&c->v[1]);
}
void incoming (GumInvocationContext *ic) { capture(ic, 0); }
void outgoing (GumInvocationContext *ic) { capture(ic, 1); }
`, {owned_edge:address('owned_edge')});
    (hp ? hpTargets : targets).forEach((target, index) => listeners.push(Interceptor.attach(target,
        {onEnter:glue.incoming, onLeave:glue.outgoing}, ptr(index+(hp?6:1)))));
}
// JS comparison uses the same native writer with one known producer.
function installControl() {
    const edge = new NativeFunction(address('owned_edge'), 'void',
        ['uint','uint','pointer','pointer','pointer','pointer']);
    const regs=Memory.alloc(72), d0=Memory.alloc(16), d1=Memory.alloc(16);
    function visit(c, kind, phase) {
        ++jsEdges;
        if (kind===3) {
            d0.writeByteArray(c.q0);
            if (!phase) d1.writeByteArray(c.q1);
        } else {
            regs.writePointer(c.x0);
            if (!phase && kind===1)
                for (let i=1;i<8;i++) regs.add(8*i).writePointer(c['x'+i]);
            if (!phase && kind===2) regs.add(64).writePointer(c.x8);
            if (!phase && kind>=4) regs.add(8).writePointer(c.x1);
        }
        edge(kind,phase,regs,c.sp,d0,d1);
    }
    targets.forEach((target, i) => listeners.push(Interceptor.attach(target,{
        onEnter(){visit(this.context,i+1,0);},
        onLeave(){visit(this.context,i+1,1);}
    })));
}
// A cooperative NativeFunction may let another RPC run while the source
// thread is still using these listeners, or before the reply has been copied.
let busy = false;
function exclusive(operation, pin = false) {
    return (...args) => {
        if (busy) throw Error('Owned probe busy');
        if (pin) Script.pin();
        busy = true;
        try {
            return operation(...args);
        } finally {
            busy = false;
            if (pin) Script.unpin();
        }
    };
}

function detach() {
    backend = null;
    const errors = [];
    for (let i = listeners.length - 1; i >= 0; --i) {
        try {
            listeners[i].detach();
            listeners.splice(i, 1);
        } catch (error) {
            errors.push(String(error)); // Retain this handle for the next finish.
        }
    }
    try { Interceptor.flush(); } catch (error) { errors.push(String(error)); }
    if (errors.length) throw Error('Incomplete listener cleanup: ' + errors.join(', '));
    if (!all.every((p,i)=>new Uint8Array(p.readByteArray(16)).join(',')===before[i])) return false;
    if (glue) {glue.dispose();glue=null;}
    backend = 'plain';
    return true;
}

function select(name) {
    if (!detach()) throw Error('Original test code not restored');
    try {
        if (name==='native' || name==='hp') installNative(name==='hp');
        else if (name==='js') installControl();
        else if (name!=='plain') throw Error('Unknown test');
        Interceptor.flush();
        backend=name;
        return listeners.length;
    } catch (error) {
        try {
            if (!detach()) throw Error('Original test code not restored');
        } catch (cleanup) {
            throw Error(String(error) + ', cleanup failed: ' + String(cleanup));
        }
        throw error;
    }
}

function run(first,count,mode,slots) {
    if (backend === null) throw Error('Listener cleanup pending');
    if ((backend==='hp') !== (mode===4 || mode===5)) throw Error('Wrong fixture');
    jsEdges=0;
    const result=JSON.parse(batch(first,count,backend==='plain'?0:mode,slots).readUtf8String());
    if (!result || !Number.isInteger(result.error)) throw Error('Invalid owned fixture response');
    result.js_edges=jsEdges;
    return result;
}

// Keep the whole batch on the guest. Only the completed receipt crosses ADB.
// This primes the installed hooks. Each measured producer thread is new.
function measure(name, first, count, mode, slots) {
    const listeners = select(name);
    let result, restored;
    try {
        const warm = run(0, 4, name === 'plain' ? 0 : 1, 64);
        if (warm.error || warm.published !== (name === 'plain' ? 0 : 40))
            throw Error('Fixture warmup failed');
        result = run(first, count, mode, slots);
    } finally {
        restored = detach();
    }
    return {listeners, restored, result};
}

const finish = exclusive(detach);
rpc.exports = {
    identity() {return {pid:Process.id,arch:Process.arch,platform:Process.platform,
                       frida:Frida.version,pointer_size:Process.pointerSize,library:lib.name};},
    measure: exclusive(measure, true),
    select: exclusive(select),
    run: exclusive(run, true),
    finish,
    dispose: finish
};
