"""CET runtime files must not keep an uninstalled or disabled mod's folder alive.

Cyber Engine Tweaks writes db.sqlite3, logs and settings into each mod's
folder. Those files are not in the archive, so undeploying the mod left the
folder behind and CET reported "init.lua missing" at every game start.
"""

import zipfile
from pathlib import Path

import pytest

from lsmm.core import installer
from lsmm.engines.red4 import RED4Engine, cet_data_dir

CET = "bin/x64/plugins/cyber_engine_tweaks/mods"


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr("lsmm.engines.red4.find_library_for_app", lambda _: tmp_path)
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", tmp_path / "staging")
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", tmp_path / "backups")
    return RED4Engine({
        "slug": "cyberpunk_2077", "name": "Cyberpunk 2077", "steam_app_id": "1091500",
        "install_subdir": "Cyberpunk 2077", "game_exe": "bin/x64/Cyberpunk2077.exe",
        "engine": "red4", "red4ext": {"github_repo": "WopsS/RED4ext"},
    })


def install(engine, tmp_path, name, files):
    archive = tmp_path / f"{name}.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for member, data in files.items():
            zf.writestr(member, data)
    engine.install(archive, mod_name=name, staging=True)


def run_game(folder: Path):
    """What CET does while the game runs."""
    (folder / "db.sqlite3").write_bytes(b"sqlite")
    (folder / "Cool.log").write_text("log")
    (folder / "settings").mkdir(exist_ok=True)
    (folder / "settings/config.json").write_text('{"volume": 3}')


def test_uninstall_removes_folder_with_cet_runtime_files(engine, tmp_path):
    install(engine, tmp_path, "Cool", {f"{CET}/Cool/init.lua": "x", f"{CET}/Cool/lib.lua": "y"})
    folder = engine.game_root / CET / "Cool"
    run_game(folder)

    engine.uninstall("Cool")

    assert not folder.exists()
    assert (engine.game_root / CET).is_dir() or not (engine.game_root / CET).exists()
    store = cet_data_dir("cyberpunk_2077") / "Cool"
    assert (store / "settings/config.json").read_text() == '{"volume": 3}'
    assert (store / "db.sqlite3").is_file()


def test_settings_survive_reinstall_and_update(engine, tmp_path):
    install(engine, tmp_path, "Cool", {f"{CET}/Cool/init.lua": "v1"})
    folder = engine.game_root / CET / "Cool"
    run_game(folder)
    engine.uninstall("Cool")

    install(engine, tmp_path, "Cool", {f"{CET}/Cool/init.lua": "v2"})

    assert (folder / "init.lua").read_text() == "v2"
    assert (folder / "settings/config.json").read_text() == '{"volume": 3}'
    assert (folder / "db.sqlite3").is_file()
    assert not (cet_data_dir("cyberpunk_2077") / "Cool").exists()
    assert engine.list_mods()[0]["active"] is True


def test_disable_hides_folder_and_enable_brings_settings_back(engine, tmp_path):
    install(engine, tmp_path, "Cool", {f"{CET}/Cool/init.lua": "x"})
    folder = engine.game_root / CET / "Cool"
    run_game(folder)

    engine.disable_mod("Cool")
    assert not folder.exists()
    assert engine.list_mods()[0]["active"] is False

    engine.enable_mod("Cool")
    assert (folder / "settings/config.json").is_file()
    assert engine.list_mods()[0]["active"] is True


def test_bulk_disable_clears_folders(engine, tmp_path):
    install(engine, tmp_path, "Cool", {f"{CET}/Cool/init.lua": "x"})
    run_game(engine.game_root / CET / "Cool")
    assert engine.set_mods_active(["Cool"], False) == {}
    assert not (engine.game_root / CET / "Cool").exists()
    assert engine.set_mods_active(["Cool"], True) == {}
    assert (engine.game_root / CET / "Cool/db.sqlite3").is_file()


def test_shipped_file_wins_over_kept_copy(engine, tmp_path):
    install(engine, tmp_path, "Cool", {f"{CET}/Cool/init.lua": "x",
                                       f"{CET}/Cool/config.json": "default"})
    folder = engine.game_root / CET / "Cool"
    # A copy-fallback deploy rewritten by the mod: undeploy keeps it.
    (folder / "config.json").unlink()
    (folder / "config.json").write_text("changed")
    engine.disable_mod("Cool")
    assert not folder.exists()
    engine.enable_mod("Cool")
    assert (folder / "config.json").read_text() == "default"
    assert engine.list_mods()[0]["active"] is True


def test_folder_shared_with_another_mod_is_left_alone(engine, tmp_path):
    install(engine, tmp_path, "Base", {f"{CET}/Cool/init.lua": "x"})
    install(engine, tmp_path, "Addon", {f"{CET}/Cool/addon/data.json": "a"})
    folder = engine.game_root / CET / "Cool"
    run_game(folder)

    engine.uninstall("Base")

    assert (folder / "addon/data.json").is_file()
    assert (folder / "db.sqlite3").is_file()


def test_folder_with_foreign_init_lua_is_left_alone(engine, tmp_path):
    install(engine, tmp_path, "Cool", {f"{CET}/Cool/init.lua": "x"})
    folder = engine.game_root / CET / "Cool"
    engine.disable_mod("Cool")
    folder.mkdir(parents=True)
    (folder / "init.lua").write_text("hand made")
    engine.uninstall("Cool")
    assert (folder / "init.lua").read_text() == "hand made"


def test_old_leftovers_are_cleared_but_unmanaged_mods_stay(engine, tmp_path):
    install(engine, tmp_path, "Other", {"archive/pc/mod/other.archive": "x"})
    mods = engine.game_root / CET
    leftover = mods / "Gone"
    leftover.mkdir(parents=True)
    (leftover / "db.sqlite3").write_bytes(b"x")
    manual = mods / "Manual"
    manual.mkdir()
    (manual / "init.lua").write_text("x")
    code_only = mods / "Lib"
    code_only.mkdir()
    (code_only / "helper.lua").write_text("x")

    assert engine.clean_cet_leftovers() == ["Gone"]
    assert not leftover.exists()
    assert (manual / "init.lua").is_file()
    assert (code_only / "helper.lua").is_file()
    assert (cet_data_dir("cyberpunk_2077") / "Gone/db.sqlite3").is_file()
