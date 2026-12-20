"""Recursive library scanner.

Walks a library directory tree, discovers supported photos, reads their
metadata, generates thumbnails and records everything in the catalogue — all
without touching the original files.

The scanner is designed to run on a background thread.  The caller creates a
:class:`~core.catalog.Catalog` (and therefore a SQLite connection) for the
worker thread and passes it in; progress is reported through a callback and the
work can be cancelled cooperatively.

Performance notes:

* Files whose size and mtime are unchanged are skipped entirely, so rescanning a
  large library is cheap and RAW previews are not decoded again.
* Metadata is only rewritten when a file changed or its metadata is missing.
* Rows are committed in batches, which keeps the UI's connection responsive.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import exiftool, identification, metadata, thumbnail
from .catalog import Catalog
from .models import RASTER_EXTENSIONS, Library, is_supported

log = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]  # (done, total, current_path)
CancelCheck = Callable[[], bool]

#: Directories that never contain user photos and slow scans down.
SKIP_DIRS = {
    "$RECYCLE.BIN",
    "System Volume Information",
    "@eaDir",            # Synology thumbnails
    ".thumbnails",
    ".git",
    "__pycache__",
}

#: Commit accumulated rows every N files.
COMMIT_EVERY = 200


@dataclass
class ScanResult:
    library_id: int
    found: int = 0
    added: int = 0
    updated: int = 0
    skipped: int = 0
    relocated: int = 0
    missing: int = 0
    errors: int = 0
    cancelled: bool = False
    duration: float = 0.0
    error_messages: list[str] = field(default_factory=list)


class Scanner:
    def __init__(
        self,
        catalog: Catalog,
        progress: Optional[ProgressCallback] = None,
        cancel_check: Optional[CancelCheck] = None,
    ):
        self.catalog = catalog
        self.progress = progress
        self.cancel_check = cancel_check

    # -- public API --------------------------------------------------------
    def scan_library(
        self,
        library: Library,
        make_thumbnails: bool = True,
        regenerate_thumbnails: bool = False,
    ) -> ScanResult:
        result = ScanResult(library_id=library.id)
        start = time.perf_counter()
        root = Path(library.path)

        if not root.exists():
            self.catalog.set_library_availability(library.id, False)
            result.errors += 1
            result.error_messages.append(f"Каталог недоступен: {root}")
            result.duration = time.perf_counter() - start
            return result

        self.catalog.set_library_availability(library.id, True)

        files, walk_errors = self._discover(root)
        result.found = len(files)
        result.errors += len(walk_errors)
        result.error_messages.extend(walk_errors)
        total = len(files)
        self._report(0, total, "")

        # The full set of paths present in this scan.  Computed up-front so the
        # relocation logic can tell a moved file (old path absent here) from a
        # still-in-place one, within the same pass — before ``mark_missing`` runs
        # at the end and flags the old row.
        present_paths: set[str] = {str(path) for path in files}

        self._scan_files(
            library,
            files,
            result,
            make_thumbnails=make_thumbnails,
            regenerate_thumbnails=regenerate_thumbnails,
            present_paths=present_paths,
        )
        self.catalog.commit()

        # Only reconcile missing files after a *complete* scan: a cancelled scan
        # must never flag thousands of photos as missing.
        if not result.cancelled:
            result.missing = self.catalog.mark_missing(library.id, present_paths)
            self.catalog.touch_library_scan(library.id)

        result.duration = time.perf_counter() - start
        self._report(total, total, "")
        return result

    # -- partial scan (the photos currently shown in the UI) ----------------
    def scan_paths(
        self,
        library: Library,
        paths: list[str],
        make_thumbnails: bool = True,
        regenerate_thumbnails: bool = False,
    ) -> ScanResult:
        """Re-read an explicit set of files instead of the whole library.

        Used when the gallery is filtered (tag, search, ...) and the user asks
        to refresh what they see: only these files get their metadata and
        thumbnails updated.  Unlike :meth:`scan_library` this never walks the
        directory tree — it neither discovers new files nor flags photos
        outside *paths* as missing.
        """
        result = ScanResult(library_id=library.id)
        start = time.perf_counter()
        total = len(paths)
        self._report(0, total, "")
        present_paths = {str(p) for p in paths}

        files = [Path(raw) for raw in paths]
        self._scan_files(
            library,
            files,
            result,
            make_thumbnails=make_thumbnails,
            regenerate_thumbnails=regenerate_thumbnails,
            present_paths=present_paths,
            targeted=True,
        )
        self.catalog.commit()
        result.duration = time.perf_counter() - start
        self._report(total, total, "")
        return result

    def _scan_files(
        self,
        library: Library,
        files: list[Path],
        result: ScanResult,
        make_thumbnails: bool,
        regenerate_thumbnails: bool,
        present_paths: set[str],
        targeted: bool = False,
    ) -> None:
        rows = self.catalog.db.query(
            "SELECT id, path, size_bytes, mtime, thumb_name, width, date_taken, "
            "content_hash, is_missing, geo_source, orientation FROM photos "
            "WHERE library_id = ?",
            (library.id,),
        )
        rows_by_path = {row["path"]: row for row in rows}
        rows_by_id = {int(row["id"]): row for row in rows}
        total = len(files)

        for start in range(0, total, exiftool.METADATA_BATCH_SIZE):
            batch = files[start:start + exiftool.METADATA_BATCH_SIZE]
            pending = []
            for offset, path in enumerate(batch):
                index = start + offset + 1
                if self._cancelled():
                    result.cancelled = True
                    break
                self._report(index, total, str(path))
                try:
                    task = self._prepare_file(
                        library,
                        path,
                        result,
                        rows_by_path,
                        make_thumbnails=make_thumbnails,
                        regenerate_thumbnails=regenerate_thumbnails,
                        targeted=targeted,
                    )
                    if task is not None:
                        task["index"] = index
                        pending.append(task)
                except Exception as exc:  # pragma: no cover - defensive
                    result.errors += 1
                    result.error_messages.append(f"{path}: {exc}")
                    log.exception("Failed to process %s", path)

            if result.cancelled:
                break

            metadata_by_path = self._read_metadata_batch(
                [task["path"] for task in pending]
            )
            for task in pending:
                index = task["index"]
                if self._cancelled():
                    result.cancelled = True
                    break
                try:
                    self._process_file(
                        library,
                        task,
                        metadata_by_path.get(str(task["path"]), {}),
                        result,
                        rows_by_path,
                        rows_by_id,
                        make_thumbnails=make_thumbnails,
                        regenerate_thumbnails=regenerate_thumbnails,
                        present_paths=present_paths,
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    result.errors += 1
                    result.error_messages.append(f"{task['path']}: {exc}")
                    log.exception("Failed to process %s", task["path"])
                if index % COMMIT_EVERY == 0:
                    self.catalog.commit()
            if result.cancelled:
                break

    # -- discovery ---------------------------------------------------------
    def _discover(self, root: Path) -> tuple[list[Path], list[str]]:
        found: list[Path] = []
        errors: list[str] = []

        def on_error(exc: OSError) -> None:
            errors.append(str(exc))

        for dirpath, dirnames, filenames in os.walk(root, onerror=on_error):
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".") and d not in SKIP_DIRS
            ]
            for name in filenames:
                if name.startswith("."):
                    continue
                if is_supported(name):
                    found.append(Path(dirpath) / name)

        found.sort(key=lambda p: str(p).lower())
        return found, errors

    # -- per-file ----------------------------------------------------------
    def _prepare_file(
        self,
        library: Library,
        path: Path,
        result: ScanResult,
        rows_by_path: dict,
        make_thumbnails: bool,
        regenerate_thumbnails: bool,
        targeted: bool,
    ) -> Optional[dict]:
        if targeted and not path.is_file():
            self.catalog.db.execute(
                "UPDATE photos SET is_missing = 1 WHERE library_id = ? AND path = ?",
                (library.id, str(path)),
            )
            result.missing += 1
            return None

        signature = identification.file_signature(path)
        if signature is None:
            return None
        size, mtime = signature
        if targeted:
            result.found += 1

        row = rows_by_path.get(str(path))
        photo_id = int(row["id"]) if row is not None else None
        changed = True
        thumb_outdated = False
        if row is not None:
            changed = self._content_changed(row, size, mtime)
            ext = path.suffix.lower().lstrip(".")
            can_read_metadata = ext in RASTER_EXTENSIONS or exiftool.is_available()
            needs_metadata = can_read_metadata and (
                row["width"] is None
                or row["geo_source"] == "pending"
                or row["orientation"] is None
            )
            thumb_outdated = (
                make_thumbnails
                and row["thumb_name"] is not None
                and row["thumb_name"]
                != f"{thumbnail.cache_name(path, size, mtime, row['orientation'] if row else None)}.jpg"
            )
            if (
                not changed
                and not needs_metadata
                and not regenerate_thumbnails
                and not thumb_outdated
            ):
                if row["is_missing"]:
                    self.catalog.mark_present(photo_id)
                    result.updated += 1
                else:
                    result.skipped += 1
                return None
            result.updated += 1

        return {
            "path": path,
            "size": size,
            "mtime": mtime,
            "row": row,
            "photo_id": photo_id,
            "changed": changed,
            "thumb_outdated": thumb_outdated,
        }

    def _process_file(
        self,
        library: Library,
        task: dict,
        extracted_metadata: dict,
        result: ScanResult,
        rows_by_path: dict,
        rows_by_id: dict,
        make_thumbnails: bool,
        regenerate_thumbnails: bool,
        present_paths: set[str],
    ) -> None:
        path = task["path"]
        size, mtime = task["size"], task["mtime"]
        row = task["row"]
        photo_id = task["photo_id"]
        changed = task["changed"]
        thumb_outdated = task["thumb_outdated"]

        if photo_id is None:
            photo_id = self._maybe_relocate(
                library, path, size, result, present_paths
            )
            if photo_id is not None:
                row = rows_by_id.get(photo_id)
                if row is not None:
                    rows_by_path.pop(row["path"], None)
                    rows_by_path[str(path)] = row

        fields: dict = {"size_bytes": size, "mtime": mtime}
        meta = dict(extracted_metadata)
        has_metadata = bool(meta)
        latitude = meta.pop("latitude", None)
        longitude = meta.pop("longitude", None)
        fields.update(meta)

        current_row = rows_by_id.get(photo_id) if photo_id is not None else None
        manual_geo = current_row is not None and current_row["geo_source"] == "manual"
        if has_metadata and not manual_geo:
            located = latitude is not None and longitude is not None
            fields["latitude"] = latitude if located else None
            fields["longitude"] = longitude if located else None
            fields["geo_source"] = "exif" if located else "none"

        if has_metadata and "orientation" not in fields:
            fields["orientation"] = 0

        if photo_id is None:
            fields["content_hash"] = identification.partial_hash(path)
            if make_thumbnails:
                thumb = thumbnail.get_thumbnail(
                    path, size, mtime, orientation=fields.get("orientation")
                )
                if thumb:
                    fields["thumb_name"] = thumb.name
            saved_id = self.catalog.upsert_photo(
                library.id, str(path), lookup_existing=False, **fields
            )
            self._remember_photo_row(
                rows_by_path, rows_by_id, row, saved_id, path, fields
            )
            result.added += 1
            return

        if changed or not row or not row["content_hash"]:
            fields["content_hash"] = identification.partial_hash(path)

        if make_thumbnails and (
            regenerate_thumbnails
            or changed
            or thumb_outdated
            or not (row and row["thumb_name"])
        ):
            thumb = thumbnail.get_thumbnail(
                path,
                size,
                mtime,
                force=regenerate_thumbnails or changed,
                orientation=fields.get("orientation"),
            )
            if thumb:
                fields["thumb_name"] = thumb.name

        saved_id = self.catalog.upsert_photo(
            library.id,
            str(path),
            photo_id=photo_id,
            lookup_existing=False,
            **fields,
        )
        self._remember_photo_row(
            rows_by_path, rows_by_id, row, saved_id, path, fields
        )

    @staticmethod
    def _remember_photo_row(rows_by_path, rows_by_id, row, photo_id, path, fields) -> None:
        updated = dict(row) if row is not None else {}
        updated.update({"id": photo_id, "path": str(path), "is_missing": 0})
        updated.update(fields)
        rows_by_path[str(path)] = updated
        rows_by_id[photo_id] = updated

    def _read_metadata_batch(self, paths: list[Path]) -> dict[str, dict]:
        if not paths:
            return {}
        try:
            extracted = metadata.extract_many(paths)
        except Exception as exc:  # pragma: no cover - defensive
            log.debug("Batch metadata extraction failed: %s", exc)
            return {}
        result = {}
        for path in paths:
            try:
                result[str(path)] = extracted[str(path)].non_empty()
            except Exception as exc:  # pragma: no cover - defensive
                log.debug("Metadata extraction failed for %s: %s", path, exc)
                result[str(path)] = {}
        return result

    def _maybe_relocate(
        self, library: Library, path: Path, size: int, result: ScanResult,
        present_paths: set[str],
    ) -> Optional[int]:
        """Reconnect a moved file to its existing row so its tags survive.

        A candidate is any row in this library whose path is *not* among the
        files seen in the current scan (i.e. the file left its old location).
        The cheap name+size pre-filter runs before the hash is computed.
        """
        rows = self.catalog.db.query(
            "SELECT id, path FROM photos "
            "WHERE library_id = ? AND file_name = ? AND size_bytes = ?",
            (library.id, path.name, size),
        )
        if not any(row["path"] not in present_paths for row in rows):
            return None

        content_hash = identification.partial_hash(path)
        new_id = self.catalog.find_relocation(
            library.id,
            instance_id=None,
            file_name=path.name,
            size=size,
            content_hash=content_hash,
            present_paths=present_paths,
        )
        if new_id is not None:
            self.catalog.update_photo_path(new_id, str(path))
            result.relocated += 1
            return new_id
        return None

    @staticmethod
    def _content_changed(row, size: int, mtime: float) -> bool:
        if row["size_bytes"] != size:
            return True
        return abs((row["mtime"] or 0) - mtime) > 1.0

    # -- helpers -----------------------------------------------------------
    def _cancelled(self) -> bool:
        return bool(self.cancel_check and self.cancel_check())

    def _report(self, done: int, total: int, current: str) -> None:
        if self.progress:
            try:
                self.progress(done, total, current)
            except Exception:  # pragma: no cover - never let UI errors break scan
                log.exception("Progress callback failed")