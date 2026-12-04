"""Offscreen smoke tests for the PyQt6 interface.

These construct real widgets (no ``exec`` loops) and exercise the wiring that
previously had gaps: gallery selection, zoom, viewer creation, filter defaults
and tag dialogs.
"""

from __future__ import annotations

import os

import pytest

# Must be set before QApplication is created.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from core.catalog import Catalog, PhotoQuery  # noqa: E402
from core.scanner import Scanner  # noqa: E402
from tests.conftest import make_jpeg  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def populated(tmp_path):
    catalog = Catalog(tmp_path / "ui.db")
    lib = catalog.add_library(tmp_path / "photos")
    (tmp_path / "photos").mkdir(parents=True, exist_ok=True)
    make_jpeg(tmp_path / "photos" / "a.jpg", exif_datetime="2020:01:02 03:04:05")
    make_jpeg(tmp_path / "photos" / "b.jpg")
    Scanner(catalog).scan_library(lib)
    yield catalog
    catalog.close()


def test_main_window_smoke(qapp, populated):
    from ui.main_window import MainWindow

    window = MainWindow(populated)
    window._refresh_gallery()
    assert window.gallery.photo_count() == 2
    assert len(window._photos) == 2

    window.gallery.select_photo_id(window._photos[0].id)
    assert window.gallery.selected_photo_id() is not None
    assert window.photo_info.title.text() == "a.jpg"

    # Zoom slider resizes gallery cells; icons stay 4:3.
    window.zoom_slider.setValue(300)
    assert window.gallery.icon_size() == 300
    icon = window.gallery.iconSize()
    assert abs(icon.width() / icon.height() - 4 / 3) < 0.01
    window.zoom_slider.setValue(200)

    window.close()


def test_empty_state_visible_without_photos(qapp, tmp_path):
    from ui.main_window import MainWindow

    catalog = Catalog(tmp_path / "empty.db")
    window = MainWindow(catalog)
    window._refresh_gallery()
    assert window.gallery.isHidden()
    assert not window.empty_label.isHidden()
    window.close()


def test_filter_date_defaults(qapp):
    from ui.filters import FilterPanel

    panel = FilterPanel()
    assert panel.values()["date_from"] is None
    assert panel.values()["date_to"] is None

    panel.enable_from.setChecked(True)
    panel.enable_to.setChecked(True)
    # Enabling "from" must not silently filter to the year 2000.
    assert panel.values()["date_from"] == "1990-01-01"
    assert panel.values()["date_to"] is not None

    panel.reset()
    assert panel.values()["date_from"] is None


def test_viewer_navigation(qapp, populated):
    from ui.viewer import ImageViewer

    photos = populated.search(PhotoQuery())
    viewer = ImageViewer(photos, 0)
    assert viewer.counter.text() == "1 / 2"
    viewer.navigate(1)
    assert viewer.counter.text() == "2 / 2"
    viewer.navigate(1)  # clamp at the end
    assert viewer.counter.text() == "2 / 2"
    viewer.close()


def test_tag_dialogs_construct(qapp, populated):
    from ui.tag_editor import TagAssignDialog, TagManagerDialog

    photo = populated.search(
        PhotoQuery()
    )[0]
    assign = TagAssignDialog(populated, photo)
    assert assign.windowTitle() == "Назначить теги"

    manager = TagManagerDialog(populated)
    assert manager.windowTitle() == "Менеджер тегов"

    assign.close()
    manager.close()


def test_gallery_groups_by_date(qapp, populated):
    from ui.gallery import _group_by_date

    photos = populated.search(PhotoQuery())
    groups = _group_by_date(photos)
    # a.jpg carries a 2020 date, b.jpg is undated -> undated group comes last.
    assert list(groups.keys())[-1] == "Без даты"
    assert sum(len(v) for v in groups.values()) == 2


def test_date_group_label_relative_days(qapp):
    import datetime as dt

    from ui.gallery import _date_group_label

    today = dt.date.today()
    assert _date_group_label(today.isoformat()) == "Сегодня"
    assert _date_group_label((today - dt.timedelta(days=1)).isoformat()) == "Вчера"
    assert _date_group_label(None) == "Без даты"
    assert _date_group_label("not-a-date") == "Без даты"


def test_photo_info_shows_and_clears_geotag(qapp, populated):
    from ui.photo_info import PhotoInfo

    photo = populated.search(PhotoQuery())[0]
    populated.set_photo_location(photo.id, 55.7558, 37.6173)
    panel = PhotoInfo(populated)
    panel.set_photo(populated.get_photo(photo.id))

    assert "55.755800" in panel.geo_coords.text()
    assert "37.617300" in panel.geo_coords.text()
    assert panel.geo_source.text() == "вручную"
    assert panel.geo_edit_btn.text() == "Изменить"
    assert not panel.geo_dms.isHidden()

    panel._on_clear_geo()
    assert panel.geo_coords.text() == "Местоположение не задано"
    assert panel.geo_edit_btn.text() == "Указать"
    assert populated.get_photo(photo.id).latitude is None
    panel.close()


def test_geo_dialog_reads_pasted_link_on_save(qapp):
    from ui.geo_dialog import GeoTagDialog

    dialog = GeoTagDialog()
    dialog.paste_edit.setText("https://www.google.com/maps/@55.7558,37.6173,15z")
    dialog._on_save()
    assert dialog.coordinates() == (55.7558, 37.6173)
    dialog.close()


def test_geo_dialog_does_not_overwrite_fields_while_typing(qapp):
    from ui.geo_dialog import GeoTagDialog

    dialog = GeoTagDialog(55.7, 37.6)
    dialog.paste_edit.setText("55.7558, 3")  # partial input, no focus change yet
    assert dialog.lon_edit.text() == "37.600000"
    dialog.close()


def test_geo_dialog_rejects_unreadable_input(qapp):
    from ui.geo_dialog import GeoTagDialog

    dialog = GeoTagDialog()
    dialog.paste_edit.setText("hello")
    dialog._on_save()
    assert dialog.coordinates() is None
    assert "Не удалось" in dialog.error_label.text()
    dialog.close()


def test_tag_assign_preserves_unchecked_state(qapp, populated):
    from ui.tag_editor import TagAssignDialog

    photo = populated.search(
        PhotoQuery()
    )[0]
    category = populated.list_categories()[0]
    tag_a = populated.create_tag("A", category.id)
    tag_b = populated.create_tag("B", category.id)
    populated.add_tag_to_photo(photo.id, tag_a.id)

    dialog = TagAssignDialog(populated, photo)
    dialog._checks[tag_a.id].setChecked(False)
    # Rebuilding (e.g. after creating a new tag) must not re-check "A".
    dialog._rebuild(preserve=dialog._selected_ids() | {tag_b.id})
    assert dialog._checks[tag_a.id].isChecked() is False
    assert dialog._checks[tag_b.id].isChecked() is True
    dialog.close()


def test_glass_disabled_equals_zero_stylesheet(qapp):
    from ui.theme import DARK_PALETTE, LIGHT_PALETTE, ThemeConfig, build_stylesheet

    off = build_stylesheet(ThemeConfig("dark", False, 100), DARK_PALETTE)
    zero = build_stylesheet(ThemeConfig("dark", True, 0), DARK_PALETTE)
    assert off == zero
    assert "IBM Plex Sans" in off

    dark = build_stylesheet(ThemeConfig("dark", True, 60), DARK_PALETTE)
    light = build_stylesheet(ThemeConfig("light", True, 60), LIGHT_PALETTE)
    assert DARK_PALETTE.accent in dark
    assert LIGHT_PALETTE.accent in light
    assert dark != light


def test_theme_manager_roundtrip(qapp):
    from ui.theme import ThemeConfig, theme_manager

    manager = theme_manager()
    original = manager.config
    try:
        manager.set_config(ThemeConfig("light", True, 40), persist=False)
        assert manager.palette.is_dark is False
        assert abs(manager.config.effective_glass - 0.4) < 1e-9

        manager.set_glass_enabled(False, persist=False)
        assert manager.config.effective_glass == 0.0
        # A disabled effect wins over the intensity slider.
        manager.set_glass_intensity(100, persist=False)
        assert manager.config.effective_glass == 0.0

        manager.set_theme("dark", persist=False)
        assert manager.palette.is_dark is True
    finally:
        manager.set_config(original, persist=False)


def test_filter_panel_has_no_state_section(qapp):
    """The right column only filters date and camera (states live in the tree)."""
    from ui.filters import FilterPanel

    panel = FilterPanel()
    values = panel.values()
    assert set(values) == {"date_from", "date_to", "camera_model"}
    assert not hasattr(panel, "only_missing")
    assert not hasattr(panel, "only_untagged")
    panel.close()


def test_app_icon_is_available_and_themed(qapp):
    from ui.theme import ThemeConfig, app_icon, theme_manager

    manager = theme_manager()
    original = manager.config
    try:
        manager.set_config(ThemeConfig("dark", True, 50), persist=False)
        dark_icon = app_icon()
        assert not dark_icon.isNull()
        assert not dark_icon.pixmap(32, 32).isNull()

        manager.set_config(ThemeConfig("light", True, 50), persist=False)
        light_icon = app_icon()
        assert not light_icon.isNull()
        assert not light_icon.pixmap(32, 32).isNull()
    finally:
        manager.set_config(original, persist=False)
        # Keep the cache consistent with the restored theme for later tests.
        app_icon()


def test_settings_dialog_controls(qapp, monkeypatch):
    from ui.settings_dialog import SettingsDialog
    from ui.theme import ThemeConfig, ThemeManager, theme_manager

    # Never touch the real user settings from the test-suite.
    monkeypatch.setattr(
        ThemeManager, "_save_to_settings", staticmethod(lambda config: None)
    )

    manager = theme_manager()
    original = manager.config
    try:
        manager.set_config(ThemeConfig("dark", True, 50), persist=False)
        dialog = SettingsDialog()
        dialog.show()
        qapp.processEvents()

        assert dialog.glass_switch.isChecked() is True
        dialog._on_theme_picked("light")
        assert manager.config.theme == "light"
        assert dialog.light_card.isChecked() is True

        # Clicking the active card must not leave both cards unchecked.
        dialog.light_card.click()
        assert dialog.light_card.isChecked() is True
        assert dialog.dark_card.isChecked() is False

        dialog._on_glass_toggled(False)
        assert manager.config.glass_enabled is False
        assert dialog.intensity_slider.isEnabled() is False

        # Dragging the slider only previews; the value is applied on idle.
        dialog.intensity_slider.setValue(80)
        assert dialog.intensity_value_label.text() == "Отключён"
        dialog._flush_intensity()
        assert manager.config.glass_intensity == 80
        dialog.close()
    finally:
        manager.set_config(original, persist=False)
def test_about_contains_yandex_terms_link():
    from ui.main_window import about_html

    html = about_html()
    assert 'href="https://yandex.ru/legal/maps_termsofuse"' in html
    assert "Условия использования сервиса Яндекс.Карты" in html


def test_viewer_zoom_slider_and_fullscreen(qapp, populated):
    """The viewer offers a smooth zoom slider and a framed fullscreen mode."""
    from core.catalog import PhotoQuery
    from ui.viewer import ImageViewer, _scale_to_slider

    photos = populated.search(PhotoQuery())
    viewer = ImageViewer(photos, 0)
    viewer.show()
    qapp.processEvents()

    viewer.view.fit_to_window()
    assert 0 < viewer.view.zoom_percent() <= 100

    viewer.zoom_slider.setValue(_scale_to_slider(2.0))
    assert abs(viewer.view.scale_factor() - 2.0) < 0.02

    viewer.view.actual_size()
    assert viewer.view.zoom_percent() == 100

    viewer.view.fit_to_window()
    viewer._toggle_fullscreen()
    qapp.processEvents()
    assert viewer.isFullScreen()
    assert viewer.header.isHidden()
    assert viewer._footer_floating
    assert viewer.footer.parent() is viewer
    assert viewer.view.is_presentation()

    # Painting exercises the matte/frame code path.
    assert not viewer.grab().isNull()
    assert not viewer.footer.grab().isNull()

    viewer._hide_overlay()
    assert viewer.footer.isHidden()
    viewer._show_overlay()
    assert viewer.footer.isHidden() is False

    viewer._toggle_fullscreen()
    qapp.processEvents()
    assert not viewer.isFullScreen()
    assert viewer.header.isHidden() is False
    assert not viewer._footer_floating
    assert viewer.view.is_presentation() is False
    viewer.close()


def test_viewer_escape_leaves_fullscreen_before_closing(qapp, populated):
    from core.catalog import PhotoQuery
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()
    viewer._toggle_fullscreen()
    qapp.processEvents()
    assert viewer.isFullScreen()

    viewer._on_escape()
    assert not viewer.isFullScreen()
    assert viewer.isVisible()
    viewer.close()


def test_menu_structure_library_actions_and_panel_toggles(qapp, populated):
    """The menu bar stays small, legal links live in About, and library actions
    only light up while a library is selected."""
    from ui.main_window import MainWindow
    from ui.theme import ThemeConfig, theme_manager

    window = MainWindow(populated)
    window.show()
    qapp.processEvents()

    titles = [action.text().replace("&", "") for action in window.menuBar().actions()]
    assert titles == ["Файл", "Правка", "Библиотека", "Просмотр", "Теги", "Справка"]

    help_menu = window.menuBar().actions()[-1].menu()
    help_texts = [action.text() for action in help_menu.actions() if action.text()]
    assert not any("Яндекс" in text for text in help_texts)

    assert window._rescan_library_action.isEnabled() is False
    library = populated.list_libraries()[0]
    window._on_library_selected(library.id)
    assert window._rescan_library_action.isEnabled() is True
    window._on_section_selected("all")
    assert window._rescan_library_action.isEnabled() is False

    assert window.right_panel.isHidden() is False
    window._inspector_toggle.trigger()
    assert window.right_panel.isHidden() is True
    window._inspector_toggle.trigger()
    assert window.right_panel.isHidden() is False

    manager = theme_manager()
    original = manager.config
    try:
        manager.set_config(ThemeConfig("light", True, 60), persist=False)
        assert window._light_theme_action.isChecked() is True
        assert window._dark_theme_action.isChecked() is False
        manager.set_config(ThemeConfig("dark", True, 60), persist=False)
        assert window._dark_theme_action.isChecked() is True
    finally:
        manager.set_config(original, persist=False)
    window.close()
