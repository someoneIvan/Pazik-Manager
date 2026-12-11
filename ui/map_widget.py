"""An interactive map widget drawn with QPainter over OSM raster tiles.

Two modes are supported:

* **browse** — the default.  Drag to pan, wheel to zoom, click a marker to
  select a photo (double click opens it).  Used by the all-photos map.
* **pick** — click (or drag the pin) to choose a coordinate.  Used by the
  geotag editor in the photo panel and the coordinate dialog.

The widget never talks to the network directly; tiles come from
:mod:`ui.tiles`, and all projection maths lives in :mod:`core.osm`.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, Optional

from PyQt6.QtCore import QPoint, QPointF, QRectF, QSettings, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PyQt6.QtWidgets import QPushButton, QToolTip, QWidget

from core import osm
from core.geo import is_valid
from core.models import Photo
from core.tile_providers import TileProvider

from .theme import ThemeConfig, ThemePalette, theme_manager
from .tiles import TileLoader, active_provider, tile_loader as shared_tile_loader

#: Persisted "last place you looked" used when a photo has no coordinates yet.
_KEY_LAT = "map/last_lat"
_KEY_LON = "map/last_lon"
_KEY_ZOOM = "map/last_zoom"
_DEFAULT_CENTER = (20.0, 0.0, osm.MIN_ZOOM)
_DEFAULT_LOADER = object()
#: Rendered logo height.  The official image already contains its own padding.
_LOGO_HEIGHT = 48
_LOGO_CACHE: dict[str, QPixmap] = {}
#: Margin for the "open in maps" overlay button.
_MAP_BUTTON_MARGIN = 14

#: Distance (px) within which a click counts as hitting a marker.
_HIT_RADIUS = 14.0
#: Cluster grid cell size in pixels.
_CLUSTER_CELL = 44.0
#: Movement below this many pixels is a click, not a drag.
_DRAG_THRESHOLD = 4

_RGBA_RE = re.compile(
    r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([\d.]+))?\s*\)"
)


def _qcolor(value: str, fallback: Optional[str] = None) -> QColor:
    """Convert a palette token (``#rrggbb`` or CSS ``rgba(...)``) to QColor."""
    match = _RGBA_RE.fullmatch(value.strip())
    if match:
        red, green, blue = (int(match.group(i)) for i in (1, 2, 3))
        alpha = round(float(match.group(4) or 1.0) * 255)
        return QColor(red, green, blue, max(0, min(255, alpha)))
    color = QColor(value)
    return color if color.isValid() or fallback is None else QColor(fallback)


def load_last_view() -> tuple[float, float, int]:
    """Last map position the user looked at (a neutral world view by default)."""
    settings = QSettings("Pazik", "PazikManager")
    try:
        lat = float(settings.value(_KEY_LAT, _DEFAULT_CENTER[0]))
        lon = float(settings.value(_KEY_LON, _DEFAULT_CENTER[1]))
        zoom = osm.clamp_zoom(int(settings.value(_KEY_ZOOM, _DEFAULT_CENTER[2])))
    except (TypeError, ValueError):
        return _DEFAULT_CENTER
    return osm.clamp_lat(lat), osm.clamp_lon(lon), zoom


def save_last_view(latitude: float, longitude: float, zoom: int) -> None:
    settings = QSettings("Pazik", "PazikManager")
    settings.setValue(_KEY_LAT, float(latitude))
    settings.setValue(_KEY_LON, float(longitude))
    settings.setValue(_KEY_ZOOM, int(zoom))


@dataclass
class _Cluster:
    """A marker or a group of markers sharing one screen position."""

    point: QPointF
    ids: tuple[int, ...]
    photo: Optional[Photo] = None

    @property
    def count(self) -> int:
        return len(self.ids)

    @property
    def photo_id(self) -> Optional[int]:
        return self.photo.id if self.photo is not None else None

    def radius(self) -> float:
        if self.count == 1:
            return _HIT_RADIUS
        return 10.0 + min(9.0, math.log2(self.count) * 2.2)


class MapWidget(QWidget):
    """Pan/zoom raster map with markers, clustering and a point picker."""

    #: A coordinate was chosen in pick mode (click or pin drag).
    picked = pyqtSignal(float, float)
    #: Escape was pressed while picking.
    pick_cancelled = pyqtSignal()
    #: A click landed on empty map space (used to start picking a location).
    clicked = pyqtSignal(float, float)
    #: The viewport moved (after a pan or a zoom), for persistence.
    view_changed = pyqtSignal(float, float, int)
    #: A single photo marker was clicked / double-clicked.
    photo_clicked = pyqtSignal(int)
    photo_activated = pyqtSignal(int)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        tile_loader: Optional[TileLoader] | object = _DEFAULT_LOADER,
    ):
        super().__init__(parent)
        if tile_loader is _DEFAULT_LOADER:
            self._loader: Optional[TileLoader] = shared_tile_loader()
        else:
            self._loader = tile_loader  # type: ignore[assignment]
        self._provider: TileProvider = (
            self._loader.provider if self._loader is not None else active_provider()
        )
        self._logo_pixmap: Optional[QPixmap] = self._load_logo()

        self._center_lat, self._center_lon, self._zoom = load_last_view()
        self._marker: Optional[tuple[float, float]] = None
        self._photos: list[Photo] = []
        self._selected_id: Optional[int] = None
        self._pick = False
        self._draft: Optional[tuple[float, float]] = None
        self._hint = ""

        self._press_pos: Optional[QPoint] = None
        self._dragging = False
        self._dragging_pin = False
        self._attribution_rect = QRectF()
        self._terms_rect = QRectF()
        self._logo_rect = QRectF()
        self._tooltip_text = ""

        self._clusters: list[_Cluster] = []
        self._clusters_dirty = True
        # Photo world-pixel positions at ``_world_zoom``.  Panning reuses them,
        # so a 10k-photo archive does not re-project every point on every frame.
        self._world_points: list[tuple[Photo, float, float]] = []
        self._world_zoom: Optional[int] = None
        self._world_dirty = True

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        # Wide/tall enough for the mandatory logo, copyright, terms link and
        # the "Открыть в Картах" button even on the smallest supported map.
        self.setMinimumSize(200, 150)
        self.setAccessibleName("Карта")
        self.setAccessibleDescription(
            f"Карта {self._provider.title}: перетаскивание — перемещение, "
            "колесо — масштаб"
        )

        # The Tiles API terms require a visible "Открыть в Картах" button on
        # every map, not just in the full-screen map section.
        self._open_btn = QPushButton(self)
        self._open_btn.setObjectName("MapOpen")
        self._open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._open_btn.clicked.connect(self._open_external_map)
        self._update_open_button()
        self._open_btn.move(_MAP_BUTTON_MARGIN, _MAP_BUTTON_MARGIN)

        if self._loader is not None:
            self._loader.tile_ready.connect(self._on_tile_ready)
        theme_manager().changed.connect(self._on_theme_changed)

    # -- geometry helpers --------------------------------------------------
    @property
    def provider(self) -> TileProvider:
        return self._provider

    @property
    def _center_world(self) -> tuple[float, float]:
        return osm.latlon_to_world(self._center_lat, self._center_lon, self._zoom)

    def _clamp_zoom(self, zoom: int) -> int:
        return max(self._provider.min_zoom, min(self._provider.max_zoom, int(zoom)))

    def _load_logo(self) -> Optional[QPixmap]:
        path = self._provider.logo_path
        if path is None or not path.is_file():
            return None
        key = str(path)
        cached = _LOGO_CACHE.get(key)
        if cached is not None:
            return cached
        pixmap = QPixmap(key)
        if pixmap.isNull():
            return None
        pixmap = pixmap.scaledToHeight(
            _LOGO_HEIGHT, Qt.TransformationMode.SmoothTransformation
        )
        _LOGO_CACHE[key] = pixmap
        return pixmap

    def _update_open_button(self) -> None:
        if self._provider.key == "yandex":
            self._open_btn.setText("Открыть в Картах")
            self._open_btn.setToolTip("Открыть текущий вид на Яндекс Картах")
        else:
            self._open_btn.setText("Открыть в OSM")
            self._open_btn.setToolTip("Открыть текущий вид на OpenStreetMap")
        self._open_btn.adjustSize()

    def open_button_rect(self) -> QRectF:
        """Geometry of the in-map "open in maps" button (for host overlays)."""
        return QRectF(self._open_btn.geometry())

    def _open_url(self, url: str) -> None:
        """Open *url* in the system browser (separate method for testing)."""
        QDesktopServices.openUrl(QUrl(url))

    def _open_external_map(self) -> None:
        """Open the draft, marker or current map centre in the web map."""
        point = self._draft or self._marker
        if point is not None:
            latitude, longitude = point
            marker = True
        else:
            latitude, longitude = self.center()
            marker = False
        self._open_url(
            self._provider.external_url(
                latitude, longitude, self._zoom, marker=marker
            )
        )

    def latlon_at(self, pos: QPoint | QPointF) -> tuple[float, float]:
        """Convert a widget position to ``(lat, lon)``."""
        cx, cy = self._center_world
        x = cx + (float(pos.x()) - self.width() / 2.0)
        y = cy + (float(pos.y()) - self.height() / 2.0)
        return osm.world_to_latlon(x, y, self._zoom)

    def _project(self, latitude: float, longitude: float) -> QPointF:
        wx, wy = osm.latlon_to_world(latitude, longitude, self._zoom)
        cx, cy = self._center_world
        size = float(osm.world_size(self._zoom))
        dx = wx - cx
        if dx > size / 2.0:
            dx -= size
        elif dx < -size / 2.0:
            dx += size
        return QPointF(self.width() / 2.0 + dx, self.height() / 2.0 + (wy - cy))

    def _set_center_world(self, x: float, y: float, zoom: int) -> None:
        self._center_lat, self._center_lon = osm.world_to_latlon(x, y, zoom)
        self._clusters_dirty = True

    # -- public API --------------------------------------------------------
    def center(self) -> tuple[float, float]:
        return self._center_lat, self._center_lon

    def zoom(self) -> int:
        return self._zoom

    def set_center(
        self,
        latitude: float,
        longitude: float,
        zoom: Optional[int] = None,
        *,
        emit: bool = False,
    ) -> None:
        self._center_lat = osm.clamp_lat(latitude)
        self._center_lon = osm.clamp_lon(longitude)
        if zoom is not None:
            self._zoom = self._clamp_zoom(zoom)
        self._clusters_dirty = True
        self.update()
        if emit:
            self._emit_view()

    def zoom_in(self) -> None:
        self._zoom_by(1, QPoint(self.width() // 2, self.height() // 2))

    def zoom_out(self) -> None:
        self._zoom_by(-1, QPoint(self.width() // 2, self.height() // 2))

    def marker(self) -> Optional[tuple[float, float]]:
        return self._marker

    def set_marker(self, latitude: Optional[float], longitude: Optional[float] = None) -> None:
        if latitude is None or longitude is None or not is_valid(latitude, longitude):
            self._marker = None
        else:
            self._marker = (float(latitude), float(longitude))
        self.update()

    def photos(self) -> list[Photo]:
        return list(self._photos)

    def photo_count(self) -> int:
        return len(self._photos)

    def set_photos(self, photos: Iterable[Photo]) -> None:
        self._photos = [
            photo
            for photo in photos
            if is_valid(photo.latitude, photo.longitude)
        ]
        self._world_dirty = True
        self._clusters_dirty = True
        self.update()

    def set_selected(self, photo_id: Optional[int]) -> None:
        self._selected_id = photo_id
        self.update()

    def selected_id(self) -> Optional[int]:
        return self._selected_id

    def set_hint(self, text: str) -> None:
        self._hint = text or ""
        self.update()

    def is_picking(self) -> bool:
        return self._pick

    def draft(self) -> Optional[tuple[float, float]]:
        return self._draft

    def set_draft(self, latitude: float, longitude: float) -> None:
        if is_valid(latitude, longitude):
            self._draft = (float(latitude), float(longitude))
            self.update()

    def begin_pick(
        self,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ) -> None:
        """Enter coordinate-picking mode, keeping the current marker as draft."""
        self._pick = True
        if latitude is not None and longitude is not None and is_valid(latitude, longitude):
            self._draft = (float(latitude), float(longitude))
        elif self._draft is None:
            self._draft = self._marker
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.update()

    def end_pick(self) -> None:
        self._pick = False
        self._draft = None
        self.unsetCursor()
        self.update()

    def fit_all(self) -> None:
        """Zoom so every photo marker is visible (no-op when empty)."""
        points = [
            (photo.latitude, photo.longitude)
            for photo in self._photos
            if is_valid(photo.latitude, photo.longitude)
        ]
        if not points:
            return
        lat, lon, zoom = osm.fit_bounds(
            points,
            max(self.width(), 120),
            max(self.height(), 120),
            padding=46,
            min_zoom=self._provider.min_zoom,
            max_zoom=self._provider.max_zoom,
        )
        self.set_center(lat, lon, zoom, emit=True)

    def photo_at(self, pos: QPoint | QPointF) -> Optional[int]:
        cluster = self._cluster_at(pos)
        return cluster.photo_id if cluster is not None else None

    def has_marker_in_view(self) -> bool:
        """True when at least one photo marker is currently on screen."""
        self._ensure_clusters()
        return bool(self._clusters)

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        pal = theme_manager().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        frame = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(frame, 9.0, 9.0)
        painter.setClipPath(clip)
        # The map itself is light (Yandex/OSM tiles), so keep the placeholder
        # light in both themes: the black Yandex logo stays readable while
        # tiles are loading or unavailable.
        painter.fillPath(
            clip,
            QColor(pal.map_placeholder_bg),
        )

        self._paint_tiles(painter)
        self._paint_markers(painter)
        if self._pick:
            self._paint_draft(painter)
        self._paint_hint(painter)
        self._paint_attribution(painter)

        painter.setClipping(False)
        if self._pick:
            border_color = QColor(pal.accent)
            border_width = 2.0
        else:
            border_color = _qcolor(pal.border)
            border_width = 1.0
        painter.setPen(QPen(border_color, border_width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(frame, 9.0, 9.0)
        painter.end()

    def _paint_tiles(self, painter: QPainter) -> None:
        if self._loader is None or self.width() < 2 or self.height() < 2:
            return
        cx, cy = self._center_world
        x0, x1, y0, y1 = osm.visible_tiles(
            cx, cy, self.width(), self.height(), self._zoom
        )
        left = cx - self.width() / 2.0
        top = cy - self.height() / 2.0
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                pixmap = self._loader.request(self._zoom, tx, ty)
                if pixmap is None or pixmap.isNull():
                    continue
                target = QRectF(
                    tx * osm.TILE_SIZE - left,
                    ty * osm.TILE_SIZE - top,
                    osm.TILE_SIZE,
                    osm.TILE_SIZE,
                )
                painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))

    def _paint_markers(self, painter: QPainter) -> None:
        if self._photos:
            self._ensure_clusters()
            pal = theme_manager().palette
            accent = QColor(pal.accent)
            outline = QColor(pal.accent_text)
            for cluster in self._clusters:
                if cluster.count == 1:
                    selected = cluster.photo_id == self._selected_id
                    if selected:
                        self._draw_pin(painter, cluster.point, accent)
                    else:
                        painter.setPen(QPen(outline, 1.5))
                        painter.setBrush(accent)
                        painter.drawEllipse(cluster.point, 5.5, 5.5)
                else:
                    radius = cluster.radius()
                    fill = QColor(accent)
                    fill.setAlpha(215)
                    painter.setPen(QPen(outline, 1.6))
                    painter.setBrush(fill)
                    painter.drawEllipse(cluster.point, radius, radius)
                    painter.setPen(outline)
                    font = QFont(self.font())
                    font.setPixelSize(max(11, font.pixelSize() - 2))
                    font.setWeight(QFont.Weight.DemiBold)
                    painter.setFont(font)
                    painter.drawText(
                        QRectF(
                            cluster.point.x() - radius,
                            cluster.point.y() - radius,
                            radius * 2,
                            radius * 2,
                        ),
                        Qt.AlignmentFlag.AlignCenter,
                        str(cluster.count),
                    )
            return

        if self._marker is not None and not self._pick:
            pal = theme_manager().palette
            self._draw_pin(
                painter, self._project(*self._marker), QColor(pal.accent)
            )

    def _paint_draft(self, painter: QPainter) -> None:
        if self._draft is None:
            return
        pal = theme_manager().palette
        self._draw_pin(painter, self._project(*self._draft), QColor(pal.accent))

    def _draw_pin(self, painter: QPainter, point: QPointF, color: QColor) -> None:
        """A teardrop pin whose tip sits exactly on *point*."""
        x, y = point.x(), point.y()
        head = QPainterPath()
        head.addEllipse(QPointF(x, y - 17.0), 8.8, 8.8)
        tip = QPainterPath()
        tip.moveTo(x - 5.2, y - 11.0)
        tip.lineTo(x + 5.2, y - 11.0)
        tip.lineTo(x, y)
        tip.closeSubpath()
        pin = head.united(tip)

        outline = QColor(theme_manager().palette.accent_text)
        painter.setPen(QPen(outline, 2.0))
        painter.setBrush(color)
        painter.drawPath(pin)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(outline)
        painter.drawEllipse(QPointF(x, y - 17.0), 3.0, 3.0)

    def _paint_hint(self, painter: QPainter) -> None:
        if not self._hint or self.width() < 80:
            return
        if self._pick and self._draft is not None:
            return
        pal = theme_manager().palette
        font = QFont(self.font())
        font.setPixelSize(max(13, font.pixelSize()))
        metrics = QFontMetrics(font)
        lines = self._hint.split("\n")
        width = max(metrics.horizontalAdvance(line) for line in lines) + 28
        width = min(width, self.width() - 12)
        height = metrics.height() * len(lines) + 16
        rect = QRectF(
            (self.width() - width) / 2.0,
            (self.height() - height) / 2.0,
            width,
            height,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        background = QColor(pal.menu_bg)
        background.setAlpha(235)
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 9.0, 9.0)
        painter.setPen(QColor(pal.text))
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._hint)

    def _paint_attribution(self, painter: QPainter) -> None:
        pal = theme_manager().palette
        font = QFont(self.font())
        font.setPixelSize(max(10, font.pixelSize() - 3))
        metrics = QFontMetrics(font)
        text = self._provider.attribution
        terms = self._provider.terms_label if self._provider.terms_url else ""
        text_w = metrics.horizontalAdvance(text) + 14
        terms_w = metrics.horizontalAdvance(terms) + 14 if terms else 0.0
        text_h = metrics.height() + 4
        logo = self._logo_pixmap

        if logo is not None and not logo.isNull():
            # The official logo image already contains the indentation area,
            # so it is placed flush against the corner without a plate.
            logo_x = float(self.width() - logo.width())
            logo_y = float(self.height() - logo.height())
            self._logo_rect = QRectF(
                logo_x, logo_y, logo.width(), logo.height()
            )
            text_y = logo_y + (logo.height() - text_h) / 2.0
            text_x = max(6.0, logo_x - text_w - 4.0)
            terms_x = text_x - terms_w - 4.0
            if terms and terms_x < 6.0:
                # Narrow map: put the terms link above the logo.
                terms_x = max(6.0, self.width() - terms_w - 7.0)
                terms_y = max(6.0, logo_y - text_h - 4.0)
            else:
                terms_y = text_y
        else:
            self._logo_rect = QRectF()
            text_y = self.height() - text_h - 7.0
            text_x = max(6.0, self.width() - text_w - 7.0)
            terms_x = text_x - terms_w - 4.0
            if terms and terms_x < 6.0:
                terms_x = max(6.0, self.width() - terms_w - 7.0)
                terms_y = max(6.0, text_y - text_h - 4.0)
            else:
                terms_y = text_y

        overlay = QColor(*pal.shadow_rgb, max(120, pal.shadow_alpha))
        overlay_text = QColor(pal.accent_text)
        overlay_text.setAlpha(235)
        self._terms_rect = (
            QRectF(terms_x, terms_y, terms_w, text_h) if terms else QRectF()
        )
        if terms:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(overlay)
            painter.drawRoundedRect(self._terms_rect, 5.0, 5.0)
            link_font = QFont(font)
            link_font.setUnderline(True)
            painter.setFont(link_font)
            painter.setPen(overlay_text)
            painter.drawText(
                self._terms_rect,
                Qt.AlignmentFlag.AlignCenter,
                terms,
            )

        self._attribution_rect = QRectF(text_x, text_y, text_w, text_h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(overlay)
        painter.drawRoundedRect(self._attribution_rect, 5.0, 5.0)
        painter.setFont(font)
        painter.setPen(overlay_text)
        painter.drawText(
            self._attribution_rect,
            Qt.AlignmentFlag.AlignCenter,
            text,
        )

        if logo is not None and not logo.isNull():
            painter.drawPixmap(int(logo_x), int(logo_y), logo)

        error = self._loader.error_text() if self._loader is not None else ""
        if error:
            error_font = QFont(self.font())
            error_font.setPixelSize(max(12, error_font.pixelSize() - 1))
            error_metrics = QFontMetrics(error_font)
            width = min(
                self.width() - 16,
                error_metrics.horizontalAdvance(error) + 18,
            )
            height = error_metrics.height() + 6
            rect = QRectF((self.width() - width) / 2.0, 8.0, width, height)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(overlay)
            painter.drawRoundedRect(rect, 6.0, 6.0)
            painter.setPen(QColor(pal.amber))
            painter.setFont(error_font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, error)

    # -- clusters ----------------------------------------------------------
    def _ensure_world_points(self) -> None:
        if not self._world_dirty and self._world_zoom == self._zoom:
            return
        self._world_points = [
            (photo, *osm.latlon_to_world(photo.latitude, photo.longitude, self._zoom))
            for photo in self._photos
        ]
        self._world_zoom = self._zoom
        self._world_dirty = False

    def _ensure_clusters(self) -> None:
        if not self._clusters_dirty:
            return
        self._clusters_dirty = False
        self._clusters = []
        if not self._photos or self.width() <= 0 or self.height() <= 0:
            return

        self._ensure_world_points()
        cx, cy = self._center_world
        size = float(osm.world_size(self._zoom))
        margin = 90.0
        cells: dict[tuple[int, int], list[tuple[Photo, QPointF]]] = {}
        for photo, wx, wy in self._world_points:
            dx = wx - cx
            if dx > size / 2.0:
                dx -= size
            elif dx < -size / 2.0:
                dx += size
            point = QPointF(self.width() / 2.0 + dx, self.height() / 2.0 + (wy - cy))
            if (
                point.x() < -margin
                or point.x() > self.width() + margin
                or point.y() < -margin
                or point.y() > self.height() + margin
            ):
                continue
            cell = (int(point.x() // _CLUSTER_CELL), int(point.y() // _CLUSTER_CELL))
            cells.setdefault(cell, []).append((photo, point))

        for items in cells.values():
            if len(items) == 1:
                photo, point = items[0]
                self._clusters.append(_Cluster(point, (photo.id,), photo))
                continue
            x = sum(point.x() for _, point in items) / len(items)
            y = sum(point.y() for _, point in items) / len(items)
            ids = tuple(photo.id for photo, _ in items)
            self._clusters.append(_Cluster(QPointF(x, y), ids, None))

    def _cluster_at(self, pos: QPoint | QPointF) -> Optional[_Cluster]:
        if not self._photos:
            return None
        self._ensure_clusters()
        point = QPointF(pos)
        best: Optional[_Cluster] = None
        best_distance = float("inf")
        for cluster in self._clusters:
            dx = cluster.point.x() - point.x()
            dy = cluster.point.y() - point.y()
            distance = math.hypot(dx, dy)
            limit = cluster.radius() + 4.0 if cluster.count > 1 else _HIT_RADIUS
            if distance <= limit and distance < best_distance:
                best = cluster
                best_distance = distance
        return best

    # -- input -------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position().toPoint()
        self._press_pos = pos
        self._dragging = False
        self._dragging_pin = False
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if self._pick and self._draft is not None:
            marker_pos = self._project(*self._draft)
            if math.hypot(marker_pos.x() - pos.x(), marker_pos.y() - pos.y()) <= _HIT_RADIUS:
                self._dragging_pin = True
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        if self._press_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            dx = pos.x() - self._press_pos.x()
            dy = pos.y() - self._press_pos.y()
            if not self._dragging and math.hypot(dx, dy) < _DRAG_THRESHOLD:
                return
            if self._dragging_pin:
                lat, lon = self.latlon_at(pos)
                self._draft = (lat, lon)
                self.picked.emit(lat, lon)
                self.update()
                return
            self._dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            cx, cy = self._center_world
            self._set_center_world(cx - dx, cy - dy, self._zoom)
            self._press_pos = pos
            self.update()
            return

        if self._pick:
            return
        self._show_hover_tooltip(pos)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        pos = event.position().toPoint()
        dragged = self._dragging
        dragging_pin = self._dragging_pin
        self._press_pos = None
        self._dragging = False
        self._dragging_pin = False
        self.unsetCursor()
        if self._pick:
            self.setCursor(Qt.CursorShape.CrossCursor)

        if not dragged:
            if self._terms_rect.contains(QPointF(pos)) and self._provider.terms_url:
                self._open_url(self._provider.terms_url)
                return
            if (
                self._logo_rect.contains(QPointF(pos))
                or self._attribution_rect.contains(QPointF(pos))
            ):
                self._open_url(self._provider.attribution_url)
                return

        if dragged:
            self._emit_view()
            return

        if self._pick:
            if dragging_pin and self._draft is not None:
                self.picked.emit(*self._draft)
                return
            lat, lon = self.latlon_at(pos)
            self._draft = (lat, lon)
            self.update()
            self.picked.emit(lat, lon)
            return

        cluster = self._cluster_at(pos)
        if cluster is not None:
            if cluster.count > 1:
                self._zoom_by(2, cluster.point.toPoint())
            elif cluster.photo_id is not None:
                self.photo_clicked.emit(cluster.photo_id)
            return

        lat, lon = self.latlon_at(pos)
        self.clicked.emit(lat, lon)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        cluster = self._cluster_at(event.position())
        if cluster is not None:
            if cluster.count > 1:
                self._zoom_by(2, cluster.point.toPoint())
            elif cluster.photo_id is not None:
                self.photo_activated.emit(cluster.photo_id)

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if not delta:
            return
        self._zoom_by(1 if delta > 0 else -1, event.position().toPoint())
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._pick:
            self.pick_cancelled.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._tooltip_text = ""
        QToolTip.hideText()
        super().leaveEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        self._clusters_dirty = True
        self._open_btn.adjustSize()
        self._open_btn.move(_MAP_BUTTON_MARGIN, _MAP_BUTTON_MARGIN)
        self._open_btn.raise_()
        super().resizeEvent(event)

    # -- internals ---------------------------------------------------------
    def _zoom_by(self, delta: int, anchor: QPoint) -> None:
        target = self._clamp_zoom(self._zoom + int(delta))
        if target == self._zoom:
            return
        lat, lon = self.latlon_at(anchor)
        self._zoom = target
        wx, wy = osm.latlon_to_world(lat, lon, target)
        self._set_center_world(
            wx - (anchor.x() - self.width() / 2.0),
            wy - (anchor.y() - self.height() / 2.0),
            target,
        )
        self.update()
        self._emit_view()

    def _emit_view(self) -> None:
        self.view_changed.emit(self._center_lat, self._center_lon, self._zoom)

    def _show_hover_tooltip(self, pos: QPoint) -> None:
        cluster = self._cluster_at(pos)
        if cluster is None:
            if self._tooltip_text:
                self._tooltip_text = ""
                QToolTip.hideText()
            return

        if cluster.count > 1:
            text = f"{cluster.count} фото\nНажмите, чтобы приблизить"
        elif cluster.photo is not None:
            photo = cluster.photo
            parts = [photo.file_name]
            if photo.date_taken:
                parts.append(photo.date_taken.replace("T", " "))
            if photo.camera_model:
                parts.append(photo.camera_model)
            text = "\n".join(parts)
        else:
            return

        if text != self._tooltip_text:
            self._tooltip_text = text
            QToolTip.showText(self.mapToGlobal(pos), text, self)

    def _on_tile_ready(self, z: int, x: int, y: int) -> None:
        if z == self._zoom:
            self.update()

    def _on_theme_changed(self, _config: ThemeConfig, _palette: ThemePalette) -> None:
        self._update_open_button()
        self._open_btn.move(_MAP_BUTTON_MARGIN, _MAP_BUTTON_MARGIN)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(360, 240)


__all__ = ["MapWidget", "load_last_view", "save_last_view"]
