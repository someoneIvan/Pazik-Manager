"""OpenStreetMap tile maths (Web-Mercator), free of any Qt dependency.

The map widgets in :mod:`ui.map_widget` only draw; every projection, tile
lookup and "fit these points on screen" decision lives here so it can be
tested with plain Python.

Coordinates are signed decimal degrees (WGS-84), the same representation the
catalogue stores in ``photos.latitude`` / ``photos.longitude``.
"""

from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence

TILE_SIZE = 256

#: Lowest zoom where the whole world fits in a typical map panel.
MIN_ZOOM = 1
#: Highest zoom the raster tile servers actually serve.
MAX_ZOOM = 19

#: Web-Mercator cannot represent the poles; this is the usual cut-off.
MAX_LAT = 85.05112878

#: OpenStreetMap raster tiles.  Attribution is mandatory (ODbL).
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ATTRIBUTION = "© OpenStreetMap contributors"
ATTRIBUTION_URL = "https://www.openstreetmap.org/copyright"
#: Identifies the application as required by the OSM tile usage policy.
USER_AGENT = "PazikManager/0.1 (desktop photo catalogue)"


def clamp_lat(latitude: float) -> float:
    """Clamp *latitude* to the range Web-Mercator can represent."""
    return max(-MAX_LAT, min(MAX_LAT, float(latitude)))


def clamp_zoom(zoom: int) -> int:
    return max(MIN_ZOOM, min(MAX_ZOOM, int(zoom)))


def clamp_lon(longitude: float) -> float:
    """Normalise *longitude* into ``[-180, 180)``."""
    lon = float(longitude)
    while lon < -180.0:
        lon += 360.0
    while lon >= 180.0:
        lon -= 360.0
    return lon


def world_size(zoom: int) -> int:
    """Width/height of the whole map in pixels at *zoom*."""
    return TILE_SIZE << int(zoom)


def tile_count(zoom: int) -> int:
    """Number of tiles per map side at *zoom*."""
    return 1 << int(zoom)


def latlon_to_world(latitude: float, longitude: float, zoom: int) -> tuple[float, float]:
    """Project ``(lat, lon)`` to global pixel coordinates at *zoom*."""
    size = float(world_size(zoom))
    lat = math.radians(clamp_lat(latitude))
    x = (clamp_lon(longitude) + 180.0) / 360.0 * size
    y = (0.5 - math.log((1.0 + math.sin(lat)) / (1.0 - math.sin(lat))) / (4 * math.pi)) * size
    return x, y


def world_to_latlon(x: float, y: float, zoom: int) -> tuple[float, float]:
    """Inverse of :func:`latlon_to_world`."""
    size = float(world_size(zoom))
    longitude = x / size * 360.0 - 180.0
    n = math.pi - 2.0 * math.pi * (y / size)
    latitude = math.degrees(math.atan(math.sinh(n)))
    return clamp_lat(latitude), clamp_lon(longitude)


def visible_tiles(
    center_x: float, center_y: float, width: int, height: int, zoom: int
) -> tuple[int, int, int, int]:
    """Tile index bounds ``(x0, x1, y0, y1)`` covering a viewport.

    *center_x* / *center_y* are global pixels (see :func:`latlon_to_world`).
    Horizontal indices may fall outside ``[0, 2**zoom)`` so the map can wrap
    around the antimeridian; vertical indices are clamped to the world.
    """
    left = center_x - width / 2.0
    top = center_y - height / 2.0
    x0 = math.floor(left / TILE_SIZE)
    x1 = math.floor((left + max(width - 1, 0)) / TILE_SIZE)
    y0 = math.floor(top / TILE_SIZE)
    y1 = math.floor((top + max(height - 1, 0)) / TILE_SIZE)
    last = tile_count(zoom) - 1
    return x0, x1, max(0, min(last, y0)), max(0, min(last, y1))


def wrap_tile_x(x: int, zoom: int) -> int:
    return int(x) % tile_count(zoom)


def tile_url(z: int, x: int, y: int) -> str:
    """URL of one tile; *x* is wrapped, *y* is clamped to the world."""
    last = tile_count(z) - 1
    return TILE_URL.format(
        z=int(z), x=wrap_tile_x(x, z), y=max(0, min(last, int(y)))
    )


def fit_bounds(
    points: Iterable[tuple[float, float]],
    width: int,
    height: int,
    padding: int = 44,
    *,
    min_zoom: int = MIN_ZOOM,
    max_zoom: int = MAX_ZOOM,
) -> tuple[float, float, int]:
    """Return ``(lat, lon, zoom)`` that shows every point inside a viewport.

    A single point (or a cluster smaller than a pixel) opens at a comfortable
    street-level zoom instead of the maximum one.
    """
    pts = [(float(lat), clamp_lon(lon)) for lat, lon in points]
    if not pts:
        return 20.0, 0.0, min_zoom

    lats = [lat for lat, _ in pts]
    lons = [lon for _, lon in pts]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)

    if max_lat - min_lat < 1e-9 and max_lon - min_lon < 1e-9:
        return clamp_lat(min_lat), min_lon, max(min_zoom, min(15, max_zoom))

    usable_w = max(1, width - 2 * padding)
    usable_h = max(1, height - 2 * padding)

    for zoom in range(max_zoom, min_zoom - 1, -1):
        left, top = latlon_to_world(max_lat, min_lon, zoom)
        right, bottom = latlon_to_world(min_lat, max_lon, zoom)
        if right - left <= usable_w and bottom - top <= usable_h:
            center_lat, center_lon = world_to_latlon(
                (left + right) / 2.0, (top + bottom) / 2.0, zoom
            )
            return center_lat, center_lon, zoom

    return (min_lat + max_lat) / 2.0, (min_lon + max_lon) / 2.0, min_zoom


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres (used by tests and marker clustering)."""
    radius = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = p2 - p1
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2.0) ** 2
    )
    return 2.0 * radius * math.asin(min(1.0, math.sqrt(a)))


def pick_center(
    points: Sequence[tuple[float, float]],
) -> Optional[tuple[float, float]]:
    """Average position of *points* (``None`` for an empty sequence)."""
    if not points:
        return None
    return (
        sum(lat for lat, _ in points) / len(points),
        sum(lon for _, lon in points) / len(points),
    )


__all__ = [
    "ATTRIBUTION",
    "ATTRIBUTION_URL",
    "MAX_LAT",
    "MAX_ZOOM",
    "MIN_ZOOM",
    "TILE_SIZE",
    "TILE_URL",
    "USER_AGENT",
    "clamp_lat",
    "clamp_lon",
    "clamp_zoom",
    "distance_m",
    "fit_bounds",
    "latlon_to_world",
    "pick_center",
    "tile_count",
    "tile_url",
    "visible_tiles",
    "world_size",
    "world_to_latlon",
    "wrap_tile_x",
]