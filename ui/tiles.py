"""Download and cache raster map tiles (OpenStreetMap or Yandex Tiles API).

The loader is shared by every map widget in the process.  It keeps decoded
tiles in Qt's pixmap cache (memory) and the raw responses in a
:class:`QNetworkDiskCache` under the application data directory, so panning
back over an area stays instant.

The active provider is selected from ``map/provider`` in QSettings, the
``PAZIK_TILE_PROVIDER`` environment variable, or automatically: Yandex when a
Tiles API key is present, OpenStreetMap otherwise.

Only the tiles a widget actually shows are requested; there is no prefetching
of unseen regions.  Set ``PAZIK_OFFLINE=1`` (the test-suite does) to disable
networking entirely.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, QSettings, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap, QPixmapCache
from PyQt6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkDiskCache,
    QNetworkReply,
    QNetworkRequest,
)

from core import osm, paths
from core.tile_providers import (
    OSM,
    YANDEX,
    TileProvider,
    yandex_api_key,
    yandex_referer,
)

log = logging.getLogger(__name__)

#: Upper bound for the on-disk tile cache.
DISK_CACHE_BYTES = 300 * 1024 * 1024
#: Upper bound for decoded tiles kept in memory (Qt's cache is in kibibytes).
MEMORY_CACHE_KB = 48 * 1024
#: Simultaneous tile requests.  Both providers are happy with a small number.
MAX_PARALLEL = 4
#: A tile that failed is retried after this many seconds.
RETRY_AFTER = 30.0
#: After an authentication error, wait this long before retrying.
AUTH_COOLDOWN = 300.0
#: Consecutive failures after which the map shows an "offline" hint.
FAILURES_BEFORE_HINT = 3

_SETTINGS_ORG = "Pazik"
_SETTINGS_APP = "PazikManager"
_KEY_PROVIDER = "map/provider"
_KEY_API_KEY = "map/yandex_api_key"
_KEY_REFERER = "map/yandex_referer"


def prune_tile_cache(directory: Path | str, days: int) -> int:
    """Delete expired QNetworkDiskCache data files and return the count.

    ``QNetworkDiskCache`` stores each response as a ``.d`` file inside
    ``dataN`` subdirectories; only those files are touched so the cache's own
    bookkeeping is never damaged.
    """
    if not days:
        return 0
    cutoff = time.time() - days * 86_400
    removed = 0
    try:
        entries = list(Path(directory).rglob("*.d"))
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def offline_mode() -> bool:
    """True when networking was disabled for this process."""
    return os.environ.get("PAZIK_OFFLINE", "").strip().lower() in ("1", "true", "yes")


def _settings() -> QSettings:
    return QSettings(_SETTINGS_ORG, _SETTINGS_APP)


def _settings_value(name: str, default: str = "") -> str:
    try:
        value = _settings().value(name, default)
    except Exception:  # pragma: no cover - settings are best effort
        return default
    return str(value or default).strip()


def active_provider() -> TileProvider:
    """Provider requested by the user, with a safe fallback to OSM."""
    requested = os.environ.get("PAZIK_TILE_PROVIDER", "").strip().lower()
    if not requested:
        requested = _settings_value(_KEY_PROVIDER).lower()

    if requested in ("yandex", "яндекс"):
        if yandex_api_key(_settings_value(_KEY_API_KEY)):
            return YANDEX
        log.warning(
            "Yandex Tiles API was requested but no API key is configured; "
            "falling back to OpenStreetMap"
        )
        return OSM
    if requested in ("osm", "openstreetmap", "open-street-map"):
        return OSM

    # Auto: use Yandex once a key is configured.
    if yandex_api_key(_settings_value(_KEY_API_KEY)):
        return YANDEX
    return OSM


def configure_provider(
    key: str = "",
    api_key: Optional[str] = None,
    referer: Optional[str] = None,
    *,
    persist: bool = True,
) -> None:
    """Persist the provider choice / key (used by a future settings dialog)."""
    settings = _settings()
    if key:
        settings.setValue(_KEY_PROVIDER, key.strip().lower())
    if api_key is not None:
        settings.setValue(_KEY_API_KEY, api_key.strip())
    if referer is not None:
        settings.setValue(_KEY_REFERER, referer.strip())
    if persist:
        settings.sync()


class TileLoader(QObject):
    """Asynchronous, cached tile fetcher shared by all map widgets."""

    tile_ready = pyqtSignal(int, int, int)  # z, x, y

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        *,
        online: Optional[bool] = None,
        provider: Optional[TileProvider] = None,
        api_key: Optional[str] = None,
        referer: Optional[str] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.provider = provider or active_provider()
        if api_key is None:
            api_key = (
                yandex_api_key(_settings_value(_KEY_API_KEY))
                if self.provider.requires_key
                else ""
            )
        self._api_key = (api_key or "").strip()
        if referer is None:
            referer = (
                yandex_referer(_settings_value(_KEY_REFERER))
                if self.provider.key == "yandex"
                else ""
            )
        self._referer = (referer or "").strip()
        self._missing_key = self.provider.requires_key and not self._api_key
        self.online = (not offline_mode()) if online is None else bool(online)
        if self._missing_key:
            log.warning("%s selected without an API key", self.provider.title)
        else:
            log.info("Map tiles: %s", self.provider.title)

        self._pending: set[tuple[int, int, int]] = set()
        self._queue: list[tuple[int, int, int]] = []
        self._replies: dict[tuple[int, int, int], QNetworkReply] = {}
        self._failed: dict[tuple[int, int, int], float] = {}
        self._failures = 0
        self._successes = 0
        self._auth_error = False
        self._auth_until = 0.0

        self._sent: deque[float] = deque()
        self._rps_timer = QTimer(self)
        self._rps_timer.setSingleShot(True)
        self._rps_timer.timeout.connect(self._drain)

        QPixmapCache.setCacheLimit(MEMORY_CACHE_KB)

        self._cache_dir = cache_dir or paths.tile_cache_dir(
            self.provider.cache_subdir
        )
        self._nam: Optional[QNetworkAccessManager] = None
        self._disk: Optional[QNetworkDiskCache] = None
        if self.online and not self._missing_key:
            self._setup_network()
            self._prune_in_background()

    def _setup_network(self) -> None:
        if self._nam is not None:
            return
        try:
            self._disk = QNetworkDiskCache(self)
            self._disk.setCacheDirectory(str(self._cache_dir))
            self._disk.setMaximumCacheSize(DISK_CACHE_BYTES)
            self._nam = QNetworkAccessManager(self)
            self._nam.setCache(self._disk)
        except Exception:  # pragma: no cover - cache setup must not break UI
            log.exception("Could not initialise the map tile cache")
            self._disk = None
            self._nam = None

    # -- public API --------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.online and self._nam is not None and not self._missing_key

    def degraded(self) -> bool:
        """True when recent requests failed and nothing succeeded since."""
        return (
            self.enabled
            and self._failures >= FAILURES_BEFORE_HINT
            and self._successes == 0
        )

    def error_text(self) -> str:
        """Short user-facing problem description (empty when all is well)."""
        if self._missing_key:
            return "Не задан ключ Yandex Tiles API"
        if self._auth_error and time.monotonic() < self._auth_until:
            return "Ключ отклонён: проверьте ключ и ограничения домена/IP"
        if self.degraded():
            return "Нет соединения · тайлы недоступны"
        return ""

    def cached(self, z: int, x: int, y: int) -> Optional[QPixmap]:
        z = self._clamp_zoom(z)
        pixmap = QPixmapCache.find(self._key(z, x, y))
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            return pixmap
        return None

    def _clamp_zoom(self, zoom: int) -> int:
        return max(self.provider.min_zoom, min(self.provider.max_zoom, int(zoom)))

    def request(self, z: int, x: int, y: int) -> Optional[QPixmap]:
        """Return the tile if cached, otherwise schedule a download."""
        z = self._clamp_zoom(z)
        x = osm.wrap_tile_x(x, z)
        y = max(0, min(osm.tile_count(z) - 1, int(y)))
        key = (z, x, y)

        cached = self.cached(z, x, y)
        if cached is not None:
            return cached
        if not self.enabled:
            return None
        if self._auth_error and time.monotonic() < self._auth_until:
            return None
        if key in self._pending or key in self._queue:
            return None

        failed_at = self._failed.get(key)
        if failed_at is not None:
            if time.monotonic() - failed_at < RETRY_AFTER:
                return None
            self._failed.pop(key, None)

        self._queue.append(key)
        self._drain()
        return None

    def set_online(self, online: bool) -> None:
        """Toggle networking; already cached tiles keep working."""
        if bool(online) == self.online:
            return
        self.online = bool(online)
        if self.online and not self._missing_key:
            self._setup_network()
        elif not self.online:
            self._abort_all()

    def clear_cache(self) -> None:
        """Drop both the disk and the memory cache."""
        self._abort_all()
        if self._disk is not None:
            self._disk.clear()
        QPixmapCache.clear()

    # -- request lifecycle -------------------------------------------------
    def _key(self, z: int, x: int, y: int) -> str:
        return f"{self.provider.key}/{z}/{x}/{y}"

    def _drain(self) -> None:
        while self._queue and len(self._pending) < MAX_PARALLEL:
            if self.provider.rps_limit:
                now = time.monotonic()
                while self._sent and now - self._sent[0] >= 1.0:
                    self._sent.popleft()
                if len(self._sent) >= self.provider.rps_limit:
                    if not self._rps_timer.isActive():
                        delay = int(
                            max(0.02, 1.0 - (now - self._sent[0])) * 1000
                        ) + 15
                        self._rps_timer.start(delay)
                    return
                self._sent.append(now)

            z, x, y = self._queue.pop(0)
            key = (z, x, y)
            if key in self._pending:
                continue
            self._start(z, x, y)

    def _start(self, z: int, x: int, y: int) -> None:
        assert self._nam is not None
        url = self.provider.tile_url(z, x, y, self._api_key)
        if not url:
            return
        key = (z, x, y)
        request = QNetworkRequest(QUrl(url))
        try:
            request.setHeader(
                QNetworkRequest.KnownHeaders.UserAgentHeader, osm.USER_AGENT
            )
            if self._referer:
                request.setRawHeader(b"Referer", self._referer.encode("utf-8"))
            request.setAttribute(
                QNetworkRequest.Attribute.CacheLoadControlAttribute,
                QNetworkRequest.CacheLoadControl.PreferCache,
            )
            request.setAttribute(
                QNetworkRequest.Attribute.RedirectPolicyAttribute,
                QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
            )
        except Exception:  # pragma: no cover - very old Qt builds
            pass

        reply = self._nam.get(request)
        self._pending.add(key)
        self._replies[key] = reply
        reply.finished.connect(lambda r=reply, k=key: self._finish(r, k))

    def _finish(self, reply: QNetworkReply, key: tuple[int, int, int]) -> None:
        self._pending.discard(key)
        self._replies.pop(key, None)
        ok = False
        status = None
        error_code = QNetworkReply.NetworkError.NoError
        message = ""
        try:
            status = reply.attribute(
                QNetworkRequest.Attribute.HttpStatusCodeAttribute
            )
            error_code = reply.error()
            body = bytes(reply.readAll())
            if error_code == QNetworkReply.NetworkError.NoError:
                image = QImage.fromData(body)
                if not image.isNull():
                    QPixmapCache.insert(self._key(*key), QPixmap.fromImage(image))
                    ok = True
            elif body:
                message = body[:200].decode("utf-8", "replace").strip()
        except Exception:  # pragma: no cover - malformed tile data
            ok = False
        finally:
            reply.deleteLater()

        if status in (401, 403) or (
            error_code == QNetworkReply.NetworkError.AuthenticationRequiredError
        ):
            if not self._auth_error:
                log.warning(
                    "Tile provider rejected the request (HTTP %s): %s"
                    " — check the key's domain/IP restrictions (Referer: %s)",
                    status,
                    message or "no details",
                    self._referer or "not sent",
                )
            self._auth_error = True
            self._auth_until = time.monotonic() + AUTH_COOLDOWN

        if ok:
            self._successes += 1
            self._failures = 0
            self._auth_error = False
            self._failed.pop(key, None)
            self.tile_ready.emit(*key)
        else:
            self._failures += 1
            self._failed[key] = time.monotonic()

        self._drain()

    def _abort_all(self) -> None:
        self._rps_timer.stop()
        for reply in list(self._replies.values()):
            try:
                reply.abort()
                reply.deleteLater()
            except Exception:  # pragma: no cover - defensive
                pass
        self._replies.clear()
        self._pending.clear()
        self._queue.clear()

    def _prune_in_background(self) -> None:
        if not self.provider.cache_days:
            return
        thread = threading.Thread(
            target=self._prune_cache, name="pazik-tile-prune", daemon=True
        )
        thread.start()

    def _prune_cache(self) -> None:
        """Drop tiles older than the provider's allowed storage period."""
        removed = prune_tile_cache(self._cache_dir, self.provider.cache_days or 0)
        if removed:
            log.info(
                "Pruned %s expired %s tile(s)", removed, self.provider.title
            )

    def shutdown(self) -> None:
        self._abort_all()


_LOADER: Optional[TileLoader] = None


def tile_loader() -> TileLoader:
    """Return the process-wide tile loader, creating it on first use."""
    global _LOADER
    if _LOADER is None:
        _LOADER = TileLoader()
    return _LOADER


def reset_tile_loader() -> None:
    """Drop the shared loader (used after changing the provider or key)."""
    global _LOADER
    if _LOADER is not None:
        _LOADER.shutdown()
        _LOADER.deleteLater()
        _LOADER = None


__all__ = [
    "TileLoader",
    "active_provider",
    "configure_provider",
    "offline_mode",
    "prune_tile_cache",
    "reset_tile_loader",
    "tile_loader",
]
