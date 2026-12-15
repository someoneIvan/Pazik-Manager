"""Thin wrapper around the ExifTool command-line tool.

ExifTool is the most reliable way to read metadata — especially from RAW files —
but it is an external dependency.  This module:

* locates an ``exiftool`` executable (bundled copy → ``PATH`` → common install
  locations),
* exposes :func:`get_exiftool_path` and :func:`is_available`,
* runs read-only extraction returning a ``dict`` of raw tag values, and
* extracts binary embedded previews from RAW files.

Nothing here writes to the original files; only read-only operations are used.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from . import paths

log = logging.getLogger(__name__)

# Common install locations checked when exiftool is not on PATH.  macOS/Linux
# users typically have it on PATH via a package manager.
_COMMON_LOCATIONS = [
    # Windows — winget (OliverBetz.ExifTool) and the official installer
    r"C:\Program Files\exiftool\exiftool.exe",
    r"C:\Program Files (x86)\exiftool\exiftool.exe",
    r"C:\Windows\exiftool.exe",
    r"C:\exiftool\exiftool.exe",
    # Per-user installs (winget, portable copies)
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\ExifTool\ExifTool.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\exiftool.exe"),
    # macOS / Linux
    "/usr/local/bin/exiftool",
    "/usr/bin/exiftool",
    "/opt/homebrew/bin/exiftool",
    "/snap/bin/exiftool",
]

_cached_path: Optional[str] = None
_cached_resolved = False

#: Seconds allowed for a metadata read / preview extraction.
READ_TIMEOUT = 60
PREVIEW_TIMEOUT = 120

#: Image magic numbers used to validate a binary preview before handing it to
#: Pillow (some ExifTool tags return textual placeholders for odd files).
_IMAGE_MAGIC = (
    b"\xff\xd8\xff",       # JPEG
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"II*\x00",            # TIFF (little endian)
    b"MM\x00*",            # TIFF (big endian)
    b"RIFF",               # WebP
    b"BM",                 # BMP
)


def get_exiftool_path() -> Optional[str]:
    """Return the path to a usable ``exiftool`` executable, or ``None``."""
    global _cached_path, _cached_resolved
    if _cached_resolved:
        return _cached_path

    bundled = paths.bundled_exiftool()
    if bundled:
        _cached_path = str(bundled)
        _cached_resolved = True
        return _cached_path

    found = _which("exiftool")
    if not found:
        for candidate in _COMMON_LOCATIONS:
            if Path(candidate).is_file():
                found = candidate
                break

    _cached_path = found
    _cached_resolved = True
    return _cached_path


def _which(name: str) -> Optional[str]:
    """Locate *name* on PATH, also checking the Windows PATHEXT extensions."""
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        # shutil.which already honours PATHEXT, but be defensive: some installs
        # ship "exiftool.exe" while PATH contains a directory we can scan.
        for ext in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(os.pathsep):
            found = shutil.which(name + ext.lower())
            if found:
                return found
    return None


def is_available() -> bool:
    """Return ``True`` if a working ExifTool executable was found."""
    return get_exiftool_path() is not None


def reset_cache() -> None:
    """Forget the resolved executable path (e.g. after installing ExifTool)."""
    global _cached_path, _cached_resolved
    shutdown()
    _cached_path = None
    _cached_resolved = False


def no_window_kwargs() -> dict:
    """Extra ``subprocess`` kwargs that suppress console windows on Windows."""
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


class _PersistentExifTool:
    def __init__(self, exe: str):
        self.exe = exe
        self._lock = threading.Lock()
        self._process = None
        self._responses = None
        self._sequence = 0

    def execute(self, args: list[str], timeout: float) -> bytes:
        with self._lock:
            process = self._ensure_process()
            self._sequence += 1
            sequence = self._sequence
            marker = f"{{ready{sequence}}}".encode("ascii")
            lines = [*args, f"-execute{sequence}"]
            try:
                request = "".join(f"{arg}\n" for arg in lines).encode("utf-8")
                process.stdin.write(request)
                process.stdin.flush()
                return self._read_response(marker, timeout)
            except Exception:
                self._close_locked()
                raise

    def _ensure_process(self):
        if self._process is not None and self._process.poll() is None:
            return self._process
        self._close_locked()
        self._responses = queue.Queue()
        self._process = subprocess.Popen(
            [self.exe, "-stay_open", "True", "-@", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **no_window_kwargs(),
        )
        thread = threading.Thread(
            target=self._read_stdout,
            args=(self._process, self._responses),
            daemon=True,
            name="exiftool-stdout",
        )
        thread.start()
        return self._process

    @staticmethod
    def _read_stdout(process, responses) -> None:
        try:
            while True:
                chunk = process.stdout.read1(65536)
                if not chunk:
                    break
                responses.put(chunk)
        finally:
            responses.put(None)

    def _read_response(self, marker: bytes, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        data = bytearray()
        while True:
            marker_at = self._marker_position(data, marker)
            if marker_at >= 0:
                payload = data[:marker_at]
                if payload.endswith(b"\r\n"):
                    payload = payload[:-2]
                elif payload.endswith(b"\n"):
                    payload = payload[:-1]
                return bytes(payload)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired("exiftool -stay_open", timeout)
            try:
                chunk = self._responses.get(timeout=remaining)
            except queue.Empty as exc:
                raise subprocess.TimeoutExpired("exiftool -stay_open", timeout) from exc
            if chunk is None:
                raise RuntimeError("ExifTool closed its output")
            data.extend(chunk)

    @staticmethod
    def _marker_position(data: bytearray, marker: bytes) -> int:
        start = 0
        while True:
            index = data.find(marker, start)
            if index < 0:
                return -1
            after = index + len(marker)
            after_ok = after == len(data) or data[after:after + 2] in (b"\n", b"\r\n")
            if after_ok:
                return index
            start = index + 1

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        process = self._process
        self._process = None
        self._responses = None
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.terminate()
            process.wait(timeout=1)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
                process.wait(timeout=1)
            except (OSError, subprocess.SubprocessError):
                pass
        if process.stdout:
            process.stdout.close()


_persistent: Optional[_PersistentExifTool] = None
_persistent_lock = threading.Lock()


def _get_persistent() -> _PersistentExifTool:
    global _persistent
    exe = get_exiftool_path()
    if not exe:
        raise OSError("ExifTool is not available")
    with _persistent_lock:
        if _persistent is None or _persistent.exe != exe:
            if _persistent is not None:
                _persistent.close()
            _persistent = _PersistentExifTool(exe)
        return _persistent


def shutdown() -> None:
    global _persistent
    with _persistent_lock:
        if _persistent is not None:
            _persistent.close()
            _persistent = None


atexit.register(shutdown)


# Tags we care about, mapped to the friendly field names used by the catalogue.
# Using ExifTool tag names keeps extraction independent of the EXIF IFD layout.
# The first available tag in each list wins.
_TAG_MAP: dict[str, tuple[str, ...]] = {
    "date_taken": ("DateTimeOriginal", "CreateDate", "DateTimeDigitized", "ModifyDate"),
    "camera_make": ("Make",),
    "camera_model": ("Model", "CameraModelName"),
    "lens": ("LensModel", "LensID", "Lens"),
    "iso": ("ISO",),
    "aperture": ("FNumber", "ApertureValue"),
    "shutter": ("ExposureTime", "ShutterSpeedValue"),
    "focal_length": ("FocalLength", "FocalLengthIn35mmFormat"),
    "instance_id": ("ImageUniqueID", "InstanceID", "OriginalDocumentID"),
    "latitude": ("GPSLatitude",),
    "longitude": ("GPSLongitude",),
    "latitude_ref": ("GPSLatitudeRef",),
    "longitude_ref": ("GPSLongitudeRef",),
    "width": ("ImageWidth", "ExifImageWidth"),
    "height": ("ImageHeight", "ExifImageHeight"),
    # Human-readable form ("Rotate 90 CW"); core.metadata maps it to 1-8.
    "orientation": ("Orientation",),
}


METADATA_BATCH_SIZE = 100
MAX_COMMAND_CHARS = 24000


def extract(path: str | Path) -> dict:
    """Read metadata for *path* via ExifTool."""
    return extract_many([path]).get(str(Path(path)), {})


def extract_many(paths) -> dict[str, dict]:
    """Read metadata for multiple files, returning friendly fields by path."""
    items = [Path(path) for path in paths]
    if not items or not get_exiftool_path():
        return {str(path): {} for path in items}
    result: dict[str, dict] = {}
    for batch in _metadata_batches(items):
        result.update(_extract_batch(batch))
    return result


def _metadata_batches(paths: list[Path]):
    batch: list[Path] = []
    command_chars = 0
    for path in paths:
        path_chars = len(str(path)) + 3
        if batch and (
            len(batch) >= METADATA_BATCH_SIZE
            or command_chars + path_chars > MAX_COMMAND_CHARS
        ):
            yield batch
            batch = []
            command_chars = 0
        batch.append(path)
        command_chars += path_chars
    if batch:
        yield batch


def _extract_batch(paths: list[Path]) -> dict[str, dict]:
    records = _run_metadata_command(paths)
    if records is None:
        if len(paths) == 1:
            return {str(paths[0]): {}}
        middle = len(paths) // 2
        return {
            **_extract_batch(paths[:middle]),
            **_extract_batch(paths[middle:]),
        }

    by_source = {
        _source_key(record.get("SourceFile")): record
        for record in records
        if isinstance(record, dict) and record.get("SourceFile")
    }
    ordered = len(records) == len(paths)
    out: dict[str, dict] = {}
    for index, path in enumerate(paths):
        raw = by_source.get(_source_key(str(path)))
        if raw is None and ordered:
            raw = records[index]
        out[str(path)] = _friendly_metadata(raw) if isinstance(raw, dict) else {}
    return out


def _run_metadata_command(paths: list[Path]) -> Optional[list[dict]]:
    exe = get_exiftool_path()
    if not exe:
        return None
    cmd = [exe, "-json", "-m", "-c", "%.8f"]
    if sys.platform != "win32":
        cmd += ["-charset", "filename=utf8"]
    cmd.extend(str(path) for path in paths)
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=READ_TIMEOUT + 2 * len(paths),
            **no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("ExifTool batch metadata read failed: %s", exc)
        return None
    if not result.stdout:
        log.debug(
            "ExifTool returned %s for a metadata batch: %s",
            result.returncode,
            result.stderr[:200],
        )
        return None
    try:
        records = json.loads(result.stdout.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        log.debug("ExifTool produced invalid JSON for a metadata batch")
        return None
    if not isinstance(records, list) or not records:
        return None
    return [record for record in records if isinstance(record, dict)]


def _source_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path))) if path else ""


def _friendly_metadata(raw: dict) -> dict:
    out: dict = {"raw": raw}
    for field, candidates in _TAG_MAP.items():
        for tag in candidates:
            if tag in raw and raw[tag] not in (None, "", "-"):
                out[field] = raw[tag]
                break

    if "width" not in out or "height" not in out:
        size_text = raw.get("ImageSize") or raw.get("RawImageFullSize")
        if isinstance(size_text, str):
            parts = size_text.lower().replace(" ", "").split("x")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                out.setdefault("width", parts[0])
                out.setdefault("height", parts[1])
    return out


def read_binary_preview(
    path: str | Path,
    tags: tuple[str, ...] = (
        "PreviewImage",
        "JpgFromRaw",
        "OtherImage",
        "ThumbnailImage",
        "PhotoshopThumbnail",
    ),
) -> Optional[bytes]:
    """Return an embedded preview image extracted from *path*, or ``None``.

    Tries each ExifTool tag in order and validates the returned bytes look like
    an actual image before accepting them.  This is the RAW path: the original
    file is only read.
    """
    exe = get_exiftool_path()
    if not exe:
        return None

    use_persistent = True
    for tag in tags:
        data = None
        if use_persistent and "\n" not in str(path) and "\r" not in str(path):
            try:
                data = _get_persistent().execute(
                    ["-charset", "filename=utf8", "-b", "-m", f"-{tag}", str(path)],
                    PREVIEW_TIMEOUT,
                )
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                log.debug("Persistent ExifTool preview (%s) failed for %s: %s", tag, path, exc)
                use_persistent = False

        if data is None:
            try:
                result = subprocess.run(
                    [exe, "-b", "-m", f"-{tag}", str(path)],
                    capture_output=True,
                    timeout=PREVIEW_TIMEOUT,
                    **no_window_kwargs(),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                log.debug("ExifTool preview (%s) failed for %s: %s", tag, path, exc)
                continue
            if result.returncode != 0:
                continue
            data = result.stdout

        if not data:
            continue
        if _looks_like_image(data):
            return data
        log.debug("Tag %s for %s did not yield a valid image", tag, path)
    return None


def _looks_like_image(data: bytes) -> bool:
    return any(data.startswith(magic) for magic in _IMAGE_MAGIC)