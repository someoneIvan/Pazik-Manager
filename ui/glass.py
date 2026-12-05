"""Matte chrome surfaces and native Windows 11 DWM window chrome.

Panels are clean, opaque and matte.  Photographs stay untouched because the
surfaces live on chrome only.  The native Windows 11 dark/light title bar and
rounded corners are applied separately via :func:`apply_win11_window_chrome`.
"""

from __future__ import annotations

import os
import sys
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from .theme import ThemePalette, theme_manager

# Windows 11 DWM attribute IDs
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_BORDER_COLOR = 34
_DWMWCP_ROUND = 2


def _is_offscreen() -> bool:
    return os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"


def apply_win11_window_chrome(window: QWidget, is_dark: bool) -> None:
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
            border_color = c_int(0x00262A2B)
        else:
            border_color = c_int(0x00CBD4D8)
        dwmapi.DwmSetWindowAttribute(
            hwnd, _DWMWA_BORDER_COLOR, byref(border_color), sizeof(border_color)
        )
    except Exception:  # pragma: no cover - platform/DWM best-effort
        pass


class GlassSurface(QWidget):
    """Opaque matte chrome panel.

    Roles:
        - ``"topbar"``      — top toolbar
        - ``"sidebar"``     — left navigation column
        - ``"right_panel"`` — right inspector & filter column
        - ``"viewer_header"`` / ``"viewer_footer"`` — viewer chrome bars

    The name is kept for backward compatibility; the surface is a plain matte
    panel with a crisp structural hairline.
    """

    def __init__(self, role: str = "topbar", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._role = role
        self._corner_radius = 0.0

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)

        theme_manager().changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _config, _palette) -> None:
        self.update()

    def set_backdrop_source(self, source: Optional[QWidget]) -> None:
        """No-op kept for backward compatibility with existing call sites."""

    def set_corner_radius(self, radius: float) -> None:
        """Round the surface (used by the floating fullscreen control bar)."""
        radius = max(0.0, float(radius))
        if radius == self._corner_radius:
            return
        self._corner_radius = radius
        self.update()

    def invalidate_backdrop(self, *_args) -> None:
        """No-op kept for backward compatibility with existing call sites."""

    def _base_color(self, palette: ThemePalette) -> QColor:
        if self._role == "sidebar":
            return QColor(palette.sidebar_bg)
        if self._role == "right_panel":
            return QColor(palette.panel_bg)
        return QColor(palette.topbar_bg)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        palette = theme_manager().palette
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

        # Opaque matte base surface.
        painter.fillRect(rect, self._base_color(palette))

        # Crisp 1px structural hairline divider, or a rounded rim for the
        # floating fullscreen control bar.
        border_col = QColor(*palette.ink_rgb, 18 if palette.is_dark else 20)
        painter.setPen(QPen(border_col, 1.0))
        if rounded and rounded_path is not None:
            painter.setClipping(False)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rim_col = QColor(*palette.ink_rgb, 70 if palette.is_dark else 58)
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