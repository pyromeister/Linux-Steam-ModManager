"""Load Order tab of the Check Mods dialog and the collection import (#102-#104)."""
import threading
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import collection_manifest, nexus, profiles  # noqa: E402
from lsmm.gui.dialogs import collection as dialog  # noqa: E402
from lsmm.gui.handlers import collection as handler  # noqa: E402
from tests.gui.test_switch_speed_ui import pump, pump_until  # noqa: E402

ORDER = [{"name": n, "enabled": True} for n in ("A_x.esm", "B&C.esp", "D.esp")]
MODS = [{"mod_id": 1, "file_id": 2, "name": "Mod"}]


@pytest.fixture()
def win(tmp_path, monkeypatch):
    Adw.init()
    monkeypatch.setattr(profiles, "PROFILES_DIR", tmp_path)
    monkeypatch.setattr(handler, "get_nexus_api_key", lambda: "key")
    w = MagicMock()
    w._game_slug = "g"
    w.engine.has_plugin_order = True
    w.engine.get_plugin_order.return_value = (["B&C.esp", "A_x.esm"], set())
    w._get_installed_nexus_mod_ids.return_value = set()
    # GLib.idle_add repeats callbacks that return something truthy.
    w._toast.return_value = w._refresh_all.return_value = None
    return w


def _walk(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from _walk(child)
        child = child.get_next_sibling()


def _rows(page):
    return [(w.get_title(), w.get_subtitle()) for w in _walk(page) if isinstance(w, Adw.ActionRow)]


def _button(page):
    return next((w for w in _walk(page) if isinstance(w, Gtk.Button)), None)


def _status(page):
    return page.get_child().get_title()


def test_comparison_page(win):
    profiles.save("g", "P", [], [], collection_mods=MODS, collection_load_order=ORDER)
    rows = _rows(dialog.make_load_order_page(win, "g", "P"))
    assert len(rows) == 3
    assert ("D.esp", "") in rows
    assert sum(sub.startswith("Should load") and "position" in sub for _, sub in rows) == 1


def test_pages_without_an_order(win):
    profiles.save("g", "Old", [], [], collection_mods=MODS)
    profiles.save("g", "None", [], [], collection_mods=MODS, collection_slug="s", collection_load_order=[])
    old, none = (dialog.make_load_order_page(win, "g", n) for n in ("Old", "None"))
    assert _status(old) == "Load order not available" and _button(old) is None
    assert _status(none) == "No load order" and _button(none) is None


def test_get_load_order_runs_once_per_click(win, monkeypatch):
    profiles.save("g", "P", ["M"], [], collection_mods=MODS, collection_slug="s")
    calls, release = [], threading.Event()

    def fetch(slug, key, link=None):
        calls.append((slug, key))
        release.wait(5)
        return ORDER

    monkeypatch.setattr(collection_manifest, "fetch_load_order", fetch)
    page = dialog.make_load_order_page(win, "g", "P")
    button = _button(page)
    button.emit("clicked")
    button.emit("clicked")  # ignored while the first one runs
    assert not button.get_sensitive()
    release.set()
    pump_until(lambda: _rows(page))
    pump(60)  # a repeating idle callback would show up here
    assert calls == [("s", "key")]
    assert profiles.get("g", "P")["collection_load_order"] == ORDER
    assert profiles.get("g", "P")["active_mods"] == ["M"]


def test_failed_fetch_waits_for_the_next_click(win, monkeypatch):
    profiles.save("g", "P", [], [], collection_mods=MODS, collection_slug="s")
    calls = []

    def fetch(*_a):
        calls.append(1)
        raise collection_manifest.CollectionManifestError("Nope <&>")

    monkeypatch.setattr(collection_manifest, "fetch_load_order", fetch)
    page = dialog.make_load_order_page(win, "g", "P")
    button = _button(page)
    button.emit("clicked")
    pump_until(lambda: win._toast.called)
    pump(60)
    assert len(calls) == 1 and win._toast.call_count == 1
    assert button.get_sensitive() and button.get_label() == "Get Load Order"
    assert "collection_load_order" not in profiles.get("g", "P")
    button.emit("clicked")
    pump_until(lambda: len(calls) == 2 and win._toast.call_count == 2)


def _import(win, monkeypatch, fetch):
    shown = []
    monkeypatch.setattr(dialog, "show_collection_mods_dialog", lambda *a: shown.append(a[1]))
    monkeypatch.setattr(nexus, "fetch_collection_graphql", lambda slug, key: {
        "name": "Pack", "game_domain": "skyrim", "mods": MODS, "download_link": "/v2/collections/1/x"})
    monkeypatch.setattr(collection_manifest, "fetch_load_order", fetch)
    handler.on_import_collection(win, "https://www.nexusmods.com/games/skyrim/collections/ab12cd")
    pump_until(lambda: shown)
    pump(30)
    assert shown == ["Pack"]
    return profiles.get("g", "Pack")


def test_import_saves_slug_and_order(win, monkeypatch):
    calls = []
    saved = _import(win, monkeypatch, lambda *a: calls.append(a) or ORDER)
    assert calls == [("ab12cd", "key", "/v2/collections/1/x")]
    assert saved["collection_slug"] == "ab12cd" and saved["collection_load_order"] == ORDER


def test_import_works_without_the_package(win, monkeypatch):
    def fetch(*_a):
        raise collection_manifest.CollectionManifestError("Premium")
    saved = _import(win, monkeypatch, fetch)
    assert saved["collection_mods"] == MODS and saved["collection_slug"] == "ab12cd"
    assert "collection_load_order" not in saved


def test_import_for_other_engines_skips_the_package(win, monkeypatch):
    win.engine.has_plugin_order = False
    calls = []
    saved = _import(win, monkeypatch, lambda *a: calls.append(a))
    assert calls == [] and "collection_load_order" not in saved


@pytest.mark.parametrize("has_order", [True, False])
def test_dialog_shows_the_tab_only_for_plugin_games(win, monkeypatch, has_order):
    win.engine.has_plugin_order = has_order
    profiles.save("g", "P", [], [], collection_mods=MODS, collection_load_order=ORDER)
    parent = Gtk.Window()
    parent.engine, parent._get_installed_nexus_mod_ids = win.engine, lambda _slug: set()
    dialog.show_collection_mods_dialog(parent, "P", "g")
    opened = next(w for w in Gtk.Window.list_toplevels() if (w.get_title() or "").startswith("P — "))
    stacks = [w for w in _walk(opened) if isinstance(w, Adw.ViewStack)]
    assert len(stacks) == (1 if has_order else 0)
    if has_order:
        assert stacks[0].get_child_by_name("load_order") is not None
    opened.destroy()
    parent.destroy()
