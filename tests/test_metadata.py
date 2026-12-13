"""Tests for metadata extraction and thumbnail generation."""

from __future__ import annotations

from core import metadata, thumbnail
from tests.conftest import make_jpeg


def test_metadata_reads_dimensions(catalog, tmp_path):
    img = make_jpeg(tmp_path / "a.jpg", size=(640, 480))
    meta = metadata.extract(img)
    assert meta.width == 640
    assert meta.height == 480


def test_metadata_reads_datetime_original(tmp_path):
    img = make_jpeg(tmp_path / "a.jpg", exif_datetime="2021:12:25 08:05:00")
    meta = metadata.extract(img)
    assert meta.date_taken is not None
    assert meta.date_taken.startswith("2021-12-25T08:05:00")


def test_thumbnail_created_and_cached(tmp_path):
    img = make_jpeg(tmp_path / "a.jpg", size=(1200, 900))
    size = img.stat().st_size
    mtime = img.stat().st_mtime
    t1 = thumbnail.get_thumbnail(img, size, mtime)
    assert t1 is not None and t1.is_file()
    # Second call returns the same cached file.
    t2 = thumbnail.get_thumbnail(img, size, mtime)
    assert t1 == t2

    # Every thumbnail is an exact 4:3 rectangle.
    from PIL import Image

    with Image.open(t1) as im:
        assert im.size == (thumbnail.THUMB_WIDTH, thumbnail.THUMB_HEIGHT)
        assert im.width / im.height == 4 / 3


def test_thumbnail_missing_file(tmp_path):
    assert thumbnail.get_thumbnail(tmp_path / "nope.jpg") is None


def test_thumbnail_crops_instead_of_squashing(tmp_path):
    """A non-4:3 image must be cropped, not distorted or letterboxed."""
    from PIL import Image

    # A tall image gets the vertical 3:4 canvas and keeps the full width.
    tall = make_jpeg(tmp_path / "tall.jpg", size=(400, 1200), color=(200, 40, 40))
    out = thumbnail.get_thumbnail(tall)
    with Image.open(out) as im:
        assert im.size == (thumbnail.THUMB_HEIGHT, thumbnail.THUMB_WIDTH)
        # JPEG is lossy, so allow a small tolerance per channel.
        assert _close(im.getpixel((im.width // 2, im.height // 2)), (200, 40, 40))

    # A wide image: 4:3 cropping keeps the full height and trims the sides.
    wide = make_jpeg(tmp_path / "wide.jpg", size=(1600, 600), color=(40, 90, 200))
    out = thumbnail.get_thumbnail(wide)
    with Image.open(out) as im:
        assert im.size == (thumbnail.THUMB_WIDTH, thumbnail.THUMB_HEIGHT)
        assert _close(im.getpixel((im.width // 2, im.height // 2)), (40, 90, 200))


def test_thumbnail_portrait_canvas(tmp_path):
    """Portrait photos get a vertical 3:4 thumbnail instead of a 4:3 crop."""
    from PIL import Image

    portrait = make_jpeg(tmp_path / "portrait.jpg", size=(600, 800))
    out = thumbnail.get_thumbnail(portrait)
    with Image.open(out) as im:
        assert im.size == (thumbnail.THUMB_HEIGHT, thumbnail.THUMB_WIDTH)
        assert im.width / im.height == 3 / 4


def test_thumbnail_honours_exif_rotation(tmp_path):
    """A landscape file tagged 'Rotate 90 CW' displays (and thumbs) as portrait."""
    from PIL import Image

    rotated = make_jpeg(tmp_path / "rotated.jpg", size=(800, 600), orientation=6)
    out = thumbnail.get_thumbnail(rotated)
    with Image.open(out) as im:
        assert im.size == (thumbnail.THUMB_HEIGHT, thumbnail.THUMB_WIDTH)


def test_metadata_reads_orientation(tmp_path):
    img = make_jpeg(tmp_path / "a.jpg", size=(800, 600), orientation=6)
    meta = metadata.extract(img)
    assert meta.orientation == 6

    plain = make_jpeg(tmp_path / "b.jpg", size=(800, 600))
    assert metadata.extract(plain).orientation in (None, 1)


def test_photo_is_portrait_accounts_for_orientation():
    from core.models import Photo

    def photo(w, h, orientation=None):
        return Photo(id=1, library_id=1, path="p", file_name="f",
                     width=w, height=h, orientation=orientation)

    assert photo(600, 800).is_portrait is True
    assert photo(800, 600).is_portrait is False
    assert photo(800, 600, orientation=6).is_portrait is True   # rotated 90°
    assert photo(600, 800, orientation=6).is_portrait is False  # rotated, lands wide
    assert photo(800, 600, orientation=3).is_portrait is False  # 180° keeps sides
    assert photo(None, None).is_portrait is False


def _close(pixel, expected, tolerance=6) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(pixel[:3], expected))


def test_normalise_exif_datetime_variants():
    from core.models import normalise_exif_datetime

    assert normalise_exif_datetime("2021:06:07 08:09:10") == "2021-06-07T08:09:10"
    assert normalise_exif_datetime("2021:06:07 08:09:10.123") == "2021-06-07T08:09:10"
    assert normalise_exif_datetime("2021:06:07 08:09:10+03:00") == "2021-06-07T08:09:10"
    assert normalise_exif_datetime("2021-06-07T08:09:10Z") == "2021-06-07T08:09:10"
    assert normalise_exif_datetime("2021:06:07") == "2021-06-07T00:00:00"
    assert normalise_exif_datetime("0000:00:00 00:00:00") is None
    assert normalise_exif_datetime("") is None
    assert normalise_exif_datetime(None) is None