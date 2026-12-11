"""
Generic archive extractor + file installer + manifest tracker.
Handles zip/7z/rar. Normalizes directory casing on Linux.
Tracks installed files in installed_mods.json for clean uninstall.
Caches mod archives and backs up overwritten files for safe restore.
"""

import copy
import json
import os
import logging
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import py7zr

from lsmm.core import limits
from lsmm.core.config import normalize_dir_name, ARCHIVES_DIR, BACKUPS_DIR, MANIFEST_PATH

logger = logging.getLogger(__name__)

_migration_done = False


def _migrate_legacy_manifest() -> None:
    global _migration_done
    if _migration_done:
        return
    _migration_done = True
    legacy = Path(__file__).parent.parent.parent / "installed_mods.json"
    if legacy.exists() and not MANIFEST_PATH.exists():
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(legacy, MANIFEST_PATH)
        except OSError:
            pass  # migration failed; new path stays absent, caller gets empty manifest


# Extensions that need a Plugins.txt entry (Bethesda engine)
PLUGIN_EXTENSIONS = {".esp", ".esm", ".esl"}
DLL_EXTENSION = ".dll"


@contextmanager
def temp_extract_dir():
    tmp = Path(tempfile.mkdtemp(prefix="lsmm_"))
    try:
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Leading bytes of the archive formats extract() understands. Nexus download
# URLs do not always end in the archive's real name, so the saved file can
# carry no (or the wrong) extension; the content is what counts.
_ARCHIVE_MAGIC = (
    (b"PK\x03\x04", ".zip"),
    (b"PK\x05\x06", ".zip"),  # empty zip
    (b"7z\xbc\xaf\x27\x1c", ".7z"),
    (b"Rar!\x1a\x07", ".rar"),  # RAR 4 and RAR 5
)


def detect_archive_format(path: Path) -> str | None:
    """Return ".zip", ".7z" or ".rar" from the file's leading bytes, or None."""
    try:
        with path.open("rb") as f:
            head = f.read(8)
    except OSError:
        return None
    for magic, ext in _ARCHIVE_MAGIC:
        if head.startswith(magic):
            return ext
    return None


def describe_non_archive(path: Path) -> str:
    """Short human hint for a file that is not a supported archive."""
    try:
        with path.open("rb") as f:
            head = f.read(512)
    except OSError:
        return "file could not be read"
    if not head:
        return "file is empty"
    text = head.lstrip().lower()
    if text.startswith((b"<!doctype html", b"<html", b"<?xml", b"<error")):
        return "server sent a web page or error message instead of the archive"
    if text.startswith((b"{", b"[")):
        return "server sent a JSON response instead of the archive"
    return f"unknown file type (starts with {head[:8].hex(' ')})"


def ensure_archive_suffix(path: Path) -> Path:
    """Rename path so its extension matches its real archive format.

    Returns the (possibly new) path. Raises ValueError if the file is not a
    zip, 7z or rar archive at all, with a hint about what it is instead.
    """
    fmt = detect_archive_format(path)
    if fmt is None:
        raise ValueError(
            f"Unsupported archive format: {path.name} ({describe_non_archive(path)})"
        )
    if path.suffix.lower() == fmt:
        return path
    target = path.with_name(path.name + fmt)
    target.unlink(missing_ok=True)
    path.rename(target)
    logger.debug("Renamed %s → %s (detected %s)", path.name, target.name, fmt)
    return target


def normalize_member_name(name: str) -> str:
    """Turn a Windows archive path ("bin\\x64\\foo.dll") into a POSIX one.

    Archives packed on Windows by some tools store backslashes as the path
    separator. Linux treats a backslash as an ordinary character, so without
    this every such member would become one file literally named
    "bin\\x64\\foo.dll" in the archive root instead of nested folders.
    """
    return name.replace("\\", "/")


def safe_archive_member_path(dest: Path, member_name: str) -> Path:
    """Return member path inside dest, or raise if it would escape dest.

    Backslashes count as separators, so "..\\..\\evil" is blocked too.
    """
    dest = dest.resolve()
    target = (dest / normalize_member_name(member_name)).resolve()
    if not target.is_relative_to(dest):
        raise ValueError(f"Path traversal blocked: {member_name!r}")
    return target


def check_extraction_budget(dest: Path, member_count: int, total_size: int) -> None:
    """Refuse archives with too many members, too much data, or not enough disk space."""
    if member_count > limits.MAX_ARCHIVE_MEMBERS:
        raise limits.LimitExceededError(
            f"Archive contains too many files ({member_count}; "
            f"limit {limits.MAX_ARCHIVE_MEMBERS})"
        )
    if total_size > limits.MAX_EXTRACTED_TOTAL:
        raise limits.LimitExceededError(
            f"Archive would extract to {limits.format_size(total_size)} "
            f"(limit {limits.format_size(limits.MAX_EXTRACTED_TOTAL)})"
        )
    probe = dest
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    if total_size + limits.DISK_SPACE_RESERVE > free:
        raise limits.LimitExceededError(
            f"Not enough disk space to extract: needs {limits.format_size(total_size)}, "
            f"{limits.format_size(free)} free"
        )


def _check_extracted_tree(dest: Path) -> None:
    """Measure what was actually written (for formats whose headers we can't trust)."""
    count = 0
    total = 0
    for path in dest.rglob("*"):
        count += 1
        if path.is_file() and not path.is_symlink():
            total += path.stat().st_size
        if count > limits.MAX_ARCHIVE_MEMBERS or total > limits.MAX_EXTRACTED_TOTAL:
            break
    if count > limits.MAX_ARCHIVE_MEMBERS:
        raise limits.LimitExceededError(
            f"Archive contains too many files (limit {limits.MAX_ARCHIVE_MEMBERS})"
        )
    if total > limits.MAX_EXTRACTED_TOTAL:
        raise limits.LimitExceededError(
            f"Archive extracted to more than {limits.format_size(limits.MAX_EXTRACTED_TOTAL)}"
        )


def safe_extract_zip(z: zipfile.ZipFile, dest: Path) -> None:
    """Extract zip members only if they resolve inside dest (blocks path traversal)."""
    # Validate the whole archive first so a malicious later member cannot leave
    # earlier files partially extracted before the error is raised.
    members = z.infolist()
    for member in members:
        safe_archive_member_path(dest, member.filename)
        if "\\" in member.filename:
            # zipfile only converts "/" on Linux; give it the real folders.
            # Reading the data uses orig_filename, so renaming here is safe.
            member.filename = normalize_member_name(member.filename)
    # zipfile never writes more than a member's declared file_size, so the
    # header sizes are a reliable budget.
    check_extraction_budget(dest, len(members), sum(m.file_size for m in members))
    for member in members:
        z.extract(member, dest)


def _extract_7z(archive_path: Path, dest: Path) -> None:
    with py7zr.SevenZipFile(archive_path, mode='r') as z:
        entries = z.list()
        for entry in entries:
            safe_archive_member_path(dest, entry.filename)
        total = sum(entry.uncompressed or 0 for entry in entries if not entry.is_directory)
        check_extraction_budget(dest, len(entries), total)
        if not any("\\" in entry.filename for entry in entries):
            z.extractall(path=dest)
            return
        # Windows paths left in the names: extract privately, turn them into
        # folders there, then merge into dest (which may be the game folder).
        dest.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".lsmm-7z-", dir=dest))
        try:
            z.extractall(path=staging)
            repair_backslash_names(staging)
            for child in list(staging.iterdir()):
                _merge_move(child, dest / child.name)
        finally:
            shutil.rmtree(staging, ignore_errors=True)


def repair_backslash_names(root: Path) -> int:
    """Split names like "bin\\x64\\foo.dll" under root into real folders.

    Run on a private staging folder only, never on a game folder. A safety
    net for 7z and rar (py7zr and unrar convert most Windows paths
    themselves; zip members are renamed in safe_extract_zip). Returns how
    many entries were moved. Raises ValueError for a name that would leave
    root, such as "..\\..\\evil".
    """
    root_resolved = root.resolve()
    # Deepest first, so a parent is never moved before its children.
    broken = sorted(
        (p for p in root.rglob("*") if "\\" in p.name),
        key=lambda p: len(p.parts),
        reverse=True,
    )
    moved = 0
    for path in broken:
        if not path.exists() and not path.is_symlink():
            continue
        parts = [part for part in path.name.split("\\") if part not in ("", ".")]
        if ".." in parts:
            raise ValueError(f"Path traversal blocked: {path.name!r}")
        is_dir_marker = path.name.endswith("\\")
        if not parts:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            continue
        target = path.parent.joinpath(*parts)
        if not target.resolve().is_relative_to(root_resolved):
            raise ValueError(f"Path traversal blocked: {path.name!r}")
        if (
            is_dir_marker and path.is_file() and not path.is_symlink()
            and path.stat().st_size == 0
        ):
            # A zip directory entry "folder\\" extracted as an empty file.
            path.unlink()
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _merge_move(path, target)
        moved += 1
    if moved:
        logger.info("Converted %d Windows-style archive path(s) to folders", moved)
    return moved


def _merge_move(src: Path, dst: Path) -> None:
    """Move src into dst, merging directories that already exist."""
    if src.is_dir() and not src.is_symlink() and dst.is_dir():
        for child in src.iterdir():
            _merge_move(child, dst / child.name)
        src.rmdir()
    else:
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        shutil.move(str(src), str(dst))


def _extract_rar(archive_path: Path, dest: Path) -> None:
    # unrar has no reliable machine-readable listing, so extract into a
    # private staging folder, measure what was written, and only then move it
    # into dest. An oversized archive leaves nothing behind.
    dest.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".lsmm-rar-", dir=dest))
    try:
        try:
            result = subprocess.run(
                ["unrar", "x", "-y", str(archive_path), f"{staging}/"],
                capture_output=True,
                timeout=limits.UNRAR_TIMEOUT,
            )
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(
                f"unrar did not finish within {limits.UNRAR_TIMEOUT // 60} minutes and was stopped"
            ) from e
        except FileNotFoundError as e:
            raise RuntimeError("unrar is not installed; it is needed to extract .rar archives") from e
        if result.returncode != 0:
            err = result.stderr.decode(errors='replace') or result.stdout.decode(errors='replace')
            raise RuntimeError(f"unrar extraction failed: {err}")
        _check_extracted_tree(staging)
        repair_backslash_names(staging)
        for child in list(staging.iterdir()):
            _merge_move(child, dest / child.name)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def extract(archive_path: Path, dest: Path) -> None:
    """Extract archive_path into dest directory. Supports zip, 7z, rar.

    Raises LimitExceededError for archives above the limits in lsmm.core.limits.
    """
    suffix = archive_path.suffix.lower()
    logger.debug("Extracting %s (format: %s) → %s", archive_path.name, suffix, dest)
    if suffix == ".zip":
        with zipfile.ZipFile(archive_path) as z:
            safe_extract_zip(z, dest)
    elif suffix == ".7z":
        _extract_7z(archive_path, dest)
    elif suffix == ".rar":
        _extract_rar(archive_path, dest)
    else:
        raise ValueError(f"Unsupported archive format: {suffix}")
    logger.debug("Extraction complete: %s", archive_path.name)


def detect_source_root(extracted: Path) -> tuple[Path, str, list]:
    """
    Detect the actual content root inside an extracted archive.
    Returns (root_path, layout_name, warnings).

    Layout names: "data" (content in Data/), "double" (Data/Data/), "root" (flat).
    Handles single wrapper folders transparently.
    """
    children = list(extracted.iterdir())

    if len(children) == 1 and children[0].is_dir():
        inner = children[0]
        if inner.name.lower() == "data":
            double = inner / "Data"
            if double.is_dir():
                logger.debug("Layout detected: double (Data/Data/)")
                return double, "double", []
            logger.debug("Layout detected: data (Data/ at root)")
            return inner, "data", []
        # Wrapper folder — look for Data/ inside
        data_sub = inner / "Data"
        if data_sub.is_dir():
            double = data_sub / "Data"
            if double.is_dir():
                logger.debug("Layout detected: double via wrapper")
                return double, "double", []
            logger.debug("Layout detected: data via wrapper (%s/Data/)", inner.name)
            return data_sub, "data", []
        # Non-Data wrapper with no Data subfolder: copy wrapper + contents to dest
        logger.debug("Layout detected: root (flat, wrapper=%s)", inner.name)
        return extracted, "root", []

    logger.debug("Layout detected: root (flat, %d top-level items)", len(children))
    return extracted, "root", []


def _normalize_tree(src: Path) -> None:
    """
    Walk src recursively and rename any directories whose names have known
    wrong casing (e.g. 'interface' → 'Interface', 'sfse' → 'SFSE').
    Linux-only guard is inside normalize_dir_name().
    """
    # Process deepest paths first to avoid renaming a parent before its children
    dirs = sorted(
        [p for p in src.rglob("*") if p.is_dir()],
        key=lambda p: len(p.parts),
        reverse=True,
    )
    for d in dirs:
        canonical = normalize_dir_name(d.name)
        if canonical and canonical != d.name:
            d.rename(d.parent / canonical)


def install_files(
    src_root: Path,
    dest_root: Path,
    game_slug: str | None = None,
    mod_name: str = "unknown",
    bethesda_rules: bool = False,
) -> tuple[list[Path], dict[str, str]]:
    """
    Copy files from src_root into dest_root.
    Returns (installed_files, backups) where backups maps dest→backup_path.

    bethesda_rules applies the Bethesda Data/ conventions: the directory
    casing map (CANONICAL_DIR_NAMES) and skipping images/readmes, which are
    never game assets there. Only the Bethesda engine turns it on: the map
    would turn BepInEx/plugins into BepInEx/Plugins (never loaded on a
    case-sensitive filesystem), and PNGs are real assets for e.g. Stardew
    Content Patcher mods.
    """
    if bethesda_rules:
        _normalize_tree(src_root)
    installed: list[Path] = []
    backups: dict[str, str] = {}

    backup_base = BACKUPS_DIR / (game_slug or "unknown") / mod_name
    logger.debug("Installing files: %s → %s", src_root, dest_root)

    for src_file in src_root.rglob("*"):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(src_root)
        dst = dest_root / rel

        if bethesda_rules and _should_skip(src_file):
            logger.debug("Skipped: %s", rel)
            continue

        # Back up existing file before overwriting
        if dst.exists():
            bak = backup_base / rel
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, bak)
            backups[str(dst)] = str(bak)
            logger.debug("Backed up: %s → %s", dst, bak)

        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst)
        logger.debug("Installed: %s", rel)
        installed.append(dst)

    logger.debug("install_files done: %d files installed, %d backed up", len(installed), len(backups))
    return installed, backups


def detect_and_install(
    extracted: Path,
    dest_root: Path,
    game_slug: str | None = None,
    mod_name: str = "unknown",
    bethesda_rules: bool = False,
) -> tuple[list[Path], dict[str, str]]:
    """Detect source root inside extracted archive, then install."""
    src_root, _, _ = detect_source_root(extracted)
    return install_files(src_root, dest_root, game_slug, mod_name, bethesda_rules=bethesda_rules)


def _should_skip(path: Path) -> bool:
    """Return True for files that should never be installed."""
    name_lower = path.name.lower()
    suffix_lower = path.suffix.lower()
    skip_names = {"readme.txt", "readme.md", "changelog.txt", "changelog.md",
                  "license.txt", "license.md", "credits.txt"}
    skip_suffixes = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".pdf", ".psd", ".nfo"}
    return name_lower in skip_names or suffix_lower in skip_suffixes


def cache_archive(archive_path: Path, game_slug: str | None) -> Path:
    """Copy archive to the LSMM cache directory. Returns the cached path."""
    dest_dir = ARCHIVES_DIR / (game_slug or "unknown")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / archive_path.name
    if dest != archive_path:
        shutil.copy2(archive_path, dest)
    return dest


def check_conflicts(
    extracted: Path,
    dest_root: Path,
    manifest: dict,
    installing_mod: str,
) -> list[tuple[str, str]]:
    """
    Return list of (filename, owner_mod) for files that would overwrite
    files owned by a different tracked mod.
    """
    # Build reverse index: resolved_path → mod_name
    file_to_mod: dict[str, str] = {}
    for mod_name, entry in manifest.items():
        if mod_name == installing_mod:
            continue
        for f in entry.get("files", []):
            try:
                key = str(Path(f).resolve(strict=False))
            except OSError:
                key = f
            file_to_mod[key] = mod_name

    src_root, _, _ = detect_source_root(extracted)
    conflicts = []
    for src_file in src_root.rglob("*"):
        if not src_file.is_file() or _should_skip(src_file):
            continue
        rel = src_file.relative_to(src_root)
        dst = dest_root / rel
        try:
            key = str(dst.resolve(strict=False))
        except OSError:
            key = str(dst)
        owner = file_to_mod.get(key)
        if owner:
            conflicts.append((str(rel), owner))

    return conflicts


# ── Manifest ─────────────────────────────────────────────────────────────────

def _normalise_manifest_path(filename: str, dir_cache: dict | None = None) -> str:
    path = Path(filename)
    if path.name in ("", ".", ".."):
        return str(path.resolve(strict=False))
    # Mods keep many files in the same few folders: resolve each folder once.
    parent = str(path.parent)
    resolved = dir_cache.get(parent) if dir_cache is not None else None
    if resolved is None:
        resolved = str(path.parent.resolve(strict=False))
        if dir_cache is not None:
            dir_cache[parent] = resolved
    return os.path.join(resolved, path.name)


def _resolve_manifest_paths(manifest: dict, dir_cache: dict | None = None) -> tuple[dict, bool]:
    """Normalise file paths in manifest entries. Returns (manifest, changed).

    Only the directory part is resolved. The file itself may be a symlink
    (e.g. another mod deployed over it from staging); following it would
    rewrite a game path into a staging path, and the entry would no longer
    point at the game folder.
    """
    if dir_cache is None:
        dir_cache = {}
    changed = False
    for entry in manifest.values():
        files = entry.get("files", [])
        resolved = [_normalise_manifest_path(f, dir_cache) for f in files]
        if resolved != files:
            entry["files"] = resolved
            changed = True
    return manifest, changed


MANIFEST_FORMAT = 2
UNASSIGNED = "unassigned"


def _empty_raw() -> dict:
    return {"format": MANIFEST_FORMAT, "games": {}, UNASSIGNED: {}}


def _migrate_flat_manifest(flat: dict) -> dict:
    """Turn the legacy ``{mod_name: entry}`` map into the per-game format (#79).

    Entries are grouped by their ``game`` field. Entries without one (very old
    installs) go to ``unassigned``; every game still sees them, as before.
    Nothing is dropped: the caller keeps a copy of the old file.
    """
    raw = _empty_raw()
    for name, entry in flat.items():
        game = entry.get("game") if isinstance(entry, dict) else None
        if game:
            raw["games"].setdefault(game, {})[name] = entry
        else:
            raw[UNASSIGNED][name] = entry
    return raw


# The parsed manifest, keyed by the file's identity. A game switch reads the
# manifest several times (mod list, dates, conflicts, tabs); parsing it and
# resolving thousands of paths each time made switching take seconds.
_cache_lock = threading.Lock()
_cache: tuple[tuple, dict] | None = None


def _manifest_key(path: Path) -> tuple | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (str(path), st.st_ino, st.st_size, st.st_mtime_ns)


def _cache_store(raw: dict) -> None:
    global _cache
    key = _manifest_key(MANIFEST_PATH)
    with _cache_lock:
        _cache = (key, copy.deepcopy(raw)) if key is not None else None


def invalidate_manifest_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = None


def _write_raw(raw: dict) -> None:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MANIFEST_PATH.with_name(MANIFEST_PATH.name + ".tmp")
    tmp.write_text(json.dumps(raw, indent=2))
    os.replace(tmp, MANIFEST_PATH)
    _cache_store(raw)


def load_raw_manifest() -> dict:
    """The whole manifest file in the per-game format, migrating if needed.

    Returns a fresh copy on every call: callers may change it freely.
    """
    global _cache
    _migrate_legacy_manifest()
    key = _manifest_key(MANIFEST_PATH)
    if key is None:
        return _empty_raw()
    with _cache_lock:
        if _cache is not None and _cache[0] == key:
            return copy.deepcopy(_cache[1])
    data = json.loads(MANIFEST_PATH.read_text())
    if data.get("format") == MANIFEST_FORMAT:
        data.setdefault("games", {})
        data.setdefault(UNASSIGNED, {})
        dir_cache: dict = {}
        changed = _resolve_manifest_paths(data[UNASSIGNED], dir_cache)[1]
        for game in data["games"].values():
            changed = _resolve_manifest_paths(game, dir_cache)[1] or changed
        if changed:
            _write_raw(data)
        else:
            with _cache_lock:
                _cache = (key, copy.deepcopy(data))
        return data
    _resolve_manifest_paths(data)
    raw = _migrate_flat_manifest(data)
    backup = MANIFEST_PATH.with_name(MANIFEST_PATH.name + ".v1.bak")
    if not backup.exists():
        shutil.copy2(MANIFEST_PATH, backup)
    _write_raw(raw)
    logger.info("Migrated %s to the per-game format (%d entries); old file kept as %s",
                MANIFEST_PATH.name, len(data), backup.name)
    return raw


def load_manifest(game_slug: str | None) -> dict:
    """Installed mods of one game: ``{mod_name: entry}``.

    Unassigned legacy entries are included for every game, as they were
    before the manifest was split per game. With game_slug None only the
    unassigned entries are returned.
    """
    raw = load_raw_manifest()
    unassigned = raw[UNASSIGNED]
    if game_slug is None:
        return dict(unassigned)
    return {**unassigned, **raw["games"].get(game_slug, {})}


def save_manifest(manifest: dict, game_slug: str | None) -> None:
    """Store the installed mods of one game (as returned by load_manifest).

    Unassigned entries that come back unchanged stay unassigned; changed ones
    now belong to this game; ones missing from ``manifest`` were removed.
    """
    raw = load_raw_manifest()
    if game_slug is None:
        raw[UNASSIGNED] = dict(manifest)
        _write_raw(raw)
        return
    unassigned = raw[UNASSIGNED]
    own = raw["games"].get(game_slug, {})
    game: dict = {}
    for name, entry in manifest.items():
        if name in unassigned and name not in own and unassigned[name] == entry:
            continue
        game[name] = entry
        unassigned.pop(name, None)
    for name in [n for n in unassigned if n not in manifest]:
        del unassigned[name]
    if game:
        raw["games"][game_slug] = game
    else:
        raw["games"].pop(game_slug, None)
    _write_raw(raw)


def mods_with_windows_paths(game_slug: str | None) -> list[str]:
    """Mods installed before Windows archive paths were converted.

    Their files sit in the game as single files literally named like
    "bin\\x64\\foo.dll". Installing the mod again puts them in real folders.
    """
    broken = []
    for name, entry in load_manifest(game_slug).items():
        if any("\\" in Path(f).name for f in entry.get("files", [])):
            broken.append(name)
    return sorted(broken, key=str.casefold)


def record_install(
    mod_name: str,
    archive: Path,
    installed_files: list[Path],
    game_slug: str | None = None,
    archive_cache: Path | None = None,
    backups: dict[str, str] | None = None,
    nexus_meta: dict | None = None,
    staged: bool = False,
    staging_path: Path | None = None,
) -> None:
    manifest = load_manifest(game_slug)
    entry: dict = {
        "archive": str(archive),
        "archive_cache": str(archive_cache) if archive_cache else None,
        "files": [str(f.resolve()) for f in installed_files],
        "game": game_slug,
        "backups": backups or {},
        "installed_at": int(time.time()),
    }
    if nexus_meta:
        entry["nexus"] = nexus_meta
    if staged:
        entry["staged"] = True
        entry["staging_path"] = str(staging_path) if staging_path else None
    manifest[mod_name] = entry
    save_manifest(manifest, game_slug)
    logger.debug("Recorded install: mod=%s game=%s files=%d", mod_name, game_slug, len(installed_files))


def set_uploaded_timestamps(game_slug: str | None, stamps: dict) -> int:
    """Store Nexus upload times ({mod name: unix time}) learnt by an update check.

    Only mods that are still installed with Nexus metadata are touched; the
    manifest is written once, and only if something changed. Returns the
    number of changed entries.
    """
    if not stamps:
        return 0
    manifest = load_manifest(game_slug)
    changed = 0
    for name, ts in stamps.items():
        nexus = (manifest.get(name) or {}).get("nexus")
        if not isinstance(nexus, dict) or not ts or nexus.get("uploaded_timestamp") == ts:
            continue
        nexus["uploaded_timestamp"] = int(ts)
        changed += 1
    if changed:
        save_manifest(manifest, game_slug)
    return changed


def remove_from_manifest(mod_name: str, game_slug: str | None) -> dict:
    """Remove mod from manifest. Returns the removed entry dict (or {})."""
    manifest = load_manifest(game_slug)
    entry = manifest.pop(mod_name, None)
    if entry:
        save_manifest(manifest, game_slug)
        return entry
    return {}


def _find_case_insensitive(root: Path, relative: str) -> Path | None:
    """root/relative, matching each part case-insensitively like Windows does."""
    current = root
    for part in Path(relative).parts:
        exact = current / part
        if exact.exists() or exact.is_symlink():
            current = exact
            continue
        folded = part.casefold()
        try:
            match = next(
                (child for child in current.iterdir() if child.name.casefold() == folded), None
            )
        except (NotADirectoryError, FileNotFoundError):
            return None
        if match is None:
            return None
        current = match
    return current


def expand_fomod_files(
    extracted: Path, fomod_files: list[tuple[str, str]]
) -> list[tuple[str, str]]:
    """Turn FOMOD (source, destination) pairs into one pair per real file.

    A ``<folder>`` entry names a directory: every file below it is installed
    under the destination, keeping its sub folders (an empty destination
    means the install root). Sources are matched case-insensitively, as
    FOMOD scripts are written for Windows. Missing sources are left out.
    When two entries target the same file, the later one wins (FOMOD
    priority order), so each destination appears once. Raises ValueError
    for a source outside ``extracted``.
    """
    root = extracted.resolve()
    result: list[tuple[str, str]] = []
    for src_rel, dst_rel in fomod_files:
        if not (extracted / src_rel).resolve().is_relative_to(root):
            raise ValueError(f"FOMOD path traversal blocked (src): {src_rel!r}")
        found = _find_case_insensitive(extracted, src_rel) if src_rel else extracted
        if found is None or found.is_symlink():
            continue
        if not found.resolve().is_relative_to(root):
            raise ValueError(f"FOMOD path traversal blocked (src): {src_rel!r}")
        if found.is_file():
            result.append((found.relative_to(extracted).as_posix(), dst_rel))
        elif found.is_dir():
            for item in sorted(found.rglob("*")):
                if item.is_file() and not item.is_symlink():
                    sub = item.relative_to(found).as_posix()
                    result.append((
                        item.relative_to(extracted).as_posix(),
                        f"{dst_rel.rstrip('/')}/{sub}" if dst_rel.strip("/") else sub,
                    ))
    by_destination: dict[str, tuple[str, str]] = {}
    for src, dst in result:
        key = Path(dst).as_posix().casefold()
        by_destination.pop(key, None)  # re-insert: the later entry wins
        by_destination[key] = (src, dst)
    return list(by_destination.values())


def install_fomod_files(
    extracted: Path,
    fomod_files: list[tuple[str, str]],
    dest_root: Path,
    game_slug: str | None = None,
    mod_name: str = "unknown",
) -> tuple[list[Path], dict[str, str]]:
    """Copy specific (src, dst) pairs from extracted archive dir to dest_root."""
    installed: list[Path] = []
    backups: dict[str, str] = {}
    backup_base = BACKUPS_DIR / (game_slug or "unknown") / mod_name
    extracted_resolved = extracted.resolve()
    dest_resolved = dest_root.resolve()

    for src_rel, dst_rel in expand_fomod_files(extracted, fomod_files):
        src_file = (extracted / src_rel).resolve()
        if not src_file.is_relative_to(extracted_resolved):
            raise ValueError(f"FOMOD path traversal blocked (src): {src_rel!r}")
        if not src_file.exists() or not src_file.is_file():
            continue
        if _should_skip(src_file):
            continue
        dst = (dest_root / dst_rel).resolve()
        if not dst.is_relative_to(dest_resolved):
            raise ValueError(f"FOMOD path traversal blocked (dst): {dst_rel!r}")

        if dst.exists():
            bak = backup_base / dst_rel
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, bak)
            backups[str(dst)] = str(bak)

        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst)
        installed.append(dst)

    return installed, backups


def check_conflicts_fomod(
    fomod_files: list[tuple[str, str]],
    dest_root: Path,
    manifest: dict,
    installing_mod: str,
    extracted: Path | None = None,
) -> list[tuple[str, str]]:
    """Check conflicts for a specific (src, dst) file list instead of a full extract tree.

    With ``extracted``, folder entries are expanded to the files they hold.
    """
    if extracted is not None:
        fomod_files = expand_fomod_files(extracted, fomod_files)
    file_to_mod: dict[str, str] = {}
    for mod_name, entry in manifest.items():
        if mod_name == installing_mod:
            continue
        for f in entry.get("files", []):
            try:
                key = str(Path(f).resolve(strict=False))
            except OSError:
                key = f
            file_to_mod[key] = mod_name

    dest_resolved = dest_root.resolve()
    conflicts = []
    for _, dst_rel in fomod_files:
        dst = (dest_root / dst_rel).resolve()
        if not dst.is_relative_to(dest_resolved):
            raise ValueError(f"FOMOD path traversal blocked (dst): {dst_rel!r}")
        try:
            key = str(dst.resolve(strict=False))
        except OSError:
            key = str(dst)
        owner = file_to_mod.get(key)
        if owner:
            conflicts.append((dst_rel, owner))
    return conflicts


class ArchiveVariantsError(ValueError):
    """The archive holds alternative versions of the same files.

    Many mods (often Cyberpunk ones) ship options as sibling folders (e.g. "Option A/",
    "Option B/") that each contain the same file names. Only one of them
    can be installed; ``variants`` lists the folder names to choose from.
    """

    def __init__(self, variants: list[str], collisions: list[str]):
        self.variants = variants
        self.collisions = collisions
        if variants:
            message = (
                "This archive contains several alternative versions "
                f"({', '.join(variants)}). Choose one of them to install."
            )
        else:
            message = (
                "This archive contains different files that would be "
                f"installed to the same place: {', '.join(collisions[:3])}"
            )
        super().__init__(message)


class VariantNotFoundError(ValueError):
    """A remembered variant folder is not in this archive (e.g. renamed)."""


class ConflictError(Exception):
    """Raised when installing a mod would overwrite files owned by another mod."""
    def __init__(self, conflicts: list[tuple[str, str]]):
        self.conflicts = conflicts
        lines = "\n".join(f"  {f} (owned by {o})" for f, o in conflicts)
        super().__init__(f"Conflicting files:\n{lines}")
