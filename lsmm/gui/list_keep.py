"""Keep a rebuilt Gtk.ListBox where the user left it.

Lists like the mod list are rebuilt from scratch on every refresh. Without
help, removing the focused row (the one whose Uninstall button was just
clicked) sends the keyboard focus to the top of the list, and the scrolled
window follows it there. With 100+ mods that loses the user's place.

``snapshot`` records the scroll position and the row the user was on before
the rows are removed; ``restore`` puts the scroll position back and selects
(and focuses, if the list had focus) the same row or, when it is gone, its
nearest surviving neighbour.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

KeyFn = Callable[[Gtk.ListBoxRow], "str | None"]


@dataclass
class ListPosition:
    scroll: float = 0.0
    keys: list = field(default_factory=list)  # row keys in their old order
    anchor: "str | None" = None  # the row the user was on
    focused: bool = False


def _rows(listbox: Gtk.ListBox):
    row = listbox.get_first_child()
    while row is not None:
        if isinstance(row, Gtk.ListBoxRow):
            yield row
        row = row.get_next_sibling()


def _vadjustment(listbox: Gtk.ListBox):
    scrolled = listbox.get_ancestor(Gtk.ScrolledWindow)
    return scrolled.get_vadjustment() if scrolled is not None else None


def _focused_row(listbox: Gtk.ListBox):
    root = listbox.get_root()
    focus = root.get_focus() if root is not None else None
    if focus is None or (focus is not listbox and not focus.is_ancestor(listbox)):
        return None
    if isinstance(focus, Gtk.ListBoxRow):
        return focus
    return focus.get_ancestor(Gtk.ListBoxRow)


def snapshot(listbox: Gtk.ListBox, key: KeyFn) -> ListPosition:
    """Record where the user is in ``listbox`` before its rows are rebuilt."""
    adj = _vadjustment(listbox)
    pos = ListPosition(scroll=adj.get_value() if adj is not None else 0.0)
    pos.keys = [key(row) for row in _rows(listbox)]
    selected = listbox.get_selected_row()
    focused = _focused_row(listbox)
    anchor_row = selected if selected is not None else focused
    if anchor_row is not None:
        pos.anchor = key(anchor_row)
        pos.focused = focused is not None
    if focused is not None:
        # Park the focus on the list itself so that removing the focused row
        # does not hand it to the first row (which scrolls to the top).
        listbox.grab_focus()
    return pos


def _pick(pos: ListPosition, rows: dict):
    """The anchor row, else the next surviving row after it, else the one before."""
    if pos.anchor is None:
        return None
    if pos.anchor in rows:
        return rows[pos.anchor]
    try:
        index = pos.keys.index(pos.anchor)
    except ValueError:
        return None
    for name in pos.keys[index + 1:]:
        if name in rows:
            return rows[name]
    for name in reversed(pos.keys[:index]):
        if name in rows:
            return rows[name]
    return None


def restore(listbox: Gtk.ListBox, pos: ListPosition, key: KeyFn) -> None:
    """Put the scroll position and the selected/focused row back after a rebuild."""
    rows = {}
    for row in _rows(listbox):
        name = key(row)
        if name is not None and row.get_child_visible() and name not in rows:
            rows[name] = row
    target = _pick(pos, rows)
    if target is not None and listbox.get_selection_mode() != Gtk.SelectionMode.NONE:
        listbox.select_row(target)
    if target is not None and pos.focused:
        # The new row has no size yet; letting the viewport scroll to it now
        # would jump to a wrong place. The scroll value is restored below.
        viewport = listbox.get_parent()
        if isinstance(viewport, Gtk.Viewport) and viewport.get_scroll_to_focus():
            viewport.set_scroll_to_focus(False)
            target.grab_focus()
            viewport.set_scroll_to_focus(True)
        else:
            target.grab_focus()

    adj = _vadjustment(listbox)
    if adj is None:
        return
    adj.set_value(pos.scroll)

    # The new rows get their size at the next layout, which may clamp or move
    # the value again; put it back once the list has been laid out.
    def again():
        if listbox.get_root() is not None:
            adj.set_value(min(pos.scroll, max(0.0, adj.get_upper() - adj.get_page_size())))
        return GLib.SOURCE_REMOVE

    GLib.idle_add(again, priority=GLib.PRIORITY_LOW)
