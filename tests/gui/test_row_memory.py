"""Rebuilt mod and load order lists must free their old rows (memory leak)."""
import gc
import weakref

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gtk
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.gui.widgets.mod_row import ModRow  # noqa: E402
from lsmm.gui.widgets.plugin_row import PluginRow  # noqa: E402


def _freed_after_removal(make_row) -> bool:
    listbox = Gtk.ListBox()
    row = make_row()
    listbox.append(row)
    ref = weakref.ref(row)
    listbox.remove(row)
    del row
    gc.collect()
    return ref() is None


def test_removed_mod_row_is_freed():
    toggled = []
    mod = {"name": "A", "active": False, "kind": "mod",
           "nexus": {"mod_id": 1, "game_domain": "cyberpunk2077"}}
    assert _freed_after_removal(lambda: ModRow(mod, lambda n, a: toggled.append((n, a))))


def test_mod_row_toggle_still_reports_its_mod():
    toggled = []
    row = ModRow({"name": "A", "active": False, "kind": "mod"}, lambda n, a: toggled.append((n, a)))
    row.toggle()
    assert toggled == [("A", True)]


def test_removed_plugin_row_is_freed():
    assert _freed_after_removal(
        lambda: PluginRow("A.esp", 0, on_move=lambda a, b: None, on_step=lambda n, d: None)
    )


def test_plugin_row_drop_moves_through_module_handler():
    from lsmm.gui.widgets import plugin_row
    moves = []
    row = PluginRow("B.esp", 1, on_move=lambda a, b: moves.append((a, b)))
    box = row.get_child()
    target = next(c for c in _controllers(box) if isinstance(c, Gtk.DropTarget))
    assert plugin_row._on_drag_drop(target, "A.esp", 0, 0) is True
    assert moves == [("A.esp", "B.esp")]


def _controllers(widget):
    model = widget.observe_controllers()
    return [model.get_item(i) for i in range(model.get_n_items())]
