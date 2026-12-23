"""
REFramework engine: Monster Hunter Wilds and other RE Engine games (#41).

Mods come in three shapes, all relative to the game folder:

* loose files in ``natives/`` (REFramework's loose file loader reads them),
* scripts and plugins in ``reframework/`` (``autorun``, ``plugins``, ``data``),
* ``.pak`` files. The game only loads paks called
  ``re_chunk_000.pak.sub_000.pak.patch_NNN.pak`` with continuous numbers, and
  its own updates add such files too. LSMM picks the numbers: active mods
  follow the game's own patches without gaps, whatever the archive calls them.

Every mod is unpacked into staging first. Loose files are hard-linked into the
game folder. Paks are copied, because a game update can write to a patch file
in place and would then damage the staged copy as well.
"""

import logging
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from lsmm.core import installer as installer_core
from lsmm.core.config import find_library_for_app, get_path_overrides
from lsmm.core.github_release import download_asset, find_asset
from lsmm.core.installer import (
    ArchiveVariantsError,
    ConflictError,
    VariantNotFoundError,
    cache_archive,
    expand_fomod_files,
    extract,
    load_manifest,
    record_install,
    remove_from_manifest,
    save_manifest,
    temp_extract_dir,
)
from lsmm.core.limits import MAX_FRAMEWORK_DOWNLOAD
from lsmm.core.staging import (
    get_mod_staging_dir,
    is_staged,
    remove_staged_mod,
    scan_staged,
    undeploy_mod,
)
from lsmm.engines.base import BaseEngine

logger = logging.getLogger(__name__)

UNMANAGED_OWNER = "<unmanaged file>"
FRAMEWORK_DLL = "dinput8.dll"
CONFIG_FILE = "re2_fw_config.txt"  # REFramework uses this name for every game
_PAK_NAME = "re_chunk_000.pak.sub_000.pak.patch_{:03d}.pak"
_PAK_RE = re.compile(r"^re_chunk_000\.pak\.sub_000\.pak\.patch_(\d{3})\.pak$", re.IGNORECASE)
_PAK_DIR = "__paks__"  # inside staging only

# Folders at the top of a mod, and where they belong.
_ROOTS = {
    "natives": Path("natives"),
    "reframework": Path("reframework"),
    "stm": Path("natives/STM"),
    "autorun": Path("reframework/autorun"),
    "plugins": Path("reframework/plugins"),
}
# Spelling the game and REFramework use; Linux file systems tell them apart.
_CANONICAL = {
    "natives": "natives", "natives/stm": "natives/STM",
    "reframework": "reframework", "reframework/autorun": "reframework/autorun",
    "reframework/plugins": "reframework/plugins", "reframework/data": "reframework/data",
}


def installed_dir_name(steam_lib: Path, app_id: str) -> str | None:
    """The game's folder name in ``steamapps/common`` as Steam recorded it."""
    try:
        text = (steam_lib / f"steamapps/appmanifest_{app_id}.acf").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r'"installdir"\s+"([^"/\\]+)"', text)
    return match.group(1) if match and match.group(1) not in (".", "..") else None


class REFrameworkEngine(BaseEngine):
    has_activation_toggle = True
    has_framework_setup = True
    supports_staging = True
    framework_name = "REFramework"
    wine_dll_overrides = ("dinput8",)

    def __init__(self, profile: dict):
        super().__init__(profile)
        app_id = str(profile["steam_app_id"])
        steam_lib = find_library_for_app(app_id) or (Path.home() / ".local/share/Steam")
        subdir = installed_dir_name(steam_lib, app_id) or profile["install_subdir"]
        override = get_path_overrides(app_id).get("game_root")
        self.game_root = Path(override) if override else steam_lib / "steamapps/common" / subdir
        self.paths = self  # the GUI and `lsmm check` call engine.paths.verify()

    @property
    def framework_config(self) -> dict:
        return self.profile.get("reframework", {})

    def framework_check_path(self) -> Path:
        return self.game_root / FRAMEWORK_DLL

    def is_framework_installed(self) -> bool:
        return self.framework_check_path().is_file()

    def setup_launch(self) -> str:
        if not self.is_framework_installed():
            raise RuntimeError("REFramework is not installed — install it first")
        return 'WINEDLLOVERRIDES="dinput8=n,b" %command%'

    def verify(self) -> list[str]:
        if not self.game_root.exists():
            return [f"Game not found: {self.game_root}"]
        warnings = []
        if not self.is_framework_installed():
            warnings.append("REFramework not installed — use 'Setup REFramework' to install it")
        elif self._loose_files_active() and not self._loose_loader_enabled():
            warnings.append(
                "Mods with loose files are active, but REFramework's loose file loader is off. "
                "In the game press Insert, open LooseFileLoader, tick 'Enable Loose File Loader' "
                "and restart the game."
            )
        for name, entry in self._entries().items():
            if entry.get("active") and not self._paks_intact(name, entry):
                warnings.append(
                    f"{name}: its pak file was replaced, probably by a game update. "
                    "Turn the mod off and on again."
                )
        return warnings

    def _loose_loader_enabled(self) -> bool:
        try:
            text = (self.game_root / CONFIG_FILE).read_text(errors="replace")
        except OSError:
            return False
        return re.search(r"^\s*LooseFileLoader_Enabled\s*=\s*true\s*$", text,
                         re.IGNORECASE | re.MULTILINE) is not None

    def _loose_files_active(self) -> bool:
        return any(
            relative.parts[0] == "natives"
            for name, entry in self._entries().items() if entry.get("active")
            for relative in self._loose_files(name)
        )

    # ── REFramework itself ────────────────────────────────────────────────────

    def setup_framework(self, on_progress=None) -> str:
        """Install the newest REFramework build: only ``dinput8.dll``.

        The rest of the archive is for VR and must not be copied otherwise.
        """
        repo = self.framework_config.get("github_repo", "praydog/REFramework-nightly")
        wanted = self.framework_config.get("asset_name", "MHWILDS.zip").casefold()
        version, asset = find_asset(repo, lambda name: name.casefold() == wanted)
        old = load_manifest(self.game_slug).get(self.framework_name, {})
        with tempfile.TemporaryDirectory(prefix="lsmm_reframework_") as tmp:
            archive = Path(tmp) / "reframework.zip"
            download_asset(asset, archive, on_progress=on_progress)
            with zipfile.ZipFile(archive) as z:
                member = next(
                    (m for m in z.infolist()
                     if m.filename.replace("\\", "/").rsplit("/", 1)[-1].casefold() == FRAMEWORK_DLL),
                    None,
                )
                if member is None:
                    raise RuntimeError(f"{asset.get('name')} contains no {FRAMEWORK_DLL}")
                if member.file_size > MAX_FRAMEWORK_DOWNLOAD:
                    raise RuntimeError(f"{FRAMEWORK_DLL} is too large")
                data = z.read(member)
            self.game_root.mkdir(parents=True, exist_ok=True)
            target = self.game_root / FRAMEWORK_DLL
            fresh = self.game_root / f".{FRAMEWORK_DLL}.lsmm-new"
            try:
                fresh.write_bytes(data)
                os.replace(fresh, target)
            finally:
                fresh.unlink(missing_ok=True)
            record_install(
                self.framework_name, archive, [target], game_slug=self.game_slug,
                backups=old.get("backups"), nexus_meta={"source": "github", "version": version},
            )
        logger.info("✓ REFramework %s installed", version)
        self.ensure_wine_dll_overrides()
        return version

    def _uninstall_framework(self) -> None:
        self.framework_check_path().unlink(missing_ok=True)
        remove_from_manifest(self.framework_name, self.game_slug)
        self.remove_wine_dll_overrides()
        logger.info("✓ Uninstalled: REFramework")

    # ── Reading an archive ────────────────────────────────────────────────────

    @staticmethod
    def _mod_folders(extracted: Path) -> list[Path]:
        """Folders that hold a mod; several of them are options to choose from."""
        found: list[Path] = []
        pending = [extracted]
        while pending:
            folder = pending.pop(0)
            children = sorted(folder.iterdir())
            if any(
                (child.is_dir() and child.name.casefold() in _ROOTS)
                or (child.is_file() and child.suffix.casefold() in {".pak", ".lua"})
                for child in children
            ):
                found.append(folder)
            else:
                pending.extend(c for c in children if c.is_dir() and not c.is_symlink())
        return found

    def _choose_folder(self, extracted: Path, variant: str | None) -> Path:
        folders = self._mod_folders(extracted)
        by_name = {f.relative_to(extracted).as_posix(): f for f in folders}
        if variant is not None:
            if variant not in by_name:
                raise VariantNotFoundError(f"Variant not found in archive: {variant!r}")
            return by_name[variant]
        if len(folders) > 1:
            raise ArchiveVariantsError(sorted(by_name, key=str.casefold), [])
        if folders:
            return folders[0]
        if any(p.name.casefold() == FRAMEWORK_DLL for p in extracted.rglob("*")):
            raise ValueError("This is REFramework itself: install it from the Engine tab")
        raise ValueError(
            "No mod files found: expected a natives/ or reframework/ folder, "
            "a .pak file or a .lua script"
        )

    def _known_spelling(self) -> dict[str, str]:
        """Lower-case folder path → spelling already used by other mods."""
        known = dict(_CANONICAL)
        for name in self._entries():
            for relative in self._loose_files(name):
                for parent in relative.parents:
                    if parent.parts:
                        known.setdefault(parent.as_posix().casefold(), parent.as_posix())
        return known

    def _spell(self, relative: Path, known: dict[str, str]) -> Path:
        """``relative`` with the folder spelling the game folder already has.

        Windows sees ``natives/stm`` and ``natives/STM`` as one folder; on
        Linux the game would only find the files in one of them.
        """
        current = Path()
        for part in relative.parts[:-1]:
            candidate = current / part
            key = candidate.as_posix().casefold()
            if key not in known:
                on_disk = installer_core._find_case_insensitive(self.game_root, candidate.as_posix())
                known[key] = (
                    on_disk.relative_to(self.game_root).as_posix()
                    if on_disk is not None and on_disk.is_dir() else candidate.as_posix()
                )
            current = Path(known[key])
        return current / relative.name

    def _route(self, source: Path, staging: Path) -> None:
        known = self._known_spelling()
        written: set[str] = set()
        paks = 0
        for item in sorted(source.rglob("*")):
            if not item.is_file() or item.is_symlink():
                continue
            relative = item.relative_to(source)
            top = relative.parts[0].casefold()
            if len(relative.parts) > 1 and top in _ROOTS:
                target = self._spell(_ROOTS[top] / Path(*relative.parts[1:]), known)
            elif len(relative.parts) == 1 and item.suffix.casefold() == ".pak":
                target = Path(_PAK_DIR) / f"{paks:03d}-{item.name}"
                paks += 1
            elif len(relative.parts) == 1 and item.suffix.casefold() == ".lua":
                target = Path("reframework/autorun") / item.name
            else:
                logger.debug("Not a mod file, skipped: %s", relative)
                continue
            key = target.as_posix().casefold()
            if key in written:
                raise ArchiveVariantsError([], [target.as_posix()])
            written.add(key)
            destination = staging / target
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)
        if not written:
            raise ValueError("The archive contains no mod files")

    # ── State ─────────────────────────────────────────────────────────────────

    def _entries(self) -> dict[str, dict]:
        """Manifest entries of mods (without REFramework itself)."""
        return {
            name: entry for name, entry in load_manifest(self.game_slug).items()
            if name != self.framework_name and is_staged(self.game_slug, name)
        }

    def _loose_files(self, name: str) -> list[Path]:
        return [f for f in scan_staged(self.game_slug, name)[0] if f.parts[0] != _PAK_DIR]

    def _staged_paks(self, name: str) -> list[Path]:
        return sorted((get_mod_staging_dir(self.game_slug, name) / _PAK_DIR).glob("*"))

    def _update_entry(self, name: str, **values) -> None:
        manifest = load_manifest(self.game_slug)
        manifest[name].update(values)
        save_manifest(manifest, self.game_slug)

    # ── Paks ──────────────────────────────────────────────────────────────────

    def _is_our_pak(self, record: dict) -> bool:
        """False once something else (a game update) has replaced the file."""
        try:
            stat = (self.game_root / record["name"]).stat()
        except OSError:
            return False
        return stat.st_size == record["size"] and stat.st_mtime_ns == record["mtime_ns"]

    def _paks_intact(self, name: str, entry: dict) -> bool:
        records = entry.get("paks", [])
        return len(records) == len(self._staged_paks(name)) and all(map(self._is_our_pak, records))

    def _sync_paks(self) -> None:
        """Number the paks of all active mods right behind the game's own ones.

        Files that LSMM did not write, or that were replaced since, are never
        touched: they belong to the game.
        """
        manifest = load_manifest(self.game_slug)
        for leftover in self.game_root.glob(".lsmm-pak-*.tmp"):
            leftover.unlink(missing_ok=True)  # from an interrupted run
        free: dict[tuple[str, str], Path] = {}  # (mod, staged name) → parked file
        entries = {n: manifest[n] for n in self._entries()}
        try:
            for name, entry in entries.items():
                for index, record in enumerate(entry.get("paks", [])):
                    if self._is_our_pak(record):
                        parked = self.game_root / f".lsmm-pak-{len(free)}-{index}.tmp"
                        os.replace(self.game_root / record["name"], parked)
                        free[(name, record["staged"])] = parked
                entry["paks"] = []
            number = max(
                (int(m.group(1)) for m in map(_PAK_RE.match, self._game_file_names()) if m),
                default=0,
            )
            for name, entry in entries.items():
                if not entry.get("active"):
                    continue
                for staged in self._staged_paks(name):
                    number += 1
                    if number > 999:
                        raise RuntimeError("Too many .pak patches in the game folder")
                    target = self.game_root / _PAK_NAME.format(number)
                    parked = free.pop((name, staged.name), None)
                    if parked is None:
                        parked = self.game_root / f".lsmm-pak-new-{number}.tmp"
                        try:
                            shutil.copyfile(staged, parked)
                        except BaseException:
                            parked.unlink(missing_ok=True)
                            raise
                    os.replace(parked, target)
                    stat = target.stat()
                    entry["paks"].append({
                        "staged": staged.name, "name": target.name,
                        "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
                    })
        finally:
            for parked in free.values():
                parked.unlink(missing_ok=True)
            save_manifest(manifest, self.game_slug)

    def _game_file_names(self) -> list[str]:
        try:
            return os.listdir(self.game_root)
        except OSError:
            return []

    # ── Deploying ─────────────────────────────────────────────────────────────

    def _active_owners(self, name: str) -> dict[str, str]:
        """Loose files of the other active mods: ``{path: mod}``."""
        return {
            relative.as_posix(): other
            for other, entry in self._entries().items()
            if other != name and entry.get("active")
            for relative in self._loose_files(other)
        }

    def _conflicts(self, name: str, files: list[Path]) -> list[tuple[str, str]]:
        """Files another active mod or an unknown source already put in the game."""
        owners = self._active_owners(name)
        return [
            (relative.as_posix(), owners.get(relative.as_posix(), UNMANAGED_OWNER))
            for relative in files
            if relative.as_posix() in owners or (
                (self.game_root / relative).exists() and not self._is_settings_file(relative)
            )
        ]

    def _backup_unmanaged(self, name: str, conflicts: list[tuple[str, str]]) -> dict[str, str]:
        backups = {}
        root = installer_core.BACKUPS_DIR / str(self.game_slug) / name
        for relative, owner in conflicts:
            if owner != UNMANAGED_OWNER:
                continue
            backup = root / relative
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.game_root / relative, backup)
            backups[str(self.game_root / relative)] = str(backup)
        return backups

    def _deploy(self, name: str) -> None:
        for relative in self._loose_files(name):
            parent = (self.game_root / relative).parent.resolve()
            if not parent.is_relative_to(self.game_root.resolve()):
                raise ValueError(f"Unsafe destination outside the game folder: {relative}")
        staging = get_mod_staging_dir(self.game_slug, name)
        theirs = self._active_owners(name)
        for relative in self._loose_files(name):
            if self._is_settings_file(relative) and relative.as_posix() not in theirs \
                    and (self.game_root / relative).exists():
                continue
            self._link(staging / relative, self.game_root / relative)

    @staticmethod
    def _is_settings_file(relative: Path) -> bool:
        """Scripts save their settings in reframework/data: never overwrite those."""
        return relative.parts[:2] == ("reframework", "data")

    @staticmethod
    def _link(source: Path, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.unlink(missing_ok=True)
        try:
            os.link(source, destination)
        except OSError:
            shutil.copy2(source, destination)

    def _undeploy(self, name: str) -> None:
        """Take the loose files out; mods they had covered get theirs back."""
        files = self._loose_files(name)
        undeploy_mod(self.game_slug, name, self.game_root)
        for other, entry in self._entries().items():
            if other == name or not entry.get("active"):
                continue
            theirs = set(self._loose_files(other))
            for relative in files:
                if relative in theirs and not (self.game_root / relative).exists():
                    self._link(
                        get_mod_staging_dir(self.game_slug, other) / relative,
                        self.game_root / relative,
                    )

    # ── Install / uninstall ───────────────────────────────────────────────────

    def install(
        self,
        archive_path: Path,
        mod_name: str | None = None,
        force: bool = False,
        nexus_meta: dict | None = None,
        fomod_files: list[tuple[str, str]] | None = None,
        staging: bool = True,
        variant: str | None = None,
    ) -> None:
        del staging  # always staged
        name = mod_name or archive_path.stem
        if (name in {"", ".", "..", self.framework_name} or "/" in name or "\\" in name):
            raise ValueError(f"Invalid mod name: {name!r}")
        staging_dir = get_mod_staging_dir(self.game_slug, name)
        staging_dir.parent.mkdir(parents=True, exist_ok=True)
        fresh = Path(tempfile.mkdtemp(prefix=".new-", dir=staging_dir.parent))
        try:
            with temp_extract_dir() as extracted:
                extract(archive_path, extracted)
                if fomod_files is None:
                    self._route(self._choose_folder(extracted, variant), fresh)
                else:
                    with temp_extract_dir() as selected:
                        self._select_fomod_files(extracted, fomod_files, selected)
                        self._route(self._choose_folder(selected, variant), fresh)
            old = self._entries().get(name)
            own = set(self._loose_files(name)) if old and old.get("active") else set()
            files = [
                f.relative_to(fresh) for f in fresh.rglob("*")
                if f.is_file() and f.relative_to(fresh).parts[0] != _PAK_DIR
            ]
            conflicts = self._conflicts(name, [f for f in files if f not in own])
            if conflicts and not force:
                raise ConflictError(conflicts)
            archive_cache = cache_archive(archive_path, self.game_slug)
            backups = {**self._backup_unmanaged(name, conflicts), **((old or {}).get("backups") or {})}
            if old:
                self._undeploy(name)
                remove_staged_mod(self.game_slug, name)
            fresh.rename(staging_dir)
        finally:
            shutil.rmtree(fresh, ignore_errors=True)
        record_install(
            name, archive_path, [self.game_root / f for f in sorted(files)],
            game_slug=self.game_slug, archive_cache=archive_cache, backups=backups,
            nexus_meta=nexus_meta, staged=True, staging_path=staging_dir,
        )
        extra = {"variant": variant} if variant else {}
        # Keep the old pak records: _sync_paks removes those files.
        self._update_entry(name, active=True, paks=(old or {}).get("paks", []), **extra)
        if old:
            self._drop_pak_files(name)
        self._deploy(name)
        self._sync_paks()
        self.ensure_wine_dll_overrides()
        logger.info("✓ Installed: %s", name)

    def _drop_pak_files(self, name: str) -> None:
        """Delete a mod's deployed paks, e.g. before a new version replaces them."""
        for record in load_manifest(self.game_slug)[name].get("paks", []):
            if self._is_our_pak(record):
                (self.game_root / record["name"]).unlink()
        self._update_entry(name, paks=[])

    @staticmethod
    def _select_fomod_files(extracted: Path, fomod_files, selected: Path) -> None:
        root = selected.resolve()
        for src_rel, dst_rel in expand_fomod_files(extracted, fomod_files):
            destination = (selected / dst_rel).resolve()
            if not destination.is_relative_to(root) or destination == root:
                raise ValueError(f"FOMOD path traversal blocked (dst): {dst_rel!r}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extracted / src_rel, destination)

    def uninstall(self, mod_name: str) -> None:
        if mod_name == self.framework_name:
            self._uninstall_framework()
            return
        entry = self._entries().get(mod_name)
        if entry is None:
            if not remove_from_manifest(mod_name, self.game_slug):
                logger.warning("Not installed: %s", mod_name)
            return
        self._update_entry(mod_name, active=False)
        self._undeploy(mod_name)
        self._sync_paks()
        for destination, backup in (entry.get("backups") or {}).items():
            if Path(backup).is_file() and not Path(destination).exists():
                Path(destination).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(backup, destination)
        remove_staged_mod(self.game_slug, mod_name)
        remove_from_manifest(mod_name, self.game_slug)
        logger.info("✓ Uninstalled: %s", mod_name)

    # ── List / activation ─────────────────────────────────────────────────────

    def list_mods(self) -> list[dict]:
        manifest = load_manifest(self.game_slug)
        result = []
        if self.is_framework_installed():
            framework = {"name": self.framework_name, "active": True, "plugins": [],
                         "kind": "framework",
                         "nexus": manifest.get(self.framework_name, {}).get("nexus")}
            if self.framework_name not in manifest:
                framework["untracked"] = True
            result.append(framework)
        for name, entry in self._entries().items():
            result.append({
                "name": name, "plugins": [], "kind": "mod", "nexus": entry.get("nexus"),
                "active": bool(entry.get("active")) and self._paks_intact(name, entry),
            })
        return result

    def enable_mod(self, mod_name: str) -> None:
        self._set_active(mod_name, True)

    def disable_mod(self, mod_name: str) -> None:
        self._set_active(mod_name, False)

    def _set_active(self, name: str, active: bool, sync: bool = True) -> None:
        if name == self.framework_name:
            raise ValueError("REFramework is switched off by uninstalling it in the Engine tab")
        entry = self._entries().get(name)
        if entry is None:
            raise ValueError(f"Mod not installed: {name}")
        if active and not entry.get("active"):
            # Files shared with another active mod: the one enabled last wins,
            # and switching it off gives the other mod its files back.
            unmanaged = self._conflicts(name, self._loose_files(name))
            backups = {**self._backup_unmanaged(name, unmanaged), **(entry.get("backups") or {})}
            self._update_entry(name, backups=backups)
        self._update_entry(name, active=active)
        if active:
            self._deploy(name)
        else:
            self._undeploy(name)
        if sync:
            self._sync_paks()
        logger.info("✓ %s: %s", "enabled" if active else "disabled", name)

    def set_mods_active(self, mod_names, active, on_progress=None) -> dict[str, Exception]:
        """Toggle a batch and renumber the paks once at the end."""
        failures: dict[str, Exception] = {}
        for index, name in enumerate(mod_names, 1):
            try:
                self._set_active(name, active, sync=False)
            except Exception as error:  # noqa: BLE001 - reported per mod
                failures[name] = error
            if on_progress:
                on_progress(index, len(mod_names))
        self._sync_paks()
        return failures
