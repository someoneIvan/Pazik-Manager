"""Pazik Manager — entry point.

Usage:
    python main.py              # launch in full-screen mode
    python main.py --windowed   # launch in a normal resizable window

Run ``python -m pytest`` to execute the test-suite.
"""

from __future__ import annotations

import logging
import sys
import traceback
from pathlib import Path

# Ensure the project root is importable when launched as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

log = logging.getLogger(__name__)


def _install_exception_hook() -> None:
    """Log uncaught exceptions and show a dialog instead of dying silently."""

    def hook(exc_type, exc, tb):
        log.error(
            "Unhandled exception:\n%s",
            "".join(traceback.format_exception(exc_type, exc, tb)),
        )
        try:
            # QMessageBox requires a QApplication; if the hook fires before
            # one exists (e.g. during the imports below), only log.
            from PyQt6.QtWidgets import QApplication, QMessageBox

            if QApplication.instance() is not None:
                QMessageBox.critical(
                    None,
                    "Pazik Manager — ошибка",
                    f"Произошла непредвиденная ошибка:\n\n{exc_type.__name__}: {exc}",
                )
        except Exception:  # pragma: no cover - never fail inside the hook
            pass

    sys.excepthook = hook


# Install the hook before any PyQt6 / project imports so that import-time
# failures are logged too.
_install_exception_hook()

from PyQt6.QtCore import QLibraryInfo, QLocale, QTranslator  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from core import exiftool  # noqa: E402
from core.catalog import Catalog  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import (  # noqa: E402
    app_icon,
    set_taskbar_icon,
    theme_manager,
    ui_font,
)

#: Kept alive for the lifetime of the application (QTranslator is not owned).
_qt_translator: QTranslator | None = None


def _install_translations(app: QApplication) -> None:
    """Localize standard Qt strings (dialog buttons, calendar, context menus)."""
    global _qt_translator
    translator = QTranslator(app)
    translations = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(QLocale(QLocale.Language.Russian), "qtbase", "_", translations):
        app.installTranslator(translator)
        _qt_translator = translator


def _configure_logging() -> None:
    """Console + rotating file log under the application data directory."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        from logging.handlers import RotatingFileHandler

        from core import paths

        log_file = paths.logs_dir() / "pazik.log"
        handlers.append(
            RotatingFileHandler(
                log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
            )
        )
    except Exception:  # pragma: no cover - logging must never break startup
        pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    windowed = "--windowed" in argv
    argv = [arg for arg in argv if arg != "--windowed"]

    _configure_logging()

    app = QApplication(argv)
    app.setApplicationName("Pazik Manager")
    app.setApplicationDisplayName("Pazik Manager")
    app.setOrganizationName("Pazik")
    app.setStyle("Fusion")

    # Windows taskbar grouping + icon must be set before any window exists.
    set_taskbar_icon()

    _install_translations(app)

    # IBM Plex Sans (bundled in resources/fonts, or the best available fallback).
    app.setFont(ui_font())

    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    theme_manager().apply_to_app()

    if not exiftool.is_available():
        # Informational only — JPEG/PNG/TIFF work without it, and the UI has a
        # dedicated "Справка → ExifTool" dialog with install instructions.
        log.info(
            "ExifTool not found; RAW support is off. Install it (e.g. "
            "`winget install OliverBetz.ExifTool`) or place exiftool.exe in "
            "resources/tools/."
        )
    else:
        log.info("ExifTool found: %s", exiftool.get_exiftool_path())

    catalog = Catalog()

    # One-time repair for duplicates left behind by older versions where moving
    # a file inside a library created a fresh row and orphaned the tagged one.
    # Idempotent: a no-op once the catalogue is clean.
    try:
        merged = catalog.merge_duplicate_photos()
        if merged:
            log.info("Merged %s duplicate photo row(s) at startup", merged)
    except Exception:  # pragma: no cover - repair must never block startup
        log.exception("Duplicate-photo cleanup failed")

    window = MainWindow(catalog)

    # Launch full-screen by default; --windowed is handy for development.
    if windowed:
        window.show()
    else:
        window.showFullScreen()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())