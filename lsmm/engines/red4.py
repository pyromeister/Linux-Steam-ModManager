"""RED4 engine support for Cyberpunk 2077.

RED4 mods use several game-root-relative locations (RED4ext, ArchiveXL,
redscript, CET and REDmod), so this engine normalizes archives into one
canonical staged tree and deploys that tree at the game root.
"""

import copy
import filecmp
import json
import logging
import os
import shutil
import stat
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from lsmm.core import installer as installer_core
from lsmm.core import limits, net
from lsmm.core import staging as staging_core

from lsmm.core.config import (
    find_library_for_app,
    get_path_overrides,
)
from lsmm.core.fomod import detect_fomod
from lsmm.core.steam_launch import merge_wine_dll_overrides  # noqa: F401 - re-exported
from lsmm.core.installer import (
    ArchiveVariantsError,
    ConflictError,
    cache_archive,
    extract,
    expand_fomod_files,
    load_manifest,
    record_install,
    remove_from_manifest,
    safe_archive_member_path,
    save_manifest,
    temp_extract_dir,
    VariantNotFoundError,
)
from lsmm.core.staging import (
    get_mod_staging_dir,
    is_staged,
    scan_staged,
)
from lsmm.engines.base import BaseEngine

logger = logging.getLogger(__name__)

RED4EXT_API = "https://api.github.com/repos/{repo}/releases/latest"
USER_AGENT = "linux-mod-manager/1.0"
_CANONICAL_ROOTS = {"archive", "bin", "engine", "mods", "r6", "red4ext", "tools"}
MAX_RELEASE_METADATA = 2 * 1024 * 1024
# Conflict owner for a game file no installed mod claims.
UNMANAGED_OWNER = "<unmanaged>"
MAX_FRAMEWORK_DOWNLOAD = 256 * 1024 * 1024
MAX_FRAMEWORK_MEMBERS = 10_000
MAX_FRAMEWORK_MEMBER_SIZE = 512 * 1024 * 1024
MAX_FRAMEWORK_TOTAL_SIZE = 2 * 1024 * 1024 * 1024


CET_MODS_DIR = Path("bin/x64/plugins/cyber_engine_tweaks/mods")
_CET_MODS_PARTS = tuple(part.casefold() for part in CET_MODS_DIR.parts)


def cet_data_dir(game_slug: str) -> Path:
    """Where the runtime files of removed CET mods are kept (by mod folder).

    Cyber Engine Tweaks writes files into each mod's folder while the game
    runs (db.sqlite3, <mod>.log, settings JSON). They are no part of the
    mod archive, so undeploying the mod's own files left the folder behind,
    and CET then reported the mod as broken ("init.lua missing") at every
    start. The files are moved here instead, and put back when a mod with
    that folder is deployed again, so its settings survive an update.
    """
    return staging_core.STAGING_ROOT.parent / "mod-data" / game_slug / "cet"


def _owned_cet_dirs(files: list[Path]) -> list[Path]:
    """CET mod folders (game relative) for which ``files`` ship init.lua."""
    depth = len(_CET_MODS_PARTS)
    owned = []
    for relative in files:
        parts = relative.parts
        if (
            len(parts) == depth + 2
            and parts[-1].casefold() == "init.lua"
            and tuple(part.casefold() for part in parts[:depth]) == _CET_MODS_PARTS
        ):
            owned.append(Path(*parts[:-1]))
    return owned


def _staged_by_other_mod(game_slug: str, mod_name: str, relative: Path) -> bool:
    """True if a staged mod other than ``mod_name`` ships files under ``relative``."""
    try:
        entries = list(os.scandir(staging_core.get_staging_dir(game_slug)))
    except OSError:
        return False
    for entry in entries:
        # Hidden names are transaction folders of an install or uninstall.
        if entry.name == mod_name or entry.name.startswith("."):
            continue
        if os.path.isdir(os.path.join(entry.path, relative)):
            return True
    return False


def _has_init_lua(folder: Path) -> bool:
    try:
        return any(
            entry.name.casefold() == "init.lua" for entry in os.scandir(folder)
        )
    except OSError:
        return False


def _park_cet_folder(game_slug: str, folder: Path) -> int:
    """Move every file left in a CET mod folder to the data store, drop the folder."""
    store = cet_data_dir(game_slug) / folder.name
    moved = 0
    for item in sorted(folder.rglob("*")):
        if item.is_dir() and not item.is_symlink():
            continue
        target = store / item.relative_to(folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        shutil.move(str(item), str(target))
        moved += 1
    for item in sorted(folder.rglob("*"), reverse=True):
        if item.is_dir() and not item.is_symlink():
            item.rmdir()
    folder.rmdir()
    if moved:
        logger.info("Moved %d CET runtime file(s) of %s to %s", moved, folder.name, store)
    return moved


def _park_cet_runtime_files(game_slug: str, mod_name: str, dest_root: Path) -> None:
    """After an undeploy: clear CET folders the mod owned of runtime leftovers.

    Only a folder the mod ships init.lua for, that no other staged mod ships
    files into, and that has no init.lua left (nothing else provides a CET
    mod there) is cleared.
    """
    files, _ = scan_staged(game_slug, mod_name)
    for relative in _owned_cet_dirs(files):
        folder = dest_root / relative
        if folder.is_symlink() or not folder.is_dir() or _has_init_lua(folder):
            continue
        if _staged_by_other_mod(game_slug, mod_name, relative):
            continue
        try:
            _park_cet_folder(game_slug, folder)
        except OSError:
            logger.warning("Could not clear CET mod folder %s", folder, exc_info=True)


def _restore_cet_runtime_files(game_slug: str, mod_name: str, dest_root: Path) -> None:
    """After a deploy: put back kept runtime files the mod's files do not replace."""
    files, _ = scan_staged(game_slug, mod_name)
    for relative in _owned_cet_dirs(files):
        store = cet_data_dir(game_slug) / relative.name
        if not store.is_dir():
            continue
        folder = dest_root / relative
        kept = 0
        try:
            for item in sorted(store.rglob("*")):
                if item.is_dir() and not item.is_symlink():
                    continue
                target = folder / item.relative_to(store)
                if target.exists() or target.is_symlink():
                    # A file the mod ships now: the deployed one stays so the
                    # mod counts as active; the old copy waits in the store.
                    kept += 1
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(item), str(target))
            if not kept:
                shutil.rmtree(store)
        except OSError:
            logger.warning("Could not restore CET runtime files of %s", folder, exc_info=True)


def deploy_mod(game_slug: str, mod_name: str, dest_root: Path) -> list[Path]:
    """staging.deploy_mod, then put back the CET runtime files kept for the mod."""
    deployed = staging_core.deploy_mod(game_slug, mod_name, dest_root)
    _restore_cet_runtime_files(game_slug, mod_name, dest_root)
    return deployed


def undeploy_mod(game_slug: str, mod_name: str, dest_root: Path) -> None:
    """staging.undeploy_mod, then move CET runtime leftovers out of the game."""
    staging_core.undeploy_mod(game_slug, mod_name, dest_root)
    _park_cet_runtime_files(game_slug, mod_name, dest_root)


def _plainly_deployed(destination: str, staged: str) -> bool:
    """True if ``destination`` is a symlink to, or a hard link of, ``staged``.

    A fast check for the mod list: False only means "not obvious", the
    caller then runs the full check.
    """
    try:
        st = os.lstat(destination)
        if stat.S_ISLNK(st.st_mode):
            return os.readlink(destination) == staged
        if stat.S_ISREG(st.st_mode):
            src = os.stat(staged)
            return st.st_ino == src.st_ino and st.st_dev == src.st_dev
    except OSError:
        pass
    return False


class _ClaimsIndex:
    """Claims on game files by installed mods (see RED4Engine._claims_index).

    ``claims`` maps a game file to the staged mods that ship it,
    ``active_claims`` to those whose deployment is in place right now, and
    ``active_sources`` a deployed staging file to the game file it is
    deployed to. ``unstaged`` holds the files of mods installed without
    staging (RED4ext set up by LSMM), which are matched at query time.
    """

    def __init__(self):
        self.claims: dict[str, set[str]] = {}
        self.active_claims: dict[str, set[str]] = {}
        self.active_sources: dict[str, str] = {}
        self.staged: dict[str, list[tuple[str, str]]] = {}
        self.unstaged: list[tuple[str, str]] = []

    def claims_without(self, mod_name: str):
        """Lookup functions for the claims of every mod except ``mod_name``."""
        claims: dict[str, set[str]] = {}
        active: dict[str, set[str]] = {}
        for owner, filename_key in self.unstaged:
            if owner == mod_name:
                continue
            key = self.active_sources.get(filename_key, filename_key)
            claims.setdefault(key, set()).add(owner)
            if key == filename_key:
                active.setdefault(key, set()).add(owner)
        own = {mod_name}

        def foreign(key: str) -> set[str]:
            return (self.claims.get(key, set()) - own) | claims.get(key, set())

        def active_foreign(key: str) -> set[str]:
            return (self.active_claims.get(key, set()) - own) | active.get(key, set())

        return foreign, active_foreign

    def is_active(self, mod_name: str) -> bool:
        """True when every staged file of ``mod_name`` is deployed (_is_mod_active)."""
        records = self.staged.get(mod_name)
        return bool(records) and all(
            mod_name in self.active_claims.get(key, ()) for key, _ in records
        )

    def mark_deployed(self, mod_name: str) -> None:
        for key, source in self.staged.get(mod_name, ()):
            self.active_claims.setdefault(key, set()).add(mod_name)
            self.active_sources[source] = key

    def mark_undeployed(self, mod_name: str) -> None:
        for key, source in self.staged.get(mod_name, ()):
            owners = self.active_claims.get(key)
            if owners:
                owners.discard(mod_name)
            self.active_sources.pop(source, None)


class RED4Engine(BaseEngine):
    has_load_order = False
    has_script_extender = False
    has_activation_toggle = True
    has_framework_setup = True
    supports_staging = True
    framework_name = "RED4ext"
    wine_dll_overrides = ("version", "winmm")

    @property
    def game_slug(self) -> str:
        return self.profile.get("slug", "cyberpunk_2077")

    def __init__(self, profile: dict):
        super().__init__(profile)
        app_id = str(profile["steam_app_id"])
        steam_lib = find_library_for_app(app_id) or (Path.home() / ".local/share/Steam")
        self.game_root = steam_lib / "steamapps/common" / profile["install_subdir"]
        override = get_path_overrides(app_id)
        if override.get("game_root"):
            self.game_root = Path(override["game_root"])
        self.paths = self

    @property
    def framework_config(self) -> dict:
        return self.profile.get("red4ext", {})

    def verify(self) -> list[str]:
        warnings = []
        if not self.game_root.exists():
            warnings.append(f"Game not found: {self.game_root}")
        if not self.is_framework_installed():
            warnings.append("RED4ext is not installed")
        return warnings

    def _core_dll_candidates(self) -> tuple[Path, ...]:
        return (
            self.game_root / "red4ext/RED4ext.dll",
            self.game_root / "red4ext/red4ext.dll",
        )

    def framework_check_path(self) -> Path:
        """RED4ext lives in the lowercase ``red4ext`` folder; show its core DLL."""
        candidates = self._core_dll_candidates()
        return next((path for path in candidates if path.is_file()), candidates[0])

    def is_framework_installed(self) -> bool:
        cores = self._core_dll_candidates()
        proxies = (
            self.game_root / "bin/x64/version.dll",
            self.game_root / "bin/x64/winmm.dll",
        )
        return any(core.is_file() for core in cores) and any(
            proxy.is_file() for proxy in proxies
        )

    def setup_launch(self) -> str:
        """Automatically merge RED4ext's version/winmm overrides into Steam."""
        if not self.is_framework_installed():
            raise RuntimeError("RED4ext is not installed — install it first")
        return self.apply_wine_dll_overrides().options[0]

    @staticmethod
    def _read_limited(response, limit: int, label: str) -> bytes:
        """Read an HTTP body without trusting Content-Length."""
        data = response.read(limit + 1)
        if len(data) > limit:
            raise RuntimeError(f"{label} exceeds download limit of {limit} bytes")
        return data

    @staticmethod
    def _extract_framework_zip(archive: zipfile.ZipFile, destination: Path) -> None:
        """Validate and stream a RED4ext zip within explicit resource limits."""
        members = archive.infolist()
        if len(members) > MAX_FRAMEWORK_MEMBERS:
            raise ValueError(f"archive has too many members ({len(members)})")
        total = 0
        for member in members:
            safe_archive_member_path(destination, member.filename)
            if stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError(f"archive member is a symlink: {member.filename!r}")
            if member.file_size > MAX_FRAMEWORK_MEMBER_SIZE:
                raise ValueError(f"archive member exceeds size limit: {member.filename!r}")
            total += member.file_size
            if total > MAX_FRAMEWORK_TOTAL_SIZE:
                raise ValueError("archive total uncompressed size exceeds limit")

        actual_total = 0
        for member in members:
            target = safe_archive_member_path(destination, member.filename)
            if member.is_dir() or member.filename.endswith("\\"):
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            member_total = 0
            with archive.open(member) as source, target.open("wb") as output:
                while True:
                    chunk = source.read(65536)
                    if not chunk:
                        break
                    member_total += len(chunk)
                    actual_total += len(chunk)
                    if member_total > MAX_FRAMEWORK_MEMBER_SIZE:
                        raise ValueError(
                            f"archive member exceeds size limit: {member.filename!r}"
                        )
                    if actual_total > MAX_FRAMEWORK_TOTAL_SIZE:
                        raise ValueError("archive total uncompressed size exceeds limit")
                    output.write(chunk)

    def setup_framework(self, on_progress=None) -> str:
        """Download and safely install the latest RED4ext GitHub release."""
        repo = self.framework_config.get("github_repo", "WopsS/RED4ext")
        request = urllib.request.Request(
            RED4EXT_API.format(repo=repo),
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        )
        try:
            with net.urlopen(request, timeout=15) as response:
                release = json.loads(self._read_limited(
                    response, MAX_RELEASE_METADATA, "RED4ext release metadata"
                ))
        except (OSError, ValueError, urllib.error.HTTPError) as error:
            raise RuntimeError(f"Could not query RED4ext releases: {error}") from error
        version = release.get("tag_name", "unknown")
        asset = next(
            (item for item in release.get("assets", [])
             if item.get("name", "").lower().endswith(".zip")
             and "red4ext" in item.get("name", "").lower()),
            None,
        )
        if asset is None:
            raise RuntimeError(f"No RED4ext zip asset found in release {version}")

        temp_file = tempfile.NamedTemporaryFile(prefix="lsmm_red4ext_", suffix=".zip", delete=False)
        temp_zip = Path(temp_file.name)
        temp_file.close()
        installed = []
        previous_files = {}
        touched = []
        old_manifest = load_manifest(self.game_slug)
        old_entry = old_manifest.get(self.framework_name, {})
        old_owned = {
            str(Path(filename).resolve(strict=False)): Path(filename)
            for filename in old_entry.get("files", [])
        }
        backups = dict(old_entry.get("backups", {}))
        new_backup_files = []
        retired_backup_files = []
        complete = False
        try:
            download = urllib.request.Request(
                asset["browser_download_url"], headers={"User-Agent": USER_AGENT}
            )
            with net.urlopen(download, timeout=120) as response:
                total = int(response.headers.get("Content-Length", 0))
                if total > MAX_FRAMEWORK_DOWNLOAD:
                    raise RuntimeError(
                        f"RED4ext download is too large ({total} bytes; "
                        f"limit {MAX_FRAMEWORK_DOWNLOAD})"
                    )
                downloaded = 0
                with temp_zip.open("wb") as output:
                    while True:
                        chunk = response.read(65536)
                        if not chunk:
                            break
                        downloaded += len(chunk)
                        if downloaded > MAX_FRAMEWORK_DOWNLOAD:
                            raise RuntimeError(
                                "RED4ext download exceeds download limit of "
                                f"{MAX_FRAMEWORK_DOWNLOAD} bytes"
                            )
                        output.write(chunk)
                        if on_progress:
                            on_progress(downloaded, total)
            with temp_extract_dir() as extracted:
                try:
                    with zipfile.ZipFile(temp_zip) as archive:
                        self._extract_framework_zip(archive, extracted)
                except (ValueError, zipfile.BadZipFile) as error:
                    raise RuntimeError(f"RED4ext archive is unsafe or invalid: {error}") from error
                source = self._unwrap(extracted)
                self.game_root.mkdir(parents=True, exist_ok=True)
                source_files = [item for item in source.rglob("*") if item.is_file()]
                destinations = []
                for src in source_files:
                    relative = src.relative_to(source)
                    destination = self._safe_destination(relative)
                    if destination.is_symlink() or (
                        destination.exists() and not destination.is_file()
                    ):
                        raise RuntimeError(
                            f"Unsafe framework destination symlink or non-file: {destination}"
                        )
                    destinations.append((src, relative, destination))
                backup_base = (
                    installer_core.BACKUPS_DIR
                    / self.profile.get("slug", "cyberpunk_2077")
                    / self.framework_name
                )
                new_owned = {
                    str(destination.resolve(strict=False))
                    for _, _, destination in destinations
                }
                for src, relative, destination in destinations:
                    if destination not in previous_files:
                        previous_files[destination] = None
                        touched.append(destination)
                    if destination.is_file():
                        previous_files[destination] = (
                            destination.read_bytes(), destination.stat().st_mode
                        )
                        destination_key = str(destination.resolve())
                        if destination_key not in old_owned and destination_key not in backups:
                            backup = backup_base / relative
                            backup.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(destination, backup)
                            backups[destination_key] = str(backup)
                            new_backup_files.append(backup)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, destination)
                    installed.append(destination)

                for destination_key, old_destination in old_owned.items():
                    if destination_key in new_owned:
                        continue
                    try:
                        relative = self._game_relative(old_destination)
                    except ValueError:
                        # A broken old entry (e.g. paths rewritten into staging):
                        # never touch files outside the game folder, just drop them.
                        logger.warning("Ignoring old RED4ext file outside the game folder: %s",
                                       old_destination)
                        continue
                    destination = self._safe_destination(relative)
                    if destination.is_symlink() or (
                        destination.exists() and not destination.is_file()
                    ):
                        raise RuntimeError(
                            f"Unsafe old framework destination symlink or non-file: {destination}"
                        )
                    if destination not in previous_files:
                        previous_files[destination] = None
                        touched.append(destination)
                    if destination.is_file():
                        previous_files[destination] = (
                            destination.read_bytes(), destination.stat().st_mode
                        )
                        destination.unlink()
                    backup_name = backups.pop(destination_key, None)
                    if backup_name:
                        backup = Path(backup_name)
                        if not backup.is_file():
                            raise RuntimeError(f"Missing framework backup: {backup}")
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(backup, destination)
                        retired_backup_files.append(backup)
            record_install(
                self.framework_name, temp_zip, installed,
                game_slug=self.game_slug, backups=backups,
                nexus_meta={"source": "github", "version": version},
            )
            self.setup_launch()
            complete = True
            return version
        except RuntimeError:
            raise
        except Exception as error:
            raise RuntimeError(f"RED4ext installation failed: {error}") from error
        finally:
            if not complete:
                for destination in reversed(touched):
                    destination.unlink(missing_ok=True)
                    previous = previous_files.get(destination)
                    if previous is not None:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(previous[0])
                        destination.chmod(previous[1])
                    else:
                        self._remove_empty_parents(destination.parent)
                save_manifest(old_manifest, self.game_slug)
                for backup in new_backup_files:
                    backup.unlink(missing_ok=True)
            else:
                for backup in retired_backup_files:
                    try:
                        backup.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not remove retired framework backup: %s", backup)
            temp_zip.unlink(missing_ok=True)

    def _remove_empty_parents(self, parent: Path) -> None:
        """Remove empty installation directories without crossing the game root."""
        try:
            while parent != self.game_root and parent.is_relative_to(self.game_root):
                if not parent.exists() or any(parent.iterdir()):
                    break
                parent.rmdir()
                parent = parent.parent
        except OSError:
            pass

    @staticmethod
    def _unwrap(root: Path) -> Path:
        current = root
        while True:
            children = list(current.iterdir())
            if len(children) != 1 or not children[0].is_dir():
                return current
            child = children[0]
            if child.name.lower() in _CANONICAL_ROOTS:
                # A release wrapper named RED4ext can contain canonical roots.
                names = {item.name.lower() for item in child.iterdir()}
                return child if names & _CANONICAL_ROOTS else current
            current = child

    @staticmethod
    def _validate_mod_name(name: str) -> str:
        if (
            not name
            or name in {".", ".."}
            or name.casefold() == "red4ext"
            or Path(name).is_absolute()
            or "/" in name
            or "\\" in name
        ):
            raise ValueError(f"Invalid mod name: {name!r}")
        return name

    def _game_relative(self, path: Path) -> Path:
        """Path relative to the game root, also when the manifest stored the resolved path.

        Manifest paths are resolved, so a symlink in the Steam library path
        (e.g. ~/.steam/steam -> ~/.local/share/Steam) makes them differ
        lexically from ``game_root``. Raises ValueError outside the game root.
        """
        try:
            return path.absolute().relative_to(self.game_root.absolute())
        except ValueError:
            return path.resolve(strict=False).relative_to(self.game_root.resolve(strict=False))

    def _safe_destination(self, relative: Path, checked: dict | None = None) -> Path:
        """Return a lexical game destination only when symlinks cannot escape it.

        ``checked`` caches the verdict per parent folder while one batch of
        files (a mod) is checked, so siblings don't repeat the walk.
        """
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Unsafe destination outside game root: {relative}")
        lexical = self.game_root / relative
        parent = relative.parent
        if checked is not None and parent in checked:
            error = checked[parent]
            if error is not None:
                raise ValueError(error)
            return lexical
        try:
            root = self.game_root.resolve(strict=False)
            current = self.game_root
            for part in relative.parts[:-1]:
                current = current / part
                if current.is_symlink():
                    raise ValueError(f"Unsafe symlink in game destination: {current}")
            resolved_parent = lexical.parent.resolve(strict=False)
            if not resolved_parent.is_relative_to(root):
                raise ValueError(f"Unsafe destination outside game root: {lexical}")
        except ValueError as error:
            if checked is not None:
                checked[parent] = str(error)
            raise
        if checked is not None:
            checked[parent] = None
        return lexical

    def _is_own_deployment(
        self, game_slug: str, mod_name: str, relative: Path,
        staging_dir: Path | None = None,
    ) -> bool:
        """True if the game file ``relative`` is this mod's deployed file.

        ``staging_dir`` may pass the mod's already resolved staging folder,
        which saves two resolve() calls per file for the usual symlink.
        """
        destination = self.game_root / relative
        if staging_dir is None:
            staging_dir = get_mod_staging_dir(game_slug, mod_name).resolve(strict=False)
        if destination.is_symlink():
            try:
                # deploy_mod links to the resolved staged file: when the link
                # text is exactly that, both sides resolve to the same path.
                if os.readlink(destination) == str(staging_dir / relative):
                    return True
            except OSError:
                return False
            expected = (staging_dir / relative).resolve(strict=False)
            try:
                return destination.resolve(strict=False) == expected
            except OSError:
                return False
        expected = (staging_dir / relative).resolve(strict=False)
        if destination.is_file() and expected.is_file():
            import filecmp
            try:
                # deploy_mod hard-links: the same inode needs no byte compare.
                return os.path.samefile(destination, expected) or filecmp.cmp(
                    destination, expected, shallow=False
                )
            except OSError:
                return False
        return False

    @staticmethod
    def _require_contained(base: Path, path: Path, label: str) -> Path:
        """Reject paths whose lexical or resolved location escapes ``base``."""
        base_absolute = base.absolute()
        path_absolute = path.absolute()
        if not path_absolute.is_relative_to(base_absolute):
            raise ValueError(f"Unsafe {label} outside {base}: {path}")
        base_resolved = base.resolve(strict=False)
        if not path.resolve(strict=False).is_relative_to(base_resolved):
            raise ValueError(f"Unsafe {label} through symlink outside {base}: {path}")
        return path

    def _validate_manifest_owner(self, owner: str) -> None:
        if owner == self.framework_name:
            return
        try:
            self._validate_mod_name(owner)
        except (TypeError, ValueError) as error:
            raise ValueError(f"Invalid manifest owner name: {owner!r}") from error

    def _validated_backup(self, backup_name: str) -> Path:
        backup = Path(backup_name)
        self._require_contained(installer_core.BACKUPS_DIR, backup, "backup path")
        if not backup.is_file():
            raise RuntimeError(f"Missing backup: {backup}")
        return backup

    @staticmethod
    def _atomic_restore_backup(backup: Path, destination: Path) -> None:
        """Copy a backup beside its destination, then atomically publish it."""
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=f".{destination.name}.restore-",
                dir=destination.parent,
                delete=False,
            ) as temporary_file:
                temporary = Path(temporary_file.name)
            shutil.copy2(backup, temporary)
            temporary.replace(destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _claims_index(self, manifest: dict | None = None) -> "_ClaimsIndex":
        """Who claims which game file, built once from the manifest.

        Walking every staged mod and checking every deployed file is the
        expensive part of a conflict check. A batch (enable all, load a
        profile) builds this index once and keeps it current with
        ``mark_deployed`` / ``mark_undeployed`` instead of rebuilding it for
        each mod.
        """
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        if manifest is None:
            manifest = load_manifest(self.game_slug)
        index = _ClaimsIndex()
        game_root = str(self.game_root.absolute())
        for owner, entry in manifest.items():
            if entry.get("game") != game_slug or not entry.get("staged"):
                continue
            files, has_links = scan_staged(game_slug, owner)
            if not files:
                continue
            self._validate_manifest_owner(owner)
            source_root = get_mod_staging_dir(game_slug, owner)
            source_base = str(source_root.absolute())
            resolved_root = source_root.resolve(strict=False)
            records = []
            for relative in files:
                if has_links:
                    # Only a symlink inside the staged tree can lead out of it.
                    self._require_contained(
                        source_root, source_root / relative, "staged owner source"
                    )
                key = os.path.join(game_root, str(relative))
                records.append((key, os.path.join(source_base, str(relative))))
                index.claims.setdefault(key, set()).add(owner)
            index.staged[owner] = records
            for relative, (key, source) in zip(files, records):
                if self._is_own_deployment(game_slug, owner, relative, resolved_root):
                    index.active_claims.setdefault(key, set()).add(owner)
                    index.active_sources[source] = key
        for owner, entry in manifest.items():
            if entry.get("game") != game_slug or entry.get("staged"):
                continue
            filenames = entry.get("files", [])
            if filenames:
                self._validate_manifest_owner(owner)
            for filename in filenames:
                index.unstaged.append((owner, str(Path(filename).absolute())))
        return index

    def _deployment_conflicts(
        self, staging_dir: Path, mod_name: str, index: "_ClaimsIndex | None" = None,
    ) -> list[tuple[str, str]]:
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        if index is None:
            index = self._claims_index()
        claims, active_claims = index.claims_without(mod_name)
        own_staging = get_mod_staging_dir(game_slug, mod_name).resolve(strict=False)
        checked: dict = {}
        conflicts = []
        for source in staging_dir.rglob("*"):
            if not source.is_file():
                continue
            relative = source.relative_to(staging_dir)
            destination = self._safe_destination(relative, checked)
            key = str(destination.absolute())
            foreign = claims(key)
            active_foreign = active_claims(key)
            occupied = destination.exists() or destination.is_symlink()
            own_active = occupied and self._is_own_deployment(
                game_slug, mod_name, relative, own_staging
            )
            if own_active and foreign:
                owner = (
                    "<ambiguous: own deployment also claimed by "
                    f"{', '.join(sorted(foreign))}>"
                )
            elif occupied and active_foreign:
                if len(foreign) > 1:
                    owner = f"<ambiguous: multiple owners {', '.join(sorted(foreign))}>"
                else:
                    owner = next(iter(active_foreign))
            elif occupied:
                if own_active and not foreign:
                    continue
                if foreign:
                    # A disabled mod still claims this path: the file on disk
                    # is foreign, but a backup would not settle who owns it.
                    owner = (
                        "<unmanaged file over disabled "
                        f"{', '.join(sorted(foreign))}>"
                    )
                else:
                    owner = UNMANAGED_OWNER
            elif len(foreign) > 1:
                owner = f"<ambiguous: multiple owners {', '.join(sorted(foreign))}>"
            elif foreign:
                owner = next(iter(foreign))
            else:
                continue
            conflicts.append((str(relative), owner))
        return conflicts

    def _recompile_after_rollback(self, original: Exception) -> None:
        try:
            self.compile_redmods()
        except Exception as rollback_error:
            raise RuntimeError(
                f"{original}; rollback recompilation failed: {rollback_error}"
            ) from original

    @staticmethod
    def _select_fomod_files(
        extracted: Path, fomod_files: list[tuple[str, str]], selected: Path
    ) -> None:
        """Copy the files a FOMOD installer picked into ``selected``."""
        extracted_root = extracted.resolve()
        selected_root = selected.resolve()
        for src_rel, dst_rel in expand_fomod_files(extracted, fomod_files):
            src = (extracted / src_rel).resolve()
            if not src.is_relative_to(extracted_root):
                raise ValueError(f"FOMOD path traversal blocked (src): {src_rel!r}")
            dst = (selected / dst_rel).resolve()
            if not dst.is_relative_to(selected_root) or dst == selected_root:
                raise ValueError(f"FOMOD path traversal blocked (dst): {dst_rel!r}")
            if not src.is_file():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    def _route_archive(
        self, extracted: Path, staging_dir: Path, mod_name: str,
        variant: str | None = None,
    ) -> bool:
        source = self._unwrap(extracted)
        if variant is not None:
            chosen = source / variant
            if (
                Path(variant).name != variant or variant in {"", ".", ".."}
                or not chosen.is_dir() or chosen.is_symlink()
            ):
                raise VariantNotFoundError(f"Variant not found in archive: {variant!r}")
            source = self._unwrap(chosen)
        files = sorted(item for item in source.rglob("*") if item.is_file())
        redmod = (source / "info.json").is_file() or any(
            item.name.lower() == "info.json"
            and item.relative_to(source).parts[0].lower() == "mods"
            for item in files
        )
        flat_redmod = (source / "info.json").is_file()
        flat_cet = any(
            item.name.lower() == "init.lua"
            and item.relative_to(source).parts[0].lower() not in _CANONICAL_ROOTS
            for item in files
        )
        routed: dict[str, Path] = {}
        collisions: dict[str, list[Path]] = {}
        plan = []
        for src in files:
            relative = src.relative_to(source)
            first = relative.parts[0].lower()
            if flat_redmod:
                destination = Path("mods") / mod_name / relative
            elif first in _CANONICAL_ROOTS:
                destination = relative
            elif src.name.lower().endswith((".archive", ".xl")):
                destination = Path("archive/pc/mod") / src.name
            elif src.suffix.lower() == ".reds":
                destination = Path("r6/scripts") / src.name
            elif flat_cet or src.suffix.lower() == ".lua":
                destination = Path("bin/x64/plugins/cyber_engine_tweaks/mods") / mod_name / relative
            else:
                destination = relative
            destination_key = str(destination).casefold()
            first_src = routed.get(destination_key)
            if first_src is not None:
                # The same file shipped twice (e.g. in a loose and a
                # structured copy) is harmless; anything else is a choice.
                if not filecmp.cmp(first_src, src, shallow=False):
                    collisions.setdefault(str(destination), [first_src]).append(src)
                continue
            routed[destination_key] = src
            plan.append((src, destination))
        if collisions:
            raise self._variants_error(source, collisions)
        for src, destination in plan:
            target = staging_dir / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        return redmod

    @staticmethod
    def _variants_error(source: Path, collisions: dict[str, list[Path]]) -> ArchiveVariantsError:
        """Explain colliding files; name the variant folders when there are any."""
        folders = set()
        clean = True
        for sources in collisions.values():
            tops = [src.relative_to(source).parts for src in sources]
            heads = {parts[0] for parts in tops if len(parts) > 1}
            if len(heads) != len(tops):
                clean = False  # same folder, or a loose file in the root
            folders.update(heads)
        variants = sorted(folders, key=str.casefold) if clean else []
        return ArchiveVariantsError(variants, sorted(collisions))

    def _is_mod_active(self, game_slug: str, mod_name: str) -> bool:
        files, has_links = scan_staged(game_slug, mod_name)
        if not files:
            return False
        staging_dir = get_mod_staging_dir(game_slug, mod_name).resolve(strict=False)
        if has_links:
            return all(
                self._is_own_deployment(game_slug, mod_name, relative, staging_dir)
                for relative in files
            )
        # Without symlinks in the staged tree, staging_dir / relative is the
        # resolved staged file: one lstat (and a readlink or stat) per file
        # decides the usual case; anything else takes the full check.
        game, stage = str(self.game_root), str(staging_dir)
        for relative in files:
            rel = str(relative)
            if not _plainly_deployed(os.path.join(game, rel), os.path.join(stage, rel)) and \
                    not self._is_own_deployment(game_slug, mod_name, relative, staging_dir):
                return False
        return True

    def install(
        self,
        archive_path: Path,
        mod_name: str | None = None,
        force: bool = False,
        nexus_meta: dict | None = None,
        fomod_files: list[tuple[str, str]] | None = None,
        staging: bool = False,
        variant: str | None = None,
    ) -> None:
        """Normalize and transactionally stage a RED4 mod's canonical tree.

        ``fomod_files`` limits the install to the files a FOMOD installer
        picked; ``variant`` picks one folder of an archive that ships
        alternatives (see ArchiveVariantsError).
        """
        del staging  # RED4 always stages its mixed root-relative tree.
        name = self._validate_mod_name(
            archive_path.stem if mod_name is None else mod_name
        )
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        staging_dir = get_mod_staging_dir(game_slug, name)
        staging_root = get_mod_staging_dir(game_slug, "__staging_root_probe__").parent
        if staging_dir.parent != staging_root or staging_dir == staging_root:
            raise ValueError(f"Invalid mod name for staging: {name!r}")
        staging_root.mkdir(parents=True, exist_ok=True)
        candidate = Path(tempfile.mkdtemp(prefix=f".{name}.new-", dir=staging_root))
        backup_dir = None
        old_manifest = load_manifest(self.game_slug)
        old_entry = old_manifest.get(name, {})
        old_active = self._is_mod_active(game_slug, name)
        old_moved = False
        swapped = False
        redmod = False
        transaction_dir = None
        quarantined_destinations = []
        quarantined_sources = []
        winner_backups = dict(old_entry.get("backups", {}))
        retired_backups = []
        restored_dropped = []
        unmanaged_backup_dir = None
        unmanaged_quarantine = None
        transaction_finished = False
        try:
            with temp_extract_dir() as extracted:
                extract(archive_path, extracted)
                if fomod_files is not None:
                    with temp_extract_dir() as selected:
                        self._select_fomod_files(extracted, fomod_files, selected)
                        redmod = self._route_archive(selected, candidate, name, variant)
                else:
                    redmod = self._route_archive(extracted, candidate, name, variant)
            candidate_keys = {
                str((self.game_root / source.relative_to(candidate)).absolute())
                for source in candidate.rglob("*") if source.is_file()
            }
            for destination_key in list(winner_backups):
                backup = self._validated_backup(winner_backups[destination_key])
                destination = Path(destination_key)
                try:
                    relative = self._game_relative(destination)
                except ValueError as error:
                    raise ValueError(
                        f"Unsafe backup destination outside game root: {destination}"
                    ) from error
                destination = self._safe_destination(relative)
                if str(destination.absolute()) in candidate_keys:
                    continue
                if (destination.exists() or destination.is_symlink()) and not (
                    old_active and self._is_own_deployment(game_slug, name, relative)
                ):
                    raise ConflictError([(str(relative), "<unmanaged occupied backup destination>")])
                retired_backups.append((destination, backup))
                winner_backups.pop(destination_key)
            conflicts = self._deployment_conflicts(candidate, name)
            # With force, plain unmanaged files (left by a manual install or
            # another tool) are backed up and replaced; uninstall restores
            # them. Ambiguous ownership still blocks.
            unmanaged = [
                relative for relative, owner in conflicts if owner == UNMANAGED_OWNER
            ]
            conflicts = [
                (relative, owner) for relative, owner in conflicts
                if owner != UNMANAGED_OWNER
            ]
            if (conflicts or unmanaged) and (
                not force or any(owner.startswith("<") for _, owner in conflicts)
            ):
                raise ConflictError(
                    conflicts + [(relative, UNMANAGED_OWNER) for relative in unmanaged]
                )
            for relative_name in unmanaged:
                destination = self._safe_destination(Path(relative_name))
                if not destination.is_file():
                    raise ConflictError([(relative_name, "<unmanaged non-file>")])
            archive_cache = cache_archive(archive_path, game_slug)

            if unmanaged:
                backup_root = installer_core.BACKUPS_DIR / game_slug / name
                backup_root.mkdir(parents=True, exist_ok=True)
                unmanaged_backup_dir = Path(tempfile.mkdtemp(
                    prefix="unmanaged-", dir=backup_root
                ))
                unmanaged_quarantine = Path(tempfile.mkdtemp(
                    prefix=f".{name}.unmanaged-", dir=staging_root
                ))
                for relative_name in unmanaged:
                    relative = Path(relative_name)
                    destination = self._safe_destination(relative)
                    backup = unmanaged_backup_dir / relative
                    saved_destination = unmanaged_quarantine / relative
                    self._require_contained(unmanaged_backup_dir, backup, "backup path")
                    self._require_contained(
                        unmanaged_quarantine, saved_destination, "quarantine destination"
                    )
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(destination, backup)
                    saved_destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.rename(saved_destination)
                    quarantined_destinations.append((destination, saved_destination))
                    # An older original already saved for this path stays the one
                    # uninstall restores.
                    winner_backups.setdefault(str(destination.absolute()), str(backup))
                logger.info(
                    "Backed up %d unmanaged file(s) replaced by %s to %s",
                    len(unmanaged), name, unmanaged_backup_dir,
                )

            # Quarantine both sides of each ownership transfer. Moving the old
            # destination preserves symlinks byte-for-byte for rollback. Moving
            # staged sources prevents a later old-owner uninstall from deleting
            # an identical copy-fallback deployment belonging to the winner.
            if conflicts:
                transaction_dir = Path(tempfile.mkdtemp(
                    prefix=f".{name}.takeover-", dir=staging_root
                ))
                updated_manifest = copy.deepcopy(old_manifest)
                for relative_name, owner in conflicts:
                    relative = Path(relative_name)
                    destination = self._safe_destination(relative)
                    destination_key = str(destination.absolute())
                    owner_entry = updated_manifest[owner]
                    backup_name = owner_entry.get("backups", {}).get(destination_key)
                    if backup_name:
                        self._validated_backup(backup_name)
                    saved_destination = transaction_dir / "destinations" / relative
                    self._require_contained(
                        transaction_dir, saved_destination, "quarantine destination"
                    )
                    if destination.exists() or destination.is_symlink():
                        saved_destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.rename(saved_destination)
                        quarantined_destinations.append((destination, saved_destination))

                    owner_source = get_mod_staging_dir(game_slug, owner) / relative
                    owner_entry["files"] = [
                        filename for filename in owner_entry.get("files", [])
                        if str(Path(filename).absolute()) not in {
                            destination_key, str(owner_source.absolute())
                        }
                    ]
                    backup_name = owner_entry.get("backups", {}).pop(
                        destination_key, None
                    )
                    if backup_name:
                        winner_backups[destination_key] = backup_name
                    if owner_entry.get("staged"):
                        self._require_contained(
                            get_mod_staging_dir(game_slug, owner), owner_source,
                            "staged owner source",
                        )
                        if owner_source.is_file():
                            saved_source = transaction_dir / "sources" / owner / relative
                            self._require_contained(
                                transaction_dir, saved_source, "quarantine source"
                            )
                            saved_source.parent.mkdir(parents=True, exist_ok=True)
                            owner_source.rename(saved_source)
                            quarantined_sources.append((owner_source, saved_source))
                save_manifest(updated_manifest, self.game_slug)

            if staging_dir.exists():
                undeploy_mod(game_slug, name, self.game_root)
                for destination, backup in retired_backups:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    restored_dropped.append(destination)
                    self._atomic_restore_backup(backup, destination)
                backup_dir = Path(tempfile.mkdtemp(
                    prefix=f".{name}.old-", dir=staging_dir.parent
                ))
                backup_dir.rmdir()
                staging_dir.rename(backup_dir)
                old_moved = True
            candidate.rename(staging_dir)
            swapped = True

            installed = deploy_mod(game_slug, name, self.game_root)
            record_install(
                name, archive_path, installed, game_slug=game_slug,
                archive_cache=archive_cache, backups=winner_backups,
                nexus_meta=nexus_meta, staged=True, staging_path=staging_dir,
            )
            if redmod or variant:
                manifest = load_manifest(self.game_slug)
                if redmod:
                    manifest[name]["redmod"] = True
                if variant:
                    manifest[name]["variant"] = variant  # reused on update
                save_manifest(manifest, self.game_slug)
            if redmod or old_entry.get("redmod"):
                self.compile_redmods()
            transaction_finished = True
        except Exception as error:
            rollback_errors = []

            def rollback_step(action):
                try:
                    action()
                except Exception as rollback_error:  # retain every recovery artifact
                    rollback_errors.append(rollback_error)

            for destination in reversed(restored_dropped):
                rollback_step(lambda destination=destination: destination.unlink(missing_ok=True))
            if swapped:
                rollback_step(lambda: undeploy_mod(game_slug, name, self.game_root))
                rollback_step(lambda: shutil.rmtree(staging_dir))
                if backup_dir and backup_dir.exists():
                    rollback_step(lambda: backup_dir.rename(staging_dir))
                    if old_active:
                        rollback_step(lambda: deploy_mod(game_slug, name, self.game_root))
            elif not swapped:
                if old_moved and backup_dir and backup_dir.exists():
                    rollback_step(lambda: backup_dir.rename(staging_dir))
                if old_active and staging_dir.exists():
                    rollback_step(lambda: deploy_mod(game_slug, name, self.game_root))
            if transaction_dir or unmanaged_quarantine:
                for source, saved_source in reversed(quarantined_sources):
                    rollback_step(lambda source=source, saved_source=saved_source: (
                        source.parent.mkdir(parents=True, exist_ok=True),
                        saved_source.rename(source),
                    ))
                for destination, saved_destination in reversed(quarantined_destinations):
                    def restore_destination(
                        destination=destination, saved_destination=saved_destination,
                    ):
                        if destination.exists() or destination.is_symlink():
                            destination.unlink()
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        saved_destination.rename(destination)
                    rollback_step(restore_destination)
            rollback_step(lambda: save_manifest(old_manifest, self.game_slug))
            if swapped and (redmod or old_entry.get("redmod")):
                rollback_step(self.compile_redmods)
            if unmanaged_backup_dir and not rollback_errors:
                rollback_step(lambda: shutil.rmtree(unmanaged_backup_dir))
            if rollback_errors:
                recovery = (
                    transaction_dir or unmanaged_quarantine or backup_dir or staging_dir
                )
                detail = "; ".join(str(item) for item in rollback_errors)
                raise RuntimeError(
                    f"{error}; rollback failed: {detail}; recovery data retained at {recovery}"
                ) from error
            transaction_finished = True
            raise
        finally:
            shutil.rmtree(candidate, ignore_errors=True)
            if transaction_dir and transaction_finished:
                shutil.rmtree(transaction_dir, ignore_errors=True)
            if unmanaged_quarantine and transaction_finished:
                shutil.rmtree(unmanaged_quarantine, ignore_errors=True)
        if backup_dir:
            shutil.rmtree(backup_dir, ignore_errors=True)
        for _, backup in retired_backups:
            try:
                backup.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove retired mod backup: %s", backup)
        logger.info("✓ Installed: %s", name)

    def list_mods(self) -> list[dict]:
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        result = []
        for name, entry in load_manifest(self.game_slug).items():
            if entry.get("game") != game_slug or name == self.framework_name:
                continue
            active = self._is_mod_active(game_slug, name)
            kind = "framework" if self._is_framework_copy(name, game_slug) else "mod"
            result.append({
                "name": name, "active": active, "plugins": [], "kind": kind,
                "nexus": entry.get("nexus"),
            })
        return result

    def _is_framework_copy(self, name: str, game_slug: str | None = None) -> bool:
        """True for RED4ext itself and for a mod that ships RED4ext's own DLL.

        A RED4ext archive downloaded from Nexus is installed as an ordinary
        mod; its files clash with the RED4ext LSMM set up, so bulk toggling
        leaves it alone.
        """
        if name == self.framework_name:
            return True
        staging = get_mod_staging_dir(game_slug or self.profile.get("slug", "cyberpunk_2077"), name)
        try:
            for folder in staging.iterdir():
                if folder.is_dir() and folder.name.casefold() == "red4ext":
                    return any(
                        item.name.casefold() == "red4ext.dll" and item.is_file()
                        for item in folder.iterdir()
                    )
        except OSError:
            return False
        return False

    @staticmethod
    def _is_emptied(entry: dict, game_slug: str, mod_name: str) -> bool:
        """True when a forced install of another mod took all files of this one."""
        return bool(entry.get("staged")) and not scan_staged(game_slug, mod_name)[0]

    def _restore_emptied_mod(self, mod_name: str, entry: dict) -> None:
        """Install an emptied mod again from its cached archive.

        Raises ConflictError while the mod that took the files is installed.
        """
        archive = next(
            (Path(p) for p in (entry.get("archive_cache"), entry.get("archive"))
             if p and Path(p).is_file()), None,
        )
        # The options once picked in a FOMOD installer are not stored.
        if archive is None or detect_fomod(archive) is not None:
            raise ValueError(
                f"{mod_name} has no files left, another mod replaced them. "
                "Uninstall it and install it again."
            )
        logger.info("Restoring %s from %s", mod_name, archive)
        self.install(
            archive, mod_name=mod_name, nexus_meta=entry.get("nexus"),
            variant=entry.get("variant"),
        )

    def enable_mod(self, mod_name: str) -> None:
        entry = load_manifest(self.game_slug).get(mod_name)
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        if entry and self._is_emptied(entry, game_slug, mod_name):
            self._restore_emptied_mod(mod_name, entry)
            return
        if not entry or not is_staged(game_slug, mod_name):
            raise ValueError(f"Mod not installed: {mod_name}")
        was_active = self._is_mod_active(game_slug, mod_name)
        conflicts = self._deployment_conflicts(
            get_mod_staging_dir(game_slug, mod_name), mod_name
        )
        if conflicts:
            raise ConflictError(conflicts)
        deploy_mod(game_slug, mod_name, self.game_root)
        if entry.get("redmod"):
            try:
                self.compile_redmods()
            except Exception as error:
                if not was_active:
                    undeploy_mod(game_slug, mod_name, self.game_root)
                self._recompile_after_rollback(error)
                raise

    def disable_mod(self, mod_name: str) -> None:
        entry = load_manifest(self.game_slug).get(mod_name)
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        if not entry or not is_staged(game_slug, mod_name):
            raise ValueError(f"Mod not installed: {mod_name}")
        was_active = self._is_mod_active(game_slug, mod_name)
        undeploy_mod(game_slug, mod_name, self.game_root)
        if entry.get("redmod"):
            try:
                self.compile_redmods()
            except Exception as error:
                if was_active:
                    deploy_mod(game_slug, mod_name, self.game_root)
                self._recompile_after_rollback(error)
                raise
        self.clean_cet_leftovers()

    def set_mods_active(
        self, mod_names: list[str], active: bool, on_progress=None,
    ) -> dict[str, Exception]:
        """Deploy or undeploy several mods, compiling REDmods only once.

        Mods that fail (not installed, file conflict) are reported and skipped.
        If the single REDmod compile fails, the REDmods changed in this batch
        are put back as they were and reported as failed.
        """
        return self._set_states([(name, active) for name in mod_names], on_progress)

    def apply_mod_states(self, states: dict[str, bool], on_progress=None) -> dict[str, Exception]:
        """Bring many mods to the given state in one pass (loading a profile).

        Disables come first so the files they free can be taken by the mods
        enabled after them; REDmods are compiled once at the end.
        """
        ordered = sorted(states.items(), key=lambda item: item[1])
        return self._set_states(ordered, on_progress)

    def _set_states(self, items: list[tuple[str, bool]], on_progress=None) -> dict[str, Exception]:
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        manifest = load_manifest(self.game_slug)
        # Built on the first enable only: disabling needs no conflict check.
        claims: _ClaimsIndex | None = None
        failures: dict[str, Exception] = {}
        changed_redmods: list[tuple[str, bool]] = []
        total = len(items)
        for done, (name, active) in enumerate(items):
            if on_progress and done:
                on_progress(done, total)
            entry = manifest.get(name)
            try:
                if self._is_framework_copy(name, game_slug):
                    raise ValueError(f"{name} is the mod framework and stays as it is")
                if active and entry and self._is_emptied(entry, game_slug, name):
                    raise ValueError(
                        f"{name} has no files left, another mod replaced them. "
                        "Switch it on by itself to restore it."
                    )
                if not entry or not is_staged(game_slug, name):
                    raise ValueError(f"Mod not installed: {name}")
                if active and claims is None:
                    claims = self._claims_index(manifest)
                if claims is not None:
                    was_active = claims.is_active(name)
                else:
                    was_active = self._is_mod_active(game_slug, name)
                if active:
                    if was_active:
                        continue
                    conflicts = self._deployment_conflicts(
                        get_mod_staging_dir(game_slug, name), name, claims
                    )
                    if conflicts:
                        raise ConflictError(conflicts)
                    deploy_mod(game_slug, name, self.game_root)
                    claims.mark_deployed(name)
                else:
                    undeploy_mod(game_slug, name, self.game_root)
                    if claims is not None:
                        claims.mark_undeployed(name)
            except Exception as error:  # noqa: BLE001 - reported per mod
                failures[name] = error
                continue
            if entry.get("redmod") and was_active != active:
                changed_redmods.append((name, was_active))
        if any(not active for _, active in items):
            self.clean_cet_leftovers()
        if on_progress and items:
            on_progress(total, total)
        if changed_redmods:
            try:
                self.compile_redmods()
            except Exception as error:  # noqa: BLE001 - reported per mod
                for name, was_active in changed_redmods:
                    try:
                        if was_active:
                            deploy_mod(game_slug, name, self.game_root)
                        else:
                            undeploy_mod(game_slug, name, self.game_root)
                    except Exception:  # noqa: BLE001
                        logger.warning("Could not roll back %s", name, exc_info=True)
                try:
                    self._recompile_after_rollback(error)
                    reported: Exception = error
                except Exception as rollback_error:  # noqa: BLE001
                    reported = rollback_error
                for name, _ in changed_redmods:
                    failures[name] = reported
        return failures

    def clean_cet_leftovers(self) -> list[str]:
        """Clear CET mod folders that hold no Lua code and belong to no mod.

        Uninstalls before this fix left such folders (CET's own runtime
        files only) behind, and CET reports each as a broken mod. Their
        files go to the data store like those of a mod removed now.
        Returns the names of the folders cleared.
        """
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        mods_dir = self.game_root / CET_MODS_DIR
        try:
            folders = [Path(entry.path) for entry in os.scandir(mods_dir)
                       if entry.is_dir(follow_symlinks=False)]
        except OSError:
            return []
        cleared = []
        for folder in sorted(folders):
            if _has_init_lua(folder):
                continue
            try:
                if any(item.suffix.casefold() == ".lua" for item in folder.rglob("*")):
                    continue
                if _staged_by_other_mod(game_slug, "", CET_MODS_DIR / folder.name):
                    continue
                _park_cet_folder(game_slug, folder)
            except OSError:
                logger.warning("Could not clear CET mod folder %s", folder, exc_info=True)
                continue
            cleared.append(folder.name)
        return cleared

    def uninstall(self, mod_name: str) -> None:
        self._uninstall_mod(mod_name)
        self.clean_cet_leftovers()
        if mod_name in (self.framework_name,) and not self.is_framework_installed():
            # The proxy DLL is gone: its override would only confuse Wine (#34).
            self.remove_wine_dll_overrides()

    def _uninstall_mod(self, mod_name: str) -> None:
        entry = load_manifest(self.game_slug).get(mod_name)
        if not entry:
            logger.warning("Not installed: %s", mod_name)
            return
        game_slug = self.profile.get("slug", "cyberpunk_2077")
        if is_staged(game_slug, mod_name):
            self._validate_manifest_owner(mod_name)
            was_active = self._is_mod_active(game_slug, mod_name)
            staging_dir = get_mod_staging_dir(game_slug, mod_name)
            staged_backups = []
            for filename, backup_name in entry.get("backups", {}).items():
                destination = Path(filename)
                try:
                    relative = self._game_relative(destination)
                except ValueError as error:
                    raise ValueError(
                        f"Unsafe restore destination outside game root: {destination}"
                    ) from error
                destination = self._safe_destination(relative)
                backup = self._validated_backup(backup_name)
                if (destination.exists() or destination.is_symlink()) and not (
                    was_active and self._is_own_deployment(game_slug, mod_name, relative)
                ):
                    raise ConflictError([
                        (str(relative), "<unmanaged occupied backup destination>")
                    ])
                staged_backups.append((destination, backup))

            transaction_dir = Path(tempfile.mkdtemp(
                prefix=f".{mod_name}.uninstall-", dir=staging_dir.parent
            ))
            saved_staging = transaction_dir / "staging"
            self._require_contained(
                transaction_dir, saved_staging, "uninstall quarantine"
            )
            restored = []
            staging_moved = False
            rollback_complete = False
            try:
                undeploy_mod(game_slug, mod_name, self.game_root)
                if entry.get("redmod"):
                    self.compile_redmods()
                staging_dir.rename(saved_staging)
                staging_moved = True
                for destination, backup in staged_backups:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    restored.append(destination)
                    self._atomic_restore_backup(backup, destination)
                remove_from_manifest(mod_name, self.game_slug)
            except Exception as error:
                rollback_errors = []
                for destination in reversed(restored):
                    try:
                        destination.unlink(missing_ok=True)
                    except Exception as rollback_error:
                        rollback_errors.append(rollback_error)
                if staging_moved and saved_staging.exists():
                    try:
                        saved_staging.rename(staging_dir)
                    except Exception as rollback_error:
                        rollback_errors.append(rollback_error)
                if was_active and staging_dir.exists():
                    try:
                        deploy_mod(game_slug, mod_name, self.game_root)
                    except Exception as rollback_error:
                        rollback_errors.append(rollback_error)
                try:
                    save_manifest({**load_manifest(self.game_slug), mod_name: entry}, self.game_slug)
                except Exception as rollback_error:
                    rollback_errors.append(rollback_error)
                if entry.get("redmod"):
                    try:
                        self.compile_redmods()
                    except Exception as rollback_error:
                        rollback_errors.append(rollback_error)
                if rollback_errors:
                    detail = "; ".join(str(item) for item in rollback_errors)
                    raise RuntimeError(
                        f"{error}; rollback failed: {detail}; recovery data retained at "
                        f"{transaction_dir}"
                    ) from error
                rollback_complete = True
                raise
            else:
                rollback_complete = True
            finally:
                if rollback_complete:
                    shutil.rmtree(transaction_dir, ignore_errors=True)
            for _, backup in staged_backups:
                try:
                    backup.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove retired mod backup: %s", backup)
            return
        else:
            backups = entry.get("backups", {})
            for filename in entry.get("files", []):
                installed_file = Path(filename)
                root = self.game_root.resolve(strict=False)
                try:
                    relative = self._game_relative(installed_file)
                except ValueError as error:
                    if mod_name == self.framework_name:
                        logger.warning("Ignoring RED4ext file outside the game folder: %s",
                                       installed_file)
                        continue
                    raise ValueError(
                        f"Unsafe installed path outside game root: {installed_file}"
                    ) from error
                installed_file = self._safe_destination(relative)
                installed_file.unlink(missing_ok=True)
                backup_name = backups.get(str(installed_file.resolve(strict=False)))
                if backup_name:
                    backup = Path(backup_name)
                    if not backup.is_file():
                        raise RuntimeError(f"Missing uninstall backup: {backup}")
                    if not installed_file.parent.resolve(strict=False).is_relative_to(root):
                        raise ValueError(f"Unsafe restore destination: {installed_file}")
                    installed_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup, installed_file)
                    backup.unlink()
                try:
                    parent = installed_file.parent
                    while (
                        parent != self.game_root
                        and parent.is_relative_to(self.game_root)
                        and parent.exists()
                        and not any(parent.iterdir())
                    ):
                        parent.rmdir()
                        parent = parent.parent
                except OSError:
                    pass
        remove_from_manifest(mod_name, self.game_slug)

    def compile_redmods(self) -> None:
        """Run REDmod deploy through the game's Proton prefix via protontricks."""
        executable = self.game_root / self.profile.get("redmod", {}).get(
            "executable", "tools/redmod/bin/redMod.exe"
        )
        if not executable.exists():
            raise RuntimeError(
                f"REDmod compiler not found: {executable}. Install the REDmod DLC in Steam."
            )
        launcher = shutil.which("protontricks-launch")
        if not launcher:
            raise RuntimeError(
                "protontricks-launch is required to compile REDmods under Proton"
            )
        command = [
            launcher, "--appid", str(self.profile["steam_app_id"]), str(executable),
            "deploy", f"-root={self.game_root}",
        ]
        try:
            subprocess.run(
                command, cwd=self.game_root, check=True, capture_output=True, text=True,
                timeout=limits.REDMOD_TIMEOUT,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                f"REDmod compilation did not finish within {limits.REDMOD_TIMEOUT // 60} minutes "
                "and was stopped"
            ) from error
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or str(error)).strip()
            raise RuntimeError(f"REDmod compilation failed: {detail}") from error
