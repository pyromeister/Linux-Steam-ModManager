"""Game list panel builder and management handlers."""

import shutil
import threading
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gtk, Gio, Pango

from lsmm.gui.widgets.buttons import icon_label_button
from lsmm.core import steam_art
from lsmm.core.config import USER_GAMES_DIR, get_download_game_art, get_steam_root
from lsmm.core.utils import available_games
from lsmm.gui.handlers.updates import _idle_once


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


CAPSULE_W, CAPSULE_H = 32, 48


class _CapsulePicture(Gtk.Picture):
    """Fixed-size portrait; a plain Gtk.Picture would ask for 600x900."""

    def do_measure(self, orientation, for_size):
        size = CAPSULE_H if orientation == Gtk.Orientation.VERTICAL else CAPSULE_W
        return size, size, -1, -1


def _capsule(name: str, art: Path | None = None) -> Gtk.Widget:
    """The game's portrait Steam art, or its initial when there is none."""
    if art is not None:
        pic = _CapsulePicture()
        pic.set_filename(str(art))
        pic.set_content_fit(Gtk.ContentFit.COVER)
        pic.set_can_shrink(True)
        pic.set_size_request(CAPSULE_W, CAPSULE_H)
        pic.add_css_class("game-capsule-art")
        pic.set_overflow(Gtk.Overflow.HIDDEN)
        pic.set_valign(Gtk.Align.CENTER)
        return pic
    initial = Gtk.Label(label=(name[:1] or "?").upper())
    initial.add_css_class("game-capsule")
    initial.set_size_request(CAPSULE_W, CAPSULE_H)
    initial.set_valign(Gtk.Align.CENTER)
    return initial


def _app_id(slug: str) -> str:
    try:
        from lsmm.core.config import load_profile
        return str(load_profile(slug).get("steam_app_id") or "")
    except Exception:
        return ""


def set_row_art(row: Gtk.ListBoxRow, art: Path) -> None:
    """Swap the placeholder of an existing row for the downloaded art."""
    box = row.get_child()
    old = box.get_first_child() if box is not None else None
    if old is None:
        return
    box.remove(old)
    box.prepend(_capsule(row._name, art))


def make_game_row(win, slug: str, name: str, mod_count: int, art: Path | None = None) -> Gtk.ListBoxRow:
    row = Gtk.ListBoxRow()
    row._slug = slug
    row._name = name
    row.set_tooltip_text(name)

    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    box.set_margin_top(4)
    box.set_margin_bottom(4)
    box.append(_capsule(name, art))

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
    steam_root = get_steam_root()
    missing: list[tuple[str, str]] = []
    for slug, name in win.games:
        app_id = _app_id(slug)
        art = steam_art.find_local(steam_root, app_id, "capsule") if app_id.isdigit() else None
        if art is None and app_id.isdigit():
            missing.append((slug, app_id))
        win.games_list.append(make_game_row(win, slug, name, counts.get(slug, 0), art))
    if missing and get_download_game_art():
        _download_capsules(win, missing)
    if win._game_slug:
        for row in win._iter_game_rows():
            if row._slug == win._game_slug:
                win.games_list.select_row(row)
                break


def _download_capsules(win, missing: list[tuple[str, str]]) -> None:
    """Fetch missing portraits in one worker; each game at most once per run."""
    def _run():
        for slug, app_id in missing:
            path = steam_art.download(app_id, "capsule")
            if path is not None:
                _idle_once(_apply_capsule, win, slug, path)

    threading.Thread(target=_run, daemon=True).start()


def _apply_capsule(win, slug: str, path: Path) -> None:
    for row in win._iter_game_rows():
        if getattr(row, "_slug", None) == slug:
            set_row_art(row, path)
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
    if USER_GAMES_DIR.is_dir():
        dialog.set_initial_folder(Gio.File.new_for_path(str(USER_GAMES_DIR)))
    dialog.open(win, None, lambda d, r: _on_game_profile_selected(win, d, r))


def _on_game_profile_selected(win, dialog, result):
    try:
        f = dialog.open_finish(result)
    except Exception:
        return
    if f is None:
        return
    src = Path(f.get_path())
    # User profiles go to ~/.config: the bundled folder is read-only in the
    # Flatpak and belongs to the package everywhere else.
    dst = USER_GAMES_DIR / src.name
    if dst.exists():
        win._toast(f"Profile already exists: {src.name}")
        return
    try:
        USER_GAMES_DIR.mkdir(parents=True, exist_ok=True)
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
        body=("This deletes your game profile file from ~/.config/linux-mod-manager/games/. "
              "Installed mods are not affected; a bundled profile of the same game stays."),
    )
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("remove", "Remove Profile")
    dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.connect("response", lambda d, r: do_remove_game(win, slug) if r == "remove" else None)
    dialog.present()


def do_remove_game(win, slug: str):
    path = USER_GAMES_DIR / f"{slug}.json"
    if not path.is_file():
        win._toast(f"Failed to remove: {slug} is a bundled game, only your own profiles can be removed")
        return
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
