"""Theme system: typography, light/dark palettes, QSS and settings.

Keeps backward-compatible module-level exports (``ACCENT``, ``TEXT``, ``MUTED``,
``DANGER``, ``ui_font``, ``font_family``, ``load_stylesheet``, ``app_icon``,
``accent_color``, ``IconProvider``) while providing a live ``ThemeManager`` that
switches between Dark / Light themes in real time.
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
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QRadialGradient,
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

#: Type scale in CSS pixels (ascending). Five steps are enough for a desktop
#: tool: caption, secondary, body, emphasis and display. Keeping the scale
#: small is what makes dense panels feel composed instead of generated.
FONT_PX_2XS = 11     # dense captions, calendar header
FONT_PX_XS = 12      # badges, status bar, tooltips
FONT_PX_SM = 12      # compact secondary text
FONT_PX_BASE_SM = 13  # secondary text
FONT_PX_MD = 13      # standard secondary text
FONT_PX_BASE = UI_FONT_PX
FONT_PX_LG = 15      # emphasized values, card headings
FONT_PX_XL = 16      # photo title, coordinates
FONT_PX_2XL = 18     # dialog titles, empty state

#: Shared geometry keeps Fluent-style controls and soft macOS surfaces coherent.
RADIUS_SM = 6
RADIUS_CONTROL = 8
RADIUS_CARD = 12
RADIUS_MENU = 12
RADIUS_DIALOG = 16
TRANSITION_MS = 160

# Settings keys under QSettings("Pazik", "PazikManager")
SETTINGS_ORG = "Pazik"
SETTINGS_APP = "PazikManager"
_KEY_THEME = "appearance/theme"

DEFAULT_THEME = "dark"

# Backward-compatible palette constants (dark defaults).
ACCENT = "#3478D4"
TEXT = "#e9e9e9"
MUTED = "#969696"
DANGER = "#e75b52"

# Synthetic photo colours used only by the appearance preview.
PREVIEW_PHOTO_COLORS = (
    ("#8b6b4f", "#5f6f5a", "#7b5b4a"),
    ("#4f6373", "#8a7a55", "#6a5b4c"),
)


@dataclass(frozen=True)
class ThemeConfig:
    """User-configurable appearance settings."""

    theme: str = DEFAULT_THEME  # "dark" | "light"

    @property
    def is_dark(self) -> bool:
        return self.theme != "light"

    def clamped(self) -> "ThemeConfig":
        name = "light" if self.theme == "light" else "dark"
        return ThemeConfig(theme=name)


@dataclass(frozen=True)
class ThemePalette:
    """Semantic colour tokens for a theme (photographer-neutral surfaces)."""

    name: str
    is_dark: bool

    # Neutral surfaces keep photographs as the primary visual element.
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
    map_placeholder_bg: str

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
    selection: str
    danger: str
    amber: str
    success: str

    # RGBA helpers (r, g, b tuples for programmatic alpha blending)
    accent_rgb: tuple[int, int, int]
    ink_rgb: tuple[int, int, int]
    highlight_rgb: tuple[int, int, int]
    shadow_rgb: tuple[int, int, int]
    shadow_alpha: int

    # Hairline borders
    border: str
    border_strong: str
    border_subtle: str
    divider: str


DARK_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    window_bg="#212121",
    canvas_bg="#212121",
    sidebar_bg="#2d2d2d",
    panel_bg="#2d2d2d",
    topbar_bg="#373737",
    card_bg="#373737",
    card_hover="#404040",
    input_bg="#2d2d2d",
    input_focus_bg="#343434",
    control_bg="#373737",
    control_hover="#474747",
    control_pressed="#2d2d2d",
    control_disabled_bg="#292929",
    menu_bg="#373737",
    viewer_bg="#181818",
    preview_bg="#2d2d2d",
    placeholder_bg="#373737",
    placeholder_stroke="#474747",
    map_placeholder_bg="#E8EAED",
    text="#e9e9e9",
    text_strong="#f5f5f5",
    text_secondary="#969696",
    muted="#969696",
    disabled_text="#787878",
    accent="#3478D4",
    accent_hover="#4d84c7",
    accent_pressed="#2b63a9",
    accent_text="#ffffff",
    selection="#4d84c7",
    danger="#e75b52",
    amber="#f2c14e",
    success="#6ccb5f",
    accent_rgb=(52, 120, 212),
    ink_rgb=(233, 233, 233),
    highlight_rgb=(255, 255, 255),
    shadow_rgb=(0, 0, 0),
    shadow_alpha=72,
    border="#474747",
    border_strong="#5a5a5a",
    border_subtle="rgba(233, 233, 233, 0.06)",
    divider="#474747",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    window_bg="#F3F4F5",
    canvas_bg="#F3F4F5",
    sidebar_bg="#FFFFFF",
    panel_bg="#FFFFFF",
    topbar_bg="#FFFFFF",
    card_bg="#EBEDF0",
    card_hover="#E2E5E9",
    input_bg="#FFFFFF",
    input_focus_bg="#FFFFFF",
    control_bg="#FFFFFF",
    control_hover="#EBEDF0",
    control_pressed="#DEE1E5",
    control_disabled_bg="#F0F1F3",
    menu_bg="#FFFFFF",
    viewer_bg="#EBEDF0",
    preview_bg="#F3F4F5",
    placeholder_bg="#EBEDF0",
    placeholder_stroke="#dcdee2",
    map_placeholder_bg="#E8EAED",
    text="#242424",
    text_strong="#171717",
    text_secondary="#747474",
    muted="#747474",
    disabled_text="#A0A0A0",
    accent="#3478D4",
    accent_hover="#4d84c7",
    accent_pressed="#2b63a9",
    accent_text="#ffffff",
    selection="#4d84c7",
    danger="#c42b1c",
    amber="#9a6700",
    success="#107c10",
    accent_rgb=(52, 120, 212),
    ink_rgb=(36, 36, 36),
    highlight_rgb=(255, 255, 255),
    shadow_rgb=(36, 36, 36),
    shadow_alpha=32,
    border="#dcdee2",
    border_strong="#c6c9cf",
    border_subtle="rgba(36, 36, 36, 0.06)",
    divider="#dcdee2",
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


def _hex_rgb(value: str) -> tuple[int, int, int]:
    color = QColor(value)
    return color.red(), color.green(), color.blue()


def build_stylesheet(config: ThemeConfig, palette: ThemePalette) -> str:
    """Generate the complete QSS for *config* and *palette*.

    Neutral Fluent surfaces and soft macOS geometry keep visual noise low.
    Only photographs and intentional status indicators carry saturated colour.
    """
    is_dark = palette.is_dark

    font_stack = ", ".join(f'"{name}"' for name in FONT_CANDIDATES[:-1]) + ", sans-serif"
    # High-contrast check marks remain readable on the shared blue accent.
    check_svg = _qss_url(
        _UI_ICON_DIR / ("check_dark.svg" if is_dark else "check.svg")
    )
    chevron_svg = _qss_url(
        _UI_ICON_DIR / ("chevron_down_dark.svg" if is_dark else "chevron_down_light.svg")
    )

    # Every colour is derived from the active palette.
    highlight = palette.highlight_rgb
    ink = palette.ink_rgb

    card_bg = palette.card_bg
    primary_bg = palette.accent
    ghost_hover = _rgba(
        highlight if is_dark else ink,
        0.060 if is_dark else 0.055,
    )
    ghost_pressed = _rgba(
        highlight if is_dark else ink, 0.040 if is_dark else 0.085
    )
    menu_bg = palette.menu_bg
    scroll_handle = _rgba(highlight if is_dark else ink, 0.14 if is_dark else 0.18)
    scroll_handle_hover = _rgba(
        highlight if is_dark else ink, 0.26 if is_dark else 0.32
    )
    slider_groove = _rgba(highlight if is_dark else ink, 0.12 if is_dark else 0.13)
    slider_handle_bg = palette.text_strong if is_dark else palette.input_focus_bg
    slider_handle_border = palette.border_strong
    checkbox_bg = palette.input_bg
    checkbox_border = palette.border_strong
    row_hover = palette.card_hover
    row_selected = palette.control_hover
    menu_selected = palette.control_hover
    chip_remove_hover_bg = _rgba(_hex_rgb(palette.danger), 0.18 if is_dark else 0.14)
    chip_remove_hover_fg = palette.danger
    search_bg = palette.input_bg
    search_focus_bg = palette.input_focus_bg
    wish_accent_bg = _rgba(palette.accent_rgb, 0.15 if is_dark else 0.09)
    wish_pending_bg = _rgba(_hex_rgb(palette.amber), 0.16 if is_dark else 0.13)
    wish_done_bg = _rgba(_hex_rgb(palette.success), 0.16 if is_dark else 0.12)
    wish_done_border = _rgba(
        _hex_rgb(palette.success), 0.38 if is_dark else 0.30
    )

    accent_focus_ring = palette.selection
    viewer_track = _rgba(highlight if is_dark else ink, 0.16 if is_dark else 0.14)
    viewer_fill = _rgba(highlight if is_dark else ink, 0.52 if is_dark else 0.42)

    return f"""
/* Pazik Manager — neutral Fluent / soft macOS ({palette.name}) */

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

/* ---- Cards (quiet raised surfaces) ---------------------------------- */
QFrame#InfoCard,
QFrame#FilterCard,
QFrame#SettingsCard,
QFrame#DialogCard {{
    background-color: {card_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: {RADIUS_CARD}px;
}}

QFrame#TagChip {{
    background-color: {card_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: 9px;
}}

QFrame#PanelDivider {{
    background-color: {palette.divider};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}

/* ---- «Хочу сфотографировать»: personal photo-wishlist ---------------- */
QWidget#WishlistView {{
    background-color: {palette.canvas_bg};
}}

QFrame#WishHero {{
    background-color: {card_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: 14px;
}}

QFrame#WishIconBadge {{
    background-color: {wish_accent_bg};
    border: 1px solid {_rgba(palette.accent_rgb, 0.24)};
    border-radius: 14px;
}}

QFrame#WishCard {{
    background-color: {card_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: {RADIUS_CARD}px;
}}

QFrame#WishCard:hover {{
    background-color: {palette.card_hover};
    border-color: {palette.border};
}}

QFrame#WishCard:focus-visible {{
    outline: none;
    border: 2px solid {palette.accent};
    border-radius: {RADIUS_CARD}px;
}}

QFrame#WishCard[done="true"] {{
    border-color: {wish_done_border};
}}

QFrame#WishCard[drop="before"] {{
    border-top: 2px solid {palette.accent};
}}

QFrame#WishCard[drop="after"] {{
    border-bottom: 2px solid {palette.accent};
}}

QLabel#WishDragHandle {{
    border-radius: 5px;
}}

QLabel#WishDragHandle:hover {{
    background-color: {ghost_hover};
}}

QPushButton#WishViewButton {{
    background-color: transparent;
    border: 1px solid {palette.border_subtle};
    border-radius: 7px;
    padding: 4px 9px;
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QPushButton#WishViewButton:hover {{
    background-color: {ghost_hover};
    color: {palette.text};
}}

QPushButton#WishViewButton:checked {{
    background-color: {wish_accent_bg};
    border-color: {palette.accent};
    color: {palette.text_strong};
}}

QCheckBox#WishCheck {{
    spacing: 0;
}}

QCheckBox#WishCheck::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 2px solid {palette.border_strong};
    background-color: {palette.input_bg};
}}

QCheckBox#WishCheck::indicator:hover {{
    border-color: {palette.accent};
}}

QCheckBox#WishCheck::indicator:checked {{
    background-color: {palette.accent};
    border-color: {palette.accent};
    image: url("{check_svg}");
}}

QCheckBox#WishCheck::indicator:checked:hover {{
    background-color: {palette.accent_hover};
    border-color: {palette.accent_hover};
}}

QPushButton#WishStatButton {{
    background-color: {card_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: {RADIUS_CARD}px;
    padding: 0px;
    text-align: left;
}}

QPushButton#WishStatButton:hover {{
    background-color: {palette.card_hover};
    border-color: {palette.border};
}}

QPushButton#WishStatButton:focus {{
    border-color: {accent_focus_ring};
}}

QPushButton#WishStatButton:checked {{
    background-color: {wish_accent_bg};
    border: 1px solid {palette.accent};
}}

QPushButton#WishLink {{
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 3px 8px;
    color: {palette.accent};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QPushButton#WishLink:hover {{
    background-color: {wish_accent_bg};
    color: {palette.selection};
}}

QPushButton#WishLink:pressed {{
    background-color: {ghost_pressed};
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
}}

QPushButton#MapOpen:pressed {{
    background-color: {ghost_pressed};
}}

/* ---- Menu bar ------------------------------------------------------- */
QMenuBar {{
    background-color: {palette.window_bg};
    color: {palette.text_secondary};
    padding: 4px 10px;
    border-bottom: 1px solid {palette.border_subtle};
    font-size: {FONT_PX_MD}px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 5px 11px;
    border-radius: {RADIUS_SM}px;
}}

QMenuBar::item:selected,
QMenuBar::item:pressed {{
    background-color: {row_hover};
    color: {palette.text_strong};
}}

QMenu {{
    background-color: {menu_bg};
    border: 1px solid {palette.border_strong};
    border-radius: {RADIUS_MENU}px;
    padding: 6px;
    color: {palette.text};
}}

QMenu::item {{
    padding: 7px 22px 7px 14px;
    border-radius: {RADIUS_SM}px;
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
    margin: 5px 8px;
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

QPlainTextEdit {{
    background-color: {palette.input_bg};
    border: 1px solid {palette.border};
    border-radius: {RADIUS_CONTROL}px;
    padding: 8px 10px;
    selection-background-color: {palette.accent};
    selection-color: {palette.accent_text};
    color: {palette.text};
}}

QPlainTextEdit:hover {{
    border-color: {palette.border_strong};
}}

QPlainTextEdit:focus {{
    background-color: {palette.input_focus_bg};
    border: 1px solid {accent_focus_ring};
}}

QLineEdit#SearchField {{
    background-color: {search_bg};
    border: 1px solid {palette.border};
    border-radius: 11px;
    padding: 7px 14px;
    min-height: 20px;
    font-size: {FONT_PX_BASE_SM}px;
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
    font-size: {FONT_PX_BASE_SM}px;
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
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 13px;
    color: {palette.text};
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {palette.control_hover};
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
    border-color: transparent;
}}

QPushButton#Primary {{
    background: {primary_bg};
    border: 2px solid {palette.accent};
    padding: 5px 12px;
    color: {palette.accent_text};
    font-weight: 500;
}}

QPushButton#Primary:hover {{
    background: transparent;
    border: 2px solid {palette.selection};
    color: {palette.selection};
}}

QPushButton#Primary:pressed {{
    background: {ghost_pressed};
    border: 2px solid {palette.accent_pressed};
    color: {palette.accent_pressed};
}}

QPushButton#Primary:disabled {{
    background: {palette.control_disabled_bg};
    border: 2px solid transparent;
    color: {palette.disabled_text};
}}

QPushButton#Ghost {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {palette.text};
}}

QPushButton#Ghost:hover {{
    background-color: {ghost_hover};
}}

QPushButton#Ghost:pressed {{
    background-color: {ghost_pressed};
}}

QPushButton#Ghost:disabled {{
    background-color: transparent;
    border-color: transparent;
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
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0px;
}}

QPushButton#IconButton:hover {{
    background-color: {ghost_hover};
}}

QPushButton#IconButton:pressed {{
    background-color: {ghost_pressed};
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
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 9px;
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QPushButton#Compact:hover {{
    background-color: {ghost_hover};
    color: {palette.text};
}}

QPushButton#Compact:pressed {{
    background-color: {ghost_pressed};
}}

QPushButton#Compact:disabled {{
    color: {palette.disabled_text};
    border-color: transparent;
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

QListWidget#VehicleNumbers {{
    background-color: {palette.input_bg};
    border: 1px solid {palette.border_subtle};
    border-radius: {RADIUS_CONTROL}px;
    padding: 4px;
}}

QListWidget#VehicleNumbers::item {{
    border-radius: 6px;
    padding: 7px 9px;
}}

QListWidget#VehicleNumbers::item:disabled {{
    color: {palette.muted};
    background: transparent;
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
    font-weight: 500;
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
    padding: 8px 0px;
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
    background-color: {search_bg};
    border: 1px solid {palette.border};
    border-radius: {RADIUS_CONTROL}px;
    padding: 3px 9px;
    font-size: {FONT_PX_MD}px;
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

QCheckBox#VehicleChoice {{
    color: {palette.text};
    padding: 4px 2px;
}}

QCheckBox#VehicleWanted {{
    color: {palette.text_strong};
    font-weight: 600;
    font-size: {FONT_PX_BASE}px;
    spacing: 10px;
}}

QCheckBox#VehicleWanted::indicator {{
    width: 20px;
    height: 20px;
    border-radius: 6px;
    border: 2px solid {palette.border_strong};
    background-color: {palette.input_bg};
}}

QCheckBox#VehicleWanted::indicator:hover {{
    border-color: {palette.accent};
}}

QCheckBox#VehicleWanted::indicator:checked {{
    background-color: {palette.accent};
    border-color: {palette.accent};
    image: url("{check_svg}");
}}

QCheckBox#VehicleWanted::indicator:checked:hover {{
    background-color: {palette.accent_hover};
    border-color: {palette.accent_hover};
}}

QCheckBox#FilterToggle {{
    spacing: 5px;
    color: {palette.muted};
    font-size: {FONT_PX_MD}px;
}}

QCheckBox#FilterToggle::indicator {{
    width: 15px;
    height: 15px;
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
    border: 1px solid {palette.border_subtle};
    border-radius: {RADIUS_CARD}px;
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
    letter-spacing: 0.5px;
    color: {palette.muted};
}}

QLabel#FieldLabel {{
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QLabel#PanelTitle {{
    font-size: {FONT_PX_BASE}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#PanelSectionTitle {{
    font-size: {FONT_PX_BASE_SM}px;
    font-weight: 600;
    color: {palette.text_secondary};
}}

QLabel#Heading {{
    font-size: {FONT_PX_LG}px;
    font-weight: 600;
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
    font-size: {FONT_PX_MD}px;
}}

QLabel#MetaPath {{
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
}}

QLabel#PhotoTitle {{
    font-size: {FONT_PX_XL}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#PhotoSummary {{
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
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
    background-color: transparent;
    padding: 0px;
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
    font-weight: 400;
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

QLabel#WishlistTitle {{
    font-size: {FONT_PX_2XL}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#WishStatValue {{
    background: transparent;
    font-size: {FONT_PX_2XL}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#WishStatValue[tone="pending"] {{
    color: {palette.amber};
}}

QLabel#WishStatValue[tone="done"] {{
    color: {palette.success};
}}

QLabel#WishStatCaption {{
    background: transparent;
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QLabel#WishNumber {{
    color: {palette.text_strong};
    font-size: {FONT_PX_2XL}px;
    font-weight: 600;
}}

QLabel#WishRowNumber {{
    color: {palette.text_strong};
    font-size: {FONT_PX_LG}px;
    font-weight: 600;
}}

QLabel#WishProgress {{
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
    padding: 0px 2px;
}}

QLabel#WishModel {{
    color: {palette.text};
    font-size: {FONT_PX_BASE_SM}px;
    font-weight: 500;
}}

QLabel#WishMeta {{
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
}}

QLabel#WishNote {{
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
}}

QLabel#WishNoteSpacer {{
    min-height: 15px;
}}

QLabel#WishStatus {{
    border-radius: 9px;
    padding: 3px 9px;
    font-size: {FONT_PX_2XS}px;
    font-weight: 600;
}}

QLabel#WishStatus[state="pending"] {{
    background-color: {wish_pending_bg};
    color: {palette.amber};
}}

QLabel#WishStatus[state="done"] {{
    background-color: {wish_done_bg};
    color: {palette.success};
}}

QLabel#WishEmptyTitle {{
    color: {palette.text_strong};
    font-size: {FONT_PX_XL}px;
    font-weight: 600;
}}

QLabel#ErrorText {{
    color: {palette.danger};
    font-size: {FONT_PX_MD}px;
}}

QLabel#Preview {{
    background: transparent;
    border: none;
    color: {palette.muted};
}}

QLabel#ViewerTitle {{
    font-size: {FONT_PX_BASE_SM}px;
    font-weight: 600;
    color: {palette.text_strong};
}}

QLabel#ViewerMeta {{
    color: {palette.muted};
    font-size: {FONT_PX_XS}px;
    font-weight: 500;
}}

QLabel#ViewerZoomValue {{
    color: {palette.text_secondary};
    font-size: {FONT_PX_XS}px;
    font-weight: 600;
}}

/* Lightweight, translucent Quick Look-style viewer controls. */
QPushButton#ViewerToolButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 0px;
}}

QPushButton#ViewerToolButton:hover {{
    background-color: {ghost_hover};
}}

QPushButton#ViewerToolButton:pressed {{
    background-color: {ghost_pressed};
}}

QPushButton#ViewerToolButton:checked {{
    background-color: {wish_accent_bg};
    border-color: {_rgba(palette.accent_rgb, 0.28)};
}}

QPushButton#ViewerToolButton:focus {{
    border-color: {accent_focus_ring};
}}

QPushButton#ViewerToolButton:disabled {{
    background-color: transparent;
}}

QSlider#ViewerZoomSlider::groove:horizontal {{
    height: 3px;
    background: {viewer_track};
    border-radius: 2px;
}}

QSlider#ViewerZoomSlider::sub-page:horizontal {{
    background: {viewer_fill};
    border-radius: 2px;
}}

QSlider#ViewerZoomSlider::handle:horizontal {{
    background: {palette.text_strong if is_dark else palette.input_focus_bg};
    border: 1px solid {palette.border_strong};
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 6px;
}}

QSlider#ViewerZoomSlider::handle:horizontal:hover {{
    border-color: {palette.accent};
}}

QSlider#ViewerZoomSlider::handle:horizontal:disabled {{
    background: {palette.control_disabled_bg};
    border-color: {palette.border};
}}

QSlider#ViewerZoomSlider::sub-page:horizontal:disabled {{
    background: {palette.disabled_text};
}}

QLabel#BadgeValue {{
    color: {palette.text_strong};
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
    background-color: {ghost_hover};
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
    border-radius: 4px;
    text-align: center;
    color: {palette.accent_text};
    font-size: {FONT_PX_2XS}px;
    min-height: 6px;
    max-height: 8px;
}}

QProgressBar::chunk {{
    background-color: {palette.accent};
    border-radius: 4px;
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
    border-radius: {RADIUS_CONTROL}px;
    padding: 6px 10px;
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
    """Central runtime theme state with QSettings persistence."""

    changed = pyqtSignal(object, object)  # (ThemeConfig, ThemePalette)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._config = self._load_from_settings()
        self._palette = palette_for(self._config.theme)

    @staticmethod
    def _load_from_settings() -> ThemeConfig:
        settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        theme = str(settings.value(_KEY_THEME, DEFAULT_THEME) or DEFAULT_THEME)
        return ThemeConfig(theme=theme).clamped()

    @staticmethod
    def _save_to_settings(config: ThemeConfig) -> None:
        settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        settings.setValue(_KEY_THEME, config.theme)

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
        self.set_config(ThemeConfig(theme=theme_name), persist=persist)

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
    """Paint the Pazik camera mark on a *size* × *size* grid.

    A white camera with a dark, accent-ringed lens sits on a rounded blue tile.
    The bold silhouette and large circular lens stay legible at 16–32 px
    taskbar sizes in both light and dark Windows themes.
    """
    painter.save()
    painter.scale(size / 512.0, size / 512.0)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    palette = palette_for("dark" if dark else "light")
    accent = QColor(palette.accent)

    tile = QPainterPath()
    tile.addRoundedRect(24, 24, 464, 464, 108, 108)
    background = QLinearGradient(48, 40, 470, 480)
    background.setColorAt(0.0, QColor("#4B8EE8" if dark else "#3478D4"))
    background.setColorAt(1.0, QColor("#1D4B99" if dark else "#1A4386"))
    painter.fillPath(tile, background)

    painter.setPen(Qt.PenStyle.NoPen)

    # Camera body: viewfinder hump + grip, then the main rounded shell.
    body = QPainterPath()
    body.addRoundedRect(84, 156, 344, 236, 36, 36)
    hump = QPainterPath()
    hump.moveTo(178, 164)
    hump.lineTo(198, 128)
    hump.quadTo(204, 118, 216, 118)
    hump.lineTo(296, 118)
    hump.quadTo(308, 118, 314, 128)
    hump.lineTo(334, 164)
    hump.closeSubpath()
    body = body.united(hump)
    painter.fillPath(body, QColor("#F8FAFC"))

    # Shutter button and top flash.
    painter.setBrush(QColor("#E2E8F0"))
    painter.drawRoundedRect(334, 136, 50, 24, 8, 8)
    painter.setBrush(QColor("#CBD5E1"))
    painter.drawRoundedRect(116, 184, 44, 20, 6, 6)

    # Lens: outer bezel, accent ring, dark glass and a soft reflection.
    lens_center_x, lens_center_y = 256, 278
    painter.setBrush(QColor("#E2E8F0"))
    painter.drawEllipse(lens_center_x - 84, lens_center_y - 84, 168, 168)
    painter.setBrush(accent)
    painter.drawEllipse(lens_center_x - 72, lens_center_y - 72, 144, 144)

    glass = QRadialGradient(lens_center_x - 18, lens_center_y - 22, 80)
    glass.setColorAt(0.0, QColor("#334155"))
    glass.setColorAt(1.0, QColor("#0F172A"))
    painter.setBrush(glass)
    painter.drawEllipse(lens_center_x - 56, lens_center_y - 56, 112, 112)

    reflection = QRadialGradient(lens_center_x - 20, lens_center_y - 24, 26)
    reflection.setColorAt(0.0, QColor(255, 255, 255, 150))
    reflection.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setBrush(reflection)
    painter.drawEllipse(lens_center_x - 46, lens_center_y - 50, 52, 52)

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
