import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, GLib, Gtk, Pango

from lsmm.core.desktop import quiet_link_button
from lsmm.core import profiles as prof
from lsmm.core.config import get_nexus_api_key
from lsmm.core.nexus import file_page_url


def show_collection_import_dialog(parent, name: str, mod_count: int = 0):
    count_text = f" ({mod_count} mods)" if mod_count else ""
    dialog = Adw.MessageDialog(
        transient_for=parent,
        heading="Modpack Profile Created",
        body=(
            f"Profile <b>{GLib.markup_escape_text(name)}</b>"
            f"{GLib.markup_escape_text(count_text)} has been saved.\n\n"
            "Open <b>Profiles/Modpacks → Check Mods</b> to install the missing mods: "
            "with Nexus Premium in one go, with a free account step by step "
            "(one click on Nexus per mod, LSMM opens the next one for you)."
        ),
    )
    dialog.set_body_use_markup(True)
    dialog.add_response("ok", "OK")
    dialog.set_default_response("ok")
    dialog.present()


def show_collection_mods_dialog(window, profile_name: str, game_slug: str):
    profile_data = prof.get(game_slug, profile_name) or {}
    collection_mods = profile_data.get("collection_mods", [])
    game_domain = profile_data.get("collection_game_domain", "")

    if not collection_mods:
        msg = Adw.MessageDialog(
            transient_for=window,
            heading="No mod list",
            body="This profile has no collection mod list. Re-import the collection URL to fetch it.",
        )
        msg.add_response("ok", "OK")
        msg.present()
        return

    installed_ids = window._get_installed_nexus_mod_ids(game_slug)
    installed_mods = [m for m in collection_mods if m["mod_id"] in installed_ids]
    missing_mods = [m for m in collection_mods if m["mod_id"] not in installed_ids]

    win = Adw.Window(transient_for=window, modal=True)
    win.set_title(
        f"{profile_name} — {len(installed_mods)}/{len(collection_mods)} installed"
    )
    win.set_default_size(540, 680)

    toolbar_view = Adw.ToolbarView()
    header_bar = Adw.HeaderBar()
    toolbar_view.add_top_bar(header_bar)

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

    def _make_section(label_text: str, mods: list, css_class: str) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(12)
        box.set_margin_bottom(4)

        header = Gtk.Label(label=label_text)
        header.set_xalign(0)
        header.add_css_class("heading")
        header.set_margin_bottom(6)
        box.append(header)

        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")

        for mod in sorted(mods, key=lambda m: m["name"].lower()):
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row_box.set_margin_start(8)
            row_box.set_margin_end(8)
            row_box.set_margin_top(6)
            row_box.set_margin_bottom(6)

            icon = Gtk.Image.new_from_icon_name(
                "emblem-ok-symbolic" if css_class == "success" else "dialog-warning-symbolic"
            )
            icon.add_css_class(css_class)
            row_box.append(icon)

            name_label = Gtk.Label(label=mod["name"])
            name_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            name_label.set_hexpand(True)
            name_label.set_xalign(0)
            row_box.append(name_label)

            if mod.get("optional"):
                opt = Gtk.Label(label="optional")
                opt.add_css_class("dim-label")
                opt.add_css_class("caption")
                row_box.append(opt)

            if game_domain:
                uri = file_page_url(mod.get("game_domain") or game_domain,
                                    mod["mod_id"], mod.get("file_id"))
                link_btn = Gtk.LinkButton(uri=uri, label="Open")
                quiet_link_button(link_btn)
                link_btn.set_tooltip_text("Open this file on Nexus Mods")
                link_btn.set_valign(Gtk.Align.CENTER)
                row_box.append(link_btn)

            row = Gtk.ListBoxRow()
            row.set_child(row_box)
            listbox.append(row)

        box.append(listbox)
        return box

    if missing_mods and game_domain:
        outer.append(_make_install_bar(window, win, missing_mods, game_domain))
    if missing_mods:
        outer.append(_make_section(
            f"Missing ({len(missing_mods)})", missing_mods, "warning"
        ))
    if installed_mods:
        outer.append(_make_section(
            f"Installed ({len(installed_mods)})", installed_mods, "success"
        ))

    scroll = Gtk.ScrolledWindow()
    scroll.set_child(outer)
    scroll.set_vexpand(True)
    if window.engine and window.engine.has_plugin_order:
        stack = Adw.ViewStack()
        stack.add_titled_with_icon(scroll, "mods", "Mods", "package-x-generic-symbolic")
        stack.add_titled_with_icon(
            make_load_order_page(window, game_slug, profile_name),
            "load_order", "Load Order", "view-list-ordered-symbolic")
        header_bar.set_title_widget(Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        toolbar_view.set_content(stack)
    else:
        toolbar_view.set_content(scroll)
    win.set_content(toolbar_view)
    win.present()


def make_load_order_page(window, game_slug: str, profile_name: str) -> Gtk.Widget:
    """Read-only comparison of the collection's plugin order with Plugins.txt (#104)."""
    page = Adw.Bin()

    def show():
        data = prof.get(game_slug, profile_name) or {}
        expected = data.get("collection_load_order")
        if expected:
            page.set_child(_load_order_comparison(window, expected))
        elif expected is not None:
            page.set_child(_load_order_status(
                "No load order", "This collection does not set a plugin order."))
        elif data.get("collection_slug"):
            page.set_child(_load_order_status(
                "Load order not loaded yet",
                "LSMM reads it from the collection package on Nexus.",
                on_fetch=fetch))
        else:
            page.set_child(_load_order_status(
                "Load order not available",
                "This modpack was imported by an older LSMM version. Import its URL again to get it."))

    def fetch(button):
        from lsmm.gui.handlers.collection import fetch_load_order_for_profile

        def done(error):
            if error:
                button.set_label("Get Load Order")
                button.set_sensitive(True)
                window._toast(error)
                page.get_child().set_description(GLib.markup_escape_text(error))
            else:
                show()

        if fetch_load_order_for_profile(window, game_slug, profile_name, done):
            button.set_label("Loading…")
            button.set_sensitive(False)

    show()
    return page


def _load_order_status(title: str, text: str, on_fetch=None) -> Gtk.Widget:
    status = Adw.StatusPage(title=title, description=text, icon_name="view-list-ordered-symbolic")
    if on_fetch:
        button = Gtk.Button(label="Get Load Order")
        button.add_css_class("suggested-action")
        button.add_css_class("pill")
        button.set_halign(Gtk.Align.CENTER)
        button.connect("clicked", on_fetch)
        status.set_child(button)
    return status


def _wrong_position_text(plugin: dict) -> str:
    where = f"after {plugin['after']}" if plugin["after"] else "first"
    text = f"Should load {where}"
    if plugin["expected"] != plugin["actual"]:
        text += f" (position {plugin['expected']}, now {plugin['actual']})"
    return text


def _load_order_comparison(window, expected: list) -> Gtk.Widget:
    from lsmm.core.collection_manifest import compare_load_order

    current, unlisted = window.engine.get_plugin_order()
    result = compare_load_order(expected, current, ignore=unlisted)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for side in ("start", "end", "top", "bottom"):
        getattr(box, f"set_margin_{side}")(12)

    hint = Gtk.Label(
        label="Compared with the order in the collection. LOOT may sort plugins differently on purpose.",
        wrap=True, xalign=0)
    hint.add_css_class("dim-label")
    hint.add_css_class("caption")
    box.append(hint)

    def section(title: str, rows: list[tuple[str, str]], icon: str, css_class: str):
        if not rows:
            return
        heading = Gtk.Label(label=f"{title} ({len(rows)})", xalign=0)
        heading.add_css_class("heading")
        box.append(heading)
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")
        for name, detail in rows:
            row = Adw.ActionRow(use_markup=False)  # before the title: names may hold "&"
            row.set_title(name)
            row.set_subtitle(detail)
            image = Gtk.Image.new_from_icon_name(icon)
            image.add_css_class(css_class)
            row.add_prefix(image)
            listbox.append(row)
        box.append(listbox)

    section("Wrong position", [(p["name"], _wrong_position_text(p)) for p in result.wrong],
            "dialog-warning-symbolic", "warning")
    section("Missing", [(p["name"], "" if p["enabled"] else "Turned off in the collection")
                        for p in result.missing],
            "dialog-warning-symbolic", "warning")
    section("Correct", [(p["name"], f"Position {p['position']}") for p in result.correct],
            "emblem-ok-symbolic", "success")

    scroll = Gtk.ScrolledWindow(vexpand=True)
    scroll.set_child(box)
    return scroll


def _make_install_bar(window, dialog, missing: list, game_domain: str) -> Gtk.Widget:
    """Buttons that install every missing mod (Premium) or walk through them."""
    from lsmm.gui.dialogs import modpack_guide
    from lsmm.gui.handlers import modpack

    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    box.set_margin_start(12)
    box.set_margin_end(12)
    box.set_margin_top(12)

    has_optional = any(m.get("optional") for m in missing)
    opt_check = Gtk.CheckButton(label="Include optional")
    opt_check.set_hexpand(True)
    if has_optional:
        box.append(opt_check)
    else:
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        box.append(spacer)

    def selected() -> list:
        return [m for m in missing if opt_check.get_active() or not m.get("optional")]

    def api_key_or_toast() -> str | None:
        key = get_nexus_api_key()
        if not key:
            window._toast("Set your Nexus API key in Settings first")
        return key

    def on_guided(_btn):
        key = api_key_or_toast()
        if not key:
            return
        mods = selected()
        dialog.close()
        modpack_guide.start(window, mods, game_domain, key)

    def on_install_all(_btn):
        key = api_key_or_toast()
        if not key:
            return
        mods = selected()
        dialog.close()
        modpack.install_all(window, mods, game_domain, key,
                            on_not_premium=lambda: _show_free_account_dialog(window, mods, game_domain, key))

    guided_btn = Gtk.Button(label="Step by Step")
    guided_btn.set_tooltip_text(
        "Opens each missing file on Nexus. Click “Mod Manager Download” there; "
        "LSMM installs it and opens the next one."
    )
    guided_btn.connect("clicked", on_guided)
    box.append(guided_btn)

    install_btn = Gtk.Button(label="Install All")
    install_btn.add_css_class("suggested-action")
    install_btn.set_tooltip_text("Download and install every missing mod (needs Nexus Premium)")
    install_btn.connect("clicked", on_install_all)
    box.append(install_btn)
    return box


def _show_free_account_dialog(window, mods: list, game_domain: str, api_key: str):
    from lsmm.gui.dialogs import modpack_guide

    dialog = Adw.MessageDialog(
        transient_for=window,
        heading="One-click install needs Nexus Premium",
        body=(
            "Nexus Mods only allows automatic downloads for Premium accounts. "
            "With a free account you click “Mod Manager Download” once per mod on the website.\n\n"
            f"LSMM can guide you through the {len(mods)} missing mods: it opens each file page, "
            "installs the download in the background and opens the next one."
        ),
    )
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("guided", "Step by Step")
    dialog.set_response_appearance("guided", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("guided")
    dialog.connect(
        "response",
        lambda _d, r: modpack_guide.start(window, mods, game_domain, api_key) if r == "guided" else None,
    )
    dialog.present()
