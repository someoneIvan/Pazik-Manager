"""Appearance settings dialog: Dark/Light theme selection."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .glass import apply_win11_window_chrome
from .theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    ThemeConfig,
    ThemePalette,
    theme_manager,
)


class _ThemeCard(QAbstractButton):
    """Selectable visual preview card for Dark or Light theme."""

    def __init__(
        self,
        theme_key: str,
        title: str,
        subtitle: str,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.theme_key = theme_key
        self._title = title
        self._subtitle = subtitle
        self._preview_palette = LIGHT_PALETTE if theme_key == "light" else DARK_PALETTE
        self._hovered = False

        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(134)
        self.setMinimumWidth(185)
        self.setAccessibleName(f"Тема оформления: {title}")
        self.setToolTip(f"{title} тема — {subtitle.lower()}")

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        active_pal = theme_manager().palette
        prev = self._preview_palette
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)

        # Outer card background
        card_path = QPainterPath()
        card_path.addRoundedRect(r, 11.0, 11.0)
        bg = QColor(active_pal.card_hover if self._hovered else active_pal.card_bg)
        painter.fillPath(card_path, bg)

        if self.isChecked():
            pen = QPen(QColor(active_pal.accent), 2.0)
        else:
            alpha = 34 if self._hovered else 20
            pen = QPen(QColor(*active_pal.ink_rgb, alpha), 1.0)
        painter.setPen(pen)
        painter.drawPath(card_path)

        # Miniature app mockup inside the card
        mock = QRectF(r.left() + 10, r.top() + 10, r.width() - 20, 74)
        mock_path = QPainterPath()
        mock_path.addRoundedRect(mock, 7.0, 7.0)
        painter.save()
        painter.setClipPath(mock_path)

        # Canvas
        painter.fillRect(mock, QColor(prev.canvas_bg))
        # Left sidebar
        sb_w = mock.width() * 0.24
        painter.fillRect(QRectF(mock.left(), mock.top(), sb_w, mock.height()), QColor(prev.sidebar_bg))
        # Active pill in sidebar
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(*prev.accent_rgb, 65 if prev.is_dark else 42))
        painter.drawRoundedRect(QRectF(mock.left() + 5, mock.top() + 14, sb_w - 10, 8), 3, 3)
        painter.setBrush(QColor(prev.accent))
        painter.drawRoundedRect(QRectF(mock.left() + 6, mock.top() + 15.5, 2, 5), 1, 1)
        # Other sidebar rows
        painter.setBrush(QColor(*prev.ink_rgb, 36 if prev.is_dark else 30))
        for row_y in (28, 38, 48):
            painter.drawRoundedRect(
                QRectF(mock.left() + 6, mock.top() + row_y, sb_w - 14, 5), 2.5, 2.5
            )

        # Top bar
        top_rect = QRectF(mock.left() + sb_w, mock.top(), mock.width() - sb_w, 16)
        painter.fillRect(top_rect, QColor(prev.topbar_bg))
        # Tiny search pill + accent button
        painter.setBrush(QColor(prev.input_bg))
        painter.drawRoundedRect(QRectF(top_rect.left() + 6, top_rect.top() + 4, 42, 8), 3.5, 3.5)
        painter.setBrush(QColor(prev.accent))
        painter.drawRoundedRect(QRectF(top_rect.right() - 22, top_rect.top() + 4, 16, 8), 3.5, 3.5)

        # Photo thumbnails grid in miniature (muted earth tones, no rainbow)
        grid_left = mock.left() + sb_w + 7
        grid_top = mock.top() + 23
        tile_colors = (
            ("#8b6b4f", "#5f6f5a", "#7b5b4a"),
            ("#4f6373", "#8a7a55", "#6a5b4c"),
        )
        tile_w = (mock.width() - sb_w - 26) / 3.0
        tile_h = 19.0
        for r_idx, row_cols in enumerate(tile_colors):
            for c_idx, col in enumerate(row_cols):
                tx = grid_left + c_idx * (tile_w + 5)
                ty = grid_top + r_idx * (tile_h + 6)
                painter.setBrush(QColor(col))
                painter.drawRoundedRect(QRectF(tx, ty, tile_w, tile_h), 3.0, 3.0)
                if r_idx == 0 and c_idx == 1:
                    painter.setPen(QPen(QColor(prev.accent), 1.4))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(QRectF(tx, ty, tile_w, tile_h), 3.0, 3.0)
                    painter.setPen(Qt.PenStyle.NoPen)

        painter.restore()

        # Subtle outline around mockup
        painter.setPen(QPen(QColor(*active_pal.ink_rgb, 24), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(mock_path)

        # Title + subtitle + selection dot
        text_top = mock.bottom() + 9
        title_font = QFont(self.font())
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(active_pal.text_strong))
        painter.drawText(
            QRectF(r.left() + 12, text_top, r.width() - 40, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._title,
        )

        sub_font = QFont(self.font())
        sub_font.setPixelSize(11)
        painter.setFont(sub_font)
        painter.setPen(QColor(active_pal.muted))
        painter.drawText(
            QRectF(r.left() + 12, text_top + 17, r.width() - 36, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._subtitle,
        )

        # Radio indicator on the right
        ind_r = QRectF(r.right() - 26, text_top + 6, 16, 16)
        if self.isChecked():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(active_pal.accent))
            painter.drawEllipse(ind_r)
            check_pen = QPen(QColor(active_pal.accent_text), 1.8)
            check_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            check_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(check_pen)
            ck = QPainterPath()
            ck.moveTo(ind_r.left() + 4.3, ind_r.top() + 8.2)
            ck.lineTo(ind_r.left() + 7.0, ind_r.top() + 10.9)
            ck.lineTo(ind_r.left() + 11.8, ind_r.top() + 5.5)
            painter.drawPath(ck)
        else:
            painter.setPen(QPen(QColor(*active_pal.ink_rgb, 45), 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(ind_r)

        painter.end()


class SettingsDialog(QDialog):
    """Live appearance preferences: theme selection."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Настройки оформления")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.resize(480, 320)

        self._mgr = theme_manager()
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(14)

        # Header
        header = QHBoxLayout()
        header.setSpacing(10)
        self._header_icon = QLabel()
        header.addWidget(self._header_icon, 0, Qt.AlignmentFlag.AlignTop)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Внешний вид")
        title.setObjectName("DialogTitle")
        titles.addWidget(title)
        subtitle = QLabel("Изменения применяются сразу ко всему приложению.")
        subtitle.setObjectName("Muted")
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)
        root.addLayout(header)

        # --- Theme section ------------------------------------------------
        theme_label = QLabel("ТЕМА ОФОРМЛЕНИЯ")
        theme_label.setObjectName("SectionTitle")
        root.addWidget(theme_label)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self.dark_card = _ThemeCard("dark", "Тёмная", "Спокойный графит для фото")
        self.light_card = _ThemeCard("light", "Светлая", "Чистый дневной интерфейс")
        self.dark_card.clicked.connect(lambda: self._on_theme_picked("dark"))
        self.light_card.clicked.connect(lambda: self._on_theme_picked("light"))
        cards_row.addWidget(self.dark_card, 1)
        cards_row.addWidget(self.light_card, 1)
        root.addLayout(cards_row)
        root.addStretch(1)

        # Footer buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.reset_btn = QPushButton("По умолчанию")
        self.reset_btn.setObjectName("Ghost")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._on_reset)
        footer.addWidget(self.reset_btn)
        footer.addStretch(1)
        self.close_btn = QPushButton("Готово")
        self.close_btn.setObjectName("Primary")
        self.close_btn.setDefault(True)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.accept)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        self._mgr.changed.connect(self._on_external_theme_change)
        self._sync_from_config(self._mgr.config, self._mgr.palette)

    # -- sync --------------------------------------------------------------
    def _sync_from_config(self, config: ThemeConfig, palette: ThemePalette) -> None:
        self._syncing = True
        try:
            self.dark_card.setChecked(config.is_dark)
            self.light_card.setChecked(not config.is_dark)
            self._refresh_icons(palette)
        finally:
            self._syncing = False
        self.dark_card.update()
        self.light_card.update()
        apply_win11_window_chrome(self, palette.is_dark)

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self._header_icon.setPixmap(
            icons.settings_icon(palette.accent).pixmap(QSize(22, 22))
        )

    # -- handlers ----------------------------------------------------------
    def _on_external_theme_change(
        self, config: ThemeConfig, palette: ThemePalette
    ) -> None:
        self._sync_from_config(config, palette)

    def _on_theme_picked(self, theme_name: str) -> None:
        if self._syncing:
            return
        self._mgr.set_theme(theme_name)
        # Re-assert the radio state even when the theme did not actually change
        # (clicking the already-selected card must not leave it unchecked).
        self._sync_from_config(self._mgr.config, self._mgr.palette)

    def _on_reset(self) -> None:
        self._mgr.reset_defaults()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        cfg = self._mgr.config
        apply_win11_window_chrome(self, cfg.is_dark)