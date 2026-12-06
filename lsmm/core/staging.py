"""
Staging directory system.

Mods are extracted to ~/.local/share/lsmm/staging/<game>/<mod>/ instead of
directly into the game folder. deploy_mod() hard-links (or copies) staged files
into dest_root; undeploy_mod() reverses that, also for older symlink deploys.

Files are hard-linked rather than symlinked because Windows tools running
under Proton/Wine (redscript, Cyber Engine Tweaks, ...) may see a Unix
symlink as a reparse point instead of a regular file and skip or reject it.
A hard link is an ordinary file to every program.
"""

import os
import shutil
from pathlib import Path

from lsmm.core.installer import detect_source_root, extract

STAGING_ROOT = Path.home() / ".local/share/lsmm/staging"


def get_staging_dir(game_slug: str) -> Path:
    return STAGING_ROOT / game_slug


def get_mod_staging_dir(game_slug: str, mod_name: str) -> Path:
    return STAGING_ROOT / game_slug / mod_name


def stage_mod(
    archive_path: Path,
    game_slug: str,
    mod_name: str,
) -> list[Path]:
    """Extract archive into staging dir. Returns list of relative paths."""
    import tempfile

    staging_dir = get_mod_staging_dir(game_slug, mod_name)
    staging_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="lsmm_stage_") as tmp:
        tmp_path = Path(tmp)
        extract(archive_path, tmp_path)
        src_root, _, _ = detect_source_root(tmp_path)
        rel_paths: list[Path] = []
        for src_file in src_root.rglob("*"):
            if not src_file.is_file():
                continue
            rel = src_file.relative_to(src_root)
            dst = staging_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst)
            rel_paths.append(rel)

    return rel_paths


def is_staged(game_slug: str | None, mod_name: str) -> bool:
    if not game_slug:
        return False
    staging_dir = get_mod_staging_dir(game_slug, mod_name)
    if not staging_dir.exists():
        return False
    return any(staging_dir.rglob("*"))


def scan_staged(game_slug: str, mod_name: str) -> tuple[list[Path], bool]:
    """Relative paths of the staged files, and whether the tree has symlinks.

    One ``scandir`` walk; a tree without symlinks lets callers derive
    resolved paths by joining instead of resolving every file.
    """
    staging_dir = get_mod_staging_dir(game_slug, mod_name)
    files: list[Path] = []
    has_links = False
    pending = [(staging_dir, Path())]
    while pending:
        folder, relative = pending.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                has_links = True
                if entry.is_file():
                    files.append(relative / entry.name)
            elif entry.is_dir():
                pending.append((Path(entry.path), relative / entry.name))
            elif entry.is_file():
                files.append(relative / entry.name)
    return files, has_links


def staged_files(game_slug: str, mod_name: str) -> list[Path]:
    """Return relative paths of all files in the staging dir."""
    return scan_staged(game_slug, mod_name)[0]


def deploy_mod(game_slug: str, mod_name: str, dest_root: Path) -> list[Path]:
    """
    Hard-link staged files into dest_root.
    Falls back to copy per-file when os.link raises OSError (cross-filesystem).
    Returns list of deployed destination paths.
    """
    staging_dir = get_mod_staging_dir(game_slug, mod_name)
    files, has_links = scan_staged(game_slug, mod_name)
    # Without symlinks in the staged tree, the resolved staging folder plus
    # the relative path is the resolved file: no per-file resolve() needed.
    resolved_dir = None if has_links else staging_dir.resolve()
    deployed: list[Path] = []
    made_dirs: set[Path] = set()
    for rel in files:
        src = resolved_dir / rel if resolved_dir else (staging_dir / rel).resolve()
        dst = dest_root / rel
        if dst.parent not in made_dirs:
            dst.parent.mkdir(parents=True, exist_ok=True)
            made_dirs.add(dst.parent)
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        deployed.append(dst)
    return deployed


def _plain_link_into(link: Path, prefix: str) -> bool:
    """True if ``link`` points straight to an absolute path under ``prefix``."""
    try:
        target = os.readlink(link)
    except OSError:
        return False
    return (
        target.startswith(prefix)
        and "/../" not in target and not target.endswith("/..")
        and "/./" not in target and "//" not in target
    )


def undeploy_mod(game_slug: str, mod_name: str, dest_root: Path) -> None:
    """
    Remove deployed files from dest_root for the given mod.
    Handles both symlink-deploy and copy-fallback-deploy.
    Does NOT remove copy-fallback files that have been modified since deploy.
    """
    import filecmp
    staging_dir = get_mod_staging_dir(game_slug, mod_name).resolve()
    files, has_links = scan_staged(game_slug, mod_name)
    prefix = str(staging_dir) + os.sep
    for rel in files:
        dst = dest_root / rel
        removed = False
        if dst.is_symlink():
            if not has_links and _plain_link_into(dst, prefix):
                # What deploy_mod wrote: an absolute link into a staging
                # tree without symlinks, so it resolves to itself.
                target = staging_dir
            else:
                try:
                    target = dst.resolve()
                except OSError:
                    target = Path(os.readlink(dst)).resolve()
            if target.is_relative_to(staging_dir):
                dst.unlink()
                removed = True
        elif dst.is_file():
            staged = staging_dir / rel
            try:
                if staged.exists() and (
                    os.path.samefile(staged, dst)
                    or filecmp.cmp(str(staged), str(dst), shallow=False)
                ):
                    dst.unlink()
                    removed = True
            except OSError:
                pass  # already gone or inaccessible — skip silently
        if removed:
            try:
                parent = dst.parent
                while parent != dest_root and parent.exists() and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
            except OSError:
                pass


def remove_staged_mod(game_slug: str, mod_name: str) -> None:
    """Delete the entire staging directory for a mod."""
    staging_dir = get_mod_staging_dir(game_slug, mod_name)
    if staging_dir.exists():
        shutil.rmtree(staging_dir)


def deploy_mod_folder(game_slug: str, mod_name: str, deploy_dir: Path) -> Path:
    """
    Create a folder symlink: deploy_dir/mod_name → staging/game/mod_name.
    Replaces any existing symlink at that location.
    Returns the deployed symlink path.
    """
    staging_dir = get_mod_staging_dir(game_slug, mod_name)
    link = deploy_dir / mod_name
    deploy_dir.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        link.unlink()
    os.symlink(staging_dir.resolve(), link)
    return link


def undeploy_mod_folder(game_slug: str, mod_name: str, deploy_dir: Path) -> None:
    """Remove the folder symlink from deploy_dir. Does not touch the staging dir."""
    link = deploy_dir / mod_name
    if link.is_symlink():
        link.unlink()


def is_folder_deployed(game_slug: str | None, mod_name: str, deploy_dir: Path) -> bool:
    """True when deploy_dir/mod_name is a symlink pointing to the correct staging dir."""
    if not game_slug:
        return False
    link = deploy_dir / mod_name
    if not link.is_symlink():
        return False
    staging_dir = get_mod_staging_dir(game_slug, mod_name)
    try:
        return link.resolve() == staging_dir.resolve()
    except OSError:
        return False
