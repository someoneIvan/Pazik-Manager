"""Plain data objects shared across the application.

Keeping these as lightweight dataclasses (instead of raw sqlite rows) gives the
UI and the core a stable contract and leaves room to grow — e.g. the ``Photo``
object can gain new fields as richer entities (vehicles, depots, ...) are added
later without breaking callers.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# Supported formats
# ---------------------------------------------------------------------------

#: Formats the catalogue knows how to index.  ``RAW`` formats are read through
#: ExifTool; the plain raster formats are additionally handled by Pillow.
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        # Raster
        "jpg",
        "jpeg",
        "png",
        "tif",
        "tiff",
        "webp",
        "bmp",
        # RAW (read-only, via ExifTool)
        "cr2",
        "cr3",
        "crw",
        "nef",
        "nrw",
        "arw",
        "srf",
        "sr2",
        "raf",
        "orf",
        "rw2",
        "raw",
        "dng",
        "pef",
        "srw",
        "erf",
        "mos",
        "mrw",
        "x3f",
        "fff",
        "iiq",
    }
)

#: Extensions that Pillow can usually decode directly (used to decide whether a
#: thumbnail can be produced without ExifTool).
RASTER_EXTENSIONS: frozenset[str] = frozenset(
    {"jpg", "jpeg", "png", "tif", "tiff", "webp", "bmp"}
)

#: Canonical transport types.  Used both for ``VehicleModel.vehicle_type`` and
#: for the ``role`` of a photo-to-vehicle link (what kind of transport the
#: photo shows), so urban rail, road and mainline rail archives share one
#: vocabulary.
VEHICLE_TYPES: tuple[str, ...] = (
    "bus",
    "tram",
    "trolleybus",
    "metro",
    "train",               # mainline / long-distance stock
    "train_suburban",      # электрички и пригородные поезда
    "train_long_distance", # поезда дальнего следования
    "monorail",
    "funicular",
    "cable_car",
    "water",               # речной/водный городской транспорт
    "other",
)

#: Russian captions for the transport-type vocabulary above.  Kept next to
#: the canonical keys so new core/UI features use one shared vocabulary.
VEHICLE_TYPE_LABELS: dict[str, str] = {
    "bus": "Автобус",
    "tram": "Трамвай",
    "trolleybus": "Троллейбус",
    "metro": "Метро",
    "train": "Поезд",
    "train_suburban": "Электричка",
    "train_long_distance": "Поезд дальнего следования",
    "monorail": "Монорельс",
    "funicular": "Фуникулёр",
    "cable_car": "Канатная дорога",
    "water": "Водный транспорт",
    "other": "Другой транспорт",
}


def is_supported(filename: str) -> bool:
    """Return ``True`` if *filename* has a supported photo extension."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in SUPPORTED_EXTENSIONS


#: EXIF orientation codes that display the stored pixels rotated by 90/270°,
#: i.e. the shown width and height are swapped relative to the stored ones.
TRANSPOSED_ORIENTATIONS = (5, 6, 7, 8)


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass
class Library:
    id: int
    path: str
    name: str
    added_at: str
    last_scan: Optional[str] = None
    is_available: bool = True
    photo_count: int = 0


@dataclass
class TagCategory:
    id: int
    name: str
    color: str = "#8a8f98"
    is_builtin: bool = False
    sort_order: int = 0


@dataclass
class Tag:
    id: int
    category_id: int
    name: str
    color: str = "#8a8f98"
    photo_count: int = 0


@dataclass
class Photo:
    """A single catalogued photograph."""

    id: int
    library_id: int
    path: str
    file_name: str
    ext: str = ""
    size_bytes: Optional[int] = None
    mtime: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    #: EXIF orientation code (1-8); 0/None = not read or no tag in the file.
    orientation: Optional[int] = None
    date_taken: Optional[str] = None
    camera_make: Optional[str] = None
    camera_model: Optional[str] = None
    lens: Optional[str] = None
    iso: Optional[str] = None
    aperture: Optional[str] = None
    shutter: Optional[str] = None
    focal_length: Optional[str] = None
    instance_id: Optional[str] = None
    content_hash: Optional[str] = None
    thumb_name: Optional[str] = None
    is_missing: bool = False
    date_added: Optional[str] = None
    #: Signed decimal degrees (WGS-84), read from EXIF or set manually.
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    #: ``"exif"`` when imported from the file, ``"manual"`` when set in the UI.
    geo_source: Optional[str] = None
    tags: list[Tag] = field(default_factory=list)

    @property
    def dimensions(self) -> str:
        if self.width and self.height:
            return f"{self.width}×{self.height}"
        return ""

    @property
    def is_portrait(self) -> bool:
        """True when the photo displays taller than wide.

        EXIF orientations 5-8 rotate the stored pixels by 90/270°, so the
        displayed sides are swapped relative to the stored ``width``/``height``.
        """
        if not self.width or not self.height:
            return False
        if self.orientation in TRANSPOSED_ORIENTATIONS:
            return self.width > self.height
        return self.height > self.width


# ---------------------------------------------------------------------------
# Transport vehicles
# ---------------------------------------------------------------------------


@dataclass
class VehicleModel:
    """A model of rolling stock (ЛиАЗ-5256.36, Tatra T3, ...)."""

    id: int
    name: str
    vehicle_type: str = "other"
    manufacturer: Optional[str] = None
    note: Optional[str] = None
    created_at: Optional[str] = None
    vehicle_count: int = 0


@dataclass
class Depot:
    """A depot / operating enterprise; ``group_name`` is the parent holding
    (e.g. «Мосгортранс» for its individual parks)."""

    id: int
    name: str
    city: Optional[str] = None
    group_name: Optional[str] = None
    created_at: Optional[str] = None
    vehicle_count: int = 0


@dataclass
class Vehicle:
    """A single vehicle card (one physical tram, bus, locomotive, ...).

    Identity is ``fleet_number`` + depot (or city when no depot is known).
    Historic fleet numbers live in :class:`VehicleNumber` rows.
    """

    id: int
    fleet_number: str
    model_id: Optional[int] = None
    depot_id: Optional[int] = None
    city: Optional[str] = None
    #: 0 = city simply unknown (NULL is not "no city"), 1 = user confirmed it.
    city_confirmed: bool = False
    notes: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    # Display conveniences, filled by joins where available.
    model_name: Optional[str] = None
    depot_name: Optional[str] = None
    photo_count: int = 0
    #: Role of the vehicle on a photo; set only by ``get_photo_vehicles``.
    photo_role: Optional[str] = None
    #: Transport type of the linked model (uses :data:`VEHICLE_TYPES`).
    vehicle_type: Optional[str] = None
    #: The card is in the personal «Хочу сфотографировать» list.  It is the
    #: same vehicle row that photos reference, not a copy in another table.
    is_wanted: bool = False
    #: When the card was added to the wishlist (ISO timestamp or ``None``).
    wanted_at: Optional[str] = None
    #: Manual «done» tick of a wishlist goal (Todo-style checkbox).  It is
    #: intentionally independent from photo links: the same bus can be
    #: added again even when it already has photographs.
    wanted_done: bool = False
    #: When the wishlist goal was ticked off (ISO timestamp or ``None``).
    wanted_done_at: Optional[str] = None
    #: Manual position inside the wishlist (used by drag-and-drop ordering).
    wanted_order: int = 0

    @property
    def is_photographed(self) -> bool:
        """Whether the wishlist goal is ticked off as photographed."""
        return self.wanted_done


@dataclass
class VehicleNumber:
    """One historic fleet number with its validity period.

    Dates are ISO-like strings ("2008", "2008-05", "2008-05-12") that compare
    lexicographically; ``None`` means an open interval boundary.
    """

    id: int
    vehicle_id: int
    fleet_number: str
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def now_iso() -> str:
    """Current local time as an ISO-8601 string (seconds resolution)."""
    return _dt.datetime.now().replace(microsecond=0).isoformat()


def normalise_exif_datetime(value: str | None) -> Optional[str]:
    """Convert an EXIF ``YYYY:MM:DD HH:MM:SS`` string to ISO-8601.

    Handles sub-seconds and timezone suffixes (``+03:00`` / ``Z``), which some
    cameras and XMP writers include.  The returned value is a naive local
    timestamp with seconds precision, comparable as a string in SQLite.
    """
    if not value:
        return None
    value = value.strip().replace("\x00", "")
    if not value:
        return None

    # EXIF uses "2024:07:01 13:45:30"; some writers already use "-" or "T".
    # Only rewrite the first two colons when they belong to the *date* part,
    # otherwise an ISO string's time colons would be corrupted.
    if re.match(r"^\d{4}:\d{2}:\d{2}", value):
        value = value.replace(":", "-", 2)
    candidate = value.replace("T", " ", 1)
    candidate = re.sub(r"\.\d+", "", candidate)               # drop sub-seconds
    candidate = re.sub(r"(?:Z|[+-]\d{2}:?\d{2})$", "", candidate)  # drop offset

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return _dt.datetime.strptime(candidate, fmt).replace(microsecond=0).isoformat()
        except ValueError:
            continue
    return None
