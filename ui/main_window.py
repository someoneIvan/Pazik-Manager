"""Main application window.

Layout:

    ┌──────────┬───────────────────────────────┬──────────────┐
    │ sidebar  │  search bar & tools (top)     │  filters     │
    │ (libs,   │  gallery of thumbnails        │  photo info  │
    │  tags)   │                               │              │
    └──────────┴───────────────────────────────┴──────────────┘

The window owns the main-thread :class:`Catalog`; scans run on a
:class:`~ui.workers.ScanWorker` thread with its own connection.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QEvent, QSettings, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QDesktopServices,
    QKeySequence,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from core import editors, thumbnail
from core.catalog import Catalog, PhotoQuery
from core.models import Photo
from core.tile_providers import YANDEX_API_TERMS_URL, YANDEX_TERMS_URL

from . import icons
from .filters import FilterPanel
from .gallery import (
    ACTION_ASSIGN_VEHICLES,
    ACTION_COPY_PATH,
    ACTION_DELETE,
    ACTION_EXPLORER,
    ACTION_OPEN,
    Gallery,
)
from .glass import FadeTransition, GlassSurface, apply_win11_window_chrome
from .map_view import MapView
from .photo_info import PhotoInfo
from .settings_dialog import SettingsDialog
from .sidebar import Sidebar
from .tag_editor import TagManagerDialog
from .vehicle_editor import (
    DepotManagerDialog,
    VehicleAssignDialog,
    VehicleCardDialog,
    vehicle_label,
)
from .theme import (
    IconProvider,
    RADIUS_CARD,
    ThemeConfig,
    ThemePalette,
    app_icon,
    theme_manager,
)
from .viewer import ImageViewer
from .wishlist_view import WishlistView
from .workers import ScanWorker, WingetInstallWorker

log = logging.getLogger(__name__)

_ZOOM_DEFAULT = 200


def about_html() -> str:
    """About-box text, including the Yandex Maps terms link required by p. 4.1.3.2."""
    return (
        "<b>Pazik Manager</b><br>"
        "Каталогизация и поиск фотографий для транспортных фотографов.<br><br>"
        "Карты: © Яндекс (Tiles API) / © OpenStreetMap contributors.<br>"
        f'<a href="{YANDEX_TERMS_URL}">'
        "Условия использования сервиса Яндекс.Карты</a><br>"
        f'<a href="{YANDEX_API_TERMS_URL}">'
        "Условия использования API Яндекс Карт</a><br>"
        "Версия 0.1.0 · MVP"
    )


class MainWindow(QMainWindow):
    def __init__(self, catalog: Optional[Catalog] = None):
        super().__init__()
        self.catalog = catalog or Catalog()
        self.icons = IconProvider(self)
        self.settings = QSettings("Pazik", "PazikManager")

        self.setWindowTitle("Pazik Manager")
        self.resize(1360, 860)
        self.setObjectName("RootView")
        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        # Filter/selection state
        self._library_id: Optional[int] = None
        self._tag_id: Optional[int] = None
        self._vehicle_id: Optional[int] = None
        self._section: str = "all"
        self._search_text: str = ""
        self._photos: list[Photo] = []
        self._photos_by_id: dict[int, Photo] = {}

        self._scan_queue: list[tuple[int, bool, Optional[list[str]]]] = []
        self._active_worker: Optional[ScanWorker] = None
        self._closing = False
        self._was_maximized = False
        self._viewers: set[ImageViewer] = set()
        self._palette = theme_manager().palette

        # Debounce query refreshes triggered by typing / filter changes.
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(180)
        self._refresh_timer.timeout.connect(self._refresh_gallery)

        self._build_ui()
        self._build_menu()
        self._build_shortcuts()
        self._apply_theme()

        theme_manager().changed.connect(self._on_theme_changed)

        # Initial data load
        self.sidebar.reload()
        self._reload_camera_models()
        self.sidebar.select_section("all")
        self._refresh_gallery()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.sidebar = Sidebar(self.catalog)
        self.sidebar.library_selected.connect(self._on_library_selected)
        self.sidebar.tag_selected.connect(self._on_tag_selected)
        self.sidebar.vehicle_selected.connect(self._on_vehicle_selected)
        self.sidebar.section_selected.connect(self._on_section_selected)
        self.sidebar.add_vehicle_requested.connect(self.add_vehicle_card)
        self.sidebar.edit_vehicle_requested.connect(self.edit_vehicle_card)
        self.sidebar.delete_vehicle_requested.connect(self.delete_vehicle_card)
        self.sidebar.set_vehicle_wanted_requested.connect(
            self._set_vehicle_wanted
        )
        self.sidebar.rescan_library_requested.connect(self.rescan_library)
        self.sidebar.open_library_requested.connect(self.open_library)
        self.sidebar.relocate_library_requested.connect(self.relocate_library)
        self.sidebar.remove_library_requested.connect(self.remove_library)

        # --- floating top toolbar ----------------------------------------
        self.top_bar = GlassSurface(role="topbar")
        self.top_bar.setObjectName("TopBar")
        self.top_bar.set_corner_radius(RADIUS_CARD)
        top_h = QHBoxLayout(self.top_bar)
        top_h.setContentsMargins(14, 8, 14, 8)
        top_h.setSpacing(9)

        self.search = QLineEdit()
        self.search.setObjectName("SearchField")
        self.search.setPlaceholderText("Поиск по имени, тегу, камере…")
        self.search.setToolTip("Поиск по всей библиотеке (Ctrl+F)")
        self.search.setMinimumWidth(160)
        self._search_icon_action = self.search.addAction(
            icons.search_icon(), QLineEdit.ActionPosition.LeadingPosition
        )
        # A themed trailing action replaces Qt's native clear button, whose
        # icon is drawn in a fixed dark colour and vanishes on dark inputs.
        self._clear_action = self.search.addAction(
            icons.clear_icon(), QLineEdit.ActionPosition.TrailingPosition
        )
        self._clear_action.setToolTip("Очистить поиск")
        self._clear_action.setVisible(False)
        self._clear_action.triggered.connect(self.search.clear)
        self.search.textChanged.connect(self._on_search_changed)
        top_h.addWidget(self.search, 1)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(120, 340)
        self.zoom_slider.setSingleStep(10)
        self.zoom_slider.setPageStep(40)
        self.zoom_slider.setFixedWidth(110)
        self.zoom_slider.setToolTip("Размер миниатюр")
        try:
            saved_zoom = int(self.settings.value("gallery/icon_size", _ZOOM_DEFAULT))
        except (TypeError, ValueError):
            saved_zoom = _ZOOM_DEFAULT
        saved_zoom = max(120, min(340, saved_zoom))
        self.zoom_slider.setValue(saved_zoom)
        self.zoom_slider.valueChanged.connect(self._on_zoom_changed)
        top_h.addWidget(self.zoom_slider)

        self.rescan_btn = QPushButton()
        self.rescan_btn.setObjectName("IconButton")
        self.rescan_btn.setIconSize(QSize(16, 16))
        self.rescan_btn.setFixedSize(36, 36)
        self.rescan_btn.setToolTip("Пересканировать библиотеки (F5)")
        self.rescan_btn.setAccessibleName("Обновить библиотеки")
        self.rescan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rescan_btn.clicked.connect(self._on_rescan_clicked)
        top_h.addWidget(self.rescan_btn)

        self.add_btn = QPushButton("Добавить папку")
        self.add_btn.setObjectName("Primary")
        self.add_btn.setIconSize(QSize(15, 15))
        self.add_btn.setFixedHeight(36)
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.installEventFilter(self)
        self.add_btn.clicked.connect(self.add_library)
        top_h.addWidget(self.add_btn)

        # --- gallery ------------------------------------------------------
        self.gallery = Gallery()
        self.gallery.set_icon_size(self.zoom_slider.value())
        self.gallery.photo_selected.connect(self._on_photo_selected)
        self.gallery.photo_activated.connect(self._open_viewer)
        self.gallery.context_action.connect(self._on_gallery_context_action)

        self.empty_label = QLabel()
        self.empty_label.setObjectName("EmptyState")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setVisible(False)

        # Map of every photo matching the current query (its own sidebar section).
        self.map_view = MapView()
        self.map_view.photo_selected.connect(self._on_map_photo_selected)
        self.map_view.photo_activated.connect(self._open_viewer)
        self.map_view.open_requested.connect(self._open_viewer)
        self.map_view.explorer_requested.connect(self._show_in_explorer_by_id)
        self.map_view.map.view_changed.connect(self._on_map_view_moved)

        # Personal «Хочу сфотографировать» list over the shared vehicle cards.
        self.wishlist_view = WishlistView(self.catalog)
        self.wishlist_view.add_requested.connect(self.add_wanted_vehicle)
        self.wishlist_view.edit_requested.connect(self.edit_vehicle_card)
        self.wishlist_view.photos_requested.connect(self._show_vehicle_photos)
        self.wishlist_view.changed.connect(self._on_wishlist_changed)

        # --- right column: filters over photo info ------------------------
        self.filters = FilterPanel()
        self.filters.changed.connect(self._schedule_refresh)
        self.photo_info = PhotoInfo(self.catalog)
        self.photo_info.tags_changed.connect(self._on_tags_changed)
        self.photo_info.tag_created.connect(self.sidebar.upsert_tag)
        self.photo_info.vehicles_changed.connect(self._on_vehicles_changed)
        self.photo_info.open_requested.connect(self._open_viewer)
        self.photo_info.explorer_requested.connect(self._show_in_explorer_by_id)
        self.photo_info.open_in_requested.connect(self._open_in_editor)
        self.photo_info.geo_changed.connect(self._on_geo_changed)

        right = GlassSurface(role="right_panel")
        right.setObjectName("RightPanel")
        right.setMinimumWidth(320)
        self.right_panel = right
        right_l = QVBoxLayout(right)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(0)

        # The inspector owns its own scroll area, so a vertical splitter only
        # added a decorative handle and wasted space. Filters collapse instead.
        right_l.addWidget(self.filters)
        right_l.addWidget(self._panel_divider())
        right_l.addWidget(self.photo_info, 1)

        # --- assembly -----------------------------------------------------
        center = QWidget()
        center.setObjectName("GalleryHost")
        center_l = QVBoxLayout(center)
        center_l.setContentsMargins(14, 12, 14, 0)
        center_l.setSpacing(0)
        center_l.addWidget(self.top_bar)

        gallery_page = QWidget()
        gallery_layout = QVBoxLayout(gallery_page)
        gallery_layout.setContentsMargins(0, 0, 0, 0)
        gallery_layout.setSpacing(0)
        gallery_layout.addWidget(self.gallery, 1)
        gallery_layout.addWidget(self.empty_label, 1)

        self.center_stack = QStackedWidget()
        self.center_stack.addWidget(gallery_page)
        self.center_stack.addWidget(self.map_view)
        self.center_stack.addWidget(self.wishlist_view)
        self._page_transition = FadeTransition(self)
        center_l.addWidget(self.center_stack, 1)

        main_splitter = QSplitter(Qt.Orientation.Horizontal)
        main_splitter.addWidget(self.sidebar)
        main_splitter.addWidget(center)
        main_splitter.addWidget(right)
        main_splitter.setStretchFactor(0, 0)
        main_splitter.setStretchFactor(1, 1)
        main_splitter.setStretchFactor(2, 0)
        main_splitter.setSizes([252, 770, 338])
        main_splitter.setChildrenCollapsible(False)
        self.setCentralWidget(main_splitter)

        # --- status bar ---------------------------------------------------
        self.setStatusBar(QStatusBar())
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(200)
        self.progress.setFormat("")
        self.progress.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress)
        self.count_label = QLabel()
        self.count_label.setObjectName("Muted")
        self.statusBar().addPermanentWidget(self.count_label)

        self._refresh_toolbar_icons(theme_manager().palette)

    @staticmethod
    def _panel_divider() -> QWidget:
        """Inset hairline: the line never touches the panel edges."""
        host = QWidget()
        host.setFixedHeight(1)
        row = QHBoxLayout(host)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(0)
        div = QFrame()
        div.setObjectName("PanelDivider")
        row.addWidget(div)
        return host

    def _build_menu(self) -> None:
        # --- File: everything that changes the catalogue on disk ----------
        file_menu = self.menuBar().addMenu("&Файл")
        file_menu.addAction(
            self._action("Добавить папку…", self.add_library, QKeySequence.StandardKey.Open)
        )
        file_menu.addAction(
            self._action("Обновить библиотеки", self.rescan_all, QKeySequence("F5"))
        )
        file_menu.addAction(
            self._action("Пересоздать миниатюры…", self.regenerate_thumbnails)
        )
        file_menu.addSeparator()
        file_menu.addAction(
            self._action("Настройки…", self.open_settings, QKeySequence("Ctrl+,"))
        )
        file_menu.addSeparator()
        file_menu.addAction(
            self._action("Выход", self.close, QKeySequence.StandardKey.Quit)
        )

        # --- Edit: search, filters and the current photo ------------------
        edit_menu = self.menuBar().addMenu("&Правка")
        edit_menu.addAction(
            self._action("Найти…", self._focus_search, QKeySequence.StandardKey.Find)
        )
        edit_menu.addAction(
            self._action("Сбросить фильтры", self._reset_filters, QKeySequence("Ctrl+Shift+R"))
        )
        edit_menu.addSeparator()
        edit_menu.addAction(
            self._action(
                "Копировать путь",
                self._copy_current_path,
                QKeySequence("Ctrl+Shift+C"),
            )
        )
        edit_menu.addAction(
            self._action(
                "Назначить теги…",
                self._assign_tags_current,
                QKeySequence("Ctrl+Shift+T"),
            )
        )

        # --- Library: actions that used to hide in the sidebar context menu
        library_menu = self.menuBar().addMenu("&Библиотека")
        self._rescan_library_action = self._action(
            "Пересканировать выделенную",
            self._rescan_current_library,
            QKeySequence("Ctrl+F5"),
        )
        self._open_library_action = self._action(
            "Открыть папку библиотеки", self._open_current_library
        )
        self._relocate_library_action = self._action(
            "Указать новую папку…", self._relocate_current_library
        )
        library_menu.addAction(self._rescan_library_action)
        library_menu.addAction(self._open_library_action)
        library_menu.addAction(self._relocate_library_action)
        library_menu.addSeparator()
        self._remove_library_action = self._action(
            "Убрать из библиотеки…", self._remove_current_library
        )
        library_menu.addAction(self._remove_library_action)

        # --- View: navigation, zoom, chrome ---------------------------------
        view_menu = self.menuBar().addMenu("&Просмотр")
        view_menu.addAction(
            self._action("Открыть фотографию", self._open_current, QKeySequence("Return"))
        )
        view_menu.addAction(
            self._action("Полноэкранный режим", self.toggle_fullscreen, QKeySequence("F11"))
        )
        view_menu.addSeparator()

        zoom_menu = view_menu.addMenu("Размер миниатюр")
        zoom_menu.addAction(
            self._action("Крупнее", self._zoom_in, QKeySequence("Ctrl+="))
        )
        zoom_menu.addAction(
            self._action("Мельче", self._zoom_out, QKeySequence("Ctrl+-"))
        )
        zoom_menu.addAction(
            self._action("Сбросить", self._reset_zoom, QKeySequence("Ctrl+0"))
        )

        view_menu.addAction(
            self._action("Карта фотографий", self._show_map_section, QKeySequence("Ctrl+M"))
        )
        view_menu.addAction(
            self._action(
                "Хочу сфотографировать",
                self._show_wishlist_section,
                QKeySequence("Ctrl+Shift+W"),
            )
        )
        view_menu.addSeparator()

        self._sidebar_toggle = self._action("Левая панель", self.sidebar.setVisible)
        self._sidebar_toggle.setCheckable(True)
        self._sidebar_toggle.setChecked(True)
        view_menu.addAction(self._sidebar_toggle)

        self._inspector_toggle = self._action("Правая панель", self.right_panel.setVisible)
        self._inspector_toggle.setCheckable(True)
        self._inspector_toggle.setChecked(True)
        view_menu.addAction(self._inspector_toggle)
        view_menu.addSeparator()

        theme_menu = view_menu.addMenu("Тема оформления")
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)
        self._dark_theme_action = QAction("Тёмная", self)
        self._light_theme_action = QAction("Светлая", self)
        for action, key in (
            (self._dark_theme_action, "dark"),
            (self._light_theme_action, "light"),
        ):
            action.setData(key)
            action.setCheckable(True)
            action.triggered.connect(self._on_theme_action)
            theme_group.addAction(action)
            theme_menu.addAction(action)
        self._refresh_theme_actions()

        # --- Management: tags, vehicles, depots and cities -------------------
        manage_menu = self.menuBar().addMenu("&Управление")
        manage_menu.addAction(
            self._action("Менеджер тегов…", self.open_tag_manager, QKeySequence("Ctrl+T"))
        )
        manage_menu.addSeparator()
        manage_menu.addAction(
            self._action("Новая карточка техники…", self.add_vehicle_card)
        )
        manage_menu.addAction(
            self._action("Новая цель для съёмки…", self.add_wanted_vehicle)
        )
        manage_menu.addAction(
            self._action(
                "Привязать технику к фото…",
                self._assign_vehicles_current,
                QKeySequence("Ctrl+Shift+V"),
            )
        )
        manage_menu.addSeparator()
        manage_menu.addAction(self._action("Депо и города…", self.open_depot_manager))

        # --- Help: legal links live in the About dialog, not in the menu ----
        help_menu = self.menuBar().addMenu("&Справка")
        help_menu.addAction(self._action("ExifTool…", self._show_exiftool_info))
        help_menu.addSeparator()
        help_menu.addAction(self._action("О программе", self._about))

        self._update_library_actions()

    def _action(self, text: str, slot, shortcut=None) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        return action

    def _set_theme(self, theme_name: str) -> None:
        theme_manager().set_theme(theme_name)

    def _on_theme_action(self) -> None:
        action = self.sender()
        if isinstance(action, QAction):
            name = action.data()
            if name in ("dark", "light"):
                self._set_theme(str(name))

    def _refresh_theme_actions(self) -> None:
        is_dark = theme_manager().config.is_dark
        self._dark_theme_action.setChecked(is_dark)
        self._light_theme_action.setChecked(not is_dark)

    def _update_library_actions(self) -> None:
        """Library menu items only make sense for a selected library."""
        has_library = self._library_id is not None
        for action in (
            self._rescan_library_action,
            self._open_library_action,
            self._relocate_library_action,
            self._remove_library_action,
        ):
            action.setEnabled(has_library)

    def _rescan_current_library(self) -> None:
        if self._library_id is not None:
            self.rescan_library(self._library_id)

    def _open_current_library(self) -> None:
        if self._library_id is not None:
            self.open_library(self._library_id)

    def _relocate_current_library(self) -> None:
        if self._library_id is not None:
            self.relocate_library(self._library_id)

    def _remove_current_library(self) -> None:
        if self._library_id is not None:
            self.remove_library(self._library_id)

    def _reset_filters(self) -> None:
        self.filters.reset()

    def _copy_current_path(self) -> None:
        photo_id = self.gallery.selected_photo_id()
        if photo_id is not None:
            self._on_gallery_context_action(ACTION_COPY_PATH, photo_id)

    def _zoom_in(self) -> None:
        self.zoom_slider.setValue(
            min(self.zoom_slider.maximum(), self.zoom_slider.value() + 20)
        )

    def _zoom_out(self) -> None:
        self.zoom_slider.setValue(
            max(self.zoom_slider.minimum(), self.zoom_slider.value() - 20)
        )

    def _reset_zoom(self) -> None:
        self.zoom_slider.setValue(_ZOOM_DEFAULT)

    def _build_shortcuts(self) -> None:
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.activated.connect(self._on_escape)

    def _apply_theme(self) -> None:
        mgr = theme_manager()
        mgr.apply_to_app()
        self._refresh_toolbar_icons(mgr.palette)
        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        apply_win11_window_chrome(self, mgr.config.is_dark)

    def _refresh_toolbar_icons(self, palette: ThemePalette) -> None:
        self._search_icon_action.setIcon(icons.search_icon(palette.muted))
        self._clear_action.setIcon(icons.clear_icon(palette.muted))
        self._refresh_primary_icon(palette)
        if self._is_scanning():
            self.rescan_btn.setIcon(icons.stop_icon(palette.danger))
        else:
            self.rescan_btn.setIcon(icons.refresh_icon(palette.text_secondary))

    def _refresh_primary_icon(self, palette: ThemePalette) -> None:
        if not self.add_btn.isEnabled():
            color = palette.disabled_text
        else:
            color = palette.selection if self.add_btn.underMouse() else palette.accent_text
        self.add_btn.setIcon(icons.folder_plus_icon(color))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt naming)
        if obj is self.add_btn and event.type() in (
            QEvent.Type.Enter,
            QEvent.Type.Leave,
            QEvent.Type.EnabledChange,
        ):
            self._refresh_primary_icon(theme_manager().palette)
        return super().eventFilter(obj, event)

    def _on_theme_changed(self, config: ThemeConfig, palette: ThemePalette) -> None:
        changed_palette = palette is not self._palette
        self._palette = palette
        if changed_palette:
            self._refresh_toolbar_icons(palette)
            icon = app_icon()
            if not icon.isNull():
                self.setWindowIcon(icon)
        apply_win11_window_chrome(self, config.is_dark)
        self._refresh_theme_actions()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        cfg = theme_manager().config
        apply_win11_window_chrome(self, cfg.is_dark)

    # --------------------------------------------------------- appearance
    def open_settings(self) -> None:
        dialog = SettingsDialog(self)
        dialog.exec()

    def toggle_theme(self) -> None:
        mgr = theme_manager()
        mgr.set_theme("light" if mgr.config.is_dark else "dark")

    # ---------------------------------------------------------- fullscreen
    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()

    def _exit_fullscreen(self) -> None:
        self.showNormal()
        if self._was_maximized:
            self.showMaximized()

    def _on_escape(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()

    # -------------------------------------------------------------- actions
    def add_library(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "Выберите папку с фотографиями")
        if not directory:
            return

        existing = self.catalog.find_library_by_path(directory)
        if existing is not None:
            # Already known — just refresh it instead of adding a duplicate.
            self.sidebar.reload(keep_selection=True)
            self._start_scan([existing.id])
            return

        overlap = self.catalog.find_overlapping_library(directory)
        if overlap is not None:
            self._info(
                "Папка уже в библиотеке",
                f"Выбранная папка пересекается с библиотекой «{overlap.name}».\n\n"
                f"{overlap.path}\n\n"
                "Выберите папку вне существующих библиотек, чтобы не "
                "индексировать одни и те же файлы дважды.",
            )
            return

        library = self.catalog.add_library(directory)
        self.sidebar.reload(keep_selection=True)
        self._start_scan([library.id])

    def rescan_all(self) -> None:
        if self._view_is_filtered():
            # A narrowed view (tag, search, filters, ...): refresh only what
            # the user is looking at instead of walking whole library trees.
            self._rescan_displayed_photos()
            return
        if self._library_id is not None:
            # A single library is selected: scan just that library.
            self._start_scan([self._library_id])
            return
        libraries = self.catalog.list_libraries()
        if not libraries:
            self._info("Библиотека", "Сначала добавьте папку с фотографиями.")
            return
        # The unfiltered «Все фотографии» list: scan every library.
        self._start_scan([lib.id for lib in libraries])

    def rescan_library(self, library_id: int) -> None:
        self._start_scan([library_id])

    def open_library(self, library_id: int) -> None:
        library = self.catalog.get_library(library_id)
        if library and Path(library.path).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(library.path))
        else:
            self._info("Библиотека", "Папка недоступна.")

    def relocate_library(self, library_id: int) -> None:
        """Point a library at a moved folder (e.g. a different drive letter)."""
        library = self.catalog.get_library(library_id)
        if library is None:
            return
        if self._is_scanning():
            self._info(
                "Сканирование",
                "Дождитесь завершения сканирования или остановите его.",
            )
            return

        directory = QFileDialog.getExistingDirectory(
            self, "Укажите новое расположение библиотеки", library.path
        )
        if not directory:
            return

        overlap = self.catalog.find_overlapping_library(directory)
        if overlap is not None and overlap.id != library_id:
            self._info(
                "Папка уже в библиотеке",
                f"Выбранная папка пересекается с библиотекой «{overlap.name}».",
            )
            return

        remapped = self.catalog.relocate_library(library_id, directory)
        self.sidebar.reload(keep_selection=True)
        self.statusBar().showMessage(f"Обновлено путей: {remapped}", 8000)
        self._start_scan([library_id])

    def remove_library(self, library_id: int) -> None:
        library = self.catalog.get_library(library_id)
        if library is None:
            return
        if self._is_scanning():
            self._info(
                "Сканирование",
                "Дождитесь завершения сканирования или остановите его.",
            )
            return
        confirm = QMessageBox.question(
            self,
            "Убрать библиотеку",
            f"Убрать «{library.name}» из библиотеки?\n\n"
            "Фотографии на диске не будут изменены или удалены.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.catalog.remove_library(library_id)
        if self._library_id == library_id:
            self._on_section_selected("all")
            self.sidebar.select_section("all")
        self.sidebar.reload(keep_selection=True)
        self._reload_camera_models()
        self._refresh_gallery()

    def regenerate_thumbnails(self) -> None:
        libraries = self.catalog.list_libraries()
        if not libraries:
            self._info("Миниатюры", "Сначала добавьте папку с фотографиями.")
            return
        if self._is_scanning():
            self._info(
                "Сканирование",
                "Дождитесь завершения сканирования или остановите его.",
            )
            return
        if self._view_is_filtered():
            count = len(self._photos)
            if not count:
                self._info("Миниатюры", "В текущем списке нет фотографий.")
                return
            confirm = QMessageBox.question(
                self,
                "Пересоздать миниатюры",
                f"Пересоздать миниатюры для {count} фотографий "
                "из текущего списка?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
            self._rescan_displayed_photos(regenerate=True)
            return
        confirm = QMessageBox.question(
            self,
            "Пересоздать миниатюры",
            "Удалить кэш миниатюр и создать их заново?\n"
            "Это может занять время для больших архивов.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        if self._library_id is not None:
            # Regenerate within the selected library only; wiping the global
            # cache would leave every other library without thumbnails.
            self._start_scan([self._library_id], regenerate=True)
            return
        removed = thumbnail.clear_cache()
        log.info("Cleared %s cached thumbnails", removed)
        self._start_scan([lib.id for lib in libraries], regenerate=True)

    def open_tag_manager(self) -> None:
        dialog = TagManagerDialog(self.catalog, self)
        dialog.tag_created.connect(self.sidebar.upsert_tag)
        dialog.tag_deleted.connect(self._on_tag_deleted)
        dialog.exec()
        if dialog.needs_full_reload:
            self.sidebar.reload(keep_selection=True)
            self._refresh_gallery()

    def _on_tag_deleted(self, tag) -> None:
        self.sidebar.remove_tag(tag)
        self.photo_info.refresh_tags()
        selected_id = self.gallery.selected_photo_id()
        current = self.photo_info._photo
        cached = self._photos_by_id.get(selected_id)
        if cached is not None and current is not None and current.id == selected_id:
            cached.tags = list(current.tags)
        if (
            self._tag_id == tag.id
            or (self._section == "untagged" and tag.photo_count)
            or (
                self._search_text
                and self._search_text.casefold() in tag.name.casefold()
            )
        ):
            self._refresh_gallery()

    def open_depot_manager(self) -> None:
        dialog = DepotManagerDialog(self.catalog, self)
        dialog.exec()
        if dialog.changed:
            self.sidebar.reload(keep_selection=True)
            self.wishlist_view.reload()
            if self._section == "wishlist":
                self._refresh_gallery()
            if self.gallery.selected_photo_id() is not None:
                self._on_photo_selected(self.gallery.selected_photo_id())

    # -------------------------------------------------------------- vehicles
    def add_vehicle_card(self) -> None:
        dialog = VehicleCardDialog(self.catalog, parent=self)
        if dialog.exec():
            if dialog.vehicle is not None:
                self.sidebar.upsert_vehicle(dialog.vehicle)
                self.sidebar.update_wishlist_count()
                self.wishlist_view.reload()
                self.statusBar().showMessage(
                    f"Карточка сохранена: {vehicle_label(dialog.vehicle)}", 5000
                )
                if self._section == "wishlist":
                    self._refresh_gallery()

    def add_wanted_vehicle(self) -> None:
        """Create a shared vehicle card already flagged for the wishlist."""
        dialog = VehicleCardDialog(self.catalog, parent=self, wanted=True)
        if dialog.exec() and dialog.vehicle is not None:
            vehicle = dialog.vehicle
            self.sidebar.upsert_vehicle(vehicle)
            self.sidebar.update_wishlist_count()
            self.wishlist_view.reload()
            self.statusBar().showMessage(
                f"Добавлено в список желаемого: {vehicle_label(vehicle)}", 5000
            )
            self._show_wishlist_section()

    def edit_vehicle_card(self, vehicle_id: int) -> None:
        vehicle = self.catalog.get_vehicle(vehicle_id)
        dialog = VehicleCardDialog(self.catalog, vehicle, self)
        if dialog.exec():
            self.sidebar.reload(keep_selection=True)
            self.wishlist_view.reload()
            self.photo_info.refresh_vehicles()
            if self._section == "wishlist":
                self._refresh_gallery()

    def _set_vehicle_wanted(self, vehicle_id: int, wanted: bool) -> None:
        vehicle = self.catalog.get_vehicle(vehicle_id)
        if vehicle.is_wanted == wanted:
            return
        saved = self.catalog.set_vehicle_wanted(vehicle_id, wanted)
        self.sidebar.reload(keep_selection=True)
        self.wishlist_view.reload()
        self.photo_info.refresh_vehicles()
        if self._section == "wishlist":
            self._refresh_gallery()
        message = (
            f"Добавлено в список желаемого: {vehicle_label(saved)}"
            if wanted
            else f"Убрано из списка желаемого: {vehicle_label(saved)}"
        )
        self.statusBar().showMessage(message, 5000)

    def _on_wishlist_changed(self) -> None:
        """The wishlist view removed a goal; keep navigation counters in sync."""
        self.sidebar.reload(keep_selection=True)
        self.photo_info.refresh_vehicles()
        if self._section == "wishlist":
            self._refresh_gallery()
        self.statusBar().showMessage("Список желаемого обновлён", 4000)

    def _show_vehicle_photos(self, vehicle_id: int) -> None:
        """Switch from a photographed goal to its photos in the gallery."""
        vehicle = self.catalog.get_vehicle(vehicle_id)
        if vehicle.photo_count == 0:
            self.statusBar().showMessage(
                "У этой единицы техники пока нет привязанных фотографий", 5000
            )
            return
        self._on_vehicle_selected(vehicle_id)
        self.sidebar.select_vehicle(vehicle_id)
        self._refresh_gallery()

    def delete_vehicle_card(self, vehicle_id: int) -> None:
        vehicle = self.catalog.get_vehicle(vehicle_id)
        confirm = QMessageBox.question(
            self,
            "Удалить карточку",
            f"Удалить «{vehicle_label(vehicle)}»?\n\n"
            f"Карточка будет отвязана от {vehicle.photo_count} фото; "
            "сами фотографии и файлы не пострадают.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.catalog.delete_vehicle(vehicle_id)
        if self._vehicle_id == vehicle_id:
            self._on_section_selected("all")
            self.sidebar.select_section("all")
        self.sidebar.reload(keep_selection=True)
        self.wishlist_view.reload()
        self._refresh_gallery()
        if self.gallery.selected_photo_id() is not None:
            self._on_photo_selected(self.gallery.selected_photo_id())

    def _assign_vehicles_current(self) -> None:
        photo_id = self.gallery.selected_photo_id()
        if photo_id is None:
            return
        photo = self.catalog.get_photo(photo_id)
        if photo is None:
            return
        dialog = VehicleAssignDialog(self.catalog, photo, self)
        if dialog.exec():
            changed_ids = dialog.changed_vehicle_ids
            self.photo_info.refresh_vehicles()
            self._on_vehicles_changed(changed_ids)

    def _on_vehicles_changed(self, changed_vehicle_ids=()) -> None:
        changed_ids = set(changed_vehicle_ids)
        if not changed_ids:
            return
        missing_ids = self.sidebar.update_vehicle_counts(changed_ids)
        if missing_ids:
            self.sidebar.reload(keep_selection=True)
        self.sidebar.update_wishlist_count()
        self.wishlist_view.reload()
        if self._vehicle_id in changed_ids or self._section == "wishlist":
            self._refresh_gallery()

    def _about(self) -> None:
        QMessageBox.about(self, "О Pazik Manager", about_html())

    def _show_exiftool_info(self) -> None:
        from core import exiftool

        exiftool.reset_cache()  # allow detecting a freshly installed copy
        path = exiftool.get_exiftool_path()
        if path:
            message = (
                f"<b>ExifTool найден</b><br><code>{path}</code><br><br>"
                "Метаданные RAW-файлов и встроенные превью читаются через ExifTool."
            )
            QMessageBox.information(self, "ExifTool", message)
            return

        choice = QMessageBox.question(
            self,
            "ExifTool не найден",
            "JPEG, PNG и TIFF работают без ExifTool, но для RAW-файлов "
            "(CR2/CR3, NEF, ARW, DNG и др.) он нужен.\n\n"
            "Установить ExifTool сейчас через winget?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if choice == QMessageBox.StandardButton.Yes:
            self._install_exiftool()

    def _install_exiftool(self) -> None:
        """Install ExifTool via winget, then re-detect it."""
        import shutil

        winget = shutil.which("winget")
        if not winget:
            QMessageBox.information(
                self,
                "ExifTool",
                "winget не найден. Установите ExifTool вручную:<br><br>"
                "• Скачайте <i>exiftool-…_64.zip</i> с exiftool.org<br>"
                "• Положите <code>exiftool.exe</code> в <code>resources/tools/</code> "
                "рядом с приложением<br>"
                "• Перезапустите приложение",
            )
            return

        self.statusBar().showMessage("Установка ExifTool…")
        # Run winget off the UI thread: the install can take minutes.
        worker = WingetInstallWorker(winget, self)
        worker.finished_install.connect(self._on_exiftool_install_finished)
        worker.start()
        return

    def _on_exiftool_install_finished(self, payload) -> None:
        ok, stdout, stderr = payload
        from core import exiftool

        exiftool.reset_cache()
        if exiftool.is_available():
            self.statusBar().showMessage(
                f"ExifTool установлен: {exiftool.get_exiftool_path()}", 8000
            )
            QMessageBox.information(
                self,
                "ExifTool",
                "ExifTool установлен.<br><br>"
                "Выполните <b>Файл → Пересоздать миниатюры</b> или "
                "пересканируйте библиотеки, чтобы прочитать RAW-файлы.",
            )
        else:
            if ok:
                output = (stdout or stderr or "")[-800:]
                detail = f"Вывод winget:<br><code>{output}</code>"
            else:
                detail = f"Запуск winget завершился с ошибкой: {stderr or stdout}"
            QMessageBox.warning(
                self,
                "ExifTool",
                "Установка завершилась, но ExifTool не найден.<br><br>"
                f"{detail}"
                "<br><br>Перезапустите приложение.",
            )

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    # -------------------------------------------------------------- scanning
    def _is_scanning(self) -> bool:
        return bool(self._active_worker and self._active_worker.isRunning())

    def _view_is_filtered(self) -> bool:
        """True when the gallery shows a narrowed subset of the catalogue.

        A plain library/«Все фотографии» view is *not* filtered: a rescan
        there must still walk the folders to discover new files.
        """
        if self._section == "wishlist":
            # Photo filters/search do not apply to the wishlist workspace.
            return False
        return bool(
            self._search_text
            or self._tag_id is not None
            or self._vehicle_id is not None
            or self._section not in ("all", "")
            or any(self.filters.values().values())
        )

    def _rescan_displayed_photos(self, regenerate: bool = False) -> None:
        """Refresh only the photos currently shown in the gallery."""
        if not self._photos:
            self._info("Сканирование", "В текущем списке нет фотографий.")
            return
        by_library: dict[int, list[str]] = {}
        for photo in self._photos:
            by_library.setdefault(photo.library_id, []).append(photo.path)
        self._enqueue_scans(
            [
                (library_id, regenerate, paths)
                for library_id, paths in by_library.items()
            ]
        )

    def _start_scan(self, library_ids: list[int], regenerate: bool = False) -> None:
        self._enqueue_scans(
            [(lib_id, regenerate, None) for lib_id in library_ids]
        )

    def _enqueue_scans(
        self, tasks: list[tuple[int, bool, Optional[list[str]]]]
    ) -> None:
        """Queue scan tasks: ``(library_id, regenerate, paths)``.

        ``paths=None`` walks the whole library; a list refreshes just those
        files (the filtered view).
        """
        if self._is_scanning():
            # Queue instead of silently dropping the request.
            self._scan_queue.extend(tasks)
            self._set_scan_ui(True)
            return
        self._scan_queue = list(tasks)
        self._run_next_scan()

    def _run_next_scan(self) -> None:
        while self._scan_queue:
            library_id, regenerate, paths = self._scan_queue.pop(0)
            library = self.catalog.get_library(library_id)
            if library is None:
                continue
            self._set_scan_ui(True)
            self.progress.setRange(0, 0)  # indeterminate until the first tick
            if paths is None:
                self.statusBar().showMessage(f"Сканирование: {library.name}")
            else:
                self.statusBar().showMessage(
                    f"Обновление списка: {library.name} ({len(paths)})"
                )

            worker = ScanWorker(
                str(self.catalog.db.path),
                library,
                regenerate_thumbnails=regenerate,
                paths=paths,
            )
            worker.progress.connect(self._on_scan_progress)
            worker.finished_scan.connect(self._on_scan_finished)
            worker.failed.connect(self._on_scan_failed)
            worker.finished.connect(self._on_worker_finished)
            self._active_worker = worker
            worker.start()
            return
        self._finish_scan_ui()

    def _on_scan_progress(self, done: int, total: int, path: str) -> None:
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
        self.statusBar().showMessage(f"Сканирование… {done} / {total}")

    def _on_scan_finished(self, result) -> None:
        if self._closing:
            return
        self.sidebar.reload(keep_selection=True)
        self._reload_camera_models()
        self._refresh_gallery()

        if getattr(result, "cancelled", False):
            message = f"Сканирование остановлено · найдено: {result.found}"
        else:
            message = (
                f"Готово · найдено: {result.found} · новых: {result.added} · "
                f"обновлено: {result.updated} · отсутствует: {result.missing}"
            )
            if result.errors:
                message += f" · ошибок: {result.errors}"
        self.statusBar().showMessage(message, 10000)

    def _on_scan_failed(self, message: str) -> None:
        self.statusBar().showMessage("Сканирование завершилось ошибкой", 10000)
        QMessageBox.warning(self, "Ошибка сканирования", message)

    def _on_worker_finished(self) -> None:
        """Thread lifecycle: clear the reference before starting the next scan."""
        worker = self._active_worker
        self._active_worker = None
        if worker is not None:
            worker.deleteLater()
        if self._closing:
            return
        self._run_next_scan()

    def _rescan_tooltip(self) -> str:
        if self._view_is_filtered():
            return "Обновить показанные фотографии (F5)"
        if self._library_id is not None:
            return "Пересканировать выбранную библиотеку (F5)"
        return "Пересканировать библиотеки (F5)"

    def _finish_scan_ui(self) -> None:
        if self._closing:
            return
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        self.rescan_btn.setToolTip(self._rescan_tooltip())
        self.rescan_btn.setAccessibleName("Обновить")
        self.rescan_btn.setIcon(
            icons.refresh_icon(theme_manager().palette.text_secondary)
        )
        self._refresh_gallery()

    def _set_scan_ui(self, scanning: bool) -> None:
        pal = theme_manager().palette
        self.progress.setVisible(scanning)
        if scanning:
            self.rescan_btn.setToolTip("Остановить сканирование")
            self.rescan_btn.setAccessibleName("Остановить сканирование")
            self.rescan_btn.setIcon(icons.stop_icon(pal.danger))
        else:
            self.rescan_btn.setToolTip(self._rescan_tooltip())
            self.rescan_btn.setAccessibleName("Обновить")
            self.rescan_btn.setIcon(icons.refresh_icon(pal.text_secondary))

    def _on_rescan_clicked(self) -> None:
        if self._is_scanning():
            self._cancel_scan()
        else:
            self.rescan_all()

    def _cancel_scan(self) -> None:
        self._scan_queue.clear()
        if self._active_worker is not None:
            self._active_worker.request_cancel()
            self.statusBar().showMessage("Остановка сканирования…")

    # ------------------------------------------------------------ selection
    def _on_library_selected(self, library_id: int) -> None:
        self._library_id = library_id
        self._tag_id = None
        self._vehicle_id = None
        self._section = ""
        self._update_library_actions()
        self._schedule_refresh()

    def _on_tag_selected(self, tag_id: int) -> None:
        self._tag_id = tag_id
        self._library_id = None
        self._vehicle_id = None
        self._section = ""
        self._update_library_actions()
        self._schedule_refresh()

    def _on_vehicle_selected(self, vehicle_id: int) -> None:
        self._vehicle_id = vehicle_id
        self._library_id = None
        self._tag_id = None
        self._section = ""
        self._update_library_actions()
        self._schedule_refresh()

    def _on_section_selected(self, section: str) -> None:
        self._section = section
        self._library_id = None
        self._tag_id = None
        self._vehicle_id = None
        self._update_library_actions()
        self._schedule_refresh()

    def _on_search_changed(self, text: str) -> None:
        self._search_text = text
        self._clear_action.setVisible(bool(text))
        self._schedule_refresh()

    def _on_zoom_changed(self, value: int) -> None:
        self.gallery.set_icon_size(value)

    def _on_photo_selected(self, photo_id: int) -> None:
        photo = self.catalog.get_photo(photo_id)
        self.photo_info.set_photo(photo)
        self.map_view.set_selected(photo_id)

    def _on_map_photo_selected(self, photo_id: int) -> None:
        """A marker was clicked on the map: mirror the selection in the gallery."""
        self.gallery.select_photo_id(photo_id)
        if self.gallery.selected_photo_id() != photo_id:
            self._on_photo_selected(photo_id)

    def _on_geo_changed(self, _photo_id: int) -> None:
        # The all-photos map and the sidebar's "Карта" counter must pick up a
        # point that was just set or cleared.
        self.sidebar.reload(keep_selection=True)
        if self._section == "map":
            self._schedule_refresh()

    def _on_tags_changed(self, changed_tag_ids=()) -> None:
        changed_ids = set(changed_tag_ids)
        if not changed_ids:
            return
        self.sidebar.update_tag_counts(changed_ids)
        selected_id = self.gallery.selected_photo_id()
        current = self.photo_info._photo
        cached = self._photos_by_id.get(selected_id)
        if cached is not None and current is not None and current.id == selected_id:
            cached.tags = list(current.tags)
        if (
            self._tag_id in changed_ids
            or self._section == "untagged"
            or self._search_text
        ):
            self._refresh_gallery()

    def _schedule_refresh(self) -> None:
        self._refresh_timer.start()

    # --------------------------------------------------------------- query
    def _current_query(self) -> PhotoQuery:
        query = PhotoQuery()
        query.library_id = self._library_id
        query.text = self._search_text or None
        if self._tag_id is not None:
            query.tag_ids = [self._tag_id]
        query.vehicle_id = self._vehicle_id
        if self._section == "untagged":
            query.untagged = True
        elif self._section == "missing":
            query.missing = True
        elif self._section == "map":
            # The map only plots photos that have coordinates.
            query.has_location = True

        values = self.filters.values()
        if values["date_from"]:
            query.date_from = values["date_from"] + "T00:00:00"
        if values["date_to"]:
            query.date_to = values["date_to"]
        query.camera_model = values["camera_model"]
        return query

    def _refresh_gallery(self) -> None:
        if self._closing:
            return
        self._refresh_timer.stop()
        if self._section == "wishlist":
            self.wishlist_view.reload()
            self._set_center_page("wishlist")
            counts = self.catalog.wishlist_counts()
            self.count_label.setText(
                f"Хочу снять: {counts['pending']} из {counts['total']}"
            )
            if not self._is_scanning():
                self.rescan_btn.setToolTip(self._rescan_tooltip())
            return
        photos = self.catalog.search(self._current_query())
        self._photos = photos
        self._photos_by_id = {photo.id: photo for photo in photos}

        keep_id = self.gallery.selected_photo_id()
        if keep_id is None and self._section == "map":
            keep_id = self.map_view.selected_id()
        self.gallery.set_photos(photos, keep_id=keep_id)
        self.map_view.set_photos(photos)

        if self.gallery.selected_photo_id() is None:
            self.photo_info.set_photo(None)
            self.map_view.set_selected(None)
        else:
            self._on_photo_selected(self.gallery.selected_photo_id())

        self._update_empty_state()
        self._update_count(len(photos))
        self._set_center_page("map" if self._section == "map" else "gallery")
        if not self._is_scanning():
            self.rescan_btn.setToolTip(self._rescan_tooltip())

    def _set_center_page(self, page: str) -> None:
        """Switch the central area between gallery, map and wishlist."""
        if page == "map":
            target = self.map_view
        elif page == "wishlist":
            target = self.wishlist_view
        else:
            target = self.center_stack.widget(0)
        # The wishlist has its own search and controls; the photo search/zoom
        # toolbar would duplicate and compete with them.
        self.top_bar.setVisible(page != "wishlist")
        if self.center_stack.currentWidget() is target:
            return
        self.center_stack.setCurrentWidget(target)
        self._page_transition.start(target)

    def _show_map_section(self) -> None:
        self.sidebar.select_section("map")
        if self._section != "map":
            self._on_section_selected("map")

    def _show_wishlist_section(self) -> None:
        self.sidebar.select_section("wishlist")
        if self._section != "wishlist":
            self._on_section_selected("wishlist")
        else:
            self._refresh_gallery()

    def _on_map_view_moved(self, *_args) -> None:
        pass

    def _update_empty_state(self) -> None:
        has_photos = bool(self._photos)
        self.gallery.setVisible(has_photos)
        self.empty_label.setVisible(not has_photos)
        if has_photos:
            return

        if not self.catalog.list_libraries():
            self.empty_label.setText(
                "Библиотека пуста\n\nДобавьте папку с фотографиями, чтобы начать"
            )
        elif (
            self._search_text
            or self._tag_id is not None
            or self._vehicle_id is not None
            or self._section not in ("all", "")
            or any(self.filters.values().values())
        ):
            self.empty_label.setText(
                "Ничего не найдено\n\nИзмените запрос или сбросьте фильтры"
            )
        else:
            self.empty_label.setText(
                "В библиотеке пока нет фотографий\n\nНажмите «Обновить» для сканирования"
            )

    def _update_count(self, shown: int) -> None:
        total = self.catalog.count_photos()
        self.count_label.setText(f"Показано: {shown} из {total}")

    def _reload_camera_models(self) -> None:
        self.filters.set_camera_models(self.catalog.distinct_camera_models())

    # ------------------------------------------------------------- viewer
    def _open_current(self) -> None:
        photo_id = self.gallery.selected_photo_id()
        if photo_id is not None:
            self._open_viewer(photo_id)

    def _open_viewer(self, photo_id: int) -> None:
        photo = self.catalog.get_photo(photo_id)
        if photo is None:
            return

        photos = list(self._photos) if self._photos else [photo]
        index = next((i for i, p in enumerate(photos) if p.id == photo_id), None)
        if index is None:
            # The photo is not part of the current query (e.g. it was picked
            # from the map); append it so the viewer still shows it.
            photos.append(photo)
            index = len(photos) - 1

        viewer = ImageViewer(photos, index)
        viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._viewers.add(viewer)
        viewer.finished.connect(lambda *_: self._viewers.discard(viewer))
        viewer.show()
        viewer.raise_()
        viewer.activateWindow()

    def _show_in_explorer_by_id(self, photo_id: int) -> None:
        photo = self.catalog.get_photo(photo_id)
        if photo is None:
            return
        path = Path(photo.path)
        if not path.exists():
            self._info("Файл", "Файл не найден на диске.")
            return
        if sys.platform == "win32":
            import subprocess

            # A single argument keeps paths with spaces intact: explorer
            # takes everything after "/select," as the object path.
            subprocess.Popen(["explorer", f"/select,{path}"])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _open_in_editor(self, photo_id: int, editor_key: str) -> None:
        photo = self.catalog.get_photo(photo_id)
        editor = editors.find_editor(editor_key)
        if photo is None or editor is None:
            return
        if not Path(photo.path).exists():
            self._info("Файл", "Файл не найден на диске.")
            return
        try:
            editors.open_in_editor(editor, photo.path)
        except OSError as exc:
            self._info(
                "Открыть в редакторе",
                f"Не удалось запустить {editor.name}:\n{exc}",
            )
            return
        if editor.accepts_file:
            self.statusBar().showMessage(f"{editor.name}: {photo.file_name}", 8000)
        else:
            # Lightroom ignores image paths on the command line — it only
            # starts, and the user imports the file from there.
            self.statusBar().showMessage(f"Запущен {editor.name}", 5000)

    def _on_gallery_context_action(self, action: str, photo_id: int) -> None:
        if action == ACTION_OPEN:
            self._open_viewer(photo_id)
        elif action == ACTION_EXPLORER:
            self._show_in_explorer_by_id(photo_id)
        elif action == ACTION_COPY_PATH:
            photo = self.catalog.get_photo(photo_id)
            if photo is not None:
                QApplication.clipboard().setText(photo.path)
                self.statusBar().showMessage("Путь скопирован", 3000)
        elif action == ACTION_ASSIGN_VEHICLES:
            self.gallery.select_photo_id(photo_id)
            self._assign_vehicles_current()
        elif action == ACTION_DELETE:
            self._delete_photo_from_catalog(photo_id)

    def _delete_photo_from_catalog(self, photo_id: int) -> None:
        """Удалить запись о фото из каталога (с подтверждением).

        Доступно только для отсутствующих файлов (is_missing). Файл на диске не
        трогается — удаляется только строка каталога и кэш миниатюры.
        """
        photo = self.catalog.get_photo(photo_id)
        if photo is None:
            return
        confirm = QMessageBox.question(
            self,
            "Удалить из каталога",
            f"Удалить запись «{photo.file_name}» из каталога?\n\n"
            "Сам файл на диске не меняется — удаляется только строка каталога и "
            "кэш миниатюры. Связанные теги и привязки к технике будут удалены.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.catalog.delete_photo(photo_id)
        self._refresh_gallery()
        self.statusBar().showMessage(
            f"Удалено из каталога: {photo.file_name}", 5000
        )

    def _assign_tags_current(self) -> None:
        photo_id = self.gallery.selected_photo_id()
        if photo_id is None:
            return
        photo = self.catalog.get_photo(photo_id)
        if photo is None:
            return
        from .tag_editor import TagAssignDialog

        dialog = TagAssignDialog(self.catalog, photo, self)
        dialog.tag_created.connect(self.sidebar.upsert_tag)
        if dialog.exec():
            self.photo_info.refresh_tags(photo)
            self._on_tags_changed(dialog.changed_tag_ids)

    # --------------------------------------------------------------- helpers
    def _info(self, title: str, message: str) -> None:
        QMessageBox.information(self, title, message)

    # --------------------------------------------------------------- events
    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._closing = True
        for viewer in list(self._viewers):
            viewer.close()
        self._viewers.clear()
        self._refresh_timer.stop()
        if self._is_scanning():
            self._cancel_scan()
            if not self._active_worker.wait(8000):
                self._closing = False
                QMessageBox.warning(
                    self,
                    "Сканирование",
                    "Сканирование ещё выполняется. Дождитесь его завершения.",
                )
                event.ignore()
                return
        self.settings.setValue("gallery/icon_size", self.zoom_slider.value())
        try:
            from .tiles import tile_loader

            tile_loader().shutdown()
        except Exception:  # pragma: no cover - shutdown must never block exit
            pass
        from core import exiftool

        exiftool.shutdown()
        self.catalog.close()
        super().closeEvent(event)
