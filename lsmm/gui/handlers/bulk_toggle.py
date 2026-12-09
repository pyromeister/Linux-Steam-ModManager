"""Mods tab: "Enable All" / "Disable All" in the toolbar's "More" menu."""

import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

from lsmm.core.bulk_toggle import set_all_mods_active


def build_bulk_toggle_buttons(win) -> Gtk.MenuButton:
    """A "More" menu at the end of the mods toolbar holding Enable All / Disable All.

    Rarely used bulk actions don't need a permanent place above the list
    (visual audit 2026-12-09). They stay real buttons in a popover so the
    progress text ("Enabling 3/9…") still shows on them.
    """
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.set_margin_top(6)
    box.set_margin_bottom(6)
    box.set_margin_start(6)
    box.set_margin_end(6)
    popover = Gtk.Popover()
    popover.set_child(box)
    win.enable_all_btn = Gtk.Button(label="Enable All")
    win.enable_all_btn.set_tooltip_text(
        "Enable every installed mod (only the ones shown, while searching). "
        "Frameworks stay as they are."
    )
    win.enable_all_btn.connect("clicked", lambda _b: (popover.popdown(), on_set_all(win, True)))
    win.disable_all_btn = Gtk.Button(label="Disable All")
    win.disable_all_btn.set_tooltip_text(
        "Disable every installed mod (only the ones shown, while searching). "
        "Frameworks like BepInEx, RED4ext or SMAPI stay enabled."
    )
    win.disable_all_btn.connect("clicked", lambda _b: (popover.popdown(), on_set_all(win, False)))
    for btn in (win.enable_all_btn, win.disable_all_btn):
        btn.add_css_class("flat")
        btn.get_child().set_xalign(0)
        btn.set_sensitive(False)
        box.append(btn)
    win.bulk_menu_btn = Gtk.MenuButton()
    win.bulk_menu_btn.set_icon_name("view-more-symbolic")
    win.bulk_menu_btn.add_css_class("flat")
    win.bulk_menu_btn.set_valign(Gtk.Align.CENTER)
    win.bulk_menu_btn.set_tooltip_text("More actions")
    win.bulk_menu_btn.update_property([Gtk.AccessibleProperty.LABEL], ["More actions"])
    win.bulk_menu_btn.set_popover(popover)
    return win.bulk_menu_btn


def update_bulk_toggle_sensitivity(win) -> None:
    engine = getattr(win, "engine", None)
    has_toggle = bool(engine and getattr(engine, "has_activation_toggle", False))
    ok = has_toggle and not getattr(win, "_bulk_toggle_running", False)
    if getattr(win, "bulk_menu_btn", None) is not None:
        win.bulk_menu_btn.set_sensitive(has_toggle)  # stays open-able to show progress
    win.enable_all_btn.set_sensitive(ok)
    win.disable_all_btn.set_sensitive(ok)


def _set_running_label(win, active: bool, text: str | None) -> None:
    btn = win.enable_all_btn if active else win.disable_all_btn
    btn.set_label(text or ("Enable All" if active else "Disable All"))


def on_set_all(win, active: bool) -> None:
    engine = win.engine
    if not engine or not getattr(engine, "has_activation_toggle", False):
        return
    if getattr(win, "_bulk_toggle_running", False):
        return
    query = win.mods_search.get_text() if getattr(win, "mods_search", None) else ""
    slug = win._game_slug
    verb = "Enabling" if active else "Disabling"
    win._bulk_toggle_running = True
    update_bulk_toggle_sensitivity(win)
    _set_running_label(win, active, f"{verb}…")
    win._progress_start_pulse()

    def _progress(done, total):
        if done >= total:
            text = "Finishing…"
        else:
            text = f"{verb} {done}/{total}…"
        _set_running_label(win, active, text)
        if total:
            win._progress_set(done / total)
        return False

    def _done(result):
        win._bulk_toggle_running = False
        _set_running_label(win, active, None)
        win._progress_done()
        update_bulk_toggle_sensitivity(win)
        if win._game_slug == slug:
            win._refresh_mods()
            if win.engine and win.engine.has_load_order:
                win._refresh_load_order()
        win._toast(result.summary())
        return False

    def _run():
        try:
            result = set_all_mods_active(
                engine, active, query,
                on_progress=lambda d, t: GLib.idle_add(_progress, d, t),
            )
        except Exception as error:  # noqa: BLE001 - e.g. list_mods failed
            from lsmm.core.bulk_toggle import BulkToggleResult
            result = BulkToggleResult(active=active, failed={"mod list": error})
        GLib.idle_add(_done, result)

    threading.Thread(target=_run, daemon=True).start()
