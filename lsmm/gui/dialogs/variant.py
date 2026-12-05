"""Pick one of several alternative versions shipped in one archive."""
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango


def variant_summary(archive_name: str, variants: list[str]) -> str:
    return (f"<b>{GLib.markup_escape_text(archive_name)}</b> contains "
            f"{len(variants)} alternative versions. Only one can be installed. "
            "The mod page on Nexus usually explains the difference.")


def _variant_list(variants: list[str], selected: list) -> Gtk.ScrolledWindow:
    """Radio buttons in a scrolled box, so long lists fit a Steam Deck screen."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    group = None
    for index, name in enumerate(variants):
        button = Gtk.CheckButton()
        label = Gtk.Label(label=name, xalign=0)
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        button.set_child(label)
        if group is None:
            group = button
            button.set_active(True)
        else:
            button.set_group(group)

        def on_toggled(btn, value=name):
            if btn.get_active():
                selected[0] = value
        button.connect("toggled", on_toggled)
        box.append(button)
    selected[0] = variants[0] if variants else None
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_max_content_height(300)
    scroll.set_propagate_natural_height(True)
    scroll.set_child(box)
    return scroll


def show_variant_dialog(window, variants: list[str], archive_name: str,
                        event: threading.Event, result: list):
    selected = [None]
    dialog = Adw.MessageDialog(
        transient_for=window,
        heading="Choose a Version",
        body=variant_summary(archive_name, variants),
    )
    dialog.set_body_use_markup(True)
    dialog.set_extra_child(_variant_list(variants, selected))
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("install", "Install")
    dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("install")

    def on_response(_dialog, response):
        result[0] = selected[0] if response == "install" else None
        event.set()

    dialog.connect("response", on_response)
    dialog.present()
    return False
