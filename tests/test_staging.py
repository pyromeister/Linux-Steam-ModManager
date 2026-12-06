"""Tests for the staging directory system (lsmm.core.staging)."""

import os
import zipfile
from pathlib import Path
from unittest.mock import patch

from lsmm.core.staging import (
    deploy_mod,
    deploy_mod_folder,
    get_mod_staging_dir,
    get_staging_dir,
    is_folder_deployed,
    is_staged,
    remove_staged_mod,
    stage_mod,
    staged_files,
    undeploy_mod,
    undeploy_mod_folder,
)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_zip(dest: Path, files: dict[str, str]) -> Path:
    """Create a zip archive at dest containing the given {rel_path: content} files."""
    with zipfile.ZipFile(dest, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return dest


# ── ISC-26: stage_mod creates correct dir tree ───────────────────────────────

def test_stage_mod_creates_dir_tree(tmp_path, monkeypatch):
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", tmp_path / "staging")

    archive = _make_zip(tmp_path / "mod.zip", {
        "Data/Textures/foo.dds": "tex",
        "Data/meshes/bar.nif": "mesh",
    })

    rel_paths = stage_mod(archive, "starfield", "TestMod")

    staging_dir = tmp_path / "staging" / "starfield" / "TestMod"
    assert staging_dir.exists()
    names = {r.as_posix() for r in rel_paths}
    # detect_source_root strips the Data/ wrapper if present, so relative paths
    # are relative to the detected source root
    assert any("foo.dds" in n for n in names)
    assert any("bar.nif" in n for n in names)
    for rel in rel_paths:
        assert (staging_dir / rel).exists()


# ── ISC-27: deploy_mod + undeploy_mod roundtrip leaves no files behind ────────

def test_deploy_undeploy_roundtrip(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    # Manually populate staging dir
    staging_dir = staging_root / "skyrim" / "MyMod"
    (staging_dir / "Textures").mkdir(parents=True)
    (staging_dir / "Textures" / "test.dds").write_bytes(b"data")

    dest = tmp_path / "game" / "Data"
    dest.mkdir(parents=True)

    deployed = deploy_mod("skyrim", "MyMod", dest)
    assert len(deployed) == 1
    dst = deployed[0]
    # A hard link: a regular file to Proton tools, sharing the staged inode.
    assert dst.is_file() and not dst.is_symlink()
    assert os.path.samefile(dst, staging_dir / "Textures" / "test.dds")

    undeploy_mod("skyrim", "MyMod", dest)
    assert not dst.exists()
    assert not dst.is_symlink()
    assert (staging_dir / "Textures" / "test.dds").read_bytes() == b"data"


def test_undeploy_removes_legacy_symlink_deploy(tmp_path, monkeypatch):
    """Mods deployed as symlinks by older LSMM versions still undeploy."""
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)
    staged = staging_root / "cp" / "OldMod" / "r6" / "scripts" / "a.reds"
    staged.parent.mkdir(parents=True)
    staged.write_text("x")
    dest = tmp_path / "game"
    link = dest / "r6" / "scripts" / "a.reds"
    link.parent.mkdir(parents=True)
    link.symlink_to(staged.resolve())

    undeploy_mod("cp", "OldMod", dest)
    assert not link.exists() and not link.is_symlink()
    assert staged.exists()


def test_redeploy_replaces_legacy_symlink_with_hard_link(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)
    staged = staging_root / "cp" / "OldMod" / "init.lua"
    staged.parent.mkdir(parents=True)
    staged.write_text("x")
    dest = tmp_path / "game"
    dest.mkdir()
    (dest / "init.lua").symlink_to(staged.resolve())

    deploy_mod("cp", "OldMod", dest)
    assert not (dest / "init.lua").is_symlink()
    assert os.path.samefile(dest / "init.lua", staged)


# ── ISC-28: is_staged True after stage, False after remove_staged_mod ─────────

def test_is_staged_lifecycle(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    archive = _make_zip(tmp_path / "mod.zip", {"Data/file.esp": "plugin"})

    assert not is_staged("skyrimse", "Mod1")

    stage_mod(archive, "skyrimse", "Mod1")
    assert is_staged("skyrimse", "Mod1")

    remove_staged_mod("skyrimse", "Mod1")
    assert not is_staged("skyrimse", "Mod1")


# ── ISC-29: undeploy_mod only removes symlinks pointing into this mod's staging dir

def test_undeploy_ignores_foreign_symlinks(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "fo4" / "ModA"
    (staging_dir / "Textures").mkdir(parents=True)
    staged_file = staging_dir / "Textures" / "real.dds"
    staged_file.write_bytes(b"staged")

    dest = tmp_path / "game" / "Data"
    dest.mkdir(parents=True)

    # Deploy ModA
    deploy_mod("fo4", "ModA", dest)

    # Plant a foreign symlink that should NOT be removed
    other_target = tmp_path / "other.dds"
    other_target.write_bytes(b"other")
    foreign_link = dest / "Textures" / "foreign.dds"
    foreign_link.parent.mkdir(parents=True, exist_ok=True)
    foreign_link.symlink_to(other_target)

    undeploy_mod("fo4", "ModA", dest)

    # ModA's symlink gone
    assert not (dest / "Textures" / "real.dds").exists()
    # Foreign symlink untouched
    assert foreign_link.is_symlink()
    assert foreign_link.resolve() == other_target.resolve()


# ── ISC-30: undeploy removes copy-fallback files ─────────────────────────────

def test_undeploy_removes_copy_fallback(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "skyrim" / "CopyMod"
    (staging_dir / "Textures").mkdir(parents=True)
    (staging_dir / "Textures" / "tex.dds").write_bytes(b"texture data")

    dest = tmp_path / "game" / "Data"
    dest.mkdir(parents=True)

    with patch("os.link", side_effect=OSError("cross-device")):
        deployed = deploy_mod("skyrim", "CopyMod", dest)

    dst = deployed[0]
    assert dst.is_file() and not dst.is_symlink()

    undeploy_mod("skyrim", "CopyMod", dest)
    assert not dst.exists()


def test_undeploy_copy_fallback_leaves_modified_file(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "skyrim" / "CopyMod"
    (staging_dir / "Textures").mkdir(parents=True)
    (staging_dir / "Textures" / "tex.dds").write_bytes(b"original")

    dest = tmp_path / "game" / "Data"
    dest.mkdir(parents=True)

    with patch("os.link", side_effect=OSError("cross-device")):
        deployed = deploy_mod("skyrim", "CopyMod", dest)

    # Game (or user) modified the file after deploy
    deployed[0].write_bytes(b"modified by game")

    undeploy_mod("skyrim", "CopyMod", dest)
    assert deployed[0].exists()  # must not delete a modified file


def test_undeploy_tolerates_already_deleted_copy_fallback(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "skyrim" / "CopyMod"
    (staging_dir / "Textures").mkdir(parents=True)
    (staging_dir / "Textures" / "tex.dds").write_bytes(b"data")

    dest = tmp_path / "game" / "Data"
    dest.mkdir(parents=True)

    with patch("os.link", side_effect=OSError("cross-device")):
        deployed = deploy_mod("skyrim", "CopyMod", dest)

    deployed[0].unlink()  # already gone before undeploy
    undeploy_mod("skyrim", "CopyMod", dest)  # must not raise


# ── staged_files returns relative paths ──────────────────────────────────────

def test_staged_files_returns_relative(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "game" / "Mod"
    (staging_dir / "sub").mkdir(parents=True)
    (staging_dir / "sub" / "a.txt").write_text("x")
    (staging_dir / "b.txt").write_text("y")

    rels = staged_files("game", "Mod")
    assert set(rels) == {Path("sub/a.txt"), Path("b.txt")}


# ── get_staging_dir / get_mod_staging_dir ────────────────────────────────────

def test_path_helpers(monkeypatch, tmp_path):
    root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", root)
    assert get_staging_dir("mygame") == root / "mygame"
    assert get_mod_staging_dir("mygame", "mod") == root / "mygame" / "mod"


# ── Folder-level staging ──────────────────────────────────────────────────────

def test_deploy_mod_folder_creates_symlink(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "game" / "MyMod"
    (staging_dir / "sub").mkdir(parents=True)
    (staging_dir / "sub" / "file.txt").write_text("content")

    deploy_dir = tmp_path / "mods"
    link = deploy_mod_folder("game", "MyMod", deploy_dir)

    assert link == deploy_dir / "MyMod"
    assert link.is_symlink()
    assert link.resolve() == staging_dir.resolve()
    assert (link / "sub" / "file.txt").read_text() == "content"


def test_undeploy_mod_folder_removes_symlink_leaves_staging(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "game" / "MyMod"
    staging_dir.mkdir(parents=True)
    (staging_dir / "manifest.json").write_text("{}")

    deploy_dir = tmp_path / "mods"
    deploy_mod_folder("game", "MyMod", deploy_dir)
    assert (deploy_dir / "MyMod").is_symlink()

    undeploy_mod_folder("game", "MyMod", deploy_dir)
    assert not (deploy_dir / "MyMod").exists()
    assert not (deploy_dir / "MyMod").is_symlink()
    assert (staging_dir / "manifest.json").exists()  # staging untouched


def test_is_folder_deployed_true_false(tmp_path, monkeypatch):
    staging_root = tmp_path / "staging"
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", staging_root)

    staging_dir = staging_root / "game" / "Mod"
    staging_dir.mkdir(parents=True)

    deploy_dir = tmp_path / "mods"

    assert not is_folder_deployed("game", "Mod", deploy_dir)

    deploy_mod_folder("game", "Mod", deploy_dir)
    assert is_folder_deployed("game", "Mod", deploy_dir)

    undeploy_mod_folder("game", "Mod", deploy_dir)
    assert not is_folder_deployed("game", "Mod", deploy_dir)
