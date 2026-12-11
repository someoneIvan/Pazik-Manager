"""Generate ``app.png`` and multi-resolution ``app.ico`` from the Qt artwork.

Run once after changing the artwork in ``ui.theme._draw_app_glyph``::

    python resources/icons/make_icon.py

The application itself never needs this script: ``ui.theme.app_icon`` draws the
same mark in code and prefers ``app.ico`` when it exists (Windows picks the
closest size for the taskbar / alt-tab).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PNG_TARGET = HERE / "app.png"
ICO_TARGET = HERE / "app.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> int:
    try:
        from PIL import Image
    except ImportError:
        print("Pillow is required: pip install pillow", file=sys.stderr)
        return 1

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))

    from PyQt6.QtCore import QSize, Qt
    from PyQt6.QtGui import QGuiApplication, QImage, QPainter, QPixmap

    from ui.theme import _draw_app_glyph

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    image = QImage(QSize(512, 512), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _draw_app_glyph(painter, 512, dark=True)
    painter.end()
    if not image.save(str(PNG_TARGET)):
        print(f"Could not write {PNG_TARGET}", file=sys.stderr)
        return 1

    with Image.open(PNG_TARGET) as img:
        rgba = img.convert("RGBA")
        rgba.save(ICO_TARGET, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"Wrote {PNG_TARGET} (512 px)")
    print(f"Wrote {ICO_TARGET} ({', '.join(str(s) for s in SIZES)} px)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
