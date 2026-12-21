"""Photo viewer with high-quality smoothing, convenient zoom and fullscreen.

Raster files are loaded through :class:`QImageReader` (downscaled when extremely
large so memory stays bounded).  RAW files cannot be decoded by Qt, so their
embedded preview is extracted with ExifTool instead.

Rendering is mipmapped: while the photo is displayed smaller than its native
size, a smoothly downscaled copy at twice the on-screen resolution is used as
the pixmap.  This removes the harsh, aliased "oversharp" look of a single large
bilinear downscale without blurring the photo at 100%.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEvent, QRectF, QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QImageReader,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core import thumbnail
from core.models import RASTER_EXTENSIONS, Photo

from . import icons
from .glass import GlassSurface, apply_win11_window_chrome
from .theme import RADIUS_MENU, ThemeConfig, ThemePalette, theme_manager

#: Longest edge a raster image is decoded to.  Prevents multi-hundred-megabyte
#: pixmaps for very high resolution files while keeping detail for zooming.
_MAX_DECODE_EDGE = 6000
_MIN_SCALE = 0.05
_MAX_SCALE = 12.0
_WHEEL_ZOOM = 1.0015  # factor per wheel unit; 120 units ≈ 1.20x
_FIT_MARGIN = 10.0
_FULLSCREEN_MARGIN = 34.0
_SLIDER_RANGE = 1000

#: Overlay controls in fullscreen hide after this much inactivity.
_OVERLAY_TIMEOUT_MS = 2600


def _scale_to_slider(scale: float) -> int:
    """Map a zoom scale to the logarithmic slider position."""
    scale = max(_MIN_SCALE, min(_MAX_SCALE, float(scale)))
    ratio = math.log(scale / _MIN_SCALE) / math.log(_MAX_SCALE / _MIN_SCALE)
    return round(max(0.0, min(1.0, ratio)) * _SLIDER_RANGE)


def _slider_to_scale(value: int) -> float:
    """Map a slider position back to a zoom scale."""
    ratio = max(0, min(_SLIDER_RANGE, int(value))) / _SLIDER_RANGE
    return _MIN_SCALE * (_MAX_SCALE / _MIN_SCALE) ** ratio


class ZoomView(QGraphicsView):
    """Graphics view with smooth mipmapped rendering, wheel zoom and panning."""

    zoomed = pyqtSignal(int)  # zoom percentage

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._source: Optional[QPixmap] = None
        self._item: Optional[QGraphicsPixmapItem] = None
        self._mipmap: Optional[QPixmap] = None
        self._mipmap_threshold = 0.0
        self._scale = 1.0
        self.fit_mode = True
        self._presentation = False

        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setViewportUpdateMode(
            QGraphicsView.ViewportUpdateMode.FullViewportUpdate
        )
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QColor(theme_manager().palette.viewer_bg))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

        theme_manager().changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        self.setBackgroundBrush(QColor(palette.viewer_bg))
        self.viewport().update()

    # -- content -----------------------------------------------------------
    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._scene.clear()
        self._source = None
        self._item = None
        self._mipmap = None
        self._mipmap_threshold = 0.0
        if pixmap.isNull():
            self._scale = 1.0
            self.fit_mode = True
            self._emit_zoom()
            self.viewport().update()
            return
        self._source = pixmap
        self._item = self._scene.addPixmap(pixmap)
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.setSceneRect(self._item.boundingRect())
        self.resetTransform()
        self._scale = 1.0
        self.fit_to_window()

    def has_image(self) -> bool:
        return self._item is not None

    def scale_factor(self) -> float:
        return self._scale

    def set_presentation(self, enabled: bool) -> None:
        """Fullscreen presentation adds generous matting around the photo."""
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

    def _apply_display_pixmap(self) -> None:
        if self._item is None or self._source is None:
            return
        use_mipmap = (
            self._mipmap is not None and self._scale <= self._mipmap_threshold
        )
        pixmap = self._mipmap if use_mipmap else self._source
        current = self._item.pixmap()
        if not current.isNull() and current.cacheKey() == pixmap.cacheKey():
            return
        self._item.setPixmap(pixmap)
        # Keep the item's logical size equal to the source so scene coordinates
        # (zooming, panning, the frame) never jump when the mipmap changes.
        logical_width = pixmap.width() / max(1.0, pixmap.devicePixelRatio())
        if logical_width > 0:
            self._item.setScale(self._source.width() / logical_width)

    # -- zoom --------------------------------------------------------------
    def _fit_margin(self) -> float:
        if self._presentation:
            return _FULLSCREEN_MARGIN
        return _FIT_MARGIN

    def _apply_fit_margin(self) -> None:
        viewport = self.viewport()
        vw = max(1, viewport.width())
        vh = max(1, viewport.height())
        margin = self._fit_margin()
        factor = min((vw - 2 * margin) / vw, (vh - 2 * margin) / vh)
        factor = max(0.2, factor)
        if factor < 1.0:
            self.scale(factor, factor)

    def fit_to_window(self) -> None:
        if self._item is None:
            return
        self.resetTransform()
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        # Small photos are shown at 100%, never enlarged into a blurry poster.
        if self.transform().m11() > 1.0:
            self.resetTransform()
        else:
            self._apply_fit_margin()
        self.fit_mode = True
        self._scale = max(1e-6, self.transform().m11())
        self._rebuild_mipmap()
        self._apply_display_pixmap()
        self._emit_zoom()
        self.viewport().update()

    def actual_size(self) -> None:
        if self._item is None:
            return
        self.resetTransform()
        self._scale = 1.0
        self.fit_mode = False
        self._apply_display_pixmap()
        self.centerOn(self._item)
        self._emit_zoom()
        self.viewport().update()

    def zoom_to(
        self,
        scale: float,
        anchor: Optional[QGraphicsView.ViewportAnchor] = None,
    ) -> None:
        if self._item is None:
            return
        scale = max(_MIN_SCALE, min(_MAX_SCALE, float(scale)))
        if abs(scale - self._scale) / max(scale, 1e-9) < 1e-4:
            return
        previous_anchor = self.transformationAnchor()
        if anchor is not None:
            self.setTransformationAnchor(anchor)
        try:
            factor = scale / self._scale
            self.scale(factor, factor)
            self._scale = scale
            self.fit_mode = False
            self._apply_display_pixmap()
        finally:
            self.setTransformationAnchor(previous_anchor)
        self._emit_zoom()
        self.viewport().update()

    def zoom_by(self, factor: float) -> None:
        self.zoom_to(self._scale * factor)

    def zoom_percent(self) -> int:
        return round(self._scale * 100)

    def _emit_zoom(self) -> None:
        self.zoomed.emit(self.zoom_percent())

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
        delta = event.angleDelta().y()
        if delta:
            # A continuous factor keeps trackpads gentle and mouse wheels
            # decisive without the old jarring 20% jumps.
            factor = _WHEEL_ZOOM ** delta
            self.zoom_by(max(0.5, min(2.0, factor)))
        event.accept()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        if self.fit_mode:
            self.fit_to_window()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self.fit_mode:
            self.actual_size()
        else:
            self.fit_to_window()


class ImageViewer(QDialog):
    """Modal viewer for one photo with next/previous navigation."""

    def __init__(
        self,
        photos: list[Photo],
        index: int = 0,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._photos = photos
        self._index = max(0, min(index, len(photos) - 1))
        self._settings = QSettings("Pazik", "PazikManager")
        self._syncing_zoom = False
        self._footer_floating = False
        self._was_maximized = False
        self._load_scheduled = False
        self._loaded_index: Optional[int] = None

        self.setWindowTitle("Просмотр фотографии")
        self.setModal(False)
        self.setMinimumSize(720, 480)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self._restore_size()

        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)

        self.header = GlassSurface(role="viewer_header")
        self.header.setObjectName("ViewerHeader")
        header_l = QHBoxLayout(self.header)
        header_l.setContentsMargins(16, 10, 16, 10)
        header_l.setSpacing(10)
        self.title = QLabel()
        self.title.setObjectName("ViewerTitle")
        header_l.addWidget(self.title, 1)
        self.counter = QLabel()
        self.counter.setObjectName("Muted")
        header_l.addWidget(self.counter)
        self._root_layout.addWidget(self.header)

        self.view = ZoomView()
        self._root_layout.addWidget(self.view, 1)

        self.footer = GlassSurface(role="viewer_footer")
        self.footer.setObjectName("ViewerFooter")
        self._build_footer()
        self._root_layout.addWidget(self.footer)

        self._overlay_timer = QTimer(self)
        self._overlay_timer.setSingleShot(True)
        self._overlay_timer.setInterval(_OVERLAY_TIMEOUT_MS)
        self._overlay_timer.timeout.connect(self._hide_overlay)

        for watched in (self, self.view, self.view.viewport(), self.footer):
            watched.installEventFilter(self)

        for keys, slot in (
            (QKeySequence(Qt.Key.Key_Left), lambda: self.navigate(-1)),
            (QKeySequence(Qt.Key.Key_Right), lambda: self.navigate(1)),
            (QKeySequence(Qt.Key.Key_Escape), self._on_escape),
            (QKeySequence(Qt.Key.Key_Space), self.reject),
            (QKeySequence(Qt.Key.Key_F11), self._toggle_fullscreen),
            (QKeySequence(Qt.Key.Key_0), self.view.fit_to_window),
            (QKeySequence(Qt.Key.Key_1), self.view.actual_size),
        ):
            shortcut = QShortcut(keys, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)

        self.view.zoomed.connect(self._on_view_zoomed)
        self._refresh_icons(theme_manager().palette)
        theme_manager().changed.connect(self._on_theme_changed)

        self.set_photos(photos, index)

    def set_photos(self, photos: list[Photo], index: int = 0) -> None:
        """Switch the viewer to *photos* at *index* and reload the image."""
        self._photos = photos
        self._index = max(0, min(index, len(photos) - 1))
        self._loaded_index = None
        self._update_header()
        if self._photos:
            self._set_placeholder("Загрузка…")
            self._schedule_load()
        else:
            self._load()

    def _build_footer(self) -> None:
        footer_l = QHBoxLayout(self.footer)
        footer_l.setContentsMargins(12, 9, 12, 9)
        footer_l.setSpacing(7)

        self.prev_btn = self._icon_button(
            "Предыдущая (←)", lambda: self.navigate(-1)
        )
        footer_l.addWidget(self.prev_btn)
        self.next_btn = self._icon_button(
            "Следующая (→)", lambda: self.navigate(1)
        )
        footer_l.addWidget(self.next_btn)

        self.zoom_out_btn = self._icon_button(
            "Уменьшить (−)", lambda: self.view.zoom_by(1 / 1.25), size=32
        )
        footer_l.addWidget(self.zoom_out_btn)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setObjectName("ZoomSlider")
        self.zoom_slider.setRange(0, _SLIDER_RANGE)
        self.zoom_slider.setValue(_scale_to_slider(1.0))
        self.zoom_slider.setFixedWidth(150)
        self.zoom_slider.setMinimumWidth(110)
        self.zoom_slider.setSingleStep(8)
        self.zoom_slider.setPageStep(90)
        self.zoom_slider.setToolTip("Масштаб фотографии")
        self.zoom_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider)
        footer_l.addWidget(self.zoom_slider)

        self.fit_btn = QPushButton("По размеру")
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

        self.zoom_in_btn = self._icon_button(
            "Увеличить (+)", lambda: self.view.zoom_by(1.25), size=32
        )
        footer_l.addWidget(self.zoom_in_btn)

        self.zoom_label = QLabel()
        self.zoom_label.setObjectName("Muted")
        self.zoom_label.setMinimumWidth(42)
        footer_l.addWidget(self.zoom_label)

        footer_l.addStretch(1)

        self.fullscreen_btn = self._icon_button(
            "Полноэкранный режим (F11)", self._toggle_fullscreen
        )
        footer_l.addWidget(self.fullscreen_btn)

        self.close_btn = QPushButton("Закрыть")
        self.close_btn.setObjectName("CompactGhost")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.accept)
        footer_l.addWidget(self.close_btn)

    @staticmethod
    def _icon_button(tooltip: str, slot, size: int = 34) -> QPushButton:
        button = QPushButton()
        button.setObjectName("IconButton")
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(size, 32)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def _restore_size(self, portrait: bool = False) -> None:
        try:
            key = "viewer/portrait_" if portrait else "viewer/"
            width = int(self._settings.value(key + "width", 900 if portrait else 1200))
            height = int(
                self._settings.value(key + "height", 1200 if portrait else 820)
            )
        except (TypeError, ValueError):
            width, height = (900, 1200) if portrait else (1200, 820)
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(width, max(720, available.width() - 80))
            height = min(height, max(480, available.height() - 80))
        self.resize(
            max(720, min(width, 10000)), max(480, min(height, 10000))
        )

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self.prev_btn.setIcon(icons.chevron_left_icon(palette.text))
        self.next_btn.setIcon(icons.chevron_right_icon(palette.text))
        self.zoom_out_btn.setIcon(icons.zoom_out_icon(palette.text))
        self.zoom_in_btn.setIcon(icons.zoom_in_icon(palette.text))
        self.fullscreen_btn.setIcon(icons.fullscreen_icon(palette.text))

    def _on_theme_changed(self, config: ThemeConfig, palette: ThemePalette) -> None:
        self._refresh_icons(palette)
        self.view.viewport().update()
        apply_win11_window_chrome(self, config.is_dark)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        cfg = theme_manager().config
        apply_win11_window_chrome(self, cfg.is_dark)
        self.raise_()
        self.activateWindow()

    # -- zoom controls -----------------------------------------------------
    def _on_view_zoomed(self, _percent: int) -> None:
        self._sync_zoom_controls()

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
        ):
            widget.setEnabled(enabled)

    # -- navigation --------------------------------------------------------
    def navigate(self, delta: int) -> None:
        new_index = self._index + delta
        if 0 <= new_index < len(self._photos):
            self._index = new_index
            self._update_header()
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
            self.counter.setText("")
            return
        photo = self._photos[self._index]
        self.title.setText(photo.file_name)
        self.title.setToolTip(photo.path)
        self.setWindowTitle(f"{photo.file_name} — Pazik Manager")
        self.counter.setText(f"{self._index + 1} / {len(self._photos)}")
        self.prev_btn.setEnabled(self._index > 0)
        self.next_btn.setEnabled(self._index < len(self._photos) - 1)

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
        self.view.set_pixmap(pixmap)
        self._restore_size(portrait=photo.is_portrait)
        self._set_zoom_enabled(True)
        self._sync_zoom_controls()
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
        self.counter.setText(f"{self._index + 1} / {len(self._photos)}")

    # -- fullscreen --------------------------------------------------------
    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        if self.isFullScreen():
            return
        self._was_maximized = self.isMaximized()
        self.header.hide()
        self.view.set_presentation(True)
        self._float_footer()
        self.fullscreen_btn.setToolTip("Выйти из полноэкранного режима (F11)")
        self.fullscreen_btn.setAccessibleName("Выйти из полноэкранного режима")
        self.showFullScreen()
        self.view.setFocus()
        self._show_overlay()

    def _exit_fullscreen(self) -> None:
        if not self.isFullScreen():
            return
        self._overlay_timer.stop()
        self._footer_floating = False
        self.footer.hide()
        self.footer.set_corner_radius(0)
        self._root_layout.addWidget(self.footer)
        self.footer.show()
        self.header.show()
        self.view.set_presentation(False)
        self.fullscreen_btn.setToolTip("Полноэкранный режим (F11)")
        self.fullscreen_btn.setAccessibleName("Полноэкранный режим")
        self.showNormal()
        if self._was_maximized:
            self.showMaximized()
        self.view.setFocus()
        self._sync_zoom_controls()

    def _float_footer(self) -> None:
        self._root_layout.removeWidget(self.footer)
        self.footer.setParent(self)
        self.footer.set_corner_radius(RADIUS_MENU)
        self._footer_floating = True
        self.footer.show()
        self.footer.raise_()
        self._position_footer()

    def _position_footer(self) -> None:
        if not self._footer_floating:
            return
        hint = self.footer.sizeHint()
        width = min(max(680, hint.width()), max(320, self.width() - 48))
        height = max(48, hint.height())
        x = (self.width() - width) // 2
        y = max(16, self.height() - height - 24)
        self.footer.setGeometry(x, y, width, height)

    def _show_overlay(self) -> None:
        if not self.isFullScreen():
            return
        self._position_footer()
        self.footer.show()
        self.footer.raise_()
        self._overlay_timer.start()

    def _hide_overlay(self) -> None:
        if not self.isFullScreen():
            return
        if self.footer.underMouse():
            self._overlay_timer.start()
            return
        self.footer.hide()

    def _on_escape(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self.reject()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt naming)
        if self.isFullScreen() and event.type() in (
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Wheel,
            QEvent.Type.Enter,
        ):
            self._show_overlay()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        if self._footer_floating:
            self._position_footer()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if not self.isFullScreen() and not self.isMaximized():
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
