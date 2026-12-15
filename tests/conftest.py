"""Shared pytest fixtures.

Each test session gets an isolated data directory (via ``PAZIK_DATA_DIR``) so
the real user catalogue is never touched.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

# Never touch the network from the test-suite: the map widgets must behave
# exactly like they do offline.  Force OpenStreetMap so a developer's local
# Yandex API key cannot affect the tests.
os.environ["PAZIK_OFFLINE"] = "1"
os.environ["PAZIK_TILE_PROVIDER"] = "osm"


@pytest.fixture(scope="session", autouse=True)
def _isolated_data_dir():
    tmp = tempfile.mkdtemp(prefix="pazik_test_")
    os.environ["PAZIK_DATA_DIR"] = tmp
    yield tmp


@pytest.fixture(autouse=True)
def _shutdown_exiftool():
    yield
    from core import exiftool

    exiftool.shutdown()


@pytest.fixture()
def catalog(tmp_path):
    from core.catalog import Catalog

    cat = Catalog(tmp_path / "test.db")
    yield cat
    cat.close()


def make_jpeg(path: Path, size=(800, 600), color=(120, 160, 200),
              exif_datetime: str | None = None,
              orientation: int | None = None) -> Path:
    """Create a small JPEG, optionally with EXIF date/orientation tags."""
    from PIL import Image

    img = Image.new("RGB", size, color)
    save_kwargs = {}
    if exif_datetime or orientation:
        exif = Image.Exif()
        # 36867 == DateTimeOriginal, 274 == Orientation
        if exif_datetime:
            exif[36867] = exif_datetime
        if orientation:
            exif[274] = orientation
        save_kwargs["exif"] = exif
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", **save_kwargs)
    return path


def make_preview_jpeg(size=(1600, 1000), color=(40, 90, 160)) -> bytes:
    """Return JPEG bytes of a large image (used as a fake RAW preview)."""
    from PIL import Image

    img = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    img.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


FAKE_RAW_TAGS = {
    "SourceFile": "IMG_0001.CR2",
    "DateTimeOriginal": "2021:06:07 08:09:10",
    "Make": "Canon",
    "Model": "Canon EOS 5D Mark IV",
    "ImageWidth": "6720",
    "ImageHeight": "4480",
    "FNumber": "4.0",
    "ExposureTime": "1/250",
    "ISO": 200,
    "LensModel": "EF 24-70mm f/2.8L II USM",
    "ImageUniqueID": "ABC123DEF456",
}

_PREVIEW_TAGS = (
    "PreviewImage",
    "JpgFromRaw",
    "OtherImage",
    "ThumbnailImage",
    "PhotoshopThumbnail",
)


class _FakeStdin:
    def __init__(self, process):
        self.process = process
        self.buffer = bytearray()

    def write(self, data):
        self.buffer.extend(data)
        return len(data)

    def flush(self):
        lines = bytes(self.buffer).decode("utf-8").splitlines()
        self.buffer.clear()
        self.process.execute(lines)

    def close(self):
        pass


class _FakeStdout:
    def __init__(self):
        from queue import Queue

        self.chunks = Queue()

    def read1(self, _size):
        chunk = self.chunks.get()
        return b"" if chunk is None else chunk

    def close(self):
        self.chunks.put(None)


class _FakeExifToolProcess:
    def __init__(self, state):
        self.state = state
        self.commands = []
        self.returncode = None
        self.pid = id(self)
        self.stdout = _FakeStdout()
        self.stdin = _FakeStdin(self)

    def execute(self, lines):
        execute = next((line for line in lines if line.startswith("-execute")), None)
        if execute is None:
            return
        args = [line for line in lines if line != execute]
        self.commands.append(args)
        if self.state.persistent_timeout:
            return
        tag = next(
            (arg[1:] for arg in args if arg.startswith("-") and arg[1:] in _PREVIEW_TAGS),
            None,
        )
        data = self.state.previews.get(tag, b"") if tag else b""
        sequence = execute.removeprefix("-execute")
        output = data + f"{{ready{sequence}}}\r\n".encode("ascii")
        self.stdout.chunks.put(output[:11])
        self.stdout.chunks.put(output[11:])

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0
        self.stdout.chunks.put(None)

    def wait(self, timeout=None):
        return self.returncode or 0

    def kill(self):
        self.returncode = -1
        self.stdout.chunks.put(None)


@pytest.fixture()
def fake_exiftool(monkeypatch):
    """Install fake one-shot and persistent ExifTool processes."""
    from core import exiftool

    state = SimpleNamespace(
        tags=dict(FAKE_RAW_TAGS),
        tags_for_path=None,
        previews={"PreviewImage": make_preview_jpeg()},
        calls=[],
        popen_calls=[],
        processes=[],
        persistent_timeout=False,
    )

    monkeypatch.setattr(exiftool, "_cached_path", "/fake/exiftool")
    monkeypatch.setattr(exiftool, "_cached_resolved", True)

    def fake_run(cmd, **kwargs):
        state.calls.append(list(cmd))
        if "-json" in cmd:
            paths = cmd[cmd.index("%.8f") + 1:]
            if paths[:1] == ["-charset"]:
                paths = paths[2:]
            records = []
            for path in paths:
                tags = (
                    state.tags_for_path.get(path, {})
                    if state.tags_for_path is not None
                    else state.tags
                )
                records.append({**tags, "SourceFile": path})
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(records).encode("utf-8"),
                stderr=b"",
            )
        if "-b" in cmd:
            tag = next(
                (
                    arg[1:]
                    for arg in cmd
                    if arg.startswith("-") and arg[1:] in _PREVIEW_TAGS
                ),
                None,
            )
            data = state.previews.get(tag, b"") if tag else b""
            return SimpleNamespace(returncode=0, stdout=data, stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"unsupported")

    def fake_popen(cmd, **kwargs):
        state.popen_calls.append(list(cmd))
        process = _FakeExifToolProcess(state)
        state.processes.append(process)
        return process

    monkeypatch.setattr(exiftool.subprocess, "run", fake_run)
    monkeypatch.setattr(exiftool.subprocess, "Popen", fake_popen)
    return state


def make_fake_raw(path: Path) -> Path:
    """Create a file with a RAW extension (contents are irrelevant to fakes)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"II*\x00" + b"\x00" * 512)
    return path