"""Small window that stays open while "Step by Step" walks through a modpack."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, GLib, Gtk, Pango

from lsmm.gui.handlers import modpack

SCAN_SECONDS = 3


def start(window, mods: list, game_domain: str, api_key: str, kind: str = "modpack"):
    """Start the guided flow and show its window. Returns the session.

    ``kind`` is "modpack" (install missing mods) or "update" (install newer files).
    """
    guide = _GuideWindow(window, kind)
    session = modpack.start_guided(window, mods, game_domain, api_key,
                                   on_update=lambda s: GLib.idle_add(guide.refresh, s), kind=kind)
    guide.attach(session)
    return session


class _GuideWindow(Adw.Window):
    def __init__(self, parent, kind: str = "modpack"):
        super().__init__(transient_for=parent, modal=False)
        self.kind = kind
        self.set_title("Update Step by Step" if kind == "update" else "Modpack Step by Step")
        self.set_default_size(420, -1)
        self.set_resizable(False)
        self.session = None
        self._folder = modpack.downloads_dir()

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("start", "end", "top", "bottom"):
            getattr(box, f"set_margin_{side}")(16)

        self.progress = Gtk.Label(xalign=0)
        self.progress.add_css_class("heading")
        box.append(self.progress)

        self.name = Gtk.Label(xalign=0)
        self.name.set_ellipsize(Pango.EllipsizeMode.END)
        box.append(self.name)

        hint = Gtk.Label(xalign=0, wrap=True)
        hint.add_css_class("dim-label")
        hint.set_text(
            "On Nexus, click “Mod Manager Download” (free accounts: then “Slow download”). "
            f"LSMM {'updates' if kind == 'update' else 'installs'} it and opens the next mod. "
            "A manual download saved to "
            f"{self._folder} is picked up as well."
        )
        box.append(hint)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        buttons.set_margin_top(8)
        self.stop_btn = Gtk.Button(label="Stop")
        self.stop_btn.connect("clicked", lambda _b: self.session and self.session.stop())
        self.skip_btn = Gtk.Button(label="Skip")
        self.skip_btn.connect("clicked", lambda _b: self.session and self.session.skip())
        self.open_btn = Gtk.Button(label="Open Again")
        self.open_btn.add_css_class("suggested-action")
        self.open_btn.connect("clicked", lambda _b: self.session and self.session.reopen())
        for b in (self.stop_btn, self.skip_btn, self.open_btn):
            buttons.append(b)
        box.append(buttons)

        view.set_content(box)
        self.set_content(view)
        self.connect("close-request", self._on_close)

    def attach(self, session):
        self.session = session
        self.refresh(session)
        if session.active:
            self.present()
            GLib.timeout_add_seconds(SCAN_SECONDS, self._scan)

    def _scan(self):
        if not self.session or not self.session.active:
            return GLib.SOURCE_REMOVE
        self.session.scan_downloads(self._folder)
        return GLib.SOURCE_CONTINUE

    def refresh(self, session):
        if session is not self.session:
            return GLib.SOURCE_REMOVE
        if not session.active:
            self.destroy()
            return GLib.SOURCE_REMOVE
        verb = "updated" if self.kind == "update" else "installed"
        self.progress.set_text(f"Mod {session.position} of {session.total} · {session.done} {verb}")
        self.name.set_text((session.current or {}).get("name") or "")
        return GLib.SOURCE_REMOVE

    def _on_close(self, _win):
        session, self.session = self.session, None
        if session and session.active:
            session.stop()
        return False
