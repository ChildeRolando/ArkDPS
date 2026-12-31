"""Android-specific birth checks for the common native publication journal."""
import re

from connection import VersionStatus
from event_probe import MUMU_C8_CONTRACT, NativeJournalBinding, StreamGap, android_journal_identity


class AndroidBinding(NativeJournalBinding):
    platform = 'MuMu'
    contract = MUMU_C8_CONTRACT
    _admission = None

    def begin_session(self):
        """Pin the source across battles and queue resets, until the next attachment."""
        self._admission = None
        self._admission = self.identity()

    def identity(self):
        """Current authenticated process and build, without device I/O."""
        mc = self.collector.core.mc
        boot, ticks = mc.process_instance
        diagnostics = self.collector.diagnostics
        if (type(boot) is not str or not boot or ':' in boot or not boot.isascii()
                or type(ticks) is not int or ticks <= 0 or type(mc.pid) is not int or mc.pid <= 0
                or diagnostics.version_status != VersionStatus.COMPATIBLE
                or type(diagnostics.version_actual) is not str or not diagnostics.version_actual):
            raise StreamGap('MuMu 采集进程或客户端版本未通过校验')
        current = (mc.pid, boot, ticks), f'android:{diagnostics.version_actual}'
        if self._admission is not None and current != self._admission:
            raise StreamGap('MuMu 采集进程或客户端版本未通过校验')
        return current

    def _propose(self, values, generation):
        birth, build = self.identity()
        roots = values['native_identity']
        stage = values['native_stage_id']
        if (type(values['native_process_pid']) is not int or values['native_process_pid'] != birth[0]
                or type(stage) is not str or not stage or type(roots) is not dict
                or set(roots) != set(self._roots)
                or any(type(value) is not str or re.fullmatch(r'0x[1-9a-f][0-9a-f]{3,11}', value) is None
                       or not 0x10000 <= int(value, 16) <= 0x7fffffffffff or int(value, 16) % 8
                       for value in roots.values())):
            raise StreamGap('MuMu 采集进程、关卡或战局对象不完整')
        identity = tuple(int(roots[name], 16) for name in self._roots)
        # The guarded counter reader independently creates this exact key.
        # Only the matching ingested sample may commit this proposal.
        session = ':'.join(map(str, (*birth[1:], birth[0], identity[0], identity[3], identity[4])))
        scope = dict(process_instance=birth, stage=stage, identity=identity)
        previous = self._generation_bindings.get(generation)
        if previous is not None and any(previous[key] != value for key, value in scope.items()):
            raise StreamGap('MuMu 原生事件世代的进程、关卡或对象已变化')
        return dict(native_session=session, source_build=build), scope

    def _verified_birth(self, sample, mark):
        birth, build = self.identity()
        if (mark['native_process_pid'] != birth[0] or mark['source_build'] != build
                or not android_journal_identity(sample, mark)):
            raise StreamGap('MuMu 终局凭据与已确认的采样不匹配')
        return birth

    def _birth_matches(self, birth, mark):
        self.collector._check_process_identity()
        return self.identity() == (birth, mark['source_build'])

    def _proposal_matches(self, candidate, sample, mark, birth):
        return (candidate['process_instance'] == birth and candidate['source_build'] == mark['source_build']
                and candidate['stage'] == mark['native_stage_id']
                and candidate['identity'] == tuple(int(mark['native_identity'][key], 16) for key in self._roots)
                and android_journal_identity(sample, mark))
