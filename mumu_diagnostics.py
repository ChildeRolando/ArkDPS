"""Bounded post-loss Android evidence. Only enum summaries leave this module."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from threading import Event

from collector import ProcessChanged
from tools.enemy_health.memcore import KNOWN_GAME_PACKAGES

# Android ApplicationExitInfo reason numbers. In particular, a signal by itself
# does not prove an application crash (it may be a kill by the OS).
_EXITS = {1: 'self_exit', 2: 'signaled', 3: 'low_memory', 4: 'java_crash', 5: 'native_crash',
          6: 'anr', 7: 'system', 8: 'system', 9: 'system', 10: 'user_requested',
          11: 'user_requested', 12: 'system', 13: 'system', 14: 'system', 15: 'system', 16: 'system'}
_SIGNALS = {4: 'ill', 5: 'trap', 6: 'abrt', 7: 'bus', 8: 'fpe', 9: 'kill', 11: 'segv'}
_FIELDS = {
    'mumu_exit': {*_EXITS.values(), 'unknown', 'still_running', 'unverified'},
    'mumu_stage': {'connecting', 'waiting', 'attaching', 'idle', 'playing', 'finalizing', 'unknown'},
    'mumu_observer': {'disabled', 'waiting', 'attaching', 'ready', 'failed', 'detached', 'unknown'},
    'mumu_android': {'12', '15', 'other', 'unknown'},
    'mumu_evidence': {'exit_info', 'crash_log', 'both', 'process_check', 'unavailable', 'conflict'},
    'mumu_signal': {*_SIGNALS.values(), 'other'},
    'mumu_module': {'unity', 'il2cpp', 'translator', 'runtime', 'observer', 'system', 'other'},
    'mumu_thread': {'observer', 'unity', 'runtime', 'other'},
    'mumu_attach': {'first_in_worker', 'repeat_in_worker'},
    'mumu_agent': {'first', 'reuse', 'conflict', 'waiting'},
    'mumu_since_ready': {'under_5s', '5_to_30s', 'over_30s'},
}
_REQUIRED = frozenset(('mumu_exit', 'mumu_stage', 'mumu_observer', 'mumu_android', 'mumu_evidence'))


def _agent_state(kind, data):
    # The worker may have just started even though the original service
    # still owns the game's agent. Never infer this from the attempt count.
    if type(data) is not dict:
        return None
    if kind == 'observer_starting':
        mode = data.get('agent')
        return mode if mode in ('first', 'reuse') else None
    code = data.get('code')
    if code in ('service_changed', 'ownership_changed', 'multiple_agents', 'route_changed'):
        return 'conflict'
    if code in ('owner_unknown', 'map_incomplete', 'map_invalid', 'agent_incomplete', 'route_unknown',
                'service_missing', 'observer_busy', 'inspection_failed', 'endpoint_unavailable'):
        return 'waiting'
    return None


def clean_details(details):
    if (type(details) is not dict or not _REQUIRED <= details.keys()
            or any(type(v) is not str or v not in _FIELDS.get(k, ()) for k, v in details.items())):
        return None
    return dict(details)


def save_incident(directory, run_id, utc, details):
    """One replace-only local receipt, never an input to automatic experience counters."""
    safe = clean_details(details)
    if not safe or not re.fullmatch('[a-f0-9]{32}', run_id or ''):
        return
    stamp = datetime.fromisoformat(utc.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        return
    record = dict(schema=1, desktop_run_id=run_id, utc=stamp.astimezone(timezone.utc).isoformat(), details=safe)
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    destination = directory / 'mumu-last-incident.json'
    temp = tempfile.NamedTemporaryFile(dir=directory, mode='w', encoding='utf-8', delete=False)
    name = Path(temp.name)
    try:
        with temp:
            json.dump(record, temp)
        os.replace(name, destination)
    finally:
        name.unlink(missing_ok=True)


def _exit_info(text, package, pid, zone, start, end):
    # Exit history also contains isolated services and WebView subprocesses.
    # Never borrow their death, or a previous use of the same numeric PID.
    records = []
    for chunk in re.split(r'(?m)^\s*ApplicationExitInfo #\d+:\s*', text)[1:]:
        fields = dict(re.findall(r'(?m)^[ \t]*(timestamp|pid|process|reason|status)=([^\r\n]*)', chunk))
        if fields.get('process') != package or fields.get('pid') != str(pid):
            continue
        try:
            stamp = datetime.strptime(fields['timestamp'] + zone, '%Y-%m-%d %H:%M:%S.%f%z').timestamp()
            code = int(fields['reason'].split()[0])
        except (KeyError, IndexError, ValueError, OverflowError):
            continue
        if not start <= stamp <= end:
            continue
        reason = _EXITS.get(code, 'unknown')
        status = fields.get('status', '')
        signal = (int(status) if reason in ('native_crash', 'signaled')
                  and re.fullmatch(r'[1-9][0-9]?', status) else None)
        records.append((reason, signal))
    return records


def _thread(name):
    name = name.lower()
    if name.startswith('frida-'):
        return 'observer'
    if name.startswith(('unity', 'gfxdevice')):
        return 'unity'
    if name.startswith(('signal catcher', 'jit thread', 'heapthread', 'finalizer')):
        return 'runtime'
    return 'other'


def _module(frame):
    name = frame.split()[0].rsplit('/', 1)[-1].lower()
    if name in ('libunity.so', 'libil2cpp.so'):
        return name[3:-3]
    if name in ('libhoudini.so', 'libndk_translation.so'):
        return 'translator'
    if name.startswith(('frida-agent', 'libfrida-')):
        return 'observer'
    if name in ('libart.so', 'libandroid_runtime.so'):
        return 'runtime'
    if name in ('libc.so', 'libm.so', 'libdl.so', 'libc++.so', 'linker64'):
        return 'system'
    return 'other'


_LOG_LINE = re.compile(r'^\s*(\d{9,12}\.\d+) +(\d+) +(\d+) +[FE] +(DEBUG|AndroidRuntime|CRASH) *: *(.*)$')
_NATIVE = re.compile(r'pid: *(\d+), *tid: *([1-9]\d*), *name: *(.*?) +>>> ([\w.]+) <<<')
_JAVA = re.compile(r'Process: ([\w.]+), PID: (\d+)')


def _log_records(text, package, pid, start, end, *, main):
    """Keep transient fault thread and time only to correlate the two buffers."""
    writers, java, records = {}, {}, []
    for line in text.splitlines():
        match = _LOG_LINE.match(line)
        if not match:
            continue
        when, writer, tid, tag, message = match.groups()
        if (tag == 'CRASH') != main:
            continue
        stamp = float(when)
        if not start <= stamp <= end:
            continue
        key = (writer, tid)
        if tag == 'AndroidRuntime':
            if message.startswith('FATAL EXCEPTION:'):
                java[key] = stamp
            elif (hit := _JAVA.fullmatch(message)) is not None:
                if (writer == hit[2] == str(pid) and hit[1] == package
                        and 0 <= stamp - java.get(key, 0) <= 2):
                    records.append((stamp, tid, {'exit': 'java_crash'}))
                java.pop(key, None)
            continue
        if message.startswith(('*** ***', 'pid:')):
            writers.pop(key, None)
            hit = _NATIVE.fullmatch(message)
            # Android's DEBUG dumper is a different process. Unity's main-buffer
            # CRASH entry must instead come from the exact faulting app thread.
            if (hit and hit[4] == package and hit[1] == str(pid)
                    and (not main or key == (hit[1], hit[2]))):
                writers[key] = stamp, hit[2], {'exit': 'native_crash', 'thread': _thread(hit[3])}
            continue
        if key not in writers:
            continue
        first, fault_tid, record = writers[key]
        if not 0 <= stamp - first <= 3:
            continue
        if sig := re.match(r'signal +([1-9]\d?) +\(([^)]*)\)', message):
            number = int(sig[1])
            if main and (number not in _SIGNALS or sig[2] != 'SIG' + _SIGNALS[number].upper()):
                writers.pop(key, None)
                continue
            if 'signal' in record:
                # Two signals under one header cannot own the same stack.
                records.append((first, fault_tid, {'exit': 'native_crash', 'signal': number}))
                writers.pop(key, None)
                continue
            record['signal'] = number
            records.append((first, fault_tid, record))
        elif 'signal' in record and (frame := re.match(r'#00 +pc +[\da-fA-F]+ +(\S+)', message)):
            record['module'] = _module(frame[1])
            writers.pop(key, None)
    return records


def _crash_log(text, package, pid, start, end, *, main=''):
    system = _log_records(text, package, pid, start, end, main=False)
    app = _log_records(main, package, pid, start, end, main=True)
    if len(system) == len(app) == 1:
        at, tid, dump = system[0]
        logged, thread, local = app[0]
        # A single fault may be reported twice. Keep incompatible or duplicate
        # candidates separate so classify() rejects them as conflicting.
        if (tid == thread and abs(at - logged) <= 3
                and all(dump[k] == local[k] for k in dump.keys() & local.keys())):
            return [dict(dump, **local)]
    return [record for _, _, record in system + app]


def classify(exits, crashes):
    if len(exits) > 1 or len(crashes) > 1:
        return dict(mumu_exit='unknown', mumu_evidence='conflict')
    reason, signal = exits[0] if exits else ('unknown', None)
    crash = crashes[0] if crashes else None
    if crash:
        if ((reason not in ('unknown', 'signaled', crash['exit']))
                or (signal and crash.get('signal') and signal != crash['signal'])):
            return dict(mumu_exit='unknown', mumu_evidence='conflict')
        matching_signal = reason == 'signaled' and signal and signal == crash.get('signal')
        evidence = 'both' if reason == crash['exit'] or matching_signal else 'crash_log'
        reason, signal = crash['exit'], crash.get('signal')
    else:
        evidence = 'exit_info' if exits else 'process_check'
    facts = dict(mumu_exit=reason, mumu_evidence=evidence)
    if signal:
        facts['mumu_signal'] = _SIGNALS.get(signal, 'other')
    if crash:
        for key in ('module', 'thread'):
            if key in crash:
                facts['mumu_' + key] = crash[key]
    return facts


@dataclass(frozen=True)
class Target:
    adb: str
    serial: str
    package: str
    pid: int
    boot: str
    birth: int

    @classmethod
    def bound(cls, session):
        collector = getattr(session, 'collector', None)
        mc = getattr(getattr(collector, 'core', None), 'mc', None)
        pair = getattr(mc, 'process_instance', None)
        package, pid = getattr(mc, 'package', None), getattr(mc, 'pid', None)
        adb, serial = getattr(collector, 'adb_path', None), getattr(collector, 'serial', None)
        if (package not in KNOWN_GAME_PACKAGES or not adb or not serial or type(pid) is not int or pid <= 0
                or not isinstance(pair, tuple) or len(pair) != 2 or type(pair[0]) is not str
                or len(pair[0]) != 36 or type(pair[1]) is not int or pair[1] <= 0):
            return None
        return cls(str(adb), serial, package, pid, *pair)

    def shell(self, command):
        # This post-loss diagnostic owns no sampler channel or port forwarding.
        result = subprocess.run([self.adb, '-s', self.serial, 'shell', command], timeout=1.2,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return result.stdout[:262144].decode('utf-8', errors='replace') if result.returncode == 0 else ''


def collect(target, lost_at, last_alive, confirmed, *, shell=None):
    """No device access until a real loss. Only examine a bound primary process."""
    read = shell or target.shell
    unknown = dict(mumu_android='unknown', mumu_exit='unknown' if confirmed else 'unverified',
                   mumu_evidence='unavailable')
    # Use the guest's own wall clock and time zone. Its boot ID and process
    # birth must match the connection, even when an emulator reuses a PID.
    try:
        header = read("date '+%s %z'; getprop ro.build.version.release; "
                      "cat /proc/sys/kernel/random/boot_id; "
                      f"cat /proc/{target.pid}/stat 2>/dev/null || "
                      f"{{ test -d /proc/{target.pid} && echo unreadable || echo absent; }}").splitlines()
        if len(header) != 4 or header[2].strip() != target.boot:
            return unknown
        epoch, zone = header[0].split()
        if not epoch.isdecimal() or not re.fullmatch(r'[+-]\d{4}', zone):
            return unknown
        release = header[1].partition('.')[0]
        android = release if release in ('12', '15') else 'other' if release.isdecimal() else 'unknown'
        unknown.update(mumu_android=android)
        if header[3] not in ('absent', 'unreadable'):
            if (header[3].split(' ', 1)[0] != str(target.pid) or ')' not in header[3]):
                return unknown
            fields = header[3].rsplit(')', 1)[1].split()
            # Zombies still have the original PID and start tick after a fatal signal.
            if int(fields[19]) == target.birth and fields[0] not in ('Z', 'X', 'x'):
                return dict(unknown, mumu_exit='unknown' if confirmed else 'still_running',
                            mumu_evidence='conflict' if confirmed else 'process_check')
        elapsed = time.monotonic() - lost_at
        if not 0 <= elapsed <= 30:
            return unknown
        when = int(epoch) - elapsed
        start = when - (min(120., max(1., lost_at - last_alive)) if last_alive > 0 else 1.) - 1
        end = when + 3
        # Filter at source. No unbounded dumps, app-private data, tombstone
        # files, stack text, exception messages or uploaded Android logs.
        try:
            history = read(f"dumpsys activity exit-info {target.package} | "
                           "grep -E 'ApplicationExitInfo #|^[[:space:]]*(timestamp|pid|process|reason|status)=' "
                           "| head -c 131072")
        except (OSError, subprocess.TimeoutExpired):
            history = ''
        exits = _exit_info(history, target.package, target.pid, zone, start, end)
        # A long native backtrace can push the identifying header out of a
        # fixed line tail. Use the same bounded device-time window as exit-info.
        try:
            crash = read(f"logcat -b crash -d -T {int(start)}.000 -v epoch DEBUG:F AndroidRuntime:E '*:S' | "
                         "grep -E ' (DEBUG|AndroidRuntime) *: *(pid:|signal |#00 +pc |FATAL EXCEPTION:|Process:|[*]{3} )' "
                         "| head -c 65536")
        except (OSError, subprocess.TimeoutExpired):
            crash = ''
        # Some Unity failures leave only REASON_SIGNALED and an empty crash
        # buffer. Never request an unrestricted main log or persist its text.
        try:
            main = read(f"logcat -b main --pid={target.pid} -d -T {int(start)}.000 -v epoch CRASH:E '*:S' | "
                        "grep -E ' CRASH *: *(pid:|signal |#00 +pc |[*]{3} )' | head -c 65536")
        except (OSError, subprocess.TimeoutExpired):
            main = ''
        matches = _crash_log(crash, target.package, target.pid, start, end, main=main)
        if not exits and not matches and not confirmed:
            return unknown
        return dict(mumu_android=android, **classify(exits, matches))
    except (IndexError, ValueError, OSError, subprocess.TimeoutExpired):
        return unknown


class IncidentMonitor:
    """Bounded independent post-loss collection and single-owner journal handoff."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.jobs = deque()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mumu-exit')
        self.attempts = deque(maxlen=16)
        self.reset(False)
        self._last_terminal = None

    def reset(self, enabled):
        self.observation = 'waiting' if enabled else 'disabled'
        self.ready_at = self.attach = self.agent = None
        self.reported = False
        self.detached = None

    def observe(self, kind, session, data=None):
        if kind in ('observer_starting', 'observer_waiting'):
            self.agent = _agent_state(kind, data)
            self.attach = self.ready_at = self.detached = None
        if kind == 'observer_waiting':
            self.observation = 'waiting'
            return
        if kind == 'observer_starting':
            target = Target.bound(session)
            if target:
                self.attach = 'repeat_in_worker' if target in self.attempts else 'first_in_worker'
                self.attempts.append(target)
            self.observation = 'attaching'
        elif kind == 'observer_ready':
            self.observation = 'ready'
            self.ready_at = time.monotonic()
        elif kind in ('observer_error', 'observer_snapshot_fallback'):
            self.observation = 'failed'

    def lost(self, session, state, error=None, *, connecting=False, detached=False):
        target = Target.bound(session)
        if not target or self.reported or (detached and self.detached):
            return
        lost_at = time.monotonic()
        stamp = datetime.now(timezone.utc).isoformat()
        if self.detached:
            # An observer disconnect and the very next PID check often describe
            # one failure. Keep the original stage, even if the observer is now retired.
            since, confirmation = self.detached
            if lost_at - since < .6:
                if isinstance(error, ProcessChanged):
                    confirmation.set()
                self.reported = True
                return
        if len(self.jobs) >= 2:
            return
        confirmed = Event()
        if isinstance(error, ProcessChanged):
            confirmed.set()
        if detached:
            self.detached = (lost_at, confirmed)
        else:
            self.reported = True
        live = getattr(session.collector, 'last_pid_check', lost_at)
        if type(live) not in (int, float) or not math.isfinite(live):
            live = lost_at
        observer = getattr(session, 'observer', None)
        mode = self.observation
        if getattr(observer, 'target_detached', False):
            mode = 'detached'
        elif getattr(session, 'event_status', None) == 'attaching':
            mode = 'attaching'
        attaching = mode == 'attaching' or (self.attach and self.ready_at is None and connecting)
        stage = ('attaching' if attaching else 'connecting' if connecting else
                 'waiting' if mode == 'waiting' else state if state in ('playing', 'finalizing') else 'idle')
        facts = dict(mumu_stage=stage, mumu_observer=mode)
        if self.attach:
            facts['mumu_attach'] = self.attach
        # A loss during a new attempt's preflight can precede observer_starting.
        # Do not attach the prior wait reason to that new attempt.
        if self.agent and (self.agent in ('waiting', 'conflict')) == (mode == 'waiting'):
            facts['mumu_agent'] = self.agent
        if self.ready_at is not None and mode in ('ready', 'failed', 'detached'):
            delta = lost_at - self.ready_at
            facts['mumu_since_ready'] = 'under_5s' if delta < 5 else '5_to_30s' if delta <= 30 else 'over_30s'
        self.jobs.append(self.executor.submit(self._read, target, lost_at, live, confirmed, stamp, facts))

    def _read(self, target, lost_at, live, confirmed, stamp, facts):
        # Allow Android to finish writing the crash record off the sampling thread.
        if self._last_terminal == target:
            return None
        time.sleep(max(0., lost_at + .6 - time.monotonic()))
        details = dict(facts, **collect(target, lost_at, live, confirmed.is_set()))
        # One executor owns this state. Once Android has identified an exit for
        # this birth, a later teardown cannot replace it with weaker evidence.
        if (details['mumu_exit'] != 'unknown' and
                details['mumu_evidence'] in ('exit_info', 'crash_log', 'both')):
            self._last_terminal = target
        run_id = os.environ.get('ARKDPS_DESKTOP_RUN_ID')
        try:
            save_incident(self.directory, run_id, stamp, details)
        except OSError:
            pass
        return dict(utc=stamp, details=details)

    def drain(self, write, *, closing=False):
        if closing:
            self.executor.shutdown(wait=False)
        while self.jobs and self.jobs[0].done():
            job = self.jobs.popleft()
            if not job.cancelled() and job.exception() is None and job.result() is not None:
                write('mumu_incident', job.result())
