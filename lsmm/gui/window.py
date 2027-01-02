"""ModManagerWindow — main application window."""

import logging
import re
import threading
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Gio

from lsmm.core.installer import ConflictError
from lsmm.core.updater import check_for_update
from lsmm.core.config import (
    get_steam_root, get_steam_candidates,
    get_nexus_api_key, is_update_snoozed,
    get_check_updates_on_launch, get_download_game_art, get_game_accent,
)
from lsmm.core.utils import (
    load_engine as _load_engine,
    available_games as _available_games,
    find_game_by_nexus_domain as _find_game_by_nexus_domain,
)
from lsmm.gui.widgets.mod_row import (
    GROUP_MODS, GROUP_ORDER, GROUP_TITLES, GROUP_UNMANAGED, ModRow, PendingModRow, mod_group,
)
from lsmm.gui.widgets.buttons import icon_label_button
from lsmm.gui.accent import GameAccent
from lsmm.gui import list_keep
from lsmm.gui.widgets.downloads_button import DownloadsButton
from lsmm.gui.widgets.game_hero import GameHero
from lsmm.gui.handlers.profiles import load_profile
from lsmm.gui.handlers.selection import (
    confirm_uninstall_selected, disable_selected, mods_label,
)
from lsmm.gui.handlers.updates import _idle_once
from lsmm.core import cancel, mod_age, steam_art
from lsmm.core.conflicts import conflict_text, conflict_tooltip
from lsmm.gui.widgets.activity_panel import build_activity_tab
from lsmm.gui.handlers.install import install_batch, do_uninstall, report_failure
from lsmm.gui.handlers.nxm import do_nxm_import
from lsmm.gui.handlers.updates import do_check_updates

from lsmm.gui.handlers.games import build_games_panel, confirm_remove_game, refresh_games
from lsmm.gui.handlers.load_order import build_load_order_panel, refresh_load_order, update_loot_buttons
from lsmm.gui.handlers.profiles import build_profiles_tab, refresh_profiles_tab
from lsmm.gui.handlers.mod_engine import build_mod_engine_tab, refresh_mod_engine_tab
from lsmm.gui.handlers import setup as setup_handler
from lsmm.core import profiles as _prof
from lsmm.gui.dialogs.api_key import show_api_key_dialog, show_nxm_api_key_hint
from lsmm.gui.dialogs.steam_path import show_steam_path_dialog
from lsmm.gui.dialogs.first_run import show_first_run_wizard
from lsmm.gui.dialogs.help import build_help_panel
from lsmm.gui.dialogs.settings import build_settings_panel, open_settings_dialog
from lsmm.gui.dialogs.update_snooze import show_update_snooze_dialog


log = logging.getLogger(__name__)

SORT_NAME, SORT_OLDEST, SORT_NEWEST = "name", "oldest", "newest"


def _mod_row_key(row):
    return getattr(row, "mod_name", None)


SORT_OPTIONS = ((SORT_NAME, "Name"), (SORT_OLDEST, "Oldest first"), (SORT_NEWEST, "Newest first"))


def _list_store_from_filter(f: Gtk.FileFilter) -> Gio.ListStore:
    store = Gio.ListStore.new(Gtk.FileFilter)
    store.append(f)
    return store


# ── Main window ───────────────────────────────────────────────────────────────

def _toggle_error_text(error: Exception) -> str:
    """One line for a toast; a conflict would list every file."""
    if isinstance(error, ConflictError):
        owners = ", ".join(sorted({owner for _file, owner in error.conflicts}))
        return f"{len(error.conflicts)} file(s) belong to {owners}"
    return str(error)


class ModManagerWindow(Adw.ApplicationWindow):
    def __init__(self, app, pending_nxm: str | None = None):
        super().__init__(application=app)
        self.set_title("Linux Steam ModManager")
        self.set_default_size(1280, 800)
        self.set_size_request(600, 420)

        self.engine = None
        self.games = _available_games()
        self._installing = False
        self._game_slug = None
        self._pending_nxm: str | None = pending_nxm
        self._se_version_cache: dict = {}
        self._se_check_in_flight: set = set()
        self._fw_update_available: set = set()
        self._tracked_cache: dict = {}
        self._tracked_fetch_in_flight: set = set()
        self._tracked_rows: list = []  # get_first_child() hits Adwaita internals on PreferencesGroup
        self._known_updates: dict[str, dict] = {}  # slug -> mod name -> last update check result
        self._listed_mods: tuple = (None, None)  # (slug, mods) of the last mod list refresh
        self._mods_generation = 0  # bumped by every refresh; a late background read is dropped
        self.accent = GameAccent()
        self.accent.enabled = get_game_accent()

        self._build_ui()
        self._update_setup_btn()
        self._update_action_sensitivity()
        self._refresh_mods()
        GLib.idle_add(self._init_steam_path)
        threading.Thread(target=self._check_for_update, daemon=True).start()

    def _build_ui(self):
        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        settings_action = Gio.SimpleAction.new("open-settings", None)
        settings_action.connect("activate", lambda a, p: open_settings_dialog(self))
        self.add_action(settings_action)
        self.get_application().set_accels_for_action("win.open-settings", ["<Ctrl>comma"])

        help_action = Gio.SimpleAction.new("show-help", None)
        help_action.connect("activate", lambda a, p: self._show_help())
        self.add_action(help_action)

        remove_game_action = Gio.SimpleAction.new("remove-game", GLib.VariantType.new("s"))
        remove_game_action.connect(
            "activate", lambda a, p: confirm_remove_game(self, p.get_string())
        )
        self.add_action(remove_game_action)

        search_action = Gio.SimpleAction.new("focus-mods-search", None)
        search_action.connect("activate", lambda a, p: self.mods_search.grab_focus())
        self.add_action(search_action)
        self.get_application().set_accels_for_action("win.focus-mods-search", ["<Ctrl>f"])

        # ── Split view: games sidebar | selected game ────────────────────────
        self.split_view = Adw.NavigationSplitView()
        self.split_view.set_min_sidebar_width(240)
        self.split_view.set_max_sidebar_width(300)
        self.split_view.set_sidebar_width_fraction(0.22)
        self.toast_overlay.set_child(self.split_view)

        # Sidebar: header with main menu, game search, list, "Add Game"
        sidebar_view = Adw.ToolbarView()
        sidebar_header = Adw.HeaderBar()
        main_menu = Gio.Menu()
        main_menu.append("Settings", "win.open-settings")
        main_menu.append("Help and About", "win.show-help")
        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name("open-menu-symbolic")
        menu_btn.set_menu_model(main_menu)
        menu_btn.set_tooltip_text("Main Menu")
        menu_btn.set_primary(True)
        sidebar_header.pack_end(menu_btn)
        sidebar_view.add_top_bar(sidebar_header)
        sidebar_view.set_content(build_games_panel(self))
        self.split_view.set_sidebar(Adw.NavigationPage.new(sidebar_view, "Games"))

        # Content: header with game name and Launch, then the game view
        content_view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        # Title area: the tab switcher for a game, a plain title otherwise
        self._title_stack = Gtk.Stack()
        self._title_stack.set_hhomogeneous(False)
        self._window_title = Adw.WindowTitle(title="Linux Steam ModManager")
        self._title_stack.add_named(self._window_title, "title")
        header.set_title_widget(self._title_stack)

        add_menu = Gio.Menu()
        add_menu.append("From File…", "win.install-from-file")
        add_menu.append("From Nexus Link…", "win.import-nxm")
        self.install_btn = Adw.SplitButton()
        self.install_btn.set_child(Adw.ButtonContent(label="Add Mod", icon_name="list-add-symbolic"))
        self.install_btn.set_menu_model(add_menu)
        self.install_btn.set_tooltip_text("Install mod archives (.zip, .7z, .rar)")
        self.install_btn.set_dropdown_tooltip("More ways to add mods")
        self.install_btn.connect("clicked", self._on_install)
        self.install_btn.set_sensitive(False)
        header.pack_end(self.install_btn)
        self._content_header = header
        content_view.add_top_bar(header)

        for name, handler in (("install-from-file", self._on_install), ("import-nxm", self._on_nxm_import)):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda a, p, h=handler: h(None))
            self.add_action(act)

        self.hero = GameHero()
        self.hero.set_visible(False)
        self.launch_btn = self.hero.launch_btn
        self.launch_btn.connect("clicked", self._on_launch_game)

        load_profile_action = Gio.SimpleAction.new("load-profile", GLib.VariantType.new("s"))
        load_profile_action.connect("activate", lambda a, p: load_profile(self, p.get_string()))
        self.add_action(load_profile_action)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content_view.set_content(content)
        self._content_page = Adw.NavigationPage.new(content_view, "Linux Steam ModManager")
        self.split_view.set_content(self._content_page)

        # Narrow windows: only one pane at a time, back button in the header
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 820sp"))
        narrow.add_setter(self.split_view, "collapsed", True)
        self.add_breakpoint(narrow)

        # Content stack: game view / settings / help
        self._content_stack = Gtk.Stack()
        self._content_stack.set_vexpand(True)
        self._content_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._content_stack.set_transition_duration(120)
        content.append(self._content_stack)

        # ── Game view (ViewStack + top switcher) ──────────────────────────────
        game_view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._view_stack = Adw.ViewStack()
        self._view_stack.set_vexpand(True)
        self._view_stack.add_titled(
            self._build_mods_panel(), "mods", "Mods"
        ).set_icon_name("package-x-generic-symbolic")
        self.load_order_panel = build_load_order_panel(self)
        self._lo_page = self._view_stack.add_titled(self.load_order_panel, "load-order", "Load Order")
        self._lo_page.set_icon_name("view-list-symbolic")
        self._lo_page.set_visible(False)
        self._view_stack.add_titled(
            build_profiles_tab(self), "profiles", "Profiles"
        ).set_icon_name("system-users-symbolic")
        self._view_stack.add_titled(
            build_mod_engine_tab(self), "mod-engine", "Engine"
        ).set_icon_name("applications-engineering-symbolic")
        self._view_stack.add_titled(
            build_activity_tab(self), "activity", "Activity"
        ).set_icon_name("document-open-recent-symbolic")
        self._view_stack.connect("notify::visible-child", self._on_tab_switched)
        view_switcher = Adw.ViewSwitcher()
        view_switcher.set_stack(self._view_stack)
        view_switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        self._title_stack.add_named(view_switcher, "switcher")
        self._title_stack.set_visible_child_name("title")
        game_view.append(self.hero)
        game_view.append(self._view_stack)
        self._content_stack.add_named(game_view, "game")

        # ── Settings page ─────────────────────────────────────────────────────
        self._content_stack.add_named(build_settings_panel(self), "settings")

        # ── Help page ─────────────────────────────────────────────────────────
        self._content_stack.add_named(build_help_panel(self), "help")

        # ── Status bar (always visible below content stack) ───────────────────
        status_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        self.status_label = Gtk.Label(label="Ready")
        self.status_label.add_css_class("dim-label")
        self.status_label.set_margin_start(12)
        self.status_label.set_margin_end(12)
        self.status_label.set_margin_top(4)
        self.status_label.set_xalign(0)
        self.status_label.set_hexpand(True)
        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        status_row.append(self.status_label)
        # Stops the running download (core.cancel); hidden when nothing can be cancelled
        self.cancel_download_btn = Gtk.Button(label="Cancel")
        self.cancel_download_btn.add_css_class("flat")
        self.cancel_download_btn.set_margin_end(8)
        self.cancel_download_btn.set_margin_top(2)
        self.cancel_download_btn.set_tooltip_text("Stop the running download")
        self.cancel_download_btn.set_visible(False)
        self.cancel_download_btn.connect("clicked", lambda *_: self._cancel_download())
        status_row.append(self.cancel_download_btn)
        status_bar.append(status_row)

        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_margin_start(12)
        self.progress_bar.set_margin_end(12)
        self.progress_bar.set_margin_bottom(4)
        self.progress_bar.set_visible(False)
        status_bar.append(self.progress_bar)

        # Only shown while something runs: idle it just said "Ready" (#159)
        self._status_revealer = Gtk.Revealer()
        self._status_revealer.set_child(status_bar)
        self._status_revealer.set_reveal_child(False)
        content.append(self._status_revealer)
        self.status_label.connect("notify::label", lambda *_: self._update_status_visibility())
        self.progress_bar.connect("notify::visible", lambda *_: self._update_status_visibility())
        self._pulse_source_id: int | None = None
        cancel.add_listener(lambda: GLib.idle_add(self._sync_cancel_button))

        # Downloads button next to Add Mod: needs the status line built above
        self.downloads_btn = DownloadsButton(self)
        self._content_header.pack_end(self.downloads_btn)
        # Keep Downloads and Add Mod apart from the view switcher, so they
        # don't read as more tabs (visual audit 2026-12-09)
        actions_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        actions_sep.add_css_class("header-actions-separator")
        self._content_header.pack_end(actions_sep)

        # Populate profiles tab initial state
        refresh_profiles_tab(self)

    def _sync_cancel_button(self) -> bool:
        self.cancel_download_btn.set_visible(cancel.active())
        return GLib.SOURCE_REMOVE

    def _cancel_download(self) -> None:
        from lsmm.gui.handlers import nxm
        nxm.cancel_current()
        self._sync_cancel_button()

    def _update_status_visibility(self) -> None:
        busy = self.status_label.get_label() not in ("", "Ready") or self.progress_bar.get_visible()
        self._status_revealer.set_reveal_child(busy)

    # ── Thin delegators (external handlers call these via win._refresh_*) ────────

    def _refresh_profiles_tab(self, mods: list | None = None):
        refresh_profiles_tab(self, mods)
        return False

    def _refresh_mod_engine_tab(self):
        refresh_mod_engine_tab(self)

    def _refresh_all(self):
        self._refresh_mods()
        self._refresh_load_order()
        self._refresh_mod_engine_tab()
        self._refresh_profiles_tab()

    # ── Progress bar helpers ──────────────────────────────────────────────────

    def _progress_start_pulse(self) -> None:
        self.progress_bar.set_visible(True)
        self.progress_bar.set_fraction(0.0)
        if self._pulse_source_id is None:
            self._pulse_source_id = GLib.timeout_add(80, self._on_pulse_tick)

    def _on_pulse_tick(self) -> bool:
        self.progress_bar.pulse()
        return True

    def _progress_set(self, fraction: float) -> None:
        if self._pulse_source_id is not None:
            GLib.source_remove(self._pulse_source_id)
            self._pulse_source_id = None
        self.progress_bar.set_visible(True)
        self.progress_bar.set_fraction(max(0.0, min(1.0, fraction)))

    def _progress_done(self) -> None:
        if self._pulse_source_id is not None:
            GLib.source_remove(self._pulse_source_id)
            self._pulse_source_id = None
        self.progress_bar.set_fraction(0.0)
        self.progress_bar.set_visible(False)

    # ── Game list ─────────────────────────────────────────────────────────────

    def _refresh_games(self):
        refresh_games(self)

    def _iter_game_rows(self):
        row = self.games_list.get_first_child()
        while row:
            if isinstance(row, Gtk.ListBoxRow):
                yield row
            row = row.get_next_sibling()

    # ── Game selection ────────────────────────────────────────────────────────

    def _select_game(self, slug: str):
        name = next((n for s, n in self.games if s == slug), slug)
        try:
            self.engine = _load_engine(slug)
        except Exception as e:
            self._toast(f"Failed to load engine: {e}")
            return

        self._game_slug = slug
        self.set_title(f"Linux Steam ModManager — {name}")
        self._content_page.set_title(name)
        self._title_stack.set_visible_child_name("switcher")
        self.hero.set_game(name)
        self.hero.set_engine_status(self._engine_status_text())
        self.hero.set_visible(True)
        self._load_game_art(slug)
        self.split_view.set_show_content(True)
        for row in self._iter_game_rows():
            if getattr(row, "_slug", None) == slug:
                if self.games_list.get_selected_row() is not row:
                    self.games_list.select_row(row)
                break
        self._content_stack.set_visible_child_name("game")
        self._update_load_order_panel()
        # Reading the mod list touches every deployed file: do it off the UI
        # thread so the window switches at once; the rows follow.
        self._refresh_mods_async(then=self._refresh_profiles_tab)
        self._refresh_load_order()
        self._update_action_sensitivity()
        self.launch_btn.set_sensitive(bool(self.engine.profile.get("steam_app_id")))
        self._refresh_mod_engine_tab()
        self._fetch_tracked_mods(slug)

        paths = getattr(self.engine, "paths", None)
        if paths and hasattr(paths, "proton_prefix") and not paths.proton_prefix.exists():
            self._toast(f"{name}: launch the game once via Steam to create the Proton prefix")
        if paths and getattr(paths, "on_microsd", False):
            self._toast(f"{name}: game is on microSD — expect slower load times")

    # ── Steam path setup ──────────────────────────────────────────────────────

    def _show_help(self):
        self._content_stack.set_visible_child_name("help")
        self._title_stack.set_visible_child_name("title")
        self._window_title.set_title("Help and About")
        self._window_title.set_subtitle("")
        self.split_view.set_show_content(True)

    def show_activity(self) -> None:
        """Open the Activity tab of the current game (Downloads popover)."""
        if not self._game_slug:
            self._toast("Select a game to see the full activity")
            return
        self._content_stack.set_visible_child_name("game")
        self._title_stack.set_visible_child_name("switcher")
        self._view_stack.set_visible_child_name("activity")
        self.split_view.set_show_content(True)

    def _show_no_game(self):
        self.set_title("Linux Steam ModManager")
        self._window_title.set_title("Linux Steam ModManager")
        self._window_title.set_subtitle("")
        self._content_page.set_title("Linux Steam ModManager")
        self._title_stack.set_visible_child_name("title")
        self.hero.set_visible(False)
        self.accent.set_art(None)
        self.launch_btn.set_sensitive(False)

    def _init_steam_path(self):
        self._refresh_games()
        GLib.idle_add(self._focus_games_list)
        if get_steam_root() is None and get_nexus_api_key() is None:
            show_first_run_wizard(self)
        elif get_steam_root() is None:
            show_steam_path_dialog(self, get_steam_candidates())
        if self._pending_nxm:
            nxm_url = self._pending_nxm
            self._pending_nxm = None
            GLib.idle_add(self._handle_startup_nxm, nxm_url)

    def _engine_status_text(self) -> str:
        engine = self.engine
        if engine is None:
            return ""
        try:
            if getattr(engine, "has_framework_setup", False):
                fw = getattr(engine, "framework_name", "Framework")
                return f"{fw} installed" if engine.is_framework_installed() else f"{fw} not installed"
            if getattr(engine, "has_script_extender", False):
                se_name = engine.profile.get("script_extender", {}).get("name", "Script Extender")
                paths = getattr(engine, "paths", None)
                loader = getattr(paths, "se_loader", None) if paths else None
                return f"{se_name} installed" if loader and loader.exists() else f"{se_name} not installed"
        except Exception:
            return ""
        return ""

    def _load_game_art(self, slug: str) -> None:
        """Steam art for the header: local cache first, one download at most."""
        app_id = str((self.engine.profile or {}).get("steam_app_id") or "") if self.engine else ""
        if not app_id.isdigit():
            self._set_art(None)
            return
        local = steam_art.find_local(get_steam_root(), app_id, "hero")
        self._set_art(local)
        if local is not None or not get_download_game_art():
            return

        def _run():
            path = steam_art.download(app_id, "hero")
            if path is not None:
                _idle_once(self._on_game_art_ready, slug, path)

        threading.Thread(target=_run, daemon=True).start()

    def _set_art(self, path) -> None:
        """Header art and, when enabled in Settings, the game's accent colour."""
        self.hero.set_art(path)
        self.accent.set_art(path)

    def _on_game_art_ready(self, slug: str, path) -> None:
        if self._game_slug == slug:
            self._set_art(path)

    def _focus_games_list(self):
        if self._game_slug is None:
            self.split_view.set_show_content(False)
            row = self.games_list.get_row_at_index(0)
            if row is not None:
                row.grab_focus()
        return False

    def _update_load_order_panel(self):
        has_lo = self.engine.has_load_order
        self._lo_page.set_visible(has_lo)
        if getattr(self, "_loot_btn", None) is not None:
            update_loot_buttons(self)

    # ── Mods panel ────────────────────────────────────────────────────────────

    def _build_mods_panel(self) -> Gtk.Box:
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        panel.set_size_request(680, -1)

        # No "Installed Mods" heading: the game header and the Mods tab already
        # say where you are (visual audit 2026-12-09)
        tools = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        tools.set_margin_top(12)
        tools.set_margin_start(12)
        tools.set_margin_end(12)
        tools.set_margin_bottom(8)
        self.mods_search = Gtk.SearchEntry()
        self.mods_search.set_placeholder_text("Search mods")
        self.mods_search.set_hexpand(True)
        self.mods_search.connect("search-changed", self._on_mods_search_changed)
        tools.append(self.mods_search)

        # Filter chips: one active at a time
        self._mods_filter = "all"
        self._filter_buttons = {}
        chips = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        chips.update_property([Gtk.AccessibleProperty.LABEL], ["Filter"])
        first = None
        for mode, label in (("all", "All"), ("on", "On"), ("off", "Off"), ("updates", "Updates"),
                            ("old", "Old"), ("problems", "Problems")):
            chip = Gtk.ToggleButton(label=label)
            chip.add_css_class("pill")
            chip.add_css_class("filter-chip")
            if first is None:
                first = chip
                chip.set_active(True)
            else:
                chip.set_group(first)
            chip.connect("toggled", self._on_filter_chip_toggled, mode)
            self._filter_buttons[mode] = chip
            chips.append(chip)
        self._filter_buttons["updates"].set_visible(False)
        self._filter_buttons["old"].set_visible(False)
        self._filter_buttons["problems"].set_visible(False)
        self._filter_buttons["problems"].set_tooltip_text(
            "Mods that share files with another mod: one of them overwrote the other")
        self._filter_buttons["old"].set_tooltip_text(
            "Mods whose file is older than two years: first suspects after a game patch")
        tools.append(chips)

        # Sort order (#date): by name, or by release/install date
        self._mods_sort = SORT_NAME
        self.sort_dropdown = Gtk.DropDown.new_from_strings([label for _k, label in SORT_OPTIONS])
        self.sort_dropdown.set_tooltip_text("Sort mods")
        self.sort_dropdown.update_property([Gtk.AccessibleProperty.LABEL], ["Sort mods"])
        self.sort_dropdown.set_valign(Gtk.Align.CENTER)
        self.sort_dropdown.connect("notify::selected", self._on_sort_changed)
        tools.append(self.sort_dropdown)

        self.update_btn = icon_label_button("Check for Updates", "view-refresh-symbolic")
        self.update_btn.add_css_class("flat")
        self.update_btn.set_tooltip_text("Check Nexus Mods for updates to installed mods")
        self.update_btn.connect("clicked", self._on_check_updates)
        self.update_btn.set_sensitive(False)
        tools.append(self.update_btn)

        # Icon plus text: "selection-mode-symbolic" is missing from some icon
        # themes, which left an empty button (live test, 2026-12-08).
        self.select_btn = Gtk.ToggleButton()
        self.select_btn.set_child(Adw.ButtonContent(label="Select", icon_name="object-select-symbolic"))
        self.select_btn.add_css_class("flat")
        self.select_btn.set_tooltip_text("Select Mods")
        self.select_btn.connect("toggled", self._on_select_toggled)
        self.select_btn.set_sensitive(False)
        tools.append(self.select_btn)

        from lsmm.gui.handlers.bulk_toggle import build_bulk_toggle_buttons
        tools.append(build_bulk_toggle_buttons(self))
        panel.append(tools)

        self.mods_content_stack = Gtk.Stack()
        self.mods_content_stack.set_vexpand(True)
        self.mods_content_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        empty_status = Adw.StatusPage()
        empty_status.set_icon_name("package-x-generic-symbolic")
        empty_status.set_title("No mods installed")
        empty_status.set_description("Use Add Mod at the top to install mod archives or Nexus links")
        self.mods_content_stack.add_named(empty_status, "empty")

        loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        loading.set_valign(Gtk.Align.CENTER)
        loading.set_halign(Gtk.Align.CENTER)
        spinner = Adw.Spinner() if hasattr(Adw, "Spinner") else Gtk.Spinner(spinning=True)
        spinner.set_size_request(32, 32)
        loading.append(spinner)
        loading_label = Gtk.Label(label="Loading mods…")
        loading_label.add_css_class("dim-label")
        loading.append(loading_label)
        self.mods_content_stack.add_named(loading, "loading")

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.mods_list = Gtk.ListBox()
        self.mods_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.mods_list.connect("row-activated", self._on_mod_row_activated)
        self.mods_list.add_css_class("boxed-list")
        self.mods_list.set_margin_start(12)
        self.mods_list.set_margin_end(12)
        self.mods_list.set_filter_func(self._mods_filter_func)
        self._group_headers = True
        self.mods_list.set_header_func(self._mods_header_func)
        scroll.set_child(self.mods_list)
        self.mods_content_stack.add_named(scroll, "list")

        panel.append(self.mods_content_stack)

        self._tracked_group = Adw.PreferencesGroup()
        self._tracked_group.set_title("Tracked on Nexus")
        self._tracked_group.set_margin_start(12)
        self._tracked_group.set_margin_end(12)
        self._tracked_group.set_margin_top(8)
        self._tracked_group.set_margin_bottom(4)
        self._tracked_group.set_visible(False)
        panel.append(self._tracked_group)

        # Selection mode action bar (#159)
        self._selection_bar = Gtk.ActionBar()
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: self._end_selection())
        self._selection_bar.pack_start(cancel)
        self._selection_label = Gtk.Label(label="Select mods")
        self._selection_bar.set_center_widget(self._selection_label)
        self._uninstall_selected_btn = Gtk.Button(label="Uninstall…")
        self._uninstall_selected_btn.add_css_class("destructive-action")
        self._uninstall_selected_btn.connect(
            "clicked", lambda _b: confirm_uninstall_selected(self, sorted(self._selected_mods)))
        self._selection_bar.pack_end(self._uninstall_selected_btn)
        self._disable_selected_btn = Gtk.Button(label="Disable")
        self._disable_selected_btn.connect(
            "clicked", lambda _b: disable_selected(self, sorted(self._selected_mods)))
        self._selection_bar.pack_end(self._disable_selected_btn)
        self._selection_revealer = Gtk.Revealer()
        self._selection_revealer.set_child(self._selection_bar)
        self._selection_revealer.set_reveal_child(False)
        panel.append(self._selection_revealer)
        self._selecting = False
        self._selected_mods: set[str] = set()
        self._update_selection_bar()
        return panel

    # ── Selection mode ────────────────────────────────────────────────────────

    def _iter_mod_rows(self):
        row = self.mods_list.get_first_child()
        while row is not None:
            if isinstance(row, ModRow):
                yield row
            row = row.get_next_sibling()

    def _on_select_toggled(self, btn) -> None:
        if btn.get_active():
            self._start_selection()
        else:
            self._end_selection()

    def _start_selection(self) -> None:
        self._selecting = True
        self._selected_mods.clear()
        for row in self._iter_mod_rows():
            row.set_selecting(True)
        self._selection_revealer.set_reveal_child(True)
        if not self.select_btn.get_active():
            self.select_btn.set_active(True)
        self._update_selection_bar()

    def _end_selection(self) -> None:
        self._selecting = False
        for row in self._iter_mod_rows():
            row.set_selecting(False)
        self._selected_mods.clear()
        self._selection_revealer.set_reveal_child(False)
        if self.select_btn.get_active():
            self.select_btn.set_active(False)
        self._update_selection_bar()

    def _on_mod_selected(self, name: str, selected: bool) -> None:
        if selected:
            self._selected_mods.add(name)
        else:
            self._selected_mods.discard(name)
        self._update_selection_bar()

    def _update_selection_bar(self) -> None:
        n = len(self._selected_mods)
        self._selection_label.set_label("Select mods" if n == 0 else f"{mods_label(n)} selected")
        self._uninstall_selected_btn.set_label(f"Uninstall {mods_label(n)}…" if n else "Uninstall…")
        self._disable_selected_btn.set_label(f"Disable {mods_label(n)}" if n else "Disable")
        self._uninstall_selected_btn.set_sensitive(n > 0)
        self._disable_selected_btn.set_sensitive(n > 0)

    def _on_tab_switched(self, stack, _param):
        if not self.engine:
            return
        name = stack.get_visible_child_name()
        if name == "profiles":
            self._refresh_profiles_tab()
        elif name == "mod-engine":
            self._refresh_mod_engine_tab()
        elif name == "mods":
            self._refresh_mods()
        elif name == "load-order":
            self._refresh_load_order()

    # ── Mod list ──────────────────────────────────────────────────────────────

    @staticmethod
    def _read_mod_data(engine, slug) -> tuple[list, dict, dict]:
        """Mods, manifest and conflicts of a game; safe to run in a thread.

        Raises when the mod list itself cannot be read; dates and conflict
        hints are optional.
        """
        mods = engine.list_mods()
        manifest: dict = {}
        conflicts: dict = {}
        try:
            from lsmm.core.installer import load_manifest
            manifest = load_manifest(slug)
            mod_age.add_install_dates(mods, manifest)
        except Exception:
            log.debug("No install dates for the mod list", exc_info=True)
        try:
            conflicts = engine.mod_conflicts()
        except Exception:
            log.debug("No conflict hints for the mod list", exc_info=True)
        if not isinstance(manifest, dict):
            manifest = {}
        if not isinstance(conflicts, dict):
            conflicts = {}
        return mods, manifest, conflicts

    def _clear_mod_rows(self) -> None:
        while child := self.mods_list.get_first_child():
            self.mods_list.remove(child)
        if self._selected_mods:
            self._selected_mods.clear()
            self._update_selection_bar()

    def _refresh_mods_async(self, then=None) -> None:
        """Like _refresh_mods, but reads the mods in a background thread.

        ``then(mods)`` runs on the main loop once the rows are built.
        """
        self._mods_generation += 1
        gen = self._mods_generation
        engine, slug = self.engine, self._game_slug
        self._listed_mods = (None, None)
        self._clear_mod_rows()
        if engine is None:
            self._refresh_mods()
            return
        self.mods_content_stack.set_visible_child_name("loading")

        def run():
            try:
                data, error = self._read_mod_data(engine, slug), None
            except Exception as e:  # noqa: BLE001 - shown as a toast
                data, error = None, e
            _idle_once(self._on_mod_data_ready, gen, slug, data, error, then)

        threading.Thread(target=run, daemon=True, name="lsmm-mod-list").start()

    def _on_mod_data_ready(self, gen, slug, data, error, then) -> None:
        if gen != self._mods_generation or slug != self._game_slug:
            return  # another game or a newer refresh took over
        if error is not None:
            self._toast(f"Could not load mod list: {error}")
            self.mods_content_stack.set_visible_child_name("empty")
            self._update_active_set_label([])
            if then is not None:
                then(None)
            return
        self._refresh_mods(data)
        self._warn_windows_paths(slug)
        if then is not None:
            listed = self._listed_mods
            then(listed[1] if listed[0] == slug else None)

    def _refresh_mods(self, data: tuple | None = None):
        """Rebuild the mod rows; ``data`` from _read_mod_data skips the read.

        Stays where the user was (scroll position, row) unless the game changed.
        """
        same_game = getattr(self, "_mods_list_slug", None) == self._game_slug
        position = list_keep.snapshot(self.mods_list, _mod_row_key) if same_game else None
        self._mods_list_slug = self._game_slug
        self._fill_mods_list(data)
        if position is not None:
            list_keep.restore(self.mods_list, position, _mod_row_key)
        else:
            scrolled = self.mods_list.get_ancestor(Gtk.ScrolledWindow)
            if scrolled is not None:
                scrolled.get_vadjustment().set_value(0)

    def _fill_mods_list(self, data: tuple | None = None):
        self._mods_generation += 1
        self._listed_mods = (None, None)
        self._clear_mod_rows()

        if not self.engine:
            self.mods_content_stack.set_visible_child_name("empty")
            return

        if data is None:
            try:
                data = self._read_mod_data(self.engine, self._game_slug)
            except Exception as e:
                self._toast(f"Could not load mod list: {e}")
                self.mods_content_stack.set_visible_child_name("empty")
                return
        mods, self._row_manifest, self._row_conflicts = data

        # Check for pending collection mods even if no installed mods yet
        active_name_check = _prof.get_active(self._game_slug) if self._game_slug else None
        has_collection = bool(
            active_name_check
            and active_name_check not in _prof.SYSTEM_PROFILES
            and (_prof.get(self._game_slug, active_name_check) or {}).get("collection_mods")
        )
        if not mods and not has_collection:
            self.mods_content_stack.set_visible_child_name("empty")
            self._listed_mods = (self._game_slug, mods)
            self._update_active_set_label(mods)
            return

        self.mods_content_stack.set_visible_child_name("list")

        active_name = _prof.get_active(self._game_slug) if self._game_slug else None
        in_system = active_name in _prof.SYSTEM_PROFILES if active_name else True
        profile_data = (_prof.get(self._game_slug, active_name) or {}) if not in_system else {}
        collection_mods = profile_data.get("collection_mods")

        if collection_mods:
            game_domain = profile_data.get("collection_game_domain", "")
            # Build mod_id → installed mod dict for matching
            id_to_mod = {}
            for mod in mods:
                nexus = mod.get("nexus") or {}
                mid = nexus.get("mod_id")
                if mid:
                    id_to_mod[int(mid)] = mod
                # also try filename-based ID
                import re as _re
                hit = _re.search(r"-(\d{4,})-\d+(?:-\d+)*$", mod["name"])
                if hit:
                    id_to_mod.setdefault(int(hit.group(1)), mod)

            shown_mod_names: set[str] = set()
            for col_mod in sorted(collection_mods, key=lambda m: m["name"].lower()):
                mid = col_mod.get("mod_id")
                matched = id_to_mod.get(int(mid)) if mid else None
                if matched:
                    shown_mod_names.add(matched["name"])
                    self.mods_list.append(self._make_mod_row(matched))
                else:
                    self.mods_list.append(PendingModRow(col_mod, game_domain))

            # Extra installed mods not in collection
            for mod in sorted(mods, key=self._mod_sort_key):
                if mod["name"] not in shown_mod_names:
                    self.mods_list.append(self._make_mod_row(mod))
            self._group_headers = False
        else:
            order = {g: i for i, g in enumerate(GROUP_ORDER)}
            for mod in sorted(mods, key=lambda m: (order[mod_group(m)], self._mod_sort_key(m))):
                self.mods_list.append(self._make_mod_row(mod))
            self._group_headers = True

        self._update_filter_counts(mods)
        self.mods_list.invalidate_headers()
        self._listed_mods = (self._game_slug, mods)
        self._update_active_set_label(mods)

    def _mod_sort_key(self, mod: dict) -> tuple:
        if self._mods_sort == SORT_NAME:
            return (mod["name"].lower(),)
        return mod_age.sort_key(mod, newest_first=self._mods_sort == SORT_NEWEST)

    def _on_sort_changed(self, dropdown, _pspec) -> None:
        index = dropdown.get_selected()
        if 0 <= index < len(SORT_OPTIONS):
            self._mods_sort = SORT_OPTIONS[index][0]
            self._refresh_mods()

    def _conflict_hint(self, name: str) -> dict:
        """Text and tooltip of the row's conflict line, empty without conflict."""
        conflicts = getattr(self, "_row_conflicts", None)
        others = conflicts.get(name) if isinstance(conflicts, dict) else None
        if not others:
            return {}
        manifest = getattr(self, "_row_manifest", None)
        manifest = manifest if isinstance(manifest, dict) else {}
        return {"conflict": conflict_text(name, others, manifest), "conflict_tip": conflict_tooltip(others)}

    def _make_mod_row(self, mod: dict) -> ModRow:
        updates = self._known_updates.get(self._game_slug or "", {})
        entry = updates.get(mod["name"])
        current = str((mod.get("nexus") or {}).get("version") or "")
        if entry is not None and current and entry["old_version"] and current != entry["old_version"]:
            updates.pop(mod["name"], None)  # updated meanwhile
            entry = None
        row = ModRow(
            mod, self._on_toggle_mod,
            update_version=entry["new_version"] if entry else None,
            on_update=self._on_update_one,
            on_uninstall=self._confirm_uninstall,
            on_select=self._on_mod_selected,
            **self._conflict_hint(mod["name"]),
        )
        if self._selecting:
            row.set_selecting(True)
        return row

    def _mods_header_func(self, row, before) -> None:
        group = getattr(row, "group", GROUP_MODS)
        prev = getattr(before, "group", GROUP_MODS) if before is not None else None
        if not self._group_headers or group == prev:
            row.set_header(None)
            return
        label = Gtk.Label(label=GROUP_TITLES[group])
        label.set_xalign(0)
        label.add_css_class("heading")
        label.add_css_class("mods-group-header")
        row.set_header(label)

    def set_known_updates(self, slug: str, rows: list) -> None:
        """Remember the last update check so rows can offer 'Update to …' (#158)."""
        self._known_updates[slug] = {
            r[0]: {"row": r, "new_version": r[2], "old_version": r[6] if len(r) > 6 else ""}
            for r in rows
        }
        if slug == self._game_slug:
            self._refresh_mods()

    def _on_update_one(self, mod_name: str) -> None:
        entry = self._known_updates.get(self._game_slug or "", {}).get(mod_name)
        if entry is None:
            return
        from lsmm.gui.dialogs.update_results import show_update_results
        show_update_results(self, [entry["row"]], [])

    def _update_active_set_label(self, mods: list | None = None):
        """Profile menu and mod counts in the game header.

        ``mods`` may pass a mod list read a moment ago, to skip a second read.
        """
        if not self._game_slug or not self.engine:
            self.hero.set_profiles([], None)
            self.hero.set_counts(0, 0)
            return False
        if mods is None:
            try:
                mods = self.engine.list_mods()
            except Exception:
                mods = []
        current = [m["name"] for m in mods if m.get("active")]
        self.hero.set_counts(len(mods), len(current))
        name = _prof.get_active(self._game_slug)
        names = list(_prof.SYSTEM_PROFILES) + list(_prof.load_all(self._game_slug))
        dirty = bool(name) and _prof.is_dirty(self._game_slug, name, current)
        self.hero.set_profiles(names, name, dirty)

    def _mods_filter_func(self, row: Gtk.ListBoxRow) -> bool:
        mode = self._mods_filter
        if mode != "all":
            if not isinstance(row, ModRow):
                return False
            if mode == "on" and not row.is_active:
                return False
            if mode == "off" and row.is_active:
                return False
            if mode == "updates" and not row.has_update:
                return False
            if mode == "old" and not row.is_old:
                return False
            if mode == "problems" and not row.has_problem:
                return False
        query = self.mods_search.get_text().strip().lower()
        if not query:
            return True
        if isinstance(row, (ModRow, PendingModRow)):
            return query in row.mod_name.lower()
        return True

    def _set_mods_filter(self, mode: str) -> None:
        self._mods_filter = mode
        self.mods_list.invalidate_filter()

    def _update_filter_counts(self, mods: list) -> None:
        on = sum(1 for m in mods if m.get("active"))
        n_updates = len(self._known_updates.get(self._game_slug or "", {}))
        self._filter_buttons["all"].set_label(f"All {len(mods)}")
        self._filter_buttons["on"].set_label(f"On {on}")
        self._filter_buttons["off"].set_label(f"Off {len(mods) - on}")
        self._filter_buttons["updates"].set_label(f"Updates {n_updates}")
        self._filter_buttons["updates"].set_visible(n_updates > 0)
        n_old = sum(1 for m in mods if mod_group(m) != GROUP_UNMANAGED and mod_age.is_old(m))
        self._filter_buttons["old"].set_label(f"Old {n_old}")
        self._filter_buttons["old"].set_visible(n_old > 0)
        conflicts = getattr(self, "_row_conflicts", None) or {}
        n_problems = sum(1 for m in mods if m["name"] in conflicts)
        self._filter_buttons["problems"].set_label(f"Problems {n_problems}")
        self._filter_buttons["problems"].set_visible(n_problems > 0)
        if (n_updates == 0 and self._mods_filter == "updates") or (n_old == 0 and self._mods_filter == "old") or (
                n_problems == 0 and self._mods_filter == "problems"):
            self._filter_buttons["all"].set_active(True)

    def _on_filter_chip_toggled(self, chip, mode: str) -> None:
        if chip.get_active():
            self._set_mods_filter(mode)

    def _on_mods_search_changed(self, _entry):
        self.mods_list.invalidate_filter()

    def _on_launch_game(self, _btn):
        if not self.engine:
            return
        app_id = self.engine.profile.get("steam_app_id", "")
        if not app_id:
            self._toast("No Steam App ID for this game")
            return

        from lsmm.core.desktop import open_uri
        try:
            if not open_uri(f"steam://rungameid/{app_id}"):
                raise RuntimeError("xdg-open not found")
            self._toast("Launching via Steam…")
        except Exception as e:
            self._toast(f"Launch failed: {e}")

    def _on_mod_row_activated(self, _list, row):
        from lsmm.gui.widgets.mod_row import ModRow
        if isinstance(row, ModRow):
            row.toggle()

    def _on_toggle_mod(self, mod_name: str, active: bool):
        engine, slug = self.engine, self._game_slug

        def run():
            try:
                if active:
                    engine.enable_mod(mod_name)
                else:
                    engine.disable_mod(mod_name)
            except Exception as error:  # noqa: BLE001 - shown as a toast
                verb = "enable" if active else "disable"
                log.exception("Could not %s %s", verb, mod_name)
                report_failure(self, verb.capitalize(), mod_name, error,
                               f"Could not {verb} {mod_name}: {_toggle_error_text(error)}")
            GLib.idle_add(self._after_mod_toggled, slug)
            if engine.has_load_order:
                GLib.idle_add(self._refresh_load_order)
        threading.Thread(target=run, daemon=True).start()

    def _after_mod_toggled(self, slug: str | None) -> None:
        """Bring header, filter chips and rows in line with the mods on disk."""
        if slug != self._game_slug or not self.engine:
            return  # another game was selected meanwhile
        try:
            mods = self.engine.list_mods()
        except Exception:
            log.warning("Could not re-read the mod list after a toggle", exc_info=True)
            return
        try:
            mod_age.add_install_dates(mods, self._row_manifest)  # for the "Old" count
        except Exception:
            log.debug("No install dates for the mod list", exc_info=True)
        active = {m["name"]: bool(m.get("active")) for m in mods}
        row = self.mods_list.get_first_child()
        while row is not None:
            if isinstance(row, ModRow) and row.mod_name in active:
                row.set_active_silently(active[row.mod_name])
            row = row.get_next_sibling()
        self._update_filter_counts(mods)
        self.mods_list.invalidate_filter()
        self._update_active_set_label(mods)

    # ── Install ───────────────────────────────────────────────────────────────

    def _update_action_sensitivity(self):
        has_engine = self.engine is not None
        self.install_btn.set_sensitive(has_engine)
        self.update_btn.set_sensitive(has_engine)
        self.select_btn.set_sensitive(has_engine)
        for name in ("install-from-file", "import-nxm"):
            action = self.lookup_action(name)
            if action is not None:
                action.set_enabled(has_engine)
        if not has_engine and self._selecting:
            self._end_selection()
        from lsmm.gui.handlers.bulk_toggle import update_bulk_toggle_sensitivity
        update_bulk_toggle_sensitivity(self)

    def _on_install(self, _btn):
        if not self.engine:
            return
        dialog = Gtk.FileDialog()
        dialog.set_title("Select mod archives")

        filters = Gtk.FileFilter()
        filters.set_name("Mod archives")
        filters.add_pattern("*.zip")
        filters.add_pattern("*.7z")
        filters.add_pattern("*.rar")
        dialog.set_filters(_list_store_from_filter(filters))
        dialog.open_multiple(self, None, self._on_files_selected)

    def _on_files_selected(self, dialog, result):
        try:
            files = dialog.open_multiple_finish(result)
        except Exception:
            return
        paths = [Path(files.get_item(i).get_path()) for i in range(files.get_n_items())]
        if not paths:
            return
        install_batch(self, paths)

    # ── Uninstall ─────────────────────────────────────────────────────────────

    def _confirm_uninstall(self, mod_name: str) -> None:
        if not self.engine:
            return
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Uninstall mod?",
            body=f'This will remove all files for "{mod_name}".',
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("uninstall", "Uninstall")
        dialog.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda d, r: self._do_uninstall(mod_name) if r == "uninstall" else None)
        dialog.present()

    def _do_uninstall(self, mod_name: str):
        do_uninstall(self, mod_name)

    # ── Load order ────────────────────────────────────────────────────────────

    def _refresh_load_order(self):
        refresh_load_order(self)

    # ── NXM import ────────────────────────────────────────────────────────────

    def _handle_startup_nxm(self, url: str) -> bool:
        from lsmm.core.nexus import parse_nxm
        parsed = parse_nxm(url)
        if not parsed:
            self._toast(f"Invalid NXM URL: {url[:60]}")
            return GLib.SOURCE_REMOVE

        slug = _find_game_by_nexus_domain(parsed.get("game_domain", ""))
        if slug:
            for row in self._iter_game_rows():
                if getattr(row, "_slug", None) == slug:
                    self.games_list.select_row(row)
                    break
            self._select_game(slug)
        else:
            self._toast(f"No profile for Nexus domain: {parsed.get('game_domain')}")
            return GLib.SOURCE_REMOVE

        api_key = get_nexus_api_key()
        if not api_key:
            show_nxm_api_key_hint(self)
            return GLib.SOURCE_REMOVE

        do_nxm_import(self, url, api_key)
        return GLib.SOURCE_REMOVE

    def handle_nxm_url(self, url: str) -> None:
        """Called by ModManagerApp when an NXM URL arrives in a running instance."""
        self.present()
        GLib.idle_add(self._handle_startup_nxm, url)

    def _on_nxm_import(self, _btn):
        if not self.engine:
            return

        api_key = get_nexus_api_key()
        if not api_key:
            show_api_key_dialog(self, nxm_callback=lambda: self._on_nxm_import(None))
            return

        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Import from Nexus Mods",
            body='Paste the nxm:// link (from "Mod Manager Download" on Nexus):',
        )
        entry = Gtk.Entry()
        entry.set_placeholder_text("nxm://starfield/mods/.../files/...")
        entry.set_margin_start(16)
        entry.set_margin_end(16)
        entry.set_margin_bottom(8)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("import", "Import")
        dialog.set_response_appearance("import", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("import")
        dialog.connect(
            "response",
            lambda d, r: self._handle_startup_nxm(entry.get_text()) if r == "import" else None,
        )
        dialog.present()

    # ── Update check ──────────────────────────────────────────────────────────

    def _on_check_updates(self, _btn):
        if not self.engine:
            return
        api_key = get_nexus_api_key()
        if not api_key:
            self._toast("Nexus API key not set — open Settings to add one")
            return
        do_check_updates(self, api_key)

    # ── Profiles ──────────────────────────────────────────────────────────────

    def _get_installed_nexus_mod_ids(self, game_slug: str) -> set:
        """Return set of nexus mod_ids installed for this game."""
        from lsmm.core.installer import load_manifest
        manifest = load_manifest(game_slug)
        ids: set = set()
        for mod_name, entry in manifest.items():
            if entry.get("game") not in (None, game_slug):
                continue
            nexus = entry.get("nexus") or {}
            if nexus.get("mod_id"):
                ids.add(int(nexus["mod_id"]))
                continue
            hit = re.search(r"-(\d{4,})-\d+(?:-\d+)*$", mod_name)
            if hit:
                ids.add(int(hit.group(1)))
        if self.engine and hasattr(self.engine, "filesystem_nexus_ids"):
            ids |= self.engine.filesystem_nexus_ids()
        return ids

    def _fetch_tracked_mods(self, slug: str) -> None:
        api_key = get_nexus_api_key()
        if not api_key:
            return
        if slug in self._tracked_cache:
            self._populate_tracked_group(slug)
            return
        if slug in self._tracked_fetch_in_flight:
            return
        self._tracked_fetch_in_flight.add(slug)

        def _bg(s=slug, key=api_key):
            from lsmm.core.nexus import get_tracked_mods
            try:
                mods = get_tracked_mods(key)
            except Exception:
                mods = []
            self._tracked_cache[s] = mods
            self._tracked_fetch_in_flight.discard(s)
            GLib.idle_add(lambda: self._populate_tracked_group(s) or False)

        threading.Thread(target=_bg, daemon=True).start()

    def _populate_tracked_group(self, slug: str) -> None:
        if self._game_slug != slug:
            return

        for row in self._tracked_rows:
            self._tracked_group.remove(row)
        self._tracked_rows.clear()

        tracked = self._tracked_cache.get(slug, [])
        if not tracked:
            self._tracked_group.set_visible(False)
            return

        profile = self.engine.profile if self.engine else {}
        nexus_domain = profile.get("nexus_domain", "")
        installed_ids = self._get_installed_nexus_mod_ids(slug)

        uninstalled = [
            m for m in tracked
            if m.get("domain_name", "").lower() == nexus_domain.lower()
            and int(m.get("mod_id", 0)) not in installed_ids
        ]

        if not uninstalled:
            self._tracked_group.set_visible(False)
            return

        self._tracked_group.set_visible(True)
        for mod in uninstalled:
            mod_id = mod.get("mod_id")
            mod_name = mod.get("name") or f"Mod #{mod_id}"
            row = Adw.ActionRow()
            row.set_title(mod_name)
            nexus_url = f"https://www.nexusmods.com/{nexus_domain}/mods/{mod_id}"
            open_btn = Gtk.Button(label="Open")
            open_btn.set_valign(Gtk.Align.CENTER)
            open_btn.add_css_class("flat")
            open_btn.connect("clicked", lambda _b, url=nexus_url: self._open_nexus_page(url))
            row.add_suffix(open_btn)
            self._tracked_group.add(row)
            self._tracked_rows.append(row)

    def _open_nexus_page(self, url: str) -> None:
        from lsmm.core.desktop import open_uri
        try:
            if not open_uri(url):
                raise RuntimeError("xdg-open not found")
        except Exception as e:
            self._toast(f"Could not open browser: {e}")

    # ── Header actions ────────────────────────────────────────────────────────

    def _update_setup_btn(self):
        if not self.engine:
            self.setup_btn.set_label("Script Extender")
            self.setup_btn.set_sensitive(False)
            self.setup_btn.set_tooltip_text("Select a game first")
            return
        self.setup_btn.set_sensitive(True)
        if getattr(self.engine, "has_framework_setup", False):
            installed = self.engine.is_framework_installed()
            fw = getattr(self.engine, "framework_name", "BepInEx")
            slug = self._game_slug or ""
            update_available = slug in self._fw_update_available
            if not installed:
                self.setup_btn.set_label(f"Install {fw}")
                self.setup_btn.set_tooltip_text(f"Download and install {fw} into the game folder")
            elif update_available:
                self.setup_btn.set_label(f"Update {fw}")
                self.setup_btn.set_tooltip_text(f"A newer version of {fw} is available — click to update")
            else:
                self.setup_btn.set_label(f"Reinstall {fw}")
                self.setup_btn.set_tooltip_text(f"{fw} is installed")
        elif self.engine.has_script_extender:
            se = self.engine.profile.get("script_extender", {})
            se_name = se.get("name", "Script Extender")
            paths = getattr(self.engine, "paths", None)
            se_installed = bool(paths and paths.se_loader and paths.se_loader.exists())
            can_auto_install = bool(se.get("github_repo"))
            self.setup_btn.set_label(f"Set Up {se_name} Again" if se_installed else f"Install {se_name}")
            if se_installed:
                self.setup_btn.set_sensitive(True)
                self.setup_btn.set_tooltip_text(
                    f"{se_name} is installed — click to (re)create the Steam launch wrapper"
                )
            elif can_auto_install:
                self.setup_btn.set_sensitive(True)
                self.setup_btn.set_tooltip_text(
                    f"Download and install {se_name} into the game folder"
                )
            else:
                self.setup_btn.set_sensitive(True)
                download_page = se.get("download_page")
                self.setup_btn.set_tooltip_text(
                    f"Open {se_name} download page" if download_page
                    else f"{se_name} must be installed manually — click for instructions"
                )
        else:
            self.setup_btn.set_label("Script Extender")
            self.setup_btn.set_sensitive(False)
            self.setup_btn.set_tooltip_text("No script extender for this game")

    def _on_setup_btn(self, _btn):
        setup_handler.handle_setup_btn(self)

    # ── Update check ──────────────────────────────────────────────────────────

    def _check_for_update(self):
        if not get_check_updates_on_launch():
            return
        from lsmm.core import selfupdate
        if selfupdate.install_kind() == "git":
            from lsmm.gui.dialogs.self_update import check_git_in_background
            check_git_in_background(self)
            return
        result = check_for_update()
        if result:
            tag, url = result
            if not is_update_snoozed(tag):
                GLib.idle_add(show_update_snooze_dialog, self, tag, url)

    # ── Utilities ─────────────────────────────────────────────────────────────

    def _warn_windows_paths(self, slug) -> None:
        """Once per game and session: name mods installed with Windows paths.

        Older LSMM versions unpacked "bin\\x64\\foo.dll" from some zips as one
        file in the wrong place; installing the mod again fixes it.
        """
        warned = self.__dict__.setdefault("_windows_path_warned", set())
        if slug in warned:
            return
        warned.add(slug)
        try:
            from lsmm.core.installer import mods_with_windows_paths
            names = mods_with_windows_paths(slug)
        except Exception:  # noqa: BLE001 - only a hint, never block the list
            log.debug("Windows path check failed", exc_info=True)
            return
        if not names:
            return
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        log.warning("Mods installed with Windows paths, reinstall needed: %s", ", ".join(names))
        toast = Adw.Toast(title=GLib.markup_escape_text(
            f"Installed with broken Windows paths, please install again: {shown}"
        ))
        toast.set_timeout(0)
        self.toast_overlay.add_toast(toast)

    def _toast(self, message: str):
        toast = Adw.Toast(title=GLib.markup_escape_text(message))
        self.toast_overlay.add_toast(toast)

    def _toast_details(self, message: str, entry) -> None:
        """Toast for a failed operation with a "Details" button (issue #73)."""
        from lsmm.gui.dialogs.details import show_details_dialog
        toast = Adw.Toast(title=GLib.markup_escape_text(message))
        toast.set_timeout(8)
        toast.set_button_label("Details")
        toast.connect("button-clicked", lambda _t: show_details_dialog(self, entry))
        self.toast_overlay.add_toast(toast)

    def activity_lines(self) -> list[str]:
        """Activity entries for the log export."""
        from lsmm.core.activity import ACTIVITY
        return ACTIVITY.lines()
