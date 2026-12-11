"""Map tile providers (OpenStreetMap and Yandex Tiles API).

Everything here is Qt-free: provider descriptions, tile URLs and the local API
key lookup.  The UI layer decides which provider is active (see
:func:`ui.tiles.active_provider`) and passes the key to the loader.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

from .geo import osm_url

log = logging.getLogger(__name__)

#: Yandex Tiles API key file, next to the project / executable.
YANDEX_KEY_FILENAME = "yandex_api_key.txt"
#: Environment variable that overrides the key file (handy for portable runs).
YANDEX_KEY_ENV = "PAZIK_YANDEX_API_KEY"
#: Environment variable overriding the ``Referer`` sent with tile requests.
YANDEX_REFERER_ENV = "PAZIK_YANDEX_REFERER"
#: Referer sent by default so Yandex can identify the application (terms, p. 2.4).
YANDEX_DEFAULT_REFERER = "https://pazik-manager.local/"
#: Terms of use of the Yandex Maps service (required in the About section).
YANDEX_TERMS_URL = "https://yandex.ru/legal/maps_termsofuse"
#: Terms of use of the Yandex Maps API (developer terms).
YANDEX_API_TERMS_URL = "https://yandex.ru/legal/maps_api/"

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class TileProvider:
    """A source of raster map tiles and everything needed to label it."""

    key: str
    title: str
    url_template: str
    attribution: str
    attribution_url: str
    #: Link to the service terms that must be visible on the map.
    terms_url: str = ""
    #: Short label for the on-map terms link.
    terms_label: str = "Условия"
    min_zoom: int = 1
    max_zoom: int = 19
    tile_size: int = 256
    #: Subdirectory under ``<data>/cache/tiles``; empty means the root.
    cache_subdir: str = ""
    #: Maximum tile age in the disk cache (None = no explicit limit).
    cache_days: Optional[int] = None
    #: Requests per second; ``None`` means no application-side limit.
    rps_limit: Optional[int] = None
    requires_key: bool = False
    logo_path: Optional[Path] = None

    def tile_url(self, z: int, x: int, y: int, api_key: str = "") -> str:
        """URL of one tile, or an empty string when the key is missing."""
        if self.requires_key and not api_key:
            return ""
        values = {"z": int(z), "x": int(x), "y": int(y), "apikey": api_key}
        return self.url_template.format(**values)

    def external_url(
        self,
        latitude: float,
        longitude: float,
        zoom: int = 15,
        marker: bool = False,
    ) -> str:
        """Link that opens the same point in the provider's web map."""
        if self.key == "yandex":
            # Yandex expects longitude first.
            params = {
                "ll": f"{longitude:.6f},{latitude:.6f}",
                "z": int(zoom),
                "l": "map",
            }
            if marker:
                params["pt"] = f"{longitude:.6f},{latitude:.6f}"
            return "https://yandex.ru/maps/?" + urlencode(params)
        return osm_url(latitude, longitude, zoom)


OSM = TileProvider(
    key="osm",
    title="OpenStreetMap",
    url_template="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attribution="© OpenStreetMap contributors",
    attribution_url="https://www.openstreetmap.org/copyright",
    min_zoom=1,
    max_zoom=19,
    cache_subdir="",
)

YANDEX = TileProvider(
    key="yandex",
    title="Яндекс Карты",
    url_template=(
        "https://tiles.api-maps.yandex.ru/v1/tiles/"
        "?apikey={apikey}&lang=ru_RU&x={x}&y={y}&z={z}&l=map"
        "&projection=web_mercator&scale=1"
    ),
    attribution="© Яндекс",
    attribution_url="https://yandex.ru/maps",
    terms_url=YANDEX_TERMS_URL,
    terms_label="Условия использования",
    min_zoom=0,
    max_zoom=20,
    cache_subdir="yandex",
    # The Yandex terms allow only temporary caching, for at most 30 days.
    cache_days=30,
    # Stay comfortably below the 30 requests/second free-tier limit.
    rps_limit=20,
    requires_key=True,
    logo_path=_PROJECT_ROOT / "resources" / "icons" / "yandex_logo_ru.png",
)

PROVIDERS: dict[str, TileProvider] = {OSM.key: OSM, YANDEX.key: YANDEX}


def provider_by_key(key: str) -> Optional[TileProvider]:
    return PROVIDERS.get((key or "").strip().lower())


def parse_key_file(path: Path) -> dict[str, str]:
    """Parse a key file into ``{"key": ..., "referer": ...}``.

    The file is line oriented: blank lines and ``#`` comments are ignored, the
    first other line is the API key.  An optional ``referer=URL`` (or
    ``referrer=URL``) line supplies the ``Referer`` header that Yandex expects
    when the API key is restricted to a domain.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if sep:
            name = name.strip().lower()
            value = value.strip()
            if name in ("referer", "referrer") and value:
                values.setdefault("referer", value)
                continue
            if name in ("key", "apikey", "api_key") and value:
                values.setdefault("key", value)
                continue
        if "key" not in values:
            values["key"] = line
    return values


def read_key_file(path: Path) -> str:
    """First non-empty, non-comment line of *path*, or an empty string."""
    return parse_key_file(path).get("key", "")


def _key_files() -> tuple[Path, ...]:
    from . import paths  # imported lazily to keep this module import-cheap

    if getattr(sys, "frozen", False):
        project_key = Path(sys.executable).resolve().parent / YANDEX_KEY_FILENAME
    else:
        project_key = _PROJECT_ROOT / YANDEX_KEY_FILENAME
    return (
        project_key,
        paths.data_dir() / YANDEX_KEY_FILENAME,
    )


def yandex_api_key(settings_value: str = "") -> str:
    """Resolve the Yandex Tiles API key.

    Priority: environment variable → QSettings value (provided by the UI) →
    ``yandex_api_key.txt`` next to the project → the file in the app data
    directory.
    """
    env_key = os.environ.get(YANDEX_KEY_ENV, "").strip()
    if env_key:
        return env_key
    if settings_value.strip():
        return settings_value.strip()

    for candidate in _key_files():
        key = parse_key_file(candidate).get("key", "")
        if key:
            return key
    return ""


def yandex_referer(settings_value: str = "") -> str:
    """Resolve the ``Referer`` header for Yandex tile requests.

    The terms require a Referer that identifies the application, so a neutral
    application URL is sent by default.  If the API key is restricted to a
    domain, the allowed domain can be supplied instead: environment variable →
    QSettings → ``referer=`` line in ``yandex_api_key.txt``.
    """
    env_referer = os.environ.get(YANDEX_REFERER_ENV, "").strip()
    if env_referer:
        return env_referer
    if settings_value.strip():
        return settings_value.strip()

    for candidate in _key_files():
        referer = parse_key_file(candidate).get("referer", "")
        if referer:
            return referer
    return YANDEX_DEFAULT_REFERER


__all__ = [
    "OSM",
    "PROVIDERS",
    "TileProvider",
    "YANDEX",
    "YANDEX_API_TERMS_URL",
    "YANDEX_DEFAULT_REFERER",
    "YANDEX_KEY_ENV",
    "YANDEX_KEY_FILENAME",
    "YANDEX_REFERER_ENV",
    "YANDEX_TERMS_URL",
    "parse_key_file",
    "provider_by_key",
    "read_key_file",
    "yandex_api_key",
    "yandex_referer",
]
