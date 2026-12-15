"""Tests for the RAW pipeline: metadata and embedded previews via ExifTool.

ExifTool is faked here so the tests run on machines without it installed;
the wrapper, metadata normalisation and thumbnail extraction logic are real.
"""

from __future__ import annotations

from PIL import Image

from core import exiftool, metadata, thumbnail
from tests.conftest import make_fake_raw, make_jpeg, make_preview_jpeg


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


def test_exiftool_extract_maps_friendly_fields(fake_exiftool, tmp_path):
    raw = make_fake_raw(tmp_path / "IMG_0001.CR2")
    data = exiftool.extract(raw)
    assert data["width"] == "6720"
    assert data["camera_make"] == "Canon"
    assert data["camera_model"] == "Canon EOS 5D Mark IV"
    assert data["instance_id"] == "ABC123DEF456"
    # Human-readable formatting is preserved (no -n flag).
    assert data["shutter"] == "1/250"


def test_metadata_reads_gps_from_exiftool(fake_exiftool, tmp_path):
    fake_exiftool.tags.update(
        {
            "GPSLatitude": "55.75580000 N",
            "GPSLatitudeRef": "North",
            "GPSLongitude": "37.61730000 E",
            "GPSLongitudeRef": "East",
        }
    )
    raw = make_fake_raw(tmp_path / "geo.CR2")
    meta = metadata.extract(raw)
    assert meta.latitude is not None and abs(meta.latitude - 55.7558) < 1e-6
    assert meta.longitude is not None and abs(meta.longitude - 37.6173) < 1e-6


def test_metadata_raw_dimensions_and_date(fake_exiftool, tmp_path):
    raw = make_fake_raw(tmp_path / "IMG_0001.CR2")
    meta = metadata.extract(raw)
    assert meta.width == 6720
    assert meta.height == 4480
    assert meta.date_taken == "2021-06-07T08:09:10"
    assert meta.camera_make == "Canon"
    assert meta.aperture == "f/4.0"
    assert meta.shutter == "1/250"
    assert meta.iso == "200"
    assert meta.focal_length is None  # not present in the fake payload


def test_metadata_date_prefers_datetime_original(fake_exiftool, tmp_path):
    fake_exiftool.tags = {
        "DateTimeOriginal": "2019:01:02 03:04:05",
        "CreateDate": "2020:09:09 09:09:09",
        "ImageWidth": "100",
        "ImageHeight": "50",
    }
    raw = make_fake_raw(tmp_path / "x.NEF")
    meta = metadata.extract(raw)
    assert meta.date_taken.startswith("2019-01-02T03:04:05")


def test_metadata_falls_back_to_combined_image_size(fake_exiftool, tmp_path):
    fake_exiftool.tags = {
        "DateTimeOriginal": "2021:01:02 03:04:05",
        "ImageSize": "6000x4000",
    }
    raw = make_fake_raw(tmp_path / "size.CR3")
    meta = metadata.extract(raw)
    assert meta.width == 6000
    assert meta.height == 4000


def test_extract_requests_utf8_filename_charset_on_posix(fake_exiftool, monkeypatch, tmp_path):
    """On POSIX, filenames are UTF-8, so ExifTool must be told to expect it."""
    from core import exiftool as et

    raw = make_fake_raw(tmp_path / "IMG_0001.CR2")
    monkeypatch.setattr(et.sys, "platform", "linux")
    et.extract(raw)
    cmd = fake_exiftool.calls[-1]
    assert "-charset" in cmd
    assert "filename=utf8" in cmd


def test_extract_omits_utf8_filename_charset_on_windows(fake_exiftool, monkeypatch, tmp_path):
    """On Windows, forcing UTF-8 breaks non-ASCII paths; the charset is omitted."""
    from core import exiftool as et

    raw = make_fake_raw(tmp_path / "IMG_0001.CR2")
    monkeypatch.setattr(et.sys, "platform", "win32")
    et.extract(raw)
    cmd = fake_exiftool.calls[-1]
    assert "-charset" not in cmd


def test_exiftool_extract_many_batches_and_maps_cyrillic_paths(
    fake_exiftool, monkeypatch, tmp_path
):
    monkeypatch.setattr(exiftool, "METADATA_BATCH_SIZE", 2)
    paths = [make_fake_raw(tmp_path / f"фото {index}.CR2") for index in range(5)]
    fake_exiftool.tags_for_path = {
        str(path): {"ImageWidth": str(100 + index), "ImageHeight": "50"}
        for index, path in enumerate(paths)
    }

    result = exiftool.extract_many(paths)

    assert len(fake_exiftool.calls) == 3
    assert result[str(paths[0])]["width"] == "100"
    assert result[str(paths[4])]["width"] == "104"
    assert result[str(paths[4])]["raw"]["SourceFile"] == str(paths[4])


def test_exiftool_batch_failure_falls_back_to_single_reads(
    fake_exiftool, monkeypatch, tmp_path
):
    paths = [make_fake_raw(tmp_path / "a.CR2"), make_fake_raw(tmp_path / "b.NEF")]
    fake_run = exiftool.subprocess.run
    attempts = []

    def fail_only_batch(cmd, **kwargs):
        attempts.append(cmd)
        if "-json" in cmd and len(cmd[cmd.index("%.8f") + 1:]) > 1:
            return type("Result", (), {"stdout": b"not json", "stderr": b""})()
        return fake_run(cmd, **kwargs)

    monkeypatch.setattr(exiftool.subprocess, "run", fail_only_batch)
    result = exiftool.extract_many(paths)

    assert len(attempts) == 3
    assert len(fake_exiftool.calls) == 2
    assert all(result[str(path)]["camera_make"] == "Canon" for path in paths)


def test_exiftool_batch_parses_json_despite_warning_exit(
    fake_exiftool, monkeypatch, tmp_path
):
    path = make_fake_raw(tmp_path / "warning.CR2")
    fake_run = exiftool.subprocess.run

    def warning_run(cmd, **kwargs):
        result = fake_run(cmd, **kwargs)
        result.returncode = 1
        return result

    monkeypatch.setattr(exiftool.subprocess, "run", warning_run)
    assert exiftool.extract(path)["camera_make"] == "Canon"


def test_metadata_without_exiftool_falls_back_to_pillow(monkeypatch, tmp_path):
    from core import exiftool as et

    monkeypatch.setattr(et, "is_available", lambda: False)
    img = make_jpeg(tmp_path / "plain.jpg", size=(320, 240),
                    exif_datetime="2018:11:12 13:14:15")
    meta = metadata.extract(img)
    assert meta.width == 320
    assert meta.height == 240
    assert meta.date_taken.startswith("2018-11-12T13:14:15")


# ---------------------------------------------------------------------------
# Embedded previews / thumbnails
# ---------------------------------------------------------------------------


def test_raw_thumbnail_generated_and_downscaled(fake_exiftool, tmp_path):
    raw = make_fake_raw(tmp_path / "IMG_0001.CR2")
    size = raw.stat().st_size
    mtime = raw.stat().st_mtime

    out = thumbnail.get_thumbnail(raw, size, mtime)
    assert out is not None and out.is_file()
    with Image.open(out) as img:
        assert img.size == (thumbnail.THUMB_WIDTH, thumbnail.THUMB_HEIGHT)
        assert img.format == "JPEG"


def test_raw_thumbnail_is_cached(fake_exiftool, tmp_path):
    raw = make_fake_raw(tmp_path / "cached.CR2")
    size, mtime = raw.stat().st_size, raw.stat().st_mtime
    first = thumbnail.get_thumbnail(raw, size, mtime)
    calls_before = len(fake_exiftool.calls)
    second = thumbnail.get_thumbnail(raw, size, mtime)
    assert first == second
    assert len(fake_exiftool.calls) == calls_before  # no new ExifTool call


def test_preview_falls_back_when_first_tag_is_empty(fake_exiftool, tmp_path):
    fake_exiftool.previews = {"JpgFromRaw": make_preview_jpeg()}
    raw = make_fake_raw(tmp_path / "fallback.CR3")
    data = exiftool.read_binary_preview(raw)
    assert data is not None and data.startswith(b"\xff\xd8\xff")
    assert len(fake_exiftool.popen_calls) == 1
    assert len(fake_exiftool.processes[0].commands) == 2


def test_preview_rejects_non_image_bytes(fake_exiftool, tmp_path):
    fake_exiftool.previews = {
        "PreviewImage": b"<not an image>",
        "JpgFromRaw": make_preview_jpeg(),
    }
    raw = make_fake_raw(tmp_path / "odd.CR2")
    data = exiftool.read_binary_preview(raw)
    assert data is not None and data.startswith(b"\xff\xd8\xff")


def test_preview_reuses_one_persistent_process_for_cyrillic_paths(
    fake_exiftool, tmp_path
):
    first = make_fake_raw(tmp_path / "первый снимок.CR2")
    second = make_fake_raw(tmp_path / "второй снимок.NEF")

    assert exiftool.read_binary_preview(first) is not None
    assert exiftool.read_binary_preview(second) is not None

    assert len(fake_exiftool.popen_calls) == 1
    process = fake_exiftool.processes[0]
    assert [command[-1] for command in process.commands] == [str(first), str(second)]
    assert process.commands[0][:2] == ["-charset", "filename=utf8"]


def test_preview_persistent_timeout_uses_fallback_and_closes_process(
    fake_exiftool, monkeypatch, tmp_path
):
    fake_exiftool.persistent_timeout = True
    monkeypatch.setattr(exiftool, "PREVIEW_TIMEOUT", 0.01)
    raw = make_fake_raw(tmp_path / "timeout.CR2")

    data = exiftool.read_binary_preview(raw)

    assert data is not None and data.startswith(b"\xff\xd8\xff")
    assert fake_exiftool.processes[0].poll() is not None
    assert any("-b" in call for call in fake_exiftool.calls)


def test_ready_marker_can_immediately_follow_binary_payload():
    data = bytearray(b"643{ready7}\r\n")
    assert exiftool._PersistentExifTool._marker_position(data, b"{ready7}") == 3


def test_preview_returns_none_without_exiftool(monkeypatch, tmp_path):
    from core import exiftool as et

    monkeypatch.setattr(et, "get_exiftool_path", lambda: None)
    raw = make_fake_raw(tmp_path / "no_tool.ARW")
    assert et.read_binary_preview(raw) is None
    assert thumbnail.get_thumbnail(raw) is None


def test_detects_exiftool_in_common_install_locations(monkeypatch, tmp_path):
    """A per-user install (e.g. winget) must be found without PATH changes."""
    from core import exiftool as et

    fake = tmp_path / "Programs" / "ExifTool" / "ExifTool.exe"
    fake.parent.mkdir(parents=True)
    fake.write_text("")

    monkeypatch.setattr(et, "_COMMON_LOCATIONS", [str(fake)])
    monkeypatch.setattr(et, "_cached_path", None)
    monkeypatch.setattr(et, "_cached_resolved", False)
    monkeypatch.setattr(et.shutil, "which", lambda name: None)
    monkeypatch.setattr(et.paths, "bundled_exiftool", lambda: None)

    assert et.get_exiftool_path() == str(fake)
    assert et.is_available() is True


def test_reset_cache_allows_rediscovery(monkeypatch, tmp_path):
    from core import exiftool as et

    monkeypatch.setattr(et, "_cached_path", None)
    monkeypatch.setattr(et, "_cached_resolved", False)
    monkeypatch.setattr(et.shutil, "which", lambda name: None)
    monkeypatch.setattr(et.paths, "bundled_exiftool", lambda: None)
    monkeypatch.setattr(et, "_COMMON_LOCATIONS", [])

    assert et.get_exiftool_path() is None

    fake = tmp_path / "exiftool.exe"
    fake.write_text("")
    monkeypatch.setattr(et, "_COMMON_LOCATIONS", [str(fake)])
    et.reset_cache()
    assert et.get_exiftool_path() == str(fake)


def test_preview_bytes_only_for_raw(fake_exiftool, tmp_path):
    img = make_jpeg(tmp_path / "raster.jpg")
    assert thumbnail.preview_bytes(img) is None

    raw = make_fake_raw(tmp_path / "preview.CR2")
    data = thumbnail.preview_bytes(raw)
    assert data is not None and data.startswith(b"\xff\xd8\xff")


def test_raw_without_preview_is_handled_gracefully(fake_exiftool, tmp_path):
    fake_exiftool.previews = {}
    raw = make_fake_raw(tmp_path / "empty.RW2")
    assert thumbnail.get_thumbnail(raw) is None
    # The file must remain untouched.
    assert raw.read_bytes() == b"II*\x00" + b"\x00" * 512