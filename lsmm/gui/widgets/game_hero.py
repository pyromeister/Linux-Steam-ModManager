"""Header band of the selected game: Steam art, name, status, Launch (#156)."""

from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Gio, Gtk, Pango

from lsmm.gui.widgets.buttons import icon_label_button

HERO_HEIGHT = 168


class _BandPicture(Gtk.Picture):
    """A picture that fills the band's width but never grows its height.

    A plain Gtk.Picture asks for the image's natural height, which would
    make the header as tall as the artwork.
    """

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.VERTICAL:
            return HERO_HEIGHT, HERO_HEIGHT, -1, -1
        return 0, 0, -1, -1


class GameHero(Gtk.Overlay):
    def __init__(self):
        super().__init__()
        self.add_css_class("game-hero")
        self.set_size_request(-1, HERO_HEIGHT)
        self.set_overflow(Gtk.Overflow.HIDDEN)

        self.picture = _BandPicture()
        self.picture.set_content_fit(Gtk.ContentFit.COVER)
        self.picture.set_can_shrink(True)
        self.picture.set_hexpand(True)
        self.picture.set_alternative_text("")
        self.set_child(self.picture)

        scrim = Gtk.Box()
        scrim.add_css_class("game-hero-scrim")
        scrim.set_can_target(False)
        self.add_overlay(scrim)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        bar.set_valign(Gtk.Align.END)
        bar.set_margin_start(24)
        bar.set_margin_end(24)
        bar.set_margin_bottom(18)
        self.add_overlay(bar)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        text.set_hexpand(True)
        text.set_valign(Gtk.Align.END)
        bar.append(text)

        self.title = Gtk.Label()
        self.title.add_css_class("game-hero-title")
        self.title.set_xalign(0)
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        text.append(self.title)

        meta = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        text.append(meta)

        self.count_label = Gtk.Label()
        self.count_label.add_css_class("game-hero-meta")
        meta.append(self.count_label)

        self.profile_menu = Gio.Menu()
        self.profile_btn = Gtk.MenuButton()
        self.profile_btn.set_label("No profile")
        self.profile_btn.set_always_show_arrow(True)
        self.profile_btn.set_menu_model(self.profile_menu)
        self.profile_btn.set_tooltip_text("Load a profile")
        self.profile_btn.add_css_class("game-hero-pill")
        meta.append(self.profile_btn)

        self.engine_label = Gtk.Label()
        self.engine_label.add_css_class("game-hero-meta")
        self.engine_label.set_ellipsize(Pango.EllipsizeMode.END)
        meta.append(self.engine_label)

        self.launch_btn = icon_label_button("Launch", "media-playback-start-symbolic")
        self.launch_btn.add_css_class("suggested-action")
        self.launch_btn.add_css_class("pill")
        self.launch_btn.set_valign(Gtk.Align.END)
        self.launch_btn.set_tooltip_text("Launch game via Steam")
        self.launch_btn.set_sensitive(False)
        bar.append(self.launch_btn)

        self._art_path: Path | None = None

    def set_game(self, name: str) -> None:
        self.title.set_label(name)
        self.update_property([Gtk.AccessibleProperty.LABEL], [name])

    def set_art(self, path: Path | None) -> None:
        """Show the Steam art, or the plain band when there is none."""
        self._art_path = path
        if path is None:
            self.picture.set_paintable(None)
            self.add_css_class("no-art")
        else:
            self.picture.set_filename(str(path))
            self.remove_css_class("no-art")

    def set_counts(self, total: int, active: int) -> None:
        if total == 0:
            self.count_label.set_label("No mods yet")
        else:
            noun = "mod" if total == 1 else "mods"
            self.count_label.set_label(f"{total} {noun}, {active} on")

    def set_profiles(self, names: list[str], active: str | None, changed: bool = False) -> None:
        self.profile_menu.remove_all()
        for name in names:
            item = Gio.MenuItem.new(name, None)
            item.set_action_and_target_value("win.load-profile", _variant(name))
            self.profile_menu.append_item(item)
        if active:
            self.profile_btn.set_label(f"Profile: {active}{' (changed)' if changed else ''}")
        else:
            self.profile_btn.set_label("No profile")

    def set_engine_status(self, text: str) -> None:
        self.engine_label.set_label(text)
        self.engine_label.set_visible(bool(text))


def _variant(value: str):
    from gi.repository import GLib
    return GLib.Variant.new_string(value)
