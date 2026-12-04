"""Compact right-hand filter block (shooting date range and camera model)."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QDate, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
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
    """Collects filter criteria and emits :attr:`changed` when they change.

    The inspector is a single vertical rhythm: a header, a stacked date block
    and a camera block. Labels sit above their fields instead of stealing a
    narrow fixed column, which is what made the old two-column grid feel
    cramped at the 300 px panel width.
    """

    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("FilterPanel")
        self._loading = False
        self._palette = theme_manager().palette

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 11, 14, 12)
        root.setSpacing(9)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        title = QLabel("Фильтры")
        title.setObjectName("PanelTitle")
        header.addWidget(title)

        self.count_label = QLabel("0")
        self.count_label.setObjectName("FilterCount")
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count_label.setFixedHeight(16)
        self.count_label.setMinimumWidth(16)
        self.count_label.setToolTip("Активных фильтров")
        self.count_label.hide()
        header.addWidget(self.count_label)
        header.addStretch(1)

        self.reset_btn = QPushButton()
        self.reset_btn.setObjectName("PanelIconButton")
        self.reset_btn.setFixedSize(26, 26)
        self.reset_btn.setIconSize(QSize(14, 14))
        self.reset_btn.setToolTip("Сбросить фильтры")
        self.reset_btn.setAccessibleName("Сбросить фильтры")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self.reset)
        self.reset_btn.hide()
        header.addWidget(self.reset_btn)

        self.collapse_btn = QPushButton()
        self.collapse_btn.setObjectName("PanelIconButton")
        self.collapse_btn.setFixedSize(26, 26)
        self.collapse_btn.setIconSize(QSize(15, 15))
        self.collapse_btn.setToolTip("Свернуть фильтры")
        self.collapse_btn.setAccessibleName("Свернуть фильтры")
        self.collapse_btn.setCheckable(True)
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.toggled.connect(self._set_collapsed)
        header.addWidget(self.collapse_btn)
        root.addLayout(header)

        self._content = QWidget()
        self._content.setObjectName("FilterContent")
        content = QVBoxLayout(self._content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(6)

        date_caption = QLabel("Дата съёмки")
        date_caption.setObjectName("PanelSectionTitle")
        content.addWidget(date_caption)

        self.enable_from = QCheckBox("с")
        self.enable_from.setObjectName("FilterToggle")
        self.enable_from.setToolTip("Ограничить снизу")
        self.enable_from.setFixedWidth(34)
        self.enable_from.toggled.connect(self._on_from_toggled)
        self.date_from = self._make_date_edit("Нижняя граница даты съёмки")
        content.addLayout(self._date_row(self.enable_from, self.date_from))

        self.enable_to = QCheckBox("по")
        self.enable_to.setObjectName("FilterToggle")
        self.enable_to.setToolTip("Ограничить сверху")
        self.enable_to.setFixedWidth(34)
        self.enable_to.toggled.connect(self._on_to_toggled)
        self.date_to = self._make_date_edit("Верхняя граница даты съёмки")
        content.addLayout(self._date_row(self.enable_to, self.date_to))

        camera_caption = QLabel("Камера")
        camera_caption.setObjectName("PanelSectionTitle")
        content.addSpacing(2)
        content.addWidget(camera_caption)

        self.camera = QComboBox()
        self.camera.setObjectName("FilterCombo")
        self.camera.setFixedHeight(30)
        self.camera.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.camera.addItem("Любая", None)
        self.camera.currentIndexChanged.connect(self._emit)
        content.addWidget(self.camera)

        root.addWidget(self._content)

        self._refresh_icons(theme_manager().palette)
        theme_manager().changed.connect(self._on_theme_changed)
        self._update_state()

    @staticmethod
    def _date_row(toggle: QCheckBox, date_edit: QDateEdit) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(date_edit, 1)
        return row

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self.reset_btn.setIcon(icons.refresh_icon(palette.muted))
        self.collapse_btn.setIcon(
            icons.chevron_right_icon(palette.muted)
            if self.collapse_btn.isChecked()
            else icons.chevron_down_icon(palette.muted)
        )

    def _on_theme_changed(self, _config: ThemeConfig, palette: ThemePalette) -> None:
        if palette is self._palette:
            return
        self._palette = palette
        self._refresh_icons(palette)

    def _set_collapsed(self, collapsed: bool) -> None:
        self._content.setVisible(not collapsed)
        self.collapse_btn.setToolTip(
            "Развернуть фильтры" if collapsed else "Свернуть фильтры"
        )
        self.collapse_btn.setAccessibleName(
            "Развернуть фильтры" if collapsed else "Свернуть фильтры"
        )
        self._refresh_icons(self._palette)

    # -- construction helpers ---------------------------------------------
    def _make_date_edit(self, tooltip: str) -> QDateEdit:
        edit = QDateEdit()
        edit.setObjectName("FilterDate")
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd.MM.yyyy")
        edit.setDateRange(_MIN_DATE, QDate(2999, 12, 31))
        edit.setSpecialValueText("—")
        edit.setFixedHeight(30)
        edit.setMinimumWidth(100)
        edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        edit.setToolTip(tooltip)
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
        self._update_state()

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

    def _update_state(self) -> None:
        active = (
            int(self.enable_from.isChecked())
            + int(self.enable_to.isChecked())
            + int(self.camera.currentData() is not None)
        )
        self.reset_btn.setVisible(active > 0)
        self.count_label.setVisible(active > 0)
        if active:
            self.count_label.setText(str(active))
            self.count_label.setToolTip(f"Активных фильтров: {active}")

    def _emit(self) -> None:
        if not self._loading:
            self._update_state()
            self.changed.emit()
