"""Activity tab, "Details" dialog and the update flow (issues #73, #74)."""
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk  # noqa: F401
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core.activity import ACTIVITY, ERROR, OK, WARNING  # noqa: E402
from lsmm.gui.dialogs import details  # noqa: E402
from lsmm.gui.handlers import install as install_handler  # noqa: E402
from lsmm.gui.handlers import updates  # noqa: E402
from lsmm.gui.widgets import activity_panel  # noqa: E402


def _rows(win):
    rows, child = [], win._activity_list.get_first_child()
    while child is not None:
        rows.append(child)
        child = child.get_next_sibling()
    return rows


def _failure(action="Install", target="Broken.7z"):
    try:
        raise RuntimeError("corrupt archive")
    except RuntimeError as e:
        return ACTIVITY.add(action, target, ERROR, exc=e, game="skyrimse")


@pytest.fixture()
def panel_win():
    win = MagicMock()
    activity_panel.build_activity_tab(win)
    yield win
    ACTIVITY.unsubscribe(win._activity_listener)


def test_panel_lists_entries_newest_first_and_clears(panel_win):
    assert _rows(panel_win) == []
    assert panel_win._activity_empty.get_visible()
    ACTIVITY.add("Install", "A.zip", OK)
    ACTIVITY.add("Uninstall", "B", WARNING, "nothing to do")
    _failure()
    activity_panel.refresh_activity(panel_win)
    rows = _rows(panel_win)
    assert [r.get_title() for r in rows] == ["Install: Broken.7z", "Uninstall: B", "Install: A.zip"]
    assert rows[0].has_css_class("error")
    assert not panel_win._activity_empty.get_visible()

    ACTIVITY.clear()
    activity_panel.refresh_activity(panel_win)
    assert _rows(panel_win) == [] and panel_win._activity_empty.get_visible()


def test_new_entry_schedules_refresh(panel_win, monkeypatch):
    calls = []
    monkeypatch.setattr(activity_panel.GLib, "idle_add", lambda fn, *a: calls.append((fn, a)))
    ACTIVITY.add("Install", "A.zip")
    assert calls == [(activity_panel.refresh_activity, (panel_win,))]


def test_titles_with_markup_characters_are_escaped(panel_win):
    ACTIVITY.add("Install", "Tom & Jerry <HD>.zip")
    activity_panel.refresh_activity(panel_win)
    assert _rows(panel_win)[0].get_title() == "Install: Tom &amp; Jerry &lt;HD&gt;.zip"


def test_details_dialog_shows_traceback_and_copies(monkeypatch):
    entry = _failure()
    copied = []
    monkeypatch.setattr(details, "copy_to_clipboard", copied.append)
    window = Gtk.Window()
    window._toast = MagicMock()
    dialog = details.show_details_dialog(window, entry)
    assert dialog.get_heading() == "Install failed: Broken.7z"
    assert dialog.get_body() == "corrupt archive"
    view = dialog._details_expander.get_child().get_child()
    buf = view.get_buffer()
    text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
    assert "RuntimeError: corrupt archive" in text
    dialog.emit("response", "copy")
    assert copied and copied[0].startswith(entry.summary())
    window._toast.assert_called_once_with("Error details copied")
    dialog.close()


# ── update flow ──────────────────────────────────────────────────────────────

class SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


@pytest.fixture()
def update_env(monkeypatch, tmp_path):
    from lsmm.core import nexus
    monkeypatch.setattr(updates.threading, "Thread", SyncThread)
    monkeypatch.setattr(updates.GLib, "idle_add", lambda fn, *a: fn(*a))
    monkeypatch.setattr(install_handler, "_glib", lambda: updates.GLib)
    monkeypatch.setattr(updates, "ARCHIVES_DIR", tmp_path)
    monkeypatch.setattr(updates, "get_nexus_api_key", lambda: "key")
    monkeypatch.setattr(nexus, "get_download_link", lambda nxm, key: "https://cdn/x.zip")
    monkeypatch.setattr(nexus, "nxm_archive_filename", lambda url, nxm: f"mod-{nxm['file_id']}.zip")
    monkeypatch.setattr(nexus, "download_file", lambda url, dest, on_progress=None, **_k: None)
    monkeypatch.setattr("lsmm.core.installer.ensure_archive_suffix", lambda p: p)
    monkeypatch.setattr(nexus, "is_premium", lambda key: True)
    replaced = []
    monkeypatch.setattr(install_handler, "replace_mod",
                        lambda w, e, name, dest, meta: replaced.append((name, dest.name, meta)))
    win = MagicMock()
    win._game_slug = "skyrimse"
    return win, replaced


def _update(name, new_ver, file_id):
    return (name, "1", new_ver, "skyrimspecialedition", 42, file_id, "1.0")


def test_update_replaces_mod_under_its_own_name(update_env):
    win, replaced = update_env
    updates.update_all_async(win, [_update("Cool Mod", "2.0", 99)])
    assert replaced == [("Cool Mod", "mod-99.zip", {
        "game_domain": "skyrimspecialedition", "mod_id": 42, "file_id": 99, "version": "2.0"})]
    assert win._toast.call_args.args[0] == "All mods updated"
    assert ACTIVITY.entries()[0].message == "Updated to 2.0"


def test_failed_update_is_reported_not_called_success(update_env, monkeypatch):
    win, replaced = update_env

    def flaky(w, e, name, dest, meta):
        if name == "Bad":
            raise RuntimeError("disk full")
        replaced.append(name)

    monkeypatch.setattr(install_handler, "replace_mod", flaky)
    updates.update_all_async(win, [_update("Good", "2", 2), _update("Bad", "3", 3)])
    assert replaced == ["Good"]
    assert win._toast.call_args.args[0] == "Updated 1/2 — 1 failed"
    entry = win._toast_details.call_args.args[1]
    assert (entry.action, entry.target, entry.status) == ("Update", "Bad", ERROR)


def test_cancel_stops_update_all_and_skips_the_rest(update_env, monkeypatch, tmp_path):
    from lsmm.core import cancel, nexus
    win, replaced = update_env

    def download_file(url, dest, on_progress=None, cancel=None, **_k):
        if replaced:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"partial")
            cancel.cancel()  # Cancel pressed while B downloads
            dest.unlink()
            cancel.check()

    monkeypatch.setattr(nexus, "download_file", download_file)
    updates.update_all_async(win, [_update("A", "2", 2), _update("B", "3", 3), _update("C", "4", 4)])
    assert [r[0] for r in replaced] == ["A"]
    assert win._toast.call_args.args[0] == "Update cancelled — 1 mod updated"
    win._toast_details.assert_not_called()
    entry = ACTIVITY.entries()[0]
    assert (entry.action, entry.target, entry.status) == ("Update", "B", WARNING)
    assert entry.message == "Cancelled (2 mods not updated)"
    assert not cancel.active()
    assert not list(tmp_path.rglob("mod-3.zip"))


def test_update_summary_wording():
    assert updates.update_summary(0, 0) == "Nothing updated"
    assert updates.update_summary(3, 0) == "All mods updated"
    assert updates.update_summary(1, 2) == "Updated 1/3 — 2 failed"


def test_update_status_counts_progress(update_env):
    win, _replaced = update_env
    updates.update_all_async(win, [_update("A", "2", 2), _update("B", "3", 3)])
    texts = [c.args[0] for c in win.status_label.set_text.call_args_list]
    assert "Updating 1/2: A…" in texts and "Updating 2/2: B…" in texts


# ── issue #146: free accounts, one Nexus page at a time ─────────────────────

@pytest.fixture()
def guide_calls(monkeypatch):
    from lsmm.gui.dialogs import modpack_guide
    from lsmm.gui.handlers import nxm
    calls = []
    monkeypatch.setattr(modpack_guide, "start",
                        lambda win, mods, domain, key, kind="modpack": calls.append((mods, kind)))
    opened = []
    monkeypatch.setattr("lsmm.core.desktop.open_uri", lambda uri: opened.append(uri) or True)
    yield calls, opened
    nxm._UPDATE_TARGETS.clear()


def test_free_account_uses_step_by_step_instead_of_many_tabs(update_env, monkeypatch, guide_calls):
    from lsmm.core import nexus
    from lsmm.gui.handlers import nxm
    win, replaced = update_env
    calls, opened = guide_calls
    monkeypatch.setattr(nexus, "is_premium", lambda key: False)
    link = MagicMock()
    monkeypatch.setattr(nexus, "get_download_link", link)

    rows = [_update(f"Mod {i}", "2", 100 + i) for i in range(20)]
    rows = [(r[0], r[1], r[2], r[3], i + 1, r[5], r[6]) for i, r in enumerate(rows)]
    updates.update_all_async(win, rows)

    link.assert_not_called()  # no 403 round trip per mod
    assert replaced == [] and opened == []
    assert len(calls) == 1
    mods, kind = calls[0]
    assert kind == "update" and len(mods) == 20
    assert mods[0] == {"game_domain": "skyrimspecialedition", "mod_id": 1,
                       "file_id": 100, "name": "Mod 0"}
    assert nxm._UPDATE_TARGETS[("skyrimspecialedition", 1)] == "Mod 0"


def test_403_falls_back_to_step_by_step(update_env, monkeypatch, guide_calls):
    from lsmm.core import nexus
    win, replaced = update_env
    calls, opened = guide_calls
    monkeypatch.setattr(nexus, "is_premium", MagicMock(side_effect=RuntimeError("offline")))
    monkeypatch.setattr(nexus, "get_download_link",
                        MagicMock(side_effect=RuntimeError("Nexus API 403: premium only")))
    updates.update_all_async(win, [_update("A", "2", 2)])
    assert opened == [] and len(calls) == 1
    assert calls[0][0][0]["name"] == "A"


def test_browser_update_mods_one_entry_per_nexus_mod():
    rows = [("A", "1", "2", "dom", 5, 50, ""), ("A copy", "1", "2", "dom", 5, 50, ""),
            ("B", "1", "2", "dom", 6, 60, "")]
    assert [m["name"] for m in updates.browser_update_mods(rows)] == ["A", "B"]


# ── issue #146: the dialog updates exactly the ticked rows ──────────────────

def test_update_dialog_updates_only_ticked_rows(monkeypatch):
    from lsmm.gui.dialogs import update_results
    monkeypatch.setattr("lsmm.core.config.get_nexus_api_key", lambda: "key")
    chosen = []
    monkeypatch.setattr(updates, "update_all_async", lambda win, rows: chosen.append(rows))

    window = Gtk.Window()
    rows = [_update("A", "2", 2), _update("B", "3", 3), _update("C", "4", 4)]
    dialog = update_results.show_update_results(window, rows, [])
    assert dialog.get_title() == "Updates available: 3"
    button, checks = dialog.update_all_btn, dialog.update_checks
    assert button.get_label() == "Update 3 Mods"

    checks[1].set_active(False)
    assert button.get_label() == "Update 2 Mods"
    checks[0].set_active(False)
    checks[2].set_active(False)
    assert not button.get_sensitive()
    checks[2].set_active(True)
    assert button.get_label() == "Update 1 Mod"

    button.emit("clicked")
    assert [r[0] for r in chosen[0]] == ["C"]


def test_update_window_is_big_and_resizable(monkeypatch):
    from lsmm.gui.dialogs import update_results
    monkeypatch.setattr("lsmm.core.config.get_nexus_api_key", lambda: "key")
    rows = [_update(f"Mod {i}", "2", i) for i in range(44)]
    dialog = update_results.show_update_results(Gtk.Window(), rows, [])
    width, height = dialog.get_default_size()
    assert width >= 480 and height >= 360
    assert dialog.get_resizable()
    dialog.close()


# ── regression: idle callbacks must run once (tabs opened endlessly) ───────

def _pump(rounds=50):
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    for _ in range(rounds):
        ctx.iteration(False)


def test_free_account_guide_starts_exactly_once_on_real_main_loop(monkeypatch):
    from gi.repository import GLib
    from lsmm.core import nexus
    from lsmm.gui.dialogs import modpack_guide
    from lsmm.gui.handlers import nxm
    monkeypatch.setattr(updates.threading, "Thread", SyncThread)
    monkeypatch.setattr(updates.GLib, "idle_add", GLib.idle_add)
    monkeypatch.setattr(updates, "get_nexus_api_key", lambda: "key")
    monkeypatch.setattr(nexus, "is_premium", lambda key: False)
    starts = []

    def fake_start(win, mods, domain, key, kind="modpack"):
        starts.append(kind)
        return object()  # truthy, like the real session

    monkeypatch.setattr(modpack_guide, "start", fake_start)
    win = MagicMock()
    win._game_slug = "skyrimse"
    updates.update_all_async(win, [_update("A", "2", 2)])
    _pump()
    assert starts == ["update"]
    nxm._UPDATE_TARGETS.clear()


def test_update_results_window_opens_exactly_once_on_real_main_loop(monkeypatch):
    from gi.repository import GLib
    from lsmm.core import nexus
    from lsmm.gui.dialogs import update_results
    monkeypatch.setattr(updates.threading, "Thread", SyncThread)
    monkeypatch.setattr(updates.GLib, "idle_add", GLib.idle_add)
    monkeypatch.setattr("lsmm.core.installer.load_manifest", lambda slug: {
        "A": {"nexus": {"game_domain": "dom", "mod_id": 1, "file_id": 1}}})
    monkeypatch.setattr(nexus, "check_update",
                        lambda *a, **k: {"file_id": 2, "version": "2.0"})
    shown = []

    def fake_show(win, ups, errs):
        shown.append(len(ups))
        return object()  # truthy, like the real window

    monkeypatch.setattr(update_results, "show_update_results", fake_show)
    win = MagicMock()
    win._game_slug = "skyrimse"
    updates.do_check_updates(win, "key")
    _pump()
    assert shown == [1]


# ── Check Updates shows x/N progress ───────────────────────────────────────

def _check_env(monkeypatch, manifest, check):
    from lsmm.core import nexus
    monkeypatch.setattr(updates.threading, "Thread", SyncThread)
    monkeypatch.setattr(updates.GLib, "idle_add", lambda fn, *a: fn(*a))
    monkeypatch.setattr("lsmm.core.installer.load_manifest", lambda slug: manifest)
    monkeypatch.setattr(nexus, "check_update", check)
    shown = []
    monkeypatch.setattr("lsmm.gui.dialogs.update_results.show_update_results",
                        lambda win, ups, errs: shown.append((ups, errs)))
    win = MagicMock()
    win._game_slug = "skyrimse"
    return win, shown


def test_check_updates_shows_progress_and_asks_each_mod_once(monkeypatch):
    manifest = {
        "A": {"nexus": {"game_domain": "dom", "mod_id": 1, "file_id": 10}},
        "No Nexus": {},
        "B": {"nexus": {"game_domain": "dom", "mod_id": 2, "file_id": 20}},
        "No file": {"nexus": {"game_domain": "dom", "mod_id": 3}},
    }
    calls = []

    def check(domain, mod_id, file_id, key, current_version="", installed_info=None):
        calls.append(mod_id)
        return {"file_id": file_id + 1, "version": "2"} if mod_id == 2 else None

    win, shown = _check_env(monkeypatch, manifest, check)
    updates.do_check_updates(win, "key")
    texts = [c.args[0] for c in win.status_label.set_text.call_args_list]
    assert "Checking for updates 1/2: A…" in texts
    assert "Checking for updates 2/2: B…" in texts
    assert texts[-1] == "Ready"
    assert calls == [1, 2]
    fractions = [c.args[0] for c in win._progress_set.call_args_list]
    assert fractions == [0.0, 0.5]
    win._progress_done.assert_called()
    assert [u[0] for u in shown[0][0]] == ["B"]


def test_second_click_while_checking_is_ignored(monkeypatch):
    manifest = {"A": {"nexus": {"game_domain": "dom", "mod_id": 1, "file_id": 10}}}
    win, shown = _check_env(monkeypatch, manifest, lambda *a, **k: None)
    started = []

    class Deferred:
        def __init__(self, target=None, daemon=None):
            self.target = target

        def start(self):
            started.append(self.target)

    monkeypatch.setattr(updates.threading, "Thread", Deferred)
    updates.do_check_updates(win, "key")
    updates.do_check_updates(win, "key")
    assert len(started) == 1
    win._toast.assert_called_with("Update check is already running")
    started[0]()  # finishes and releases the lock
    updates.do_check_updates(win, "key")
    assert len(started) == 2
    started[1]()


# ── Release dates come with the update check, never on their own ──────────

def test_check_updates_saves_release_dates_without_extra_requests(monkeypatch):
    from lsmm.core import nexus
    manifest = {
        "A": {"nexus": {"game_domain": "dom", "mod_id": 1, "file_id": 10}},
        "B": {"nexus": {"game_domain": "dom", "mod_id": 2, "file_id": 20}},
    }
    requests = []

    def fake_request(url, **kwargs):
        requests.append(url)
        import json
        mod_id = int(url.split("/mods/")[1].split("/")[0])
        return json.dumps({"files": [{"file_id": mod_id * 10, "name": "M", "category_name": "MAIN",
                                      "uploaded_timestamp": 1000 + mod_id}]}).encode()

    monkeypatch.setattr(updates.threading, "Thread", SyncThread)
    monkeypatch.setattr(updates.GLib, "idle_add", lambda fn, *a: fn(*a))
    monkeypatch.setattr("lsmm.core.installer.load_manifest", lambda slug: manifest)
    monkeypatch.setattr(nexus.net, "request", fake_request)
    monkeypatch.setattr("lsmm.gui.dialogs.update_results.show_update_results", lambda *a: None)
    saved = []
    monkeypatch.setattr("lsmm.core.installer.set_uploaded_timestamps",
                        lambda slug, stamps: saved.append((slug, stamps)) or len(stamps))
    win = MagicMock()
    win._game_slug = "skyrimse"
    updates.do_check_updates(win, "key")
    assert len(requests) == 2  # one files.json per mod, nothing else
    assert saved == [("skyrimse", {"A": 1001, "B": 1002})]
    win._refresh_mods.assert_called()


def test_update_install_keeps_release_date(monkeypatch, update_env):
    win, replaced = update_env
    row = ("Cool Mod", "1", "2.0", "skyrimspecialedition", 42, 99, "1.0", 1_700_000_000)
    updates.update_all_async(win, [row])
    _pump()
    assert replaced[0][2]["uploaded_timestamp"] == 1_700_000_000
