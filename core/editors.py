"""Locate external photo editors installed on this machine.

Supported editors: Adobe Photoshop, Adobe Lightroom Classic, Adobe Lightroom,
DxO PureRAW and DxO PhotoLab.  Nothing is hard-coded to a specific machine:
detection combines the Windows registry (``App Paths`` and ``Uninstall`` keys,
which also cover custom install folders) with glob probes of the standard
Program Files directories.  Results are cached; call :func:`reset_cache` to
re-detect after the user installs a new editor.
"""

from __future__ import annotations

import glob
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Editor:
    """A detected external editor."""

    key: str
    name: str
    path: str
    #: Whether the executable accepts an image path as a command-line argument.
    #: Lightroom only opens catalogues on launch, so the file path is omitted
    #: and the application simply starts.
    accepts_file: bool = True


@dataclass(frozen=True)
class _EditorSpec:
    key: str
    name: str
    #: Executable names registered under ``HKLM\...\App Paths``.
    app_paths: tuple[str, ...] = ()
    #: Glob patterns relative to each Program Files root.
    globs: tuple[str, ...] = ()
    #: Substring matched against ``DisplayName`` in the Uninstall keys.
    uninstall_match: str = ""
    #: ...which must not contain this substring (e.g. Classic vs. cloud LR).
    uninstall_exclude: str = ""
    #: Substring the exe filename (stem) must contain, spaces/dots stripped.
    exe_match: str = ""
    #: Substring the full path must contain / must not contain.
    path_match: str = ""
    path_exclude: str = ""
    accepts_file: bool = True


_SPECS = (
    _EditorSpec(
        key="photoshop",
        name="Adobe Photoshop",
        app_paths=("Photoshop.exe",),
        globs=(r"Adobe/Adobe Photoshop*/Photoshop.exe",),
        uninstall_match="photoshop",
        exe_match="photoshop",
    ),
    _EditorSpec(
        key="lightroom_classic",
        name="Adobe Lightroom Classic",
        globs=(r"Adobe/Adobe Lightroom Classic*/Lightroom.exe",),
        uninstall_match="lightroom classic",
        exe_match="lightroom",
        path_match="classic",
        accepts_file=False,
    ),
    _EditorSpec(
        key="lightroom",
        name="Adobe Lightroom",
        globs=(r"Adobe/Adobe Lightroom CC*/Lightroom.exe",),
        uninstall_match="adobe lightroom",
        uninstall_exclude="classic",
        exe_match="lightroom",
        path_exclude="classic",
        accepts_file=False,
    ),
    _EditorSpec(
        key="dxo_pureraw",
        name="DxO PureRAW",
        globs=(r"DxO/DxO PureRAW*/*.exe",),
        uninstall_match="pureraw",
        exe_match="pureraw",
    ),
    _EditorSpec(
        key="dxo_photolab",
        name="DxO PhotoLab",
        globs=(r"DxO/DxO PhotoLab*/*.exe",),
        uninstall_match="photolab",
        exe_match="photolab",
    ),
)

#: Executable names that live next to the real one but must never be launched.
_SKIP_TOKENS = ("unins", "uninstall", "setup", "crash", "update", "helper")

_cached: Optional[list[Editor]] = None


def detect_editors(refresh: bool = False) -> list[Editor]:
    """Return the editors found on this machine, in a stable order."""
    global _cached
    if _cached is not None and not refresh:
        return list(_cached)
    found: list[Editor] = []
    for spec in _SPECS:
        path = _detect(spec)
        if path:
            log.debug("Detected %s at %s", spec.name, path)
            found.append(Editor(spec.key, spec.name, path, spec.accepts_file))
    _cached = found
    return list(found)


def reset_cache() -> None:
    """Forget the detection result (e.g. after installing a new editor)."""
    global _cached
    _cached = None


def find_editor(key: str) -> Optional[Editor]:
    """Return the cached :class:`Editor` with *key*, or ``None``."""
    for editor in detect_editors():
        if editor.key == key:
            return editor
    return None


def open_in_editor(editor: Editor, photo_path: str) -> None:
    """Launch *editor* with *photo_path*.  Raises ``OSError`` on failure."""
    args = [editor.path]
    if editor.accepts_file:
        args.append(photo_path)
    subprocess.Popen(args)


# -- detection ---------------------------------------------------------------
def _detect(spec: _EditorSpec) -> Optional[str]:
    for exe_name in spec.app_paths:
        path = _app_path(exe_name)
        if path and _path_ok(spec, path) and _exe_ok(spec, Path(path).stem):
            return path
    path = _glob_search(spec)
    if path:
        return path
    return _registry_search(spec)


def _app_path(exe_name: str) -> Optional[str]:
    """Read the default value of the Windows ``App Paths`` key for *exe_name*."""
    if sys.platform != "win32":
        return None
    import winreg

    key_path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, key_path) as key:
                value, _ = winreg.QueryValueEx(key, None)
        except OSError:
            continue
        value = value.strip().strip('"')
        if value and Path(value).is_file():
            return value
    return None


def _glob_search(spec: _EditorSpec) -> Optional[str]:
    candidates: list[str] = []
    for root in _program_files_roots():
        for pattern in spec.globs:
            candidates.extend(glob.glob(str(Path(root) / pattern)))
    return _pick_exe(spec, candidates)


def _registry_search(spec: _EditorSpec) -> Optional[str]:
    """Fall back to the Uninstall keys (covers custom install folders)."""
    if not spec.uninstall_match:
        return None
    needle = _norm(spec.uninstall_match)
    exclude = _norm(spec.uninstall_exclude) if spec.uninstall_exclude else ""
    for display_name, raw_target in _uninstall_entries():
        name = _norm(display_name)
        if needle not in name or (exclude and exclude in name):
            continue
        target = _clean_registry_path(raw_target)
        path = Path(target)
        if target.lower().endswith(".exe") and path.is_file():
            if _path_ok(spec, target) and _exe_ok(spec, path.stem):
                return target
        elif path.is_dir():
            found = _pick_exe(spec, glob.glob(str(path / "*.exe")))
            if found:
                return found
    return None


def _uninstall_entries() -> list[tuple[str, str]]:
    """``(DisplayName, DisplayIcon | InstallLocation)`` from the Uninstall keys."""
    if sys.platform != "win32":
        return []
    import winreg

    entries: list[tuple[str, str]] = []
    hives = (
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
        (
            winreg.HKEY_CURRENT_USER,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
    )
    for hive, key_path in hives:
        try:
            with winreg.OpenKey(hive, key_path) as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    sub_name = winreg.EnumKey(root, index)
                    try:
                        with winreg.OpenKey(root, sub_name) as entry:
                            display = _read_value(entry, "DisplayName")
                            target = _read_value(entry, "DisplayIcon") or _read_value(
                                entry, "InstallLocation"
                            )
                    except OSError:
                        continue
                    if display and target:
                        entries.append((display, target))
        except OSError:
            continue
    return entries


def _read_value(key, name: str) -> str:
    try:
        value, _ = __import__("winreg").QueryValueEx(key, name)
    except OSError:
        return ""
    return value if isinstance(value, str) else ""


def _clean_registry_path(value: str) -> str:
    """Strip quotes and the ``,<icon index>`` suffix of DisplayIcon values."""
    path = value.strip().strip('"')
    if "," in path:
        head = path.rsplit(",", 1)[0].strip().strip('"')
        if Path(head).exists():
            return head
    return path


def _program_files_roots() -> list[str]:
    roots: list[str] = []
    for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(var)
        if value and Path(value).is_dir() and value not in roots:
            roots.append(value)
    if not roots:
        roots.append(r"C:\Program Files")
    return roots


def _pick_exe(spec: _EditorSpec, candidates) -> Optional[str]:
    """Choose the real application exe among *candidates*.

    Install folders also carry uninstallers and updaters; those are skipped,
    and the shortest remaining name wins (the main exe is usually the plain
    one, e.g. ``DxO.PhotoLab.exe`` next to tool executables).
    """
    valid: list[str] = []
    for candidate in candidates:
        path = Path(candidate)
        if path.suffix.lower() != ".exe" or not path.is_file():
            continue
        if not _path_ok(spec, candidate) or not _exe_ok(spec, path.stem):
            continue
        valid.append(str(path))
    if not valid:
        return None
    valid.sort(key=lambda item: (len(Path(item).stem), item))
    return valid[0]


def _exe_ok(spec: _EditorSpec, stem: str) -> bool:
    name = _norm(stem)
    if any(token in name for token in _SKIP_TOKENS):
        return False
    return not spec.exe_match or _norm(spec.exe_match) in name


def _path_ok(spec: _EditorSpec, path: str) -> bool:
    norm = _norm(path)
    if spec.path_match and _norm(spec.path_match) not in norm:
        return False
    if spec.path_exclude and _norm(spec.path_exclude) in norm:
        return False
    return True


def _norm(text: str) -> str:
    return text.casefold().replace(" ", "").replace(".", "")
