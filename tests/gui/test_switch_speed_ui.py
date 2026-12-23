"""Game switch reads the mod list once, in the background (slow switching fix)."""
import threading
import time
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import config  # noqa: E402


def pump_until(cond, timeout=5.0) -> None:
    ctx = GLib.MainContext.default()
    end = time.time() + timeout
    while time.time() < end:
        # Several rounds per tick: redraws outrank idle callbacks and would
        # otherwise starve them on a slow software renderer.
        for _ in range(50):
            if not ctx.iteration(False):
                break
        if cond():
            return
        time.sleep(0.005)
    raise AssertionError("condition not met in time")


def pump(rounds: int = 30) -> None:
    ctx = GLib.MainContext.default()
    for _ in range(rounds):
        ctx.iteration(False)


@pytest.fixture()
def main_window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [])
    monkeypatch.setattr("lsmm.core.installer.load_manifest", lambda slug: {})
    from lsmm.gui.window import ModManagerWindow
    monkeypatch.setattr(ModManagerWindow, "_check_for_update", lambda self: None)
    win = ModManagerWindow(app)
    win.present()
    pump(60)
    yield win
    win.engine = None
    win._game_slug = None
    win.destroy()
    pump()


def _engine(*names):
    engine = MagicMock()
    engine.list_mods.side_effect = lambda: [{"name": n, "active": True} for n in names]
    engine.mod_conflicts.return_value = {}
    return engine


def _row_names(win):
    return sorted(r.mod_name for r in win._iter_mod_rows())


def test_async_refresh_reads_the_mods_once_and_feeds_the_header(main_window):
    win = main_window
    win.engine = _engine("A", "B")
    win._game_slug = "g"
    got = []
    win._refresh_mods_async(then=got.append)
    assert _row_names(win) == []
    assert win.mods_content_stack.get_visible_child_name() == "loading"
    pump_until(lambda: got)
    assert _row_names(win) == ["A", "B"]
    assert win.mods_content_stack.get_visible_child_name() == "list"
    assert [m["name"] for m in got[0]] == ["A", "B"]
    assert win.engine.list_mods.call_count == 1  # rows and header counts share one read


def test_late_result_of_the_previous_game_is_dropped(main_window):
    win = main_window
    release = threading.Event()
    slow = _engine("Old")
    slow.list_mods.side_effect = lambda: release.wait(5) and [{"name": "Old", "active": True}]
    win.engine, win._game_slug = slow, "first"
    win._refresh_mods_async()

    done = []
    win.engine, win._game_slug = _engine("New"), "second"
    win._refresh_mods_async(then=done.append)
    pump_until(lambda: done)
    release.set()
    time.sleep(0.05)
    pump()
    assert _row_names(win) == ["New"]


def test_failed_read_shows_the_empty_page_and_a_toast(main_window):
    win = main_window
    engine = _engine()
    engine.list_mods.side_effect = OSError("disk gone")
    win.engine, win._game_slug = engine, "g"
    win._toast = MagicMock()
    done = []
    win._refresh_mods_async(then=done.append)
    pump_until(lambda: done)
    assert done == [None]
    assert win.mods_content_stack.get_visible_child_name() == "empty"
    win._toast.assert_called_once()
    assert "disk gone" in win._toast.call_args[0][0]
