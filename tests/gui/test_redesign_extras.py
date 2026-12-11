"""Redesign follow-ups (#154): downloads button, conflict hints, game accent."""
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import config  # noqa: E402
from lsmm.core.activity import ACTIVITY, ERROR, OK  # noqa: E402
from lsmm.gui.widgets.mod_row import ModRow  # noqa: E402


def pump(rounds: int = 30) -> None:
    ctx = GLib.MainContext.default()
    for _ in range(rounds):
        ctx.iteration(False)


def _labels(widget):
    out, stack = [], [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Label):
            out.append(w.get_label())
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return out


@pytest.fixture()
def main_window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [])
    from lsmm.gui.window import ModManagerWindow
    monkeypatch.setattr(ModManagerWindow, "_check_for_update", lambda self: None)
    win = ModManagerWindow(app)
    win.present()
    pump(60)
    yield win
    win.accent.set_art(None)
    win.destroy()
    pump()


# ── Downloads button ─────────────────────────────────────────────────────────

def test_downloads_button_sits_in_the_header_with_icon_and_label(main_window):
    btn = main_window.downloads_btn
    assert btn.get_ancestor(Adw.HeaderBar) is not None
    assert btn._content.get_label() == "Downloads"
    assert btn._content.get_icon_name() == "folder-download-symbolic"
    assert not btn.has_css_class("busy")


def test_downloads_button_follows_status_and_queue(main_window, monkeypatch):
    from lsmm.gui.widgets import downloads_button
    btn = main_window.downloads_btn
    monkeypatch.setattr(downloads_button, "_pending", lambda: 2)
    main_window.status_label.set_text("Downloading ArchiveXL…")
    pump()
    assert btn.has_css_class("busy")
    assert btn._content.get_label() == "Downloads (2)"
    assert btn._now_label.get_label() == "Downloading ArchiveXL…"
    assert btn._queue_box.get_visible()

    monkeypatch.setattr(downloads_button, "_pending", lambda: 0)
    main_window.status_label.set_text("Ready")
    pump()
    assert not btn.has_css_class("busy")
    assert btn._content.get_label() == "Downloads"
    assert btn._now_label.get_label() == "Nothing running"
    assert not btn._queue_box.get_visible()


def test_downloads_popover_lists_recent_installs_only(main_window):
    ACTIVITY.add("Install", "ArchiveXL", OK, game="cp")
    ACTIVITY.add("Download", "cp mod 1 file 2", ERROR, message="Link expired", game="cp")
    ACTIVITY.add("Profile", "Night City", OK)
    btn = main_window.downloads_btn
    btn.popup()
    pump()
    labels = _labels(btn._recent)
    assert any("ArchiveXL" in s for s in labels)
    assert any("Link expired" in s for s in labels)
    assert not any("Night City" in s for s in labels)
    btn.popdown()


def test_clear_queue_drops_waiting_downloads(main_window, monkeypatch):
    from lsmm.gui.handlers import nxm
    win = main_window
    win._toast = MagicMock()
    with nxm._LOCK:
        nxm._QUEUE.extend([(win, {}, "k", None), (win, {}, "k", None)])
    try:
        win.downloads_btn._on_clear(None)
        assert nxm.pending() == 0
        win._toast.assert_called_once_with("Removed 2 waiting downloads")
    finally:
        nxm.clear_queue()


def test_cancel_buttons_follow_running_download(main_window):
    from lsmm.core import cancel
    win = main_window
    btn = win.downloads_btn
    assert not btn._cancel_btn.get_visible()
    assert not win.cancel_download_btn.get_visible()
    token = cancel.register(cancel.CancelToken("mod"))
    try:
        pump()
        assert btn._cancel_btn.get_visible()
        assert win.cancel_download_btn.get_visible()
        btn._on_cancel(None)
        pump()
        assert token.cancelled
        assert not btn._cancel_btn.get_visible()
        assert not win.cancel_download_btn.get_visible()
    finally:
        cancel.unregister(token)


def test_status_bar_cancel_stops_download(main_window):
    from lsmm.core import cancel
    token = cancel.register(cancel.CancelToken("mod"))
    try:
        pump()
        main_window.cancel_download_btn.emit("clicked")
        assert token.cancelled
    finally:
        cancel.unregister(token)
        pump()


def test_downloads_button_never_downloads_or_opens_urls(main_window, monkeypatch):
    """The popover only reads state: no enqueue, no browser, no network."""
    from lsmm.core import desktop
    from lsmm.gui.handlers import nxm

    def forbidden(*_a, **_k):
        raise AssertionError("downloads button must not start anything")

    monkeypatch.setattr(nxm, "enqueue", forbidden)
    monkeypatch.setattr(desktop, "open_uri", forbidden)
    monkeypatch.setattr(Gtk, "show_uri", forbidden, raising=False)
    btn = main_window.downloads_btn
    for _ in range(3):
        btn.popup()
        pump()
        btn.refresh()
        btn._on_clear(None)
        btn._on_cancel(None)
        btn.popdown()
        pump()


def test_show_all_activity_opens_the_activity_tab(main_window, monkeypatch):
    win = main_window
    win._toast = MagicMock()
    win._game_slug = None
    win.show_activity()
    win._toast.assert_called_once()
    win._game_slug = "cp"
    win.show_activity()
    assert win._view_stack.get_visible_child_name() == "activity"
    assert win._content_stack.get_visible_child_name() == "game"


# ── Conflict hints ───────────────────────────────────────────────────────────

def test_mod_row_shows_conflict_line_and_counts_as_problem():
    row = ModRow({"name": "Patch", "active": True}, lambda n, a: None,
                 conflict="Overwrites 1 file of ArchiveXL", conflict_tip="ArchiveXL:\n  shared.reds")
    assert row.has_problem
    assert row.conflict_label.get_label() == "Overwrites 1 file of ArchiveXL"
    assert row.conflict_label.get_parent().get_tooltip_text().startswith("ArchiveXL:")
    plain = ModRow({"name": "Alone", "active": True}, lambda n, a: None)
    assert not plain.has_problem and not hasattr(plain, "conflict_label")


def test_problems_chip_filters_rows_with_conflicts(main_window, monkeypatch):
    win = main_window
    engine = MagicMock()
    engine.list_mods.return_value = [
        {"name": "ArchiveXL", "active": True}, {"name": "Patch", "active": True},
        {"name": "Alone", "active": False},
    ]
    engine.mod_conflicts.return_value = {
        "ArchiveXL": {"Patch": ["/g/shared.reds"]}, "Patch": {"ArchiveXL": ["/g/shared.reds"]},
    }
    monkeypatch.setattr("lsmm.core.installer.load_manifest", lambda slug: {
        "ArchiveXL": {"installed_at": 100}, "Patch": {"installed_at": 200}})
    win.engine = engine
    win._game_slug = "cp"
    win._refresh_mods()
    chip = win._filter_buttons["problems"]
    assert chip.get_visible() and chip.get_label() == "Problems 2"
    rows = {r.mod_name: r for r in win._iter_mod_rows()}
    assert rows["Patch"].conflict_label.get_label() == "Overwrites 1 file of ArchiveXL"
    assert rows["ArchiveXL"].conflict_label.get_label() == "1 file overwritten by Patch"
    chip.set_active(True)
    pump()
    shown = [r.mod_name for r in win._iter_mod_rows() if win._mods_filter_func(r)]
    assert sorted(shown) == ["ArchiveXL", "Patch"]

    engine.mod_conflicts.side_effect = RuntimeError("engine without manifest")
    win._refresh_mods()
    assert not chip.get_visible()
    assert win._mods_filter == "all"
    win.engine = None
    win._game_slug = None


# ── Game accent ──────────────────────────────────────────────────────────────

def _png(tmp_path, rgb):
    from gi.repository import GdkPixbuf
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 64, 32)
    pixbuf.fill((rgb[0] << 24) | (rgb[1] << 16) | (rgb[2] << 8) | 0xFF)
    path = tmp_path / "hero.png"
    pixbuf.savev(str(path), "png", [], [])
    return path


def test_accent_follows_the_art_and_the_setting(tmp_path):
    from lsmm.gui.accent import GameAccent
    accent = GameAccent()
    accent.set_art(_png(tmp_path, (200, 30, 30)))
    assert accent.hue is not None
    assert "accent_bg_color" in accent.css()
    assert accent._installed
    accent.set_enabled(False)
    assert accent.css() == "" and not accent._installed
    accent.set_enabled(True)
    accent.set_art(None)
    assert accent.css() == "" and not accent._installed


def test_grey_or_broken_art_keeps_the_default_accent(tmp_path):
    from lsmm.gui.accent import GameAccent
    accent = GameAccent()
    accent.set_art(_png(tmp_path, (90, 90, 90)))
    assert accent.css() == ""
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image")
    accent.set_art(broken)
    assert accent.css() == ""


def test_window_applies_the_accent_with_the_art(main_window, tmp_path):
    main_window._set_art(_png(tmp_path, (20, 120, 220)))
    assert main_window.accent.css()
    main_window._show_no_game()
    assert main_window.accent.css() == ""


def test_settings_switch_saves_and_applies_the_game_accent(main_window, tmp_path):
    from lsmm.gui.dialogs.settings import _on_game_accent_toggled
    main_window._set_art(_png(tmp_path, (20, 120, 220)))
    row = MagicMock()
    row.get_active.return_value = False
    _on_game_accent_toggled(row, None, main_window)
    assert config.get_game_accent() is False
    assert main_window.accent.css() == ""
    row.get_active.return_value = True
    _on_game_accent_toggled(row, None, main_window)
    assert config.get_game_accent() is True
    assert main_window.accent.css()


def test_light_surfaces_only_in_the_light_scheme(app):
    from lsmm.gui.accent import LightSurfaces
    from lsmm.gui.app import apply_appearance
    try:
        apply_appearance("light")
        surfaces = LightSurfaces()
        assert surfaces.active
        apply_appearance("dark")
        pump()
        assert not surfaces.active
        apply_appearance("light")
        pump()
        assert surfaces.active
    finally:
        apply_appearance("dark")


def test_help_texts_are_not_dimmed(app):
    from lsmm.gui.dialogs.help import build_help_panel
    panel = build_help_panel(MagicMock())
    stack, dimmed, panels = [panel], [], 0
    while stack:
        w = stack.pop()
        panels += w.has_css_class("help-panel")
        if isinstance(w, Gtk.Label) and w.has_css_class("help-description"):
            dimmed.append(w.has_css_class("dim-label"))
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    assert panels == 1 and dimmed == [False]
