"""Background workers that keep the UI responsive during long operations."""

from __future__ import annotations

import logging
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

from core.catalog import Catalog
from core.models import Library
from core.scanner import Scanner

log = logging.getLogger(__name__)


class ScanWorker(QThread):
    """Runs :class:`core.scanner.Scanner` on a library in the background.

    The worker opens its own :class:`Catalog` (and therefore its own SQLite
    connection), so it never shares a connection with the UI thread.  Calling
    :meth:`request_cancel` makes the scanner stop at the next file boundary.

    When *paths* is given, only those files are refreshed (the filtered view
    shown in the gallery) instead of walking the whole library tree.
    """

    progress = pyqtSignal(int, int, str)   # done, total, current path
    finished_scan = pyqtSignal(object)     # ScanResult
    failed = pyqtSignal(str)

    def __init__(
        self,
        db_path: str,
        library: Library,
        make_thumbnails: bool = True,
        regenerate_thumbnails: bool = False,
        paths: Optional[list[str]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._db_path = db_path
        self._library = library
        self._make_thumbnails = make_thumbnails
        self._regenerate_thumbnails = regenerate_thumbnails
        self._paths = paths
        self._cancel_requested = False

    def request_cancel(self) -> None:
        self._cancel_requested = True

    def _is_cancelled(self) -> bool:
        return self._cancel_requested

    def run(self) -> None:  # executed in the worker thread
        catalog = Catalog(self._db_path)
        try:
            scanner = Scanner(
                catalog,
                progress=lambda d, t, p: self.progress.emit(d, t, p),
                cancel_check=self._is_cancelled,
            )
            if self._paths is not None:
                result = scanner.scan_paths(
                    self._library,
                    self._paths,
                    make_thumbnails=self._make_thumbnails,
                    regenerate_thumbnails=self._regenerate_thumbnails,
                )
            else:
                result = scanner.scan_library(
                    self._library,
                    make_thumbnails=self._make_thumbnails,
                    regenerate_thumbnails=self._regenerate_thumbnails,
                )
            self.finished_scan.emit(result)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("Scan failed")
            self.failed.emit(str(exc))
        finally:
            catalog.close()


class WingetInstallWorker(QThread):
    """Runs the ``winget install`` command off the UI thread.

    The install can take minutes; blocking the UI thread with
    ``subprocess.run`` would freeze the whole application.
    """

    finished_install = pyqtSignal(object)  # (ok, stdout, stderr)

    def __init__(self, winget_path: str, parent=None):
        super().__init__(parent)
        self._winget = winget_path

    def run(self) -> None:  # executed in the worker thread
        import subprocess

        cmd = [
            self._winget,
            "install",
            "--id",
            "OliverBetz.ExifTool",
            "--accept-source-agreements",
            "--accept-package-agreements",
            "--disable-interactivity",
        ]
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=600,
            )
            self.finished_install.emit(
                (True, result.stdout or "", result.stderr or "")
            )
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("winget install failed")
            self.finished_install.emit((False, "", str(exc)))
