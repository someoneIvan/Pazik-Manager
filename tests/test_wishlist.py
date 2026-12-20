"""Tests for «Хочу сфотографировать»: the wishlist on shared vehicle cards."""

from __future__ import annotations

from core.catalog import Catalog
from core.database import SCHEMA_VERSION, Database
from tests.conftest import make_jpeg


def _photo(catalog: Catalog, tmp_path, name: str = "a.jpg") -> int:
    lib = catalog.list_libraries()[0] if catalog.list_libraries() else None
    if lib is None:
        lib = catalog.add_library(tmp_path)
    img = make_jpeg(tmp_path / name)
    return catalog.upsert_photo(lib.id, str(img))


def test_fresh_database_has_wishlist_columns(catalog: Catalog):
    columns = {row[1] for row in catalog.db.query("PRAGMA table_info(vehicles)")}
    assert {"is_wanted", "wanted_at"} <= columns
    assert catalog.db.query_one("PRAGMA user_version")[0] == SCHEMA_VERSION == 7


def test_v6_database_gains_wishlist_fields_without_losing_cards(catalog: Catalog, tmp_path):
    model = catalog.create_vehicle_model("Tatra T3", "tram")
    vehicle = catalog.create_vehicle("1234", model_id=model.id, notes="Сохранить")
    photo_id = _photo(catalog, tmp_path)
    catalog.add_vehicle_to_photo(photo_id, vehicle.id)

    # Re-create the schema state that existed before migration v7.
    catalog.db.execute("DROP INDEX IF EXISTS idx_vehicles_wanted")
    catalog.db.execute("ALTER TABLE vehicles DROP COLUMN wanted_at")
    catalog.db.execute("ALTER TABLE vehicles DROP COLUMN is_wanted")
    catalog.db.execute("PRAGMA user_version = 6")
    catalog.db.commit()

    migrated = Database(catalog.db.path)
    columns = {row[1] for row in migrated.query("PRAGMA table_info(vehicles)")}
    row = migrated.query_one("SELECT * FROM vehicles WHERE id = ?", (vehicle.id,))
    indexes = {r[1] for r in migrated.query("PRAGMA index_list(vehicles)")}

    assert {"is_wanted", "wanted_at"} <= columns
    assert row["fleet_number"] == "1234"
    assert row["notes"] == "Сохранить"
    assert row["is_wanted"] == 0
    assert row["wanted_at"] is None
    assert "idx_vehicles_wanted" in indexes
    assert migrated.query_one(
        "SELECT COUNT(*) AS c FROM vehicle_photos WHERE photo_id = ? AND vehicle_id = ?",
        (photo_id, vehicle.id),
    )["c"] == 1
    assert migrated.query_one("PRAGMA user_version")[0] == SCHEMA_VERSION
    migrated.close()


def test_wishlist_and_photos_share_the_same_vehicle_card(catalog: Catalog, tmp_path):
    model = catalog.create_vehicle_model("Tatra T3", "tram")
    vehicle = catalog.create_vehicle(
        "3124", model_id=model.id, notes="Ищу заводскую окраску", wanted=True
    )

    assert vehicle.is_wanted is True
    assert vehicle.wanted_at is not None
    assert vehicle.vehicle_type == "tram"
    assert vehicle.photo_count == 0
    assert vehicle.is_photographed is False
    assert catalog.wishlist_counts() == {"total": 1, "pending": 1, "done": 0}

    photo_id = _photo(catalog, tmp_path)
    catalog.add_vehicle_to_photo(photo_id, vehicle.id)

    linked = catalog.get_photo_vehicles(photo_id)
    assert [item.id for item in linked] == [vehicle.id]
    assert linked[0].is_wanted is True
    assert linked[0].vehicle_type == "tram"
    assert linked[0].photo_count == 1

    photographed = catalog.get_vehicle(vehicle.id)
    assert photographed.id == vehicle.id
    assert photographed.is_photographed is True
    assert photographed.photo_count == 1
    assert catalog.wishlist_counts() == {"total": 1, "pending": 0, "done": 1}
    assert catalog.list_vehicles(wanted=True, photographed=False) == []
    assert [v.id for v in catalog.list_vehicles(wanted=True, photographed=True)] == [
        vehicle.id
    ]

    # Removing the last photo makes the goal active again — no separate state
    # to synchronise, and the vehicle was never copied outside ``vehicles``.
    catalog.remove_vehicle_from_photo(photo_id, vehicle.id)
    assert catalog.wishlist_counts() == {"total": 1, "pending": 1, "done": 0}
    assert catalog.get_vehicle(vehicle.id).is_photographed is False


def test_toggle_wanted_keeps_card_numbers_and_photos(catalog: Catalog, tmp_path):
    vehicle = catalog.create_vehicle("5314")
    catalog.add_vehicle_number(vehicle.id, "0314", valid_from="2001", valid_to="2010")
    photo_id = _photo(catalog, tmp_path)
    catalog.add_vehicle_to_photo(photo_id, vehicle.id)

    assert vehicle.is_wanted is False
    assert vehicle.wanted_at is None
    assert catalog.list_vehicles(wanted=True) == []
    assert [v.id for v in catalog.list_vehicles(wanted=False)] == [vehicle.id]

    wanted = catalog.set_vehicle_wanted(vehicle.id, True)
    first_added = wanted.wanted_at
    assert wanted.is_wanted is True
    assert first_added
    assert wanted.id == vehicle.id
    assert wanted.photo_count == 1
    assert len(catalog.list_vehicles()) == 1

    # Calling it again does not move the card or rewrite its placement date.
    again = catalog.set_vehicle_wanted(vehicle.id, True)
    assert again.wanted_at == first_added

    removed = catalog.set_vehicle_wanted(vehicle.id, False)
    assert removed.is_wanted is False
    assert removed.wanted_at is None
    assert removed.photo_count == 1
    assert [n.fleet_number for n in catalog.list_vehicle_numbers(vehicle.id)] == ["0314"]
    assert [v.id for v in catalog.get_photo_vehicles(photo_id)] == [vehicle.id]

    restored = catalog.set_vehicle_wanted(vehicle.id, True)
    assert restored.id == vehicle.id
    assert restored.wanted_at is not None


def test_create_vehicle_reuses_existing_card_when_adding_to_wishlist(catalog: Catalog):
    card = catalog.create_vehicle("777", city="Казань")
    promoted = catalog.create_vehicle(" 777 ", city="Казань", wanted=True)

    assert promoted.id == card.id
    assert promoted.is_wanted is True
    assert len(catalog.list_vehicles()) == 1

    catalog.set_vehicle_wanted(card.id, False)
    # A normal create with the same identity must not silently re-add a card
    # that the user deliberately removed from the wishlist.
    again = catalog.create_vehicle("777", city="Казань")
    assert again.id == card.id
    assert again.is_wanted is False


def test_wishlist_filters_search_and_navigation_counts(catalog: Catalog, tmp_path):
    model = catalog.create_vehicle_model("ЛиАЗ-5292.65", "bus")
    first = catalog.create_vehicle(
        "5292", model_id=model.id, city="Москва", notes="Нужна солнечная погода", wanted=True
    )
    second = catalog.create_vehicle("1001", city="Москва", wanted=True)
    catalog.create_vehicle("9999", city="Москва")
    catalog.add_vehicle_number(first.id, "0314")

    assert {v.id for v in catalog.list_vehicles(wanted=True)} == {first.id, second.id}
    assert {v.id for v in catalog.list_vehicles(text="солнечная")} == {first.id}
    assert {v.id for v in catalog.list_vehicles(text="0314")} == {first.id}
    assert {v.id for v in catalog.list_vehicles(text="лиаз")} == {first.id}

    counts = catalog.navigation_counts()
    assert counts["wishlist"] == 2
    assert catalog.wishlist_counts()["pending"] == 2

    photo_id = _photo(catalog, tmp_path)
    catalog.add_vehicle_to_photo(photo_id, first.id)
    assert catalog.navigation_counts()["wishlist"] == 1
    assert catalog.wishlist_counts() == {"total": 2, "pending": 1, "done": 1}
