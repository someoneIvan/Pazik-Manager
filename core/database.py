"""SQLite storage layer: connection management and schema.

The catalogue is a single SQLite file.  WAL mode is enabled so the background
scanner thread can write while the UI thread reads.  Each thread gets its own
:class:`Database` instance (and therefore its own connection); SQLite handles
the cross-connection coordination.

The schema is created idempotently and upgraded through a tiny ``PRAGMA
user_version`` migration mechanism, leaving room for future versions.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from .models import VEHICLE_TYPES

SCHEMA_VERSION = 8

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS libraries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    path         TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    last_scan    TEXT,
    is_available INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS photos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    library_id    INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
    path          TEXT NOT NULL,
    file_name     TEXT NOT NULL,
    ext           TEXT,
    size_bytes    INTEGER,
    mtime         REAL,
    width         INTEGER,
    height        INTEGER,
    date_taken    TEXT,
    camera_make   TEXT,
    camera_model  TEXT,
    lens          TEXT,
    iso           TEXT,
    aperture      TEXT,
    shutter       TEXT,
    focal_length  TEXT,
    instance_id   TEXT,
    content_hash  TEXT,
    thumb_name    TEXT,
    latitude      REAL,
    longitude     REAL,
    geo_source    TEXT,
    is_missing    INTEGER NOT NULL DEFAULT 0,
    date_added    TEXT NOT NULL,
    UNIQUE(library_id, path)
);

CREATE INDEX IF NOT EXISTS idx_photos_library   ON photos(library_id);
CREATE INDEX IF NOT EXISTS idx_photos_date       ON photos(date_taken);
CREATE INDEX IF NOT EXISTS idx_photos_instance   ON photos(instance_id);
CREATE INDEX IF NOT EXISTS idx_photos_hash       ON photos(content_hash);
CREATE INDEX IF NOT EXISTS idx_photos_missing    ON photos(library_id, is_missing);

CREATE TABLE IF NOT EXISTS tag_categories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    color       TEXT NOT NULL DEFAULT '#8a8f98',
    is_builtin  INTEGER NOT NULL DEFAULT 0,
    sort_order  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tags (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL REFERENCES tag_categories(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    color       TEXT NOT NULL DEFAULT '#8a8f98',
    created_at  TEXT NOT NULL,
    UNIQUE(category_id, name)
);

CREATE INDEX IF NOT EXISTS idx_tags_category ON tags(category_id);

CREATE TABLE IF NOT EXISTS photo_tags (
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL REFERENCES tags(id)   ON DELETE CASCADE,
    PRIMARY KEY (photo_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_photo_tags_tag ON photo_tags(tag_id);
"""

# v4: transport vehicles as first-class entities.  Kept out of ``_SCHEMA`` so
# that both fresh and pre-v4 catalogues get it through the same migration.
_VEHICLE_TYPES_SQL = ", ".join(f"'{t}'" for t in VEHICLE_TYPES)

_VEHICLES_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS vehicle_models (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    vehicle_type TEXT NOT NULL DEFAULT 'other'
                 CHECK (vehicle_type IN ({_VEHICLE_TYPES_SQL})),
    manufacturer TEXT,
    note         TEXT,
    created_at   TEXT NOT NULL
);
-- The same name may exist for different types (a tram and a bus "T3"),
-- so uniqueness is name + type.  py_lower makes Cyrillic case-insensitive.
CREATE UNIQUE INDEX IF NOT EXISTS idx_models_name_type
    ON vehicle_models(py_lower(name), vehicle_type);

CREATE TABLE IF NOT EXISTS depots (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    city       TEXT,
    group_name TEXT,             -- parent holding, e.g. «Мосгортранс»
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_depots_name_city
    ON depots(py_lower(name), py_lower(COALESCE(city, '')));

CREATE TABLE IF NOT EXISTS vehicles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    model_id        INTEGER REFERENCES vehicle_models(id) ON DELETE SET NULL,
    depot_id        INTEGER REFERENCES depots(id)        ON DELETE SET NULL,
    fleet_number    TEXT NOT NULL,
    city            TEXT,
    city_confirmed  INTEGER NOT NULL DEFAULT 0,
    notes           TEXT,
    is_wanted       INTEGER NOT NULL DEFAULT 0,  -- in the «хочу сфотографировать» list
    wanted_at       TEXT,                         -- when it was added to that list
    wanted_done     INTEGER NOT NULL DEFAULT 0,  -- Todo-style «сфотографировано» tick
    wanted_done_at  TEXT,                         -- when it was ticked off
    wanted_order    INTEGER NOT NULL DEFAULT 0,  -- manual drag-and-drop position
    created_at      TEXT NOT NULL,
    updated_at      TEXT
);
-- Card identity: fleet number + depot (or city when no depot is known).
-- "1234" in two depots are two vehicles; the same "1234" twice is a duplicate.
-- The COALESCE anchor keeps unknown-city cards (0) apart from confirmed-city
-- cards (-1); real depot ids are >= 1, so the ranges never collide.
CREATE UNIQUE INDEX IF NOT EXISTS idx_vehicles_unique
    ON vehicles(
        py_lower(fleet_number),
        COALESCE(depot_id, -city_confirmed),
        py_lower(COALESCE(city, ''))
    );
CREATE INDEX IF NOT EXISTS idx_vehicles_depot ON vehicles(depot_id);
CREATE INDEX IF NOT EXISTS idx_vehicles_model ON vehicles(model_id);
CREATE INDEX IF NOT EXISTS idx_vehicles_wanted ON vehicles(is_wanted, wanted_at);

-- Historic fleet numbers (renumbering): the tram photographed as "0314" in
-- 2008 and as "5314" today is one card with two validity periods.
CREATE TABLE IF NOT EXISTS vehicle_numbers (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id   INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    fleet_number TEXT NOT NULL,
    valid_from   TEXT,           -- "2008", "2008-05", "2008-05-12"; compares as text
    valid_to     TEXT,
    note         TEXT,
    CHECK (valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to)
);
CREATE INDEX IF NOT EXISTS idx_vehicle_numbers_num
    ON vehicle_numbers(py_lower(fleet_number));
CREATE INDEX IF NOT EXISTS idx_vehicle_numbers_vehicle ON vehicle_numbers(vehicle_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_vehicle_numbers_open
    ON vehicle_numbers(vehicle_id, fleet_number, COALESCE(valid_to, '9999'));

-- Photo <-> vehicle, many-to-many: a parade shot may show several units.
-- ``role`` is the transport type shown (shares the VEHICLE_TYPES vocabulary),
-- so urban and mainline rail photos are classified with the same mechanism.
CREATE TABLE IF NOT EXISTS vehicle_photos (
    photo_id   INTEGER NOT NULL REFERENCES photos(id)    ON DELETE CASCADE,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id)  ON DELETE CASCADE,
    role       TEXT NOT NULL DEFAULT 'other'
               CHECK (role IN ({_VEHICLE_TYPES_SQL})),
    PRIMARY KEY (photo_id, vehicle_id)
);
CREATE INDEX IF NOT EXISTS idx_vehicle_photos_vehicle ON vehicle_photos(vehicle_id);
"""

#: Built-in tag categories, seeded on first run.  Names are localised for the
#: target audience (transport photographers); users can freely add their own.
#: (The shooting date is *not* a tag category — the gallery groups by date
#: directly, so a dedicated "Дата съёмки" category is intentionally absent.)
BUILTIN_CATEGORIES: list[tuple[str, str]] = [
    ("Транспортное средство", "#4f8cff"),
    ("Модель", "#7c5cff"),
    ("Бортовой номер", "#00b3a4"),
    ("Парк / Предприятие", "#ff8a3d"),
    ("Город", "#3ddc84"),
    ("Поездка", "#ff5c8a"),
    ("Пользовательские теги", "#8a8f98"),
]


class Database:
    """A thread-local connection to the catalogue database."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        # ``check_same_thread=False`` lets us keep one connection per Database
        # instance; the instance itself is never shared between threads.
        self.conn = sqlite3.connect(
            self.path, check_same_thread=False, timeout=10.0
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        # Wait instead of failing when the scanner thread holds a write lock.
        self.conn.execute("PRAGMA busy_timeout = 10000")
        # SQLite's built-in LOWER/LIKE only fold ASCII; register a Python
        # implementation so Cyrillic search is case-insensitive too.
        self.conn.create_function(
            "py_lower", 1, lambda value: value.lower() if isinstance(value, str) else value,
            deterministic=True,  # required for the expression indexes in v4
        )
        self._lock = threading.RLock()
        self._create_schema()

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- low level ---------------------------------------------------------
    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, params)

    def executemany(self, sql: str, seq) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.executemany(sql, seq)

    def commit(self) -> None:
        with self._lock:
            self.conn.commit()

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    # -- schema / migrations ----------------------------------------------
    def _create_schema(self) -> None:
        with self._lock:
            self.conn.executescript(_SCHEMA)
            current = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if current < SCHEMA_VERSION:
                self._migrate(current, SCHEMA_VERSION)
                self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.conn.commit()
        self._seed_builtin_categories()

    def _migrate(self, from_version: int, to_version: int) -> None:
        """Apply incremental migrations.

        Add new ``if from_version <= N < to_version`` blocks here as the schema
        evolves. Migrations must be idempotent-friendly.
        """
        # v2: drop the old built-in "Дата съёмки" tag category.  The gallery now
        # groups photos by shooting date directly, so the category is obsolete.
        # ON DELETE CASCADE removes any tags (and photo_tags) it contained.
        if from_version <= 1 < to_version:
            self.conn.execute(
                "DELETE FROM tag_categories WHERE name = ? AND is_builtin = 1",
                ("Дата съёмки",),
            )

        # v3: store geotags (EXIF-derived or set manually in the UI).
        if from_version <= 2 < to_version:
            columns = {
                row[1]
                for row in self.conn.execute("PRAGMA table_info(photos)").fetchall()
            }
            for name, declaration in (
                ("latitude", "REAL"),
                ("longitude", "REAL"),
                ("geo_source", "TEXT"),
            ):
                if name not in columns:
                    self.conn.execute(
                        f"ALTER TABLE photos ADD COLUMN {name} {declaration}"
                    )
            # Photos indexed before v3 never had their EXIF location read.  Mark
            # them so the next scan reads it once (see Scanner._process_file).
            self.conn.execute(
                "UPDATE photos SET geo_source = 'pending' WHERE geo_source IS NULL"
            )

        # v4: vehicle cards, models, depots, number history and photo links.
        if from_version <= 3 < to_version:
            self.conn.executescript(_VEHICLES_SCHEMA)

        # v5: keep only the fields used by the simplified vehicle card.
        if from_version <= 4 < to_version:
            columns = {
                row[1]
                for row in self.conn.execute("PRAGMA table_info(vehicles)").fetchall()
            }
            if "vin" in columns:
                self.conn.execute("DROP INDEX IF EXISTS idx_vehicles_vin")
            for name in ("vin", "year_built", "year_withdrawn", "status"):
                if name in columns:
                    self.conn.execute(f"ALTER TABLE vehicles DROP COLUMN {name}")

        # v6: EXIF orientation, so portrait photos can get portrait thumbnails.
        # NULL means "not read yet" — the scanner re-reads the metadata once
        # and stores the tag value, or 0 when the file has no Orientation tag.
        if from_version <= 5 < to_version:
            columns = {
                row[1]
                for row in self.conn.execute("PRAGMA table_info(photos)").fetchall()
            }
            if "orientation" not in columns:
                self.conn.execute(
                    "ALTER TABLE photos ADD COLUMN orientation INTEGER"
                )

        # v7: a personal «want to photograph» flag on the very same vehicle
        # cards that photos are linked to.  No second vehicle database: a
        # wishlist entry is a vehicle, and photo links make it «снято».
        if from_version <= 6 < to_version:
            columns = {
                row[1]
                for row in self.conn.execute("PRAGMA table_info(vehicles)").fetchall()
            }
            if "is_wanted" not in columns:
                self.conn.execute(
                    "ALTER TABLE vehicles ADD COLUMN is_wanted INTEGER NOT NULL DEFAULT 0"
                )
            if "wanted_at" not in columns:
                self.conn.execute("ALTER TABLE vehicles ADD COLUMN wanted_at TEXT")
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_vehicles_wanted "
                "ON vehicles(is_wanted, wanted_at)"
            )

        # v8: manual Todo-style completion and ordering for the wishlist.
        # Previously «снято» was derived from photo links; preserve that state
        # once by copying it into ``wanted_done``, after which the checkbox is
        # the single source of truth and already-photographed cards can be
        # added as fresh pending goals.
        if from_version <= 7 < to_version:
            columns = {
                row[1]
                for row in self.conn.execute("PRAGMA table_info(vehicles)").fetchall()
            }
            for name, declaration in (
                ("wanted_done", "INTEGER NOT NULL DEFAULT 0"),
                ("wanted_done_at", "TEXT"),
                ("wanted_order", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    self.conn.execute(
                        f"ALTER TABLE vehicles ADD COLUMN {name} {declaration}"
                    )
            self.conn.execute(
                "UPDATE vehicles SET wanted_done = 1, "
                "  wanted_done_at = COALESCE(wanted_at, updated_at, created_at) "
                "WHERE is_wanted = 1 AND EXISTS ("
                "  SELECT 1 FROM vehicle_photos vp WHERE vp.vehicle_id = vehicles.id)"
            )
            # Give already wanted cards a stable initial order (pending first,
            # then by fleet number — matching the old list presentation).
            wanted_rows = self.conn.execute(
                "SELECT id FROM vehicles WHERE is_wanted = 1 "
                "ORDER BY wanted_done, py_lower(fleet_number), id"
            ).fetchall()
            for index, row in enumerate(wanted_rows):
                self.conn.execute(
                    "UPDATE vehicles SET wanted_order = ? WHERE id = ?",
                    (index, row[0]),
                )

    def _seed_builtin_categories(self) -> None:
        with self._lock:
            for order, (name, color) in enumerate(BUILTIN_CATEGORIES):
                self.conn.execute(
                    "INSERT OR IGNORE INTO tag_categories(name, color, is_builtin, sort_order)"
                    " VALUES (?, ?, 1, ?)",
                    (name, color, order),
                )
            self.conn.commit()
