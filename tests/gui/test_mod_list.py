"""Mod list redesign (#158): groups, switches, update buttons, filters."""
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gtk
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.gui.widgets import mod_row  # noqa: E402
from lsmm.gui.widgets.mod_row import ModRow  # noqa: E402


def _labels(widget):
    out, stack = [], [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Label):
            out.append(w.get_label())
        elif isinstance(w, Gtk.Button) and w.get_label():
            out.append(w.get_label())
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return out


def _find(widget, cls):
    stack = [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, cls):
            return w
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


@pytest.mark.parametrize("mod,group,subtitle", [
    ({"name": "RED4ext", "kind": "framework"}, "frameworks", "Framework"),
    ({"name": "CET", "kind": "framework", "untracked": True}, "frameworks", "Framework, not tracked by LSMM"),
    ({"name": "x.dll", "kind": "se_plugin"}, "frameworks", "Script extender plugin"),
    ({"name": "old", "kind": "unmanaged"}, "unmanaged", "Not installed by LSMM"),
    ({"name": "A", "nexus": {"version": "v1.21.3", "size_kb": 812}}, "mods", "v1.21.3, 0.8 MB"),
    ({"name": "B", "nexus": {"size_kb": 10}}, "mods", "< 0.1 MB"),
    ({"name": "C"}, "mods", ""),
])
def test_group_and_subtitle(mod, group, subtitle):
    assert mod_row.mod_group(mod) == group
    assert mod_row.mod_subtitle(mod) == subtitle


def test_row_switch_reports_toggle_and_dims_title():
    toggled = []
    row = ModRow({"name": "A", "active": True}, lambda n, a: toggled.append((n, a)))
    sw = _find(row, Gtk.Switch)
    assert sw.get_active()
    sw.set_active(False)
    assert toggled == [("A", False)]
    assert row._title.has_css_class("dim-label")
    row.toggle()
    assert toggled[-1] == ("A", True) and not row._title.has_css_class("dim-label")


def test_row_update_button_and_menu():
    updated, removed = [], []
    mod = {"name": "A", "active": True, "nexus": {"mod_id": 7, "game_domain": "cyberpunk2077"}}
    row = ModRow(mod, lambda n, a: None, update_version="v2.0",
                 on_update=updated.append, on_uninstall=removed.append)
    assert row.has_update
    pill = next(b for b in _iter(row) if isinstance(b, Gtk.Button) and b.get_label() == "Update to 2.0")
    pill.emit("clicked")
    assert updated == ["A"]
    popover = _find(row, Gtk.MenuButton).get_popover()
    assert "Open on Nexus" in _labels(popover) and "Uninstall…" in _labels(popover)
    uninstall = next(b for b in _iter(popover) if isinstance(b, Gtk.Button)
                     and isinstance(b.get_child(), Gtk.Label) and b.get_child().get_label() == "Uninstall…")
    uninstall.emit("clicked")
    assert removed == ["A"]


def test_row_without_update_has_no_update_button():
    row = ModRow({"name": "A", "active": False}, lambda n, a: None)
    assert not row.has_update
    assert not any(lbl.startswith("Update to") for lbl in _labels(row) if lbl)


def _iter(widget):
    stack = [widget]
    while stack:
        w = stack.pop()
        yield w
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()


def test_filter_and_headers(monkeypatch):
    from lsmm.gui.window import ModManagerWindow
    win = MagicMock()
    win._mods_filter = "all"
    win.mods_search.get_text.return_value = ""
    win._group_headers = True
    on = ModRow({"name": "On", "active": True}, lambda n, a: None)
    off = ModRow({"name": "Off", "active": False}, lambda n, a: None)
    upd = ModRow({"name": "Upd", "active": True}, lambda n, a: None, update_version="2", on_update=print)
    fw = ModRow({"name": "FW", "active": True, "kind": "framework"}, lambda n, a: None)
    f = ModManagerWindow._mods_filter_func
    assert all(f(win, r) for r in (on, off, upd, fw))
    win._mods_filter = "on"
    assert f(win, on) and not f(win, off)
    win._mods_filter = "off"
    assert f(win, off) and not f(win, on)
    win._mods_filter = "updates"
    assert f(win, upd) and not f(win, on)

    h = ModManagerWindow._mods_header_func
    h(win, fw, None)
    assert fw.get_header().get_label() == "Frameworks"
    h(win, on, fw)
    assert on.get_header().get_label() == "Mods"
    h(win, off, on)
    assert off.get_header() is None
    win._group_headers = False
    h(win, on, fw)
    assert on.get_header() is None


def test_known_updates_are_dropped_after_the_mod_changed():
    from lsmm.gui.window import ModManagerWindow
    win = MagicMock()
    win._game_slug = "cp"
    row = ("A", "1", "2.0", "cyberpunk2077", 7, 99, "1.0")
    win._known_updates = {"cp": {"A": {"row": row, "new_version": "2.0", "old_version": "1.0"}}}
    win._on_toggle_mod = lambda n, a: None
    r = ModManagerWindow._make_mod_row(win, {"name": "A", "active": True, "nexus": {"version": "1.0"}})
    assert r.has_update
    r = ModManagerWindow._make_mod_row(win, {"name": "A", "active": True, "nexus": {"version": "2.0"}})
    assert not r.has_update and "A" not in win._known_updates["cp"]


def test_row_with_menu_and_update_is_freed():
    import gc
    import weakref
    listbox = Gtk.ListBox()
    mod = {"name": "A", "active": True, "nexus": {"mod_id": 7, "game_domain": "cp"}}
    row = ModRow(mod, lambda n, a: None, update_version="2", on_update=lambda n: None,
                 on_uninstall=lambda n: None)
    listbox.append(row)
    ref = weakref.ref(row)
    listbox.remove(row)
    del row
    gc.collect()
    assert ref() is None


def test_active_framework_has_no_switch_and_no_uninstall():
    toggled = []
    row = ModRow({"name": "RED4ext", "active": True, "kind": "framework"},
                 lambda n, a: toggled.append(n), on_uninstall=lambda n: None)
    assert _find(row, Gtk.Switch) is None
    assert "Always on" in _labels(row)
    assert _find(row, Gtk.MenuButton) is None
    row.toggle()
    assert toggled == []
    off = ModRow({"name": "RED4ext", "active": False, "kind": "framework"}, lambda n, a: None)
    assert _find(off, Gtk.Switch) is not None


def test_disable_selected_uses_one_batch_call(monkeypatch):
    import threading
    from lsmm.gui.handlers import selection
    win = MagicMock()
    win._game_slug = "cp"
    win.engine.set_mods_active.return_value = {}
    monkeypatch.setattr(threading, "Thread", lambda target, daemon: MagicMock(start=target))
    calls = []
    monkeypatch.setattr(selection.GLib, "idle_add", lambda fn, *a: calls.append((fn, a)))
    selection.disable_selected(win, ["A", "B"])
    win.engine.set_mods_active.assert_called_once_with(["A", "B"], False)
    fn, args = calls[-1]
    fn(*args)
    win._toast.assert_called_with("Disabled 2 Mods")
    win._end_selection.assert_called_once()


def test_uninstall_selected_runs_each_once(monkeypatch):
    import threading
    from lsmm.gui.handlers import selection
    win = MagicMock()
    win._game_slug = "cp"
    win.engine.uninstall.side_effect = [None, RuntimeError("busy")]
    monkeypatch.setattr(threading, "Thread", lambda target, daemon: MagicMock(start=target))
    calls = []
    monkeypatch.setattr(selection.GLib, "idle_add", lambda fn, *a: calls.append((fn, a)))
    monkeypatch.setattr(selection.ACTIVITY, "add", lambda *a, **k: None)
    selection.uninstall_selected(win, ["A", "B"])
    assert win.engine.uninstall.call_count == 2
    fn, args = calls[-1]
    fn(*args)
    msg = win._toast.call_args[0][0]
    assert msg.startswith("Uninstalled 1 Mod, failed: B (busy)")


# ── Release / install dates ─────────────────────────────────────────────────

def test_subtitle_shows_release_or_install_date():
    from lsmm.core.mod_age import format_date
    ts = 1_600_000_000
    mod = {"name": "A", "nexus": {"version": "1.0", "uploaded_timestamp": ts}}
    assert mod_row.mod_subtitle(mod) == f"v1.0, released {format_date(ts)}"
    assert mod_row.mod_subtitle({"name": "B", "installed_at": ts}) == f"installed {format_date(ts)}"
    assert mod_row.mod_subtitle({"name": "FW", "kind": "framework", "installed_at": ts}) == \
        f"Framework, installed {format_date(ts)}"


def test_old_badge_and_old_filter():
    import time
    from lsmm.gui.window import ModManagerWindow
    old_ts = int(time.time()) - 3 * 365 * 86400
    old = ModRow({"name": "Old", "active": True, "nexus": {"uploaded_timestamp": old_ts}}, lambda n, a: None)
    new = ModRow({"name": "New", "active": True, "installed_at": int(time.time())}, lambda n, a: None)
    gone = ModRow({"name": "Loose", "active": True, "kind": "unmanaged", "installed_at": old_ts},
                  lambda n, a: None)
    assert old.is_old and "Old" in _labels(old)
    assert not new.is_old and "Old" not in _labels(new)
    assert not gone.is_old
    win = MagicMock()
    win._mods_filter = "old"
    win.mods_search.get_text.return_value = ""
    f = ModManagerWindow._mods_filter_func
    assert f(win, old) and not f(win, new) and not f(win, gone)


def test_sort_key_by_name_and_date():
    from lsmm.gui import window as w
    win = MagicMock()
    mods = [{"name": "b", "installed_at": 300}, {"name": "a", "installed_at": 200},
            {"name": "c", "nexus": {"uploaded_timestamp": 100}}]
    for mode, expected in ((w.SORT_NAME, ["a", "b", "c"]), (w.SORT_OLDEST, ["c", "a", "b"]),
                           (w.SORT_NEWEST, ["b", "a", "c"])):
        win._mods_sort = mode
        got = sorted(mods, key=lambda m: w.ModManagerWindow._mod_sort_key(win, m))
        assert [m["name"] for m in got] == expected


@pytest.mark.parametrize("enable", [True, False])
def test_toggle_updates_filter_counts_and_rows(enable):
    from lsmm.gui.window import ModManagerWindow
    win = MagicMock()
    win._game_slug = "cp"
    win._known_updates = {}
    win._row_conflicts = {}
    win._mods_filter = "all"
    win.mods_search.get_text.return_value = ""
    win._filter_buttons = {m: Gtk.ToggleButton() for m in ("all", "on", "off", "updates", "old", "problems")}
    win._update_filter_counts = lambda mods: ModManagerWindow._update_filter_counts(win, mods)
    win.mods_list = Gtk.ListBox()
    row = ModRow({"name": "A", "active": not enable}, lambda n, a: None)
    win.mods_list.append(row)
    win.mods_list.append(ModRow({"name": "B", "active": True}, lambda n, a: None))
    mods = [{"name": "A", "active": enable}, {"name": "B", "active": True}]
    win.engine.list_mods.return_value = mods

    ModManagerWindow._after_mod_toggled(win, "other-game")
    assert row.is_active is not enable
    win._update_active_set_label.assert_not_called()

    ModManagerWindow._after_mod_toggled(win, "cp")
    assert win._filter_buttons["all"].get_label() == "All 2"
    assert win._filter_buttons["on"].get_label() == ("On 2" if enable else "On 1")
    assert win._filter_buttons["off"].get_label() == ("Off 0" if enable else "Off 1")
    assert row.is_active is enable
    win._mods_filter = "off"
    assert ModManagerWindow._mods_filter_func(win, row) is not enable
    win._update_active_set_label.assert_called_once_with(mods)


def test_toggle_schedules_the_count_update(monkeypatch):
    from lsmm.gui import window
    win = MagicMock()
    win._game_slug = "cp"
    win.engine.has_load_order = False
    calls = []
    monkeypatch.setattr(window.GLib, "idle_add", lambda f, *a: calls.append((f, a)))
    monkeypatch.setattr(window.threading, "Thread",
                        lambda target, **_k: MagicMock(start=target))
    window.ModManagerWindow._on_toggle_mod(win, "A", True)
    win.engine.enable_mod.assert_called_once_with("A")
    assert calls == [(win._after_mod_toggled, ("cp",))]


def test_failed_toggle_is_reported_and_the_list_resynced(monkeypatch):
    from lsmm.core.installer import ConflictError
    from lsmm.gui import window
    win = MagicMock()
    win._game_slug = "cp"
    win.engine.has_load_order = False
    win.engine.enable_mod.side_effect = ConflictError([("a.archive", "Other"), ("b.archive", "Other")])
    calls, reports = [], []
    monkeypatch.setattr(window.GLib, "idle_add", lambda f, *a: calls.append((f, a)))
    monkeypatch.setattr(window.threading, "Thread", lambda target, **_k: MagicMock(start=target))
    monkeypatch.setattr(window, "report_failure", lambda *a: reports.append(a))
    window.ModManagerWindow._on_toggle_mod(win, "A", True)
    assert calls == [(win._after_mod_toggled, ("cp",))]
    (_win, action, name, _exc, message), = reports
    assert (action, name) == ("Enable", "A")
    assert message == "Could not enable A: 2 file(s) belong to Other"


def test_set_active_silently_moves_the_switch_without_a_toggle():
    toggled = []
    row = ModRow({"name": "A", "active": False}, lambda n, a: toggled.append((n, a)))
    sw = _find(row, Gtk.Switch)
    sw.set_active(True)
    toggled.clear()
    row.set_active_silently(False)
    assert not sw.get_active() and not row.is_active
    assert row._title.has_css_class("dim-label")
    assert toggled == []
    sw.set_active(True)
    assert toggled == [("A", True)]
