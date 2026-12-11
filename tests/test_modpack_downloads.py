"""Download queue, Premium check and the guided modpack flow (no GTK, no network)."""
import io
import json
import urllib.error
from unittest.mock import MagicMock

import pytest

from lsmm.core import nexus
from lsmm.gui.handlers import modpack
from lsmm.gui.handlers import nxm as handler

URL = "nxm://stardewvalley/mods/{mod}/files/{file}?key=abc&expires=9999999999&user_id=42"


class DeferredThread:
    """Records started threads; the test runs them when it wants."""
    started: list = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target, self.args = target, args

    def start(self):
        DeferredThread.started.append(self)


class SyncThread(DeferredThread):
    def start(self):
        self.target(*self.args)


@pytest.fixture()
def glib(monkeypatch):
    g = MagicMock()
    g.idle_add.side_effect = lambda fn, *a: fn(*a)
    monkeypatch.setattr(handler, "_glib", lambda: g)
    monkeypatch.setattr(modpack, "_glib", lambda: g)
    return g


@pytest.fixture()
def fake_nexus(monkeypatch, tmp_path, glib):
    """Every Nexus call faked; installs are recorded on the window's engine."""
    monkeypatch.setattr(handler, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(handler, "ensure_archive_suffix", lambda p: p)
    monkeypatch.setattr(handler, "_sleep", MagicMock())
    calls = {"link": []}

    def get_download_link(nxm, key):
        calls["link"].append(dict(nxm))
        return f"https://cdn.example/mod-{nxm['mod_id']}.zip"

    def download_file(url, dest, on_progress=None, expected_md5=None, cancel=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")

    monkeypatch.setattr(nexus, "get_download_link", get_download_link)
    monkeypatch.setattr(nexus, "get_mod_files", lambda d, m, k: [])
    monkeypatch.setattr(nexus, "download_file", download_file)
    DeferredThread.started = []
    yield calls
    handler.clear_queue()
    handler._LISTENERS.clear()
    modpack.stop_guided()


@pytest.fixture()
def window():
    win = MagicMock()
    win._game_slug = "stardew_valley"
    return win


def installed_mod_ids(win):
    return [c.kwargs["nexus_meta"]["mod_id"] for c in win.engine.install.call_args_list]


def toasts(win):
    return [c.args[0] for c in win.mock_calls if c[0] in ("_toast", "_toast_details")]


# ── Queue ────────────────────────────────────────────────────────────────────

def test_quick_clicks_install_one_after_another(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", DeferredThread)
    for mod in (1, 2, 3):
        handler.do_nxm_import(window, URL.format(mod=mod, file=mod * 10), "key")

    assert len(DeferredThread.started) == 1  # one worker, not three
    assert handler.pending() == 3
    assert toasts(window) == ["Queued for download (2 waiting)", "Queued for download (3 waiting)"]

    DeferredThread.started[0].target()
    assert installed_mod_ids(window) == [1, 2, 3]
    assert handler.pending() == 0
    assert handler._running is False


def test_worker_restarts_after_queue_ran_empty(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    handler.do_nxm_import(window, URL.format(mod=2, file=20), "key")
    assert installed_mod_ids(window) == [1, 2]


def test_status_shows_how_many_are_waiting(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", DeferredThread)
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    handler.do_nxm_import(window, URL.format(mod=2, file=20), "key")
    DeferredThread.started[0].target()
    texts = [c.args[0] for c in window.status_label.set_text.call_args_list]
    assert "Downloading mod-1.zip... (1 more queued)" in texts
    assert "Downloading mod-2.zip..." in texts


def test_clear_queue_drops_waiting_jobs(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", DeferredThread)
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    handler.do_nxm_import(window, URL.format(mod=2, file=20), "key")
    assert handler.clear_queue() == 2
    DeferredThread.started[0].target()
    window.engine.install.assert_not_called()


def test_failing_listener_does_not_stop_the_queue(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", DeferredThread)
    handler.add_listener(MagicMock(side_effect=RuntimeError("boom")))
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    handler.do_nxm_import(window, URL.format(mod=2, file=20), "key")
    DeferredThread.started[0].target()
    assert installed_mod_ids(window) == [1, 2]


def test_listener_learns_success_and_failure(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    seen = []
    handler.add_listener(lambda w, nxm, ok: seen.append((nxm["mod_id"], ok)))
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    monkeypatch.setattr(nexus, "get_download_link", MagicMock(side_effect=RuntimeError("Nexus API 404")))
    handler.do_nxm_import(window, URL.format(mod=2, file=20), "key")
    assert seen == [(1, True), (2, False)]


# ── Rate limit ───────────────────────────────────────────────────────────────

def test_rate_limit_waits_and_retries(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    link = MagicMock(side_effect=[nexus.NexusRateLimitError(7), "https://cdn.example/a.zip"])
    monkeypatch.setattr(nexus, "get_download_link", link)
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    handler._sleep.assert_called_once_with(7)
    assert installed_mod_ids(window) == [1]


def test_rate_limit_wait_is_capped_and_has_a_default(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    link = MagicMock(side_effect=[nexus.NexusRateLimitError(9999), nexus.NexusRateLimitError(None),
                                  "https://cdn.example/a.zip"])
    monkeypatch.setattr(nexus, "get_download_link", link)
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    waits = [c.args[0] for c in handler._sleep.call_args_list]
    assert waits == [handler.RATE_LIMIT_MAX_WAIT, handler.RATE_LIMIT_DEFAULT_WAIT]


def test_rate_limit_gives_up_with_a_message(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    monkeypatch.setattr(nexus, "get_download_link", MagicMock(side_effect=nexus.NexusRateLimitError(1)))
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    assert handler._sleep.call_count == handler.RATE_LIMIT_RETRIES
    assert toasts(window) == ["Nexus rate limit reached — wait a while and try again"]
    window.engine.install.assert_not_called()


def test_download_link_429_becomes_rate_limit_error(monkeypatch):
    err = urllib.error.HTTPError("u", 429, "Too Many", {"Retry-After": "12"}, io.BytesIO(b""))
    monkeypatch.setattr(nexus.net, "request", MagicMock(side_effect=err))
    with pytest.raises(nexus.NexusRateLimitError) as exc:
        nexus.get_download_link({"game_domain": "g", "mod_id": 1, "file_id": 2}, "key")
    assert exc.value.retry_after == 12.0


# ── Premium / collection batch ───────────────────────────────────────────────

def test_is_premium_reads_validate_and_caches(monkeypatch):
    monkeypatch.setattr(nexus, "_PREMIUM_CACHE", {})
    req = MagicMock(return_value=json.dumps({"name": "x", "is_premium": True}).encode())
    monkeypatch.setattr(nexus.net, "request", req)
    assert nexus.is_premium("k") is True
    assert nexus.is_premium("k") is True
    assert req.call_count == 1
    assert req.call_args.args[0].endswith("/users/validate.json")


def test_is_premium_false_for_free_accounts(monkeypatch):
    monkeypatch.setattr(nexus, "_PREMIUM_CACHE", {})
    monkeypatch.setattr(nexus.net, "request", MagicMock(return_value=b'{"is_premium": false}'))
    assert nexus.is_premium("k") is False


def test_is_premium_raises_on_http_error(monkeypatch):
    monkeypatch.setattr(nexus, "_PREMIUM_CACHE", {})
    err = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
    monkeypatch.setattr(nexus.net, "request", MagicMock(side_effect=err))
    with pytest.raises(RuntimeError, match="401"):
        nexus.is_premium("bad")


def test_file_page_url_points_at_the_file():
    assert nexus.file_page_url("skyrimspecialedition", 266, 123) == (
        "https://www.nexusmods.com/skyrimspecialedition/mods/266?tab=files&file_id=123&nmm=1"
    )
    assert nexus.file_page_url("skyrimspecialedition", 266) == (
        "https://www.nexusmods.com/skyrimspecialedition/mods/266"
    )


def test_collection_files_are_queued_without_nxm_key(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    mods = [
        {"mod_id": 1, "file_id": 10, "name": "A"},
        {"mod_id": None, "file_id": 11, "name": "broken"},
        {"mod_id": 2, "file_id": 20, "name": "B", "game_domain": "other"},
    ]
    assert handler.queue_collection_files(window, mods, "stardewvalley", "key") == 2
    assert fake_nexus["link"] == [
        {"game_domain": "stardewvalley", "mod_id": 1, "file_id": 10},
        {"game_domain": "other", "mod_id": 2, "file_id": 20},
    ]
    assert toasts(window) == ["Installed: mod-1.zip", "Installed: mod-2.zip"]  # no "Queued" spam


def test_install_all_queues_for_premium(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    monkeypatch.setattr(modpack.threading, "Thread", SyncThread)
    monkeypatch.setattr(nexus, "is_premium", lambda key: True)
    not_premium = MagicMock()
    modpack.install_all(window, [{"mod_id": 1, "file_id": 10}], "stardewvalley", "key", not_premium)
    assert installed_mod_ids(window) == [1]
    not_premium.assert_not_called()
    assert "Downloading 1 mods one after another" in toasts(window)


def test_install_all_hands_free_accounts_to_the_guided_flow(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(modpack.threading, "Thread", SyncThread)
    monkeypatch.setattr(nexus, "is_premium", lambda key: False)
    not_premium = MagicMock()
    modpack.install_all(window, [{"mod_id": 1, "file_id": 10}], "stardewvalley", "key", not_premium)
    not_premium.assert_called_once()
    assert fake_nexus["link"] == []


def test_install_all_reports_unreachable_nexus(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(modpack.threading, "Thread", SyncThread)
    monkeypatch.setattr(nexus, "is_premium", MagicMock(side_effect=RuntimeError("offline")))
    modpack.install_all(window, [{"mod_id": 1, "file_id": 10}], "stardewvalley", "key")
    assert toasts(window) == ["Could not reach Nexus to check the account — try again later"]


def test_missing_mods_skips_installed_and_optional():
    mods = [
        {"mod_id": 1, "name": "installed"},
        {"mod_id": 2, "name": "needed"},
        {"mod_id": 3, "name": "extra", "optional": True},
        {"mod_id": None, "name": "no id"},
    ]
    assert [m["mod_id"] for m in modpack.missing_mods(mods, {1})] == [2]
    assert [m["mod_id"] for m in modpack.missing_mods(mods, {1}, include_optional=True)] == [2, 3]


# ── Guided flow for free accounts ────────────────────────────────────────────

@pytest.fixture()
def opened(monkeypatch):
    uris = []
    monkeypatch.setattr(modpack, "open_uri", lambda uri: uris.append(uri) or True)
    return uris


MODS = [
    {"mod_id": 1, "file_id": 10, "name": "First"},
    {"mod_id": 2, "file_id": 20, "name": "Second"},
]


def test_guided_opens_next_file_after_each_install(fake_nexus, window, monkeypatch, opened):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    modpack.start_guided(window, MODS, "stardewvalley")
    assert opened == ["https://www.nexusmods.com/stardewvalley/mods/1?tab=files&file_id=10&nmm=1"]
    assert "Mod 1 of 2" in toasts(window)[-1]

    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    assert opened[-1].endswith("/mods/2?tab=files&file_id=20&nmm=1")

    handler.do_nxm_import(window, URL.format(mod=2, file=20), "key")
    assert toasts(window)[-1] == "Modpack complete — all missing mods are installed"
    assert modpack._SESSION is None
    assert handler._LISTENERS == []


def test_guided_waits_when_a_download_fails(fake_nexus, window, monkeypatch, opened):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    modpack.start_guided(window, MODS, "stardewvalley")
    monkeypatch.setattr(nexus, "get_download_link", MagicMock(side_effect=RuntimeError("Nexus API 500")))
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    assert len(opened) == 1  # still on the first mod


def test_guided_ignores_unrelated_downloads_but_counts_early_ones(fake_nexus, window, monkeypatch, opened):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    session = modpack.start_guided(window, MODS, "stardewvalley")
    handler.do_nxm_import(window, URL.format(mod=99, file=990), "key")
    assert len(opened) == 1
    handler.do_nxm_import(window, URL.format(mod=2, file=20), "key")  # user clicked ahead
    assert len(opened) == 1 and session.done == 1
    handler.do_nxm_import(window, URL.format(mod=1, file=10), "key")
    assert toasts(window)[-1] == "Modpack complete — all missing mods are installed"


def test_starting_a_new_guided_session_replaces_the_old_one(fake_nexus, window, opened):
    first = modpack.start_guided(window, MODS, "stardewvalley")
    second = modpack.start_guided(window, MODS[1:], "stardewvalley")
    assert modpack._SESSION is second
    assert first._on_download not in handler._LISTENERS
    assert second._on_download in handler._LISTENERS


# ── Opening the browser ──────────────────────────────────────────────────────

def test_guided_says_so_when_no_browser_opens(fake_nexus, window, monkeypatch):
    monkeypatch.setattr(modpack, "open_uri", lambda uri: False)
    modpack.start_guided(window, MODS, "stardewvalley")
    assert toasts(window)[-1].startswith("Could not open the browser — open https://www.nexusmods.com/")


# ── Browser downloads and skipping ───────────────────────────────────────────

def test_browser_download_is_installed_once_complete(fake_nexus, window, monkeypatch, opened, tmp_path):
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    session = modpack.start_guided(window, MODS, "stardewvalley", "key")
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (folder / "Other Mod-777-1-0-1700000000.zip").write_bytes(b"x")
    part = folder / "First-1-1-0-1700000000.zip"
    part.write_bytes(b"half")
    (folder / "First-1-1-0-1700000000.zip.part").write_bytes(b"")

    assert session.scan_downloads(folder) == []          # still downloading
    (folder / "First-1-1-0-1700000000.zip.part").unlink()
    part.write_bytes(b"complete")
    assert session.scan_downloads(folder) == []          # size changed since last look
    assert session.scan_downloads(folder) == [part]      # stable -> installed

    assert fake_nexus["link"] == []                      # no Nexus download needed
    window.engine.install.assert_called_once()
    meta = window.engine.install.call_args.kwargs["nexus_meta"]
    assert (meta["mod_id"], meta["file_id"]) == (1, 10)
    assert window.engine.install.call_args.args[0].read_bytes() == b"complete"
    assert opened[-1].endswith("/mods/2?tab=files&file_id=20&nmm=1")  # went on to the next mod
    assert session.scan_downloads(folder) == []          # not taken twice


def test_old_browser_downloads_are_ignored(fake_nexus, window, opened, tmp_path):
    import os
    session = modpack.start_guided(window, MODS, "stardewvalley", "key")
    old = tmp_path / "First-1-1-0-1600000000.zip"
    old.write_bytes(b"x")
    os.utime(old, (session.started_at - 3600, session.started_at - 3600))
    session.scan_downloads(tmp_path)
    assert session.scan_downloads(tmp_path) == []


def test_scan_of_missing_folder_is_harmless(fake_nexus, window, opened, tmp_path):
    session = modpack.start_guided(window, MODS, "stardewvalley", "key")
    assert session.scan_downloads(tmp_path / "nope") == []


def test_skip_and_reopen(fake_nexus, window, opened):
    session = modpack.start_guided(window, MODS, "stardewvalley", "key")
    session.reopen()
    assert opened[0] == opened[1]
    session.skip()
    assert session.position == 2 and session.done == 0
    assert opened[-1].endswith("/mods/2?tab=files&file_id=20&nmm=1")
    session.skip()
    assert session.active is False
    assert toasts(window)[-1] == "Modpack done — 2 skipped mod(s) still missing"


def test_on_update_is_told_about_changes_and_errors_are_contained(fake_nexus, window, opened):
    seen = []
    modpack.start_guided(window, MODS, "stardewvalley", "key",
                         on_update=lambda s: seen.append((s.position, s.active)))
    modpack._SESSION.skip()
    modpack._SESSION.on_update = MagicMock(side_effect=RuntimeError("ui gone"))
    modpack.stop_guided()  # must not raise
    assert seen == [(1, True), (2, True)]


def test_downloads_dir_falls_back_to_home(monkeypatch, tmp_path):
    monkeypatch.setattr(modpack, "_glib", MagicMock(side_effect=ImportError("no gi")))
    monkeypatch.setattr(modpack.Path, "home", lambda: tmp_path)
    assert modpack.downloads_dir() == tmp_path / "Downloads"


@pytest.mark.parametrize("name,mod_id", [
    ("Other Mod-777-1-0-1700000000.zip", 777),
    ("Unofficial Skyrim Special Edition Patch-266-4-2-5a-1600000000.7z", 266),
    ("SkyUI-12604-5-2SE-1621340383.rar", 12604),
    ("readme.txt", None),
    ("Some-Mod-final.zip", None),
    ("photo-2024-01-01.zip", None),
])
def test_mod_id_from_nexus_filename(name, mod_id):
    assert modpack.nexus_mod_id_from_filename(name) == mod_id


# ── Updates through the browser (issue #146) ────────────────────────────────

@pytest.fixture()
def update_targets(monkeypatch):
    """Installed mods by name; replace_mod calls are recorded."""
    from lsmm.gui.handlers import install
    installed = {"Cool Mod": {}, "Other Mod": {}}
    replaced = []
    monkeypatch.setattr("lsmm.core.installer.load_manifest", lambda slug: installed)
    monkeypatch.setattr(install, "replace_mod",
                        lambda w, e, name, dest, meta: replaced.append((name, meta["file_id"])))
    yield installed, replaced
    handler._UPDATE_TARGETS.clear()


def test_expected_update_replaces_the_installed_mod(fake_nexus, window, monkeypatch, update_targets):
    _installed, replaced = update_targets
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    handler.expect_update("stardewvalley", 1, "Cool Mod")
    handler.do_nxm_import(window, URL.format(mod=1, file=11), "key")
    assert replaced == [("Cool Mod", 11)]
    window.engine.install.assert_not_called()
    assert toasts(window)[-1] == "Updated: Cool Mod"
    # Only once: the next download of that mod installs normally.
    handler.do_nxm_import(window, URL.format(mod=1, file=12), "key")
    assert installed_mod_ids(window) == [1]


def test_expected_update_of_a_removed_mod_installs_normally(fake_nexus, window, monkeypatch, update_targets):
    installed, replaced = update_targets
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    handler.expect_update("stardewvalley", 1, "Gone Mod")
    handler.do_nxm_import(window, URL.format(mod=1, file=11), "key")
    assert replaced == []
    assert installed_mod_ids(window) == [1]


def test_update_guide_opens_one_page_at_a_time(fake_nexus, window, monkeypatch, opened, update_targets):
    _installed, replaced = update_targets
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    mods = [{"mod_id": 1, "file_id": 11, "name": "Cool Mod"},
            {"mod_id": 2, "file_id": 21, "name": "Other Mod"}]
    handler.expect_update("stardewvalley", 1, "Cool Mod")
    handler.expect_update("stardewvalley", 2, "Other Mod")
    modpack.start_guided(window, mods, "stardewvalley", kind="update")
    assert len(opened) == 1 and opened[0].endswith("/mods/1?tab=files&file_id=11&nmm=1")

    handler.do_nxm_import(window, URL.format(mod=1, file=11), "key")
    assert len(opened) == 2 and opened[-1].endswith("/mods/2?tab=files&file_id=21&nmm=1")
    handler.do_nxm_import(window, URL.format(mod=2, file=21), "key")
    assert replaced == [("Cool Mod", 11), ("Other Mod", 21)]
    assert toasts(window)[-1] == "Updates complete — all selected mods are updated"


def test_update_guide_wording_for_skipped_mods(window):
    session = modpack.GuidedSession(window, [], "stardewvalley", kind="update")
    session.skipped = [{"mod_id": 1}]
    assert session.finished_text() == "Updates done — 1 skipped mod(s) not updated"
