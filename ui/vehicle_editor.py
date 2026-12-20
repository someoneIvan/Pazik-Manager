"""Dialogs for vehicle cards: editing a card and linking vehicles to a photo."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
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
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.catalog import Catalog
from core.models import Photo, Vehicle

from . import icons
from .glass import apply_win11_window_chrome
from .theme import theme_manager


def vehicle_label(vehicle: Vehicle) -> str:
    """Short one-line caption used in lists, chips and menus."""
    label = f"№ {vehicle.fleet_number}"
    if vehicle.model_name:
        label += f" · {vehicle.model_name}"
    return label


def _field(label_text: str, widget: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout()
    layout.setSpacing(6)
    label = QLabel(label_text)
    label.setObjectName("FieldLabel")
    layout.addWidget(label)
    layout.addWidget(widget)
    return layout


def _card(title_text: str, subtitle_text: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("DialogCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 16, 18, 18)
    layout.setSpacing(12)
    title = QLabel(title_text)
    title.setObjectName("Heading")
    layout.addWidget(title)
    if subtitle_text:
        subtitle = QLabel(subtitle_text)
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
    return card, layout


class _ThemedDialog(QDialog):
    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        apply_win11_window_chrome(self, theme_manager().config.is_dark)


class VehicleCardDialog(_ThemedDialog):
    """Create or edit a vehicle card and its historic fleet numbers."""

    def __init__(
        self,
        catalog: Catalog,
        vehicle: Optional[Vehicle] = None,
        parent: Optional[QWidget] = None,
        *,
        wanted: bool = False,
    ):
        super().__init__(parent)
        self.catalog = catalog
        self.vehicle = vehicle
        self.setWindowTitle(
            "Новая карточка техники"
            if vehicle is None
            else f"Карточка: {vehicle_label(vehicle)}"
        )
        self.setMinimumSize(540, 580)
        self.resize(640, 780)

        self._numbers: list[dict] = []
        self._removed_number_ids: list[int] = []
        if vehicle is not None:
            for number in catalog.list_vehicle_numbers(vehicle.id):
                self._numbers.append(
                    {
                        "id": number.id,
                        "fleet_number": number.fleet_number,
                        "valid_from": number.valid_from,
                        "valid_to": number.valid_to,
                    }
                )

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        title = QLabel("Новая карточка" if vehicle is None else vehicle_label(vehicle))
        title.setObjectName("DialogTitle")
        root.addWidget(title)
        subtitle = QLabel(
            "Сведения о единице техники для поиска и привязки к фотографиям."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 2, 0, 2)
        content_layout.setSpacing(14)
        self.scroll.setWidget(content)
        root.addWidget(self.scroll, 1)

        main_card, main_layout = _card(
            "Основные сведения", "Номер обязателен, остальные поля можно заполнить позже."
        )
        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)

        self.fleet_number = QLineEdit(vehicle.fleet_number if vehicle else "")
        self.fleet_number.setPlaceholderText("Например, 1234 или ЭП20-045")
        self.fleet_number.setClearButtonEnabled(True)
        form.addLayout(_field("Бортовой номер *", self.fleet_number), 0, 0)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setMinimumHeight(36)
        self.model_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.model_combo.setMinimumContentsLength(12)
        self.model_combo.addItem("— без модели —", None)
        self._model_names: dict[str, int] = {}
        for model in catalog.list_vehicle_models():
            text = model.name
            if model.manufacturer:
                text = f"{model.manufacturer} {text}"
            self.model_combo.addItem(text, model.id)
            self._model_names[text] = model.id
            self._model_names[model.name] = model.id
        self.model_combo.lineEdit().setPlaceholderText("Выберите или введите модель")
        if vehicle is not None and vehicle.model_id is not None:
            index = self.model_combo.findData(vehicle.model_id)
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
        form.addLayout(_field("Модель", self.model_combo), 0, 1)

        self.depot_combo = QComboBox()
        self.depot_combo.setEditable(True)
        self.depot_combo.setMinimumHeight(36)
        self.depot_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.depot_combo.setMinimumContentsLength(12)
        self.depot_combo.addItem("— без парка —", None)
        self._depot_names: dict[str, int] = {}
        for depot in catalog.list_depots():
            text = depot.name
            if depot.group_name:
                text = f"{depot.group_name} · {text}"
            self.depot_combo.addItem(text, depot.id)
            self._depot_names[text] = depot.id
            self._depot_names[depot.name] = depot.id
        self.depot_combo.lineEdit().setPlaceholderText("Выберите или введите парк")
        if vehicle is not None and vehicle.depot_id is not None:
            index = self.depot_combo.findData(vehicle.depot_id)
            if index >= 0:
                self.depot_combo.setCurrentIndex(index)
        form.addLayout(
            _field("Парк / предприятие", self.depot_combo),
            1,
            0,
            alignment=Qt.AlignmentFlag.AlignTop,
        )

        city_widget = QWidget()
        city_layout = QVBoxLayout(city_widget)
        city_layout.setContentsMargins(0, 0, 0, 0)
        city_layout.setSpacing(6)
        self.city = QLineEdit(vehicle.city or "" if vehicle else "")
        self.city.setPlaceholderText("Например, Москва")
        self.city.setClearButtonEnabled(True)
        city_layout.addWidget(self.city)
        self.city_confirmed = QCheckBox("Город указан точно")
        self.city_confirmed.setToolTip(
            "Отметьте, если город известен, а не указан предположительно"
        )
        self.city_confirmed.setChecked(bool(vehicle and vehicle.city_confirmed))
        city_layout.addWidget(self.city_confirmed)
        form.addLayout(
            _field("Город", city_widget),
            1,
            1,
            alignment=Qt.AlignmentFlag.AlignTop,
        )

        self.notes = QPlainTextEdit(vehicle.notes or "" if vehicle else "")
        self.notes.setPlaceholderText("Особенности, модернизации, источники…")
        self.notes.setMinimumHeight(76)
        self.notes.setMaximumHeight(96)
        form.addLayout(_field("Заметки", self.notes), 2, 0, 1, 2)
        main_layout.addLayout(form)

        self.wanted = QCheckBox("Хочу сфотографировать")
        self.wanted.setObjectName("VehicleWanted")
        self.wanted.setChecked(vehicle.is_wanted if vehicle is not None else wanted)
        self.wanted.setToolTip(
            "Добавить эту карточку в личный список целей для съёмки. "
            "Можно добавить и уже сфотографированную технику."
        )
        main_layout.addWidget(self.wanted)
        wanted_hint = QLabel(
            "Та же карточка, что и для фотографий. Отмечайте сфотографированное "
            "флажком в списке желаемого — его можно добавить снова, даже если "
            "фотографии уже есть."
        )
        wanted_hint.setObjectName("MutedSmall")
        wanted_hint.setWordWrap(True)
        wanted_hint.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        main_layout.addWidget(wanted_hint)
        content_layout.addWidget(main_card)

        history_card, history_layout = _card(
            "История бортовых номеров",
            "Добавьте прежние номера и периоды, чтобы старые снимки было проще найти.",
        )
        self.numbers_list = QListWidget()
        self.numbers_list.setObjectName("VehicleNumbers")
        self.numbers_list.setMinimumHeight(104)
        self.numbers_list.setMaximumHeight(140)
        self.numbers_list.setAlternatingRowColors(False)
        history_layout.addWidget(self.numbers_list)

        number_form = QGridLayout()
        number_form.setHorizontalSpacing(10)
        number_form.setVerticalSpacing(8)
        number_form.setColumnStretch(0, 2)
        number_form.setColumnStretch(1, 1)
        number_form.setColumnStretch(2, 1)
        self.new_number = QLineEdit()
        self.new_number.setPlaceholderText("Например, 0314")
        self.new_from = QLineEdit()
        self.new_from.setPlaceholderText("2001 или 2001-05")
        self.new_from.setMaxLength(10)
        self.new_to = QLineEdit()
        self.new_to.setPlaceholderText("2010 или 2010-12")
        self.new_to.setMaxLength(10)
        number_form.addLayout(_field("Номер", self.new_number), 0, 0)
        number_form.addLayout(_field("С", self.new_from), 0, 1)
        number_form.addLayout(_field("По", self.new_to), 0, 2)
        history_layout.addLayout(number_form)

        history_actions = QHBoxLayout()
        history_actions.setSpacing(8)
        self.add_number_btn = QPushButton("+ Добавить номер")
        self.add_number_btn.setObjectName("Ghost")
        self.add_number_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_number_btn.clicked.connect(self._on_add_number)
        self.add_number_btn.setEnabled(False)
        history_actions.addWidget(self.add_number_btn)
        history_actions.addStretch(1)
        self.remove_number_btn = QPushButton("Удалить выбранный")
        self.remove_number_btn.setObjectName("Ghost")
        self.remove_number_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_number_btn.clicked.connect(self._on_remove_number)
        self.remove_number_btn.setEnabled(False)
        history_actions.addWidget(self.remove_number_btn)
        history_layout.addLayout(history_actions)
        content_layout.addWidget(history_card)
        content_layout.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        self.cancel_btn = QPushButton("Отмена")
        self.cancel_btn.setObjectName("Ghost")
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.cancel_btn)
        self.save_btn = QPushButton("Создать карточку" if vehicle is None else "Сохранить")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setDefault(True)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self.accept)
        footer.addWidget(self.save_btn)
        root.addLayout(footer)

        self.new_number.textChanged.connect(
            lambda text: self.add_number_btn.setEnabled(bool(text.strip()))
        )
        self.new_number.returnPressed.connect(self._on_add_number)
        self.numbers_list.itemSelectionChanged.connect(self._update_history_actions)
        self._reload_numbers()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        self.model_combo.lineEdit().setCursorPosition(0)
        self.depot_combo.lineEdit().setCursorPosition(0)

    def _update_history_actions(self) -> None:
        self.remove_number_btn.setEnabled(self.numbers_list.currentRow() >= 0)

    @staticmethod
    def _number_text(entry: dict) -> str:
        text = entry["fleet_number"]
        start, end = entry.get("valid_from"), entry.get("valid_to")
        if start or end:
            text += f"   {start or '…'} — {end or '…'}"
        return text

    def _reload_numbers(self) -> None:
        self.numbers_list.clear()
        for entry in self._numbers:
            self.numbers_list.addItem(QListWidgetItem(self._number_text(entry)))
        if not self._numbers:
            item = QListWidgetItem("Прежние номера не добавлены")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.numbers_list.addItem(item)
        self._update_history_actions()

    def _on_add_number(self) -> None:
        number = self.new_number.text().strip()
        if not number:
            return
        start = self.new_from.text().strip() or None
        end = self.new_to.text().strip() or None
        if start and end and start > end:
            QMessageBox.warning(
                self,
                "История номеров",
                "Начало периода не может быть позже его окончания.",
            )
            return
        if any(
            entry["fleet_number"].casefold() == number.casefold()
            and entry.get("valid_from") == start
            and entry.get("valid_to") == end
            for entry in self._numbers
        ):
            QMessageBox.information(
                self, "История номеров", "Такой номер с этим периодом уже добавлен."
            )
            return
        self._numbers.append(
            {"fleet_number": number, "valid_from": start, "valid_to": end}
        )
        self.new_number.clear()
        self.new_from.clear()
        self.new_to.clear()
        self._reload_numbers()
        self.numbers_list.setCurrentRow(len(self._numbers) - 1)

    def _on_remove_number(self) -> None:
        row = self.numbers_list.currentRow()
        if row < 0 or row >= len(self._numbers):
            return
        entry = self._numbers.pop(row)
        if entry.get("id") is not None:
            self._removed_number_ids.append(entry["id"])
        self._reload_numbers()

    def _resolve_model_id(self) -> Optional[int]:
        text = self.model_combo.currentText().strip()
        if not text or text == "— без модели —":
            return None
        index = self.model_combo.currentIndex()
        if index >= 0 and self.model_combo.itemText(index) == text:
            selected = self.model_combo.itemData(index)
            if selected is not None:
                return int(selected)
        existing = self._model_names.get(text)
        if existing is not None:
            return existing
        return self.catalog.create_vehicle_model(text).id

    def _resolve_depot_id(self) -> Optional[int]:
        text = self.depot_combo.currentText().strip()
        if not text or text == "— без парка —":
            return None
        index = self.depot_combo.currentIndex()
        if index >= 0 and self.depot_combo.itemText(index) == text:
            selected = self.depot_combo.itemData(index)
            if selected is not None:
                return int(selected)
        existing = self._depot_names.get(text)
        if existing is not None:
            return existing
        depot = self.catalog.create_depot(text, city=self.city.text().strip() or None)
        return depot.id

    def accept(self) -> None:
        number = self.fleet_number.text().strip()
        if not number:
            QMessageBox.warning(self, "Карточка техники", "Укажите бортовой номер.")
            self.fleet_number.setFocus()
            return

        fields = dict(
            model_id=self._resolve_model_id(),
            depot_id=self._resolve_depot_id(),
            fleet_number=number,
            city=self.city.text().strip() or None,
            city_confirmed=self.city_confirmed.isChecked(),
            notes=self.notes.toPlainText().strip() or None,
        )
        wanted = self.wanted.isChecked()
        if self.vehicle is None:
            self.vehicle = self.catalog.create_vehicle(**fields, wanted=wanted)
        else:
            was_wanted = self.vehicle.is_wanted
            self.catalog.update_vehicle(self.vehicle.id, **fields)
            if wanted != was_wanted:
                self.vehicle = self.catalog.set_vehicle_wanted(
                    self.vehicle.id, wanted
                )
            else:
                self.vehicle = self.catalog.get_vehicle(self.vehicle.id)

        for number_id in self._removed_number_ids:
            self.catalog.delete_vehicle_number(number_id)
        existing = {
            item.fleet_number
            for item in self.catalog.list_vehicle_numbers(self.vehicle.id)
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


class DepotManagerDialog(_ThemedDialog):
    """Create, rename and delete depots together with their group and city."""

    def __init__(self, catalog: Catalog, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.catalog = catalog
        self.changed = False
        self._current_id: Optional[int] = None
        self.setWindowTitle("Депо и города")
        self.resize(560, 540)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        card, card_layout = _card(
            "Депо и города",
            "Парк или предприятие, его группа (например, Мосгортранс) и город. "
            "Переименование и удаление сохраняют карточки техники.",
        )

        self.list = QListWidget()
        self.list.setObjectName("VehicleNumbers")
        self.list.itemSelectionChanged.connect(self._on_select)
        card_layout.addWidget(self.list, 1)

        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(10)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Например, 5-й автобусный парк")
        self.group_edit = QLineEdit()
        self.group_edit.setPlaceholderText("Например, Мосгортранс")
        self.city_edit = QLineEdit()
        self.city_edit.setPlaceholderText("Например, Москва")
        form.addLayout(_field("Название депо", self.name_edit), 0, 0, 1, 2)
        form.addLayout(_field("Группа / предприятие", self.group_edit), 1, 0)
        form.addLayout(_field("Город", self.city_edit), 1, 1)
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)
        card_layout.addLayout(form)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.new_btn = QPushButton("+ Новое депо")
        self.new_btn.setObjectName("Ghost")
        self.new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_btn.clicked.connect(self._on_new)
        actions.addWidget(self.new_btn)
        self.delete_btn = QPushButton("Удалить")
        self.delete_btn.setObjectName("Ghost")
        self.delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_btn.clicked.connect(self._on_delete)
        actions.addWidget(self.delete_btn)
        actions.addStretch(1)
        self.save_btn = QPushButton("Сохранить")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self._on_save)
        actions.addWidget(self.save_btn)
        card_layout.addLayout(actions)

        root.addWidget(card, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Закрыть")
        close_btn.setObjectName("Ghost")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        self.reload()

    @staticmethod
    def _depot_title(depot) -> str:
        title = f"{depot.group_name} · {depot.name}" if depot.group_name else depot.name
        if depot.city:
            title += f" ({depot.city})"
        if depot.vehicle_count:
            title += f" — {depot.vehicle_count} ед."
        return title

    def reload(self, keep_id: Optional[int] = None) -> None:
        if keep_id is None:
            keep_id = self._current_id
        self.list.blockSignals(True)
        self.list.clear()
        selected_row = -1
        for row, depot in enumerate(self.catalog.list_depots()):
            item = QListWidgetItem(self._depot_title(depot))
            item.setData(Qt.ItemDataRole.UserRole, depot.id)
            self.list.addItem(item)
            if depot.id == keep_id:
                selected_row = row
        self.list.blockSignals(False)
        if selected_row >= 0:
            self.list.setCurrentRow(selected_row)
        else:
            self._on_new()

    def _on_select(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        depot = self.catalog.get_depot(int(item.data(Qt.ItemDataRole.UserRole)))
        self._current_id = depot.id
        self.name_edit.setText(depot.name)
        self.group_edit.setText(depot.group_name or "")
        self.city_edit.setText(depot.city or "")
        self.delete_btn.setEnabled(True)

    def _on_new(self) -> None:
        self.list.blockSignals(True)
        self.list.clearSelection()
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        self._current_id = None
        self.name_edit.clear()
        self.group_edit.clear()
        self.city_edit.clear()
        self.delete_btn.setEnabled(False)
        self.name_edit.setFocus()

    def _on_save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Депо и города", "Укажите название депо.")
            self.name_edit.setFocus()
            return
        city = self.city_edit.text().strip() or None
        group = self.group_edit.text().strip() or None
        if self._current_id is None:
            for depot in self.catalog.list_depots():
                if (
                    depot.name.casefold() == name.casefold()
                    and (depot.city or "").casefold() == (city or "").casefold()
                ):
                    self._current_id = depot.id
                    break
        if self._current_id is None:
            depot = self.catalog.create_depot(name, city=city, group_name=group)
            self._current_id = depot.id
        else:
            self.catalog.update_depot(
                self._current_id, name=name, city=city, group_name=group
            )
        self.changed = True
        self.reload(keep_id=self._current_id)

    def _on_delete(self) -> None:
        if self._current_id is None:
            return
        depot = self.catalog.get_depot(self._current_id)
        confirm = QMessageBox.question(
            self,
            "Удалить депо",
            f"Удалить «{depot.name}»?\n\n"
            f"Карточки техники ({depot.vehicle_count} ед.) останутся без привязки к парку.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.catalog.delete_depot(depot.id)
        self.changed = True
        self.reload(keep_id=None)


class VehicleAssignDialog(_ThemedDialog):
    """Link vehicles to a photo, with search and selection across depots."""

    def __init__(self, catalog: Catalog, photo: Photo, parent=None):
        super().__init__(parent)
        self.catalog = catalog
        self.photo = photo
        self.setWindowTitle("Техника на снимке")
        self.setMinimumSize(500, 540)
        self.resize(580, 660)

        linked = catalog.get_photo_vehicles(photo.id)
        self._checked: set[int] = {vehicle.id for vehicle in linked}
        self._initial_checked = set(self._checked)
        self._roles: dict[int, Optional[str]] = {
            vehicle.id: vehicle.photo_role for vehicle in linked
        }
        self._checks: dict[int, QCheckBox] = {}
        self._entries: list[tuple[QGroupBox, list[tuple[QCheckBox, str]]]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        title = QLabel("Техника на снимке")
        title.setObjectName("DialogTitle")
        root.addWidget(title)
        subtitle = QLabel(photo.file_name)
        subtitle.setObjectName("Muted")
        subtitle.setTextFormat(Qt.TextFormat.PlainText)
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        self.search = QLineEdit()
        self.search.setObjectName("SearchField")
        self.search.setPlaceholderText("Номер, модель, парк или прежний номер")
        self.search.addAction(
            icons.search_icon(theme_manager().palette.muted),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self._clear_action = self.search.addAction(
            icons.clear_icon(theme_manager().palette.muted),
            QLineEdit.ActionPosition.TrailingPosition,
        )
        self._clear_action.setToolTip("Очистить поиск")
        self._clear_action.setVisible(False)
        self._clear_action.triggered.connect(self.search.clear)
        self.search.textChanged.connect(
            lambda text: self._clear_action.setVisible(bool(text))
        )
        self.search.textChanged.connect(self._apply_filter)
        root.addWidget(self.search)

        selection_row = QHBoxLayout()
        selection_row.setSpacing(6)
        self.selection_label = QLabel()
        self.selection_label.setObjectName("Muted")
        selection_row.addWidget(self.selection_label)
        selection_row.addStretch(1)
        self.select_visible_btn = QPushButton("Выбрать видимые")
        self.select_visible_btn.setObjectName("CompactGhost")
        self.select_visible_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_visible_btn.clicked.connect(self._select_visible)
        selection_row.addWidget(self.select_visible_btn)
        self.clear_selection_btn = QPushButton("Снять отметки")
        self.clear_selection_btn.setObjectName("CompactGhost")
        self.clear_selection_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_selection_btn.clicked.connect(self._clear_selection)
        selection_row.addWidget(self.clear_selection_btn)
        root.addLayout(selection_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._content = QWidget()
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(0, 2, 0, 2)
        self._content_layout.setSpacing(10)
        self.scroll.setWidget(self._content)
        root.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.new_vehicle_btn = QPushButton("+ Новая карточка")
        self.new_vehicle_btn.setObjectName("Ghost")
        self.new_vehicle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_vehicle_btn.clicked.connect(self._on_new_vehicle)
        footer.addWidget(self.new_vehicle_btn)
        footer.addStretch(1)
        self.cancel_btn = QPushButton("Отмена")
        self.cancel_btn.setObjectName("Ghost")
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.cancel_btn)
        self.save_btn = QPushButton("Сохранить")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setDefault(True)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self.accept)
        footer.addWidget(self.save_btn)
        root.addLayout(footer)

        self._rebuild()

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
            box = QFrame()
            box.setObjectName("DialogCard")
            inner = QVBoxLayout(box)
            inner.setContentsMargins(12, 10, 12, 10)
            inner.setSpacing(6)
            header = QLabel(f"{key}  ·  {len(groups[key])}")
            header.setObjectName("SectionTitle")
            inner.addWidget(header)
            entries: list[tuple[QCheckBox, str]] = []
            for vehicle in groups[key]:
                checkbox = QCheckBox(vehicle_label(vehicle))
                checkbox.setObjectName("VehicleChoice")
                checkbox.setChecked(vehicle.id in self._checked)
                tooltip = f"{key}\n{vehicle.photo_count} фото"
                if vehicle.is_wanted:
                    tooltip += (
                        "\nВ списке желаемого · снято"
                        if vehicle.is_photographed
                        else "\nВ списке желаемого"
                    )
                checkbox.setToolTip(tooltip)
                checkbox.toggled.connect(self._update_selection_ui)
                self._checks[vehicle.id] = checkbox
                inner.addWidget(checkbox)
                historic = self.catalog.list_vehicle_numbers(vehicle.id)
                search_text = " ".join(
                    [vehicle_label(vehicle), key]
                    + [number.fleet_number for number in historic]
                ).casefold()
                entries.append((checkbox, search_text))
            self._entries.append((box, entries))
            self._content_layout.addWidget(box)

        if not groups:
            empty_card, empty_layout = _card(
                "Карточек пока нет",
                "Создайте первую карточку — она сразу будет выбрана для этого снимка.",
            )
            empty_layout.addStretch(1)
            self._content_layout.addWidget(empty_card)

        self.no_results = QLabel("По вашему запросу ничего не найдено")
        self.no_results.setObjectName("Muted")
        self.no_results.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.no_results.setWordWrap(True)
        self.no_results.hide()
        self._content_layout.addWidget(self.no_results)
        self._content_layout.addStretch(1)
        self._apply_filter(self.search.text())
        self._update_selection_ui()

    def _selected_ids(self) -> set[int]:
        return {
            vehicle_id
            for vehicle_id, checkbox in self._checks.items()
            if checkbox.isChecked()
        }

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().casefold()
        visible_total = 0
        for box, entries in self._entries:
            visible = 0
            for checkbox, search_text in entries:
                match = not needle or needle in search_text
                checkbox.setVisible(match)
                if match:
                    visible += 1
            box.setVisible(visible > 0)
            visible_total += visible
        self.no_results.setVisible(bool(self._entries) and visible_total == 0)
        self.select_visible_btn.setEnabled(visible_total > 0)

    def _update_selection_ui(self) -> None:
        self._checked = self._selected_ids()
        count = len(self._checked)
        self.selection_label.setText(f"Выбрано: {count}")
        self.clear_selection_btn.setEnabled(count > 0)

    def _select_visible(self) -> None:
        for box, entries in self._entries:
            if box.isHidden():
                continue
            for checkbox, _ in entries:
                if not checkbox.isHidden():
                    checkbox.setChecked(True)
        self._update_selection_ui()

    def _clear_selection(self) -> None:
        for checkbox in self._checks.values():
            checkbox.setChecked(False)
        self._update_selection_ui()

    def _on_new_vehicle(self) -> None:
        dialog = VehicleCardDialog(self.catalog, parent=self)
        if dialog.exec() and dialog.vehicle is not None:
            self._checked = self._selected_ids() | {dialog.vehicle.id}
            self._checks.clear()
            self._rebuild()

    @property
    def changed_vehicle_ids(self) -> set[int]:
        return self._initial_checked ^ self._selected_ids()

    def accept(self) -> None:
        if self.changed_vehicle_ids:
            assignments = [
                (vehicle_id, self._roles.get(vehicle_id))
                for vehicle_id in sorted(self._selected_ids())
            ]
            self.catalog.set_photo_vehicles(self.photo.id, assignments)
        super().accept()
