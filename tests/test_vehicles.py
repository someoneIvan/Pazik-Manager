"""Tests for vehicle cards: schema migration, CRUD, photo links, search."""

from __future__ import annotations

import sqlite3

import pytest

from core.catalog import Catalog, PhotoQuery
from core.database import SCHEMA_VERSION, Database, _SCHEMA
from tests.conftest import make_jpeg


def _photo(catalog: Catalog, tmp_path, name="a.jpg", **fields) -> int:
    lib = catalog.list_libraries()[0] if catalog.list_libraries() else None
    if lib is None:
        lib = catalog.add_library(tmp_path)
    img = make_jpeg(tmp_path / name)
    return catalog.upsert_photo(lib.id, str(img), **fields)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def test_fresh_database_has_vehicle_tables(catalog: Catalog):
    tables = {
        r["name"]
        for r in catalog.db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert {
        "vehicle_models", "depots", "vehicles", "vehicle_numbers", "vehicle_photos",
    } <= tables
    columns = {row[1] for row in catalog.db.query("PRAGMA table_info(vehicles)")}
    assert columns.isdisjoint({"vin", "year_built", "year_withdrawn", "status"})
    assert catalog.db.query_one("PRAGMA user_version")[0] == SCHEMA_VERSION


def test_v3_database_gains_vehicle_tables(tmp_path):
    """A pre-v4 catalogue must acquire the vehicle tables in place."""
    db_path = tmp_path / "v3.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_SCHEMA)
    conn.execute(
        "INSERT INTO libraries(path, name, added_at, is_available) "
        "VALUES ('x', 'x', '2024-01-01', 1)"
    )
    conn.execute(
        "INSERT INTO photos(library_id, path, file_name, date_added) "
        "VALUES (1, 'x/a.jpg', 'a.jpg', '2024-01-01')"
    )
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()

    db = Database(db_path)
    tables = {
        r["name"]
        for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    version = db.query_one("PRAGMA user_version")[0]
    photo_count = db.query_one("SELECT COUNT(*) AS c FROM photos")["c"]
    db.close()

    assert {"vehicles", "vehicle_photos", "vehicle_numbers"} <= tables
    assert version == SCHEMA_VERSION
    assert photo_count == 1


def test_v4_migration_drops_legacy_fields_and_preserves_cards(
    catalog: Catalog, tmp_path
):
    vehicle = catalog.create_vehicle("1234", city="Москва", notes="Сохранить")
    catalog.add_vehicle_number(vehicle.id, "0314")
    photo_id = _photo(catalog, tmp_path)
    catalog.add_vehicle_to_photo(photo_id, vehicle.id, role="tram")

    for declaration in (
        "vin TEXT",
        "year_built INTEGER",
        "year_withdrawn INTEGER",
        "status TEXT NOT NULL DEFAULT 'unknown'",
    ):
        catalog.db.execute(f"ALTER TABLE vehicles ADD COLUMN {declaration}")
    catalog.db.execute("CREATE INDEX idx_vehicles_vin ON vehicles(vin)")
    catalog.db.execute(
        "UPDATE vehicles SET vin = 'XTA123', year_built = 2001, "
        "year_withdrawn = 2020, status = 'withdrawn' WHERE id = ?",
        (vehicle.id,),
    )
    catalog.db.execute("PRAGMA user_version = 4")
    catalog.db.commit()

    migrated = Database(catalog.db.path)
    columns = {row[1] for row in migrated.query("PRAGMA table_info(vehicles)")}
    row = migrated.query_one("SELECT * FROM vehicles WHERE id = ?", (vehicle.id,))
    assert columns.isdisjoint({"vin", "year_built", "year_withdrawn", "status"})
    assert row["fleet_number"] == "1234"
    assert row["notes"] == "Сохранить"
    assert migrated.query_one(
        "SELECT COUNT(*) AS c FROM vehicle_numbers WHERE vehicle_id = ?",
        (vehicle.id,),
    )["c"] == 1
    assert migrated.query_one(
        "SELECT role FROM vehicle_photos WHERE photo_id = ? AND vehicle_id = ?",
        (photo_id, vehicle.id),
    )["role"] == "tram"
    assert migrated.query_one("PRAGMA user_version")[0] == SCHEMA_VERSION
    migrated.close()


# ---------------------------------------------------------------------------
# Models and depots
# ---------------------------------------------------------------------------


def test_vehicle_model_deduplicates_by_name_and_type(catalog: Catalog):
    tram = catalog.create_vehicle_model("Tatra T3", "tram", manufacturer="ČKD")
    again = catalog.create_vehicle_model("tatra t3", "tram")
    bus = catalog.create_vehicle_model("Tatra T3", "bus")

    assert again.id == tram.id
    assert bus.id != tram.id
    assert tram.manufacturer == "ČKD"
    assert len(catalog.list_vehicle_models()) == 2
    assert len(catalog.list_vehicle_models(vehicle_type="tram")) == 1


def test_depot_stores_group(catalog: Catalog):
    depot = catalog.create_depot("5-й автобусный парк", city="Москва", group_name="Мосгортранс")
    assert depot.group_name == "Мосгортранс"
    again = catalog.create_depot("5-й автобусный парк", city="Москва")
    assert again.id == depot.id
    assert catalog.list_depots()[0].group_name == "Мосгортранс"


def test_delete_model_and_depot_keep_vehicle(catalog: Catalog):
    model = catalog.create_vehicle_model("ЛиАЗ-5256.36", "bus")
    depot = catalog.create_depot("Парк №1")
    vehicle = catalog.create_vehicle("1234", model_id=model.id, depot_id=depot.id)

    catalog.delete_vehicle_model(model.id)
    catalog.delete_depot(depot.id)

    survivor = catalog.get_vehicle(vehicle.id)
    assert survivor.model_id is None
    assert survivor.depot_id is None


# ---------------------------------------------------------------------------
# Vehicle cards
# ---------------------------------------------------------------------------


def test_vehicle_identity_is_number_plus_depot(catalog: Catalog):
    depot_a = catalog.create_depot("Парк А", city="Москва")
    depot_b = catalog.create_depot("Парк Б", city="Москва")

    first = catalog.create_vehicle("1234", depot_id=depot_a.id)
    duplicate = catalog.create_vehicle(" 1234 ", depot_id=depot_a.id)
    other_depot = catalog.create_vehicle("1234", depot_id=depot_b.id)

    assert duplicate.id == first.id
    assert other_depot.id != first.id
    assert len(catalog.list_vehicles()) == 2


def test_vehicle_update_sets_updated_at(catalog: Catalog):
    vehicle = catalog.create_vehicle("0314")
    assert vehicle.updated_at is None

    catalog.update_vehicle(vehicle.id, notes="Особенности этой единицы")
    updated = catalog.get_vehicle(vehicle.id)

    assert updated.notes == "Особенности этой единицы"
    assert updated.updated_at is not None


def test_invalid_type_and_removed_vehicle_fields_rejected(catalog: Catalog):
    with pytest.raises(ValueError):
        catalog.create_vehicle_model("X", "spaceship")
    vehicle = catalog.create_vehicle("1")
    with pytest.raises(ValueError):
        catalog.update_vehicle(vehicle.id, status="lost")


# ---------------------------------------------------------------------------
# Historic numbers and search
# ---------------------------------------------------------------------------


def test_search_finds_vehicle_by_historic_number(catalog: Catalog):
    vehicle = catalog.create_vehicle("5314", city="Москва", city_confirmed=True)
    catalog.add_vehicle_number(vehicle.id, "0314", valid_from="2001", valid_to="2010")

    assert [v.id for v in catalog.list_vehicles(text="0314")] == [vehicle.id]
    assert [v.id for v in catalog.list_vehicles(text="5314")] == [vehicle.id]
    assert catalog.list_vehicles(text="9999") == []

    numbers = catalog.list_vehicle_numbers(vehicle.id)
    assert [(n.fleet_number, n.valid_from, n.valid_to) for n in numbers] == [
        ("0314", "2001", "2010")
    ]


def test_search_by_model_and_group(catalog: Catalog):
    model = catalog.create_vehicle_model("Tatra T3", "tram")
    depot = catalog.create_depot("Парк №1", group_name="Мосгортранс")
    vehicle = catalog.create_vehicle("1234", model_id=model.id, depot_id=depot.id)

    assert catalog.list_vehicles(text="tatra")[0].id == vehicle.id
    assert catalog.list_vehicles(text="мосгортранс")[0].id == vehicle.id


# ---------------------------------------------------------------------------
# Photo links
# ---------------------------------------------------------------------------


def test_photo_role_defaults_to_model_type(catalog: Catalog, tmp_path):
    model = catalog.create_vehicle_model("Tatra T3", "tram")
    vehicle = catalog.create_vehicle("1234", model_id=model.id)
    pid = _photo(catalog, tmp_path)

    catalog.add_vehicle_to_photo(pid, vehicle.id)
    linked = catalog.get_photo_vehicles(pid)

    assert len(linked) == 1
    assert linked[0].id == vehicle.id
    assert linked[0].photo_role == "tram"
    assert linked[0].model_name == "Tatra T3"


def test_photo_link_supports_rail_roles(catalog: Catalog, tmp_path):
    loco = catalog.create_vehicle("ЭП20-045")
    pid = _photo(catalog, tmp_path)

    catalog.add_vehicle_to_photo(pid, loco.id, role="train_long_distance")
    assert catalog.get_photo_vehicles(pid)[0].photo_role == "train_long_distance"

    with pytest.raises(ValueError):
        catalog.add_vehicle_to_photo(pid, loco.id, role="hovercraft")


def test_set_photo_vehicles_replaces_links(catalog: Catalog, tmp_path):
    tram = catalog.create_vehicle("1001")
    bus = catalog.create_vehicle("2002")
    pid = _photo(catalog, tmp_path)

    catalog.set_photo_vehicles(pid, [(tram.id, "tram"), (bus.id, "bus")])
    assert {v.id for v in catalog.get_photo_vehicles(pid)} == {tram.id, bus.id}

    catalog.set_photo_vehicles(pid, [(tram.id, None)])
    assert [v.id for v in catalog.get_photo_vehicles(pid)] == [tram.id]

    catalog.remove_vehicle_from_photo(pid, tram.id)
    assert catalog.get_photo_vehicles(pid) == []


def test_vehicle_photo_counts_include_zero_and_only_requested(catalog: Catalog, tmp_path):
    tram = catalog.create_vehicle("1001")
    bus = catalog.create_vehicle("2002")
    unused = catalog.create_vehicle("3003")
    pid = _photo(catalog, tmp_path, "a.jpg")
    catalog.add_vehicle_to_photo(pid, tram.id)

    assert catalog.vehicle_photo_counts([tram.id, bus.id]) == {tram.id: 1, bus.id: 0}
    assert catalog.vehicle_photo_counts([]) == {}
    assert unused.id not in catalog.vehicle_photo_counts([tram.id])


def test_photos_for_vehicle_and_query_filter(catalog: Catalog, tmp_path):
    vehicle = catalog.create_vehicle("1234")
    other = catalog.create_vehicle("5678")
    pid1 = _photo(catalog, tmp_path, "a.jpg", date_taken="2020-01-01T10:00:00")
    pid2 = _photo(catalog, tmp_path, "b.jpg", date_taken="2021-01-01T10:00:00")
    catalog.add_vehicle_to_photo(pid1, vehicle.id)
    catalog.add_vehicle_to_photo(pid2, other.id)

    assert [p.id for p in catalog.photos_for_vehicle(vehicle.id)] == [pid1]
    assert [p.id for p in catalog.search(PhotoQuery(vehicle_id=vehicle.id))] == [pid1]
    assert catalog.get_vehicle(vehicle.id).photo_count == 1


def test_merge_duplicates_preserves_vehicle_links(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    vehicle = catalog.create_vehicle("1234")

    old = make_jpeg(tmp_path / "old.jpg")
    new = make_jpeg(tmp_path / "new.jpg")
    old_id = catalog.upsert_photo(lib.id, str(old), content_hash="hash1")
    new_id = catalog.upsert_photo(lib.id, str(new), content_hash="hash1")
    catalog.add_vehicle_to_photo(old_id, vehicle.id, role="tram")
    # The old row is the "missing" one; the new row must survive the merge.
    catalog.db.execute("UPDATE photos SET is_missing = 1 WHERE id = ?", (old_id,))
    catalog.db.commit()

    assert catalog.merge_duplicate_photos() == 1
    assert [v.id for v in catalog.get_photo_vehicles(new_id)] == [vehicle.id]
    assert catalog.get_photo_vehicles(new_id)[0].photo_role == "tram"


def test_delete_vehicle_cascades_links(catalog: Catalog, tmp_path):
    vehicle = catalog.create_vehicle("1234")
    pid = _photo(catalog, tmp_path)
    catalog.add_vehicle_to_photo(pid, vehicle.id)

    catalog.delete_vehicle(vehicle.id)

    assert catalog.get_photo_vehicles(pid) == []
    assert catalog.get_photo(pid) is not None
