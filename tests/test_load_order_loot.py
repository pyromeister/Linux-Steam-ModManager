"""Tests for LOOT sort button in load order handler (ISC-13..19, no GTK)."""

import threading
from unittest.mock import MagicMock, patch

from lsmm.gui.handlers.load_order import do_sort_with_loot


# ── helpers ───────────────────────────────────────────────────────────────────

def _window(loot_available=True, has_load_order=True):
    win = MagicMock()
    win.engine = MagicMock()
    win.engine.has_load_order = has_load_order
    win.engine.profile = {"slug": "skyrim_se", "name": "Skyrim Special Edition"}
    from types import SimpleNamespace
    win.engine.paths = SimpleNamespace(game_root=MagicMock())
    win._toast = MagicMock()
    win._refresh_load_order = MagicMock()
    return win


# ── ISC-16: sort runs in background thread ────────────────────────────────────

def test_sort_runs_in_background_thread():
    main_thread = threading.current_thread()
    sort_thread = []

    def fake_sort(profile, game_root):
        sort_thread.append(threading.current_thread())

    win = _window()
    with patch("lsmm.gui.handlers.load_order.sort_with_loot", side_effect=fake_sort), \
         patch("lsmm.gui.handlers.load_order._glib") as mock_glib:
        mock_glib.return_value.idle_add = lambda fn, *a: fn(*a)
        do_sort_with_loot(win)

    import time
    time.sleep(0.05)
    assert sort_thread and sort_thread[0] is not main_thread


# ── ISC-17: load order refreshes after successful sort ────────────────────────

def test_load_order_refreshes_after_sort():
    win = _window()
    event = threading.Event()

    def fake_sort(profile, game_root):
        pass

    def fake_idle_add(fn, *a):
        fn(*a)
        event.set()

    with patch("lsmm.gui.handlers.load_order.sort_with_loot", side_effect=fake_sort), \
         patch("lsmm.gui.handlers.load_order._glib") as mock_glib:
        mock_glib.return_value.idle_add = fake_idle_add
        do_sort_with_loot(win)
        event.wait(timeout=2)

    win._refresh_load_order.assert_called()


# ── ISC-18: sort failure shows toast ─────────────────────────────────────────

def test_sort_failure_shows_toast():
    win = _window()
    event = threading.Event()

    def fake_sort(profile, game_root):
        raise RuntimeError("LOOT not found")

    def fake_idle_add(fn, *a):
        fn(*a)
        event.set()

    with patch("lsmm.gui.handlers.load_order.sort_with_loot", side_effect=fake_sort), \
         patch("lsmm.gui.handlers.load_order._glib") as mock_glib:
        mock_glib.return_value.idle_add = fake_idle_add
        do_sort_with_loot(win)
        event.wait(timeout=2)

    win._toast.assert_called()
    assert "LOOT" in win._toast.call_args[0][0] or "LOOT" in str(win._toast.call_args)


# ── ISC-18: refresh NOT called on failure ────────────────────────────────────

def test_load_order_not_refreshed_on_sort_failure():
    win = _window()
    event = threading.Event()

    def fake_sort(profile, game_root):
        raise RuntimeError("LOOT not found")

    def fake_idle_add(fn, *a):
        fn(*a)
        event.set()

    with patch("lsmm.gui.handlers.load_order.sort_with_loot", side_effect=fake_sort), \
         patch("lsmm.gui.handlers.load_order._glib") as mock_glib:
        mock_glib.return_value.idle_add = fake_idle_add
        do_sort_with_loot(win)
        event.wait(timeout=2)

    win._refresh_load_order.assert_not_called()


# ── LOOT is Bethesda-only: other load-order engines must not offer it ─────────

def test_loot_sort_only_for_bethesda_engines():
    from lsmm.engines.base import BaseEngine
    from lsmm.engines.bethesda import BethesdaEngine
    from lsmm.engines.rimworld import RimWorldEngine
    from lsmm.engines.red4 import RED4Engine
    from lsmm.gui.handlers.load_order import loot_sort_available

    assert BaseEngine.has_loot_sort is False
    assert BethesdaEngine.has_loot_sort is True
    assert RimWorldEngine.has_load_order is True
    assert RimWorldEngine.has_loot_sort is False
    assert RED4Engine.has_loot_sort is False
    assert loot_sort_available(None) is False


def test_sort_with_loot_ignored_for_engine_without_loot():
    win = _window()
    win.engine.has_loot_sort = False
    with patch("lsmm.gui.handlers.load_order.sort_with_loot") as sort:
        do_sort_with_loot(win)
    sort.assert_not_called()
    win._toast.assert_not_called()


# ── Install LOOT button (#105) ───────────────────────────────────────────────

def test_install_button_only_when_loot_missing():
    from lsmm.core.loot import LootInstallPlan
    from lsmm.gui.handlers.load_order import update_loot_buttons

    win = _window()
    win.engine.has_loot_sort = True
    win._loot_cmd = None
    with patch("lsmm.gui.handlers.load_order.loot_install_plan",
               return_value=LootInstallPlan("flatpak", "flatpak install flathub io.github.loot.loot")):
        update_loot_buttons(win)
    win._loot_install_btn.set_visible.assert_called_with(True)
    win._loot_install_btn.set_label.assert_called_with("Install LOOT")
    win._loot_btn.set_sensitive.assert_called_with(False)

    win._loot_cmd = ["loot"]
    update_loot_buttons(win)
    win._loot_install_btn.set_visible.assert_called_with(False)
    win._loot_btn.set_sensitive.assert_called_with(True)


def test_install_button_hidden_for_engine_without_loot():
    from lsmm.gui.handlers.load_order import update_loot_buttons

    win = _window()
    win.engine.has_loot_sort = False
    win._loot_cmd = None
    update_loot_buttons(win)
    win._loot_install_btn.set_visible.assert_called_with(False)
    win._loot_btn.set_visible.assert_called_with(False)


def test_get_loot_link_label_without_flatpak_or_package_manager():
    from lsmm.core.loot import LootInstallPlan
    from lsmm.gui.handlers.load_order import update_loot_buttons

    win = _window()
    win.engine.has_loot_sort = True
    win._loot_cmd = None
    with patch("lsmm.gui.handlers.load_order.loot_install_plan", return_value=LootInstallPlan("link")):
        update_loot_buttons(win)
    win._loot_install_btn.set_label.assert_called_with("Get LOOT")


def test_install_success_enables_sort():
    from lsmm.gui.handlers.load_order import do_install_loot

    win = _window()
    win.engine.has_loot_sort = True
    win._loot_cmd = None
    done = threading.Event()

    def fake_idle_add(fn, *a):
        fn(*a)
        done.set()

    with patch("lsmm.gui.handlers.load_order.install_loot_flatpak", return_value=["loot"]), \
         patch("lsmm.gui.handlers.load_order._glib") as mock_glib:
        mock_glib.return_value.idle_add = fake_idle_add
        do_install_loot(win)
        done.wait(timeout=2)
    assert win._loot_cmd == ["loot"]
    assert "installed" in win._toast.call_args[0][0]
    win._loot_btn.set_sensitive.assert_called_with(True)
