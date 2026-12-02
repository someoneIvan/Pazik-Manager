"""The "all photos on a map" view shown in the centre of the window.

``MapView`` wraps :class:`~ui.map_widget.MapWidget` with the chrome the map
needs: zoom/fit controls, a marker counter and the empty state.  It emits
selection/activation events so the main window can keep the gallery, the
photo panel and the map in sync.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .map_widget import MapWidget, save_last_view
from .theme import ThemeConfig, ThemePalette, theme_manager

_EMPTY_HINT = (
    "Нет фотографий с координатами\n"
    "Укажите место в карточке фото → МЕСТОПОЛОЖЕНИЕ"
)


class MapView(QWidget):
    """Full-size map of every photo matching the current query."""

    photo_selected = pyqtSignal(int)
    photo_activated = pyqtSignal(int)
    open_requested = pyqtSignal(int)
    explorer_requested = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("MapView")
        self._palette = theme_manager().palette
        self._total = 0
        self._fitted = False
        self._photo_ids: frozenset[int] = frozenset()

        self.map = MapWidget(self)
        self.map.photo_clicked.connect(self.photo_selected)
        self.map.photo_activated.connect(self.photo_activated)
        self.map.view_changed.connect(self._on_view_changed)
        self.map.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.map.customContextMenuRequested.connect(self._on_context_menu)

        self.badge = QLabel("", self)
        self.badge.setObjectName("MapBadge")
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.toolbar = QFrame(self)
        self.toolbar.setObjectName("MapToolbar")
        tools = QVBoxLayout(self.toolbar)
        tools.setContentsMargins(4, 4, 4, 4)
        tools.setSpacing(4)

        self.zoom_in_btn = self._tool_button("Приблизить")
        self.zoom_in_btn.clicked.connect(self.map.zoom_in)
        self.zoom_out_btn = self._tool_button("Отдалить")
        self.zoom_out_btn.clicked.connect(self.map.zoom_out)
        self.fit_btn = self._tool_button("Показать все фотографии")
        self.fit_btn.clicked.connect(self.fit_all)
        for button in (self.zoom_in_btn, self.zoom_out_btn, self.fit_btn):
            tools.addWidget(button)

        self._refresh_icons(theme_manager().palette)
        theme_manager().changed.connect(self._on_theme_changed)

    # -- construction helpers ---------------------------------------------
    def _tool_button(self, tooltip: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName("IconButton")
        button.setFixedSize(28, 28)
        button.setIconSize(QSize(14, 14))
        button.setToolTip(tooltip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self.zoom_in_btn.setIcon(icons.zoom_in_icon(palette.text))
        self.zoom_out_btn.setIcon(icons.zoom_out_icon(palette.text))
        self.fit_btn.setIcon(icons.fullscreen_icon(palette.text))

    # -- public API --------------------------------------------------------
    def set_photos(self, photos) -> None:
        """Show *photos* (those without coordinates are simply not plotted)."""
        photos = list(photos)
        self._total = len(photos)
        ids = frozenset(photo.id for photo in photos)
        changed = ids != self._photo_ids
        self._photo_ids = ids
        self.map.set_photos(photos)
        if self.map.photo_count():
            self.map.set_hint("")
            if self.isVisible() and (
                not self._fitted
                or (changed and not self.map.has_marker_in_view())
            ):
                # First show or a filtered set that landed off-screen.
                self.map.fit_all()
                self._fitted = True
        else:
            self.map.set_hint(_EMPTY_HINT)
            self._fitted = False
        self._update_badge()

    def set_selected(self, photo_id: Optional[int]) -> None:
        self.map.set_selected(photo_id)

    def selected_id(self) -> Optional[int]:
        return self.map.selected_id()

    def fit_all(self) -> None:
        if self.map.photo_count():
            self.map.fit_all()
            self._fitted = True

    def photo_count(self) -> int:
        return self.map.photo_count()

    # -- events ------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        self._position_overlays()
        self._raise_overlays()
        if not self._fitted and self.map.photo_count():
            self.map.fit_all()
            self._fitted = True

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self.map.setGeometry(0, 0, self.width(), self.height())
        self._position_overlays()
        self._raise_overlays()

    def _position_overlays(self) -> None:
        button = self.map.open_button_rect()
        self.toolbar.adjustSize()
        # On a short map the vertical toolbar would cover the mandatory Yandex
        # logo/terms in the bottom-right corner; the mouse wheel still zooms.
        self.toolbar.setVisible(self.height() >= 200)
        toolbar_x = max(0, self.width() - self.toolbar.width() - 14)
        toolbar_y = 14
        if toolbar_x <= button.right() + 6:
            # Very narrow map: keep the toolbar below the mandatory button.
            toolbar_y = int(button.bottom()) + 6
        self.toolbar.move(toolbar_x, toolbar_y)

        self.badge.adjustSize()
        badge_y = int(button.bottom()) + 6
        self.badge.move(
            14, max(0, min(badge_y, self.height() - self.badge.height()))
        )

    def _raise_overlays(self) -> None:
        self.toolbar.raise_()
        self.badge.raise_()

    # -- internals ---------------------------------------------------------
    def _update_badge(self) -> None:
        mapped = self.map.photo_count()
        if mapped == self._total:
            text = f"На карте: {mapped}"
        else:
            text = f"На карте: {mapped} из {self._total}"
        self.badge.setText(text)
        self.badge.adjustSize()

    def _on_view_changed(self, latitude: float, longitude: float, zoom: int) -> None:
        save_last_view(latitude, longitude, zoom)

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        self._palette = palette
        self._refresh_icons(palette)

    def _on_context_menu(self, pos: QPoint) -> None:
        photo_id = self.map.photo_at(pos)
        if photo_id is None:
            return
        menu = QMenu(self)
        open_action = QAction("Открыть", menu)
        open_action.triggered.connect(lambda: self.open_requested.emit(photo_id))
        folder_action = QAction("Показать в папке", menu)
        folder_action.triggered.connect(lambda: self.explorer_requested.emit(photo_id))
        menu.addAction(open_action)
        menu.addAction(folder_action)
        menu.exec(self.map.mapToGlobal(pos))

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt naming)
        return QSize(800, 600)


__all__ = ["MapView"]
