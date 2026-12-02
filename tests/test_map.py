"""Offscreen tests for the map widgets and the geotag editor wiring."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from core.catalog import Catalog, PhotoQuery  # noqa: E402
from core.models import Photo  # noqa: E402
from tests.conftest import make_jpeg  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def map_widget(qapp):
    from ui.map_widget import MapWidget

    widget = MapWidget(tile_loader=None)
    widget.resize(400, 300)
    yield widget
    widget.deleteLater()


def _mouse_event(kind, pos: QPoint, buttons) -> QMouseEvent:
    point = QPointF(pos)
    return QMouseEvent(
        kind,
        point,
        point,
        Qt.MouseButton.LeftButton,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


def test_center_projects_back_to_the_middle(map_widget):
    map_widget.set_center(55.7558, 37.6173, 12)
    latitude, longitude = map_widget.latlon_at(QPoint(200, 150))
    assert latitude == pytest.approx(55.7558, abs=1e-6)
    assert longitude == pytest.approx(37.6173, abs=1e-6)


def test_click_in_pick_mode_emits_coordinates(map_widget):
    map_widget.show()
    map_widget.set_center(55.7558, 37.6173, 12)
    map_widget.begin_pick()
    picked: list[tuple[float, float]] = []
    map_widget.picked.connect(lambda lat, lon: picked.append((lat, lon)))

    QTest.mouseClick(map_widget, Qt.MouseButton.LeftButton, pos=QPoint(200, 150))

    assert picked
    assert picked[-1][0] == pytest.approx(55.7558, abs=1e-4)
    assert picked[-1][1] == pytest.approx(37.6173, abs=1e-4)


def test_dragging_pans_instead_of_picking(map_widget):
    map_widget.set_center(55.75, 37.61, 12)
    map_widget.begin_pick()
    picked: list[tuple[float, float]] = []
    map_widget.picked.connect(lambda lat, lon: picked.append((lat, lon)))
    before = map_widget.center()

    QApplication.sendEvent(
        map_widget,
        _mouse_event(QEvent.Type.MouseButtonPress, QPoint(200, 150), Qt.MouseButton.LeftButton),
    )
    QApplication.sendEvent(
        map_widget,
        _mouse_event(QEvent.Type.MouseMove, QPoint(250, 170), Qt.MouseButton.LeftButton),
    )
    QApplication.sendEvent(
        map_widget,
        _mouse_event(QEvent.Type.MouseButtonRelease, QPoint(250, 170), Qt.MouseButton.NoButton),
    )

    assert picked == []
    assert map_widget.center() != before


def test_click_in_view_mode_emits_empty_click(map_widget):
    map_widget.show()
    map_widget.set_center(55.75, 37.61, 12)
    clicks: list[tuple[float, float]] = []
    map_widget.clicked.connect(lambda lat, lon: clicks.append((lat, lon)))

    QTest.mouseClick(map_widget, Qt.MouseButton.LeftButton, pos=QPoint(200, 150))

    assert len(clicks) == 1


def test_nearby_markers_form_a_cluster(qapp):
    from ui.map_widget import MapWidget

    widget = MapWidget(tile_loader=None)
    widget.resize(400, 300)
    widget.set_center(55.7558, 37.6173, 14)
    photos = [
        Photo(id=1, library_id=1, path="a.jpg", file_name="a.jpg", latitude=55.7558, longitude=37.6173),
        Photo(id=2, library_id=1, path="b.jpg", file_name="b.jpg", latitude=55.7559, longitude=37.6174),
    ]
    widget.set_photos(photos)

    point = widget._project(55.7558, 37.6173)
    # Two photos in one cell are a cluster, so no single photo is under the cursor.
    assert widget.photo_at(point) is None
    widget._ensure_clusters()
    assert sum(cluster.count for cluster in widget._clusters) == len(photos)
    widget.deleteLater()


def test_photo_info_map_editor_saves_location(qapp, catalog: Catalog, tmp_path):
    from ui.photo_info import PhotoInfo

    library = catalog.add_library(tmp_path)
    photo_id = catalog.upsert_photo(library.id, str(make_jpeg(tmp_path / "geo.jpg")))
    panel = PhotoInfo(catalog)
    panel.set_photo(catalog.get_photo(photo_id))

    assert panel.geo_map.marker() is None
    assert panel.geo_edit_btn.text() == "Указать"

    # A click on the mini-map starts editing; saving writes the point.
    panel._on_map_clicked(55.7558, 37.6173)
    assert panel._picking
    panel._on_save_geo()

    photo = catalog.get_photo(photo_id)
    assert photo.latitude == pytest.approx(55.7558)
    assert photo.longitude == pytest.approx(37.6173)
    assert photo.geo_source == "manual"
    assert not panel._picking
    assert "55.755800" in panel.geo_coords.text()
    assert panel.geo_edit_btn.text() == "Изменить"
    panel.close()


def test_photo_info_cancel_keeps_previous_location(qapp, catalog: Catalog, tmp_path):
    from ui.photo_info import PhotoInfo

    library = catalog.add_library(tmp_path)
    photo_id = catalog.upsert_photo(library.id, str(make_jpeg(tmp_path / "geo.jpg")))
    catalog.set_photo_location(photo_id, 55.0, 37.0)
    panel = PhotoInfo(catalog)
    panel.set_photo(catalog.get_photo(photo_id))

    panel._on_edit_geo()
    panel.geo_map.set_draft(59.9, 30.3)
    panel._on_cancel_geo()

    photo = catalog.get_photo(photo_id)
    assert photo.latitude == pytest.approx(55.0)
    assert "55.000000" in panel.geo_coords.text()
    panel.close()


def test_catalog_location_filter(catalog: Catalog, tmp_path):
    library = catalog.add_library(tmp_path)
    located = catalog.upsert_photo(library.id, str(make_jpeg(tmp_path / "a.jpg")))
    catalog.upsert_photo(library.id, str(make_jpeg(tmp_path / "b.jpg")))
    catalog.set_photo_location(located, 55.75, 37.61)

    query = PhotoQuery(has_location=True)
    assert [photo.id for photo in catalog.search(query)] == [located]


def test_map_widget_paints_with_the_shared_loader(qapp):
    """Regression: painting with the real (offline) tile loader must not crash."""
    from ui.map_widget import MapWidget

    widget = MapWidget()
    widget.resize(320, 240)
    widget.set_center(55.7558, 37.6173, 12)
    widget.set_marker(55.7558, 37.6173)
    widget.show()
    qapp.processEvents()
    assert not widget.grab().isNull()
    widget.close()
    widget.deleteLater()


def test_map_view_paints_markers(qapp):
    from ui.map_view import MapView

    view = MapView()
    view.resize(640, 420)
    view.set_photos(
        [
            Photo(id=1, library_id=1, path="a.jpg", file_name="a.jpg", latitude=55.7558, longitude=37.6173),
            Photo(id=2, library_id=1, path="b.jpg", file_name="b.jpg", latitude=55.7500, longitude=37.6100),
        ]
    )
    view.show()
    qapp.processEvents()
    assert view.photo_count() == 2
    assert not view.grab().isNull()
    view.close()
    view.deleteLater()


def test_clicking_a_marker_selects_the_photo(qapp):
    from ui.map_view import MapView

    view = MapView()
    view.resize(640, 420)
    photo = Photo(
        id=7,
        library_id=1,
        path="a.jpg",
        file_name="a.jpg",
        latitude=55.7558,
        longitude=37.6173,
    )
    view.set_photos([photo])
    view.show()
    qapp.processEvents()
    view.map.set_center(photo.latitude, photo.longitude, 15)
    qapp.processEvents()

    selected: list[int] = []
    view.photo_selected.connect(selected.append)
    position = view.map._project(photo.latitude, photo.longitude).toPoint()
    QTest.mouseClick(view.map, Qt.MouseButton.LeftButton, pos=position)

    assert selected == [7]
    view.close()
    view.deleteLater()


def test_tile_loader_offline_never_requests(qapp):
    from ui.tiles import TileLoader

    loader = TileLoader(online=False)
    assert loader.enabled is False
    assert loader.request(4, 8, 5) is None
    assert loader.cached(4, 8, 5) is None


def test_palette_token_parsing():
    from PyQt6.QtGui import QColor

    from ui.map_widget import _qcolor

    assert _qcolor("#3b82f6").getRgb()[:3] == (59, 130, 246)
    parsed = _qcolor("rgba(15, 20, 30, 0.5)")
    assert parsed.getRgb()[:3] == (15, 20, 30)
    assert parsed.alpha() == 128
    assert _qcolor("not-a-colour", "#ffffff") == QColor("#ffffff")


def test_theme_change_after_window_close_is_safe(qapp, tmp_path):
    """A closed window must not keep reacting to theme changes (closed DB)."""
    from core.scanner import Scanner
    from ui.main_window import MainWindow
    from ui.theme import ThemeConfig, theme_manager

    catalog = Catalog(tmp_path / "theme.db")
    library = catalog.add_library(tmp_path / "photos")
    (tmp_path / "photos").mkdir(parents=True, exist_ok=True)
    make_jpeg(tmp_path / "photos" / "a.jpg")
    Scanner(catalog).scan_library(library)

    window = MainWindow(catalog)
    window.show()
    qapp.processEvents()
    window.close()
    qapp.processEvents()
    del window

    manager = theme_manager()
    original = manager.config
    try:
        manager.set_config(ThemeConfig("light", False, 0), persist=False)
        manager.set_config(ThemeConfig("dark", False, 0), persist=False)
    finally:
        manager.set_config(original, persist=False)


def test_geo_dialog_map_click_fills_coordinates(qapp):
    from ui.geo_dialog import GeoTagDialog

    dialog = GeoTagDialog()
    dialog._on_map_picked(55.75, 37.61)
    assert dialog.lat_edit.text() == "55.750000"
    assert dialog.lon_edit.text() == "37.610000"
    dialog._on_save()
    assert dialog.coordinates() == (55.75, 37.61)
    dialog.close()


def test_main_window_map_section(qapp, tmp_path):
    from core.scanner import Scanner
    from ui.main_window import MainWindow

    catalog = Catalog(tmp_path / "map.db")
    library = catalog.add_library(tmp_path / "photos")
    (tmp_path / "photos").mkdir(parents=True, exist_ok=True)
    make_jpeg(tmp_path / "photos" / "located.jpg")
    make_jpeg(tmp_path / "photos" / "plain.jpg")
    Scanner(catalog).scan_library(library)

    located = next(
        photo
        for photo in catalog.search(PhotoQuery())
        if photo.file_name == "located.jpg"
    )
    catalog.set_photo_location(located.id, 55.7558, 37.6173)

    window = MainWindow(catalog)
    window._on_section_selected("map")
    window._refresh_gallery()

    assert window.center_stack.currentWidget() is window.map_view
    assert window.map_view.photo_count() == 1

    window.map_view.photo_selected.emit(located.id)
    assert window.gallery.selected_photo_id() == located.id
    assert window.photo_info.title.text() == "located.jpg"

    window._on_section_selected("all")
    window._refresh_gallery()
    assert window.center_stack.currentIndex() == 0
    window.close()
def test_map_has_visible_open_in_maps_button(qapp):
    from core.tile_providers import YANDEX
    from ui.map_widget import MapWidget
    from ui.tiles import TileLoader

    loader = TileLoader(provider=YANDEX, api_key="test", online=False)
    widget = MapWidget(tile_loader=loader)
    widget.resize(400, 300)
    widget.show()
    qapp.processEvents()

    assert widget.provider.key == "yandex"
    assert widget._open_btn.text() == "Открыть в Картах"
    assert widget._open_btn.isVisible()
    assert widget._open_btn.geometry().top() == 14
    widget.close()
    widget.deleteLater()


def test_map_open_button_opens_external_map(qapp):
    from core.tile_providers import YANDEX
    from ui.map_widget import MapWidget
    from ui.tiles import TileLoader

    loader = TileLoader(provider=YANDEX, api_key="test", online=False)
    widget = MapWidget(tile_loader=loader)
    widget.resize(400, 300)
    widget.set_center(55.7558, 37.6173, 12)
    widget.show()
    qapp.processEvents()

    opened: list[str] = []
    widget._open_url = lambda url: opened.append(url)
    QTest.mouseClick(widget._open_btn, Qt.MouseButton.LeftButton)

    assert opened
    assert opened[0].startswith("https://yandex.ru/maps/?")
    widget.close()
    widget.deleteLater()


def test_map_terms_link_and_logo_are_clickable(qapp):
    from core.tile_providers import YANDEX, YANDEX_TERMS_URL
    from ui.map_widget import MapWidget
    from ui.tiles import TileLoader

    loader = TileLoader(provider=YANDEX, api_key="test", online=False)
    widget = MapWidget(tile_loader=loader)
    widget.resize(400, 300)
    widget.show()
    qapp.processEvents()
    widget.grab()  # force a paint so the clickable rects are populated

    assert not widget._terms_rect.isEmpty()
    assert not widget._logo_rect.isEmpty()
    assert not widget._terms_rect.intersects(widget._attribution_rect)
    assert not widget._terms_rect.intersects(widget._logo_rect)

    opened: list[str] = []
    widget._open_url = lambda url: opened.append(url)

    QTest.mouseClick(
        widget,
        Qt.MouseButton.LeftButton,
        pos=widget._terms_rect.center().toPoint(),
    )
    assert opened == [YANDEX_TERMS_URL]

    QTest.mouseClick(
        widget,
        Qt.MouseButton.LeftButton,
        pos=widget._logo_rect.center().toPoint(),
    )
    assert opened[-1] == "https://yandex.ru/maps"

    widget.close()
    widget.deleteLater()

def test_map_view_badge_does_not_cover_open_button(qapp):
    from ui.map_view import MapView

    view = MapView()
    view.resize(900, 600)
    view.show()
    qapp.processEvents()

    assert view.badge.y() >= view.map.open_button_rect().bottom()
    view.close()
    view.deleteLater()

def test_map_view_min_size_keeps_badge_clear_of_attribution(qapp):
    from ui.map_view import MapView

    view = MapView()
    view.resize(view.map.minimumWidth(), view.map.minimumHeight())
    view.show()
    qapp.processEvents()

    assert not view.badge.geometry().intersects(view.map._terms_rect.toRect())
    assert not view.badge.geometry().intersects(view.map._logo_rect.toRect())
    assert not view.toolbar.isVisible()
    view.close()
    view.deleteLater()
