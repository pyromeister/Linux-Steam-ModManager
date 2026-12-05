""""Details" dialog for a failed operation (issue #73)."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk


def details_text(entry) -> str:
    header = entry.summary()
    return f"{header}\n\n{entry.details}" if entry.details else header


def show_details_dialog(window, entry) -> Adw.MessageDialog:
    """Show what went wrong, with the full error and log lines in an expander."""
    dialog = Adw.MessageDialog(
        transient_for=window,
        heading=f"{entry.action} failed: {entry.target}",
        body=entry.message or "The operation did not complete.",
    )
    if entry.details:
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_monospace(True)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.get_buffer().set_text(entry.details)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(240)
        scroll.set_min_content_width(560)
        scroll.set_child(view)
        expander = Gtk.Expander(label="Show details")
        expander.set_child(scroll)
        dialog.set_extra_child(expander)
        dialog._details_expander = expander  # for tests
    dialog.add_response("copy", "Copy to Clipboard")
    dialog.add_response("close", "Close")
    dialog.set_default_response("close")
    dialog.set_close_response("close")

    def on_response(_d, response):
        if response == "copy":
            copy_to_clipboard(details_text(entry))
            window._toast("Error details copied")

    dialog.connect("response", on_response)
    dialog.present()
    return dialog


def copy_to_clipboard(text: str) -> None:
    display = Gdk.Display.get_default()
    if display is not None:
        display.get_clipboard().set(text)
