"""Tests for tile provider configuration and the Yandex Tiles API URL."""

from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.tile_providers import (  # noqa: E402
    OSM,
    YANDEX,
    YANDEX_API_TERMS_URL,
    YANDEX_DEFAULT_REFERER,
    YANDEX_TERMS_URL,
    parse_key_file,
    provider_by_key,
    read_key_file,
    yandex_api_key,
    yandex_referer,
)


def test_provider_lookup():
    assert provider_by_key("osm") is OSM
    assert provider_by_key("Yandex") is YANDEX
    assert provider_by_key("unknown") is None


def test_yandex_tile_url_uses_web_mercator_and_key():
    url = YANDEX.tile_url(10, 618, 320, "secret-key")
    assert "tiles.api-maps.yandex.ru" in url
    assert "apikey=secret-key" in url
    assert "projection=web_mercator" in url
    assert "l=map" in url
    assert "x=618" in url and "y=320" in url and "z=10" in url
    assert "lang=ru_RU" in url


def test_yandex_requires_a_key():
    assert YANDEX.tile_url(5, 1, 2, "") == ""
    assert OSM.tile_url(5, 1, 2, "").endswith("/5/1/2.png")


def test_yandex_logo_asset_is_bundled():
    assert YANDEX.logo_path is not None
    assert YANDEX.logo_path.is_file()


def test_yandex_terms_links():
    assert YANDEX_TERMS_URL == "https://yandex.ru/legal/maps_termsofuse"
    assert YANDEX_API_TERMS_URL == "https://yandex.ru/legal/maps_api/"
    assert YANDEX.terms_url == YANDEX_TERMS_URL
    assert YANDEX.terms_label


def test_external_urls():
    yandex = YANDEX.external_url(55.75, 37.61, 15, marker=True)
    assert yandex.startswith("https://yandex.ru/maps/?")
    # Yandex expects longitude first.
    assert "ll=37.610000%2C55.750000" in yandex
    assert "pt=37.610000%2C55.750000" in yandex

    osm = OSM.external_url(55.75, 37.61, 15)
    assert osm.startswith("https://www.openstreetmap.org/")


def test_key_file_parser(tmp_path):
    path = tmp_path / "key.txt"
    path.write_text(
        "# comment\n\n  actual-key-value  \nignored-key\n", encoding="utf-8"
    )
    assert read_key_file(path) == "actual-key-value"
    assert read_key_file(tmp_path / "missing.txt") == ""


def test_key_priority(monkeypatch):
    monkeypatch.setenv("PAZIK_YANDEX_API_KEY", "from-env")
    assert yandex_api_key("from-settings") == "from-env"

    monkeypatch.delenv("PAZIK_YANDEX_API_KEY")
    assert yandex_api_key("  from-settings  ") == "from-settings"


def test_key_file_parser_reads_referer(tmp_path):
    path = tmp_path / "key.txt"
    path.write_text(
        "# comment\nreferer=https://yandex.ru/\nmy-key\n",
        encoding="utf-8",
    )
    assert parse_key_file(path) == {
        "key": "my-key",
        "referer": "https://yandex.ru/",
    }
    assert read_key_file(path) == "my-key"

    other = tmp_path / "other.txt"
    other.write_text("my-key\nreferrer=https://example.com/\n", encoding="utf-8")
    assert parse_key_file(other)["referer"] == "https://example.com/"


def test_referer_priority(monkeypatch):
    monkeypatch.setenv("PAZIK_YANDEX_REFERER", "https://from-env/")
    assert yandex_referer("https://from-settings/") == "https://from-env/"

    monkeypatch.delenv("PAZIK_YANDEX_REFERER")
    assert yandex_referer("  https://from-settings/  ") == "https://from-settings/"

    import core.tile_providers as tile_providers

    monkeypatch.setattr(tile_providers, "_key_files", lambda: ())
    assert yandex_referer() == YANDEX_DEFAULT_REFERER


def test_yandex_loader_uses_identifying_referer(qapp, monkeypatch):
    import core.tile_providers as tile_providers

    monkeypatch.delenv("PAZIK_YANDEX_REFERER", raising=False)
    monkeypatch.setattr(tile_providers, "_key_files", lambda: ())
    monkeypatch.setattr("ui.tiles._settings_value", lambda *args: "")

    from ui.tiles import TileLoader

    loader = TileLoader(provider=YANDEX, api_key="key", online=False)
    assert loader._referer == YANDEX_DEFAULT_REFERER


def test_active_provider_selection(monkeypatch):
    from ui import tiles

    monkeypatch.setattr(tiles, "yandex_api_key", lambda *args: "")
    monkeypatch.setenv("PAZIK_TILE_PROVIDER", "yandex")
    assert tiles.active_provider() is OSM

    monkeypatch.setattr(tiles, "yandex_api_key", lambda *args: "key")
    assert tiles.active_provider() is YANDEX

    monkeypatch.setenv("PAZIK_TILE_PROVIDER", "osm")
    assert tiles.active_provider() is OSM


def test_prune_tile_cache(tmp_path):
    from ui.tiles import prune_tile_cache

    data_dir = tmp_path / "data9" / "3"
    data_dir.mkdir(parents=True)
    old = data_dir / "old.d"
    new = data_dir / "new.d"
    keep = tmp_path / "cache4.db"
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    keep.write_bytes(b"metadata")
    old_time = time.time() - 40 * 86_400
    os.utime(old, (old_time, old_time))
    os.utime(keep, (old_time, old_time))

    removed = prune_tile_cache(tmp_path, 30)
    assert removed == 1
    assert not old.exists()
    assert new.exists()
    # Cache bookkeeping is never touched.
    assert keep.exists()


def test_missing_key_is_reported(qapp):
    from core.tile_providers import YANDEX as YANDEX_PROVIDER
    from ui.tiles import TileLoader

    loader = TileLoader(provider=YANDEX_PROVIDER, api_key="", online=False)
    assert loader.enabled is False
    assert "Не задан ключ" in loader.error_text()
    assert loader.request(5, 1, 2) is None

    loader = TileLoader(
        provider=YANDEX_PROVIDER, api_key="bad-key", online=False
    )
    loader._auth_error = True
    loader._auth_until = time.monotonic() + 60
    assert "ключ" in loader.error_text().lower()


def test_map_paints_with_yandex_provider(qapp):
    from core.tile_providers import YANDEX as YANDEX_PROVIDER
    from ui.map_widget import MapWidget
    from ui.tiles import TileLoader

    loader = TileLoader(provider=YANDEX_PROVIDER, api_key="test", online=False)
    widget = MapWidget(tile_loader=loader)
    widget.resize(400, 300)
    widget.set_center(55.7558, 37.6173, 12)
    widget.set_marker(55.7558, 37.6173)
    widget.show()
    qapp.processEvents()

    assert widget.provider.key == "yandex"
    assert not widget.grab().isNull()
    widget.close()
    widget.deleteLater()


@pytest.fixture(scope="session")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
