"""Mods tab: "Enable All" / "Disable All" buttons."""

import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

from lsmm.core.bulk_toggle import set_all_mods_active


def build_bulk_toggle_buttons(win) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    box.add_css_class("linked")
    win.enable_all_btn = Gtk.Button(label="Enable All")
    win.enable_all_btn.set_tooltip_text(
        "Enable every installed mod (only the ones shown, while searching). "
        "Frameworks stay as they are."
    )
    win.enable_all_btn.connect("clicked", lambda _b: on_set_all(win, True))
    win.disable_all_btn = Gtk.Button(label="Disable All")
    win.disable_all_btn.set_tooltip_text(
        "Disable every installed mod (only the ones shown, while searching). "
        "Frameworks like BepInEx, RED4ext or SMAPI stay enabled."
    )
    win.disable_all_btn.connect("clicked", lambda _b: on_set_all(win, False))
    for btn in (win.enable_all_btn, win.disable_all_btn):
        btn.add_css_class("flat")
        btn.set_valign(Gtk.Align.CENTER)
        btn.set_sensitive(False)
        box.append(btn)
    return box


def update_bulk_toggle_sensitivity(win) -> None:
    engine = getattr(win, "engine", None)
    ok = bool(engine and getattr(engine, "has_activation_toggle", False))
    ok = ok and not getattr(win, "_bulk_toggle_running", False)
    win.enable_all_btn.set_sensitive(ok)
    win.disable_all_btn.set_sensitive(ok)


def on_set_all(win, active: bool) -> None:
    engine = win.engine
    if not engine or not getattr(engine, "has_activation_toggle", False):
        return
    if getattr(win, "_bulk_toggle_running", False):
        return
    query = win.mods_search.get_text() if getattr(win, "mods_search", None) else ""
    slug = win._game_slug
    win._bulk_toggle_running = True
    update_bulk_toggle_sensitivity(win)
    win._toast("Enabling all mods…" if active else "Disabling all mods…")

    def _done(result):
        win._bulk_toggle_running = False
        update_bulk_toggle_sensitivity(win)
        if win._game_slug == slug:
            win._refresh_mods()
            if win.engine and win.engine.has_load_order:
                win._refresh_load_order()
        win._toast(result.summary())
        return False

    def _run():
        try:
            result = set_all_mods_active(engine, active, query)
        except Exception as error:  # noqa: BLE001 - e.g. list_mods failed
            from lsmm.core.bulk_toggle import BulkToggleResult
            result = BulkToggleResult(active=active, failed={"mod list": error})
        GLib.idle_add(_done, result)

    threading.Thread(target=_run, daemon=True).start()
