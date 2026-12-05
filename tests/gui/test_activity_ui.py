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
    monkeypatch.setattr(nexus, "download_file", lambda url, dest, on_progress=None: None)
    monkeypatch.setattr("lsmm.core.installer.ensure_archive_suffix", lambda p: p)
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


def test_update_summary_wording():
    assert updates.update_summary(0, 0) == "Nothing updated"
    assert updates.update_summary(3, 0) == "All mods updated"
    assert updates.update_summary(1, 2) == "Updated 1/3 — 2 failed"
