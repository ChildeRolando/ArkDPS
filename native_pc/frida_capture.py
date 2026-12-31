"""PC Frida lifecycle adapter. No event writer or per-call JS handlers."""
import json
from pathlib import Path


def capture_script(staged):
    return 'const capturePath = ' + json.dumps(str(Path(staged).resolve())) + ';\n' + _INSTALL


_INSTALL = r"""
if (Frida.version !== '17.26.1' || Process.arch !== 'x64' || Process.platform !== 'windows')
    throw Error('PC Frida capture requires Windows x64 and Frida 17.26.1');
const core = Module.load(capturePath);
const symbol = name => core.getExportByName('ArkDpsFrida' + name);
const bind = new NativeFunction(symbol('Bind'), 'int', []);
if (bind() !== 1) throw Error('PC capture module already owned');
const pending = new NativeFunction(symbol('Pending'), 'int', []);
const target = new NativeFunction(symbol('Target'), 'pointer', ['uint']);
const installed = new NativeFunction(symbol('Installed'), 'int', ['uint']);
const lost = new NativeFunction(symbol('Lost'), 'void', []);
const callbacks = new CModule(`
#include <gum/guminterceptor.h>
extern unsigned int capture_enter(unsigned int index, gpointer *frame);
extern void capture_leave(unsigned int mode, gpointer result);

void incoming(GumInvocationContext *ic) {
    unsigned int *mode = GUM_IC_GET_INVOCATION_DATA(ic, unsigned int);
    gpointer frame[6];
    frame[0] = gum_invocation_context_get_nth_argument(ic, 0);
    frame[1] = gum_invocation_context_get_nth_argument(ic, 1);
    frame[2] = gum_invocation_context_get_nth_argument(ic, 2);
    frame[3] = gum_invocation_context_get_nth_argument(ic, 3);
    frame[4] = (gpointer) ic->cpu_context->rsp;
    frame[5] = gum_invocation_context_get_return_address(ic);
    *mode = capture_enter(GPOINTER_TO_UINT(gum_invocation_context_get_listener_function_data(ic)), frame);
}
void outgoing(GumInvocationContext *ic) {
    unsigned int *mode = GUM_IC_GET_INVOCATION_DATA(ic, unsigned int);
    capture_leave(*mode, gum_invocation_context_get_return_value(ic));
}
`, { capture_enter: symbol('Enter'), capture_leave: symbol('Leave') });
// A listener holds native entry addresses. Keep the CModule object reachable
// through the teardown closure for the entire life of those addresses.
const owner = { callbacks, listeners: [] };
function detachCapture() {
    lost();
    for (const listener of owner.listeners.splice(0)) listener.detach();
    Interceptor.flush();
}
// A session loss must invalidate the retained prefix even when the pipe
// survives. On an orderly stop the native gate is already closed and quiet.
Script.bindWeak(owner, lost);
rpc.exports.dispose = detachCapture;
// Stop failure only. A permanently retired worker cannot answer on its pipe.
const retired = new NativeFunction(symbol('Retired'), 'int', []);
rpc.exports.retired = () => retired() === 1;
const deadline = Date.now() + 30000;
function installCapture() {
    const count = pending();
    if (count === 0 && Date.now() < deadline) {
        setTimeout(installCapture, 10);
        return;
    }
    try {
        if (count < 1 || count > 512) throw Error('native capture plan unavailable');
        for (let i = 0; i < count; i++) {
            const address = target(i);
            if (address.isNull()) throw Error('invalid capture target');
            owner.listeners.push(Interceptor.attach(address, {
                onEnter: callbacks.incoming, onLeave: callbacks.outgoing
            }, ptr(i)));
        }
        Interceptor.flush();
        if (installed(count) !== 1) throw Error('native capture plan expired');
    } catch (e) {
        detachCapture();
        throw e;
    }
}
send({frida_capture: 1, pid: Process.id, arch: Process.arch});
setImmediate(installCapture);
"""
