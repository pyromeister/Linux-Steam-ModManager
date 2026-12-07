import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from lsmm.core.nexus import version_key as _version_key, filter_changelogs as _filter_changelogs


def _show_changelog_dialog(parent, mod_name: str, new_ver: str, changelogs: dict, on_confirm):
    dialog = Adw.MessageDialog(
        transient_for=parent,
        heading=f"Update {mod_name}",
        body=f"New version: {new_ver}",
    )

    if changelogs:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        expander = Gtk.Expander(label="Changelog")
        expander.set_expanded(True)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(80)
        scroll.set_max_content_height(240)

        label = Gtk.Label()
        label.set_wrap(True)
        label.set_xalign(0.0)
        label.set_margin_start(8)
        label.set_margin_end(8)
        label.set_margin_top(4)
        label.set_margin_bottom(4)

        text_parts = []
        for ver in sorted(changelogs, key=_version_key, reverse=True):
            text_parts.append(f"<b>{ver}</b>\n{changelogs[ver]}")
        label.set_markup("\n\n".join(text_parts))

        scroll.set_child(label)
        expander.set_child(scroll)
        outer.append(expander)
        dialog.set_extra_child(outer)

    dialog.add_response("cancel", "Cancel")
    dialog.add_response("update", "Update")
    dialog.set_default_response("update")
    dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)

    def on_response(_d, response):
        if response == "update":
            on_confirm()

    dialog.connect("response", on_response)
    dialog.present()


def _fetch_and_confirm(parent, row_data, api_key: str, on_confirm):
    mod_name, _old_fid, new_ver, game_domain, mod_id, new_file_id = row_data[:6]
    installed_version = row_data[6] if len(row_data) > 6 else ""

    spinner = Gtk.Spinner()
    spinner.start()

    loading_dialog = Adw.MessageDialog(
        transient_for=parent,
        heading=f"Loading changelog for {mod_name}…",
    )
    loading_dialog.set_extra_child(spinner)
    loading_dialog.add_response("cancel_load", "Cancel")
    loading_dialog.present()

    cancelled = [False]

    def on_loading_response(_d, response):
        cancelled[0] = True

    loading_dialog.connect("response", on_loading_response)

    def fetch():
        from lsmm.core.nexus import get_mod_changelogs
        changelogs = get_mod_changelogs(game_domain, mod_id, api_key)
        filtered = _filter_changelogs(changelogs, installed_version)

        def show():
            if cancelled[0]:
                return
            loading_dialog.close()
            _show_changelog_dialog(parent, mod_name, new_ver, filtered, on_confirm)

        GLib.idle_add(show)

    threading.Thread(target=fetch, daemon=True).start()


def update_all_label(count: int) -> str:
    """Label of the dialog's bulk button; says exactly how many mods it touches."""
    return f"Update {count} Mod" if count == 1 else f"Update {count} Mods"


def selected_updates(updates: list, selected: list) -> list:
    """The update rows whose checkbox is ticked, in dialog order."""
    return [row for row, on in zip(updates, selected) if on]


# Default size of the update window; it stays resizable and never gets
# bigger than the main window (Steam Deck: 1280x800).
WINDOW_WIDTH = 820
WINDOW_HEIGHT = 640


def _window_size(parent) -> tuple[int, int]:
    width, height = WINDOW_WIDTH, WINDOW_HEIGHT
    try:
        pw, ph = parent.get_width(), parent.get_height()
    except Exception:
        return width, height
    if pw > 0:
        width = min(width, max(pw - 80, 480))
    if ph > 0:
        height = min(height, max(ph - 80, 360))
    return width, height


def show_update_results(window, updates: list, errors: list):
    """Window listing the available updates; returns it (None if nothing to show)."""
    if not updates and not errors:
        window._toast("All Nexus mods are up to date")
        return None

    dialog = Adw.Window(transient_for=window, modal=True)
    dialog.set_title(f"Updates available: {len(updates)}" if updates else "Update Check")
    dialog.set_default_size(*_window_size(window))
    dialog.set_resizable(True)

    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_vexpand(True)

    list_box = Gtk.ListBox()
    list_box.set_selection_mode(Gtk.SelectionMode.NONE)
    list_box.add_css_class("boxed-list")
    for side in ("start", "end", "top", "bottom"):
        getattr(list_box, f"set_margin_{side}")(12)

    from lsmm.core.config import get_nexus_api_key
    api_key = get_nexus_api_key()

    updates = list(updates)
    selected = [True] * len(updates)
    checks: list = []

    update_all_btn = Gtk.Button(label=update_all_label(len(updates)))
    update_all_btn.add_css_class("suggested-action")

    def refresh_button():
        count = sum(selected)
        update_all_btn.set_label(update_all_label(count))
        update_all_btn.set_sensitive(count > 0)

    for index, row_data in enumerate(updates):
        name, new_ver = row_data[0], row_data[2]
        installed = row_data[6] if len(row_data) > 6 else ""
        row = Adw.ActionRow()
        row.set_title(name)
        row.set_subtitle(f"{installed}  →  {new_ver}" if installed else f"→  {new_ver}")

        check = Gtk.CheckButton()
        check.set_active(True)
        check.set_valign(Gtk.Align.CENTER)
        check.set_tooltip_text("Include in the bulk update")
        row.add_prefix(check)
        row.set_activatable_widget(check)
        checks.append(check)

        update_btn = Gtk.Button(label="Update")
        update_btn.set_valign(Gtk.Align.CENTER)

        def on_update_clicked(_btn, rd=row_data):
            def do_update():
                from lsmm.gui.handlers.updates import update_all_async
                update_all_async(window, [rd])

            _fetch_and_confirm(dialog, rd, api_key, do_update)

        update_btn.connect("clicked", on_update_clicked)
        row.add_suffix(update_btn)
        list_box.append(row)

        def on_toggled(btn, i=index):
            selected[i] = btn.get_active()
            refresh_button()

        check.connect("toggled", on_toggled)

    for err in errors:
        row = Adw.ActionRow()
        row.set_title(f"⚠  {err}")
        row.add_css_class("error")
        list_box.append(row)

    scroll.set_child(list_box)
    view.set_content(scroll)

    bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    for side in ("start", "end", "top", "bottom"):
        getattr(bar, f"set_margin_{side}")(12)

    def set_all(active: bool):
        for c in checks:
            c.set_active(active)

    if updates:
        all_btn = Gtk.Button(label="Select All")
        all_btn.connect("clicked", lambda _b: set_all(True))
        none_btn = Gtk.Button(label="Select None")
        none_btn.connect("clicked", lambda _b: set_all(False))
        bar.append(all_btn)
        bar.append(none_btn)

    spacer = Gtk.Box()
    spacer.set_hexpand(True)
    bar.append(spacer)

    close_btn = Gtk.Button(label="Close")
    close_btn.connect("clicked", lambda _b: dialog.close())
    bar.append(close_btn)

    if updates:
        def on_update_all(_btn):
            chosen = selected_updates(updates, selected)
            dialog.close()
            if chosen:
                from lsmm.gui.handlers.updates import update_all_async
                update_all_async(window, chosen)

        update_all_btn.connect("clicked", on_update_all)
        bar.append(update_all_btn)

    view.add_bottom_bar(bar)
    dialog.set_content(view)

    # For tests and callers that drive the window.
    dialog.update_all_btn = update_all_btn
    dialog.update_checks = checks

    dialog.present()
    return dialog
