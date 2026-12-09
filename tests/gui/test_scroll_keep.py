"""Refreshing the mod list keeps the scroll position and a nearby selection."""
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import config  # noqa: E402


def pump(rounds: int = 60) -> None:
    ctx = GLib.MainContext.default()
    for _ in range(rounds):
        ctx.iteration(False)


@pytest.fixture()
def win(app, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [])
    from lsmm.gui.window import ModManagerWindow
    monkeypatch.setattr(ModManagerWindow, "_check_for_update", lambda self: None)
    w = ModManagerWindow(app)
    w.set_default_size(900, 600)
    w.present()
    pump()
    mods = [{"name": f"Mod {i:03d}", "active": True, "kind": "mod"} for i in range(120)]
    engine = MagicMock()
    engine.list_mods.side_effect = lambda: [dict(m) for m in mods]
    engine.mod_conflicts.return_value = {}
    engine.has_load_order = False
    w.engine = engine
    w._game_slug = "test"
    w._refresh_mods()
    pump()
    w.test_mods = mods
    yield w
    w.engine = None
    w._game_slug = None
    w.destroy()
    pump()


def _adj(w):
    return w.mods_list.get_ancestor(Gtk.ScrolledWindow).get_vadjustment()


def _rows(w):
    return list(w._iter_mod_rows())


def test_removing_a_mod_keeps_scroll_and_selects_neighbour(win):
    adj = _adj(win)
    assert adj.get_upper() > adj.get_page_size() * 2
    target = adj.get_upper() / 2
    adj.set_value(target)
    pump()
    row = next(r for r in _rows(win) if r.mod_name == "Mod 060")
    win.mods_list.select_row(row)
    row.grab_focus()  # as after clicking the row's Uninstall button
    pump()
    before = adj.get_value()
    assert before > 1000

    del win.test_mods[60]
    win._refresh_mods()
    pump()

    assert abs(_adj(win).get_value() - before) < 100
    selected = win.mods_list.get_selected_row()
    assert selected is not None and selected.mod_name == "Mod 061"


def test_refresh_keeps_selected_mod_when_it_still_exists(win):
    adj = _adj(win)
    adj.set_value(adj.get_upper() / 3)
    pump()
    value = adj.get_value()
    row = next(r for r in _rows(win) if r.mod_name == "Mod 040")
    win.mods_list.select_row(row)

    win._refresh_mods()
    pump()

    assert abs(_adj(win).get_value() - value) < 1
    assert win.mods_list.get_selected_row().mod_name == "Mod 040"


def test_removing_last_mod_selects_previous(win):
    rows = _rows(win)
    win.mods_list.select_row(rows[-1])
    win.test_mods.pop()
    win._refresh_mods()
    pump()
    assert win.mods_list.get_selected_row().mod_name == "Mod 118"


def test_switching_game_starts_at_top(win):
    adj = _adj(win)
    adj.set_value(adj.get_upper() / 2)
    pump()
    win._game_slug = "other"
    win._refresh_mods()
    pump()
    assert _adj(win).get_value() == 0
    assert win.mods_list.get_selected_row() is None


def test_load_order_step_keeps_scroll_and_moved_plugin(app):
    from types import SimpleNamespace
    from lsmm.gui.handlers import load_order

    window = Gtk.Window(application=app)
    window.set_default_size(400, 500)
    scrolled = Gtk.ScrolledWindow()
    plugins = Gtk.ListBox()
    plugins.set_selection_mode(Gtk.SelectionMode.BROWSE)
    scrolled.set_child(plugins)
    window.set_child(scrolled)
    win = SimpleNamespace(plugins_list=plugins, _game_slug="test")
    load_order._rebuild(win, [f"P{i:03d}.esp" for i in range(150)])
    window.present()
    pump()

    adj = scrolled.get_vadjustment()
    adj.set_value(adj.get_upper() / 2)
    pump()
    value = adj.get_value()
    row = next(r for r in load_order_rows(plugins) if r.plugin_name == "P075.esp")
    plugins.select_row(row)
    row.grab_focus()
    pump()
    value = adj.get_value()
    assert value > 1000

    load_order.step_plugin(win, "P075.esp", -1)
    pump()

    assert abs(adj.get_value() - value) < 100
    assert plugins.get_selected_row().plugin_name == "P075.esp"
    assert load_order._get_order(win)[74] == "P075.esp"
    window.destroy()
    pump()


def load_order_rows(listbox):
    row = listbox.get_first_child()
    while row is not None:
        yield row
        row = row.get_next_sibling()
