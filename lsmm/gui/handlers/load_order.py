"""Load order panel builder and management handlers."""

import threading

from lsmm.core import desktop
from lsmm.core.loot import (
    LOOT_WEBSITE,
    detect_loot,
    install_loot_flatpak,
    loot_install_plan,
    sort_with_loot,
)

_LOOT_INSTALL_HINT = (
    "LOOT not found — install via package manager or Flatpak (io.github.loot.loot)"
)


def _glib():
    import gi as _gi
    _gi.require_version("Gtk", "4.0")
    from gi.repository import GLib as _GLib
    return _GLib


def build_load_order_panel(win):
    """Build the load order column panel, setting win.plugins_list."""
    import gi as _gi
    _gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    panel.append(inner)

    header_label = Gtk.Label(label="Load Order")
    header_label.add_css_class("heading")
    header_label.set_margin_top(12)
    header_label.set_margin_bottom(8)
    inner.append(header_label)

    scroll = Gtk.ScrolledWindow()
    scroll.set_vexpand(True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    inner.append(scroll)

    win.plugins_list = Gtk.ListBox()
    win.plugins_list.set_selection_mode(Gtk.SelectionMode.BROWSE)
    win.plugins_list.add_css_class("boxed-list")
    win.plugins_list.set_margin_start(12)
    win.plugins_list.set_margin_end(12)
    scroll.set_child(win.plugins_list)

    btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    btn_box.set_margin_start(12)
    btn_box.set_margin_end(12)
    btn_box.set_margin_top(8)
    btn_box.set_margin_bottom(12)

    save_btn = Gtk.Button(label="Save Order")
    save_btn.set_hexpand(True)
    save_btn.connect("clicked", lambda _: save_order(win))
    btn_box.append(save_btn)

    loot_cmd = detect_loot()
    loot_btn = Gtk.Button(label="Sort with LOOT")
    loot_btn.set_hexpand(True)
    loot_btn.set_sensitive(bool(loot_cmd))
    loot_btn.set_tooltip_text("Sort load order with LOOT" if loot_cmd else _LOOT_INSTALL_HINT)
    loot_btn.connect("clicked", lambda _: do_sort_with_loot(win))
    btn_box.append(loot_btn)
    win._loot_btn = loot_btn
    win._loot_cmd = loot_cmd

    install_btn = Gtk.Button()
    install_btn.set_hexpand(True)
    install_btn.connect("clicked", lambda _: show_install_loot_dialog(win))
    btn_box.append(install_btn)
    win._loot_install_btn = install_btn
    update_loot_buttons(win)

    inner.append(btn_box)

    return panel


def _get_order(win) -> list:
    from lsmm.gui.widgets.plugin_row import PluginRow
    order = []
    child = win.plugins_list.get_first_child()
    while child:
        if isinstance(child, PluginRow):
            order.append(child.plugin_name)
        child = child.get_next_sibling()
    return order


def _plugin_row_key(row):
    return getattr(row, "plugin_name", None)


def _rebuild(win, order: list) -> None:
    from lsmm.gui import list_keep
    from lsmm.gui.widgets.plugin_row import PluginRow
    # Keep the scroll position and the moved/selected plugin (toggling a mod,
    # the up/down buttons and drag and drop all rebuild the list).
    same_game = getattr(win, "_plugins_list_slug", None) == getattr(win, "_game_slug", None)
    position = list_keep.snapshot(win.plugins_list, _plugin_row_key) if same_game else None
    win._plugins_list_slug = getattr(win, "_game_slug", None)
    while child := win.plugins_list.get_first_child():
        win.plugins_list.remove(child)
    for i, name in enumerate(order):
        win.plugins_list.append(PluginRow(
            name, i,
            on_move=lambda dn, tn: move_plugin(win, dn, tn),
            on_step=lambda n, d: step_plugin(win, n, d),
        ))
    if position is not None:
        list_keep.restore(win.plugins_list, position, _plugin_row_key)


def refresh_load_order(win):
    if not win.engine or not win.engine.has_load_order:
        return
    _rebuild(win, win.engine.get_load_order())


def save_order(win):
    win.engine.set_load_order(_get_order(win))
    win._toast("Load order saved")


def loot_sort_available(engine) -> bool:
    """True when the engine's load order can be sorted with LOOT (Bethesda only)."""
    return bool(engine and getattr(engine, "has_loot_sort", False))


def update_loot_buttons(win) -> None:
    """Show "Sort with LOOT", plus "Install LOOT" while LOOT is missing (#105)."""
    available = loot_sort_available(getattr(win, "engine", None))
    cmd = getattr(win, "_loot_cmd", None)
    loot_btn = getattr(win, "_loot_btn", None)
    if loot_btn is not None:
        loot_btn.set_visible(available)
        loot_btn.set_sensitive(bool(cmd))
        loot_btn.set_tooltip_text(
            "Sort load order with LOOT" if cmd else _LOOT_INSTALL_HINT
        )
    install_btn = getattr(win, "_loot_install_btn", None)
    if install_btn is not None:
        plan = loot_install_plan() if not cmd else None
        install_btn.set_visible(available and plan is not None)
        if plan is not None:
            install_btn.set_label("Get LOOT" if plan.kind == "link" else "Install LOOT")
            install_btn.set_tooltip_text(
                "LOOT sorts the load order. Nothing is installed without asking."
            )


def show_install_loot_dialog(win) -> None:
    """Ask before anything happens; offer the manual way every time (#105)."""
    import gi as _gi
    _gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib

    plan = loot_install_plan()
    if plan.kind == "link":
        desktop.open_uri(LOOT_WEBSITE)
        return
    command = GLib.markup_escape_text(plan.command)
    if plan.kind == "flatpak":
        body = (
            "LSMM will install LOOT from Flathub with this command:\n\n"
            f"<tt>{command}</tt>\n\n"
            "The download is a few hundred MB. Your system may ask for your password."
        )
    else:
        body = (
            f"LOOT is usually not in the {plan.package_manager} repositories. "
            "The easiest way is Flatpak; run these commands in a terminal:\n\n"
            f"<tt>{command}</tt>\n\nThen restart LSMM."
        )
    dialog = Adw.MessageDialog(transient_for=win, heading="Install LOOT?", body=body)
    dialog.set_body_use_markup(True)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("manual", "Install manually")
    if plan.kind == "flatpak":
        dialog.add_response("install", "Install")
        dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("install")
    else:
        dialog.add_response("copy", "Copy Commands")
        dialog.set_default_response("copy")
    dialog.set_close_response("cancel")

    def on_response(_dialog, response):
        if response == "install":
            do_install_loot(win)
        elif response == "manual":
            desktop.open_uri(LOOT_WEBSITE)
        elif response == "copy":
            try:
                win.get_display().get_clipboard().set(plan.command)
                win._toast("Commands copied to clipboard")
            except Exception:  # noqa: BLE001 - clipboard is a convenience
                pass

    dialog.connect("response", on_response)
    dialog.present()


def do_install_loot(win) -> None:
    """Install LOOT via Flatpak in the background, then enable sorting."""
    install_btn = getattr(win, "_loot_install_btn", None)
    if install_btn is not None:
        install_btn.set_sensitive(False)
        install_btn.set_label("Installing LOOT…")

    def finish(command, error):
        if install_btn is not None:
            install_btn.set_sensitive(True)
        if error is None:
            win._loot_cmd = command
            win._toast("LOOT installed — you can sort the load order now")
        else:
            win._toast(f"LOOT installation failed: {error}")
        update_loot_buttons(win)
        return False

    def run():
        try:
            command = install_loot_flatpak()
        except Exception as error:  # noqa: BLE001 - shown to the user
            _glib().idle_add(finish, None, error)
            return
        _glib().idle_add(finish, command, None)

    threading.Thread(target=run, daemon=True).start()


def do_sort_with_loot(win) -> None:
    """Run LOOT sort in a background thread; refresh load order on success."""
    if not loot_sort_available(win.engine):
        return

    def run():
        try:
            sort_with_loot(win.engine.profile, win.engine.paths.game_root)
            _glib().idle_add(win._refresh_load_order)
        except Exception as e:
            _glib().idle_add(win._toast, f"LOOT sort failed: {e}")

    threading.Thread(target=run, daemon=True).start()


def move_plugin(win, dragged_name: str, target_name: str):
    order = _get_order(win)
    if dragged_name not in order or target_name not in order or dragged_name == target_name:
        return
    order.remove(dragged_name)
    order.insert(order.index(target_name), dragged_name)
    _rebuild(win, order)


def step_plugin(win, name: str, delta: int):
    order = _get_order(win)
    if name not in order:
        return
    idx = order.index(name)
    new_idx = max(0, min(len(order) - 1, idx + delta))
    if new_idx == idx:
        return
    order.pop(idx)
    order.insert(new_idx, name)
    _rebuild(win, order)
