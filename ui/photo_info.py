"""Photo information panel: metadata + editable tags for the selected photo."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QImage,
    QImageReader,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core import paths, thumbnail
from core.catalog import Catalog
from core.geo import format_decimal, format_dms, is_valid
from core.models import RASTER_EXTENSIONS, Photo, Tag

from . import icons
from .geo_dialog import GeoTagDialog
from .map_widget import MapWidget, load_last_view, save_last_view
from .tag_editor import TagAssignDialog
from .theme import ThemeConfig, ThemePalette, theme_manager

_PREVIEW_MIN_HEIGHT = 110
_PREVIEW_MAX_HEIGHT = 300
#: Longest edge (px) the full preview is decoded at, to bound memory use.
_PREVIEW_MAX_EDGE = 2048


def _round_pixmap(source: QPixmap, radius: float = 9.0) -> QPixmap:
    """Return a copy of *source* clipped to a smooth rounded rectangle."""
    if source.isNull():
        return source
    rounded = QPixmap(source.size())
    rounded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(rounded)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, source.width(), source.height()), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, source)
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
    """Icon + uppercase caption with an optional trailing action."""

    def __init__(self, text: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.icon_label = QLabel()
        row.addWidget(self.icon_label)
        self.label = QLabel(text)
        self.label.setObjectName("SectionTitle")
        row.addWidget(self.label)
        row.addStretch(1)
        self._row = row

    def add_widget(self, widget: QWidget) -> None:
        self._row.addWidget(widget)


class PhotoInfo(QWidget):
    """Right-hand panel showing details of the current photo."""

    tags_changed = pyqtSignal()
    open_requested = pyqtSignal(int)
    explorer_requested = pyqtSignal(int)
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
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        self.title = QLabel("Фотография не выбрана")
        self.title.setObjectName("PhotoTitle")
        self.title.setWordWrap(False)
        self.title.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._title_text = "Фотография не выбрана"
        root.addWidget(self.title)

        self.empty_state = QWidget()
        empty_layout = QVBoxLayout(self.empty_state)
        empty_layout.setContentsMargins(0, 8, 0, 0)
        empty_layout.setSpacing(10)
        empty_layout.addStretch(1)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_icon)
        self.empty_hint = QLabel(
            "Выберите фотографию в галерее,\n"
            "чтобы увидеть свойства, место съёмки и теги"
        )
        self.empty_hint.setObjectName("Muted")
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_hint)
        empty_layout.addStretch(1)
        root.addWidget(self.empty_state, 1)

        self.preview = ClickableLabel()
        self.preview.setObjectName("Preview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(_PREVIEW_MIN_HEIGHT)
        self.preview.setMaximumHeight(_PREVIEW_MAX_HEIGHT)
        self.preview.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview.setToolTip("Открыть фотографию")
        self.preview.setText("Нет миниатюры")
        self.preview.clicked.connect(self._on_preview_clicked)
        root.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignHCenter)

        # Action buttons — clean balanced pair
        self.actions_widget = QWidget()
        actions = QHBoxLayout(self.actions_widget)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.open_btn = QPushButton("Открыть")
        self.open_btn.setObjectName("Primary")
        self.open_btn.setIconSize(QSize(15, 15))
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.clicked.connect(self._on_preview_clicked)
        actions.addWidget(self.open_btn, 1)

        self.explorer_btn = QPushButton("В папке")
        self.explorer_btn.setObjectName("Ghost")
        self.explorer_btn.setIconSize(QSize(15, 15))
        self.explorer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.explorer_btn.clicked.connect(self._on_explorer_clicked)
        actions.addWidget(self.explorer_btn, 1)
        root.addWidget(self.actions_widget)

        # Scrollable details
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 2, 0, 0)
        details_layout.setSpacing(10)
        # Keep the scroll widget at least as tall as its contents; otherwise
        # QScrollArea squeezes the cards when the viewport is short.
        details_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        # --- geotag -------------------------------------------------------
        self.geo_card = QFrame()
        self.geo_card.setObjectName("InfoCard")
        geo_layout = QVBoxLayout(self.geo_card)
        geo_layout.setContentsMargins(12, 10, 12, 10)
        geo_layout.setSpacing(6)

        self.geo_header = SectionHeader("МЕСТОПОЛОЖЕНИЕ")
        self.geo_source = QLabel("")
        self.geo_source.setObjectName("Muted")
        self.geo_clear_btn = QPushButton()
        self.geo_clear_btn.setObjectName("IconButton")
        self.geo_clear_btn.setIconSize(QSize(12, 12))
        self.geo_clear_btn.setFixedSize(22, 22)
        self.geo_clear_btn.setToolTip("Удалить геометку")
        self.geo_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_clear_btn.clicked.connect(self._on_clear_geo)
        self.geo_header.add_widget(self.geo_clear_btn)
        self.geo_expand_btn = QPushButton()
        self.geo_expand_btn.setObjectName("IconButton")
        self.geo_expand_btn.setFixedSize(22, 22)
        self.geo_expand_btn.setIconSize(QSize(12, 12))
        self.geo_expand_btn.setToolTip("Открыть редактор координат")
        self.geo_expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_expand_btn.clicked.connect(self._on_expand_geo)
        self.geo_header.add_widget(self.geo_expand_btn)
        geo_layout.addWidget(self.geo_header)

        self.geo_map = MapWidget(self)
        self.geo_map.setFixedHeight(170)
        self.geo_map.picked.connect(self._on_map_picked)
        self.geo_map.pick_cancelled.connect(self._on_cancel_geo)
        self.geo_map.clicked.connect(self._on_map_clicked)
        self.geo_map.view_changed.connect(self._on_map_moved)
        self.geo_map.set_hint("Нажмите на карту,\nчтобы указать место")
        geo_layout.addWidget(self.geo_map)

        self.geo_coords = QLabel("—")
        self.geo_coords.setObjectName("GeoCoords")
        self.geo_coords.setWordWrap(True)
        self.geo_coords.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        coords_row = QHBoxLayout()
        coords_row.setContentsMargins(0, 0, 0, 0)
        coords_row.setSpacing(6)
        coords_row.addWidget(self.geo_coords, 1)
        self.geo_source.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        coords_row.addWidget(self.geo_source, 0)
        geo_layout.addLayout(coords_row)

        self.geo_dms = QLabel("")
        self.geo_dms.setObjectName("GeoDms")
        self.geo_dms.setWordWrap(True)
        self.geo_dms.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.geo_dms.setVisible(False)
        geo_layout.addWidget(self.geo_dms)

        geo_actions = QHBoxLayout()
        geo_actions.setSpacing(6)
        geo_actions.addStretch(1)
        self.geo_edit_btn = QPushButton("Указать")
        self.geo_edit_btn.setObjectName("Primary")
        self.geo_edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_edit_btn.clicked.connect(self._on_edit_geo)
        geo_actions.addWidget(self.geo_edit_btn)
        geo_layout.addLayout(geo_actions)

        # Shown instead of the action row while the user moves the pin.
        self.geo_save_row = QWidget()
        save_row = QHBoxLayout(self.geo_save_row)
        save_row.setContentsMargins(0, 0, 0, 0)
        save_row.setSpacing(6)
        self.geo_cancel_btn = QPushButton("Отмена")
        self.geo_cancel_btn.setObjectName("Ghost")
        self.geo_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_cancel_btn.clicked.connect(self._on_cancel_geo)
        save_row.addWidget(self.geo_cancel_btn, 1)
        self.geo_save_btn = QPushButton("Сохранить")
        self.geo_save_btn.setObjectName("Primary")
        self.geo_save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.geo_save_btn.clicked.connect(self._on_save_geo)
        save_row.addWidget(self.geo_save_btn, 1)
        self.geo_save_row.setVisible(False)
        geo_layout.addWidget(self.geo_save_row)

        details_layout.addWidget(self.geo_card)

        # --- properties ---------------------------------------------------
        self.props_header = SectionHeader("СВОЙСТВА")
        details_layout.addWidget(self.props_header)
        self.meta_form = QFormGrid()
        self.meta_card = QFrame()
        self.meta_card.setObjectName("InfoCard")
        meta_layout = QVBoxLayout(self.meta_card)
        meta_layout.setContentsMargins(12, 10, 12, 10)
        meta_layout.setSpacing(0)
        meta_layout.addWidget(self.meta_form)
        details_layout.addWidget(self.meta_card)

        # --- tags ---------------------------------------------------------
        self.tags_header = SectionHeader("ТЕГИ")
        self.add_tag_btn = QPushButton("+ Тег")
        self.add_tag_btn.setObjectName("CompactGhost")
        self.add_tag_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_tag_btn.clicked.connect(self._on_add_tag)
        self.tags_header.add_widget(self.add_tag_btn)
        details_layout.addWidget(self.tags_header)

        self.tags_container = QWidget()
        self.tags_layout = QVBoxLayout(self.tags_container)
        self.tags_layout.setContentsMargins(0, 0, 0, 0)
        self.tags_layout.setSpacing(6)
        self.tags_layout.addStretch(1)
        details_layout.addWidget(self.tags_container)

        details_layout.addStretch(1)
        self.scroll.setWidget(details)
        root.addWidget(self.scroll, 1)

        self._refresh_icons(theme_manager().palette)
        theme_manager().changed.connect(self._on_theme_changed)

        self._set_enabled(False)
        self._set_details_visible(False)

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self.empty_icon.setPixmap(
            icons.photos_icon(palette.muted).pixmap(QSize(52, 52))
        )
        self.geo_header.icon_label.setPixmap(
            icons.pin_icon(palette.accent).pixmap(QSize(14, 14))
        )
        self.props_header.icon_label.setPixmap(
            icons.camera_icon(palette.muted).pixmap(QSize(14, 14))
        )
        self.tags_header.icon_label.setPixmap(
            icons.tag_icon(palette.muted).pixmap(QSize(14, 14))
        )
        self.open_btn.setIcon(icons.open_photo_icon(palette.accent_text))
        self.explorer_btn.setIcon(icons.folder_icon(palette.text_secondary))
        self.geo_clear_btn.setIcon(icons.trash_icon(palette.muted))
        self.geo_expand_btn.setIcon(icons.expand_icon(palette.muted))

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
        self._title_text = photo.file_name
        self._update_title()
        self.title.setToolTip(photo.path)
        self._fill_metadata(photo)
        self._fill_preview(photo)
        self._fill_geo(photo, recenter=changed)
        self._fill_tags(photo.tags)

    def refresh_tags(self, photo: Optional[Photo] = None) -> None:
        photo = photo or self._photo
        if photo is None:
            return
        photo.tags = self.catalog.get_photo_tags(photo.id)
        self._fill_tags(photo.tags)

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

    def _set_details_visible(self, visible: bool) -> None:
        """Toggle between the empty-selection hint and the full inspector."""
        self.preview.setVisible(visible)
        self.actions_widget.setVisible(visible)
        self.scroll.setVisible(visible)
        self.empty_state.setVisible(not visible)

    def _clear(self) -> None:
        self._exit_pick()
        self._geo_photo_id = None
        self.title.setText("Фотография не выбрана")
        self.title.setToolTip("")
        self._title_text = "Фотография не выбрана"
        self._source_pixmap = None
        self.preview.setMinimumSize(140, _PREVIEW_MIN_HEIGHT)
        self.preview.setMaximumSize(16777215, _PREVIEW_MAX_HEIGHT)
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Нет миниатюры")
        self.meta_form.clear()
        self._fill_geo(None)
        self._clear_tags()
        self._set_enabled(False)
        self._set_details_visible(False)

    def _set_enabled(self, enabled: bool) -> None:
        for widget in (self.add_tag_btn, self.open_btn, self.explorer_btn):
            widget.setEnabled(enabled)
        self._update_geo_actions()

    def _fill_metadata(self, photo: Photo) -> None:
        self.meta_form.clear()
        camera = " ".join(filter(None, [photo.camera_make, photo.camera_model]))
        rows = [
            ("Разрешение", photo.dimensions),
            ("Дата съёмки", self._fmt_date(photo.date_taken)),
            ("Камера", camera),
            ("Объектив", photo.lens or ""),
            ("ISO", photo.iso or ""),
            ("Диафрагма", photo.aperture or ""),
            ("Выдержка", photo.shutter or ""),
            ("Фокусное", photo.focal_length or ""),
            ("Размер", self._human_size(photo.size_bytes)),
            ("Формат", photo.ext.upper() if photo.ext else ""),
        ]
        for label, value in rows:
            self.meta_form.add_row(label, self._value_label(value))

        # The path is shown relative to its library root to keep it readable;
        # the absolute path stays available in the tooltip.
        path_label = self._value_label(
            self._breakable_path(self._display_path(photo)),
            object_name="MetaPath",
        )
        path_label.setToolTip(photo.path)
        self.meta_form.add_row("Путь", path_label)

        if photo.is_missing:
            self.meta_form.add_row(
                "",
                self._value_label("Файл отсутствует", object_name="ErrorText"),
            )

    def _fill_preview(self, photo: Photo) -> None:
        # Prefer the *full* (uncropped) image so the whole photo is visible;
        # the cached thumbnail is centre-cropped to 4:3 and would cut off edges.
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
        """Fallback to the cached (4:3) thumbnail when the full image is absent."""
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
        avail_w = max(120, self.width() - 28)
        scaled = self._source_pixmap.scaled(
            avail_w,
            _PREVIEW_MAX_HEIGHT,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.preview.setFixedSize(scaled.size())
        self.preview.setPixmap(_round_pixmap(scaled, radius=9.0))

    def _fill_tags(self, tags: list[Tag]) -> None:
        self._clear_tags()
        if not tags:
            placeholder = QLabel("Теги не назначены")
            placeholder.setObjectName("Muted")
            self.tags_layout.insertWidget(0, placeholder)
            return
        categories = {c.id: c.name for c in self.catalog.list_categories()}
        for tag in tags:
            self.tags_layout.insertWidget(
                self.tags_layout.count() - 1,
                self._tag_row(tag, categories.get(tag.category_id, "")),
            )

    def _tag_row(self, tag: Tag, category_name: str) -> QWidget:
        row = QFrame()
        row.setObjectName("TagChip")
        if category_name:
            row.setToolTip(category_name)

        h = QHBoxLayout(row)
        h.setContentsMargins(8, 5, 6, 5)
        h.setSpacing(8)

        accent_bar = QFrame()
        accent_bar.setFixedSize(3, 16)
        accent_bar.setStyleSheet(
            f"background-color: {tag.color}; border-radius: 1.5px; border: none;"
        )
        h.addWidget(accent_bar)

        name = QLabel(tag.name)
        name.setWordWrap(True)
        h.addWidget(name, 1)

        remove = QPushButton("×")
        remove.setObjectName("ChipRemove")
        remove.setFixedSize(22, 22)
        remove.setToolTip("Убрать тег")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.clicked.connect(lambda _=False, t=tag: self._on_remove_tag(t))
        h.addWidget(remove)
        return row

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
        self.geo_edit_btn.setEnabled(has_photo and not picking)
        self.geo_edit_btn.setText("Изменить" if has_geo else "Указать")
        self.geo_clear_btn.setVisible(has_geo and not picking)
        self.geo_expand_btn.setEnabled(has_photo)
        self.geo_save_row.setVisible(picking)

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
        if dialog.exec():
            self.refresh_tags()
            self.tags_changed.emit()

    def _on_remove_tag(self, tag: Tag) -> None:
        if self._photo is None:
            return
        self.catalog.remove_tag_from_photo(self._photo.id, tag.id)
        self.refresh_tags()
        self.tags_changed.emit()

    def _on_preview_clicked(self) -> None:
        if self._photo is not None:
            self.open_requested.emit(self._photo.id)

    def _on_explorer_clicked(self) -> None:
        if self._photo is not None:
            self.explorer_requested.emit(self._photo.id)

    # -- helpers -----------------------------------------------------------
    def _clear_tags(self) -> None:
        # Remove everything except the trailing stretch item.
        for i in reversed(range(self.tags_layout.count() - 1)):
            item = self.tags_layout.takeAt(i)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    @staticmethod
    def _value_label(value: str, object_name: str = "MetaValue") -> QLabel:
        lbl = QLabel(value or "—")
        lbl.setObjectName(object_name)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lbl

    @staticmethod
    def _fmt_date(value: Optional[str]) -> str:
        if not value:
            return ""
        return value.replace("T", " ")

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

    def _display_path(self, photo: Photo) -> str:
        """Path relative to its library root when possible."""
        library = self.catalog.get_library(photo.library_id)
        if library:
            try:
                return str(Path(photo.path).relative_to(library.path))
            except ValueError:
                pass
        return photo.path

    @staticmethod
    def _human_size(value: Optional[int]) -> str:
        if not value:
            return ""
        size = float(value)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024:
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{size:.1f} TB"


class QFormGrid(QWidget):
    """A compact two-column label/value grid used for photo metadata."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._grid = QVBoxLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(5)
        self._rows: list[QWidget] = []

    def add_row(self, label: str, value_widget: QWidget) -> None:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        key = QLabel(label)
        key.setObjectName("Muted")
        key.setFixedWidth(96)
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
