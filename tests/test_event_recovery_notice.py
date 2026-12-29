"""One-shot native recovery is explicit and never offers a destructive reconnect."""
import pytest

from panel_model import EventAvailability, rate_notice
from desktop_bridge import DesktopState
from test_desktop_bridge import sample, cmd
from test_native_fault_snapshot_fallback import owned_session, fail_event_pipe


def test_native_snapshot_fallback_marks_only_live_sample_recovery(tmp_path):
    session, process, source, records, acks, cleanup = owned_session(tmp_path)
    fail_event_pipe(source)
    process.frame, process.when = 30, 1
    result = session.read()
    assert result['event_status'] == 'failed'
    assert result['event_recovery'] == 'restart_game'
    assert 'event_recovery' not in session.runtime.sessions.latest_sample
    assert acks == [] and cleanup == []


def test_restart_game_notice_has_no_invalid_retry_and_preserves_unknown():
    available, reason, hint, action, label = rate_notice(
        EventAvailability('failed', 'owned failure', recovery='restart_game'))
    assert available is False
    assert '原生事件采集已中断' in reason
    assert '独立累计快照继续' in hint and '正常重启游戏' in hint
    assert '无法补采' in hint
    assert action == label == ''
    assert 'Frida' not in hint


@pytest.mark.parametrize('recovery', [None, 'other'])
def test_generic_failure_keeps_existing_reconnect_contract(recovery):
    _, _, hint, action, label = rate_notice(
        EventAvailability('failed', 'restart game in arbitrary error text', recovery=recovery))
    assert action == 'retry' and label == '重连观察者'
    assert 'Frida' in hint


def test_history_never_offers_manual_recovery_of_missing_events():
    _, _, hint, action, _ = rate_notice(
        EventAvailability('failed', live=False, recovery='restart_game'))
    assert '历史记录无法补采' in hint
    assert '重启游戏' not in hint and action == 'settings'


def test_desktop_live_projection_passes_explicit_recovery_and_drops_stale_marker(tmp_path):
    state = DesktopState(tmp_path)
    value = sample()
    value.update(event_status='failed', event_recovery='restart_game')
    state.accept('sample', value)
    config = dict(state.layout.panels[0].to_dict(), rate_basis='engagement')
    cmd(state, 'panel_update', config=config)
    view = state.snapshot()['panels'][0]
    assert view['rate_available'] is False
    assert '正常重启游戏' in view['rate_hint']
    assert view['rate_action'] == view['rate_action_label'] == ''
    assert all(entry['rate'] is None for entry in view['entries'])
    state.accept('scanning', True)
    state.accept('observer', ('failed', 'new observer failure'))
    view = state.snapshot()['panels'][0]
    assert view['rate_action'] == 'retry'
    assert 'Frida' in view['rate_hint']


@pytest.mark.parametrize('phase', ['lobby', 'live', 'sample_first', 'retained'])
def test_mumu_restart_guidance_covers_lobby_and_live_totals_without_retry(tmp_path, phase):
    state = DesktopState(tmp_path)
    config = dict(state.layout.panels[0].to_dict(), rate_basis='engagement')
    cmd(state, 'panel_update', config=config)
    if phase == 'retained':
        state.accept('sample', sample())
        state.accept('scanning', True)
        state.accept('scanning', False)
    if phase != 'sample_first':
        state.accept('observer', ('restart_game', 'internal_detail'))
    if phase in ('live', 'sample_first'):
        value = sample()
        value.update(event_status='failed', event_recovery='restart_game')
        state.accept('sample', value)
    snapshot = state.snapshot()
    assert snapshot['observer_status'] == 'restart_game'
    assert '重启游戏' in snapshot['event_text'] and 'internal_detail' not in snapshot['event_text']
    assert '总量' in snapshot['event_text']
    panel = snapshot['panels'][0]
    assert not panel['rate_available'] and all(entry['rate'] is None for entry in panel['entries'])
    assert panel['rate_action'] == panel['rate_action_label'] == ''
    assert '重启游戏' in panel['rate_hint'] and '重连' not in panel['rate_hint']
    if phase in ('live', 'sample_first'):
        assert snapshot['event_status'] == 'failed'
        assert panel['entries']
    state.accept('scanning', True)
    state.accept('observer', ('ready', None))
    state.accept('scanning', False)
    refreshed = state.snapshot()
    assert refreshed['observer_status'] == 'ready'
    assert '重启游戏' not in refreshed['event_text'] + refreshed['panels'][0]['rate_hint']
