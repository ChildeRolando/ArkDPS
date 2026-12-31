"""Owned Android transport fixtures. No device discovery or bundled binaries."""
from pathlib import Path
from types import SimpleNamespace

from collector import CERTIFIED_ANDROID_BUILDS
from connection import VersionStatus
from event_probe import assemble_probe_source
from mumu import capture as arm64

ROOT = Path(__file__).resolve().parents[1]


class Target:
    process_instance = ('test-boot', 456)

    def __init__(self, pid):
        self.pid = pid
        self.calls = []
        self.staged = set()

    def shell(self, command, timeout):
        self.calls.append(command)
        if command.startswith('mkdir -m 755 '):
            directory = command.split()[3]
            assert directory not in self.staged
            self.staged.add(directory)
            return 'created\n'
        if command.startswith('chmod 555 '):
            name = command.split()[-1]
            assert name.rsplit('/', 1)[0] in self.staged
            return 'a' * 64 + '  ' + name + '\n'
        if command.startswith('rm -f '):
            directory = command.split()[5]
            assert command == f'rm -f {directory}/{arm64.BINARY} && rmdir {directory} && echo released'
            self.staged.remove(directory)
            return 'released\n'
        raise AssertionError(command)

    def adb(self, operation, local, remote, *, timeout):
        assert operation == 'push' and remote.rsplit('/', 1)[0] in self.staged
        assert Path(local).name == arm64.BINARY
        self.calls.append((operation, local, remote))


def install(monkeypatch, collector=None, *, pid=123):
    if collector is None:
        collector = SimpleNamespace(diagnostics=SimpleNamespace(connection_ok=True,
                                    version_status=VersionStatus.COMPATIBLE))
    collector.core = SimpleNamespace(mc=Target(pid))
    collector._check_process_identity = lambda: None
    collector.android_build = CERTIFIED_ANDROID_BUILDS[0]
    collector.diagnostics.version_actual = '2.7.91'
    bridge = (ROOT / 'mumu/arm64.js').read_bytes()
    writer = assemble_probe_source('mumu').audit()
    monkeypatch.setattr(arm64, 'material', lambda: arm64.Material(
        Path(arm64.BINARY), 'a'*64, bridge.decode('utf-8'), writer, arm64.digest(bridge)))
    return collector


def ready(pid=123, **changes):
    result = dict(ready=True, arch='arm64', native_process_pid=pid, interceptor='frida',
                  native_writer_sha256=assemble_probe_source('mumu').assembled_sha256,
                  native_android_worker_version=1, native_mark_scheduler_version=1, native_sampling_version=1,
                  mode_control_version=1, native_capture_pause_version=1, capture_pause_version=1,
                  terminal_read_version=1, event_queue_memory_version=1, queue_epoch=1,
                  effective_event_queue_memory_mib=1024)
    result.update(changes)
    return result


def stopped(epoch=1):
    return dict(native_quiet=True, active=0, error=None, queue_epoch=epoch)


def publication(sequence=42, *, epoch=1):
    return dict(version=1, closed_ticket='3', activity_begin='1', activity_end='2',
                token='3:1', sequence=sequence, epoch=epoch)


def evidence(sequence=42, *, pid=123, frame=31, fixed=11 << 32, epoch=1):
    identity = dict(zip(('controller','native','logger','stats','level'),
                        (hex(index << 16) for index in range(1, 6))))
    return dict(partial_damage_version=8, atomic_hp_settlement_version=8,
                native_publication=publication(sequence, epoch=epoch), native_generation=1,
                native_identity=identity, native_stage_id='stage_1', native_process_pid=pid, native_frame=frame,
                native_fixed_time=str(fixed), frame=frame, game_time=fixed / (1 << 32), active=0,
                active_hooks=[], damage_settlement_scope=1, sequence=sequence, epoch=epoch, queue_epoch=1)
