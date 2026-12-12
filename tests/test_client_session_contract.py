import json
import pytest

from acceptance.local_runtime.coexistence import startup_options, verify_report, session_confirmed
from acceptance.local_runtime import sdk_route_observer as observer
from contextlib import nullcontext
from types import SimpleNamespace


def test_default_and_concurrent_schedules_are_distinct():
    assert startup_options({}) == ('after-business', 'window-hook', 'native-first')
    assert startup_options(dict(framework_phase='with-client', framework_method='remote-thread',
                                preload_order='concurrent')) == ('with-client', 'remote-thread', 'concurrent')
    assert startup_options(dict(framework_phase='after-arkpie', framework_method='remote-thread',
                                preload_order='native-first')) == ('after-arkpie', 'remote-thread', 'native-first')
    assert startup_options(dict(framework_phase='with-client', framework_method='remote-thread',
                                preload_order='session-first')) == ('with-client', 'remote-thread', 'session-first')


def test_session_barrier_requires_two_fresh_receipts(tmp_path):
    root = dict(pid=12, birth_filetime=45)
    marker = json.dumps(dict(run_id='A', root=root))
    (tmp_path / 'sdk-session-started.json').write_text(marker)
    assert not session_confirmed(tmp_path, 'A', root)
    (tmp_path / 'coexistence-framework-loaded.json').write_text(marker)
    assert session_confirmed(tmp_path, 'A', root)
    with pytest.raises(ValueError):
        session_confirmed(tmp_path, 'B', root)
    with pytest.raises(ValueError):
        session_confirmed(tmp_path, 'A', dict(pid=12, birth_filetime=46))


@pytest.mark.parametrize('bad', [
    dict(preload_order='concurrent'),
    dict(framework_phase='with-client', preload_order='sdk-first'),
    dict(framework_phase='with-client', preload_order='concurrent'),
    dict(framework_phase='after-preloads', preload_order='concurrent'),
    dict(framework_phase='after-arkpie', framework_method='remote-thread', preload_order='sdk-first'),
])
def test_incomplete_combinations_are_rejected(bad):
    with pytest.raises(ValueError):
        startup_options(bad)


@pytest.mark.parametrize('bad', [
    dict(creation_time=91), dict(pid=27), dict(watch=True), dict(success=False),
    dict(stage='entry_did_not_complete'), dict(phase=0),
])
def test_framework_proof_is_for_this_client(bad):
    root = dict(pid=26, birth_filetime=90)
    report = dict(pid=26, creation_time=90, watch=False, success=True, stage='framework_ready', phase=4)
    verify_report(report, root)
    with pytest.raises(ValueError, match='framework_fresh_ready_report_required'):
        verify_report({**report, **bad}, root)


@pytest.mark.parametrize('expired', [True, False])
def test_deadline_metrics_distinguish_local_timeout_from_other_cancellation(monkeypatch, expired):
    events = []
    token = SimpleNamespace(cancel=lambda: events.append('expired'))
    api = SimpleNamespace(Cancellable=SimpleNamespace(get_current=lambda: token))
    runtime = SimpleNamespace(_rpc=lambda _: nullcontext())

    def timer(limit, callback):
        assert limit == 20
        return SimpleNamespace(start=callback if expired else lambda: None,
                               cancel=lambda: events.append('cancel'), join=lambda: events.append('join'))
    monkeypatch.setattr(observer, 'Timer', timer)
    timing = dict(limit_s=20, deadline_fired=False)
    with observer.bounded_rpc(api, runtime, timing):
        pass
    assert timing['deadline_fired'] == expired
    assert timing['elapsed_ms'] >= 0
    assert events == (['expired'] if expired else []) + ['cancel', 'join']
