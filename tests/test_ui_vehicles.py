"""Offscreen tests for the vehicle UI: sidebar, dialogs, photo panel."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6")

from PyQt6.QtCore import Qt  # noqa: E402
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
    catalog = Catalog(tmp_path / "ui_vehicles.db")
    lib = catalog.add_library(tmp_path / "photos")
    (tmp_path / "photos").mkdir(parents=True, exist_ok=True)
    make_jpeg(tmp_path / "photos" / "a.jpg", exif_datetime="2020:01:02 03:04:05")
    make_jpeg(tmp_path / "photos" / "b.jpg")
    Scanner(catalog).scan_library(lib)
    yield catalog
    catalog.close()


def test_vehicle_card_dialog_creates_model_depot_and_history(qapp, populated):
    from ui.vehicle_editor import VehicleCardDialog

    dialog = VehicleCardDialog(populated)
    dialog.fleet_number.setText("1234")
    dialog.model_combo.setEditText("Tatra T3")
    dialog.depot_combo.setEditText("Парк №1")
    dialog.city.setText("Москва")
    dialog.new_number.setText("0314")
    dialog.new_from.setText("2001")
    dialog.new_to.setText("2010")
    dialog._on_add_number()
    dialog.accept()

    vehicle = dialog.vehicle
    assert vehicle is not None
    saved = populated.get_vehicle(vehicle.id)
    assert saved.fleet_number == "1234"
    assert saved.model_name == "Tatra T3"
    assert saved.depot_name == "Парк №1"
    assert saved.city == "Москва"
    model = populated.get_vehicle_model(saved.model_id)
    assert model.vehicle_type == "other"
    assert not hasattr(dialog, "vin")
    assert not hasattr(dialog, "year_built")
    assert not hasattr(dialog, "year_withdrawn")
    assert not hasattr(dialog, "status_combo")
    assert not hasattr(dialog, "type_combo")

    numbers = populated.list_vehicle_numbers(vehicle.id)
    assert [(n.fleet_number, n.valid_from, n.valid_to) for n in numbers] == [
        ("0314", "2001", "2010")
    ]

    # Removing a historic number in the editor deletes it on save.
    edit = VehicleCardDialog(populated, saved)
    edit.numbers_list.setCurrentRow(0)
    edit._on_remove_number()
    edit.accept()
    assert populated.list_vehicle_numbers(vehicle.id) == []


def test_depot_manager_dialog_edits_and_creates_depots(qapp, populated):
    from ui.vehicle_editor import DepotManagerDialog

    depot = populated.create_depot("Парк №1", city="Москва", group_name="Мосгортранс")
    vehicle = populated.create_vehicle("1234", depot_id=depot.id)

    dialog = DepotManagerDialog(populated)
    assert dialog.list.count() == 1
    dialog.list.setCurrentRow(0)
    dialog.name_edit.setText("Парк №5")
    dialog.city_edit.setText("Санкт-Петербург")
    dialog._on_save()

    assert populated.get_depot(depot.id).name == "Парк №5"
    assert populated.get_vehicle(vehicle.id).depot_name == "Парк №5"
    assert dialog.changed is True

    dialog._on_new()
    dialog.name_edit.setText("Трамвайный парк")
    dialog.city_edit.setText("Казань")
    dialog._on_save()
    assert dialog.list.count() == 2
    assert {d.name for d in populated.list_depots()} == {"Парк №5", "Трамвайный парк"}
    dialog.close()


def test_vehicle_assign_dialog_links_and_preserves_roles(qapp, populated):
    from core.catalog import PhotoQuery
    from ui.vehicle_editor import VehicleAssignDialog

    model = populated.create_vehicle_model("Tatra T3", "tram")
    tram = populated.create_vehicle("1234", model_id=model.id)
    bus = populated.create_vehicle("2002")
    photo = populated.search(PhotoQuery())[0]
    populated.add_vehicle_to_photo(photo.id, tram.id)  # role defaults to "tram"

    dialog = VehicleAssignDialog(populated, photo)
    assert dialog._checks[tram.id].isChecked()

    dialog.search.setText("2002")
    assert dialog._checks[tram.id].isHidden()
    assert not dialog._checks[bus.id].isHidden()
    dialog._select_visible()
    assert dialog._checks[bus.id].isChecked()
    dialog.search.clear()
    dialog._checks[tram.id].setChecked(True)
    assert dialog.changed_vehicle_ids == {bus.id}
    dialog.accept()

    linked = {v.id: v.photo_role for v in populated.get_photo_vehicles(photo.id)}
    assert linked == {tram.id: "tram", bus.id: "other"}


def test_main_window_vehicle_selection_filters_gallery(qapp, populated):
    from core.catalog import PhotoQuery
    from ui.main_window import MainWindow

    vehicle = populated.create_vehicle("1234", city="Москва")
    photo = populated.search(PhotoQuery())[0]
    populated.add_vehicle_to_photo(photo.id, vehicle.id)

    window = MainWindow(populated)
    window._refresh_gallery()
    assert window.gallery.photo_count() == 2

    window._on_vehicle_selected(vehicle.id)
    window._refresh_gallery()
    assert window.gallery.photo_count() == 1
    assert window._photos[0].id == photo.id

    window._on_section_selected("all")
    window._refresh_gallery()
    assert window.gallery.photo_count() == 2
    window.close()


def test_assign_updates_only_vehicles_and_counters(qapp, populated, monkeypatch):
    from ui.main_window import MainWindow

    vehicle = populated.create_vehicle("1234")
    photo = populated.search(PhotoQuery())[0]
    window = MainWindow(populated)
    window.gallery.select_photo_id(photo.id)
    populated.add_vehicle_to_photo(photo.id, vehicle.id)
    assert window.sidebar._vehicle_items[vehicle.id].text(1) == "0"

    class Dialog:
        changed_vehicle_ids = {vehicle.id}

        def __init__(self, *args):
            pass

        def exec(self):
            return True

    def forbidden(*args, **kwargs):
        raise AssertionError("unrelated UI must not be rebuilt")

    monkeypatch.setattr("ui.main_window.VehicleAssignDialog", Dialog)
    monkeypatch.setattr(window.gallery, "set_photos", forbidden)
    monkeypatch.setattr(window.sidebar, "reload", forbidden)
    monkeypatch.setattr(window.photo_info, "_fill_preview", forbidden)
    window._assign_vehicles_current()

    assert window.sidebar._vehicle_items[vehicle.id].text(1) == "1"
    assert [v.id for v in populated.get_photo_vehicles(photo.id)] == [vehicle.id]
    assert window.photo_info.vehicles_layout.count() == 1
    window.close()


def test_add_vehicle_inserts_only_new_sidebar_item(qapp, populated, monkeypatch):
    from ui.main_window import MainWindow

    window = MainWindow(populated)
    first = populated.create_vehicle("2002", city="Москва")
    second = populated.create_vehicle("1001", city="Москва")

    class Dialog:
        vehicle = first

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return True

    def forbidden(*args, **kwargs):
        raise AssertionError("unrelated UI must not be rebuilt")

    monkeypatch.setattr("ui.main_window.VehicleCardDialog", Dialog)
    monkeypatch.setattr(window.sidebar, "reload", forbidden)
    monkeypatch.setattr(window.gallery, "set_photos", forbidden)
    monkeypatch.setattr(window.photo_info, "_fill_preview", forbidden)
    window.add_vehicle_card()
    window.sidebar.upsert_vehicle(second)

    assert window.sidebar._vehicle_items[first.id].text(0) == "№ 2002"
    group = window.sidebar._vehicle_groups["Москва"]
    assert [group.child(i).text(0) for i in range(group.childCount())] == [
        "№ 1001",
        "№ 2002",
    ]
    assert window.sidebar._vehicle_root.text(1) == "2"
    assert window.sidebar._current_payload() == ("section", "all")
    window.close()


def test_assign_new_vehicle_reloads_only_sidebar_structure(
    qapp, populated, monkeypatch
):
    from ui.main_window import MainWindow

    photo = populated.search(PhotoQuery())[0]
    window = MainWindow(populated)
    window.gallery.select_photo_id(photo.id)
    vehicle = populated.create_vehicle("2002")
    populated.add_vehicle_to_photo(photo.id, vehicle.id)
    reloads = []
    original_reload = window.sidebar.reload

    def counted_reload(*args, **kwargs):
        reloads.append(True)
        return original_reload(*args, **kwargs)

    class Dialog:
        changed_vehicle_ids = {vehicle.id}

        def __init__(self, *args):
            pass

        def exec(self):
            return True

    monkeypatch.setattr("ui.main_window.VehicleAssignDialog", Dialog)
    monkeypatch.setattr(window.sidebar, "reload", counted_reload)
    monkeypatch.setattr(
        window.gallery,
        "set_photos",
        lambda *args: (_ for _ in ()).throw(AssertionError("gallery rebuilt")),
    )
    window._assign_vehicles_current()

    assert len(reloads) == 1
    assert window.sidebar._vehicle_items[vehicle.id].text(1) == "1"
    window.close()


def test_assign_refreshes_gallery_only_for_changed_vehicle_filter(
    qapp, populated, monkeypatch
):
    from ui.main_window import MainWindow

    vehicle = populated.create_vehicle("1234")
    photo = populated.search(PhotoQuery())[0]
    populated.add_vehicle_to_photo(photo.id, vehicle.id)
    window = MainWindow(populated)
    window._on_vehicle_selected(vehicle.id)
    window._refresh_gallery()
    assert window.gallery.photo_count() == 1
    window.gallery.select_photo_id(photo.id)
    populated.remove_vehicle_from_photo(photo.id, vehicle.id)
    refreshes = []
    original_refresh = window._refresh_gallery

    def counted_refresh():
        refreshes.append(True)
        original_refresh()

    class Dialog:
        changed_vehicle_ids = {vehicle.id}

        def __init__(self, *args):
            pass

        def exec(self):
            return True

    monkeypatch.setattr("ui.main_window.VehicleAssignDialog", Dialog)
    monkeypatch.setattr(window, "_refresh_gallery", counted_refresh)
    window._assign_vehicles_current()

    assert len(refreshes) == 1
    assert window.gallery.photo_count() == 0
    assert window.sidebar._vehicle_items[vehicle.id].text(1) == "0"
    window.close()


def test_sidebar_lists_vehicles_and_emits_selection(qapp, populated):
    from ui.sidebar import KIND_VEHICLE, Sidebar

    depot = populated.create_depot("Парк №1", group_name="Мосгортранс")
    vehicle = populated.create_vehicle("1234", depot_id=depot.id)
    populated.add_vehicle_number(vehicle.id, "0314")

    sidebar = Sidebar(populated)
    payloads = [
        item.data(0, Qt.ItemDataRole.UserRole)
        for item in _iter_tree(sidebar.tree)
    ]
    assert (KIND_VEHICLE, vehicle.id) in payloads

    # Search matches a historic fleet number.
    sidebar.search.setText("0314")
    sidebar._apply_search()
    payloads = [
        item.data(0, Qt.ItemDataRole.UserRole)
        for item in _iter_tree(sidebar.tree)
    ]
    assert (KIND_VEHICLE, vehicle.id) in payloads

    selected = []
    sidebar.vehicle_selected.connect(selected.append)
    sidebar._restore_selection((KIND_VEHICLE, vehicle.id))
    assert selected == [vehicle.id]
    sidebar.close()


def test_photo_info_vehicle_chips_and_removal(qapp, populated):
    from core.catalog import PhotoQuery
    from ui.photo_info import PhotoInfo

    vehicle = populated.create_vehicle("1234")
    photo = populated.search(PhotoQuery())[0]
    populated.add_vehicle_to_photo(photo.id, vehicle.id)

    panel = PhotoInfo(populated)
    panel.set_photo(photo)
    assert panel.vehicles_layout.count() == 1

    changed = []
    panel.vehicles_changed.connect(lambda: changed.append(True))
    panel._on_remove_vehicle(vehicle)
    assert changed
    assert populated.get_photo_vehicles(photo.id) == []
    # Placeholder replaces the chips once nothing is linked.
    assert panel.vehicles_layout.count() == 1
    panel.close()


def _iter_tree(tree):
    stack = [tree.invisibleRootItem().child(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        yield item
        for i in range(item.childCount()):
            stack.append(item.child(i))
