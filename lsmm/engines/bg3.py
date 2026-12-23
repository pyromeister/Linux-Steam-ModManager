"""
Baldur's Gate 3 engine (#38).

Mods are ``.pak`` files in the ``Mods`` folder of the game's AppData directory.
The game loads the modules listed in ``modsettings.lsx``, in that order. A pak
names its module in an embedded ``meta.lsx``; paks without one only replace
game files and are active as soon as they are in the folder.

LSMM changes only the entries of the mods it switches or sorts. Everything
else in modsettings.lsx (the game's own entry, mods from the in-game manager)
stays as it is.
"""

import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

from lsmm.core import installer as installer_core
from lsmm.core.config import find_library_for_app, get_path_overrides
from lsmm.core.github_release import fetch_zip_member, find_asset
from lsmm.core.installer import (
    ArchiveVariantsError,
    ConflictError,
    VariantNotFoundError,
    cache_archive,
    extract,
    load_manifest,
    record_install,
    remove_from_manifest,
    save_manifest,
    temp_extract_dir,
)
from lsmm.core.larian import (
    ModSettings,
    Module,
    PakError,
    is_pak,
    module_from_info_json,
    read_module,
)
from lsmm.core.staging import (
    deploy_mod,
    get_mod_staging_dir,
    is_staged,
    remove_staged_mod,
    staged_files,
    undeploy_mod,
)
from lsmm.engines.base import BaseEngine

logger = logging.getLogger(__name__)

UNMANAGED_OWNER = "<unmanaged file>"
LARIAN_DIR = "Larian Studios/Baldur's Gate 3"
NATIVE_DATA_DIR = Path.home() / ".local/share" / LARIAN_DIR
SE_DLL = "DWrite.dll"
_PART_RE = re.compile(r"^(?P<base>.+)_\d+$")


class BG3Engine(BaseEngine):
    has_load_order = True
    has_activation_toggle = True
    has_framework_setup = True
    supports_staging = True
    framework_name = "BG3 Script Extender"
    wine_dll_overrides = ("DWrite",)

    def __init__(self, profile: dict):
        super().__init__(profile)
        app_id = str(profile["steam_app_id"])
        steam_lib = find_library_for_app(app_id) or (Path.home() / ".local/share/Steam")
        overrides = get_path_overrides(app_id)
        self.game_root = Path(
            overrides.get("game_root") or steam_lib / "steamapps/common" / profile["install_subdir"]
        )
        proton_data = (
            steam_lib / f"steamapps/compatdata/{app_id}/pfx/drive_c/users/steamuser"
            / "AppData/Local" / LARIAN_DIR
        )
        # The Steam Deck can run a native build with its own data folder.
        self.is_native = (
            (self.game_root / "bin").is_dir() and not any((self.game_root / "bin").glob("*.exe"))
            and NATIVE_DATA_DIR.is_dir()
        )
        self.data_dir = Path(
            overrides.get("data_dir") or (NATIVE_DATA_DIR if self.is_native else proton_data)
        )
        self.mods_dir = Path(overrides.get("mods_dir") or self.data_dir / "Mods")
        self.modsettings_path = self.data_dir / "PlayerProfiles/Public/modsettings.lsx"
        self.paths = self  # the GUI and `lsmm check` call engine.paths.verify()
        self._pak_cache: dict[tuple, Module | None] = {}

    # ── Script Extender ───────────────────────────────────────────────────────

    @property
    def framework_config(self) -> dict:
        return self.profile.get("bg3se", {})

    def framework_check_path(self) -> Path:
        return self.game_root / "bin" / SE_DLL

    def is_framework_installed(self) -> bool:
        return self.framework_check_path().is_file()

    def needs_wine_dll_overrides(self) -> bool:
        return not self.is_native and super().needs_wine_dll_overrides()

    def setup_launch(self) -> str:
        if not self.is_framework_installed():
            raise RuntimeError("The Script Extender is not installed — install it first")
        return 'WINEDLLOVERRIDES="DWrite=n,b" %command%'

    def setup_framework(self, on_progress=None) -> str:
        if self.is_native:
            raise RuntimeError(
                "The Script Extender needs the Windows version of the game. In Steam open "
                "Properties › Compatibility, force a Proton version and start the game once."
            )
        if not self.game_root.is_dir():
            raise RuntimeError(f"Game not found: {self.game_root}")
        repo = self.framework_config.get("release_repo", "Norbyte/bg3se")
        prefix = self.framework_config.get("asset_prefix", "BG3SE-Updater").casefold()
        version, asset = find_asset(
            repo, lambda name: name.casefold().startswith(prefix) and name.lower().endswith(".zip"))
        data = fetch_zip_member(asset, SE_DLL, on_progress=on_progress)
        target = self.framework_check_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        fresh = target.with_name(f".{SE_DLL}.lsmm-new")
        try:
            fresh.write_bytes(data)
            os.replace(fresh, target)
        finally:
            fresh.unlink(missing_ok=True)
        record_install(
            self.framework_name, Path(asset["name"]), [target], game_slug=self.game_slug,
            nexus_meta={"source": "github", "version": version},
        )
        logger.info("✓ Script Extender %s installed", version)
        self.ensure_wine_dll_overrides()
        return version

    def verify(self) -> list[str]:
        if not self.game_root.exists():
            return [f"Game not found: {self.game_root}"]
        if not self.modsettings_path.exists():
            return ["modsettings.lsx not found — start Baldur's Gate 3 once up to the main menu"]
        try:
            active = ModSettings(self.modsettings_path).active_uuids()
        except RuntimeError as error:
            return [str(error)]
        warnings = []
        available = active | {m.uuid for m in map(self._module_of, self._paks_on_disk()) if m}
        for name, entry in self._entries().items():
            if not self._is_active(name, entry, active):
                continue
            missing = {
                uuid for module in self._modules(entry) for uuid in module.dependencies
            } - available
            if missing:
                warnings.append(f"{name} needs other mods that are not installed "
                                f"({len(missing)} missing, see its Nexus page)")
        return warnings

    # ── Paks and manifest ─────────────────────────────────────────────────────

    def _entries(self) -> dict[str, dict]:
        return {
            name: entry for name, entry in load_manifest(self.game_slug).items()
            if name != self.framework_name and is_staged(self.game_slug, name)
        }

    @staticmethod
    def _modules(entry: dict) -> list[Module]:
        return [Module(**values) for values in entry.get("modules", [])]

    def _paks_on_disk(self) -> list[Path]:
        try:
            return sorted(p for p in self.mods_dir.iterdir()
                          if p.suffix.casefold() == ".pak" and p.is_file())
        except OSError:
            return []

    def _module_of(self, pak: Path) -> Module | None:
        """The pak's module; unreadable paks count as having none."""
        try:
            stat = pak.stat()
            key = (str(pak), stat.st_size, stat.st_mtime_ns)
            if key not in self._pak_cache:
                try:
                    self._pak_cache[key] = read_module(pak)
                except PakError as error:
                    logger.debug("%s: %s", pak.name, error)
                    self._pak_cache[key] = None
            return self._pak_cache[key]
        except OSError:
            return None

    def _untracked(self) -> dict[str, Path]:
        """Paks someone else put into the Mods folder: ``{name: path}``."""
        tracked = {
            relative.name.casefold()
            for name in self._entries() for relative in staged_files(self.game_slug, name)
        }
        return {
            pak.stem: pak for pak in self._paks_on_disk() if pak.name.casefold() not in tracked
        }

    def _is_deployed(self, name: str) -> bool:
        files = staged_files(self.game_slug, name)
        return bool(files) and all((self.mods_dir / relative).is_file() for relative in files)

    def _is_active(self, name: str, entry: dict, active_uuids: set[str]) -> bool:
        return self._is_deployed(name) and all(
            module.uuid in active_uuids for module in self._modules(entry))

    # ── Install ───────────────────────────────────────────────────────────────

    @staticmethod
    def _choose_folder(extracted: Path, variant: str | None) -> list[Path]:
        """The paks to install; folders with the same paks are alternatives."""
        paks = sorted(p for p in extracted.rglob("*")
                      if p.suffix.casefold() == ".pak" and p.is_file() and not p.is_symlink())
        if variant is not None:
            chosen = [p for p in paks if p.parent.relative_to(extracted).as_posix() == variant]
            if not chosen:
                raise VariantNotFoundError(f"Variant not found in archive: {variant!r}")
            return chosen
        if not paks:
            if any(p.name.casefold() == SE_DLL.casefold() for p in extracted.rglob("*")):
                raise ValueError("This is the Script Extender: install it from the Engine tab")
            raise ValueError(
                "No .pak file found. Mods with loose files for the game's Data or bin "
                "folder are not supported."
            )
        seen: dict[str, Path] = {}
        clashes = set()
        for pak in paks:
            keys = {pak.name.casefold()}
            try:
                module = read_module(pak)
                if module and not module.is_base:
                    keys.add(module.uuid)
            except PakError:
                pass
            for key in keys:
                other = seen.setdefault(key, pak)
                if other is not pak:
                    clashes.update((other, pak))
        if clashes:
            folders = {p.parent.relative_to(extracted).as_posix() for p in paks}
            if len(folders) < 2 or "." in folders:
                raise ArchiveVariantsError([], sorted(p.name for p in clashes))
            raise ArchiveVariantsError(sorted(folders, key=str.casefold), [])
        return paks

    @staticmethod
    def _read_modules(paks: list[Path]) -> list[Module]:
        modules = []
        names = {p.stem.casefold() for p in paks}
        for pak in paks:
            if not is_pak(pak):
                part = _PART_RE.match(pak.stem)
                if part and part.group("base").casefold() in names:
                    continue  # second part of a large pak
                raise ValueError(f"{pak.name} is not a valid .pak file")
            try:
                module = read_module(pak)
            except PakError as error:
                module = module_from_info_json(pak.parent / "info.json") if len(paks) == 1 else None
                if module is None:
                    raise ValueError(f"{pak.name} cannot be read: {error}") from error
            if module is not None and not module.is_base:
                modules.append(module)
        return modules

    def _conflicts(self, name: str, files: set[str], modules: list[Module]) -> list[tuple[str, str]]:
        """Other mods that are switched on with the same pak or module."""
        uuids = {module.uuid for module in modules}
        wanted = {f.casefold() for f in files}
        result = []
        for other, entry in self._entries().items():
            if other == name or not self._is_deployed(other):
                continue
            theirs = {r.name for r in staged_files(self.game_slug, other)}
            shared = sorted(f for f in theirs if f.casefold() in wanted)
            shared += [m.name for m in self._modules(entry) if m.uuid in uuids and not shared]
            result.extend((item, other) for item in shared)
        for pak in self._untracked().values():
            module = self._module_of(pak)
            if pak.name.casefold() in wanted or (module and module.uuid in uuids):
                result.append((pak.name, UNMANAGED_OWNER))
        return result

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
        """Put the archive's paks into the Mods folder and activate them.

        With ``force``, another installed mod with the same pak or module is
        switched off, and an unmanaged pak is backed up until uninstall.
        """
        del staging, fomod_files  # always staged; BG3 mods do not use FOMOD
        name = mod_name or archive_path.stem
        if name in {"", ".", "..", self.framework_name} or "/" in name or "\\" in name:
            raise ValueError(f"Invalid mod name: {name!r}")
        settings = ModSettings(self.modsettings_path)  # fail before anything changes
        staging_dir = get_mod_staging_dir(self.game_slug, name)
        staging_dir.parent.mkdir(parents=True, exist_ok=True)
        fresh = Path(tempfile.mkdtemp(prefix=".new-", dir=staging_dir.parent))
        try:
            with temp_extract_dir() as extracted:
                extract(archive_path, extracted)
                paks = self._choose_folder(extracted, variant)
                modules = self._read_modules(paks)
                files = {pak.name for pak in paks}
                for pak in paks:
                    shutil.copy2(pak, fresh / pak.name)
            conflicts = self._conflicts(name, files, modules)
            if conflicts and not force:
                raise ConflictError(conflicts)
            archive_cache = cache_archive(archive_path, self.game_slug)
            for other in {owner for _, owner in conflicts if owner != UNMANAGED_OWNER}:
                self.disable_mod(other)
            settings = ModSettings(self.modsettings_path)
            old = self._entries().get(name) or {}
            backups = dict(old.get("backups") or {})
            for filename, owner in conflicts:
                if owner == UNMANAGED_OWNER:
                    backups.update(self._back_up(name, filename))
            if old:
                undeploy_mod(self.game_slug, name, self.mods_dir)
                settings.remove({m.uuid for m in self._modules(old)} - {m.uuid for m in modules})
                remove_staged_mod(self.game_slug, name)
            fresh.rename(staging_dir)
        finally:
            shutil.rmtree(fresh, ignore_errors=True)
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        deployed = deploy_mod(self.game_slug, name, self.mods_dir)
        record_install(
            name, archive_path, deployed, game_slug=self.game_slug, archive_cache=archive_cache,
            backups=backups, nexus_meta=nexus_meta, staged=True, staging_path=staging_dir,
        )
        manifest = load_manifest(self.game_slug)
        manifest[name]["modules"] = [module.to_dict() for module in modules]
        if variant:
            manifest[name]["variant"] = variant  # reused on update
        save_manifest(manifest, self.game_slug)
        self._activate(settings, modules)
        settings.save()
        logger.info("✓ Installed: %s", name)

    def _back_up(self, name: str, filename: str) -> dict[str, str]:
        source = self.mods_dir / filename
        backup = installer_core.BACKUPS_DIR / str(self.game_slug) / name / filename
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(source, backup)
        return {str(source): str(backup)}

    def _activate(self, settings: ModSettings, modules: list[Module]) -> None:
        """Add modules, each in front of the active mods that depend on it."""
        users: dict[str, set[str]] = {}
        known = [m for entry in self._entries().values() for m in self._modules(entry)]
        for module in known + modules:
            for uuid in module.dependencies:
                users.setdefault(uuid, set()).add(module.uuid)
        for module in modules:
            settings.add(module, before=users.get(module.uuid, set()))

    # ── Uninstall ─────────────────────────────────────────────────────────────

    def uninstall(self, mod_name: str) -> None:
        if mod_name == self.framework_name:
            self.framework_check_path().unlink(missing_ok=True)
            remove_from_manifest(mod_name, self.game_slug)
            self.remove_wine_dll_overrides()
            logger.info("✓ Uninstalled: %s", mod_name)
            return
        entry = self._entries().get(mod_name)
        if entry is None:
            pak = self._untracked().get(mod_name)
            if pak is None:
                logger.warning("Not installed: %s", mod_name)
                return
            module = self._module_of(pak)
            if module:
                self._drop_from_settings({module.uuid})
            pak.unlink()
            logger.info("✓ Removed untracked: %s", pak.name)
            return
        self._drop_from_settings(self._uuids_only_in(mod_name, entry))
        undeploy_mod(self.game_slug, mod_name, self.mods_dir)
        for destination, backup in (entry.get("backups") or {}).items():
            if Path(backup).is_file() and not Path(destination).exists():
                shutil.move(backup, destination)
        remove_staged_mod(self.game_slug, mod_name)
        remove_from_manifest(mod_name, self.game_slug)
        logger.info("✓ Uninstalled: %s", mod_name)

    def _uuids_only_in(self, name: str, entry: dict) -> set[str]:
        """The mod's modules, minus those another switched-on mod provides."""
        others = {
            module.uuid for other, data in self._entries().items()
            if other != name and self._is_deployed(other) for module in self._modules(data)
        }
        return {module.uuid for module in self._modules(entry)} - others

    def _drop_from_settings(self, uuids: set[str]) -> None:
        if not uuids or not self.modsettings_path.exists():
            return
        settings = ModSettings(self.modsettings_path)
        settings.remove(uuids)
        settings.save()

    # ── List / activation ─────────────────────────────────────────────────────

    def list_mods(self) -> list[dict]:
        try:
            active = ModSettings(self.modsettings_path).active_uuids()
        except RuntimeError as error:
            logger.debug("%s", error)
            active = set()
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
                "name": name, "active": self._is_active(name, entry, active), "plugins": [],
                "kind": "mod", "nexus": entry.get("nexus"),
            })
        for name, pak in self._untracked().items():
            if name in manifest or not is_pak(pak):
                continue
            module = self._module_of(pak)
            result.append({
                "name": name, "plugins": [], "kind": "mod", "untracked": True,
                "active": module is None or module.is_base or module.uuid in active,
            })
        return result

    def enable_mod(self, mod_name: str) -> None:
        self._raise_first(self._switch({mod_name: True}))

    def disable_mod(self, mod_name: str) -> None:
        self._raise_first(self._switch({mod_name: False}))

    @staticmethod
    def _raise_first(failures: dict[str, Exception]) -> None:
        for error in failures.values():
            raise error

    def set_mods_active(self, mod_names, active, on_progress=None) -> dict[str, Exception]:
        return self._switch({name: active for name in mod_names}, on_progress)

    def _switch(self, states: dict[str, bool], on_progress=None) -> dict[str, Exception]:
        """Switch mods with one read and one write of modsettings.lsx."""
        try:
            settings = ModSettings(self.modsettings_path)
        except RuntimeError as error:
            return {name: error for name in states}
        failures: dict[str, Exception] = {}
        for index, (name, active) in enumerate(states.items(), 1):
            try:
                self._switch_one(settings, name, active)
                logger.info("✓ %s: %s", "enabled" if active else "disabled", name)
            except Exception as error:  # noqa: BLE001 - reported per mod
                failures[name] = error
            if on_progress:
                on_progress(index, len(states))
        settings.save()
        return failures

    def _switch_one(self, settings: ModSettings, name: str, active: bool) -> None:
        if name == self.framework_name:
            raise ValueError("Uninstall the Script Extender in the Engine tab to switch it off")
        entry = self._entries().get(name)
        if entry is None:
            pak = self._untracked().get(name)
            if pak is None:
                raise ValueError(f"Mod not installed: {name}")
            module = self._module_of(pak)
            if module is None or module.is_base:
                if active:
                    return
                raise ValueError(f"{pak.name} is always active while it is in the Mods folder")
            if active:
                self._activate(settings, [module])
            else:
                settings.remove({module.uuid})
            return
        modules = self._modules(entry)
        if active:
            files = {relative.name for relative in staged_files(self.game_slug, name)}
            conflicts = self._conflicts(name, files, modules)
            if conflicts:
                raise ConflictError(conflicts)
            self.mods_dir.mkdir(parents=True, exist_ok=True)
            deploy_mod(self.game_slug, name, self.mods_dir)
            self._activate(settings, modules)
        else:
            settings.remove(self._uuids_only_in(name, entry))
            undeploy_mod(self.game_slug, name, self.mods_dir)

    # ── Load order ────────────────────────────────────────────────────────────

    @staticmethod
    def _labels(settings: ModSettings) -> dict[str, str]:
        """``{shown name: uuid}`` in load order; equal names get part of the UUID."""
        labels: dict[str, str] = {}
        for module in settings.modules():
            if module.is_base:
                continue
            label = module.name
            if label in labels:
                label = f"{label} ({module.uuid[:8]})"
            labels[label] = module.uuid
        return labels

    def get_load_order(self) -> list[str]:
        try:
            return list(self._labels(ModSettings(self.modsettings_path)))
        except RuntimeError:
            return []

    def set_load_order(self, order: list[str]) -> None:
        settings = ModSettings(self.modsettings_path)
        labels = self._labels(settings)
        settings.reorder([labels[name] for name in order if name in labels])
        settings.save()
