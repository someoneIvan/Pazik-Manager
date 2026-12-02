"""Geotag editor dialog.

A larger map with the coordinate fields underneath; the compact editor in the
photo panel opens this dialog for fine-grained work.
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.geo import is_valid, parse_coordinates

from . import icons
from .glass import apply_win11_window_chrome
from .map_widget import MapWidget, load_last_view, save_last_view
from .theme import theme_manager


class GeoTagDialog(QDialog):
    """Pick a point on the map, enter coordinates directly or paste a link."""

    def __init__(
        self,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._result: Optional[tuple[float, float]] = None
        has_point = is_valid(latitude, longitude)
        self.setWindowTitle("Геометка")
        self.setModal(True)
        self.setMinimumWidth(660)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        pin = QLabel()
        pin.setPixmap(icons.pin_icon().pixmap(QSize(22, 22)))
        header.addWidget(pin, 0, Qt.AlignmentFlag.AlignTop)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Координаты фотографии")
        title.setObjectName("DialogTitle")
        titles.addWidget(title)
        hint = QLabel(
            "Нажмите на карту, вставьте ссылку или введите координаты "
            "«55.7558, 37.6173»."
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        titles.addWidget(hint)
        header.addLayout(titles, 1)
        root.addLayout(header)

        self.map = MapWidget(self)
        self.map.setMinimumHeight(320)
        self.map.set_hint("Нажмите на карту,\nчтобы указать место")
        if has_point:
            self.map.set_center(float(latitude), float(longitude), 15)
            self.map.set_marker(latitude, longitude)
        else:
            last_lat, last_lon, last_zoom = load_last_view()
            self.map.set_center(last_lat, last_lon, last_zoom)
        self.map.picked.connect(self._on_map_picked)
        self.map.pick_cancelled.connect(self.reject)
        root.addWidget(self.map)

        # Clicks anywhere on the map choose the point.
        self.map.begin_pick(
            float(latitude) if has_point else None,
            float(longitude) if has_point else None,
        )

        root.addWidget(self._caption("Ссылка или координаты"))
        self.paste_edit = QLineEdit()
        self.paste_edit.setPlaceholderText("https://…  или  55.7558, 37.6173")
        # Parse when the user leaves the field, not on every keystroke: partial
        # input such as "55.7558, 3" would otherwise overwrite the fields.
        self.paste_edit.editingFinished.connect(self._apply_paste)
        root.addWidget(self.paste_edit)

        self.lat_edit = QLineEdit()
        self.lat_edit.setPlaceholderText("55.755800")
        self.lon_edit = QLineEdit()
        self.lon_edit.setPlaceholderText("37.617300")
        if has_point:
            self.lat_edit.setText(f"{latitude:.6f}")
            self.lon_edit.setText(f"{longitude:.6f}")
        self.lat_edit.editingFinished.connect(self._sync_map_from_fields)
        self.lon_edit.editingFinished.connect(self._sync_map_from_fields)

        coords = QHBoxLayout()
        coords.setSpacing(10)
        coords.addLayout(self._field("Широта", self.lat_edit))
        coords.addLayout(self._field("Долгота", self.lon_edit))
        root.addLayout(coords)

        self.error_label = QLabel("")
        self.error_label.setObjectName("ErrorText")
        self.error_label.setWordWrap(True)
        root.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Отмена")
        cancel.setObjectName("Ghost")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = QPushButton("Сохранить")
        save.setObjectName("Primary")
        save.setDefault(True)
        save.clicked.connect(self._on_save)
        buttons.addWidget(save)
        root.addLayout(buttons)

        self.lat_edit.setFocus()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        cfg = theme_manager().config
        apply_win11_window_chrome(self, cfg.is_dark, cfg.effective_glass)

    # -- results -----------------------------------------------------------
    def coordinates(self) -> Optional[tuple[float, float]]:
        return self._result

    # -- internals ---------------------------------------------------------
    def _field(self, title: str, edit: QLineEdit) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(4)
        column.addWidget(self._caption(title))
        column.addWidget(edit)
        return column

    @staticmethod
    def _caption(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("Muted")
        return label

    def _apply_paste(self) -> bool:
        """Fill the latitude/longitude fields from the pasted text, if it parses."""
        parsed = parse_coordinates(self.paste_edit.text())
        if parsed is None:
            return False
        self.lat_edit.setText(f"{parsed[0]:.6f}")
        self.lon_edit.setText(f"{parsed[1]:.6f}")
        self.map.set_center(parsed[0], parsed[1], 15)
        self.map.set_draft(*parsed)
        self._set_error("")
        return True

    def _sync_map_from_fields(self) -> None:
        """Move the map to manually typed coordinates, when they are valid."""
        try:
            latitude = float(self.lat_edit.text().strip().replace(",", "."))
            longitude = float(self.lon_edit.text().strip().replace(",", "."))
        except ValueError:
            return
        if not is_valid(latitude, longitude):
            return
        self.map.set_center(latitude, longitude, max(self.map.zoom(), 13))
        self.map.set_draft(latitude, longitude)

    def _on_map_picked(self, latitude: float, longitude: float) -> None:
        self.lat_edit.setText(f"{latitude:.6f}")
        self.lon_edit.setText(f"{longitude:.6f}")
        self._set_error("")

    def _set_error(self, message: str) -> None:
        self.error_label.setText(message)

    def _read_coordinate(
        self, edit: QLineEdit, name: str, accusative: str
    ) -> Optional[float]:
        text = edit.text().strip().replace(",", ".")
        if not text:
            self._set_error(f"Укажите {accusative}.")
            edit.setFocus()
            return None
        try:
            return float(text)
        except ValueError:
            self._set_error(f"{name}: введите число.")
            edit.setFocus()
            return None

    def _on_save(self) -> None:
        pasted = self.paste_edit.text().strip()
        if pasted and not self._apply_paste():
            # Unreadable text is only an error when there are no fields to fall
            # back on; otherwise the typed coordinates are used.
            if not (self.lat_edit.text().strip() and self.lon_edit.text().strip()):
                self._set_error("Не удалось распознать ссылку или координаты.")
                self.paste_edit.setFocus()
                return

        latitude = self._read_coordinate(self.lat_edit, "Широта", "широту")
        if latitude is None:
            return
        longitude = self._read_coordinate(self.lon_edit, "Долгота", "долготу")
        if longitude is None:
            return
        if not is_valid(latitude, longitude):
            self._set_error(
                "Проверьте диапазоны: широта от −90 до 90, долгота от −180 до 180."
            )
            return
        self._result = (latitude, longitude)
        save_last_view(latitude, longitude, self.map.zoom())
        self.accept()
