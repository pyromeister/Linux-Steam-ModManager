"""Optional accent colour per game, taken from its Steam art (#154).

Settings › Appearance › "Game colour as accent". Reads only the image
already on disk; no network.
"""

import logging

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GdkPixbuf, Gtk

from lsmm.core.accent import LIGHT_SURFACES, accent_colors, css_for, dominant_hue, light_text_css

logger = logging.getLogger(__name__)

SAMPLE_SIZE = 48


def image_pixels(path) -> list[tuple[int, int, int]]:
    """The image scaled down to SAMPLE_SIZE², as (r, g, b) tuples."""
    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), SAMPLE_SIZE, SAMPLE_SIZE, False)
    data = pixbuf.get_pixels()
    n, stride = pixbuf.get_n_channels(), pixbuf.get_rowstride()
    out = []
    for y in range(pixbuf.get_height()):
        row = y * stride
        for x in range(pixbuf.get_width()):
            i = row + x * n
            out.append((data[i], data[i + 1], data[i + 2]))
    return out


class GameAccent:
    """Holds one CSS provider; ``set_art`` swaps the accent, ``None`` resets it."""

    def __init__(self):
        self._provider = Gtk.CssProvider()
        self._installed = False
        self._hue = None
        self.enabled = True
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self._apply())

    @property
    def hue(self):
        return self._hue

    def set_art(self, path) -> None:
        self._hue = None
        if path is not None:
            try:
                self._hue = dominant_hue(image_pixels(path))
            except Exception as e:  # noqa: BLE001 - a broken image keeps the default accent
                logger.debug("No accent from %s: %s", path, e)
        self._apply()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self._apply()

    def css(self) -> str:
        if not self.enabled or self._hue is None:
            return ""
        hue, sat = self._hue
        dark = Adw.StyleManager.get_default().get_dark()
        return css_for(accent_colors(hue, sat, dark), _has_custom_properties())

    def _apply(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        css = self.css()
        if not css:
            if self._installed:
                Gtk.StyleContext.remove_provider_for_display(display, self._provider)
                self._installed = False
            return
        _load_css(self._provider, css)
        if not self._installed:
            Gtk.StyleContext.add_provider_for_display(
                display, self._provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
            )
            self._installed = True


class LightSurfaces:
    """Slightly grey surfaces in the light scheme; nothing changes in dark."""

    def __init__(self):
        self._provider = Gtk.CssProvider()
        css = css_for(LIGHT_SURFACES, _has_custom_properties())
        if _has_custom_properties():
            css += light_text_css()
        else:  # no :root variables before GTK 4.16
            css += "\n".join(line for line in light_text_css().splitlines() if not line.startswith(":root"))
        _load_css(self._provider, css)
        self._installed = False
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.apply())
        self.apply()

    @property
    def active(self) -> bool:
        return self._installed

    def apply(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        want = not Adw.StyleManager.get_default().get_dark()
        if want and not self._installed:
            Gtk.StyleContext.add_provider_for_display(
                display, self._provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        elif not want and self._installed:
            Gtk.StyleContext.remove_provider_for_display(display, self._provider)
        self._installed = want


def _has_custom_properties() -> bool:
    return (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 16)


def _load_css(provider: Gtk.CssProvider, css: str) -> None:
    try:
        provider.load_from_string(css)  # GTK 4.12+
    except AttributeError:
        provider.load_from_data(css, -1)
