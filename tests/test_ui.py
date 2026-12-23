"""Offscreen smoke tests for the PyQt6 interface.

These construct real widgets (no ``exec`` loops) and exercise the wiring that
previously had gaps: gallery selection, zoom, viewer creation, filter defaults
and tag dialogs.
"""

from __future__ import annotations

import os
from unittest.mock import Mock

import pytest

# Must be set before QApplication is created.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6")

from PyQt6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QWheelEvent  # noqa: E402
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

    # Ctrl+wheel resizes gallery cells; icons stay 4:3.
    window.gallery.set_icon_size(200)
    wheel = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.ControlModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    window.gallery.wheelEvent(wheel)
    assert window.gallery.icon_size() == 220
    icon = window.gallery.iconSize()
    assert abs(icon.width() / icon.height() - 4 / 3) < 0.01
    window._reset_zoom()
    assert window.gallery.icon_size() == 200

    window.close()


def test_gallery_portrait_thumb_matches_landscape_height(qapp):
    from dataclasses import replace

    from ui.gallery import Gallery, _cell_size

    gallery = Gallery()
    gallery.set_icon_size(200)
    landscape = _cell_size(200)
    portrait = _cell_size(200, portrait=True)
    assert portrait.height() == landscape.height()
    assert abs(portrait.width() / portrait.height() - 3 / 4) <= 1 / 150

    gallery.set_photos([_dummy_photo(),
                        replace(_dummy_photo(), id=2, width=600, height=800)])
    gallery.show()
    qapp.processEvents()
    first = gallery.item(1).sizeHint()
    second = gallery.item(2).sizeHint()
    assert first.height() == second.height()
    assert gallery.item(1).icon().actualSize(landscape).height() == \
        gallery.item(2).icon().actualSize(landscape).height()
    gallery.close()


def _dummy_photo():
    from core.models import Photo

    return Photo(id=1, library_id=1, path="p.jpg", file_name="p.jpg",
                 width=800, height=600)


def test_rescan_scopes_to_displayed_photos(qapp, populated, monkeypatch):
    """With a narrowed view, F5 refreshes only the displayed photos."""
    from ui.main_window import MainWindow

    window = MainWindow(populated)
    window._refresh_gallery()

    started = []
    monkeypatch.setattr(
        window,
        "_run_next_scan",
        lambda: started.append(list(window._scan_queue)),
    )

    # Unfiltered view: a full scan of every library (discovers new files).
    window.rescan_all()
    libraries = populated.list_libraries()
    assert started[-1] == [(lib.id, False, None) for lib in libraries]
    assert "библиотеки" in window.rescan_btn.toolTip().lower()

    # A single library selected: scan just that library (even with others
    # present in the catalogue).
    populated.add_library(populated.get_library(libraries[0].id).path + "_other")
    window._on_library_selected(libraries[0].id)
    window._refresh_gallery()
    window.rescan_all()
    assert started[-1] == [(libraries[0].id, False, None)]
    assert "выбранную библиотеку" in window.rescan_btn.toolTip().lower()

    # Library + search filter narrows the view further: only the listed files.
    photo = window._photos[0]
    window._on_search_changed(photo.file_name)
    window._refresh_gallery()
    window.rescan_all()
    assert started[-1] == [(photo.library_id, False, [photo.path])]
    assert "показанные" in window.rescan_btn.toolTip().lower()
    window._on_search_changed("")
    window._refresh_gallery()

    # Tag selection: only the listed photos are refreshed.
    category = populated.list_categories()[0]
    tag = populated.create_tag("город Ейск", category.id)
    populated.add_tag_to_photo(photo.id, tag.id)
    window._on_tag_selected(tag.id)
    window._refresh_gallery()  # skip the debounce timer
    window.rescan_all()
    assert started[-1] == [(photo.library_id, False, [photo.path])]
    assert "показанные" in window.rescan_btn.toolTip().lower()

    window.close()


def test_main_window_fullscreen_restores_maximized(qapp, populated):
    from ui.main_window import MainWindow

    window = MainWindow(populated)
    window.showMaximized()
    qapp.processEvents()
    assert window.isMaximized()

    window.toggle_fullscreen()
    qapp.processEvents()
    assert window.isFullScreen()

    window.toggle_fullscreen()
    qapp.processEvents()
    assert not window.isFullScreen()
    assert window.isMaximized()

    window.toggle_fullscreen()
    qapp.processEvents()
    window._on_escape()
    qapp.processEvents()
    assert not window.isFullScreen()
    assert window.isMaximized()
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


def test_filter_date_row_fits_without_overlap(qapp):
    from ui.filters import FilterPanel

    panel = FilterPanel()
    panel.resize(320, 190)
    panel.show()
    panel.enable_to.setChecked(True)
    qapp.processEvents()

    for toggle, edit in (
        (panel.enable_from, panel.date_from),
        (panel.enable_to, panel.date_to),
    ):
        assert toggle.width() >= toggle.sizeHint().width()
        assert edit.geometry().left() >= toggle.geometry().right() + 8
        assert edit.width() <= 140
    panel.close()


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


def test_viewer_loads_image_on_show(qapp, populated):
    from PyQt6.QtCore import Qt
    from ui.viewer import ImageViewer

    photos = populated.search(PhotoQuery())
    viewer = ImageViewer(photos, 0)
    assert viewer.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint
    assert viewer.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert not viewer.isModal()
    assert not viewer.view.has_image()

    viewer.show()
    qapp.processEvents()
    assert viewer.isVisible()
    assert viewer.view.has_image()
    viewer.close()


def test_main_window_viewer_opens_independent_windows(qapp, populated):
    from ui.main_window import MainWindow

    window = MainWindow(populated)
    window.show()
    window._refresh_gallery()
    first_id, second_id = window._photos[0].id, window._photos[1].id

    window._open_viewer(first_id)
    qapp.processEvents()
    assert len(window._viewers) == 1
    first = next(iter(window._viewers))
    assert first.isVisible()
    assert not first.isModal()
    assert first.parent() is None
    assert window.isEnabled()
    assert first.title.text() == "a.jpg"

    first.showMinimized()
    qapp.processEvents()
    window._open_viewer(second_id)
    qapp.processEvents()
    assert len(window._viewers) == 2
    second = next(v for v in window._viewers if v is not first)
    assert first.isMinimized()
    assert second.isVisible()
    assert not second.isMinimized()
    assert second.title.text() == "b.jpg"

    first.close()
    assert len(window._viewers) == 1
    assert second.isVisible()
    second.close()
    assert window._viewers == set()
    qapp.processEvents()
    window.close()
    qapp.processEvents()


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


def test_gallery_grid_wraps_same_day_photos_below_header(qapp, populated):
    from dataclasses import replace

    from ui.gallery import Gallery

    photos = populated.search(PhotoQuery())
    dated = [replace(photos[0], id=1000 + index) for index in range(4)]
    gallery = Gallery()
    gallery.resize(700, 500)
    gallery.show()
    gallery.set_icon_size(120)
    gallery.set_photos([*dated, photos[1]])
    qapp.processEvents()

    header = gallery.visualRect(gallery.indexFromItem(gallery.item(0)))
    cells = [
        gallery.visualRect(gallery.indexFromItem(gallery.item(row)))
        for row in range(1, 5)
    ]
    assert header.width() > cells[0].width() * 2
    assert len({cell.y() for cell in cells}) == 1
    assert [cell.x() for cell in cells] == sorted(cell.x() for cell in cells)
    undated = gallery.visualRect(gallery.indexFromItem(gallery.item(gallery.count() - 1)))
    assert undated.y() > cells[0].y()
    gallery.close()


def test_gallery_space_opens_selected_photo(qapp, populated):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    from ui.gallery import Gallery

    photos = populated.search(PhotoQuery())
    gallery = Gallery()
    gallery.show()
    gallery.set_photos(photos)
    qapp.processEvents()

    opened = []
    gallery.photo_activated.connect(opened.append)

    QTest.keyClick(gallery, Qt.Key.Key_Space)
    assert opened == []

    gallery.select_photo_id(photos[0].id)
    gallery.setFocus()
    QTest.keyClick(gallery, Qt.Key.Key_Space)
    assert opened == [photos[0].id]
    gallery.close()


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


def test_photo_info_open_in_button_follows_selection(qapp, populated):
    """The «Открыть в…» button is only active while a photo is selected."""
    from ui.photo_info import PhotoInfo

    panel = PhotoInfo(populated)
    assert not panel.open_in_btn.isEnabled()

    photo = populated.search(PhotoQuery())[0]
    panel.set_photo(photo)
    assert panel.open_in_btn.isEnabled()

    panel.set_photo(None)
    assert not panel.open_in_btn.isEnabled()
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


def test_tag_assign_without_changes_does_not_write(qapp, populated, monkeypatch):
    from ui.tag_editor import TagAssignDialog

    photo = populated.search(PhotoQuery())[0]
    dialog = TagAssignDialog(populated, photo)

    def forbidden(*args):
        raise AssertionError("unchanged tags must not be written")

    monkeypatch.setattr(populated, "set_photo_tags", forbidden)
    assert dialog.changed_tag_ids == set()
    dialog.accept()


def test_assign_updates_only_tags_and_counters(qapp, populated, monkeypatch):
    from ui.main_window import MainWindow

    category = populated.list_categories()[0]
    tag = populated.create_tag("Городской", category.id)
    window = MainWindow(populated)
    photo = window._photos[0]
    window.gallery.select_photo_id(photo.id)
    populated.add_tag_to_photo(photo.id, tag.id)

    class Dialog:
        changed_tag_ids = {tag.id}
        tag_created = Mock()

        def __init__(self, *args):
            pass

        def exec(self):
            return True

    def forbidden(*args, **kwargs):
        raise AssertionError("unrelated UI must not be rebuilt")

    monkeypatch.setattr("ui.tag_editor.TagAssignDialog", Dialog)
    monkeypatch.setattr(window.gallery, "set_photos", forbidden)
    monkeypatch.setattr(window.sidebar, "reload", forbidden)
    monkeypatch.setattr(window.photo_info, "_fill_preview", forbidden)
    window._assign_tags_current()

    assert window.sidebar._tag_items[tag.id].text(1) == "1"
    assert window.sidebar._quick_items["untagged"].text(1) == "1"
    assert [t.id for t in window.photo_info._photo.tags] == [tag.id]
    assert [t.id for t in window._photos_by_id[photo.id].tags] == [tag.id]
    window.close()


def test_assign_refreshes_gallery_for_changed_tag_filter(
    qapp, populated, monkeypatch
):
    from ui.main_window import MainWindow

    category = populated.list_categories()[0]
    tag = populated.create_tag("Городской", category.id)
    photo = populated.search(PhotoQuery())[0]
    populated.add_tag_to_photo(photo.id, tag.id)
    window = MainWindow(populated)
    window._on_tag_selected(tag.id)
    window._refresh_gallery()
    assert window.gallery.photo_count() == 1
    window.gallery.select_photo_id(photo.id)
    populated.remove_tag_from_photo(photo.id, tag.id)
    refreshes = []
    original_refresh = window._refresh_gallery

    def counted_refresh():
        refreshes.append(True)
        original_refresh()

    class Dialog:
        changed_tag_ids = {tag.id}
        tag_created = Mock()

        def __init__(self, *args):
            pass

        def exec(self):
            return True

    monkeypatch.setattr("ui.tag_editor.TagAssignDialog", Dialog)
    monkeypatch.setattr(window, "_refresh_gallery", counted_refresh)
    window._assign_tags_current()

    assert len(refreshes) == 1
    assert window.gallery.photo_count() == 0
    assert window.sidebar._tag_items[tag.id].text(1) == "0"
    window.close()


def test_tag_changes_refresh_untagged_and_search_views(qapp, populated):
    from ui.main_window import MainWindow

    category = populated.list_categories()[0]
    tag = populated.create_tag("Городской", category.id)
    photo = populated.search(PhotoQuery())[0]
    window = MainWindow(populated)
    window._on_section_selected("untagged")
    window._refresh_gallery()
    assert window.gallery.photo_count() == 2
    window.gallery.select_photo_id(photo.id)

    populated.add_tag_to_photo(photo.id, tag.id)
    window.photo_info.refresh_tags()
    window._on_tags_changed({tag.id})
    assert window.gallery.photo_count() == 1
    assert window.sidebar._quick_items["untagged"].text(1) == "1"

    window._on_section_selected("all")
    window._on_search_changed("Городской")
    window._refresh_gallery()
    assert window.gallery.photo_count() == 1
    populated.remove_tag_from_photo(photo.id, tag.id)
    window.photo_info.refresh_tags()
    window._on_tags_changed({tag.id})
    assert window.gallery.photo_count() == 0
    window.close()


def test_deleted_tag_refreshes_its_active_filter(qapp, populated):
    from ui.main_window import MainWindow

    category = populated.list_categories()[0]
    tag = populated.create_tag("Городской", category.id)
    photo = populated.search(PhotoQuery())[0]
    populated.add_tag_to_photo(photo.id, tag.id)
    window = MainWindow(populated)
    window._on_tag_selected(tag.id)
    window._refresh_gallery()
    assert window.gallery.photo_count() == 1

    tag.photo_count = 1
    populated.delete_tag(tag.id)
    window._on_tag_deleted(tag)
    assert window.gallery.photo_count() == 0
    assert tag.id not in window.sidebar._tag_items
    window.close()


def test_tag_manager_create_and_delete_update_only_affected_rows(
    qapp, populated, monkeypatch
):
    from PyQt6.QtWidgets import QMessageBox

    from ui.main_window import MainWindow
    from ui.tag_editor import TagManagerDialog

    window = MainWindow(populated)
    photo = window._photos[0]
    window.gallery.select_photo_id(photo.id)
    manager = TagManagerDialog(populated)
    category = populated.list_categories()[0]
    manager._select(("category", category.id))
    manager.tag_created.connect(window.sidebar.upsert_tag)
    manager.tag_deleted.connect(window._on_tag_deleted)

    def forbidden(*args, **kwargs):
        raise AssertionError("main window must not be rebuilt")

    monkeypatch.setattr(window.gallery, "set_photos", forbidden)
    monkeypatch.setattr(window.sidebar, "reload", forbidden)
    monkeypatch.setattr(window.photo_info, "_fill_preview", forbidden)
    monkeypatch.setattr(
        "ui.tag_editor.QInputDialog.getText",
        lambda *args, **kwargs: ("Городской", True),
    )
    manager._add_tag()
    tag = next(t for t in populated.list_tags() if t.name == "Городской")
    assert window.sidebar._tag_items[tag.id].text(0) == "Городской"
    assert window.sidebar._tag_root.text(1) == "1"

    populated.add_tag_to_photo(photo.id, tag.id)
    window.photo_info.refresh_tags()
    window.sidebar.update_tag_counts({tag.id})
    manager._select(("tag", tag.id))
    monkeypatch.setattr(
        "ui.tag_editor.QMessageBox.question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    manager._delete()

    assert tag.id not in window.sidebar._tag_items
    assert window.sidebar._tag_root.text(1) == "0"
    assert window.sidebar._quick_items["untagged"].text(1) == "2"
    assert window.photo_info._photo.tags == []
    manager.close()
    window.close()


def test_tag_manager_close_without_changes_does_not_refresh(
    qapp, populated, monkeypatch
):
    from ui.main_window import MainWindow
    from ui.tag_editor import TagManagerDialog

    window = MainWindow(populated)
    dialog = TagManagerDialog(populated)

    def forbidden(*args, **kwargs):
        raise AssertionError("unchanged manager must not refresh main window")

    monkeypatch.setattr("ui.main_window.TagManagerDialog", lambda *args: dialog)
    monkeypatch.setattr(dialog, "exec", lambda: False)
    monkeypatch.setattr(window.sidebar, "reload", forbidden)
    monkeypatch.setattr(window, "_refresh_gallery", forbidden)
    window.open_tag_manager()
    dialog.close()
    window.close()


def test_neutral_palette_and_primary_button_hover(qapp):
    from ui.theme import DARK_PALETTE, LIGHT_PALETTE, ThemeConfig, build_stylesheet

    assert (DARK_PALETTE.window_bg, DARK_PALETTE.sidebar_bg) == ("#212121", "#2d2d2d")
    assert (DARK_PALETTE.card_bg, DARK_PALETTE.border) == ("#373737", "#474747")
    assert (DARK_PALETTE.text, DARK_PALETTE.text_secondary) == ("#e9e9e9", "#969696")
    assert DARK_PALETTE.disabled_text == "#787878"
    assert (LIGHT_PALETTE.window_bg, LIGHT_PALETTE.sidebar_bg) == ("#F3F4F5", "#FFFFFF")
    assert (LIGHT_PALETTE.card_bg, LIGHT_PALETTE.border) == ("#EBEDF0", "#dcdee2")
    assert (LIGHT_PALETTE.text, LIGHT_PALETTE.text_secondary) == ("#242424", "#747474")
    assert LIGHT_PALETTE.disabled_text == "#A0A0A0"
    assert DARK_PALETTE.accent == LIGHT_PALETTE.accent == "#3478D4"
    assert DARK_PALETTE.selection == LIGHT_PALETTE.selection == "#4d84c7"

    dark = build_stylesheet(ThemeConfig("dark"), DARK_PALETTE)
    light = build_stylesheet(ThemeConfig("light"), LIGHT_PALETTE)
    assert "IBM Plex Sans" in dark
    assert dark != light
    hover = dark.split("QPushButton#Primary:hover {", 1)[1].split("}", 1)[0]
    assert "background: transparent" in hover
    assert f"border: 2px solid {DARK_PALETTE.selection}" in hover
    assert f"color: {DARK_PALETTE.selection}" in hover


def test_theme_manager_roundtrip(qapp):
    from ui.theme import ThemeConfig, theme_manager

    manager = theme_manager()
    original = manager.config
    try:
        manager.set_config(ThemeConfig("light"), persist=False)
        assert manager.palette.is_dark is False

        manager.set_theme("dark", persist=False)
        assert manager.palette.is_dark is True
    finally:
        manager.set_config(original, persist=False)


def test_floating_surface_shadow_follows_theme(qapp):
    from PyQt6.QtWidgets import QGraphicsDropShadowEffect

    from ui.glass import GlassSurface
    from ui.theme import ThemeConfig, theme_manager

    manager = theme_manager()
    original = manager.config
    panel = GlassSurface()
    panel.set_corner_radius(12)
    try:
        manager.set_config(ThemeConfig("dark"), persist=False)
        shadow = panel.graphicsEffect()
        assert isinstance(shadow, QGraphicsDropShadowEffect)
        assert shadow.color().redF() == pytest.approx(0.0)
        assert shadow.color().alpha() == manager.palette.shadow_alpha

        manager.set_config(ThemeConfig("light"), persist=False)
        assert panel.graphicsEffect() is shadow
        assert shadow.color().redF() == pytest.approx(36 / 255)
        assert shadow.color().alpha() == manager.palette.shadow_alpha

        panel.set_corner_radius(0)
        assert panel.graphicsEffect() is None
    finally:
        manager.set_config(original, persist=False)
        panel.close()


def test_fade_transition_restores_widget_rendering(qapp, monkeypatch):
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QGraphicsOpacityEffect, QWidget

    from ui import glass
    from ui.theme import TRANSITION_MS

    monkeypatch.setattr(glass, "_is_offscreen", lambda: False)
    panel = QWidget()
    transition = glass.FadeTransition(panel)
    transition.start(panel)
    assert isinstance(panel.graphicsEffect(), QGraphicsOpacityEffect)
    transition.start(panel)
    QTest.qWait(TRANSITION_MS + 60)
    assert panel.graphicsEffect() is None
    panel.close()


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
        manager.set_config(ThemeConfig("dark"), persist=False)
        dark_icon = app_icon()
        assert not dark_icon.isNull()
        assert not dark_icon.pixmap(32, 32).isNull()

        manager.set_config(ThemeConfig("light"), persist=False)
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
        manager.set_config(ThemeConfig("dark"), persist=False)
        dialog = SettingsDialog()
        dialog.show()
        qapp.processEvents()

        dialog._on_theme_picked("light")
        assert manager.config.theme == "light"
        assert dialog.light_card.isChecked() is True

        # Clicking the active card must not leave both cards unchecked.
        dialog.light_card.click()
        assert dialog.light_card.isChecked() is True
        assert dialog.dark_card.isChecked() is False

        dialog.close()
    finally:
        manager.set_config(original, persist=False)
def test_about_contains_yandex_terms_link():
    from ui.main_window import about_html

    html = about_html()
    assert 'href="https://yandex.ru/legal/maps_termsofuse"' in html
    assert "Условия использования сервиса Яндекс.Карты" in html


def test_viewer_zoom_slider_and_fullscreen(qapp, populated):
    """The viewer offers a smooth zoom slider and fullscreen presentation."""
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
    fullscreen_photo = viewer.view.visible_photo_rect()
    assert fullscreen_photo.width() < viewer.view.viewport().width()
    assert fullscreen_photo.height() < viewer.view.viewport().height()

    # Painting exercises the fullscreen matte code path.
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


def test_viewer_photo_fills_window_with_floating_chrome(qapp, populated):
    """Edge-to-edge photo: zero layout margins, the view covers the whole
    window and translucent overlays float on top of the photo."""
    from ui.theme import theme_manager
    from ui.viewer import ImageViewer, _OverlaySurface

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()

    for surface in (viewer.header, viewer.footer, viewer.carousel):
        assert isinstance(surface, _OverlaySurface)
        alpha = surface._fill_color(theme_manager().palette).alpha()
        assert 0 < alpha < 255, "viewer chrome must be translucent"

    # The photo is laid out with no fields at the edges at all.
    margins = viewer._root_layout.contentsMargins()
    assert (
        margins.left(),
        margins.top(),
        margins.right(),
        margins.bottom(),
    ) == (0, 0, 0, 0)
    assert viewer.view.geometry() == viewer.rect()

    # Overlays are centred pills/capsules hovering over the photo.
    assert viewer.header.y() == 14
    assert abs(
        viewer.header.x() + viewer.header.width() / 2 - viewer.width() / 2
    ) <= 2
    _, footer_h = viewer._footer_metrics()
    assert viewer.footer.y() == viewer.height() - footer_h - 16
    assert abs(
        viewer.footer.x() + viewer.footer.width() / 2 - viewer.width() / 2
    ) <= 2
    assert viewer.footer.width() < viewer.width(), "footer is a capsule"

    # The filmstrip sits just above the footer; everything floats over the view.
    assert viewer.carousel.y() + viewer.carousel.height() + 10 == viewer.footer.y()
    view_rect = viewer.view.geometry()
    assert viewer.header.geometry().intersects(view_rect)
    assert viewer.footer.geometry().intersects(view_rect)
    assert viewer.carousel.geometry().intersects(view_rect)

    # The ordinary window tracks the photo's display ratio, so Fit has no
    # letterbox bars.  Resizing the window and rotating the photo keep that
    # edge-to-edge invariant.
    aspect = viewer.view.image_aspect()
    assert aspect is not None
    assert abs(viewer.width() / viewer.height() - aspect) < 0.005
    fitted = viewer.view.visible_photo_rect()
    assert abs(fitted.width() - viewer.view.viewport().width()) <= 2
    assert abs(fitted.height() - viewer.view.viewport().height()) <= 2

    viewer.resize(viewer.width() + 120, viewer.height())
    qapp.processEvents()
    assert abs(viewer.width() / viewer.height() - aspect) < 0.01
    fitted = viewer.view.visible_photo_rect()
    assert abs(fitted.width() - viewer.view.viewport().width()) <= 2
    assert abs(fitted.height() - viewer.view.viewport().height()) <= 2

    viewer.rotate_right()
    qapp.processEvents()
    rotated_aspect = viewer.view.image_aspect()
    assert rotated_aspect is not None
    assert abs(viewer.width() / viewer.height() - rotated_aspect) < 0.01
    fitted = viewer.view.visible_photo_rect()
    assert abs(fitted.width() - viewer.view.viewport().width()) <= 2
    assert abs(fitted.height() - viewer.view.viewport().height()) <= 2
    viewer.close()


def test_viewer_initial_window_matches_portrait_photo(qapp, populated, monkeypatch):
    """A portrait image opens in a portrait, edge-to-edge window even if the
    last saved viewer dimensions were landscape."""
    from PyQt6.QtGui import QPixmap
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    portrait = QPixmap(480, 720)
    portrait.fill()
    monkeypatch.setattr(viewer, "_load_pixmap", lambda _photo: portrait)
    viewer.show()
    qapp.processEvents()

    aspect = viewer.view.image_aspect()
    assert aspect is not None and abs(aspect - 2 / 3) < 0.001
    assert abs(viewer.width() / viewer.height() - aspect) < 0.005
    fitted = viewer.view.visible_photo_rect()
    assert abs(fitted.width() - viewer.view.viewport().width()) <= 2
    assert abs(fitted.height() - viewer.view.viewport().height()) <= 2
    viewer.close()


def test_viewer_edge_arrows_navigate(qapp, populated):
    """Semi-transparent arrows appear near the photo edges and navigate."""
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 1)
    viewer.show()
    qapp.processEvents()
    viewport = viewer.view.viewport()

    QTest.mouseMove(viewport, pos=QPoint(viewport.width() // 2, viewport.height() // 2))
    qapp.processEvents()
    assert not viewer.prev_btn.isVisible()
    assert not viewer.next_btn.isVisible()

    QTest.mouseMove(viewport, pos=QPoint(6, viewport.height() // 2))
    qapp.processEvents()
    assert viewer.prev_btn.isVisible()
    assert not viewer.next_btn.isVisible()
    # Arrows stay inside the photo area.
    assert viewer.prev_btn.x() >= 0
    assert viewer.prev_btn.x() + viewer.prev_btn.width() <= viewport.width()

    QTest.mouseMove(viewport, pos=QPoint(viewport.width() - 6, viewport.height() // 2))
    qapp.processEvents()
    # We are at the last photo (index 1 of 2): the next arrow stays hidden.
    assert not viewer.next_btn.isVisible()

    # Clicking an arrow navigates; the arrow disappears at the first photo.
    QTest.mouseMove(viewport, pos=QPoint(6, viewport.height() // 2))
    qapp.processEvents()
    QTest.mouseClick(viewer.prev_btn, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert viewer.counter.text() == "1 / 2"
    QTest.mouseMove(viewport, pos=QPoint(6, viewport.height() // 2))
    qapp.processEvents()
    assert not viewer.prev_btn.isVisible()

    # From the first photo the right arrow appears and navigates forward.
    QTest.mouseMove(viewport, pos=QPoint(viewport.width() - 6, viewport.height() // 2))
    qapp.processEvents()
    assert viewer.next_btn.isVisible()
    QTest.mouseClick(viewer.next_btn, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert viewer.counter.text() == "2 / 2"
    viewer.close()


def test_viewer_title_pill_moves_and_maximizes_frameless_window(qapp, populated):
    """The native Windows title bar is removed; the title pill remains usable
    for moving/maximizing the borderless viewer."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()
    assert viewer.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert not viewer.isFullScreen()

    # A double-click on the draggable title area toggles a screen-fitted,
    # aspect-locked window size (not native square maximize).
    QTest.mouseDClick(
        viewer.title,
        Qt.MouseButton.LeftButton,
        pos=viewer.title.rect().center(),
    )
    qapp.processEvents()
    assert viewer._maximized_to_screen
    assert not viewer.isMaximized()
    QTest.mouseDClick(
        viewer.title,
        Qt.MouseButton.LeftButton,
        pos=viewer.title.rect().center(),
    )
    qapp.processEvents()
    assert not viewer._maximized_to_screen
    assert not viewer.isMaximized()

    # Window edges advertise native resize cursors without adding a visible
    # frame or changing the edge-to-edge layout.
    from PyQt6.QtCore import QPoint
    edges = viewer._resize_edges_at(viewer.mapToGlobal(QPoint(1, 1)))
    assert edges == (Qt.Edge.LeftEdge | Qt.Edge.TopEdge)
    viewer.close()


def test_viewer_window_tracks_photo_dimensions(qapp, populated, monkeypatch):
    """Opening/navigating photos sizes the window to the current image."""
    from PyQt6.QtGui import QPixmap
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    restore_size = viewer._restore_size
    restored_for = []

    def track_restore(portrait=False, aspect=None, image_size=None):
        restored_for.append((portrait, image_size))
        restore_size(
            portrait=portrait, aspect=aspect, image_size=image_size
        )

    def load_with_different_dimensions(photo):
        size = (800, 600) if photo.file_name == "a.jpg" else (500, 1000)
        pixmap = QPixmap(*size)
        pixmap.fill()
        return pixmap

    viewer._restore_size = track_restore
    monkeypatch.setattr(viewer, "_load_pixmap", load_with_different_dimensions)
    viewer.show()
    qapp.processEvents()
    assert len(restored_for) == 1
    first_size = viewer.size()
    assert abs(first_size.width() / first_size.height() - 4 / 3) < 0.01

    viewer.navigate(1)
    qapp.processEvents()

    assert len(restored_for) == 2
    assert viewer.size() != first_size
    assert abs(viewer.width() / viewer.height() - 0.5) < 0.01
    viewer.close()


def test_viewer_rotation_per_photo(qapp, populated):
    """Photos rotate in 90° steps; the angle is remembered per photo."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()
    assert viewer.view.rotation() == 0

    viewer.rotate_right()
    assert viewer.view.rotation() == 90
    QTest.keyClick(viewer, Qt.Key.Key_R, Qt.KeyboardModifier.ShiftModifier)
    assert viewer.view.rotation() == 0
    QTest.keyClick(viewer, Qt.Key.Key_R)
    assert viewer.view.rotation() == 90

    # Rotation does not leak to the neighbour photo and is restored on return.
    viewer.navigate(1)
    qapp.processEvents()
    assert viewer.view.rotation() == 0
    viewer.navigate(-1)
    qapp.processEvents()
    assert viewer.view.rotation() == 90

    # A full turn normalises back to 0.
    viewer.rotate_right()
    viewer.rotate_right()
    viewer.rotate_right()
    assert viewer.view.rotation() == 0
    viewer.close()


def test_viewer_carousel_toggle_and_select(qapp, populated):
    """The bottom filmstrip is toggleable (persisted) and navigates by click."""
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()
    # Start from a known state: the persisted QSettings value may have been
    # flipped by an earlier viewer (in this or a previous test run).
    viewer.set_carousel_visible(True)
    qapp.processEvents()
    try:
        assert viewer.carousel.isVisible()

        viewer.toggle_carousel()
        qapp.processEvents()
        assert not viewer.carousel.isVisible()
        assert not viewer.is_carousel_visible()

        viewer.toggle_carousel()
        qapp.processEvents()
        assert viewer.carousel.isVisible()
        assert viewer.is_carousel_visible()

        x = viewer.carousel._content_origin_x() + viewer.carousel._centers[1]
        QTest.mouseClick(
            viewer.carousel,
            Qt.MouseButton.LeftButton,
            pos=QPoint(int(x), viewer.carousel.height() // 2),
        )
        qapp.processEvents()
        assert viewer.counter.text() == "2 / 2"
        assert viewer.carousel.current_index() == 1
    finally:
        viewer.set_carousel_visible(True)
    viewer.close()


def test_viewer_zoom_anchored_precisely(qapp, populated):
    """Slider zoom keeps the view centre; cursor zoom keeps the point under the
    cursor exactly stationary (sub-pixel, like Quick Look)."""
    from PyQt6.QtCore import QPointF
    from ui.viewer import ImageViewer, _scale_to_slider

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()
    viewer.view.fit_to_window()
    assert 0 < viewer.view.zoom_percent() <= 100
    window_geometry = viewer.geometry()

    center = QPointF(viewer.view.viewport().rect().center())
    before = viewer.view._map_to_scene_exact(center)
    viewer.zoom_slider.setValue(_scale_to_slider(2.0))
    qapp.processEvents()
    assert abs(viewer.view.scale_factor() - 2.0) < 0.02
    assert viewer.geometry() == window_geometry, "zoom must not move/resize the window"
    assert viewer.view._mipmap_timer.isActive(), "mipmap work is deferred during zoom"
    after = viewer.view._map_to_scene_exact(center)
    assert (before - after).manhattanLength() < 0.05

    cursor_point = QPointF(120.0, 160.0)
    scene_point = viewer.view._map_to_scene_exact(cursor_point)
    viewer.view.zoom_at(1.25, cursor_point)
    assert (
        scene_point - viewer.view._map_to_scene_exact(cursor_point)
    ).manhattanLength() < 0.05
    viewer.view.zoom_at(0.8, cursor_point)
    assert (
        scene_point - viewer.view._map_to_scene_exact(cursor_point)
    ).manhattanLength() < 0.05
    assert viewer.geometry() == window_geometry

    viewer.view.actual_size()
    assert viewer.view.zoom_percent() == 100
    viewer.close()


def test_viewer_photo_drag_moves_window_when_not_pannable(qapp, populated):
    """At Fit/native-or-smaller scale, dragging the photo moves its borderless
    window. When zoomed in enough to pan, photo dragging stays with the image."""
    from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtTest import QTest
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()
    viewport = viewer.view.viewport()

    def drag_photo(start, delta):
        origin = viewport.mapToGlobal(start)
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        qapp.processEvents()
        target = origin + delta
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(viewport.mapFromGlobal(target)),
            QPointF(target),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        qapp.sendEvent(viewport, move)
        qapp.processEvents()
        QTest.mouseRelease(
            viewport,
            Qt.MouseButton.LeftButton,
            pos=viewport.mapFromGlobal(target),
        )
        qapp.processEvents()

    assert not viewer.view._is_pannable()
    before = viewer.frameGeometry().topLeft()
    drag_photo(QPoint(viewport.width() // 2, viewport.height() // 2), QPoint(48, 32))
    after = viewer.frameGeometry().topLeft()
    assert after != before
    assert abs(after.x() - before.x() - 48) <= 2
    assert abs(after.y() - before.y() - 32) <= 2

    # Smaller than Fit still moves the window instead of dragging an empty view.
    viewer.view.zoom_by(0.7)
    assert not viewer.view._is_pannable()
    before = viewer.frameGeometry().topLeft()
    drag_photo(QPoint(viewport.width() // 2, viewport.height() // 2), QPoint(-36, 24))
    after = viewer.frameGeometry().topLeft()
    assert abs(after.x() - before.x() + 36) <= 2
    assert abs(after.y() - before.y() - 24) <= 2

    # Once zoomed in beyond the viewport, dragging pans the photo and leaves
    # the outer window in place.
    viewer.view.zoom_to(2.0)
    assert viewer.view._is_pannable()
    before = viewer.frameGeometry()
    drag_photo(QPoint(viewport.width() // 2, viewport.height() // 2), QPoint(28, 18))
    assert viewer.frameGeometry() == before
    viewer.close()


def test_viewer_mouse_resize_preserves_aspect_without_correction_jump(
    qapp, populated
):
    """Dragging a frameless edge resizes in one aspect-locked operation;
    resizeEvent does not need to snap the window back afterward."""
    from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtTest import QTest
    from ui.viewer import ImageViewer

    viewer = ImageViewer(populated.search(PhotoQuery()), 0)
    viewer.show()
    qapp.processEvents()
    viewport = viewer.view.viewport()
    aspect = viewer.view.image_aspect()
    assert aspect is not None

    def drag_edge(start_local, delta):
        start_global = viewport.mapToGlobal(start_local)
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start_local)
        qapp.processEvents()
        target_global = start_global + delta
        target_local = viewport.mapFromGlobal(target_global)
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(target_local),
            QPointF(target_global),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        qapp.sendEvent(viewport, move)
        qapp.processEvents()
        QTest.mouseRelease(
            viewport,
            Qt.MouseButton.LeftButton,
            pos=viewport.mapFromGlobal(target_global),
        )
        qapp.processEvents()

    before = viewer.geometry()
    drag_edge(QPoint(viewport.width() - 2, viewport.height() // 2), QPoint(40, 0))
    after = viewer.geometry()
    assert after.width() > before.width()
    assert abs(after.width() / after.height() - aspect) < 0.01
    # The opposite (left) edge remains anchored when resizing from the right.
    assert after.left() == before.left()
    fitted = viewer.view.visible_photo_rect()
    assert abs(fitted.width() - viewport.width()) <= 2
    assert abs(fitted.height() - viewport.height()) <= 2

    before = viewer.geometry()
    drag_edge(QPoint(viewport.width() // 2, 2), QPoint(0, -20))
    after = viewer.geometry()
    assert after.height() > before.height()
    assert abs(after.width() / after.height() - aspect) < 0.01
    assert abs(after.center().x() - before.center().x()) <= 4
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
    assert titles == ["Файл", "Правка", "Библиотека", "Просмотр", "Управление", "Справка"]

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
        manager.set_config(ThemeConfig("light"), persist=False)
        assert window._light_theme_action.isChecked() is True
        assert window._dark_theme_action.isChecked() is False
        manager.set_config(ThemeConfig("dark"), persist=False)
        assert window._dark_theme_action.isChecked() is True
    finally:
        manager.set_config(original, persist=False)
    window.close()
