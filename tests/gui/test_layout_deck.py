"""Layout smoke tests for Steam Deck sized screens (issue #96).

Not pixel tests: they check that the main window and the critical dialogs
can be shown at 1280x800, that their minimum size fits that screen, and
that long content goes into a scrollable container instead of growing the
window. Runs under Xvfb in CI with fake data only.
"""
import threading
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gio, GLib, Gtk
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import config  # noqa: E402
from lsmm.core.fomod import FomodConfig, FomodGroup, FomodPlugin, FomodStep  # noqa: E402

DECK_W, DECK_H = 1280, 800


def pump(rounds: int = 30) -> None:
    ctx = GLib.MainContext.default()
    for _ in range(rounds):
        ctx.iteration(False)


def min_size(widget) -> tuple[int, int]:
    """Smallest size the widget accepts: min width, then min height at that width."""
    min_w = widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    min_h = widget.measure(Gtk.Orientation.VERTICAL, max(min_w, 1))[0]
    return min_w, min_h


def assert_fits_deck(widget, label: str) -> None:
    w, h = min_size(widget)
    assert w <= DECK_W and h <= DECK_H, f"{label} needs at least {w}x{h}, Steam Deck is {DECK_W}x{DECK_H}"


def new_toplevels(before: set) -> list:
    tops = Gtk.Window.get_toplevels()
    return [tops.get_item(i) for i in range(tops.get_n_items()) if tops.get_item(i) not in before]


def toplevels() -> set:
    tops = Gtk.Window.get_toplevels()
    return {tops.get_item(i) for i in range(tops.get_n_items())}


def find(widget, cls):
    stack = [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, cls):
            return w
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


@pytest.fixture()
def parent():
    win = Gtk.Window()
    win.set_default_size(DECK_W, DECK_H)
    win._toast = MagicMock()
    win.present()
    pump()
    yield win
    for top in toplevels():
        top.destroy()
    pump()


@pytest.fixture(scope="module")
def app():
    from lsmm.gui.app import ModManagerApp
    application = ModManagerApp()
    application.set_flags(application.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
    application.register(None)
    return application


@pytest.fixture()
def main_window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [])
    from lsmm.gui.window import ModManagerWindow
    # No launch update check: from a git checkout it runs a real `git fetch`,
    # and a commit landing on main during CI opened an "Update available"
    # dialog in a later test (CI run #248).
    monkeypatch.setattr(ModManagerWindow, "_check_for_update", lambda self: None)
    win = ModManagerWindow(app)
    win.present()
    pump(60)
    yield win
    win.destroy()
    pump()


def test_main_window_defaults_to_and_fits_deck_resolution(main_window):
    width, height = main_window.get_default_size()
    assert (width, height) == (DECK_W, DECK_H)
    assert_fits_deck(main_window, "Main window")


def test_every_main_tab_fits_deck_resolution(main_window):
    stack = main_window._view_stack
    pages = stack.get_pages()
    names = [pages.get_item(i).get_name() for i in range(pages.get_n_items())]
    assert "activity" in names
    for name in names:
        stack.set_visible_child_name(name)
        pump()
        assert_fits_deck(main_window, f"Main window on tab {name!r}")


def _big_fomod() -> FomodConfig:
    plugins = [
        FomodPlugin(f"Option {i} with a fairly long descriptive name", "Description " * 12,
                    [(f"src/{i}.esp", f"{i}.esp")], "Optional")
        for i in range(12)
    ]
    groups = [FomodGroup(f"Group {g}", "SelectAny", plugins) for g in range(3)]
    return FomodConfig("Huge FOMOD Installer", [], [FomodStep("Choose", groups)])


def test_fomod_dialog_with_many_options_fits_and_scrolls(parent):
    from lsmm.gui.dialogs.fomod import show_fomod_dialog
    before = toplevels()
    show_fomod_dialog(parent, _big_fomod(), lambda files: None)
    pump()
    dialogs = new_toplevels(before)
    assert len(dialogs) == 1
    assert_fits_deck(dialogs[0], "FOMOD dialog")
    assert find(dialogs[0], Gtk.ScrolledWindow) is not None


def test_fomod_dialog_opens(parent):
    """Regression: the dialog called set_hscrollbar_policy, which GTK 4 does not have."""
    from lsmm.gui.dialogs.fomod import show_fomod_dialog
    before = toplevels()
    show_fomod_dialog(parent, _big_fomod(), lambda files: None)
    assert new_toplevels(before)


def test_conflict_dialog_with_many_long_paths_fits(parent):
    from lsmm.gui.dialogs.conflict import show_conflict_dialog
    conflicts = [(f"Data/textures/{'very_long_folder_name/' * 6}file_{i}.dds", f"Mod {i}")
                 for i in range(500)]
    before = toplevels()
    show_conflict_dialog(parent, conflicts, "Big Texture Pack", threading.Event(), [False])
    pump()
    dialogs = new_toplevels(before)
    assert len(dialogs) == 1
    assert_fits_deck(dialogs[0], "Conflict dialog")
    assert find(dialogs[0], Gtk.ScrolledWindow) is not None


def test_variant_dialog_with_many_options_fits_and_returns_choice(parent):
    from lsmm.gui.dialogs.variant import show_variant_dialog
    variants = [f"Option {i} - {'with a rather long description ' * 3}" for i in range(40)]
    before = toplevels()
    event, result = threading.Event(), [None]
    show_variant_dialog(parent, variants, "NoExitCrouch-1234.zip", event, result)
    pump()
    dialogs = new_toplevels(before)
    assert len(dialogs) == 1
    assert_fits_deck(dialogs[0], "Variant dialog")
    assert find(dialogs[0], Gtk.ScrolledWindow) is not None
    second = find(dialogs[0], Gtk.ScrolledWindow).get_child()
    buttons = []
    stack = [second]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.CheckButton):
            buttons.append(w)
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    assert len(buttons) == 40
    target = next(b for b in buttons if b.get_child().get_label() == variants[3])
    target.set_active(True)
    dialogs[0].response("install")
    pump()
    assert event.is_set() and result[0] == variants[3]


def test_update_results_with_many_mods_fits(parent):
    from lsmm.gui.dialogs.update_results import show_update_results
    updates = [(f"Mod number {i}", "1", "2.0", "skyrimspecialedition", i, i + 1000, "1.0")
               for i in range(80)]
    errors = [f"Mod {i}: HTTP 500" for i in range(20)]
    before = toplevels()
    show_update_results(parent, updates, errors)
    pump()
    dialogs = new_toplevels(before)
    assert len(dialogs) == 1
    assert_fits_deck(dialogs[0], "Update results dialog")


def test_error_details_dialog_with_long_traceback_fits(parent):
    from lsmm.core.activity import ActivityLog, ERROR
    from lsmm.gui.dialogs.details import show_details_dialog
    try:
        raise RuntimeError("x" * 400)
    except RuntimeError as e:
        entry = ActivityLog().add("Install", "Some Mod.7z", ERROR, exc=e)
    entry.details += "\n".join(f"log line {i} " + "y" * 200 for i in range(300))
    dialog = show_details_dialog(parent, entry)
    dialog._details_expander.set_expanded(True)
    pump()
    assert_fits_deck(dialog, "Error details dialog")


def test_api_key_and_first_run_dialogs_fit(parent):
    from lsmm.gui.dialogs.api_key import show_api_key_dialog
    from lsmm.gui.dialogs.first_run import show_first_run_wizard
    before = toplevels()
    show_api_key_dialog(parent)
    show_first_run_wizard(parent)
    pump()
    dialogs = new_toplevels(before)
    assert len(dialogs) == 2
    for dialog in dialogs:
        assert_fits_deck(dialog, dialog.get_heading() if isinstance(dialog, Adw.MessageDialog) else "dialog")


def test_mods_is_the_first_tab_and_shown_first(main_window):
    """Issue #155: Mods is the core of the app, so it comes first."""
    pages = main_window._view_stack.get_pages()
    names = [pages.get_item(i).get_name() for i in range(pages.get_n_items())]
    assert names == ["mods", "load-order", "profiles", "mod-engine", "activity"]
    assert main_window._view_stack.get_visible_child_name() == "mods"


def test_games_sidebar_stays_visible_on_deck(main_window):
    """Issue #157: at 1280x800 the game list is a fixed sidebar, not an overlay."""
    assert isinstance(main_window.split_view, Adw.NavigationSplitView)
    assert not main_window.split_view.get_collapsed()
    assert main_window.games_list.get_mapped()


def test_main_menu_has_settings_and_help(main_window):
    assert main_window.lookup_action("open-settings") is not None
    assert main_window.lookup_action("show-help") is not None
    assert main_window.lookup_action("remove-game") is not None
    main_window.activate_action("win.show-help", None)
    pump()
    assert main_window._content_stack.get_visible_child_name() == "help"


def _engine_with_mods():
    from unittest.mock import MagicMock
    engine = MagicMock()
    engine.list_mods.return_value = [
        {"name": "RED4ext", "active": True, "kind": "framework"},
        {"name": "ArchiveXL", "active": True},
        {"name": "Nova LUT", "active": False},
    ]
    engine.has_load_order = False
    engine.has_framework_setup = False
    engine.has_script_extender = False
    engine.profile = {}
    engine.paths = None
    return engine


def test_selection_mode_selects_mods_and_resets(main_window):
    """Issue #159: several mods can be picked for Disable / Uninstall."""
    main_window.engine = _engine_with_mods()
    main_window._game_slug = "cyberpunk2077"
    main_window._refresh_mods()
    main_window._update_action_sensitivity()
    assert main_window.select_btn.get_sensitive()
    main_window.select_btn.set_active(True)
    pump()
    rows = {r.mod_name: r for r in main_window._iter_mod_rows()}
    assert not rows["RED4ext"].selectable  # active framework
    rows["ArchiveXL"].toggle()
    rows["Nova LUT"].toggle()
    assert main_window._selected_mods == {"ArchiveXL", "Nova LUT"}
    assert main_window._uninstall_selected_btn.get_label() == "Uninstall 2 Mods…"
    assert main_window._selection_revealer.get_reveal_child()
    main_window._end_selection()
    assert main_window._selected_mods == set() and not main_window.select_btn.get_active()
    assert not main_window._uninstall_selected_btn.get_sensitive()


def test_status_line_only_while_busy(main_window):
    main_window.status_label.set_text("Checking for updates 1/3: A…")
    assert main_window._status_revealer.get_reveal_child()
    main_window.status_label.set_text("Ready")
    assert not main_window._status_revealer.get_reveal_child()
    main_window._progress_start_pulse()
    assert main_window._status_revealer.get_reveal_child()
    main_window._progress_done()
    assert not main_window._status_revealer.get_reveal_child()


def test_add_mod_menu_actions_follow_engine(main_window):
    assert not main_window.lookup_action("import-nxm").get_enabled()
    main_window.engine = _engine_with_mods()
    main_window._update_action_sensitivity()
    assert main_window.lookup_action("import-nxm").get_enabled()
    assert main_window.install_btn.get_sensitive()


def test_select_button_has_visible_text(main_window):
    """The selection mode button must not depend on one icon being in the theme."""
    from lsmm.gui.widgets.buttons import button_label
    assert button_label(main_window.select_btn) == "Select"
