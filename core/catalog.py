"""High-level catalogue operations.

:class:`Catalog` is the single entry point the UI (and the scanner) use to talk
to storage.  It wraps :class:`core.database.Database` with friendly methods for
libraries, photos, tags and search, and returns :mod:`core.models` dataclasses.

All methods are safe to call from the worker thread that runs a scan: create a
separate ``Catalog`` instance per thread (each gets its own SQLite connection).
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from . import paths
from .database import Database
from .geo import is_valid
from .models import (
    VEHICLE_TYPES,
    Depot,
    Library,
    Photo,
    Tag,
    TagCategory,
    Vehicle,
    VehicleModel,
    VehicleNumber,
    is_supported,
    now_iso,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Query description
# ---------------------------------------------------------------------------


@dataclass
class PhotoQuery:
    """Declarative description of a gallery query / filter set."""

    library_id: Optional[int] = None
    text: Optional[str] = None
    tag_ids: list[int] = field(default_factory=list)
    tag_match: str = "any"  # "any" or "all"
    untagged: bool = False
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    camera_model: Optional[str] = None
    missing: Optional[bool] = None  # None = ignore, True/False = filter
    has_location: Optional[bool] = None  # None = ignore, True/False = filter
    vehicle_id: Optional[int] = None  # photos linked to this vehicle card
    limit: Optional[int] = None
    offset: int = 0


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


class Catalog:
    def __init__(self, db_path: str | Path | None = None):
        self.db = Database(db_path or paths.database_path())
        self._photo_columns: set[str] | None = None

    def close(self) -> None:
        self.db.close()

    # -- libraries ---------------------------------------------------------
    def list_libraries(self) -> list[Library]:
        rows = self.db.query(
            "SELECT l.*, "
            "  (SELECT COUNT(*) FROM photos p WHERE p.library_id = l.id) AS photo_count "
            "FROM libraries l ORDER BY l.added_at"
        )
        return [
            Library(
                id=r["id"],
                path=r["path"],
                name=r["name"],
                added_at=r["added_at"],
                last_scan=r["last_scan"],
                is_available=bool(r["is_available"]),
                photo_count=r["photo_count"],
            )
            for r in rows
        ]

    def get_library(self, library_id: int) -> Optional[Library]:
        r = self.db.query_one("SELECT * FROM libraries WHERE id = ?", (library_id,))
        if not r:
            return None
        return Library(
            id=r["id"],
            path=r["path"],
            name=r["name"],
            added_at=r["added_at"],
            last_scan=r["last_scan"],
            is_available=bool(r["is_available"]),
        )

    def find_library_by_path(self, path: str | Path) -> Optional[Library]:
        key = str(Path(path).resolve())
        # Paths are compared case-insensitively so the same folder is not added
        # twice because of drive-letter / case differences.
        r = self.db.query_one(
            "SELECT * FROM libraries WHERE py_lower(path) = ?", (key.lower(),)
        )
        if not r:
            return None
        return Library(
            id=r["id"],
            path=r["path"],
            name=r["name"],
            added_at=r["added_at"],
            last_scan=r["last_scan"],
            is_available=bool(r["is_available"]),
        )

    def add_library(self, path: str | Path) -> Library:
        p = Path(path).resolve()
        existing = self.find_library_by_path(p)
        if existing:
            return existing
        cur = self.db.execute(
            "INSERT INTO libraries(path, name, added_at, is_available) VALUES (?, ?, ?, 1)",
            (str(p), p.name or str(p), now_iso()),
        )
        self.db.commit()
        return self.get_library(int(cur.lastrowid))  # type: ignore[return-value]

    def find_overlapping_library(self, path: str | Path) -> Optional[Library]:
        """Return an existing library that contains *path* or is inside it.

        Adding a folder that overlaps an existing library would index the same
        files twice, so the UI refuses it.
        """
        target = Path(path).resolve()
        for library in self.list_libraries():
            root = Path(library.path)
            try:
                if target == root:
                    continue
                if target.is_relative_to(root) or root.is_relative_to(target):
                    return library
            except (OSError, ValueError):
                continue
        return None

    def remove_library(self, library_id: int) -> None:
        self.db.execute("DELETE FROM libraries WHERE id = ?", (library_id,))
        self.db.commit()

    def set_library_availability(self, library_id: int, available: bool) -> None:
        self.db.execute(
            "UPDATE libraries SET is_available = ? WHERE id = ?",
            (1 if available else 0, library_id),
        )
        self.db.commit()

    def relocate_library(self, library_id: int, new_root: str | Path) -> int:
        """Point an existing library at a new folder, remapping photo paths.

        This is the "drive letter changed" case: the folder moved but its
        contents are the same.  Photo rows keep their ids (and therefore their
        tags); only the stored paths are rewritten.  Returns the number of
        photos remapped.
        """
        library = self.get_library(library_id)
        if library is None:
            return 0

        old_root = Path(library.path)
        target = Path(new_root).resolve()
        rows = self.db.query(
            "SELECT id, path FROM photos WHERE library_id = ?", (library_id,)
        )

        remapped = 0
        for row in rows:
            try:
                relative = Path(row["path"]).relative_to(old_root)
            except ValueError:
                continue
            new_path = target / relative
            self.db.execute(
                "UPDATE photos SET path = ?, is_missing = 0 WHERE id = ?",
                (str(new_path), row["id"]),
            )
            remapped += 1

        self.db.execute(
            "UPDATE libraries SET path = ?, name = ?, is_available = 1 WHERE id = ?",
            (str(target), target.name or str(target), library_id),
        )
        self.db.commit()
        return remapped

    def touch_library_scan(self, library_id: int) -> None:
        self.db.execute(
            "UPDATE libraries SET last_scan = ?, is_available = 1 WHERE id = ?",
            (now_iso(), library_id),
        )
        self.db.commit()

    # -- photos ------------------------------------------------------------
    def upsert_photo(
        self,
        library_id: int,
        path: str,
        photo_id: int | None = None,
        lookup_existing: bool = True,
        **fields,
    ) -> int:
        """Insert or update a photo row keyed by ``(library_id, path)``."""
        path = str(path)
        file_name = Path(path).name
        ext = Path(path).suffix.lower().lstrip(".")

        if fields:
            if self._photo_columns is None:
                self._photo_columns = {
                    row[1] for row in self.db.query("PRAGMA table_info(photos)")
                }
            unknown = set(fields) - self._photo_columns
            if unknown:
                raise ValueError(
                    f"Unknown photo column(s): {', '.join(sorted(unknown))}"
                )

        if photo_id is None and lookup_existing:
            existing = self.db.query_one(
                "SELECT id FROM photos WHERE library_id = ? AND path = ?",
                (library_id, path),
            )
            if existing:
                photo_id = int(existing["id"])

        if photo_id is not None:
            fields["is_missing"] = 0
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.db.execute(
                f"UPDATE photos SET {cols} WHERE id = ?",
                (*fields.values(), photo_id),
            )
            return photo_id

        data = {
            "file_name": file_name,
            "ext": ext,
            "date_added": now_iso(),
            "is_missing": 0,
        }
        data.update(fields)
        columns = ", ".join(data)
        placeholders = ", ".join("?" for _ in data)
        cur = self.db.execute(
            f"INSERT INTO photos(library_id, path, {columns}) "
            f"VALUES (?, ?, {placeholders})",
            (library_id, path, *data.values()),
        )
        return int(cur.lastrowid)

    def commit(self) -> None:
        self.db.commit()

    def get_photo(self, photo_id: int) -> Optional[Photo]:
        r = self.db.query_one("SELECT * FROM photos WHERE id = ?", (photo_id,))
        if not r:
            return None
        photo = _row_to_photo(r)
        photo.tags = self.get_photo_tags(photo_id)
        return photo

    def count_photos(self, library_id: int | None = None) -> int:
        if library_id is None:
            r = self.db.query_one("SELECT COUNT(*) AS c FROM photos")
        else:
            r = self.db.query_one(
                "SELECT COUNT(*) AS c FROM photos WHERE library_id = ?", (library_id,)
            )
        return int(r["c"]) if r else 0

    def navigation_counts(self) -> dict[str, int]:
        """Counts for the fixed sidebar sections, in a single query.

        The numbers are deliberately catalogue-wide (not current-query) so the
        navigation stays stable while the user filters the gallery.
        """
        r = self.db.query_one(
            "SELECT "
            "  COUNT(*) AS all_count, "
            "  COALESCE(SUM(CASE WHEN p.is_missing = 1 THEN 1 ELSE 0 END), 0) "
            "    AS missing_count, "
            "  COALESCE(SUM(CASE WHEN p.latitude IS NOT NULL "
            "    AND p.longitude IS NOT NULL THEN 1 ELSE 0 END), 0) "
            "    AS located_count, "
            "  COALESCE(SUM(CASE WHEN NOT EXISTS ("
            "    SELECT 1 FROM photo_tags pt WHERE pt.photo_id = p.id"
            "  ) THEN 1 ELSE 0 END), 0) AS untagged_count, "
            "  (SELECT COUNT(*) FROM vehicles v WHERE v.is_wanted = 1 "
            "    AND v.wanted_done = 0) AS wishlist_count "
            "FROM photos p"
        )
        if not r:
            return {
                "all": 0, "map": 0, "untagged": 0, "missing": 0, "wishlist": 0
            }
        return {
            "all": int(r["all_count"]),
            "map": int(r["located_count"]),
            "untagged": int(r["untagged_count"]),
            "missing": int(r["missing_count"]),
            "wishlist": int(r["wishlist_count"]),
        }

    def search(self, query: PhotoQuery) -> list[Photo]:
        """Return photos matching *query*, ordered by shooting date then name."""
        where: list[str] = []
        params: list = []

        if query.library_id is not None:
            where.append("p.library_id = ?")
            params.append(query.library_id)

        if query.text:
            needle = f"%{query.text.strip().lower()}%"
            where.append(
                "("
                "py_lower(p.file_name) LIKE ? OR py_lower(p.path) LIKE ? OR "
                "py_lower(p.camera_model) LIKE ? OR py_lower(p.lens) LIKE ? OR "
                "EXISTS (SELECT 1 FROM photo_tags pt JOIN tags t ON t.id = pt.tag_id "
                "WHERE pt.photo_id = p.id AND py_lower(t.name) LIKE ?)"
                ")"
            )
            params.extend([needle, needle, needle, needle, needle])

        if query.date_from:
            where.append("p.date_taken >= ?")
            params.append(query.date_from)
        if query.date_to:
            where.append("p.date_taken <= ?")
            params.append(query.date_to + "T23:59:59")

        if query.camera_model:
            where.append("py_lower(p.camera_model) LIKE ?")
            params.append(f"%{query.camera_model.strip().lower()}%")

        if query.missing is not None:
            where.append("p.is_missing = ?")
            params.append(1 if query.missing else 0)

        if query.has_location is not None:
            if query.has_location:
                where.append("p.latitude IS NOT NULL AND p.longitude IS NOT NULL")
            else:
                where.append("(p.latitude IS NULL OR p.longitude IS NULL)")

        if query.untagged:
            where.append(
                "NOT EXISTS (SELECT 1 FROM photo_tags pt WHERE pt.photo_id = p.id)"
            )

        if query.vehicle_id is not None:
            where.append(
                "EXISTS (SELECT 1 FROM vehicle_photos vp "
                "WHERE vp.photo_id = p.id AND vp.vehicle_id = ?)"
            )
            params.append(query.vehicle_id)

        if query.tag_ids:
            placeholders = ", ".join("?" for _ in query.tag_ids)
            if query.tag_match == "all":
                # Every requested tag must be present.
                for tid in query.tag_ids:
                    where.append(
                        "EXISTS (SELECT 1 FROM photo_tags pt WHERE pt.photo_id = p.id "
                        "AND pt.tag_id = ?)"
                    )
                    params.append(tid)
            else:  # any
                where.append(
                    f"p.id IN (SELECT photo_id FROM photo_tags WHERE tag_id IN ({placeholders}))"
                )
                params.extend(query.tag_ids)

        sql = "SELECT p.* FROM photos p"
        if where:
            sql += " WHERE " + " AND ".join(where)
        # Newest photos first; undated files go to the end.
        sql += " ORDER BY (p.date_taken IS NULL), p.date_taken DESC, p.file_name"

        sql += " LIMIT ? OFFSET ?" if query.limit is not None else " LIMIT -1 OFFSET ?"
        if query.limit is not None:
            params.extend([query.limit, query.offset])
        else:
            params.append(query.offset)

        rows = self.db.query(sql, tuple(params))
        return [_row_to_photo(r) for r in rows]

    def iter_all_photos(self, library_id: int) -> list[sqlite3.Row]:
        return self.db.query(
            "SELECT * FROM photos WHERE library_id = ?", (library_id,)
        )

    # -- missing files / relocation ---------------------------------------
    def mark_missing(self, library_id: int, present_paths: set[str]) -> int:
        """Mark photos in *library_id* whose path is not in *present_paths*.

        Returns the number of newly-missing photos.  Used after a scan to flag
        files that disappeared (e.g. an unplugged drive) without deleting them.
        """
        rows = self.db.query(
            "SELECT id, path, is_missing FROM photos WHERE library_id = ?", (library_id,)
        )
        newly = 0
        for r in rows:
            if r["path"] not in present_paths and not r["is_missing"]:
                self.db.execute(
                    "UPDATE photos SET is_missing = 1 WHERE id = ?", (r["id"],)
                )
                newly += 1
        return newly

    def find_relocation(
        self, library_id: int, *, instance_id: str | None, file_name: str,
        size: int | None, content_hash: str | None,
        present_paths: set[str] | None = None,
    ) -> int | None:
        """Try to match a moved file to an existing photo row.

        Strategy, cheapest first: InstanceID → partial content hash → name+size.
        Returns the matching photo id or ``None``.

        A row is eligible when it is *missing* — or, if *present_paths* is
        given, when its path is **not** among the paths seen in the current
        scan.  The latter lets a file that was moved since the last scan be
        reconnected in the *same* pass, before ``mark_missing`` has had a chance
        to flag the old row (which only happens at the end of a scan).
        """

        def eligible(row: sqlite3.Row) -> bool:
            if present_paths is None:
                return bool(row["is_missing"])
            return row["path"] not in present_paths

        def first_match(sql: str, params: tuple) -> int | None:
            for row in self.db.query(sql, params):
                if eligible(row):
                    return int(row["id"])
            return None

        if instance_id:
            found = first_match(
                "SELECT id, path, is_missing FROM photos "
                "WHERE library_id = ? AND instance_id = ?",
                (library_id, instance_id),
            )
            if found is not None:
                return found
        if content_hash:
            found = first_match(
                "SELECT id, path, is_missing FROM photos "
                "WHERE library_id = ? AND content_hash = ?",
                (library_id, content_hash),
            )
            if found is not None:
                return found
        if size is not None:
            found = first_match(
                "SELECT id, path, is_missing FROM photos "
                "WHERE library_id = ? AND file_name = ? AND size_bytes = ?",
                (library_id, file_name, size),
            )
            if found is not None:
                return found
        return None

    def merge_duplicate_photos(self) -> int:
        """Merge photo rows that point at the same image (same content hash).

        Repairs damage left by the historical "move loses the file" bug: a
        moved file ended up as a fresh row (no tags) *plus* the original row
        flagged missing (still carrying the tags).  For every group of rows that
        share a ``content_hash`` we keep a single survivor — preferring a
        present row, then the one with the most tags — move the union of all
        tags onto it, fill any missing metadata from its siblings, and delete the
        extras.  Returns the number of rows removed.

        Safe to run repeatedly: with no duplicates it is a no-op.
        """
        rows = self.db.query(
            "SELECT id, library_id, path, is_missing, content_hash, "
            "width, height, date_taken, camera_make, camera_model, lens, "
            "iso, aperture, shutter, focal_length, latitude, longitude, geo_source "
            "FROM photos WHERE content_hash IS NOT NULL ORDER BY id"
        )
        groups: dict[tuple[int, str], list[sqlite3.Row]] = {}
        for r in rows:
            groups.setdefault((r["library_id"], r["content_hash"]), []).append(r)

        # Tag counts for every photo, so ranking a group does not need a
        # query per row.
        tag_counts: dict[int, int] = {}
        for r in self.db.query(
            "SELECT photo_id, COUNT(*) AS c FROM photo_tags GROUP BY photo_id"
        ):
            tag_counts[int(r["photo_id"])] = int(r["c"])

        # Geotags are handled separately below: they move as one unit.
        meta_fields = [
            "width", "height", "date_taken", "camera_make", "camera_model",
            "lens", "iso", "aperture", "shutter", "focal_length",
        ]

        removed = 0
        for group in groups.values():
            if len(group) < 2:
                continue

            def rank(r: sqlite3.Row) -> tuple:
                # Present first, then richer in tags, then lowest id.
                return (
                    1 if not r["is_missing"] else 0,
                    tag_counts.get(int(r["id"]), 0),
                    -r["id"],
                )

            survivor = max(group, key=rank)
            keep_id = int(survivor["id"])

            # Union of every tag across the group.
            tag_ids: set[int] = set()
            group_ids = [int(r["id"]) for r in group]
            id_placeholders = ", ".join("?" for _ in group_ids)
            for t in self.db.query(
                f"SELECT tag_id FROM photo_tags WHERE photo_id IN ({id_placeholders})",
                group_ids,
            ):
                tag_ids.add(int(t["tag_id"]))

            # Same for vehicle links: collect before the cascade deletes them.
            vehicle_links = [
                (int(v["vehicle_id"]), v["role"])
                for v in self.db.query(
                    f"SELECT vehicle_id, role FROM vehicle_photos "
                    f"WHERE photo_id IN ({id_placeholders})",
                    group_ids,
                )
            ]

            # Fill null metadata on the survivor from any sibling that has it.
            updates: dict[str, object] = {}
            for column in meta_fields:
                if survivor[column] is None:
                    for r in group:
                        if r[column] is not None:
                            updates[column] = r[column]
                            break

            # Take a sibling's location only when the survivor has no decision of
            # its own.  A location the user cleared must not come back.
            if survivor["geo_source"] in (None, "pending", "none"):
                donors = [
                    r for r in group
                    if r["latitude"] is not None and r["longitude"] is not None
                ]
                if donors:
                    donor = max(donors, key=lambda r: r["geo_source"] == "manual")
                    updates.update(
                        latitude=donor["latitude"],
                        longitude=donor["longitude"],
                        geo_source=donor["geo_source"],
                    )
            if updates:
                cols = ", ".join(f"{k} = ?" for k in updates)
                self.db.execute(
                    f"UPDATE photos SET {cols} WHERE id = ?",
                    (*updates.values(), keep_id),
                )

            # Drop the non-survivors; their photo_tags rows cascade away.
            for r in group:
                if int(r["id"]) != keep_id:
                    self.db.execute("DELETE FROM photos WHERE id = ?", (r["id"],))
                    removed += 1

            if tag_ids:
                self.db.executemany(
                    "INSERT OR IGNORE INTO photo_tags(photo_id, tag_id) VALUES (?, ?)",
                    [(keep_id, tid) for tid in tag_ids],
                )
            if vehicle_links:
                self.db.executemany(
                    "INSERT OR IGNORE INTO vehicle_photos(photo_id, vehicle_id, role) "
                    "VALUES (?, ?, ?)",
                    [(keep_id, vid, role) for vid, role in vehicle_links],
                )
            # Only clear "missing" if the image is actually present somewhere.
            if any(not r["is_missing"] for r in group):
                self.db.execute(
                    "UPDATE photos SET is_missing = 0 WHERE id = ?", (keep_id,)
                )

        if removed:
            self.db.commit()
        return removed

    def mark_present(self, photo_id: int) -> None:
        """Clear the ``is_missing`` flag for a photo that was just seen."""
        self.db.execute(
            "UPDATE photos SET is_missing = 0 WHERE id = ? AND is_missing = 1",
            (photo_id,),
        )

    def delete_photo(self, photo_id: int) -> None:
        """Remove a photo from the catalogue (tags and vehicle links cascade).

        The original file on disk is never touched — only the catalogue row and
        its cached thumbnail are deleted.
        """
        row = self.db.query_one(
            "SELECT thumb_name FROM photos WHERE id = ?", (photo_id,)
        )
        if row is not None and row["thumb_name"]:
            thumb_path = paths.thumbnail_cache_dir() / row["thumb_name"]
            try:
                thumb_path.unlink()
            except OSError:
                pass
        # photo_tags and vehicle_photos rows cascade away via ON DELETE CASCADE.
        self.db.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
        self.db.commit()

    # -- geotags -----------------------------------------------------------
    def set_photo_location(
        self, photo_id: int, latitude: float, longitude: float
    ) -> None:
        """Store manually-set coordinates for a photo.

        The ``manual`` source tells the scanner not to overwrite the values when
        the file's EXIF GPS data is re-read on a later scan.
        """
        latitude, longitude = float(latitude), float(longitude)
        if not is_valid(latitude, longitude):
            raise ValueError(
                f"invalid coordinates: {latitude}, {longitude}"
            )
        self.db.execute(
            "UPDATE photos SET latitude = ?, longitude = ?, geo_source = 'manual' "
            "WHERE id = ?",
            (latitude, longitude, photo_id),
        )
        self.db.commit()

    def clear_photo_location(self, photo_id: int) -> None:
        """Remove a photo's geotag (and keep it removed across rescans)."""
        self.db.execute(
            "UPDATE photos SET latitude = NULL, longitude = NULL, "
            "geo_source = 'manual' WHERE id = ?",
            (photo_id,),
        )
        self.db.commit()

    def update_photo_path(self, photo_id: int, new_path: str) -> None:
        self.db.execute(
            "UPDATE photos SET path = ?, file_name = ?, is_missing = 0 WHERE id = ?",
            (str(new_path), Path(new_path).name, photo_id),
        )
        self.db.commit()

    # -- tag categories ----------------------------------------------------
    def list_categories(self) -> list[TagCategory]:
        rows = self.db.query(
            "SELECT * FROM tag_categories ORDER BY sort_order, name"
        )
        return [
            TagCategory(
                id=r["id"],
                name=r["name"],
                color=r["color"],
                is_builtin=bool(r["is_builtin"]),
                sort_order=r["sort_order"],
            )
            for r in rows
        ]

    def create_category(self, name: str, color: str = "#8a8f98") -> TagCategory:
        name = name.strip()
        existing = self.db.query_one(
            "SELECT * FROM tag_categories WHERE py_lower(name) = ?", (name.lower(),)
        )
        if existing:
            return TagCategory(
                id=existing["id"],
                name=existing["name"],
                color=existing["color"],
                is_builtin=bool(existing["is_builtin"]),
                sort_order=existing["sort_order"],
            )
        cur = self.db.execute(
            "INSERT INTO tag_categories(name, color, is_builtin, sort_order) "
            "VALUES (?, ?, 0, (SELECT COALESCE(MAX(sort_order), 0) + 1 FROM tag_categories))",
            (name, color),
        )
        self.db.commit()
        return TagCategory(id=int(cur.lastrowid), name=name, color=color)

    def rename_category(self, category_id: int, new_name: str) -> None:
        self.db.execute(
            "UPDATE tag_categories SET name = ? WHERE id = ?",
            (new_name.strip(), category_id),
        )
        self.db.commit()

    def delete_category(self, category_id: int) -> None:
        # Tags in the category are removed via ON DELETE CASCADE.
        self.db.execute("DELETE FROM tag_categories WHERE id = ?", (category_id,))
        self.db.commit()

    # -- tags --------------------------------------------------------------
    def list_tags(self, category_id: int | None = None) -> list[Tag]:
        if category_id is None:
            rows = self.db.query(
                "SELECT t.*, "
                "  (SELECT COUNT(*) FROM photo_tags pt WHERE pt.tag_id = t.id) AS photo_count "
                "FROM tags t ORDER BY t.name"
            )
        else:
            rows = self.db.query(
                "SELECT t.*, "
                "  (SELECT COUNT(*) FROM photo_tags pt WHERE pt.tag_id = t.id) AS photo_count "
                "FROM tags t WHERE t.category_id = ? ORDER BY t.name",
                (category_id,),
            )
        return [
            Tag(
                id=r["id"],
                category_id=r["category_id"],
                name=r["name"],
                color=r["color"],
                photo_count=r["photo_count"],
            )
            for r in rows
        ]

    def create_tag(self, name: str, category_id: int, color: str | None = None) -> Tag:
        name = name.strip()
        if color is None:
            r = self.db.query_one(
                "SELECT color FROM tag_categories WHERE id = ?", (category_id,)
            )
            color = r["color"] if r else "#8a8f98"
        # Reuse an existing tag with the same name in the category, if any.
        existing = self.db.query_one(
            "SELECT id FROM tags WHERE category_id = ? AND py_lower(name) = ?",
            (category_id, name.lower()),
        )
        if existing:
            return self.get_tag(int(existing["id"]))
        cur = self.db.execute(
            "INSERT INTO tags(category_id, name, color, created_at) VALUES (?, ?, ?, ?)",
            (category_id, name, color, now_iso()),
        )
        self.db.commit()
        return self.get_tag(int(cur.lastrowid))

    def rename_tag(self, tag_id: int, new_name: str) -> None:
        self.db.execute(
            "UPDATE tags SET name = ? WHERE id = ?", (new_name.strip(), tag_id)
        )
        self.db.commit()

    def delete_tag(self, tag_id: int) -> None:
        self.db.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
        self.db.commit()

    def get_tag(self, tag_id: int) -> Tag:
        r = self.db.query_one("SELECT * FROM tags WHERE id = ?", (tag_id,))
        if r is None:
            raise KeyError(f"tag {tag_id} not found")
        return Tag(
            id=r["id"],
            category_id=r["category_id"],
            name=r["name"],
            color=r["color"],
        )

    # Backwards-compatible private alias used by older UI code.
    def _get_tag(self, tag_id: int) -> Tag:
        return self.get_tag(tag_id)

    # -- photo <-> tag -----------------------------------------------------
    def tag_change_counts(self, tag_ids: Iterable[int]) -> tuple[dict[int, int], int]:
        ids = sorted(set(tag_ids))
        queries = []
        params: list[int] = []
        if ids:
            placeholders = ",".join("?" for _ in ids)
            queries.append(
                "SELECT t.id AS tag_id, COUNT(pt.photo_id) AS photo_count "
                "FROM tags t LEFT JOIN photo_tags pt ON pt.tag_id = t.id "
                f"WHERE t.id IN ({placeholders}) GROUP BY t.id"
            )
            params.extend(ids)
        queries.append(
            "SELECT 0 AS tag_id, COUNT(*) AS photo_count FROM photos p "
            "WHERE NOT EXISTS (SELECT 1 FROM photo_tags pt WHERE pt.photo_id = p.id)"
        )
        rows = self.db.query(" UNION ALL ".join(queries), tuple(params))
        counts = {tag_id: 0 for tag_id in ids}
        untagged = 0
        for row in rows:
            if row["tag_id"] == 0:
                untagged = int(row["photo_count"])
            else:
                counts[int(row["tag_id"])] = int(row["photo_count"])
        return counts, untagged

    def get_photo_tags(self, photo_id: int) -> list[Tag]:
        rows = self.db.query(
            "SELECT t.* FROM tags t "
            "JOIN photo_tags pt ON pt.tag_id = t.id "
            "WHERE pt.photo_id = ? ORDER BY t.name",
            (photo_id,),
        )
        return [
            Tag(id=r["id"], category_id=r["category_id"], name=r["name"], color=r["color"])
            for r in rows
        ]

    def set_photo_tags(self, photo_id: int, tag_ids: Iterable[int]) -> None:
        """Replace the full tag set of a photo with *tag_ids*."""
        tag_ids = list(tag_ids)
        self.db.execute("DELETE FROM photo_tags WHERE photo_id = ?", (photo_id,))
        if tag_ids:
            self.db.executemany(
                "INSERT OR IGNORE INTO photo_tags(photo_id, tag_id) VALUES (?, ?)",
                [(photo_id, tid) for tid in tag_ids],
            )
        self.db.commit()

    def add_tag_to_photo(self, photo_id: int, tag_id: int) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO photo_tags(photo_id, tag_id) VALUES (?, ?)",
            (photo_id, tag_id),
        )
        self.db.commit()

    def remove_tag_from_photo(self, photo_id: int, tag_id: int) -> None:
        self.db.execute(
            "DELETE FROM photo_tags WHERE photo_id = ? AND tag_id = ?",
            (photo_id, tag_id),
        )
        self.db.commit()

    def distinct_camera_models(self) -> list[str]:
        rows = self.db.query(
            "SELECT DISTINCT camera_model FROM photos "
            "WHERE camera_model IS NOT NULL AND camera_model != '' "
            "ORDER BY camera_model"
        )
        return [r["camera_model"] for r in rows]

    def photo_ids_for_tag(self, tag_id: int) -> list[int]:
        rows = self.db.query(
            "SELECT photo_id FROM photo_tags WHERE tag_id = ?", (tag_id,)
        )
        return [int(r["photo_id"]) for r in rows]

    # -- vehicle models ----------------------------------------------------
    def create_vehicle_model(
        self,
        name: str,
        vehicle_type: str = "other",
        manufacturer: str | None = None,
        note: str | None = None,
    ) -> VehicleModel:
        name = name.strip()
        if not name:
            raise ValueError("model name must not be empty")
        if vehicle_type not in VEHICLE_TYPES:
            raise ValueError(f"unknown vehicle type: {vehicle_type!r}")
        # Reuse an existing model with the same name and type, if any.
        existing = self.db.query_one(
            "SELECT id FROM vehicle_models "
            "WHERE py_lower(name) = ? AND vehicle_type = ?",
            (name.lower(), vehicle_type),
        )
        if existing:
            return self.get_vehicle_model(int(existing["id"]))
        cur = self.db.execute(
            "INSERT INTO vehicle_models(name, vehicle_type, manufacturer, note, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, vehicle_type, manufacturer, note, now_iso()),
        )
        self.db.commit()
        return self.get_vehicle_model(int(cur.lastrowid))

    def get_vehicle_model(self, model_id: int) -> VehicleModel:
        r = self.db.query_one("SELECT * FROM vehicle_models WHERE id = ?", (model_id,))
        if r is None:
            raise KeyError(f"vehicle model {model_id} not found")
        return _row_to_vehicle_model(r)

    def list_vehicle_models(self, vehicle_type: str | None = None) -> list[VehicleModel]:
        sql = (
            "SELECT m.*, "
            "  (SELECT COUNT(*) FROM vehicles v WHERE v.model_id = m.id) AS vehicle_count "
            "FROM vehicle_models m"
        )
        params: tuple = ()
        if vehicle_type is not None:
            sql += " WHERE m.vehicle_type = ?"
            params = (vehicle_type,)
        sql += " ORDER BY m.name"
        return [_row_to_vehicle_model(r) for r in self.db.query(sql, params)]

    def update_vehicle_model(self, model_id: int, **fields) -> None:
        self._update_fields(
            "vehicle_models", model_id, fields,
            allowed={"name", "vehicle_type", "manufacturer", "note"},
        )

    def delete_vehicle_model(self, model_id: int) -> None:
        # Vehicles keep their card; model_id becomes NULL (ON DELETE SET NULL).
        self.db.execute("DELETE FROM vehicle_models WHERE id = ?", (model_id,))
        self.db.commit()

    # -- depots --------------------------------------------------------------
    def create_depot(
        self,
        name: str,
        city: str | None = None,
        group_name: str | None = None,
    ) -> Depot:
        name = name.strip()
        if not name:
            raise ValueError("depot name must not be empty")
        existing = self.db.query_one(
            "SELECT id FROM depots WHERE py_lower(name) = ? "
            "AND py_lower(COALESCE(city, '')) = ?",
            (name.lower(), (city or "").lower()),
        )
        if existing:
            return self.get_depot(int(existing["id"]))
        cur = self.db.execute(
            "INSERT INTO depots(name, city, group_name, created_at) VALUES (?, ?, ?, ?)",
            (name, city, group_name, now_iso()),
        )
        self.db.commit()
        return self.get_depot(int(cur.lastrowid))

    def get_depot(self, depot_id: int) -> Depot:
        r = self.db.query_one("SELECT * FROM depots WHERE id = ?", (depot_id,))
        if r is None:
            raise KeyError(f"depot {depot_id} not found")
        return _row_to_depot(r)

    def list_depots(self) -> list[Depot]:
        rows = self.db.query(
            "SELECT d.*, "
            "  (SELECT COUNT(*) FROM vehicles v WHERE v.depot_id = d.id) AS vehicle_count "
            "FROM depots d ORDER BY d.group_name, d.name"
        )
        return [_row_to_depot(r) for r in rows]

    def update_depot(self, depot_id: int, **fields) -> None:
        self._update_fields(
            "depots", depot_id, fields, allowed={"name", "city", "group_name"}
        )

    def delete_depot(self, depot_id: int) -> None:
        # Vehicles keep their card; depot_id becomes NULL (ON DELETE SET NULL).
        self.db.execute("DELETE FROM depots WHERE id = ?", (depot_id,))
        self.db.commit()

    # -- vehicles ------------------------------------------------------------
    def create_vehicle(
        self,
        fleet_number: str,
        model_id: int | None = None,
        depot_id: int | None = None,
        city: str | None = None,
        city_confirmed: bool = False,
        notes: str | None = None,
        wanted: bool = False,
    ) -> Vehicle:
        """Create (or reuse) a vehicle card.

        With ``wanted=True`` the card is also placed in the personal «Хочу
        сфотографировать» list.  This is a flag on the same vehicle row that
        photos are linked to — an already existing card is reused, not copied.
        """
        fleet_number = fleet_number.strip()
        if not fleet_number:
            raise ValueError("fleet number must not be empty")
        # Same identity key as the idx_vehicles_unique index: reuse the card
        # instead of failing when the number + depot/city already exists.
        existing = self.db.query_one(
            "SELECT id FROM vehicles WHERE py_lower(fleet_number) = ? "
            "AND COALESCE(depot_id, -city_confirmed) = ? "
            "AND py_lower(COALESCE(city, '')) = ?",
            (
                fleet_number.lower(),
                depot_id if depot_id is not None else -int(city_confirmed),
                (city or "").lower(),
            ),
        )
        if existing:
            vehicle_id = int(existing["id"])
            if wanted:
                return self.set_vehicle_wanted(vehicle_id, True)
            return self.get_vehicle(vehicle_id)
        timestamp = now_iso()
        wanted_order = 0
        if wanted:
            row = self.db.query_one(
                "SELECT COALESCE(MAX(wanted_order), -1) + 1 AS next_order "
                "FROM vehicles WHERE is_wanted = 1"
            )
            wanted_order = int(row["next_order"]) if row else 0
        cur = self.db.execute(
            "INSERT INTO vehicles(model_id, depot_id, fleet_number, city, "
            "city_confirmed, notes, is_wanted, wanted_at, wanted_done, "
            "wanted_done_at, wanted_order, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)",
            (
                model_id, depot_id, fleet_number, city,
                1 if city_confirmed else 0, notes,
                1 if wanted else 0, timestamp if wanted else None,
                wanted_order, timestamp,
            ),
        )
        self.db.commit()
        return self.get_vehicle(int(cur.lastrowid))

    _VEHICLE_SELECT = (
        "SELECT v.*, m.name AS model_name, m.vehicle_type AS vehicle_type, "
        "  d.name AS depot_name, "
        "  (SELECT COUNT(*) FROM vehicle_photos vp WHERE vp.vehicle_id = v.id) "
        "    AS photo_count "
        "FROM vehicles v "
        "LEFT JOIN vehicle_models m ON m.id = v.model_id "
        "LEFT JOIN depots d ON d.id = v.depot_id"
    )

    def get_vehicle(self, vehicle_id: int) -> Vehicle:
        r = self.db.query_one(self._VEHICLE_SELECT + " WHERE v.id = ?", (vehicle_id,))
        if r is None:
            raise KeyError(f"vehicle {vehicle_id} not found")
        return _row_to_vehicle(r)

    def list_vehicles(
        self,
        depot_id: int | None = None,
        model_id: int | None = None,
        text: str | None = None,
        *,
        wanted: bool | None = None,
        photographed: bool | None = None,
        wanted_done: bool | None = None,
    ) -> list[Vehicle]:
        """List vehicle cards filtered by depot/model or a free-text search over
        current and historic numbers, model, depot, group and city.

        ``wanted=True`` limits the result to the «Хочу сфотографировать» list;
        ``wanted_done=True/False`` filters by the manual Todo-style checkbox;
        ``photographed=False/True`` keeps cards without / with linked photos.
        These filters share the very same vehicle rows photos are linked to.
        """
        where: list[str] = []
        params: list = []
        if depot_id is not None:
            where.append("v.depot_id = ?")
            params.append(depot_id)
        if model_id is not None:
            where.append("v.model_id = ?")
            params.append(model_id)
        if wanted is not None:
            where.append("v.is_wanted = ?")
            params.append(1 if wanted else 0)
        if wanted_done is not None:
            where.append("v.wanted_done = ?")
            params.append(1 if wanted_done else 0)
        if photographed is not None:
            exists = (
                "EXISTS (SELECT 1 FROM vehicle_photos vp "
                "WHERE vp.vehicle_id = v.id)"
            )
            where.append(exists if photographed else f"NOT {exists}")
        if text and text.strip():
            needle = f"%{text.strip().lower()}%"
            where.append(
                "("
                "py_lower(v.fleet_number) LIKE ? OR "
                "py_lower(v.city) LIKE ? OR py_lower(m.name) LIKE ? OR "
                "py_lower(d.name) LIKE ? OR py_lower(d.group_name) LIKE ? OR "
                "py_lower(v.notes) LIKE ? OR "
                "EXISTS (SELECT 1 FROM vehicle_numbers vn "
                "WHERE vn.vehicle_id = v.id AND py_lower(vn.fleet_number) LIKE ?)"
                ")"
            )
            params.extend([needle] * 7)
        sql = self._VEHICLE_SELECT
        if where:
            sql += " WHERE " + " AND ".join(where)
        if wanted is True:
            sql += " ORDER BY v.wanted_order, py_lower(v.fleet_number), v.id"
        else:
            sql += " ORDER BY v.fleet_number"
        return [_row_to_vehicle(r) for r in self.db.query(sql, tuple(params))]

    def set_vehicle_wanted(self, vehicle_id: int, wanted: bool) -> Vehicle:
        """Add a vehicle card to / remove it from the photo-wishlist.

        Removing the flag never removes the card, its history or its photo
        links; adding an already wanted card is a no-op that keeps its
        original placement date.  Returns the fresh card.
        """
        vehicle = self.get_vehicle(vehicle_id)
        if vehicle.is_wanted == bool(wanted):
            return vehicle
        timestamp = now_iso()
        if wanted:
            row = self.db.query_one(
                "SELECT COALESCE(MAX(wanted_order), -1) + 1 AS next_order "
                "FROM vehicles WHERE is_wanted = 1"
            )
            next_order = int(row["next_order"]) if row else 0
            # Adding a card (even one that already has photos) always starts
            # as a fresh pending goal: the checkbox, not photo links, decides
            # whether this wishlist entry has been photographed.
            self.db.execute(
                "UPDATE vehicles SET is_wanted = 1, wanted_at = ?, "
                "wanted_done = 0, wanted_done_at = NULL, wanted_order = ?, "
                "updated_at = ? WHERE id = ?",
                (timestamp, next_order, timestamp, vehicle_id),
            )
        else:
            self.db.execute(
                "UPDATE vehicles SET is_wanted = 0, wanted_at = NULL, "
                "wanted_done = 0, wanted_done_at = NULL, wanted_order = 0, "
                "updated_at = ? WHERE id = ?",
                (timestamp, vehicle_id),
            )
        self.db.commit()
        return self.get_vehicle(vehicle_id)

    def set_vehicle_wanted_done(self, vehicle_id: int, done: bool) -> Vehicle:
        """Tick / untick a wishlist goal like a Todo-list checkbox.

        This state is independent from linked photos, so a vehicle that was
        already photographed can be added to the wishlist again and ticked off
        separately.
        """
        vehicle = self.get_vehicle(vehicle_id)
        done = bool(done)
        if vehicle.wanted_done == done:
            return vehicle
        timestamp = now_iso()
        if done:
            self.db.execute(
                "UPDATE vehicles SET wanted_done = 1, wanted_done_at = ?, "
                "updated_at = ? WHERE id = ?",
                (timestamp, timestamp, vehicle_id),
            )
        else:
            self.db.execute(
                "UPDATE vehicles SET wanted_done = 0, wanted_done_at = NULL, "
                "updated_at = ? WHERE id = ?",
                (timestamp, vehicle_id),
            )
        self.db.commit()
        return self.get_vehicle(vehicle_id)

    def reorder_wishlist(self, ordered_ids: list[int]) -> None:
        """Persist a manual order for the wishlist cards.

        IDs that are not wanted (or are omitted) stay at the end in their
        previous relative order, so reordering a filtered subset never loses
        cards from the full list.
        """
        unique: list[int] = []
        seen: set[int] = set()
        for raw_id in ordered_ids:
            vehicle_id = int(raw_id)
            if vehicle_id not in seen:
                seen.add(vehicle_id)
                unique.append(vehicle_id)
        current = [
            int(row["id"])
            for row in self.db.query(
                "SELECT id FROM vehicles WHERE is_wanted = 1 "
                "ORDER BY wanted_order, py_lower(fleet_number), id"
            )
        ]
        wanted_ids = set(current)
        ordered = [vehicle_id for vehicle_id in unique if vehicle_id in wanted_ids]
        ordered.extend(vehicle_id for vehicle_id in current if vehicle_id not in seen)
        timestamp = now_iso()
        self.db.executemany(
            "UPDATE vehicles SET wanted_order = ?, updated_at = ? WHERE id = ?",
            [
                (index, timestamp, vehicle_id)
                for index, vehicle_id in enumerate(ordered)
            ],
        )
        self.db.commit()

    def wishlist_counts(self) -> dict[str, int]:
        """Counts of wanted cards: total, still to photograph, and done."""
        r = self.db.query_one(
            "SELECT COUNT(*) AS total, "
            "  COALESCE(SUM(CASE WHEN v.wanted_done = 1 THEN 1 ELSE 0 END), 0) "
            "    AS done "
            "FROM vehicles v WHERE v.is_wanted = 1"
        )
        total = int(r["total"]) if r else 0
        done = int(r["done"]) if r else 0
        return {"total": total, "pending": total - done, "done": done}

    def update_vehicle(self, vehicle_id: int, **fields) -> None:
        self._update_fields(
            "vehicles", vehicle_id, fields,
            allowed={
                "model_id", "depot_id", "fleet_number", "city",
                "city_confirmed", "notes",
            },
        )
        self.db.execute(
            "UPDATE vehicles SET updated_at = ? WHERE id = ?",
            (now_iso(), vehicle_id),
        )
        self.db.commit()

    def delete_vehicle(self, vehicle_id: int) -> None:
        # vehicle_photos and vehicle_numbers rows cascade away.
        self.db.execute("DELETE FROM vehicles WHERE id = ?", (vehicle_id,))
        self.db.commit()

    def _update_fields(
        self, table: str, row_id: int, fields: dict, allowed: set[str]
    ) -> None:
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown {table} column(s): {', '.join(sorted(unknown))}")
        if "vehicle_type" in fields and fields["vehicle_type"] not in VEHICLE_TYPES:
            raise ValueError(f"unknown vehicle type: {fields['vehicle_type']!r}")
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE {table} SET {cols} WHERE id = ?", (*fields.values(), row_id)
        )
        self.db.commit()

    # -- historic fleet numbers ---------------------------------------------
    def add_vehicle_number(
        self,
        vehicle_id: int,
        fleet_number: str,
        valid_from: str | None = None,
        valid_to: str | None = None,
        note: str | None = None,
    ) -> VehicleNumber:
        fleet_number = fleet_number.strip()
        if not fleet_number:
            raise ValueError("fleet number must not be empty")
        cur = self.db.execute(
            "INSERT INTO vehicle_numbers(vehicle_id, fleet_number, valid_from, valid_to, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (vehicle_id, fleet_number, valid_from, valid_to, note),
        )
        self.db.commit()
        r = self.db.query_one(
            "SELECT * FROM vehicle_numbers WHERE id = ?", (int(cur.lastrowid),)
        )
        return _row_to_vehicle_number(r)

    def list_vehicle_numbers(self, vehicle_id: int) -> list[VehicleNumber]:
        rows = self.db.query(
            "SELECT * FROM vehicle_numbers WHERE vehicle_id = ? "
            "ORDER BY COALESCE(valid_from, '')",
            (vehicle_id,),
        )
        return [_row_to_vehicle_number(r) for r in rows]

    def delete_vehicle_number(self, number_id: int) -> None:
        self.db.execute("DELETE FROM vehicle_numbers WHERE id = ?", (number_id,))
        self.db.commit()

    # -- photo <-> vehicle ---------------------------------------------------
    def _default_photo_role(self, vehicle_id: int) -> str:
        """Role defaults to the vehicle model's type, else ``other``."""
        r = self.db.query_one(
            "SELECT m.vehicle_type FROM vehicles v "
            "JOIN vehicle_models m ON m.id = v.model_id WHERE v.id = ?",
            (vehicle_id,),
        )
        return r["vehicle_type"] if r else "other"

    def add_vehicle_to_photo(
        self, photo_id: int, vehicle_id: int, role: str | None = None
    ) -> None:
        role = role or self._default_photo_role(vehicle_id)
        if role not in VEHICLE_TYPES:
            raise ValueError(f"unknown photo role: {role!r}")
        self.db.execute(
            "INSERT OR REPLACE INTO vehicle_photos(photo_id, vehicle_id, role) "
            "VALUES (?, ?, ?)",
            (photo_id, vehicle_id, role),
        )
        self.db.commit()

    def remove_vehicle_from_photo(self, photo_id: int, vehicle_id: int) -> None:
        self.db.execute(
            "DELETE FROM vehicle_photos WHERE photo_id = ? AND vehicle_id = ?",
            (photo_id, vehicle_id),
        )
        self.db.commit()

    def set_photo_vehicles(
        self, photo_id: int, assignments: Iterable[tuple[int, str | None]]
    ) -> None:
        """Replace the full vehicle set of a photo.

        *assignments* is an iterable of ``(vehicle_id, role)`` pairs; a ``None``
        role falls back to the model's vehicle type.
        """
        self.db.execute("DELETE FROM vehicle_photos WHERE photo_id = ?", (photo_id,))
        rows = []
        for vehicle_id, role in assignments:
            role = role or self._default_photo_role(vehicle_id)
            if role not in VEHICLE_TYPES:
                raise ValueError(f"unknown photo role: {role!r}")
            rows.append((photo_id, vehicle_id, role))
        if rows:
            self.db.executemany(
                "INSERT OR REPLACE INTO vehicle_photos(photo_id, vehicle_id, role) "
                "VALUES (?, ?, ?)",
                rows,
            )
        self.db.commit()

    def get_photo_vehicles(self, photo_id: int) -> list[Vehicle]:
        rows = self.db.query(
            self._VEHICLE_SELECT.replace(
                "SELECT v.*,", "SELECT v.*, vp.role AS photo_role,"
            )
            + " JOIN vehicle_photos vp ON vp.vehicle_id = v.id WHERE vp.photo_id = ? "
              "ORDER BY v.fleet_number",
            (photo_id,),
        )
        return [_row_to_vehicle(r) for r in rows]

    def vehicle_photo_counts(self, vehicle_ids: Iterable[int]) -> dict[int, int]:
        ids = sorted(set(vehicle_ids))
        counts = {vehicle_id: 0 for vehicle_id in ids}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            placeholders = ", ".join("?" for _ in chunk)
            rows = self.db.query(
                "SELECT vehicle_id, COUNT(*) AS c FROM vehicle_photos "
                f"WHERE vehicle_id IN ({placeholders}) GROUP BY vehicle_id",
                tuple(chunk),
            )
            counts.update({int(r["vehicle_id"]): int(r["c"]) for r in rows})
        return counts

    def photos_for_vehicle(self, vehicle_id: int) -> list[Photo]:
        rows = self.db.query(
            "SELECT p.* FROM photos p "
            "JOIN vehicle_photos vp ON vp.photo_id = p.id "
            "WHERE vp.vehicle_id = ? "
            "ORDER BY (p.date_taken IS NULL), p.date_taken DESC, p.file_name",
            (vehicle_id,),
        )
        return [_row_to_photo(r) for r in rows]


# sqlite3.Row is only referenced for typing.


def _row_to_photo(r: sqlite3.Row) -> Photo:
    return Photo(
        id=r["id"],
        library_id=r["library_id"],
        path=r["path"],
        file_name=r["file_name"],
        ext=r["ext"] or "",
        size_bytes=r["size_bytes"],
        mtime=r["mtime"],
        width=r["width"],
        height=r["height"],
        orientation=r["orientation"] if "orientation" in r.keys() else None,
        date_taken=r["date_taken"],
        camera_make=r["camera_make"],
        camera_model=r["camera_model"],
        lens=r["lens"],
        iso=r["iso"],
        aperture=r["aperture"],
        shutter=r["shutter"],
        focal_length=r["focal_length"],
        instance_id=r["instance_id"],
        content_hash=r["content_hash"],
        thumb_name=r["thumb_name"],
        is_missing=bool(r["is_missing"]),
        date_added=r["date_added"],
        latitude=r["latitude"],
        longitude=r["longitude"],
        geo_source=r["geo_source"],
    )


def _row_to_vehicle_model(r: sqlite3.Row) -> VehicleModel:
    return VehicleModel(
        id=r["id"],
        name=r["name"],
        vehicle_type=r["vehicle_type"],
        manufacturer=r["manufacturer"],
        note=r["note"],
        created_at=r["created_at"],
        vehicle_count=r["vehicle_count"] if "vehicle_count" in r.keys() else 0,
    )


def _row_to_depot(r: sqlite3.Row) -> Depot:
    return Depot(
        id=r["id"],
        name=r["name"],
        city=r["city"],
        group_name=r["group_name"],
        created_at=r["created_at"],
        vehicle_count=r["vehicle_count"] if "vehicle_count" in r.keys() else 0,
    )


def _row_to_vehicle(r: sqlite3.Row) -> Vehicle:
    keys = r.keys()
    return Vehicle(
        id=r["id"],
        fleet_number=r["fleet_number"],
        model_id=r["model_id"],
        depot_id=r["depot_id"],
        city=r["city"],
        city_confirmed=bool(r["city_confirmed"]),
        notes=r["notes"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        model_name=r["model_name"] if "model_name" in keys else None,
        depot_name=r["depot_name"] if "depot_name" in keys else None,
        photo_count=r["photo_count"] if "photo_count" in keys else 0,
        photo_role=r["photo_role"] if "photo_role" in keys else None,
        vehicle_type=r["vehicle_type"] if "vehicle_type" in keys else None,
        is_wanted=bool(r["is_wanted"]) if "is_wanted" in keys else False,
        wanted_at=r["wanted_at"] if "wanted_at" in keys else None,
        wanted_done=bool(r["wanted_done"]) if "wanted_done" in keys else False,
        wanted_done_at=(
            r["wanted_done_at"] if "wanted_done_at" in keys else None
        ),
        wanted_order=(
            int(r["wanted_order"]) if "wanted_order" in keys else 0
        ),
    )


def _row_to_vehicle_number(r: sqlite3.Row) -> VehicleNumber:
    return VehicleNumber(
        id=r["id"],
        vehicle_id=r["vehicle_id"],
        fleet_number=r["fleet_number"],
        valid_from=r["valid_from"],
        valid_to=r["valid_to"],
        note=r["note"],
    )


__all__ = ["Catalog", "PhotoQuery", "is_supported"]
