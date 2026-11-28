"""Versioned layout persistence, migration, corruption and reachability."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

import layout_store as ls
from panel_model import Category, PanelConfig, Ranking, RateBasis


def panel(panel_id='p1', **kwargs):
    return PanelConfig(panel_id=panel_id, **kwargs)


def test_first_launch_creates_one_damage_panel_and_no_hud(tmp_path):
    store = ls.LayoutStore(tmp_path / 'layout.json')
    result = store.load()
    assert result.ok and result.warning == ''
    assert result.layout == ls.Layout.default()
    assert result.layout.panels[0].category is Category.DAMAGE
    assert result.layout.panels[0].ranking is Ranking.TOTAL
    assert result.layout.panels[0].rate_basis is RateBasis.RECENT_5S
    assert result.layout.huds == () and result.layout.gui is None
    assert result.layout.event_observation is True
    assert not store.path.exists()


def test_version_two_roundtrip_keeps_panels_hud_gui_and_event_choice(tmp_path):
    store = ls.LayoutStore(tmp_path / 'layout.json')
    layout = ls.Layout(
        panels=(panel('p1', category=Category.HEALING, ranking=Ranking.RECENT),
                panel('p2', effective_only=True, boss_only=True)),
        huds=(ls.HudPlacement('p1', -500, 40, 410, 360, opacity=0.73, locked=True),),
        gui=ls.GuiGeometry(-1080, 20, 900, 720),
        event_observation=False)
    store.save(layout)
    loaded = store.load()
    assert loaded.ok and loaded.warning == '' and loaded.migrated_from is None
    assert loaded.layout == layout
    raw = json.loads(store.path.read_text(encoding='utf-8'))
    assert raw['version'] == ls.LAYOUT_VERSION
    assert raw['huds'][0]['opacity'] == 0.73
    assert raw['event_observation'] is False
    assert raw['panels'][1]['boss_only'] is True


def test_version_one_panel_collection_is_migrated(tmp_path):
    path = tmp_path / 'layout.json'
    legacy = panel('legacy', category=Category.SHIELD).to_dict()
    del legacy['boss_only']
    path.write_text(json.dumps({'version': 1, 'panels': [
        legacy]}), encoding='utf-8')
    store = ls.LayoutStore(path)
    result = store.load()
    assert result.ok and result.migrated_from == 1
    assert '迁移' in result.warning
    assert result.layout.panels[0].panel_id == 'legacy'
    assert result.layout.panels[0].boss_only is False
    assert result.layout.huds == () and result.layout.gui is None
    assert result.layout.event_observation is True
    store.save(result.layout)
    assert json.loads(path.read_text(encoding='utf-8'))['version'] == ls.LAYOUT_VERSION


@pytest.mark.parametrize('theme', [
    'contingency-contract', 'near-light', 'il-siracusano', 'original',
    'unknown', None, {'id': 'people'},
])
def test_unavailable_theme_falls_back_without_discarding_layout(tmp_path, theme):
    store = ls.LayoutStore(tmp_path / 'layout.json')
    expected = ls.Layout(
        panels=(panel('saved', category=Category.HEALING),),
        huds=(ls.HudPlacement('saved', 10, 20, 400, 300, opacity=0.83, locked=True),),
        gui=ls.GuiGeometry(50, 60, 1200, 800),
        event_observation=False,
        number_units='chinese',
        hud_styles=(('saved', ls.HudStyle(name_font=21.5, width=700)),),
    )
    store.path.write_text(json.dumps(dict(expected.to_dict(), theme=theme)), encoding='utf-8')

    loaded = store.load()
    assert loaded.ok and loaded.backup is None and '孤星' in loaded.warning
    assert loaded.layout == expected and loaded.layout.theme == 'lone-trail'

    store.save(loaded.layout)
    reloaded = store.load()
    assert reloaded.ok and not reloaded.warning and reloaded.layout == expected


def test_preexisting_babel_theme_loads_without_falling_back(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({'version': 3, 'theme': 'babel', 'panels': [
        panel('saved', category=Category.SHIELD).to_dict()]}), encoding='utf-8')

    result = ls.LayoutStore(path).load()

    assert result.ok and result.warning == ''
    assert result.layout.theme == 'babel'
    assert result.layout.panels == (panel('saved', category=Category.SHIELD),)


def test_preexisting_lone_trail_modern_theme_loads_without_falling_back(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({'version': 3, 'theme': 'lone-trail-modern', 'panels': [
        panel('saved', category=Category.SHIELD).to_dict()]}), encoding='utf-8')

    result = ls.LayoutStore(path).load()

    assert result.ok and result.warning == ''
    assert result.layout.theme == 'lone-trail-modern'
    assert result.layout.panels == (panel('saved', category=Category.SHIELD),)


def test_bare_panel_document_without_version_is_accepted_as_legacy(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({'panels': [panel('a').to_dict()]}), encoding='utf-8')
    result = ls.LayoutStore(path).load()
    assert result.ok and result.migrated_from == 1
    assert result.layout.panels[0].panel_id == 'a'


@pytest.mark.parametrize('payload', ['{not json', '[]', '{}', '{"version": 2}'])
def test_damaged_file_is_backed_up_and_default_layout_is_usable(tmp_path, payload):
    path = tmp_path / 'layout.json'
    path.write_text(payload, encoding='utf-8')
    store = ls.LayoutStore(path)
    result = store.load()
    assert not result.ok and '默认布局' in result.warning
    assert result.layout == ls.Layout.default()
    assert result.backup is not None and result.backup.exists()
    assert result.backup.name.startswith('layout.json.corrupt-')
    assert result.backup.read_text(encoding='utf-8') == payload
    assert not path.exists()
    # The default is savable, so the app continues with a usable configuration.
    store.save(result.layout)
    assert store.load().ok


def test_future_version_is_preserved_and_reported(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({'version': 99, 'panels': [panel('x').to_dict()]}),
                    encoding='utf-8')
    result = ls.LayoutStore(path).load()
    assert not result.ok and '不支持的布局版本 99' in result.warning
    assert result.backup is not None and result.backup.exists()
    assert result.layout == ls.Layout.default()


def test_invalid_panels_and_huds_are_skipped_with_diagnostic(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({
        'version': 2,
        'event_observation': 'yes',
        'gui': {'x': 'left', 'y': 1, 'width': 10, 'height': 10},
        'panels': [panel('good').to_dict(), {'category': 'nope'},
                   panel('good').to_dict()],
        'huds': [{'panel_id': 'missing', 'x': 1, 'y': 2, 'width': 3, 'height': 4},
                 {'panel_id': 'good', 'x': 1, 'y': 2, 'width': 3, 'height': 4,
                  'opacity': -0.1}],
    }), encoding='utf-8')
    result = ls.LayoutStore(path).load()
    assert result.ok
    assert [p.panel_id for p in result.layout.panels] == ['good']
    assert result.layout.huds == ()
    assert result.layout.event_observation is True
    assert result.layout.gui is None
    assert '跳过' in result.warning and 'HUD' in result.warning
    assert '事件观察开关' in result.warning and 'GUI 窗口几何' in result.warning


def test_fully_invalid_panel_list_is_treated_as_damaged(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({'version': 2, 'panels': [{'category': 'nope'}]}),
                    encoding='utf-8')
    result = ls.LayoutStore(path).load()
    assert not result.ok and result.layout == ls.Layout.default()


def test_invalid_hud_styles_only_skip_affected_profiles(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({
        'version': 3,
        'panels': [{'panel_id': 'one'}, {'panel_id': 'two'}],
        'huds': [{'panel_id': 'two', 'x': 0, 'y': 0, 'width': 500, 'height': 200}],
        'hud_styles': {'one': {'name_font': 22}, 'two': {'width': -10},
                       'removed': {'padding': 8}},
    }), encoding='utf-8')
    result = ls.LayoutStore(path).load()

    assert result.ok and result.backup is None
    assert '2 个无效 HUD 样式' in result.warning
    assert dict(result.layout.hud_styles) == {'one': ls.HudStyle(name_font=22)}
    assert result.layout.huds[0].panel_id == 'two'


def test_saved_hud_style_defaults_to_unscaled_and_persists_new_scale(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({
        'version': 3,
        'panels': [{'panel_id': 'one'}],
        'huds': [{'panel_id': 'one', 'x': 8, 'y': 16, 'width': 500, 'height': 200}],
        'hud_styles': {'one': {'width': 600, 'name_font': 22}},
    }), encoding='utf-8')
    store = ls.LayoutStore(path)
    before = store.load()
    assert before.ok and not before.warning
    assert dict(before.layout.hud_styles)['one'].scale == 1.0

    resized = ls.HudStyle(width=600, name_font=22, scale=1.375)
    store.save(replace(before.layout, hud_styles=(('one', resized),)))
    after = store.load()
    assert after.ok and not after.warning
    assert dict(after.layout.hud_styles) == {'one': resized}
    assert after.layout.huds == before.layout.huds
    assert json.loads(path.read_text(encoding='utf-8'))['hud_styles']['one']['scale'] == 1.375


@pytest.mark.parametrize('opacity', [0, 0.1, 1])
def test_hud_opacity_roundtrip_includes_full_transparency(tmp_path, opacity):
    placement = ls.HudPlacement.from_dict({
        'panel_id': 'one', 'x': 8, 'y': 16, 'width': 500, 'height': 200,
        'opacity': opacity, 'locked': True,
    })
    store = ls.LayoutStore(tmp_path / 'layout.json')
    store.save(ls.Layout(panels=(panel('one'),), huds=(placement,)))
    loaded = store.load()
    assert loaded.ok and not loaded.warning
    assert loaded.layout.huds == (placement,)
    assert loaded.layout.huds[0].opacity == opacity


@pytest.mark.parametrize('opacity', [-0.01, 1.01, True, '0', None, float('nan'), float('inf')])
def test_invalid_hud_opacity_is_rejected(opacity):
    with pytest.raises(ValueError, match='透明度'):
        ls.HudPlacement.from_dict({
            'panel_id': 'one', 'x': 8, 'y': 16, 'width': 500, 'height': 200,
            'opacity': opacity,
        })


@pytest.mark.parametrize('scale', [0.49, 2.01, True, '1.25', None, float('nan'), float('inf')])
def test_invalid_hud_scale_is_rejected(scale):
    with pytest.raises(ValueError, match='scale'):
        ls.HudStyle.from_dict({'scale': scale})


def test_saved_hud_requires_a_matching_panel(tmp_path):
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps({
        'version': 2, 'panels': [panel('a').to_dict()],
        'huds': [{'panel_id': 'gone', 'x': 0, 'y': 0, 'width': 400, 'height': 300}]}),
        encoding='utf-8')
    result = ls.LayoutStore(path).load()
    assert result.ok and result.layout.huds == ()
    assert 'HUD' in result.warning


def test_clamp_keeps_visible_window_and_rescues_removed_display():
    areas = [(0, 0, 1920, 1040)]
    visible = ls.GuiGeometry(100, 100, 900, 700)
    assert ls.clamp_geometry(visible, areas) == visible
    rescued = ls.clamp_geometry(ls.GuiGeometry(-1000, 200, 800, 600), areas)
    assert (rescued.x, rescued.y) == (0, 200)
    assert rescued.width == 800 and rescued.height == 600


def test_clamp_shrinks_when_dpi_or_screen_cannot_fit_saved_size():
    areas = [(0, 0, 1280, 720)]
    fitted = ls.clamp_geometry(ls.GuiGeometry(200, 100, 3000, 2000), areas,
                               minimum=(440, 500))
    assert (fitted.width, fitted.height) == (1280, 720)
    assert (fitted.x, fitted.y) == (0, 0)


def test_clamp_respects_minimum_but_never_exceeds_the_work_area():
    fitted = ls.clamp_geometry(ls.GuiGeometry(0, 0, 120, 90), [(0, 0, 800, 600)])
    assert (fitted.width, fitted.height) == (350, 230)
    tiny = ls.clamp_geometry(ls.GuiGeometry(0, 0, 120, 90), [(0, 0, 300, 200)])
    assert (tiny.width, tiny.height) == (300, 200)


def test_clamp_chooses_nearest_monitor_for_negative_and_far_coordinates():
    areas = [(-1080, 0, 0, 1800), (0, 0, 1920, 1040)]
    left = ls.clamp_geometry(ls.GuiGeometry(-2000, 300, 800, 600), areas)
    assert left.x == -1080 and left.y == 300
    far = ls.clamp_geometry(ls.GuiGeometry(9000, 5000, 800, 600), areas)
    assert far.x == 1120 and far.y == 440


def test_clamp_without_monitor_information_returns_saved_geometry():
    geometry = ls.GuiGeometry(-500, 100, 700, 500)
    assert ls.clamp_geometry(geometry, []) == geometry


@pytest.mark.parametrize('payload', ['{broken', '{"version": 99, "panels": []}'])
def test_backup_failure_protects_original_even_after_lock_clears(tmp_path, monkeypatch, payload):
    path = tmp_path / 'layout.json'
    path.write_text(payload, encoding='utf-8')
    store = ls.LayoutStore(path)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'replace', lambda *_: (_ for _ in ()).throw(OSError('locked')))
        loaded = store.load()
    assert not loaded.ok
    assert '备份失败' in loaded.warning
    with pytest.raises(OSError, match='备份失败'):
        store.save(loaded.layout)
    assert path.read_text(encoding='utf-8') == payload
    assert not list(tmp_path.glob('.layout-*'))
