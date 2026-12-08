"""Small button helpers shared by the GUI."""

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk


def icon_label_button(label: str, icon_name: str) -> Gtk.Button:
    """A button showing a symbolic icon next to its label.

    The label stays readable through ``button_label`` so tests and callers do
    not depend on the child widget.
    """
    btn = Gtk.Button()
    content = Adw.ButtonContent(label=label, icon_name=icon_name)
    content.set_use_underline(False)
    btn.set_child(content)
    return btn


def button_label(btn: Gtk.Button) -> str | None:
    """The visible text of a plain or icon+label button."""
    child = btn.get_child()
    if isinstance(child, Adw.ButtonContent):
        return child.get_label()
    return btn.get_label()
