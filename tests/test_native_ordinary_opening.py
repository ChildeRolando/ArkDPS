"""An already late PC opening must fail closed without walking ordinary counters."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

import native_pc_collector as native
from battle_lifecycle import BattleRuntime
from event_capture import CaptureRetry
from event_observer import ObserverStatus
from event_probe import BarrierBusy
from metrics import TimingWindow
from native_pc.native_hook_source import NativeHookEventProbe
from native_pc import probe_native_pc_battle as battle
from test_native_pc_autochess_collector_gate import fixture, ROOTS, ROOT_VALUES
from test_native_pc_battle_probe import runtime as pc_runtime
from test_native_pc_collector import sample as ordinary_sample
from test_native_pc_event_identity_sampling import readers
from test_native_sampling_acquisition import mark as checkpoint
from test_probe_native_pc_flow import fixture as game_flow


STAGE = 'Activities/ACT11D0/level_act11d0_08'


def ordinary(tmp_path, monkeypatch):
    collector, process, source, commits, _ = fixture(tmp_path, stage=STAGE, failed_field=None)
    probe = NativeHookEventProbe(collector)
    probe.status = ObserverStatus.READY
    probe._sampling_supported = probe._sampling_scheduler_supported = True
    probe.binding = SimpleNamespace(bind=lambda op, reply: reply, remember_verified_mark=lambda *_: None)
    requests, reads = [], readers(monkeypatch)
    process.lag, process.transition = 0, False

    def envelope(reply):
        reply.pop('native_autochess_context', None)
        reply.update(native_battle_state=process.state, native_stage_id=process.stage,
                     native_generation=1, native_capture_scope_mode_epoch=0,
                     native_publication=checkpoint(len(requests))['native_publication'],
                     native_frame=process.frame, native_fixed_time=str(int(process.when * (1 << 32))))
        return reply

    def request(operation, **kwargs):
        requests.append(kwargs['sampling'])
        return envelope(source.mark())

    probe._raw_request = request
    probe.commit_events = commits.append
    probe.read_through = probe.read_baseline = lambda seq: envelope(source.read_through(seq))
    monkeypatch.setattr(native, 'capture_game_flow', lambda *_: reads.append('flow') or dict(
        game_flow_status='available', game_flow=dict(transiting=process.transition,
        source_scene='battle', target_scene='battle_finish' if process.transition else '')))
    original = process.sample

    def sample(*, extra_reader):
        process.frame += process.lag
        process.when = process.frame / 32
        report = original(extra_reader=extra_reader)
        raw = report['sample']
        point = dict(native_identity=ROOTS, frame=process.frame, native_fixed_time=str(process._last_clock[1]),
                     stage_id=process.stage)
        raw['native_window_guard'] = dict(version=1, source='native_pc_guarded_read',
            process_instance_before=list(process.process_instance), process_instance_after=list(process.process_instance),
            before=point, after=deepcopy(point), source_build=process.build['source_build'], battle_serial=1)
        context = dict(zip(('battle_controller', 'battle_native', 'battle_logger', 'battle_stats', 'level_data'),
                           ROOT_VALUES))
        context.update(stage_id=process.stage, stage_status='available', frame=process.frame,
                       game_time=process.when, battle_state=process.state)
        extra = extra_reader(None, context)
        if extra.get('opening_frame_crossed'):
            raw.update(extra)
        else:
            tables = ordinary_sample(process.frame, 0.)['sample']
            raw.update({k: tables[k] for k in ('actor_rows', 'roster', 'presence', 'total_damage')})
        return report

    process.sample = sample
    return collector, probe, process, commits, requests, reads


def test_late_opening_skips_only_provably_unusable_ordinary_walk(tmp_path, monkeypatch):
    collector, probe, process, commits, requests, reads = ordinary(tmp_path, monkeypatch)
    runtime = BattleRuntime()
    assert runtime.poll(collector, probe).kind == 'sample'
    assert commits == [0] and requests == ['fresh', 'confirm']
    assert reads[:3] == ['actor_rows', 'roster', 'presence']
    reads.clear()
    process.lag = 1
    collector._next_enemy = collector._next_stage_plan = float('-inf')
    with pytest.raises(CaptureRetry) as retry:
        runtime.poll(collector, probe)
    assert isinstance(retry.value.__cause__, BarrierBusy)
    detail = retry.value.__cause__.window_failure
    assert detail['stage'] == 'ordinary_opening'
    assert detail['before']['frame'] == 0 and detail['snapshot']['frame'] == 1
    assert detail['guard']['before'] == detail['guard']['after']
    assert requests == ['fresh', 'confirm', 'fresh'] and reads == ['flow']
    assert probe._sampling_anchor is None and collector._pending is None
    assert collector._next_enemy == collector._next_stage_plan == float('-inf')
    assert commits == [0] and runtime.feed.frame == 0
    process.lag = 0
    assert runtime.poll(collector, probe).kind == 'sample'
    assert requests[-2:] == ['fresh', 'confirm'] and commits == [0, 0]
    assert reads[1:4] == ['actor_rows', 'roster', 'presence'] and 'enemy' in reads
    assert runtime.feed.frame == 1


def test_opt_in_timing_counts_only_guarded_early_rejections(tmp_path, monkeypatch):
    collector, probe, process, *_ = ordinary(tmp_path, monkeypatch)
    runtime, reports = BattleRuntime(), []
    window = TimingWindow(lambda: True, lambda _, data: reports.append(data), source='collector',
                          clock=iter(range(0, 10**12, 10**9)).__next__)
    with window.batch():
        assert runtime.poll(collector, probe).kind == 'sample'
        process.lag = 1
        for _ in range(2):
            with pytest.raises(CaptureRetry):
                runtime.poll(collector, probe)
        process.transition = True
        with pytest.raises(CaptureRetry):
            runtime.poll(collector, probe)
    phases = reports[0]['phases']
    assert phases['native_pc_independent']['calls'] == 4
    assert phases['native_pc_ordinary_reject']['calls'] == 2
    assert phases['native_pc_ordinary_reject']['inclusive_ns'] == 2 * 10**9
    window.enabled = lambda: False
    process.transition = False
    with window.batch(), pytest.raises(CaptureRetry):
        runtime.poll(collector, probe)
    assert len(reports) == 1


@pytest.mark.parametrize('case', ('first', 'transition', 'unavailable', 'comparison', 'no_scheduler', 'generation'))
def test_late_opening_falls_back_to_full_proof(tmp_path, monkeypatch, case):
    collector, probe, process, commits, requests, reads = ordinary(tmp_path, monkeypatch)
    runtime = BattleRuntime()
    if case != 'first':
        assert runtime.poll(collector, probe).kind == 'sample'
    process.lag = 1
    reads.clear()
    if case == 'transition':
        process.transition = True
    elif case == 'unavailable':
        monkeypatch.setattr(native, 'capture_game_flow', lambda *_: reads.append('flow') or dict(
            game_flow_status='unavailable'))
    elif case == 'comparison':
        collector.allow_event_identity_sampling = False
    elif case == 'no_scheduler':
        probe._sampling_scheduler_supported = False
    elif case == 'generation':
        runtime.sessions._last_event_mark['native_generation'] += 1
    with pytest.raises(CaptureRetry) as error:
        runtime.poll(collector, probe)
    assert error.value.__cause__.window_failure['stage'] == 'guarded_events'
    assert requests[-2:] == ['fresh', 'confirm']
    assert all(name in reads for name in ('actor_rows', 'roster', 'presence'))
    assert reads.count('flow') == 1
    assert commits == ([] if case == 'first' else [0])


@pytest.mark.parametrize('case', ('old_anchor', 'control_change', 'foreign_identity', 'unverified_frame',
                                  'pending', 'terminal'))
def test_late_opening_requires_current_active_owner(tmp_path, monkeypatch, case):
    collector, probe, *_ = ordinary(tmp_path, monkeypatch)
    runtime = BattleRuntime()
    assert runtime.poll(collector, probe).kind == 'sample'
    opening = probe.mark()
    capture = SimpleNamespace(closed=False, pending=False, baseline_sequence=0)
    previous = runtime.sessions._last_event_mark
    if case == 'old_anchor':
        probe.mark()
    elif case == 'control_change':
        probe._capture_control_revision += 1
    elif case == 'foreign_identity':
        opening['native_identity'].pop('stats')
    elif case == 'unverified_frame':
        probe.reject_unverified_frame = lambda *_: None
    elif case == 'pending':
        capture.pending = True
    elif case == 'terminal':
        runtime.feed.terminal = True
    assert runtime.feed._ordinary_opening(collector, probe, opening, capture, previous) is None


def test_sampler_reset_always_uses_full_plan(tmp_path, monkeypatch):
    collector, probe, process, _, _, reads = ordinary(tmp_path, monkeypatch)
    opening = probe.mark()
    process.lag = 1
    process._last_clock = 1, 1 << 27
    collector.read_lifecycle_with_event_identity(opening)
    assert reads[:3] == ['actor_rows', 'roster', 'presence']


def test_earlier_opening_does_not_mask_independent_guard_failure(tmp_path, monkeypatch):
    collector, probe, process, commits, requests, reads = ordinary(tmp_path, monkeypatch)
    runtime = BattleRuntime()
    assert runtime.poll(collector, probe).kind == 'sample'
    process.lag = 2
    original = process.sample

    def changed(**kwargs):
        report = original(**kwargs)
        report['sample']['native_window_guard']['after']['frame'] += 1
        return report

    process.sample = changed
    reads.clear()
    with pytest.raises(CaptureRetry) as retry:
        runtime.poll(collector, probe)
    assert isinstance(retry.value.__cause__, native.SnapshotGap)
    assert reads == ['flow'] and requests[-1] == 'fresh'
    assert commits == [0] and runtime.feed.frame == 0


@pytest.mark.parametrize('change', ('none', 'clock', 'transition'))
def test_real_guarded_reader_and_game_flow_remain_authoritative(pc_runtime, game_flow, change):
    root, api, pc = pc_runtime
    mem, _, flow = game_flow
    if change != 'transition':
        mem.put(flow['object'] + 0x20, '<B7xQQQ', 0, 0, 0, 0)
    api.memory.update(mem.memory)
    api.put(api.base + battle.CLASS_DEFINITION_TABLE_RVA, '<Q', flow['table'])
    with battle.NativePcBattleProbe(root, api) as process:
        collector = native.NativePcCollector(root, probe_factory=lambda _: process)
        collector.connect()
        raw = process.sample()['sample']
        mark = dict(native_identity=raw['native_window_guard']['before']['native_identity'],
                    native_stage_id=raw['stage_id'], native_battle_state=2, source_build=process.build['source_build'],
                    frame=raw['frame'], game_time=raw['game_time'])
        clock = pc['clock'] + battle.CLOCK_FRAME
        api.put(clock, '<Iq', 31, (1 << 32) + (1 << 27))
        api.reads.clear()
        if change == 'clock':
            def advance(address, size):
                if address == flow['object'] + 0x20:
                    api.put(clock, '<Iq', 32, (1 << 32) + (1 << 28))
            api.on_read = advance
            with pytest.raises(native.NativeClockBusy) as error:
                collector.read_lifecycle_with_event_identity(mark)
            assert error.value.native_window['clock'] == 1
            assert 'with_actor_rows' not in error.value.native_window
        elif change == 'transition':
            collector.read_lifecycle_with_event_identity(mark)
            fields = collector._pending[1]['sample']
            assert fields['game_flow']['transiting'] is True and 'actor_rows_status' in fields
        else:
            with pytest.raises(BarrierBusy) as error:
                collector.read_lifecycle_with_event_identity(mark)
            assert error.value.window_failure['guard']['after']['frame'] == 31
        assert sum(addr == clock for addr, _ in api.reads) == 2
