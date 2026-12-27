import logging
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from lsmm.core import profiles as prof
from lsmm.core.config import get_nexus_api_key

logger = logging.getLogger(__name__)


def rebuild_profiles_popover(window, popover):
    from lsmm.gui.dialogs.collection import show_collection_mods_dialog

    box = window._profiles_popover_box
    while child := box.get_first_child():
        box.remove(child)

    if not window.engine:
        no_game = Gtk.Label(label="Select a game first")
        no_game.add_css_class("dim-label")
        box.append(no_game)
        return

    slug = window._game_slug
    all_profiles = prof.load_all(slug)

    # ── Save section ──
    save_label = Gtk.Label(label="Save current as:")
    save_label.set_xalign(0)
    save_label.add_css_class("caption")
    box.append(save_label)

    save_entry = Gtk.Entry()
    save_entry.set_placeholder_text("Profile name")
    box.append(save_entry)

    save_btn = Gtk.Button(label="Save Profile")
    save_btn.add_css_class("suggested-action")

    def do_save(_btn):
        name = save_entry.get_text().strip()
        if not name:
            return
        active = [m["name"] for m in window.engine.list_mods() if m["active"]]
        order = window.engine.get_load_order() if window.engine.has_load_order else []
        prof.save(slug, name, active, order)
        window._toast(f"Saved profile: {name}")
        popover.popdown()

    save_btn.connect("clicked", do_save)
    box.append(save_btn)

    # ── Load / Delete section ──
    if all_profiles:
        sep = Gtk.Separator()
        sep.set_margin_top(4)
        sep.set_margin_bottom(4)
        box.append(sep)

        load_label = Gtk.Label(label="Saved profiles:")
        load_label.set_xalign(0)
        load_label.add_css_class("caption")
        box.append(load_label)

        profile_names = list(all_profiles.keys())
        dropdown = Gtk.DropDown.new_from_strings(profile_names)
        active_name = prof.get_active(slug)
        if active_name in profile_names:
            dropdown.set_selected(profile_names.index(active_name))
        box.append(dropdown)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        load_btn = Gtk.Button(label="Load")
        load_btn.set_hexpand(True)

        del_btn = Gtk.Button(label="Delete")
        del_btn.add_css_class("destructive-action")
        del_btn.set_hexpand(True)

        def do_load(_btn):
            name = profile_names[dropdown.get_selected()]
            popover.popdown()
            apply_profile(window, slug, name)

        def do_delete(_btn):
            name = profile_names[dropdown.get_selected()]
            prof.delete(slug, name)
            if prof.get_active(slug) == name:
                prof.set_active(slug, None)
            window._toast(f"Deleted profile: {name}")
            popover.popdown()

        def do_update(_btn):
            name = profile_names[dropdown.get_selected()]
            active = [m["name"] for m in window.engine.list_mods() if m["active"]]
            order = window.engine.get_load_order() if window.engine.has_load_order else []
            if not prof.update(slug, name, active_mods=active, load_order=order):
                prof.save(slug, name, active, order)
            window._toast(f"Saved: {name}")
            popover.popdown()
            window._update_active_set_label()

        update_btn = Gtk.Button(label="Save")
        update_btn.add_css_class("suggested-action")
        update_btn.set_hexpand(True)

        def do_rename(_btn):
            name = profile_names[dropdown.get_selected()]
            _show_rename_dialog(window, popover, slug, name)

        rename_btn = Gtk.Button(label="Rename")
        rename_btn.set_hexpand(True)

        load_btn.connect("clicked", do_load)
        del_btn.connect("clicked", do_delete)
        update_btn.connect("clicked", do_update)
        rename_btn.connect("clicked", do_rename)
        btn_row.append(load_btn)
        btn_row.append(update_btn)
        btn_row.append(rename_btn)
        btn_row.append(del_btn)
        box.append(btn_row)

        def do_check_mods(_btn):
            name = profile_names[dropdown.get_selected()]
            popover.popdown()
            show_collection_mods_dialog(window, name, slug)

        check_btn = Gtk.Button(label="Check Mods")
        check_btn.connect("clicked", do_check_mods)
        box.append(check_btn)

    # ── Import modpack section ──
    sep2 = Gtk.Separator()
    sep2.set_margin_top(4)
    sep2.set_margin_bottom(4)
    box.append(sep2)

    import_label = Gtk.Label(label="Import Modpack from Nexus:")
    import_label.set_xalign(0)
    import_label.add_css_class("caption")
    box.append(import_label)

    import_entry = Gtk.Entry()
    import_entry.set_placeholder_text("https://www.nexusmods.com/…/collections/…")
    box.append(import_entry)

    import_btn = Gtk.Button(label="Import Modpack")

    def do_import(_btn):
        url = import_entry.get_text().strip()
        if not url:
            return
        popover.popdown()
        on_import_collection(window, url)

    import_btn.connect("clicked", do_import)
    box.append(import_btn)


def on_import_collection(window, url: str):
    if not window.engine:
        window._toast("Select a game first")
        return

    import re
    m = re.search(r"nexusmods\.com/(?:games/)?([^/]+)/collections/([a-z0-9]+)", url, re.I)
    if not m:
        window._toast("Invalid collection URL — expected nexusmods.com/…/collections/…")
        return

    collection_slug = m.group(2)
    slug = window._game_slug
    wants_order = window.engine.has_plugin_order
    api_key = get_nexus_api_key()

    def run():
        collection_name = collection_slug
        collection_mods = None
        game_domain = None
        load_order = None
        fetch_failed = False

        if not api_key:
            GLib.idle_add(
                window._toast,
                "Nexus API key not set — open Settings to add one",
            )
            return
        else:
            from lsmm.core.nexus import fetch_collection_graphql
            info = fetch_collection_graphql(collection_slug, api_key)
            if info:
                collection_name = info.get("name") or collection_slug
                collection_mods = info.get("mods")
                game_domain = info.get("game_domain")
                if wants_order and info.get("download_link"):
                    load_order = _load_order_or_none(collection_slug, api_key, info["download_link"])
            else:
                fetch_failed = True

        if fetch_failed and not collection_mods:
            GLib.idle_add(
                window._toast,
                "Could not fetch collection mod list — check your Nexus API key and try again",
            )
            return

        prof.save(slug, collection_name, [], [],
                  collection_mods=collection_mods,
                  collection_game_domain=game_domain,
                  collection_slug=collection_slug,
                  collection_load_order=load_order)
        mod_count = len(collection_mods) if collection_mods else 0
        GLib.idle_add(window._refresh_all)
        if collection_mods:
            from lsmm.gui.dialogs.collection import show_collection_mods_dialog
            GLib.idle_add(show_collection_mods_dialog, window, collection_name, slug)
        else:
            from lsmm.gui.dialogs.collection import show_collection_import_dialog
            GLib.idle_add(show_collection_import_dialog, window, collection_name, mod_count)

    threading.Thread(target=run, daemon=True).start()


def _load_order_or_none(collection_slug: str, api_key: str, download_link: str) -> list[dict] | None:
    """The collection's plugin order, or None: the import must work without it."""
    from lsmm.core import collection_manifest
    try:
        return collection_manifest.fetch_load_order(collection_slug, api_key, download_link)
    except RuntimeError as e:
        logger.warning("No load order for collection %s: %s", collection_slug, e)
        return None


# Collections whose package is being fetched: a second click must not start
# another download (guard against request loops).
_fetching: set[str] = set()


def fetch_load_order_for_profile(window, game_slug: str, name: str, on_done) -> bool:
    """Fetch and save the plugin order of an imported modpack, once per click.

    ``on_done(error)`` runs in the GUI thread; ``error`` is None on success.
    Returns False if nothing was started.
    """
    from lsmm.core import collection_manifest

    collection_slug = (prof.get(game_slug, name) or {}).get("collection_slug")
    api_key = get_nexus_api_key()
    if not api_key:
        window._toast("Set your Nexus API key in Settings first")
        return False
    if not collection_slug or collection_slug in _fetching:
        return False
    _fetching.add(collection_slug)

    def run():
        order, error = None, None
        try:
            order = collection_manifest.fetch_load_order(collection_slug, api_key)
        except RuntimeError as e:
            error = str(e)
        except Exception:
            logger.exception("Reading the load order of collection %s failed", collection_slug)
            error = "Could not read the collection's load order"
        finally:
            _fetching.discard(collection_slug)
        GLib.idle_add(finish, order, error)

    def finish(order, error):
        if error is None:
            prof.update(game_slug, name, collection_load_order=order)
        on_done(error)
        return GLib.SOURCE_REMOVE  # an idle callback that returns True would repeat

    threading.Thread(target=run, daemon=True).start()
    return True


def _show_rename_dialog(window, popover, slug: str, old_name: str):
    dialog = Adw.MessageDialog(
        transient_for=window,
        heading="Rename Mod Set",
    )
    entry = Gtk.Entry()
    entry.set_text(old_name)
    entry.set_activates_default(True)
    entry.set_margin_start(16)
    entry.set_margin_end(16)
    entry.set_margin_bottom(8)
    dialog.set_extra_child(entry)
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("rename", "Rename")
    dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("rename")
    dialog.set_close_response("cancel")

    def on_response(_d, response):
        if response != "rename":
            return
        new_name = entry.get_text().strip()
        if not new_name:
            window._toast("Name cannot be empty")
            return
        try:
            prof.rename(slug, old_name, new_name)
        except ValueError as e:
            window._toast(str(e))
            return
        popover.popdown()
        window._update_active_set_label()
        window._toast(f"Renamed to: {new_name}")

    dialog.connect("response", on_response)
    dialog.present()


def apply_profile(window, slug: str, name: str):
    """Load a saved profile (in the background, see profiles.load_profile)."""
    from lsmm.gui.handlers.profiles import load_profile
    load_profile(window, name, slug)
