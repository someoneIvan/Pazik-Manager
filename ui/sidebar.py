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
HINT_ROLE = Qt.ItemDataRole.UserRole + 3


class _SidebarItemDelegate(QStyledItemDelegate):
    """Flat, compact selection treatment for the navigation tree.

    A restrained neutral row with a slim marker keeps navigation legible.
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
                        bg = QColor(palette.control_hover)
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
                        painter.setBrush(QColor(palette.text_secondary))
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

    add_vehicle_requested = pyqtSignal()
    edit_vehicle_requested = pyqtSignal(int)
    delete_vehicle_requested = pyqtSignal(int)
    set_vehicle_wanted_requested = pyqtSignal(int, bool)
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
        self._vehicle_items: dict[int, QTreeWidgetItem] = {}
        self._tag_items: dict[int, QTreeWidgetItem] = {}
        self._category_items: dict[int, QTreeWidgetItem] = {}
        self._vehicle_groups: dict[str, QTreeWidgetItem] = {}
        self._quick_items: dict[str, QTreeWidgetItem] = {}
        self._tag_root: Optional[QTreeWidgetItem] = None
        self._vehicle_root: Optional[QTreeWidgetItem] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)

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

        self._rebuilding = True
        self._vehicle_items.clear()
        self._tag_items.clear()
        self._category_items.clear()
        self._vehicle_groups.clear()
        self._quick_items.clear()
        self._tag_root = None
        self._vehicle_root = None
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
                    "wishlist",
                    "Хочу снять",
                    icons.target_icon(
                        pal.accent if counts.get("wishlist") else pal.muted
                    ),
                    "Транспорт, который хочется сфотографировать",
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
                self._quick_items[key] = self._item(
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
                self._tag_root = tag_root
                for category, tags, total_tags in tag_groups:
                    cat_item = self._category_item(
                        category, tag_root, len(tags), total_tags
                    )
                    self._category_items[category.id] = cat_item
                    for tag in tags:
                        self._tag_items[tag.id] = self._item(
                            cat_item,
                            tag.name,
                            payload=(KIND_TAG, tag.id),
                            count=tag.photo_count,
                            tooltip=f"{category.name} · {tag.photo_count} фото",
                        )
            elif not searching:
                tag_root = self._section_item("Теги", 0)
                self._tag_root = tag_root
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
                self._vehicle_root = vehicle_root
                vehicle_root.setData(
                    0, Qt.ItemDataRole.UserRole, (KIND_VEHICLES_ROOT, 0)
                )
                groups: dict[str, list] = {}
                for vehicle in vehicles:
                    key = vehicle.depot_name or vehicle.city or "Без парка"
                    groups.setdefault(key, []).append(vehicle)
                for key in sorted(groups):
                    group_item = self._item(vehicle_root, key)
                    self._vehicle_groups[key] = group_item
                    group_item.setFlags(
                        group_item.flags() & ~Qt.ItemFlag.ItemIsSelectable
                    )
                    group_item.setForeground(0, QColor(pal.text_secondary))
                    for vehicle in groups[key]:
                        label = f"№ {vehicle.fleet_number}"
                        if vehicle.model_name:
                            label += f" · {vehicle.model_name}"
                        item = self._item(
                            group_item,
                            label,
                            payload=(KIND_VEHICLE, vehicle.id),
                            count=vehicle.photo_count,
                            tooltip=self._vehicle_tooltip(vehicle, key),
                        )
                        self._vehicle_items[vehicle.id] = item
            elif not searching:
                vehicle_root = self._section_item("Техника", 0)
                self._vehicle_root = vehicle_root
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
                for category_id, item in self._category_items.items():
                    if category_id in collapsed:
                        self.tree.collapseItem(item)
            self.tree.setColumnWidth(1, 38)
        finally:
            self.tree.setUpdatesEnabled(True)
            self._rebuilding = False

        if prev is not None:
            self._restore_selection(prev, emit=False)

    def update_vehicle_counts(self, vehicle_ids) -> set[int]:
        ids = set(vehicle_ids)
        counts = self.catalog.vehicle_photo_counts(ids)
        for vehicle_id, count in counts.items():
            item = self._vehicle_items.get(vehicle_id)
            if item is None:
                continue
            item.setText(1, str(count))
            parent = item.parent()
            group = parent.text(0) if parent is not None else ""
            vehicle = self.catalog.get_vehicle(vehicle_id)
            tooltip = self._vehicle_tooltip(vehicle, group)
            item.setToolTip(0, tooltip)
            item.setToolTip(1, tooltip)
        return ids - self._vehicle_items.keys()

    def update_wishlist_count(self) -> None:
        """Refresh the pending-goals counter after photo links or card edits."""
        item = self._quick_items.get("wishlist")
        if item is None:
            return
        counts = self.catalog.wishlist_counts()
        pending = counts.get("pending", 0)
        item.setText(1, str(pending))
        pal = theme_manager().palette
        item.setIcon(
            0, icons.target_icon(pal.accent if pending else pal.muted)
        )

    @staticmethod
    def _vehicle_tooltip(vehicle, group: str) -> str:
        tooltip = f"{group} · {vehicle.photo_count} фото"
        if vehicle.is_wanted:
            tooltip += (
                " · снято"
                if vehicle.is_photographed
                else " · хочу сфотографировать"
            )
        return tooltip

    def update_tag_counts(self, tag_ids) -> None:
        counts, untagged = self.catalog.tag_change_counts(tag_ids)
        for tag_id, count in counts.items():
            item = self._tag_items.get(tag_id)
            if item is None:
                continue
            item.setText(1, str(count))
            parent = item.parent()
            category = parent.text(0) if parent is not None else ""
            tooltip = f"{category} · {count} фото"
            item.setToolTip(0, tooltip)
            item.setToolTip(1, tooltip)
        untagged_item = self._quick_items.get("untagged")
        if untagged_item is not None:
            untagged_item.setText(1, str(untagged))

    def upsert_tag(self, tag) -> None:
        needle = self._search_text.casefold()
        category = next(
            (c for c in self.catalog.list_categories() if c.id == tag.category_id),
            None,
        )
        if category is None:
            return
        if (
            needle
            and needle not in tag.name.casefold()
            and needle not in category.name.casefold()
        ):
            return

        previous = self.tree.blockSignals(True)
        self.tree.setUpdatesEnabled(False)
        self._rebuilding = True
        try:
            root = self._ensure_tag_root()
            category_item = self._category_items.get(category.id)
            if category_item is None:
                category_item = self._category_item(category, root, 0, 0)
                self._category_items[category.id] = category_item
                self._sort_categories(root)
            item = self._tag_items.get(tag.id)
            if item is None:
                item = self._item(
                    category_item,
                    tag.name,
                    payload=(KIND_TAG, tag.id),
                    count=tag.photo_count,
                )
            elif item.parent() is not category_item:
                old_parent = item.parent()
                if old_parent is not None:
                    old_parent.removeChild(item)
                category_item.addChild(item)
            item.setText(0, tag.name)
            item.setData(0, Qt.ItemDataRole.UserRole, (KIND_TAG, tag.id))
            item.setText(1, str(tag.photo_count))
            item.setTextAlignment(
                1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self._tag_items[tag.id] = item
            self._sort_child_text(category_item, item)
            self._refresh_tag_structure()
            self.tree.expandItem(root)
            category_item.setExpanded(category.id not in self._collapsed_categories)
        finally:
            self._rebuilding = False
            self.tree.setUpdatesEnabled(True)
            self.tree.blockSignals(previous)

    def remove_tag(self, tag) -> None:
        previous = self.tree.blockSignals(True)
        self.tree.setUpdatesEnabled(False)
        self._rebuilding = True
        try:
            item = self._tag_items.pop(tag.id, None)
            if item is not None:
                parent = item.parent()
                if parent is not None:
                    parent.removeChild(item)
            self._refresh_tag_structure()
            self.update_tag_counts(())
        finally:
            self._rebuilding = False
            self.tree.setUpdatesEnabled(True)
            self.tree.blockSignals(previous)

    def upsert_vehicle(self, vehicle) -> None:
        if self._search_text:
            matches = {
                v.id for v in self.catalog.list_vehicles(text=self._search_text)
            }
            if vehicle.id not in matches:
                return

        previous = self.tree.blockSignals(True)
        self.tree.setUpdatesEnabled(False)
        self._rebuilding = True
        try:
            root = self._ensure_vehicle_root()
            key = vehicle.depot_name or vehicle.city or "Без парка"
            group = self._vehicle_groups.get(key)
            if group is None:
                group = self._item(root, key)
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                group.setForeground(0, QColor(theme_manager().palette.text_secondary))
                self._vehicle_groups[key] = group
                self._sort_child_text(root, group)

            item = self._vehicle_items.get(vehicle.id)
            if item is None:
                item = self._item(
                    group,
                    "",
                    payload=(KIND_VEHICLE, vehicle.id),
                    count=vehicle.photo_count,
                )
            elif item.parent() is not group:
                old_parent = item.parent()
                if old_parent is not None:
                    old_parent.removeChild(item)
                group.addChild(item)
            label = f"№ {vehicle.fleet_number}"
            if vehicle.model_name:
                label += f" · {vehicle.model_name}"
            item.setText(0, label)
            item.setData(0, Qt.ItemDataRole.UserRole, (KIND_VEHICLE, vehicle.id))
            item.setText(1, str(vehicle.photo_count))
            item.setTextAlignment(
                1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            tooltip = self._vehicle_tooltip(vehicle, key)
            item.setToolTip(0, tooltip)
            item.setToolTip(1, tooltip)
            self._vehicle_items[vehicle.id] = item
            self._sort_child_text(group, item)
            self._refresh_vehicle_structure()
            self.tree.expandItem(root)
            self.tree.expandItem(group)
        finally:
            self._rebuilding = False
            self.tree.setUpdatesEnabled(True)
            self.tree.blockSignals(previous)

    def _ensure_tag_root(self) -> QTreeWidgetItem:
        if self._tag_root is None:
            self._tag_root = self._section_item("Теги", 0)
            if self._vehicle_root is not None:
                index = self.tree.indexOfTopLevelItem(self._vehicle_root)
                item = self.tree.takeTopLevelItem(
                    self.tree.indexOfTopLevelItem(self._tag_root)
                )
                self.tree.insertTopLevelItem(index, item)
        self._remove_hint_items(self._tag_root)
        return self._tag_root

    def _ensure_vehicle_root(self) -> QTreeWidgetItem:
        if self._vehicle_root is None:
            self._vehicle_root = self._section_item("Техника", 0)
            self._vehicle_root.setData(
                0, Qt.ItemDataRole.UserRole, (KIND_VEHICLES_ROOT, 0)
            )
        self._remove_hint_items(self._vehicle_root)
        return self._vehicle_root

    def _refresh_tag_structure(self) -> None:
        categories = {c.id: c for c in self.catalog.list_categories()}
        for category_id, item in list(self._category_items.items()):
            children = [
                item.child(i)
                for i in range(item.childCount())
                if item.child(i).data(0, CATEGORY_ROLE) is None
                and item.child(i).data(0, Qt.ItemDataRole.UserRole) is not None
            ]
            if not children:
                self._category_items.pop(category_id, None)
                self._collapsed_categories.discard(category_id)
                parent = item.parent()
                if parent is not None:
                    parent.removeChild(item)
                continue
            category = categories.get(category_id)
            total = (
                len(self.catalog.list_tags(category_id))
                if self._search_text
                else len(children)
            )
            item.setText(1, str(len(children)))
            if category is not None:
                item.setToolTip(0, f"{category.name} · {total} тегов")
        if self._tag_root is not None:
            self._tag_root.setText(1, str(len(self._tag_items)))
            if not self._tag_items and not self._search_text:
                self._remove_hint_items(self._tag_root)
                self._hint_item(
                    self._tag_root,
                    "Нет тегов",
                    "Создайте первый тег в менеджере тегов",
                )

    def _refresh_vehicle_structure(self) -> None:
        for key, group in list(self._vehicle_groups.items()):
            if group.childCount():
                continue
            self._vehicle_groups.pop(key, None)
            parent = group.parent()
            if parent is not None:
                parent.removeChild(group)
        if self._vehicle_root is not None:
            self._vehicle_root.setText(1, str(len(self._vehicle_items)))
            if not self._vehicle_items and not self._search_text:
                self._remove_hint_items(self._vehicle_root)
                self._hint_item(
                    self._vehicle_root,
                    "Нет карточек",
                    "ПКМ → «Новая карточка…» или привяжите технику к фото",
                )

    def _sort_categories(self, root: QTreeWidgetItem) -> None:
        order = {
            category.id: index
            for index, category in enumerate(self.catalog.list_categories())
        }
        items = [
            self._category_items[key]
            for key in sorted(order)
            if key in self._category_items
        ]
        for index, item in enumerate(items):
            root.removeChild(item)
            root.insertChild(index, item)

    @staticmethod
    def _sort_child_text(parent: QTreeWidgetItem, item: QTreeWidgetItem) -> None:
        parent.removeChild(item)
        index = parent.childCount()
        for i in range(parent.childCount()):
            if item.text(0).casefold() < parent.child(i).text(0).casefold():
                index = i
                break
        parent.insertChild(index, item)

    @staticmethod
    def _remove_hint_items(parent: QTreeWidgetItem) -> None:
        for i in range(parent.childCount() - 1, -1, -1):
            item = parent.child(i)
            if item.data(0, HINT_ROLE):
                parent.removeChild(item)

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
            count_font.setPixelSize(12)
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
        font.setPixelSize(13)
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
            count_font.setPixelSize(12)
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
        font.setPixelSize(14)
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
        count_font.setPixelSize(11)
        item.setFont(1, count_font)
        item.setForeground(1, QColor(pal.muted))
        return item

    def _hint_item(
        self, parent, text: str, tooltip: Optional[str] = None
    ) -> QTreeWidgetItem:
        pal = theme_manager().palette
        item = QTreeWidgetItem(parent, [text, ""])
        item.setData(0, HINT_ROLE, True)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        font = QFont(self.font())
        font.setPixelSize(12)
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

    def select_vehicle(self, vehicle_id: int) -> bool:
        """Select a vehicle card in the tree, clearing a hiding search first."""
        if self._search_text:
            visible_ids = {
                vehicle.id
                for vehicle in self.catalog.list_vehicles(text=self._search_text)
            }
            if vehicle_id not in visible_ids:
                self.search.blockSignals(True)
                self.search.clear()
                self.search.blockSignals(False)
                self._clear_search_action.setVisible(False)
                self._search_text = ""
                self.reload()
        item = self._vehicle_items.get(vehicle_id)
        if item is None:
            return False
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        return True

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
            vehicle = self.catalog.get_vehicle(vehicle_id)
            menu = QMenu(self)
            edit_card = QAction("Открыть карточку…", menu)
            edit_card.triggered.connect(
                lambda: self.edit_vehicle_requested.emit(vehicle_id)
            )
            wanted = QAction(
                "Убрать из списка желаемого"
                if vehicle.is_wanted
                else "Хочу сфотографировать",
                menu,
            )
            wanted.triggered.connect(
                lambda: self.set_vehicle_wanted_requested.emit(
                    vehicle_id, not vehicle.is_wanted
                )
            )
            delete_card = QAction("Удалить карточку…", menu)
            delete_card.triggered.connect(
                lambda: self.delete_vehicle_requested.emit(vehicle_id)
            )
            menu.addAction(edit_card)
            menu.addAction(wanted)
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
