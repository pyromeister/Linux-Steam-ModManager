"""
RimWorld engine plugin.
Mods live in <game_root>/Mods/<PackageId>/
Load order + activation tracked in ModsConfig.xml (Unity config dir).
Capabilities: install/uninstall, activation toggle, load order.
"""

import logging
import shutil
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

from lsmm.core import safexml as SafeET


from lsmm.core.script_extender import fetch_github_latest_tag
from lsmm.engines.base import BaseEngine
from lsmm.core.config import find_library_for_app
from lsmm.core.installer import (
    ConflictError,
    cache_archive,
    extract,
    load_manifest,
    record_install,
    remove_from_manifest,
    temp_extract_dir,
)
from lsmm.core.staging import (
    deploy_mod_folder,
    get_mod_staging_dir,
    is_staged,
    remove_staged_mod,
    staged_files,
)

logger = logging.getLogger(__name__)

MODSCONFIG_PATH = (
    Path.home()
    / ".config/unity3d/Ludeon Studios/RimWorld by Ludeon Studios/Config/ModsConfig.xml"
)


def _read_modsconfig() -> tuple[ET.ElementTree, ET.Element]:
    """Parse ModsConfig.xml. Returns (tree, activeMods element)."""
    if not MODSCONFIG_PATH.exists():
        raise FileNotFoundError(f"ModsConfig.xml not found: {MODSCONFIG_PATH}")
    tree = SafeET.parse(MODSCONFIG_PATH)
    root = tree.getroot()
    active_mods = root.find("activeMods")
    if active_mods is None:
        active_mods = ET.SubElement(root, "activeMods")
    return tree, active_mods


# Library mods that must load before the mods using them (lowercase packageIds).
_LOAD_FIRST = frozenset({"brrainz.harmony"})


def _write_modsconfig(tree: ET.ElementTree) -> None:
    ET.indent(tree, space="  ")
    tree.write(MODSCONFIG_PATH, encoding="utf-8", xml_declaration=True)


def _get_active_package_ids() -> list[str]:
    """Return ordered list of active packageIds from ModsConfig.xml."""
    if not MODSCONFIG_PATH.exists():
        return []
    _, active_mods = _read_modsconfig()
    return [li.text.strip() for li in active_mods.findall("li") if li.text]


def _read_about(mod_dir: Path) -> dict:
    """Read About/About.xml from a mod folder. Returns {packageId, name}."""
    about = mod_dir / "About" / "About.xml"
    if not about.exists():
        return {"packageId": mod_dir.name.lower(), "name": mod_dir.name}
    try:
        root = SafeET.parse(about).getroot()
        pkg = root.findtext("packageId") or mod_dir.name.lower()
        name = root.findtext("name") or mod_dir.name
        return {"packageId": pkg.strip().lower(), "name": name.strip()}
    except SafeET.XML_ERRORS:
        return {"packageId": mod_dir.name.lower(), "name": mod_dir.name}


# ── HarmonyRimWorld (#106) ───────────────────────────────────────────────────
# Harmony is a regular mod many others depend on, published only on GitHub
# (and the Workshop). LSMM shows whether it is there and if a newer release
# exists; it does not install it.

HARMONY_DEFAULTS = {
    "github_repo": "pardeike/HarmonyRimWorld",
    "package_id": "brrainz.harmony",
    "mods_subdir": "HarmonyMod",
}
WORKSHOP_APP_ID = "294100"

# The newest release is asked from GitHub at most once per LSMM run, per repo,
# however often the Engine tab refreshes (loop protection).
_latest_lock = threading.Lock()
_latest_cache: dict[str, str | None] = {}


def reset_harmony_latest_cache() -> None:
    """Forget the cached GitHub answer (tests)."""
    with _latest_lock:
        _latest_cache.clear()


def harmony_latest_version(repo: str = HARMONY_DEFAULTS["github_repo"]) -> str | None:
    """Newest HarmonyRimWorld release (without a leading "v"), or None.

    One request per run: later calls, also after a failure, return the
    first answer without touching the network.
    """
    with _latest_lock:
        if repo in _latest_cache:
            return _latest_cache[repo]
        _latest_cache[repo] = None  # claimed: concurrent callers do not fetch too
    latest = fetch_github_latest_tag(repo)
    with _latest_lock:
        _latest_cache[repo] = latest
    return latest


def _about_version(about: Path) -> str | None:
    """``<modVersion>`` (or ``<version>``) from an About.xml."""
    try:
        root = SafeET.parse(about).getroot()
    except (OSError, *SafeET.XML_ERRORS):
        return None
    for tag in ("modVersion", "version"):
        text = (root.findtext(tag) or "").strip()
        if text:
            return text.lstrip("vV")
    return None


def _about_package_id(about: Path) -> str:
    try:
        return (SafeET.parse(about).getroot().findtext("packageId") or "").strip().lower()
    except (OSError, *SafeET.XML_ERRORS):
        return ""


class RimWorldEngine(BaseEngine):
    has_load_order = True
    has_script_extender = False
    has_activation_toggle = True
    supports_staging = True

    def __init__(self, profile: dict):
        super().__init__(profile)
        app_id = profile["steam_app_id"]
        subdir = profile["install_subdir"]
        steam_lib = find_library_for_app(app_id) or (Path.home() / ".local/share/Steam")
        self.game_root = steam_lib / "steamapps/common" / subdir
        self.mods_dir = self.game_root / "Mods"

    def _game_slug(self) -> str:
        return self.profile.get("slug", "rimworld")

    # ── Harmony status (#106) ─────────────────────────────────────────────────

    @property
    def harmony_config(self) -> dict:
        return {**HARMONY_DEFAULTS, **(self.profile.get("harmony") or {})}

    def _harmony_candidates(self):
        """Mod folders that may hold Harmony: the usual one first, then all others."""
        cfg = self.harmony_config
        preferred = self.mods_dir / cfg["mods_subdir"]
        yield preferred
        workshop = self.game_root.parent.parent / "workshop/content" / WORKSHOP_APP_ID
        for root in (self.mods_dir, workshop):
            try:
                children = sorted(p for p in root.iterdir() if p.is_dir())
            except OSError:
                continue
            for child in children:
                if child != preferred:
                    yield child

    def find_harmony(self) -> tuple[Path, str | None] | None:
        """``(mod folder, version)`` of an installed Harmony, or None."""
        package_id = self.harmony_config["package_id"].lower()
        for folder in self._harmony_candidates():
            about = folder / "About" / "About.xml"
            if about.is_file() and _about_package_id(about) == package_id:
                return folder, _about_version(about)
        return None

    def dependency_status(self) -> list[dict]:
        cfg = self.harmony_config
        found = self.find_harmony()
        repo = cfg["github_repo"]
        return [{
            "name": "Harmony",
            "installed": found is not None,
            "version": found[1] if found else None,
            "path": found[0] if found else None,
            "url": f"https://github.com/{repo}/releases/latest",
            "latest": lambda repo=repo: harmony_latest_version(repo),
        }]

    # ── Install ───────────────────────────────────────────────────────────────

    def install(
        self,
        archive_path: Path,
        mod_name: str | None = None,
        force: bool = False,
        nexus_meta: dict | None = None,
        fomod_files: list[tuple[str, str]] | None = None,
        staging: bool = True,
    ) -> None:
        """
        Extract archive into game_root/Mods/ (via staging if supports_staging).
        Detects mod folder (looks for About/About.xml one level deep).
        Adds the mod's packageId to ModsConfig.xml activeMods.
        """
        name = mod_name or archive_path.stem
        game_slug = self._game_slug()
        with temp_extract_dir() as tmp:
            extract(archive_path, tmp)

            mod_root = self._find_mod_root(tmp)

            about = _read_about(mod_root)
            package_id = about["packageId"]
            display_name = about["name"]
            folder_name = mod_root.name

            if not force:
                dest = self.mods_dir / folder_name
                if dest.exists():
                    manifest = load_manifest(self.game_slug)
                    if name in manifest:
                        raise ConflictError([(folder_name, name)])

            archive_cache = cache_archive(archive_path, game_slug)
            self.mods_dir.mkdir(parents=True, exist_ok=True)

            use_staging = self.supports_staging and staging
            staging_dir = None
            if use_staging:
                staging_dir = get_mod_staging_dir(game_slug, name)
                if staging_dir.exists():
                    shutil.rmtree(staging_dir)
                shutil.copytree(mod_root, staging_dir)

                old = self.mods_dir / name
                if old.is_symlink():
                    old.unlink()
                elif old.exists():
                    shutil.rmtree(old)

                link = deploy_mod_folder(game_slug, name, self.mods_dir)
                installed_files = [link / rel for rel in staged_files(game_slug, name)]
            else:
                dest = self.mods_dir / folder_name
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(mod_root, dest)
                installed_files = [f for f in dest.rglob("*") if f.is_file()]

            record_install(
                name,
                archive_path,
                installed_files,
                game_slug=game_slug,
                archive_cache=archive_cache,
                nexus_meta=nexus_meta,
                staged=use_staging,
                staging_path=staging_dir if use_staging else None,
            )

            self._activate_package(package_id)
            logger.info(f"✓ Installed: {display_name} ({package_id})")

    def _find_mod_root(self, extracted: Path) -> Path:
        """
        Find the mod root directory inside an extracted archive.
        If the archive root contains About/About.xml → use it directly.
        If there's exactly one subfolder containing About/ → use that subfolder.
        Otherwise fall back to extracted root.
        """
        if (extracted / "About" / "About.xml").exists():
            return extracted
        candidates = [p for p in extracted.iterdir() if p.is_dir()]
        if len(candidates) == 1 and (candidates[0] / "About" / "About.xml").exists():
            return candidates[0]
        return extracted

    # ── Uninstall ─────────────────────────────────────────────────────────────

    def uninstall(self, mod_name: str) -> None:
        game_slug = self._game_slug()
        entry = load_manifest(self.game_slug).get(mod_name)
        if not entry:
            # Untracked mod directory
            mod_dir = self.mods_dir / mod_name
            if mod_dir.exists():
                pkg_id = _read_about(mod_dir)["packageId"]
                if mod_dir.is_symlink():
                    mod_dir.unlink()
                else:
                    shutil.rmtree(mod_dir)
                self._deactivate_package(pkg_id)
                logger.info(f"✓ Removed untracked: {mod_name}")
            else:
                logger.warning(f"Not tracked: {mod_name}")
            return

        if is_staged(game_slug, mod_name):
            link = self.mods_dir / mod_name
            # Get packageId before removing
            pkg_id = None
            if link.exists():
                pkg_id = _read_about(link)["packageId"]
            if link.is_symlink():
                link.unlink()
            elif link.is_dir():
                shutil.rmtree(link)
            remove_staged_mod(game_slug, mod_name)
            if pkg_id:
                self._deactivate_package(pkg_id)
            remove_from_manifest(mod_name, self.game_slug)
            logger.info(f"✓ Uninstalled: {mod_name}")
            return

        failed: list[str] = []
        deleted_dirs: set[Path] = set()
        for f_str in entry.get("files", []):
            top = self._top_dir_in_mods(Path(f_str))
            if top is not None:
                deleted_dirs.add(top)
        # Read packageIds before deleting: About.xml is gone afterwards.
        package_ids = {_read_about(d)["packageId"] for d in deleted_dirs}

        for f_str in entry.get("files", []):
            f = Path(f_str)
            try:
                if f.exists():
                    f.unlink()
            except OSError as e:
                logger.warning("Could not remove %s: %s", f, e)
                failed.append(f_str)

        if not failed:
            for d in deleted_dirs:
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True)

        for pkg_id in package_ids:
            self._deactivate_package(pkg_id)

        if failed:
            logger.warning("Partial uninstall of %s — %d file(s) not removed: %s",
                           mod_name, len(failed), failed)
        else:
            remove_from_manifest(mod_name, self.game_slug)
            logger.info(f"✓ Uninstalled: {mod_name}")

    # ── List ─────────────────────────────────────────────────────────────────

    def list_mods(self) -> list[dict]:
        active_ids = set(_get_active_package_ids())
        result = []

        if not self.mods_dir.exists():
            return result

        manifest = load_manifest(self.game_slug)
        game_slug = self._game_slug()

        # Tracked mods first
        tracked_dirs: set[str] = set()
        for mod_name, entry in manifest.items():
            if entry.get("game") not in (None, game_slug):
                continue
            mod_dir = self._mod_dir_for(mod_name, entry)
            if mod_dir is None:
                continue
            tracked_dirs.add(mod_dir.name)
            about = _read_about(mod_dir) if mod_dir.exists() else {"packageId": mod_dir.name.lower(), "name": mod_name}
            active = about["packageId"] in active_ids
            result.append({
                "name": mod_name, "display": about["name"],
                "packageId": about["packageId"], "active": active, "plugins": [],
                "kind": "mod", "nexus": entry.get("nexus"),
            })

        # Untracked mods in Mods/ dir
        for mod_dir in sorted(self.mods_dir.iterdir()):
            if not mod_dir.is_dir() or mod_dir.name in tracked_dirs:
                continue
            about = _read_about(mod_dir)
            active = about["packageId"] in active_ids
            result.append({
                "name": mod_dir.name, "display": about["name"],
                "packageId": about["packageId"], "active": active, "plugins": [], "kind": "mod",
                "untracked": True,
            })

        return result

    # ── Load order ────────────────────────────────────────────────────────────

    def get_load_order(self) -> list[str]:
        """Return ordered list of active mod package IDs."""
        return _get_active_package_ids()

    def set_load_order(self, order: list[str]) -> None:
        """Write new activeMods order to ModsConfig.xml."""
        if not MODSCONFIG_PATH.exists():
            return
        tree, active_mods = _read_modsconfig()
        for li in list(active_mods):
            active_mods.remove(li)
        for pkg_id in order:
            li = ET.SubElement(active_mods, "li")
            li.text = pkg_id
        _write_modsconfig(tree)

    # ── Activation ────────────────────────────────────────────────────────────

    def enable_mod(self, mod_name: str) -> None:
        pkg_id = self._package_id_for(mod_name)
        if pkg_id:
            self._activate_package(pkg_id)
            logger.info(f"✓ enabled: {mod_name}")

    def disable_mod(self, mod_name: str) -> None:
        pkg_id = self._package_id_for(mod_name)
        if pkg_id:
            self._deactivate_package(pkg_id)
            logger.info(f"✓ disabled: {mod_name}")

    def set_mods_active(
        self, mod_names: list[str], active: bool, on_progress=None,
    ) -> dict[str, Exception]:
        """Toggle several mods with one read and one write of ModsConfig.xml.

        When enabling, Harmony goes in front of the newly added mods, since
        nearly every mod needs it loaded first.
        """
        failures: dict[str, Exception] = {}
        ids: list[str] = []
        for name in mod_names:
            try:
                pkg_id = self._package_id_for(name)
            except Exception as error:  # noqa: BLE001 - reported per mod
                failures[name] = error
                continue
            if pkg_id:
                ids.append(pkg_id)
        if not ids or not MODSCONFIG_PATH.exists():
            return failures
        try:
            tree, active_mods = _read_modsconfig()
            wanted = {pkg.lower() for pkg in ids}
            if active:
                existing = {li.text.strip().lower() for li in active_mods.findall("li") if li.text}
                ids.sort(key=lambda pkg: pkg.lower() not in _LOAD_FIRST)
                for pkg in ids:
                    if pkg.lower() not in existing:
                        li = ET.SubElement(active_mods, "li")
                        li.text = pkg
                        existing.add(pkg.lower())
            else:
                for li in list(active_mods.findall("li")):
                    if li.text and li.text.strip().lower() in wanted:
                        active_mods.remove(li)
            _write_modsconfig(tree)
        except Exception as error:  # noqa: BLE001 - the whole batch failed
            for name in mod_names:
                failures.setdefault(name, error)
            return failures
        logger.info(f"✓ {'enabled' if active else 'disabled'}: {len(ids)} mods")
        if on_progress:
            on_progress(len(mod_names), len(mod_names))
        return failures

    def _package_id_for(self, mod_name: str) -> str | None:
        """Resolve mod_name → packageId via manifest or Mods/ scan."""
        manifest = load_manifest(self.game_slug)
        game_slug = self._game_slug()
        entry = manifest.get(mod_name)
        if entry and entry.get("game") in (None, game_slug):
            mod_dir = self._mod_dir_for(mod_name, entry)
            if mod_dir is not None:
                return _read_about(mod_dir)["packageId"]
        # Fallback: scan Mods/ by name
        candidate = self.mods_dir / mod_name
        if candidate.exists():
            return _read_about(candidate)["packageId"]
        return None

    def _top_dir_in_mods(self, path: Path) -> Path | None:
        """Return the Mods/<folder> that contains path, or None if outside Mods/."""
        for base in (self.mods_dir, self.mods_dir.resolve()):
            try:
                rel = path.relative_to(base)
            except ValueError:
                continue
            if rel.parts:
                return self.mods_dir / rel.parts[0]
        return None

    def _mod_dir_for(self, mod_name: str, entry: dict) -> Path | None:
        """Locate a tracked mod's folder in Mods/.

        Staged mods are deployed as Mods/<mod_name> symlinks, while their
        manifest files point into the staging area, so check that first.
        """
        if is_staged(self._game_slug(), mod_name):
            return self.mods_dir / mod_name
        for f_str in entry.get("files", []):
            top = self._top_dir_in_mods(Path(f_str))
            if top is not None:
                return top
        return None

    def _activate_package(self, package_id: str) -> None:
        if not MODSCONFIG_PATH.exists():
            return
        tree, active_mods = _read_modsconfig()
        existing = [li.text.strip().lower() for li in active_mods.findall("li") if li.text]
        if package_id.lower() not in existing:
            li = ET.SubElement(active_mods, "li")
            li.text = package_id
            _write_modsconfig(tree)

    def _deactivate_package(self, package_id: str) -> None:
        if not MODSCONFIG_PATH.exists():
            return
        tree, active_mods = _read_modsconfig()
        for li in list(active_mods.findall("li")):
            if li.text and li.text.strip().lower() == package_id.lower():
                active_mods.remove(li)
        _write_modsconfig(tree)
