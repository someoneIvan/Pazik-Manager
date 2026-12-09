"""Dialogs for vehicle cards: editing a card and linking vehicles to a photo."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.catalog import Catalog
from core.models import VEHICLE_STATUSES, VEHICLE_TYPES, Photo, Vehicle

from . import icons
from .glass import apply_win11_window_chrome
from .theme import theme_manager

#: Human labels for the shared transport-type vocabulary.
TYPE_LABELS: dict[str, str] = {
    "bus": "Автобус",
    "tram": "Трамвай",
    "trolleybus": "Троллейбус",
    "metro": "Метро",
    "train": "Поезд (ж/д)",
    "train_suburban": "Пригородный поезд",
    "train_long_distance": "Поезд дальнего следования",
    "monorail": "Монорельс",
    "funicular": "Фуникулёр",
    "cable_car": "Канатная дорога",
    "water": "Водный транспорт",
    "other": "Другое",
}

STATUS_LABELS: dict[str, str] = {
    "active": "В эксплуатации",
    "withdrawn": "Списан",
    "sold": "Продан",
    "scrapped": "Утилизирован",
    "unknown": "Неизвестно",
}


def vehicle_label(vehicle: Vehicle) -> str:
    """Short one-line caption used in lists, chips and menus."""
    label = f"№ {vehicle.fleet_number}"
    if vehicle.model_name:
        label += f" · {vehicle.model_name}"
    return label


def _type_label(vehicle_type: str) -> str:
    return TYPE_LABELS.get(vehicle_type, vehicle_type)


class _ThemedDialog(QDialog):
    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        apply_win11_window_chrome(self, theme_manager().config.is_dark)


class VehicleCardDialog(_ThemedDialog):
    """Create or edit a single vehicle card, including its number history.

    Model and depot are editable combo boxes: picking an existing entry reuses
    it, typing a new name creates the record on save.  The type combo is only
    consulted when a *new* model has to be created.
    """

    def __init__(
        self,
        catalog: Catalog,
        vehicle: Optional[Vehicle] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.catalog = catalog
        self.vehicle = vehicle
        self.setWindowTitle(
            "Карточка техники" if vehicle is None else f"Карточка: {vehicle_label(vehicle)}"
        )
        self.resize(480, 640)

        # Number history entries: dicts with optional ``id`` for existing rows.
        self._numbers: list[dict] = []
        self._removed_number_ids: list[int] = []
        if vehicle is not None:
            for n in catalog.list_vehicle_numbers(vehicle.id):
                self._numbers.append(
                    {
                        "id": n.id,
                        "fleet_number": n.fleet_number,
                        "valid_from": n.valid_from,
                        "valid_to": n.valid_to,
                    }
                )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.fleet_number = QLineEdit(vehicle.fleet_number if vehicle else "")
        self.fleet_number.setPlaceholderText("Например, 1234 или ЭП20-045")
        form.addRow("Бортовой номер*", self.fleet_number)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.addItem("— без модели —", None)
        self._model_names: dict[str, int] = {}
        for model in catalog.list_vehicle_models():
            text = f"{model.name} · {_type_label(model.vehicle_type)}"
            self.model_combo.addItem(text, model.id)
            self._model_names[text] = model.id
            self._model_names[model.name] = model.id
        if vehicle is not None and vehicle.model_id is not None:
            index = self.model_combo.findData(vehicle.model_id)
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
        form.addRow("Модель", self.model_combo)

        self.type_combo = QComboBox()
        for vehicle_type in VEHICLE_TYPES:
            self.type_combo.addItem(_type_label(vehicle_type), vehicle_type)
        self.type_combo.setToolTip("Используется, если введена новая модель")
        form.addRow("Тип новой модели", self.type_combo)

        self.depot_combo = QComboBox()
        self.depot_combo.setEditable(True)
        self.depot_combo.addItem("— без парка —", None)
        self._depot_names: dict[str, int] = {}
        for depot in catalog.list_depots():
            text = depot.name
            if depot.group_name:
                text = f"{depot.group_name} · {text}"
            self.depot_combo.addItem(text, depot.id)
            self._depot_names[text] = depot.id
            self._depot_names[depot.name] = depot.id
        if vehicle is not None and vehicle.depot_id is not None:
            index = self.depot_combo.findData(vehicle.depot_id)
            if index >= 0:
                self.depot_combo.setCurrentIndex(index)
        form.addRow("Парк / предприятие", self.depot_combo)

        self.vin = QLineEdit(vehicle.vin or "" if vehicle else "")
        self.vin.setPlaceholderText("Заводской / серийный номер (необязательно)")
        form.addRow("VIN / серийный", self.vin)

        city_row = QWidget()
        city_layout = QHBoxLayout(city_row)
        city_layout.setContentsMargins(0, 0, 0, 0)
        city_layout.setSpacing(8)
        self.city = QLineEdit(vehicle.city or "" if vehicle else "")
        self.city.setPlaceholderText("Город эксплуатации")
        city_layout.addWidget(self.city, 1)
        self.city_confirmed = QCheckBox("точно")
        self.city_confirmed.setToolTip(
            "Отметьте, если город указан намеренно, а не «пока неизвестен»"
        )
        self.city_confirmed.setChecked(bool(vehicle and vehicle.city_confirmed))
        city_layout.addWidget(self.city_confirmed)
        form.addRow("Город", city_row)

        years_row = QWidget()
        years_layout = QHBoxLayout(years_row)
        years_layout.setContentsMargins(0, 0, 0, 0)
        years_layout.setSpacing(8)
        self.year_built = QLineEdit(
            str(vehicle.year_built) if vehicle and vehicle.year_built else ""
        )
        self.year_built.setPlaceholderText("построен")
        self.year_built.setMaximumWidth(90)
        years_layout.addWidget(self.year_built)
        self.year_withdrawn = QLineEdit(
            str(vehicle.year_withdrawn)
            if vehicle and vehicle.year_withdrawn is not None
            else ""
        )
        self.year_withdrawn.setPlaceholderText("списан")
        self.year_withdrawn.setMaximumWidth(90)
        years_layout.addWidget(self.year_withdrawn)
        self.status_combo = QComboBox()
        for status in VEHICLE_STATUSES:
            self.status_combo.addItem(STATUS_LABELS[status], status)
        if vehicle is not None:
            index = self.status_combo.findData(vehicle.status)
            if index >= 0:
                self.status_combo.setCurrentIndex(index)
        years_layout.addWidget(self.status_combo, 1)
        form.addRow("Годы / статус", years_row)

        self.notes = QPlainTextEdit(vehicle.notes or "" if vehicle else "")
        self.notes.setPlaceholderText("Заметки: модернизации, особенности, источники…")
        self.notes.setMaximumHeight(80)
        form.addRow("Заметки", self.notes)

        root.addLayout(form)

        # --- historic numbers ------------------------------------------------
        numbers_box = QGroupBox("История бортовых номеров")
        numbers_layout = QVBoxLayout(numbers_box)
        numbers_layout.setSpacing(6)
        self.numbers_list = QListWidget()
        self.numbers_list.setMaximumHeight(110)
        numbers_layout.addWidget(self.numbers_list)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.new_number = QLineEdit()
        self.new_number.setPlaceholderText("номер")
        add_row.addWidget(self.new_number, 2)
        self.new_from = QLineEdit()
        self.new_from.setPlaceholderText("с (2008)")
        add_row.addWidget(self.new_from, 1)
        self.new_to = QLineEdit()
        self.new_to.setPlaceholderText("по (2014)")
        add_row.addWidget(self.new_to, 1)
        self.add_number_btn = QPushButton("+")
        self.add_number_btn.setFixedWidth(28)
        self.add_number_btn.setToolTip("Добавить номер в историю")
        self.add_number_btn.clicked.connect(self._on_add_number)
        add_row.addWidget(self.add_number_btn)
        self.remove_number_btn = QPushButton("−")
        self.remove_number_btn.setFixedWidth(28)
        self.remove_number_btn.setToolTip("Убрать выбранный номер")
        self.remove_number_btn.clicked.connect(self._on_remove_number)
        add_row.addWidget(self.remove_number_btn)
        numbers_layout.addLayout(add_row)
        root.addWidget(numbers_box)
        self._reload_numbers()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    # -- number history ------------------------------------------------------
    @staticmethod
    def _number_text(entry: dict) -> str:
        text = entry["fleet_number"]
        start, end = entry.get("valid_from"), entry.get("valid_to")
        if start or end:
            text += f"  ({start or '…'} — {end or '…'})"
        return text

    def _reload_numbers(self) -> None:
        self.numbers_list.clear()
        for entry in self._numbers:
            item = QListWidgetItem(self._number_text(entry))
            self.numbers_list.addItem(item)

    def _on_add_number(self) -> None:
        number = self.new_number.text().strip()
        if not number:
            return
        entry = {
            "fleet_number": number,
            "valid_from": self.new_from.text().strip() or None,
            "valid_to": self.new_to.text().strip() or None,
        }
        self._numbers.append(entry)
        self.new_number.clear()
        self.new_from.clear()
        self.new_to.clear()
        self._reload_numbers()

    def _on_remove_number(self) -> None:
        row = self.numbers_list.currentRow()
        if row < 0 or row >= len(self._numbers):
            return
        entry = self._numbers.pop(row)
        if entry.get("id") is not None:
            self._removed_number_ids.append(entry["id"])
        self._reload_numbers()

    # -- saving --------------------------------------------------------------
    def _resolve_model_id(self) -> Optional[int]:
        text = self.model_combo.currentText().strip()
        if not text or text == "— без модели —":
            return None
        existing = self._model_names.get(text)
        if existing is not None:
            return existing
        model = self.catalog.create_vehicle_model(
            text, self.type_combo.currentData()
        )
        return model.id

    def _resolve_depot_id(self) -> Optional[int]:
        text = self.depot_combo.currentText().strip()
        if not text or text == "— без парка —":
            return None
        existing = self._depot_names.get(text)
        if existing is not None:
            return existing
        depot = self.catalog.create_depot(text, city=self.city.text().strip() or None)
        return depot.id

    @staticmethod
    def _parse_year(edit: QLineEdit, label: str) -> Optional[int]:
        text = edit.text().strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            raise ValueError(f"Поле «{label}» должно содержать год числом.")

    def accept(self) -> None:
        number = self.fleet_number.text().strip()
        if not number:
            QMessageBox.warning(self, "Карточка техники", "Укажите бортовой номер.")
            return
        try:
            year_built = self._parse_year(self.year_built, "построен")
            year_withdrawn = self._parse_year(self.year_withdrawn, "списан")
        except ValueError as exc:
            QMessageBox.warning(self, "Карточка техники", str(exc))
            return

        fields = dict(
            model_id=self._resolve_model_id(),
            depot_id=self._resolve_depot_id(),
            fleet_number=number,
            vin=self.vin.text().strip() or None,
            city=self.city.text().strip() or None,
            city_confirmed=self.city_confirmed.isChecked(),
            year_built=year_built,
            year_withdrawn=year_withdrawn,
            status=self.status_combo.currentData(),
            notes=self.notes.toPlainText().strip() or None,
        )
        if self.vehicle is None:
            self.vehicle = self.catalog.create_vehicle(**fields)
        else:
            self.catalog.update_vehicle(self.vehicle.id, **fields)

        for number_id in self._removed_number_ids:
            self.catalog.delete_vehicle_number(number_id)
        existing = {
            n.fleet_number
            for n in self.catalog.list_vehicle_numbers(self.vehicle.id)
        }
        for entry in self._numbers:
            if entry.get("id") is None and entry["fleet_number"] not in existing:
                self.catalog.add_vehicle_number(
                    self.vehicle.id,
                    entry["fleet_number"],
                    valid_from=entry.get("valid_from"),
                    valid_to=entry.get("valid_to"),
                )
        super().accept()


class VehicleAssignDialog(_ThemedDialog):
    """Link vehicles to a photo: check cards, create missing ones on the fly."""

    def __init__(self, catalog: Catalog, photo: Photo, parent=None):
        super().__init__(parent)
        self.catalog = catalog
        self.photo = photo
        self.setWindowTitle("Техника на снимке")
        self.resize(440, 540)

        linked = catalog.get_photo_vehicles(photo.id)
        self._checked: set[int] = {v.id for v in linked}
        self._roles: dict[int, Optional[str]] = {v.id: v.photo_role for v in linked}
        self._checks: dict[int, QCheckBox] = {}
        self._entries: list[tuple[QGroupBox, list[tuple[QCheckBox, str]]]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        title = QLabel(f"Техника на «{photo.file_name}»")
        title.setObjectName("DialogTitle")
        title.setWordWrap(True)
        root.addWidget(title)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Номер, модель, парк, старый номер…")
        self._clear_action = self.search.addAction(
            icons.clear_icon(), QLineEdit.ActionPosition.TrailingPosition
        )
        self._clear_action.setVisible(False)
        self._clear_action.triggered.connect(self.search.clear)
        self.search.textChanged.connect(
            lambda text: self._clear_action.setVisible(bool(text))
        )
        self.search.textChanged.connect(self._apply_filter)
        root.addWidget(self.search)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self._content = QWidget()
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(8)
        self.scroll.setWidget(self._content)
        root.addWidget(self.scroll, 1)

        new_row = QHBoxLayout()
        new_row.addStretch(1)
        self.new_vehicle_btn = QPushButton("Новая карточка…")
        self.new_vehicle_btn.setObjectName("Ghost")
        self.new_vehicle_btn.clicked.connect(self._on_new_vehicle)
        new_row.addWidget(self.new_vehicle_btn)
        root.addLayout(new_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._rebuild()

    # -- content -----------------------------------------------------------
    def _rebuild(self) -> None:
        if self._checks:
            self._checked = self._selected_ids()
        self._checks.clear()
        self._entries.clear()
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        groups: dict[str, list[Vehicle]] = {}
        for vehicle in self.catalog.list_vehicles():
            key = vehicle.depot_name or vehicle.city or "Без парка"
            groups.setdefault(key, []).append(vehicle)

        for key in sorted(groups):
            box = QGroupBox(key)
            inner = QVBoxLayout(box)
            inner.setSpacing(3)
            entries: list[tuple[QCheckBox, str]] = []
            for vehicle in groups[key]:
                cb = QCheckBox(vehicle_label(vehicle))
                cb.setChecked(vehicle.id in self._checked)
                self._checks[vehicle.id] = cb
                inner.addWidget(cb)
                entries.append((cb, vehicle_label(vehicle).lower()))
            self._entries.append((box, entries))
            self._content_layout.addWidget(box)

        if not groups:
            hint = QLabel("Карточек пока нет. Нажмите «Новая карточка…».")
            hint.setObjectName("Muted")
            self._content_layout.addWidget(hint)

        self._content_layout.addStretch(1)
        self._apply_filter(self.search.text())

    def _selected_ids(self) -> set[int]:
        return {vid for vid, cb in self._checks.items() if cb.isChecked()}

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for box, entries in self._entries:
            visible = 0
            for cb, name in entries:
                match = not needle or needle in name
                cb.setVisible(match)
                if match:
                    visible += 1
            box.setVisible(visible > 0)

    # -- actions -----------------------------------------------------------
    def _on_new_vehicle(self) -> None:
        dialog = VehicleCardDialog(self.catalog, parent=self)
        if dialog.exec() and dialog.vehicle is not None:
            self._checked = self._selected_ids() | {dialog.vehicle.id}
            self._rebuild()

    def accept(self) -> None:
        assignments = [
            (vehicle_id, self._roles.get(vehicle_id))
            for vehicle_id in sorted(self._selected_ids())
        ]
        self.catalog.set_photo_vehicles(self.photo.id, assignments)
        super().accept()
