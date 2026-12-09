"""Mods tab "Enable All" / "Disable All" buttons."""
from types import SimpleNamespace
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

from lsmm.gui.handlers import bulk_toggle  # noqa: E402


class SyncThread:
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


@pytest.fixture()
def win(monkeypatch):
    monkeypatch.setattr(bulk_toggle.threading, "Thread", SyncThread)
    monkeypatch.setattr(bulk_toggle.GLib, "idle_add", lambda fn, *a: fn(*a))
    w = MagicMock()
    w._bulk_toggle_running = False
    w._game_slug = "valheim"
    w.mods_search = Gtk.SearchEntry()
    w.engine = SimpleNamespace(
        has_activation_toggle=True, has_load_order=False,
        bulk_toggle_skip_kinds=frozenset({"framework"}), framework_name="BepInEx",
        list_mods=lambda: [
            {"name": "BepInEx", "active": True, "kind": "framework"},
            {"name": "A", "active": True, "kind": "mod"},
            {"name": "B", "active": True, "kind": "mod"},
        ],
        set_mods_active=MagicMock(return_value={}),
    )
    bulk_toggle.build_bulk_toggle_buttons(w)
    return w


def test_buttons_live_in_the_more_menu(win):
    # Visual audit 2026-12-09: no permanent row above the list for bulk actions
    popover = win.bulk_menu_btn.get_popover()
    box = popover.get_child()
    assert box.get_first_child() is win.enable_all_btn
    assert box.get_last_child() is win.disable_all_btn


def test_buttons_follow_engine_capability(win):
    bulk_toggle.update_bulk_toggle_sensitivity(win)
    assert win.enable_all_btn.get_sensitive() and win.disable_all_btn.get_sensitive()
    assert win.bulk_menu_btn.get_sensitive()
    win.engine.has_activation_toggle = False
    bulk_toggle.update_bulk_toggle_sensitivity(win)
    assert not win.disable_all_btn.get_sensitive()
    assert not win.bulk_menu_btn.get_sensitive()
    win.engine = None
    bulk_toggle.update_bulk_toggle_sensitivity(win)
    assert not win.enable_all_btn.get_sensitive()


def test_disable_all_skips_framework_and_refreshes(win):
    bulk_toggle.on_set_all(win, False)
    args, kwargs = win.engine.set_mods_active.call_args
    assert args == (["A", "B"], False) and callable(kwargs["on_progress"])
    win._refresh_mods.assert_called_once()
    win._progress_done.assert_called_once()
    assert win.disable_all_btn.get_label() == "Disable All"
    assert win._toast.call_args_list[-1].args[0] == "✓ 2 mods disabled"
    assert win._bulk_toggle_running is False
    assert win.disable_all_btn.get_sensitive()


def test_disable_all_respects_search(win):
    win.mods_search.set_text("b")
    bulk_toggle.on_set_all(win, False)
    assert win.engine.set_mods_active.call_args.args == (["B"], False)


def test_failures_are_reported(win):
    win.engine.set_mods_active.return_value = {"B": OSError("busy")}
    bulk_toggle.on_set_all(win, False)
    assert win._toast.call_args_list[-1].args[0] == "⚠ 1 disabled, 1 failed: B (busy)"


def test_progress_shows_on_the_button(win):
    labels = []

    def fake_batch(names, active, on_progress=None):
        for i in range(1, len(names) + 1):
            on_progress(i, len(names))
            labels.append(win.enable_all_btn.get_label())
        return {}

    win.engine.list_mods = lambda: [{"name": n, "active": False, "kind": "mod"} for n in "ABC"]
    win.engine.set_mods_active = fake_batch
    bulk_toggle.on_set_all(win, True)
    assert labels == ["Enabling 1/3…", "Enabling 2/3…", "Finishing…"]
    assert [c.args[0] for c in win._progress_set.call_args_list] == [1 / 3, 2 / 3, 1.0]
    assert win.enable_all_btn.get_label() == "Enable All"
