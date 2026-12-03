"""Generate ``app.ico`` (multi-resolution) from ``app.png``.

Run once after changing the artwork::

    python resources/icons/make_icon.py

The application itself never needs this script: ``ui.theme.app_icon`` draws the
same mark in code and only prefers ``app.ico`` when it exists (Windows picks the
closest size for the taskbar / alt-tab).
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "app.png"
TARGET = HERE / "app.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> int:
    try:
        from PIL import Image
    except ImportError:
        print("Pillow is required: pip install pillow", file=sys.stderr)
        return 1

    if not SOURCE.is_file():
        print(f"Missing source image: {SOURCE}", file=sys.stderr)
        return 1

    with Image.open(SOURCE) as img:
        rgba = img.convert("RGBA")
        rgba.save(TARGET, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"Wrote {TARGET} ({', '.join(str(s) for s in SIZES)} px)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())