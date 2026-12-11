"""FOMOD <folder> entries install every file below the folder.

They used to be skipped because only single files were copied.
"""

import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from lsmm.core import installer
from lsmm.core.installer import ConflictError, expand_fomod_files, record_install
from lsmm.engines.bethesda import BethesdaEngine


def make_zip(path: Path, members: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, content in members.items():
            z.writestr(name, content)
    return path


def tree(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_expand_folder_keeps_sub_folders_and_files_pass_through(tmp_path):
    (tmp_path / "Option A" / "textures" / "sky").mkdir(parents=True)
    (tmp_path / "Option A" / "textures" / "sky" / "a.dds").write_text("a")
    (tmp_path / "Option A" / "plugin.esp").write_text("esp")
    (tmp_path / "readme.txt").write_text("r")
    pairs = expand_fomod_files(tmp_path, [
        ("Option A", ""),
        ("Option A/textures", "textures"),
        ("readme.txt", "docs/readme.txt"),
        ("missing", "x"),
    ])
    assert pairs == [
        ("Option A/plugin.esp", "plugin.esp"),
        ("Option A/textures/sky/a.dds", "textures/sky/a.dds"),
        ("readme.txt", "docs/readme.txt"),
    ]


def test_expand_matches_sources_case_insensitively(tmp_path):
    (tmp_path / "Textures" / "Sky").mkdir(parents=True)
    (tmp_path / "Textures" / "Sky" / "A.dds").write_text("a")
    assert expand_fomod_files(tmp_path, [("textures/sky", "textures/sky")]) == [
        ("Textures/Sky/A.dds", "textures/sky/A.dds"),
    ]


def test_expand_blocks_source_traversal(tmp_path):
    root = tmp_path / "x"
    root.mkdir()
    with pytest.raises(ValueError, match="traversal"):
        expand_fomod_files(root, [("..", "")])


@pytest.fixture()
def eng(tmp_path, monkeypatch):
    data_dir = tmp_path / "Data"
    data_dir.mkdir()
    plugins_txt = tmp_path / "Plugins.txt"
    plugins_txt.write_text("")
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", tmp_path / "backups")
    monkeypatch.setattr(installer, "_migration_done", True)
    installer.invalidate_manifest_cache()
    engine = BethesdaEngine({
        "name": "Starfield", "slug": "starfield", "steam_app_id": "1716740",
        "install_subdir": "Starfield", "engine": "bethesda", "game_exe": "Starfield.exe",
    })
    engine.paths = SimpleNamespace(data_dir=data_dir, plugins_txt=plugins_txt, se_plugins_dir=None)
    return engine


def test_bethesda_installs_and_uninstalls_folder_entries(eng, tmp_path):
    archive = make_zip(tmp_path / "mod.zip", {
        "fomod/ModuleConfig.xml": "<config/>",
        "Core/Mod.esp": "esp",
        "Core/textures/a.dds": "a",
        "HD/textures/a.dds": "hd",
    })
    eng.install(archive, mod_name="Folders", fomod_files=[("Core", ""), ("HD/textures", "textures")])
    data = eng.paths.data_dir
    assert tree(data) == {"Mod.esp", "textures/a.dds"}
    assert (data / "textures/a.dds").read_text() == "hd"  # later entry wins
    eng.uninstall("Folders")
    assert tree(data) == set()


def test_bethesda_folder_entries_are_checked_for_conflicts(eng, tmp_path):
    data = eng.paths.data_dir
    owned = data / "textures" / "a.dds"
    owned.parent.mkdir()
    owned.write_text("other")
    record_install("Other", tmp_path / "other.zip", [owned], game_slug="starfield")
    archive = make_zip(tmp_path / "mod.zip", {"Core/textures/a.dds": "a"})
    with pytest.raises(ConflictError):
        eng.install(archive, mod_name="Folders", fomod_files=[("Core", "")])
    assert owned.read_text() == "other"


def test_red4_installs_folder_entries(tmp_path, monkeypatch):
    from lsmm.engines.red4 import RED4Engine

    monkeypatch.setattr("lsmm.engines.red4.find_library_for_app", lambda _: tmp_path)
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", tmp_path / "staging")
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", tmp_path / "backups")
    installer.invalidate_manifest_cache()
    engine = RED4Engine({
        "slug": "cyberpunk_2077", "name": "Cyberpunk 2077", "steam_app_id": "1091500",
        "install_subdir": "Cyberpunk 2077", "game_exe": "bin/x64/Cyberpunk2077.exe",
        "engine": "red4", "red4ext": {"github_repo": "WopsS/RED4ext"},
        "redmod": {"executable": "tools/redmod/bin/redMod.exe"},
    })
    archive = make_zip(tmp_path / "opt.zip", {
        "fomod/ModuleConfig.xml": "<config/>",
        "Option B/archive/pc/mod/b.archive": "b",
        "Option B/r6/scripts/b.reds": "reds",
        "Option A/archive/pc/mod/a.archive": "a",
    })
    engine.install(archive, mod_name="Opt", staging=True, fomod_files=[("Option B", "")])
    game = engine.game_root
    assert (game / "archive/pc/mod/b.archive").read_text() == "b"
    assert (game / "r6/scripts/b.reds").read_text() == "reds"
    assert not (game / "archive/pc/mod/a.archive").exists()
