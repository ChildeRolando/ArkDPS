"""Build/distribution and display contract checks that run without WPF or ADB."""
import ast
import importlib.util
from pathlib import Path
import re
import zipfile
from xml.etree import ElementTree

import pytest
from desktop_launcher import worker_python
from event_probe import assemble_probe_source
from layout_store import THEMES

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('package_windows', ROOT/'tools/package_windows.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


def test_pythonw_launcher_uses_console_python_with_redirectable_stdio():
    assert Path(worker_python('C:/Python/pythonw.exe')).name == 'python.exe'
    assert worker_python('C:/Python/python.exe') == str(Path('C:/Python/python.exe'))


def test_package_input_hash_mismatch_rejects_before_unpack(tmp_path):
    source = tmp_path/'python.zip'
    source.write_bytes(b'not a runtime')
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        package.check(source, package.PYTHON_SHA256)


@pytest.mark.parametrize('member', ['../escape.py', '/absolute.py', 'nested/../../escape.py'])
def test_runtime_unpack_refuses_traversal(tmp_path, member):
    source = tmp_path/'input.zip'
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr(member, 'never execute me')
    with pytest.raises(ValueError, match='Unsafe archive'):
        package.unpack(source, tmp_path/'extract')
    assert not (tmp_path/'escape.py').exists()


def bridge_import_closure():
    """Repo-root modules a portable worker loads when it imports desktop_bridge."""
    pending, seen = ['desktop_bridge'], set()
    while pending:
        module = pending.pop()
        if module in seen:
            continue
        seen.add(module)
        tree = ast.parse((ROOT/(module + '.py')).read_text('utf-8'))
        for node in tree.body:  # module scope only: that is what an import runs
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or '']
            else:
                continue
            for name in names:
                top = name.split('.')[0]
                if (ROOT/(top + '.py')).is_file():
                    pending.append(top)
    return seen


def test_portable_collector_ships_every_module_the_worker_imports():
    # The portable package seeds collector/ from BACKEND alone and its embedded
    # interpreter cannot see the repository, so a missing repo-root module fails
    # the package smoke (`python -I -c "import desktop_bridge"`) and then the
    # installed worker. Derive the requirement from the imports themselves so a
    # new helper module cannot be forgotten here again.
    missing = sorted(name + '.py' for name in bridge_import_closure()
                     if name + '.py' not in package.BACKEND)
    assert missing == []
    for name in package.BACKEND:
        assert (ROOT/name).is_file(), name


def contrast(a, b):
    def luminance(color):
        values = [int(color[i:i+2], 16)/255 for i in (1, 3, 5)]
        linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in values]
        return sum(v*w for v, w in zip(linear, (.2126, .7152, .0722)))
    x, y = sorted([luminance(a), luminance(b)])
    return (y+.05)/(x+.05)


def test_actual_wpf_theme_text_pairs_have_aa_contrast():
    source = (ROOT/'desktop/ArkDPS.Desktop/App.xaml.cs').read_text('utf-8')
    keys = dict(re.findall(r'const string (\w+)\s*=\s*"([a-z-]+)";', source))
    palettes = re.findall(r'\[(\w+)\]\s*=\s*new\(\)\s*\{\s*(\["Bg"\].*?)\s*\}', source, re.S)
    assert sorted(keys[key] for key, _ in palettes) == sorted(THEMES)
    for key, raw in palettes:
        colors = dict(re.findall(r'\["([A-Za-z]+)"\]\s*=\s*"(#[0-9A-F]+)"', raw))
        for foreground, background in [('Ink','Bg'), ('Ink','Card'), ('Muted','Card'),
                ('Muted','Inset'), ('ConsoleInk','Console'), ('ConsoleMuted','Console'),
                ('ConsoleInk','ConsoleCard'), ('ConsoleMuted','ConsoleCard'), ('AccentText','Card'), ('AccentInk','Accent'),
                ('SidebarInk','Sidebar'), ('SidebarMuted','Sidebar'), ('SidebarInk','SidebarActive'),
                ('HeroInk','Hero'), ('HeroMuted','Hero'), ('HeroStatusInk','HeroCard'),
                ('HeroCardInk','HeroCard'), ('HeroCardMuted','HeroCard')]:
            ratio = contrast(colors[foreground], colors[background])
            assert ratio >= 4.5, (keys[key], foreground, background, ratio)
        selection_ratio = contrast(colors['Accent'], colors['Inset'])
        assert selection_ratio >= 3, (keys[key], 'TextBox selection', selection_ratio)


def test_hud_has_single_title_row_close_and_rich_rows():
    xaml = (ROOT/'desktop/ArkDPS.Desktop/StatisticPanel.xaml').read_text('utf-8')
    hud = (ROOT/'desktop/ArkDPS.Desktop/HudWindow.cs').read_text('utf-8')
    assert 'x:Name="HudClose"' in xaml and 'Click="CloseHud"' in xaml
    assert 'ArkDPS / HUD' not in hud and '解锁 · 可拖动' not in hud
    assert 'x:Name="HudRow"' not in xaml  # DataTemplate key, not a control name
    for binding in ('{Binding Rank}', '{Binding Portrait}', '{Binding Rate}', '{Binding Share}'):
        assert binding in xaml
    assert 'Text="DPS 口径"' in xaml and 'Content="全周期" Tag="full_cycle"' in xaml
    assert '溢出总伤' in xaml
    assert 'Tag="dps"' in xaml and 'Tag="recent"' not in xaml
    assert '伤害溢出率' in (ROOT/'desktop/ArkDPS.Desktop/Inspector.cs').read_text('utf-8')


def test_wpf_picker_and_worker_offer_lone_trail_people_and_babel():
    xaml = ElementTree.parse(ROOT/'desktop/ArkDPS.Desktop/MainWindow.xaml')
    wpf = '{http://schemas.microsoft.com/winfx/2006/xaml/presentation}'
    name = '{http://schemas.microsoft.com/winfx/2006/xaml}Name'
    picker = next(combo for combo in xaml.iter(wpf + 'ComboBox') if combo.get(name) == 'Skin')
    assert tuple(item.get('Tag') for item in picker.findall(wpf + 'ComboBoxItem')) == THEMES
    assert THEMES == ('lone-trail', 'lone-trail-modern', 'people', 'babel')


def test_modern_skin_reuses_lone_trail_family_without_replacing_it():
    """孤星·现代是新增皮肤：原孤星字典保持原样，两套主题字典同时存在。"""
    themes = ROOT/'desktop/ArkDPS.Desktop/Themes'
    original = (themes/'MainWindow.LoneTrail.xaml').read_text('utf-8')
    modern = (themes/'MainWindow.LoneTrailModern.xaml').read_text('utf-8')
    assert 'FrameSurface' in original and 'FrameSurface' in modern
    # 原孤星保留浅色金属渐变顶栏与粗描边；现代版是哑光深色表面阶梯。
    assert '#F4F5F6' in original and '#83909B' in original
    assert 'Color="#F4F5F6"' not in modern and 'Color="#83909B"' not in modern
    assert '#0B0F14' in modern and 'Brush.Surface.Canvas' in modern
    source = (ROOT/'desktop/ArkDPS.Desktop/App.xaml.cs').read_text('utf-8')
    assert 'LoneTrailModern = "lone-trail-modern"' in source
    assert source.count('IsLoneTrail') >= 1


def test_pc_event_settings_use_the_existing_connection_contract():
    root = ROOT / 'desktop/ArkDPS.Desktop'
    xaml = ElementTree.parse(root / 'MainWindow.xaml')
    wpf = '{http://schemas.microsoft.com/winfx/2006/xaml/presentation}'
    name = '{http://schemas.microsoft.com/winfx/2006/xaml}Name'
    pc_fields = next(panel for panel in xaml.iter(wpf + 'StackPanel') if panel.get(name) == 'NativeEventNotes')
    picker = next(combo for combo in pc_fields.iter(wpf + 'ComboBox') if combo.get(name) == 'NativeEventBackend')
    assert [(item.get('Tag'), item.get('Content')) for item in picker.findall(wpf + 'ComboBoxItem')] == [
        ('frida', 'Frida'), ('native', 'ArkPie'),
    ]
    assert any(field.get(name) == 'NativeEventFeed' for field in pc_fields.iter(wpf + 'TextBox'))
    source = (root / 'MainWindow.xaml.cs').read_text('utf-8')
    assert 'native_pc_event_backend=SelectedNativeEventBackend' in source
    assert 'native_pc_event_feed=string.IsNullOrWhiteSpace(NativeEventFeed.Text)' in source
    assert 'EffectiveConnectionConfig.Text("native_pc_event_backend")' in source
    launcher = (root / 'App.xaml.cs').read_text('utf-8')
    for flag in ('--native-pc-event-backend', '--native-pc-event-feed'):
        assert f'case "{flag}":' in launcher


def test_cooperative_candidate_archive_is_distinct_from_all_existing_variants():
    assert package.archive_name('1.2.3', True) == 'ArkDPS-1.2.3-win-x64.zip'
    assert package.archive_name('1.2.3', False) == 'ArkDPS-1.2.3-win-x64-snapshot.zip'
    assert package.archive_name('1.2.3', False, internal_backend=True) == 'ArkDPS-1.2.3-win-x64-internal-events.zip'
    assert package.archive_name('1.2.3', True, with_native_events=True) == 'ArkDPS-1.2.3-win-x64-native-events.zip'


def test_inspector_uses_mitigation_rate_not_penetration_efficiency():
    inspector = (ROOT/'desktop/ArkDPS.Desktop/Inspector.cs').read_text('utf-8')
    projection = (ROOT/'panel_model.py').read_text('utf-8')
    assert '"被减伤率"' in inspector and 'mitigation_rate' in projection
    assert 'detail.Get("readings").Get("mitigation")' in inspector
    assert 'observed_mitigation_rate' not in inspector
    assert '穿透效能' not in inspector and '穿透保留率' not in inspector


def test_ui_has_no_game_memory_or_adb_process_api():
    source = '\n'.join(p.read_text('utf-8') for p in (ROOT/'desktop/ArkDPS.Desktop').glob('*.cs'))
    for forbidden in ('ReadProcessMemory', 'WriteProcessMemory', 'OpenProcess(', 'adb.exe', 'Process.GetProcessesByName'):
        assert forbidden not in source
    assert 'desktop_bridge.py' in source


def test_wpf_quit_is_bounded_and_never_modal():
    bridge = (ROOT/'desktop/ArkDPS.Desktop/BridgeClient.cs').read_text('utf-8')
    # WaitForExitAsync() also waits for EOF on the redirected stderr pipe, so a
    # surviving grandchild that inherited the handle can block it indefinitely.
    assert 'await process.WaitForExitAsync()' not in bridge
    assert 'WaitForExitBoundedAsync' in bridge and 'ExitSeconds' in bridge and 'QuitSeconds' in bridge
    window = (ROOT/'desktop/ArkDPS.Desktop/MainWindow.xaml.cs').read_text('utf-8')
    quit_body = window[window.index('internal async Task Quit'):]
    assert 'MessageBox' not in quit_body
    assert 'Task.WhenAny' in quit_body and 'WriteQuitLog' in quit_body


def test_history_page_entry_auto_refreshes_and_keeps_manual_button():
    window = (ROOT/'desktop/ArkDPS.Desktop/MainWindow.xaml.cs').read_text('utf-8')
    navigate = window[window.index('internal async Task Navigate'):]
    navigate = navigate[:navigate.index('private async void AddPanel')]
    assert 'history_refresh' in navigate
    xaml = (ROOT/'desktop/ArkDPS.Desktop/MainWindow.xaml').read_text('utf-8')
    assert 'Click="RefreshHistory"' in xaml


def test_engagement_unavailable_has_reason_and_recovery_entry_in_wpf():
    xaml = (ROOT/'desktop/ArkDPS.Desktop/StatisticPanel.xaml').read_text('utf-8')
    assert 'x:Name="RateNotice"' in xaml and 'x:Name="RateAction"' in xaml
    panel = (ROOT/'desktop/ArkDPS.Desktop/StatisticPanel.xaml.cs').read_text('utf-8')
    # The compact rate text now comes from the model, including '无接敌' and '—',
    # so the UI cannot append a unit to an unknown value.
    assert 'Entry.Text("rate_text")' in panel
    assert 'rate_display") + "/s"' not in panel
    for field in ('rate_reason', 'rate_action', 'rate_action_label', 'rate_note'):
        assert field in panel
    assert 'Rate.ToolTip' in panel and 'RateNoticePanel.Visibility' in panel
    inspector = (ROOT/'desktop/ArkDPS.Desktop/Inspector.cs').read_text('utf-8')
    assert 'rate_reason' in inspector and 'rate_hint' in inspector
    assert '未建立事件覆盖' in inspector and '不补零' in inspector
    window = (ROOT/'desktop/ArkDPS.Desktop/MainWindow.xaml.cs').read_text('utf-8')
    assert 'HandleRateAction' in window
    assert 'Command("rescan")' in window and 'Navigate("settings")' in window


def test_model_view_carries_explicit_event_rate_contract_fields():
    source = (ROOT/'panel_model.py').read_text('utf-8')
    for field in ('rate_available', 'rate_reason', 'rate_hint', 'rate_action',
                  'rate_action_label', 'rate_state', 'rate_text', 'rate_note'):
        assert field in source
    assert '不以 0 或墙钟替代' in source


def test_wpf_surfaces_effective_and_overkill_without_inclusive_total_language():
    inspector = (ROOT/'desktop/ArkDPS.Desktop/Inspector.cs').read_text('utf-8')
    screenshot = (ROOT/'desktop/ArkDPS.Desktop/Screenshot.cs').read_text('utf-8')
    assert '"有效伤害"' in inspector and '"过量伤害"' in inspector
    assert 'effective_damage' in inspector and 'overflow.Amount' in inspector
    assert 'detail.Get("readings").Get("overkill")' in inspector
    assert 'observed_overkill_damage' not in inspector
    assert '总伤害含过量' not in inspector and '总伤害含过量' not in screenshot


def test_wpf_user_facing_numbers_use_at_most_one_decimal():
    bridge = (ROOT/'desktop/ArkDPS.Desktop/BridgeClient.cs').read_text('utf-8')
    inspector = (ROOT/'desktop/ArkDPS.Desktop/Inspector.cs').read_text('utf-8')
    screenshot = (ROOT/'desktop/ArkDPS.Desktop/Screenshot.cs').read_text('utf-8')
    panel = (ROOT/'desktop/ArkDPS.Desktop/StatisticPanel.xaml.cs').read_text('utf-8')
    assert 'public static string Ui(' in bridge and 'ToString("0.#"' in bridge
    assert '.Exact(' not in inspector
    assert 'Json.UiText(entry.Text("exact_value"))' in screenshot
    assert '0.###' not in screenshot
    assert 'Entry.Exact("rate")' not in panel and 'Entry.Exact("share")' not in panel
    assert 'Json.UiText(Entry.Text("exact_value"))' in panel


def test_probe_declares_all_quality_counters_before_use():
    js = assemble_probe_source('mumu').source
    for name in ('unknownSources', 'engagementUnknownSources', 'skippedUnattributed'):
        assert any(token in js for token in
                   (f'let {name}=', f'let {name} =', f'const {name}=', f'const {name} =')), name


def test_wpf_does_not_list_burst_as_a_separate_metric():
    inspector = (ROOT/'desktop/ArkDPS.Desktop/Inspector.cs').read_text('utf-8')
    assert '爆条伤害 · 归属' not in inspector
    assert '爆条过量' not in inspector
    assert 'burst_damage' not in inspector and 'burst_overkill' not in inspector


def test_effective_only_toggle_and_overkill_legend_are_wired():
    xaml = (ROOT/'desktop/ArkDPS.Desktop/StatisticPanel.xaml').read_text('utf-8')
    panel = (ROOT/'desktop/ArkDPS.Desktop/StatisticPanel.xaml.cs').read_text('utf-8')
    assert 'x:Name="EffectiveOnly"' in xaml
    assert '有效伤害' in xaml and '溢出总伤' in xaml
    assert '仅显示有效伤害' not in xaml
    assert '▨ 过量伤害' in xaml
    assert 'effective_only' in panel and 'EffectiveChanged' in panel
