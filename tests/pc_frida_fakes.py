"""Exercise real PC staging and ownership with an inert image and a fake pipe."""
from hashlib import sha256
import json
from pathlib import Path

from native_pc import native_hook_source as hooks
from native_pc.frida_capture import capture_script


class FridaCore:
    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / 'controlled core'
        self.root.mkdir()
        self.binary = self.root / hooks.DLL_NAME
        self.binary.write_bytes(b'controlled PC capture core, never loaded')
        self.binary.with_suffix('.build.json').write_text(
            json.dumps({'sha256': sha256(self.binary.read_bytes()).hexdigest()}), encoding='utf-8')
        monkeypatch.setattr(hooks, 'native_hook_binary', lambda root: self.binary)
        self.on_request = None
        self.pipes = []

    def bind(self, observer, calls=None):
        observer.runtime_dir = self.root / 'sessions'
        observer.pipe_factory = lambda name, pid, **kwargs: _Pipe(self, observer, calls, name, pid)
        return observer

    def check_script(self, source):
        prefix = 'const capturePath = '
        assert source.startswith(prefix)
        path = Path(json.loads(source.split(';\n', 1)[0][len(prefix):]))
        assert path.parent.parent == self.root / 'sessions'
        assert path.read_bytes() == self.binary.read_bytes()
        assert source == capture_script(path)
        assert 'new CModule(' in source and 'Interceptor.attach(' in source
        assert 'arkdps-event-request' not in source and 'onEnter: callbacks.incoming' in source
        assert 'onLeave: callbacks.outgoing' in source

    @staticmethod
    def loaded(pid):
        return dict(type='send', payload=dict(frida_capture=1, pid=pid, arch='x64'))


class _Pipe(hooks.NativePipe):
    def __init__(self, core, observer, calls, name, pid):
        self.core, self.observer, self.calls = core, observer, calls
        self.pid = pid
        self._poisoned = False
        self.handle = object()
        if observer._config is not None:
            self.config = json.loads(observer._config.read_text(encoding='utf-8'))
        else:
            self.config = next(p.config for p in core.pipes if p.config['pipe'] == name)
        assert self.config['interceptor'] == 'frida'
        assert self.config['source'] and self.config['pipe'] == name
        assert self.config['process_instance'] == list(observer.collector.process.process_instance)
        assert self.config['process_instance'][0] == pid
        core.pipes.append(self)

    def close(self):
        self.handle = None

    def request(self, operation, **arguments):
        assert self.handle is not None
        if self.calls is not None:
            self.calls.append(operation)
        if operation == 'initialize':
            assert arguments['token'] == self.config['token']
            assert arguments['event_queue_memory_mib'] == self.observer.configured_event_queue_memory_mib
        if operation == 'resume' or operation == 'stop' and 'token' in arguments:
            assert arguments['token'] == self.config['token']
        if self.core.on_request is not None:
            reply = self.core.on_request(operation, arguments)
            if reply is not None:
                return reply
        if operation == 'initialize':
            return dict(provider=hooks.PROVIDER, protocol=hooks.PROTOCOL,
                        ready=dict(ready=True, arch='x64', interceptor='frida'),
                        transport_resume_version=1, transport_resume_select_version=1, queue_epoch=1)
        if operation == 'select_transport_resume':
            assert arguments['queue_epoch'] == arguments['transport_resume_version'] == 1
            return dict(transport_resume_version=1, queue_epoch=1)
        if operation == 'resume':
            return dict(transport_resume_version=1, transport_resume_select_version=1,
                        queue_epoch=1, acknowledged=arguments['ack_upper'],
                        delivered=arguments['ack_upper'], sequence_floor=0)
        if operation == 'stop':
            return dict(native_quiet=True, active=0)
        if operation == 'ack':
            return dict(acknowledged=arguments['sequence'], queue_epoch=1)
        assert operation in ('mark', 'read')
        return dict(native_generation=1, native_frame=7, frame=7, game_time=2.0,
                    native_fixed_time=str(2 << 32), native_process_pid=self.pid,
                    native_identity={'controller': '0x1'}, native_stage_id='test-stage',
                    sequence=1, events=[], partial_damage_version=8, atomic_hp_settlement_version=8,
                    queue_epoch=1)
