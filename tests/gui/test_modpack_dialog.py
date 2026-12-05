"""Install bar in the Check Mods dialog: "Install All" and "Step by Step"."""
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

from lsmm.gui.dialogs import collection, modpack_guide  # noqa: E402
from lsmm.gui.handlers import modpack  # noqa: E402

MISSING = [
    {"mod_id": 1, "file_id": 10, "name": "Needed"},
    {"mod_id": 2, "file_id": 20, "name": "Extra", "optional": True},
]


def _children(widget):
    out, child = [], widget.get_first_child()
    while child is not None:
        out.append(child)
        child = child.get_next_sibling()
    return out


def _button(bar, label):
    return next(w for w in _children(bar) if isinstance(w, Gtk.Button) and w.get_label() == label)


@pytest.fixture()
def calls(monkeypatch):
    rec = {"all": [], "guided": []}
    monkeypatch.setattr(modpack, "install_all",
                        lambda w, mods, dom, key, on_not_premium=None: rec["all"].append((mods, key)))
    monkeypatch.setattr(modpack_guide, "start", lambda w, mods, dom, key: rec["guided"].append(mods))
    monkeypatch.setattr(collection, "get_nexus_api_key", lambda: "key")
    return rec


def test_install_all_queues_required_mods_only(calls):
    win, dialog = MagicMock(), MagicMock()
    bar = collection._make_install_bar(win, dialog, MISSING, "stardewvalley")
    _button(bar, "Install All").emit("clicked")
    assert calls["all"] == [([MISSING[0]], "key")]
    dialog.close.assert_called_once()


def test_optional_checkbox_includes_optional_mods(calls):
    win, dialog = MagicMock(), MagicMock()
    bar = collection._make_install_bar(win, dialog, MISSING, "stardewvalley")
    check = next(w for w in _children(bar) if isinstance(w, Gtk.CheckButton))
    check.set_active(True)
    _button(bar, "Step by Step").emit("clicked")
    assert calls["guided"] == [MISSING]


def test_without_api_key_nothing_starts(calls, monkeypatch):
    monkeypatch.setattr(collection, "get_nexus_api_key", lambda: None)
    win, dialog = MagicMock(), MagicMock()
    bar = collection._make_install_bar(win, dialog, MISSING, "stardewvalley")
    _button(bar, "Install All").emit("clicked")
    _button(bar, "Step by Step").emit("clicked")
    assert calls == {"all": [], "guided": []}
    dialog.close.assert_not_called()
    win._toast.assert_called_with("Set your Nexus API key in Settings first")


def test_guide_window_follows_the_session(monkeypatch):
    opened = []
    monkeypatch.setattr(modpack, "open_uri", lambda uri: opened.append(uri) or True)
    monkeypatch.setattr(modpack, "_glib", lambda: MagicMock())
    monkeypatch.setattr(modpack_guide.GLib, "timeout_add_seconds", lambda *a: 0)
    guide = modpack_guide._GuideWindow(None)
    session = modpack.GuidedSession(MagicMock(), [dict(m) for m in MISSING], "stardewvalley", "key")
    session.on_update = guide.refresh
    session.start()
    guide.attach(session)
    try:
        assert guide.progress.get_text() == "Mod 1 of 2 · 0 installed"
        assert guide.name.get_text() == "Needed"
        guide.skip_btn.emit("clicked")
        assert guide.progress.get_text() == "Mod 2 of 2 · 0 installed"
        assert len(opened) == 2
        guide.open_btn.emit("clicked")
        assert len(opened) == 3
        guide.stop_btn.emit("clicked")
        assert session.active is False
        assert modpack._SESSION is None
    finally:
        modpack.stop_guided()
