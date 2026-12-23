"""Quick Look-style photo viewer with lightweight translucent overlays.

The photograph is the primary element: it fills the window edge-to-edge with no
margins, and all chrome floats on top of it — a translucent title pill at the
top, a minimal tool capsule and an optional thumbnail carousel at the bottom.
Fullscreen mode hides the pill, keeps the auto-hiding controls and adds a subtle
matte frame only where the photo does not fill the screen.

Extra interaction:
* hover arrows near the left/right photo edges navigate to neighbouring files;
* the bottom filmstrip can be toggled (``C`` or the toolbar button);
* photos can be rotated in 90° steps without touching the original file;
* zooming is anchored under the cursor (wheel / pinch) or at the view centre
  (buttons / slider) and keeps the photo smoothly downscaled via mipmaps.

Raster files are loaded through :class:`QImageReader` (downscaled when extremely
large so memory stays bounded).  RAW files cannot be decoded by Qt, so their
embedded preview is extracted with ExifTool instead.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QImageReader,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
    QTransform,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core import paths, thumbnail
from core.models import RASTER_EXTENSIONS, Photo

from . import icons
from .theme import ThemeConfig, ThemePalette, theme_manager

#: Longest edge a raster image is decoded to.  Prevents multi-hundred-megabyte
#: pixmaps for very high resolution files while keeping detail for zooming.
_MAX_DECODE_EDGE = 6000
_MIN_SCALE = 0.05
_MAX_SCALE = 12.0
_WHEEL_ZOOM = 1.0015  # factor per wheel unit; 120 units ≈ 1.20x
_FULLSCREEN_MARGIN = 34.0
_SLIDER_RANGE = 1000

#: Overlay controls in fullscreen hide after this much inactivity.
_OVERLAY_TIMEOUT_MS = 2600

#: Floating overlay geometry (positions over the edge-to-edge photo).
_OVERLAY_EDGE_PAD = 14
_FOOTER_PAD = 16
_OVERLAY_GAP = 10
_ARROW_SIZE = 44
_ARROW_EDGE_GAP = 16
_HEADER_MAX_WIDTH = 520
_FOOTER_MIN_WIDTH = 300
_CAROUSEL_MAX_WIDTH = 720
_CAROUSEL_MIN_WIDTH = 220
_FRAME_RESIZE_BORDER = 6


def _scale_to_slider(scale: float) -> int:
    """Map a zoom scale to the logarithmic slider position."""
    scale = max(_MIN_SCALE, min(_MAX_SCALE, float(scale)))
    ratio = math.log(scale / _MIN_SCALE) / math.log(_MAX_SCALE / _MIN_SCALE)
    return round(max(0.0, min(1.0, ratio)) * _SLIDER_RANGE)


def _slider_to_scale(value: int) -> float:
    """Map a slider position back to a zoom scale."""
    ratio = max(0, min(_SLIDER_RANGE, int(value))) / _SLIDER_RANGE
    return _MIN_SCALE * (_MAX_SCALE / _MIN_SCALE) ** ratio


class _OverlaySurface(QWidget):
    """A light translucent rounded surface used by the viewer's chrome."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        radius: float = 18.0,
        dark_alpha: int = 190,
        light_alpha: int = 214,
    ):
        super().__init__(parent)
        self._radius = float(radius)
        self._dark_alpha = int(dark_alpha)
        self._light_alpha = int(light_alpha)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        theme_manager().changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, *_args) -> None:
        self.update()

    def set_corner_radius(self, radius: float) -> None:
        self._radius = max(0.0, float(radius))
        self.update()

    def _fill_color(self, palette: ThemePalette) -> QColor:
        if palette.is_dark:
            return QColor(26, 26, 28, self._dark_alpha)
        return QColor(250, 250, 252, self._light_alpha)

    @staticmethod
    def _border_color(palette: ThemePalette) -> QColor:
        if palette.is_dark:
            return QColor(255, 255, 255, 28)
        return QColor(20, 20, 22, 22)

    def _paint_surface(self, painter: QPainter) -> None:
        palette = theme_manager().palette
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if rect.width() <= 0 or rect.height() <= 0:
            return
        radius = min(self._radius, rect.width() / 2.0, rect.height() / 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillPath(path, self._fill_color(palette))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(self._border_color(palette), 1.0))
        painter.drawPath(path)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        self._paint_surface(painter)
        painter.end()


class EdgeArrowButton(QAbstractButton):
    """Semi-transparent circular chevron shown near a photo edge on hover."""

    def __init__(
        self, direction: int, tooltip: str, parent: Optional[QWidget] = None
    ):
        super().__init__(parent)
        self._direction = -1 if direction < 0 else 1
        self._hovered = False
        self.setFixedSize(_ARROW_SIZE, _ARROW_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setAutoFillBackground(False)

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(3.0, 3.0, -3.0, -3.0)

        alpha = 168 if self._hovered else 104
        border_alpha = 52 if self._hovered else 32
        painter.setBrush(QColor(16, 16, 20, alpha))
        painter.setPen(QPen(QColor(255, 255, 255, border_alpha), 1.0))
        painter.drawEllipse(rect)

        pen = QPen(QColor(255, 255, 255, 248 if self._hovered else 214), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        cx = rect.center().x()
        cy = rect.center().y()
        half_h = 6.5
        half_w = 3.2
        if self._direction < 0:
            tip_x, back_x = cx - half_w, cx + half_w
        else:
            tip_x, back_x = cx + half_w, cx - half_w
        chevron = QPainterPath()
        chevron.moveTo(back_x, cy - half_h)
        chevron.lineTo(tip_x, cy)
        chevron.lineTo(back_x, cy + half_h)
        painter.drawPath(chevron)
        painter.end()


class ThumbnailCarousel(_OverlaySurface):
    """Compact bottom filmstrip with the current photo centred and selected."""

    photo_selected = pyqtSignal(int)

    _THUMB_HEIGHT = 50.0
    _PAD_X = 12.0
    _PAD_Y = 10.0
    _SPACING = 7.0
    _CACHE_LIMIT = 300

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent, radius=16.0, dark_alpha=188, light_alpha=212)
        self._photos: list[Photo] = []
        self._current = 0
        self._widths: list[float] = []
        self._lefts: list[float] = []
        self._centers: list[float] = []
        self._total_width = 0.0
        self._scroll_left = 0.0
        self._thumb_cache: dict[int, QPixmap] = {}
        self._hover_index = -1

        self._scroll_anim = QVariantAnimation(self)
        self._scroll_anim.setDuration(170)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll_anim.valueChanged.connect(self._on_scroll_animation)

        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(round(self._THUMB_HEIGHT + 2.0 * self._PAD_Y))
        self.setMinimumWidth(_CAROUSEL_MIN_WIDTH)
        self.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )

    # -- content -----------------------------------------------------------
    def set_photos(self, photos: list[Photo], current: int = 0) -> None:
        self._scroll_anim.stop()
        self._photos = list(photos)
        self._current = self._clamp_index(current)
        self._thumb_cache.clear()
        self._hover_index = -1
        self._rebuild_layout()
        self._scroll_left = self._scroll_for_index(self._current)
        self.update()

    def set_current(self, index: int, animate: bool = True) -> None:
        if not self._photos:
            self._current = 0
            return
        index = self._clamp_index(index)
        if index == self._current:
            return
        self._current = index
        self._hover_index = -1
        self._center_on_current(animate)

    def current_index(self) -> int:
        return self._current

    def content_width(self) -> float:
        return self._total_width

    def _clamp_index(self, index: int) -> int:
        if not self._photos:
            return 0
        return max(0, min(int(index), len(self._photos) - 1))

    def _rebuild_layout(self) -> None:
        self._widths = []
        self._lefts = []
        self._centers = []
        pos = 0.0
        for photo in self._photos:
            if photo.is_portrait:
                width = self._THUMB_HEIGHT * 3.0 / 4.0
            else:
                width = self._THUMB_HEIGHT * 4.0 / 3.0
            self._widths.append(width)
            self._lefts.append(pos)
            self._centers.append(pos + width / 2.0)
            pos += width + self._SPACING
        self._total_width = max(0.0, pos - self._SPACING) if self._photos else 0.0

    def _inner_width(self) -> float:
        return max(1.0, float(self.width()) - 2.0 * self._PAD_X)

    def _max_scroll(self) -> float:
        return max(0.0, self._total_width - self._inner_width())

    def _scroll_for_index(self, index: int) -> float:
        if not self._photos:
            return 0.0
        if self._total_width <= self._inner_width():
            return 0.0
        return max(
            0.0,
            min(
                self._max_scroll(),
                self._centers[index] - self._inner_width() / 2.0,
            ),
        )

    def _content_origin_x(self) -> float:
        inner = max(0.0, float(self.width()) - 2.0 * self._PAD_X)
        extra = max(0.0, (inner - self._total_width) / 2.0)
        return self._PAD_X + extra - self._scroll_left

    def _center_on_current(self, animate: bool) -> None:
        target = self._scroll_for_index(self._current)
        if (
            animate
            and self.isVisible()
            and self._scroll_anim.state() != QVariantAnimation.State.Running
            and abs(target - self._scroll_left) > 0.5
        ):
            self._scroll_anim.stop()
            self._scroll_anim.setStartValue(float(self._scroll_left))
            self._scroll_anim.setEndValue(float(target))
            self._scroll_anim.start()
            return
        self._scroll_anim.stop()
        self._scroll_left = target
        self.update()

    def _on_scroll_animation(self, value) -> None:
        try:
            self._scroll_left = float(value)
        except (TypeError, ValueError):
            return
        self.update()

    # -- thumbnails --------------------------------------------------------
    def _thumbnail(self, index: int) -> Optional[QPixmap]:
        if index in self._thumb_cache:
            pixmap = self._thumb_cache[index]
            return pixmap if not pixmap.isNull() else None
        pixmap = QPixmap()
        try:
            photo = self._photos[index]
        except IndexError:
            return None
        if photo.thumb_name:
            thumb_path = paths.thumbnail_cache_dir() / photo.thumb_name
            if thumb_path.is_file():
                pixmap = QPixmap(str(thumb_path))
        if len(self._thumb_cache) >= self._CACHE_LIMIT:
            self._thumb_cache.clear()
        self._thumb_cache[index] = pixmap
        return pixmap if not pixmap.isNull() else None

    def _index_at(self, pos: QPointF) -> int:
        if not self._photos or not self._lefts:
            return -1
        origin = self._content_origin_x()
        content_x = float(pos.x()) - origin
        index = bisect_right(self._lefts, content_x) - 1
        if 0 <= index < len(self._lefts):
            if content_x <= self._lefts[index] + self._widths[index] + 0.5:
                return index
        return -1

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        self._paint_surface(painter)
        if not self._photos:
            painter.end()
            return

        palette = theme_manager().palette
        origin = self._content_origin_x()
        max_width = max(self._widths) if self._widths else 0.0

        painter.save()
        outer_clip = QPainterPath()
        outer_clip.addRoundedRect(
            QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0),
            max(0.0, self._radius - 1.0),
            max(0.0, self._radius - 1.0),
        )
        painter.setClipPath(outer_clip)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        start = max(
            0, bisect_left(self._centers, -origin - max_width - self._SPACING)
        )
        end = min(
            len(self._photos),
            bisect_right(
                self._centers, self.width() - origin + max_width + self._SPACING
            ),
        )
        for index in range(start, end):
            x = origin + self._lefts[index]
            rect = QRectF(
                x, self._PAD_Y, self._widths[index], self._THUMB_HEIGHT
            )
            if rect.right() < -2.0 or rect.left() > self.width() + 2.0:
                continue
            selected = index == self._current
            hovered = index == self._hover_index

            painter.save()
            if not selected:
                painter.setOpacity(0.94 if hovered else 0.74)
            thumb_clip = QPainterPath()
            thumb_clip.addRoundedRect(rect, 6.0, 6.0)
            painter.setClipPath(thumb_clip, Qt.ClipOperation.IntersectClip)
            pixmap = self._thumbnail(index)
            if pixmap is not None:
                painter.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))
            else:
                painter.fillRect(rect, QColor(palette.placeholder_bg))
                glyph_pen = QPen(QColor(palette.muted), 1.2)
                glyph_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                glyph_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(glyph_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                cx, cy = rect.center().x(), rect.center().y()
                painter.drawRoundedRect(
                    QRectF(cx - 8.0, cy - 5.5, 16.0, 11.0), 2.0, 2.0
                )
                painter.drawEllipse(QRectF(cx - 4.5, cy - 3.0, 3.0, 3.0))
            painter.restore()

            # Selection / hover outline is painted outside the image clip.
            painter.save()
            if selected:
                pen = QPen(QColor(palette.accent), 2.0)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(
                    rect.adjusted(1.0, 1.0, -1.0, -1.0), 6.0, 6.0
                )
            elif hovered:
                pen = QPen(QColor(palette.text_strong), 1.2)
                pen.setColor(QColor(pen.color().red(), pen.color().green(),
                                    pen.color().blue(), 110))
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(
                    rect.adjusted(0.6, 0.6, -0.6, -0.6), 6.0, 6.0
                )
            painter.restore()
        painter.restore()
        painter.end()

    # -- interaction -------------------------------------------------------
    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._scroll_anim.stop()
        self._scroll_left = self._scroll_for_index(self._current)
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        index = self._index_at(event.position())
        if index != self._hover_index:
            self._hover_index = index
            if 0 <= index < len(self._photos):
                self.setToolTip(self._photos[index].file_name)
            else:
                self.setToolTip("")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self._hover_index != -1:
            self._hover_index = -1
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._index_at(event.position())
            if index >= 0:
                self.photo_selected.emit(index)
                event.accept()
                return
        super().mousePressEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if not self._photos or self._max_scroll() <= 0.0:
            event.accept()
            return
        delta = event.angleDelta().y() or event.angleDelta().x()
        if delta:
            step = -float(delta) / 120.0 * 96.0
            self._scroll_anim.stop()
            self._scroll_left = max(
                0.0,
                min(self._max_scroll(), self._scroll_left + step),
            )
            self.update()
        event.accept()


class ZoomView(QGraphicsView):
    """Graphics view with smooth mipmapped rendering, anchored zoom and panning."""

    zoomed = pyqtSignal(int)  # zoom percentage

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._source: Optional[QPixmap] = None
        self._item: Optional[QGraphicsPixmapItem] = None
        self._mipmap: Optional[QPixmap] = None
        self._mipmap_threshold = 0.0
        self._mipmap_timer = QTimer(self)
        self._mipmap_timer.setSingleShot(True)
        # Wheel notches / trackpad events can be spaced more than 120 ms apart.
        # Wait for a real pause so mipmap generation never interrupts a gesture.
        self._mipmap_timer.setInterval(360)
        self._mipmap_timer.timeout.connect(self._finish_deferred_mipmap)
        self._scale = 1.0
        self._rotation = 0.0
        self.fit_mode = True
        self._presentation = False

        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setViewportUpdateMode(
            QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate
        )
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QColor(theme_manager().palette.viewer_bg))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Quick Look never shows bulky scrollbars; panning is done by dragging.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

        theme_manager().changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        self.setBackgroundBrush(QColor(palette.viewer_bg))
        self.viewport().update()

    # -- content -----------------------------------------------------------
    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._mipmap_timer.stop()
        self._scene.clear()
        self._source = None
        self._item = None
        self._mipmap = None
        self._mipmap_threshold = 0.0
        self._rotation = 0.0
        if pixmap.isNull():
            self._scale = 1.0
            self.fit_mode = True
            self._update_cursor()
            self._emit_zoom()
            self.viewport().update()
            return
        self._source = pixmap
        self._item = self._scene.addPixmap(pixmap)
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._apply_item_transform()
        self.resetTransform()
        self._scale = 1.0
        self.fit_mode = True
        self.fit_to_window()

    def has_image(self) -> bool:
        return self._item is not None

    def scale_factor(self) -> float:
        return self._scale

    def image_aspect(self) -> Optional[float]:
        """Aspect ratio of the displayed image, including viewing rotation."""
        if self._item is None:
            return None
        rect = self._item.sceneBoundingRect()
        if rect.width() <= 0.0 or rect.height() <= 0.0:
            return None
        return rect.width() / rect.height()

    def rotation(self) -> int:
        """Current viewing rotation in degrees (0, 90, 180, 270)."""
        return int(round(self._rotation)) % 360

    def set_presentation(self, enabled: bool) -> None:
        """Fullscreen presentation paints a subtle matte frame around the
        photo wherever it does not fill the screen (letterboxed photos)."""
        enabled = bool(enabled)
        if enabled == self._presentation:
            return
        self._presentation = enabled
        if self.fit_mode:
            self.fit_to_window()
        self.viewport().update()

    def is_presentation(self) -> bool:
        return self._presentation

    # -- quality -----------------------------------------------------------
    def _rebuild_mipmap(self) -> None:
        """Pre-scale the source smoothly so the final view downscale is mild."""
        if self._source is None or self._scale <= 0.0:
            self._mipmap = None
            self._mipmap_threshold = 0.0
            return
        dpr = self.devicePixelRatioF() or 1.0
        target_w = self._source.width() * self._scale * dpr * 2.0
        # Near native size the original is already the best source.
        if target_w >= self._source.width() * 0.9:
            self._mipmap = None
            self._mipmap_threshold = 0.0
            return
        target_w = max(320.0, target_w)
        # Reuse an existing mipmap while it still has enough pixels for the
        # new fit; this keeps window resizing smooth for very large photos.
        if (
            self._mipmap is not None
            and self._mipmap.width() >= target_w * 0.75
        ):
            self._mipmap_threshold = self._scale * 2.0
            return
        target_h = target_w * self._source.height() / self._source.width()
        mipmap = self._source.scaled(
            int(round(target_w)),
            int(round(target_h)),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if mipmap.isNull() or mipmap.width() >= self._source.width():
            self._mipmap = None
            self._mipmap_threshold = 0.0
            return
        self._mipmap = mipmap
        # Switch back to the full-resolution source once the display catches
        # up with the 2x oversampled mipmap.
        self._mipmap_threshold = self._scale * 2.0

    def _schedule_mipmap_rebuild(self) -> None:
        """Defer expensive resampling until a continuous zoom gesture pauses."""
        self._mipmap_timer.start()

    def _finish_deferred_mipmap(self) -> None:
        if self._item is None:
            return
        self._rebuild_mipmap()
        self._apply_display_pixmap()
        self.viewport().update()

    def _apply_item_transform(self) -> None:
        """Scale the (possibly mipmapped) pixmap to source size and rotate it."""
        if self._item is None or self._source is None:
            return
        pixmap = self._item.pixmap()
        if pixmap.isNull():
            return
        dpr = max(1.0, pixmap.devicePixelRatio())
        logical_w = pixmap.width() / dpr
        logical_h = pixmap.height() / dpr
        if logical_w <= 0 or logical_h <= 0:
            return
        src_w = float(self._source.width())
        src_h = float(self._source.height())
        sx = src_w / logical_w
        sy = src_h / logical_h
        cx = src_w / 2.0
        cy = src_h / 2.0

        transform = QTransform()
        transform.translate(cx, cy)
        transform.rotate(self._rotation)
        transform.translate(-cx, -cy)
        transform.scale(sx, sy)
        self._item.setTransform(transform)
        self._sync_scene_rect()

    def _sync_scene_rect(self) -> None:
        if self._item is None:
            return
        rect = self._item.sceneBoundingRect()
        if self._scene.sceneRect() != rect:
            self._scene.setSceneRect(rect)

    def _apply_display_pixmap(self) -> None:
        if self._item is None or self._source is None:
            return
        use_mipmap = (
            self._mipmap is not None and self._scale <= self._mipmap_threshold
        )
        pixmap = self._mipmap if use_mipmap else self._source
        current = self._item.pixmap()
        if current.isNull() or current.cacheKey() != pixmap.cacheKey():
            # Reassigning an unchanged QGraphicsItem transform marks the whole
            # scene dirty and can cause a visible snap on every zoom tick.
            self._item.setPixmap(pixmap)
            self._apply_item_transform()

    # -- zoom --------------------------------------------------------------
    def _fit_scale(self) -> float:
        if self._item is None:
            return 1.0
        rect = self._scene.sceneRect()
        if rect.width() <= 0 or rect.height() <= 0:
            return 1.0
        viewport = self.viewport()
        vw = max(1.0, float(viewport.width()))
        vh = max(1.0, float(viewport.height()))
        # Windowed mode is aspect-locked to the photo and fits edge-to-edge.
        # Only fullscreen presentation keeps a small safety margin.
        margin = _FULLSCREEN_MARGIN if self._presentation else 0.0
        scale = min(
            max(1.0, vw - 2.0 * margin) / rect.width(),
            max(1.0, vh - 2.0 * margin) / rect.height(),
        )
        return max(1e-4, scale)

    def fit_to_window(self) -> None:
        if self._item is None:
            return
        self._mipmap_timer.stop()
        scale = self._fit_scale()
        self.resetTransform()
        self.scale(scale, scale)
        self._scale = max(1e-6, scale)
        self.fit_mode = True
        self.centerOn(self._item.sceneBoundingRect().center())
        self._rebuild_mipmap()
        self._apply_display_pixmap()
        self._update_cursor()
        self._emit_zoom()
        self.viewport().update()

    def actual_size(self) -> None:
        if self._item is None:
            return
        self._mipmap_timer.stop()
        self.resetTransform()
        self.scale(1.0, 1.0)
        self._scale = 1.0
        self.fit_mode = False
        self.centerOn(self._item.sceneBoundingRect().center())
        self._rebuild_mipmap()
        self._apply_display_pixmap()
        self._update_cursor()
        self._emit_zoom()
        self.viewport().update()

    def _apply_scale_around(
        self, scale: float, anchor_scene: QPointF, anchor_view: QPointF
    ) -> None:
        # Apply only the incremental scale. Resetting the full view transform
        # and re-centering on every wheel tick causes visible jumps on some
        # window managers and during rapid trackpad gestures.
        previous_anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        try:
            factor = scale / self._scale
            self.scale(factor, factor)
            self._scale = scale
            self.fit_mode = False
            # Rebuild the mipmap after the gesture settles; smooth transform
            # filtering keeps every intermediate frame presentable.
            self._schedule_mipmap_rebuild()
            self._apply_display_pixmap()
            # Keep the scene point under the cursor / view centre stationary.
            # Scrollbars snap to integer pixels; fold the remaining sub-pixel
            # error into the transform (translation is in scene units).
            mapped = self.viewportTransform().map(anchor_scene)
            err = QPointF(
                mapped.x() - anchor_view.x(), mapped.y() - anchor_view.y()
            )
            if not err.isNull():
                self.translate(-err.x() / scale, -err.y() / scale)
        finally:
            self.setTransformationAnchor(previous_anchor)
        self._update_cursor()
        self._emit_zoom()
        self.viewport().update()

    def zoom_to(
        self,
        scale: float,
        anchor: Optional[QGraphicsView.ViewportAnchor] = None,
        *,
        focus: Optional[QPointF] = None,
    ) -> None:
        if self._item is None:
            return
        scale = max(_MIN_SCALE, min(_MAX_SCALE, float(scale)))
        if abs(scale - self._scale) / max(scale, 1e-9) < 1e-4:
            return

        viewport = self.viewport()
        if focus is not None:
            anchor_view = QPointF(focus)
        elif anchor == QGraphicsView.ViewportAnchor.AnchorUnderMouse:
            anchor_view = QPointF(viewport.mapFromGlobal(QCursor.pos()))
        else:
            # Buttons, slider and keyboard zoom around the view centre —
            # never around a cursor that merely happens to rest on a button.
            anchor_view = QPointF(viewport.rect().center())

        # mapToScene() would round to pixels; use the exact float mapping so
        # the anchor never drifts by half a pixel between zoom steps.
        anchor_scene = self._map_to_scene_exact(anchor_view)
        self._apply_scale_around(scale, anchor_scene, anchor_view)

    def _map_to_scene_exact(self, view_point: QPointF) -> QPointF:
        inv, ok = self.viewportTransform().inverted()
        if not ok:
            return self.mapToScene(view_point.toPoint())
        return inv.map(view_point)

    def zoom_by(
        self,
        factor: float,
        anchor: Optional[QGraphicsView.ViewportAnchor] = None,
        *,
        focus: Optional[QPointF] = None,
    ) -> None:
        self.zoom_to(self._scale * factor, anchor=anchor, focus=focus)

    def zoom_at(self, factor: float, pos: QPointF) -> None:
        """Zoom by *factor* keeping the scene point under *pos* fixed."""
        self.zoom_by(factor, focus=pos)

    def zoom_percent(self) -> int:
        return round(self._scale * 100)

    def _emit_zoom(self) -> None:
        self.zoomed.emit(self.zoom_percent())

    # -- rotation ----------------------------------------------------------
    def rotate_by(self, degrees: float) -> None:
        if self._item is None:
            return
        self._mipmap_timer.stop()
        angle = (self._rotation + float(degrees)) % 360.0
        if abs(angle - self._rotation) < 1e-6:
            return
        old_center = self._map_to_scene_exact(
            QPointF(self.viewport().rect().center())
        )
        self._rotation = angle
        self._apply_item_transform()
        if self.fit_mode:
            self.fit_to_window()
        else:
            current_scale = self._scale
            self.resetTransform()
            self.scale(current_scale, current_scale)
            self._scale = current_scale
            self.centerOn(old_center)
            self._rebuild_mipmap()
            self._apply_display_pixmap()
            self.centerOn(old_center)
            self._update_cursor()
            self._emit_zoom()
            self.viewport().update()

    def set_rotation(self, degrees: float) -> None:
        if self._item is None:
            self._rotation = 0.0
            return
        self.rotate_by(float(degrees) % 360.0 - self._rotation)

    def rotate_left(self) -> None:
        self.rotate_by(-90)

    def rotate_right(self) -> None:
        self.rotate_by(90)

    # -- geometry helpers --------------------------------------------------
    def visible_photo_rect(self) -> QRectF:
        """Photo bounds in viewport coordinates clipped to the visible area."""
        if self._item is None:
            return QRectF()
        mapped = self.mapFromScene(self._item.sceneBoundingRect()).boundingRect()
        return QRectF(mapped.intersected(self.viewport().rect()))

    def _is_pannable(self) -> bool:
        if self._item is None or self._scale <= 0.0:
            return False
        rect = self._item.sceneBoundingRect()
        vp = self.viewport().rect()
        return (
            rect.width() * self._scale > vp.width() + 1.0
            or rect.height() * self._scale > vp.height() + 1.0
        )

    def _update_cursor(self) -> None:
        if self._is_pannable():
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().paintEvent(event)
        if self._presentation:
            self._draw_photo_matte()

    def _draw_photo_matte(self) -> None:
        if self._item is None:
            return
        mapped = self.mapFromScene(self._item.sceneBoundingRect()).boundingRect()
        if mapped.width() < 8 or mapped.height() < 8:
            return
        photo_rect = QRectF(mapped.adjusted(0, 0, -1, -1))
        matte_rect = photo_rect.adjusted(-13, -13, 13, 13)

        band = QPainterPath()
        band.addRect(matte_rect)
        photo_path = QPainterPath()
        photo_path.addRect(photo_rect)
        band = band.subtracted(photo_path)

        painter = QPainter(self.viewport())
        painter.fillPath(band, QColor(theme_manager().palette.card_bg))
        painter.end()

    # -- events ------------------------------------------------------------
    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if not self.has_image():
            return
        delta = event.angleDelta().y() or event.angleDelta().x()
        if delta:
            # A continuous factor keeps trackpads gentle and mouse wheels
            # decisive without jarring jumps.  Zoom stays anchored under the
            # cursor, just like Quick Look.
            factor = _WHEEL_ZOOM ** delta
            factor = max(0.5, min(2.0, factor))
            pos = QPointF(event.position())
            self.zoom_by(factor, focus=pos)
        event.accept()

    def event(self, event) -> bool:  # noqa: N802 (Qt naming)
        if event.type() == QEvent.Type.NativeGesture:
            try:
                if (
                    event.gestureType()
                    == Qt.NativeGestureType.ZoomNativeGesture
                    and self.has_image()
                ):
                    factor = max(0.5, min(2.0, 1.0 + float(event.value())))
                    self.zoom_by(factor, focus=QPointF(event.position()))
                    event.accept()
                    return True
            except Exception:
                pass
        return super().event(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        if self.fit_mode:
            self.fit_to_window()
        else:
            self._update_cursor()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self.fit_mode:
            self.actual_size()
        else:
            self.fit_to_window()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().mouseReleaseEvent(event)
        self._update_cursor()


class ImageViewer(QDialog):
    """Borderless Quick Look-style viewer with next/previous navigation.

    The client area fills the entire window.  The top photo/title pill acts as
    a native window drag surface, double-clicking it toggles maximize, and the
    six-pixel outer edge resizes the window in-place while preserving the
    current photo's aspect ratio.
    """

    def __init__(
        self,
        photos: list[Photo],
        index: int = 0,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._photos = list(photos)
        self._index = (
            max(0, min(index, len(self._photos) - 1)) if self._photos else 0
        )
        self._settings = QSettings("Pazik", "PazikManager")
        self._syncing_zoom = False
        self._footer_floating = False
        self._was_maximized = False
        self._maximized_to_screen = False
        self._restored_geometry = None
        self._load_scheduled = False
        self._loaded_index: Optional[int] = None
        self._photo_window_initialized = False
        self._enforcing_aspect = False
        self._photo_aspect = (
            self._metadata_aspect(self._photos[self._index])
            if self._photos
            else None
        )
        self._rotations: dict[int, float] = {}
        self._last_hover_pos: Optional[QPoint] = None
        self._drag_offset: Optional[QPoint] = None
        self._image_drag_candidate: Optional[QPoint] = None
        self._image_drag_offset: Optional[QPoint] = None
        self._resize_start_geometry: Optional[QRect] = None
        self._resize_start_global: Optional[QPoint] = None
        self._resize_edges = Qt.Edge(0)
        self._carousel_enabled = self._read_carousel_setting()

        self.setObjectName("PhotoViewer")
        self.setWindowTitle("Просмотр фотографии")
        self.setModal(False)
        self.setMinimumSize(360, 240)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self._restore_size(aspect=self._photo_aspect)

        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)

        self.view = ZoomView(self)
        self._root_layout.addWidget(self.view, 1)

        # Floating title pill (no opaque header bar).
        self.header = _OverlaySurface(
            self, radius=16.0, dark_alpha=150, light_alpha=180
        )
        self.header.setObjectName("ViewerHeader")
        header_l = QHBoxLayout(self.header)
        header_l.setContentsMargins(14, 5, 14, 5)
        header_l.setSpacing(10)
        self.title = QLabel()
        self.title.setObjectName("ViewerTitle")
        self.title.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        header_l.addWidget(self.title, 1)
        self.counter = QLabel()
        self.counter.setObjectName("ViewerMeta")
        self.counter.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        header_l.addWidget(self.counter)

        # Floating lightweight tool capsule.
        self.footer = _OverlaySurface(
            self, radius=20.0, dark_alpha=188, light_alpha=214
        )
        self.footer.setObjectName("ViewerFooter")
        self._build_footer()

        # Bottom filmstrip carousel (toggleable).
        self.carousel = ThumbnailCarousel(self)
        self.carousel_widget = self.carousel
        self.carousel.setObjectName("ViewerCarousel")
        self.carousel.photo_selected.connect(self._on_carousel_selected)
        self.carousel.setVisible(self._carousel_enabled)

        # Hover arrows near the left/right edges of the photo.
        self.prev_btn = EdgeArrowButton(-1, "Предыдущая (←)", self)
        self.next_btn = EdgeArrowButton(1, "Следующая (→)", self)
        self.prev_arrow = self.prev_btn
        self.next_arrow = self.next_btn
        self.prev_btn.clicked.connect(lambda: self.navigate(-1))
        self.next_btn.clicked.connect(lambda: self.navigate(1))
        self.prev_btn.hide()
        self.next_btn.hide()

        self._overlay_timer = QTimer(self)
        self._overlay_timer.setSingleShot(True)
        self._overlay_timer.setInterval(_OVERLAY_TIMEOUT_MS)
        self._overlay_timer.timeout.connect(self._hide_overlay)

        for watched in (
            self,
            self.view,
            self.view.viewport(),
            self.header,
            self.title,
            self.counter,
            self.footer,
            self.carousel,
            self.prev_btn,
            self.next_btn,
        ):
            watched.installEventFilter(self)

        for keys, slot in (
            (QKeySequence(Qt.Key.Key_Left), lambda: self.navigate(-1)),
            (QKeySequence(Qt.Key.Key_Right), lambda: self.navigate(1)),
            (QKeySequence(Qt.Key.Key_Escape), self._on_escape),
            (QKeySequence(Qt.Key.Key_Space), self.reject),
            (QKeySequence(Qt.Key.Key_F11), self._toggle_fullscreen),
            (QKeySequence(Qt.Key.Key_0), self.view.fit_to_window),
            (QKeySequence(Qt.Key.Key_1), self.view.actual_size),
            (QKeySequence(Qt.Key.Key_R), self.rotate_right),
            (QKeySequence("Shift+R"), self.rotate_left),
            (QKeySequence(Qt.Key.Key_C), self.toggle_carousel),
        ):
            shortcut = QShortcut(keys, self)
            shortcut.setContext(
                Qt.ShortcutContext.WidgetWithChildrenShortcut
            )
            shortcut.activated.connect(slot)

        self.view.zoomed.connect(self._on_view_zoomed)
        self.view.horizontalScrollBar().valueChanged.connect(
            self._on_view_scrolled
        )
        self.view.verticalScrollBar().valueChanged.connect(
            self._on_view_scrolled
        )
        self._refresh_icons(theme_manager().palette)
        theme_manager().changed.connect(self._on_theme_changed)

        self._set_zoom_enabled(False)
        self.set_photos(self._photos, self._index)

    # -- chrome ------------------------------------------------------------
    def _read_carousel_setting(self) -> bool:
        value = self._settings.value("viewer/carousel_visible", True)
        if isinstance(value, str):
            return value.strip().lower() not in ("false", "0", "no", "off")
        return bool(value)

    def _build_footer(self) -> None:
        footer_l = QHBoxLayout(self.footer)
        footer_l.setContentsMargins(10, 6, 10, 6)
        footer_l.setSpacing(3)

        self.zoom_out_btn = self._icon_button(
            "Уменьшить (−)", lambda: self.view.zoom_by(1 / 1.25)
        )
        footer_l.addWidget(self.zoom_out_btn)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setObjectName("ViewerZoomSlider")
        self.zoom_slider.setRange(0, _SLIDER_RANGE)
        self.zoom_slider.setValue(_scale_to_slider(1.0))
        self.zoom_slider.setFixedWidth(110)
        self.zoom_slider.setSingleStep(8)
        self.zoom_slider.setPageStep(90)
        self.zoom_slider.setToolTip("Масштаб фотографии")
        self.zoom_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider)
        footer_l.addWidget(self.zoom_slider)

        self.zoom_label = QLabel()
        self.zoom_label.setObjectName("ViewerZoomValue")
        self.zoom_label.setFixedWidth(42)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setToolTip("Масштаб · 0 — вписать, 1 — 100%")
        footer_l.addWidget(self.zoom_label)

        self.zoom_in_btn = self._icon_button(
            "Увеличить (+)", lambda: self.view.zoom_by(1.25)
        )
        footer_l.addWidget(self.zoom_in_btn)

        footer_l.addSpacing(5)

        self.fit_btn = QPushButton("Вписать")
        self.fit_btn.setObjectName("CompactGhost")
        self.fit_btn.setToolTip("Подогнать к окну (0)")
        self.fit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fit_btn.clicked.connect(self.view.fit_to_window)
        footer_l.addWidget(self.fit_btn)

        self.actual_btn = QPushButton("100%")
        self.actual_btn.setObjectName("CompactGhost")
        self.actual_btn.setToolTip("Оригинальный размер (1)")
        self.actual_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.actual_btn.clicked.connect(self.view.actual_size)
        footer_l.addWidget(self.actual_btn)

        footer_l.addSpacing(5)

        self.rotate_left_btn = self._icon_button(
            "Повернуть влево (Shift+R)", self.rotate_left
        )
        footer_l.addWidget(self.rotate_left_btn)

        self.rotate_right_btn = self._icon_button(
            "Повернуть вправо (R)", self.rotate_right
        )
        self.rotate_btn = self.rotate_right_btn
        footer_l.addWidget(self.rotate_right_btn)

        footer_l.addSpacing(5)

        self.carousel_btn = self._icon_button(
            "Лента миниатюр (C)", self._on_carousel_button
        )
        self.carousel_btn.setCheckable(True)
        self.carousel_btn.setChecked(self._carousel_enabled)
        footer_l.addWidget(self.carousel_btn)

        self.fullscreen_btn = self._icon_button(
            "Полноэкранный режим (F11)", self._toggle_fullscreen
        )
        footer_l.addWidget(self.fullscreen_btn)

        self.close_btn = self._icon_button("Закрыть (Esc)", self.accept)
        footer_l.addWidget(self.close_btn)

    @staticmethod
    def _icon_button(tooltip: str, slot, size: int = 32) -> QPushButton:
        button = QPushButton()
        button.setObjectName("ViewerToolButton")
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(size, 32)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self.zoom_out_btn.setIcon(icons.zoom_out_icon(palette.text))
        self.zoom_in_btn.setIcon(icons.zoom_in_icon(palette.text))
        self.rotate_left_btn.setIcon(icons.rotate_left_icon(palette.text))
        self.rotate_right_btn.setIcon(icons.rotate_right_icon(palette.text))
        self.carousel_btn.setIcon(
            icons.filmstrip_icon(
                palette.accent if self._carousel_enabled else palette.text
            )
        )
        self.fullscreen_btn.setIcon(icons.fullscreen_icon(palette.text))
        self.close_btn.setIcon(icons.clear_icon(palette.text))

    # -- photo set ---------------------------------------------------------
    def set_photos(self, photos: list[Photo], index: int = 0) -> None:
        """Switch the viewer to *photos* at *index* and reload the image."""
        self._photos = list(photos)
        self._index = (
            max(0, min(index, len(self._photos) - 1)) if self._photos else 0
        )
        self._loaded_index = None
        self._rotations = {}
        self._last_hover_pos = None
        self.prev_btn.hide()
        self.next_btn.hide()
        self._update_header()
        self.carousel.set_photos(self._photos, self._index)
        if self._photos:
            self._set_placeholder("Загрузка…")
            self._schedule_load()
        else:
            self._load()

    def _on_view_zoomed(self, _percent: int) -> None:
        self._sync_zoom_controls()
        self._reposition_arrows()

    def _on_view_scrolled(self, _value: int) -> None:
        self._reposition_arrows()

    @staticmethod
    def _metadata_aspect(photo: Photo) -> Optional[float]:
        if not photo.width or not photo.height:
            return None
        if photo.is_portrait:
            return min(photo.width, photo.height) / max(photo.width, photo.height)
        return max(photo.width, photo.height) / min(photo.width, photo.height)

    def _screen_bounds(self) -> tuple[int, int, int, int]:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return 0, 0, 1600, 1000
        available = screen.availableGeometry()
        return (
            available.x(),
            available.y(),
            max(900, available.width() - 48),
            max(600, available.height() - 48),
        )

    def _set_minimum_for_aspect(self, aspect: float) -> None:
        # Keep a useful minimum window size while retaining the photo's ratio.
        long_edge = 360.0
        min_width = round(long_edge * min(1.0, aspect))
        min_height = round(long_edge / max(1.0, aspect))
        _x, _y, max_width, max_height = self._screen_bounds()
        factor = min(1.0, max_width / min_width, max_height / min_height)
        self.setMinimumSize(
            max(1, round(min_width * factor)),
            max(1, round(min_height * factor)),
        )

    def _restore_size(
        self,
        portrait: bool = False,
        aspect: Optional[float] = None,
        image_size: Optional[QSize] = None,
    ) -> None:
        _x, _y, max_width, max_height = self._screen_bounds()
        if image_size is not None and image_size.width() > 0 and image_size.height() > 0:
            # Open at the image's pixel dimensions when possible; large photos
            # are limited to the available screen while preserving their ratio.
            width = image_size.width()
            height = image_size.height()
        else:
            try:
                key = "viewer/portrait_" if portrait else "viewer/"
                width = int(
                    self._settings.value(key + "width", 900 if portrait else 1200)
                )
                height = int(
                    self._settings.value(key + "height", 1200 if portrait else 820)
                )
            except (TypeError, ValueError):
                width, height = (900, 1200) if portrait else (1200, 820)

        aspect = aspect or (width / height)
        aspect = max(0.1, min(10.0, float(aspect)))
        self._photo_aspect = aspect
        self._set_minimum_for_aspect(aspect)

        # Treat the image size (or legacy saved dimensions) as a bounding box,
        # then fit it to the actual display ratio. This also repairs older saved
        # square/portrait windows which used to leave letterbox bars.
        width = min(width, round(height * aspect))
        height = round(width / aspect)
        factor = min(1.0, max_width / max(1, width), max_height / max(1, height))
        width = max(self.minimumWidth(), round(width * factor))
        height = round(width / aspect)
        if height > max_height:
            height = max_height
            width = round(height * aspect)
        if width > max_width:
            width = max_width
            height = round(width / aspect)

        old_center = self.frameGeometry().center()
        self._enforcing_aspect = True
        try:
            self.resize(max(1, width), max(1, height))
            if self.isVisible() and image_size is not None and not self._photo_window_initialized:
                screen_x, screen_y, screen_width, screen_height = self._screen_bounds()
                self.move(
                    screen_x + (screen_width - width) // 2,
                    screen_y + (screen_height - height) // 2,
                )
            elif self.isVisible():
                self.move(old_center.x() - width // 2, old_center.y() - height // 2)
        finally:
            self._enforcing_aspect = False

    def _resize_to_aspect(self, aspect: float, *, preserve_area: bool = True) -> None:
        """Resize the window to a new photo ratio without introducing bars."""
        aspect = max(0.1, min(10.0, float(aspect)))
        self._photo_aspect = aspect
        self._set_minimum_for_aspect(aspect)
        if self.isFullScreen():
            return
        if self._maximized_to_screen:
            self._fit_window_to_screen()
            return

        max_width, max_height = self._screen_bounds()[2:]
        if preserve_area:
            area = max(1.0, float(self.width()) * float(self.height()))
            width = math.sqrt(area * aspect)
            height = math.sqrt(area / aspect)
        else:
            width, height = float(self.width()), float(self.height())
            width = min(width, height * aspect)
            height = width / aspect

        factor = min(1.0, max_width / max(1.0, width), max_height / max(1.0, height))
        width = max(1, round(width * factor))
        height = max(1, round(height * factor))

        old_center = self.frameGeometry().center()
        self._enforcing_aspect = True
        try:
            self.resize(width, height)
            if self.isVisible():
                self.move(old_center.x() - width // 2, old_center.y() - height // 2)
        finally:
            self._enforcing_aspect = False

    def _fit_window_to_screen(self) -> None:
        """Make the largest normal window that fits the display and photo ratio."""
        if not self._photo_aspect:
            return
        x, y, max_width, max_height = self._screen_bounds()
        aspect = self._photo_aspect
        width = min(float(max_width), float(max_height) * aspect)
        height = width / aspect
        if height > max_height:
            height = float(max_height)
            width = height * aspect
        width, height = round(width), round(height)
        self._enforcing_aspect = True
        try:
            self.resize(width, height)
            self.move(x + (max_width - width) // 2, y + (max_height - height) // 2)
        finally:
            self._enforcing_aspect = False

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        self._refresh_icons(palette)
        self.view.viewport().update()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        self._position_overlays()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme_manager().palette.viewer_bg))
        painter.end()

    # -- zoom controls -----------------------------------------------------
    def _sync_zoom_controls(self) -> None:
        scale = self.view.scale_factor()
        self.zoom_label.setText(f"{round(scale * 100)}%")
        self._syncing_zoom = True
        try:
            self.zoom_slider.setValue(_scale_to_slider(scale))
        finally:
            self._syncing_zoom = False

    def _on_zoom_slider(self, value: int) -> None:
        if self._syncing_zoom:
            return
        self.view.zoom_to(
            _slider_to_scale(value),
            anchor=QGraphicsView.ViewportAnchor.AnchorViewCenter,
        )

    def _set_zoom_enabled(self, enabled: bool) -> None:
        for widget in (
            self.zoom_slider,
            self.zoom_in_btn,
            self.zoom_out_btn,
            self.fit_btn,
            self.actual_btn,
            self.rotate_left_btn,
            self.rotate_right_btn,
        ):
            widget.setEnabled(enabled)

    # -- rotation ----------------------------------------------------------
    def rotate_right(self) -> None:
        self._rotate(90)

    def rotate_left(self) -> None:
        self._rotate(-90)

    def rotate_cw(self) -> None:
        self.rotate_right()

    def rotate_ccw(self) -> None:
        self.rotate_left()

    def _rotate(self, delta: int) -> None:
        if not self.view.has_image() or not self._photos:
            return
        photo = self._photos[self._index]
        angle = (self.view.rotation() + delta) % 360
        self._rotations[photo.id] = float(angle)
        self.view.rotate_by(delta)
        aspect = self.view.image_aspect()
        if aspect is not None:
            self._resize_to_aspect(aspect)
        self._sync_zoom_controls()
        self._reposition_arrows()
        self._refresh_arrows()
        if self.isFullScreen():
            self._show_overlay()

    # -- carousel ----------------------------------------------------------
    def _on_carousel_button(self, checked: bool) -> None:
        self.set_carousel_visible(bool(checked))

    def set_carousel_visible(self, visible: bool) -> None:
        visible = bool(visible)
        if visible == self._carousel_enabled:
            self.carousel_btn.blockSignals(True)
            self.carousel_btn.setChecked(visible)
            self.carousel_btn.blockSignals(False)
            return
        self._carousel_enabled = visible
        self.carousel_btn.blockSignals(True)
        self.carousel_btn.setChecked(visible)
        self.carousel_btn.blockSignals(False)
        self._settings.setValue("viewer/carousel_visible", visible)
        self._refresh_icons(theme_manager().palette)
        if self.isFullScreen():
            if visible:
                self.carousel.show()
                self.carousel.raise_()
            else:
                self.carousel.hide()
        else:
            self.carousel.setVisible(visible)
        self._position_overlays()
        self._refresh_arrows()
        if self.isFullScreen():
            self._show_overlay()

    def toggle_carousel(self) -> None:
        self.set_carousel_visible(not self._carousel_enabled)

    def is_carousel_visible(self) -> bool:
        return self._carousel_enabled

    @property
    def carousel_visible(self) -> bool:
        return self._carousel_enabled

    def _on_carousel_selected(self, index: int) -> None:
        if index == self._index:
            return
        self.navigate(index - self._index)

    def _update_carousel(self, animate: bool = True) -> None:
        self.carousel.set_current(self._index, animate=animate)

    # -- overlay layout ----------------------------------------------------
    def _header_height(self) -> int:
        return max(30, self.header.sizeHint().height())

    def _footer_metrics(self) -> tuple[int, int]:
        hint = self.footer.sizeHint()
        width = min(max(_FOOTER_MIN_WIDTH, hint.width()), max(260, self.width() - 32))
        height = max(38, hint.height())
        return width, height

    def _position_footer(self) -> None:
        width, height = self._footer_metrics()
        x = (self.width() - width) // 2
        if self.isFullScreen():
            y = self.height() - height - 22
        else:
            y = self.height() - height - _FOOTER_PAD
        self.footer.setGeometry(x, y, width, height)

    def _position_carousel(self) -> None:
        avail = max(_CAROUSEL_MIN_WIDTH, self.width() - 64)
        desired = int(self.carousel.content_width() + 2 * 12 + 16)
        width = min(_CAROUSEL_MAX_WIDTH, avail, max(_CAROUSEL_MIN_WIDTH, desired))
        height = self.carousel.height()
        x = (self.width() - width) // 2
        base_footer_top = (
            self.height() - self._footer_metrics()[1] - (22 if self.isFullScreen() else _FOOTER_PAD)
        )
        y = base_footer_top - _OVERLAY_GAP - height
        self.carousel.setGeometry(x, y, width, height)

    def _position_header(self) -> None:
        hint = self.header.sizeHint()
        width = min(
            max(140, hint.width()),
            max(160, min(_HEADER_MAX_WIDTH, self.width() - 40)),
        )
        height = self._header_height()
        self.header.setGeometry(
            (self.width() - width) // 2, _OVERLAY_EDGE_PAD, width, height
        )

    def _position_overlays(self) -> None:
        self._position_footer()
        self._position_carousel()
        if not self.isFullScreen():
            self._position_header()
        self.footer.raise_()
        self.carousel.raise_()
        self.header.raise_()
        self.prev_btn.raise_()
        self.next_btn.raise_()
        self._reposition_arrows()

    def _position_footer_legacy(self) -> None:
        """Kept for compatibility with older callers/tests."""
        self._position_overlays()

    # -- hover arrows ------------------------------------------------------
    def _reposition_arrows(self) -> None:
        if not self.view.has_image():
            return
        photo_rect = self.view.visible_photo_rect()
        if photo_rect.isEmpty():
            return
        vp = self.view.viewport()
        vw = max(1, vp.width())
        vh = max(1, vp.height())
        size = self.prev_btn.width()
        origin = vp.mapTo(self, QPoint(0, 0))

        cy = photo_rect.center().y()
        cy = max(size / 2.0 + 12.0, min(vh - size / 2.0 - 12.0, cy))

        left_x = photo_rect.left() + _ARROW_EDGE_GAP
        left_x = max(12.0, min(vw / 2.0 - size - 4.0, left_x))
        right_x = photo_rect.right() - _ARROW_EDGE_GAP - size
        right_x = min(vw - size - 12.0, max(vw / 2.0 + 4.0, right_x))

        self.prev_btn.move(
            origin.x() + round(left_x), origin.y() + round(cy - size / 2.0)
        )
        self.next_btn.move(
            origin.x() + round(right_x), origin.y() + round(cy - size / 2.0)
        )

    def _update_arrow_hover(self, pos: Optional[QPoint]) -> None:
        self._last_hover_pos = pos
        if pos is None or not self.view.has_image() or not self._photos:
            self.prev_btn.hide()
            self.next_btn.hide()
            return
        vp = self.view.viewport()
        if not vp.rect().contains(pos):
            if self.prev_btn.underMouse() or self.next_btn.underMouse():
                return
            self.prev_btn.hide()
            self.next_btn.hide()
            return
        photo_rect = self.view.visible_photo_rect()
        if photo_rect.isEmpty():
            self.prev_btn.hide()
            self.next_btn.hide()
            return

        vw = max(1, vp.width())
        edge_pad = max(64.0, min(130.0, photo_rect.width() * 0.16))
        left_hot = pos.x() <= max(photo_rect.left() + edge_pad, 58.0)
        right_hot = pos.x() >= min(photo_rect.right() - edge_pad, vw - 58.0)
        left_hot = left_hot or pos.x() <= 46.0
        right_hot = right_hot or pos.x() >= vw - 46.0

        can_prev = self._index > 0
        can_next = self._index < len(self._photos) - 1
        self.prev_btn.setEnabled(can_prev)
        self.next_btn.setEnabled(can_next)
        show_prev = can_prev and left_hot
        show_next = can_next and right_hot

        if show_prev:
            self.prev_btn.show()
            self.prev_btn.raise_()
        else:
            self.prev_btn.hide()
        if show_next:
            self.next_btn.show()
            self.next_btn.raise_()
        else:
            self.next_btn.hide()

    def _refresh_arrows(self) -> None:
        if self.prev_btn.underMouse() or self.next_btn.underMouse():
            # Keep the arrow visible while the pointer is on the button itself.
            if self.view.has_image():
                self._reposition_arrows()
            return
        if not self.view.has_image() or not self.view.viewport().underMouse():
            self._update_arrow_hover(None)
            return
        pos = self.view.viewport().mapFromGlobal(QCursor.pos())
        self._update_arrow_hover(pos)

    # -- navigation --------------------------------------------------------
    def navigate(self, delta: int) -> None:
        new_index = self._index + delta
        if 0 <= new_index < len(self._photos):
            self._index = new_index
            self._update_header()
            self._update_carousel(animate=True)
            if self._loaded_index != new_index:
                self._set_placeholder("Загрузка…")
                self._schedule_load()

    def _schedule_load(self) -> None:
        if not self._load_scheduled:
            self._load_scheduled = True
            QTimer.singleShot(0, self._load)

    def _update_header(self) -> None:
        if not self._photos:
            self.title.setText("Нет фотографии")
            self.title.setToolTip("")
            self.counter.setText("")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return
        photo = self._photos[self._index]
        self.title.setText(photo.file_name)
        self.title.setToolTip(photo.path)
        self.setWindowTitle(f"{photo.file_name} — Pazik Manager")
        self.counter.setText(f"{self._index + 1} / {len(self._photos)}")
        self.prev_btn.setEnabled(self._index > 0)
        self.next_btn.setEnabled(self._index < len(self._photos) - 1)
        if not self.isFullScreen():
            self._position_header()

    def _load(self) -> None:
        self._load_scheduled = False
        if not self._photos:
            self._set_placeholder("Нет фотографии")
            return

        photo = self._photos[self._index]
        ext = Path(photo.path).suffix.lower().lstrip(".")
        if ext and ext not in RASTER_EXTENSIONS:
            from core import exiftool

            if not exiftool.is_available():
                self._set_placeholder(
                    "Для RAW-файлов требуется ExifTool\n(См. Справка → ExifTool)"
                )
                return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            pixmap = self._load_pixmap(photo)
        finally:
            QApplication.restoreOverrideCursor()
        self._loaded_index = self._index
        if pixmap is None or pixmap.isNull():
            self._set_placeholder(
                "Файл недоступен"
                if photo.is_missing
                else "Не удалось загрузить изображение"
            )
            return

        self._update_header()
        rotation = self._rotations.get(photo.id, 0.0)
        self.view.set_pixmap(pixmap)
        if rotation:
            self.view.set_rotation(rotation)
        aspect = self.view.image_aspect()
        if aspect is not None and self.isFullScreen():
            self._photo_aspect = aspect
            self._set_minimum_for_aspect(aspect)
            self._photo_window_initialized = True
        elif aspect is not None and self._maximized_to_screen:
            self._photo_aspect = aspect
            self._fit_window_to_screen()
            self._photo_window_initialized = True
        else:
            image_rect = self.view._item.sceneBoundingRect()
            self._restore_size(
                portrait=photo.is_portrait,
                aspect=aspect,
                image_size=QSize(
                    max(1, round(image_rect.width())),
                    max(1, round(image_rect.height())),
                ),
            )
            self._photo_window_initialized = True
        self._position_overlays()
        self._set_zoom_enabled(True)
        self._sync_zoom_controls()
        self._refresh_arrows()
        self.view.setFocus()

    def _load_pixmap(self, photo: Photo) -> Optional[QPixmap]:
        path = Path(photo.path)
        if not path.is_file():
            return None

        ext = path.suffix.lower().lstrip(".")
        if ext in RASTER_EXTENSIONS:
            return self._read_raster(path)

        data = thumbnail.preview_bytes(path)
        if not data:
            return None
        pixmap = QPixmap()
        return pixmap if pixmap.loadFromData(data) else None

    @staticmethod
    def _read_raster(path: Path) -> Optional[QPixmap]:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > _MAX_DECODE_EDGE:
            scaled = size.scaled(
                QSize(_MAX_DECODE_EDGE, _MAX_DECODE_EDGE),
                Qt.AspectRatioMode.KeepAspectRatio,
            )
            reader.setScaledSize(scaled)
        image = reader.read()
        if image.isNull():
            return None
        return QPixmap.fromImage(image)

    def _set_placeholder(self, text: str) -> None:
        self.view.set_pixmap(QPixmap())
        self.zoom_label.setText("")
        self._set_zoom_enabled(False)
        self.title.setText(text)
        self.counter.setText(
            f"{self._index + 1} / {len(self._photos)}" if self._photos else ""
        )
        self.prev_btn.hide()
        self.next_btn.hide()
        if not self.isFullScreen():
            self._position_header()

    # -- fullscreen --------------------------------------------------------
    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        if self.isFullScreen():
            return
        self._was_maximized = self._maximized_to_screen
        self.header.hide()
        self.view.set_presentation(True)
        self._footer_floating = True
        self.footer.show()
        self.carousel.setVisible(self._carousel_enabled)
        self.fullscreen_btn.setToolTip("Выйти из полноэкранного режима (F11)")
        self.fullscreen_btn.setAccessibleName("Выйти из полноэкранного режима")
        self.showFullScreen()
        self._position_overlays()
        self.view.setFocus()
        self._show_overlay()

    def _exit_fullscreen(self) -> None:
        if not self.isFullScreen():
            return
        self._overlay_timer.stop()
        self._footer_floating = False
        self.header.show()
        self.view.set_presentation(False)
        self.footer.show()
        self.carousel.setVisible(self._carousel_enabled)
        self.fullscreen_btn.setToolTip("Полноэкранный режим (F11)")
        self.fullscreen_btn.setAccessibleName("Полноэкранный режим")
        self.showNormal()
        if self._was_maximized:
            self._maximized_to_screen = True
            self._fit_window_to_screen()
        else:
            self._maximized_to_screen = False
        self._position_overlays()
        self.view.setFocus()
        self._sync_zoom_controls()

    def _float_footer(self) -> None:
        self._footer_floating = True
        self.footer.show()
        self.footer.raise_()
        self._position_footer()

    def _position_footer_impl(self) -> None:
        if self._footer_floating:
            self._position_footer()

    def _show_overlay(self) -> None:
        if not self.isFullScreen():
            return
        self._position_overlays()
        self.footer.show()
        self.footer.raise_()
        if self._carousel_enabled:
            self.carousel.show()
            self.carousel.raise_()
        if self.view.has_image() and self._last_hover_pos is not None:
            self._update_arrow_hover(self._last_hover_pos)
        self._overlay_timer.start()

    def _hide_overlay(self) -> None:
        if not self.isFullScreen():
            return
        if self.footer.underMouse() or (
            self._carousel_enabled and self.carousel.underMouse()
        ):
            self._overlay_timer.start()
            return
        self.footer.hide()
        self.carousel.hide()
        self.prev_btn.hide()
        self.next_btn.hide()

    def _on_escape(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self.reject()

    def _toggle_maximized(self) -> None:
        """Toggle a screen-fitted, aspect-locked window size."""
        if self._maximized_to_screen:
            self._maximized_to_screen = False
            self.showNormal()
            geometry = self._restored_geometry
            if geometry is not None:
                self._enforcing_aspect = True
                try:
                    self.setGeometry(geometry)
                finally:
                    self._enforcing_aspect = False
                if self._photo_aspect:
                    self._resize_to_aspect(self._photo_aspect)
        else:
            self._restored_geometry = self.geometry()
            self._maximized_to_screen = True
            self._fit_window_to_screen()

    def _resize_edges_at(self, global_pos: QPoint):
        """Return the Qt edge mask at *global_pos*, or ``None`` off the frame."""
        if self.isFullScreen() or self._maximized_to_screen:
            return None
        pos = self.mapFromGlobal(global_pos)
        width, height = self.width(), self.height()
        border = _FRAME_RESIZE_BORDER
        left = pos.x() <= border
        right = pos.x() >= width - border - 1
        top = pos.y() <= border
        bottom = pos.y() >= height - border - 1

        edges = Qt.Edge(0)
        if left:
            edges |= Qt.Edge.LeftEdge
        elif right:
            edges |= Qt.Edge.RightEdge
        if top:
            edges |= Qt.Edge.TopEdge
        elif bottom:
            edges |= Qt.Edge.BottomEdge
        return edges if edges != Qt.Edge(0) else None

    @staticmethod
    def _resize_cursor_shape(edges):
        if edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        if edges in (
            Qt.Edge.TopEdge | Qt.Edge.LeftEdge,
            Qt.Edge.BottomEdge | Qt.Edge.RightEdge,
        ):
            return Qt.CursorShape.SizeFDiagCursor
        return Qt.CursorShape.SizeBDiagCursor

    def _begin_edge_resize(self, global_pos: QPoint, edges) -> None:
        self._resize_start_geometry = QRect(self.geometry())
        self._resize_start_global = QPoint(global_pos)
        self._resize_edges = edges

    def _resize_from_edge_drag(self, global_pos: QPoint) -> None:
        """Resize once per pointer event, preserving the image ratio directly.

        Avoids the old sequence of accepting a native resize and then issuing a
        second corrective ``resize()`` from ``resizeEvent`` (the visible jump).
        """
        start = self._resize_start_geometry
        origin = self._resize_start_global
        aspect = self._photo_aspect
        if start is None or origin is None or not aspect:
            return

        dx = global_pos.x() - origin.x()
        dy = global_pos.y() - origin.y()
        left = bool(self._resize_edges & Qt.Edge.LeftEdge)
        right = bool(self._resize_edges & Qt.Edge.RightEdge)
        top = bool(self._resize_edges & Qt.Edge.TopEdge)
        bottom = bool(self._resize_edges & Qt.Edge.BottomEdge)
        horizontal = left or right
        vertical = top or bottom

        if horizontal and vertical:
            width_delta_x = (-dx if left else dx) if horizontal else 0
            height_delta_y = (-dy if top else dy) if vertical else 0
            # Use the axis with the more deliberate relative movement as the
            # driver; the other dimension follows the photo's aspect ratio.
            rel_x = abs(dx) / max(1, start.width())
            rel_y = abs(dy) / max(1, start.height())
            if rel_x >= rel_y:
                width = start.width() + width_delta_x
            else:
                height = start.height() + height_delta_y
                width = round(height * aspect)
        elif horizontal:
            width_delta_x = -dx if left else dx
            width = start.width() + width_delta_x
        elif vertical:
            height_delta_y = -dy if top else dy
            height = start.height() + height_delta_y
            width = round(height * aspect)
        else:
            return

        min_width = max(self.minimumWidth(), round(self.minimumHeight() * aspect))
        _sx, _sy, max_width, max_height = self._screen_bounds()
        max_width = min(max_width, round(max_height * aspect))
        width = max(min_width, min(max_width, int(round(width))))
        height = round(width / aspect)
        if height > max_height:
            height = max_height
            width = round(height * aspect)

        x, y = start.x(), start.y()
        if left:
            x = start.x() + start.width() - width
        elif horizontal and not vertical:
            y = start.center().y() - height // 2
        if top:
            y = start.y() + start.height() - height
        elif vertical and not horizontal:
            x = start.center().x() - width // 2

        screen_x, screen_y, screen_w, screen_h = self._screen_bounds()
        x = max(screen_x, min(x, screen_x + screen_w - width))
        y = max(screen_y, min(y, screen_y + screen_h - height))

        self._enforcing_aspect = True
        try:
            self.setGeometry(x, y, width, height)
        finally:
            self._enforcing_aspect = False

    def _start_system_move(self) -> bool:
        """Ask the platform to move the frameless window, if supported."""
        if QApplication.platformName().lower() == "offscreen":
            return False
        handle = self.windowHandle()
        return bool(handle is not None and handle.startSystemMove())

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt naming)
        etype = event.type()

        if self._resize_start_geometry is not None:
            if etype == QEvent.Type.MouseMove:
                buttons = getattr(event, "buttons", lambda: Qt.MouseButton.NoButton)()
                if buttons & Qt.MouseButton.LeftButton:
                    try:
                        global_pos = event.globalPosition().toPoint()
                    except AttributeError:
                        global_pos = event.globalPos()
                    self._resize_from_edge_drag(global_pos)
                    return True
            elif etype == QEvent.Type.MouseButtonRelease:
                self._resize_start_geometry = None
                self._resize_start_global = None
                self._resize_edges = Qt.Edge(0)
                self.releaseMouse()
                return True

        # Continue a window drag even after the pointer leaves the title pill
        # or photo viewport. These are all children watched by this filter.
        if self._drag_offset is not None and etype == QEvent.Type.MouseMove:
            buttons = getattr(event, "buttons", lambda: Qt.MouseButton.NoButton)()
            if buttons & Qt.MouseButton.LeftButton:
                try:
                    global_pos = event.globalPosition().toPoint()
                except AttributeError:
                    global_pos = event.globalPos()
                self.move(global_pos - self._drag_offset)
                return True
        if etype == QEvent.Type.MouseButtonRelease:
            if QWidget.mouseGrabber() is self:
                self.releaseMouse()
            self._drag_offset = None
            self._image_drag_candidate = None
            self._image_drag_offset = None

        # Frameless window interactions: drag the title pill to move, double-
        # click it to maximize/restore, and use the 6 px outer edge to resize.
        drag_widgets = (self.header, self.title, self.counter)
        if obj in drag_widgets:
            if etype == QEvent.Type.MouseButtonDblClick:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._toggle_maximized()
                    return True
            elif etype == QEvent.Type.MouseButtonPress:
                if (
                    event.button() == Qt.MouseButton.LeftButton
                    and not self.isFullScreen()
                ):
                    try:
                        global_pos = event.globalPosition().toPoint()
                    except AttributeError:
                        global_pos = event.globalPos()
                    if self._start_system_move():
                        self._drag_offset = None
                    else:
                        self._drag_offset = global_pos - self.frameGeometry().topLeft()
                        self.grabMouse()
                    return True
            elif etype == QEvent.Type.MouseMove and self._drag_offset is not None:
                try:
                    global_pos = event.globalPosition().toPoint()
                except AttributeError:
                    global_pos = event.globalPos()
                self.move(global_pos - self._drag_offset)
                return True
            elif etype == QEvent.Type.MouseButtonRelease:
                self._drag_offset = None

        if obj in (self.view, self.view.viewport()):
            try:
                global_pos = event.globalPosition().toPoint()
            except AttributeError:
                global_pos = event.globalPos() if hasattr(event, "globalPos") else None
            if global_pos is not None:
                if etype == QEvent.Type.MouseMove:
                    edges = self._resize_edges_at(global_pos)
                    if edges is not None:
                        self.view.viewport().setCursor(
                            self._resize_cursor_shape(edges)
                        )
                    else:
                        self.view._update_cursor()
                elif (
                    etype == QEvent.Type.MouseButtonPress
                    and event.button() == Qt.MouseButton.LeftButton
                ):
                    edges = self._resize_edges_at(global_pos)
                    if edges is not None:
                        self._begin_edge_resize(global_pos, edges)
                        self.grabMouse()
                        return True

                if (
                    etype == QEvent.Type.MouseButtonPress
                    and event.button() == Qt.MouseButton.LeftButton
                    and not self.isFullScreen()
                    and self.view.has_image()
                    and not self.view._is_pannable()
                ):
                    try:
                        global_pos = event.globalPosition().toPoint()
                    except AttributeError:
                        global_pos = event.globalPos()
                    self._image_drag_candidate = global_pos
                    self._image_drag_offset = (
                        global_pos - self.frameGeometry().topLeft()
                    )
                elif (
                    etype == QEvent.Type.MouseMove
                    and self._image_drag_candidate is not None
                ):
                    buttons = getattr(
                        event, "buttons", lambda: Qt.MouseButton.NoButton
                    )()
                    if buttons & Qt.MouseButton.LeftButton:
                        try:
                            global_pos = event.globalPosition().toPoint()
                        except AttributeError:
                            global_pos = event.globalPos()
                        if (
                            global_pos - self._image_drag_candidate
                        ).manhattanLength() >= QApplication.startDragDistance():
                            if self._start_system_move():
                                self._image_drag_candidate = None
                                self._image_drag_offset = None
                            else:
                                self._drag_offset = self._image_drag_offset
                                self._image_drag_candidate = None
                                if self._drag_offset is not None:
                                    self.move(global_pos - self._drag_offset)
                            return True

        if obj is self.view.viewport():
            if etype == QEvent.Type.MouseMove:
                try:
                    pos = event.position().toPoint()
                except AttributeError:
                    pos = event.pos()
                self._update_arrow_hover(pos)
            elif etype in (QEvent.Type.Enter, QEvent.Type.Leave):
                QTimer.singleShot(0, self._refresh_arrows)
        elif obj in (self.prev_btn, self.next_btn):
            if etype == QEvent.Type.Leave:
                QTimer.singleShot(0, self._refresh_arrows)

        if self.isFullScreen() and etype in (
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Wheel,
            QEvent.Type.Enter,
        ):
            self._show_overlay()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        if (
            not self.isFullScreen()
            and not self._maximized_to_screen
            and not self._enforcing_aspect
            and self._photo_aspect
        ):
            old_size = event.oldSize()
            if old_size.width() > 0 and old_size.height() > 0:
                width, height = self.width(), self.height()
                dw = abs(width - old_size.width()) / old_size.width()
                dh = abs(height - old_size.height()) / old_size.height()
                if dw >= dh:
                    height = round(width / self._photo_aspect)
                else:
                    width = round(height * self._photo_aspect)

                max_width, max_height = self._screen_bounds()[2:]
                factor = min(
                    1.0,
                    max_width / max(1, width),
                    max_height / max(1, height),
                )
                width = max(1, round(width * factor))
                height = max(1, round(height * factor))
                if (width, height) != (self.width(), self.height()):
                    self._enforcing_aspect = True
                    try:
                        self.resize(width, height)
                    finally:
                        self._enforcing_aspect = False
        self._position_overlays()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if (
            not self.isFullScreen()
            and not self.isMaximized()
            and not self._maximized_to_screen
        ):
            portrait = False
            if self._photos:
                portrait = self._photos[self._index].is_portrait
            key = "viewer/portrait_" if portrait else "viewer/"
            self._settings.setValue(key + "width", self.width())
            self._settings.setValue(key + "height", self.height())
        super().closeEvent(event)

    # -- events ------------------------------------------------------------
    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.view.zoom_by(1.25)
        elif event.key() == Qt.Key.Key_Minus:
            self.view.zoom_by(1 / 1.25)
        else:
            super().keyPressEvent(event)
            return
        if self.isFullScreen():
            self._show_overlay()
