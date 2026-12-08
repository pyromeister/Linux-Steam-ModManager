"""Steam library art lookup and the one-shot download guard (#156)."""
import io
from unittest.mock import patch

import pytest

from lsmm.core import steam_art


class FakeResponse:
    def __init__(self, body: bytes, ctype: str = "image/jpeg"):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Length": str(len(body)), "Content-Type": ctype}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(steam_art, "MAX_DOWNLOADS_PER_RUN", 40)
    return tmp_path / "cache" / "lsmm" / "art"


def _librarycache(root):
    d = root / "appcache" / "librarycache"
    d.mkdir(parents=True)
    return d


def test_finds_flat_layout(tmp_path, cache):
    lc = _librarycache(tmp_path)
    (lc / "1091500_library_hero.jpg").write_bytes(b"jpg")
    assert steam_art.find_local(tmp_path, 1091500, "hero") == lc / "1091500_library_hero.jpg"


def test_finds_per_app_folder_and_hashed_subfolder(tmp_path, cache):
    lc = _librarycache(tmp_path)
    (lc / "413150").mkdir()
    (lc / "413150" / "library_600x900.jpg").write_bytes(b"jpg")
    assert steam_art.find_local(tmp_path, "413150", "capsule") == lc / "413150" / "library_600x900.jpg"
    (lc / "294100" / "a1b2c3").mkdir(parents=True)
    (lc / "294100" / "a1b2c3" / "library_hero.jpg").write_bytes(b"jpg")
    assert steam_art.find_local(tmp_path, "294100", "hero") == lc / "294100" / "a1b2c3" / "library_hero.jpg"


def test_ignores_empty_files_and_falls_back_to_lsmm_cache(tmp_path, cache):
    lc = _librarycache(tmp_path)
    (lc / "1091500_library_hero.jpg").write_bytes(b"")
    assert steam_art.find_local(tmp_path, "1091500", "hero") is None
    cache.mkdir(parents=True)
    (cache / "1091500_hero.jpg").write_bytes(b"jpg")
    assert steam_art.find_local(tmp_path, "1091500", "hero") == cache / "1091500_hero.jpg"
    assert steam_art.find_local(None, "1091500", "hero") == cache / "1091500_hero.jpg"


def test_download_saves_to_cache(cache):
    with patch.object(steam_art.net, "urlopen", return_value=FakeResponse(b"\xff\xd8jpeg")) as op:
        path = steam_art.download("1091500", "hero")
    assert path == cache / "1091500_hero.jpg" and path.read_bytes() == b"\xff\xd8jpeg"
    assert op.call_args[0][0].full_url.startswith("https://")


def test_download_is_attempted_only_once_per_game_even_after_failure(cache):
    with patch.object(steam_art.net, "urlopen", side_effect=OSError("down")) as op:
        assert steam_art.download("1091500", "hero") is None
        calls = op.call_count
        for _ in range(50):
            assert steam_art.download("1091500", "hero") is None
    assert calls == len(steam_art.CDN_URLS)
    assert op.call_count == calls  # never again in this run
    assert not list(cache.glob("*.part"))


def test_download_budget_per_run(cache, monkeypatch):
    monkeypatch.setattr(steam_art, "MAX_DOWNLOADS_PER_RUN", 3)
    with patch.object(steam_art.net, "urlopen", side_effect=OSError("down")) as op:
        for app in range(100, 120):
            steam_art.download(str(app), "capsule")
    assert op.call_count == 3 * len(steam_art.CDN_URLS)


def test_download_rejects_non_images_and_bad_input(cache):
    with patch.object(steam_art.net, "urlopen", return_value=FakeResponse(b"<html>", "text/html")):
        assert steam_art.download("1091500", "hero") is None
    with patch.object(steam_art.net, "urlopen") as op:
        assert steam_art.download("../etc", "hero") is None
        assert steam_art.download("123", "wallpaper") is None
    op.assert_not_called()


def test_download_respects_size_limit(cache, monkeypatch):
    monkeypatch.setattr(steam_art, "MAX_BYTES", 4)
    with patch.object(steam_art.net, "urlopen", return_value=FakeResponse(b"0123456789")):
        assert steam_art.download("1091500", "hero") is None
    assert not (cache / "1091500_hero.jpg").exists()
