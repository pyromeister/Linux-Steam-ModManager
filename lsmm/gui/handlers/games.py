"""Game list panel builder and management handlers."""

import shutil
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gtk, Gio, Pango

from lsmm.gui.widgets.buttons import icon_label_button
from lsmm.core.config import GAMES_DIR
from lsmm.core.utils import available_games


def _list_store_from_filter(f: Gtk.FileFilter) -> Gio.ListStore:
    store = Gio.ListStore.new(Gtk.FileFilter)
    store.append(f)
    return store


def build_games_panel(win) -> Gtk.Box:
    """Build the sidebar content: game search, game list and "Add Game".

    Sets win.games_list and win._games_search.
    """
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

    win._games_search = Gtk.SearchEntry()
    win._games_search.set_placeholder_text("Search games")
    win._games_search.set_margin_start(12)
    win._games_search.set_margin_end(12)
    win._games_search.set_margin_top(4)
    win._games_search.set_margin_bottom(6)

    def _on_games_search_changed(entry):
        win._games_search_query = entry.get_text().strip().lower()
        win.games_list.invalidate_filter()

    win._games_search.connect("search-changed", _on_games_search_changed)
    panel.append(win._games_search)

    scroll = Gtk.ScrolledWindow()
    scroll.set_vexpand(True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    panel.append(scroll)

    win._games_search_query = ""

    def _games_filter(row):
        q = win._games_search_query
        if not q:
            return True
        name = getattr(row, "_name", "").lower()
        return q in name or q in getattr(row, "_slug", "").replace("_", " ")

    win.games_list = Gtk.ListBox()
    win.games_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
    win.games_list.add_css_class("navigation-sidebar")
    win.games_list.set_filter_func(_games_filter)
    win.games_list.connect("row-activated", lambda lb, row: on_game_row_activated(win, row))
    scroll.set_child(win.games_list)

    add_btn = icon_label_button("Add Game", "list-add-symbolic")
    add_btn.set_tooltip_text("Add a game profile (.json)")
    add_btn.set_margin_start(12)
    add_btn.set_margin_end(12)
    add_btn.set_margin_top(6)
    add_btn.set_margin_bottom(12)
    add_btn.connect("clicked", lambda btn: add_game(win, btn))
    panel.append(add_btn)
    return panel


def _mod_counts() -> dict[str, int]:
    """Installed mods per game slug, read once from the manifest."""
    try:
        from lsmm.core.installer import load_raw_manifest
        return {slug: len(mods) for slug, mods in load_raw_manifest().get("games", {}).items()}
    except Exception:
        return {}


def _mods_subtitle(count: int) -> str:
    if count == 0:
        return "No mods yet"
    return "1 mod" if count == 1 else f"{count} mods"


def _capsule(name: str) -> Gtk.Widget:
    """Portrait placeholder for the game's Steam art (real art: #156)."""
    initial = Gtk.Label(label=(name[:1] or "?").upper())
    initial.add_css_class("game-capsule")
    initial.set_size_request(32, 44)
    initial.set_valign(Gtk.Align.CENTER)
    return initial


def make_game_row(win, slug: str, name: str, mod_count: int) -> Gtk.ListBoxRow:
    row = Gtk.ListBoxRow()
    row._slug = slug
    row._name = name
    row.set_tooltip_text(name)

    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    box.set_margin_top(4)
    box.set_margin_bottom(4)
    box.append(_capsule(name))

    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    text.set_valign(Gtk.Align.CENTER)
    title = Gtk.Label(label=name)
    title.set_xalign(0)
    title.set_ellipsize(Pango.EllipsizeMode.END)
    text.append(title)
    sub = Gtk.Label(label=_mods_subtitle(mod_count))
    sub.set_xalign(0)
    sub.add_css_class("caption")
    sub.add_css_class("dim-label")
    text.append(sub)
    box.append(text)
    row.set_child(box)

    # Context menu (right click, long press, Menu key): Remove Game…
    menu = Gio.Menu()
    menu.append("Remove Game…", f"win.remove-game::{slug}")
    popover = Gtk.PopoverMenu.new_from_model(menu)
    popover.set_parent(row)
    popover.set_has_arrow(False)
    row._context_popover = popover

    def _popup(*_a):
        popover.popup()

    click = Gtk.GestureClick(button=3)
    click.connect("pressed", lambda g, n, x, y: _popup())
    row.add_controller(click)
    press = Gtk.GestureLongPress()
    press.connect("pressed", lambda g, x, y: _popup())
    row.add_controller(press)
    keys = Gtk.EventControllerKey()

    def _on_key(_c, keyval, _code, state):
        from gi.repository import Gdk
        if keyval == Gdk.KEY_Menu or (keyval == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK):
            _popup()
            return True
        return False

    keys.connect("key-pressed", _on_key)
    row.add_controller(keys)
    return row


def refresh_games(win):
    while child := win.games_list.get_first_child():
        if isinstance(child, Gtk.ListBoxRow) and getattr(child, "_context_popover", None):
            child._context_popover.unparent()
        win.games_list.remove(child)
    win.games = available_games()
    counts = _mod_counts()
    for slug, name in win.games:
        win.games_list.append(make_game_row(win, slug, name, counts.get(slug, 0)))
    if win._game_slug:
        for row in win._iter_game_rows():
            if row._slug == win._game_slug:
                win.games_list.select_row(row)
                break


def on_game_row_activated(win, row):
    win._select_game(row._slug)


def add_game(win, _btn):
    dialog = Gtk.FileDialog()
    dialog.set_title("Select game profile (.json)")
    filters = Gtk.FileFilter()
    filters.set_name("JSON profiles (*.json)")
    filters.add_pattern("*.json")
    dialog.set_filters(_list_store_from_filter(filters))
    dialog.set_initial_folder(Gio.File.new_for_path(str(GAMES_DIR)))
    dialog.open(win, None, lambda d, r: _on_game_profile_selected(win, d, r))


def _on_game_profile_selected(win, dialog, result):
    try:
        f = dialog.open_finish(result)
    except Exception:
        return
    if f is None:
        return
    src = Path(f.get_path())
    dst = GAMES_DIR / src.name
    if dst.exists():
        win._toast(f"Profile already exists: {src.name}")
        return
    try:
        shutil.copy2(src, dst)
        win._refresh_games()
        win._toast(f"Added game profile: {src.stem}")
    except Exception as e:
        win._toast(f"Failed to add profile: {e}")


def confirm_remove_game(win, slug: str):
    _, name = next(((s, n) for s, n in win.games if s == slug), (slug, slug))
    dialog = Adw.MessageDialog(
        transient_for=win,
        heading=f'Remove "{name}"?',
        body="This deletes the game profile file from games/. Installed mods are not affected.",
    )
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("remove", "Remove Profile")
    dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.connect("response", lambda d, r: do_remove_game(win, slug) if r == "remove" else None)
    dialog.present()


def do_remove_game(win, slug: str):
    path = GAMES_DIR / f"{slug}.json"
    try:
        path.unlink()
    except Exception as e:
        win._toast(f"Failed to remove: {e}")
        return
    if win._game_slug == slug:
        win.engine = None
        win._game_slug = None
        win._show_no_game()
        win._refresh_mods()
        win._refresh_load_order()
    win._refresh_games()
    win._toast(f"Removed profile: {slug}")
