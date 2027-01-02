import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gtk, Pango

from lsmm.core import mod_age
from lsmm.core.desktop import open_uri, quiet_link_button


GROUP_FRAMEWORKS = "frameworks"
GROUP_MODS = "mods"
GROUP_UNMANAGED = "unmanaged"

GROUP_TITLES = {
    GROUP_FRAMEWORKS: "Frameworks",
    GROUP_MODS: "Mods",
    GROUP_UNMANAGED: "Found in the game folder",
}
GROUP_ORDER = (GROUP_FRAMEWORKS, GROUP_MODS, GROUP_UNMANAGED)


def mod_group(mod: dict) -> str:
    kind = mod.get("kind")
    if kind in ("framework", "se_plugin"):
        return GROUP_FRAMEWORKS
    if kind == "unmanaged":
        return GROUP_UNMANAGED
    return GROUP_MODS


def mod_subtitle(mod: dict) -> str:
    """Second line of a mod row: what it is, or version, size and date."""
    kind = mod.get("kind")
    if kind == "framework":
        base = "Framework, not tracked by LSMM" if mod.get("untracked") else "Framework"
        date = "" if mod.get("untracked") else mod_age.date_label(mod)
        return f"{base}, {date}" if date else base
    if kind == "se_plugin":
        return "Script extender plugin"
    if kind == "unmanaged":
        return "Not installed by LSMM"
    nexus = mod.get("nexus") or {}
    parts = []
    version = nexus.get("version")
    if version:
        parts.append(f"v{str(version).lstrip('v')}")
    size_kb = nexus.get("size_kb")
    if size_kb:
        mb = size_kb / 1024
        parts.append(f"{mb:.1f} MB" if mb >= 0.1 else "< 0.1 MB")
    date = mod_age.date_label(mod)
    if date:
        parts.append(date)
    return ", ".join(parts)


def nexus_url(mod: dict) -> str | None:
    nexus = mod.get("nexus") or {}
    mod_id, domain = nexus.get("mod_id"), nexus.get("game_domain")
    if mod_id and domain:
        return f"https://www.nexusmods.com/{domain}/mods/{mod_id}"
    return None


class ModRow(Gtk.ListBoxRow):
    """One installed mod: name, version line, update button, on/off switch, menu.

    Handlers capture plain values (the mod name, callbacks), never the row
    itself, so a rebuilt list frees its old rows (#144).
    """

    def __init__(self, mod: dict, on_toggle, *, update_version: str | None = None,
                 on_update=None, on_uninstall=None, on_select=None,
                 conflict: str = "", conflict_tip: str = ""):
        super().__init__()
        self.mod_name = mod["name"]
        self.group = mod_group(mod)
        self.is_active = bool(mod["active"])
        self.has_update = bool(update_version)
        self.has_problem = bool(conflict) and isinstance(conflict, str)
        self.date, _kind = mod_age.mod_date(mod)
        self.is_old = self.group != GROUP_UNMANAGED and mod_age.is_old(mod)
        self.add_css_class("mod-row")

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.set_margin_start(14)
        box.set_margin_end(8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        self.set_child(box)

        name = mod["name"]
        # Selection mode (#159): a check box in front, hidden until needed
        self.selectable = on_select is not None and not (self.group == GROUP_FRAMEWORKS and self.is_active)
        self._select = Gtk.CheckButton()
        self._select.set_valign(Gtk.Align.CENTER)
        self._select.set_visible(False)
        self._select.update_property([Gtk.AccessibleProperty.LABEL], [f"Select {name}"])
        if on_select is not None:
            self._select.connect("toggled", lambda b: on_select(name, b.get_active()))
        box.append(self._select)

        label_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        label_box.set_hexpand(True)
        label_box.set_valign(Gtk.Align.CENTER)
        box.append(label_box)

        self._title = Gtk.Label(label=mod["name"])
        self._title.set_xalign(0)
        self._title.set_ellipsize(Pango.EllipsizeMode.END)
        label_box.append(self._title)
        self._suffixes: list[Gtk.Widget] = []

        subtitle = mod_subtitle(mod)
        if subtitle:
            sub = Gtk.Label(label=subtitle)
            sub.set_xalign(0)
            sub.set_ellipsize(Pango.EllipsizeMode.END)
            sub.add_css_class("dim-label")
            sub.add_css_class("caption")
            tip = mod_age.date_tooltip(mod)
            if tip:
                sub.set_tooltip_text(tip)
            label_box.append(sub)

        if self.has_problem:
            # Conflict hint (#154): this mod shares files with another one
            hint = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            hint.add_css_class("warning")
            hint.add_css_class("mod-conflict")
            icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
            icon.set_pixel_size(12)
            hint.append(icon)
            self.conflict_label = Gtk.Label(label=conflict)
            self.conflict_label.set_xalign(0)
            self.conflict_label.set_ellipsize(Pango.EllipsizeMode.END)
            self.conflict_label.add_css_class("caption")
            hint.append(self.conflict_label)
            if isinstance(conflict_tip, str) and conflict_tip:
                hint.set_tooltip_text(conflict_tip)
            label_box.append(hint)

        if self.is_old:
            old = Gtk.Label(label="Old")
            old.add_css_class("old-badge")
            old.add_css_class("caption")
            old.set_valign(Gtk.Align.CENTER)
            old.set_tooltip_text(mod_age.date_tooltip(mod))
            box.append(old)
            self._suffixes.append(old)

        if update_version and on_update is not None:
            pill = Gtk.Button(label=f"Update to {str(update_version).lstrip('v')}")
            pill.add_css_class("pill")
            pill.add_css_class("update-pill")
            pill.set_valign(Gtk.Align.CENTER)
            pill.set_tooltip_text(f"Install the newer version of {name}")
            pill.connect("clicked", lambda _b: on_update(name))
            box.append(pill)
            self._suffixes.append(pill)

        self._switch = None
        self._toggle_handler = 0
        if self.group == GROUP_FRAMEWORKS and self.is_active:
            # Frameworks are managed in the Engine tab; no accidental switch-off.
            always = Gtk.Label(label="Always on")
            always.add_css_class("dim-label")
            always.add_css_class("caption")
            always.set_valign(Gtk.Align.CENTER)
            box.append(always)
            self._suffixes.append(always)
            on_uninstall = None
        else:
            self._switch = Gtk.Switch()
            self._switch.set_active(self.is_active)
            self._switch.set_valign(Gtk.Align.CENTER)
            self._switch.update_property([Gtk.AccessibleProperty.LABEL], [f"Enable {name}"])
            self._toggle_handler = self._switch.connect(
                "notify::active", lambda sw, _p: on_toggle(name, sw.get_active()))
            self._switch.connect("notify::active", _dim_title, self._title)
            box.append(self._switch)
            self._suffixes.append(self._switch)
        self._set_dimmed(not self.is_active)

        url = nexus_url(mod)
        if url or on_uninstall is not None:
            menu_btn = Gtk.MenuButton()
            menu_btn.set_icon_name("view-more-symbolic")
            menu_btn.add_css_class("flat")
            menu_btn.set_valign(Gtk.Align.CENTER)
            menu_btn.set_tooltip_text("More actions")
            menu_btn.set_popover(_row_popover(name, url, on_uninstall))
            box.append(menu_btn)
            self._suffixes.append(menu_btn)
        else:
            # keep the switches in one column
            spacer = Gtk.Box()
            spacer.set_size_request(34, -1)
            box.append(spacer)
            self._suffixes.append(spacer)

    def _set_dimmed(self, dimmed: bool) -> None:
        if dimmed:
            self._title.add_css_class("dim-label")
        else:
            self._title.remove_css_class("dim-label")

    def set_active_silently(self, active: bool) -> None:
        """Show the mod's real state without triggering a toggle."""
        self.is_active = active
        if self._switch is not None and self._switch.get_active() != active:
            self._switch.handler_block(self._toggle_handler)
            self._switch.set_active(active)
            self._switch.handler_unblock(self._toggle_handler)

    def set_selecting(self, on: bool) -> None:
        """Show the check box instead of switch and menu, or back."""
        self._select.set_visible(on and self.selectable)
        if not on:
            self._select.set_active(False)
        for widget in self._suffixes:
            widget.set_visible(not on)

    @property
    def selected(self) -> bool:
        return self._select.get_active()

    def toggle(self) -> None:
        if self._select.get_visible():
            self._select.set_active(not self._select.get_active())
            return
        if self._switch is not None:
            self._switch.set_active(not self._switch.get_active())


def _dim_title(switch, _pspec, title) -> None:
    if switch.get_active():
        title.remove_css_class("dim-label")
    else:
        title.add_css_class("dim-label")


def _row_popover(name: str, url: str | None, on_uninstall) -> Gtk.Popover:
    """Row menu; its handlers find their popover through the button."""
    popover = Gtk.Popover()
    popover.set_has_arrow(False)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    popover.set_child(box)
    if url:
        box.append(_menu_button("Open on Nexus", _open_nexus, url))
    if on_uninstall is not None:
        btn = _menu_button("Uninstall…", _uninstall_clicked, name, on_uninstall)
        btn.add_css_class("destructive-action")
        box.append(btn)
    return popover


def _menu_button(label: str, handler, *data) -> Gtk.Button:
    btn = Gtk.Button()
    lbl = Gtk.Label(label=label)
    lbl.set_xalign(0)
    btn.set_child(lbl)
    btn.add_css_class("flat")
    btn.connect("clicked", handler, *data)
    return btn


def _popdown(btn) -> None:
    popover = btn.get_ancestor(Gtk.Popover)
    if popover is not None:
        popover.popdown()


def _open_nexus(btn, url: str) -> None:
    _popdown(btn)
    open_uri(url)


def _uninstall_clicked(btn, name: str, on_uninstall) -> None:
    _popdown(btn)
    on_uninstall(name)


class PendingModRow(Gtk.ListBoxRow):
    """Row for a collection mod that is not yet installed."""

    def __init__(self, mod: dict, game_domain: str):
        super().__init__()
        self.mod_name = mod["name"]

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_top(7)
        box.set_margin_bottom(7)
        self.set_child(box)

        icon = Gtk.Image.new_from_icon_name("folder-download-symbolic")
        icon.add_css_class("dim-label")
        icon.set_valign(Gtk.Align.CENTER)
        box.append(icon)

        label_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        label_box.set_hexpand(True)
        label_box.set_valign(Gtk.Align.CENTER)
        box.append(label_box)

        name_label = Gtk.Label(label=mod["name"])
        name_label.set_xalign(0)
        name_label.set_ellipsize(Pango.EllipsizeMode.END)
        name_label.add_css_class("dim-label")
        label_box.append(name_label)

        if mod.get("optional"):
            opt = Gtk.Label(label="optional")
            opt.set_xalign(0)
            opt.add_css_class("dim-label")
            opt.add_css_class("caption")
            label_box.append(opt)

        if game_domain and mod.get("mod_id"):
            from lsmm.core.nexus import file_page_url
            uri = file_page_url(mod.get("game_domain") or game_domain, mod["mod_id"], mod.get("file_id"))
            link_btn = Gtk.LinkButton(uri=uri, label="Open on Nexus")
            quiet_link_button(link_btn)
            link_btn.set_valign(Gtk.Align.CENTER)
            link_btn.add_css_class("caption")
            box.append(link_btn)
