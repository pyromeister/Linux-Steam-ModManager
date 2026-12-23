"""Help / About dialog for the mod manager."""

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from lsmm.core.desktop import open_uri
from lsmm.core.version import APP_VERSION_DISPLAY


def build_help_panel(win) -> Gtk.ScrolledWindow:
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    outer.add_css_class("help-panel")
    outer.set_margin_top(28)
    outer.set_margin_bottom(24)
    outer.set_margin_start(20)
    outer.set_margin_end(20)

    # App icon
    icon = Gtk.Image.new_from_icon_name("input-gaming-symbolic")
    icon.set_pixel_size(72)
    icon.set_margin_bottom(14)
    outer.append(icon)

    # App name
    name_lbl = Gtk.Label(label="Linux Steam ModManager")
    name_lbl.add_css_class("title-1")
    name_lbl.set_margin_bottom(8)
    outer.append(name_lbl)

    # Version pill
    ver_box = Gtk.Box()
    ver_box.set_halign(Gtk.Align.CENTER)
    ver_box.set_margin_bottom(12)
    ver_box.add_css_class("card")
    ver_lbl = Gtk.Label(label=f"v{APP_VERSION_DISPLAY}")
    ver_lbl.add_css_class("caption")
    ver_lbl.add_css_class("dim-label")
    ver_lbl.set_margin_top(3)
    ver_lbl.set_margin_bottom(3)
    ver_lbl.set_margin_start(10)
    ver_lbl.set_margin_end(10)
    ver_box.append(ver_lbl)
    outer.append(ver_box)

    # Description
    desc_lbl = Gtk.Label(
        label="Native GTK4 mod manager for Steam games on Linux and Steam Deck.\n"
              "Handles download, install, enable/disable and load order."
    )
    desc_lbl.set_wrap(True)
    desc_lbl.set_max_width_chars(48)
    desc_lbl.set_justify(Gtk.Justification.CENTER)
    desc_lbl.add_css_class("help-description")
    desc_lbl.set_margin_bottom(20)
    outer.append(desc_lbl)

    # Link buttons row
    links_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    links_box.set_halign(Gtk.Align.CENTER)
    links_box.set_margin_bottom(28)
    for label, url in [
        ("GitHub", "https://github.com/pyromeister/Linux-Steam-ModManager"),
        ("Wiki", "https://github.com/pyromeister/Linux-Steam-ModManager/wiki"),
        ("Issues", "https://github.com/pyromeister/Linux-Steam-ModManager/issues"),
    ]:
        btn = Gtk.Button(label=label)
        btn.add_css_class("pill")
        _u = url
        btn.connect("clicked", lambda b, u=_u: open_uri(u))
        links_box.append(btn)
    outer.append(links_box)

    # How to use
    how_lbl = Gtk.Label(label="How to use")
    how_lbl.add_css_class("heading")
    how_lbl.set_xalign(0)
    how_lbl.set_margin_bottom(8)
    outer.append(how_lbl)

    how_box = Gtk.ListBox()
    how_box.set_selection_mode(Gtk.SelectionMode.NONE)
    how_box.add_css_class("boxed-list")
    how_box.set_margin_bottom(8)

    for title, subtitle in [
        ("Mods tab",
         "All mods of the game, grouped into frameworks and mods. Use the switch to "
         "enable or disable a mod; the chips filter by state, age or conflicts."),
        ("Load Order tab",
         "Bethesda games, RimWorld and Baldur's Gate 3: drag rows to reorder, then click Save Order. "
         "Sort with LOOT sorts Bethesda plugins automatically."),
        ("Profiles tab",
         "Save the current mod selection as a named profile, load it later, or import "
         "a Nexus collection as a modpack and install its missing mods."),
        ("Engine tab",
         "Install the framework the game needs (script extender, BepInEx, SMAPI, "
         "RED4ext). LSMM shows or sets the Steam launch options it needs."),
        ("Add Mod",
         "Select one or more .zip / .7z / .rar archives. LSMM detects the "
         "structure and puts the files where the game expects them."),
        ("Add Mod › From Nexus Link…",
         "Paste an nxm:// link from the Nexus Mods website. "
         "Requires a free API key (Settings › Nexus Mods)."),
        ("Custom game profiles",
         "Drop a &lt;game&gt;.json file into ~/.config/linux-mod-manager/games/ "
         "to add a game or override a bundled profile."),
    ]:
        row = Adw.ActionRow()
        row.set_title(title)
        row.set_subtitle(subtitle)
        how_box.append(row)

    outer.append(how_box)
    # 720 px keeps the help texts at a readable line length (~90 characters)
    # instead of following the longest subtitle (visual audit 2026-12-09)
    clamp = Adw.Clamp(maximum_size=720, tightening_threshold=600)
    clamp.set_child(outer)
    scroll.set_child(clamp)
    return scroll


def _populate_help_page(page, win):
    about_group = Adw.PreferencesGroup()
    about_group.set_title("About")
    page.add(about_group)

    app_row = Adw.ActionRow()
    app_row.set_title("Linux Steam ModManager")
    app_row.set_subtitle(f"Version {APP_VERSION_DISPLAY} · Mod manager for Steam games on Linux and Steam Deck")
    about_group.add(app_row)

    for label, url in [
        ("GitHub Repository", "https://github.com/pyromeister/Linux-Steam-ModManager"),
        ("Wiki and User Guide", "https://github.com/pyromeister/Linux-Steam-ModManager/wiki"),
        ("Report an Issue", "https://github.com/pyromeister/Linux-Steam-ModManager/issues"),
    ]:
        row = Adw.ActionRow()
        row.set_title(label)
        row.set_activatable(True)
        row.add_suffix(Gtk.Image.new_from_icon_name("adw-external-link-symbolic"))
        _url = url
        row.connect("activated", lambda r, u=_url: open_uri(u))
        about_group.add(row)
