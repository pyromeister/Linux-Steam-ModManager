import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango

MAX_LISTED = 50


UNMANAGED_OWNER = "<unmanaged>"


def conflict_summary(mod_name: str, conflicts: list) -> str:
    name = GLib.markup_escape_text(mod_name)
    unmanaged = sum(1 for _rel, owner in conflicts if owner == UNMANAGED_OWNER)
    managed = len(conflicts) - unmanaged
    if not unmanaged:
        return f"<b>{name}</b> would overwrite {managed} file(s) from other mods:"
    note = (f"{unmanaged} file(s) in the game folder do not belong to any mod in LSMM. "
            "They are backed up first and restored when you uninstall "
            f"<b>{name}</b>.")
    if not managed:
        return f"<b>{name}</b> would overwrite {unmanaged} existing file(s). {note}"
    return (f"<b>{name}</b> would overwrite {managed} file(s) from other mods "
            f"and {unmanaged} existing file(s). {note}")


def _owner_text(owner: str) -> str:
    if owner == UNMANAGED_OWNER:
        return "not managed by LSMM, will be backed up"
    return f"owned by <b>{GLib.markup_escape_text(owner)}</b>"


def conflict_lines(conflicts: list) -> str:
    lines = "\n".join(
        f"• <tt>{GLib.markup_escape_text(rel)}</tt>\n"
        f"   {_owner_text(owner)}"
        for rel, owner in conflicts[:MAX_LISTED]
    )
    if len(conflicts) > MAX_LISTED:
        lines += f"\n… and {len(conflicts) - MAX_LISTED} more"
    return lines


def _conflict_list(conflicts: list) -> Gtk.ScrolledWindow:
    """The file list scrolls, so many or long paths never outgrow a small screen."""
    label = Gtk.Label()
    label.set_markup(conflict_lines(conflicts))
    label.set_wrap(True)
    label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)  # long paths break anywhere
    label.set_xalign(0)
    label.set_selectable(True)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_max_content_height(300)
    scroll.set_propagate_natural_height(True)
    scroll.set_child(label)
    return scroll


def show_conflict_dialog(
    window,
    conflicts: list,
    mod_name: str,
    event: threading.Event,
    result: list,
):
    dialog = Adw.MessageDialog(
        transient_for=window,
        heading="Mod Conflict Detected",
        body=conflict_summary(mod_name, conflicts),
    )
    dialog.set_extra_child(_conflict_list(conflicts))
    dialog.set_body_use_markup(True)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("overwrite", "Install Anyway")
    dialog.set_response_appearance("overwrite", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")

    def on_response(_d, r):
        result[0] = r == "overwrite"
        event.set()

    dialog.connect("response", on_response)
    dialog.present()
