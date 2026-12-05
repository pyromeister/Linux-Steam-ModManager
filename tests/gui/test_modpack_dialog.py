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

from lsmm.gui.dialogs import collection  # noqa: E402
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
    monkeypatch.setattr(modpack, "start_guided", lambda w, mods, dom: rec["guided"].append(mods))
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
