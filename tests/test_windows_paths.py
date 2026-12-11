"""Archives packed on Windows with backslashes as the path separator.

On Linux a backslash is an ordinary character, so "bin\\x64\\foo.dll" used to
become one file of that name instead of nested folders (e.g. NightCityNet,
Nexus mod 34409 for Cyberpunk 2077).
"""

import subprocess
import zipfile
from pathlib import Path

import pytest

from lsmm.core import installer
from lsmm.core.fomod import detect_fomod
from lsmm.core.installer import (
    extract,
    mods_with_windows_paths,
    record_install,
    repair_backslash_names,
    safe_archive_member_path,
)

CET = "bin\\x64\\plugins\\cyber_engine_tweaks\\mods\\NightCityNet"


def windows_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


def tree(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_zip_with_backslash_paths_extracts_into_folders(tmp_path):
    archive = windows_zip(tmp_path / "ncn.zip", {
        f"{CET}\\init.lua": "lua",
        f"{CET}\\modules\\ui.lua": "ui",
        "archive\\pc\\mod\\": "",
        "archive\\pc\\mod\\ncn.archive": "a",
    })
    dest = tmp_path / "out"
    extract(archive, dest)
    assert tree(dest) == {
        "bin/x64/plugins/cyber_engine_tweaks/mods/NightCityNet/init.lua",
        "bin/x64/plugins/cyber_engine_tweaks/mods/NightCityNet/modules/ui.lua",
        "archive/pc/mod/ncn.archive",
    }
    assert not any("\\" in p.name for p in dest.rglob("*"))


def test_zip_backslash_traversal_is_blocked(tmp_path):
    archive = windows_zip(tmp_path / "evil.zip", {
        "safe.txt": "ok",
        "..\\..\\escape.txt": "owned",
    })
    dest = tmp_path / "a" / "b" / "out"
    with pytest.raises(ValueError, match="Path traversal blocked"):
        extract(archive, dest)
    assert not (tmp_path / "a" / "escape.txt").exists()
    assert not (dest / "safe.txt").exists()


def test_safe_archive_member_path_treats_backslash_as_separator(tmp_path):
    assert safe_archive_member_path(tmp_path, "a\\b.txt") == (tmp_path / "a" / "b.txt").resolve()
    with pytest.raises(ValueError):
        safe_archive_member_path(tmp_path, "..\\escape.txt")


def test_repair_backslash_names_merges_into_existing_folders(tmp_path):
    (tmp_path / "bin" / "x64").mkdir(parents=True)
    (tmp_path / "bin" / "x64" / "keep.dll").write_text("keep")
    (tmp_path / "bin\\x64\\new.dll").write_text("new")
    (tmp_path / "dir\\").write_text("")  # zip folder entry as empty file
    nested = tmp_path / "Wrapper"
    nested.mkdir()
    (nested / "r6\\scripts\\a.reds").write_text("reds")

    assert repair_backslash_names(tmp_path) == 3
    assert tree(tmp_path) == {"bin/x64/keep.dll", "bin/x64/new.dll", "Wrapper/r6/scripts/a.reds"}
    assert (tmp_path / "dir").is_dir()


def test_repair_backslash_names_blocks_traversal(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "..\\escape.txt").write_text("owned")
    with pytest.raises(ValueError, match="Path traversal blocked"):
        repair_backslash_names(root)
    assert not (tmp_path / "escape.txt").exists()


def test_rar_with_backslash_names_is_repaired(tmp_path, monkeypatch):
    def fake_unrar(cmd, **kwargs):
        staging = Path(cmd[-1])
        (staging / "bin\\x64\\plugin.dll").write_text("dll")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(installer.subprocess, "run", fake_unrar)
    archive = tmp_path / "mod.rar"
    archive.write_bytes(b"Rar!\x1a\x07\x00")
    dest = tmp_path / "out"
    extract(archive, dest)
    assert tree(dest) == {"bin/x64/plugin.dll"}


def test_7z_with_backslash_names_is_repaired(tmp_path, monkeypatch):
    class Entry:
        def __init__(self, filename):
            self.filename = filename
            self.is_directory = False
            self.uncompressed = 3

    class FakeSevenZip:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def list(self):
            return [Entry("bin\\x64\\plugin.dll")]

        def extractall(self, path):
            Path(path, "bin\\x64\\plugin.dll").write_text("dll")

    monkeypatch.setattr(installer.py7zr, "SevenZipFile", FakeSevenZip)
    dest = tmp_path / "game"
    dest.mkdir()
    (dest / "untouched\\by\\us.txt").write_text("user file")
    extract(tmp_path / "mod.7z", dest)
    assert (dest / "bin" / "x64" / "plugin.dll").read_text() == "dll"
    # Only what this archive wrote is converted, never the game folder.
    assert (dest / "untouched\\by\\us.txt").exists()
    assert not any(p.name.startswith(".lsmm-7z-") for p in dest.iterdir())


def test_fomod_paths_with_backslashes(tmp_path):
    xml = """<config><moduleName>W</moduleName>
      <requiredInstallFiles>
        <file source="Data\\textures\\a.dds" destination="textures\\a.dds" />
        <file source="Data\\b.esp" />
      </requiredInstallFiles></config>"""
    archive = windows_zip(tmp_path / "f.zip", {"fomod\\ModuleConfig.xml": xml})
    cfg = detect_fomod(archive)
    assert cfg is not None
    assert cfg.required_files == [
        ("Data/textures/a.dds", "textures/a.dds"),
        ("Data/b.esp", "b.esp"),
    ]


def test_mods_with_windows_paths_finds_old_broken_installs(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    installer.invalidate_manifest_cache()
    game = tmp_path / "game"
    game.mkdir()
    broken = game / f"{CET}\\init.lua"
    broken.write_text("lua")
    fine = game / "fine.archive"
    fine.write_text("a")
    record_install("NightCityNet", tmp_path / "ncn.zip", [broken], game_slug="cp")
    record_install("Fine", tmp_path / "fine.zip", [fine], game_slug="cp")
    assert mods_with_windows_paths("cp") == ["NightCityNet"]


@pytest.fixture()
def red4(tmp_path, monkeypatch):
    from lsmm.engines.red4 import RED4Engine

    monkeypatch.setattr("lsmm.engines.red4.find_library_for_app", lambda _: tmp_path)
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", tmp_path / "staging")
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", tmp_path / "backups")
    installer.invalidate_manifest_cache()
    return RED4Engine({
        "slug": "cyberpunk_2077",
        "name": "Cyberpunk 2077",
        "steam_app_id": "1091500",
        "install_subdir": "Cyberpunk 2077",
        "game_exe": "bin/x64/Cyberpunk2077.exe",
        "engine": "red4",
        "red4ext": {"github_repo": "WopsS/RED4ext"},
        "redmod": {"executable": "tools/redmod/bin/redMod.exe"},
    })


def test_red4_reinstall_repairs_old_windows_path_install(red4, tmp_path, monkeypatch):
    archive = windows_zip(tmp_path / "NightCityNet.zip", {
        f"{CET}\\init.lua": "lua",
        "archive\\pc\\mod\\ncn.archive": "a",
    })
    game = red4.game_root
    cet = game / "bin/x64/plugins/cyber_engine_tweaks/mods/NightCityNet"

    # What older LSMM versions did: keep the backslashes in the names.
    with monkeypatch.context() as old:
        old.setattr(installer, "normalize_member_name", lambda name: name)
        red4.install(archive, mod_name="NightCityNet", staging=True)
    assert not (cet / "init.lua").exists()
    assert mods_with_windows_paths("cyberpunk_2077") == ["NightCityNet"]

    red4.install(archive, mod_name="NightCityNet", staging=True, force=True)
    assert (cet / "init.lua").read_text() == "lua"
    assert (game / "archive/pc/mod/ncn.archive").read_text() == "a"
    assert mods_with_windows_paths("cyberpunk_2077") == []
    assert not any("\\" in p.name for p in game.rglob("*"))
