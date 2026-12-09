"""DLL overrides in Steam launch options (#34): core helpers and engine wiring."""
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from lsmm.core import steam_launch
from lsmm.core.steam_launch import (
    launch_option_from_vdf,
    merge_wine_dll_overrides,
    remove_wine_dll_overrides,
    update_wine_dll_overrides,
)
from lsmm.engines import bepinex
from lsmm.engines.bepinex import BepInExEngine

APP = "1284190"


def write_localconfig(root: Path, user: str, option: str | None, app: str = APP) -> Path:
    path = root / f"userdata/{user}/config/localconfig.vdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    launch = f'\t\t\t\t\t"LaunchOptions"\t\t"{option}"\n' if option is not None else ""
    path.write_text(
        '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n'
        '\t\t\t"apps"\n\t\t\t{\n'
        f'\t\t\t\t"{app}"\n\t\t\t\t{{\n'
        '\t\t\t\t\t"LastPlayed"\t\t"1700000000"\n'
        f"{launch}"
        "\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n",
        encoding="utf-8",
    )
    return path


# ── Pure string helpers ──────────────────────────────────────────────────────

@pytest.mark.parametrize("before, after", [
    ("", 'WINEDLLOVERRIDES="winhttp=n,b" %command%'),
    ("%command%", 'WINEDLLOVERRIDES="winhttp=n,b" %command%'),
    ("MANGOHUD=1 %command% -skip", 'WINEDLLOVERRIDES="winhttp=n,b" MANGOHUD=1 %command% -skip'),
    # never behind a wrapper: gamemoderun would try to run the assignment
    ("gamemoderun %command%", 'WINEDLLOVERRIDES="winhttp=n,b" gamemoderun %command%'),
    # options without %command% are game arguments
    ("-skipintro", 'WINEDLLOVERRIDES="winhttp=n,b" %command% -skipintro'),
    ('WINEDLLOVERRIDES="dinput8=n,b" %command%', 'WINEDLLOVERRIDES="dinput8=n,b;winhttp=n,b" %command%'),
    # an existing winhttp override (any mode) is the user's choice: keep it
    ('WINEDLLOVERRIDES="winhttp=n" %command%', 'WINEDLLOVERRIDES="winhttp=n" %command%'),
])
def test_merge(before, after):
    assert merge_wine_dll_overrides(before, ("winhttp",)) == after
    assert merge_wine_dll_overrides(after, ("winhttp",)) == after


@pytest.mark.parametrize("before, after", [
    ('WINEDLLOVERRIDES="winhttp=n,b" %command%', ""),
    ('MANGOHUD=1 WINEDLLOVERRIDES="winhttp=n,b" %command% -skip', "MANGOHUD=1 %command% -skip"),
    ('WINEDLLOVERRIDES="dinput8=n,b;winhttp=n,b" %command%', 'WINEDLLOVERRIDES="dinput8=n,b" %command%'),
    ("gamemoderun %command%", "gamemoderun %command%"),
])
def test_remove(before, after):
    assert remove_wine_dll_overrides(before, ("winhttp",)) == after


def test_merge_then_remove_restores_user_options():
    original = "gamemoderun %command% --launcher-skip"
    merged = merge_wine_dll_overrides(original, ("version", "winmm"))
    assert remove_wine_dll_overrides(merged, ("version", "winmm")) == original


def test_read_escaped_option():
    content = '"1"\n{\n\t"LaunchOptions"\t\t"WINEDLLOVERRIDES=\\"winhttp=n,b\\" %command%"\n}\n'
    assert launch_option_from_vdf(content, "1") == 'WINEDLLOVERRIDES="winhttp=n,b" %command%'


# ── localconfig.vdf writes ───────────────────────────────────────────────────

def test_update_writes_escaped_keeps_backup_and_is_idempotent(tmp_path):
    path = write_localconfig(tmp_path, "7", "MANGOHUD=1 %command%")
    original = path.read_text()
    update = update_wine_dll_overrides(tmp_path, APP, add=("winhttp",))
    assert update.changed == [path]
    assert update.options == ['WINEDLLOVERRIDES="winhttp=n,b" MANGOHUD=1 %command%']
    text = path.read_text()
    assert '"LaunchOptions"\t\t"WINEDLLOVERRIDES=\\"winhttp=n,b\\" MANGOHUD=1 %command%"' in text
    assert text.count('"LaunchOptions"') == 1
    assert '"LastPlayed"' in text
    assert path.with_name("localconfig.vdf.lsmm-bak").read_text() == original

    mtime = path.stat().st_mtime_ns
    again = update_wine_dll_overrides(tmp_path, APP, add=("winhttp",))
    assert again.changed == [] and again.found
    assert path.stat().st_mtime_ns == mtime


def test_update_inserts_option_when_block_has_none(tmp_path):
    path = write_localconfig(tmp_path, "7", None)
    update_wine_dll_overrides(tmp_path, APP, add=("winhttp",))
    assert launch_option_from_vdf(path.read_text(), APP) == 'WINEDLLOVERRIDES="winhttp=n,b" %command%'


def test_update_skips_users_without_the_game_and_keeps_others_options(tmp_path):
    a = write_localconfig(tmp_path, "7", "gamescope %command%")
    b = write_localconfig(tmp_path, "8", "x", app="999")
    before_b = b.read_text()
    update = update_wine_dll_overrides(tmp_path, APP, add=("winhttp",))
    assert update.changed == [a]
    assert b.read_text() == before_b
    assert "gamescope" in a.read_text()


def test_update_without_userdata_finds_nothing(tmp_path):
    update = update_wine_dll_overrides(tmp_path, APP, add=("winhttp",))
    assert not update.found and not update.changed


def test_remove_round_trip(tmp_path):
    path = write_localconfig(tmp_path, "7", "MANGOHUD=1 %command%")
    update_wine_dll_overrides(tmp_path, APP, add=("winhttp",))
    update_wine_dll_overrides(tmp_path, APP, remove=("winhttp",))
    assert launch_option_from_vdf(path.read_text(), APP) == "MANGOHUD=1 %command%"


def test_failed_write_leaves_file_untouched(tmp_path):
    path = write_localconfig(tmp_path, "7", "")
    original = path.read_text()
    with patch.object(steam_launch.os, "replace", side_effect=OSError("busy")):
        update = update_wine_dll_overrides(tmp_path, APP, add=("winhttp",))
    assert update.failed == [path] and not update.changed
    assert path.read_text() == original
    assert [p.name for p in path.parent.iterdir() if p.name.startswith(".")] == []


def test_steam_is_running_reads_pid_file(tmp_path):
    (tmp_path / "steam.pid").write_text(str(os.getpid()))
    assert steam_launch.steam_is_running(tmp_path) is True
    (tmp_path / "steam.pid").write_text("not a pid")
    assert steam_launch.steam_is_running(tmp_path) is False


# ── BepInEx engine under Proton ──────────────────────────────────────────────

@pytest.fixture()
def steam(tmp_path, monkeypatch, lsmm_data):
    root = tmp_path / "steam"
    (root / "steamapps").mkdir(parents=True)
    monkeypatch.setattr(bepinex, "find_library_for_app", lambda _: root)
    monkeypatch.setattr("lsmm.core.config.get_steam_root", lambda: root)
    return root


def make_engine(proton=True) -> BepInExEngine:
    return BepInExEngine({"steam_app_id": APP, "install_subdir": "Game", "slug": "pc", "proton": proton})


def install_core(engine):
    (engine.game_root / "BepInEx/core").mkdir(parents=True)
    (engine.game_root / "winhttp.dll").write_bytes(b"proxy")


def test_configure_launch_writes_override_automatically(steam):
    path = write_localconfig(steam, "7", "gamemoderun %command%")
    engine = make_engine()
    install_core(engine)
    setup = engine.configure_launch()
    assert setup.automatic and not setup.problem
    assert setup.option == 'WINEDLLOVERRIDES="winhttp=n,b" gamemoderun %command%'
    assert launch_option_from_vdf(path.read_text(), APP) == setup.option


def test_configure_launch_falls_back_to_manual_without_launch_block(steam):
    engine = make_engine()
    install_core(engine)
    setup = engine.configure_launch()
    assert not setup.automatic
    assert setup.option == 'WINEDLLOVERRIDES="winhttp=n,b" %command%'
    assert "start the game from Steam once" in setup.problem


def test_configure_launch_requires_framework(steam):
    with pytest.raises(RuntimeError, match="not installed"):
        make_engine().configure_launch()


def test_native_build_never_touches_steam(steam):
    path = write_localconfig(steam, "7", "")
    before = path.read_text()
    engine = make_engine(proton=False)
    install_core(engine)
    (engine.game_root / "run_bepinex.sh").write_text("#!/bin/sh\n")
    setup = engine.configure_launch()
    assert not setup.automatic and setup.option.endswith('run_bepinex.sh" %command%')
    assert engine.ensure_wine_dll_overrides() is None
    assert path.read_text() == before


def test_uninstalling_bepinex_removes_override_but_keeps_user_options(steam):
    path = write_localconfig(steam, "7", "MANGOHUD=1 %command%")
    engine = make_engine()
    install_core(engine)
    assert engine.ensure_wine_dll_overrides() is not None
    assert "winhttp=n,b" in path.read_text()
    engine.uninstall("BepInEx")
    assert not engine.is_framework_installed()
    assert launch_option_from_vdf(path.read_text(), APP) == "MANGOHUD=1 %command%"


def test_uninstalling_a_plugin_keeps_override(steam):
    path = write_localconfig(steam, "7", "")
    engine = make_engine()
    install_core(engine)
    engine.ensure_wine_dll_overrides()
    engine.uninstall("SomePlugin")
    assert "winhttp=n,b" in path.read_text()


def test_ensure_never_raises(steam):
    engine = make_engine()
    install_core(engine)
    with patch.object(steam_launch, "update_wine_dll_overrides", side_effect=OSError("boom")):
        assert engine.ensure_wine_dll_overrides() is None
