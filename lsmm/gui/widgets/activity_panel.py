"""Activity tab: what happened in this session (issue #74)."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from lsmm.core.activity import ACTIVITY, ERROR, OK, WARNING

_ICONS = {
    OK: ("emblem-ok-symbolic", "success"),
    WARNING: ("dialog-warning-symbolic", "warning"),
    ERROR: ("dialog-error-symbolic", "error"),
}


def build_activity_tab(win) -> Gtk.Widget:
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

    header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    header.set_margin_start(12)
    header.set_margin_end(12)
    header.set_margin_top(12)
    header.set_margin_bottom(8)
    title = Gtk.Label(label="Activity (this session)")
    title.add_css_class("heading")
    title.set_hexpand(True)
    title.set_xalign(0)
    header.append(title)
    clear_btn = Gtk.Button(label="Clear")
    clear_btn.add_css_class("flat")
    header.append(clear_btn)
    panel.append(header)

    win._activity_empty = Gtk.Label(label="Nothing happened yet. Installs, uninstalls and updates show up here.")
    win._activity_empty.add_css_class("dim-label")
    win._activity_empty.set_wrap(True)
    win._activity_empty.set_vexpand(True)
    panel.append(win._activity_empty)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_vexpand(True)
    win._activity_list = Gtk.ListBox()
    win._activity_list.set_selection_mode(Gtk.SelectionMode.NONE)
    win._activity_list.add_css_class("boxed-list")
    win._activity_list.set_margin_start(12)
    win._activity_list.set_margin_end(12)
    win._activity_list.set_margin_bottom(12)
    scroll.set_child(win._activity_list)
    panel.append(scroll)
    win._activity_scroll = scroll

    def clear(_btn):
        ACTIVITY.clear()
        refresh_activity(win)

    clear_btn.connect("clicked", clear)

    # Entries may be added from worker threads: hop to the main loop.
    def on_entry(_entry):
        GLib.idle_add(refresh_activity, win)

    ACTIVITY.subscribe(on_entry)
    win._activity_listener = on_entry
    if isinstance(win, Gtk.Widget):
        win.connect("destroy", lambda *_: ACTIVITY.unsubscribe(on_entry))
    refresh_activity(win)
    return panel


def make_activity_row(win, entry) -> Adw.ActionRow:
    row = Adw.ActionRow()
    row.set_title(GLib.markup_escape_text(f"{entry.action}: {entry.target}"))
    parts = [f"{entry.time:%H:%M:%S}"]
    if entry.game:
        parts.append(entry.game)
    if entry.message:
        parts.append(entry.message)
    row.set_subtitle(GLib.markup_escape_text(" · ".join(parts)))
    row.set_subtitle_lines(2)
    icon_name, css = _ICONS.get(entry.status, _ICONS[OK])
    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.add_css_class(css)
    row.add_prefix(icon)
    if entry.status == ERROR:
        row.add_css_class("error")
    if entry.details:
        btn = Gtk.Button(label="Details")
        btn.set_valign(Gtk.Align.CENTER)
        btn.add_css_class("flat")

        def open_details(_b, e=entry):
            from lsmm.gui.dialogs.details import show_details_dialog
            show_details_dialog(win, e)

        btn.connect("clicked", open_details)
        row.add_suffix(btn)
    row._entry_id = entry.id
    return row


def refresh_activity(win) -> bool:
    while child := win._activity_list.get_first_child():
        win._activity_list.remove(child)
    entries = ACTIVITY.entries()
    for entry in entries:
        win._activity_list.append(make_activity_row(win, entry))
    win._activity_empty.set_visible(not entries)
    win._activity_scroll.set_visible(bool(entries))
    return GLib.SOURCE_REMOVE
