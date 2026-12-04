"""Appearance settings dialog: Dark/Light theme and Liquid Glass controls."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import (
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    pyqtProperty,
    QPropertyAnimation,
    QEasingCurve,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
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


class ToggleSwitch(QAbstractButton):
    """Fluent / macOS style pill toggle switch with smooth thumb slide."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(44, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._offset = 0.0
        self._anim = QPropertyAnimation(self, b"thumbOffset", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    @pyqtProperty(float)
    def thumbOffset(self) -> float:  # noqa: N802 (Qt property)
        return self._offset

    @thumbOffset.setter
    def thumbOffset(self, value: float) -> None:
        self._offset = value
        self.update()

    def setChecked(self, checked: bool) -> None:  # noqa: N802 (Qt naming)
        super().setChecked(checked)
        self._anim.stop()
        self._offset = 1.0 if checked else 0.0
        self.update()

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        palette = theme_manager().palette
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        radius = rect.height() / 2.0

        if self.isChecked():
            track_col = QColor(palette.accent)
            border_col = QColor(palette.accent)
        else:
            if palette.is_dark:
                track_col = QColor(255, 255, 255, 28)
                border_col = QColor(255, 255, 255, 42)
            else:
                track_col = QColor(15, 20, 30, 22)
                border_col = QColor(15, 20, 30, 46)

        if not self.isEnabled():
            track_col.setAlpha(max(18, track_col.alpha() // 2))

        painter.setPen(QPen(border_col, 1.0))
        painter.setBrush(track_col)
        painter.drawRoundedRect(rect, radius, radius)

        thumb_d = rect.height() - 6.0
        travel = rect.width() - thumb_d - 6.0
        cx = rect.left() + 3.0 + self._offset * travel
        cy = rect.top() + 3.0
        thumb = QRectF(cx, cy, thumb_d, thumb_d)

        painter.setPen(Qt.PenStyle.NoPen)
        thumb_col = QColor("#ffffff")
        if not self.isChecked() and not palette.is_dark:
            painter.setPen(QPen(QColor(15, 20, 30, 36), 1.0))
        painter.setBrush(thumb_col)
        painter.drawEllipse(thumb)
        painter.end()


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


class _GlassPreviewBanner(QWidget):
    """Live preview showing measured Liquid Glass over neutral photography UI."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedHeight(88)
        self._preview: Optional[tuple[bool, int]] = None

    def set_preview(self, enabled: Optional[bool], intensity: int = 0) -> None:
        """Show a pending (not yet applied) intensity while the slider moves."""
        self._preview = None if enabled is None else (bool(enabled), int(intensity))
        self.update()

    def _effective_glass(self) -> float:
        if self._preview is not None:
            enabled, intensity = self._preview
            return max(0.0, min(1.0, intensity / 100.0)) if enabled else 0.0
        return theme_manager().config.effective_glass

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        mgr = theme_manager()
        palette = mgr.palette
        g = self._effective_glass()

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 9.0, 9.0)

        painter.save()
        painter.setClipPath(clip)

        # Background: neutral canvas with colourful photo thumbnails beneath the bar
        painter.fillRect(rect, QColor(palette.canvas_bg))

        # Photo strip peeking from under the glass bar (simulates gallery scroll)
        photo_colors = ("#8a6a4c", "#5f7568", "#7a5b4d", "#4f6678", "#8a7a55")
        n = len(photo_colors)
        gap = 7.0
        tile_w = (rect.width() - gap * (n + 1)) / n
        tile_top = rect.top() + 8.0
        tile_h = rect.bottom() - 10.0 - tile_top
        for idx, hex_col in enumerate(photo_colors):
            tx = rect.left() + gap + idx * (tile_w + gap)
            tile = QRectF(tx, tile_top, tile_w, tile_h)
            tile_path = QPainterPath()
            tile_path.addRoundedRect(tile, 5.0, 5.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(hex_col))
            painter.drawPath(tile_path)
            # Tiny specular streak so tiles read as photographs, not swatches
            streak = QLinearGradient(tile.topLeft(), tile.bottomRight())
            streak.setColorAt(0.0, QColor(255, 255, 255, 34))
            streak.setColorAt(0.45, QColor(255, 255, 255, 0))
            painter.fillPath(tile_path, streak)

        # Top glass bar (spans top 36 px)
        bar = QRectF(rect.left(), rect.top(), rect.width(), 36.0)
        base = QColor(palette.topbar_bg)
        if g > 0.0:
            # The slider preview exaggerates the effect slightly so its
            # direction is obvious; the window itself uses the same material.
            alpha = int(round(255 - (135 if palette.is_dark else 115) * g))
            base.setAlpha(alpha)
        painter.fillRect(bar, base)

        if g > 0.0:
            highlight = palette.glass_highlight_rgb
            # Colour bleed from the photo strip below, as if blurred by glass
            wash = QLinearGradient(bar.left(), 0.0, bar.right(), 0.0)
            for idx, hex_col in enumerate(photo_colors):
                wash.setColorAt((idx + 0.5) / n, QColor(hex_col))
            painter.save()
            painter.setClipRect(bar)
            painter.setOpacity(0.30 * g)
            painter.fillRect(bar, wash)
            painter.restore()

            # Soft vertical glass veil
            veil = QLinearGradient(bar.topLeft(), bar.bottomLeft())
            if palette.is_dark:
                veil.setColorAt(0.0, QColor(*highlight, int(round(44 * g))))
                veil.setColorAt(0.5, QColor(*highlight, int(round(14 * g))))
                veil.setColorAt(1.0, QColor(0, 0, 0, int(round(20 * g))))
            else:
                veil.setColorAt(0.0, QColor(*highlight, int(round(205 * g))))
                veil.setColorAt(0.55, QColor(*highlight, int(round(110 * g))))
                veil.setColorAt(1.0, QColor(*palette.glass_tint_rgb, int(round(40 * g))))
            painter.fillRect(bar, veil)

            # Specular highlight bloom
            bloom = QRadialGradient(
                QPointF(bar.left() + bar.width() * 0.22, bar.top() - 8),
                bar.width() * 0.55,
            )
            bloom.setColorAt(
                0.0, QColor(*highlight, int(round((44 if palette.is_dark else 165) * g)))
            )
            bloom.setColorAt(1.0, QColor(*highlight, 0))
            painter.fillRect(bar, bloom)

            # Top glass rim
            painter.setPen(
                QPen(
                    QColor(*highlight, int(round((82 if palette.is_dark else 230) * g))),
                    1.0,
                )
            )
            painter.drawLine(QPointF(bar.left(), bar.top() + 0.5), QPointF(bar.right(), bar.top() + 0.5))

        # Divider below bar
        painter.setPen(QPen(QColor(*palette.ink_rgb, 24), 1.0))
        painter.drawLine(QPointF(bar.left(), bar.bottom()), QPointF(bar.right(), bar.bottom()))

        # Mini pill controls inside the preview bar
        painter.setPen(Qt.PenStyle.NoPen)
        input_pill = QColor(palette.input_bg)
        input_pill.setAlpha(int(round(255 - 60 * g)))
        painter.setBrush(input_pill)
        painter.drawRoundedRect(QRectF(bar.left() + 10, bar.top() + 10, 130, 16), 6, 6)

        accent_pill = QRectF(bar.right() - 62, bar.top() + 10, 52, 16)
        painter.setBrush(QColor(palette.accent))
        painter.drawRoundedRect(accent_pill, 6, 6)
        if g > 0.0:
            painter.setPen(QPen(QColor(255, 255, 255, int(round(90 * g))), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(accent_pill.adjusted(0.5, 0.5, -0.5, -0.5), 5.5, 5.5)

        painter.restore()

        painter.setPen(QPen(QColor(*palette.ink_rgb, 24), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(clip)
        painter.end()


class SettingsDialog(QDialog):
    """Live appearance preferences: theme + adjustable Liquid Glass."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Настройки оформления")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.resize(480, 516)

        self._mgr = theme_manager()
        self._syncing = False
        self._pending_intensity: Optional[int] = None

        # Restyling the whole application is not free (~70 ms), so dragging the
        # slider repaints only the preview and applies the real theme on idle.
        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(140)
        self._apply_timer.timeout.connect(self._flush_intensity)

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

        # --- Liquid Glass section -----------------------------------------
        glass_card = QFrame()
        glass_card.setObjectName("SettingsCard")
        glass_l = QVBoxLayout(glass_card)
        glass_l.setContentsMargins(14, 13, 14, 14)
        glass_l.setSpacing(11)

        glass_top = QHBoxLayout()
        glass_top.setSpacing(10)
        self._glass_icon_lbl = QLabel()
        glass_top.addWidget(self._glass_icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        glass_titles = QVBoxLayout()
        glass_titles.setSpacing(1)
        glass_title = QLabel("Эффект жидкого стекла")
        glass_title_font = QFont(glass_title.font())
        glass_title_font.setWeight(QFont.Weight.DemiBold)
        glass_title.setFont(glass_title_font)
        glass_titles.addWidget(glass_title)
        glass_desc = QLabel(
            "Глубокое размытие, тёплый оттенок и мягкие блики на панелях — "
            "фотографии остаются чёткими."
        )
        glass_desc.setObjectName("Muted")
        glass_desc.setWordWrap(True)
        glass_titles.addWidget(glass_desc)
        glass_top.addLayout(glass_titles, 1)

        self.glass_switch = ToggleSwitch()
        self.glass_switch.setAccessibleName("Эффект жидкого стекла")
        self.glass_switch.toggled.connect(self._on_glass_toggled)
        glass_top.addWidget(self.glass_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        glass_l.addLayout(glass_top)

        # Live preview strip
        self.preview_banner = _GlassPreviewBanner()
        glass_l.addWidget(self.preview_banner)

        # Intensity slider
        intensity_header = QHBoxLayout()
        intensity_header.setSpacing(6)
        self._intensity_caption = QLabel("Интенсивность")
        self._intensity_caption.setObjectName("Muted")
        intensity_header.addWidget(self._intensity_caption)
        intensity_header.addStretch(1)
        self.intensity_value_label = QLabel()
        self.intensity_value_label.setObjectName("BadgeValue")
        intensity_header.addWidget(self.intensity_value_label)
        glass_l.addLayout(intensity_header)

        self.intensity_slider = QSlider(Qt.Orientation.Horizontal)
        self.intensity_slider.setRange(0, 100)
        self.intensity_slider.setSingleStep(5)
        self.intensity_slider.setPageStep(10)
        self.intensity_slider.setAccessibleName("Интенсивность эффекта стекла")
        self.intensity_slider.valueChanged.connect(self._on_intensity_changed)
        self.intensity_slider.sliderReleased.connect(self._flush_intensity)
        glass_l.addWidget(self.intensity_slider)

        scale_labels = QHBoxLayout()
        for text, align in (
            ("Мягко", Qt.AlignmentFlag.AlignLeft),
            ("Сбалансированно", Qt.AlignmentFlag.AlignCenter),
            ("Выразительно", Qt.AlignmentFlag.AlignRight),
        ):
            lbl = QLabel(text)
            lbl.setObjectName("Muted")
            lbl.setAlignment(align)
            scale_labels.addWidget(lbl, 1)
        glass_l.addLayout(scale_labels)

        root.addWidget(glass_card)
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
            self.glass_switch.setChecked(config.glass_enabled)
            self.intensity_slider.setValue(config.glass_intensity)
            self.intensity_slider.setEnabled(config.glass_enabled)
            self._update_intensity_text(config)
            self._refresh_icons(palette)
        finally:
            self._syncing = False
        self._pending_intensity = None
        self.preview_banner.set_preview(None)
        self.dark_card.update()
        self.light_card.update()
        apply_win11_window_chrome(self, palette.is_dark, config.effective_glass)

    def _refresh_icons(self, palette: ThemePalette) -> None:
        self._header_icon.setPixmap(
            icons.settings_icon(palette.accent).pixmap(QSize(22, 22))
        )
        self._glass_icon_lbl.setPixmap(
            icons.glass_icon(palette.accent).pixmap(QSize(20, 20))
        )

    def _update_intensity_text(self, config: ThemeConfig) -> None:
        if not config.glass_enabled or config.glass_intensity == 0:
            self.intensity_value_label.setText("Отключён")
        else:
            self.intensity_value_label.setText(f"{config.glass_intensity}%")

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

    def _on_glass_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        pending = self._pending_intensity
        self._apply_timer.stop()
        self._pending_intensity = None
        cfg = self._mgr.config
        self._mgr.set_config(
            ThemeConfig(
                theme=cfg.theme,
                glass_enabled=checked,
                glass_intensity=cfg.glass_intensity if pending is None else pending,
            )
        )

    def _on_intensity_changed(self, value: int) -> None:
        if self._syncing:
            return
        self._pending_intensity = value
        self._update_intensity_text(
            ThemeConfig(
                theme=self._mgr.config.theme,
                glass_enabled=self.glass_switch.isChecked(),
                glass_intensity=value,
            )
        )
        self.preview_banner.set_preview(self.glass_switch.isChecked(), value)
        self._apply_timer.start()

    def _flush_intensity(self) -> None:
        """Apply the (possibly pending) slider value to the live application."""
        self._apply_timer.stop()
        pending = self._pending_intensity
        self._pending_intensity = None
        if pending is None:
            return
        if pending != self._mgr.config.glass_intensity:
            self._mgr.set_glass_intensity(pending)

    def _on_reset(self) -> None:
        self._apply_timer.stop()
        self._pending_intensity = None
        self._mgr.reset_defaults()

    def done(self, result: int) -> None:  # noqa: N802 (Qt naming)
        # Make sure a value chosen with the slider is persisted even if the
        # dialog is dismissed while the debounce timer is still pending.
        self._flush_intensity()
        super().done(result)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        cfg = self._mgr.config
        apply_win11_window_chrome(self, cfg.is_dark, cfg.effective_glass)
