"""Owned full acquisition/consumer continuation, no game or native memory."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from event_capture import CaptureRetry
from event_observer import ObserverStatus
from event_probe import ObserverReadRetry
from native_pc.native_hook_source import NativeHookEventProbe
from test_pc_serial_clock_reset_end import CollectorClockBattle

def world():
 source=CollectorClockBattle();old=source.observer
 independent=source.collector.process.sample
 def sampled(**kwargs):
  source.reads.append('owned_independent_sample')
  return independent(**kwargs)
 source.collector.process.sample=sampled
 probe=NativeHookEventProbe(source.collector);probe.status=ObserverStatus.READY
 probe._sampling_supported=True
 serial=[0];busy=[0];calls=[];opening=[None]
 def request(op,**kw):
  calls.append(kw)
  if kw.get('sampling')=='confirm' and busy[0]:
   busy[0]-=1;return dict(retry=True,native_sample_request='9')
  raw=source.mark();serial[0]+=1
  raw['native_publication']=dict(version=1,kind='sampling_checkpoint',token='0:'+str(serial[0]),closed_ticket='0',activity_begin='0',activity_end='0',sequence=raw['sequence'],epoch=raw['epoch'],sampling_serial=str(serial[0]),sample_request='9'if kw.get('sampling')=='confirm'else'8')
  return raw
 probe._raw_request=request
 probe.read_through=source.batch;probe.commit_events=source.commit
 probe.read_baseline=lambda seq:dict(source.batch(seq),events=[])
 source.observer=probe
 return source,probe,busy,calls

def test_busy_confirmation_across_polls_keeps_original_sample_and_one_reduction():
 s,p,busy,calls=world();assert s.poll().kind=='sample'
 s.advance(1,[s.scoped_hit(1,3,75)]);busy[0]=3
 for _ in range(3):
  with pytest.raises(CaptureRetry):s.poll()
  assert s.runtime.feed._sampling_transaction is not None
  if _==0:reads=list(s.reads);held=deepcopy(s.runtime.feed._sampling_transaction['sample'])
  else:
   assert s.reads==reads
   assert s.runtime.feed._sampling_transaction['sample']==held
  assert s.commits==[0]
 assert s.poll().kind=='sample'
 assert s.runtime.feed._sampling_transaction is None
 assert s.commits==[0,1]
 assert s.runtime.sessions.multiplayer.result()['players'][2]['observed_damage']==75
 assert [x.get('sample_request')for x in calls if x.get('sampling')=='confirm'][-3:]==['9','9','9']

@pytest.mark.parametrize('fault',['mode','cursor','pause','revision','generation','expiry','process','failed'])
def test_transaction_cancellation_never_reuses_original_request(monkeypatch,fault):
 from event_probe import reset_probe_cursor
 s,p,busy,calls=world();s.poll();s.advance(1,[s.scoped_hit(1,3,75)]);busy[0]=1
 with pytest.raises(CaptureRetry):s.poll()
 held=s.runtime.feed._sampling_transaction
 assert held is not None
 if fault=='mode':p._autochess_enabled=lambda:True
 elif fault=='cursor':reset_probe_cursor(p)
 elif fault=='pause':p.capture_paused=True
 elif fault=='revision':p._capture_control_revision+=1
 elif fault=='generation':p._capture_control_generation+=1
 elif fault=='expiry':held['started']-=21
 elif fault=='process':s.collector.process.process_instance=(10,9999)
 elif fault=='failed':p.status=ObserverStatus.FAILED
 previous=len(calls);s.advance(2)
 try:s.poll()
 except Exception:pass # Genuine source/identity failure remains rejection.
 assert s.runtime.feed._sampling_transaction is not held
 assert p._confirm_sample_request is None
 assert not any(x.get('sample_request')=='9' for x in calls[previous:])
 assert not any(x.get('sampling')=='confirm' and x.get('publication_token')==held['opening'][0]['native_publication']['token'] for x in calls[previous:])


def test_changed_scope_confirmation_is_not_accepted_or_acked():
 s,p,busy,calls=world();s.poll();s.advance(1,[s.scoped_hit(1,3,75)]);busy[0]=1
 with pytest.raises(CaptureRetry):s.poll()
 s.native_phase=5;s.autochess_epoch+=1
 with pytest.raises(CaptureRetry):s.poll()
 assert s.commits==[0] and len(s.queue)==1
 assert s.runtime.feed._sampling_transaction is None


def test_terminal_retry_expiry_releases_only_uncommitted_transaction():
 s,p,busy,calls=world();s.poll();s.advance(1,[s.scoped_hit(1,3,75)]);busy[0]=2
 with pytest.raises(CaptureRetry):s.poll()
 held=s.runtime.feed._sampling_transaction;reads=list(s.reads)
 s.state=3
 with pytest.raises(CaptureRetry):s.poll()
 assert s.reads==reads and s.commits==[0] and len(s.queue)==1
 held=s.runtime.feed._sampling_transaction;held['started']-=21
 previous=len(calls)
 try:s.poll()
 except CaptureRetry:pass
 assert s.runtime.feed._sampling_transaction is not held
 assert 'owned_independent_sample' in s.reads[len(reads):]
 assert not any(x.get('sample_request')=='9'for x in calls[previous:])


@pytest.mark.parametrize('kind',['fresh','confirm'])
def test_expired_completed_receipt_does_not_resume_dead_request(kind):
 from test_native_sampling_acquisition import probe_with,mark
 expired=dict(retry=True,native_sample_request='9',mark_retry_reason='native_publication_token_expired')
 responses=[expired,mark(3,request='10')]if kind=='fresh'else[mark(),expired,mark(3,request='10')]
 p,calls=probe_with(responses)
 if kind=='confirm':
  opening=p.mark()
  with pytest.raises(ObserverReadRetry):p.confirm_mark(opening)
 else:
  with pytest.raises(ObserverReadRetry):p.mark()
 assert p._sample_request is None and p._confirm_sample_request is None
 assert p._sampling_anchor is None
 p.mark()
 assert calls[-1][1]['sampling']=='fresh'and'sample_request'not in calls[-1][1]


def test_expired_completed_terminal_receipt_reopens_terminal_without_ack():
 from test_native_sampling_acquisition import probe_with,mark
 p,calls=probe_with([dict(retry=True,native_sample_request='9',mark_retry_reason='native_publication_token_expired'),mark(3,request='10')])
 p._sampling_scheduler_supported=True;p.binding.bind_terminal_mark=lambda raw:raw
 assert p.read_terminal_mark()['retry']
 assert p._terminal_sample_request is None
 p.read_terminal_mark()
 assert [x[1]['sampling']for x in calls]==['terminal','terminal']
 assert all('sample_request'not in x[1]for x in calls)
 assert all(x[0]=='mark'for x in calls)


def test_pending_fresh_consumes_lifecycle_without_building_unpublishable_pairs(monkeypatch):
    import native_pc_collector

    source, probe, _, _ = world()
    assert source.poll().kind == 'sample'
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    request = probe._raw_request
    fresh_requests = []

    def pending_then_ready(operation, **kwargs):
        if kwargs.get('sampling') == 'fresh' and len(fresh_requests) < 3:
            fresh_requests.append(kwargs.get('sample_request'))
            return dict(retry=True, native_sample_request='8',
                        mark_retry_reason='native_fresh_publication_not_ready')
        return request(operation, **kwargs)

    monkeypatch.setattr(probe, '_raw_request', pending_then_ready)
    project = native_pc_collector._duration_membership_verified
    built_frames = []

    def project_membership(raw, roster):
        built_frames.append(raw['frame'])
        return project(raw, roster)

    monkeypatch.setattr(native_pc_collector, '_duration_membership_verified', project_membership)
    initial_reads = source.reads.count('owned_independent_sample')
    for _ in range(3):
        with pytest.raises(CaptureRetry) as rejected:
            source.poll()
        assert isinstance(rejected.value.__cause__, ObserverReadRetry)
        assert source.commits == [0] and len(source.queue) == 1
    assert source.reads.count('owned_independent_sample') - initial_reads == 3
    assert fresh_requests == [None, '8', '8']
    assert built_frames == []
    observation = source.poll()
    assert observation.kind == 'sample' and built_frames == [observation.sample['frame']]
    assert source.commits == [0, 1]
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


def scheduled_wait(request, **overrides):
    return dict(dict(retry=True, error=None, stopped=False, active=2, active_hooks=[],
                     mark_retry_reason='native_fresh_publication_not_ready', native_sample_request=request),
                **overrides)


@pytest.mark.parametrize('sampling', ['fresh', 'confirm'])
def test_owned_scheduler_wait_resumes_at_the_next_poll_and_acknowledges_once(monkeypatch, sampling):
    from event_probe import PublicationPending

    source, probe, _, _ = world()
    probe._sampling_scheduler_supported = True
    assert source.poll().kind == 'sample'
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    request = probe._raw_request
    issued = '8' if sampling == 'fresh' else '9'
    calls = []

    def waiting_then_ready(operation, **kwargs):
        if kwargs.get('sampling') == sampling:
            calls.append(kwargs)
            if len(calls) == 1:
                return scheduled_wait(issued)
        return request(operation, **kwargs)

    monkeypatch.setattr(probe, '_raw_request', waiting_then_ready)
    with pytest.raises(CaptureRetry) as rejected:
        source.poll()
    assert isinstance(rejected.value.__cause__, PublicationPending)
    assert len(calls) == 1 and source.commits == [0] and len(source.queue) == 1
    assert source.poll().kind == 'sample'
    assert [a.get('sample_request') for a in calls] == [None, issued]
    if sampling == 'confirm':
        assert calls[0]['publication_token'] == calls[1]['publication_token']
    assert source.commits == [0, 1] and source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


@pytest.mark.parametrize('sampling', ['fresh', 'confirm'])
def test_foreign_pending_sample_request_cannot_replace_a_resumed_request(monkeypatch, sampling):
    from event_probe import PublicationPending
    from event_stream import StreamGap

    _, probe, _, _ = world()
    probe._sampling_scheduler_supported = True
    opening = probe.mark()
    mark = probe.mark if sampling == 'fresh' else lambda: probe.confirm_mark(opening)
    replies = iter([scheduled_wait('8'), scheduled_wait('10')])
    calls = []

    def foreign_reply(operation, **kwargs):
        calls.append(kwargs)
        return next(replies)

    monkeypatch.setattr(probe, '_raw_request', foreign_reply)
    with pytest.raises(PublicationPending):
        mark()
    with pytest.raises(StreamGap):
        mark()
    assert [a.get('sample_request') for a in calls] == [None, '8']
    assert probe._sample_request is None and probe._confirm_sample_request is None


@pytest.mark.parametrize('change', [
    {'mark_retry_reason': 'callback_pending_at_start'}, {'active_hooks': ['guarded_callback']},
    {'native_sample_request': None},
])
def test_scheduler_keeps_a_real_callback_fence_or_unowned_reply_on_the_busy_path(monkeypatch, change):
    from event_probe import CallbackBusyMark

    _, probe, _, _ = world()
    probe._sampling_scheduler_supported = True
    monkeypatch.setattr(probe, '_raw_request', lambda *a, **kw: scheduled_wait('8', **change))
    with pytest.raises(CallbackBusyMark):
        probe.mark()


def test_repeated_pending_confirmation_keeps_one_owned_copy_of_business_data(monkeypatch):
    import battle_lifecycle

    source, _, busy, _ = world()
    assert source.poll().kind == 'sample'
    source.advance(1, [source.scoped_hit(1, 3, 75)])
    copy = battle_lifecycle.deepcopy
    copied = []

    def track_copy(value, memo=None):
        if isinstance(value, dict) and 'native_window_guard' in value and 'rows' in value:
            copied.append(value['frame'])
        return copy(value, memo)

    monkeypatch.setattr(battle_lifecycle, 'deepcopy', track_copy)
    busy[0] = 3
    for _ in range(3):
        with pytest.raises(CaptureRetry):
            source.poll()
    assert len(copied) == 1
    assert source.poll().kind == 'sample' and source.commits == [0, 1]
    assert source.runtime.sessions.multiplayer.result()['players'][2]['observed_damage'] == 75


@pytest.mark.parametrize('fault', ['anchor_frame', 'anchor_time', 'match', 'counter_scope', 'sequence'])
def test_projected_window_still_requires_independent_barrier(monkeypatch, fault):
    from battle_lifecycle import BattleFeed

    source, probe, _, _ = world()
    observation = source.poll()
    sample = deepcopy(observation.sample)
    sample.update(sample.pop('autochess_snapshot_anchor'))
    sample['session'] = sample.pop('native_session')
    sample.pop('autochess_context')
    opening, closing = observation.events['before'], observation.events['after']
    monkeypatch.setattr(probe, 'confirm_mark', lambda _: closing)
    project = BattleFeed._project_event_window

    def broken_projection(sample, start, end):
        sequence = project(sample, start, end)
        if fault == 'anchor_frame':
            sample['autochess_snapshot_anchor']['frame'] += 1
        elif fault == 'anchor_time':
            sample['autochess_snapshot_anchor']['game_time'] += .1
        elif fault == 'match':
            sample['autochess_context']['match_key'] = 'changed'
        elif fault == 'counter_scope':
            sample['native_counter_scope'] = 'changed'
        return sequence + 1 if fault == 'sequence' else sequence

    monkeypatch.setattr(BattleFeed, '_project_event_window', staticmethod(broken_projection))
    evidence = BattleFeed._guarded_events(probe, (opening, None), sample)
    if fault == 'sequence':
        assert evidence['sequence'] == closing['sequence']
    else:
        assert evidence.get('error') and 'sequence' not in evidence


@pytest.mark.parametrize('scheduler', [False, True])
@pytest.mark.parametrize('boundary', ['absent', 'finished', 'stage', 'clock_busy', 'invalid_guard',
                                       'legacy', 'callback', 'has_rejection_policy'])
def test_pending_fresh_observes_real_lifecycle_boundaries(monkeypatch, boundary, scheduler):
    from collector import NativeClockBusy, SnapshotGap

    source, probe, _, _ = world()
    probe._sampling_scheduler_supported = scheduler
    assert source.poll().kind == 'sample'
    collector = source.collector
    read = collector.process.sample
    guarded_pair = collector.read_guarded_pair
    handled_states = []

    def boundary_report(**kwargs):
        if boundary == 'absent':
            return dict(status='waiting_for_battle', reason='singleton_is_null')
        if boundary == 'clock_busy':
            return dict(status='sample_retry', reason='frame_or_lifecycle_changed')
        if boundary == 'stage':
            source.stage += '_NEXT'
        report = read(**kwargs)
        if boundary == 'finished':
            report['sample']['battle_state'] = 3
        if boundary == 'invalid_guard':
            report['sample']['native_window_guard']['after']['frame'] += 1
        return report

    def record_pair(lifecycle):
        handled_states.append(lifecycle['state'])
        return guarded_pair(lifecycle)

    request = probe._raw_request

    def pending(operation, **kwargs):
        if kwargs.get('sampling') == 'fresh':
            reply = (scheduled_wait('8') if scheduler else
                     dict(retry=True, native_sample_request='8', mark_retry_reason='native_fresh_publication_not_ready'))
            if boundary == 'legacy':
                del reply['native_sample_request']
            if boundary == 'callback':
                reply['active'] = 1
                if scheduler:
                    reply['mark_retry_reason'] = 'callback_pending_at_start'
            return reply
        return request(operation, **kwargs)

    monkeypatch.setattr(probe, '_raw_request', pending)
    if boundary == 'has_rejection_policy':
        monkeypatch.setattr(probe, 'reject_unverified_frame', lambda error: None, raising=False)
    monkeypatch.setattr(collector.process, 'sample', boundary_report)
    monkeypatch.setattr(collector, 'read_guarded_pair', record_pair)
    if boundary == 'absent':
        observation = source.poll()
        assert observation.kind == 'end' and observation.reason == 'battle_absent'
    else:
        with pytest.raises(CaptureRetry) as rejected:
            source.poll()
        if boundary == 'clock_busy':
            assert isinstance(rejected.value.__cause__, NativeClockBusy)
            assert isinstance(rejected.value.__cause__.__cause__, ObserverReadRetry)
        elif boundary == 'invalid_guard':
            assert isinstance(rejected.value.__cause__, SnapshotGap)
        else:
            assert handled_states == [3 if boundary == 'finished' else 2]
    assert source.commits == [0]


def test_discarded_guarded_report_preserves_optional_deadline_and_scope(monkeypatch):
    source, _, _, _ = world()
    assert source.poll().kind == 'sample'
    collector = source.collector
    read = collector.process.sample

    def with_optional(**kwargs):
        report = read(**kwargs)
        collector._stage_optional(('guarded fixture',))
        collector._next_action_journal = 4321
        report['sample'].update(enemies_status='available', enemies={})
        return report

    monkeypatch.setattr(collector.process, 'sample', with_optional)
    lifecycle = collector.read_lifecycle()
    assert collector._optional_attempt is not None
    collector.discard_guarded_pair(lifecycle)
    assert collector._optional_attempt is None and collector._pending is None
    assert collector._enemy_snapshot is not None and collector._enemy_snapshot_pair is None
    assert collector._enemy_scoped_snapshot is None
    collector._rollback_optional()
    assert collector._next_action_journal == 4321 and collector._optional_recovery is None
