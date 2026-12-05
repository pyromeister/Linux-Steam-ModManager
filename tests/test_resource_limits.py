"""Resource limit tests for issue #89: download sizes, archive budgets, unrar timeout."""
import io
import subprocess
import zipfile
from collections import namedtuple
from unittest.mock import MagicMock, patch

import py7zr
import pytest

from lsmm.core import installer, limits, net, nexus


class FakeResponse:
    def __init__(self, body: bytes, content_length: int | None = None):
        self._buf = io.BytesIO(body)
        self.headers = {} if content_length is None else {"Content-Length": str(content_length)}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# ── Downloads ────────────────────────────────────────────────────────────────

def test_stream_rejects_large_content_length_before_reading():
    resp = FakeResponse(b"x" * 10, content_length=1000)
    out = io.BytesIO()
    with pytest.raises(limits.LimitExceededError, match="too large"):
        net.stream_to_file(resp, out, max_bytes=100)
    assert out.getvalue() == b""


def test_stream_aborts_when_body_exceeds_limit_without_header():
    resp = FakeResponse(b"x" * 500)
    out = io.BytesIO()
    with pytest.raises(limits.LimitExceededError, match="stopped"):
        net.stream_to_file(resp, out, max_bytes=100, chunk_size=64)
    assert len(out.getvalue()) <= 100


def test_stream_aborts_when_header_understates_size():
    resp = FakeResponse(b"x" * 500, content_length=50)
    with pytest.raises(limits.LimitExceededError):
        net.stream_to_file(resp, io.BytesIO(), max_bytes=100, chunk_size=64)


def test_stream_copies_normal_body_and_reports_progress():
    resp = FakeResponse(b"abc" * 100, content_length=300)
    out = io.BytesIO()
    progress = []
    written = net.stream_to_file(resp, out, max_bytes=1000, chunk_size=128,
                                 on_progress=lambda d, t: progress.append((d, t)))
    assert written == 300
    assert out.getvalue() == b"abc" * 100
    assert progress[-1] == (300, 300)


def test_download_file_removes_partial_file_on_limit(tmp_path):
    dest = tmp_path / "mod.zip"
    with patch.object(net, "urlopen", return_value=FakeResponse(b"x" * 500)):
        with pytest.raises(limits.LimitExceededError):
            nexus.download_file("https://example.com/mod.zip", dest, max_bytes=100)
    assert not dest.exists()


def test_download_file_normal_with_md5(tmp_path):
    import hashlib
    body = b"hello mod"
    dest = tmp_path / "mod.zip"
    with patch.object(net, "urlopen", return_value=FakeResponse(body, len(body))):
        nexus.download_file("https://example.com/mod.zip", dest,
                            expected_md5=hashlib.md5(body).hexdigest())
    assert dest.read_bytes() == body


# ── Extraction budgets ───────────────────────────────────────────────────────

def _make_zip(path, files: dict[str, bytes]):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)


def test_zip_bomb_style_archive_rejected(tmp_path, monkeypatch):
    archive = tmp_path / "bomb.zip"
    _make_zip(archive, {f"f{i}.bin": b"\0" * 10_000 for i in range(20)})  # 200 KB, compresses tiny
    monkeypatch.setattr(limits, "MAX_EXTRACTED_TOTAL", 100_000)
    dest = tmp_path / "out"
    with pytest.raises(limits.LimitExceededError, match="extract to"):
        installer.extract(archive, dest)
    assert not dest.exists() or not any(dest.iterdir())


def test_zip_with_too_many_members_rejected(tmp_path, monkeypatch):
    archive = tmp_path / "many.zip"
    _make_zip(archive, {f"f{i}.txt": b"x" for i in range(50)})
    monkeypatch.setattr(limits, "MAX_ARCHIVE_MEMBERS", 10)
    with pytest.raises(limits.LimitExceededError, match="too many files"):
        installer.extract(archive, tmp_path / "out")


def test_zip_rejected_when_disk_too_small(tmp_path):
    archive = tmp_path / "big.zip"
    _make_zip(archive, {"a.bin": b"\0" * 1000})
    usage = namedtuple("usage", "total used free")(10**9, 10**9, 10)
    with patch.object(installer.shutil, "disk_usage", return_value=usage):
        with pytest.raises(limits.LimitExceededError, match="disk space"):
            installer.extract(archive, tmp_path / "out")


def test_normal_zip_extracts(tmp_path):
    archive = tmp_path / "ok.zip"
    _make_zip(archive, {"Data/plugin.esp": b"esp", "readme.txt": b"hi"})
    dest = tmp_path / "out"
    installer.extract(archive, dest)
    assert (dest / "Data" / "plugin.esp").read_bytes() == b"esp"


def test_7z_over_budget_rejected(tmp_path, monkeypatch):
    src = tmp_path / "big.bin"
    src.write_bytes(b"\0" * 50_000)
    archive = tmp_path / "big.7z"
    with py7zr.SevenZipFile(archive, "w") as z:
        z.write(src, "big.bin")
    monkeypatch.setattr(limits, "MAX_EXTRACTED_TOTAL", 10_000)
    dest = tmp_path / "out"
    with pytest.raises(limits.LimitExceededError):
        installer.extract(archive, dest)
    assert not (dest / "big.bin").exists()


def test_normal_7z_extracts(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("hello")
    archive = tmp_path / "ok.7z"
    with py7zr.SevenZipFile(archive, "w") as z:
        z.write(src, "a.txt")
    dest = tmp_path / "out"
    installer.extract(archive, dest)
    assert (dest / "a.txt").read_text() == "hello"


# ── RAR / unrar ──────────────────────────────────────────────────────────────

def _fake_unrar(files: dict[str, bytes]):
    def run(cmd, **kwargs):
        target = cmd[-1].rstrip("/")
        from pathlib import Path
        for name, data in files.items():
            p = Path(target) / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        return MagicMock(returncode=0, stdout=b"", stderr=b"")
    return run


def test_unrar_timeout_reported_cleanly(tmp_path):
    archive = tmp_path / "slow.rar"
    archive.write_bytes(b"rar")
    dest = tmp_path / "out"
    with patch.object(installer.subprocess, "run",
                      side_effect=subprocess.TimeoutExpired(cmd="unrar", timeout=1)) as run:
        with pytest.raises(RuntimeError, match="did not finish"):
            installer.extract(archive, dest)
    assert run.call_args.kwargs["timeout"] == limits.UNRAR_TIMEOUT
    assert list(dest.iterdir()) == []


def test_unrar_missing_reported_cleanly(tmp_path):
    archive = tmp_path / "a.rar"
    archive.write_bytes(b"rar")
    with patch.object(installer.subprocess, "run", side_effect=FileNotFoundError("unrar")):
        with pytest.raises(RuntimeError, match="not installed"):
            installer.extract(archive, tmp_path / "out")


def test_rar_over_budget_leaves_nothing_behind(tmp_path, monkeypatch):
    archive = tmp_path / "bomb.rar"
    archive.write_bytes(b"rar")
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "existing.txt").write_text("keep")
    monkeypatch.setattr(limits, "MAX_EXTRACTED_TOTAL", 1000)
    with patch.object(installer.subprocess, "run", side_effect=_fake_unrar({"big.bin": b"\0" * 5000})):
        with pytest.raises(limits.LimitExceededError):
            installer.extract(archive, dest)
    assert sorted(p.name for p in dest.iterdir()) == ["existing.txt"]


def test_normal_rar_merges_into_dest(tmp_path):
    archive = tmp_path / "ok.rar"
    archive.write_bytes(b"rar")
    dest = tmp_path / "out"
    (dest / "Data").mkdir(parents=True)
    (dest / "Data" / "old.esp").write_text("old")
    files = {"Data/new.esp": b"new", "readme.txt": b"hi"}
    with patch.object(installer.subprocess, "run", side_effect=_fake_unrar(files)):
        installer.extract(archive, dest)
    assert (dest / "Data" / "old.esp").read_text() == "old"
    assert (dest / "Data" / "new.esp").read_bytes() == b"new"
    assert (dest / "readme.txt").read_bytes() == b"hi"
    assert not any(p.name.startswith(".lsmm-rar-") for p in dest.iterdir())
