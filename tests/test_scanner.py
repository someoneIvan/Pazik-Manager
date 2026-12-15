"""Tests for the recursive scanner."""

from __future__ import annotations

from pathlib import Path

from core.catalog import Catalog, PhotoQuery
from core.scanner import Scanner
from tests.conftest import make_jpeg


def _build_tree(root):
    make_jpeg(root / "2020" / "a.jpg", exif_datetime="2020:05:01 12:00:00")
    make_jpeg(root / "2020" / "nested" / "b.jpg", exif_datetime="2020:05:02 09:30:00")
    make_jpeg(root / "2021" / "c.png".replace("png", "jpg"))
    # Ignored files:
    (root / "notes.txt").write_text("ignore me")
    (root / ".hidden").mkdir()
    make_jpeg(root / ".hidden" / "secret.jpg")


def test_scan_finds_supported_only(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    _build_tree(tmp_path)
    result = Scanner(catalog).scan_library(lib)
    assert result.found == 3
    assert result.added == 3
    assert catalog.count_photos(lib.id) == 3


def test_rescan_no_duplicates(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "a.jpg")
    Scanner(catalog).scan_library(lib)
    first = catalog.count_photos(lib.id)
    result = Scanner(catalog).scan_library(lib)
    assert first == 1
    assert catalog.count_photos(lib.id) == 1
    assert result.added == 0


def test_scan_detects_missing(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    a = make_jpeg(tmp_path / "a.jpg")
    make_jpeg(tmp_path / "b.jpg")
    Scanner(catalog).scan_library(lib)
    a.unlink()
    result = Scanner(catalog).scan_library(lib)
    assert result.missing == 1
    missing = catalog.search(PhotoQuery(missing=True))
    assert [p.file_name for p in missing] == ["a.jpg"]


def test_scan_reads_date(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "dated.jpg", exif_datetime="2019:03:04 15:16:17")
    Scanner(catalog).scan_library(lib)
    photo = catalog.search(PhotoQuery())[0]
    assert photo.date_taken is not None
    assert photo.date_taken.startswith("2019-03-04T15:16:17")


def test_scan_handles_unavailable_library(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path / "does_not_exist")
    result = Scanner(catalog).scan_library(lib)
    assert result.errors >= 1
    assert catalog.get_library(lib.id).is_available is False


def test_rescan_skips_unchanged_files(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "a.jpg")
    make_jpeg(tmp_path / "b.jpg")
    Scanner(catalog).scan_library(lib)

    result = Scanner(catalog).scan_library(lib)
    assert result.skipped == 2
    assert result.added == 0
    assert result.updated == 0


def test_rescan_does_not_reextract_metadata(catalog: Catalog, tmp_path, monkeypatch):
    """Unchanged files must not pay the (expensive) metadata cost again."""
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "a.jpg")
    Scanner(catalog).scan_library(lib)

    calls: list = []

    def fail_extract(paths):
        calls.extend(paths)
        raise AssertionError("metadata should not be re-read")

    monkeypatch.setattr("core.scanner.metadata.extract_many", fail_extract)
    result = Scanner(catalog).scan_library(lib)
    assert result.skipped == 1
    assert calls == []


def test_rescan_updates_changed_file(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    path = tmp_path / "changing.jpg"
    make_jpeg(path, size=(800, 600))
    Scanner(catalog).scan_library(lib)

    make_jpeg(path, size=(200, 150), color=(1, 2, 3))
    result = Scanner(catalog).scan_library(lib)
    assert result.updated == 1
    assert catalog.count_photos(lib.id) == 1


def test_scan_imports_exif_location_and_keeps_manual_edits(
    catalog: Catalog, tmp_path, monkeypatch
):
    from core.metadata import PhotoMetadata

    lib = catalog.add_library(tmp_path)
    path = make_jpeg(tmp_path / "geo.jpg")
    monkeypatch.setattr(
        "core.scanner.metadata.extract_many",
        lambda paths: {
            str(path): PhotoMetadata(width=800, height=600, latitude=10.0,
                                     longitude=20.0)
            for path in paths
        },
    )
    Scanner(catalog).scan_library(lib)

    photo = catalog.search(PhotoQuery())[0]
    assert (photo.latitude, photo.longitude) == (10.0, 20.0)
    assert photo.geo_source == "exif"

    # A manual correction must survive a later (changed-file) rescan.
    catalog.set_photo_location(photo.id, 55.7558, 37.6173)
    make_jpeg(path, size=(640, 480), color=(1, 2, 3))
    Scanner(catalog).scan_library(lib)

    updated = catalog.get_photo(photo.id)
    assert (updated.latitude, updated.longitude) == (55.7558, 37.6173)
    assert updated.geo_source == "manual"


def test_pending_geo_rows_are_read_once(catalog: Catalog, tmp_path, monkeypatch):
    """Photos indexed before geotags existed get their EXIF location on rescan."""
    from core.metadata import PhotoMetadata

    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "old.jpg")
    Scanner(catalog).scan_library(lib)
    pid = catalog.search(PhotoQuery())[0].id
    catalog.db.execute(
        "UPDATE photos SET geo_source = 'pending', latitude = NULL, longitude = NULL "
        "WHERE id = ?",
        (pid,),
    )
    catalog.commit()

    monkeypatch.setattr(
        "core.scanner.metadata.extract_many",
        lambda paths: {
            str(path): PhotoMetadata(width=800, height=600, latitude=10.0,
                                     longitude=20.0)
            for path in paths
        },
    )
    Scanner(catalog).scan_library(lib)

    photo = catalog.get_photo(pid)
    assert (photo.latitude, photo.longitude) == (10.0, 20.0)
    assert photo.geo_source == "exif"


def test_failed_metadata_read_keeps_known_location(catalog: Catalog, tmp_path, monkeypatch):
    from core.metadata import PhotoMetadata

    lib = catalog.add_library(tmp_path)
    path = make_jpeg(tmp_path / "kept.jpg")
    monkeypatch.setattr(
        "core.scanner.metadata.extract_many",
        lambda paths: {
            str(path): PhotoMetadata(width=800, height=600, latitude=10.0,
                                     longitude=20.0)
            for path in paths
        },
    )
    Scanner(catalog).scan_library(lib)

    # The file changes, but this time the metadata read comes back empty.
    monkeypatch.setattr(
        "core.scanner.metadata.extract_many",
        lambda paths: {str(path): PhotoMetadata() for path in paths},
    )
    make_jpeg(path, size=(640, 480), color=(1, 2, 3))
    Scanner(catalog).scan_library(lib)

    photo = catalog.search(PhotoQuery())[0]
    assert (photo.latitude, photo.longitude) == (10.0, 20.0)


def test_scan_stores_orientation_and_detects_portrait(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "portrait.jpg", size=(600, 800))
    make_jpeg(tmp_path / "rotated.jpg", size=(800, 600), orientation=6)
    Scanner(catalog).scan_library(lib)

    photos = {p.file_name: p for p in catalog.search(PhotoQuery())}
    assert photos["portrait.jpg"].is_portrait is True
    assert photos["rotated.jpg"].is_portrait is True
    assert photos["rotated.jpg"].orientation == 6

    # The orientation sentinel sticks, so a rescan does not re-read anything.
    result = Scanner(catalog).scan_library(lib)
    assert result.skipped == 2


def test_scan_generates_portrait_thumbnail(catalog: Catalog, tmp_path):
    from PIL import Image

    from core import paths, thumbnail

    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "portrait.jpg", size=(600, 800))
    Scanner(catalog).scan_library(lib)

    photo = catalog.search(PhotoQuery())[0]
    thumb = paths.thumbnail_cache_dir() / photo.thumb_name
    with Image.open(thumb) as im:
        assert im.size == (thumbnail.THUMB_HEIGHT, thumbnail.THUMB_WIDTH)


def test_rescan_rebuilds_outdated_thumbnails(catalog: Catalog, tmp_path):
    """A thumbnail cached under an older CACHE_VERSION is rebuilt once."""
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "a.jpg", size=(600, 800))
    Scanner(catalog).scan_library(lib)
    photo = catalog.search(PhotoQuery())[0]
    expected = photo.thumb_name

    # Simulate a cache entry left over from a previous CACHE_VERSION.
    catalog.db.execute(
        "UPDATE photos SET thumb_name = 'stale-version.jpg' WHERE id = ?",
        (photo.id,),
    )
    catalog.commit()

    result = Scanner(catalog).scan_library(lib)
    assert result.updated == 1
    refreshed = catalog.get_photo(photo.id)
    assert refreshed.thumb_name == expected

    # Second rescan: the thumbnail name matches again, nothing to do.
    result = Scanner(catalog).scan_library(lib)
    assert result.skipped == 1


def test_scan_paths_updates_only_listed_files(catalog: Catalog, tmp_path):
    """A targeted refresh touches exactly the listed files and nothing else."""
    lib = catalog.add_library(tmp_path)
    a = make_jpeg(tmp_path / "a.jpg", size=(800, 600))
    b = make_jpeg(tmp_path / "b.jpg", size=(800, 600))
    Scanner(catalog).scan_library(lib)

    # Both files change on disk, but only "a" is in the displayed list.
    make_jpeg(a, size=(200, 150), color=(1, 2, 3))
    make_jpeg(b, size=(200, 150), color=(4, 5, 6))
    result = Scanner(catalog).scan_paths(lib, [str(a)])
    assert result.updated == 1

    photos = {p.file_name: p for p in catalog.search(PhotoQuery())}
    assert photos["a.jpg"].width == 200
    assert photos["b.jpg"].width == 800  # left as it was


def test_scan_paths_never_discovers_new_files(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    a = make_jpeg(tmp_path / "a.jpg")
    Scanner(catalog).scan_library(lib)

    make_jpeg(tmp_path / "new.jpg")  # appears on disk after the full scan
    result = Scanner(catalog).scan_paths(lib, [str(a)])
    assert result.found == 1
    assert result.added == 0
    assert catalog.count_photos(lib.id) == 1


def test_scan_paths_flags_missing_only_in_subset(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    a = make_jpeg(tmp_path / "a.jpg")
    b = make_jpeg(tmp_path / "b.jpg")
    Scanner(catalog).scan_library(lib)

    a.unlink()
    b.unlink()
    result = Scanner(catalog).scan_paths(lib, [str(a)])
    assert result.missing == 1

    photos = {p.file_name: p for p in catalog.search(PhotoQuery())}
    assert photos["a.jpg"].is_missing is True
    assert photos["b.jpg"].is_missing is False  # not part of the subset


def test_scan_paths_regenerates_thumbnails(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    a = make_jpeg(tmp_path / "a.jpg", size=(600, 800))
    Scanner(catalog).scan_library(lib)
    photo = catalog.search(PhotoQuery())[0]

    catalog.db.execute(
        "UPDATE photos SET thumb_name = 'stale.jpg' WHERE id = ?", (photo.id,)
    )
    catalog.commit()
    result = Scanner(catalog).scan_paths(lib, [str(a)], regenerate_thumbnails=True)
    assert result.updated == 1
    refreshed = catalog.get_photo(photo.id)
    assert refreshed.thumb_name is not None
    assert refreshed.thumb_name != "stale.jpg"


def test_cancelled_scan_does_not_flag_missing(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "a.jpg")
    make_jpeg(tmp_path / "b.jpg")
    Scanner(catalog).scan_library(lib)

    result = Scanner(catalog, cancel_check=lambda: True).scan_library(lib)
    assert result.cancelled is True
    assert result.missing == 0
    assert catalog.count_photos(lib.id) == 2


def test_scan_ignores_system_directories(catalog: Catalog, tmp_path):
    lib = catalog.add_library(tmp_path)
    make_jpeg(tmp_path / "good.jpg")
    make_jpeg(tmp_path / "@eaDir" / "thumb.jpg")
    result = Scanner(catalog).scan_library(lib)
    assert result.found == 1


def test_moved_file_keeps_tags_within_one_scan(catalog: Catalog, tmp_path):
    """Moving a photo to another subfolder must not lose its tags.

    The move happens between two scans; the reconnect has to succeed in that
    second scan *before* ``mark_missing`` flags the old row, otherwise a
    duplicate without tags is created and the original is orphaned.
    """
    lib = catalog.add_library(tmp_path)
    src = tmp_path / "krasnodar" / "204.tif"
    make_jpeg(src, color=(10, 20, 30))
    Scanner(catalog).scan_library(lib)

    photo = catalog.search(PhotoQuery())[0]
    category = catalog.list_categories()[0]
    tag = catalog.create_tag("204", category.id)
    catalog.add_tag_to_photo(photo.id, tag.id)

    # Move the file to a sibling folder and rescan.
    dst = tmp_path / "evpatoria" / "204.tif"
    dst.parent.mkdir(parents=True)
    src.rename(dst)

    result = Scanner(catalog).scan_library(lib)

    assert result.relocated == 1
    assert result.added == 0
    assert catalog.count_photos(lib.id) == 1
    assert result.missing == 0
    only = catalog.search(PhotoQuery())[0]
    assert Path(only.path) == dst.resolve()
    assert [t.name for t in catalog.get_photo(only.id).tags] == ["204"]


def test_scan_batches_metadata_and_uses_preloaded_photo_rows(
    catalog: Catalog, tmp_path, monkeypatch
):
    from core.metadata import PhotoMetadata

    lib = catalog.add_library(tmp_path)
    paths = [make_jpeg(tmp_path / f"{index}.jpg") for index in range(5)]
    monkeypatch.setattr("core.scanner.exiftool.METADATA_BATCH_SIZE", 2)
    metadata_calls = []

    def fake_extract_many(batch):
        metadata_calls.append([str(path) for path in batch])
        return {
            str(path): PhotoMetadata(width=800, height=600, orientation=1)
            for path in batch
        }

    monkeypatch.setattr("core.scanner.metadata.extract_many", fake_extract_many)
    original_query = catalog.db.query
    preload_calls = []

    def checked_query(sql, params=()):
        if "SELECT id, path, size_bytes, mtime" in sql:
            preload_calls.append(sql)
        if "FROM photos WHERE library_id = ? AND path = ?" in sql:
            raise AssertionError("photo rows must come from the preloaded dictionary")
        return original_query(sql, params)

    monkeypatch.setattr(catalog.db, "query", checked_query)
    first = Scanner(catalog).scan_library(lib)

    assert first.added == 5
    assert [len(call) for call in metadata_calls] == [2, 2, 1]
    assert len(preload_calls) == 1

    second = Scanner(catalog).scan_library(lib)
    assert second.skipped == 5
    assert len(metadata_calls) == 3
    assert len(preload_calls) == 2

    make_jpeg(paths[2], size=(200, 150), color=(1, 2, 3))
    third = Scanner(catalog).scan_library(lib)
    assert third.updated == 1
    assert third.skipped == 4
    assert metadata_calls[-1] == [str(paths[2])]