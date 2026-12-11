"""NXM link handling without a desktop, browser or network (issue #95).

Covers parsing, game lookup by Nexus domain, and the full do_nxm_import
flow (link -> download -> install) with Nexus calls, GLib and threads faked.
"""
import io
import time
import zipfile
from unittest.mock import MagicMock

import pytest

from lsmm.core import nexus
from lsmm.core.installer import ConflictError
from lsmm.core.utils import find_game_by_nexus_domain
from lsmm.gui.handlers import nxm as handler

URL = "nxm://stardewvalley/mods/1915/files/120000?key=abc&expires=9999999999&user_id=42"


class SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target, self._args, self._kwargs = target, args, kwargs or {}

    def start(self):
        self._target(*self._args, **self._kwargs)


def zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Mod/manifest.json", "{}")
    return buf.getvalue()


@pytest.fixture()
def flow(monkeypatch, tmp_path):
    """Fake GLib/threads and every Nexus call; returns the recorded calls."""
    glib = MagicMock()
    glib.idle_add.side_effect = lambda fn, *a: fn(*a)
    monkeypatch.setattr(handler, "_glib", lambda: glib)
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    monkeypatch.setattr(handler, "ARCHIVES_DIR", tmp_path / "archives")

    calls = {"link": [], "files": [], "download": []}

    def get_download_link(nxm, key):
        calls["link"].append((nxm, key))
        return "https://cdn.example/files/Some%20Mod-1915-1-2.zip?md5=x"

    def get_mod_files(domain, mod_id, key):
        calls["files"].append((domain, mod_id))
        return [{"file_id": 120000, "file_name": "Some Mod-1915-1-2.zip", "md5": None,
                 "version": "1.2", "size_kb": 3}]

    def download_file(url, dest, on_progress=None, expected_md5=None, cancel=None):
        calls["download"].append((url, dest))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(zip_bytes())
        if on_progress:
            on_progress(5, 10)

    monkeypatch.setattr(nexus, "get_download_link", get_download_link)
    monkeypatch.setattr(nexus, "get_mod_files", get_mod_files)
    monkeypatch.setattr(nexus, "download_file", download_file)
    return calls


@pytest.fixture()
def window():
    win = MagicMock()
    win._game_slug = "stardew_valley"
    return win


def toasts(win):
    """Plain toasts and "Details" toasts, in call order."""
    return [c.args[0] for c in win.mock_calls if c[0] in ("_toast", "_toast_details")]


# ── Parsing ──────────────────────────────────────────────────────────────────

def test_valid_link_extracts_ids_and_query():
    assert nexus.parse_nxm(URL) == {
        "game_domain": "stardewvalley", "mod_id": 1915, "file_id": 120000,
        "key": "abc", "expires": "9999999999", "user_id": "42",
    }


@pytest.mark.parametrize("url", [
    "https://www.nexusmods.com/stardewvalley/mods/1915",
    "nxm://stardewvalley/mods/abc/files/1",
    "nxm://stardewvalley/collections/xyz/revisions/3",
    "nxm:/stardewvalley/mods/1/files/2",
    "",
])
def test_invalid_links_are_rejected(url):
    assert nexus.parse_nxm(url) is None


# ── Domain -> game profile ───────────────────────────────────────────────────

@pytest.mark.parametrize("domain,slug", [
    ("stardewvalley", "stardew_valley"),
    ("skyrimspecialedition", "skyrim_se"),
    ("SkyrimSpecialEdition", "skyrim_se"),
    ("cyberpunk2077", "cyberpunk_2077"),
])
def test_domain_maps_to_bundled_profile(domain, slug):
    assert find_game_by_nexus_domain(domain) == slug


def test_unknown_domain_has_no_profile():
    assert find_game_by_nexus_domain("notagame") is None


# ── do_nxm_import ────────────────────────────────────────────────────────────

def test_import_downloads_and_installs_with_nexus_meta(flow, window, tmp_path):
    handler.do_nxm_import(window, f"  {URL}  ", "api-key")
    assert flow["link"][0][1] == "api-key"
    url, dest = flow["download"][0]
    assert dest == tmp_path / "archives/stardew_valley/Some Mod-1915-1-2.zip"
    window.engine.install.assert_called_once_with(dest, nexus_meta={
        "game_domain": "stardewvalley", "mod_id": 1915, "file_id": 120000, "version": "1.2", "size_kb": 3,
    })
    window._progress_set.assert_any_call(0.5)
    assert toasts(window) == ["Installed: Some Mod-1915-1-2.zip"]


def test_invalid_url_is_rejected_before_any_request(flow, window):
    handler.do_nxm_import(window, "https://nexusmods.com/x", "key")
    assert toasts(window) == ["Invalid NXM URL — expected nxm://..."]
    assert flow["link"] == []


def test_expired_link_is_rejected_before_any_request(flow, window):
    expired = URL.replace("9999999999", str(int(time.time()) - 60))
    handler.do_nxm_import(window, expired, "key")
    assert "expired" in toasts(window)[0]
    assert flow["link"] == []


def test_invalid_api_key_gives_readable_message(flow, window, monkeypatch):
    def forbidden(nxm, key):
        raise RuntimeError('Nexus API 403: {"message":"Please provide a valid API Key"}')
    monkeypatch.setattr(nexus, "get_download_link", forbidden)
    handler.do_nxm_import(window, URL, "")
    assert toasts(window) == ["Nexus API key invalid or missing — get one at nexusmods.com → Account → API Keys"]
    assert flow["download"] == []
    window._progress_done.assert_called()


def test_file_list_failure_still_installs(flow, window, monkeypatch):
    monkeypatch.setattr(nexus, "get_mod_files", MagicMock(side_effect=RuntimeError("Nexus API 500")))
    handler.do_nxm_import(window, URL, "key")
    _, dest = flow["download"][0]
    assert dest.name == "Some Mod-1915-1-2.zip"  # from the CDN URL
    assert window.engine.install.call_args.kwargs["nexus_meta"]["mod_id"] == 1915


def test_conflict_declined_does_not_install(flow, window, monkeypatch):
    window.engine.install.side_effect = ConflictError([("a", "b")])
    monkeypatch.setattr("lsmm.gui.handlers.install.ask_conflict", lambda w, c, n: False)
    handler.do_nxm_import(window, URL, "key")
    assert window.engine.install.call_count == 1
    assert toasts(window) == []


def test_conflict_confirmed_forces_install(flow, window, monkeypatch):
    window.engine.install.side_effect = [ConflictError([("a", "b")]), None]
    monkeypatch.setattr("lsmm.gui.handlers.install.ask_conflict", lambda w, c, n: True)
    handler.do_nxm_import(window, URL, "key")
    assert window.engine.install.call_args.kwargs["force"] is True
    assert toasts(window)[-1].startswith("Installed:")


def test_download_that_is_not_an_archive_is_reported(flow, window, monkeypatch):
    def html_download(url, dest, on_progress=None, expected_md5=None, cancel=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("<html>Please log in</html>")
    monkeypatch.setattr(nexus, "download_file", html_download)
    handler.do_nxm_import(window, URL, "key")
    window.engine.install.assert_not_called()
    assert toasts(window)[0].startswith("NXM import failed: Unsupported archive format")


def test_link_expiring_during_request(flow, window, monkeypatch):
    monkeypatch.setattr(nexus, "get_download_link", MagicMock(side_effect=nexus.NxmExpiredError("expired")))
    handler.do_nxm_import(window, URL, "key")
    assert "expired" in toasts(window)[0].lower()


def test_nxm_failure_records_activity_with_details(flow, window, monkeypatch):
    from lsmm.core.activity import ACTIVITY, ERROR
    monkeypatch.setattr(nexus, "get_download_link", MagicMock(side_effect=RuntimeError("HTTP 500")))
    handler.do_nxm_import(window, URL, "key")
    entry = ACTIVITY.entries()[0]
    assert (entry.action, entry.status) == ("Download", ERROR)
    assert "HTTP 500" in entry.details
    assert window._toast_details.call_args.args[1] is entry


# ── FOMOD and variant archives over NXM ──────────────────────────────────────

def test_nxm_archive_with_variants_asks_and_installs_choice(flow, window, monkeypatch):
    from lsmm.core.installer import ArchiveVariantsError
    window.engine.install.side_effect = [ArchiveVariantsError(["A", "B"], ["x"]), None]
    monkeypatch.setattr("lsmm.gui.handlers.install.ask_variant", lambda w, v, n: "B")
    handler.do_nxm_import(window, URL, "key")
    assert window.engine.install.call_args.kwargs["variant"] == "B"
    assert toasts(window)[-1].startswith("Installed:")


def test_nxm_variant_cancel_installs_nothing_and_shows_no_error(flow, window, monkeypatch):
    from lsmm.core.installer import ArchiveVariantsError
    window.engine.install.side_effect = ArchiveVariantsError(["A", "B"], ["x"])
    monkeypatch.setattr("lsmm.gui.handlers.install.ask_variant", lambda w, v, n: None)
    handler.do_nxm_import(window, URL, "key")
    assert window.engine.install.call_count == 1
    assert toasts(window) == []


def test_nxm_fomod_archive_uses_the_installer_choices(flow, window, monkeypatch):
    monkeypatch.setattr(handler, "detect_fomod", lambda path: object())
    monkeypatch.setattr("lsmm.gui.handlers.install.ask_fomod", lambda w, c: [("A/x", "x")])
    handler.do_nxm_import(window, URL, "key")
    assert window.engine.install.call_args.kwargs["fomod_files"] == [("A/x", "x")]


def test_nxm_fomod_cancel_installs_nothing(flow, window, monkeypatch):
    monkeypatch.setattr(handler, "detect_fomod", lambda path: object())
    monkeypatch.setattr("lsmm.gui.handlers.install.ask_fomod", lambda w, c: None)
    handler.do_nxm_import(window, URL, "key")
    window.engine.install.assert_not_called()
