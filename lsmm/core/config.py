"""
Path resolver — generic, reads game profile from games/*.json.
No hardcoded game paths. All paths derived from Steam layout + profile.
"""

import json
import os
import re
import sys
import time
from importlib.resources import files as _pkg_files
from pathlib import Path

GAMES_DIR = Path(str(_pkg_files("lsmm").joinpath("games")))
USER_GAMES_DIR = Path.home() / ".config/linux-mod-manager/games"
APP_CONFIG_PATH = Path.home() / ".config/linux-mod-manager/config.json"
ARCHIVES_DIR = Path.home() / ".local/share/linux-mod-manager/archives"
BACKUPS_DIR = Path.home() / ".local/share/linux-mod-manager/backups"
MANIFEST_PATH = Path.home() / ".local/share/linux-mod-manager/installed_mods.json"
STAGING_ROOT = Path.home() / ".local/share/lsmm/staging"
LOG_PATH = Path.home() / ".local/state/linux-mod-manager/lsmm.log"

# Known Steam data dir locations, checked in order of preference
_STEAM_CANDIDATES = [
    Path.home() / ".local/share/Steam",                            # native / .deb / .rpm
    Path.home() / ".var/app/com.valvesoftware.Steam/data/Steam",  # Flatpak
    Path.home() / "snap/steam/common/.local/share/Steam",         # Snap
]


# ── App config (persists user choices across sessions) ────────────────────────

def _load_app_config() -> dict:
    if APP_CONFIG_PATH.exists():
        try:
            return json.loads(APP_CONFIG_PATH.read_text())
        except Exception:
            return {}
    return {}


def _save_app_config(data: dict) -> None:
    APP_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    APP_CONFIG_PATH.write_text(json.dumps(data, indent=2))
    os.chmod(APP_CONFIG_PATH, 0o600)


def save_steam_root(path: Path) -> None:
    """Persist the user-chosen Steam root to app config."""
    config = _load_app_config()
    config["steam_root"] = str(path)
    _save_app_config(config)


def get_update_snooze() -> dict | None:
    return _load_app_config().get("update_snooze")


def set_update_snooze(days: int | None, version: str) -> None:
    """Snooze update notification. days=None means permanent for this version."""
    config = _load_app_config()
    until = None if days is None else time.time() + days * 86400
    config["update_snooze"] = {"until": until, "version": version}
    _save_app_config(config)


def is_update_snoozed(version: str) -> bool:
    snooze = _load_app_config().get("update_snooze")
    if not snooze or snooze.get("version") != version:
        return False
    until = snooze.get("until")
    return True if until is None else time.time() < until


def get_check_updates_on_launch() -> bool:
    return _load_app_config().get("check_updates_on_launch", True)


def save_check_updates_on_launch(enabled: bool) -> None:
    config = _load_app_config()
    config["check_updates_on_launch"] = enabled
    _save_app_config(config)


APPEARANCES = ("dark", "light", "system")


def get_appearance() -> str:
    """Colour scheme of the app: dark (default), light or follow the system."""
    value = _load_app_config().get("appearance", "dark")
    return value if value in APPEARANCES else "dark"


def save_appearance(value: str) -> None:
    if value not in APPEARANCES:
        raise ValueError(f"Unknown appearance: {value}")
    config = _load_app_config()
    config["appearance"] = value
    _save_app_config(config)


def get_download_game_art() -> bool:
    """Fetch Steam art that is missing from the local Steam cache (#156)."""
    return _load_app_config().get("download_game_art", True)


def save_download_game_art(enabled: bool) -> None:
    config = _load_app_config()
    config["download_game_art"] = enabled
    _save_app_config(config)


def get_game_accent() -> bool:
    """Use a colour from the game's Steam art as the app accent (#154)."""
    return bool(_load_app_config().get("game_accent", True))


def save_game_accent(enabled: bool) -> None:
    config = _load_app_config()
    config["game_accent"] = bool(enabled)
    _save_app_config(config)


def get_path_overrides(app_id: str) -> dict:
    return _load_app_config().get("path_overrides", {}).get(str(app_id), {})


def save_path_overrides(app_id: str, overrides: dict) -> None:
    config = _load_app_config()
    po = config.setdefault("path_overrides", {})
    if overrides:
        po[str(app_id)] = overrides
    else:
        po.pop(str(app_id), None)
    _save_app_config(config)


def get_se_installed_version(game_slug: str) -> str | None:
    return _load_app_config().get("se_versions", {}).get(game_slug)


def save_se_installed_version(game_slug: str, version: str) -> None:
    config = _load_app_config()
    config.setdefault("se_versions", {})[game_slug] = version
    _save_app_config(config)


def clear_se_installed_version(game_slug: str) -> None:
    config = _load_app_config()
    config.get("se_versions", {}).pop(game_slug, None)
    _save_app_config(config)


def get_nexus_api_key() -> str | None:
    return _load_app_config().get("nexus_api_key")


def save_nexus_api_key(key: str) -> None:
    config = _load_app_config()
    config["nexus_api_key"] = key.strip()
    _save_app_config(config)


# ── Steam root detection ──────────────────────────────────────────────────────

def get_steam_candidates() -> list[Path]:
    """All auto-detectable Steam data directories present on this system."""
    return [c for c in _STEAM_CANDIDATES if (c / "steamapps").exists()]


def get_steam_root() -> Path | None:
    """
    Return the Steam data directory to use, or None if ambiguous / not found.

    Priority:
      1. Saved config  (validated: steamapps must still exist)
      2. Auto-detected (only when exactly one candidate is found)
      3. None          (0 or 2+ candidates, no saved config) → caller must prompt
    """
    config = _load_app_config()
    if "steam_root" in config:
        saved = Path(config["steam_root"])
        if (saved / "steamapps").exists():
            return saved
        # Saved path no longer valid — drop it and re-detect
        del config["steam_root"]
        _save_app_config(config)

    candidates = get_steam_candidates()
    if len(candidates) == 1:
        return candidates[0]
    return None  # 0 or multiple — GUI must ask the user


def _parse_library_paths(vdf_path: Path) -> list[Path]:
    """Extract all 'path' values from libraryfolders.vdf (regex, no full VDF parser needed)."""
    if not vdf_path.exists():
        return []
    content = vdf_path.read_text(encoding="utf-8", errors="replace")
    return [Path(p) for p in re.findall(r'"path"\s+"([^"]+)"', content) if Path(p).is_absolute()]


def get_all_library_paths(steam_root: Path | None = None) -> list[Path]:
    """Return all Steam library paths from libraryfolders.vdf, including SD card libraries.
    Pass steam_root to avoid a redundant filesystem scan; omit to auto-detect."""
    root = steam_root if steam_root is not None else get_steam_root()
    if root is None:
        return []
    return _parse_library_paths(root / "steamapps/libraryfolders.vdf")


def is_microsd_path(path: Path) -> bool:
    """Return True if path is on a removable SD card (mounted under /run/media/)."""
    try:
        return path.parts[1:3] == ("run", "media")
    except (AttributeError, TypeError):
        return False


def find_library_for_app(app_id: str | int) -> Path | None:
    """
    Return the Steam library folder that contains the given app ID,
    detected via appmanifest_{app_id}.acf presence.
    Searches all libraries listed in libraryfolders.vdf, including SD card libraries.
    Falls back to the Steam root itself if no manifest found.
    """
    steam_root = get_steam_root()
    if steam_root is None:
        return None

    libraries = get_all_library_paths(steam_root) or [steam_root]

    for lib in libraries:
        if (lib / f"steamapps/appmanifest_{app_id}.acf").exists():
            return lib

    return steam_root  # game not found in any library — fall back to root


def set_steam_launch_option(steam_root: Path, app_id: str | int, option: str) -> bool:
    """Write LaunchOptions for app_id into every localconfig.vdf under steam_root/userdata/.
    Returns True if at least one file was updated.

    option is the plain launch option (e.g. '"/path/run_bepinex.sh" %command%');
    quotes and backslashes are escaped for the KeyValues format here.
    """
    userdata = steam_root / "userdata"
    if not userdata.exists():
        return False
    option = option.replace("\\", "\\\\").replace('"', '\\"')
    updated = False
    for lc in userdata.glob("*/config/localconfig.vdf"):
        try:
            original = lc.read_text(encoding="utf-8", errors="replace")
            patched = _patch_launch_option(original, str(app_id), option)
            if patched != original:
                lc.write_text(patched, encoding="utf-8")
                updated = True
        except Exception:
            pass
    return updated


def _patch_launch_option(content: str, app_id: str, option: str) -> str:
    """Update or insert LaunchOptions for app_id inside a localconfig.vdf string."""
    lines = content.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip() == f'"{app_id}"' and i + 1 < len(lines) and lines[i + 1].strip() == "{":
            out.append(line)        # "app_id"
            out.append(lines[i + 1])  # {
            i += 2
            depth = 1
            lo_done = False
            while i < len(lines) and depth > 0:
                ln = lines[i]
                stripped = ln.strip()
                if stripped == "{":
                    depth += 1
                elif stripped == "}":
                    depth -= 1
                    if depth == 0:
                        if not lo_done:
                            indent = ln[: len(ln) - len(ln.lstrip())]
                            out.append(f'{indent}\t"LaunchOptions"\t\t"{option}"\n')
                        out.append(ln)
                        i += 1
                        break
                if depth > 0:
                    if '"LaunchOptions"' in stripped and not lo_done:
                        indent = ln[: len(ln) - len(ln.lstrip())]
                        out.append(f'{indent}"LaunchOptions"\t\t"{option}"\n')
                        lo_done = True
                        i += 1
                        continue
                    out.append(ln)
                i += 1
            continue
        out.append(line)
        i += 1
    return "".join(out)


def load_profile(game: str) -> dict:
    """Load game profile — user override (~/.config/linux-mod-manager/games/) takes precedence."""
    user_path = USER_GAMES_DIR / f"{game}.json"
    if user_path.exists():
        return json.loads(user_path.read_text())
    path = GAMES_DIR / f"{game}.json"
    if not path.exists():
        available = [p.stem for p in GAMES_DIR.glob("*.json")]
        raise FileNotFoundError(
            f"No profile for '{game}'. Available: {', '.join(available)}"
        )
    return json.loads(path.read_text())


class GamePaths:
    """Resolves all relevant paths for a game from its profile."""

    def __init__(self, profile: dict):
        self.profile = profile
        app_id = profile["steam_app_id"]
        subdir = profile["install_subdir"]

        steam_lib = find_library_for_app(app_id) or (Path.home() / ".local/share/Steam")
        self.game_root = steam_lib / "steamapps/common" / subdir
        self.on_microsd: bool = is_microsd_path(steam_lib)
        self.data_dir = self.game_root / "Data"
        self.proton_prefix = steam_lib / f"steamapps/compatdata/{app_id}/pfx"
        self.drive_c = self.proton_prefix / "drive_c"

        # Script extender
        se = profile.get("script_extender")
        self.script_extender = se
        if se:
            self.se_loader = self.game_root / se["loader_exe"]
            self.se_plugins_dir = self.game_root / se["plugins_dir"]
        else:
            self.se_loader = None
            self.se_plugins_dir = None

        # Apply user path overrides (persisted per app_id)
        ov = get_path_overrides(str(app_id))
        if ov.get("game_root"):
            self.game_root = Path(ov["game_root"])
            self.data_dir = self.game_root / "Data"
        if ov.get("data_dir"):
            self.data_dir = Path(ov["data_dir"])
        if ov.get("proton_prefix"):
            self.proton_prefix = Path(ov["proton_prefix"])
            self.drive_c = self.proton_prefix / "drive_c"
        if se:
            if ov.get("se_loader"):
                self.se_loader = Path(ov["se_loader"])
            if ov.get("se_plugins_dir"):
                self.se_plugins_dir = Path(ov["se_plugins_dir"])

    @property
    def plugins_txt(self) -> Path:
        """Plugins.txt — in Proton AppData (Bethesda games)."""
        name = self.profile.get("appdata_name") or self.profile["name"]
        return (
            self.drive_c
            / "users/steamuser/AppData/Local"
            / name
            / "Plugins.txt"
        )

    @property
    def custom_ini(self) -> Path:
        """StarfieldCustom.ini (or equivalent) in Proton My Games."""
        name = self.profile["name"]
        return (
            self.drive_c
            / "users/steamuser/Documents/My Games"
            / name
            / f"{name}Custom.ini"
        )

    def verify(self) -> list[str]:
        """Return list of warning strings for missing paths."""
        warnings = []
        if not self.game_root.exists():
            warnings.append(f"Game not found: {self.game_root}")
        if not self.data_dir.exists():
            warnings.append(f"Data dir missing: {self.data_dir}")
        if self.se_loader and not self.se_loader.exists():
            se_name = self.profile["script_extender"]["name"]
            warnings.append(f"{se_name} loader not found: {self.se_loader}")
        if self.profile.get("game_exe", "").endswith(".exe") and not self.proton_prefix.exists():
            warnings.append(f"Proton prefix missing — launch {self.profile['name']} in Steam first")
        if self.on_microsd:
            warnings.append("Game is on microSD card — may cause slow load times or issues if card is removed")
        return warnings


# Case normalization map — Linux-only (ext4 is case-sensitive, Windows NTFS is not)
# Mods packed on Windows ship wrong-cased dirs that silently fail on Linux.
CANONICAL_DIR_NAMES: dict[str, str] = {
    "interface": "Interface",
    "textures": "Textures",
    "scripts": "Scripts",
    "meshes": "Meshes",
    "sound": "Sound",
    "music": "Music",
    "video": None,  # vanilla Starfield uses lowercase — do NOT normalize it
    "sfse": "SFSE",
    "skse": "SKSE",
    "f4se": "F4SE",
    "plugins": "Plugins",  # inside SFSE/SKSE/F4SE dirs
}


def normalize_dir_name(name: str) -> str | None:
    """
    Return canonical casing for a known directory name.
    Returns None if name should not be renamed (e.g. vanilla 'video').
    Returns the input unchanged if it's not in the map.
    """
    if sys.platform == "win32":
        return name  # NTFS is case-insensitive, no fix needed
    lower = name.lower()
    if lower in CANONICAL_DIR_NAMES:
        canonical = CANONICAL_DIR_NAMES[lower]
        return canonical if canonical is not None else name
    return name
