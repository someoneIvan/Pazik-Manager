"""«Хочу сфотографировать» — the personal photo-wishlist built on vehicle cards.

A wishlist entry is not a copy of a vehicle: it is the same ``vehicles`` row
that the photo panel links to.  The flag lives on the vehicle, and a goal is
considered photographed as soon as at least one photo is attached to it.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup,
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

# QLineEdit.ActionPosition переиспользуется для выравнивания иконок в кнопках карточек.

from core.catalog import Catalog
from core.models import VEHICLE_TYPE_LABELS, Vehicle

from . import icons
from .theme import ThemeConfig, ThemePalette, theme_manager


def _vehicle_type_label(vehicle: Vehicle) -> str:
    if not vehicle.model_name:
        return "Модель не указана"
    if vehicle.vehicle_type:
        type_name = VEHICLE_TYPE_LABELS.get(vehicle.vehicle_type)
        if type_name:
            return f"{type_name} · {vehicle.model_name}"
    return vehicle.model_name


def _vehicle_place(vehicle: Vehicle) -> str:
    parts = [part for part in (vehicle.depot_name, vehicle.city) if part]
    return " · ".join(parts) if parts else "Парк и город не указаны"


def _short_note(text: Optional[str], limit: int = 150) -> str:
    value = " ".join((text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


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
    """One vehicle in the wishlist: identity, status and contextual actions."""

    def __init__(
        self,
        vehicle: Vehicle,
        *,
        edit_requested,
        photos_requested,
        remove_requested,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.vehicle = vehicle
        self.setObjectName("WishCard")
        self.setProperty("done", "true" if vehicle.is_photographed else "false")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumHeight(178)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 14, 13)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)

        type_badge = QLabel()
        type_badge.setFixedSize(24, 24)
        type_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        type_badge.setObjectName("TypeBadge")
        vtype = vehicle.vehicle_type or "other"
        type_label_ru = VEHICLE_TYPE_LABELS.get(vtype, "Другой")
        type_badge.setText(type_label_ru[0].upper())
        type_badge.setToolTip(type_label_ru)
        top.addWidget(type_badge)

        number = QLabel(f"№ {vehicle.fleet_number}")
        number.setObjectName("WishNumber")
        number.setToolTip(f"Бортовой номер: {vehicle.fleet_number}")
        number.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(number)
        top.addStretch(1)
        status = QLabel("Снято" if vehicle.is_photographed else "Хочу снять")
        status.setObjectName("WishStatus")
        status.setProperty("state", "done" if vehicle.is_photographed else "pending")
        status.setToolTip(
            f"Привязано фотографий: {vehicle.photo_count}"
            if vehicle.is_photographed
            else "Ещё нет ни одной привязанной фотографии"
        )
        top.addWidget(status, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(top)

        type_label = _vehicle_type_label(vehicle)
        model = QLabel(type_label)
        model.setObjectName("WishModel")
        model.setWordWrap(True)
        model.setToolTip(type_label)
        root.addWidget(model)

        place_text = _vehicle_place(vehicle)
        place = QLabel(place_text)
        place.setObjectName("WishMeta")
        place.setWordWrap(True)
        place.setToolTip(place_text)
        root.addWidget(place)

        note_text = _short_note(vehicle.notes)
        if note_text:
            note = QLabel(note_text)
            note.setObjectName("WishNote")
            note.setWordWrap(True)
            note.setToolTip(vehicle.notes or "")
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
        edit_btn = QPushButton("Открыть карточку")
        edit_btn.setObjectName("Compact")
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.setToolTip("Открыть карточку техники: модель, парк, номера, заметки")
        edit_btn.setIcon(icons.edit_icon(theme_manager().palette.muted))
        edit_btn.setIconSize(QSize(14, 14))
        edit_btn.clicked.connect(lambda: edit_requested(vehicle.id))
        actions.addWidget(edit_btn)
        if vehicle.is_photographed:
            photos_btn = QPushButton(f"Фото · {vehicle.photo_count}")
            photos_btn.setObjectName("WishLink")
            photos_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            photos_btn.setToolTip("Показать фотографии этой единицы техники")
            photos_btn.setIcon(icons.open_photo_icon(theme_manager().palette.muted))
            photos_btn.setIconSize(QSize(14, 14))
            photos_btn.clicked.connect(lambda: photos_requested(vehicle.id))
            actions.addWidget(photos_btn)
        actions.addStretch(1)
        remove_btn = QPushButton("Убрать")
        remove_btn.setObjectName("CompactGhost")
        remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        remove_btn.setToolTip(
            "Убрать из списка желаемого. Карточка, история и фотографии сохранятся."
        )
        remove_btn.setIcon(icons.trash_icon(theme_manager().palette.muted))
        remove_btn.setIconSize(QSize(14, 14))
        remove_btn.clicked.connect(lambda: remove_requested(vehicle))
        actions.addWidget(remove_btn)
        root.addLayout(actions)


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

    def __init__(self, catalog: Catalog, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.catalog = catalog
        self.setObjectName("WishlistView")
        self._filter = "pending"
        self._palette = theme_manager().palette
        self._cards: list[_WishCard] = []
        self._cards_by_id: dict[int, _WishCard] = {}
        self._columns = 0
        self._vehicles: list[Vehicle] = []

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
            "в список, а привязка фотографии к её карточке автоматически "
            "отметит цель как снятую."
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

        # --- Search above the cards --------------------------------------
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

    def visible_vehicle_ids(self) -> list[int]:
        return [card.vehicle.id for card in self._cards]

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
        visible.sort(
            key=lambda vehicle: (
                vehicle.is_photographed,
                vehicle.fleet_number.casefold(),
            )
        )
        self._vehicles = visible
        self._rebuild_cards(visible)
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
                "без дублирования в отдельной базе."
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
                "Транспорта без привязанных фотографий не осталось. Можно "
                "посмотреть снятые цели или добавить новую."
            )
            action = "Показать снятые"
        elif self._filter == "done":
            mode = "done_filter"
            title = "Снятых пока нет"
            text = (
                "Привяжите снимок к карточке техники в фотографии или в "
                "разделе «Техника на снимке» — цель автоматически станет снятой."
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

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        self._palette = palette
        self._refresh_icons()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        if self._cards and self._column_count() != self._columns:
            self._layout_cards()


__all__ = ["WishlistView"]
