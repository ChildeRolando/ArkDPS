'use strict';
// Keeps Frida's own threads invisible to the game's /proc/self/task listings
// for the rest of the process lifetime. Frida's Gum.Cloak already registers
// every thread the injected agent created (its GLib/Vala threads, plus the
// native realm's threads mirrored by the emulated agent), and Frida's own
// ThreadListCloaker applies that registry to libc directory reads, but only
// while a session is attached: closing the session tears the cloaker down
// while the resident agent's threads stay. This script installs the same
// registry-based filter as its own session script and is eternalized before
// the session detaches. It matches Frida's own rule exactly: a numeric entry
// is hidden when Gum.Cloak.hasThread() reports it. No thread name text, scan
// timing or Android version is involved.

const libc = Process.getModuleByName('libc.so');
const selfTask = '/proc/self/task';
const pidTask = '/proc/' + Process.id + '/task';
const native = (name, result, args) => new NativeFunction(libc.getExportByName(name), result, args);
const opendir = native('opendir', 'pointer', ['pointer']);
const readdir = native('readdir', 'pointer', ['pointer']);
const closedir = native('closedir', 'int', ['pointer']);
const openat = native('openat', 'int', ['int', 'pointer', 'int', 'int']);
const closeFn = native('close', 'int', ['int']);
const syscallFn = native('syscall', 'long', ['long', 'int', 'pointer', 'long']);

function taskTids(openRead)
{
    const out = [];
    openRead(name => { if (/^[0-9]+$/.test(name)) out.push(Number(name)); });
    return out;
}

function libcTaskTids()
{
    const handle = opendir(Memory.allocUtf8String(selfTask));
    if (handle.isNull()) return null;
    try {
        return taskTids(visit => {
            for (;;) {
                const entry = readdir(handle);
                if (entry.isNull()) break;
                visit(entry.add(19).readCString());
            }
        });
    } finally {
        closedir(handle);
    }
}

// getdents64 on the guest ARM64 syscall table is 61 (asm-generic). Reading the
// directory directly bypasses the hooked libc wrappers so the cloaked threads
// stay visible to this script's own bookkeeping.
function rawTaskTids()
{
    const fd = openat(-100, Memory.allocUtf8String(selfTask), 0, 0);
    if (fd < 0) return null;
    const buffer = Memory.alloc(65536);
    try {
        return taskTids(visit => {
            for (;;) {
                const total = Number(syscallFn(61, fd, buffer, 65536));
                if (total <= 0) break;
                let offset = 0;
                while (offset < total) {
                    const length = buffer.add(offset + 16).readU16();
                    if (length < 19) break;
                    visit(buffer.add(offset + 19).readCString());
                    offset += length;
                }
            }
        });
    } finally {
        closeFn(fd);
    }
}

const status = { kind: 'arkdps-cloak', installed: false, already: false, cloaked: 0 };
const raw = rawTaskTids();
const listed = libcTaskTids();
const cloaked = raw === null ? [] : raw.filter(tid => Cloak.hasThread(tid));
status.cloaked = cloaked.length;
if (listed !== null && cloaked.length > 0 && cloaked.every(tid => listed.indexOf(tid) < 0)) {
    // An earlier eternalized installer already hides this registry.
    status.already = true;
    rpc.exports = { status: () => status };
} else {
    // Handles of task directories opened through libc; a tracked handle is the
    // only place where readdir output is filtered. State lives in a buffer so
    // the CModule needs no writable static data.
    const tracked = Memory.alloc(1024);
    tracked.writeU32(512, 0);
    const isCloaked = new NativeCallback(tid => Cloak.hasThread(tid >>> 0) ? 1 : 0, 'int', ['uint']);
    const filter = new CModule(`
#include <gum/guminterceptor.h>
extern unsigned char g_track[];
extern int ark_cloaked(unsigned int tid);
static unsigned long long * handles(void) { return (unsigned long long *) (g_track + 0); }
static unsigned int * count(void) { return (unsigned int *) (g_track + 512); }
static int starts(const char * s, const char * p) { while (*p) { if (*s++ != *p++) return 0; } return 1; }
static int matches(const char * path, const char * expected, unsigned int size) {
    unsigned int i;
    for (i = 0; i < size; i++) { if (path[i] != expected[i]) return 0; }
    return path[size] == 0 || path[size] == '/';
}
static int is_task_dir(const char * path) {
    if (path == 0) return 0;
    return matches(path, "${selfTask}", ${selfTask.length}) || matches(path, "${pidTask}", ${pidTask.length});
}
static void track(void * h) {
    unsigned int i, n = *count();
    unsigned long long * t = handles(), v = (unsigned long long) h;
    for (i = 0; i < n; i++) { if (t[i] == v) return; }
    if (n < 64) { t[n] = v; *count() = n + 1; }
}
static void untrack(void * h) {
    unsigned int i, n = *count();
    unsigned long long * t = handles(), v = (unsigned long long) h;
    for (i = 0; i < n; i++) { if (t[i] == v) { t[i] = t[n - 1]; *count() = n - 1; return; } }
}
static int is_tracked(void * h) {
    unsigned int i, n = *count();
    unsigned long long * t = handles(), v = (unsigned long long) h;
    for (i = 0; i < n; i++) { if (t[i] == v) return 1; }
    return 0;
}
static int is_tid(const char * name, unsigned int * out) {
    unsigned int v = 0;
    const char * p = name;
    if (*p < '0' || *p > '9') return 0;
    for (; *p; p++) {
        if (*p < '0' || *p > '9') return 0;
        v = v * 10 + (unsigned int) (*p - '0');
    }
    *out = v;
    return 1;
}
void opendir_enter(GumInvocationContext * ic) {
    char ** slot = GUM_IC_GET_INVOCATION_DATA (ic, char *);
    *slot = (char *) gum_invocation_context_get_nth_argument (ic, 0);
}
void opendir_leave(GumInvocationContext * ic) {
    char ** slot = GUM_IC_GET_INVOCATION_DATA (ic, char *);
    void * h = gum_invocation_context_get_return_value (ic);
    if (h != 0 && is_task_dir (*slot)) track (h);
}
void closedir_enter(GumInvocationContext * ic) {
    void * h = gum_invocation_context_get_nth_argument (ic, 0);
    if (h != 0) untrack (h);
}
typedef void * (* readdir_fn) (void *);
void readdir_enter(GumInvocationContext * ic) {
    void ** slot = GUM_IC_GET_INVOCATION_DATA (ic, void *);
    *slot = gum_invocation_context_get_nth_argument (ic, 0);
}
void readdir_leave(GumInvocationContext * ic) {
    void ** slot = GUM_IC_GET_INVOCATION_DATA (ic, void *);
    void * h = *slot, * entry;
    readdir_fn original;
    unsigned int guard = 0;
    if (!is_tracked (h)) return;
    entry = gum_invocation_context_get_return_value (ic);
    original = (readdir_fn) ic->function;
    while (entry != 0 && guard++ < 100000) {
        char * name = (char *) entry + 19;
        unsigned int tid;
        if (name[0] == 0 || name[0] == '.') break;
        if (!is_tid (name, &tid)) break;
        if (!ark_cloaked (tid)) break;
        entry = original (h);
        gum_invocation_context_replace_return_value (ic, entry);
    }
}
typedef int (* readdir_r_fn) (void *, void *, void **);
struct readdir_r_args { void * dir; void * entry; void ** result; };
void readdir_r_enter(GumInvocationContext * ic) {
    struct readdir_r_args * a = GUM_IC_GET_INVOCATION_DATA (ic, struct readdir_r_args);
    a->dir = gum_invocation_context_get_nth_argument (ic, 0);
    a->entry = gum_invocation_context_get_nth_argument (ic, 1);
    a->result = (void **) gum_invocation_context_get_nth_argument (ic, 2);
}
void readdir_r_leave(GumInvocationContext * ic) {
    struct readdir_r_args * a = GUM_IC_GET_INVOCATION_DATA (ic, struct readdir_r_args);
    int result;
    readdir_r_fn original;
    unsigned int guard = 0;
    if (!is_tracked (a->dir)) return;
    result = (int) (long) gum_invocation_context_get_return_value (ic);
    original = (readdir_r_fn) ic->function;
    while (result == 0 && a->result != 0 && *a->result != 0 && guard++ < 100000) {
        char * name = (char *) ((unsigned char *) *a->result + 19);
        unsigned int tid;
        if (name[0] == 0 || name[0] == '.') break;
        if (!is_tid (name, &tid)) break;
        if (!ark_cloaked (tid)) break;
        result = original (a->dir, a->entry, a->result);
        gum_invocation_context_replace_return_value (ic, (void *) (long) result);
    }
}
`, { g_track: tracked, ark_cloaked: isCloaked });

    const hooks = [];
    const attach = (name, enter, leave) => {
        const address = libc.findExportByName(name);
        if (address === null || address.isNull()) return;
        hooks.push(Interceptor.attach(address, leave === undefined ? { onEnter: enter } : { onEnter: enter, onLeave: leave }));
    };
    // Each alias is attached once: an alias sharing another's address must not
    // receive a second listener with a different argument layout.
    attach('opendir', filter.opendir_enter, filter.opendir_leave);
    attach('closedir', filter.closedir_enter);
    attach('readdir', filter.readdir_enter, filter.readdir_leave);
    const readdirAddress = libc.findExportByName('readdir');
    const readdir64 = libc.findExportByName('readdir64');
    const modern = readdir64 !== null && !readdir64.isNull() && !readdir64.equals(readdirAddress);
    if (modern) attach('readdir64', filter.readdir_enter, filter.readdir_leave);
    const readdirR = libc.findExportByName('readdir_r');
    if (readdirR !== null && !readdirR.isNull() && !readdirR.equals(readdirAddress)
            && (readdir64 === null || readdir64.isNull() || !readdirR.equals(readdir64))) {
        attach('readdir_r', filter.readdir_r_enter, filter.readdir_r_leave);
        const readdir64R = libc.findExportByName('readdir64_r');
        if (readdir64R !== null && !readdir64R.isNull() && !readdir64R.equals(readdirR)
                && !readdir64R.equals(readdirAddress))
            attach('readdir64_r', filter.readdir_r_enter, filter.readdir_r_leave);
    }
    Interceptor.flush();
    // Gum keeps callback addresses, not this owner. Retain every object for
    // the process lifetime so the filter stays callable after eternalization.
    globalThis.arkdpsCloak = { filter, isCloaked, tracked, hooks };
    status.installed = true;
    rpc.exports = { status: () => status };
}
