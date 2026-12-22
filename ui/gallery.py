"""Gallery: a responsive grid of photo thumbnails, grouped by shooting date."""

from __future__ import annotations

import datetime as _dt
from collections import OrderedDict
from typing import Optional

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPixmapCache,
)
from PyQt6.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QWidget,
)

from core import paths
from core.models import Photo
from core.thumbnail import THUMB_ASPECT

from .theme import ThemeConfig, ThemePalette, theme_manager

DEFAULT_ICON_SIZE = 200
MIN_ICON_SIZE = 120
MAX_ICON_SIZE = 340
_TEXT_HEIGHT = 24
_HEADER_HEIGHT = 36
_ICON_CACHE_LIMIT = 3000

_GROUP_COUNT_ROLE = Qt.ItemDataRole.UserRole + 1
_MISSING_ROLE = Qt.ItemDataRole.UserRole + 2
_PORTRAIT_ROLE = Qt.ItemDataRole.UserRole + 3
_THUMB_PATH_ROLE = Qt.ItemDataRole.UserRole + 4  # путь к кэш-файлу миниатюры (для реальных файлов)

#: Russian month names (nominative → genitive) for date-group headers.
_MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)


def _cell_size(edge: int, portrait: bool = False) -> QSize:
    """Return the 4:3 icon size for a cell, or its 3:4 portrait variant.

    Both orientations share the same height; a portrait icon is narrower so
    its width follows the vertical 3:4 ratio without stretching.
    """
    height = round(edge / THUMB_ASPECT)
    if portrait:
        return QSize(round(height / THUMB_ASPECT), height)
    return QSize(int(edge), height)


def _parse_iso_date(value: Optional[str]) -> Optional[_dt.date]:
    if not value:
        return None
    try:
        return _dt.date.fromisoformat(value[:10])
    except ValueError:
        return None


def _date_group_label(value: Optional[str]) -> str:
    """Human label for a shooting-date group, Windows-Explorer style.

    ``Сегодня`` / ``Вчера`` for the last two days, otherwise ``24 ноября`` (this
    year) or ``24 ноября 2024``.  Undated photos fall into ``Без даты``.
    """
    day = _parse_iso_date(value)
    if day is None:
        return "Без даты"
    today = _dt.date.today()
    if day == today:
        return "Сегодня"
    if day == today - _dt.timedelta(days=1):
        return "Вчера"
    month = _MONTHS[day.month - 1]
    if day.year == today.year:
        return f"{day.day} {month}"
    return f"{day.day} {month} {day.year}"


def _group_by_date(photos: list[Photo]) -> "OrderedDict[str, list[Photo]]":
    """Group photos by their shooting-date label, preserving input order."""
    groups: "OrderedDict[str, list[Photo]]" = OrderedDict()
    for photo in photos:
        groups.setdefault(_date_group_label(photo.date_taken), []).append(photo)
    return groups


# Context-menu action names emitted through :attr:`context_action`.
ACTION_OPEN = "open"
ACTION_EXPLORER = "explorer"
ACTION_COPY_PATH = "copy_path"
ACTION_ASSIGN_VEHICLES = "assign_vehicles"
ACTION_DELETE = "delete"  # удалить из каталога (только для отсутствующих файлов)


def _placeholder_icon(
    palette: Optional[ThemePalette] = None, portrait: bool = False
) -> QIcon:
    """A neutral 4:3 placeholder (3:4 for portrait shots) for missing thumbs."""
    pal = palette or theme_manager().palette
    width = 320
    height = round(width / THUMB_ASPECT)
    if portrait:
        width, height = height, width
    pix = QPixmap(width, height)
    pix.fill(QColor(pal.placeholder_bg))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(pal.placeholder_stroke), 2.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    # Minimal camera/frame glyph in the centre
    cx, cy = width / 2.0, height / 2.0
    painter.drawRoundedRect(QRectF(cx - 34, cy - 24, 68, 48), 8.0, 8.0)
    painter.drawEllipse(QRectF(cx - 18, cy - 12, 10, 10))
    skyline = QPainterPath()
    skyline.moveTo(cx - 26, cy + 16)
    skyline.lineTo(cx - 8, cy - 2)
    skyline.lineTo(cx + 4, cy + 10)
    skyline.lineTo(cx + 15, cy)
    skyline.lineTo(cx + 26, cy + 16)
    painter.drawPath(skyline)
    painter.end()
    return QIcon(pix)


class _GalleryItemDelegate(QStyledItemDelegate):
    """Paints photography-friendly rounded thumbnails and crisp date headers."""

    def __init__(self, gallery: "Gallery"):
        super().__init__(gallery)
        self._gallery = gallery

    def paint(self, painter: QPainter, option, index) -> None:
        mgr = theme_manager()
        pal = mgr.palette

        photo_id = index.data(Qt.ItemDataRole.UserRole)
        if photo_id is None:
            self._paint_header(painter, option, index, pal)
        else:
            self._paint_photo(painter, option, index, pal)

    def _paint_header(
        self, painter: QPainter, option, index, pal: ThemePalette
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(option.rect)
        title = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        count = index.data(_GROUP_COUNT_ROLE)

        font = QFont(option.font)
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        fm = QFontMetrics(font)

        left_pad = 6.0
        text_y = rect.top() + 8.0
        text_h = rect.height() - 10.0
        title_w = float(fm.horizontalAdvance(title))

        painter.setPen(QColor(pal.muted))
        painter.drawText(
            QRectF(rect.left() + left_pad, text_y, title_w + 6.0, text_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        if count is not None:
            count_text = str(count)
            cw = float(fm.horizontalAdvance(count_text))
            painter.drawText(
                QRectF(rect.left() + left_pad + title_w + 10.0, text_y, cw + 4.0, text_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                count_text,
            )

        painter.restore()

    def _paint_photo(
        self,
        painter: QPainter,
        option,
        index,
        pal: ThemePalette,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        cell = QRectF(option.rect).adjusted(4.0, 4.0, -4.0, -4.0)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        ir, ig, ib = pal.ink_rgb

        # Thumbnail box (exact 4:3 aspect; vertical 3:4 for portrait shots,
        # sharing the same height).  Both sides keep the exact icon ratio.
        icon_sz = _cell_size(
            self._gallery.icon_size(), bool(index.data(_PORTRAIT_ROLE))
        )
        pad_x = (cell.width() - icon_sz.width()) / 2.0
        thumb_rect = QRectF(
            cell.left() + max(5.0, pad_x),
            cell.top() + 6.0,
            min(float(icon_sz.width()), cell.width() - 10.0),
            float(icon_sz.height()),
        )

        thumb_path = QPainterPath()
        thumb_path.addRoundedRect(thumb_rect, 2.0, 2.0)

        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            dpr = painter.device().devicePixelRatioF() if painter.device() else 1.0
            thumb_size = QSize(
                max(1, round(thumb_rect.width() * dpr)),
                max(1, round(thumb_rect.height() * dpr)),
            )

            # Настоящий файл миниатюры рисуем с сохранением пропорций:
            # масштабируем так, чтобы закрыть всю область thumb_rect, и
            # обрезаем переполняющие края по центру — как при генерации в
            # core.thumbnail.  Так ничего не растягивается никогда, даже если
            # соотношение кэш-файла не совпадает с ячейкой (старые кэши,
            # несовпадение флага is_portrait и реальности).
            thumb_path_str = index.data(_THUMB_PATH_ROLE)
            src = QPixmap()
            if thumb_path_str:
                cached = QPixmapCache.find(thumb_path_str)
                if isinstance(cached, QPixmap) and not cached.isNull():
                    src = cached
                else:
                    src = QPixmap(str(thumb_path_str))
                    if not src.isNull():
                        QPixmapCache.insert(thumb_path_str, src)
            if not src.isNull():
                scaled = src.scaled(
                    thumb_size,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                dw = scaled.width() / dpr
                dh = scaled.height() / dpr
                x = thumb_rect.left() + (thumb_rect.width() - dw) / 2.0
                y = thumb_rect.top() + (thumb_rect.height() - dh) / 2.0
                painter.save()
                painter.setClipPath(thumb_path)
                painter.drawPixmap(QRectF(x, y, dw, dh), scaled, QRectF(scaled.rect()))
                painter.restore()
            else:
                # Заглушка (уже правильного соотношения сторон) — через QIcon.
                pm = icon.pixmap(thumb_size)
                painter.save()
                painter.setClipPath(thumb_path)
                if not pm.isNull():
                    target = QRectF(
                        thumb_rect.left(),
                        thumb_rect.top(),
                        pm.width() / dpr,
                        pm.height() / dpr,
                    )
                    painter.drawPixmap(target, pm, QRectF(pm.rect()))
                else:
                    painter.fillRect(thumb_rect, QColor(pal.placeholder_bg))
                painter.restore()
        else:
            painter.fillPath(thumb_path, QColor(pal.placeholder_bg))

        # A neutral rim marks selection without competing with the photograph.
        if hovered and not selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(ir, ig, ib, 22 if pal.is_dark else 18))
            painter.drawPath(thumb_path)
        elif selected:
            painter.setPen(QPen(QColor(pal.border_strong), 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(thumb_path)

        # Missing-file indicator badge
        if index.data(_MISSING_ROLE):
            badge = QRectF(thumb_rect.right() - 22.0, thumb_rect.top() + 6.0, 16.0, 16.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.amber))
            painter.drawEllipse(badge)
            bf = QFont(option.font)
            bf.setPixelSize(11)
            bf.setWeight(QFont.Weight.Bold)
            painter.setFont(bf)
            painter.setPen(QColor(pal.window_bg))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "!")

        # Filename caption below thumbnail
        name = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        caption_rect = QRectF(
            cell.left() + 6.0,
            thumb_rect.bottom() + 4.0,
            cell.width() - 12.0,
            max(16.0, cell.bottom() - thumb_rect.bottom() - 6.0),
        )
        cfont = QFont(option.font)
        cfont.setPixelSize(13)
        cfont.setWeight(
            QFont.Weight.Medium if selected else QFont.Weight.Normal
        )
        painter.setFont(cfont)
        elided = QFontMetrics(cfont).elidedText(
            name, Qt.TextElideMode.ElideMiddle, int(caption_rect.width())
        )
        painter.setPen(
            QColor(pal.text_strong if selected else pal.text_secondary)
        )
        painter.drawText(
            caption_rect,
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            elided,
        )

        painter.restore()


class Gallery(QListWidget):
    """Icon-mode list that displays photo thumbnails in a flowing grid."""

    photo_selected = pyqtSignal(int)      # single click / keyboard selection
    photo_activated = pyqtSignal(int)     # double click / Enter / Space
    context_action = pyqtSignal(str, int)  # action name, photo id
    zoom_requested = pyqtSignal(int)       # change in thumbnail size

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("Gallery")
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        # Variable item sizes: photo cells share a size, but date-group header
        # rows are full-width and must be allowed to differ.
        self.setUniformItemSizes(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setSpacing(4)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setMouseTracking(True)
        self.setItemDelegate(_GalleryItemDelegate(self))

        self._placeholder = _placeholder_icon()
        self._placeholder_portrait = _placeholder_icon(portrait=True)
        self._palette = theme_manager().palette
        self._photo_ids: list[int] = []
        self._icon_cache: dict[str, QIcon] = {}
        self._photo_size_hint = QSize(0, 0)
        self._photo_size_hint_portrait = QSize(0, 0)

        self.set_icon_size(DEFAULT_ICON_SIZE)

        self.itemSelectionChanged.connect(self._on_selection_changed)
        # Double click only: ``itemActivated`` can also fire on single click on
        # some platforms, which would open the viewer unexpectedly.
        self.itemDoubleClicked.connect(self._on_activated)
        self.customContextMenuRequested.connect(self._show_context_menu)
        theme_manager().changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        if palette is self._palette:
            return
        self._palette = palette
        old_keys = {
            self._placeholder.cacheKey(),
            self._placeholder_portrait.cacheKey(),
        }
        self._placeholder = _placeholder_icon(palette)
        self._placeholder_portrait = _placeholder_icon(palette, portrait=True)
        for i in range(self.count()):
            item = self.item(i)
            if item.data(Qt.ItemDataRole.UserRole) is None:
                continue
            if item.icon().cacheKey() in old_keys:
                item.setIcon(
                    self._placeholder_portrait
                    if item.data(_PORTRAIT_ROLE)
                    else self._placeholder
                )
        self.viewport().update()

    # -- appearance --------------------------------------------------------
    def set_icon_size(self, edge: int) -> None:
        """Resize gallery cells.

        *edge* is the cell width: landscape thumbnails are *edge* wide, and
        portrait thumbnails have the same height (3:4, so narrower).
        """
        edge = max(MIN_ICON_SIZE, min(MAX_ICON_SIZE, int(edge)))
        self._icon_size = edge
        self.setIconSize(_cell_size(edge))
        cell_h = round(edge / THUMB_ASPECT)
        self._photo_size_hint = QSize(edge + 20, cell_h + _TEXT_HEIGHT + 18)
        self._photo_size_hint_portrait = QSize(edge + 20, cell_h + _TEXT_HEIGHT + 18)
        self._relayout_items()

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        """Use Ctrl+wheel to zoom; preserve normal wheel scrolling."""
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self.zoom_requested.emit(20 if delta > 0 else -20)
                event.accept()
                return
        super().wheelEvent(event)

    def _size_hint_for(self, item: QListWidgetItem) -> QSize:
        if item.data(_PORTRAIT_ROLE):
            return self._photo_size_hint_portrait
        return self._photo_size_hint

    def icon_size(self) -> int:
        return getattr(self, "_icon_size", DEFAULT_ICON_SIZE)

    def _relayout_items(self) -> None:
        """Re-apply size hints after a zoom change or resize.

        Photo rows keep the cell size; header rows span the full viewport width
        so they always occupy their own line and force the grid to wrap.
        """
        width = self.viewport().width() or self.width()
        header_width = max(width - 4, 1)
        if not self._photo_size_hint.width():
            return
        for i in range(self.count()):
            item = self.item(i)
            if item.data(Qt.ItemDataRole.UserRole) is None:
                item.setSizeHint(QSize(header_width, _HEADER_HEIGHT))
            else:
                item.setSizeHint(self._size_hint_for(item))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._relayout_items()

    # -- population --------------------------------------------------------
    def set_photos(self, photos: list[Photo], keep_id: Optional[int] = None) -> None:
        """Replace the gallery contents, grouped by date, restoring selection."""
        if keep_id is None:
            keep_id = self.selected_photo_id()

        self.setUpdatesEnabled(False)
        try:
            self.clear()
            self._photo_ids = []
            width = self.viewport().width() or self.width()
            header_width = max(width - 4, 1)
            photo_hint = self._photo_size_hint

            for label, group in _group_by_date(photos).items():
                header = QListWidgetItem(label)
                header.setData(Qt.ItemDataRole.UserRole, None)
                header.setData(_GROUP_COUNT_ROLE, len(group))
                # Enabled but not selectable/focusable: a pure separator row.
                header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                if photo_hint.width():
                    header.setSizeHint(QSize(header_width, _HEADER_HEIGHT))
                self.addItem(header)

                for photo in group:
                    item = QListWidgetItem(self._icon_for(photo), photo.file_name)
                    item.setData(Qt.ItemDataRole.UserRole, photo.id)
                    item.setData(_MISSING_ROLE, bool(photo.is_missing))
                    item.setData(_PORTRAIT_ROLE, photo.is_portrait)
                    item.setData(
                        _THUMB_PATH_ROLE,
                        str(paths.thumbnail_cache_dir() / photo.thumb_name)
                        if photo.thumb_name
                        else None,
                    )
                    item.setToolTip(self._tooltip(photo))
                    if photo_hint.width():
                        item.setSizeHint(self._size_hint_for(item))
                    self.addItem(item)
                    self._photo_ids.append(photo.id)
        finally:
            self.setUpdatesEnabled(True)

        if keep_id is not None and keep_id in self._photo_ids:
            self.select_photo_id(keep_id)

    def select_photo_id(self, photo_id: int) -> None:
        """Select the row belonging to *photo_id* (skipping group headers)."""
        for i in range(self.count()):
            item = self.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == photo_id:
                self.setCurrentItem(item)
                return

    def photo_count(self) -> int:
        """Number of photos in the gallery (excludes date-group headers)."""
        return len(self._photo_ids)

    def _icon_for(self, photo: Photo) -> QIcon:
        placeholder = (
            self._placeholder_portrait if photo.is_portrait else self._placeholder
        )
        if not photo.thumb_name:
            return placeholder

        cached = self._icon_cache.get(photo.thumb_name)
        if cached is not None:
            return cached

        thumb_path = paths.thumbnail_cache_dir() / photo.thumb_name
        if not thumb_path.is_file():
            return placeholder

        icon = QIcon(str(thumb_path))
        if icon.isNull():
            return placeholder

        if len(self._icon_cache) >= _ICON_CACHE_LIMIT:
            # Drop the oldest half; thumbnails can always be re-read from disk.
            for key in list(self._icon_cache)[: _ICON_CACHE_LIMIT // 2]:
                self._icon_cache.pop(key, None)
        self._icon_cache[photo.thumb_name] = icon
        return icon

    @staticmethod
    def _tooltip(photo: Photo) -> str:
        parts = [photo.file_name]
        if photo.dimensions:
            parts.append(photo.dimensions)
        if photo.date_taken:
            parts.append(photo.date_taken.replace("T", " "))
        if photo.camera_model:
            parts.append(photo.camera_model)
        if photo.is_missing:
            parts.append("— файл отсутствует")
        return "\n".join(parts)

    # -- selection ---------------------------------------------------------
    def selected_photo_id(self) -> Optional[int]:
        item = self.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def current_photo_ids(self) -> list[int]:
        return list(self._photo_ids)

    def photo_at(self, row: int) -> Optional[int]:
        if 0 <= row < len(self._photo_ids):
            return self._photo_ids[row]
        return None

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if event.key() == Qt.Key.Key_Space:
            item = self.currentItem()
            if item is not None:
                self._on_activated(item)
            event.accept()
            return
        super().keyPressEvent(event)

    # -- signals -----------------------------------------------------------
    def _on_selection_changed(self) -> None:
        pid = self.selected_photo_id()
        if pid is not None:
            self.photo_selected.emit(pid)

    def _on_activated(self, item: QListWidgetItem) -> None:
        pid = item.data(Qt.ItemDataRole.UserRole)
        if pid is not None:
            self.photo_activated.emit(pid)

    def _show_context_menu(self, pos) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        pid = item.data(Qt.ItemDataRole.UserRole)
        if pid is None:
            return

        menu = QMenu(self)
        open_action = QAction("Открыть", menu)
        open_action.triggered.connect(
            lambda: self.context_action.emit(ACTION_OPEN, pid)
        )
        explorer_action = QAction("Показать в папке", menu)
        explorer_action.triggered.connect(
            lambda: self.context_action.emit(ACTION_EXPLORER, pid)
        )
        copy_action = QAction("Копировать путь", menu)
        copy_action.triggered.connect(
            lambda: self.context_action.emit(ACTION_COPY_PATH, pid)
        )
        vehicles_action = QAction("Привязать технику…", menu)
        vehicles_action.triggered.connect(
            lambda: self.context_action.emit(ACTION_ASSIGN_VEHICLES, pid)
        )
        menu.addAction(open_action)
        menu.addAction(explorer_action)
        menu.addSeparator()
        menu.addAction(vehicles_action)
        menu.addAction(copy_action)
        # Удаление из каталога доступно только для отсутствующих файлов,
        # чтобы не удалить запись о живом файле по ошибке.
        if item.data(_MISSING_ROLE):
            delete_action = QAction("Удалить из каталога", menu)
            delete_action.triggered.connect(
                lambda: self.context_action.emit(ACTION_DELETE, pid)
            )
            menu.addSeparator()
            menu.addAction(delete_action)
        menu.exec(self.mapToGlobal(pos))
