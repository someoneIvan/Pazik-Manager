"""Tests for external editor detection and launching (core.editors)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import editors


@pytest.fixture()
def fake_program_files(monkeypatch, tmp_path):
    """Isolate detection from the real machine: no registry, no Program Files."""
    monkeypatch.setattr(editors, "_cached", None)
    monkeypatch.setattr(editors, "_program_files_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(editors, "_app_path", lambda exe_name: None)
    monkeypatch.setattr(editors, "_uninstall_entries", lambda: [])
    return tmp_path


def _mk_exe(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return path


def test_detects_photoshop_via_glob(fake_program_files):
    exe = _mk_exe(fake_program_files, "Adobe/Adobe Photoshop 2025/Photoshop.exe")
    found = {e.key: e for e in editors.detect_editors()}
    assert found["photoshop"].path == str(exe)
    assert found["photoshop"].accepts_file is True


def test_detects_dxo_and_skips_uninstallers(fake_program_files):
    root = fake_program_files
    _mk_exe(root, "DxO/DxO PhotoLab 8/unins000.exe")
    _mk_exe(root, "DxO/DxO PureRAW 4/DxO PureRAW 4.exe")
    lab = _mk_exe(root, "DxO/DxO PhotoLab 8/DxO.PhotoLab.exe")
    _mk_exe(root, "DxO/DxO PhotoLab 8/DxO.PhotoLab.Updater.exe")

    found = {e.key: e for e in editors.detect_editors()}
    assert found["dxo_photolab"].path == str(lab)
    assert found["dxo_pureraw"].name == "DxO PureRAW"


def test_lightroom_classic_is_not_reported_as_cloud_lightroom(fake_program_files):
    _mk_exe(fake_program_files, "Adobe/Adobe Lightroom Classic/Lightroom.exe")
    found = {e.key: e for e in editors.detect_editors()}
    assert "lightroom_classic" in found
    assert "lightroom" not in found
    assert found["lightroom_classic"].accepts_file is False


def test_detects_via_uninstall_registry(monkeypatch, fake_program_files):
    exe = _mk_exe(fake_program_files, "CustomDir/PureRAW/DxO PureRAW 4.exe")
    monkeypatch.setattr(
        editors,
        "_uninstall_entries",
        lambda: [
            ("Adobe Lightroom Classic", str(fake_program_files / "nope")),
            ("DxO PureRAW 4", f'"{exe}",0'),
        ],
    )
    found = {e.key: e for e in editors.detect_editors()}
    assert found["dxo_pureraw"].path == str(exe)


def test_uninstall_keys_are_read_while_parent_handle_is_open(monkeypatch):
    class FakeKey:
        def __init__(self, values=None, children=None):
            self.values = values or {}
            self.children = children or {}
            self.closed = False

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.closed = True

    entry = FakeKey(
        values={
            "DisplayName": "Custom Editor",
            "DisplayIcon": r"C:\Editors\CustomEditor.exe",
        }
    )
    root = FakeKey(children={"editor": entry})
    uninstall_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"

    def open_key(hive_or_root, path):
        if isinstance(hive_or_root, FakeKey):
            if hive_or_root.closed:
                raise OSError("parent key is closed")
            return hive_or_root.children[path]
        if hive_or_root == 1 and path == uninstall_path:
            return root
        raise OSError("missing key")

    fake_winreg = SimpleNamespace(
        HKEY_LOCAL_MACHINE=1,
        HKEY_CURRENT_USER=2,
        OpenKey=open_key,
        QueryInfoKey=lambda key: (len(key.children), 0, 0),
        EnumKey=lambda key, index: list(key.children)[index],
        QueryValueEx=lambda key, name: (key.values[name], 0),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    monkeypatch.setattr(editors.sys, "platform", "win32")

    assert editors._uninstall_entries() == [
        ("Custom Editor", r"C:\Editors\CustomEditor.exe")
    ]


def test_nothing_found(fake_program_files):
    assert editors.detect_editors() == []
    assert editors.find_editor("photoshop") is None


def test_detection_result_is_cached(monkeypatch, fake_program_files):
    calls = []
    monkeypatch.setattr(
        editors, "_glob_search", lambda spec: calls.append(spec.key) or None
    )
    editors.detect_editors()
    editors.detect_editors()
    assert calls == [spec.key for spec in editors._SPECS]
    editors.reset_cache()
    editors.detect_editors()
    assert len(calls) == 2 * len(editors._SPECS)


def test_open_in_editor_passes_the_file(monkeypatch):
    calls = []
    monkeypatch.setattr(
        editors.subprocess, "Popen", lambda args: calls.append(list(args))
    )
    editor = editors.Editor("photoshop", "Adobe Photoshop", r"C:\PS\Photoshop.exe")
    editors.open_in_editor(editor, r"D:\photos\IMG_0001.CR3")
    assert calls == [[r"C:\PS\Photoshop.exe", r"D:\photos\IMG_0001.CR3"]]


def test_open_in_lightroom_omits_the_file(monkeypatch):
    calls = []
    monkeypatch.setattr(
        editors.subprocess, "Popen", lambda args: calls.append(list(args))
    )
    editor = editors.Editor(
        "lightroom_classic", "Adobe Lightroom Classic", r"C:\LR\Lightroom.exe",
        accepts_file=False,
    )
    editors.open_in_editor(editor, r"D:\photos\IMG_0001.CR3")
    assert calls == [[r"C:\LR\Lightroom.exe"]]
