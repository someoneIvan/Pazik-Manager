"""Theme system: typography, light/dark palettes, Liquid Glass QSS and settings.

Keeps backward-compatible module-level exports (``ACCENT``, ``TEXT``, ``MUTED``,
``DANGER``, ``ui_font``, ``font_family``, ``load_stylesheet``, ``app_icon``,
``accent_color``, ``IconProvider``) while providing a live ``ThemeManager`` that
switches between Dark / Light themes and adjusts the Liquid Glass intensity in
real time.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, QSettings, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication

log = logging.getLogger(__name__)

_RESOURCE_ROOT = Path(__file__).resolve().parent.parent / "resources"
_ICON_PATH = _RESOURCE_ROOT / "icons" / "app.png"
_UI_ICON_DIR = _RESOURCE_ROOT / "icons" / "ui"
_FONT_DIR = _RESOURCE_ROOT / "fonts"

#: Windows AppUserModelID.  Windows groups and labels taskbar buttons by this
#: identifier, so it must be set before any window is shown or the taskbar
#: falls back to the generic Python / console icon.
APP_USER_MODEL_ID = "Pazik.PazikManager"

# Preferred UI typeface: IBM Plex Sans (SIL OFL 1.1, neutral grotesque with
# full Cyrillic coverage and true variable weights 100-700), falling back
# cleanly to Segoe UI Variable, Segoe UI, Inter, etc.
FONT_CANDIDATES = (
    "IBM Plex Sans",
    "Segoe UI Variable Text",
    "Segoe UI Variable",
    "Segoe UI",
    "Inter",
    "Helvetica Neue",
    "Arial",
    "DejaVu Sans",
    "sans-serif",
)

#: Base UI size in CSS pixels. A step up from the previous 13 px keeps IBM Plex
#: comfortable to read at 100% DPI without crowding dense panels.
UI_FONT_PX = 14

#: Type scale in CSS pixels (ascending). Every QSS font-size is derived from
#: these so the interface keeps one consistent rhythm.
FONT_PX_2XS = 11.5   # dense captions, calendar header
FONT_PX_XS = 12      # badges, status bar, tooltips
FONT_PX_SM = 12.5    # compact secondary text
FONT_PX_BASE_SM = 13  # secondary text
FONT_PX_MD = 13.5    # standard secondary text
FONT_PX_BASE = UI_FONT_PX
FONT_PX_LG = 14.5    # emphasized values, card headings
FONT_PX_XL = 15      # photo title, coordinates
FONT_PX_2XL = 16     # dialog titles, empty state

# Settings keys under QSettings("Pazik", "PazikManager")
SETTINGS_ORG = "Pazik"
SETTINGS_APP = "PazikManager"
_KEY_THEME = "appearance/theme"
_KEY_GLASS_ENABLED = "appearance/glass_enabled"
_KEY_GLASS_INTENSITY = "appearance/glass_intensity"

DEFAULT_THEME = "dark"
DEFAULT_GLASS_ENABLED = True
DEFAULT_GLASS_INTENSITY = 55

# Backward-compatible palette constants (dark defaults).
ACCENT = "#3b82f6"
TEXT = "#eceef2"
MUTED = "#828794"
DANGER = "#f05c5c"


@dataclass(frozen=True)
class ThemeConfig:
    """User-configurable appearance settings."""

    theme: str = DEFAULT_THEME  # "dark" | "light"
    glass_enabled: bool = DEFAULT_GLASS_ENABLED
    glass_intensity: int = DEFAULT_GLASS_INTENSITY  # 0..100

    @property
    def is_dark(self) -> bool:
        return self.theme != "light"

    @property
    def effective_glass(self) -> float:
        """Normalized Liquid Glass strength in ``[0.0, 1.0]``."""
        if not self.glass_enabled:
            return 0.0
        return max(0.0, min(1.0, self.glass_intensity / 100.0))

    def clamped(self) -> "ThemeConfig":
        name = "light" if self.theme == "light" else "dark"
        intensity = max(0, min(100, int(self.glass_intensity)))
        return ThemeConfig(
            theme=name,
            glass_enabled=bool(self.glass_enabled),
            glass_intensity=intensity,
        )


@dataclass(frozen=True)
class ThemePalette:
    """Semantic colour tokens for a theme (photographer-neutral surfaces)."""

    name: str
    is_dark: bool

    # Base surfaces (neutral grey tones around photographs to preserve colour accuracy)
    window_bg: str
    canvas_bg: str
    sidebar_bg: str
    panel_bg: str
    topbar_bg: str
    card_bg: str
    card_hover: str
    input_bg: str
    input_focus_bg: str
    control_bg: str
    control_hover: str
    control_pressed: str
    control_disabled_bg: str
    menu_bg: str
    viewer_bg: str
    preview_bg: str
    placeholder_bg: str
    placeholder_stroke: str

    # Typography
    text: str
    text_strong: str
    text_secondary: str
    muted: str
    disabled_text: str

    # Accents & semantic colours
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_text: str
    danger: str
    amber: str

    # RGBA helpers (r, g, b tuples for programmatic alpha blending)
    accent_rgb: tuple[int, int, int]
    ink_rgb: tuple[int, int, int]
    glass_tint_rgb: tuple[int, int, int]
    glass_highlight_rgb: tuple[int, int, int]

    # Hairline borders
    border: str
    border_strong: str
    border_subtle: str
    divider: str


DARK_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    window_bg="#131416",
    canvas_bg="#16171a",
    sidebar_bg="#1b1c20",
    panel_bg="#1b1c20",
    topbar_bg="#191a1e",
    card_bg="#212328",
    card_hover="#272a30",
    input_bg="#23252b",
    input_focus_bg="#272a31",
    control_bg="#282b32",
    control_hover="#323640",
    control_pressed="#202329",
    control_disabled_bg="#1f2127",
    menu_bg="#22242a",
    viewer_bg="#0e0f11",
    preview_bg="#111215",
    placeholder_bg="#23252b",
    placeholder_stroke="#3d414b",
    text="#eceef2",
    text_strong="#ffffff",
    text_secondary="#b6bbc6",
    muted="#848996",
    disabled_text="#585d68",
    accent="#3b82f6",
    accent_hover="#5493ff",
    accent_pressed="#2b6ee0",
    accent_text="#ffffff",
    danger="#f05c5c",
    amber="#e2a854",
    accent_rgb=(59, 130, 246),
    ink_rgb=(255, 255, 255),
    glass_tint_rgb=(36, 40, 48),
    glass_highlight_rgb=(255, 255, 255),
    border="rgba(255, 255, 255, 0.08)",
    border_strong="rgba(255, 255, 255, 0.14)",
    border_subtle="rgba(255, 255, 255, 0.05)",
    divider="rgba(255, 255, 255, 0.065)",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    window_bg="#ebedf1",
    canvas_bg="#f5f6f8",
    sidebar_bg="#eceef2",
    panel_bg="#eff0f4",
    topbar_bg="#f3f4f7",
    card_bg="#ffffff",
    card_hover="#f9fafc",
    input_bg="#ffffff",
    input_focus_bg="#ffffff",
    control_bg="#ffffff",
    control_hover="#f1f3f7",
    control_pressed="#e5e8ee",
    control_disabled_bg="#edf0f4",
    menu_bg="#fcfcfd",
    viewer_bg="#e6e8ec",
    preview_bg="#e8eaef",
    placeholder_bg="#e4e7ec",
    placeholder_stroke="#b8bfcc",
    text="#1b1e24",
    text_strong="#0f1116",
    text_secondary="#454b57",
    muted="#6b7280",
    disabled_text="#9da3af",
    accent="#2563eb",
    accent_hover="#1d54d4",
    accent_pressed="#1744b0",
    accent_text="#ffffff",
    danger="#d93f3f",
    amber="#c47a18",
    accent_rgb=(37, 99, 235),
    ink_rgb=(15, 20, 30),
    glass_tint_rgb=(255, 255, 255),
    glass_highlight_rgb=(255, 255, 255),
    border="rgba(15, 20, 30, 0.09)",
    border_strong="rgba(15, 20, 30, 0.16)",
    border_subtle="rgba(15, 20, 30, 0.055)",
    divider="rgba(15, 20, 30, 0.075)",
)


def palette_for(theme_name: str) -> ThemePalette:
    return LIGHT_PALETTE if theme_name == "light" else DARK_PALETTE


_fonts_loaded = False


def _load_bundled_fonts() -> None:
    """Register any .ttf/.otf files shipped in resources/fonts (idempotent)."""
    global _fonts_loaded
    if _fonts_loaded or not _FONT_DIR.is_dir():
        return
    if QApplication.instance() is None:
        return
    for font_file in sorted(_FONT_DIR.iterdir()):
        if font_file.suffix.lower() in (".ttf", ".otf"):
            QFontDatabase.addApplicationFont(str(font_file))
    _fonts_loaded = True


def ui_font(pixel_size: int = UI_FONT_PX) -> QFont:
    """Return the application font, resolving the first available candidate.

    Sizes are expressed in device-independent pixels (not points) so the font
    matches the QSS ``font-size`` scale exactly at every display scaling level.
    """
    _load_bundled_fonts()
    available = set(QFontDatabase.families()) if QApplication.instance() else set()
    family = next((name for name in FONT_CANDIDATES if name in available), None)
    font = QFont(family or FONT_CANDIDATES[0])
    font.setPixelSize(pixel_size)
    return font


def font_family() -> str:
    return ui_font().family()


def _qss_url(path: Path) -> str:
    return path.resolve().as_posix()


def _rgba(rgb: tuple[int, int, int], alpha: float) -> str:
    a = max(0.0, min(1.0, alpha))
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {a:.3f})"


def build_stylesheet(config: ThemeConfig, palette: ThemePalette) -> str:
    """Generate the complete QSS for *config* and *palette*.

    Liquid Glass is intentionally restrained: even at 100% intensity only
    chrome surfaces, subtle cards and primary/icon controls gain specular
    sheen and translucency; inputs, gallery items and metadata text stay crisp
    and neutral for photography work.
    """
    g = config.effective_glass
    is_dark = palette.is_dark

    font_stack = ", ".join(f'"{name}"' for name in FONT_CANDIDATES[:-1]) + ", sans-serif"
    check_svg = _qss_url(_UI_ICON_DIR / "check.svg")
    chevron_svg = _qss_url(
        _UI_ICON_DIR / ("chevron_down_dark.svg" if is_dark else "chevron_down_light.svg")
    )

    # Restrained glass-modulated surfaces (0.0 -> crisp matte, 1.0 -> luminous glass)
    if is_dark:
        card_bg = (
            palette.card_bg
            if g <= 0.0
            else (
                "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                f"stop:0 rgba(255, 255, 255, {0.032 + 0.042 * g:.3f}), "
                f"stop:1 rgba(255, 255, 255, {0.020 + 0.012 * g:.3f}))"
            )
        )
        card_border = (
            palette.border
            if g <= 0.0
            else f"rgba(255, 255, 255, {0.08 + 0.075 * g:.3f})"
        )
        card_top_border = (
            palette.border
            if g <= 0.0
            else f"rgba(255, 255, 255, {0.08 + 0.14 * g:.3f})"
        )
        primary_bg = (
            palette.accent
            if g <= 0.0
            else (
                "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                f"stop:0 rgba(96, 158, 255, {0.92 + 0.08 * (1 - g):.3f}), "
                f"stop:0.5 {palette.accent}, "
                "stop:1 #2b6ee0)"
            )
        )
        primary_border = (
            "1px solid rgba(255, 255, 255, 0.10)"
            if g <= 0.0
            else f"1px solid rgba(255, 255, 255, {0.14 + 0.20 * g:.3f})"
        )
        icon_btn_bg = (
            "rgba(255, 255, 255, 0.045)"
            if g <= 0.0
            else (
                "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                f"stop:0 rgba(255, 255, 255, {0.055 + 0.075 * g:.3f}), "
                f"stop:1 rgba(255, 255, 255, {0.030 + 0.020 * g:.3f}))"
            )
        )
        icon_btn_border = (
            palette.border
            if g <= 0.0
            else f"rgba(255, 255, 255, {0.09 + 0.10 * g:.3f})"
        )
        ghost_hover = f"rgba(255, 255, 255, {0.065 + 0.035 * g:.3f})"
        ghost_pressed = "rgba(255, 255, 255, 0.04)"
        menu_bg = (
            palette.menu_bg
            if g <= 0.0
            else f"rgba(32, 35, 42, {0.97 - 0.08 * g:.3f})"
        )
        scroll_handle = "rgba(255, 255, 255, 0.14)"
        scroll_handle_hover = "rgba(255, 255, 255, 0.26)"
        slider_groove = "rgba(255, 255, 255, 0.12)"
        slider_handle_bg = "#eef1f6"
        slider_handle_border = "rgba(0, 0, 0, 0.25)"
        checkbox_bg = palette.input_bg
        checkbox_border = "rgba(255, 255, 255, 0.22)"
        row_hover = "rgba(255, 255, 255, 0.055)"
        row_selected = _rgba(palette.accent_rgb, 0.24)
        menu_selected = _rgba(palette.accent_rgb, 0.28)
        chip_remove_hover_bg = "rgba(240, 92, 92, 0.20)"
        chip_remove_hover_fg = "#ff8585"
        search_bg = (
            palette.input_bg
            if g <= 0.0
            else f"rgba(38, 41, 49, {0.92 - 0.16 * g:.3f})"
        )
        search_focus_bg = (
            palette.input_focus_bg
            if g <= 0.0
            else f"rgba(44, 48, 58, {0.96 - 0.08 * g:.3f})"
        )
    else:
        card_bg = (
            palette.card_bg
            if g <= 0.0
            else (
                "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                f"stop:0 rgba(255, 255, 255, {0.98 - 0.14 * g:.3f}), "
                f"stop:1 rgba(250, 251, 253, {0.94 - 0.16 * g:.3f}))"
            )
        )
        card_border = (
            palette.border
            if g <= 0.0
            else f"rgba(15, 20, 30, {0.09 + 0.03 * g:.3f})"
        )
        card_top_border = (
            palette.border
            if g <= 0.0
            else f"rgba(255, 255, 255, {0.75 + 0.20 * g:.3f})"
        )
        primary_bg = (
            palette.accent
            if g <= 0.0
            else (
                "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                "stop:0 #3b76f6, "
                f"stop:0.55 {palette.accent}, "
                "stop:1 #1d54d4)"
            )
        )
        primary_border = (
            "1px solid rgba(15, 20, 30, 0.08)"
            if g <= 0.0
            else f"1px solid rgba(255, 255, 255, {0.22 + 0.26 * g:.3f})"
        )
        icon_btn_bg = (
            "rgba(255, 255, 255, 0.72)"
            if g <= 0.0
            else (
                "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
                f"stop:0 rgba(255, 255, 255, {0.82 + 0.14 * g:.3f}), "
                f"stop:1 rgba(244, 246, 250, {0.74 - 0.08 * g:.3f}))"
            )
        )
        icon_btn_border = (
            palette.border
            if g <= 0.0
            else f"rgba(15, 20, 30, {0.10 + 0.03 * g:.3f})"
        )
        ghost_hover = f"rgba(15, 20, 30, {0.055 + 0.02 * g:.3f})"
        ghost_pressed = "rgba(15, 20, 30, 0.09)"
        menu_bg = (
            palette.menu_bg
            if g <= 0.0
            else f"rgba(252, 253, 255, {0.97 - 0.08 * g:.3f})"
        )
        scroll_handle = "rgba(15, 20, 30, 0.18)"
        scroll_handle_hover = "rgba(15, 20, 30, 0.32)"
        slider_groove = "rgba(15, 20, 30, 0.13)"
        slider_handle_bg = "#ffffff"
        slider_handle_border = "rgba(15, 20, 30, 0.22)"
        checkbox_bg = "#ffffff"
        checkbox_border = "rgba(15, 20, 30, 0.26)"
        row_hover = "rgba(15, 20, 30, 0.045)"
        row_selected = _rgba(palette.accent_rgb, 0.14)
        menu_selected = _rgba(palette.accent_rgb, 0.14)
        chip_remove_hover_bg = "rgba(217, 63, 63, 0.14)"
        chip_remove_hover_fg = "#c92a2a"
        search_bg = (
            palette.input_bg
            if g <= 0.0
            else f"rgba(255, 255, 255, {0.92 - 0.14 * g:.3f})"
        )
        search_focus_bg = "#ffffff"

    accent_focus_ring = _rgba(palette.accent_rgb, 0.85)
    accent_hover_soft = _rgba(palette.accent_rgb, 0.14 if is_dark else 0.10)
    accent_pressed_soft = _rgba(palette.accent_rgb, 0.24 if is_dark else 0.18)

    return f"""
/* Pazik Manager — macOS × Windows 11 Fluent ({palette.name}, glass={int(round(g * 100))}%) */

QWidget {{
    background-color: transparent;
    color: {palette.text};
    font-family: {font_stack};
    font-size: {FONT_PX_BASE}px;
}}

QMainWindow,
#RootView {{
    background-color: {palette.window_bg};
}}

QDialog,
QMessageBox,
QInputDialog {{
    background-color: {palette.window_bg};
}}

/* ---- Workspace canvas (photographer-neutral) ------------------------ */
#GalleryHost {{
    background-color: {palette.canvas_bg};
}}

/* ---- Cards (structured Fluent surfaces, restrained glass sheen) ----- */
QFrame#InfoCard,
QFrame#FilterCard,
QFrame#SettingsCard {{
    background-color: {card_bg};
    border: 1px solid {card_border};
    border-top-color: {card_top_border};
    border-radius: 10px;
}}

QFrame#TagChip {{
    background-color: {palette.card_bg};
    border: 1px solid {palette.border};
    border-radius: 6px;
}}

QFrame#PanelDivider {{
    background-color: {palette.divider};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}

/* ---- Map overlays ---------------------------------------------------- */
QFrame#MapToolbar {{
    background-color: {menu_bg};
    border: 1px solid {palette.border_strong};
    border-radius: 8px;
}}

QLabel#MapBadge {{
    background-color: {menu_bg};
    border: 1px solid {palette.border};
    border-radius: 8px;
    padding: 4px 10px;
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
}}

QPushButton#MapOpen {{
    background-color: {menu_bg};
    border: 1px solid {palette.border_strong};
    border-radius: 8px;
    padding: 4px 10px;
    color: {palette.text};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QPushButton#MapOpen:hover {{
    background-color: {ghost_hover};
    border-color: {palette.accent};
}}

QPushButton#MapOpen:pressed {{
    background-color: {ghost_pressed};
}}

QFrame#ToolbarDivider {{
    background-color: {palette.divider};
    min-width: 1px;
    max-width: 1px;
    margin-top: 6px;
    margin-bottom: 6px;
}}

/* ---- Menu bar ------------------------------------------------------- */
QMenuBar {{
    background-color: {palette.window_bg};
    color: {palette.text_secondary};
    padding: 3px 8px;
    border-bottom: 1px solid {palette.border_subtle};
    font-size: {FONT_PX_MD}px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 4px 10px;
    border-radius: 6px;
}}

QMenuBar::item:selected,
QMenuBar::item:pressed {{
    background-color: {row_hover};
    color: {palette.text_strong};
}}

QMenu {{
    background-color: {menu_bg};
    border: 1px solid {palette.border_strong};
    border-radius: 9px;
    padding: 5px;
    color: {palette.text};
}}

QMenu::item {{
    padding: 6px 20px 6px 12px;
    border-radius: 6px;
}}

QMenu::item:selected {{
    background-color: {menu_selected};
    color: {palette.text_strong};
}}

QMenu::item:disabled {{
    color: {palette.disabled_text};
}}

QMenu::separator {{
    height: 1px;
    background: {palette.divider};
    margin: 4px 8px;
}}

/* ---- Search / text inputs ------------------------------------------ */
QLineEdit {{
    background-color: {palette.input_bg};
    border: 1px solid {palette.border};
    border-radius: 8px;
    padding: 6px 10px;
    selection-background-color: {palette.accent};
    selection-color: {palette.accent_text};
    color: {palette.text};
}}

QLineEdit:hover {{
    border-color: {palette.border_strong};
}}

QLineEdit:focus {{
    background-color: {palette.input_focus_bg};
    border: 1px solid {accent_focus_ring};
}}

QLineEdit#SearchField {{
    background-color: {search_bg};
    border: 1px solid {palette.border};
    border-radius: 9px;
    padding: 6px 12px;
    min-height: 20px;
}}

QLineEdit#SearchField:hover {{
    border-color: {palette.border_strong};
}}

QLineEdit#SearchField:focus {{
    background-color: {search_focus_bg};
    border: 1px solid {accent_focus_ring};
}}

QLineEdit#SidebarSearch {{
    background-color: {palette.input_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: 6px;
    padding: 3px 7px;
    color: {palette.text};
    font-size: {FONT_PX_XS}px;
}}

QLineEdit#SidebarSearch:hover {{
    border-color: {palette.border_strong};
}}

QLineEdit#SidebarSearch:focus {{
    background-color: {palette.input_focus_bg};
    border: 1px solid {accent_focus_ring};
}}

/* ---- Buttons -------------------------------------------------------- */
QPushButton {{
    background-color: {palette.control_bg};
    border: 1px solid {palette.border};
    border-radius: 8px;
    padding: 6px 13px;
    color: {palette.text};
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {palette.control_hover};
    border-color: {palette.border_strong};
}}

QPushButton:pressed {{
    background-color: {palette.control_pressed};
}}

QPushButton:focus {{
    border-color: {accent_focus_ring};
}}

QPushButton:disabled {{
    background-color: {palette.control_disabled_bg};
    color: {palette.disabled_text};
    border-color: {palette.border_subtle};
}}

QPushButton#Primary {{
    background: {primary_bg};
    border: {primary_border};
    color: {palette.accent_text};
    font-weight: 500;
}}

QPushButton#Primary:hover {{
    background: {palette.accent_hover};
    border-color: rgba(255, 255, 255, 0.25);
}}

QPushButton#Primary:pressed {{
    background: {palette.accent_pressed};
}}

QPushButton#Primary:disabled {{
    background: {_rgba(palette.accent_rgb, 0.35)};
    border-color: transparent;
    color: rgba(255, 255, 255, 0.65);
}}

QPushButton#Ghost {{
    background-color: transparent;
    border: 1px solid {palette.border};
    color: {palette.text};
}}

QPushButton#Ghost:hover {{
    background-color: {ghost_hover};
    border-color: {palette.border_strong};
}}

QPushButton#Ghost:pressed {{
    background-color: {ghost_pressed};
}}

QPushButton#Ghost:disabled {{
    background-color: transparent;
    border-color: {palette.border_subtle};
    color: {palette.disabled_text};
}}

QPushButton#CompactGhost {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 8px;
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QPushButton#CompactGhost:hover {{
    background-color: {ghost_hover};
    color: {palette.text};
}}

QPushButton#CompactGhost:pressed {{
    background-color: {ghost_pressed};
}}

QPushButton#IconButton {{
    background: {icon_btn_bg};
    border: 1px solid {icon_btn_border};
    border-radius: 8px;
    padding: 0px;
}}

QPushButton#IconButton:hover {{
    background-color: {accent_hover_soft};
    border-color: {_rgba(palette.accent_rgb, 0.50)};
}}

QPushButton#IconButton:pressed {{
    background-color: {accent_pressed_soft};
}}

QPushButton#IconButton:focus {{
    border-color: {accent_focus_ring};
}}

/* Flat icon actions used by the inspector / filter header. */
QPushButton#PanelIconButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0px;
    color: {palette.muted};
    font-size: {FONT_PX_LG}px;
    font-weight: 500;
}}

QPushButton#PanelIconButton:hover {{
    background-color: {ghost_hover};
    border-color: {palette.border};
}}

QPushButton#PanelIconButton:pressed {{
    background-color: {ghost_pressed};
}}

QPushButton#PanelIconButton:focus {{
    background-color: transparent;
    border-color: {accent_focus_ring};
}}

QPushButton#PanelIconButton:disabled {{
    color: {palette.disabled_text};
    background-color: transparent;
    border-color: transparent;
}}

QPushButton#Compact {{
    background-color: transparent;
    border: 1px solid {palette.border};
    border-radius: 6px;
    padding: 3px 9px;
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QPushButton#Compact:hover {{
    background-color: {ghost_hover};
    border-color: {palette.border_strong};
    color: {palette.text};
}}

QPushButton#Compact:pressed {{
    background-color: {ghost_pressed};
}}

QPushButton#Compact:disabled {{
    color: {palette.disabled_text};
    border-color: {palette.border_subtle};
}}

QPushButton#ChipRemove {{
    background-color: transparent;
    border: none;
    border-radius: 8px;
    padding: 0;
    color: {palette.muted};
    font-size: {FONT_PX_MD}px;
}}

QPushButton#ChipRemove:hover {{
    background-color: {chip_remove_hover_bg};
    color: {chip_remove_hover_fg};
}}

/* ---- Lists / trees -------------------------------------------------- */
QListWidget,
QTreeWidget,
QListView,
QTreeView {{
    background-color: transparent;
    border: none;
    outline: none;
}}

QTreeWidget::item,
QListView::item {{
    border-radius: 7px;
    padding: 4px 7px;
}}

QListWidget::item:hover,
QTreeWidget::item:hover {{
    background-color: {row_hover};
}}

QListWidget::item:selected,
QTreeWidget::item:selected {{
    background-color: {row_selected};
    color: {palette.text_strong};
}}

QHeaderView::section {{
    background-color: transparent;
    color: {palette.muted};
    border: none;
    border-bottom: 1px solid {palette.divider};
    padding: 5px 8px;
    font-weight: 500;
}}

/* Sidebar tree: highlight is painted by _SidebarItemDelegate. */
QTreeWidget#SidebarTree {{
    background-color: transparent;
    border: none;
    outline: none;
    show-decoration-selected: 0;
    font-size: {FONT_PX_BASE_SM}px;
}}

QTreeWidget#SidebarTree::item {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 3px 5px;
}}

QTreeWidget#SidebarTree::item:hover,
QTreeWidget#SidebarTree::item:selected {{
    background: transparent;
}}

QTreeWidget#SidebarTree::item:selected {{
    color: {palette.text_strong};
}}

/* Gallery: painted by _GalleryItemDelegate on the neutral canvas. */
QListWidget#Gallery {{
    background-color: {palette.canvas_bg};
    border: none;
    padding: 8px 12px;
}}

QListWidget#Gallery::item {{
    background: transparent;
    border: none;
    margin: 0px;
    padding: 0px;
}}

QLabel#EmptyState {{
    background-color: {palette.canvas_bg};
    color: {palette.muted};
    font-size: {FONT_PX_2XL}px;
    padding: 40px;
}}

/* ---- Scroll areas & macOS-style slim scrollbars --------------------- */
QScrollArea {{
    border: none;
    background: transparent;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 3px 1px 3px 1px;
}}

QScrollBar::handle:vertical {{
    background: {scroll_handle};
    border-radius: 4px;
    min-height: 32px;
}}

QScrollBar::handle:vertical:hover {{
    background: {scroll_handle_hover};
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 1px 3px 1px 3px;
}}

QScrollBar::handle:horizontal {{
    background: {scroll_handle};
    border-radius: 4px;
    min-width: 32px;
}}

QScrollBar::handle:horizontal:hover {{
    background: {scroll_handle_hover};
}}

QScrollBar::add-line,
QScrollBar::sub-line {{
    height: 0px;
    width: 0px;
}}

QScrollBar::add-page,
QScrollBar::sub-page {{
    background: transparent;
}}

/* ---- Combo / Date / Spin inputs ------------------------------------- */
QDateEdit,
QComboBox,
QSpinBox {{
    background-color: {palette.input_bg};
    border: 1px solid {palette.border};
    border-radius: 7px;
    padding: 5px 8px;
    color: {palette.text};
}}

QDateEdit:hover,
QComboBox:hover,
QSpinBox:hover {{
    border-color: {palette.border_strong};
}}

QDateEdit:focus,
QComboBox:focus,
QSpinBox:focus {{
    border: 1px solid {accent_focus_ring};
}}

QDateEdit:disabled,
QComboBox:disabled {{
    color: {palette.disabled_text};
    background-color: {palette.control_disabled_bg};
    border-color: {palette.border_subtle};
}}

/* Tight single-line inputs used by the compact right-hand filter block. */
QDateEdit#FilterDate,
QComboBox#FilterCombo {{
    background-color: {palette.input_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: 6px;
    padding: 2px 6px;
    font-size: {FONT_PX_XS}px;
    color: {palette.text};
}}

QDateEdit#FilterDate:hover,
QComboBox#FilterCombo:hover {{
    border-color: {palette.border_strong};
}}

QDateEdit#FilterDate:focus,
QComboBox#FilterCombo:focus {{
    border-color: {accent_focus_ring};
}}

QDateEdit#FilterDate:disabled {{
    color: {palette.disabled_text};
    background-color: transparent;
    border-color: {palette.border_subtle};
}}

QDateEdit#FilterDate::drop-down,
QComboBox#FilterCombo::drop-down {{
    width: 18px;
}}

QDateEdit#FilterDate::down-arrow,
QComboBox#FilterCombo::down-arrow {{
    width: 10px;
    height: 10px;
}}

QComboBox::drop-down,
QDateEdit::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    border: none;
    width: 22px;
}}

QComboBox::down-arrow,
QDateEdit::down-arrow {{
    image: url("{chevron_svg}");
    width: 11px;
    height: 11px;
}}

QComboBox QAbstractItemView {{
    background-color: {palette.menu_bg};
    border: 1px solid {palette.border_strong};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {menu_selected};
    selection-color: {palette.text_strong};
    color: {palette.text};
    outline: none;
}}

QComboBox QAbstractItemView::item {{
    min-height: 26px;
    padding: 2px 8px;
    border: none;
    border-radius: 5px;
}}

QComboBox QAbstractItemView::item:selected {{
    background-color: {menu_selected};
    color: {palette.text_strong};
}}

/* Calendar popup inside QDateEdit */
QCalendarWidget QWidget {{
    background-color: {palette.menu_bg};
    color: {palette.text};
}}

QCalendarWidget QWidget#qt_calendar_navigationbar {{
    background-color: {palette.card_bg};
    border-bottom: 1px solid {palette.divider};
    padding: 4px;
}}

QCalendarWidget QToolButton {{
    color: {palette.text};
    background: transparent;
    border-radius: 6px;
    padding: 4px 8px;
    font-weight: 500;
}}

QCalendarWidget QToolButton:hover {{
    background-color: {row_hover};
}}

QCalendarWidget QAbstractItemView:enabled {{
    background-color: {palette.menu_bg};
    color: {palette.text};
    selection-background-color: {palette.accent};
    selection-color: {palette.accent_text};
}}

QCalendarWidget QAbstractItemView:disabled {{
    color: {palette.disabled_text};
}}

QCalendarWidget QTableView {{
    background-color: {palette.menu_bg};
    alternate-background-color: {palette.menu_bg};
    color: {palette.text};
    outline: none;
    selection-background-color: {palette.accent};
    selection-color: {palette.accent_text};
}}

QCalendarWidget QHeaderView::section {{
    background-color: {palette.control_bg};
    color: {palette.muted};
    border: none;
    padding: 4px 2px;
    font-size: {FONT_PX_2XS}px;
    font-weight: 600;
}}

QCalendarWidget QTableView QTableCornerButton::section {{
    background-color: {palette.control_bg};
    border: none;
}}

/* ---- Check boxes (crisp Fluent/macOS check mark) -------------------- */
QCheckBox {{
    spacing: 8px;
    color: {palette.text_secondary};
}}

QCheckBox:hover {{
    color: {palette.text};
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1px solid {checkbox_border};
    background-color: {checkbox_bg};
}}

QCheckBox::indicator:hover {{
    border-color: {palette.accent};
}}

QCheckBox::indicator:checked {{
    background-color: {palette.accent};
    border-color: {palette.accent};
    image: url("{check_svg}");
}}

QCheckBox::indicator:checked:hover {{
    background-color: {palette.accent_hover};
    border-color: {palette.accent_hover};
}}

QCheckBox::indicator:disabled {{
    border-color: {palette.border_subtle};
    background-color: {palette.control_disabled_bg};
}}

QCheckBox#FilterToggle {{
    spacing: 4px;
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
}}

QCheckBox#FilterToggle::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 4px;
}}

QCheckBox#FilterToggle::indicator:checked {{
    background-color: {palette.accent};
    border-color: {palette.accent};
    image: url("{check_svg}");
}}

/* ---- Group boxes ---------------------------------------------------- */
QGroupBox {{
    background-color: {card_bg};
    border: 1px solid {palette.border};
    border-radius: 10px;
    margin-top: 16px;
    padding: 12px 10px 8px 10px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 5px;
    color: {palette.muted};
    font-size: {FONT_PX_SM}px;
    font-weight: 600;
}}

/* ---- Labels & typography hierarchy ---------------------------------- */
QLabel#SectionTitle {{
    font-size: {FONT_PX_2XS}px;
    font-weight: 600;
    letter-spacing: 0.9px;
    color: {palette.muted};
}}

QLabel#PanelTitle {{
    font-size: {FONT_PX_MD}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#PanelSectionTitle {{
    font-size: {FONT_PX_SM}px;
    font-weight: 600;
    color: {palette.text_secondary};
}}

QLabel#Heading {{
    font-size: {FONT_PX_BASE_SM}px;
    font-weight: 700;
    letter-spacing: 1.2px;
    color: {palette.text_strong};
}}

QLabel#Muted {{
    color: {palette.muted};
    font-size: {FONT_PX_MD}px;
}}

QLabel#MutedSmall {{
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
}}

QLabel#PanelHint {{
    color: {palette.muted};
    font-size: {FONT_PX_2XS}px;
}}

QLabel#MetaKey {{
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
}}

QLabel#MetaValue {{
    color: {palette.text};
    font-size: {FONT_PX_SM}px;
}}

QLabel#MetaPath {{
    color: {palette.text_secondary};
    font-size: {FONT_PX_2XS}px;
}}

QLabel#PhotoTitle {{
    font-size: {FONT_PX_LG}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#PhotoSummary {{
    color: {palette.muted};
    font-size: {FONT_PX_2XS}px;
}}

QLabel#PhotoSummary[error="true"] {{
    color: {palette.danger};
}}

QLabel#TagChipName {{
    color: {palette.text};
    font-size: {FONT_PX_XS}px;
}}

QLabel#EmptyHint {{
    color: {palette.text_secondary};
    font-size: {FONT_PX_MD}px;
    font-weight: 500;
}}

QLabel#FilterCount {{
    background-color: {palette.accent};
    border-radius: 7px;
    padding: 0px 4px;
    color: {palette.accent_text};
    font-size: {FONT_PX_2XS}px;
    font-weight: 600;
}}

QLabel#GeoCoords {{
    font-size: {FONT_PX_BASE_SM}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#GeoCoords[placeholder="true"] {{
    font-size: {FONT_PX_SM}px;
    font-weight: 400;
    color: {palette.muted};
}}

QLabel#GeoDms {{
    font-size: {FONT_PX_2XS}px;
    color: {palette.muted};
}}

QLabel#DialogTitle {{
    font-size: {FONT_PX_2XL}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#ErrorText {{
    color: {palette.danger};
    font-size: {FONT_PX_MD}px;
}}

QLabel#Preview {{
    background-color: {palette.preview_bg};
    border: 1px solid {palette.border};
    border-radius: 8px;
    color: {palette.muted};
}}

QLabel#ViewerTitle {{
    font-size: {FONT_PX_BASE}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#BadgeValue {{
    color: {palette.accent};
    font-weight: 600;
    font-size: {FONT_PX_MD}px;
}}

/* ---- Status bar ----------------------------------------------------- */
QStatusBar {{
    background-color: {palette.window_bg};
    color: {palette.muted};
    border-top: 1px solid {palette.divider};
    font-size: {FONT_PX_BASE_SM}px;
}}

QStatusBar::item {{
    border: none;
}}

/* ---- Splitters ------------------------------------------------------ */
QSplitter::handle {{
    background-color: {palette.border_subtle};
}}

QSplitter::handle:hover {{
    background-color: {_rgba(palette.accent_rgb, 0.45)};
}}

QSplitter::handle:horizontal {{
    width: 1px;
}}

QSplitter::handle:vertical {{
    height: 1px;
}}

/* ---- Progress ------------------------------------------------------- */
QProgressBar {{
    background-color: {slider_groove};
    border: none;
    border-radius: 5px;
    text-align: center;
    color: {palette.text};
    font-size: {FONT_PX_2XS}px;
    min-height: 14px;
    max-height: 18px;
}}

QProgressBar::chunk {{
    background-color: {palette.accent};
    border-radius: 5px;
}}

/* ---- Slider (Fluent/macOS refined) ---------------------------------- */
QSlider::groove:horizontal {{
    height: 4px;
    background: {slider_groove};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {palette.accent};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal:disabled {{
    background: {palette.disabled_text};
}}

QSlider::handle:horizontal {{
    background: {slider_handle_bg};
    border: 1px solid {slider_handle_border};
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 8px;
}}

QSlider::handle:horizontal:hover {{
    border-color: {palette.accent};
}}

QSlider::handle:horizontal:disabled {{
    background: {palette.control_disabled_bg};
    border-color: {palette.border};
}}

/* ---- Tooltips ------------------------------------------------------- */
QToolTip {{
    background-color: {palette.menu_bg};
    color: {palette.text};
    border: 1px solid {palette.border_strong};
    border-radius: 7px;
    padding: 5px 9px;
    font-size: {FONT_PX_BASE_SM}px;
}}
"""


def build_palette(p: ThemePalette) -> QPalette:
    """Build a matching QPalette so Fusion-drawn details (native controls,
    clear buttons, focus frames, calendar accents) follow the active theme."""
    qp = QPalette()
    qp.setColor(QPalette.ColorRole.Window, QColor(p.window_bg))
    qp.setColor(QPalette.ColorRole.WindowText, QColor(p.text))
    qp.setColor(QPalette.ColorRole.Base, QColor(p.input_bg))
    qp.setColor(QPalette.ColorRole.AlternateBase, QColor(p.card_bg))
    qp.setColor(QPalette.ColorRole.Text, QColor(p.text))
    qp.setColor(QPalette.ColorRole.Button, QColor(p.control_bg))
    qp.setColor(QPalette.ColorRole.ButtonText, QColor(p.text))
    qp.setColor(QPalette.ColorRole.BrightText, QColor(p.danger))
    qp.setColor(QPalette.ColorRole.Highlight, QColor(p.accent))
    qp.setColor(QPalette.ColorRole.HighlightedText, QColor(p.accent_text))
    qp.setColor(QPalette.ColorRole.ToolTipBase, QColor(p.menu_bg))
    qp.setColor(QPalette.ColorRole.ToolTipText, QColor(p.text))
    qp.setColor(QPalette.ColorRole.PlaceholderText, QColor(p.muted))
    qp.setColor(QPalette.ColorRole.Link, QColor(p.accent))
    qp.setColor(QPalette.ColorRole.Light, QColor(p.control_hover))
    qp.setColor(QPalette.ColorRole.Midlight, QColor(p.control_bg))
    qp.setColor(QPalette.ColorRole.Dark, QColor(p.control_pressed))
    qp.setColor(QPalette.ColorRole.Mid, QColor(p.placeholder_bg))
    qp.setColor(QPalette.ColorRole.Shadow, QColor(p.window_bg))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.PlaceholderText,
    ):
        qp.setColor(QPalette.ColorGroup.Disabled, role, QColor(p.disabled_text))
    return qp


class ThemeManager(QObject):
    """Central runtime theme & Liquid Glass state with QSettings persistence."""

    changed = pyqtSignal(object, object)  # (ThemeConfig, ThemePalette)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._config = self._load_from_settings()
        self._palette = palette_for(self._config.theme)

    @staticmethod
    def _load_from_settings() -> ThemeConfig:
        settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        theme = str(settings.value(_KEY_THEME, DEFAULT_THEME) or DEFAULT_THEME)
        raw_enabled = settings.value(_KEY_GLASS_ENABLED, DEFAULT_GLASS_ENABLED)
        if isinstance(raw_enabled, str):
            glass_enabled = raw_enabled.lower() not in ("false", "0", "no", "")
        else:
            glass_enabled = bool(raw_enabled)
        try:
            glass_intensity = int(
                settings.value(_KEY_GLASS_INTENSITY, DEFAULT_GLASS_INTENSITY)
            )
        except (TypeError, ValueError):
            glass_intensity = DEFAULT_GLASS_INTENSITY
        return ThemeConfig(
            theme=theme,
            glass_enabled=glass_enabled,
            glass_intensity=glass_intensity,
        ).clamped()

    @staticmethod
    def _save_to_settings(config: ThemeConfig) -> None:
        settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        settings.setValue(_KEY_THEME, config.theme)
        settings.setValue(_KEY_GLASS_ENABLED, config.glass_enabled)
        settings.setValue(_KEY_GLASS_INTENSITY, config.glass_intensity)

    @property
    def config(self) -> ThemeConfig:
        return self._config

    @property
    def palette(self) -> ThemePalette:
        return self._palette

    def stylesheet(self) -> str:
        return build_stylesheet(self._config, self._palette)

    def set_config(self, config: ThemeConfig, *, persist: bool = True) -> None:
        config = config.clamped()
        if config == self._config:
            return
        self._config = config
        self._palette = palette_for(config.theme)
        if persist:
            self._save_to_settings(config)
        self.apply_to_app()
        self.changed.emit(self._config, self._palette)

    def set_theme(self, theme_name: str, *, persist: bool = True) -> None:
        self.set_config(
            ThemeConfig(
                theme=theme_name,
                glass_enabled=self._config.glass_enabled,
                glass_intensity=self._config.glass_intensity,
            ),
            persist=persist,
        )

    def set_glass_enabled(self, enabled: bool, *, persist: bool = True) -> None:
        self.set_config(
            ThemeConfig(
                theme=self._config.theme,
                glass_enabled=bool(enabled),
                glass_intensity=self._config.glass_intensity,
            ),
            persist=persist,
        )

    def set_glass_intensity(self, intensity: int, *, persist: bool = True) -> None:
        self.set_config(
            ThemeConfig(
                theme=self._config.theme,
                glass_enabled=self._config.glass_enabled,
                glass_intensity=int(intensity),
            ),
            persist=persist,
        )

    def reset_defaults(self, *, persist: bool = True) -> None:
        self.set_config(ThemeConfig(), persist=persist)

    def apply_to_app(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setPalette(build_palette(self._palette))
            app.setStyleSheet(self.stylesheet())


_MANAGER: Optional[ThemeManager] = None


def theme_manager() -> ThemeManager:
    """Return the process-wide :class:`ThemeManager` singleton."""
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = ThemeManager()
    return _MANAGER


def current_palette() -> ThemePalette:
    return theme_manager().palette


def current_config() -> ThemeConfig:
    return theme_manager().config


def load_stylesheet() -> str:
    """Return the active QSS stylesheet (compatible with legacy entry points)."""
    return theme_manager().stylesheet()


#: Raster sizes bundled into ``resources/icons/app.ico`` by
#: ``resources/icons/make_icon.py``.  Windows picks the closest match for the
#: current DPI, so 16/32/48 px keep the taskbar button crisp.
_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
_ICON_CACHE: Optional[QIcon] = None
_ICON_CACHE_KEY: Optional[bool] = None
_TASKBAR_ID_APPLIED = False


def _draw_app_glyph(painter: QPainter, size: int, dark: bool) -> None:
    """Paint the Pazik mark on a *size* × *size* grid.

    A rounded dark tile carries an upright white photograph with an accent-blue
    viewfinder corner and one accent bar.  Upright (not tilted) and with very
    few shapes, so it stays legible at the 16–32 px taskbar sizes.  Everything
    is drawn in code so the icon follows the active theme.
    """
    painter.save()
    painter.scale(size / 512.0, size / 512.0)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    background = QColor("#14161a") if dark else QColor("#eef1f6")
    accent = QColor("#4f8cff")
    paper = QColor("#ffffff") if dark else QColor("#1b1e24")

    tile = QPainterPath()
    tile.addRoundedRect(28, 28, 456, 456, 104, 104)
    painter.fillPath(tile, background)

    # Photograph: one upright sheet with generous margins.
    sheet = QPainterPath()
    sheet.addRoundedRect(132, 108, 248, 296, 22, 22)
    painter.fillPath(sheet, paper)

    # Viewfinder corner (the detail that reads as "photo" when tiny).
    corner = QPainterPath()
    corner.moveTo(176, 300)
    corner.lineTo(176, 196)
    corner.lineTo(280, 196)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(accent, 28)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.strokePath(corner, pen)

    # One accent bar grounds the sheet without adding noise.
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(accent)
    painter.drawRoundedRect(176, 336, 160, 26, 13, 13)

    painter.restore()


def _build_icon_pixmap(size: int, dark: bool) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _draw_app_glyph(painter, size, dark)
    painter.end()
    return pixmap


def _build_icon(dark: bool) -> QIcon:
    """Bake one 256 px master, then let Qt downscale for the smaller sizes.

    Rendering 16/24/32 px from scratch made the thin strokes disintegrate;
    scaling a single master keeps the geometry intact at every size.
    """
    master = _build_icon_pixmap(256, dark)
    icon = QIcon()
    for size in _ICON_SIZES:
        pixmap = (
            master
            if size == 256
            else master.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        icon.addPixmap(pixmap, QIcon.Mode.Normal)
        icon.addPixmap(pixmap, QIcon.Mode.Disabled, QIcon.State.Off)
    return icon


def set_taskbar_icon() -> None:
    """Make Windows show the Pazik icon on the taskbar.

    Windows groups and labels taskbar buttons by AppUserModelID; without it the
    window is filed under ``python.exe`` with the generic console icon.  The
    window icon itself is set by :func:`app_icon` in ``main.py`` and refreshed
    on theme changes.  Best-effort and a no-op off Windows.
    """
    global _TASKBAR_ID_APPLIED
    if _TASKBAR_ID_APPLIED or sys.platform != "win32":
        return
    _TASKBAR_ID_APPLIED = True
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            APP_USER_MODEL_ID
        )
    except Exception:  # pragma: no cover - platform best-effort
        log.debug("Could not set the Windows AppUserModelID", exc_info=True)


def app_icon() -> QIcon:
    """Return the application icon used by the window and the taskbar.

    ``app.ico`` wins when present (crisp at every Windows DPI); otherwise the
    same mark is drawn in code so a plain checkout still gets a proper icon.
    The result is cached per theme (dark / light).
    """
    global _ICON_CACHE, _ICON_CACHE_KEY
    dark = theme_manager().config.is_dark
    if _ICON_CACHE is not None and _ICON_CACHE_KEY == dark:
        return _ICON_CACHE
    ico_path = _RESOURCE_ROOT / "icons" / "app.ico"
    icon = QIcon(str(ico_path)) if ico_path.is_file() else QIcon()
    if icon.isNull():
        icon = _build_icon(dark)
    if icon.isNull() and _ICON_PATH.is_file():
        icon = QIcon(str(_ICON_PATH))
    _ICON_CACHE = icon
    _ICON_CACHE_KEY = dark
    return icon


def accent_color() -> QColor:
    return QColor(current_palette().accent)


class IconProvider(QObject):
    """Optional file-based icon loader kept for backward compatibility."""

    changed = pyqtSignal()

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._dir = _RESOURCE_ROOT / "icons"

    def icon(self, name: str) -> QIcon:
        for ext in (".svg", ".png", ".ico"):
            candidate = self._dir / f"{name}{ext}"
            if candidate.is_file():
                return QIcon(str(candidate))
        return QIcon()
