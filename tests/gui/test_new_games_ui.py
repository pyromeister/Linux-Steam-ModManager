"""The window with the BG3 and Monster Hunter Wilds engines (#38, #41)."""
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import script_extender  # noqa: E402
from lsmm.engines import bg3, reframework  # noqa: E402
from lsmm.gui.handlers import mod_engine  # noqa: E402
from lsmm.gui.widgets.plugin_row import PluginRow  # noqa: E402
from tests.gui.test_switch_speed_ui import _row_names, main_window, pump, pump_until  # noqa: E402,F401
from tests.test_engine_bg3 import make_zip  # noqa: E402
from tests.test_larian import MODSETTINGS, mod_pak  # noqa: E402


@pytest.fixture()
def steam(tmp_path, monkeypatch, lsmm_data):
    lib = tmp_path / "steam"
    for module in (bg3, reframework):
        monkeypatch.setattr(module, "find_library_for_app", lambda _: lib)
    for module in (mod_engine, script_extender):
        monkeypatch.setattr(module, "fetch_github_latest_tag", lambda repo: None)
    return lib


def _open(win, slug):
    win._toast = MagicMock()
    win._select_game(slug)
    pump_until(lambda: win.engine is not None and win._game_slug == slug)
    pump(60)


def test_bg3_mods_load_order_and_engine_tab(main_window, steam, tmp_path):  # noqa: F811
    from lsmm.core.utils import load_engine
    engine = load_engine("baldurs_gate_3")
    (engine.game_root / "bin").mkdir(parents=True)
    (engine.game_root / "bin/bg3.exe").touch()
    engine.modsettings_path.parent.mkdir(parents=True)
    engine.modsettings_path.write_text(MODSETTINGS)
    for number, name in ((1, "One"), (2, "Two")):
        engine.install(make_zip(tmp_path / f"{name}.zip", {f"{name}.pak": mod_pak(number, name)}))
    win = main_window
    _open(win, "baldurs_gate_3")
    pump_until(lambda: _row_names(win) == ["One", "Two"])
    win._refresh_load_order()
    row, shown = win.plugins_list.get_first_child(), []
    while row:
        if isinstance(row, PluginRow):
            shown.append(row.plugin_name)
        row = row.get_next_sibling()
    assert shown == ["One", "Two"]
    assert win.setup_btn.get_label() == "Install BG3 Script Extender"
    mod_engine.on_verify_paths_btn(win, None)
    win._toast.assert_called_with("✓ All paths verified")


def test_monster_hunter_wilds(main_window, steam, tmp_path):  # noqa: F811
    from lsmm.core.utils import load_engine
    engine = load_engine("monster_hunter_wilds")
    engine.game_root.mkdir(parents=True)
    engine.install(make_zip(tmp_path / "Skin.zip", {"skin.pak": "x"}))
    win = main_window
    _open(win, "monster_hunter_wilds")
    pump_until(lambda: _row_names(win) == ["Skin"])
    assert win.setup_btn.get_label() == "Install REFramework"
    mod_engine.on_verify_paths_btn(win, None)
    assert "REFramework not installed" in win._toast.call_args[0][0]
