"""Offscreen UI tests for the «Хочу сфотографировать» workspace."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from core.catalog import Catalog  # noqa: E402
from tests.conftest import make_jpeg  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def populated(tmp_path):
    catalog = Catalog(tmp_path / "wishlist_ui.db")
    library = catalog.add_library(tmp_path / "photos")
    (tmp_path / "photos").mkdir()
    photo_ids = []
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        image = make_jpeg(tmp_path / "photos" / name)
        photo_ids.append(catalog.upsert_photo(library.id, str(image)))
    yield catalog, photo_ids
    catalog.close()


def _button(card, object_name: str):
    return next(
        button
        for button in card.findChildren(QPushButton)
        if button.objectName() == object_name
    )


def test_wishlist_view_empty_state_stats_and_add_signal(qapp, populated):
    catalog, _ = populated
    from ui.wishlist_view import WishlistView

    view = WishlistView(catalog)
    assert view.current_filter() == "pending"
    assert view.current_view_mode() == "grid"
    assert view.visible_vehicle_ids() == []
    assert view.empty_widget.isHidden() is False
    assert view.empty_title.text() == "Список пока пуст"
    assert view.empty_button.text() == "Добавить в список"
    assert view._cards_host.isHidden() is True
    assert view.progress_label.isHidden() is True
    for button in view._stats.values():
        assert button.value_label.text() == "0"

    added = []
    view.add_requested.connect(lambda: added.append(True))
    view.empty_button.click()
    assert added == [True]

    first = catalog.create_vehicle("101", wanted=True)
    second = catalog.create_vehicle("202", wanted=True)
    catalog.add_vehicle_to_photo(populated[1][0], second.id)
    catalog.set_vehicle_wanted_done(second.id, True)
    view.reload()

    assert view.visible_vehicle_ids() == [first.id]
    assert view._cards_host.isHidden() is False
    assert view.empty_widget.isHidden() is True
    assert view._stats["all"].value_label.text() == "2"
    assert view._stats["pending"].value_label.text() == "1"
    assert view._stats["done"].value_label.text() == "1"
    assert view._stats["pending"].isChecked() is True
    assert view.summary_label.text() == "Целей: 2"
    assert view.progress_label.isHidden() is False
    assert view.progress_label.text() == (
        "Сфотографировано: 1 из 2 · Осталось сфотографировать: 1"
    )
    view.close()


def test_wishlist_view_filters_search_actions_and_removal(qapp, populated):
    catalog, photo_ids = populated
    from ui.wishlist_view import WishlistView

    tram_model = catalog.create_vehicle_model("Tatra T3", "tram")
    depot = catalog.create_depot("Трамвайное депо №1", city="Казань")
    pending = catalog.create_vehicle(
        "3124",
        model_id=tram_model.id,
        depot_id=depot.id,
        city="Казань",
        notes="Нужна солнечная погода",
        wanted=True,
    )
    done = catalog.create_vehicle("5292", city="Москва", wanted=True)
    other = catalog.create_vehicle("1001", city="Москва", wanted=True)
    catalog.add_vehicle_to_photo(photo_ids[0], done.id)
    catalog.set_vehicle_wanted_done(done.id, True)
    view = WishlistView(catalog)

    assert set(view.visible_vehicle_ids()) == {pending.id, other.id}
    view.set_filter("done")
    assert view.visible_vehicle_ids() == [done.id]
    assert view._stats["done"].isChecked() is True
    assert view._stats["pending"].isChecked() is False

    edited, photo_requests = [], []
    view.edit_requested.connect(edited.append)
    view.photos_requested.connect(photo_requests.append)
    done_card = view._cards_by_id[done.id]
    _button(done_card, "Compact").click()
    _button(done_card, "WishLink").click()
    assert edited == [done.id]
    assert photo_requests == [done.id]

    view.set_filter("all")
    assert set(view.visible_vehicle_ids()) == {pending.id, done.id, other.id}
    assert view.visible_vehicle_ids()[0] != done.id  # pending goals come first

    view.search.setText("tatra")
    assert view.visible_vehicle_ids() == [pending.id]
    assert view.summary_label.text() == "Найдено: 1"
    view.search.setText("солнечная")
    assert view.visible_vehicle_ids() == [pending.id]

    view.search.setText("несуществующий запрос")
    assert view.visible_vehicle_ids() == []
    assert view.empty_title.text() == "Ничего не найдено"
    assert view.empty_button.text() == "Очистить поиск"
    view.empty_button.click()
    assert view.search.text() == ""
    assert set(view.visible_vehicle_ids()) == {pending.id, done.id, other.id}

    # «Убрать» removes only the wishlist flag: the card and its photo link stay.
    changed = []
    view.changed.connect(lambda: changed.append(True))
    view._remove_vehicle(pending)
    assert changed == [True]
    stored = catalog.get_vehicle(pending.id)
    assert stored.is_wanted is False
    assert stored.wanted_at is None
    assert pending.id not in view.visible_vehicle_ids()
    assert catalog.get_vehicle(done.id).photo_count == 1
    assert view._stats["all"].value_label.text() == "2"
    view.close()


def test_wishlist_view_empty_states_offer_the_right_next_step(qapp, populated):
    catalog, photo_ids = populated
    from ui.wishlist_view import WishlistView

    done = catalog.create_vehicle("777", wanted=True)
    catalog.add_vehicle_to_photo(photo_ids[0], done.id)
    catalog.set_vehicle_wanted_done(done.id, True)

    view = WishlistView(catalog)
    assert view.current_filter() == "pending"
    assert view.empty_title.text() == "Всё из списка уже снято"
    assert view.empty_button.text() == "Показать снятые"
    view.empty_button.click()
    assert view.current_filter() == "done"
    assert view.visible_vehicle_ids() == [done.id]

    catalog.set_vehicle_wanted(done.id, False)
    pending = catalog.create_vehicle("888", wanted=True)
    view.set_filter("done")
    assert view.empty_title.text() == "Снятых пока нет"
    assert view.empty_button.text() == "Показать список"
    view.empty_button.click()
    assert view.current_filter() == "all"
    assert view.visible_vehicle_ids() == [pending.id]
    view.close()


def test_wishlist_view_list_mode_toggle_and_card_layout(qapp, populated):
    catalog, _ = populated
    from ui.wishlist_view import WishlistView

    first = catalog.create_vehicle("101", wanted=True)
    second = catalog.create_vehicle("202", wanted=True)
    view = WishlistView(catalog)
    view.resize(900, 600)

    assert view.current_view_mode() == "grid"
    assert view._view_buttons["grid"].isChecked() is True
    for card in view._cards:
        assert card._list_mode is False
        assert card.property("list") == "false"
        assert card.acceptDrops() is True
        assert card.findChild(QLabel, "WishDragHandle") is not None

    view.set_view_mode("list")
    assert view.current_view_mode() == "list"
    assert view._view_buttons["list"].isChecked() is True
    assert view._view_buttons["grid"].isChecked() is False
    assert view.visible_vehicle_ids() == [first.id, second.id]
    for card in view._cards:
        assert card._list_mode is True
        assert card.property("list") == "true"
        assert card.findChild(QPushButton, "Compact") is not None
    assert view._column_count() == 1

    view.set_view_mode("grid")
    assert view.current_view_mode() == "grid"
    for card in view._cards:
        assert card._list_mode is False
    view.close()


def test_wishlist_view_checkboxes_are_todo_style_and_independent_from_photos(
    qapp, populated
):
    catalog, photo_ids = populated
    from ui.wishlist_view import WishlistView

    first = catalog.create_vehicle("101", wanted=True)
    second = catalog.create_vehicle("202", wanted=True)
    view = WishlistView(catalog)
    changed = []
    view.changed.connect(lambda: changed.append(True))

    card = view._cards_by_id[first.id]
    assert card.checkbox.isChecked() is False
    card.checkbox.setChecked(True)
    assert catalog.get_vehicle(first.id).wanted_done is True
    assert catalog.get_vehicle(first.id).photo_count == 0
    assert view.visible_vehicle_ids() == [second.id]
    assert view._stats["done"].value_label.text() == "1"
    assert view._stats["pending"].value_label.text() == "1"
    assert view.progress_label.text() == (
        "Сфотографировано: 1 из 2 · Осталось сфотографировать: 1"
    )
    assert changed

    view.set_filter("done")
    assert view.visible_vehicle_ids() == [first.id]
    done_card = view._cards_by_id[first.id]
    assert done_card.checkbox.isChecked() is True
    done_card.checkbox.setChecked(False)
    assert catalog.get_vehicle(first.id).wanted_done is False
    assert view.visible_vehicle_ids() == []
    assert view.empty_title.text() == "Снятых пока нет"

    # A vehicle that already has a photo can still be added and shown pending.
    photographed = catalog.create_vehicle("303")
    catalog.add_vehicle_to_photo(photo_ids[0], photographed.id)
    catalog.set_vehicle_wanted(photographed.id, True)
    view.set_filter("pending")
    assert photographed.id in view.visible_vehicle_ids()
    photo_card = view._cards_by_id[photographed.id]
    assert photo_card.checkbox.isChecked() is False
    assert _button(photo_card, "WishLink").text() == "Фото · 1"
    photo_card.checkbox.setChecked(True)
    assert catalog.get_vehicle(photographed.id).wanted_done is True
    view.close()


def test_wishlist_view_reorder_moves_cards_and_persists_order(qapp, populated):
    catalog, _ = populated
    from ui.wishlist_view import WishlistView

    first = catalog.create_vehicle("A", wanted=True)
    second = catalog.create_vehicle("B", wanted=True)
    third = catalog.create_vehicle("C", wanted=True)
    view = WishlistView(catalog)
    assert view.visible_vehicle_ids() == [first.id, second.id, third.id]

    assert view.move_vehicle(first.id, third.id, after=True) is True
    assert view.visible_vehicle_ids() == [second.id, third.id, first.id]
    assert [v.id for v in catalog.list_vehicles(wanted=True)] == [
        second.id,
        third.id,
        first.id,
    ]

    assert view.move_vehicle(first.id, second.id, after=False) is True
    assert view.visible_vehicle_ids() == [first.id, second.id, third.id]

    # Dragging within the filtered «pending» subset keeps hidden done cards in
    # place and persists the merged full order.
    catalog.set_vehicle_wanted_done(second.id, True)
    view.reload()
    assert view.visible_vehicle_ids() == [first.id, third.id]
    assert view.move_vehicle(third.id, first.id, after=False) is True
    assert view.visible_vehicle_ids() == [third.id, first.id]
    assert [v.id for v in catalog.list_vehicles(wanted=True)] == [
        third.id,
        second.id,
        first.id,
    ]

    reopened = WishlistView(catalog)
    assert reopened.visible_vehicle_ids() == [third.id, first.id]
    assert reopened.move_vehicle(first.id, third.id, after=True) is False
    reopened.close()
    view.close()


def test_vehicle_card_dialog_edits_wishlist_flag(qapp, populated):
    catalog, _ = populated
    from ui.vehicle_editor import VehicleCardDialog

    default_dialog = VehicleCardDialog(catalog)
    assert default_dialog.wanted.isChecked() is False
    default_dialog.close()

    dialog = VehicleCardDialog(catalog, wanted=True)
    assert dialog.wanted.isChecked() is True
    dialog.fleet_number.setText("1234")
    dialog.accept()
    vehicle = dialog.vehicle
    assert vehicle is not None
    saved = catalog.get_vehicle(vehicle.id)
    assert saved.is_wanted is True
    assert saved.wanted_at is not None

    edit = VehicleCardDialog(catalog, saved)
    assert edit.wanted.isChecked() is True
    edit.wanted.setChecked(False)
    edit.accept()
    removed = catalog.get_vehicle(vehicle.id)
    assert removed.is_wanted is False
    assert removed.wanted_at is None
    assert removed.fleet_number == "1234"

    again = VehicleCardDialog(catalog, removed)
    again.wanted.setChecked(True)
    again.accept()
    assert catalog.get_vehicle(vehicle.id).is_wanted is True


def test_sidebar_wishlist_quick_item_and_counter(qapp, populated):
    catalog, _ = populated
    from ui.sidebar import KIND_SECTION, Sidebar
    from tests.test_ui_vehicles import _iter_tree

    wanted = catalog.create_vehicle("101", wanted=True)
    sidebar = Sidebar(catalog)
    quick = next(
        item
        for item in _iter_tree(sidebar.tree)
        if item.data(0, Qt.ItemDataRole.UserRole) == (KIND_SECTION, "wishlist")
    )
    assert quick.text(0) == "Хочу снять"
    assert quick.text(1) == "1"

    selected = []
    sidebar.section_selected.connect(selected.append)
    sidebar._restore_selection((KIND_SECTION, "wishlist"))
    assert selected == ["wishlist"]

    catalog.set_vehicle_wanted_done(wanted.id, True)
    sidebar.update_wishlist_count()
    assert quick.text(1) == "0"
    catalog.set_vehicle_wanted_done(wanted.id, False)
    sidebar.update_wishlist_count()
    assert quick.text(1) == "1"
    sidebar.close()


def test_main_window_wishlist_page_live_status_and_photos_link(qapp, populated):
    catalog, photo_ids = populated
    from ui.main_window import MainWindow

    pending = catalog.create_vehicle("3124", city="Казань", wanted=True)
    done = catalog.create_vehicle("5292", city="Москва", wanted=True)
    catalog.add_vehicle_to_photo(photo_ids[0], done.id)
    catalog.set_vehicle_wanted_done(done.id, True)
    window = MainWindow(catalog)
    try:
        window._show_wishlist_section()
        assert window._section == "wishlist"
        assert window.center_stack.currentWidget() is window.wishlist_view
        assert window.top_bar.isHidden() is True
        assert window.wishlist_view.visible_vehicle_ids() == [pending.id]
        assert window.count_label.text() == "Хочу снять: 1 из 2"
        assert window.sidebar._quick_items["wishlist"].text(1) == "1"

        # Ticking the Todo-style checkbox through the shared card fulfils the goal.
        catalog.add_vehicle_to_photo(photo_ids[1], pending.id)
        catalog.set_vehicle_wanted_done(pending.id, True)
        window._on_vehicles_changed({pending.id})
        assert window.wishlist_view.visible_vehicle_ids() == []
        assert window.wishlist_view.empty_title.text() == "Всё из списка уже снято"
        assert window.count_label.text() == "Хочу снять: 0 из 2"
        assert window.sidebar._quick_items["wishlist"].text(1) == "0"
        assert catalog.wishlist_counts() == {"total": 2, "pending": 0, "done": 2}

        window._show_vehicle_photos(pending.id)
        assert window._vehicle_id == pending.id
        assert window._section == ""
        assert window.center_stack.currentWidget() is not window.wishlist_view
        assert window.top_bar.isHidden() is False
        assert window.gallery.photo_count() == 1
        assert window._photos[0].id == photo_ids[1]
    finally:
        window.close()


def test_main_window_add_wanted_dialog_and_sidebar_toggle(qapp, populated, monkeypatch):
    catalog, _ = populated
    from ui.main_window import MainWindow

    window = MainWindow(catalog)
    try:
        existing = catalog.create_vehicle("101")
        window._set_vehicle_wanted(existing.id, True)
        assert catalog.get_vehicle(existing.id).is_wanted is True
        assert window.sidebar._quick_items["wishlist"].text(1) == "1"
        assert existing.id in window.wishlist_view.visible_vehicle_ids()

        window._set_vehicle_wanted(existing.id, False)
        assert catalog.get_vehicle(existing.id).is_wanted is False
        assert window.sidebar._quick_items["wishlist"].text(1) == "0"

        calls = {}

        class Dialog:
            def __init__(self, catalog, parent=None, *, wanted=False):
                calls["wanted"] = wanted
                self.vehicle = catalog.create_vehicle("555", wanted=wanted)

            def exec(self):
                return True

        monkeypatch.setattr("ui.main_window.VehicleCardDialog", Dialog)
        window.add_wanted_vehicle()
        created = catalog.list_vehicles(text="555")[0]
        assert calls["wanted"] is True
        assert created.is_wanted is True
        assert window._section == "wishlist"
        assert window.center_stack.currentWidget() is window.wishlist_view
        assert window.sidebar._quick_items["wishlist"].text(1) == "1"
        assert window.wishlist_view.visible_vehicle_ids() == [created.id]
    finally:
        window.close()
