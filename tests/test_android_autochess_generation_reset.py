"""Android C8 AutoChess clock resets advance generation within one battle session."""
from types import SimpleNamespace

import pytest

from connection import ConnectionDiagnostics, DetectionStatus, VersionStatus
from mumu.binding import AndroidBinding
from test_android_autochess_acquisition import AndroidAutoChessBattle


class _Collector:
    def __init__(self):
        self.core = SimpleNamespace(mc=SimpleNamespace(
            process_instance=('fixture-boot', 100), pid=77))
        self.diagnostics = ConnectionDiagnostics(
            platform='mumu', status=DetectionStatus.READY_UNIQUE,
            connection_ok=True, version_actual='2.7.91',
            version_status=VersionStatus.COMPATIBLE)


class _AndroidC8Fixture(AndroidAutoChessBattle):
    def __init__(self):
        super().__init__()
        self.roots_hex = {key: hex(value) for key, value in self.roots.items()}
        self.session = ':'.join(map(str, (
            *self.process.process_instance, self.process.pid,
            self.roots['controller'], self.roots['stats'], self.roots['level'])))

    def packet(self, generation, *, frame, fixed, phase=None, round_=None, stage=None):
        when = int(fixed) / (1 << 32)
        if phase is not None:
            self.phase = phase
        if round_ is not None:
            self.round = round_
        self.frame, self.when = frame, when
        highlight = dict(self.mark())
        if 'native_autochess_context' in highlight:
            highlight['native_autochess_context'] = dict(
                highlight['native_autochess_context'], frame=frame, game_time=when,
                phase=self.phase, round=self.round)
        highlight.update(
            native_identity=dict(self.roots_hex), native_process_pid=self.process.pid,
            native_stage_id=stage or self.stage, native_generation=generation,
            native_session=self.session, source_build='android:2.7.91',
            frame=frame, native_frame=frame, game_time=when,
            native_fixed_time=str(int(fixed)), active_hooks=[],
            damage_settlement_scope=1)
        return highlight

    def snapshot(self):
        sample = dict(self.read(), battle_metadata=self.metadata())
        sample.update(native_session=sample['session'])
        return sample


def _accepted(binding, fixture, generation, *, frame, fixed, phase=4, round_=2):
    mark = fixture.packet(generation, frame=frame, fixed=fixed, phase=phase, round_=round_)
    bound = binding.bind('mark', mark)
    assert binding.remember_verified_mark(fixture.snapshot(), bound)
    return bound


def test_android_c8_binding_admits_proven_round_clock_reset_generation():
    fixture = _AndroidC8Fixture()
    binding = AndroidBinding(_Collector())
    _accepted(binding, fixture, 0, frame=10, fixed=1 << 31, round_=1)
    session = fixture.session
    assert binding.session_generations == {session: 0}

    # The same Android BattleController is reused by the next AutoChess round.
    # The JS producer advances native_generation on the guarded clock reset;
    # roots, process and the collector session remain identical.
    reset = fixture.packet(1, frame=0, fixed=0, phase=4, round_=2)
    bound = binding.bind('mark', reset)
    assert bound['native_generation'] == 1 and bound['native_session'] == session
    assert 'native_session' in bound and bound['native_session'] == fixture.session

    # Confirmation and bounded reads before ingestion keep the admitted reset,
    # even after the new round's clock has already advanced above zero.
    confirm = fixture.packet(1, frame=20, fixed=20 << 32, phase=4, round_=2)
    assert binding.bind('mark', dict(confirm))['native_generation'] == 1

    # Ingestion commits the bijection for the new generation.
    commit = fixture.packet(1, frame=20, fixed=20 << 32, phase=4, round_=2)
    assert binding.remember_verified_mark(fixture.snapshot(), binding.bind('mark', commit))
    assert binding.generation_sessions[1] == session
    assert binding.session_generations[session] == 1
    assert binding._accepted_clock == (20, 20 << 32)

    # A stale old-generation mark cannot be replayed after the new one committed.
    with pytest.raises(RuntimeError, match='新事件世代'):
        binding.bind('mark', fixture.packet(
            0, frame=21, fixed=21 << 32, phase=4, round_=2))

    # Later rounds can reset again with the same proven scope and a fresh clock.
    second = fixture.packet(2, frame=0, fixed=0, phase=4, round_=3)
    assert binding.bind('mark', second)['native_generation'] == 2
    assert binding.remember_verified_mark(
        fixture.snapshot(), binding.bind('mark', second))
    assert binding.generation_sessions[2] == session
    assert binding.session_generations[session] == 2


def test_android_c8_binding_rejects_unproven_generation_reassignment():
    fixture = _AndroidC8Fixture()
    binding = AndroidBinding(_Collector())
    _accepted(binding, fixture, 0, frame=10, fixed=1 << 31, round_=1)

    # A higher generation without a regressed clock is not a reuse of the
    # same battle object and must still be rejected.
    with pytest.raises(RuntimeError, match='新事件世代'):
        binding.bind('mark', fixture.packet(1, frame=11, fixed=12 << 32, phase=4, round_=2))

    # Even a clock reset cannot change the stage under the same session/generation.
    with pytest.raises(RuntimeError, match='新事件世代'):
        binding.bind('mark', fixture.packet(
            1, frame=0, fixed=0, phase=4, round_=2, stage='Activities/ACT3AUTOCHESS/other'))

    # Once the new generation is committed, its predecessor cannot return even
    # with the reset clock that originally opened it.
    reset = fixture.packet(1, frame=0, fixed=0, phase=4, round_=2)
    assert binding.remember_verified_mark(fixture.snapshot(), binding.bind('mark', reset))
    with pytest.raises(RuntimeError, match='新事件世代'):
        binding.bind('mark', fixture.packet(0, frame=0, fixed=0, phase=4, round_=1))
