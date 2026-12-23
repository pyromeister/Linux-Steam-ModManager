"""
GTK4 + libadwaita GUI for Linux Steam ModManager.
Entry point: ModManagerApp wraps ModManagerWindow.
"""

import signal
import sys
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Gio


def _install_log_filter() -> None:
    # Suppress the "gtk-application-prefer-dark-theme" warning that fires when
    # the system gtk-4.0/settings.ini still contains that deprecated key.
    # This app uses AdwStyleManager correctly; the warning is a false positive.
    def _filter(domain, level, message, data):
        if "gtk-application-prefer-dark-theme" not in (message or ""):
            GLib.log_default_handler(domain, level, message, None)
    GLib.log_set_handler("Adwaita", GLib.LogLevelFlags.LEVEL_WARNING, _filter, None)


ROOT = Path(__file__).parent.parent.parent

from lsmm.gui.window import ModManagerWindow


def _setup_logging() -> None:
    from lsmm.core.logsetup import setup_logging
    setup_logging()


_SCHEMES = {
    "dark": Adw.ColorScheme.FORCE_DARK,
    "light": Adw.ColorScheme.FORCE_LIGHT,
    "system": Adw.ColorScheme.DEFAULT,
}


def apply_appearance(value: str) -> None:
    """Set dark, light or the system's colour scheme (Settings › Appearance)."""
    Adw.StyleManager.get_default().set_color_scheme(_SCHEMES.get(value, Adw.ColorScheme.FORCE_DARK))


# ── Application ───────────────────────────────────────────────────────────────

class ModManagerApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id="io.github.pyromeister.lsmm",
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self._window: ModManagerWindow | None = None
        self._pending_nxm_for_activate: str | None = None
        self._light_surfaces = None
        self.connect("activate", self._on_activate)
        self.connect("command-line", self._on_command_line)

    def _on_activate(self, app):
        from lsmm.core.config import get_appearance
        apply_appearance(get_appearance())
        if self._light_surfaces is None:
            from lsmm.gui.accent import LightSurfaces
            self._light_surfaces = LightSurfaces()
        assets_dir = ROOT / "assets"
        css_file = assets_dir / "style.css"
        if not css_file.exists():
            # Flatpak (/app) and distribution packages (/usr)
            css_file = Path(sys.prefix) / "share/lsmm/style.css"
            if not css_file.exists():
                css_file = Path("/app/share/lsmm/style.css")
        if assets_dir.exists():
            display = Gdk.Display.get_default()
            Gtk.IconTheme.get_for_display(display).add_search_path(str(assets_dir))
        else:
            display = Gdk.Display.get_default()
        if css_file.exists():
            provider = Gtk.CssProvider()
            provider.load_from_path(str(css_file))
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        if self._window is None:
            self._window = ModManagerWindow(app, pending_nxm=self._pending_nxm_for_activate)
            self._pending_nxm_for_activate = None
            self._window.set_icon_name("lsmm")
            self._window.connect("close-request", lambda _: self.quit() or True)
        self._window.present()

    def _on_command_line(self, app, command_line):
        args = command_line.get_arguments()
        nxm_url = next((a for a in args[1:] if a.lower().startswith("nxm://")), None)
        already_running = self._window is not None
        if not already_running:
            self._pending_nxm_for_activate = nxm_url
        self.activate()
        # Only call handle_nxm_url if the window was already open — otherwise
        # _pending_nxm_for_activate handles it to avoid processing the URL twice.
        if nxm_url and already_running and self._window:
            self._window.handle_nxm_url(nxm_url)
        return 0


def main():
    _setup_logging()
    _install_log_filter()
    app = ModManagerApp()
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, app.quit)
    sys.exit(app.run(sys.argv))
