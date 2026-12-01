"""Right-hand filter panel (shooting date range and camera model)."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QDate, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .theme import ThemeConfig, ThemePalette, theme_manager

#: Sentinel values for the date editors: showing the minimum date renders the
#: "special value text" (an em dash) instead of a real date.
_MIN_DATE = QDate(1900, 1, 1)
_DEFAULT_FROM = QDate(1990, 1, 1)


class FilterPanel(QWidget):
    """Collects filter criteria and emits :attr:`changed` when they change."""

    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._loading = False
        self._palette = theme_manager().palette

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(6)
        self._header_icon = QLabel()
        header.addWidget(self._header_icon)
        title = QLabel("ФИЛЬТРЫ")
        title.setObjectName("SectionTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.reset_btn = QPushButton("Сбросить")
        self.reset_btn.setObjectName("CompactGhost")
        self.reset_btn.setToolTip("Сбросить все фильтры")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self.reset)
        header.addWidget(self.reset_btn)
        root.addLayout(header)

        # --- date range ---------------------------------------------------
        date_card, date_layout = self._card()
        date_hdr, self._date_icon = self._group_label("Дата съёмки")
        date_layout.addLayout(date_hdr)

        from_row = QHBoxLayout()
        from_row.setSpacing(8)
        self.enable_from = QCheckBox("С")
        self.enable_from.setFixedWidth(44)
        self.enable_from.toggled.connect(self._on_from_toggled)
        self.date_from = self._make_date_edit()
        from_row.addWidget(self.enable_from)
        from_row.addWidget(self.date_from, 1)
        date_layout.addLayout(from_row)

        to_row = QHBoxLayout()
        to_row.setSpacing(8)
        self.enable_to = QCheckBox("По")
        self.enable_to.setFixedWidth(44)
        self.enable_to.toggled.connect(self._on_to_toggled)
        self.date_to = self._make_date_edit()
        to_row.addWidget(self.enable_to)
        to_row.addWidget(self.date_to, 1)
        date_layout.addLayout(to_row)
        root.addWidget(date_card)

        # --- camera -------------------------------------------------------
        camera_card, camera_layout = self._card()
        camera_hdr, self._camera_icon = self._group_label("Камера")
        camera_layout.addLayout(camera_hdr)
        self.camera = QComboBox()
        self.camera.addItem("Любая", None)
        self.camera.currentIndexChanged.connect(self._emit)
        camera_layout.addWidget(self.camera)
        root.addWidget(camera_card)

        root.addStretch(1)

        self._refresh_icons(theme_manager().palette)
        theme_manager().changed.connect(self._on_theme_changed)

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self._header_icon.setPixmap(
            icons.filter_icon(palette.muted).pixmap(QSize(14, 14))
        )
        self._date_icon.setPixmap(
            icons.calendar_icon(palette.muted).pixmap(QSize(14, 14))
        )
        self._camera_icon.setPixmap(
            icons.camera_icon(palette.muted).pixmap(QSize(14, 14))
        )

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        if palette is self._palette:
            return
        self._palette = palette
        self._refresh_icons(palette)

    # -- construction helpers ---------------------------------------------
    @staticmethod
    def _card() -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("FilterCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(11, 9, 11, 10)
        layout.setSpacing(7)
        return card, layout

    @staticmethod
    def _group_label(text: str) -> tuple[QHBoxLayout, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(6)
        icon_label = QLabel()
        row.addWidget(icon_label)
        label = QLabel(text)
        label.setObjectName("Muted")
        row.addWidget(label)
        row.addStretch(1)
        return row, icon_label

    def _make_date_edit(self) -> QDateEdit:
        edit = QDateEdit()
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd.MM.yyyy")
        edit.setDateRange(_MIN_DATE, QDate(2999, 12, 31))
        edit.setSpecialValueText("—")
        # Start at the minimum so the editor shows "—" while disabled.
        edit.setDate(_MIN_DATE)
        edit.setEnabled(False)
        edit.dateChanged.connect(self._emit)
        return edit

    # -- public API --------------------------------------------------------
    def set_camera_models(self, models: list[str]) -> None:
        self._loading = True
        current = self.camera.currentData()
        self.camera.clear()
        self.camera.addItem("Любая", None)
        for model in models:
            self.camera.addItem(model, model)
        idx = self.camera.findData(current)
        self.camera.setCurrentIndex(idx if idx >= 0 else 0)
        self._loading = False

    def values(self) -> dict:
        return {
            "date_from": self.date_from.date().toString("yyyy-MM-dd")
            if self.enable_from.isChecked()
            else None,
            "date_to": self.date_to.date().toString("yyyy-MM-dd")
            if self.enable_to.isChecked()
            else None,
            "camera_model": self.camera.currentData(),
        }

    def reset(self) -> None:
        self._loading = True
        self.enable_from.setChecked(False)
        self.enable_to.setChecked(False)
        self.date_from.setDate(_MIN_DATE)
        self.date_to.setDate(_MIN_DATE)
        self.camera.setCurrentIndex(0)
        self._loading = False
        self._emit()

    # -- internals ---------------------------------------------------------
    def _on_from_toggled(self, checked: bool) -> None:
        self.date_from.setEnabled(checked)
        if checked and self.date_from.date() == _MIN_DATE:
            self._loading = True
            self.date_from.setDate(_DEFAULT_FROM)
            self._loading = False
        self._clamp_dates()
        self._emit()

    def _on_to_toggled(self, checked: bool) -> None:
        self.date_to.setEnabled(checked)
        if checked and self.date_to.date() == _MIN_DATE:
            self._loading = True
            self.date_to.setDate(QDate.currentDate())
            self._loading = False
        self._clamp_dates()
        self._emit()

    def _clamp_dates(self) -> None:
        if self.enable_from.isChecked() and self.enable_to.isChecked():
            if self.date_from.date() > self.date_to.date():
                self._loading = True
                self.date_to.setDate(self.date_from.date())
                self._loading = False

    def _emit(self) -> None:
        if not self._loading:
            self.changed.emit()
