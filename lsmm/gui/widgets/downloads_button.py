"""Downloads button in the header bar (#154): what runs, what waits, what just finished.

Downloads and installs used to be visible only in the status line and the
Activity tab. The button shows the same facts in a popover, anywhere in
the app. It starts no download and opens no URL; it can only stop
things: cancel the running download and drop the waiting ones.
"""

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango

from lsmm.core import cancel
from lsmm.core.activity import ACTIVITY, ERROR, WARNING

# Activity entries the popover lists (newest first)
RECENT_ACTIONS = ("Download", "Install", "Update", "Uninstall")
RECENT_LIMIT = 5

_STATUS_ICON = {
    ERROR: "dialog-error-symbolic",
    WARNING: "dialog-warning-symbolic",
}


def _pending() -> int:
    from lsmm.gui.handlers import nxm
    return nxm.pending()


def _clear_queue() -> int:
    from lsmm.gui.handlers import nxm
    return nxm.clear_queue()


def _cancel_current() -> bool:
    from lsmm.gui.handlers import nxm
    return nxm.cancel_current()


def button_text(waiting: int) -> str:
    if waiting:
        return f"Downloads ({waiting})"
    return "Downloads"


def recent_entries(limit: int = RECENT_LIMIT) -> list:
    return [e for e in ACTIVITY.entries() if e.action in RECENT_ACTIONS][:limit]


class DownloadsButton(Gtk.MenuButton):
    def __init__(self, win):
        super().__init__()
        self._win = win
        self._content = Adw.ButtonContent(label="Downloads", icon_name="folder-download-symbolic")
        self._content.set_use_underline(False)
        self.set_child(self._content)
        self.set_tooltip_text("Downloads and installs")
        self.add_css_class("downloads-button")

        self._popover = Gtk.Popover()
        self._popover.add_css_class("downloads-popover")
        self.set_popover(self._popover)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_size_request(340, -1)
        self._popover.set_child(box)

        self._now_label = Gtk.Label()
        self._now_label.set_xalign(0)
        self._now_label.set_wrap(True)
        self._now_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        box.append(self._now_label)

        progress_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._progress = Gtk.ProgressBar()
        self._progress.set_hexpand(True)
        self._progress.set_valign(Gtk.Align.CENTER)
        progress_box.append(self._progress)
        self._cancel_btn = Gtk.Button(label="Cancel")
        self._cancel_btn.add_css_class("destructive-action")
        self._cancel_btn.set_tooltip_text(
            "Stop the running download and delete the partial file. "
            "Waiting downloads go on; an install that already started finishes.")
        self._cancel_btn.connect("clicked", self._on_cancel)
        progress_box.append(self._cancel_btn)
        box.append(progress_box)

        queue_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._queue_label = Gtk.Label()
        self._queue_label.set_xalign(0)
        self._queue_label.set_hexpand(True)
        self._queue_label.add_css_class("dim-label")
        queue_box.append(self._queue_label)
        self._clear_btn = Gtk.Button(label="Clear Queue")
        self._clear_btn.add_css_class("flat")
        self._clear_btn.set_tooltip_text("Drop the waiting downloads; the running one finishes")
        self._clear_btn.connect("clicked", self._on_clear)
        queue_box.append(self._clear_btn)
        self._queue_box = queue_box
        box.append(queue_box)

        recent_title = Gtk.Label(label="Recent")
        recent_title.set_xalign(0)
        recent_title.add_css_class("heading")
        box.append(recent_title)
        self._recent = Gtk.ListBox()
        self._recent.set_selection_mode(Gtk.SelectionMode.NONE)
        self._recent.add_css_class("boxed-list")
        box.append(self._recent)
        self._recent_empty = Gtk.Label(label="No downloads or installs yet in this session.")
        self._recent_empty.set_xalign(0)
        self._recent_empty.set_wrap(True)
        self._recent_empty.add_css_class("dim-label")
        box.append(self._recent_empty)

        show_all = Gtk.Button(label="Show All Activity")
        show_all.add_css_class("flat")
        show_all.connect("clicked", self._on_show_all)
        box.append(show_all)

        self._popover.connect("show", lambda *_: self.refresh())
        win.status_label.connect("notify::label", lambda *_: self.refresh())
        win.progress_bar.connect("notify::fraction", lambda *_: self._sync_progress())
        win.progress_bar.connect("notify::visible", lambda *_: self.refresh())

        def on_entry(_entry):
            GLib.idle_add(self._refresh_once)

        def on_cancel_state():
            GLib.idle_add(self._refresh_once)

        ACTIVITY.subscribe(on_entry)
        cancel.add_listener(on_cancel_state)
        self.connect("destroy", lambda *_: ACTIVITY.unsubscribe(on_entry))
        self.connect("destroy", lambda *_: cancel.remove_listener(on_cancel_state))
        self.refresh()

    # ── State ────────────────────────────────────────────────────────────────

    def is_busy(self) -> bool:
        label = self._win.status_label.get_label()
        return label not in ("", "Ready") or self._win.progress_bar.get_visible()

    def _refresh_once(self) -> bool:
        self.refresh()
        return GLib.SOURCE_REMOVE

    def _sync_progress(self) -> None:
        self._progress.set_fraction(self._win.progress_bar.get_fraction())

    def refresh(self) -> None:
        busy = self.is_busy()
        waiting = _pending()
        self._content.set_label(button_text(waiting))
        if busy:
            self.add_css_class("busy")
        else:
            self.remove_css_class("busy")

        status = self._win.status_label.get_label()
        self._now_label.set_label(status if busy and status not in ("", "Ready") else "Nothing running")
        if not busy:
            self._now_label.add_css_class("dim-label")
        else:
            self._now_label.remove_css_class("dim-label")
        self._progress.set_visible(self._win.progress_bar.get_visible())
        self._sync_progress()
        self._cancel_btn.set_visible(cancel.active())

        self._queue_label.set_label(f"{waiting} waiting" if waiting else "")
        self._queue_box.set_visible(waiting > 0)

        if self._popover.get_visible():
            self._fill_recent()

    def _fill_recent(self) -> None:
        while child := self._recent.get_first_child():
            self._recent.remove(child)
        entries = recent_entries()
        for entry in entries:
            row = Adw.ActionRow()
            row.set_title(GLib.markup_escape_text(entry.target))
            parts = [f"{entry.time:%H:%M}", entry.action]
            if entry.message:
                parts.append(entry.message)
            row.set_subtitle(GLib.markup_escape_text(", ".join(parts)))
            icon_name = _STATUS_ICON.get(entry.status)
            if icon_name:
                icon = Gtk.Image.new_from_icon_name(icon_name)
                icon.add_css_class("error" if entry.status == ERROR else "warning")
                row.add_prefix(icon)
            self._recent.append(row)
        self._recent.set_visible(bool(entries))
        self._recent_empty.set_visible(not entries)

    # ── Actions ──────────────────────────────────────────────────────────────

    def _on_cancel(self, _btn) -> None:
        # The download stops at its next chunk; it reports itself (toast + Activity).
        _cancel_current()
        self.refresh()

    def _on_clear(self, _btn) -> None:
        dropped = _clear_queue()
        if dropped:
            self._win._toast(f"Removed {dropped} waiting download{'s' if dropped != 1 else ''}")
        self.refresh()

    def _on_show_all(self, _btn) -> None:
        self._popover.popdown()
        self._win.show_activity()
