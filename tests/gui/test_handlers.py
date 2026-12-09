"""GUI handler tests for games, profiles and mod engine tabs (issue #86).

These need GTK/libadwaita (run under Xvfb in CI): the handler modules import
gi at module level. Dialogs are replaced by a fake that records the response
handler, so tests can "click" a response without a running main loop.
"""
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk  # noqa: F401  (also used by tests below)
except (ImportError, ValueError) as exc:  # no usable GTK4/libadwaita here
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import profiles as prof  # noqa: E402
from lsmm.gui.handlers import games, mod_engine, profiles  # noqa: E402


class FakeDialog:
    """Stands in for Adw.MessageDialog: records responses and the handler."""

    instances: list["FakeDialog"] = []

    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        self.responses = []
        self.handler = None
        self.extra = None
        FakeDialog.instances.append(self)

    def add_response(self, rid, label):
        self.responses.append(rid)

    def set_extra_child(self, child):
        self.extra = child

    def connect(self, signal, handler):
        self.handler = handler

    def respond(self, rid):
        self.handler(self, rid)

    def __getattr__(self, name):  # set_response_appearance, present, ...
        return lambda *a, **k: None


@pytest.fixture(autouse=True)
def fake_dialogs(monkeypatch):
    FakeDialog.instances = []
    for module in (games, profiles, mod_engine):
        monkeypatch.setattr(module.Adw, "MessageDialog", FakeDialog)
    return FakeDialog.instances


@pytest.fixture()
def win():
    w = MagicMock()
    w._game_slug = "skyrimse"
    w.engine.has_load_order = True
    w.engine.list_mods.return_value = [
        {"name": "A", "active": True, "kind": "mod"},
        {"name": "B", "active": False, "kind": "mod"},
        {"name": "SKSE", "active": True, "kind": "framework"},
    ]
    w.engine.get_load_order.return_value = ["A.esp"]
    return w


def toasts(w):
    return [c.args[0] for c in w._toast.call_args_list]


# ── mod_engine: pure helpers ─────────────────────────────────────────────────

@pytest.mark.parametrize("installed,latest,expected", [
    ("1.0.0", "1.0.1", True),
    ("1.0.1", "1.0.1", False),
    ("1.2", "1.10", True),          # numeric, not string comparison
    ("v5.4.22", "v5.4.23", True),   # GitHub tags with "v" (BepInEx) used to parse as (0,)
    ("4.1.10", "4.1.10-beta", False),
    ("2.0", "garbage", False),
])
def test_update_needed(installed, latest, expected):
    assert mod_engine._update_needed(installed, latest) is expected


def test_set_version_label_colours():
    lbl = Gtk.Label()
    mod_engine.set_version_label(lbl, "Update 1.2 available")
    assert lbl.has_css_class("warning") and not lbl.has_css_class("success")
    mod_engine.set_version_label(lbl, "✓ 1.2 <latest>")
    assert lbl.has_css_class("success") and not lbl.has_css_class("warning")
    assert lbl.get_text() == "✓ 1.2 <latest>"
    mod_engine.set_version_label(lbl, "Not installed")
    assert not lbl.has_css_class("success") and not lbl.has_css_class("warning")


@pytest.mark.parametrize("installed, version, latest, checking, text", [
    (False, None, None, False, "Not installed"),
    (False, None, "2.3.6.0", False, "Not installed — v2.3.6.0 available"),
    (True, "2.3.3.0", None, True, "✓ v2.3.3.0 — checking…"),
    (True, "2.3.3.0", "2.3.6.0", False, "✓ v2.3.3.0 — v2.3.6.0 available"),
    (True, "2.3.6.0", "2.3.6.0", False, "✓ v2.3.6.0 — up to date"),
    (True, None, "2.3.6.0", False, "✓ Installed"),
    (True, "2.3.3.0", None, False, "✓ v2.3.3.0"),
])
def test_dependency_label(installed, version, latest, checking, text):
    assert mod_engine.dependency_label(installed, version, latest, checking) == text


class _SyncThread:
    def __init__(self, target=None, daemon=None, **_kwargs):
        self._target = target

    def start(self):
        self._target()


def test_harmony_row_shows_update_and_releases_link(win, monkeypatch):
    """#106: installed Harmony, newer release → warning text + visible link."""
    monkeypatch.setattr(mod_engine.threading, "Thread", _SyncThread)
    monkeypatch.setattr(mod_engine.GLib, "idle_add", lambda fn, *a: fn(*a))
    win._deps_group = Adw.PreferencesGroup()
    win._dep_rows = []
    calls = []
    win.engine.dependency_status.return_value = [{
        "name": "Harmony", "installed": True, "version": "2.3.3.0", "path": None,
        "url": "https://github.com/pardeike/HarmonyRimWorld/releases/latest",
        "latest": lambda: calls.append(1) or "2.3.6.0",
    }]
    mod_engine.refresh_dependencies(win)
    mod_engine.refresh_dependencies(win)  # a second refresh replaces the row
    assert len(win._dep_rows) == 1 and win._deps_group.get_visible()
    row = win._dep_rows[0]
    texts, links = [], []
    child = row.get_first_child()
    stack = [child] if child else []
    while stack:
        widget = stack.pop()
        if isinstance(widget, Gtk.LinkButton):
            links.append(widget)
        elif isinstance(widget, Gtk.Label):
            texts.append(widget.get_text())
        if widget.get_first_child():
            stack.append(widget.get_first_child())
        if widget.get_next_sibling():
            stack.append(widget.get_next_sibling())
    assert "✓ v2.3.3.0 — v2.3.6.0 available" in texts
    assert links and links[0].get_visible()


def test_no_library_group_for_engines_without_dependencies(win):
    win._deps_group = Adw.PreferencesGroup()
    win._dep_rows = []
    win.engine.dependency_status.return_value = []
    mod_engine.refresh_dependencies(win)
    assert not win._deps_group.get_visible()


def test_ensure_ini_success_and_failure(win):
    mod_engine.on_ensure_ini(win, None)
    assert toasts(win) == ["✓ INI settings applied"]
    win.engine.ensure_ini.side_effect = OSError("read-only")
    mod_engine.on_ensure_ini(win, None)
    assert toasts(win)[-1] == "INI update failed: read-only"


def test_ensure_ini_without_engine_is_noop(win):
    win.engine = None
    mod_engine.on_ensure_ini(win, None)
    win._toast.assert_not_called()


def test_verify_paths_messages(win):
    win.engine.paths.verify.return_value = []
    mod_engine.on_verify_paths_btn(win, None)
    win.engine.paths.verify.return_value = ["Data dir missing", "Prefix missing"]
    mod_engine.on_verify_paths_btn(win, None)
    assert toasts(win) == ["✓ All paths verified", "⚠ Data dir missing (+1 more)"]


def test_uninstall_framework_confirm_and_cancel(win, fake_dialogs):
    win.engine.has_framework_setup = True
    win.engine.framework_name = "BepInEx"
    win._se_version_cache = {"skyrimse": "x"}
    win._se_check_in_flight = {"skyrimse"}
    mod_engine.on_uninstall_framework(win, None)
    fake_dialogs[-1].respond("cancel")
    win.engine.uninstall.assert_not_called()
    fake_dialogs[-1].respond("uninstall")
    win.engine.uninstall.assert_called_once_with("BepInEx")
    assert win._se_version_cache == {} and win._se_check_in_flight == set()
    assert toasts(win) == ["✓ BepInEx removed"]


def test_uninstall_framework_failure_toasts(win, fake_dialogs):
    win.engine.has_framework_setup = True
    win.engine.framework_name = "SMAPI"
    win.engine.uninstall.side_effect = RuntimeError("busy")
    mod_engine.on_uninstall_framework(win, None)
    fake_dialogs[-1].respond("uninstall")
    assert toasts(win) == ["Uninstall failed: busy"]


def test_uninstall_se(win, fake_dialogs):
    win.engine.profile = {"script_extender": {"name": "SKSE"}}
    win._se_version_cache, win._se_check_in_flight = {}, set()
    mod_engine.on_uninstall_se(win, None)
    assert fake_dialogs[-1].kwargs["heading"] == "Uninstall SKSE?"
    fake_dialogs[-1].respond("uninstall")
    win.engine.uninstall_script_extender.assert_called_once()
    assert toasts(win) == ["✓ SKSE removed"]


# ── games ────────────────────────────────────────────────────────────────────

@pytest.fixture()
def games_dir(tmp_path, monkeypatch):
    d = tmp_path / "games"
    d.mkdir()
    monkeypatch.setattr(games, "USER_GAMES_DIR", d)
    return d


def test_add_game_profile_copies_file(win, games_dir, tmp_path):
    src = tmp_path / "mygame.json"
    src.write_text("{}")
    dialog = MagicMock()
    dialog.open_finish.return_value.get_path.return_value = str(src)
    games._on_game_profile_selected(win, dialog, None)
    assert (games_dir / "mygame.json").exists()
    assert toasts(win) == ["Added game profile: mygame"]
    win._refresh_games.assert_called_once()


def test_add_game_profile_creates_user_dir(win, tmp_path, monkeypatch):
    target = tmp_path / "config" / "games"
    monkeypatch.setattr(games, "USER_GAMES_DIR", target)
    src = tmp_path / "other.json"
    src.write_text("{}")
    dialog = MagicMock()
    dialog.open_finish.return_value.get_path.return_value = str(src)
    games._on_game_profile_selected(win, dialog, None)
    assert (target / "other.json").exists()


def test_add_game_profile_existing_and_cancelled(win, games_dir, tmp_path):
    (games_dir / "mygame.json").write_text("{}")
    dialog = MagicMock()
    dialog.open_finish.return_value.get_path.return_value = str(tmp_path / "mygame.json")
    games._on_game_profile_selected(win, dialog, None)
    assert toasts(win) == ["Profile already exists: mygame.json"]
    dialog.open_finish.side_effect = Exception("dismissed")
    games._on_game_profile_selected(win, dialog, None)
    assert len(toasts(win)) == 1


def test_remove_active_game_resets_window(win, games_dir):
    (games_dir / "skyrimse.json").write_text("{}")
    games.do_remove_game(win, "skyrimse")
    assert not (games_dir / "skyrimse.json").exists()
    assert win.engine is None and win._game_slug is None
    win._show_no_game.assert_called_once()
    assert toasts(win) == ["Removed profile: skyrimse"]


def test_remove_missing_game_reports_error(win, games_dir):
    games.do_remove_game(win, "ghost")
    assert toasts(win)[0].startswith("Failed to remove:")
    win._refresh_games.assert_not_called()


def test_refresh_games_selects_current(win, monkeypatch):
    win.games_list = Gtk.ListBox()
    win._game_slug = "rimworld"
    monkeypatch.setattr(games, "available_games", lambda: [("skyrimse", "Skyrim SE"), ("rimworld", "RimWorld")])
    win._iter_game_rows = lambda: iter([win.games_list.get_row_at_index(i) for i in range(2)])
    games.refresh_games(win)
    assert win.games_list.get_selected_row()._slug == "rimworld"
    assert win.games_list.get_selected_row()._name == "RimWorld"


def test_game_row_shows_mod_count_and_remove_menu(win):
    row = games.make_game_row(win, "rimworld", "RimWorld", 3)
    labels = []
    stack = [row]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Label):
            labels.append(w.get_label())
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    assert "RimWorld" in labels and "3 mods" in labels and "R" in labels
    model = row._context_popover.get_menu_model()
    assert model.get_item_attribute_value(0, "action", None).get_string() == "win.remove-game"
    row._context_popover.unparent()


def test_mods_subtitle():
    assert games._mods_subtitle(0) == "No mods yet"
    assert games._mods_subtitle(1) == "1 mod"
    assert games._mods_subtitle(12) == "12 mods"


# ── profiles ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def profiles_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(prof, "PROFILES_DIR", tmp_path / "profiles")
    return tmp_path / "profiles"


@pytest.fixture()
def sync_profile_load(monkeypatch):
    """Run the profile worker thread and its idle callbacks inline."""
    class SyncThread:
        def __init__(self, target, daemon=None):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(profiles.threading, "Thread", SyncThread)
    monkeypatch.setattr(profiles.GLib, "idle_add", lambda fn, *a: fn(*a))


@pytest.fixture()
def apply_win(win, sync_profile_load):
    win._profile_loading = False
    win._bulk_toggle_running = False
    win.engine.apply_mod_states.return_value = {}
    return win


def test_vanilla_disables_only_active_toggleable_mods(apply_win, profiles_dir):
    profiles._apply_system_profile(apply_win, "Vanilla")
    apply_win.engine.apply_mod_states.assert_called_once()
    assert apply_win.engine.apply_mod_states.call_args.args[0] == {"A": False}
    assert prof.get_active("skyrimse") == "Vanilla"
    assert toasts(apply_win)[-1] == "Loaded: Vanilla"
    apply_win._refresh_all.assert_called_once()
    assert apply_win._profile_loading is False


def test_all_mods_enables_inactive(apply_win, profiles_dir):
    profiles._apply_system_profile(apply_win, "All Mods")
    assert apply_win.engine.apply_mod_states.call_args.args[0] == {"B": True}


def test_load_profile_reports_failed_mods(apply_win, profiles_dir):
    apply_win.engine.apply_mod_states.return_value = {"B": ValueError("conflict")}
    profiles.on_load_profile(apply_win, "All Mods")
    assert toasts(apply_win)[-1] == "⚠ Loaded All Mods, 1 failed: B (conflict)"
    assert prof.get_active("skyrimse") == "All Mods"


def test_load_profile_refuses_while_bulk_toggle_runs(apply_win, profiles_dir):
    apply_win._bulk_toggle_running = True
    profiles.on_load_profile(apply_win, "All Mods")
    apply_win.engine.apply_mod_states.assert_not_called()
    assert "please wait" in toasts(apply_win)[-1]


def test_load_missing_profile_shows_error(apply_win, profiles_dir):
    profiles.on_load_profile(apply_win, "Gone")
    apply_win.engine.apply_mod_states.assert_not_called()
    assert toasts(apply_win)[-1] == "Profile not found: Gone"
    assert prof.get_active("skyrimse") is None


def test_new_profile_saves_active_mods_and_order(win, profiles_dir, fake_dialogs, monkeypatch):
    monkeypatch.setattr(profiles, "refresh_profiles_tab", lambda w: None)
    profiles.on_new_profile(win, None)
    fake_dialogs[-1].extra.set_text("  Playthrough 1 ")
    fake_dialogs[-1].respond("save")
    saved = prof.get("skyrimse", "Playthrough 1")
    assert saved["active_mods"] == ["A", "SKSE"]
    assert saved["load_order"] == ["A.esp"]


def test_new_profile_requires_name_and_game(win, profiles_dir, fake_dialogs):
    profiles.on_new_profile(win, None)
    fake_dialogs[-1].respond("save")
    assert toasts(win) == ["Profile name cannot be empty"]
    win.engine = None
    profiles.on_new_profile(win, None)
    assert toasts(win)[-1] == "Select a game first"


def test_load_user_profile_applies_it(apply_win, profiles_dir, monkeypatch):
    monkeypatch.setattr(profiles, "refresh_profiles_tab", lambda w: None)
    prof.save("skyrimse", "P", ["B"], ["B.esp"])
    profiles.on_load_profile(apply_win, "P")
    assert apply_win.engine.apply_mod_states.call_args.args[0] == {"A": False, "B": True}
    apply_win.engine.set_load_order.assert_called_once_with(["B.esp"])
    assert prof.get_active("skyrimse") == "P"


def test_delete_active_profile_clears_active(win, profiles_dir, monkeypatch):
    monkeypatch.setattr(profiles, "refresh_profiles_tab", lambda w: None)
    prof.save("skyrimse", "P", [], [])
    prof.set_active("skyrimse", "P")
    profiles.on_delete_profile(win, "P")
    assert prof.get("skyrimse", "P") is None
    assert prof.get_active("skyrimse") is None


def test_refresh_profiles_tab_lists_system_and_user_profiles(win, profiles_dir):
    profiles.build_profiles_tab(win)
    prof.save("skyrimse", "Mine", ["A"], [])
    prof.set_active("skyrimse", "Mine")
    profiles.refresh_profiles_tab(win)
    titles = []
    row = win._profiles_list.get_first_child()
    while row is not None:
        titles.append(row.get_title())
        row = row.get_next_sibling()
    assert titles == ["Vanilla", "All Mods", "Mine"]
    assert win._profiles_active_label.get_text() == "Active: Mine"


def test_refresh_profiles_tab_without_game(win, profiles_dir):
    profiles.build_profiles_tab(win)
    win.engine = None
    profiles.refresh_profiles_tab(win)
    assert win._profiles_no_game.get_visible()
    assert not win._profiles_scroll.get_visible()


def _suffix_buttons(row):
    """Labels of the buttons in an Adw.ActionRow's suffix area."""
    labels, stack = [], [row]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Button) and w.get_label():
            labels.append(w.get_label())
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return labels


def test_modpack_profile_offers_install_missing(win, profiles_dir, monkeypatch):
    opened = []
    monkeypatch.setattr("lsmm.gui.dialogs.collection.show_collection_mods_dialog",
                        lambda w, name, slug: opened.append((name, slug)))
    plain = profiles._make_profile_row(win, "Plain", {"active_mods": []}, None, "skyrimse")
    pack = profiles._make_profile_row(
        win, "Pack", {"active_mods": [], "collection_mods": [{"mod_id": 1, "name": "A"}]}, None, "skyrimse")
    assert "Install Missing…" not in _suffix_buttons(plain)
    assert "Install Missing…" in _suffix_buttons(pack)
    win._game_slug = "skyrimse"
    profiles.on_check_modpack(win, "Pack")
    assert opened == [("Pack", "skyrimse")]


def test_profile_rows_count_their_own_mods():
    """Each profile shows how many mods it turns on, not the game's current state."""
    installed = ["A", "B", "C", "D"]
    assert profiles.profile_overview({"active_mods": ["A", "B", "C"]}, installed) == (3, 4)
    assert profiles.profile_overview({"active_mods": ["A", "Gone"]}, installed) == (1, 4)
    assert profiles.profile_overview({"active_mods": []}, installed) == (0, 4)
    assert profiles.profile_overview({"active_mods": ["A"]}, None) is None


def test_icon_label_button_keeps_label():
    from lsmm.gui.widgets.buttons import button_label, icon_label_button
    btn = icon_label_button("Install", "list-add-symbolic")
    assert button_label(btn) == "Install"
    assert button_label(Gtk.Button(label="Plain")) == "Plain"


def test_game_hero_texts():
    from lsmm.gui.widgets.game_hero import GameHero
    hero = GameHero()
    hero.set_game("Cyberpunk 2077")
    hero.set_counts(34, 29)
    assert hero.count_label.get_label() == "34 mods, 29 on"
    hero.set_counts(0, 0)
    assert hero.count_label.get_label() == "No mods yet"
    hero.set_profiles(["Vanilla", "All Mods", "Night City"], "Night City", True)
    assert hero.profile_btn.get_label() == "Profile: Night City (changed)"
    assert hero.profile_menu.get_n_items() == 3
    hero.set_profiles([], None)
    assert hero.profile_btn.get_label() == "No profile"
    hero.set_art(None)
    assert hero.has_css_class("no-art")
    hero.set_engine_status("")
    assert not hero.engine_label.get_visible()


def test_appearance_setting_changes_colour_scheme(tmp_path, monkeypatch):
    from lsmm.core import config
    from lsmm.gui.app import apply_appearance
    from lsmm.gui.dialogs import settings
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    manager = Adw.StyleManager.get_default()
    apply_appearance("dark")
    assert manager.get_color_scheme() == Adw.ColorScheme.FORCE_DARK
    row = Adw.ComboRow()
    row.set_model(Gtk.StringList.new(["Dark", "Light", "Follow System"]))
    row.connect("notify::selected", settings._on_appearance_selected)
    row.set_selected(1)
    assert config.get_appearance() == "light"
    assert manager.get_color_scheme() == Adw.ColorScheme.FORCE_LIGHT
    row.set_selected(2)
    assert manager.get_color_scheme() == Adw.ColorScheme.DEFAULT
    apply_appearance("dark")
