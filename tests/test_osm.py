"""Tests for the Qt-free Web-Mercator helpers."""

from __future__ import annotations

import math

import pytest

from core import osm


def test_world_size_and_origin():
    assert osm.world_size(0) == 256
    assert osm.world_size(10) == 256 * 1024
    x, y = osm.latlon_to_world(0.0, 0.0, 10)
    assert math.isclose(x, 131072.0)
    assert math.isclose(y, 131072.0)


@pytest.mark.parametrize(
    "lat, lon",
    [
        (55.7558, 37.6173),   # Moscow
        (-33.8688, 151.2093),  # Sydney
        (0.0, 0.0),
        (85.0, -179.9),
        (-85.0, 179.9),
    ],
)
@pytest.mark.parametrize("zoom", [2, 8, 15, 19])
def test_projection_roundtrip(lat, lon, zoom):
    x, y = osm.latlon_to_world(lat, lon, zoom)
    back_lat, back_lon = osm.world_to_latlon(x, y, zoom)
    assert math.isclose(lat, back_lat, abs_tol=1e-6)
    assert math.isclose(lon, back_lon, abs_tol=1e-6)


def test_latitude_is_clamped_to_the_mercator_limit():
    assert osm.clamp_lat(90.0) == osm.MAX_LAT
    assert osm.clamp_lat(-90.0) == -osm.MAX_LAT
    assert osm.clamp_lat(45.0) == 45.0


def test_tile_url_wraps_x_and_clamps_y():
    # 8 tiles per side at zoom 3: -1 wraps to 7, 99 clamps to 7.
    assert osm.tile_url(3, -1, 99) == "https://tile.openstreetmap.org/3/7/7.png"
    assert osm.tile_url(3, 8, -2) == "https://tile.openstreetmap.org/3/0/0.png"


def test_visible_tiles_cover_the_centre():
    zoom = 10
    x, y = osm.latlon_to_world(55.7558, 37.6173, zoom)
    x0, x1, y0, y1 = osm.visible_tiles(x, y, 400, 300, zoom)
    assert x0 <= int(x // osm.TILE_SIZE) <= x1
    assert y0 <= int(y // osm.TILE_SIZE) <= y1
    # A 400×300 viewport needs at most 4×3 tiles at 256 px each.
    assert x1 - x0 <= 3
    assert y1 - y0 <= 2


def test_fit_bounds_keeps_every_point_on_screen():
    points = [(55.7558, 37.6173), (59.9386, 30.3141)]  # Moscow + St. Petersburg
    width, height, padding = 800, 600, 40
    lat, lon, zoom = osm.fit_bounds(points, width, height, padding)
    cx, cy = osm.latlon_to_world(lat, lon, zoom)
    for plat, plon in points:
        px, py = osm.latlon_to_world(plat, plon, zoom)
        assert abs(px - cx) <= width / 2 - padding + 1
        assert abs(py - cy) <= height / 2 - padding + 1
    assert osm.MIN_ZOOM <= zoom <= osm.MAX_ZOOM


def test_fit_bounds_single_point_opens_at_street_zoom():
    lat, lon, zoom = osm.fit_bounds([(55.7558, 37.6173)], 400, 300)
    assert math.isclose(lat, 55.7558, abs_tol=1e-9)
    assert math.isclose(lon, 37.6173, abs_tol=1e-9)
    assert zoom == 15


def test_fit_bounds_empty_is_a_world_view():
    lat, lon, zoom = osm.fit_bounds([], 400, 300)
    assert zoom == osm.MIN_ZOOM
    assert osm.clamp_lat(lat) == lat


def test_distance_between_cities():
    # Moscow → St. Petersburg is roughly 635 km.
    metres = osm.distance_m(55.7558, 37.6173, 59.9386, 30.3141)
    assert 600_000 < metres < 700_000