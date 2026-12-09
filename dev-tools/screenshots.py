#!/usr/bin/env python3
"""Render the screenshots used in the README and the AppStream metainfo.

Runs the real ModManagerWindow against a made-up Cyberpunk 2077 mod list, with
a throw-away HOME so nothing of the user's setup is read or changed. No game
art is used (the header falls back to its plain look) and no network request is
made. Output: docs/screenshots/*.png

    xvfb-run -a python dev-tools/screenshots.py

Needs GTK 4 + libadwaita GObject bindings (Debian/Ubuntu: gir1.2-gtk-4.0,
gir1.2-adw-1, python3-gi) and the package's own requirements.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "docs" / "screenshots"
DAY = 86400

# Isolate everything LSMM reads or writes before any lsmm module is imported.
_HOME = Path(tempfile.mkdtemp(prefix="lsmm-shots-"))
os.environ["HOME"] = str(_HOME)
os.environ["XDG_CONFIG_HOME"] = str(_HOME / ".config")
os.environ["XDG_STATE_HOME"] = str(_HOME / ".local/state")
os.environ["XDG_CACHE_HOME"] = str(_HOME / ".cache")
os.environ["XDG_DATA_HOME"] = str(_HOME / ".local/share")
sys.path.insert(0, str(REPO))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Gio, GLib, Graphene, Gtk  # noqa: E402

from lsmm.core import config  # noqa: E402

config.APP_CONFIG_PATH = _HOME / ".config/linux-mod-manager/config.json"
config.APP_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
config.APP_CONFIG_PATH.write_text(json.dumps({
    "appearance": "dark",
    "download_game_art": False,
    "self_update": {"enabled": False},
}))
config._STEAM_CANDIDATES = []

NOW = int(time.time())


def _mod(name, version, size_kb, days_ago, active=True, **extra):
    return {
        "name": name, "active": active,
        "nexus": {"version": version, "size_kb": size_kb, "uploaded_timestamp": NOW - days_ago * DAY},
        **extra,
    }


MODS = [
    {"name": "RED4ext", "active": True, "kind": "framework"},
    {"name": "Cyber Engine Tweaks", "active": True, "kind": "framework"},
    _mod("ArchiveXL", "1.21.3", 920, 40),
    _mod("TweakXL", "1.10.4", 410, 20),
    _mod("Codeware", "1.15.0", 1530, 55),
    _mod("Better Vehicle Handling", "4.0.2", 120, 300),
    _mod("Night City Lighting Patch", "2.1", 2970, 90),
    _mod("Immersive Radio Stations", "3.4.1", 48200, 160, active=False),
    _mod("Old HUD Tweaks", "0.9", 60, 1100, active=False),
]
CONFLICTS = {
    "ArchiveXL": {"Night City Lighting Patch": ["r6/scripts/a.reds", "r6/scripts/b.reds"]},
    "Night City Lighting Patch": {"ArchiveXL": ["r6/scripts/a.reds", "r6/scripts/b.reds"]},
}
MOD_COUNTS = {"cyberpunk_2077": len(MODS), "skyrim_se": 42, "stardew_valley": 17, "rimworld": 23}


def fake_engine(slug):
    engine = MagicMock()
    mods = MODS if slug == "cyberpunk_2077" else []
    engine.list_mods.side_effect = lambda: [dict(m) for m in mods]
    engine.mod_conflicts.return_value = CONFLICTS if mods else {}
    engine.has_load_order = False
    engine.has_framework_setup = True
    engine.framework_name = "RED4ext"
    engine.is_framework_installed.return_value = True
    engine.has_script_extender = False
    engine.profile = {"steam_app_id": 1091240}
    engine.paths = None
    engine.list_profiles.return_value = []
    return engine


def pump(seconds=0.6):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ctx.iteration(False)
        time.sleep(0.005)


def save(widget, name):
    paintable = Gtk.WidgetPaintable.new(widget)
    w, h = widget.get_width(), widget.get_height()
    snap = Gtk.Snapshot()
    paintable.snapshot(snap, w, h)
    node = snap.to_node()
    renderer = widget.get_native().get_renderer()
    texture = renderer.render_texture(node, Graphene.Rect().init(0, 0, w, h))
    OUT.mkdir(parents=True, exist_ok=True)
    texture.save_to_png(str(OUT / name))
    print("wrote", OUT / name, f"{w}x{h}")


def main():
    import lsmm.gui.window as window_mod
    from lsmm.core import installer
    from lsmm.gui.handlers import games

    window_mod._load_engine = fake_engine
    window_mod.show_first_run_wizard = lambda *a, **k: None
    window_mod.show_steam_path_dialog = lambda *a, **k: None
    window_mod.ModManagerWindow._check_for_update = lambda self: None
    window_mod.ModManagerWindow._fetch_tracked_mods = lambda self, slug: None
    games._mod_counts = lambda: MOD_COUNTS
    installer.load_manifest = lambda slug: {}

    from lsmm.core import profiles
    active = [m["name"] for m in MODS if m["active"]]
    profiles.save("cyberpunk_2077", "Night City Playthrough", active, [])
    profiles.save("cyberpunk_2077", "Photo Mode", active[:4], [])
    profiles.set_active("cyberpunk_2077", "Night City Playthrough")

    from lsmm.gui.app import ModManagerApp
    app = ModManagerApp()
    app.set_flags(app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)

    app._on_activate(app)  # dark scheme, style.css and the window, as on a real start
    win = app._window
    win.set_default_size(1280, 800)
    for stack in (win._view_stack, win._content_stack):
        if hasattr(stack, "set_transition_type"):
            stack.set_transition_type(Gtk.StackTransitionType.NONE)
    win.present()
    pump(1.5)

    win._select_game("cyberpunk_2077")
    pump(1.5)
    save(win, "mods.png")

    win._view_stack.set_visible_child_name("profiles")
    pump(1.0)
    save(win, "profiles.png")

    win._view_stack.set_visible_child_name("mods")
    win._filter_buttons["problems"].set_active(True)
    pump(1.0)
    save(win, "problems.png")
    win._filter_buttons["all"].set_active(True)


if __name__ == "__main__":
    main()
