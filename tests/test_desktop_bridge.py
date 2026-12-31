"""WPF boundary regression tests; no device access or window required."""
import copy
from dataclasses import replace
import io
import json
from pathlib import Path
import queue
import subprocess
import sys
import time
from unittest.mock import patch

import pytest
from collection_presentation_events import presentation_events

from battle_history import BattleHistory, BattleRecord
from damage_settlement import DamageSettlement
from desktop_bridge import DesktopState, CollectionWorker, PROTOCOL_VERSION, empty_text, serve
from layout_store import LayoutStore
from panel_model import Category, EventAvailability, PanelConfig, Ranking, RateBasis
from stats_core import Statistics
from test_battle_history import record
from test_battle_share import exported_record
from sample_data import sample


def cmd(state, op, **fields):
    return state.command(dict(version=PROTOCOL_VERSION, op=op, **fields))


def test_debug_mode_persists_and_switches_trace_without_reconnecting(tmp_path, capsys):
    state = DesktopState(tmp_path)
    worker = CollectionWorker(state)
    commands = [('hello', {}), ('theme', {'theme': state.layout.theme}),
                ('debug_mode', {'enabled': True}), ('snapshot', {}),
                ('debug_mode', {'enabled': False}), ('snapshot', {}),
                ('debug_mode', {'enabled': 'false'})]
    input_stream = io.StringIO(''.join(json.dumps(dict(version=PROTOCOL_VERSION, id=index, op=op, **fields)) + '\n'
        for index, (op, fields) in enumerate(commands, 1)))
    output = io.StringIO()
    serve(input_stream, output, state, worker)
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert not replies[0]['state']['layout']['debug_mode'] and not worker.debug_mode
    assert replies[2]['state']['layout']['debug_mode'] and replies[3]['state']['layout']['debug_mode']
    assert not replies[4]['state']['layout']['debug_mode'] and not replies[5]['state']['layout']['debug_mode']
    assert not replies[6]['ok'] and worker.requests.empty()
    assert LayoutStore(tmp_path / 'layout.json').load().layout.debug_mode is False
    diagnostics = capsys.readouterr().err
    assert 'op=snapshot id=4' in diagnostics and 'op=snapshot id=6' not in diagnostics
    assert 'op=theme id=2' not in diagnostics


def test_debug_layout_is_loaded_by_new_worker(tmp_path):
    state = DesktopState(tmp_path)
    cmd(state, 'debug_mode', enabled=True)
    assert CollectionWorker(DesktopState(tmp_path)).debug_mode is True


def test_worker_startup_log_retains_original_listener_error(monkeypatch, capsys):
    import desktop_bridge

    monkeypatch.setattr(sys, 'argv', ['desktop_bridge.py'])
    with patch('desktop_bridge.socket.socket') as create_socket:
        listener = create_socket.return_value
        error = OSError(10048, 'socket busy')
        listener.bind.side_effect = error
        with pytest.raises(SystemExit, match='无法启动单实例监听'):
            desktop_bridge.main()
        listener.close.assert_called_once()
    line = capsys.readouterr().err.strip()
    event = json.loads(line.removeprefix('[listener] '))
    assert event['operation'] == 'bind' and event['system_error'] == 10048


@pytest.mark.parametrize('override', [False, True])
def test_worker_records_verified_environment_and_caches_only_saved_target(tmp_path, monkeypatch, capsys, override):
    from types import SimpleNamespace

    import desktop_bridge
    from connection import ConnectionDiagnostics, DetectionStatus, VersionStatus

    state = DesktopState(tmp_path)
    saved = replace(state.connection, serial='private-saved-target', auto_detect=False)
    state.connection_store.save(saved)
    effective = replace(saved, serial='private-override-target') if override else saved
    worker = CollectionWorker(state)
    diagnostics = ConnectionDiagnostics(status=DetectionStatus.READY_UNIQUE, version_actual='2.7.91',
        version_status=VersionStatus.COMPATIBLE, selected_serial=effective.serial, connection_ok=True)
    target = SimpleNamespace(adb_path='adb', serial=effective.serial, diagnostics=diagnostics)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda config: target)

    class Session:
        collector = SimpleNamespace(diagnostics=diagnostics)
        event_status = 'unavailable'
        event_error = None

        def __init__(self, *_args, audit, **_kwargs):
            self.audit = audit

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            self.audit('connected', {'diagnostics': diagnostics.as_dict(), 'pid': 42})

        def read(self):
            worker.stop.set()
            return None

        def close(self):
            pass

    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    worker.request(effective, False)
    worker.run()
    path, = (tmp_path / 'captures').glob('wpf-*.jsonl')
    log = path.read_text(encoding='utf-8')
    entries = [json.loads(line) for line in log.splitlines()]
    assert entries[0]['data']['settings']['event_observation'] is False
    environment, = [entry['data'] for entry in entries if entry['kind'] == 'environment']
    assert environment['platform'] == 'mumu' and environment['game_client_version'] == '2.7.91'
    assert 'private-' not in log and 'private-' not in capsys.readouterr().err
    cache = tmp_path / 'log-environment.json'
    assert cache.exists() is not override


def test_worker_import_does_not_import_tk_or_frida():
    result = subprocess.run([sys.executable, '-c',
        "import desktop_bridge, sys; assert 'tkinter' not in sys.modules; assert 'frida' not in sys.modules"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_effective_panel_with_known_native_damage_does_not_call_unknown_effective_damage_zero():
    config = PanelConfig(effective_only=True)
    source = {'char_a': {'damage': 50, 'effective_damage': None, 'counter_snapshot_complete': True}}
    assert empty_text(config, source, True, {}) == '当前有效伤害尚无可靠数据'


@pytest.mark.parametrize('category', [Category.DAMAGE, Category.HEALING])
@pytest.mark.parametrize('basis', [RateBasis.ENGAGEMENT, RateBasis.FULL_CYCLE])
def test_unknown_rate_empty_state_does_not_call_known_cumulative_output_zero(tmp_path, category, basis):
    state = DesktopState(tmp_path)
    statistics = sample()['statistics']
    for row in statistics['rows'].values():
        row.update(presence_seconds=None, presence_complete=False)
    config = PanelConfig(category=category, ranking=Ranking.DPS, rate_basis=basis)
    view = state.view(config, statistics, event=EventAvailability('snapshot_only', live=False))
    assert sum(row[category.value] for row in statistics['rows'].values()) > 0
    assert view['entries'] == [] and view['footer_rate'] is None
    assert '已知为零' not in view['empty_text']
    assert view['empty_text'] == (view['rate_reason'] if basis is RateBasis.ENGAGEMENT
                                  else view['share_reason'])
    if basis is RateBasis.ENGAGEMENT:
        assert '逐次事件' in view['empty_text']
    else:
        assert '在场时间' in view['empty_text']


@pytest.mark.parametrize('category', [Category.DAMAGE, Category.HEALING])
@pytest.mark.parametrize('basis', [RateBasis.RECENT_5S, RateBasis.FULL_CYCLE])
def test_snapshot_rate_empty_state_preserves_certified_zero_without_events(tmp_path, category, basis):
    state = DesktopState(tmp_path)
    statistics = sample()['statistics']
    for row in statistics['rows'].values():
        row.update(damage=0., healing=0., recent_damage=0., recent_healing=0.,
                   presence_seconds=10., presence_complete=True)
    config = PanelConfig(category=category, ranking=Ranking.DPS, rate_basis=basis)
    view = state.view(config, statistics, event=EventAvailability('snapshot_only'))
    assert view['rate_available'] is False  # Event capability is irrelevant to these bases.
    assert view['entries'] == [] and view['footer_rate'] == 0
    assert view['footer_rate_complete'] is True
    assert view['empty_text'] == '暂无输出（已知为零）'


@pytest.mark.parametrize('category', [Category.DAMAGE, Category.HEALING])
def test_full_cycle_zero_without_observed_presence_is_unknown(tmp_path, category):
    state = DesktopState(tmp_path)
    statistics = sample()['statistics']
    for row in statistics['rows'].values():
        row.update(damage=0., healing=0., presence_seconds=0., presence_complete=True)
    config = PanelConfig(category=category, ranking=Ranking.DPS, rate_basis=RateBasis.FULL_CYCLE)
    view = state.view(config, statistics, event=EventAvailability('snapshot_only'))
    assert view['entries'] == [] and view['footer_rate'] is None
    assert '已知为零' not in view['empty_text']


@pytest.mark.parametrize('category', [Category.DAMAGE, Category.HEALING])
def test_engagement_empty_state_preserves_verified_no_engagement(tmp_path, category):
    statistics = Statistics('covered', 0, event_coverage=True)
    statistics.register_source('a', 'a')
    statistics.snapshot(0, {'a': {'damage': 100., 'healing': 50.}})
    statistics.snapshot(3, {'a': {'damage': 100., 'healing': 50.}})
    config = PanelConfig(category=category, ranking=Ranking.DPS, rate_basis=RateBasis.ENGAGEMENT)
    view = DesktopState(tmp_path).view(config, statistics.result(), event=EventAvailability('recording'))
    assert view['entries'] == [] and view['footer_rate'] == 0
    assert view['footer_rate_complete'] is True
    assert view['rates']['a'][category.value]['state'] == 'no_engagement'
    assert view['rates']['a'][category.value]['text'] == '无接敌'
    assert view['empty_text'] == '暂无输出（已知为零）'


@pytest.mark.parametrize('category', [Category.DAMAGE, Category.HEALING])
@pytest.mark.parametrize('basis', [RateBasis.ENGAGEMENT, RateBasis.FULL_CYCLE])
def test_total_ranking_keeps_cumulative_data_when_selected_rate_is_unknown(tmp_path, category, basis):
    state = DesktopState(tmp_path)
    statistics = sample()['statistics']
    config = PanelConfig(category=category, ranking=Ranking.TOTAL, rate_basis=basis)
    view = state.view(config, statistics, event=EventAvailability('snapshot_only'))
    assert sum(entry['value'] for entry in view['entries']) == sum(
        row[category.value] for row in statistics['rows'].values())
    assert view['footer_total_complete'] is True
    assert view['footer_total'] > 0 and view['footer_rate'] is None


@pytest.mark.parametrize('category', [Category.DAMAGE, Category.HEALING])
def test_total_empty_state_keeps_certified_zero_with_missing_events(tmp_path, category):
    statistics = sample()['statistics']
    for row in statistics['rows'].values():
        row.update(damage=0., healing=0.)
    config = PanelConfig(category=category, ranking=Ranking.TOTAL, rate_basis=RateBasis.ENGAGEMENT)
    view = DesktopState(tmp_path).view(config, statistics, event=EventAvailability('snapshot_only'))
    assert view['entries'] == [] and view['footer_total'] == 0
    assert view['footer_total_complete'] is True
    assert view['empty_text'] == '暂无输出（已知为零）'


def test_first_launch_and_default_model_ignores_legacy_projection(tmp_path):
    state = DesktopState(tmp_path)
    assert len(state.layout.panels) == 1 and not state.layout.huds
    assert state.layout.theme == 'lone-trail'
    data = sample()
    before = copy.deepcopy(data)
    state.accept('sample', data)
    view = state.snapshot()['panels'][0]
    assert [e['value'] for e in view['entries']] == [1230., 500.]
    assert data == before
    assert view['source']['a']['shield_absorbed'] is None


def test_side_mode_persists_full_window_geometry_and_preserves_rankings(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', boss_analysis_sample(22.3))
    cfg = state.layout.panels[0].to_dict()
    cmd(state, 'panel_update', config=dict(cfg, boss_only=True, effective_only=True))
    normal = state.snapshot()
    first = normal['panels'][0]
    assert first['boss_damage_available'] and first['config']['effective_only']
    assert first['entries'][0]['value'] == 160.
    gui = dict(x=50, y=60, width=1200, height=800)
    cmd(state, 'placement', gui=gui, huds=[], side_mode=True)
    docked = state.snapshot()
    assert docked['panels'] == normal['panels']
    restored = DesktopState(tmp_path)
    assert restored.layout.side_mode and restored.layout.gui.to_dict() == gui
    assert restored.layout.panels[0].boss_only and restored.layout.panels[0].effective_only
    cmd(restored, 'placement', gui=gui, huds=[])
    assert restored.layout.side_mode
    cmd(restored, 'placement', gui=gui, huds=[], side_mode=False)
    assert not DesktopState(tmp_path).layout.side_mode


def test_legacy_recent_ranking_reports_cumulative_amount_for_side_column(tmp_path):
    state = DesktopState(tmp_path)
    cmd(state, 'panel_update', config=dict(panel_id='default', category='damage', ranking='recent'))
    state.accept('sample', analysis_sample(rate=20.))
    entry = state.snapshot()['panels'][0]['entries'][0]
    assert entry['display_value'] == '20'
    assert entry['cumulative_display_value'] == '1.2K'


def test_snapshot_team_totals_keep_unknown_unknown():
    from desktop_bridge import team_totals
    known = {'rows': {'a': {'damage': 10, 'healing': 2, 'shield_absorbed': 1},
                      'b': {'damage': 5, 'healing': None, 'shield_absorbed': 3}}}
    totals = team_totals(known)
    assert totals['damage'] == 15 and totals['shield_absorbed'] == 4
    assert totals['healing'] is None
    assert team_totals({})['damage'] is None


def analysis_sample(game_time=22.3, rate=100., *, battle_id='battle-a'):
    data = sample()
    data.update(battle_id=battle_id, session=battle_id, game_time=game_time,
                frame=int(game_time * 30))
    data['statistics']['game_time'] = game_time
    rows = data['statistics']['rows']
    rows['a']['recent_damage'] = rate
    for row in rows.values():
        row['recent_damage_window'] = (max(0., game_time - 5), game_time)
    return data


def test_live_analysis_preserves_known_zero_and_excludes_non_team_output(tmp_path):
    state = DesktopState(tmp_path)
    assert state.snapshot()['live_analysis'] is None
    data = analysis_sample(rate=0.)
    data['statistics']['non_team_sources'] = ['trap_321_shnbox']
    data['statistics']['non_team_output'] = {'trap_321_shnbox': {'damage': 999}}
    state.accept('sample', data)
    snapshot = state.snapshot()
    assert snapshot['status'] == 'degraded'
    assert snapshot['live_analysis'] == {
        'battle_id': 'battle-a', 'game_time': 22.3, 'segment': 0,
        'team_recent_dps': 0., 'team_average_dps': pytest.approx(1730. / 22.3),
        'observed_peak_dps': 0., 'team_total_damage': 1730.,
        'operators': [{'owner_id': 'a', 'name': '赫默', 'recent_dps': 0.},
                      {'owner_id': 'b', 'name': '夜刀', 'recent_dps': 0.}],
    }


@pytest.mark.parametrize('coverage_issue', ['different_window', 'stale_window', 'uncertified',
                                             'unattributed'])
def test_live_analysis_requires_joint_coverage_for_team_dps(tmp_path, coverage_issue):
    state = DesktopState(tmp_path)
    data = analysis_sample()
    stats = data['statistics']
    other = stats['rows']['b']
    if coverage_issue == 'different_window':
        other['recent_damage_window'] = (20., 22.3)
    elif coverage_issue == 'stale_window':
        other['recent_damage_window'] = (19., 22.)
    elif coverage_issue == 'uncertified':
        other['counter_snapshot_complete'] = False
    else:
        stats['unknown_sources'] = ['unknown']
    state.accept('sample', data)
    dto = state.snapshot()['live_analysis']
    assert dto['team_recent_dps'] is None
    assert dto['observed_peak_dps'] is None
    assert dto['operators'][0]['recent_dps'] == 100.
    assert dto['operators'][1]['recent_dps'] == (
        None if coverage_issue in ('stale_window', 'uncertified') else 0.)
    assert dto['team_total_damage'] == (
        None if coverage_issue in ('unattributed', 'uncertified') else 1730.)
    if coverage_issue == 'different_window':
        assert 'observed_contributions' not in dto and 'observed_team_recent_dps' not in dto
    elif coverage_issue == 'unattributed':
        assert dto['observed_contributions'] == {'a': 100., 'b': 0.}
    else:
        assert dto['observed_contributions'] == {'a': 100.}


def test_live_analysis_omits_composition_when_observed_output_falls_to_zero(tmp_path):
    state = DesktopState(tmp_path)
    for second, rate in [(10, 100.), (11, 0.)]:
        data = analysis_sample(second, rate)
        data['statistics']['rows']['b']['counter_snapshot_complete'] = False
        state.accept('sample', data)
        point = state.snapshot()['live_analysis']
        assert point['observed_team_recent_dps'] == rate
        assert point['partial_peak_dps'] == 100. and point['observed_peak_dps'] is None
        if rate:
            assert point['observed_contributions'] == {'a': 100.}
        else:
            assert 'observed_contributions' not in point


@pytest.mark.parametrize('partial_lane', [False, True])
def test_live_overview_retains_the_verified_team_subset(tmp_path, partial_lane):
    state = DesktopState(tmp_path)
    data = analysis_sample()
    stats = data['statistics']
    stats['unknown_sources'] = ['unmapped']
    if partial_lane:
        stats['rows']['a']['partial_damage'] = {'effective_damage': 100}
    state.accept('sample', data)
    dto = state.snapshot()['live_analysis']
    assert dto['team_total_damage'] is None
    assert dto['observed_team_total_damage'] == 1730
    assert dto['observed_team_average_dps'] == pytest.approx(1730 / 22.3)
    assert dto['observed_team_recent_dps'] == 100
    assert dto['partial_peak_dps'] == 100


def test_live_overview_partial_peak_survives_gaps_until_full_rate(tmp_path):
    state = DesktopState(tmp_path)
    for second, rate in [(10, 100), (11, 150), (12, 20)]:
        data = analysis_sample(second, rate)
        data['statistics']['rows']['b']['counter_snapshot_complete'] = False
        state.accept('sample', data)
        point = state.snapshot()['live_analysis']
        assert point['observed_team_total_damage'] == 1230
        assert point['observed_team_average_dps'] == pytest.approx(1230 / second)
        assert point['partial_peak_dps'] == (100 if second == 10 else 150)
        assert point['observed_peak_dps'] is None
    data['statistics']['rows']['a']['counter_snapshot_complete'] = False
    state.accept('sample', data)
    point = state.snapshot()['live_analysis']
    assert point['partial_peak_dps'] == 150
    assert 'observed_team_total_damage' not in point and 'observed_team_average_dps' not in point
    state.accept('sample', analysis_sample(13, 40))
    point = state.snapshot()['live_analysis']
    assert point['observed_peak_dps'] == 40 and 'partial_peak_dps' not in point


def test_live_overview_keeps_partial_peak_at_settlement_and_clears_it_for_next_battle(tmp_path):
    state = DesktopState(tmp_path)
    data = analysis_sample(10, 120)
    stats = data['statistics']
    stats['unknown_sources'] = ['unmapped']
    meter = DamageSettlement()
    meter.hit(9.9, 90., 0., 'physical', True, False, 100., 150., 100.)
    stats['rows']['a']['settled_damage'] = meter.result(5., 10., 10., stream_complete=True)
    state.accept('sample', data)
    stats['ended'] = True
    state.accept('lifecycle', 'ended')
    state.accept('sample', data)
    point = state.snapshot()['live_analysis']
    assert 'observed_team_recent_dps' not in point and point['partial_peak_dps'] == 120
    assert 'observed_contributions' not in point
    assert point['observed_team_total_damage'] == 1730  # The hit is already in the counter.
    state.accept('lifecycle', 'live')
    state.accept('sample', analysis_sample(0, battle_id='next'))
    point = state.snapshot()['live_analysis']
    assert point['observed_peak_dps'] is None and 'partial_peak_dps' not in point


def test_live_overview_observed_zero_needs_evidence_and_average_needs_time(tmp_path):
    state = DesktopState(tmp_path)
    data = analysis_sample(0)
    rows = data['statistics']['rows']
    rows['a']['damage'] = 0
    rows['b']['counter_snapshot_complete'] = False
    state.accept('sample', data)
    point = state.snapshot()['live_analysis']
    assert point['observed_team_total_damage'] == 0
    assert 'observed_team_average_dps' not in point and 'partial_peak_dps' not in point


def test_live_analysis_starts_with_first_increment_during_staggered_deployments(tmp_path):
    state = DesktopState(tmp_path)
    stats = Statistics('battle-a', 0)
    starts = {}
    for second in range(35):
        if second % 4 == 1 and len(starts) < 8:
            owner = f'unit-{second}'
            stats.register_source(owner, owner)
            starts[owner] = second
        stats.snapshot(second, {owner: dict(damage=100 * (second - start), healing=0)
                                for owner, start in starts.items()})
        data = analysis_sample(second)
        data['statistics'] = stats.result()
        state.accept('sample', data)
        point = state.snapshot()['live_analysis']
        if second < 2:
            assert point.get('observed_team_recent_dps') is None
        elif second < 34:
            assert point['team_recent_dps'] is point['observed_peak_dps'] is None
            # Only measured damage in the shared interval counts. A new
            # operator's first second cannot contribute five seconds of hits.
            duration = min(5, second - 1)
            expected = sum(100 * min(duration, second - t) for t in starts.values()) / duration
            assert point['observed_team_recent_dps'] == pytest.approx(expected)
            assert point['observed_contributions'] == pytest.approx({
                owner: 100 * min(duration, second - t) / duration
                for owner, t in starts.items() if second > t})
            assert sum(point['observed_contributions'].values()) == point['observed_team_recent_dps']
        else:
            assert point['team_recent_dps'] == point['observed_peak_dps'] == 800
            assert 'observed_team_recent_dps' not in point
            assert 'observed_contributions' not in point


def test_new_deployment_keeps_team_trace_continuous_without_inflating_peak(tmp_path):
    state = DesktopState(tmp_path)
    stats = Statistics('battle-a', 0)
    stats.register_source('a', 'a')
    for second in range(12):
        counters = {'a': dict(damage=100 * second, healing=0)}
        if second == 6:
            stats.register_source('b', 'b')
        if second >= 6:
            counters['b'] = dict(damage=500 * (second - 6), healing=0)
        stats.snapshot(second, counters)
        data = analysis_sample(second)
        data['statistics'] = stats.result()
        state.accept('sample', data)
        point = state.snapshot()['live_analysis']
        assert point['segment'] == 0
        if 6 <= second < 11:
            assert point['team_recent_dps'] is None
            assert point['observed_team_recent_dps'] == pytest.approx(100 + 100 * (second - 6))
            assert point['observed_peak_dps'] == 100
    assert point['team_recent_dps'] == point['observed_peak_dps'] == 600


def test_live_analysis_never_counts_a_preexisting_counter_or_bridges_a_gap(tmp_path):
    state = DesktopState(tmp_path)
    stats = Statistics('battle-a', 0)
    stats.snapshot(0, {})
    stats.register_source('a', 'a')
    for second, damage, expected in [(10, 9000, None), (10.5, 9050, 100),
                                     (12, 12000, None), (13, 12040, 40)]:
        if second == 12:
            stats.invalidate_snapshots()
        stats.snapshot(second, {'a': dict(damage=damage, healing=0)})
        data = analysis_sample(second)
        data['statistics'] = stats.result()
        state.accept('sample', data)
        point = state.snapshot()['live_analysis']
        assert point['team_recent_dps'] is None
        assert point.get('observed_team_recent_dps') == expected
    state.accept('lifecycle', 'ended')
    state.accept('sample', data)
    assert 'observed_team_recent_dps' not in state.snapshot()['live_analysis']


def test_live_analysis_uses_current_verified_hit_before_counter_has_a_delta(tmp_path):
    state = DesktopState(tmp_path)
    data = dict(analysis_sample(12.), event_status='recording')
    meter = DamageSettlement()
    meter.hit(11.9, 90., 0., 'physical', True, False, 100., 150., 100.)
    row = data['statistics']['rows']['a']
    del data['statistics']['rows']['b']
    row.update(recent_damage=None, recent_damage_window=None,
               settled_damage=meter.result(7., 12., 12., stream_complete=True))
    state.accept('sample', data)
    point = state.snapshot()['live_analysis']
    assert point['team_recent_dps'] is point['observed_peak_dps'] is None
    assert point['observed_team_recent_dps'] == 20
    for change in (dict(observed_recent_damage_complete=False),
                   dict(observed_recent_damage_complete=True, observed_recent_damage_window=(6., 11.))):
        row['settled_damage'].update(change)
        state.accept('sample', data)
        assert 'observed_team_recent_dps' not in state.snapshot()['live_analysis']


def test_aligned_hits_keep_trend_continuous_when_one_counter_drops_out(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', analysis_sample(11.))
    data = dict(analysis_sample(12.), event_status='recording')
    meter = DamageSettlement()
    meter.hit(11.9, 90., 0., 'physical', True, False, 100., 150., 100.)
    data['statistics']['rows']['b'].update(counter_snapshot_complete=False, recent_damage=None,
        recent_damage_window=None, settled_damage=meter.result(7., 12., 12., stream_complete=True))
    state.accept('sample', data)
    point = state.snapshot()['live_analysis']
    assert point['team_recent_dps'] is point['team_total_damage'] is None
    assert point['observed_team_recent_dps'] == 120
    assert point['observed_contributions'] == {'a': 100., 'b': 20.}
    assert point['operators'][1]['recent_dps'] is None
    assert point['observed_team_total_damage'] == 1230 + 100
    assert point['observed_team_average_dps'] == pytest.approx(1330 / 12)
    assert point['segment'] == 0 and point['observed_peak_dps'] == 100


def test_live_analysis_preserves_peak_across_gaps_and_resets_at_new_battle(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', analysis_sample(20., 50.))
    first = state.snapshot()['live_analysis']

    state.last_progress -= 1
    assert state.snapshot()['status'] == 'paused'
    assert state.snapshot()['live_analysis'] == first

    event_gap = dict(analysis_sample(21., 90.), event_status='gap')
    state.accept('sample', event_gap)
    dto = state.snapshot()['live_analysis']
    assert dto['segment'] == 0 and dto['observed_peak_dps'] == 90.

    counter_gap = analysis_sample(22., 999.)
    counter_gap['statistics']['rows']['b']['counter_snapshot_complete'] = False
    state.accept('sample', counter_gap)
    state.accept('sample', analysis_sample(23., 70.))
    dto = state.snapshot()['live_analysis']
    assert dto['segment'] == 1 and dto['observed_peak_dps'] == 90.

    state.accept('error', 'lost')
    assert state.snapshot()['status'] == 'disconnected'
    assert state.snapshot()['live_analysis'] == dto
    state.accept('sample', analysis_sample(24., 80.))
    dto = state.snapshot()['live_analysis']
    assert dto['segment'] == 2 and dto['observed_peak_dps'] == 90.

    terminal = analysis_sample(24., 1000.)
    terminal['statistics']['ended'] = True
    state.accept('lifecycle', 'ended')
    state.accept('sample', terminal)
    dto = state.snapshot()['live_analysis']
    assert dto['team_total_damage'] == 1730.
    assert dto['team_recent_dps'] is None
    assert dto['segment'] == 2 and dto['observed_peak_dps'] == 90.

    state.accept('lifecycle', 'live')
    state.accept('sample', analysis_sample(2., 15., battle_id='battle-b'))
    dto = state.snapshot()['live_analysis']
    assert dto['battle_id'] == 'battle-b'
    assert dto['segment'] == 0 and dto['observed_peak_dps'] == 15.


def test_live_analysis_cuts_series_when_stale_and_recovers(tmp_path):
    state = DesktopState(tmp_path)
    data = analysis_sample(20.)
    state.accept('sample', data)
    first = state.snapshot()['live_analysis']
    data['captured_monotonic'] -= 3
    assert state.snapshot()['status'] == 'stale'
    assert state.snapshot()['live_analysis'] == first
    state.accept('sample', analysis_sample(23., 30.))
    resumed = state.snapshot()['live_analysis']
    assert resumed['segment'] == 1
    assert resumed['observed_peak_dps'] == 100.


def test_panel_details_keep_owners_outside_rank_and_in_old_history(tmp_path):
    legacy = record().to_dict()
    for key in tuple(legacy['statistics']['rows']['a']):
        if 'skill' in key:
            del legacy['statistics']['rows']['a'][key]
    BattleHistory(tmp_path / 'history').save(BattleRecord.from_dict(legacy))
    state = DesktopState(tmp_path)
    data = analysis_sample()
    data['statistics']['rows']['b'].update(
        overkill_damage=100., overkill_damage_by_type={'physical': 100.},
        overkill_coverage_complete=True, overkill_type_complete=True,
        skill_damage_effective=75., non_skill_damage_effective=325.,
        skill_split_effective_complete=True)
    state.accept('sample', data)
    config = state.layout.panels[0].to_dict()
    cmd(state, 'panel_update', config=dict(config, ranking='dps', effective_only=True))
    snapshot = state.snapshot()
    view = snapshot['panels'][0]
    assert not any(entry['owner_id'] == 'b' for entry in view['entries'])
    assert view['details_by_owner']['b']['effective_damage_by_type'] == {'physical': 400.}
    assert view['details_by_owner']['b']['skill_damage_effective'] == 75.
    assert snapshot['history_selected']['view']['details_by_owner']['a']['skill_damage'] is None


def boss_fixture():
    return dict(damage=180., effective_damage=160., overkill_damage=20.,
                counter_snapshot_complete=True, event_coverage_complete=True,
                overkill_coverage_complete=True, overkill_type_complete=True,
                damage_by_type={'arts': 180.}, overkill_damage_by_type={'arts': 20.},
                observed_damage=180., active_damage=4., engagement_damage=45.,
                recent_damage=36., recent_damage_window=(17.3, 22.3),
                recent_overkill_damage=20., recent_damage_by_type={'arts': 36.},
                skill_damage=120., non_skill_damage=60., skill_damage_effective=100.,
                non_skill_damage_effective=60., skill_split_complete=True,
                skill_split_effective_complete=True, mitigation_rate=10.)


def boss_analysis_sample(game_time, *, battle_id='battle-a'):
    data = analysis_sample(game_time, battle_id=battle_id)
    data.update(event_status='recording', event_error=None)
    stats = data['statistics']
    stats['boss_damage_available'] = True
    for row in stats['rows'].values():
        row['boss_damage'] = dict(
            boss_fixture(), recent_damage_window=(max(0., game_time - 5), game_time))
    stats['rows']['b']['boss_damage'].update(recent_damage=0., recent_overkill_damage=0.)
    return data


def test_boss_trend_samples_both_scopes_independent_of_panel_filter(tmp_path):
    state = DesktopState(tmp_path)
    assert state.snapshot()['boss_live_analysis'] is None
    state.accept('sample', boss_analysis_sample(21.))
    before = state.snapshot()
    raw = before['boss_live_analysis']
    effective = before['boss_effective_live_analysis']
    assert raw == {
        'battle_id': 'battle-a', 'game_time': 21., 'segment': 0, 'team_recent_dps': 36.,
        'operators': [{'owner_id': 'a', 'name': '赫默', 'recent_dps': 36.},
                      {'owner_id': 'b', 'name': '夜刀', 'recent_dps': 0.}],
    }
    assert effective['team_recent_dps'] == 32.
    assert [op['recent_dps'] for op in effective['operators']] == [32., 0.]
    assert before['live_analysis']['team_recent_dps'] == 100.
    cmd(state, 'panel_update', config=dict(state.layout.panels[0].to_dict(),
                                           boss_only=True, effective_only=True))
    assert state.snapshot()['boss_live_analysis'] == raw
    assert state.snapshot()['boss_effective_live_analysis'] == effective


def test_boss_trend_preserves_unknown_scopes_and_breaks_on_event_gaps(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', boss_analysis_sample(20.))
    partial = boss_analysis_sample(21.)
    partial['statistics']['rows']['a']['boss_damage']['overkill_coverage_complete'] = False
    state.accept('sample', partial)
    snapshot = state.snapshot()
    raw = snapshot['boss_live_analysis']
    effective = snapshot['boss_effective_live_analysis']
    assert raw['team_recent_dps'] == 36. and raw['segment'] == 0
    assert effective['team_recent_dps'] is None and effective['segment'] == 1
    assert [op['recent_dps'] for op in effective['operators']] == [None, 0.]

    # Even a stale previous calculation must not carry through an event gap.
    gap = dict(boss_analysis_sample(22.), event_status='gap')
    state.accept('sample', gap)
    snapshot = state.snapshot()
    assert snapshot['live_analysis']['team_recent_dps'] == 100.
    assert snapshot['live_analysis']['segment'] == 0
    for key in ('boss_live_analysis', 'boss_effective_live_analysis'):
        assert snapshot[key]['team_recent_dps'] is None
        assert all(op['recent_dps'] is None for op in snapshot[key]['operators'])
    assert snapshot['boss_live_analysis']['segment'] == 1
    assert snapshot['boss_effective_live_analysis']['segment'] == 2

    state.accept('sample', boss_analysis_sample(23.))
    assert state.snapshot()['boss_live_analysis']['segment'] == 1
    state.accept('error', 'lost')
    state.accept('sample', boss_analysis_sample(24.))
    assert state.snapshot()['boss_live_analysis']['segment'] == 2
    assert state.snapshot()['boss_effective_live_analysis']['segment'] == 3

    terminal = boss_analysis_sample(25.)
    terminal['statistics']['ended'] = True
    state.accept('sample', terminal)
    assert state.snapshot()['boss_live_analysis']['team_recent_dps'] is None
    assert state.snapshot()['boss_live_analysis']['segment'] == 2
    state.accept('sample', analysis_sample(3., battle_id='battle-b'))
    assert state.snapshot()['boss_live_analysis'] is None
    assert state.snapshot()['boss_effective_live_analysis'] is None


def test_verified_boss_chart_keeps_observed_rates_separate_from_complete_rates(tmp_path):
    state = DesktopState(tmp_path)
    sample = boss_analysis_sample(21.)
    rows = sample['statistics']['rows']
    rows['a']['settled_damage'] = {}
    rows['a']['boss_damage']['settled_damage'] = dict(
        effective_damage=90., recent_effective_damage=18., recent_effective_damage_window=(16., 21.),
        recent_effective_damage_complete=False)
    rows['b']['settled_damage'] = {}
    rows['b']['boss_damage']['settled_damage'] = {}
    sample['statistics']['boss_damage_available'] = False
    state.accept('sample', sample)
    snapshot = state.snapshot()
    assert snapshot['boss_live_analysis'] is None
    effective = snapshot['boss_effective_live_analysis']
    assert effective['team_recent_dps'] is None
    assert [(row['recent_dps'], row['observed_recent_dps']) for row in effective['operators']] == [
        (None, 18.), (None, None)]

    rows['a']['boss_damage']['settled_damage'].update(
        observed_boss_damage=100., observed_boss_recent_damage=20.,
        observed_boss_recent_window=(16., 21.), observed_boss_recent_damage_complete=True,
        recent_effective_damage_complete=True)
    rows['b']['boss_damage']['settled_damage'].update(
        observed_boss_damage=50., observed_boss_recent_damage=10.,
        observed_boss_recent_window=(16., 21.), observed_boss_recent_damage_complete=True,
        effective_damage=45., recent_effective_damage=9.,
        recent_effective_damage_window=(16., 21.), recent_effective_damage_complete=True)
    state.accept('sample', sample)
    snapshot = state.snapshot()
    assert snapshot['boss_live_analysis']['team_recent_dps'] == 30.
    assert snapshot['boss_effective_live_analysis']['team_recent_dps'] == 27.

    state.accept('sample', dict(sample, event_status='gap'))
    effective = state.snapshot()['boss_effective_live_analysis']
    assert effective['team_recent_dps'] is None and effective['segment'] == 1
    assert all(row['recent_dps'] is None and row['observed_recent_dps'] is None for row in effective['operators'])


def test_unassigned_hits_only_limit_team_metrics_in_the_affected_scope(tmp_path):
    state = DesktopState(tmp_path)
    data = boss_analysis_sample(21.)
    stats = data['statistics']
    stats['settlement_unassigned'] = dict(hits=2, hp=200., shield=0., unscoped_hits=2, boss_hits=0)
    for owner, row in stats['rows'].items():
        meter = DamageSettlement()
        meter.hit(20., 90. if owner == 'a' else 60., 0., 'physical', True, False, 100., 150., 100.)
        row['settled_damage'] = meter.result(16., 21., 21., stream_complete=True)
        row['boss_damage']['settled_damage'] = meter.result(16., 21., 21., stream_complete=True, boss=True)
    state.accept('sample', data)

    raw = state.view(PanelConfig(), stats)
    assert raw['team_coverage_note'] == ''
    assert raw['share_known'] and raw['footer_total_complete'] and raw['footer_rate_complete']

    raw_engagement = PanelConfig(rate_basis=RateBasis.ENGAGEMENT)
    raw = state.view(raw_engagement, stats)
    assert '2 次伤害命中未归属' in raw['team_coverage_note']
    assert raw['share_known'] and raw['footer_total_complete'] and not raw['footer_rate_complete']
    raw = state.view(replace(raw_engagement, ranking=Ranking.DPS), stats)
    assert raw['share_scope'] == 'known'

    for ranking in (Ranking.TOTAL, Ranking.RECENT, Ranking.DPS):
        view = state.view(PanelConfig(effective_only=True, ranking=ranking), stats)
        assert '2 次伤害命中未归属' in view['team_coverage_note']
        assert '未归属' not in view['share_note']
        assert view['share_scope'] == 'known'
        assert not view['footer_total_complete'] and not view['footer_rate_complete']
        assert all(not entry['incomplete'] and not entry['coverage'] for entry in view['entries'])

    boss = PanelConfig(boss_only=True, effective_only=True)
    assert state.view(boss, stats)['share_known']
    assert state.snapshot()['boss_effective_live_analysis']['team_recent_dps'] == 30.
    stats['settlement_unassigned']['boss_hits'] = 1
    view = state.view(boss, stats)
    assert '首领伤害覆盖不完整 · 1 次命中' in view['team_coverage_note']
    assert not view['share_known']
    assert all(not entry['incomplete'] and not entry['coverage'] for entry in view['entries'])
    state.accept('sample', data)
    trend = state.snapshot()['boss_effective_live_analysis']
    assert trend['team_recent_dps'] is None
    assert [operator['recent_dps'] for operator in trend['operators']] == [18., 12.]

    stats['rows']['a']['settled_damage'].update(complete=False, reason='部分命中的扣盾证据不完整',
                                             unverified_hits=1, unverified_share=1.)
    view = state.view(PanelConfig(effective_only=True), stats)
    assert view['entries'][0]['coverage']['effective_damage']['unverified_hits'] == 1
    assert view['entries'][1]['coverage'] == {}


@pytest.mark.parametrize('current', [True, False])
def test_archived_team_coverage_preserves_recorded_personal_evidence(tmp_path, current):
    archive = record().to_dict()
    archive['event_status'] = 'finished'
    stats = archive['statistics']
    stats['settlement_unassigned'] = dict(hits=2, hp=50., shield=0.)
    if current:
        stats['settlement_unassigned'].update(unscoped_hits=2, boss_hits=0)
    meter = DamageSettlement()
    meter.hit(11., 190., 0., 'physical', True, False, 200., 250., 200.)
    stats['rows']['a']['settled_damage'] = meter.result(6., 12., 12., stream_complete=current, live=False)
    payload = BattleRecord.from_dict(archive)
    BattleHistory(tmp_path / 'history').save(payload)

    state = DesktopState(tmp_path)
    cmd(state, 'history_config', config={'effective_only': True})
    cmd(state, 'history_select', battle_id=payload.battle_id)
    history = state.snapshot()['history_selected']['view']
    assert history['share_scope'] == 'known' and history['footer_total'] == 190.
    assert not history['footer_total_complete']
    entry, = history['entries']
    if current:
        assert '2 次伤害命中未归属' in history['team_coverage_note']
        assert not entry['incomplete'] and entry['coverage'] == {}
    else:
        assert '2 次命中的归属或目标待确认' in history['team_coverage_note']
        assert entry['coverage']['effective_damage']['reason'] == '结算事件覆盖不完整'


@pytest.mark.parametrize('basis,expected', [
    ('recent_5s', 32.), ('engagement', 40.), ('full_cycle', 20.),
])
@pytest.mark.parametrize('ranking', ['total', 'dps'])
def test_boss_only_uses_scoped_rates_and_details_without_changing_global_stats(tmp_path, basis, expected, ranking):
    state = DesktopState(tmp_path)
    data = analysis_sample()
    data.update(event_status='recording', event_error=None)
    stats = data['statistics']
    stats['boss_damage_available'] = True
    stats['rows']['a'].update(boss_damage=boss_fixture(), presence_complete=True, presence_seconds=8.)
    # A known zero participates in the denominator without appearing as a rank.
    stats['rows']['b']['boss_damage'] = dict(
        boss_fixture(), damage=0., effective_damage=0., observed_damage=0., active_damage=0.,
        recent_damage=0., engagement_damage=None, overkill_damage=0., recent_overkill_damage=0.)
    stats['rows']['b'].update(presence_complete=True, presence_seconds=8.)
    state.accept('sample', data)
    cfg = state.layout.panels[0].to_dict()
    cmd(state, 'panel_update', config=dict(cfg, boss_only=True, effective_only=True,
                                           rate_basis=basis, ranking=ranking))
    snapshot = state.snapshot()
    view = snapshot['panels'][0]
    a, = view['entries']
    assert view['boss_damage_available']
    assert (a['owner_id'], a['value'], a['rate'], a['share']) == (
        'a', expected if ranking == 'dps' else 160., expected, 1.)
    assert view['footer_total'] == 160. and view['share_scope'] == 'team'
    assert view['details_by_owner']['a']['damage'] == 180.
    assert view['details_by_owner']['a']['readings']['mitigation']['fraction'] == .1
    assert view['details_by_owner']['a']['effective_damage_by_type'] == {'arts': 160.}
    assert view['details_by_owner']['a']['skill_damage_effective'] == 100.
    assert view['rates']['a']['damage']['text'] == '40/s'
    assert snapshot['totals']['damage'] == 1730.
    assert stats['rows']['a']['damage'] == 1230.

    cmd(state, 'panel_update', config=dict(cfg, boss_only=True, effective_only=False))
    total = state.snapshot()['panels'][0]
    assert total['entries'][0]['value'] == 180.
    assert total['details_by_owner']['a']['skill_damage'] == 120.

    cmd(state, 'panel_update', config=dict(cfg, boss_only=True, category='healing'))
    healing = state.snapshot()['panels'][0]
    assert healing['config']['boss_only'] and healing['entries'][0]['value'] == 615.
    assert 'boss_damage_available' not in healing
    assert LayoutStore(tmp_path / 'layout.json').load().layout.panels[0].boss_only


def test_boss_only_history_uses_archived_scope_and_reports_legacy_unknown(tmp_path):
    old = record(0).to_dict()
    old['statistics'].pop('boss_damage_available', None)
    old['statistics'].pop('boss_damage_reason', None)
    old['statistics']['rows']['a'].pop('boss_damage', None)
    new = record(1).to_dict()
    new['statistics']['boss_damage_available'] = True
    new['statistics']['rows']['a']['boss_damage'] = boss_fixture()
    history = BattleHistory(tmp_path / 'history')
    history.save(BattleRecord.from_dict(old))
    history.save(BattleRecord.from_dict(new))
    state = DesktopState(tmp_path)
    cmd(state, 'history_config', config={'boss_only': True, 'effective_only': True})
    cmd(state, 'history_select', battle_id='battle:1')
    selected = state.snapshot()['history_selected']
    assert selected['view']['entries'][0]['value'] == 160.
    target = tmp_path / 'boss-filter.json'
    cmd(state, 'export', format='json', path=str(target), battle_id=selected['battle_id'])
    assert exported_record(target.read_text('utf-8'))[1]['statistics']['rows']['a']['damage'] == 230.

    cmd(state, 'history_select', battle_id='battle:0')
    view = state.snapshot()['history_selected']['view']
    assert not view['boss_damage_available']
    assert '未记录首领伤害' in view['empty_text']
    assert not view['entries'] and view['footer_total'] is None
    assert view['details_by_owner']['a']['damage'] is None


def test_boss_only_does_not_report_partial_effective_data_as_zero(tmp_path):
    state = DesktopState(tmp_path)
    data = analysis_sample()
    stats = data['statistics']
    stats.update(boss_damage_available=True, boss_damage_reason='部分目标身份未确认')
    stats['rows']['a']['boss_damage'] = dict(
        boss_fixture(), effective_damage=None, overkill_coverage_complete=False)
    state.accept('sample', data)
    cmd(state, 'panel_update', config=dict(state.layout.panels[0].to_dict(),
                                           boss_only=True, effective_only=True))
    view = state.snapshot()['panels'][0]
    assert view['boss_damage_available']
    assert not view['entries'] and view['footer_total'] is None
    assert view['empty_text'] == '部分目标身份未确认'


def test_rate_does_not_change_ranks_bars_shares_and_shield_rejects_engagement(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', sample())
    old = state.snapshot()['panels'][0]
    config = dict(state.layout.panels[0].to_dict(), rate_basis='engagement')
    cmd(state, 'panel_update', config=config)
    new = state.snapshot()['panels'][0]
    for key in ('owner_id', 'value', 'bar_ratio', 'share'):
        assert [e[key] for e in old['entries']] == [e[key] for e in new['entries']]
    assert all(e['rate'] is None for e in new['entries'])
    with pytest.raises(ValueError):
        cmd(state, 'panel_update', config=dict(config, category='shield'))


@pytest.mark.parametrize('theme', ['lone-trail-modern', 'people', 'babel'])
def test_theme_and_panel_management_persist_without_touching_live_or_history(tmp_path, theme):
    state = DesktopState(tmp_path)
    state.accept('sample', sample())
    state.history.save(record())
    state.refresh_history()
    selected, last = state.selected, state.last
    cmd(state, 'panel_duplicate', panel_id='default')
    second = state.layout.panels[-1].panel_id
    assert second != 'default'
    hud = dict(panel_id=second, x=10, y=20, width=410, height=430, opacity=.83, locked=True)
    cmd(state, 'placement', gui=dict(x=50, y=60, width=1200, height=800), huds=[hud])
    cmd(state, 'theme', theme=theme)
    assert state.snapshot()['layout']['theme'] == theme
    assert state.last is last and state.selected is selected
    assert state.layout.huds[0].to_dict() == hud
    restarted = DesktopState(tmp_path)
    assert restarted.layout == state.layout
    cmd(state, 'theme', theme='lone-trail')
    assert DesktopState(tmp_path).layout.theme == 'lone-trail'
    cmd(state, 'panel_delete', panel_id=second)
    assert not state.layout.huds
    assert state.last is last
    with pytest.raises(ValueError, match='至少'):
        cmd(state, 'panel_delete', panel_id='default')


def test_hud_styles_are_per_panel_and_survive_closing_and_restarting(tmp_path):
    state = DesktopState(tmp_path)
    cmd(state, 'panel_duplicate', panel_id='default')
    second = state.layout.panels[-1].panel_id
    assert state.snapshot()['layout']['hud_styles'] == {}

    cmd(state, 'hud_style', panel_id='default',
        style={'name_font': 21.5, 'name_width': 168, 'column_gap': 9, 'bar_width': 0})
    cmd(state, 'hud_style', panel_id=second, style={'width': 700, 'row_gap': 4, 'scale': 0.8})
    profiles = state.snapshot()['layout']['hud_styles']
    default_style = dict(title_font=20, name_font=15, number_font=15, width=484,
                         row_height=46, title_height=44, portrait_size=38,
                         rank_width=28, portrait_width=52, name_width=92, bar_width=158,
                         total_width=78, rate_width=76, share_width=68,
                         row_gap=1, column_gap=2, padding=4, scale=1.0)
    assert profiles['default'] == dict(default_style, name_font=21.5, name_width=168,
                                       column_gap=9, bar_width=0)
    assert profiles[second] == dict(default_style, width=700, row_gap=4, scale=0.8)

    gui = dict(x=50, y=60, width=1200, height=800)
    hud = dict(panel_id=second, x=-700, y=30, width=830, height=480, opacity=.83, locked=True)
    cmd(state, 'placement', gui=gui, huds=[hud])
    assert state.snapshot()['layout']['huds'] == [hud]
    cmd(state, 'placement', gui=gui, huds=[])
    state = DesktopState(tmp_path)
    assert state.snapshot()['layout']['hud_styles'] == profiles
    assert state.snapshot()['layout']['huds'] == []

    cmd(state, 'hud_style', panel_id='default', style=None)
    assert state.snapshot()['layout']['hud_styles'] == {second: profiles[second]}
    cmd(state, 'panel_delete', panel_id=second)
    assert DesktopState(tmp_path).snapshot()['layout']['hud_styles'] == {}
    with pytest.raises(ValueError, match='源面板'):
        cmd(state, 'hud_style', panel_id=second, style={'width': 700})


@pytest.mark.parametrize('style', [
    {'number_font': True}, {'title_font': float('nan')}, {'width': float('inf')},
    {'row_height': 0}, {'column_gap': -1}, {'share_width': 601}, {'unknown': 18}, [],
])
def test_bad_hud_style_command_preserves_saved_profile(tmp_path, style):
    state = DesktopState(tmp_path)
    cmd(state, 'hud_style', panel_id='default', style={'number_font': 19})
    before = state.layout
    original = state.store.path.read_bytes()

    with pytest.raises(ValueError, match='HUD 样式'):
        cmd(state, 'hud_style', panel_id='default', style=style)

    assert state.layout == before
    assert state.store.path.read_bytes() == original


def test_number_units_reformats_live_and_history_without_changing_raw_data(tmp_path):
    state = DesktopState(tmp_path)
    data = sample()
    archived = record().to_dict()
    values = dict(damage=1_234_567.89, recent_damage=23_456.78,
                  engagement_damage=20_000., damage_by_type={'physical': 1_234_567.89})
    data['statistics']['rows']['a'].update(values)
    archived['statistics']['rows']['a'].update(values, recent_damage_window=[7., 12.])
    state.history.save(BattleRecord.from_dict(archived))
    state.refresh_history()
    original_sample = copy.deepcopy(data)
    state.accept('sample', data)
    before = copy.deepcopy(state.snapshot())
    original_export = tmp_path / 'western.json'
    cmd(state, 'export', format='json', path=str(original_export),
        battle_id=before['history_selected']['battle_id'])

    cmd(state, 'number_units', number_units='chinese')

    after = state.snapshot()
    assert before['layout']['number_units'] == 'western'
    assert after['layout']['number_units'] == 'chinese'
    assert data == original_sample
    assert after['live_analysis'] == before['live_analysis']
    assert after['totals'] == before['totals']
    assert after['history_selected']['battle_id'] == before['history_selected']['battle_id']
    for old, new in [(before['panels'][0], after['panels'][0]),
                     (before['history_selected']['view'], after['history_selected']['view'])]:
        assert [entry['owner_id'] for entry in new['entries']] == [entry['owner_id'] for entry in old['entries']]
        assert new['source'] == old['source']
        assert new['footer_total'] == old['footer_total']
        assert new['footer_rate'] == old['footer_rate']
        assert old['footer_total_display'] == '1.2M'
        assert new['footer_total_display'] == '123.5万'
        assert old['footer_rate_display'] == '23.5K/s'
        assert new['footer_rate_display'] == '2.3万/s'
        original, reformatted = old['entries'][0], new['entries'][0]
        for key in ('value', 'exact_value', 'rate', 'share', 'bar_ratio', 'segments'):
            assert reformatted[key] == original[key]
        assert original['display_value'] == '1.2M'
        assert reformatted['display_value'] == '123.5万'
        assert original['rate_text'] == '23.5K/s'
        assert reformatted['rate_text'] == '2.3万/s'
        assert old['rates']['a']['damage']['text'] == '20K/s'
        assert new['rates']['a']['damage']['text'] == '2万/s'

    new_export = tmp_path / 'chinese.json'
    cmd(state, 'export', format='json', path=str(new_export),
        battle_id=after['history_selected']['battle_id'])
    assert new_export.read_bytes() == original_export.read_bytes()
    restarted = DesktopState(tmp_path)
    assert restarted.layout.number_units == 'chinese'
    assert restarted.snapshot()['history_selected']['view']['entries'][0]['display_value'] == '123.5万'


def test_number_units_defaults_for_older_layout_and_rejects_invalid_setting(tmp_path):
    original = DesktopState(tmp_path).layout.to_dict()
    del original['number_units']
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps(original), encoding='utf-8')

    state = DesktopState(tmp_path)
    assert state.snapshot()['layout']['number_units'] == 'western'
    with pytest.raises(ValueError, match='未知数值单位'):
        cmd(state, 'number_units', number_units=['invalid'])
    assert state.layout.number_units == 'western'
    assert json.loads(path.read_text(encoding='utf-8')) == original


def test_history_selection_is_immutable_across_refresh_eviction_and_new_battle(tmp_path):
    state = DesktopState(tmp_path)
    first = record(1)
    state.history.save(first)
    state.refresh_history()
    selected = state.selected
    for i in range(2, 103):
        state.history.save(record(i))
    cmd(state, 'history_refresh')
    assert selected.battle_id not in state.records
    assert state.selected is selected
    state.accept('sample', sample())
    new = dict(sample(), battle_id='new', session='new')
    state.accept('sample', new)
    assert state.snapshot()['battle_id'] == 'new'
    assert state.snapshot()['history_selected']['battle_id'] == first.battle_id
    assert state.snapshot()['panels'][0]['entries'][0]['value'] == 1230
    assert not state.history.path_for(first.battle_id).exists()
    cmd(state, 'history_select', battle_id='battle:102')
    target = tmp_path / 'evicted-selection.json'
    cmd(state, 'export', format='json', path=str(target), battle_id=first.battle_id)
    assert exported_record(target.read_text('utf-8'))[1] == first.to_dict()


@pytest.mark.parametrize('version', [None, 0, 2, '1', True])
def test_incompatible_protocol_refuses_before_state_mutation(tmp_path, version):
    state = DesktopState(tmp_path)
    # JSON bool must not be accepted as an integer protocol version.
    with pytest.raises(ValueError, match='版本'):
        state.command(dict(version=version, op='theme', theme='people'))
    assert state.layout.theme == 'lone-trail'


def test_theme_command_rejects_retired_skin_without_overwriting_saved_choice(tmp_path):
    state = DesktopState(tmp_path)
    cmd(state, 'theme', theme='people')
    with pytest.raises(ValueError, match='未知皮肤'):
        cmd(state, 'theme', theme='original')
    assert state.layout.theme == 'people'
    assert DesktopState(tmp_path).layout.theme == 'people'


def test_json_lines_handshake_state_error_and_clean_exit(tmp_path):
    state = DesktopState(tmp_path)
    messages = [dict(version=1, id=1, op='snapshot'),
                dict(version=999, id=2, op='hello'),
                dict(version=1, id=3, op='hello'),
                dict(version=1, id=4, op='snapshot'),
                dict(version=1, id=5, op='quit')]
    output = io.StringIO()
    serve(io.StringIO(''.join(json.dumps(m)+'\n' for m in messages)), output, state)
    values = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [v['kind'] for v in values] == ['error', 'error', 'hello', 'snapshot', 'bye']
    assert [v['id'] for v in values] == [1, 2, 3, 4, 5]
    assert values[2]['result']['transport'] == 'stdio-jsonl'
    assert values[2]['result']['request_replay'] is True
    assert values[3]['state']['status'] == 'waiting'


def test_chart_format_is_negotiated_without_modifying_the_recording(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / 'desktop/ArkDPS.Desktop.Tests/Fixtures/enemy-chart.json'
    expected = json.loads(fixture.read_text(encoding='utf8'))
    source = copy.deepcopy(expected['telemetry'])
    state = DesktopState(tmp_path)
    state.accept('sample', dict(sample(), enemy=source, captured_monotonic=time.monotonic()))
    messages = [dict(version=1, id=1, op='hello', enemy_chart='chart_v1'),
                dict(version=1, id=2, op='snapshot'), dict(version=1, id=2, op='snapshot'),
                dict(version=1, id=3, op='hello', enemy_chart='unknown'),
                dict(version=1, id=4, op='hello'), dict(version=1, id=5, op='snapshot')]
    output = io.StringIO()
    serve(io.StringIO(''.join(json.dumps(m)+'\n' for m in messages)), output, state)
    lines = output.getvalue().splitlines()
    replies = [json.loads(line) for line in lines]
    assert len(replies) == len(messages) and all(reply['ok'] for reply in replies)
    assert replies[0]['result']['enemy_chart'] == 'chart_v1' and lines[1] == lines[2]
    assert 'enemy_chart' not in replies[3]['result'] and 'enemy_chart' not in replies[4]['result']
    for index, reply in enumerate(replies):
        view = reply['state']['enemy']
        # The ordinary display resolver also provides a name and code.
        assert view.pop('rows')[0]['uid'] == 'target'
        want = expected['display' if index < 3 else 'telemetry']
        assert view == {k: v for k, v in want.items() if k != 'rows'}
    assert state.last['enemy'] == expected['telemetry'] == source


def test_bad_json_is_diagnostic_not_protocol_corruption(tmp_path):
    output = io.StringIO()
    serve(io.StringIO('not JSON\n'), output, DesktopState(tmp_path))
    value = json.loads(output.getvalue())
    assert value['kind'] == 'error' and not value['ok']


def test_same_request_replays_reply_without_applying_command_or_events_twice(tmp_path):
    state = DesktopState(tmp_path)

    class Worker:
        events = queue.Queue()

    worker = Worker()
    first = dict(version=1, id=1, op='hello')
    mutation = dict(version=1, id=2, op='panel_add')
    conflict = dict(version=1, id=2, op='theme', theme='people')
    followup = dict(version=1, id=3, op='snapshot')
    output = io.StringIO()

    def command_lines():
        for request in (first, mutation):
            yield json.dumps(request) + '\n'
        worker.events.put(('connection', '新连接状态'))
        for request in (conflict, mutation, first, followup):
            yield json.dumps(request) + '\n'

    class Input:
        lines = iter(command_lines())

        def readline(self, _limit):
            return next(self.lines, '')

    serve(Input(), output, state, worker)

    lines = output.getvalue().splitlines()
    replies = [json.loads(line) for line in lines]
    assert [reply['kind'] for reply in replies] == ['hello', 'state', 'error', 'state', 'error', 'snapshot']
    assert [reply['id'] for reply in replies] == [1, 2, 2, 2, 1, 3]
    assert lines[1] == lines[3]
    assert replies[1]['state']['connection_text'] != '新连接状态'
    assert replies[-1]['state']['connection_text'] == '新连接状态'
    assert len(state.layout.panels) == 2
    assert state.layout.theme == 'lone-trail'


def test_same_request_replays_original_command_error(tmp_path):
    state = DesktopState(tmp_path)
    failed = dict(version=1, id=2, op='theme', theme='original')
    requests = (dict(version=1, id=1, op='hello'), failed, failed,
                dict(version=1, id=3, op='snapshot'))
    output = io.StringIO()
    with patch.object(state, 'command', wraps=state.command) as command:
        serve(io.StringIO(''.join(json.dumps(request) + '\n' for request in requests)), output, state)
    lines = output.getvalue().splitlines()
    assert lines[1] == lines[2]
    assert json.loads(lines[1])['kind'] == 'error'
    assert json.loads(lines[-1])['kind'] == 'snapshot'
    assert command.call_count == 2


def test_request_without_delimiter_at_eof_does_not_apply_command(tmp_path):
    state = DesktopState(tmp_path)
    first = dict(version=1, id=1, op='hello')
    interrupted = dict(version=1, id=2, op='panel_add')
    output = io.StringIO()
    serve(io.StringIO(json.dumps(first) + '\n' + json.dumps(interrupted)), output, state)
    assert [json.loads(line)['kind'] for line in output.getvalue().splitlines()] == ['hello']
    assert len(state.layout.panels) == 1


@pytest.mark.parametrize(('bad_state', 'message'), [
    ({'field': object()}, 'worker 无法编码响应'),
    ({'field': float('nan')}, 'worker 无法编码响应'),
    ({'field': '战' * 600}, 'worker 响应长度越界'),
])
def test_failed_reply_keeps_command_stream_usable(tmp_path, monkeypatch, capsys, bad_state, message):
    import desktop_bridge
    from game_assets import GameAssets

    # Keep hello independent of the number of shipped atlases. Only the
    # history_refresh payload should exceed this artificially small limit.
    monkeypatch.setattr(desktop_bridge, 'game_assets', GameAssets)
    monkeypatch.setattr(desktop_bridge, 'MAX_MESSAGE', 1024)
    monkeypatch.delenv('ARKDPS_BRIDGE_TRACE', raising=False)
    state = DesktopState(tmp_path)
    states = iter(({}, bad_state, {'status': 'waiting'}, {}))
    monkeypatch.setattr(state, 'snapshot', lambda: next(states))
    operations = ('hello', 'history_refresh', 'snapshot', 'quit')
    requests = [dict(version=1, id=index, op=op) for index, op in enumerate(operations, 1)]
    output = io.StringIO()
    serve(io.StringIO(''.join(json.dumps(request) + '\n' for request in requests)), output, state)

    values = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [reply['id'] for reply in values] == [1, 2, 3, 4]
    assert [reply['kind'] for reply in values] == ['hello', 'error', 'snapshot', 'bye']
    assert values[1]['ok'] is False and values[1]['error'] == message
    assert values[2]['state'] == {'status': 'waiting'}
    error_log = capsys.readouterr().err
    assert 'op=history_refresh id=2 phase=request event=received' in error_log
    assert 'op=history_refresh id=2 phase=encode event=failed' in error_log
    assert 'op=history_refresh id=2 phase=complete event=sent' in error_log
    assert 'op=snapshot' not in error_log
    assert '战战' not in error_log


def test_statuses_keep_last_valid_values_and_do_not_convert_unknown_to_zero(tmp_path):
    state = DesktopState(tmp_path)
    assert state.status()[0] == 'waiting'
    data = sample()
    data['event_status'] = 'recording'
    state.accept('sample', data)
    assert state.status()[0] == 'live'
    state.last_progress -= 1
    assert state.status()[0] == 'paused'
    data['captured_monotonic'] -= 3
    status, label = state.status()
    assert status == 'stale'
    assert '等待下一次可靠采样' in label and '保留最后有效记录' in label
    state.accept('error', 'lost')
    assert state.status()[0] == 'disconnected'
    assert state.snapshot()['panels'][0]['entries'][0]['value'] == 1230
    resumed = dict(sample(), frame=670)
    state.accept('sample', resumed)
    assert state.status()[0] == 'degraded'


def test_preparing_status_keeps_last_verified_view_and_observer_status(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('observer', ('ready', None))
    state.accept('lifecycle', 'preparing')
    assert state.status() == ('preparing', '战斗准备中')
    state.accept('sample', sample())
    state.accept('lifecycle', 'preparing')
    result = state.snapshot()
    assert result['status'] == 'preparing'
    assert '保留上一局统计' in result['status_text']
    assert result['observer_status'] == 'ready'
    assert result['panels'][0]['entries'][0]['value'] == 1230


def test_pending_game_initialization_overrides_previous_event_label_only(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', dict(sample(), event_status='finished'))
    state.accept('lifecycle', 'ended')
    state.accept('observer', ('waiting_game_init', None))

    result = state.snapshot()
    assert result['observer_status'] == 'waiting_game_init'
    assert result['event_text'] == '等待游戏初始化'
    assert result['status'] == 'ended'
    assert result['event_status'] == 'finished'
    assert result['panels'][0]['entries'][0]['value'] == 1230


def test_lobby_signal_preserves_the_last_battle_and_terminal_status(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', dict(sample(), battle_metadata={'stage_id': 'Obt/Main/level_main_01-07'}))
    state.accept('lifecycle', 'ended')
    state.accept('battle_waiting', True)
    snapshot = state.snapshot()
    assert snapshot['battle_waiting'] is True
    assert snapshot['status'] == 'ended'
    assert snapshot['stage_code'] == '1-7'
    assert snapshot['panels'][0]['entries'][0]['value'] == 1230


def test_export_exact_json_and_archive_protection(tmp_path):
    state = DesktopState(tmp_path)
    data = record().to_dict()
    data['statistics']['enemy_state'] = {'events': [{'raw_value': 1.23456789}]}
    original = BattleRecord.from_dict(data)
    state.history.save(original)
    state.refresh_history()
    selected = state.snapshot()['history_selected']
    assert 'record' not in selected
    assert 'enemy_state' not in selected['view']
    target = tmp_path / 'share.json'
    cmd(state, 'export', format='json', path=str(target), battle_id=selected['battle_id'])
    assert exported_record(target.read_text('utf-8'))[1] == original.to_dict()
    with pytest.raises(FileExistsError):
        cmd(state, 'export', format='json', path=str(target), battle_id=selected['battle_id'])
    with pytest.raises(ValueError, match='历史目录'):
        cmd(state, 'export', format='json', path=str(state.history.directory / 'bad.json'),
            battle_id=selected['battle_id'])
    with pytest.raises(ValueError, match='无法找到要导出的战绩'):
        cmd(state, 'export', format='json', path=str(target), battle_id='unknown')


def test_failed_layout_write_does_not_publish_candidate(tmp_path):
    state = DesktopState(tmp_path)
    with patch.object(state.store, 'save', side_effect=OSError('disk full')):
        with pytest.raises(OSError):
            cmd(state, 'theme', theme='people')
    assert state.layout.theme == 'lone-trail'


def test_connection_apply_layout_failure_keeps_connection_unchanged(tmp_path):
    state = DesktopState(tmp_path)
    before_connection, before_layout = state.connection, state.layout
    with patch.object(state.store, 'save', side_effect=OSError('layout disk full')):
        with pytest.raises(OSError, match='layout disk full'):
            cmd(state, 'connection_apply',
                config={'auto_detect': False, 'serial': '127.0.0.1:16384', 'adb_path': 'new-adb'},
                events=False)
    assert state.connection == before_connection
    assert state.layout == before_layout
    assert not state.connection_store.path.exists()


def test_connection_apply_rolls_layout_back_when_connection_write_fails(tmp_path):
    state = DesktopState(tmp_path)
    before_connection, before_layout = state.connection, state.layout
    with patch.object(state.connection_store, 'save', side_effect=OSError('connection disk full')):
        with pytest.raises(OSError, match='connection disk full'):
            cmd(state, 'connection_apply',
                config={'auto_detect': False, 'serial': '127.0.0.1:16384', 'adb_path': 'new-adb'},
                events=False)
    assert state.connection == before_connection
    assert state.layout == before_layout
    assert json.loads(state.store.path.read_text('utf-8')) == before_layout.to_dict()
    assert not state.connection_store.path.exists()


def test_connection_apply_reports_layout_rollback_failure(tmp_path):
    state = DesktopState(tmp_path)
    before_layout = state.layout
    real_save = state.store.save
    calls = 0

    def fail_rollback(layout):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError('rollback disk full')
        real_save(layout)

    with patch.object(state.store, 'save', side_effect=fail_rollback), \
         patch.object(state.connection_store, 'save', side_effect=OSError('connection disk full')):
        with pytest.raises(RuntimeError, match='connection disk full.*rollback disk full'):
            cmd(state, 'connection_apply',
                config={'auto_detect': False, 'serial': '127.0.0.1:16384', 'adb_path': 'new-adb'},
                events=False)
    assert calls == 2
    assert state.layout == before_layout  # in-memory values publish only after both writes
    assert json.loads(state.store.path.read_text('utf-8')) != before_layout.to_dict()


def test_layout_v1_migrates_into_same_v3_owner(tmp_path):
    raw = dict(version=1, panels=[dict(panel_id='old', category='damage', ranking='total', rate_basis='recent_5s')])
    (tmp_path / 'layout.json').write_text(json.dumps(raw), encoding='utf-8')
    state = DesktopState(tmp_path)
    assert state.layout.panels[0].panel_id == 'old'
    cmd(state, 'theme', theme='people')
    assert json.loads((tmp_path/'layout.json').read_text())['version'] == 3


def test_cleanup_failure_keeps_session_owned_and_prevents_successful_release(tmp_path):
    state = DesktopState(tmp_path)
    worker = CollectionWorker(state)
    class Session:
        cleanup_errors = {'observer': ['busy']}
        fail = True
        def close(self):
            if self.fail:
                raise OSError('busy')
    session = worker.session = Session()
    assert not worker.release()
    assert worker.session is session
    session.fail = False
    assert worker.release() and worker.session is None
    assert worker.retired_errors  # successful retry cannot erase prior failure


def test_worker_preserves_final_audit_failure_after_collection_close_retry(tmp_path):
    from collection_session import CollectionSession
    from types import SimpleNamespace

    calls, stopped = [], []
    fail_once = True

    def audit(kind, data):
        nonlocal fail_once
        if kind == 'stopped':
            stopped.append(data)
            if fail_once:
                fail_once = False
                raise OSError('final audit write failed')

    worker = CollectionWorker(DesktopState(tmp_path))
    session = CollectionSession('adb', 'serial', collector=SimpleNamespace(
        close=lambda: calls.append('collector_close')), audit=audit)
    worker.session = session
    assert not worker.release()
    assert worker.session is session
    assert worker.release()
    assert worker.session is None
    assert calls == ['collector_close']
    assert len(stopped) == 2
    assert any('audit' in error and 'final audit write failed' in error
               for error in worker.retired_errors)


def test_worker_startup_setup_error_is_reported(tmp_path, monkeypatch):
    import desktop_bridge

    def failed_runtime():
        raise OSError('battle runtime initialization failed')

    monkeypatch.setattr(desktop_bridge, 'BattleRuntime', failed_runtime)
    state = DesktopState(tmp_path/'state')
    cmd(state, 'connection_apply', config={'platform': 'native_pc', 'native_game_root': 'game'}, events=False)
    state.expect_connection_request(state.connection, 1)
    worker = CollectionWorker(state)
    worker.run()
    kind, error = worker.events.get_nowait()
    assert (kind, error) == ('worker_error', 'battle runtime initialization failed')
    state.accept(kind, error)
    assert state.snapshot()['status'] == 'disconnected'
    assert state.error == error and not state.scanning
    state.accept('sample', sample())
    assert state.last is None  # An old source still cannot repopulate the view.
    assert worker.session is None


def test_unwritable_capture_directory_does_not_stop_live_worker(tmp_path, monkeypatch):
    import desktop_bridge
    from types import SimpleNamespace

    state_dir = tmp_path / 'state'
    state_dir.mkdir()
    (state_dir / 'captures').write_text('file blocks capture directory', encoding='utf-8')
    state = DesktopState(state_dir)
    worker = CollectionWorker(state)
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)

    class Session:
        cleanup_errors = {}
        collector = SimpleNamespace(diagnostics=diagnostics)

        def __init__(self, *_args, audit, **_kwargs):
            self.audit = audit

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            self.audit('connected', {})

        def read(self):
            self.audit('published', {})
            worker.stop.set()
            return {'state': 2, 'battle_id': 'live', 'frame': 1}

        def close(self):
            self.audit('stopped', {})

    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    worker.request(state.connection, False)
    worker.run()
    events = dict(presentation_events(worker.events.queue))
    assert '采集日志暂不可写' in events['warning']
    assert events['sample']['frame'] == 1
    assert 'error' not in events and 'worker_error' not in events
    assert worker.session is None


def test_worker_paces_advancing_samples_and_preserves_retry_backoff(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge
    from event_capture import CaptureRetry

    clock = 0.0
    delays, starts = [], []
    reads = iter([
        (.08, {'state': 2, 'battle_id': 'live', 'frame': 10}),
        (.27, {'state': 2, 'battle_id': 'live', 'frame': 20}),
        (.08, {'state': 2, 'battle_id': 'live', 'frame': 20}),
        (.08, CaptureRetry('baseline crossed an event or game frame')),
        (.08, {'state': 3, 'battle_id': 'live', 'frame': 30}),
        (.08, None),
    ])
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    worker = CollectionWorker(DesktopState(tmp_path/'state'))

    def wait(delay):
        nonlocal clock
        delays.append(delay)
        clock += delay
        if len(delays) == 6:
            worker.stop.set()

    class Session:
        cleanup_errors = {}
        collector = SimpleNamespace(diagnostics=diagnostics)

        def __init__(self, *_args, **_kwargs):
            pass

        def enable_lifecycle(self, runtime):
            self.runtime = runtime
            runtime.sessions.state = 'playing'

        def connect(self):
            pass

        def read(self):
            nonlocal clock
            starts.append(clock)
            duration, sample = next(reads)
            clock += duration
            if isinstance(sample, CaptureRetry):
                raise sample
            return sample

        def close(self):
            pass

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(desktop_bridge, 'time', SimpleNamespace(monotonic=lambda: clock))
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(worker.effective[0], False)
    worker.run()

    assert delays == pytest.approx([.12, .05, .2, .2, .2, .2])
    assert starts == pytest.approx([0, .20, .52, .80, 1.08, 1.36])
    events = list(presentation_events(worker.events.queue))
    assert not any(kind == 'error' for kind, _ in events)
    assert [sample['frame'] for kind, sample in events if kind == 'sample'] == [10, 20, 20, 30]


@pytest.mark.parametrize('custom_endpoint', [False, True])
def test_worker_publishes_game_initialization_without_observer_or_battle(tmp_path, monkeypatch, custom_endpoint):
    from types import SimpleNamespace
    import desktop_bridge

    state = DesktopState(tmp_path/'state')
    worker = CollectionWorker(state, endpoint='127.0.0.1:27044' if custom_endpoint else desktop_bridge.DEFAULT_FRIDA_REMOTE)
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    startup = []

    def bind(adb, serial, *, remote):
        startup.append(('prepare', adb, serial, remote))
        return True, 'ready'

    class Session:
        cleanup_errors = {}
        collector = SimpleNamespace(diagnostics=diagnostics)
        observer = None
        event_status = 'waiting_game_init'
        event_error = None

        def __init__(self, *_args, prepare_observer=None, **_kwargs):
            self.prepare_observer = prepare_observer

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            startup.append('connect')

        def read(self):
            if self.observer is None:
                if self.prepare_observer is not None:
                    assert self.prepare_observer() == (True, 'ready')
                self.observer = SimpleNamespace(status='ready', error=None)
                self.event_status = 'ready'
            else:
                worker.stop.set()

        def close(self):
            pass

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    monkeypatch.setattr(desktop_bridge, 'ensure_frida_endpoint', bind)
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    worker.request(worker.effective[0], True)
    worker.run()

    prepare = ('prepare', 'adb', 'serial', worker.endpoint)
    assert startup == ['connect', prepare]
    observer_states = []
    while not worker.events.empty():
        kind, value = worker.events.get_nowait()
        assert not any(item_kind in ('sample', 'error')
                       for item_kind, _ in presentation_events(((kind, value),)))
        state.accept(kind, value)
        if kind == 'observer':
            snapshot = state.snapshot()
            observer_states.append((snapshot['status'], snapshot['observer_status'], snapshot['event_text']))
    assert observer_states == [
        ('waiting', 'waiting_game_init', '等待游戏初始化'),
        ('waiting', 'ready', '观察者已就绪 · 等待战斗样本'),
    ]


@pytest.mark.parametrize('with_sample', [True, False])
def test_worker_waits_for_observer_without_rebinding_or_delaying_the_status(tmp_path, monkeypatch, with_sample):
    from types import SimpleNamespace
    import desktop_bridge
    from event_capture import CaptureRetry

    state = DesktopState(tmp_path/'state')
    worker = CollectionWorker(state)
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    clock, endpoint_calls, frames = [0.], [], []
    reason = '另一个 ArkDPS 正在采集。'

    class Session:
        cleanup_errors = {}
        collector = SimpleNamespace(diagnostics=diagnostics)
        observer = None
        event_status, event_error = 'waiting_game_init', None

        def __init__(self, *_args, prepare_observer, **_kwargs):
            self.prepare_observer = prepare_observer

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            pass

        def read(self):
            clock[0] += 6
            if len(frames) < 2:
                self.event_status, self.event_error = 'waiting_observer', reason
                raise CaptureRetry(reason)
            assert self.prepare_observer()[0]
            self.observer = SimpleNamespace(status='ready', error=None)
            self.event_status, self.event_error = 'ready', None
            if with_sample:
                return dict(sample(), event_status='recording')
            raise CaptureRetry('waiting for the first battle')

        def close(self):
            pass

    def wait(_delay):
        pending = []
        while not worker.events.empty():
            kind, value = worker.events.get_nowait()
            if kind == 'observer':
                pending.append(value)
            assert kind not in ('worker_error', 'error')
            state.accept(kind, value)
        frames.append((pending, state.snapshot(), list(endpoint_calls)))
        if len(frames) == 3:
            worker.stop.set()

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(desktop_bridge, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    monkeypatch.setattr(desktop_bridge, 'ensure_frida_endpoint',
                        lambda *a, **kw: endpoint_calls.append('bind') or (True, 'ready'))
    monkeypatch.setattr(desktop_bridge, 'keep_frida_endpoint',
                        lambda *a, **kw: endpoint_calls.append('keep') or (True, 'ready'))
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(worker.effective[0], True)
    worker.run()
    first, waiting, recovered = frames
    assert first[0] == [('waiting_game_init', None), ('waiting_observer', reason)]
    assert waiting[0] == []
    for _, snapshot, calls in (first, waiting):
        assert not calls and snapshot['observer_status'] == 'waiting_observer'
        assert snapshot['event_status'] is None and snapshot['battle_id'] is None
        assert '自动重试' in snapshot['event_text']
    assert recovered[0] == [('ready', None)] and recovered[2] == ['bind']
    assert recovered[1]['observer_status'] == 'ready'
    assert recovered[1]['event_status'] == ('recording' if with_sample else None)
    assert '自动重试' not in recovered[1]['event_text']


def test_endpoint_warning_is_live_health_and_clears_after_binding_recovers(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge
    from event_capture import CaptureRetry

    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state)
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    bind_results = [(False, '建立 ADB 转发失败：device offline'), (True, '事件端点已就绪')]
    bind_calls, frames = [], []

    class Session:
        cleanup_errors = {}
        collector = SimpleNamespace(diagnostics=diagnostics)
        observer = None
        event_status, event_error = 'waiting_game_init', None

        def __init__(self, *_args, prepare_observer, **_kwargs):
            self.prepare_observer = prepare_observer

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            pass

        def read(self):
            if self.observer is not None:
                worker.stop.set()
                return None
            ok, _detail = self.prepare_observer()
            if not ok:
                self.event_status, self.event_error = 'waiting_observer', '事件服务暂时无法连接。'
                raise CaptureRetry(self.event_error)
            self.observer = SimpleNamespace(status='ready', error=None)
            self.event_status, self.event_error = 'ready', None
            return dict(sample(), event_status='recording')

        def close(self):
            pass

    def bind(_adb, _serial, *, remote):
        bind_calls.append(remote)
        return bind_results[min(len(bind_calls) - 1, len(bind_results) - 1)]

    def wait(_delay):
        while not worker.events.empty():
            state.accept(*worker.events.get_nowait())
        frames.append(state.snapshot())

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    monkeypatch.setattr(desktop_bridge, 'ensure_frida_endpoint', bind)
    monkeypatch.setattr(desktop_bridge, 'keep_frida_endpoint', lambda *_a, **_kw: (True, '事件端点已就绪'))
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(worker.effective[0], True)
    worker.run()

    assert len(bind_calls) >= 2 and len(frames) >= 2
    failed = [frame for frame in frames if '事件端点：建立 ADB 转发失败：device offline' in frame['warnings']]
    assert failed and all(frame['status'] == 'waiting' for frame in failed)
    assert all('事件端点' not in warning for warning in frames[-1]['warnings'])
    assert frames[-1]['observer_status'] in (None, 'ready')
    assert frames[-1]['event_status'] == 'recording'


def test_endpoint_warning_keeps_durable_warnings_and_resets_with_a_request(tmp_path):
    state = DesktopState(tmp_path / 'state')
    state.accept('warning', '持久设置提醒')
    state.accept('endpoint_warning', '事件端点：建立 ADB 转发失败：device offline')
    assert state.snapshot()['warnings'] == ['持久设置提醒', '事件端点：建立 ADB 转发失败：device offline']
    state.accept('endpoint_warning', '')
    assert state.snapshot()['warnings'] == ['持久设置提醒']
    state.accept('endpoint_warning', '事件端点保活：检查设备端 frida-server 失败：offline')
    state.expect_connection_request(state.connection, 1)
    assert state.snapshot()['warnings'] == ['持久设置提醒']


@pytest.mark.parametrize('deferred', [False, True])
@pytest.mark.parametrize('manual', [None, False, True])
def test_mumu_startup_exit_requires_user_action_before_next_connection(tmp_path, monkeypatch, deferred, manual):
    from types import SimpleNamespace
    import desktop_bridge as bridge
    import mumu_diagnostics
    from collection_session import CollectionSession, AndroidObserverStartupTerminated
    from connection import ConnectionDiagnostics, DetectionStatus, VersionStatus
    from test_collection_session import Collector, LiveObserver

    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state)
    config = worker.effective[0]
    clock, attempts, calls, incidents, snapshots = [0.], [], [], [], []
    diag = ConnectionDiagnostics(status=DetectionStatus.READY_UNIQUE, connection_ok=True,
                                 version_status=VersionStatus.COMPATIBLE, selected_serial='test')
    target = SimpleNamespace(adb_path='adb', serial='test', diagnostics=diag)

    class Termination(LiveObserver):
        def start(self):
            self.target_detached = self.startup_process_terminated = True
            self.mumu_attach_step = 'wait_ready'
            raise RuntimeError('failed to initialize')

    def session(adb, serial, **kwargs):
        attempts.append((clock[0], bool(kwargs.get('frida_remote'))))
        owner = Collector(calls)
        owner.diagnostics = diag
        if deferred:
            def ready():
                owner.observer_boot_ready = lambda: True
                clock[0] += 2
                return False
            owner.observer_boot_ready = ready
        return CollectionSession(adb, serial, collector=owner, observer_factory=Termination, **kwargs)

    def wait(_delay):
        while not worker.events.empty():
            state.accept(*worker.events.get_nowait())
        snapshots.append(state.snapshot())
        clock[0] += 1
        if manual is not None and len(snapshots) == 12:
            worker.request(config, manual)
        if len(snapshots) >= 24 or len(attempts) > 2:
            worker.stop.set()

    monkeypatch.setattr(bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(bridge.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(bridge, 'resolve_configured', lambda _: target)
    monkeypatch.setattr(bridge, 'CollectionSession', session)
    monkeypatch.setattr(bridge, 'ensure_frida_endpoint', lambda *a, **kw: calls.append('bind') or (True, 'ready'))
    monkeypatch.setattr(bridge, 'keep_frida_endpoint', lambda *a, **kw: pytest.fail('no live endpoint'))
    monkeypatch.setattr(mumu_diagnostics.IncidentMonitor, 'lost',
                        lambda monitor, session, state, error=None, **kw: incidents.append(error))
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(config, True)
    worker.run()

    assert [enabled for _, enabled in attempts] == ([True] if manual is None else [True, manual])
    if manual is not None:
        assert attempts[1][0] >= 12
    assert worker.requests.empty() and worker.session is None
    assert calls.count('collector_close') == len(attempts)
    assert calls.count('bind') == calls.count('detach') == 1 + (manual is True)
    assert len(incidents) == calls.count('bind')
    assert all(isinstance(exc, AndroidObserverStartupTerminated) for exc in incidents)
    blocked = snapshots[10]
    assert blocked['diagnostic']['code'] == 'android_observer_startup_terminated'
    assert '累计快照' in blocked['error'] and '重新连接' in blocked['error']
    assert blocked['layout']['event_observation'] is True
    if manual is False:
        assert snapshots[-1]['observer_status'] == 'disabled'


@pytest.mark.parametrize('game_exits', [False, True])
def test_worker_hot_reconnect_owns_the_route_until_a_new_watermark(tmp_path, monkeypatch, game_exits):
    from types import SimpleNamespace
    import desktop_bridge as bridge
    import mumu_diagnostics
    from collector import ProcessChanged
    from event_capture import CaptureRetry

    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state)
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    clock, frames, calls, incidents, controls = [0.], [], [], [], []

    def producer(paused=False):
        return SimpleNamespace(status='ready', error=None, capture_paused=paused,
                               target_detached=False, _cursor_lifetime=object())

    class Session:
        cleanup_errors = {}
        collector = SimpleNamespace(diagnostics=diagnostics)
        event_status, event_error = 'ready', None
        event_pause_supported = True
        events_paused = android_recovering = False

        def __init__(self, *_args, prepare_observer, audit, **_kwargs):
            self.prepare_observer, self.audit = prepare_observer, audit
            self.observer = producer()

        def enable_lifecycle(self, runtime):
            self.runtime = runtime
            runtime.sessions.state = 'playing'
            runtime.sessions.generation = 1

        def connect(self):
            calls.append('connect')
            assert self.prepare_observer()[0]

        def set_events_paused(self, paused, revision):
            assert not self.android_recovering and self.observer.status == 'ready'
            controls.append((paused, revision))
            self.events_paused = self.observer.capture_paused = paused

        def read(self):
            step = len(frames)
            if step in (1, 2, 3, 4):
                clock[0] += 6  # Long enough to trigger an unguarded keepalive.
            if step == 1:
                self.android_recovering = True
                self.audit('observer_starting', {'agent': 'reuse'})
                self.audit('observer_error', {'reason': 'internal detail'})
                raise CaptureRetry('connection lost')
            if step == 2:
                if game_exits:
                    worker.stop.set()
                    raise ProcessChanged('process changed')
                assert self.prepare_observer()[0]
                self.observer = producer()
                self.audit('observer_ready', {})
                self.event_status = 'ready'
                fresh = bridge.BattleRuntime()
                self.runtime.feed, self.runtime.sessions = fresh.feed, fresh.sessions
                self.runtime.sessions.state, self.runtime.sessions.generation = 'playing', 1
                raise CaptureRetry('waiting for first verified watermark')
            if step == 3:
                self.android_recovering = False
            if step == 4:
                # A second replacement restores the physical pause in read().
                assert self.events_paused
                assert self.prepare_observer()[0]
                self.observer = producer(paused=True)
                fresh = bridge.BattleRuntime()
                self.runtime.feed, self.runtime.sessions = fresh.feed, fresh.sessions
                self.runtime.sessions.state, self.runtime.sessions.generation = 'playing', 1
            self.event_status = 'paused' if self.events_paused else 'recording'
            return dict(sample(), frame=step, captured_monotonic=clock[0], event_status=self.event_status)

        def close(self):
            calls.append('close')

    def wait(_delay):
        while not worker.events.empty():
            state.accept(*worker.events.get_nowait())
        frames.append(state.snapshot())
        if len(frames) == 1:
            old = worker.session.observer
            old.status, old.error, old.target_detached = 'failed', 'internal detail', True
            old.should_reconnect_android = lambda: True
        if len(frames) == 4:
            worker.request_event_pause(True)
        if len(frames) == 5:
            worker.request_event_pause(False)
        if len(frames) == 6:
            worker.stop.set()

    monkeypatch.setattr(bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(bridge, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(bridge, 'resolve_configured', lambda _config: target)
    monkeypatch.setattr(bridge, 'ensure_frida_endpoint', lambda *a, **kw: calls.append('bind') or (True, 'ready'))
    monkeypatch.setattr(bridge, 'keep_frida_endpoint', lambda *a, **kw: calls.append('keep') or (True, 'ready'))
    monkeypatch.setattr(bridge, 'CollectionSession', Session)
    monkeypatch.setattr(mumu_diagnostics.IncidentMonitor, 'observe',
                        lambda monitor, *_args: setattr(monitor, 'attach', 'repeat_in_worker'))
    monkeypatch.setattr(mumu_diagnostics.IncidentMonitor, 'lost',
                        lambda monitor, session, state, error=None, **kw: incidents.append(error))
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(worker.effective[0], True)
    worker.run()
    assert worker.requests.empty()
    assert not any(kind == 'worker_error' for kind, _ in worker.events.queue)
    if game_exits:
        assert len(incidents) == 1 and isinstance(incidents[0], ProcessChanged)
        assert calls == ['connect', 'bind', 'close']
        return
    assert not incidents
    assert calls == ['connect', 'bind', 'bind', 'bind', 'close']
    assert [frame['observer_status'] for frame in frames] == [
        'ready', 'waiting_observer', 'waiting_observer', 'ready', 'ready', 'ready']
    assert [frame['event_capture_control']['state'] for frame in frames] == [
        'running', 'unavailable', 'unavailable', 'running', 'paused', 'running']
    assert controls == [(True, 1), (False, 2)]
    for frame in frames[1:3]:
        assert frame['status'] == 'frozen' and '自动重试' in frame['event_text']
        assert 'internal detail' not in frame['event_text'] and not frame['error']
    assert frames[3]['event_status'] == 'recording'
    path, = (tmp_path / 'state' / 'captures').glob('wpf-*.jsonl')
    assert not any(json.loads(line)['kind'] in ('capture_health', 'capture_retry')
                   for line in path.read_text(encoding='utf-8').splitlines())


def test_event_pause_receipt_belongs_to_one_producer_lifetime(tmp_path):
    from types import SimpleNamespace

    worker = CollectionWorker(DesktopState(tmp_path / 'state'))
    issued = []
    owner = worker.session = SimpleNamespace(event_pause_supported=True, events_paused=False,
        observer=SimpleNamespace(capture_paused=False, _cursor_lifetime=object()))

    def apply(paused, revision):
        issued.append((owner.observer._cursor_lifetime, paused, revision))
        owner.observer.capture_paused = owner.events_paused = paused

    owner.set_events_paused = apply
    worker._advance_event_pause()
    first = owner.observer._cursor_lifetime
    worker.request_event_pause(True)
    worker._advance_event_pause()
    assert issued == [(first, True, 1)]
    # A new script on the same wrapper has no previous pause acknowledgement.
    second = owner.observer._cursor_lifetime = object()
    owner.observer.capture_paused = False
    worker._advance_event_pause(publish_only=True)
    assert worker._event_capture_control['state'] == 'pausing' and len(issued) == 1
    worker._advance_event_pause()
    assert issued[-1] == (second, True, 1)
    assert worker._event_capture_control['state'] == 'paused'
    # A same-source rescan changes the request revision but keeps this producer.
    revision = worker.request(worker.effective[0], True)
    worker._advance_event_pause(revision)
    worker.request_event_pause(False)
    worker._advance_event_pause(revision)
    assert issued == [(first, True, 1), (second, True, 1), (second, False, 2)]


@pytest.mark.parametrize('retry', [False, True])
def test_worker_uses_the_successor_observation_after_a_mid_read_segment_switch(tmp_path, monkeypatch, retry):
    from types import SimpleNamespace
    import desktop_bridge as bridge
    from battle_lifecycle import BattleObservation, MappingRetry
    from event_capture import CaptureRetry

    worker = CollectionWorker(DesktopState(tmp_path / 'state'))
    diagnostics = SimpleNamespace(as_dict=dict, selected_serial='serial', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='serial', diagnostics=diagnostics)
    turns = []

    def connect(adb, serial, runtime, **kwargs):
        def read():
            turns.append(True)
            if len(turns) == 1:
                raise MappingRetry('unconfirmed mapping', None)
            fresh = bridge.BattleRuntime()
            runtime.feed, runtime.sessions = fresh.feed, fresh.sessions
            runtime.sessions.state, runtime.sessions.sequence = 'preparing', 1
            kwargs['audit']('lifecycle_observation', BattleObservation(runtime.feed.id, 1, 1, 'preparing'))
            worker.stop.set()
            if retry:
                raise CaptureRetry('preparing')

        worker.session = SimpleNamespace(runtime=runtime, read=read, close=lambda: None, cleanup_errors={},
            collector=SimpleNamespace(diagnostics=diagnostics), observer=SimpleNamespace(status='ready', error=None))

    monkeypatch.setattr(worker, '_connect_session', connect)
    monkeypatch.setattr(bridge, 'ROOT', tmp_path)
    monkeypatch.setattr(bridge, 'resolve_configured', lambda _: target)
    monkeypatch.setattr(bridge, 'ensure_frida_endpoint', lambda *_a, **_kw: (True, 'ready'))
    monkeypatch.setattr(bridge, 'keep_frida_endpoint', lambda *_a, **_kw: (True, 'ready'))
    monkeypatch.setattr(worker.stop, 'wait', lambda _delay: None)
    worker.request(worker.effective[0], True)
    worker.run()
    presentations = [value for kind, value in worker.events.queue if kind == 'collection_presentation']
    first, second = presentations
    assert first.sampling_rejection['code'] == 'mapping_unavailable'
    assert second.lifecycle == 'preparing' and second.rejection_changed and second.sampling_rejection is None


def test_worker_only_uses_fast_keepalive_for_successfully_bound_selection(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge
    from collector import ProcessChanged
    from event_capture import CaptureRetry

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    state = DesktopState(tmp_path/'state')
    worker = CollectionWorker(state)
    worker.set_debug_mode(True)
    clock = [0.0]
    checks = []
    monkeypatch.setattr(desktop_bridge, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    first = replace(state.connection, serial='serial-a', auto_detect=False)
    second = replace(state.connection, serial='serial-b', auto_detect=False)

    def resolve(config):
        diagnostics = SimpleNamespace(as_dict=lambda: {}, selected_serial=config.serial,
                                      version_actual='test')
        return SimpleNamespace(adb_path='adb', serial=config.serial, diagnostics=diagnostics)

    def bind(_adb, serial, *, remote):
        checks.append(('bind', serial))
        return checks.count(('bind', serial)) > 1 or serial == first.serial, 'binding result'

    def keep(_adb, serial, *, remote):
        checks.append(('keep', serial))
        return True, 'healthy endpoint'

    class Session:
        cleanup_errors = {}

        def __init__(self, _adb, serial, *, prepare_observer, **_kwargs):
            self.serial = serial
            self.reads = 0
            self.prepare_observer = prepare_observer
            self.collector = SimpleNamespace(diagnostics=resolve(SimpleNamespace(serial=serial)).diagnostics)
            self.observer = SimpleNamespace(status='ready', error=None)

        def enable_lifecycle(self, runtime):
            self.runtime = runtime
            runtime.sessions.state = 'playing'

        def connect(self):
            self.prepare_observer()

        def read(self):
            self.reads += 1
            if self.serial == first.serial and self.reads == 3:
                worker.request(second, True)
                return None
            clock[0] += 6
            if self.serial == first.serial:
                if self.reads == 2:
                    self.observer.status = 'failed'
                    self.observer.error = 'observer detached'
                    raise CaptureRetry('observer mark request failed: raw diagnostic detail')
                raise CaptureRetry('baseline crossed an event or game frame')
            if checks.count(('bind', second.serial)) > 2:
                worker.stop.set()
                return None
            if self.reads == 2:
                raise ProcessChanged('游戏进程出生标识已变化')

        def close(self):
            pass

    monkeypatch.setattr(desktop_bridge, 'resolve_configured', resolve)
    monkeypatch.setattr(desktop_bridge, 'ensure_frida_endpoint', bind)
    monkeypatch.setattr(desktop_bridge, 'keep_frida_endpoint', keep)
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    worker.request(first, True)
    worker.run()

    assert checks == [('bind', 'serial-a'), ('keep', 'serial-a'), ('bind', 'serial-a'),
                      ('bind', 'serial-b'), ('bind', 'serial-b'), ('bind', 'serial-b'),
                      ('keep', 'serial-b')]
    assert worker.requests.empty()
    observer_states = []
    while not worker.events.empty():
        kind, value = worker.events.get_nowait()
        if kind == 'observer':
            state.accept(kind, value)
            snapshot = state.snapshot()
            if snapshot['observer_status'] == 'failed':
                assert 'observer detached' in snapshot['event_text']
            observer_states.append((snapshot['status'], snapshot['observer_status']))
    assert observer_states[:3] == [('waiting', 'ready'), ('waiting', 'failed'), ('waiting', 'ready')]
    path, = (tmp_path/'state'/'captures').glob('wpf-*.jsonl')
    journal = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    assert [item['data']['duration_ms'] for item in journal if item['kind'] == 'frida_keepalive'] == [0, 0, 0, 0]
    retries = [item['data'] for item in journal if item['kind'] == 'capture_retry']
    assert [retry['reason'] for retry in retries] == ['baseline crossed an event or game frame',
                                                     'observer mark request failed']
    assert all(retry['duration_ms'] == 6000 for retry in retries)


def test_worker_retries_final_cleanup_before_closing_audit_stream(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    diagnostics = SimpleNamespace(
        as_dict=lambda: {'status': 'ready'},
        selected_serial='127.0.0.1:16384',
        version_actual='test',
    )
    target = SimpleNamespace(adb_path='adb', serial='127.0.0.1:16384', diagnostics=diagnostics)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)

    state = DesktopState(tmp_path/'state')
    worker = CollectionWorker(state)
    worker.set_debug_mode(True)

    class Session:
        cleanup_errors = {}

        def __init__(self, *_args, audit, **_kwargs):
            self.audit = audit
            self.collector = SimpleNamespace(diagnostics=diagnostics)
            self.runtime = None
            self.attempts = 0

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            worker.stop.set()

        def read(self):
            return None

        def close(self):
            self.attempts += 1
            self.audit('cleanup_attempt', {'attempt': self.attempts})
            if self.attempts == 1:
                raise OSError('transient cleanup failure')

    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    worker.request(state.connection, False)
    worker.run()

    assert worker.session is None and worker.cleanup_error == ''
    audit_path = next((tmp_path/'state'/'captures').glob('wpf-*.jsonl'))
    events = [json.loads(line) for line in audit_path.read_text('utf-8').splitlines()]
    assert events[0]['kind'] == 'log_header'
    assert [entry for entry in events if entry['kind'] == 'cleanup_attempt'] == [
        {'kind': 'cleanup_attempt', 'data': {'attempt': 1}},
        {'kind': 'cleanup_attempt', 'data': {'attempt': 2}},
    ]


def test_worker_retains_and_reports_session_after_final_cleanup_retries_fail(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    diagnostics = SimpleNamespace(
        as_dict=lambda: {'status': 'ready'},
        selected_serial='127.0.0.1:16384',
        version_actual='test',
    )
    target = SimpleNamespace(adb_path='adb', serial='127.0.0.1:16384', diagnostics=diagnostics)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    state = DesktopState(tmp_path/'state')
    worker = CollectionWorker(state)
    worker.set_debug_mode(True)
    sessions = []

    class Session:
        cleanup_errors = {}

        def __init__(self, *_args, audit, **_kwargs):
            self.audit = audit
            self.collector = SimpleNamespace(diagnostics=diagnostics)
            self.runtime = None
            self.attempts = 0
            sessions.append(self)

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            worker.stop.set()

        def read(self):
            return None

        def close(self):
            self.attempts += 1
            self.audit('cleanup_attempt', {'attempt': self.attempts})
            raise OSError('persistent cleanup failure')

    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    worker.request(state.connection, False)
    worker.thread.start()
    worker.thread.join()

    assert len(sessions) == 1 and sessions[0].attempts == 2
    assert worker.session is sessions[0]
    assert 'persistent cleanup failure' in worker.cleanup_error
    with pytest.raises(RuntimeError, match='persistent cleanup failure'):
        worker.close()
    audit_path = next((tmp_path/'state'/'captures').glob('wpf-*.jsonl'))
    events = [json.loads(line) for line in audit_path.read_text('utf-8').splitlines()]
    assert [entry['data']['attempt'] for entry in events if entry['kind'] == 'cleanup_attempt'] == [1, 2]
    assert events[-1]['kind'] == 'worker_stopped' and events[-1]['data']['cleanup_ok'] is False


def test_worker_releases_session_while_audit_stream_is_open(tmp_path, monkeypatch):
    from datetime import datetime as RealDateTime
    from types import SimpleNamespace
    import desktop_bridge

    class FixedDateTime:
        @staticmethod
        def now(tz):
            return RealDateTime(2026, 11, 10, 9, 30, 0, tzinfo=tz)

    monkeypatch.setattr('desktop_audit.datetime', FixedDateTime)
    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    diagnostics = SimpleNamespace(
        as_dict=lambda: {'status': 'ready'},
        selected_serial='127.0.0.1:16384',
        version_actual='test',
    )
    target = SimpleNamespace(adb_path='adb', serial='127.0.0.1:16384', diagnostics=diagnostics)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)

    state = DesktopState(tmp_path/'state')
    workers = []

    class Session:
        cleanup_errors = {}

        def __init__(self, *_args, audit, **_kwargs):
            self.audit = audit
            self.collector = SimpleNamespace(diagnostics=diagnostics)
            self.runtime = None

        def enable_lifecycle(self, runtime):
            self.runtime = runtime

        def connect(self):
            workers[-1].stop.set()

        def read(self):
            return None

        def close(self):
            self.audit('session_closed', {})

    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    for _ in range(2):
        worker = CollectionWorker(state)
        worker.set_debug_mode(True)
        workers.append(worker)
        worker.request(state.connection, False)
        worker.run()
        assert worker.cleanup_error == ''
        assert worker.session is None

    paths = list((tmp_path/'state'/'captures').glob('wpf-*.jsonl'))
    assert len(paths) == 2
    assert len({path.name for path in paths}) == 2
    for audit_path in paths:
        entries = [json.loads(line) for line in audit_path.read_text('utf-8').splitlines()]
        assert entries[-2] == {'kind': 'session_closed', 'data': {}}
        assert entries[-1]['kind'] == 'worker_stopped' and entries[-1]['data']['cleanup_ok'] is True


def test_quit_ack_is_after_collector_cleanup(tmp_path):
    order = []
    class Worker:
        import queue
        events = queue.Queue()
        def close(self):
            order.append('close')
    class Output(io.StringIO):
        def write(self, data):
            if '"bye"' in data:
                assert order == ['close']
            return super().write(data)
    serve(io.StringIO('{"version":1,"op":"hello"}\n{"version":1,"op":"quit"}\n'), Output(), DesktopState(tmp_path), Worker())
    assert order == ['close']


def test_update_quit_rejects_pending_history_after_cleanup(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge

    state = DesktopState(tmp_path / 'state')
    runtime = SimpleNamespace(pending_history=[object()])
    monkeypatch.setattr(desktop_bridge, 'BattleRuntime', lambda: runtime)
    worker = CollectionWorker(state)
    worker.stop.set()
    worker.thread.start()
    output = io.StringIO()
    serve(io.StringIO('{"version":1,"op":"hello"}\n'
                      '{"version":1,"op":"quit","require_history_saved":true}\n'
                      '{"version":1,"op":"quit"}\n'), output, state, worker)
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [reply['kind'] for reply in replies] == ['hello', 'error', 'bye']
    assert '1 局战绩尚未保存' in replies[1]['error']


def test_default_app_entry_routes_to_wpf_not_tk(monkeypatch):
    import app
    import desktop_launcher
    calls = []
    monkeypatch.setattr(sys, 'argv', ['app.py', '--no-events'])
    monkeypatch.setattr(desktop_launcher, 'launch', lambda args: calls.append(args))
    app.main()
    assert len(calls) == 1 and calls[0].frida_remote == ''


def test_app_entry_never_imports_tk():
    # The sealed Tk panel must not come back through the product entry point.
    result = subprocess.run([sys.executable, '-c',
        "import app, sys; assert 'tkinter' not in sys.modules"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_real_metadata_key_and_invalid_manual_connection(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', dict(sample(), battle_metadata={'stage_id': 'OF-8'}))
    assert state.snapshot()['stage'] == 'OF-8'
    before = state.connection
    with pytest.raises(ValueError, match='端口地址'):
        cmd(state, 'connection_apply', config={'auto_detect': False, 'serial': ''}, events=True)
    assert state.connection == before


def test_rescan_retains_effective_cli_target_until_explicit_settings_apply(tmp_path):
    from connection import ConnectionConfig
    import queue
    state = DesktopState(tmp_path)
    override = ConnectionConfig('override-adb', 'selected-serial', False)
    class Worker:
        events = queue.Queue()
        effective = (override, False)
        requests = []
        def request(self, config, enabled):
            self.requests.append((config, enabled))
        def close(self):
            pass
    worker = Worker()
    commands = [dict(version=1, op='hello'), dict(version=1, op='rescan'), dict(version=1, op='quit')]
    serve(io.StringIO(''.join(json.dumps(c)+chr(10) for c in commands)), io.StringIO(), state, worker)
    assert worker.requests == [(override, False)]
    assert state.connection != override


def test_native_connection_apply_keeps_mumu_preferences_and_replaces_cli_source(tmp_path):
    from connection import ConnectionConfig
    state = DesktopState(tmp_path)
    override = ConnectionConfig(platform='mumu', serial='cli-target')
    class Worker:
        events = queue.Queue()
        effective = (override, False)
        requests = []
        def request(self, config, enabled):
            self.effective = (config, enabled)
            self.requests.append(self.effective)
        def close(self):
            pass
    worker = Worker()
    native = dict(version=1, platform='native_pc', native_game_root='game',
                  adb_path='saved-adb', serial=None, auto_detect=False)
    commands = [dict(version=1, op='hello'),
                dict(version=1, op='connection_apply', config=native, events=True),
                dict(version=1, op='rescan'), dict(version=1, op='quit')]
    output = io.StringIO()
    serve(io.StringIO(''.join(json.dumps(c)+'\n' for c in commands)), output, state, worker)
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert all(reply['ok'] for reply in replies)
    config = ConnectionConfig.from_dict(native)
    assert worker.requests == [(config, True), (config, True)]
    snapshot = replies[1]['state']
    assert snapshot['connection_config'] == config.to_dict()
    assert snapshot['effective_connection_config'] == config.to_dict()
    assert DesktopState(tmp_path).connection == config
    assert DesktopState(tmp_path).layout.event_observation is True


def test_cross_platform_apply_clears_live_projection_and_waits_for_exact_source_ack(tmp_path, monkeypatch):
    from connection import ConnectionConfig
    state = DesktopState(tmp_path)
    old = dict(sample(), battle_id='old-mumu-battle')
    state.accept('sample', old)
    state.accept('diagnostic', {'selected_serial': 'old-serial'})
    state.accept('observer', ('ready', None))
    state.accept('lifecycle', 'playing')
    panels = state.layout.to_dict()['panels']
    native = ConnectionConfig(platform='native_pc', native_game_root='game')
    cmd(state, 'connection_apply', config=native.to_dict(), events=True)
    state.expect_connection_request(native, 2)
    cleared = state.snapshot()
    assert cleared['status'] == 'locating' and cleared['battle_id'] is None
    assert state.last is state.diagnostic is state.observer_status is state.lifecycle is None
    assert state.live_analysis is state.boss_live_analysis is None
    assert cleared['layout']['panels'] == panels
    assert all(not panel['entries'] for panel in cleared['panels'])

    notifications = []
    monkeypatch.setattr(state, 'refresh_history', lambda: notifications.append('history'))
    state.accept('connection_source', {'revision': 1, 'platform': 'mumu'})
    for kind, value in (
        ('sample', old), ('diagnostic', {'selected_serial': 'stale'}),
        ('observer', ('ready', None)), ('lifecycle', 'playing'),
        ('connection', 'old source connected'), ('scanning', False), ('error', 'old error'),
    ):
        state.accept(kind, value)
    state.accept('history', None)
    assert notifications == ['history']
    assert state.snapshot()['battle_id'] is None and state.snapshot()['status'] == 'locating'
    assert state.error == '' and state.diagnostic is None

    state.accept('connection_source', {'revision': 2, 'platform': 'native_pc'})
    state.accept('scanning', False)
    state.accept('sample', dict(sample(), battle_id='new-pc-battle'))
    assert state.snapshot()['battle_id'] == 'new-pc-battle'


def test_a_b_a_apply_cannot_unlock_on_an_old_marker_for_the_same_platform(tmp_path):
    from connection import ConnectionConfig
    state = DesktopState(tmp_path)
    state.accept('sample', dict(sample(), battle_id='old-a-battle'))
    native = ConnectionConfig(platform='native_pc', native_game_root='game')
    mumu = ConnectionConfig()
    cmd(state, 'connection_apply', config=native.to_dict(), events=False)
    state.expect_connection_request(native, 2)
    cmd(state, 'connection_apply', config=mumu.to_dict(), events=False)
    state.expect_connection_request(mumu, 3)
    for revision, platform in ((1, 'mumu'), (2, 'native_pc')):
        state.accept('connection_source', {'revision': revision, 'platform': platform})
        state.accept('sample', dict(sample(), battle_id=f'obsolete-{revision}'))
        assert state.last is None and state.snapshot()['battle_id'] is None
    state.accept('connection_source', {'revision': 3, 'platform': 'mumu'})
    state.accept('scanning', False)
    state.accept('sample', dict(sample(), battle_id='new-a-battle'))
    assert state.snapshot()['battle_id'] == 'new-a-battle'


def test_rescan_while_switching_updates_source_ack_without_stranding_the_view(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', dict(sample(), battle_id='old-mumu'))
    class Worker:
        def __init__(self):
            self.events = queue.Queue()
            self.effective = (state.connection, False)
            self.revision = 0
        def request(self, config, enabled):
            self.effective = config, enabled
            self.revision += 1
            return self.revision
        def close(self):
            pass
    worker = Worker()
    messages = [dict(version=1, op='hello'),
                dict(version=1, op='connection_apply', events=False,
                     config={'platform': 'native_pc', 'native_game_root': 'game'}),
                dict(version=1, op='rescan'), dict(version=1, op='quit')]
    serve(io.StringIO(''.join(json.dumps(message)+'\n' for message in messages)),
          io.StringIO(), state, worker)
    assert worker.revision == 2
    state.accept('connection_source', {'revision': 1, 'platform': 'native_pc'})
    state.accept('sample', dict(sample(), battle_id='superseded-pc'))
    assert state.last is None
    state.accept('connection_source', {'revision': 2, 'platform': 'native_pc'})
    state.accept('scanning', False)
    state.accept('sample', dict(sample(), battle_id='current-pc'))
    assert state.snapshot()['battle_id'] == 'current-pc'


def test_offline_platform_apply_clears_projection_without_waiting_for_a_worker_marker(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', dict(sample(), battle_id='offline-old-mumu'))
    messages = [dict(version=1, op='hello'),
                dict(version=1, op='connection_apply', events=False,
                     config={'platform': 'native_pc', 'native_game_root': 'game'})]
    output = io.StringIO()
    serve(io.StringIO(''.join(json.dumps(message)+'\n' for message in messages)), output, state)
    reply = json.loads(output.getvalue().splitlines()[-1])
    assert reply['ok'] and reply['state']['battle_id'] is None
    assert reply['state']['status'] == 'waiting'
    assert not state.scanning and not state._awaiting_source


def test_same_platform_apply_retains_data_but_waits_for_fresh_source_status(tmp_path):
    state = DesktopState(tmp_path)
    old = dict(sample(), battle_id='same-mumu-battle')
    state.accept('sample', old)
    state.accept('observer', ('ready', None))
    cmd(state, 'connection_apply', config=state.connection.to_dict(), events=False)
    state.expect_connection_request(state.connection, 2)
    assert state.last is old and state.observer_status is None
    assert state.snapshot()['status'] == 'locating'
    state.accept('sample', dict(sample(), battle_id='same-mumu-new-frame'))
    assert state.last is old  # Already queued observations cannot cross the request marker.
    state.accept('connection_source', {'revision': 2, 'platform': 'mumu'})
    state.accept('scanning', False)
    state.accept('sample', dict(sample(), battle_id='same-mumu-new-frame'))
    assert state.snapshot()['battle_id'] == 'same-mumu-new-frame'


def native_watch_proof():
    return dict(status='waiting_for_process', code=None, armed_filetime=123,
                thread_alive=True, cancelled=False)


def test_native_path_apply_clears_old_watch_proof_until_matching_source(tmp_path):
    from connection import ConnectionConfig
    state = DesktopState(tmp_path)
    state.connection = state.effective_connection = ConnectionConfig(platform='native_pc', native_game_root='root-a')
    state.layout = replace(state.layout, event_observation=True)
    old = dict(sample(), battle_id='retained-battle')
    state.accept('sample', old)
    state.history.save(record(12))
    state.refresh_history()
    selected = state.selected
    assert selected is not None
    history_before = list(state._history_index)
    state.accept('native_pc_bootstrap', native_watch_proof())
    state.accept('observer', ('ready', None))
    state.accept('event', ('recording', None))
    state.accept('error', 'old connection error')
    new = ConnectionConfig(platform='native_pc', native_game_root='root-b')
    cmd(state, 'connection_apply', config=new.to_dict(), events=True)
    state.expect_connection_request(new, 2)
    shot = state.snapshot()
    assert shot['effective_connection_config']['native_game_root'] == 'root-b'
    assert shot['native_pc_bootstrap'] is shot['observer_status'] is shot['event_status'] is None
    assert shot['error'] == '' and shot['status'] == 'locating'
    assert state.last is old and state.selected is selected
    assert state._history_index == history_before
    for kind, value in [('native_pc_bootstrap', native_watch_proof()), ('observer', ('ready', None)),
                        ('event', ('recording', None)), ('error', 'queued old error')]:
        state.accept(kind, value)
    assert state.native_pc_bootstrap is state.observer_status is state.event_status is None
    assert state.error == ''
    state.accept('connection_source', {'revision': 2, 'platform': 'native_pc'})
    current = dict(status='starting', code=None, armed_filetime=None, thread_alive=True)
    state.accept('native_pc_bootstrap', current)
    assert state.native_pc_bootstrap == current


def test_platform_round_trip_never_restores_prior_pc_watch_proof(tmp_path):
    from connection import ConnectionConfig
    state = DesktopState(tmp_path)
    native = ConnectionConfig(platform='native_pc', native_game_root='root-a')
    state.connection = state.effective_connection = native
    state.accept('native_pc_bootstrap', native_watch_proof())
    cmd(state, 'connection_apply', config=ConnectionConfig().to_dict(), events=True)
    assert state.native_pc_bootstrap is None  # Clearing the source itself drops proof too.
    state.expect_connection_request(state.connection, 2)
    cmd(state, 'connection_apply', config=native.to_dict(), events=True)
    state.expect_connection_request(native, 3)
    state.accept('connection_source', {'revision': 2, 'platform': 'mumu'})
    state.accept('native_pc_bootstrap', native_watch_proof())
    assert state.native_pc_bootstrap is None and state._awaiting_source
    state.accept('connection_source', {'revision': 3, 'platform': 'native_pc'})
    assert state.native_pc_bootstrap is None
    state.accept('native_pc_bootstrap', native_watch_proof())
    assert state.native_pc_bootstrap['armed_filetime'] == 123


def test_same_pc_source_rescan_ignores_queued_ready_and_latest_revision_wins(tmp_path):
    from connection import ConnectionConfig
    state = DesktopState(tmp_path)
    native = ConnectionConfig(platform='native_pc', native_game_root='root-a')
    state.connection = state.effective_connection = native
    old = dict(sample(), battle_id='retained-local-battle')
    state.accept('sample', old)
    state.accept('native_pc_bootstrap', native_watch_proof())
    state.accept('observer', ('ready', None))
    state.expect_connection_request(native, 2)
    state.expect_connection_request(native, 3)
    for marker in ({'revision': 2, 'platform': 'native_pc'}, {'revision': 3, 'platform': 'mumu'}):
        state.accept('connection_source', marker)
        state.accept('native_pc_bootstrap', native_watch_proof())
        state.accept('observer', ('ready', None))
        assert state.native_pc_bootstrap is state.observer_status is None
        assert state.last is old and state._awaiting_source
    state.accept('connection_source', {'revision': 3, 'platform': 'native_pc'})
    state.accept('native_pc_bootstrap', native_watch_proof())
    state.accept('observer', ('attaching', None))
    assert state.native_pc_bootstrap['armed_filetime'] == 123 and state.observer_status == 'attaching'
    assert state.last is old and not state._awaiting_source


def test_native_detect_is_configuration_only_and_does_not_probe_adb(tmp_path, monkeypatch):
    import desktop_bridge
    from connection import ConnectionConfig
    state = DesktopState(tmp_path)
    state.effective_connection = ConnectionConfig(platform='native_pc')
    def forbidden(*args, **kwargs):
        pytest.fail('native detect must not run emulator setup')
    monkeypatch.setattr(desktop_bridge, 'detect_instances', forbidden)
    output = io.StringIO()
    serve(io.StringIO('{"version":1,"op":"hello"}\n{"version":1,"op":"detect"}\n'),
          output, state)
    reply = json.loads(output.getvalue().splitlines()[-1])
    assert reply['ok'] and reply['result']['code'] == 'native_root_required'
    assert reply['result']['platform'] == 'native_pc'


@pytest.mark.parametrize('denied', [False, True])
def test_native_worker_uses_fake_collector_without_adb_frida_and_publishes_typed_status(
        tmp_path, monkeypatch, denied):
    from types import SimpleNamespace
    import desktop_bridge
    from collector import SampleUnavailable
    from connection import ConnectionConfig, ConnectionDiagnostics, DetectionStatus, VersionStatus
    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state)
    calls = []
    diagnostic = ConnectionDiagnostics(
        status=DetectionStatus.ERROR if denied else DetectionStatus.READY_UNIQUE,
        platform='native_pc', native_game_root='game', connection_ok=not denied,
        version_status=VersionStatus.UNKNOWN if denied else VersionStatus.COMPATIBLE,
        version_actual='pc-build', message='PC read-only status',
        code='native_permission_denied' if denied else None,
        details={'win32_error': 5} if denied else {})
    class NativeCollector:
        diagnostics = diagnostic
        def __init__(self, root, *, collect_actions, event_identity_only=False):
            calls.append(('collector', root))
    class Session:
        cleanup_errors = {}
        def __init__(self, adb, serial, *, collector, frida_remote, **kwargs):
            assert adb is serial is None and frida_remote == ''
            self.collector = collector
            calls.append(('session',))
        def enable_lifecycle(self, runtime):
            self.runtime = runtime
            runtime.sessions.state = 'playing'
        def connect(self):
            if denied:
                worker.stop.set()
                raise SampleUnavailable('permission denied')
        def read(self):
            worker.stop.set()
            return {'state': 2, 'battle_id': 'pc-battle', 'frame': 1}
        def close(self):
            calls.append(('close',))
    def forbidden(*args, **kwargs):
        pytest.fail('native worker must not invoke ADB or Frida provisioning')
    monkeypatch.setitem(sys.modules, 'native_pc_collector', SimpleNamespace(NativePcCollector=NativeCollector))
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', forbidden)
    monkeypatch.setattr(desktop_bridge, 'ensure_frida_endpoint', forbidden)
    monkeypatch.setattr(desktop_bridge, 'keep_frida_endpoint', forbidden)
    worker.request(ConnectionConfig(platform='native_pc', native_game_root='game'), False)
    worker.run()
    events = list(presentation_events(worker.events.queue))
    assert calls == [('collector', 'game'), ('session',), ('close',)]
    assert next(value for kind, value in events if kind == 'diagnostic') == diagnostic.as_dict()
    if denied:
        assert any(kind == 'error' for kind, _ in events)
        assert not any(kind == 'sample' for kind, _ in events)
    else:
        assert ('observer', ('snapshot_only', None)) in events
        state.effective_connection = worker.effective[0]
        for kind, value in events:
            state.accept(kind, value)
        assert state.snapshot()['event_text'] == 'PC 累计快照 · 逐事件不可用'


@pytest.mark.parametrize('first_platform', ['mumu', 'native_pc'])
def test_worker_switches_native_and_mumu_only_after_releasing_old_session(
        tmp_path, monkeypatch, first_platform):
    from types import SimpleNamespace
    import desktop_bridge
    from connection import ConnectionConfig, ConnectionDiagnostics, DetectionStatus
    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state, native_pc_observer_factory=lambda *_args: None)
    calls, sessions = [], []
    configs = {
        'mumu': ConnectionConfig(adb_path='adb', serial='mumu-serial', auto_detect=False),
        'native_pc': ConnectionConfig(platform='native_pc', native_game_root='game'),
    }
    def diagnostic(platform):
        return ConnectionDiagnostics(status=DetectionStatus.READY_UNIQUE, platform=platform,
                                     selected_serial='mumu-serial', version_actual='build')
    class NativeCollector:
        diagnostics = diagnostic('native_pc')
        def __init__(self, root, *, collect_actions, event_identity_only=False):
            calls.append(('native_collector', root))
    class Session:
        cleanup_errors = {}
        event_status, event_error = 'ready', None
        def __init__(self, adb, serial, *, frida_remote, collector=None, prepare_observer=None, **kwargs):
            self.platform = 'native_pc' if collector is not None else 'mumu'
            self.prepare_observer = prepare_observer
            self.collector = collector or SimpleNamespace(diagnostics=diagnostic('mumu'))
            self.observer = (SimpleNamespace(status=desktop_bridge.ObserverStatus.READY, error=None)
                             if self.platform == 'mumu' else None)
            assert (adb, serial, frida_remote) == ((None, None, None) if collector is not None
                                                  else ('adb', 'mumu-serial', worker.endpoint))
            calls.append(('session', self.platform))
            sessions.append(self)
        def enable_lifecycle(self, runtime):
            self.runtime = runtime
            runtime.feed.current_lifecycle = {'battle': None, 'state': None, 'target': ''}
        def connect(self):
            if self.platform == 'mumu':
                assert self.prepare_observer()[0]
            else:
                assert self.prepare_observer is None
        def read(self):
            if len(sessions) == 1:
                other = 'native_pc' if self.platform == 'mumu' else 'mumu'
                worker.request(configs[other], True)
            else:
                worker.stop.set()
        def close(self):
            calls.append(('closed', self.platform))
    def resolve(config):
        calls.append(('adb_resolve', config.platform))
        assert config.platform == 'mumu'
        return SimpleNamespace(adb_path='adb', serial='mumu-serial', diagnostics=diagnostic('mumu'))
    def endpoint(adb, serial, **kwargs):
        assert (adb, serial) == ('adb', 'mumu-serial')
        calls.append(('frida', 'mumu'))
        return True, 'ready'
    monkeypatch.setitem(sys.modules, 'native_pc_collector', SimpleNamespace(NativePcCollector=NativeCollector))
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', resolve)
    monkeypatch.setattr(desktop_bridge, 'ensure_frida_endpoint', endpoint)
    monkeypatch.setattr(desktop_bridge, 'keep_frida_endpoint', endpoint)
    monkeypatch.setattr(worker.stop, 'wait', lambda delay: None)
    worker.request(configs[first_platform], True)
    worker.run()
    other = 'native_pc' if first_platform == 'mumu' else 'mumu'
    assert calls.index(('closed', first_platform)) < calls.index(('session', other))
    assert ('closed', other) == calls[-1]
    assert calls.count(('adb_resolve', 'mumu')) == calls.count(('frida', 'mumu')) == 1
    assert [value for kind, value in worker.events.queue if kind == 'battle_waiting'] == [True, True]
    assert not any(kind == 'error' for kind, _ in worker.events.queue)


@pytest.mark.parametrize('code,explicit_retry,expected_attempts', [
    ('native_permission_denied', False, 1),
    ('native_root_required', False, 1),
    ('native_unsupported_build', False, 1),
    ('native_permission_denied', True, 2),
    ('native_root_required', True, 2),
    ('native_unsupported_build', True, 2),
    ('native_unavailable', False, 2),
])
def test_native_permanent_connect_failures_wait_for_user_but_absence_recovers(
        tmp_path, monkeypatch, code, explicit_retry, expected_attempts):
    from types import SimpleNamespace
    import desktop_bridge
    from collector import SampleUnavailable
    from connection import ConnectionConfig, ConnectionDiagnostics, DetectionStatus
    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state)
    config = ConnectionConfig(platform='native_pc', native_game_root='game')
    clock, attempts, explicit = [0.0], [], []
    monkeypatch.setattr(desktop_bridge, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    class NativeCollector:
        def __init__(self, root, *, collect_actions, event_identity_only=False):
            attempts.append(clock[0])
            failed = len(attempts) == 1
            self.diagnostics = ConnectionDiagnostics(
                status=DetectionStatus.ERROR if failed else DetectionStatus.READY_UNIQUE,
                platform='native_pc', code=code if failed else None)
    class Session:
        cleanup_errors = {}
        def __init__(self, _adb, _serial, *, collector, **kwargs):
            self.collector = collector
        def enable_lifecycle(self, runtime):
            self.runtime = runtime
        def connect(self):
            if self.collector.diagnostics.code:
                raise SampleUnavailable('typed native failure')
        def read(self):
            worker.stop.set()
        def close(self):
            pass
    def wait(delay):
        clock[0] += delay
        if explicit_retry and not explicit and clock[0] >= 6:
            explicit.append(True)
            worker.request(config, False)  # Same path used by explicit Rescan.
        if clock[0] >= 12:
            worker.stop.set()
    monkeypatch.setitem(sys.modules, 'native_pc_collector', SimpleNamespace(NativePcCollector=NativeCollector))
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(config, False)
    worker.run()
    assert len(attempts) == expected_attempts
    if len(attempts) == 2:
        assert attempts[1] >= (6 if explicit_retry else 5)
    assert worker.session is None


def test_native_process_change_releases_old_handle_and_reconnects(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge
    from collector import ProcessChanged
    from connection import ConnectionConfig, ConnectionDiagnostics, DetectionStatus
    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    worker = CollectionWorker(DesktopState(tmp_path / 'state'))
    calls = []
    class NativeCollector:
        diagnostics = ConnectionDiagnostics(status=DetectionStatus.READY_UNIQUE, platform='native_pc')
        def __init__(self, root, *, collect_actions, event_identity_only=False):
            calls.append('open')
    class Session:
        cleanup_errors = {}
        def __init__(self, _adb, _serial, *, collector, **kwargs):
            self.collector = collector
        def enable_lifecycle(self, runtime):
            self.runtime = runtime
        def connect(self):
            pass
        def read(self):
            if calls.count('open') == 1:
                raise ProcessChanged('process creation identity changed')
            worker.stop.set()
        def close(self):
            calls.append('close')
    monkeypatch.setitem(sys.modules, 'native_pc_collector', SimpleNamespace(NativePcCollector=NativeCollector))
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(worker.stop, 'wait', lambda delay: None)
    worker.request(ConnectionConfig(platform='native_pc', native_game_root='game'), False)
    worker.run()
    assert calls == ['open', 'close', 'open', 'close']


@pytest.mark.parametrize('first_platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('apply_timing', ['read_failure', 'connect_failure', 'after_retry_queued'])
def test_new_source_apply_wins_over_old_session_recovery(
        tmp_path, monkeypatch, first_platform, apply_timing):
    from types import SimpleNamespace
    import threading
    import desktop_bridge
    from collector import ProcessChanged, SampleUnavailable
    from connection import ConnectionConfig, ConnectionDiagnostics, DetectionStatus
    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    state = DesktopState(tmp_path / 'state')
    worker = CollectionWorker(state)
    configs = {
        'native_pc': ConnectionConfig(platform='native_pc', native_game_root='game'),
        'mumu': ConnectionConfig(adb_path='fake-adb', serial='fake-serial', auto_detect=False),
    }
    second_platform = 'mumu' if first_platform == 'native_pc' else 'native_pc'
    clock, sessions, closed, applied = [0.0], [], [], []
    monkeypatch.setattr(desktop_bridge, 'time', SimpleNamespace(monotonic=lambda: clock[0]))

    def apply_new_source():
        # This is the GUI/stdio thread's request while a prior source is busy.
        thread = threading.Thread(target=worker.request, args=(configs[second_platform], False))
        thread.start()
        thread.join(timeout=1)
        assert not thread.is_alive()
        applied.append(True)

    def diagnostic(platform):
        return ConnectionDiagnostics(status=DetectionStatus.READY_UNIQUE,
                                     platform=platform, selected_serial='fake-serial')

    class NativeCollector:
        diagnostics = diagnostic('native_pc')
        def __init__(self, root, *, collect_actions, event_identity_only=False):
            pass

    class Session:
        cleanup_errors = {}
        def __init__(self, adb, serial, *, collector=None, **kwargs):
            self.platform = 'native_pc' if collector is not None else 'mumu'
            self.collector = collector or SimpleNamespace(diagnostics=diagnostic('mumu'))
            self.reads = 0
            sessions.append(self)
        def enable_lifecycle(self, runtime):
            self.runtime = runtime
        def connect(self):
            if len(sessions) == 1 and apply_timing == 'connect_failure':
                clock[0] += 6  # Make the ordinary timed recovery due.
                apply_new_source()
                raise SampleUnavailable('old source attach failed after new source selected')
        def read(self):
            self.reads += 1
            if len(sessions) == 1:
                if apply_timing == 'read_failure':
                    apply_new_source()
                raise ProcessChanged('old source process changed')
            # Allow one extra loop: the unfixed worker consumes its stale retry
            # here and reopens A after B. The fixed worker stays on B.
            if len(sessions) >= 3 or self.reads >= 2:
                worker.stop.set()
        def close(self):
            closed.append(self.platform)

    def wait(delay):
        clock[0] += delay
        if apply_timing == 'after_retry_queued' and not applied:
            apply_new_source()
        if clock[0] > 20:
            worker.stop.set()

    monkeypatch.setitem(sys.modules, 'native_pc_collector', SimpleNamespace(NativePcCollector=NativeCollector))
    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda config: SimpleNamespace(
        adb_path='fake-adb', serial='fake-serial', diagnostics=diagnostic('mumu')))
    monkeypatch.setattr(worker.stop, 'wait', wait)
    worker.request(configs[first_platform], False)
    worker.run()
    assert applied == [True]
    assert [session.platform for session in sessions] == [first_platform, second_platform]
    assert worker.effective == (configs[second_platform], False)
    assert closed == [first_platform, second_platform]
    assert worker.requests.empty()


@pytest.mark.parametrize('saved_platform,args,expected', [
    ('mumu', ['--native-game-root', 'override-game'], 'native_pc'),
    ('mumu', ['--arkframework-root', 'framework root'], 'native_pc'),
    ('native_pc', [], 'native_pc'),
    ('native_pc', ['--platform', 'mumu'], 'mumu'),
    ('native_pc', ['--platform', 'mumu', '--native-game-root', 'override-game'], 'mumu'),
])
def test_worker_cli_source_overrides_are_effective_only(tmp_path, monkeypatch, saved_platform, args, expected):
    import desktop_bridge
    from connection import ConnectionConfig, ConnectionConfigStore
    saved = ConnectionConfig(adb_path='saved-adb', serial='saved-serial', auto_detect=False,
                             platform=saved_platform, native_game_root='saved-game')
    ConnectionConfigStore(tmp_path / 'connection.json').save(saved)
    captured = []
    monkeypatch.setattr(sys, 'argv', ['desktop_bridge.py', '--offline', '--state-dir', str(tmp_path), *args])
    monkeypatch.setattr(desktop_bridge, 'serve', lambda _input, _output, state, worker:
                        captured.append((state.connection, state.effective_connection, worker)))
    with monkeypatch.context() as context:
        context.setattr(sys, 'stdout', io.StringIO())
        desktop_bridge.main()
    assert captured[0][0] == saved and captured[0][2] is None
    effective = captured[0][1]
    assert effective.platform == expected and effective.adb_path == 'saved-adb'
    assert effective.native_game_root == ('override-game' if '--native-game-root' in args else 'saved-game')
    assert ConnectionConfigStore(tmp_path / 'connection.json').load().config == saved


@pytest.mark.parametrize('flag,args,needle', [
    ('--legacy-tk', [], '--legacy-tk'),
    ('--self-test', ['out'], 'verify_wpf'),
    ('--acceptance-output', ['out', '--acceptance-seconds', '1'], 'verify_wpf'),
    ('--acceptance-seconds', ['1'], 'verify_wpf'),
])
def test_removed_tk_flags_are_rejected_before_any_startup(tmp_path, monkeypatch, capsys,
                                                          flag, args, needle):
    import app
    import desktop_launcher
    monkeypatch.setattr(sys, 'argv', ['app.py', flag, *args])
    monkeypatch.setattr(desktop_launcher, 'launch', lambda _: pytest.fail('removed flag launched WPF'))
    with pytest.raises(SystemExit) as exc:
        app.main()
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert '已封存' in error and needle in error
    assert not (tmp_path / 'out').exists()


def test_history_event_refreshes_records_before_the_next_snapshot(tmp_path):
    class Worker:
        def __init__(self):
            self.events = queue.Queue()
        def close(self):
            pass
    state = DesktopState(tmp_path)
    first = record(1)
    state.history.save(first)
    cmd(state, 'history_refresh')
    selected = state.selected
    new = record(2)
    committed = state.history.save(new)
    assert all(x['battle_id'] != new.battle_id for x in state.snapshot()['history'])
    worker = Worker()
    # The writer's already-validated result avoids a second archive scan.
    worker.events.put(('history', committed))
    output = io.StringIO()
    serve(io.StringIO('{"version":1,"op":"hello"}\n{"version":1,"op":"quit"}\n'),
          output, state, worker)
    reply = json.loads(output.getvalue().splitlines()[0])
    assert [x['battle_id'] for x in reply['state']['history']] == [new.battle_id, first.battle_id]
    assert reply['state']['history_selected']['battle_id'] == first.battle_id
    assert state.selected is selected


def test_worker_wires_archive_notification_into_the_event_queue(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import desktop_bridge

    monkeypatch.setattr(desktop_bridge, 'ROOT', tmp_path)
    diagnostics = SimpleNamespace(as_dict=lambda: {'status': 'ready'},
                                  selected_serial='127.0.0.1:16384', version_actual='test')
    target = SimpleNamespace(adb_path='adb', serial='127.0.0.1:16384', diagnostics=diagnostics)
    monkeypatch.setattr(desktop_bridge, 'resolve_configured', lambda _config: target)
    state = DesktopState(tmp_path/'state')
    worker = CollectionWorker(state)
    sessions = []

    class Session:
        cleanup_errors = {}
        def __init__(self, *_args, audit=None, on_history_result=None, state_dir=None, **_kwargs):
            self.audit = audit
            self.on_history_result = on_history_result
            self.state_dir = state_dir
            self.collector = SimpleNamespace(diagnostics=diagnostics)
            self.runtime = None
            sessions.append(self)
        def enable_lifecycle(self, runtime):
            self.runtime = runtime
        def connect(self):
            worker.stop.set()
        def read(self):
            return None
        def close(self):
            pass

    monkeypatch.setattr(desktop_bridge, 'CollectionSession', Session)
    worker.request(state.connection, False)
    worker.thread.start()
    worker.thread.join()
    assert len(sessions) == 1
    assert sessions[0].state_dir == tmp_path / 'state'
    committed = state.history.save(record(2))
    sessions[0].on_history_result(committed)
    events = []
    while True:
        try:
            events.append(worker.events.get_nowait())
        except queue.Empty:
            break
    assert ('history', committed) in events


def event_sample(status, error, statistics):
    data = sample()
    data.update(battle_id='battle-a', session='a', frame=670,
                event_status=status, event_error=error,
                statistics=statistics)
    return data


def test_engagement_without_events_explains_itself_and_recovers_in_same_panel(tmp_path):
    state = DesktopState(tmp_path)
    state.accept('sample', sample())
    config = dict(state.layout.panels[0].to_dict(), rate_basis='engagement')
    cmd(state, 'panel_update', config=config)
    panel_id = state.layout.panels[0].panel_id
    view = state.snapshot()['panels'][0]
    assert view['config']['panel_id'] == panel_id
    assert view['rate_available'] is False
    assert '事件观察未连接' in view['rate_reason']
    assert view['rate_action'] == 'retry' and view['rate_action_label']
    assert all(entry['rate'] is None for entry in view['entries'])
    assert all(entry['rate_text'] == '—' for entry in view['entries'])

    # The same running panel must recover automatically once events arrive.
    stats = Statistics('battle-a', 0, event_coverage=True)
    stats.register_source('a', 'a')
    stats.register_source('b', 'b')
    stats.snapshot(0, {key: {'damage': 100, 'healing': 0} for key in ('a', 'b')})
    stats.advance(1)
    stats.event('damage-1', 1, 'a', 'damage', 100)
    stats.advance(2)
    state.accept('sample', event_sample('recording', None, stats.result()))
    view = state.snapshot()['panels'][0]
    assert view['config']['panel_id'] == panel_id
    assert view['rate_available'] is True and view['rate_reason'] == ''
    by_owner = {entry['owner_id']: entry for entry in view['entries']}
    assert by_owner['a']['rate'] == pytest.approx(100)
    assert by_owner['a']['rate_text'] == '100/s'
    assert by_owner['b']['rate'] is None
    assert by_owner['b']['rate_state'] == 'no_engagement'
    assert by_owner['b']['rate_text'] == '无接敌'


def test_history_view_explains_missing_event_coverage_without_backfill(tmp_path):
    state = DesktopState(tmp_path)
    archived = record().to_dict()
    archived['event_status'] = 'failed'
    archived['event_error'] = 'unable to connect to remote frida-server'
    BattleHistory(tmp_path / 'history').save(BattleRecord.from_dict(archived))
    state.refresh_history()
    state.selected = state.records[archived['battle_id']]
    state.history_config = PanelConfig.from_dict(
        dict(panel_id='history', category='damage', ranking='total',
             rate_basis='engagement'))
    selected = state.snapshot()['history_selected']
    view = selected['view']
    assert selected['event_status'] == 'failed'
    assert selected['event_error'] == archived['event_error']
    assert view['rate_available'] is False
    assert '该局事件观察未连接' in view['rate_reason']
    assert '无法补采' in view['rate_hint']
    assert view['rate_action'] == 'settings'
    assert all(entry['rate'] is None for entry in view['entries'])
    assert all(entry['rate_text'] == '—' for entry in view['entries'])
    assert all(entry['rate_state'] != 'no_engagement' for entry in view['entries'])


def test_native_engagement_explains_snapshot_only_without_an_observer_action(tmp_path):
    from connection import ConnectionConfig

    archived = record().to_dict()
    archived['event_status'] = 'unavailable'
    archived['metadata'].update(platform='native_pc', source_build='win-x64:verified')
    BattleHistory(tmp_path / 'history').save(BattleRecord.from_dict(archived))
    state = DesktopState(tmp_path)
    state.effective_connection = ConnectionConfig(platform='native_pc', native_game_root='game')
    state.accept('sample', dict(sample(), event_status='unavailable'))
    cmd(state, 'panel_update', config=dict(state.layout.panels[0].to_dict(), rate_basis='engagement'))
    state.history_config = PanelConfig.from_dict(dict(panel_id='history', rate_basis='engagement'))
    live = state.snapshot()['panels'][0]

    # The archived explanation follows the record's source after a platform switch.
    state.effective_connection = ConnectionConfig(platform='mumu')
    selected = state.snapshot()['history_selected']
    assert selected['event_status'] == 'unavailable'
    for view in (live, selected['view']):
        assert 'PC' in view['rate_reason'] and '逐次事件' in view['rate_reason']
        assert not view['rate_available'] and not view['rate_action'] and not view['rate_action_label']
        assert view['entries'] and all(entry['rate'] is None for entry in view['entries'])


def test_finished_history_record_publishes_team_shares(tmp_path):
    from battle_history import BattleHistory
    BattleHistory(tmp_path / 'history').save(record())
    state = DesktopState(tmp_path)
    selected = state.snapshot()['history_selected']
    assert selected['view']['share_known'] is True
    assert selected['view']['entries'][0]['share'] == 1.
    assert 'share_note' in selected['view']


def test_live_panel_surfaces_a_classified_non_team_source(tmp_path):
    state = DesktopState(tmp_path)
    data = sample()
    data['statistics'].update(
        totals_complete=True,
        non_team_sources=['trap_321_shnbox'],
        non_team_output={'trap_321_shnbox': {'damage': 500., 'healing': 0.}})
    state.accept('sample', data)
    view = state.snapshot()['panels'][0]
    assert view['share_known'] is True
    assert 'trap_321_shnbox' in view['share_note']
    assert '未归属输出' in view['share_note']
