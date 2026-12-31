"""Bind the lifetime of one MuMu event consumer to the existing device service."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import tempfile

from frida_provision import DEFAULT_SERVER
from collector import BattleChanged, SampleUnavailable, UnsupportedVersion
from event_probe import ObserverPending


@contextmanager
def exclusive_observer(pid):
    # Keep the same lock and offset as earlier clients. Closing the handle
    # (including OS cleanup on process exit) also releases the byte lock.
    path = Path(tempfile.gettempdir()) / 'arkdps-mumu-observer-start.lock'
    with path.open('a+b') as lock:
        lock.seek(pid)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


# Read only the identity and offset of agent mappings. A single file can
# occupy many VMAs. Separate loads can also map the *same* file twice.
_MAPS = r"""awk '$2 ~ /x/ { executable=1 }
    /[\/:]frida-agent(-[[:alnum:]_]+)?\.so( \(deleted\))?$/ {
        print $3, $4, $5, $6, ($7 == "(deleted)" ? "deleted" : "linked")
    }
    END { if (executable) print "end" }' /proc/%d/maps && echo complete"""
_ARM = re.compile(r'/data/local/tmp/(arkdps-frida-[0-9a-f]{32})/frida-agent-arm64\.so')


@dataclass(frozen=True)
class Agent:
    directory: str
    inode: int
    mappings: tuple


def mapped_agent(mc):
    lines = mc.shell(_MAPS % int(mc.pid), timeout=5).strip().splitlines()
    if lines[-2:] != ['end', 'complete']:
        raise ObserverPending('map_incomplete')
    if len(lines) == 2:
        return None
    files = {}
    headers = []
    for line in lines[:-2]:
        fields = line.split()
        if len(fields) != 5:
            raise ObserverPending('map_invalid')
        offset, dev, inode, path, state = fields
        if not re.fullmatch('[0-9a-f]+', offset) or not inode.isdecimal() or int(inode) <= 0:
            raise ObserverPending('map_invalid')
        if path == '/memfd:frida-agent-64.so':
            kind = 'native'  # memfd is normally marked deleted
        elif (match := _ARM.fullmatch(path)) and state == 'linked':
            kind = 'arm'
            directory = match[1]
        else:
            raise ObserverPending('owner_unknown', '已有代理不属于当前可核实的事件服务。')
        if files.setdefault(kind, (dev, inode, path)) != (dev, inode, path):
            raise ObserverPending('multiple_agents', '游戏内存在多组事件代理。')
        if int(offset, 16) == 0:
            headers.append(kind)
    if sorted(headers) != ['arm', 'native']:
        raise ObserverPending('agent_incomplete', '无法确认游戏内只有一组事件代理。')
    return Agent(directory, int(files['arm'][1]), tuple(lines[:-2]))


def _service(mc, remote, agent):
    """Resolve the actual forward and listening process, never just a live port."""
    host, _, port = remote.rpartition(':')
    if host not in ('127.0.0.1', 'localhost') or not port.isdecimal():
        raise ObserverPending('route_unknown')
    routes = mc.adb_host('forward', '--list', timeout=5).decode('utf-8').splitlines()
    routes = [r.split() for r in routes if r.split()[1:2] == ['tcp:' + port]]
    if len(routes) != 1 or len(routes[0]) != 3 or routes[0][0] != mc.adb_serial:
        raise ObserverPending('route_changed', '事件端口尚未绑定到当前模拟器。')
    match = re.fullmatch(r'tcp:([0-9]{1,5})', routes[0][2])
    if not match:
        raise ObserverPending('route_unknown')
    address = '127.0.0.1:' + match[1]
    listeners = mc.shell("netstat -lntp 2>/dev/null | awk '$4 == \"" + address +
                         "\" && $6 == \"LISTEN\" {print $7}'", timeout=5).strip()
    listener = re.fullmatch(r'([1-9][0-9]*)/' + re.escape(DEFAULT_SERVER), listeners)
    if not listener:
        raise ObserverPending('service_missing', '正在等待原事件服务恢复连接。')
    pid = int(listener[1])
    # A fresh server generates a new --directory even when it wins the
    # identical port. Require that its linked ARM image is still the one
    # mapped in this game. The directory comes from a strict fullmatch.
    details = mc.shell(
        f"awk '{{print $22}}' /proc/{pid}/stat && "
        f"stat -Lc '%i' /data/local/tmp/{agent.directory}/frida-agent-arm64.so && "
        f"tr '\\000' '\\n' </proc/{pid}/cmdline && echo complete", timeout=5).strip().splitlines()
    if (len(details) != 8 or not details[0].isdecimal() or details[1] != str(agent.inode)
            or details[2].rsplit('/', 1)[-1] != DEFAULT_SERVER
            or details[3:] != ['--directory', agent.directory, '-l', address, 'complete']):
        raise ObserverPending('service_changed', '当前连接的事件服务与游戏内的代理不匹配。')
    return (mc.adb_serial, address, pid, int(details[0]), agent)


class ObserverLease(ExitStack):
    """One consumer until unload AND detach, including retryable cleanup."""
    def __init__(self, collector, remote):
        super().__init__()
        self.collector, self.remote = collector, remote
        pid = int(collector.core.mc.pid)
        try:
            self.enter_context(exclusive_observer(pid))
        except OSError as exc:
            raise ObserverPending('observer_busy', '另一个采集器正在使用事件观察器。') from exc

    def _identity(self):
        try:
            self.collector._check_process_identity()
        except (BattleChanged, UnsupportedVersion):
            raise
        except SampleUnavailable as exc:
            raise ObserverPending('inspection_failed', '暂时无法核实游戏进程。') from exc

    def _inspect(self):
        mc = self.collector.core.mc
        self._identity()
        try:
            agent = mapped_agent(mc)
            return _service(mc, self.remote, agent) if agent else None
        except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
            raise ObserverPending('inspection_failed') from exc
        finally:
            self._identity()

    def check(self):
        self.owner = self._inspect()
        return 'reuse' if self.owner else 'first'

    def recheck(self):
        """A detached session is never permission to start a second provider."""
        if self.owner is None or self._inspect() != self.owner:
            raise ObserverPending('ownership_changed', '正在等待原事件服务恢复连接。')
        return 'reuse'

    def confirm(self):
        # First connections have no pre-start mappings. Pin the identity
        # before granting readiness, also checking continuity on reuse.
        current = self._inspect()
        if current is None or (self.owner is not None and self.owner != current):
            raise ObserverPending('ownership_changed', '无法确认连接前后的事件服务归属。')
        self.owner = current
