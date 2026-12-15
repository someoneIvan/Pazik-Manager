"""Photo information panel: metadata + editable tags for the selected photo."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QFileInfo, QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QColor,
    QImage,
    QImageReader,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QFileIconProvider,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core import editors, paths, thumbnail
from core.catalog import Catalog
from core.geo import format_decimal, format_dms, is_valid
from core.models import RASTER_EXTENSIONS, Photo, Tag, Vehicle

from . import icons
from .geo_dialog import GeoTagDialog
from .map_widget import MapWidget, load_last_view, save_last_view
from .tag_editor import TagAssignDialog
from .theme import ThemeConfig, ThemePalette, theme_manager
from .vehicle_editor import VehicleAssignDialog, vehicle_label

_PREVIEW_MIN_HEIGHT = 110
_PREVIEW_MAX_HEIGHT = 188
#: Longest edge (px) the full preview is decoded at, to bound memory use.
_PREVIEW_MAX_EDGE = 2048


def _round_pixmap(source: QPixmap, radius: float = 7.0) -> QPixmap:
    """Return a copy of *source* clipped to a smooth rounded rectangle."""
    if source.isNull():
        return source
    rounded = QPixmap(source.size())
    rounded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(rounded)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    frame = QRectF(0.5, 0.5, source.width() - 1.0, source.height() - 1.0)
    path = QPainterPath()
    path.addRoundedRect(frame, radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, source)
    painter.setClipping(False)
    border = QColor(theme_manager().palette.border_strong)
    painter.setPen(QPen(border, 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.end()
    return rounded


class ClickableLabel(QLabel):
    """A QLabel that emits :attr:`clicked` on a mouse press."""

    clicked = pyqtSignal()

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class SectionHeader(QWidget):
    """Understated caption row with optional trailing actions."""

    def __init__(self, text: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.label = QLabel(text)
        self.label.setObjectName("PanelSectionTitle")
        row.addWidget(self.label)
        row.addStretch(1)
        self._row = row

    def add_widget(self, widget: QWidget) -> None:
        self._row.addWidget(widget)


class FlowLayout(QLayout):
    """Left-to-right wrapping layout used by the compact tag chips."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        margin: int = 0,
        h_spacing: int = 5,
        v_spacing: int = 5,
    ):
        super().__init__(parent)
        self._items: list = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item) -> None:  # noqa: N802 (Qt naming)
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802 (Qt naming)
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):  # noqa: N802 (Qt naming)
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):  # noqa: N802 (Qt naming)
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt naming)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt naming)
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect) -> None:  # noqa: N802 (Qt naming)
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt naming)
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802 (Qt naming)
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(
            margins.left() + margins.right(), margins.top() + margins.bottom()
        )

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            next_x = x + item.sizeHint().width() + self._h_spacing
            if (
                next_x - self._h_spacing > effective.right()
                and line_height > 0
            ):
                x = effective.x()
                y = y + line_height + self._v_spacing
                next_x = x + item.sizeHint().width() + self._h_spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x = next_x
            line_height = max(line_height, item.sizeHint().height())

        return y + line_height - rect.y() + margins.bottom()


class PhotoInfo(QWidget):
    """Right-hand panel showing details of the current photo."""

    tags_changed = pyqtSignal(object)
    tag_created = pyqtSignal(object)
    vehicles_changed = pyqtSignal(object)
    open_requested = pyqtSignal(int)
    explorer_requested = pyqtSignal(int)
    #: (photo id, editor key) — open the file in an external editor.
    open_in_requested = pyqtSignal(int, str)
    #: Coordinates of the current photo changed (map editor or dialog).
    geo_changed = pyqtSignal(int)

    def __init__(self, catalog: Catalog, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.catalog = catalog
        self._photo: Optional[Photo] = None
        self._source_pixmap: Optional[QPixmap] = None
        self._palette = theme_manager().palette
        self._picking = False
        self._geo_photo_id: Optional[int] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 11, 14, 12)
        root.setSpacing(10)

        # --- compact header: filename + file actions ----------------------
        self.header_widget = QWidget()
        header_row = QHBoxLayout(self.header_widget)
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(2)

        self.title = QLabel("Фотография не выбрана")
        self.title.setObjectName("PhotoTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(False)
        self.title.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._title_text = "Фотография не выбрана"
        header_row.addWidget(self.title, 1)

        self.open_btn = QPushButton()
        self.open_btn.setObjectName("PanelIconButton")
        self.open_btn.setFixedSize(26, 26)
        self.open_btn.setIconSize(QSize(14, 14))
        self.open_btn.setToolTip("Открыть фотографию")
        self.open_btn.setAccessibleName("Открыть фотографию")
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.clicked.connect(self._on_preview_clicked)
        header_row.addWidget(self.open_btn)

        self.explorer_btn = QPushButton()
        self.explorer_btn.setObjectName("PanelIconButton")
        self.explorer_btn.setFixedSize(26, 26)
        self.explorer_btn.setIconSize(QSize(14, 14))
        self.explorer_btn.setToolTip("Показать в проводнике")
        self.explorer_btn.setAccessibleName("Показать в проводнике")
        self.explorer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.explorer_btn.clicked.connect(self._on_explorer_clicked)
        header_row.addWidget(self.explorer_btn)

        self.open_in_btn = QPushButton()
        self.open_in_btn.setObjectName("PanelIconButton")
        self.open_in_btn.setFixedSize(26, 26)
        self.open_in_btn.setIconSize(QSize(14, 14))
        self.open_in_btn.setToolTip("Открыть во внешнем редакторе…")
        self.open_in_btn.setAccessibleName("Открыть во внешнем редакторе")
        self.open_in_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_in_btn.clicked.connect(self._on_open_in_clicked)
        header_row.addWidget(self.open_in_btn)
        root.addWidget(self.header_widget)

        self.summary = QLabel("")
        self.summary.setObjectName("PhotoSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(False)
        self.summary.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        root.addWidget(self.summary)

        self.empty_state = QWidget()
        empty_layout = QVBoxLayout(self.empty_state)
        empty_layout.setContentsMargins(0, 16, 0, 0)
        empty_layout.setSpacing(8)
        empty_layout.addStretch(1)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_icon)
        self.empty_hint = QLabel("Выберите фотографию в галерее")
        self.empty_hint.setObjectName("EmptyHint")
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_hint)
        empty_subhint = QLabel("Свойства, место съёмки и теги появятся здесь")
        empty_subhint.setObjectName("MutedSmall")
        empty_subhint.setWordWrap(True)
        empty_subhint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_subhint)
        empty_layout.addStretch(1)
        root.addWidget(self.empty_state, 1)

        self.preview = ClickableLabel()
        self.preview.setObjectName("Preview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(_PREVIEW_MIN_HEIGHT)
        self.preview.setMaximumHeight(_PREVIEW_MAX_HEIGHT)
        self.preview.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview.setToolTip("Открыть фотографию")
        self.preview.setText("Нет миниатюры")
        self.preview.clicked.connect(self._on_preview_clicked)
        root.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignHCenter)

        # --- scrollable inspector -----------------------------------------
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 1, 0, 0)
        details_layout.setSpacing(10)
        # Keep the scroll widget at least as tall as its contents; otherwise
        # QScrollArea squeezes the sections when the viewport is short.
        details_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        # --- location ------------------------------------------------------
        self.geo_card = QWidget()
        self.geo_card.setObjectName("InfoSection")
        geo_layout = QVBoxLayout(self.geo_card)
        geo_layout.setContentsMargins(0, 0, 0, 0)
        geo_layout.setSpacing(5)

        self.geo_header = SectionHeader("Место съёмки")
        self.geo_source = QLabel("")
        self.geo_source.setObjectName("PanelHint")
        self.geo_source.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.geo_header.add_widget(self.geo_source)

        self.geo_clear_btn = QPushButton()
        self.geo_clear_btn.setObjectName("PanelIconButton")
        self.geo_clear_btn.setIconSize(QSize(12, 12))
        self.geo_clear_btn.setFixedSize(22, 22)
        self.geo_clear_btn.setToolTip("Удалить геометку")
        self.geo_clear_btn.setAccessibleName("Удалить геометку")
        self.geo_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_clear_btn.clicked.connect(self._on_clear_geo)
        self.geo_header.add_widget(self.geo_clear_btn)

        self.geo_expand_btn = QPushButton()
        self.geo_expand_btn.setObjectName("PanelIconButton")
        self.geo_expand_btn.setFixedSize(22, 22)
        self.geo_expand_btn.setIconSize(QSize(12, 12))
        self.geo_expand_btn.setToolTip("Ввести координаты вручную")
        self.geo_expand_btn.setAccessibleName("Ввести координаты вручную")
        self.geo_expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_expand_btn.clicked.connect(self._on_expand_geo)
        self.geo_header.add_widget(self.geo_expand_btn)
        geo_layout.addWidget(self.geo_header)

        self.geo_coords = QLabel("—")
        self.geo_coords.setObjectName("GeoCoords")
        self.geo_coords.setWordWrap(True)
        self.geo_coords.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        geo_layout.addWidget(self.geo_coords)

        self.geo_dms = QLabel("")
        self.geo_dms.setObjectName("GeoDms")
        self.geo_dms.setWordWrap(True)
        self.geo_dms.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.geo_dms.setVisible(False)
        geo_layout.addWidget(self.geo_dms)

        self.geo_map = MapWidget(self)
        self.geo_map.setFixedHeight(116)
        self.geo_map.setVisible(False)
        self.geo_map.picked.connect(self._on_map_picked)
        self.geo_map.pick_cancelled.connect(self._on_cancel_geo)
        self.geo_map.clicked.connect(self._on_map_clicked)
        self.geo_map.view_changed.connect(self._on_map_moved)
        self.geo_map.set_hint("Нажмите на карту,\nчтобы указать место")
        geo_layout.addWidget(self.geo_map)

        geo_actions = QHBoxLayout()
        geo_actions.setContentsMargins(0, 0, 0, 0)
        geo_actions.setSpacing(5)
        geo_actions.addStretch(1)
        self.geo_edit_btn = QPushButton("Указать")
        self.geo_edit_btn.setObjectName("Compact")
        self.geo_edit_btn.setIconSize(QSize(12, 12))
        self.geo_edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_edit_btn.clicked.connect(self._on_edit_geo)
        geo_actions.addWidget(self.geo_edit_btn)
        geo_layout.addLayout(geo_actions)

        # Shown instead of the action row while the user moves the pin.
        self.geo_save_row = QWidget()
        save_row = QHBoxLayout(self.geo_save_row)
        save_row.setContentsMargins(0, 0, 0, 0)
        save_row.setSpacing(5)
        self.geo_cancel_btn = QPushButton("Отмена")
        self.geo_cancel_btn.setObjectName("Compact")
        self.geo_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_cancel_btn.clicked.connect(self._on_cancel_geo)
        save_row.addWidget(self.geo_cancel_btn, 1)
        self.geo_save_btn = QPushButton("Сохранить")
        self.geo_save_btn.setObjectName("Primary")
        self.geo_save_btn.setFixedHeight(28)
        self.geo_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_save_btn.clicked.connect(self._on_save_geo)
        save_row.addWidget(self.geo_save_btn, 1)
        self.geo_save_row.setVisible(False)
        geo_layout.addWidget(self.geo_save_row)

        details_layout.addWidget(self.geo_card)
        details_layout.addWidget(self._divider())

        # --- properties ----------------------------------------------------
        self.props_header = SectionHeader("Свойства")
        details_layout.addWidget(self.props_header)
        self.meta_form = QFormGrid()
        details_layout.addWidget(self.meta_form)

        details_layout.addWidget(self._divider())

        # --- vehicles on the photo ------------------------------------------
        self.vehicles_header = SectionHeader("На снимке")
        self.add_vehicle_btn = QPushButton("+")
        self.add_vehicle_btn.setObjectName("PanelIconButton")
        self.add_vehicle_btn.setFixedSize(22, 22)
        self.add_vehicle_btn.setToolTip("Привязать технику")
        self.add_vehicle_btn.setAccessibleName("Привязать технику")
        self.add_vehicle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_vehicle_btn.clicked.connect(self._on_add_vehicle)
        self.vehicles_header.add_widget(self.add_vehicle_btn)
        details_layout.addWidget(self.vehicles_header)

        self.vehicles_container = QWidget()
        self.vehicles_container.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        self.vehicles_layout = FlowLayout(
            self.vehicles_container, margin=0, h_spacing=5, v_spacing=5
        )
        details_layout.addWidget(self.vehicles_container)

        details_layout.addWidget(self._divider())

        # --- tags ----------------------------------------------------------
        self.tags_header = SectionHeader("Теги")
        self.add_tag_btn = QPushButton("+")
        self.add_tag_btn.setObjectName("PanelIconButton")
        self.add_tag_btn.setFixedSize(22, 22)
        self.add_tag_btn.setToolTip("Добавить теги")
        self.add_tag_btn.setAccessibleName("Добавить теги")
        self.add_tag_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_tag_btn.clicked.connect(self._on_add_tag)
        self.tags_header.add_widget(self.add_tag_btn)
        details_layout.addWidget(self.tags_header)

        self.tags_container = QWidget()
        self.tags_container.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        self.tags_layout = FlowLayout(
            self.tags_container, margin=0, h_spacing=5, v_spacing=5
        )
        details_layout.addWidget(self.tags_container)

        details_layout.addStretch(1)
        self.scroll.setWidget(details)
        root.addWidget(self.scroll, 1)

        self._refresh_icons(theme_manager().palette)
        theme_manager().changed.connect(self._on_theme_changed)

        self._set_enabled(False)
        self._set_details_visible(False)

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame()
        line.setObjectName("PanelDivider")
        line.setFixedHeight(1)
        return line

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self.empty_icon.setPixmap(
            icons.photos_icon(palette.muted).pixmap(QSize(38, 38))
        )
        self.open_btn.setIcon(icons.open_photo_icon(palette.text_secondary))
        self.explorer_btn.setIcon(icons.folder_icon(palette.text_secondary))
        self.open_in_btn.setIcon(icons.external_icon(palette.text_secondary))
        self.geo_clear_btn.setIcon(icons.trash_icon(palette.muted))
        self.geo_expand_btn.setIcon(icons.expand_icon(palette.muted))
        self.geo_edit_btn.setIcon(icons.pin_icon(palette.text_secondary))

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        if palette is self._palette:
            return
        self._palette = palette
        self._refresh_icons(palette)

    # -- public API --------------------------------------------------------
    def set_photo(self, photo: Optional[Photo]) -> None:
        if self._picking and (photo is None or photo.id != self._geo_photo_id):
            self._exit_pick()
        changed = photo is not None and photo.id != self._geo_photo_id
        self._photo = photo
        if photo is None:
            self._clear()
            return
        self._geo_photo_id = photo.id
        self._set_details_visible(True)
        self._set_enabled(True)
        if changed:
            self.scroll.verticalScrollBar().setValue(0)
        self._title_text = photo.file_name
        self._update_title()
        self.title.setToolTip(photo.path)
        self._update_summary(photo)
        self._fill_metadata(photo)
        self._fill_preview(photo)
        self._fill_geo(photo, recenter=changed)
        self._fill_vehicles()
        self._fill_tags(photo.tags)

    def refresh_tags(self, photo: Optional[Photo] = None) -> None:
        photo = photo or self._photo
        if photo is None:
            return
        photo.tags = self.catalog.get_photo_tags(photo.id)
        if self._photo is not None and self._photo.id == photo.id:
            self._photo.tags = list(photo.tags)
        self._fill_tags(photo.tags)

    def refresh_vehicles(self) -> None:
        if self._photo is not None:
            self._fill_vehicles()

    # -- layout events -----------------------------------------------------
    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._render_preview()
        self._update_title()

    # -- internals ---------------------------------------------------------
    def _update_title(self) -> None:
        """Elide long filenames instead of letting them widen the panel."""
        width = max(40, self.title.width())
        self.title.setText(
            self.title.fontMetrics().elidedText(
                self._title_text, Qt.TextElideMode.ElideMiddle, width
            )
        )

    def _update_summary(self, photo: Photo) -> None:
        """One glanceable line: dimensions, file size and format."""
        parts = [
            part
            for part in (
                photo.dimensions,
                self._human_size(photo.size_bytes),
                photo.ext.upper() if photo.ext else "",
            )
            if part
        ]
        missing = photo.is_missing
        if missing:
            parts.insert(0, "Файл отсутствует")
        self.summary.setText(" · ".join(parts))
        self.summary.setProperty("error", missing)
        self.summary.style().unpolish(self.summary)
        self.summary.style().polish(self.summary)
        self.summary.setVisible(bool(parts))

    def _set_details_visible(self, visible: bool) -> None:
        """Toggle between the empty-selection hint and the full inspector."""
        self.header_widget.setVisible(visible)
        self.summary.setVisible(visible and bool(self.summary.text()))
        self.preview.setVisible(visible)
        self.scroll.setVisible(visible)
        self.empty_state.setVisible(not visible)

    def _clear(self) -> None:
        self._exit_pick()
        self._geo_photo_id = None
        self.title.setText("Фотография не выбрана")
        self.title.setToolTip("")
        self._title_text = "Фотография не выбрана"
        self.summary.clear()
        self.summary.setProperty("error", False)
        self.summary.style().unpolish(self.summary)
        self.summary.style().polish(self.summary)
        self._source_pixmap = None
        self.preview.setMinimumSize(140, _PREVIEW_MIN_HEIGHT)
        self.preview.setMaximumSize(16777215, _PREVIEW_MAX_HEIGHT)
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Нет миниатюры")
        self.meta_form.clear()
        self._fill_geo(None)
        self._clear_vehicles()
        self._clear_tags()
        self._set_enabled(False)
        self._set_details_visible(False)

    def _set_enabled(self, enabled: bool) -> None:
        for widget in (
            self.add_tag_btn,
            self.add_vehicle_btn,
            self.open_btn,
            self.explorer_btn,
            self.open_in_btn,
        ):
            widget.setEnabled(enabled)
        self._update_geo_actions()

    def _fill_metadata(self, photo: Photo) -> None:
        """Show only the EXIF fields that actually carry a value.

        A fixed ten-row grid of em dashes wastes the little vertical space the
        inspector has; empty fields are omitted entirely, while exposure data
        is folded into one readable line.
        """
        self.meta_form.clear()
        rows: list[tuple[str, str]] = []

        date_text = self._fmt_date(photo.date_taken)
        if date_text:
            rows.append(("Дата", date_text))

        camera = self._camera_name(photo)
        if camera:
            rows.append(("Камера", camera))

        if photo.lens:
            rows.append(("Объектив", photo.lens))

        exposure = self._exposure_line(photo)
        if exposure:
            rows.append(("Экспозиция", exposure))

        for label, value in rows:
            self.meta_form.add_row(label, self._value_label(value))

        # Folder context stays readable in the narrow inspector; the absolute
        # path is one hover away in the tooltip.
        path_label = self._value_label(
            self._breakable_path(self._display_folder(photo)),
            object_name="MetaPath",
        )
        path_label.setToolTip(photo.path)
        self.meta_form.add_row("Папка", path_label)

    @staticmethod
    def _camera_name(photo: Photo) -> str:
        make = (photo.camera_make or "").strip()
        model = (photo.camera_model or "").strip()
        if make and model:
            if make.casefold() in model.casefold():
                return model
            return f"{make} {model}"
        return model or make

    @staticmethod
    def _exposure_line(photo: Photo) -> str:
        parts = [
            part
            for part in (
                photo.shutter,
                photo.aperture,
                f"ISO {photo.iso}" if photo.iso else "",
                photo.focal_length,
            )
            if part
        ]
        return " · ".join(parts)

    def _fill_preview(self, photo: Photo) -> None:
        # Prefer the *full* (uncropped) image so the whole photo is visible;
        # the cached thumbnail is centre-cropped to 4:3 (3:4 for portrait
        # shots) and would cut off edges.
        self._source_pixmap = self._load_full_source(photo)
        if self._source_pixmap is None:
            self._source_pixmap = self._load_thumbnail_pixmap(photo)
        if self._source_pixmap is None:
            self.preview.setMinimumSize(140, _PREVIEW_MIN_HEIGHT)
            self.preview.setMaximumSize(16777215, _PREVIEW_MAX_HEIGHT)
            self.preview.setPixmap(QPixmap())
            self.preview.setText("Нет миниатюры")
            return
        self.preview.setText("")
        self._render_preview()

    def _load_full_source(self, photo: Photo) -> Optional[QPixmap]:
        """Load the whole image (not the 4:3 crop), capped to a sane size."""
        if photo.ext in RASTER_EXTENSIONS:
            try:
                reader = QImageReader(photo.path)
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isValid() and size.width() > 0 and size.height() > 0:
                    longest = max(size.width(), size.height())
                    if longest > _PREVIEW_MAX_EDGE:
                        scale = _PREVIEW_MAX_EDGE / longest
                        reader.setScaledSize(
                            QSize(
                                round(size.width() * scale),
                                round(size.height() * scale),
                            )
                        )
                image = reader.read()
                if not image.isNull():
                    return QPixmap.fromImage(image)
            except Exception:  # pragma: no cover - defensive
                pass
            return None

        # RAW: Qt cannot decode it, so use the camera's embedded preview.
        data = thumbnail.preview_bytes(photo.path)
        if not data:
            return None
        image = QImage.fromData(data)
        if image.isNull():
            return None
        return QPixmap.fromImage(self._cap_image(image))

    def _load_thumbnail_pixmap(self, photo: Photo) -> Optional[QPixmap]:
        """Fallback to the cached thumbnail when the full image is absent."""
        if photo.thumb_name:
            thumb_path = paths.thumbnail_cache_dir() / photo.thumb_name
            if thumb_path.is_file():
                pix = QPixmap(str(thumb_path))
                if not pix.isNull():
                    return pix
        return None

    @staticmethod
    def _cap_image(image: QImage) -> QImage:
        """Downscale *image* so its longest edge is <= :data:`_PREVIEW_MAX_EDGE`."""
        longest = max(image.width(), image.height())
        if longest <= _PREVIEW_MAX_EDGE or longest <= 0:
            return image
        scale = _PREVIEW_MAX_EDGE / longest
        return image.scaled(
            round(image.width() * scale),
            round(image.height() * scale),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    def _render_preview(self) -> None:
        """Size the frame to the image itself, with smooth rounded corners."""
        if self._source_pixmap is None:
            return
        # PhotoInfo's root layout keeps 14 px margins on both sides; using the
        # full widget width here made landscape images overflow by a few pixels.
        avail_w = max(120, self.width() - 28)
        scaled = self._source_pixmap.scaled(
            avail_w,
            _PREVIEW_MAX_HEIGHT,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview.setFixedSize(scaled.size())
        self.preview.setPixmap(_round_pixmap(scaled, radius=7.0))

    def _fill_tags(self, tags: list[Tag]) -> None:
        self._clear_tags()
        if not tags:
            placeholder = QLabel("Теги не назначены")
            placeholder.setObjectName("MutedSmall")
            self.tags_layout.addWidget(placeholder)
            return
        categories = {c.id: c.name for c in self.catalog.list_categories()}
        for tag in tags:
            self.tags_layout.addWidget(
                self._tag_chip(tag, categories.get(tag.category_id, ""))
            )
        self.tags_container.updateGeometry()

    def _tag_chip(self, tag: Tag, category_name: str) -> QWidget:
        chip = QFrame()
        chip.setObjectName("TagChip")
        chip.setFixedHeight(22)
        chip.setToolTip(category_name or tag.name)

        h = QHBoxLayout(chip)
        h.setContentsMargins(6, 1, 2, 1)
        h.setSpacing(4)

        dot = QLabel()
        dot.setPixmap(icons.dot_icon(tag.color).pixmap(QSize(7, 7)))
        dot.setFixedSize(7, 7)
        h.addWidget(dot)

        display_name = (
            tag.name
            if len(tag.name) <= 26
            else tag.name[:25].rstrip() + "…"
        )
        name = QLabel(display_name)
        name.setObjectName("TagChipName")
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setWordWrap(False)
        if display_name != tag.name:
            name.setToolTip(tag.name)
        h.addWidget(name)

        remove = QPushButton("×")
        remove.setObjectName("ChipRemove")
        remove.setFixedSize(16, 16)
        remove.setToolTip("Убрать тег")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.clicked.connect(lambda: self._on_remove_tag(tag))
        h.addWidget(remove)
        return chip

    # -- vehicles ------------------------------------------------------------
    def _fill_vehicles(self) -> None:
        self._clear_vehicles()
        if self._photo is None:
            return
        vehicles = self.catalog.get_photo_vehicles(self._photo.id)
        if not vehicles:
            placeholder = QLabel("Техника не привязана")
            placeholder.setObjectName("MutedSmall")
            self.vehicles_layout.addWidget(placeholder)
            return
        for vehicle in vehicles:
            self.vehicles_layout.addWidget(self._vehicle_chip(vehicle))
        self.vehicles_container.updateGeometry()

    def _vehicle_chip(self, vehicle: Vehicle) -> QWidget:
        chip = QFrame()
        chip.setObjectName("TagChip")
        chip.setFixedHeight(22)
        tooltip = vehicle_label(vehicle)
        location = vehicle.depot_name or vehicle.city
        if location:
            tooltip += f"\n{location}"
        chip.setToolTip(tooltip)

        h = QHBoxLayout(chip)
        h.setContentsMargins(6, 1, 2, 1)
        h.setSpacing(4)

        name = QLabel(vehicle_label(vehicle))
        name.setObjectName("TagChipName")
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setWordWrap(False)
        h.addWidget(name)

        remove = QPushButton("×")
        remove.setObjectName("ChipRemove")
        remove.setFixedSize(16, 16)
        remove.setToolTip("Отвязать технику")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.clicked.connect(lambda: self._on_remove_vehicle(vehicle))
        h.addWidget(remove)
        return chip

    def _clear_vehicles(self) -> None:
        while self.vehicles_layout.count():
            item = self.vehicles_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.vehicles_container.updateGeometry()

    def _on_add_vehicle(self) -> None:
        if self._photo is None:
            return
        dialog = VehicleAssignDialog(self.catalog, self._photo, self)
        if dialog.exec():
            changed_ids = dialog.changed_vehicle_ids
            self._fill_vehicles()
            self.vehicles_changed.emit(changed_ids)

    def _on_remove_vehicle(self, vehicle: Vehicle) -> None:
        if self._photo is None:
            return
        self.catalog.remove_vehicle_from_photo(self._photo.id, vehicle.id)
        self._fill_vehicles()
        self.vehicles_changed.emit({vehicle.id})

    # -- geotag ------------------------------------------------------------
    def _geo_coordinates(self) -> Optional[tuple[float, float]]:
        photo = self._photo
        if photo is None:
            return None
        if not is_valid(photo.latitude, photo.longitude):
            return None
        return float(photo.latitude), float(photo.longitude)

    def _fill_geo(self, photo: Optional[Photo], recenter: bool = False) -> None:
        coords = self._geo_coordinates() if photo is not None else None
        if coords is None:
            self.geo_coords.setText(
                "Местоположение не задано" if photo is not None else "—"
            )
            self.geo_dms.clear()
            self.geo_dms.setVisible(False)
            self.geo_source.clear()
            self.geo_map.set_marker(None)
            if photo is not None:
                self.geo_map.set_hint("Нажмите на карту,\nчтобы указать место")
                if recenter:
                    latitude, longitude, zoom = load_last_view()
                    self.geo_map.set_center(latitude, longitude, zoom)
            else:
                self.geo_map.set_hint("")
        else:
            latitude, longitude = coords
            self.geo_coords.setText(format_decimal(latitude, longitude))
            self.geo_dms.setText(format_dms(latitude, longitude))
            self.geo_dms.setVisible(True)
            self.geo_source.setText(
                "вручную" if photo is not None and photo.geo_source == "manual"
                else "EXIF"
            )
            self.geo_map.set_hint("")
            self.geo_map.set_marker(latitude, longitude)
            if recenter:
                self.geo_map.set_center(latitude, longitude, 15)
                save_last_view(latitude, longitude, 15)
        placeholder = coords is None
        self.geo_coords.setProperty("placeholder", placeholder)
        self.geo_coords.style().unpolish(self.geo_coords)
        self.geo_coords.style().polish(self.geo_coords)
        self._update_geo_actions()

    def _update_geo_actions(self) -> None:
        has_photo = self._photo is not None
        has_geo = self._geo_coordinates() is not None
        picking = self._picking
        self.geo_edit_btn.setVisible(has_photo and not picking)
        self.geo_edit_btn.setEnabled(has_photo and not picking)
        self.geo_edit_btn.setText("Изменить" if has_geo else "Указать")
        self.geo_clear_btn.setVisible(has_geo and not picking)
        self.geo_expand_btn.setEnabled(has_photo)
        self.geo_save_row.setVisible(picking)
        self.geo_map.setVisible(has_photo and (has_geo or picking))

    def _on_edit_geo(self) -> None:
        """Enter pin-drag mode on the mini-map."""
        if self._photo is None or self._picking:
            return
        coords = self._geo_coordinates()
        self._begin_pick(*(coords if coords else (None, None)))

    def _begin_pick(
        self,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ) -> None:
        if self._photo is None:
            return
        self._picking = True
        self.geo_map.setVisible(True)
        self.geo_map.set_marker(None)
        self.geo_map.begin_pick(latitude, longitude)
        self.geo_save_btn.setEnabled(self.geo_map.draft() is not None)
        self._show_pick_labels()
        self._update_geo_actions()
        self.geo_map.setFocus()

    def _exit_pick(self) -> None:
        self._picking = False
        if hasattr(self, "geo_map"):
            self.geo_map.end_pick()
            self._update_geo_actions()

    def _show_pick_labels(self) -> None:
        draft = self.geo_map.draft()
        if draft is None:
            return
        latitude, longitude = draft
        self.geo_coords.setText(format_decimal(latitude, longitude))
        self.geo_dms.setText(format_dms(latitude, longitude))
        self.geo_dms.setVisible(True)
        self.geo_source.setText("новая точка")
        self.geo_coords.setProperty("placeholder", False)
        self.geo_coords.style().unpolish(self.geo_coords)
        self.geo_coords.style().polish(self.geo_coords)
        self.geo_save_btn.setEnabled(True)

    def _on_map_picked(self, latitude: float, longitude: float) -> None:
        if self._photo is None:
            return
        if not self._picking:
            self._begin_pick(latitude, longitude)
        self.geo_map.set_draft(latitude, longitude)
        self._show_pick_labels()

    def _on_map_clicked(self, latitude: float, longitude: float) -> None:
        # A photo without a location: the first click on the map starts editing.
        if self._photo is None or self._picking:
            return
        if self._geo_coordinates() is None:
            self._begin_pick(latitude, longitude)

    def _on_map_moved(self, latitude: float, longitude: float, zoom: int) -> None:
        save_last_view(latitude, longitude, zoom)

    def _on_save_geo(self) -> None:
        if self._photo is None:
            return
        draft = self.geo_map.draft()
        if draft is None or not is_valid(*draft):
            return
        self._apply_location(*draft)

    def _on_cancel_geo(self) -> None:
        if not self._picking:
            return
        self._exit_pick()
        if self._photo is not None:
            self._fill_geo(self._photo, recenter=True)

    def _apply_location(self, latitude: float, longitude: float) -> None:
        """Persist a new location and refresh the card from the catalogue."""
        if self._photo is None:
            return
        self.catalog.set_photo_location(self._photo.id, latitude, longitude)
        self._photo.latitude = latitude
        self._photo.longitude = longitude
        self._photo.geo_source = "manual"
        save_last_view(latitude, longitude, self.geo_map.zoom())
        self._exit_pick()
        self._fill_geo(self._photo, recenter=True)
        self.geo_changed.emit(self._photo.id)

    def _on_expand_geo(self) -> None:
        """Open the larger coordinate editor."""
        if self._photo is None:
            return
        coords = self.geo_map.draft() if self._picking else self._geo_coordinates()
        dialog = GeoTagDialog(
            coords[0] if coords else None,
            coords[1] if coords else None,
            self,
        )
        if not dialog.exec():
            return
        result = dialog.coordinates()
        if result is None:
            return
        self._apply_location(*result)

    def _on_clear_geo(self) -> None:
        if self._photo is None:
            return
        self._exit_pick()
        self.catalog.clear_photo_location(self._photo.id)
        self._photo.latitude = None
        self._photo.longitude = None
        self._photo.geo_source = "manual"
        self._fill_geo(self._photo, recenter=True)
        self.geo_changed.emit(self._photo.id)

    # -- actions -----------------------------------------------------------
    def _on_add_tag(self) -> None:
        if self._photo is None:
            return
        dialog = TagAssignDialog(self.catalog, self._photo, self)
        dialog.tag_created.connect(self.tag_created)
        if dialog.exec():
            self.refresh_tags()
            self.tags_changed.emit(dialog.changed_tag_ids)

    def _on_remove_tag(self, tag: Tag) -> None:
        if self._photo is None:
            return
        self.catalog.remove_tag_from_photo(self._photo.id, tag.id)
        self.refresh_tags()
        self.tags_changed.emit({tag.id})

    def _on_preview_clicked(self) -> None:
        if self._photo is not None:
            self.open_requested.emit(self._photo.id)

    def _on_explorer_clicked(self) -> None:
        if self._photo is not None:
            self.explorer_requested.emit(self._photo.id)

    def _on_open_in_clicked(self) -> None:
        """Show the menu of detected editors under the button."""
        photo = self._photo
        if photo is None:
            return
        menu = QMenu(self)
        found = editors.detect_editors()
        if not found:
            placeholder = QAction("Редакторы не найдены", menu)
            placeholder.setEnabled(False)
            menu.addAction(placeholder)
        for editor in found:
            action = QAction(editor.name, menu)
            icon = self._exe_icon(editor.path)
            if icon is not None:
                action.setIcon(icon)
            action.triggered.connect(
                lambda _checked=False, key=editor.key: self.open_in_requested.emit(
                    photo.id, key
                )
            )
            menu.addAction(action)
        menu.exec(self.open_in_btn.mapToGlobal(self.open_in_btn.rect().bottomLeft()))

    @staticmethod
    def _exe_icon(exe_path: str):
        """The editor's own application icon, if Windows can provide one."""
        icon = QFileIconProvider().icon(QFileInfo(exe_path))
        return None if icon.isNull() else icon

    # -- helpers -----------------------------------------------------------
    def _clear_tags(self) -> None:
        while self.tags_layout.count():
            item = self.tags_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.tags_container.updateGeometry()

    @staticmethod
    def _value_label(value: str, object_name: str = "MetaValue") -> QLabel:
        lbl = QLabel(value or "—")
        lbl.setObjectName(object_name)
        lbl.setTextFormat(Qt.TextFormat.PlainText)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lbl

    @staticmethod
    def _fmt_date(value: Optional[str]) -> str:
        if not value:
            return ""
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return text.replace("T", " ")
        if "T" in text or " " in text:
            return parsed.strftime("%d.%m.%Y, %H:%M")
        return parsed.strftime("%d.%m.%Y")

    @staticmethod
    def _breakable_path(path: str) -> str:
        """Allow long paths to wrap inside the panel (zero-width break points)."""
        chunks: list[str] = []
        for part in re.split(r"([\\/])", path):
            if part in ("\\", "/"):
                chunks.append(part + "\u200b")
                continue
            while len(part) > 14:
                chunks.append(part[:14] + "\u200b")
                part = part[14:]
            chunks.append(part)
        return "".join(chunks)

    def _display_folder(self, photo: Photo) -> str:
        """Library-relative folder, e.g. ``photos / 2024/06``.

        The filename is already the panel heading, so repeating it in a path
        row only added wrapped lines to an already narrow column.
        """
        library = self.catalog.get_library(photo.library_id)
        if library:
            try:
                parent = Path(photo.path).relative_to(library.path).parent
            except ValueError:
                parent = None
            if parent is not None:
                if str(parent) in ("", "."):
                    return library.name
                return f"{library.name} / {parent.as_posix()}"
        return str(Path(photo.path).parent)

    @staticmethod
    def _human_size(value: Optional[int]) -> str:
        if not value:
            return ""
        size = float(value)
        for unit in ("Б", "КБ", "МБ", "ГБ"):
            if size < 1024:
                return f"{size:.0f} {unit}" if unit == "Б" else f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{size:.1f} ТБ"


class QFormGrid(QWidget):
    """A compact two-column label/value grid used for photo metadata."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._grid = QVBoxLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(3)
        self._rows: list[QWidget] = []

    def add_row(self, label: str, value_widget: QWidget) -> None:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        key = QLabel(label)
        key.setObjectName("MetaKey")
        key.setFixedWidth(74)
        key.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        h.addWidget(key)
        h.addWidget(value_widget, 1)
        self._grid.addWidget(row)
        self._rows.append(row)

    def clear(self) -> None:
        for row in self._rows:
            self._grid.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
