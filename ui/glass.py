"""Liquid Glass surfaces, optical top-bar refraction and Windows 11 DWM chrome.

Surfaces use a pronounced Apple-style frosted material: a warm pigment tint,
two specular layers and a visible refracting rim.  Photographs stay untouched
because the effect lives on chrome only; at 0% the panels fall back to clean
matte surfaces with zero paint cost.
"""

from __future__ import annotations

import os
import sys
from typing import Optional

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import QWidget

from .theme import ThemeConfig, ThemePalette, theme_manager

# Windows 11 DWM attribute IDs
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_BORDER_COLOR = 34
_DWMWCP_ROUND = 2


def _is_offscreen() -> bool:
    return os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"


def apply_win11_window_chrome(
    window: QWidget, is_dark: bool, glass_strength: float = 0.0
) -> None:
    """Apply native Windows 11 dark/light title bar and rounded window corners.

    Safely no-ops on non-Windows platforms or offscreen test runs.
    """
    if sys.platform != "win32" or _is_offscreen():
        return
    try:
        hwnd_value = int(window.winId())
        if not hwnd_value:
            return
        import ctypes
        from ctypes import byref, c_int, sizeof, wintypes

        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            wintypes.LPCVOID,
            wintypes.DWORD,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        hwnd = wintypes.HWND(hwnd_value)

        dark_val = c_int(1 if is_dark else 0)
        res = dwmapi.DwmSetWindowAttribute(
            hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE, byref(dark_val), sizeof(dark_val)
        )
        if res != 0:
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                _DWMWA_USE_IMMERSIVE_DARK_MODE_OLD,
                byref(dark_val),
                sizeof(dark_val),
            )

        corner = c_int(_DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            hwnd, _DWMWA_WINDOW_CORNER_PREFERENCE, byref(corner), sizeof(corner)
        )

        # Subtle themed window border (COLORREF is 0x00BBGGRR)
        if is_dark:
            border_color = c_int(0x002A2F30 if glass_strength > 0.25 else 0x00262A2B)
        else:
            border_color = c_int(0x00CBD4D8)
        dwmapi.DwmSetWindowAttribute(
            hwnd, _DWMWA_BORDER_COLOR, byref(border_color), sizeof(border_color)
        )
    except Exception:  # pragma: no cover - platform/DWM best-effort
        pass


def _blur_pixmap_fast(source: QPixmap, passes: int = 2) -> QPixmap:
    """Fast multi-step smooth downscale/upscale approximation of Gaussian blur."""
    if source.isNull() or source.width() < 4 or source.height() < 4:
        return source
    w, h = source.width(), source.height()
    current = source
    for step in range(passes):
        factor = 4 if step == 0 else 2
        sw = max(4, current.width() // factor)
        sh = max(3, current.height() // factor)
        current = current.scaled(
            sw,
            sh,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return current.scaled(
        w,
        h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


class GlassSurface(QWidget):
    """Chrome panel supporting Matte (0%) to deep Liquid Glass (100%).

    Roles:
        - ``"topbar"``      — top toolbar with optional optical backdrop bleed
        - ``"sidebar"``     — left navigation column
        - ``"right_panel"`` — right inspector & filter column
        - ``"viewer_header"`` / ``"viewer_footer"`` — viewer chrome bars
    """

    def __init__(self, role: str = "topbar", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._role = role
        self._backdrop_source: Optional[QWidget] = None
        self._backdrop_cache: Optional[QPixmap] = None
        self._backdrop_dirty = True
        self._corner_radius = 0.0

        self._backdrop_timer = QTimer(self)
        self._backdrop_timer.setSingleShot(True)
        self._backdrop_timer.setInterval(50)
        self._backdrop_timer.timeout.connect(self._refresh_backdrop)

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)

        mgr = theme_manager()
        mgr.changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _config: ThemeConfig, _palette: ThemePalette) -> None:
        self._backdrop_cache = None
        self._backdrop_dirty = True
        self.update()

    def set_backdrop_source(self, source: Optional[QWidget]) -> None:
        """Bind a widget whose top edge gently refracts into this glass bar."""
        self._backdrop_source = source
        self.invalidate_backdrop()

    def set_corner_radius(self, radius: float) -> None:
        """Round the surface (used by the floating fullscreen control bar)."""
        radius = max(0.0, float(radius))
        if radius == self._corner_radius:
            return
        self._corner_radius = radius
        self.update()

    def invalidate_backdrop(self, *_args) -> None:
        """Schedule a lightweight refresh of the blurred optical backdrop."""
        if self._backdrop_source is None or _is_offscreen():
            return
        if theme_manager().config.effective_glass <= 0.0:
            self._backdrop_cache = None
            return
        self._backdrop_dirty = True
        # Restart the single-shot timer: while the user scrolls, the backdrop
        # is only recomputed once the scrolling pauses.
        self._backdrop_timer.start()

    def _refresh_backdrop(self) -> None:
        if not self._backdrop_dirty:
            return
        self._backdrop_dirty = False
        src = self._backdrop_source
        if (
            src is None
            or not src.isVisible()
            or not self.isVisible()
            or src.width() < 16
            or src.height() < 16
            or theme_manager().config.effective_glass <= 0.0
            or _is_offscreen()
        ):
            self._backdrop_cache = None
            self.update()
            return
        sample_h = min(src.height(), max(120, self.height() * 3))
        sample_rect = QRect(0, 0, src.width(), sample_h)
        try:
            grabbed = src.grab(sample_rect)
            self._backdrop_cache = _blur_pixmap_fast(grabbed, passes=3)
        except Exception:  # pragma: no cover - defensive
            self._backdrop_cache = None
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        if self._backdrop_source is not None:
            self.invalidate_backdrop()

    def _base_color(self, palette: ThemePalette) -> QColor:
        if self._role == "sidebar":
            return QColor(palette.sidebar_bg)
        if self._role == "right_panel":
            return QColor(palette.panel_bg)
        if self._role in ("viewer_header", "viewer_footer"):
            return QColor(palette.topbar_bg)
        return QColor(palette.topbar_bg)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        mgr = theme_manager()
        palette = mgr.palette
        g = mgr.config.effective_glass
        rect = self.rect()
        w = float(rect.width())
        h = float(rect.height())
        if w <= 0 or h <= 0:
            painter.end()
            return

        radius = self._corner_radius
        rounded = radius > 0.0
        rounded_path: Optional[QPainterPath] = None
        if rounded:
            rounded_path = QPainterPath()
            rounded_path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
            painter.setClipPath(rounded_path)

        # 1. Base neutral surface
        base = self._base_color(palette)
        painter.fillRect(rect, base)

        # 2. Liquid Glass layers — Apple-style frosted material: a warm tinted
        #    veil, a wide specular bloom, a bright top rim and a soft inner
        #    shadow that gives the surface physical thickness.
        if g > 0.0:
            is_bar = self._role in ("topbar", "viewer_header", "viewer_footer")
            tint_rgb = palette.glass_tint_rgb
            highlight_rgb = palette.glass_highlight_rgb

            # 2a. Optical colour bleed from the gallery under the top bar.
            if (
                self._role == "topbar"
                and self._backdrop_cache is not None
                and not self._backdrop_cache.isNull()
            ):
                painter.save()
                painter.setOpacity((0.30 if palette.is_dark else 0.22) * g)
                painter.drawPixmap(rect, self._backdrop_cache)
                painter.restore()

            # 2b. Frosted tint: a whisper of warm pigment so the glass never
            #     looks like flat grey plastic.
            tint_alpha = int(round((26 if palette.is_dark else 34) * g))
            painter.fillRect(rect, QColor(*tint_rgb, tint_alpha))

            # 2c. Vertical veil: bright at the top edge, gently shaded below.
            scale = 1.0 if is_bar else 0.80
            veil = QLinearGradient(0.0, 0.0, 0.0, h)
            if palette.is_dark:
                veil.setColorAt(0.0, QColor(*highlight_rgb, int(round(52 * g * scale))))
                veil.setColorAt(0.34, QColor(*highlight_rgb, int(round(16 * g * scale))))
                veil.setColorAt(1.0, QColor(0, 0, 0, int(round(22 * g * scale))))
            else:
                veil.setColorAt(0.0, QColor(*highlight_rgb, int(round(200 * g * scale))))
                veil.setColorAt(0.48, QColor(*highlight_rgb, int(round(112 * g * scale))))
                veil.setColorAt(1.0, QColor(120, 104, 84, int(round(28 * g * scale))))
            painter.fillRect(rect, veil)

            # 2d. Broad specular bloom, as if a soft light sits above-left.
            bloom_radius = max(w * 0.62, 260.0)
            bloom = QRadialGradient(
                QPointF(w * 0.20, -h * 0.55), bloom_radius
            )
            if palette.is_dark:
                bloom.setColorAt(0.0, QColor(*highlight_rgb, int(round(34 * g))))
                bloom.setColorAt(0.55, QColor(*highlight_rgb, int(round(10 * g))))
            else:
                bloom.setColorAt(0.0, QColor(*highlight_rgb, int(round(165 * g))))
                bloom.setColorAt(0.55, QColor(*highlight_rgb, int(round(55 * g))))
            bloom.setColorAt(1.0, QColor(*highlight_rgb, 0))
            painter.fillRect(rect, bloom)

            # 2e. Thickness: a bright refracting rim plus an inner shadow.
            rim_alpha = int(round((66 if palette.is_dark else 225) * g))
            rim_mid = int(round((28 if palette.is_dark else 130) * g))
            if self._role in ("topbar", "viewer_header"):
                rim = QLinearGradient(0.0, 0.0, w, 0.0)
                rim.setColorAt(0.0, QColor(*highlight_rgb, rim_mid))
                rim.setColorAt(0.26, QColor(*highlight_rgb, rim_alpha))
                rim.setColorAt(0.72, QColor(*highlight_rgb, rim_mid))
                rim.setColorAt(1.0, QColor(*highlight_rgb, rim_alpha // 2))
                painter.setPen(QPen(rim, 1.5))
                painter.drawLine(QPointF(0.0, 0.75), QPointF(w, 0.75))
                # soft shadow where the bar meets the gallery
                shadow = QLinearGradient(0.0, h - 6.0, 0.0, h)
                shadow.setColorAt(0.0, QColor(0, 0, 0, 0))
                shadow.setColorAt(1.0, QColor(0, 0, 0, int(round(30 * g))))
                painter.fillRect(QRectF(0.0, h - 6.0, w, 6.0), shadow)
            elif self._role == "viewer_footer":
                if not rounded:
                    painter.setPen(QPen(QColor(*highlight_rgb, rim_alpha), 1.5))
                    painter.drawLine(QPointF(0.0, 1.5), QPointF(w, 1.5))
            else:
                edge_x = w - 1.0 if self._role == "sidebar" else 1.0
                painter.setPen(QPen(QColor(*highlight_rgb, rim_alpha), 1.0))
                painter.drawLine(QPointF(edge_x, 0.0), QPointF(edge_x, h))
                # inner dark line = depth of the glass slab
                inner_x = edge_x - 2.0 if self._role == "sidebar" else edge_x + 2.0
                painter.setPen(QPen(QColor(0, 0, 0, int(round(34 * g))), 1.0))
                painter.drawLine(QPointF(inner_x, 0.0), QPointF(inner_x, h))


        # 3. Crisp 1px structural hairline divider, or a rounded glass rim for
        #    the floating fullscreen control bar.
        border_col = QColor(
            *palette.ink_rgb, 18 if palette.is_dark else 20
        )
        painter.setPen(QPen(border_col, 1.0))
        if rounded and rounded_path is not None:
            painter.setClipping(False)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rim_col = QColor(
                *palette.ink_rgb, 70 if palette.is_dark else 58
            )
            painter.setPen(QPen(rim_col, 1.0))
            painter.drawPath(rounded_path)
        elif self._role == "sidebar":
            painter.drawLine(QPointF(w - 0.5, 0.0), QPointF(w - 0.5, h))
        elif self._role == "right_panel":
            painter.drawLine(QPointF(0.5, 0.0), QPointF(0.5, h))
        elif self._role in ("topbar", "viewer_header"):
            painter.drawLine(QPointF(0.0, h - 0.5), QPointF(w, h - 0.5))
        elif self._role == "viewer_footer":
            painter.drawLine(QPointF(0.0, 0.5), QPointF(w, 0.5))

        painter.end()


def draw_liquid_pill(
    painter: QPainter,
    rect: QRectF,
    palette: ThemePalette,
    glass: float,
    *,
    radius: float = 7.5,
    selected: bool = False,
    hovered: bool = False,
    accent_indicator: bool = True,
) -> None:
    """Paint a macOS × Windows 11 Fluent selection/hover pill."""
    if not selected and not hovered:
        return

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    pill = rect.adjusted(0.5, 1.0, -0.5, -1.0)
    path = QPainterPath()
    path.addRoundedRect(pill, radius, radius)

    ar, ag, ab = palette.accent_rgb
    ir, ig, ib = palette.ink_rgb

    if selected:
        if palette.is_dark:
            bg_a = int(round(52 + 18 * glass))
            grad = QLinearGradient(pill.topLeft(), pill.bottomLeft())
            grad.setColorAt(0.0, QColor(ar, ag, ab, bg_a + int(round(16 * glass))))
            grad.setColorAt(1.0, QColor(ar, ag, ab, bg_a - 6))
        else:
            bg_a = int(round(28 + 12 * glass))
            grad = QLinearGradient(pill.topLeft(), pill.bottomLeft())
            grad.setColorAt(0.0, QColor(ar, ag, ab, bg_a + int(round(10 * glass))))
            grad.setColorAt(1.0, QColor(ar, ag, ab, bg_a))
        painter.fillPath(path, grad)

        # Delicate glass rim when Liquid Glass is enabled
        if glass > 0.0:
            rim_col = (
                QColor(255, 255, 255, int(round(36 * glass)))
                if palette.is_dark
                else QColor(ar, ag, ab, int(round(46 * glass)))
            )
            painter.setPen(QPen(rim_col, 1.0))
            painter.drawPath(path)

        # Signature Windows 11 Fluent left accent bar
        if accent_indicator:
            bar_h = min(14.0, max(10.0, pill.height() * 0.48))
            bar_y = pill.center().y() - bar_h / 2.0
            bar_rect = QRectF(pill.left() + 2.0, bar_y, 3.0, bar_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette.accent))
            painter.drawRoundedRect(bar_rect, 1.5, 1.5)
    elif hovered:
        hover_a = 14 if palette.is_dark else 11
        painter.fillPath(path, QColor(ir, ig, ib, hover_a))
        if glass > 0.0:
            rim_col = QColor(
                255, 255, 255, int(round((18 if palette.is_dark else 90) * glass))
            )
            painter.setPen(QPen(rim_col, 1.0))
            painter.drawPath(path)

    painter.restore()
