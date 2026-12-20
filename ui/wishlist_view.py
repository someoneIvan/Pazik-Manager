"""«Хочу сфотографировать» — the personal photo-wishlist built on vehicle cards.

A wishlist entry is not a copy of a vehicle: it is the same ``vehicles`` row
that the photo panel links to.  The flag lives on the vehicle; completion is a
manual Todo-style checkbox (``wanted_done``), intentionally independent from
linked photos so an already photographed bus can be added to the list again.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QMimeData, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QDrag
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.catalog import Catalog
from core.models import Vehicle

from . import icons
from .theme import ThemeConfig, ThemePalette, theme_manager

#: MIME type used while dragging a wishlist card to a new position.
_WISH_MIME = "application/x-pazik-wishlist-vehicle"


def _vehicle_model_label(vehicle: Vehicle) -> str:
    return vehicle.model_name or "Модель не указана"


def _vehicle_place(vehicle: Vehicle) -> str:
    parts = [part for part in (vehicle.depot_name, vehicle.city) if part]
    return " · ".join(parts) if parts else "Парк и город не указаны"


def _short_note(text: Optional[str], limit: int = 150) -> str:
    value = " ".join((text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


class _DragHandle(QLabel):
    """Grip that starts a drag-and-drop reorder of the wishlist card."""

    def __init__(
        self, vehicle_id: int, icon, parent: Optional[QWidget] = None
    ):
        super().__init__(parent)
        self._vehicle_id = int(vehicle_id)
        self._press_pos = None
        self.setObjectName("WishDragHandle")
        self.setFixedSize(22, 24)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Перетащите, чтобы изменить порядок в списке")
        self.set_icon(icon)

    def set_icon(self, icon) -> None:
        self.setPixmap(icon.pixmap(QSize(16, 16)))

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self._press_pos is None or not (
            event.buttons() & Qt.MouseButton.LeftButton
        ):
            return
        distance = (
            event.position().toPoint() - self._press_pos
        ).manhattanLength()
        if distance < QApplication.startDragDistance():
            return
        self._press_pos = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(_WISH_MIME, str(self._vehicle_id).encode("utf-8"))
        drag.setMimeData(mime)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._press_pos = None
        super().mouseReleaseEvent(event)


class _WishStatButton(QPushButton):
    """Clickable summary tile used both as a statistic and as a list filter."""

    def __init__(self, caption: str, tone: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("WishStatButton")
        self.setProperty("tone", tone)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(76)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(caption)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 11, 16, 12)
        layout.setSpacing(1)
        self.value_label = QLabel("0")
        self.value_label.setObjectName("WishStatValue")
        self.value_label.setProperty("tone", tone)
        self.caption_label = QLabel(caption)
        self.caption_label.setObjectName("WishStatCaption")
        layout.addWidget(self.value_label)
        layout.addWidget(self.caption_label)
        for label in (self.value_label, self.caption_label):
            label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )

    def set_value(self, value: int) -> None:
        self.value_label.setText(str(value))


class _WishCard(QFrame):
    """One vehicle in the wishlist: checkbox, identity, status and actions.

    The same widget renders both the tile (grid) and the compact row (list)
    presentation; ``list_mode`` selects which layout is built.
    """

    def __init__(
        self,
        vehicle: Vehicle,
        *,
        list_mode: bool = False,
        done_toggled,
        move_requested,
        edit_requested,
        photos_requested,
        remove_requested,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.vehicle = vehicle
        self._list_mode = list_mode
        self._move_requested = move_requested
        self._drop_edge: Optional[str] = None
        self.setObjectName("WishCard")
        self.setProperty("done", "true" if vehicle.is_photographed else "false")
        self.setProperty("list", "true" if list_mode else "false")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setAcceptDrops(True)
        if list_mode:
            self.setMinimumHeight(68)
        else:
            self.setMinimumHeight(178)

        palette = theme_manager().palette

        self.checkbox = QCheckBox()
        self.checkbox.setObjectName("WishCheck")
        self.checkbox.setChecked(vehicle.is_photographed)
        self.checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.checkbox.setToolTip(
            "Сфотографировано — снять отметку"
            if vehicle.is_photographed
            else "Отметить как сфотографированное"
        )
        self.checkbox.setAccessibleName(
            f"Сфотографировано: № {vehicle.fleet_number}"
        )
        self.checkbox.toggled.connect(
            lambda checked: done_toggled(vehicle.id, checked)
        )

        self.drag_handle = _DragHandle(
            vehicle.id, icons.drag_handle_icon(palette.muted)
        )

        self.number = QLabel(f"№ {vehicle.fleet_number}")
        self.number.setObjectName(
            "WishRowNumber" if list_mode else "WishNumber"
        )
        self.number.setToolTip(f"Бортовой номер: {vehicle.fleet_number}")
        self.number.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        model_text = _vehicle_model_label(vehicle)
        self.model = QLabel(model_text)
        self.model.setObjectName("WishModel")
        self.model.setToolTip(model_text)

        place_text = _vehicle_place(vehicle)
        self.place = QLabel(place_text)
        self.place.setObjectName("WishMeta")
        self.place.setToolTip(place_text)

        self.status = QLabel("Снято" if vehicle.is_photographed else "Хочу снять")
        self.status.setObjectName("WishStatus")
        self.status.setProperty(
            "state", "done" if vehicle.is_photographed else "pending"
        )
        self.status.setToolTip(
            f"Отмечено как сфотографированное · привязано фотографий: "
            f"{vehicle.photo_count}"
            if vehicle.is_photographed
            else "Ещё не отмечено как сфотографированное"
        )

        self.edit_btn = QPushButton(
            "Открыть" if list_mode else "Открыть карточку"
        )
        self.edit_btn.setObjectName("Compact")
        self.edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_btn.setToolTip(
            "Открыть карточку техники: модель, парк, номера, заметки"
        )
        self.edit_btn.setIcon(icons.edit_icon(palette.muted))
        self.edit_btn.setIconSize(QSize(14, 14))
        self.edit_btn.clicked.connect(lambda: edit_requested(vehicle.id))

        self.photos_btn: Optional[QPushButton] = None
        if vehicle.photo_count > 0:
            self.photos_btn = QPushButton(f"Фото · {vehicle.photo_count}")
            self.photos_btn.setObjectName("WishLink")
            self.photos_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.photos_btn.setToolTip(
                "Показать фотографии этой единицы техники"
            )
            self.photos_btn.setIcon(icons.open_photo_icon(palette.muted))
            self.photos_btn.setIconSize(QSize(14, 14))
            self.photos_btn.clicked.connect(
                lambda: photos_requested(vehicle.id)
            )

        self.remove_btn = QPushButton("Убрать")
        self.remove_btn.setObjectName("CompactGhost")
        self.remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_btn.setToolTip(
            "Убрать из списка желаемого. Карточка, история и фотографии сохранятся."
        )
        self.remove_btn.setIcon(icons.trash_icon(palette.muted))
        self.remove_btn.setIconSize(QSize(14, 14))
        self.remove_btn.clicked.connect(lambda: remove_requested(vehicle))

        if list_mode:
            self._build_list_layout()
        else:
            self._build_grid_layout()

    # -- layouts -----------------------------------------------------------
    def _build_grid_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 14, 13)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.number)
        top.addStretch(1)
        top.addWidget(self.status, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.drag_handle, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(top)

        self.model.setWordWrap(True)
        root.addWidget(self.model)

        self.place.setWordWrap(True)
        root.addWidget(self.place)

        note_text = _short_note(self.vehicle.notes)
        if note_text:
            note = QLabel(note_text)
            note.setObjectName("WishNote")
            note.setWordWrap(True)
            note.setToolTip(self.vehicle.notes or "")
            root.addWidget(note)
        else:
            # Keeps the action row aligned across cards with and without notes.
            spacer = QLabel("")
            spacer.setObjectName("WishNoteSpacer")
            spacer.setFixedHeight(17)
            root.addWidget(spacer)

        root.addStretch(1)
        actions = QHBoxLayout()
        actions.setSpacing(4)
        actions.addWidget(self.edit_btn)
        if self.photos_btn is not None:
            actions.addWidget(self.photos_btn)
        actions.addStretch(1)
        actions.addWidget(self.remove_btn)
        root.addLayout(actions)

    def _build_list_layout(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 9, 12, 9)
        root.setSpacing(10)
        root.addWidget(self.checkbox, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.drag_handle, 0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(2)
        first_line = QHBoxLayout()
        first_line.setSpacing(8)
        first_line.addWidget(self.number)
        self.model.setWordWrap(False)
        self.model.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        first_line.addWidget(self.model, 1)
        info.addLayout(first_line)

        place_text = _vehicle_place(self.vehicle)
        note_text = _short_note(self.vehicle.notes, 110)
        meta_text = place_text + (f" · {note_text}" if note_text else "")
        meta = QLabel(meta_text)
        meta.setObjectName("WishMeta")
        meta.setToolTip(
            place_text + (f"\n{self.vehicle.notes}" if self.vehicle.notes else "")
        )
        meta.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        info.addWidget(meta)
        root.addLayout(info, 1)

        root.addWidget(self.status, 0, Qt.AlignmentFlag.AlignVCenter)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        actions.addWidget(self.edit_btn)
        if self.photos_btn is not None:
            actions.addWidget(self.photos_btn)
        actions.addWidget(self.remove_btn)
        root.addLayout(actions)

    def refresh_icons(self, palette: ThemePalette) -> None:
        self.drag_handle.set_icon(icons.drag_handle_icon(palette.muted))
        self.edit_btn.setIcon(icons.edit_icon(palette.muted))
        if self.photos_btn is not None:
            self.photos_btn.setIcon(icons.open_photo_icon(palette.muted))
        self.remove_btn.setIcon(icons.trash_icon(palette.muted))

    # -- drag and drop reordering -----------------------------------------
    def _source_vehicle_id(self, event) -> Optional[int]:
        mime = event.mimeData()
        if not mime.hasFormat(_WISH_MIME):
            return None
        try:
            source_id = int(bytes(mime.data(_WISH_MIME)).decode("utf-8"))
        except (TypeError, ValueError):
            return None
        if source_id == self.vehicle.id:
            return None
        return source_id

    def _edge_for_position(self, pos) -> str:
        return "after" if pos.y() >= self.height() / 2 else "before"

    def _set_drop_edge(self, edge: Optional[str]) -> None:
        if self._drop_edge == edge:
            return
        self._drop_edge = edge
        self.setProperty("drop", edge or "")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self._source_vehicle_id(event) is None:
            event.ignore()
            return
        self._set_drop_edge(
            self._edge_for_position(event.position().toPoint())
        )
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self._source_vehicle_id(event) is None:
            event.ignore()
            return
        self._set_drop_edge(
            self._edge_for_position(event.position().toPoint())
        )
        event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._set_drop_edge(None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        source_id = self._source_vehicle_id(event)
        edge = self._edge_for_position(event.position().toPoint())
        self._set_drop_edge(None)
        if source_id is None:
            event.ignore()
            return
        self._move_requested(source_id, self.vehicle.id, edge == "after")
        event.acceptProposedAction()


class WishlistView(QWidget):
    """Centre-page widget for managing the «Хочу сфотографировать» list."""

    add_requested = pyqtSignal()
    edit_requested = pyqtSignal(int)
    photos_requested = pyqtSignal(int)
    changed = pyqtSignal()

    _FILTERS = (
        ("all", "В списке", "neutral"),
        ("pending", "Осталось снять", "pending"),
        ("done", "Снято", "done"),
    )
    _VIEW_MODES = (
        ("grid", "Плитка", "Показать карточки плиткой"),
        ("list", "Список", "Показать карточки компактным списком"),
    )

    def __init__(self, catalog: Catalog, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.catalog = catalog
        self.setObjectName("WishlistView")
        self._filter = "pending"
        self._view_mode = "grid"
        self._palette = theme_manager().palette
        self._cards: list[_WishCard] = []
        self._cards_by_id: dict[int, _WishCard] = {}
        self._columns = 0
        self._vehicles: list[Vehicle] = []
        self._view_buttons: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 8, 4, 0)
        root.setSpacing(10)

        # --- Hero header --------------------------------------------------
        self.hero = QFrame()
        self.hero.setObjectName("WishHero")
        hero_l = QHBoxLayout(self.hero)
        hero_l.setContentsMargins(20, 18, 20, 18)
        hero_l.setSpacing(14)

        self.icon_badge = QFrame()
        self.icon_badge.setObjectName("WishIconBadge")
        self.icon_badge.setFixedSize(48, 48)
        badge_l = QVBoxLayout(self.icon_badge)
        badge_l.setContentsMargins(0, 0, 0, 0)
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge_l.addWidget(self.icon_label)
        hero_l.addWidget(self.icon_badge, 0, Qt.AlignmentFlag.AlignTop)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        eyebrow = QLabel("СПИСОК ЖЕЛАЕМОГО")
        eyebrow.setObjectName("SectionTitle")
        title_col.addWidget(eyebrow)
        title = QLabel("Хочу сфотографировать")
        title.setObjectName("WishlistTitle")
        title_col.addWidget(title)
        self.subtitle = QLabel(
            "Личные цели для съёмки — на общей базе техники. Добавьте единицу "
            "в список и отмечайте сфотографированное флажком на карточке, "
            "как в списке дел. Карточку можно добавить снова, даже если "
            "фотографии у неё уже есть."
        )
        self.subtitle.setObjectName("Muted")
        self.subtitle.setWordWrap(True)
        title_col.addWidget(self.subtitle)
        hero_l.addLayout(title_col, 1)

        self.add_btn = QPushButton("+ Добавить в список")
        self.add_btn.setObjectName("Primary")
        self.add_btn.setMinimumHeight(36)
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.setToolTip("Создать карточку техники и добавить её в список")
        self.add_btn.clicked.connect(self.add_requested.emit)
        hero_l.addWidget(self.add_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.hero)

        # --- Clickable statistics / filters ------------------------------
        stats = QHBoxLayout()
        stats.setSpacing(10)
        self._stats: dict[str, _WishStatButton] = {}
        self._stat_group = QButtonGroup(self)
        self._stat_group.setExclusive(True)
        for key, caption, tone in self._FILTERS:
            button = _WishStatButton(caption, tone)
            button.clicked.connect(
                lambda _checked=False, filter_key=key: self.set_filter(filter_key)
            )
            self._stat_group.addButton(button)
            self._stats[key] = button
            stats.addWidget(button, 1)
        root.addLayout(stats)

        self.progress_label = QLabel("")
        self.progress_label.setObjectName("WishProgress")
        root.addWidget(self.progress_label)

        # --- Search and view mode above the cards -------------------------
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        self.search = QLineEdit()
        self.search.setObjectName("SearchField")
        self.search.setPlaceholderText(
            "Поиск по номеру, модели, парку, городу или заметкам"
        )
        self.search.setClearButtonEnabled(False)
        self.search.setAccessibleName("Поиск по списку желаемого")
        self._search_action = self.search.addAction(
            icons.search_icon(self._palette.muted),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self._clear_action = self.search.addAction(
            icons.clear_icon(self._palette.muted),
            QLineEdit.ActionPosition.TrailingPosition,
        )
        self._clear_action.setToolTip("Очистить поиск")
        self._clear_action.setVisible(False)
        self._clear_action.triggered.connect(self.search.clear)
        self.search.textChanged.connect(self._on_search_changed)
        toolbar.addWidget(self.search, 1)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("MutedSmall")
        toolbar.addWidget(self.summary_label)

        view_switch = QHBoxLayout()
        view_switch.setSpacing(4)
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        for mode, caption, tip in self._VIEW_MODES:
            button = QPushButton(caption)
            button.setObjectName("WishViewButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(tip)
            button.setIconSize(QSize(15, 15))
            button.setIcon(
                icons.grid_small_icon(self._palette.muted)
                if mode == "grid"
                else icons.list_icon(self._palette.muted)
            )
            button.clicked.connect(
                lambda _checked=False, view_mode=mode: self.set_view_mode(
                    view_mode
                )
            )
            self._view_group.addButton(button)
            self._view_buttons[mode] = button
            view_switch.addWidget(button)
        self._view_buttons[self._view_mode].setChecked(True)
        toolbar.addLayout(view_switch)
        root.addLayout(toolbar)

        # --- Cards --------------------------------------------------------
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._content = QWidget()
        self._content.setObjectName("WishlistContent")
        content_l = QVBoxLayout(self._content)
        content_l.setContentsMargins(0, 2, 4, 10)
        content_l.setSpacing(0)
        self._cards_host = QWidget()
        self._cards_host.setObjectName("WishlistCards")
        self._grid = QGridLayout(self._cards_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(10)
        content_l.addWidget(self._cards_host)

        self.empty_widget = QWidget()
        self.empty_widget.setObjectName("WishlistEmpty")
        empty_l = QVBoxLayout(self.empty_widget)
        empty_l.setContentsMargins(30, 48, 30, 36)
        empty_l.setSpacing(8)
        empty_l.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_l.addWidget(self.empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_title = QLabel()
        self.empty_title.setObjectName("WishEmptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setWordWrap(True)
        empty_l.addWidget(self.empty_title)
        self.empty_text = QLabel()
        self.empty_text.setObjectName("Muted")
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text.setWordWrap(True)
        self.empty_text.setMaximumWidth(500)
        empty_l.addWidget(self.empty_text, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_button = QPushButton()
        self.empty_button.setObjectName("Primary")
        self.empty_button.setMinimumHeight(34)
        self.empty_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_button.clicked.connect(self._on_empty_action)
        empty_l.addWidget(self.empty_button, 0, Qt.AlignmentFlag.AlignHCenter)
        content_l.addWidget(self.empty_widget)
        content_l.addStretch(1)
        self.scroll.setWidget(self._content)
        root.addWidget(self.scroll, 1)

        self._empty_mode = "none"
        self._refresh_icons()
        theme_manager().changed.connect(self._on_theme_changed)
        self.reload(reset_scroll=True)

    # -- public API --------------------------------------------------------
    def set_filter(self, key: str) -> None:
        if key not in self._stats:
            return
        self._filter = key
        self.reload(reset_scroll=True)

    def current_filter(self) -> str:
        return self._filter

    def set_view_mode(self, mode: str) -> None:
        """Switch between tile («grid») and compact row («list») cards."""
        if mode not in self._view_buttons:
            return
        changed = mode != self._view_mode
        self._view_mode = mode
        self._view_buttons[mode].setChecked(True)
        if changed:
            self._rebuild_cards(self._vehicles)
            self._refresh_icons()

    def current_view_mode(self) -> str:
        return self._view_mode

    def visible_vehicle_ids(self) -> list[int]:
        return [card.vehicle.id for card in self._cards]

    def move_vehicle(
        self, vehicle_id: int, target_id: int, *, after: bool = True
    ) -> bool:
        """Move *vehicle_id* before/after *target_id* and persist the order.

        Works on the visible (filtered/searched) subset and merges it back into
        the full wishlist order so hidden cards keep their positions.
        """
        visible = [card.vehicle.id for card in self._cards]
        if (
            vehicle_id not in visible
            or target_id not in visible
            or vehicle_id == target_id
        ):
            return False
        new_visible = [vid for vid in visible if vid != vehicle_id]
        target_index = new_visible.index(target_id)
        new_visible.insert(target_index + (1 if after else 0), vehicle_id)
        if new_visible == visible:
            return False
        all_ids = [vehicle.id for vehicle in self.catalog.list_vehicles(wanted=True)]
        visible_set = set(visible)
        replacement = iter(new_visible)
        merged = [
            next(replacement) if vid in visible_set else vid for vid in all_ids
        ]
        self.catalog.reorder_wishlist(merged)
        self.reload()
        self.changed.emit()
        return True

    def reload(self, reset_scroll: bool = False) -> None:
        """Re-read the shared vehicle table and rebuild the visible goals."""
        scroll_value = 0 if reset_scroll else self.scroll.verticalScrollBar().value()
        counts = self.catalog.wishlist_counts()
        for key, button in self._stats.items():
            value = counts.get("total", 0) if key == "all" else counts.get(key, 0)
            button.set_value(value)
            button.setChecked(key == self._filter)

        text = self.search.text().strip()
        wanted = self.catalog.list_vehicles(wanted=True, text=text or None)
        if self._filter == "pending":
            visible = [vehicle for vehicle in wanted if not vehicle.is_photographed]
        elif self._filter == "done":
            visible = [vehicle for vehicle in wanted if vehicle.is_photographed]
        else:
            visible = list(wanted)
        self._vehicles = visible
        self._rebuild_cards(visible)
        self._update_progress(counts)
        self._update_summary(counts, len(visible), bool(text))
        self._update_empty_state(counts, len(visible), bool(text))
        self.scroll.verticalScrollBar().setValue(scroll_value)
        self._refresh_icons()

    # -- visual state ------------------------------------------------------
    def _rebuild_cards(self, vehicles: list[Vehicle]) -> None:
        self._clear_cards()
        self._cards = [
            _WishCard(
                vehicle,
                list_mode=self._view_mode == "list",
                done_toggled=self._on_done_toggled,
                move_requested=self._on_move_requested,
                edit_requested=self.edit_requested.emit,
                photos_requested=self.photos_requested.emit,
                remove_requested=self._remove_vehicle,
            )
            for vehicle in vehicles
        ]
        self._cards_by_id = {card.vehicle.id: card for card in self._cards}
        self._columns = 0
        self._layout_cards()
        self._cards_host.setVisible(bool(self._cards))

    def _clear_cards(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for column in range(5):
            self._grid.setColumnStretch(column, 0)
        self._cards = []
        self._cards_by_id = {}

    def _column_count(self) -> int:
        if self._view_mode == "list":
            return 1
        width = self.scroll.viewport().width() if self.scroll else 700
        if width >= 1020:
            return 3
        if width >= 640:
            return 2
        return 1

    def _layout_cards(self) -> None:
        columns = self._column_count()
        if columns == self._columns and self._grid.count() == len(self._cards):
            return
        while self._grid.count():
            self._grid.takeAt(0)
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, index // columns, index % columns)
        for column in range(5):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        self._columns = columns

    def _update_progress(self, counts: dict[str, int]) -> None:
        total = counts.get("total", 0)
        pending = counts.get("pending", 0)
        done = counts.get("done", 0)
        self.progress_label.setText(
            f"Сфотографировано: {done} из {total} · "
            f"Осталось сфотографировать: {pending}"
        )
        self.progress_label.setVisible(total > 0)

    def _update_summary(self, counts: dict[str, int], shown: int, searching: bool) -> None:
        if searching:
            self.summary_label.setText(f"Найдено: {shown}")
        else:
            total = counts.get("total", 0)
            self.summary_label.setText(f"Целей: {total}" if total else "")
        self.summary_label.setVisible(bool(self.summary_label.text()))

    def _update_empty_state(
        self, counts: dict[str, int], shown: int, searching: bool
    ) -> None:
        if shown:
            self.empty_widget.hide()
            return
        total = counts.get("total", 0)
        done = counts.get("done", 0)
        if total == 0:
            mode = "empty"
            title = "Список пока пуст"
            text = (
                "Добавьте транспорт, который хочется сфотографировать. Это будет "
                "та же карточка техники, что используется для фотографий, — "
                "без дублирования в отдельной базе. Отмечайте снятые цели "
                "флажком на карточке."
            )
            action = "Добавить в список"
        elif searching:
            mode = "search"
            title = "Ничего не найдено"
            text = (
                "По вашему запросу нет целей в этом разделе. Измените запрос "
                "или очистите поиск."
            )
            action = "Очистить поиск"
        elif self._filter == "pending" and done:
            mode = "done_filter"
            title = "Всё из списка уже снято"
            text = (
                "Все цели отмечены как сфотографированные. Можно посмотреть "
                "снятые цели или добавить новую."
            )
            action = "Показать снятые"
        elif self._filter == "done":
            mode = "done_filter"
            title = "Снятых пока нет"
            text = (
                "Отметьте цель флажком на карточке, когда сфотографируете её, — "
                "она автоматически перейдёт в этот раздел."
            )
            action = "Показать список"
        else:
            mode = "done_filter"
            title = "Нет подходящих целей"
            text = "Выберите другой раздел списка или добавьте новую цель."
            action = "Показать все"
        self._empty_mode = mode
        self.empty_title.setText(title)
        self.empty_text.setText(text)
        self.empty_button.setText(action)
        self.empty_widget.show()

    def _on_empty_action(self) -> None:
        if self._empty_mode == "empty":
            self.add_requested.emit()
        elif self._empty_mode == "search":
            self.search.clear()
        elif self._filter == "pending":
            self.set_filter("done")
        else:
            self.set_filter("all")

    def _on_done_toggled(self, vehicle_id: int, done: bool) -> None:
        vehicle = self.catalog.get_vehicle(vehicle_id)
        if vehicle.wanted_done == bool(done):
            return
        self.catalog.set_vehicle_wanted_done(vehicle_id, done)
        self.reload()
        self.changed.emit()

    def _on_move_requested(
        self, source_id: int, target_id: int, after: bool
    ) -> None:
        self.move_vehicle(source_id, target_id, after=after)

    def _remove_vehicle(self, vehicle: Vehicle) -> None:
        self.catalog.set_vehicle_wanted(vehicle.id, False)
        self.reload()
        self.changed.emit()

    # -- events ------------------------------------------------------------
    def _on_search_changed(self, text: str) -> None:
        self._clear_action.setVisible(bool(text))
        self.reload(reset_scroll=True)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        if self._cards and self._column_count() != self._columns:
            self._layout_cards()

    def _refresh_icons(self) -> None:
        palette = theme_manager().palette
        self._palette = palette
        self.icon_label.setPixmap(
            icons.target_icon(palette.accent).pixmap(QSize(28, 28))
        )
        self.empty_icon.setPixmap(
            icons.target_icon(palette.muted).pixmap(QSize(42, 42))
        )
        self._search_action.setIcon(icons.search_icon(palette.muted))
        self._clear_action.setIcon(icons.clear_icon(palette.muted))
        self._view_buttons["grid"].setIcon(icons.grid_small_icon(palette.muted))
        self._view_buttons["list"].setIcon(icons.list_icon(palette.muted))
        for card in self._cards:
            card.refresh_icons(palette)

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        self._palette = palette
        self._refresh_icons()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        if self._cards and self._column_count() != self._columns:
            self._layout_cards()


__all__ = ["WishlistView"]
