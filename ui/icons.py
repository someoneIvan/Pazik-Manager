"""Crisp vector icons drawn with QPainter on a 24×24 grid.

Icons adapt automatically to the active :class:`~ui.theme.ThemePalette` when
``color`` is omitted, and cache their rendered pixmaps by resolved colour.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from .theme import current_palette

_SIZE = 64
_GRID = 24.0
_STROKE = 1.75


def _resolve(color: Optional[str], role: str) -> str:
    if color is not None:
        return color
    p = current_palette()
    return getattr(p, role)


def _render(draw, color: str, stroke: float = _STROKE) -> QIcon:
    """Rasterise *draw* (painting on the 24×24 grid) into a crisp QIcon."""
    pixmap = QPixmap(_SIZE, _SIZE)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(_SIZE / _GRID, _SIZE / _GRID)

    pen = QPen(QColor(color), stroke)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    draw(painter)
    painter.end()
    return QIcon(pixmap)


def _folder_path() -> QPainterPath:
    path = QPainterPath()
    path.moveTo(3.0, 8.0)
    path.lineTo(3.0, 7.0)
    path.quadTo(3.0, 6.0, 4.0, 6.0)
    path.lineTo(8.2, 6.0)
    path.lineTo(10.2, 8.0)
    path.lineTo(20.0, 8.0)
    path.quadTo(21.0, 8.0, 21.0, 9.0)
    path.lineTo(21.0, 18.0)
    path.quadTo(21.0, 19.0, 20.0, 19.0)
    path.lineTo(4.0, 19.0)
    path.quadTo(3.0, 19.0, 3.0, 18.0)
    path.closeSubpath()
    return path


def _tag_path() -> QPainterPath:
    path = QPainterPath()
    path.moveTo(3.0, 3.0)
    path.lineTo(3.0, 12.6)
    path.lineTo(10.8, 20.4)
    path.quadTo(12.0, 21.6, 13.2, 20.4)
    path.lineTo(20.4, 13.2)
    path.quadTo(21.6, 12.0, 20.4, 10.8)
    path.lineTo(12.6, 3.0)
    path.closeSubpath()
    return path


@lru_cache(maxsize=None)
def _folder_cached(color: str) -> QIcon:
    return _render(lambda p: p.drawPath(_folder_path()), color)


def folder_icon(color: Optional[str] = None) -> QIcon:
    return _folder_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _folder_plus_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawPath(_folder_path())
        p.drawLine(QPointF(12.0, 10.8), QPointF(12.0, 16.2))
        p.drawLine(QPointF(9.3, 13.5), QPointF(14.7, 13.5))

    return _render(draw, color)


def folder_plus_icon(color: Optional[str] = None) -> QIcon:
    return _folder_plus_cached(_resolve(color, "accent"))


@lru_cache(maxsize=None)
def _photos_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawRoundedRect(QRectF(3.0, 5.0, 18.0, 14.5), 2.2, 2.2)
        p.drawEllipse(QRectF(7.0, 8.4, 2.5, 2.5))
        skyline = QPainterPath()
        skyline.moveTo(5.2, 16.8)
        skyline.lineTo(9.2, 12.4)
        skyline.lineTo(12.6, 15.6)
        skyline.lineTo(15.4, 12.8)
        skyline.lineTo(19.0, 16.8)
        p.drawPath(skyline)

    return _render(draw, color)


def photos_icon(color: Optional[str] = None) -> QIcon:
    return _photos_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _untagged_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawPath(_tag_path())
        p.drawEllipse(QRectF(6.3, 6.3, 2.4, 2.4))
        p.drawLine(QPointF(3.4, 3.4), QPointF(20.6, 20.6))

    return _render(draw, color)


def untagged_icon(color: Optional[str] = None) -> QIcon:
    return _untagged_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _missing_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        triangle = QPainterPath()
        triangle.moveTo(12.0, 3.8)
        triangle.lineTo(21.0, 19.2)
        triangle.quadTo(21.5, 20.2, 20.3, 20.2)
        triangle.lineTo(3.7, 20.2)
        triangle.quadTo(2.5, 20.2, 3.0, 19.2)
        triangle.closeSubpath()
        p.drawPath(triangle)
        p.drawLine(QPointF(12.0, 9.4), QPointF(12.0, 14.2))
        p.drawPoint(QPointF(12.0, 17.2))

    return _render(draw, color)


def missing_icon(color: Optional[str] = None) -> QIcon:
    return _missing_cached(_resolve(color, "amber"))


@lru_cache(maxsize=None)
def _tag_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawPath(_tag_path())
        p.drawEllipse(QRectF(6.3, 6.3, 2.4, 2.4))

    return _render(draw, color)


def tag_icon(color: Optional[str] = None) -> QIcon:
    return _tag_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _fullscreen_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        corners = QPainterPath()
        corners.moveTo(4.0, 9.0)
        corners.lineTo(4.0, 5.5)
        corners.quadTo(4.0, 4.0, 5.5, 4.0)
        corners.lineTo(9.0, 4.0)

        corners.moveTo(15.0, 4.0)
        corners.lineTo(18.5, 4.0)
        corners.quadTo(20.0, 4.0, 20.0, 5.5)
        corners.lineTo(20.0, 9.0)

        corners.moveTo(20.0, 15.0)
        corners.lineTo(20.0, 18.5)
        corners.quadTo(20.0, 20.0, 18.5, 20.0)
        corners.lineTo(15.0, 20.0)

        corners.moveTo(9.0, 20.0)
        corners.lineTo(5.5, 20.0)
        corners.quadTo(4.0, 20.0, 4.0, 18.5)
        corners.lineTo(4.0, 15.0)
        p.drawPath(corners)

    return _render(draw, color)


def fullscreen_icon(color: Optional[str] = None) -> QIcon:
    return _fullscreen_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _pin_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        pin = QPainterPath()
        pin.moveTo(12.0, 21.0)
        pin.cubicTo(12.0, 21.0, 5.0, 14.2, 5.0, 9.3)
        pin.cubicTo(5.0, 5.3, 8.1, 3.0, 12.0, 3.0)
        pin.cubicTo(15.9, 3.0, 19.0, 5.3, 19.0, 9.3)
        pin.cubicTo(19.0, 14.2, 12.0, 21.0, 12.0, 21.0)
        pin.closeSubpath()
        p.drawPath(pin)
        p.drawEllipse(QRectF(9.8, 7.1, 4.4, 4.4))

    return _render(draw, color)


def pin_icon(color: Optional[str] = None) -> QIcon:
    return _pin_cached(_resolve(color, "accent"))


@lru_cache(maxsize=None)
def _edit_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        pencil = QPainterPath()
        pencil.moveTo(4.0, 20.0)
        pencil.lineTo(5.0, 16.0)
        pencil.lineTo(16.2, 4.8)
        pencil.quadTo(17.4, 3.6, 18.6, 4.8)
        pencil.lineTo(19.2, 5.4)
        pencil.quadTo(20.4, 6.6, 19.2, 7.8)
        pencil.lineTo(8.0, 19.0)
        pencil.closeSubpath()
        p.drawPath(pencil)
        p.drawLine(QPointF(15.2, 5.8), QPointF(18.2, 8.8))

    return _render(draw, color)


def edit_icon(color: Optional[str] = None) -> QIcon:
    return _edit_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _trash_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawLine(QPointF(4.0, 6.8), QPointF(20.0, 6.8))
        lid = QPainterPath()
        lid.moveTo(9.0, 6.8)
        lid.lineTo(9.0, 4.8)
        lid.quadTo(9.0, 3.8, 10.0, 3.8)
        lid.lineTo(14.0, 3.8)
        lid.quadTo(15.0, 3.8, 15.0, 4.8)
        lid.lineTo(15.0, 6.8)
        p.drawPath(lid)
        body = QPainterPath()
        body.moveTo(6.0, 6.8)
        body.lineTo(7.0, 20.0)
        body.quadTo(7.1, 21.0, 8.1, 21.0)
        body.lineTo(15.9, 21.0)
        body.quadTo(16.9, 21.0, 17.0, 20.0)
        body.lineTo(18.0, 6.8)
        p.drawPath(body)
        p.drawLine(QPointF(10.2, 10.5), QPointF(10.5, 17.2))
        p.drawLine(QPointF(13.8, 10.5), QPointF(13.5, 17.2))

    return _render(draw, color)


def trash_icon(color: Optional[str] = None) -> QIcon:
    return _trash_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _filter_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawLine(QPointF(4.0, 6.5), QPointF(20.0, 6.5))
        p.drawLine(QPointF(4.0, 12.0), QPointF(20.0, 12.0))
        p.drawLine(QPointF(4.0, 17.5), QPointF(20.0, 17.5))
        p.drawEllipse(QRectF(7.4, 4.6, 3.8, 3.8))
        p.drawEllipse(QRectF(12.8, 10.1, 3.8, 3.8))
        p.drawEllipse(QRectF(5.8, 15.6, 3.8, 3.8))

    return _render(draw, color)


def filter_icon(color: Optional[str] = None) -> QIcon:
    return _filter_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _calendar_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawRoundedRect(QRectF(3.5, 5.0, 17.0, 15.0), 2.2, 2.2)
        p.drawLine(QPointF(3.5, 10.0), QPointF(20.5, 10.0))
        p.drawLine(QPointF(8.0, 3.2), QPointF(8.0, 7.0))
        p.drawLine(QPointF(16.0, 3.2), QPointF(16.0, 7.0))
        p.drawPoint(QPointF(7.8, 13.4))
        p.drawPoint(QPointF(12.0, 13.4))
        p.drawPoint(QPointF(16.2, 13.4))
        p.drawPoint(QPointF(7.8, 16.8))
        p.drawPoint(QPointF(12.0, 16.8))

    return _render(draw, color)


def calendar_icon(color: Optional[str] = None) -> QIcon:
    return _calendar_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _camera_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawRoundedRect(QRectF(3.0, 7.2, 18.0, 12.8), 2.2, 2.2)
        bump = QPainterPath()
        bump.moveTo(8.2, 7.2)
        bump.lineTo(9.6, 5.0)
        bump.quadTo(10.0, 4.4, 10.7, 4.4)
        bump.lineTo(13.3, 4.4)
        bump.quadTo(14.0, 4.4, 14.4, 5.0)
        bump.lineTo(15.8, 7.2)
        p.drawPath(bump)
        p.drawEllipse(QRectF(8.8, 10.2, 6.4, 6.4))
        p.drawEllipse(QRectF(10.6, 12.0, 2.8, 2.8))

    return _render(draw, color)


def camera_icon(color: Optional[str] = None) -> QIcon:
    return _camera_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _check_circle_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawEllipse(QRectF(3.0, 3.0, 18.0, 18.0))
        check = QPainterPath()
        check.moveTo(7.8, 12.2)
        check.lineTo(10.8, 15.2)
        check.lineTo(16.4, 8.8)
        p.drawPath(check)

    return _render(draw, color)


def check_circle_icon(color: Optional[str] = None) -> QIcon:
    return _check_circle_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _clear_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawLine(QPointF(8.4, 8.4), QPointF(15.6, 15.6))
        p.drawLine(QPointF(15.6, 8.4), QPointF(8.4, 15.6))

    return _render(draw, color, stroke=1.7)


def clear_icon(color: Optional[str] = None) -> QIcon:
    return _clear_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _search_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawEllipse(QRectF(4.0, 4.0, 12.2, 12.2))
        p.drawLine(QPointF(14.6, 14.6), QPointF(20.0, 20.0))

    return _render(draw, color)


def search_icon(color: Optional[str] = None) -> QIcon:
    return _search_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _refresh_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawArc(QRectF(4.2, 4.2, 15.6, 15.6), 35 * 16, 290 * 16)
        arrow = QPainterPath()
        arrow.moveTo(16.5, 4.0)
        arrow.lineTo(19.6, 7.2)
        arrow.lineTo(15.3, 8.0)
        p.drawPath(arrow)

    return _render(draw, color)


def refresh_icon(color: Optional[str] = None) -> QIcon:
    return _refresh_cached(_resolve(color, "text_secondary"))


@lru_cache(maxsize=None)
def _stop_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawRoundedRect(QRectF(6.0, 6.0, 12.0, 12.0), 2.4, 2.4)

    return _render(draw, color)


def stop_icon(color: Optional[str] = None) -> QIcon:
    return _stop_cached(_resolve(color, "danger"))


@lru_cache(maxsize=None)
def _settings_cached(color: str) -> QIcon:
    import math

    def draw(p: QPainter) -> None:
        p.drawEllipse(QRectF(9.0, 9.0, 6.0, 6.0))
        outer = QPainterPath()
        teeth = 8
        r_out = 9.4
        r_in = 7.3
        cx, cy = 12.0, 12.0
        for i in range(teeth * 2):
            angle = i * math.pi / teeth - math.pi / 2.0
            r = r_out if i % 2 == 0 else r_in
            x = cx + r * math.cos(angle)
            y = cy + r * math.sin(angle)
            if i == 0:
                outer.moveTo(x, y)
            else:
                outer.lineTo(x, y)
        outer.closeSubpath()
        p.drawPath(outer)

    return _render(draw, color, stroke=1.65)


def settings_icon(color: Optional[str] = None) -> QIcon:
    return _settings_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _grid_small_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        for r in range(3):
            for c in range(3):
                p.drawRoundedRect(QRectF(4.0 + c * 6.0, 4.0 + r * 6.0, 3.8, 3.8), 0.9, 0.9)

    return _render(draw, color, stroke=1.45)


def grid_small_icon(color: Optional[str] = None) -> QIcon:
    return _grid_small_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _grid_large_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        for r in range(2):
            for c in range(2):
                p.drawRoundedRect(QRectF(4.0 + c * 9.0, 4.0 + r * 9.0, 6.8, 6.8), 1.5, 1.5)

    return _render(draw, color, stroke=1.6)


def grid_large_icon(color: Optional[str] = None) -> QIcon:
    return _grid_large_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _list_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        for row in range(3):
            y = 6.0 + row * 6.0
            p.drawEllipse(QRectF(4.0, y - 1.1, 2.2, 2.2))
            p.drawLine(QPointF(9.0, y), QPointF(20.0, y))

    return _render(draw, color, stroke=1.65)


def list_icon(color: Optional[str] = None) -> QIcon:
    return _list_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _drag_handle_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        for row in range(3):
            for col in range(2):
                p.drawEllipse(
                    QRectF(8.5 + col * 5.0, 6.5 + row * 4.4, 2.2, 2.2)
                )
        p.restore()

    return _render(draw, color)


def drag_handle_icon(color: Optional[str] = None) -> QIcon:
    return _drag_handle_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _sun_cached(color: str) -> QIcon:
    import math

    def draw(p: QPainter) -> None:
        p.drawEllipse(QRectF(8.2, 8.2, 7.6, 7.6))
        for i in range(8):
            a = i * math.pi / 4.0
            p.drawLine(
                QPointF(12.0 + 6.2 * math.cos(a), 12.0 + 6.2 * math.sin(a)),
                QPointF(12.0 + 8.8 * math.cos(a), 12.0 + 8.8 * math.sin(a)),
            )

    return _render(draw, color)


def sun_icon(color: Optional[str] = None) -> QIcon:
    return _sun_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _moon_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        path = QPainterPath()
        path.moveTo(15.2, 4.2)
        path.cubicTo(9.8, 4.6, 5.5, 9.2, 5.5, 14.5)
        path.cubicTo(5.5, 18.6, 8.7, 20.6, 12.6, 20.2)
        path.cubicTo(16.6, 19.8, 19.4, 16.9, 19.8, 13.4)
        path.cubicTo(16.8, 14.7, 13.4, 13.5, 12.2, 10.6)
        path.cubicTo(11.2, 8.1, 12.4, 5.4, 15.2, 4.2)
        path.closeSubpath()
        p.drawPath(path)

    return _render(draw, color)


def moon_icon(color: Optional[str] = None) -> QIcon:
    return _moon_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _chevron_left_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        path = QPainterPath()
        path.moveTo(14.8, 5.5)
        path.lineTo(8.5, 12.0)
        path.lineTo(14.8, 18.5)
        p.drawPath(path)

    return _render(draw, color, stroke=1.9)


def chevron_left_icon(color: Optional[str] = None) -> QIcon:
    return _chevron_left_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _chevron_right_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        path = QPainterPath()
        path.moveTo(9.2, 5.5)
        path.lineTo(15.5, 12.0)
        path.lineTo(9.2, 18.5)
        p.drawPath(path)

    return _render(draw, color, stroke=1.9)


def chevron_right_icon(color: Optional[str] = None) -> QIcon:
    return _chevron_right_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _chevron_down_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        path = QPainterPath()
        path.moveTo(5.5, 9.2)
        path.lineTo(12.0, 15.5)
        path.lineTo(18.5, 9.2)
        p.drawPath(path)

    return _render(draw, color, stroke=1.9)


def chevron_down_icon(color: Optional[str] = None) -> QIcon:
    return _chevron_down_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _zoom_in_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawLine(QPointF(12.0, 6.0), QPointF(12.0, 18.0))
        p.drawLine(QPointF(6.0, 12.0), QPointF(18.0, 12.0))

    return _render(draw, color, stroke=1.85)


def zoom_in_icon(color: Optional[str] = None) -> QIcon:
    return _zoom_in_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _zoom_out_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawLine(QPointF(6.0, 12.0), QPointF(18.0, 12.0))

    return _render(draw, color, stroke=1.85)


def zoom_out_icon(color: Optional[str] = None) -> QIcon:
    return _zoom_out_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _open_photo_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.drawRoundedRect(QRectF(3.5, 5.0, 17.0, 14.0), 2.2, 2.2)
        p.drawLine(QPointF(14.0, 9.0), QPointF(17.5, 9.0))
        p.drawLine(QPointF(17.5, 9.0), QPointF(17.5, 12.5))
        p.drawLine(QPointF(17.5, 9.0), QPointF(12.5, 14.0))

    return _render(draw, color)


def open_photo_icon(color: Optional[str] = None) -> QIcon:
    return _open_photo_cached(_resolve(color, "accent_text"))


@lru_cache(maxsize=None)
def _map_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        outline = QPainterPath()
        outline.moveTo(3.5, 6.4)
        outline.lineTo(9.0, 4.2)
        outline.lineTo(15.0, 6.4)
        outline.lineTo(20.5, 4.2)
        outline.lineTo(20.5, 17.6)
        outline.lineTo(15.0, 19.8)
        outline.lineTo(9.0, 17.6)
        outline.lineTo(3.5, 19.8)
        outline.closeSubpath()
        p.drawPath(outline)
        p.drawLine(QPointF(9.0, 4.2), QPointF(9.0, 17.6))
        p.drawLine(QPointF(15.0, 6.4), QPointF(15.0, 19.8))

    return _render(draw, color)


def map_icon(color: Optional[str] = None) -> QIcon:
    return _map_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _expand_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        # Four outward corner brackets, like "open in a larger view".
        p.drawLine(QPointF(4.0, 9.0), QPointF(4.0, 4.0))
        p.drawLine(QPointF(4.0, 4.0), QPointF(9.0, 4.0))
        p.drawLine(QPointF(15.0, 4.0), QPointF(20.0, 4.0))
        p.drawLine(QPointF(20.0, 4.0), QPointF(20.0, 9.0))
        p.drawLine(QPointF(20.0, 15.0), QPointF(20.0, 20.0))
        p.drawLine(QPointF(20.0, 20.0), QPointF(15.0, 20.0))
        p.drawLine(QPointF(9.0, 20.0), QPointF(4.0, 20.0))
        p.drawLine(QPointF(4.0, 20.0), QPointF(4.0, 15.0))

    return _render(draw, color, stroke=1.7)


def expand_icon(color: Optional[str] = None) -> QIcon:
    return _expand_cached(_resolve(color, "muted"))


@lru_cache(maxsize=None)
def _external_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        # A frame open at the top-right corner with an arrow escaping up-right.
        frame = QPainterPath()
        frame.moveTo(13.5, 5.0)
        frame.lineTo(6.5, 5.0)
        frame.quadTo(4.5, 5.0, 4.5, 7.0)
        frame.lineTo(4.5, 17.5)
        frame.quadTo(4.5, 19.5, 6.5, 19.5)
        frame.lineTo(17.0, 19.5)
        frame.quadTo(19.0, 19.5, 19.0, 17.5)
        frame.lineTo(19.0, 11.0)
        p.drawPath(frame)
        p.drawLine(QPointF(10.8, 13.2), QPointF(18.6, 5.4))
        p.drawLine(QPointF(12.8, 5.4), QPointF(18.6, 5.4))
        p.drawLine(QPointF(18.6, 5.4), QPointF(18.6, 11.2))

    return _render(draw, color)


def external_icon(color: Optional[str] = None) -> QIcon:
    return _external_cached(_resolve(color, "text_secondary"))


@lru_cache(maxsize=None)
def _target_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        # Crosshair target: the personal «want to photograph» goal.
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawEllipse(QRectF(8.4, 8.4, 7.2, 7.2))
        for start, end in (
            (QPointF(12.0, 2.6), QPointF(12.0, 5.4)),
            (QPointF(12.0, 18.6), QPointF(12.0, 21.4)),
            (QPointF(2.6, 12.0), QPointF(5.4, 12.0)),
            (QPointF(18.6, 12.0), QPointF(21.4, 12.0)),
        ):
            p.drawLine(start, end)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(10.4, 10.4, 3.2, 3.2))
        p.restore()

    return _render(draw, color, stroke=1.65)


def target_icon(color: Optional[str] = None) -> QIcon:
    return _target_cached(_resolve(color, "muted"))


def wishlist_icon(color: Optional[str] = None) -> QIcon:
    """Alias with a feature-oriented name for the navigation tree."""
    return _target_cached(_resolve(color, "muted"))


def _draw_rotate_right(p: QPainter) -> None:
    p.drawArc(QRectF(4.5, 4.5, 15.0, 15.0), 38 * 16, 288 * 16)
    arrow = QPainterPath()
    arrow.moveTo(15.8, 3.9)
    arrow.lineTo(19.4, 7.3)
    arrow.lineTo(14.7, 8.3)
    p.drawPath(arrow)


@lru_cache(maxsize=None)
def _rotate_right_cached(color: str) -> QIcon:
    return _render(_draw_rotate_right, color, stroke=1.7)


def rotate_right_icon(color: Optional[str] = None) -> QIcon:
    return _rotate_right_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _rotate_left_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        p.save()
        p.translate(24.0, 0.0)
        p.scale(-1.0, 1.0)
        _draw_rotate_right(p)
        p.restore()

    return _render(draw, color, stroke=1.7)


def rotate_left_icon(color: Optional[str] = None) -> QIcon:
    return _rotate_left_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def _filmstrip_cached(color: str) -> QIcon:
    def draw(p: QPainter) -> None:
        # Compact thumbnail filmstrip: a rounded strip split into three frames.
        p.drawRoundedRect(QRectF(3.2, 6.4, 17.6, 11.2), 2.4, 2.4)
        p.drawLine(QPointF(9.1, 6.4), QPointF(9.1, 17.6))
        p.drawLine(QPointF(14.9, 6.4), QPointF(14.9, 17.6))

    return _render(draw, color, stroke=1.65)


def filmstrip_icon(color: Optional[str] = None) -> QIcon:
    return _filmstrip_cached(_resolve(color, "text"))


@lru_cache(maxsize=None)
def dot_icon(color: str) -> QIcon:
    """Filled colour dot used as a tag/category bullet."""
    pixmap = QPixmap(_SIZE, _SIZE)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(_SIZE / _GRID, _SIZE / _GRID)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(QRectF(8.5, 8.5, 7.0, 7.0))
    painter.end()
    return QIcon(pixmap)
