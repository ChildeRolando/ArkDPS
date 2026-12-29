"""Keep the MuMu Android 15 process alive while a Frida agent is attached.

Android 15 MuMu (the Arknights security library there) runs a Java thread named
``pool-3-thread-1`` that wakes every 4 seconds and reads
``/proc/self/task/<tid>/status`` for every thread.  When the ``Name:`` field
equals a Frida-created thread name (``gmain``, ``gdbus``, ``gum-js-loop``,
``pool-spawner``, ``pool-0``, ``frida-agent-emu``) the process calls
``exit_group(0)`` directly.  The Android 12 MuMu image has no such watcher.

The compatibility measure has two parts:

* a native-realm helper script that renames every matching thread through
  ``/proc/self/task/<tid>/comm`` as soon as it appears (``ThreadNameGuard``);
* an optional phase wait for the watcher's 4 second sleep cycle so the helper
  agent is attached right after a pass instead of during the window in which
  the watcher could see the fresh Frida threads before they are renamed.

Everything here is best effort: helpers return ``None``/``False`` instead of
raising when the device cannot be queried, and the observer falls back to a
plain attach.
"""
from __future__ import annotations

import re

MIN_ANDROID_MAJOR = 15
_SCANNER_SYSCALLS = ('35', '230')  # nanosleep, clock_nanosleep on x86_64
_SCANNER_INTERVAL_SECONDS = 4
_WAIT_POLLS = 160  # 160 * 0.05 s = 8 s device-side deadline

GUARD_SOURCE = r"""
(function () {
  var stats = {renamed: [], errors: [], passes: 0, tids: 0};
  var known = {};
  var seen = {};
  var pass = 0;
  function libc(name, ret, args) {
    var p = Module.getGlobalExportByName(name);
    if (!p) throw new Error('missing ' + name);
    return new NativeFunction(p, ret, args);
  }
  var opendir = libc('opendir', 'pointer', ['pointer']);
  var readdir = libc('readdir', 'pointer', ['pointer']);
  var closedir = libc('closedir', 'int', ['pointer']);
  var pathPtr = Memory.allocUtf8String('/proc/self/task');
  function listTids() {
    var out = [];
    var dir = opendir(pathPtr);
    if (dir.isNull()) throw new Error('opendir failed');
    try {
      while (true) {
        var ent = readdir(dir);
        if (ent.isNull()) break;
        var name = ent.add(19).readUtf8String();
        if (name && /^[0-9]+$/.test(name)) out.push(parseInt(name, 10));
      }
    } finally {
      closedir(dir);
    }
    return out;
  }
  function suspicious(name) {
    return name === 'gmain' || name === 'gdbus' || name === 'gum-js-loop'
      || name === 'pool-spawner' || name === 'frida-agent-emu'
      || /^pool-[0-9]+$/.test(name) || /frida|gum/i.test(name);
  }
  function scan() {
    stats.passes++;
    pass++;
    var tids;
    try {
      tids = listTids();
    } catch (e) {
      if (stats.errors.length < 5) stats.errors.push('list ' + e);
      return;
    }
    stats.tids = tids.length;
    var full = pass === 1 || pass % 10 === 0;
    for (var i = 0; i < tids.length; i++) {
      var tid = tids[i];
      if (!full && known[tid]) continue;
      var path = '/proc/self/task/' + tid + '/comm';
      var name = '';
      try {
        name = File.readAllText(path).trim();
      } catch (e) {
        continue;
      }
      if (!suspicious(name)) {
        known[tid] = true;
        continue;
      }
      var replacement = 'wq' + tid.toString(36).slice(-4) + 'z' + (i % 10);
      if (replacement.length > 15) replacement = replacement.slice(0, 15);
      try {
        File.writeAllText(path, replacement);
        var back = File.readAllText(path).trim();
        if (back !== replacement) throw new Error('readback ' + back);
        known[tid] = true;
        if (!seen[tid]) {
          seen[tid] = true;
          stats.renamed.push([tid, name, back]);
        }
      } catch (e) {
        known[tid] = false;
        if (stats.errors.length < 5) stats.errors.push(tid + ' ' + name + ' ' + e);
      }
    }
  }
  function report(kind) {
    send({kind: 'arkdps-thread-guard', phase: kind, stats: stats});
  }
  try { scan(); } catch (e) { if (stats.errors.length < 5) stats.errors.push('first ' + e); }
  report('initial');
  recv('scan', function () {
    try { scan(); } catch (e) { if (stats.errors.length < 5) stats.errors.push('rescan ' + e); }
    report('scan');
  });
  setInterval(function () {
    try { scan(); } catch (e) {}
  }, 50);
  setTimeout(function () { report('stats'); }, 3000);
  setTimeout(function () { report('stats'); }, 9000);
})();
"""


def android_major(mc):
    """Return the Android release major version reported by the device, or None."""
    try:
        text = str(mc.shell('getprop ro.build.version.release', timeout=5) or '')
    except Exception:
        return None
    match = re.match(r'\s*(\d+)', text)
    return int(match.group(1)) if match else None


def _nanosleep_sleepers(mc, pid):
    """Return ``[(tid, tv_sec), ...]`` for threads currently in a long nanosleep."""
    command = (
        'for t in /proc/%d/task/*; do '
        'set -- $(cat "$t/syscall" 2>/dev/null); '
        'case "$1" in 35|230) echo "$(basename "$t")|$1|$2|$4|$(cat "$t/comm" 2>/dev/null)";; esac; '
        'done'
    ) % pid
    try:
        output = str(mc.shell(command, timeout=5) or '')
    except Exception:
        return []
    candidates = []
    for line in output.splitlines():
        parts = line.split('|', 4)
        if len(parts) < 4 or not parts[0].strip().isdigit():
            continue
        tid = int(parts[0].strip())
        number = parts[1].strip()
        pointer_token = parts[2].strip() if number == '35' else parts[3].strip()
        if number not in _SCANNER_SYSCALLS or not pointer_token.startswith('0x'):
            continue
        comm = parts[4].strip() if len(parts) == 5 else ''
        try:
            pointer = int(pointer_token, 16)
        except ValueError:
            continue
        if pointer <= 0 or pointer % 8:
            continue
        candidates.append((tid, comm, pointer))
    sleepers = []
    for tid, comm, pointer in candidates:
        for _attempt in range(3):
            try:
                values = str(mc.shell(
                    'dd if=/proc/%d/mem bs=8 skip=%d count=2 2>/dev/null | od -An -td8'
                    % (pid, pointer // 8), timeout=5) or '').split()
            except Exception:
                break
            if values and values[0].lstrip('-').isdigit():
                seconds = int(values[0])
                if 0 <= seconds <= 120:
                    sleepers.append((tid, comm, seconds))
                    break
    return sleepers


def find_scan_thread(mc, pid):
    """Find the 4-second thread-name watcher, preferring ``pool-3-thread-1``."""
    matches = [(tid, comm) for tid, comm, seconds in _nanosleep_sleepers(mc, pid)
               if seconds == _SCANNER_INTERVAL_SECONDS]
    expected = [tid for tid, comm in matches if comm == 'pool-3-thread-1']
    if expected:
        return expected[0]
    if len(matches) == 1:
        return matches[0][0]
    return None


def wait_for_scan_pass(mc, pid, tid, timeout=10.0):
    """Block until the watcher finishes/starts a pass by waiting for schedstat movement."""
    command = (
        't0=$(cat /proc/{pid}/task/{tid}/schedstat 2>/dev/null | cut -d" " -f1); '
        'i=0; '
        'while [ $i -lt {polls} ]; do '
        'sleep 0.05; '
        'v=$(cat /proc/{pid}/task/{tid}/schedstat 2>/dev/null | cut -d" " -f1); '
        'if [ -n "$v" ] && [ "$v" != "$t0" ]; then echo ARKDPS_SCAN_PASS; break; fi; '
        'i=$((i+1)); done'
    ).format(pid=pid, tid=tid, polls=_WAIT_POLLS)
    try:
        output = str(mc.shell(command, timeout=timeout) or '')
    except Exception:
        return False
    return 'ARKDPS_SCAN_PASS' in output


class ThreadNameGuard:
    """Native-realm Frida session that renames Frida-created threads in the game."""

    def __init__(self, frida, remote, pid):
        self.frida = frida
        self.remote = remote
        self.pid = pid
        self.session = None
        self.script = None

    def attach(self):
        device = self.frida.get_device_manager().add_remote_device(self.remote)
        session = device.attach(self.pid, realm='native')
        try:
            script = session.create_script(GUARD_SOURCE)
            script.on('message', lambda *_args: None)
            script.load()
        except BaseException:
            try:
                session.detach()
            except Exception:
                pass
            raise
        self.session = session
        self.script = script

    def scan(self):
        script = self.script
        if script is None or getattr(script, 'is_destroyed', False):
            return
        try:
            script.post({'type': 'scan'})
        except Exception:
            pass

    def release(self):
        errors = {}
        for name, method, released in (('script', 'unload', 'is_destroyed'),
                                       ('session', 'detach', 'is_detached')):
            resource = getattr(self, name)
            if resource is None:
                continue
            try:
                if not getattr(resource, released, False):
                    if name == 'script' and getattr(self.session, 'is_detached', False):
                        pass
                    else:
                        getattr(resource, method)()
            except Exception as exc:
                if name == 'script' and getattr(self.session, 'is_detached', False):
                    setattr(self, name, None)
                else:
                    errors[name] = str(exc)
            else:
                setattr(self, name, None)
        if errors:
            raise RuntimeError('; '.join('%s: %s' % item for item in errors.items()))
