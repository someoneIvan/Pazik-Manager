"""Compact left sidebar: searchable libraries, quick sections and tag tree."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import (
    QEvent,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QAction, QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.catalog import Catalog

from . import icons
from .glass import GlassSurface
from .theme import ThemeConfig, ThemePalette, theme_manager

# Selection payload kinds understood by MainWindow.
KIND_SECTION = "section"
KIND_LIBRARY = "library"
KIND_TAG = "tag"
KIND_VEHICLE = "vehicle"
#: Pseudo-payload of the "Техника" section header (context menu only).
KIND_VEHICLES_ROOT = "vehicles_root"

# Internal roles used by the delegate / expand-state tracking.
SECTION_ROLE = Qt.ItemDataRole.UserRole + 1
CATEGORY_ROLE = Qt.ItemDataRole.UserRole + 2


class _SidebarItemDelegate(QStyledItemDelegate):
    """Flat, compact selection treatment for the navigation tree.

    A restrained tinted row plus a short accent bar reads as navigation rather
    than a decorative card and stays legible in both themes.
    """

    def __init__(self, tree: QTreeWidget):
        super().__init__(tree)
        self._tree = tree

    def paint(self, painter, option, index) -> None:
        palette = theme_manager().palette
        if index.column() == 0:
            if bool(index.flags() & Qt.ItemFlag.ItemIsSelectable):
                left = float(option.rect.left())
                rect = QRectF(
                    left + 0.5,
                    float(option.rect.y()) + 1.0,
                    float(self._tree.viewport().width()) - left - 1.0,
                    float(option.rect.height()) - 2.0,
                )
                selected = bool(option.state & QStyle.StateFlag.State_Selected)
                hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
                if selected or hovered:
                    painter.save()
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    painter.setPen(Qt.PenStyle.NoPen)
                    if selected:
                        bg = QColor(palette.accent)
                        bg.setAlpha(40 if palette.is_dark else 30)
                    else:
                        bg = QColor(*palette.ink_rgb)
                        bg.setAlpha(11 if palette.is_dark else 8)
                    painter.setBrush(bg)
                    painter.drawRoundedRect(rect, 6.0, 6.0)

                    if selected:
                        bar_h = min(13.0, max(8.0, rect.height() - 8.0))
                        bar = QRectF(
                            rect.left() + 2.0,
                            rect.center().y() - bar_h / 2.0,
                            2.5,
                            bar_h,
                        )
                        painter.setBrush(QColor(palette.accent))
                        painter.drawRoundedRect(bar, 1.25, 1.25)
                    painter.restore()
            elif index.data(SECTION_ROLE):
                painter.save()
                pen = QPen(QColor(palette.divider), 1.0)
                painter.setPen(pen)
                painter.drawLine(
                    QPointF(option.rect.left() + 4.0, option.rect.top() + 0.5),
                    QPointF(option.rect.right() - 4.0, option.rect.top() + 0.5),
                )
                painter.restore()

        super().paint(painter, option, index)


class _SidebarTree(QTreeWidget):
    """Tree with clean chevron indicators instead of boxed default arrows."""

    def drawBranches(self, painter, rect, index) -> None:
        if not self.model().hasChildren(index):
            return

        depth = 0
        parent = index.parent()
        while parent.isValid():
            depth += 1
            parent = parent.parent()

        indent = self.indentation()
        cx = depth * indent + indent / 2.0
        cy = rect.center().y()
        expanded = self.isExpanded(index)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(theme_manager().palette.muted), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        path = QPainterPath()
        if expanded:
            path.moveTo(cx - 3.2, cy - 1.6)
            path.lineTo(cx, cy + 1.6)
            path.lineTo(cx + 3.2, cy - 1.6)
        else:
            path.moveTo(cx - 1.6, cy - 3.2)
            path.lineTo(cx + 1.6, cy)
            path.lineTo(cx - 1.6, cy + 3.2)
        painter.drawPath(path)
        painter.restore()


class Sidebar(GlassSurface):
    """Compact navigation tree emitting high-level selection events."""

    library_selected = pyqtSignal(int)
    tag_selected = pyqtSignal(int)
    vehicle_selected = pyqtSignal(int)
    section_selected = pyqtSignal(str)   # "all" | "map" | "untagged" | "missing"

    add_library_requested = pyqtSignal()
    manage_tags_requested = pyqtSignal()
    add_vehicle_requested = pyqtSignal()
    edit_vehicle_requested = pyqtSignal(int)
    delete_vehicle_requested = pyqtSignal(int)
    rescan_library_requested = pyqtSignal(int)
    open_library_requested = pyqtSignal(int)
    relocate_library_requested = pyqtSignal(int)
    remove_library_requested = pyqtSignal(int)

    def __init__(self, catalog: Catalog, parent: Optional[QWidget] = None):
        super().__init__(role="sidebar", parent=parent)
        self.catalog = catalog
        self.setObjectName("Sidebar")
        self.setMinimumWidth(210)
        self.setMaximumWidth(340)
        self._palette = theme_manager().palette
        self._search_text = ""
        self._collapsed_categories: set[int] = set()
        self._rebuilding = False
        self._selected_payload: Optional[tuple] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 9, 10, 10)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(2, 1, 0, 1)
        header.setSpacing(2)
        header.addStretch(1)

        self.add_library_btn = QPushButton()
        self.add_library_btn.setObjectName("PanelIconButton")
        self.add_library_btn.setIconSize(QSize(14, 14))
        self.add_library_btn.setFixedSize(26, 26)
        self.add_library_btn.setToolTip("Добавить папку в библиотеку")
        self.add_library_btn.setAccessibleName("Добавить папку в библиотеку")
        self.add_library_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_library_btn.clicked.connect(self.add_library_requested.emit)
        header.addWidget(self.add_library_btn)

        self.manage_btn = QPushButton()
        self.manage_btn.setObjectName("PanelIconButton")
        self.manage_btn.setIconSize(QSize(14, 14))
        self.manage_btn.setFixedSize(26, 26)
        self.manage_btn.setToolTip("Менеджер тегов")
        self.manage_btn.setAccessibleName("Менеджер тегов")
        self.manage_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.manage_btn.clicked.connect(self.manage_tags_requested.emit)
        header.addWidget(self.manage_btn)

        self.add_vehicle_btn = QPushButton("+")
        self.add_vehicle_btn.setObjectName("PanelIconButton")
        self.add_vehicle_btn.setFixedSize(26, 26)
        self.add_vehicle_btn.setToolTip("Новая карточка техники")
        self.add_vehicle_btn.setAccessibleName("Новая карточка техники")
        self.add_vehicle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_vehicle_btn.clicked.connect(self.add_vehicle_requested.emit)
        header.addWidget(self.add_vehicle_btn)
        root.addLayout(header)

        self.search = QLineEdit()
        self.search.setObjectName("SidebarSearch")
        self.search.setPlaceholderText("Папки, теги и техника")
        self.search.setToolTip("Быстрый фильтр библиотек, тегов и карточек техники")
        self.search.setAccessibleName("Поиск по папкам, тегам и технике")
        self.search.setFixedHeight(28)
        self._search_action = self.search.addAction(
            icons.search_icon(theme_manager().palette.muted),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self._clear_search_action = self.search.addAction(
            icons.clear_icon(theme_manager().palette.muted),
            QLineEdit.ActionPosition.TrailingPosition,
        )
        self._clear_search_action.setToolTip("Очистить поиск")
        self._clear_search_action.setVisible(False)
        self._clear_search_action.triggered.connect(self.search.clear)
        self.search.textChanged.connect(self._on_search_changed)
        self.search.returnPressed.connect(self._apply_search)
        self.search.installEventFilter(self)
        root.addWidget(self.search)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._apply_search)

        self.tree = _SidebarTree()
        self.tree.setObjectName("SidebarTree")
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.setIndentation(10)
        self.tree.setIconSize(QSize(14, 14))
        self.tree.setUniformRowHeights(True)
        self.tree.setExpandsOnDoubleClick(True)
        self.tree.setMouseTracking(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.tree.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree_header = self.tree.header()
        tree_header.setStretchLastSection(False)
        tree_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # A fixed, narrow counter column keeps names readable in the compact
        # sidebar instead of letting resize-to-contents eat their width.
        tree_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(1, 38)
        self.tree.setItemDelegate(_SidebarItemDelegate(self.tree))
        self.tree.itemSelectionChanged.connect(self._on_selection)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        self.tree.itemCollapsed.connect(self._on_item_collapsed)
        root.addWidget(self.tree, 1)

        self._refresh_button_icons()
        theme_manager().changed.connect(self._on_palette_changed)

        self.reload()

    def _refresh_button_icons(self) -> None:
        pal = theme_manager().palette
        self.add_library_btn.setIcon(icons.folder_plus_icon(pal.accent))
        self.manage_btn.setIcon(icons.tag_icon(pal.muted))
        self._search_action.setIcon(icons.search_icon(pal.muted))
        self._clear_search_action.setIcon(icons.clear_icon(pal.muted))

    def _on_palette_changed(self, _config: ThemeConfig, _palette: ThemePalette) -> None:
        if _palette is self._palette:
            # Same palette object: only a repaint is needed.
            self.tree.viewport().update()
            return
        self._palette = _palette
        self._refresh_button_icons()
        self.reload(keep_selection=True)
        self.tree.viewport().update()

    # -- search ------------------------------------------------------------
    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt naming)
        if (
            obj is self.search
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Escape
        ):
            self.search.clear()
            self._apply_search()
            return True
        return super().eventFilter(obj, event)

    def _on_search_changed(self, text: str) -> None:
        self._clear_search_action.setVisible(bool(text))
        self._search_timer.start()

    def _apply_search(self) -> None:
        needle = self.search.text().strip()
        if needle == self._search_text:
            return
        self._search_text = needle
        self.reload(keep_selection=True)

    # -- data --------------------------------------------------------------
    def reload(self, keep_selection: bool = False) -> None:
        prev = self._selected_payload if keep_selection else None
        if not keep_selection:
            self._selected_payload = None

        pal = theme_manager().palette
        needle = self._search_text.casefold()
        searching = bool(needle)
        counts = self.catalog.navigation_counts()
        collapsed = set(self._collapsed_categories)
        category_items: list[tuple[int, QTreeWidgetItem]] = []

        self._rebuilding = True
        self.tree.setUpdatesEnabled(False)
        try:
            self.tree.clear()

            # Quick sections stay stable and are always available, even while
            # the library/tag filter is active.
            for key, label, icon, tip in (
                (
                    "all",
                    "Все фотографии",
                    icons.photos_icon(pal.muted),
                    "Все фотографии в каталоге",
                ),
                (
                    "map",
                    "Карта",
                    icons.map_icon(pal.muted),
                    "Все фотографии с координатами на карте",
                ),
                (
                    "untagged",
                    "Без тегов",
                    icons.untagged_icon(pal.muted),
                    "Фотографии без тегов",
                ),
                (
                    "missing",
                    "Отсутствующие",
                    icons.missing_icon(
                        pal.amber if counts.get("missing") else pal.muted
                    ),
                    "Файлы, которых нет на диске",
                ),
            ):
                self._item(
                    self.tree,
                    label,
                    icon=icon,
                    payload=(KIND_SECTION, key),
                    count=counts.get(key, 0),
                    tooltip=tip,
                )

            # Libraries (filtered by name or path).
            libraries = self.catalog.list_libraries()
            visible_libraries = [
                lib
                for lib in libraries
                if not needle
                or needle in lib.name.casefold()
                or needle in lib.path.casefold()
            ]
            if visible_libraries:
                lib_root = self._section_item("Библиотеки", len(visible_libraries))
                for lib in visible_libraries:
                    available = lib.is_available
                    item = self._item(
                        lib_root,
                        lib.name,
                        icon=icons.folder_icon(
                            pal.muted if available else pal.danger
                        ),
                        payload=(KIND_LIBRARY, lib.id),
                        count=lib.photo_count,
                        tooltip=(
                            f"{lib.path}\n{lib.photo_count} фото"
                            if available
                            else f"Папка недоступна:\n{lib.path}"
                        ),
                    )
                    if not available:
                        item.setForeground(0, QColor(pal.danger))

            # Tags: hide empty categories (they belong to the tag manager, not
            # to daily navigation) and keep only nodes matching the search.
            tag_groups: list[tuple[object, list, int]] = []
            for category in self.catalog.list_categories():
                tags = self.catalog.list_tags(category.id)
                if not tags:
                    continue
                category_matches = bool(
                    needle and needle in category.name.casefold()
                )
                visible_tags = [
                    tag
                    for tag in tags
                    if not needle
                    or category_matches
                    or needle in tag.name.casefold()
                ]
                if not visible_tags:
                    continue
                tag_groups.append((category, visible_tags, len(tags)))

            if tag_groups:
                total_visible = sum(len(tags) for _, tags, _ in tag_groups)
                tag_root = self._section_item("Теги", total_visible)
                for category, tags, total_tags in tag_groups:
                    cat_item = self._category_item(
                        category, tag_root, len(tags), total_tags
                    )
                    category_items.append((category.id, cat_item))
                    for tag in tags:
                        self._item(
                            cat_item,
                            tag.name,
                            payload=(KIND_TAG, tag.id),
                            count=tag.photo_count,
                            tooltip=f"{category.name} · {tag.photo_count} фото",
                        )
            elif not searching:
                tag_root = self._section_item("Теги", 0)
                self._hint_item(
                    tag_root,
                    "Нет тегов",
                    "Создайте первый тег в менеджере тегов",
                )

            # Vehicles: one section grouped by depot (or city for depot-less
            # cards). Search also covers historic fleet numbers and group names.
            vehicles = self.catalog.list_vehicles(text=needle or None)
            if vehicles:
                vehicle_root = self._section_item("Техника", len(vehicles))
                vehicle_root.setData(
                    0, Qt.ItemDataRole.UserRole, (KIND_VEHICLES_ROOT, 0)
                )
                groups: dict[str, list] = {}
                for vehicle in vehicles:
                    key = vehicle.depot_name or vehicle.city or "Без парка"
                    groups.setdefault(key, []).append(vehicle)
                for key in sorted(groups):
                    group_item = self._item(vehicle_root, key)
                    group_item.setFlags(
                        group_item.flags() & ~Qt.ItemFlag.ItemIsSelectable
                    )
                    group_item.setForeground(0, QColor(pal.text_secondary))
                    for vehicle in groups[key]:
                        label = f"№ {vehicle.fleet_number}"
                        if vehicle.model_name:
                            label += f" · {vehicle.model_name}"
                        self._item(
                            group_item,
                            label,
                            payload=(KIND_VEHICLE, vehicle.id),
                            count=vehicle.photo_count,
                            tooltip=f"{key} · {vehicle.photo_count} фото",
                        )
            elif not searching:
                vehicle_root = self._section_item("Техника", 0)
                vehicle_root.setData(
                    0, Qt.ItemDataRole.UserRole, (KIND_VEHICLES_ROOT, 0)
                )
                self._hint_item(
                    vehicle_root,
                    "Нет карточек",
                    "ПКМ → «Новая карточка…» или привяжите технику к фото",
                )

            if searching and not visible_libraries and not tag_groups and not vehicles:
                self._hint_item(
                    self.tree,
                    "Ничего не найдено",
                    "Измените запрос или очистите поиск",
                )

            self.tree.expandAll()
            if not searching:
                for category_id, item in category_items:
                    if category_id in collapsed:
                        self.tree.collapseItem(item)
            self.tree.setColumnWidth(1, 38)
        finally:
            self.tree.setUpdatesEnabled(True)
            self._rebuilding = False

        if prev is not None:
            self._restore_selection(prev, emit=False)

    def _item(
        self,
        parent,
        label: str,
        *,
        icon=None,
        payload=None,
        count: Optional[int | str] = None,
        tooltip: Optional[str] = None,
    ) -> QTreeWidgetItem:
        pal = theme_manager().palette
        item = QTreeWidgetItem(parent, [label, "" if count is None else str(count)])
        if icon is not None and not icon.isNull():
            item.setIcon(0, icon)
        if payload is not None:
            item.setData(0, Qt.ItemDataRole.UserRole, payload)
        if count is not None:
            item.setTextAlignment(
                1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            count_font = QFont(self.font())
            count_font.setPixelSize(11)
            item.setFont(1, count_font)
            item.setForeground(1, QColor(pal.muted))
        if tooltip:
            item.setToolTip(0, tooltip)
            item.setToolTip(1, tooltip)
        return item

    def _section_item(
        self, label: str, count: Optional[int] = None
    ) -> QTreeWidgetItem:
        pal = theme_manager().palette
        item = QTreeWidgetItem(
            self.tree, [label, "" if count is None else str(count)]
        )
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        item.setData(0, SECTION_ROLE, True)
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.3)
        item.setFont(0, font)
        item.setForeground(0, QColor(pal.muted))
        item.setToolTip(0, label)
        if count is not None:
            item.setTextAlignment(
                1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            count_font = QFont(self.font())
            count_font.setPixelSize(10)
            item.setFont(1, count_font)
            item.setForeground(1, QColor(pal.muted))
        return item

    def _category_item(
        self,
        category,
        parent: QTreeWidgetItem,
        visible_count: int,
        total_count: int,
    ) -> QTreeWidgetItem:
        pal = theme_manager().palette
        item = QTreeWidgetItem(parent, [category.name, str(visible_count)])
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        item.setData(0, CATEGORY_ROLE, category.id)
        item.setIcon(0, icons.dot_icon(category.color))
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        item.setFont(0, font)
        item.setForeground(0, QColor(pal.text_secondary))
        item.setToolTip(
            0,
            f"{category.name} · {total_count} тегов",
        )
        item.setTextAlignment(
            1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        count_font = QFont(self.font())
        count_font.setPixelSize(10)
        item.setFont(1, count_font)
        item.setForeground(1, QColor(pal.muted))
        return item

    def _hint_item(
        self, parent, text: str, tooltip: Optional[str] = None
    ) -> QTreeWidgetItem:
        pal = theme_manager().palette
        item = QTreeWidgetItem(parent, [text, ""])
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setItalic(True)
        item.setFont(0, font)
        item.setForeground(0, QColor(pal.muted))
        if tooltip:
            item.setToolTip(0, tooltip)
        return item

    # -- selection ---------------------------------------------------------
    def _on_selection(self) -> None:
        payload = self._current_payload()
        if not payload:
            return
        self._selected_payload = payload
        kind, value = payload
        if kind == KIND_LIBRARY:
            self.library_selected.emit(int(value))
        elif kind == KIND_TAG:
            self.tag_selected.emit(int(value))
        elif kind == KIND_VEHICLE:
            self.vehicle_selected.emit(int(value))
        elif kind == KIND_SECTION:
            self.section_selected.emit(str(value))

    def _current_payload(self):
        item = self.tree.currentItem()
        if item is None:
            return None
        return item.data(0, Qt.ItemDataRole.UserRole)

    def _restore_selection(self, payload, emit: bool = True) -> None:
        kind, value = payload
        for item in _iter_items(self.tree):
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == kind and str(data[1]) == str(value):
                if emit:
                    self.tree.setCurrentItem(item)
                    self.tree.scrollToItem(item)
                else:
                    previous = self.tree.blockSignals(True)
                    try:
                        self.tree.setCurrentItem(item)
                        self.tree.scrollToItem(item)
                    finally:
                        self.tree.blockSignals(previous)
                return

    def select_section(self, key: str) -> None:
        self._restore_selection((KIND_SECTION, key))

    # -- expand / collapse -------------------------------------------------
    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        if self._rebuilding:
            return
        category_id = item.data(0, CATEGORY_ROLE)
        if category_id is not None:
            self._collapsed_categories.discard(int(category_id))

    def _on_item_collapsed(self, item: QTreeWidgetItem) -> None:
        if self._rebuilding:
            return
        category_id = item.data(0, CATEGORY_ROLE)
        if category_id is not None:
            self._collapsed_categories.add(int(category_id))

    # -- context menu ------------------------------------------------------
    def _on_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        if data[0] == KIND_VEHICLES_ROOT:
            menu = QMenu(self)
            add_card = QAction("Новая карточка…", menu)
            add_card.triggered.connect(self.add_vehicle_requested.emit)
            menu.addAction(add_card)
            menu.exec(self.tree.mapToGlobal(pos))
            return
        if data[0] == KIND_VEHICLE:
            vehicle_id = int(data[1])
            menu = QMenu(self)
            edit_card = QAction("Открыть карточку…", menu)
            edit_card.triggered.connect(
                lambda: self.edit_vehicle_requested.emit(vehicle_id)
            )
            delete_card = QAction("Удалить карточку…", menu)
            delete_card.triggered.connect(
                lambda: self.delete_vehicle_requested.emit(vehicle_id)
            )
            menu.addAction(edit_card)
            menu.addSeparator()
            menu.addAction(delete_card)
            menu.exec(self.tree.mapToGlobal(pos))
            return
        if data[0] != KIND_LIBRARY:
            return
        library_id = int(data[1])

        menu = QMenu(self)
        rescan = QAction("Пересканировать", menu)
        rescan.triggered.connect(lambda: self.rescan_library_requested.emit(library_id))
        open_dir = QAction("Открыть папку", menu)
        open_dir.triggered.connect(lambda: self.open_library_requested.emit(library_id))
        relocate = QAction("Указать новую папку…", menu)
        relocate.triggered.connect(
            lambda: self.relocate_library_requested.emit(library_id)
        )
        remove = QAction("Убрать из библиотеки", menu)
        remove.triggered.connect(lambda: self.remove_library_requested.emit(library_id))
        menu.addAction(rescan)
        menu.addAction(open_dir)
        menu.addAction(relocate)
        menu.addSeparator()
        menu.addAction(remove)
        menu.exec(self.tree.mapToGlobal(pos))


def _iter_items(tree: QTreeWidget):
    stack = [tree.invisibleRootItem().child(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        yield item
        for i in range(item.childCount()):
            stack.append(item.child(i))
