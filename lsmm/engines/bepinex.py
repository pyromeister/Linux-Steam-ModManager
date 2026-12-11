"""
BepInEx engine plugin — Unity games using the BepInEx mod framework.
Games: The Planet Crafter, Valheim, etc.
Capabilities: install/uninstall, activation toggle (renames .dll ↔ .dll.disabled),
              automatic BepInEx download + install from GitHub releases.
No load order (BepInEx handles plugin ordering internally).
"""

import json
import logging
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path


from lsmm.core import net
from lsmm.core.limits import MAX_FRAMEWORK_DOWNLOAD
from lsmm.engines.base import BaseEngine
from lsmm.core.config import find_library_for_app
from lsmm.core.installer import (
    ConflictError,
    cache_archive,
    check_conflicts,
    extract,
    install_files,
    load_manifest,
    record_install,
    remove_from_manifest,
    safe_archive_member_path,
    safe_extract_zip,
    temp_extract_dir,
)
from lsmm.core.staging import (
    deploy_mod_folder,
    get_mod_staging_dir,
    is_folder_deployed,
    is_staged,
    remove_staged_mod,
    staged_files,
    undeploy_mod_folder,
)

DLL_EXT = ".dll"
BEPINEX_API = "https://api.github.com/repos/BepInEx/BepInEx/releases/latest"
USER_AGENT = "linux-mod-manager/1.0"

logger = logging.getLogger(__name__)


class BepInExEngine(BaseEngine):
    has_load_order = False
    has_script_extender = False
    has_activation_toggle = True
    has_framework_setup = True
    supports_staging = True
    framework_name = "BepInEx"
    # Windows BepInEx loads through Doorstop's winhttp.dll proxy (#34).
    wine_dll_overrides = ("winhttp",)

    def __init__(self, profile: dict):
        super().__init__(profile)
        app_id = profile["steam_app_id"]
        subdir = profile["install_subdir"]
        steam_lib = find_library_for_app(app_id) or (Path.home() / ".local/share/Steam")
        self.game_root = steam_lib / "steamapps/common" / subdir
        bepinex_cfg = profile.get("bepinex", {})
        plugins_rel = bepinex_cfg.get("plugins_dir", "BepInEx/plugins")
        self.plugins_dir = self.game_root / plugins_rel
        # proton=True → Windows BepInEx build, winhttp.dll doorstop via Proton
        # proton=False (default) → Linux native build, run_bepinex.sh + libdoorstop.so
        self._proton = profile.get("proton", False)
        if self._proton:
            self._bepinex_build = bepinex_cfg.get("build", "win_x64")
        else:
            self._bepinex_build = bepinex_cfg.get("build", "linux_x64")

    @property
    def framework_config(self) -> dict:
        return self.profile.get("bepinex", {})

    def is_framework_installed(self) -> bool:
        """True if BepInEx core is present in the game root."""
        return (self.game_root / "BepInEx" / "core").exists()

    def setup_launch(self) -> str:
        """
        Return the Steam launch option required to activate BepInEx.
        For Proton games: WINEDLLOVERRIDES env var (winhttp.dll doorstop).
        For native Linux: run_bepinex.sh wrapper (libdoorstop.so).
        Also makes run_bepinex.sh executable when applicable.
        Raises RuntimeError if BepInEx is not installed.
        """
        if not self.is_framework_installed():
            raise RuntimeError("BepInEx is not installed — install it first")

        if self._proton:
            # Proton: winhttp.dll doorstop, no script needed
            return 'WINEDLLOVERRIDES="winhttp=n,b" %command%'
        else:
            # Native Linux: run_bepinex.sh wrapper
            import stat
            launch_script = self.game_root / "run_bepinex.sh"
            if not launch_script.exists():
                raise RuntimeError("run_bepinex.sh not found — reinstall BepInEx")
            mode = launch_script.stat().st_mode
            launch_script.chmod(mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
            return f'"{launch_script}" %command%'

    def verify(self) -> list[str]:
        warnings = []
        if not self.game_root.exists():
            warnings.append(f"Game not found: {self.game_root}")
        if not self.is_framework_installed():
            warnings.append("BepInEx not installed — use 'Setup BepInEx' to install it")
        elif not self._proton and not (self.game_root / "run_bepinex.sh").exists():
            warnings.append("run_bepinex.sh missing — reinstall BepInEx")
        return warnings

    # ── BepInEx auto-install ──────────────────────────────────────────────────

    def setup_framework(self, on_progress=None) -> str:
        """
        Download the latest BepInEx release from GitHub and extract it to game_root.
        Calls on_progress(downloaded_bytes, total_bytes) during download.
        Returns the installed version string.
        Raises RuntimeError on any failure.
        """
        logger.info("Fetching latest BepInEx release info from GitHub...")
        req = urllib.request.Request(
            BEPINEX_API,
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        )
        try:
            with net.urlopen(req, timeout=15) as resp:
                release = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"GitHub API error {e.code}: {e.read().decode(errors='replace')}") from e

        version = release.get("tag_name", "unknown")
        assets = release.get("assets", [])

        # Find the right platform asset
        build = self._bepinex_build
        asset = next(
            (a for a in assets if build in a["name"] and a["name"].endswith(".zip")),
            None,
        )
        if asset is None:
            available = [a["name"] for a in assets]
            raise RuntimeError(
                f"No asset matching '{build}' in release {version}. "
                f"Available: {', '.join(available)}"
            )

        dl_url = asset["browser_download_url"]
        filename = asset["name"]
        tmp_file = tempfile.NamedTemporaryFile(
            prefix="lsmm_bepinex_",
            suffix=f"_{Path(filename).name}",
            delete=False,
        )
        tmp_zip = Path(tmp_file.name)
        tmp_file.close()

        try:
            logger.info(f"Downloading {filename} ({version})...")
            dl_req = urllib.request.Request(dl_url, headers={"User-Agent": USER_AGENT})
            with net.urlopen(dl_req, timeout=60) as resp:
                with tmp_zip.open("wb") as f:
                    net.stream_to_file(
                        resp, f, max_bytes=MAX_FRAMEWORK_DOWNLOAD, on_progress=on_progress
                    )

            logger.info(f"Extracting to {self.game_root}...")
            self.game_root.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(tmp_zip) as z:
                members = z.namelist()
                safe_extract_zip(z, self.game_root)

            # Track in manifest so it can be uninstalled like any other mod
            installed_files = [
                safe_archive_member_path(self.game_root, m)
                for m in members
                if not m.endswith(("/", "\\"))  # skip directory entries
            ]
            game_slug = self.profile.get("slug")
            record_install(
                "BepInEx",
                tmp_zip,
                installed_files,
                game_slug=game_slug,
                nexus_meta={"source": "github", "version": version},
            )
        finally:
            tmp_zip.unlink(missing_ok=True)

        logger.info(f"✓ BepInEx {version} installed to {self.game_root}")
        self.ensure_wine_dll_overrides()
        return version

    # ── Install ──────────────────────────────────────────────────────────────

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
        Install a mod archive. Archive layout detection:
          - Contains BepInEx/ at root → install relative to game_root (no staging)
          - Otherwise → stage + folder symlink in BepInEx/plugins/
        Raises ConflictError if files conflict with another tracked mod (unless force=True).
        """
        name = mod_name or archive_path.stem
        game_slug = self.profile.get("slug")
        with temp_extract_dir() as tmp:
            logger.info(f"Extracting {archive_path.name}...")
            extract(archive_path, tmp)

            top_names = {p.name.lower(): p for p in tmp.iterdir()}
            if "bepinex" in top_names:
                # Archive has BepInEx/ structure → install relative to game root (no staging)
                dest_root = self.game_root
                src_root = tmp

                if not force:
                    conflicts = check_conflicts(tmp, dest_root, load_manifest(self.game_slug), name)
                    if conflicts:
                        raise ConflictError(conflicts)

                archive_cache = cache_archive(archive_path, game_slug)
                self.plugins_dir.mkdir(parents=True, exist_ok=True)

                logger.info("Installing files...")
                installed, backups = install_files(src_root, dest_root, game_slug, name)
                record_install(name, archive_path, installed, game_slug=game_slug,
                               archive_cache=archive_cache, backups=backups,
                               nexus_meta=nexus_meta)
                self.ensure_wine_dll_overrides()
            else:
                # Flat archive → stage + folder symlink in plugins_dir
                src_root = tmp

                if not force:
                    conflicts = check_conflicts(tmp, self.plugins_dir, load_manifest(self.game_slug), name)
                    if conflicts:
                        raise ConflictError(conflicts)

                archive_cache = cache_archive(archive_path, game_slug)
                self.plugins_dir.mkdir(parents=True, exist_ok=True)

                if self.supports_staging and staging:
                    logger.info("Staging files...")
                    staging_dir = get_mod_staging_dir(game_slug, name)
                    if staging_dir.exists():
                        shutil.rmtree(staging_dir)
                    shutil.copytree(src_root, staging_dir)

                    old = self.plugins_dir / name
                    if old.is_symlink():
                        old.unlink()
                    elif old.exists():
                        shutil.rmtree(old)

                    link = deploy_mod_folder(game_slug, name, self.plugins_dir)
                    installed = [link / rel for rel in staged_files(game_slug, name)]
                    record_install(name, archive_path, installed, game_slug=game_slug,
                                   archive_cache=archive_cache, nexus_meta=nexus_meta)
                else:
                    logger.info("Installing files...")
                    installed, backups = install_files(
                        src_root, self.plugins_dir, game_slug, name
                    )
                    record_install(name, archive_path, installed, game_slug=game_slug,
                                   archive_cache=archive_cache, backups=backups,
                                   nexus_meta=nexus_meta)

        logger.info(f"✓ Installed: {name}")

    # ── Uninstall ────────────────────────────────────────────────────────────

    def _uninstall_framework_untracked(self) -> None:
        bepinex_dir = self.game_root / "BepInEx"
        if bepinex_dir.exists():
            shutil.rmtree(bepinex_dir)
        for name in ("run_bepinex.sh", "doorstop_config.ini",
                     "libdoorstop.so", "winhttp.dll"):
            p = self.game_root / name
            if p.exists():
                p.unlink()
        logger.info("✓ Removed untracked BepInEx")

    def uninstall(self, mod_name: str) -> None:
        self._uninstall_mod(mod_name)
        if mod_name in ("BepInEx", self.framework_name,) and not self.is_framework_installed():
            # The proxy DLL is gone: its override would only confuse Wine (#34).
            self.remove_wine_dll_overrides()

    def _uninstall_mod(self, mod_name: str) -> None:
        game_slug = self.profile.get("slug")
        entry = load_manifest(self.game_slug).get(mod_name)
        if not entry:
            if mod_name in ("BepInEx", self.framework_name):
                self._uninstall_framework_untracked()
                return
            # Untracked DLL in plugins_dir
            for suffix in (DLL_EXT, DLL_EXT + ".disabled"):
                candidate = self.plugins_dir / f"{mod_name}{suffix}"
                if candidate.exists():
                    candidate.unlink()
                    logger.info(f"✓ Removed untracked: {candidate.name}")
                    return
            logger.warning(f"Not installed: {mod_name}")
            return

        if is_staged(game_slug, mod_name):
            link = self.plugins_dir / mod_name
            if link.is_symlink():
                link.unlink()
            elif link.is_dir():
                shutil.rmtree(link)
            remove_staged_mod(game_slug, mod_name)
            remove_from_manifest(mod_name, self.game_slug)
            logger.info(f"✓ Uninstalled: {mod_name}")
            return

        failed: list[str] = []
        backups = entry.get("backups", {})
        for f_str in entry.get("files", []):
            f = Path(f_str)
            bak_str = backups.get(f_str)
            try:
                if bak_str:
                    bak = Path(bak_str)
                    if bak.exists():
                        f.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(bak, f)
                        bak.unlink()
                else:
                    disabled = Path(f_str + ".disabled")
                    if f.exists():
                        f.unlink()
                    elif disabled.exists():
                        disabled.unlink()
            except OSError as e:
                logger.warning("Could not remove %s: %s", f, e)
                failed.append(f_str)
            # Remove empty parent directories up to plugins_dir
            try:
                parent = f.parent
                while parent != self.plugins_dir and parent.exists() and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
            except Exception:
                pass

        if failed:
            logger.warning("Partial uninstall of %s — %d file(s) not removed: %s",
                           mod_name, len(failed), failed)
        else:
            remove_from_manifest(mod_name, self.game_slug)
            logger.info(f"✓ Uninstalled: {mod_name}")

    # ── List ─────────────────────────────────────────────────────────────────

    def list_mods(self) -> list[dict]:
        game_slug = self.profile.get("slug")
        manifest = load_manifest(self.game_slug)
        result = []
        tracked_dll_names: set[str] = set()

        for name, entry in manifest.items():
            entry_game = entry.get("game")
            if entry_game is not None and entry_game != game_slug:
                continue

            files = entry.get("files", [])
            if is_staged(game_slug, name):
                active = is_folder_deployed(game_slug, name, self.plugins_dir)
            else:
                # Active = no tracked .dll is currently renamed to .dll.disabled
                active = True
                for f_str in files:
                    p = Path(f_str)
                    if p.suffix.lower() == DLL_EXT:
                        tracked_dll_names.add(p.name)
                        if not p.exists() and Path(f_str + ".disabled").exists():
                            active = False

            # BepInEx itself gets a special "framework" kind
            kind = "framework" if name == "BepInEx" else "mod"
            result.append({"name": name, "active": active, "plugins": [], "kind": kind, "nexus": entry.get("nexus")})

        # If BepInEx is installed on disk but not in manifest, show it as untracked
        bepinex_tracked = any(e.get("name") == "BepInEx" or n == "BepInEx"
                              for n, e in manifest.items()
                              if e.get("game") in (None, game_slug))
        if not bepinex_tracked and self.is_framework_installed():
            result.insert(0, {
                "name": "BepInEx",
                "active": True,
                "plugins": [],
                "kind": "framework",
                "untracked": True,
            })

        # Show untracked DLLs found in plugins_dir (manually dropped in)
        if self.plugins_dir.exists():
            for dll in sorted(self.plugins_dir.glob(f"*{DLL_EXT}")):
                if dll.name not in tracked_dll_names:
                    result.append({"name": dll.stem, "active": True, "plugins": [], "kind": "se_plugin"})
            # ...and untracked DLLs the user disabled, so they can be re-enabled
            for disabled in sorted(self.plugins_dir.glob(f"*{DLL_EXT}.disabled")):
                dll_name = disabled.name[: -len(".disabled")]
                if dll_name not in tracked_dll_names and not (self.plugins_dir / dll_name).exists():
                    result.append({"name": Path(dll_name).stem, "active": False, "plugins": [],
                                   "kind": "se_plugin"})

        return result

    # ── Activation ───────────────────────────────────────────────────────────

    def enable_mod(self, mod_name: str) -> None:
        game_slug = self.profile.get("slug")
        if is_staged(game_slug, mod_name):
            deploy_mod_folder(game_slug, mod_name, self.plugins_dir)
            logger.info(f"✓ enabled: {mod_name}")
            return
        manifest = load_manifest(self.game_slug)
        if mod_name not in manifest:
            # Untracked DLL — locate by stem in plugins_dir
            disabled = self.plugins_dir / f"{mod_name}{DLL_EXT}.disabled"
            if disabled.exists():
                disabled.rename(self.plugins_dir / f"{mod_name}{DLL_EXT}")
            return
        for f_str in manifest[mod_name].get("files", []):
            if Path(f_str).suffix.lower() == DLL_EXT:
                disabled = Path(f_str + ".disabled")
                if disabled.exists():
                    disabled.rename(Path(f_str))
        logger.info(f"✓ enabled: {mod_name}")

    def disable_mod(self, mod_name: str) -> None:
        game_slug = self.profile.get("slug")
        if is_staged(game_slug, mod_name):
            undeploy_mod_folder(game_slug, mod_name, self.plugins_dir)
            logger.info(f"✓ disabled: {mod_name}")
            return
        manifest = load_manifest(self.game_slug)
        if mod_name not in manifest:
            # Untracked DLL — locate by stem in plugins_dir
            dll = self.plugins_dir / f"{mod_name}{DLL_EXT}"
            if dll.exists():
                dll.rename(self.plugins_dir / f"{mod_name}{DLL_EXT}.disabled")
            return
        for f_str in manifest[mod_name].get("files", []):
            p = Path(f_str)
            if p.suffix.lower() == DLL_EXT and p.exists():
                p.rename(Path(f_str + ".disabled"))
        logger.info(f"✓ disabled: {mod_name}")
