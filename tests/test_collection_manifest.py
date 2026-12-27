"""Load order of Nexus collections: package, parser, comparison (#102-#104)."""
import http.client
import io
import json
import urllib.error
import zipfile

import py7zr
import pytest

from lsmm.core import collection_manifest as cm
from lsmm.core import nexus, profiles
from lsmm.core.limits import LimitExceededError

LINK = "/v2/collections/12/revisions/34/download_link"
MANIFEST = {"info": {}, "mods": [], "plugins": [
    {"name": "A.esm", "enabled": True}, {"name": "B.esp", "enabled": False}]}
ORDER = [{"name": "A.esm", "enabled": True}, {"name": "B.esp", "enabled": False}]


def plugins(*names):
    return [{"name": n, "enabled": True} for n in names]


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return path


# ── parser ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("manifest", [
    MANIFEST,
    {"loadOrder": {"plugins": ORDER}},
    {"loadOrder": ORDER},
    {"loadOrder": [{"name": "Some Mod"}], "plugins": ORDER},
])
def test_parse_known_layouts(manifest):
    assert cm.parse_load_order(manifest) == ORDER


def test_parse_is_tolerant():
    raw = ["A.esm", {"name": "a.ESM"}, {"name": 5}, None, {"name": "readme.txt"}, {"name": "B.esl"}]
    assert cm.parse_load_order({"plugins": raw}) == plugins("A.esm", "B.esl")
    for manifest in ({}, {"plugins": None}, {"loadOrder": {}}, {"plugins": {"x": 1}}):
        assert cm.parse_load_order(manifest) == []


# ── package ───────────────────────────────────────────────────────────────────

def test_read_zip_prefers_the_topmost_manifest(tmp_path):
    p = make_zip(tmp_path / "p", {"bundled/x/collection.json": "{}", "collection.json": json.dumps(MANIFEST)})
    assert cm.read_manifest(p) == MANIFEST


def test_read_7z_with_bom(tmp_path):
    p = tmp_path / "p"
    with py7zr.SevenZipFile(p, "w") as z:
        z.writestr("other", "bundled/file.txt")
        z.writestr(b"\xef\xbb\xbf" + json.dumps(MANIFEST).encode(), "pack/collection.json")
    assert cm.read_manifest(p) == MANIFEST


@pytest.mark.parametrize("files", [{"x.txt": "hi"}, {"collection.json": "no json"}, {"collection.json": "[]"}])
def test_unusable_package(tmp_path, files):
    with pytest.raises(cm.CollectionManifestError):
        cm.read_manifest(make_zip(tmp_path / "p", files))


def test_not_an_archive_and_broken_archive(tmp_path):
    p = tmp_path / "p"
    for content in (b"<html>", b"PK\x03\x04broken", b"7z\xbc\xaf\x27\x1cbroken"):
        p.write_bytes(content)
        with pytest.raises(cm.CollectionManifestError):
            cm.read_manifest(p)


def test_manifest_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "MAX_COLLECTION_MANIFEST", 10)
    with pytest.raises(LimitExceededError):
        cm.read_manifest(make_zip(tmp_path / "p", {"collection.json": json.dumps(MANIFEST)}))


# ── requests ──────────────────────────────────────────────────────────────────

class FakeNet:
    """Counts every request that would leave the machine."""

    def __init__(self, monkeypatch, answers, package=None, download_error=None):
        self.urls = []
        self.answers = list(answers)

        def urlopen(req, timeout=0):
            self.urls.append(req.full_url)
            assert req.get_header("Apikey") == "key"
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(json.dumps(answer).encode())

        def download(url, dest, max_bytes=0):
            self.urls.append(url)
            assert max_bytes == cm.MAX_COLLECTION_PACKAGE
            if download_error:
                raise download_error
            make_zip(dest, {"collection.json": json.dumps(package or MANIFEST)})

        monkeypatch.setattr(nexus.net, "urlopen", urlopen)
        monkeypatch.setattr(nexus, "download_file", download)


def http_error(code):
    return urllib.error.HTTPError("https://x", code, "", {}, io.BytesIO(b""))


GRAPHQL = {"data": {"collection": {"latestPublishedRevision": {"downloadLink": LINK}}}}
MIRRORS = {"download_links": [{"URI": "http://plain/x"}, {"URI": "https://cdn/x"}]}


def test_fetch_on_demand_makes_exactly_three_requests(monkeypatch):
    net = FakeNet(monkeypatch, [GRAPHQL, MIRRORS])
    assert cm.fetch_load_order("abc", "key") == ORDER
    assert net.urls == ["https://api.nexusmods.com/v2/graphql", "https://api.nexusmods.com" + LINK, "https://cdn/x"]


def test_fetch_with_known_link_skips_the_query(monkeypatch):
    net = FakeNet(monkeypatch, [MIRRORS])
    assert cm.fetch_load_order("abc", "key", LINK) == ORDER
    assert len(net.urls) == 2


@pytest.mark.parametrize("code,text", [(403, "Premium"), (429, "rate limit"), (503, "Could not download")])
def test_refused_link_is_not_retried(monkeypatch, code, text):
    net = FakeNet(monkeypatch, [http_error(code)] * 5)
    with pytest.raises(cm.CollectionManifestError, match=text):
        cm.fetch_load_order("abc", "key", LINK)
    assert len(net.urls) == 1


@pytest.mark.parametrize("error", [urllib.error.URLError("https://cdn/x?sig=secret"), http.client.IncompleteRead(b"")])
def test_failed_download_is_not_retried_and_hides_the_url(monkeypatch, error):
    net = FakeNet(monkeypatch, [MIRRORS], download_error=error)
    with pytest.raises(cm.CollectionManifestError) as e:
        cm.fetch_load_order("abc", "key", LINK)
    assert "secret" not in str(e.value)
    assert len(net.urls) == 2


@pytest.mark.parametrize("link", [
    "https://evil.example/v2/collections/1", "/v2/collections/../users", "/v1/users/validate.json",
    "/v2/collections/1?x=1", "/v2/collections/%2e%2e/x", "//evil/v2/collections/1", LINK + "\n"])
def test_api_key_never_goes_to_another_address(monkeypatch, link):
    net = FakeNet(monkeypatch, [])
    with pytest.raises(cm.CollectionManifestError):
        cm.fetch_load_order("abc", "key", link)
    assert net.urls == []


@pytest.mark.parametrize("answer", [{}, [], {"download_links": []}, {"download_links": [{"URI": "http://x"}]}])
def test_no_usable_mirror(monkeypatch, answer):
    FakeNet(monkeypatch, [answer])
    with pytest.raises(cm.CollectionManifestError):
        cm.fetch_load_order("abc", "key", LINK)


@pytest.mark.parametrize("answer", [{}, {"data": {"collection": None}},
                                    {"data": {"collection": {"latestPublishedRevision": {"downloadLink": None}}}}])
def test_unknown_collection(monkeypatch, answer):
    FakeNet(monkeypatch, [answer])
    with pytest.raises(cm.CollectionManifestError):
        cm.fetch_load_order("abc", "key")


# ── comparison ────────────────────────────────────────────────────────────────

def test_same_order_is_correct_whatever_else_is_installed():
    r = cm.compare_load_order(plugins("A.esm", "B.esp"), ["Own.esm", "a.ESM", "x.esp", "B.esp"])
    assert r.correct == [{"name": "A.esm", "position": 1}, {"name": "B.esp", "position": 2}]
    assert not r.wrong and not r.missing


def test_one_moved_plugin_is_the_only_wrong_one():
    r = cm.compare_load_order(plugins("A.esp", "B.esp", "C.esp", "D.esp"), ["B.esp", "C.esp", "D.esp", "A.esp"])
    assert r.wrong == [{"name": "A.esp", "expected": 1, "actual": 4, "after": None}]
    assert [p["name"] for p in r.correct] == ["B.esp", "C.esp", "D.esp"]


def test_missing_and_base_game_files():
    expected = [*plugins("Skyrim.esm", "A.esp"), {"name": "Off.esp", "enabled": False}, *plugins("B.esp")]
    r = cm.compare_load_order(expected, ["B.esp", "A.esp"], ignore={"skyrim.esm"})
    assert r.missing == [{"name": "Off.esp", "enabled": False}]
    assert len(r.wrong) == len(r.correct) == 1


def test_empty_lists():
    assert cm.compare_load_order([], ["A.esp"]) == cm.LoadOrderComparison()
    assert len(cm.compare_load_order(plugins("A.esp", "a.esp"), []).missing) == 1


# ── profile ───────────────────────────────────────────────────────────────────

def test_profile_update_keeps_collection_data(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "PROFILES_DIR", tmp_path)
    profiles.save("g", "Pack", [], [], collection_mods=[{"mod_id": 1}], collection_game_domain="d",
                  collection_slug="abc", collection_load_order=ORDER)
    assert profiles.update("g", "Pack", active_mods=["M"], load_order=["A.esm"])
    assert profiles.get("g", "Pack") == {
        "active_mods": ["M"], "load_order": ["A.esm"], "collection_mods": [{"mod_id": 1}],
        "collection_game_domain": "d", "collection_slug": "abc", "collection_load_order": ORDER}


def test_profile_update_does_not_create_profiles(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "PROFILES_DIR", tmp_path)
    assert not profiles.update("g", "Gone", collection_load_order=[])
    assert profiles.load_all("g") == {}


def test_bethesda_plugin_order(tmp_path):
    from types import SimpleNamespace

    from lsmm.engines.bethesda import BethesdaEngine
    engine = BethesdaEngine.__new__(BethesdaEngine)
    engine.paths = SimpleNamespace(plugins_txt=tmp_path / "Plugins.txt", data_dir=tmp_path / "Data")
    engine.paths.plugins_txt.write_text("*A.esm\nOff.esp\n")
    assert engine.get_plugin_order() == (["A.esm", "Off.esp"], set())
    engine.paths.data_dir.mkdir()
    for name in ("Skyrim.esm", "a.esm", "x.bsa"):
        (engine.paths.data_dir / name).touch()
    assert engine.get_plugin_order() == (["A.esm", "Off.esp"], {"skyrim.esm"})
