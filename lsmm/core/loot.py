"""LOOT integration — detect and invoke LOOT for Bethesda load order sorting."""

import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from lsmm.core.proton import _in_flatpak


logger = logging.getLogger(__name__)

_LOOT_FLATPAK_ID = "io.github.loot.loot"
LOOT_WEBSITE = "https://loot.github.io/"
FLATHUB_REPO = "https://dl.flathub.org/repo/flathub.flatpakrepo"
INSTALL_TIMEOUT = 900  # seconds; LOOT and its runtime are a few hundred MB

# How each known package manager installs Flatpak itself. LOOT is not in the
# usual distro repositories, so the way in is Flatpak + Flathub.
_PACKAGE_MANAGERS: dict[str, str] = {
    "apt": "sudo apt install flatpak",
    "dnf": "sudo dnf install flatpak",
    "pacman": "sudo pacman -S flatpak",
    "zypper": "sudo zypper install flatpak",
}

_LOOT_GAME_IDS: dict[str, str] = {
    "skyrim_se": "Skyrim Special Edition",
    "fallout4": "Fallout4",
    "starfield": "Starfield",
    "skyrim_le": "Skyrim",
    "oblivion": "Oblivion",
    "falloutnv": "FalloutNV",
    "fallout3": "Fallout3",
}


def detect_loot() -> list[str] | None:
    """Return command prefix to invoke LOOT, or None if not found.

    Inside a Flatpak sandbox, uses flatpak-spawn --host to reach host
    installations. Outside, checks native loot on PATH first, then Flatpak.
    """
    if _in_flatpak():
        result = subprocess.run(
            ["flatpak-spawn", "--host", "flatpak", "info", _LOOT_FLATPAK_ID],
            capture_output=True,
            timeout=5,
        )
        if result.returncode == 0:
            return ["flatpak-spawn", "--host", "flatpak", "run", _LOOT_FLATPAK_ID]
        return None

    if shutil.which("loot"):
        return ["loot"]
    if shutil.which("flatpak"):
        result = subprocess.run(
            ["flatpak", "info", _LOOT_FLATPAK_ID],
            capture_output=True,
            timeout=5,
        )
        if result.returncode == 0:
            return ["flatpak", "run", _LOOT_FLATPAK_ID]
    return None


def loot_game_id(profile: dict) -> str | None:
    """Return LOOT game identifier for the given profile, or None if unsupported."""
    return _LOOT_GAME_IDS.get(profile.get("slug", ""))


def sort_with_loot(profile: dict, game_root: Path) -> None:
    """Run LOOT --auto-sort for the given game.

    Raises:
        RuntimeError: LOOT not installed or game not in mapping
        subprocess.CalledProcessError: LOOT exits non-zero
        subprocess.TimeoutExpired: LOOT did not exit within 120 s
    """
    cmd = detect_loot()
    if cmd is None:
        raise RuntimeError(
            "LOOT not found. Install via package manager or Flatpak (io.github.loot.loot)."
        )
    game_id = loot_game_id(profile)
    if game_id is None:
        raise RuntimeError(
            f"Game '{profile.get('name', profile.get('slug', '?'))}' not supported by LOOT."
        )
    subprocess.run(
        cmd + ["--game", game_id, "--game-path", str(game_root), "--auto-sort"],
        check=True,
        timeout=120,
    )


# ── Installing LOOT (#105) ────────────────────────────────────────────────────

@dataclass(frozen=True)
class LootInstallPlan:
    """How LSMM can help to get LOOT; see :func:`loot_install_plan`.

    kind is ``"flatpak"`` (LSMM can run the install after the user confirms),
    ``"package_manager"`` (show a command to copy) or ``"link"`` (only the
    LOOT website). ``command`` is the shell command shown to the user.
    """

    kind: str
    command: str = ""
    package_manager: str | None = None


def detect_package_manager() -> str | None:
    """First of apt / dnf / pacman / zypper found on PATH, or None."""
    for name in _PACKAGE_MANAGERS:
        if shutil.which(name):
            return name
    return None


def flatpak_available() -> bool:
    """True when ``flatpak`` can be run (on the host when LSMM is a Flatpak)."""
    return _in_flatpak() or shutil.which("flatpak") is not None


def _flatpak_install_args() -> list[str]:
    args = ["flatpak", "install", "--noninteractive", "flathub", _LOOT_FLATPAK_ID]
    return ["flatpak-spawn", "--host", *args] if _in_flatpak() else args


def loot_install_plan() -> LootInstallPlan:
    """Pick the install path from the decision tree in #105."""
    if flatpak_available():
        return LootInstallPlan("flatpak", f"flatpak install flathub {_LOOT_FLATPAK_ID}")
    manager = detect_package_manager()
    if manager:
        command = (
            f"{_PACKAGE_MANAGERS[manager]}\n"
            f"flatpak remote-add --if-not-exists flathub {FLATHUB_REPO}\n"
            f"flatpak install flathub {_LOOT_FLATPAK_ID}"
        )
        return LootInstallPlan("package_manager", command, manager)
    return LootInstallPlan("link")


# One install attempt per LSMM run: it downloads hundreds of MB from Flathub,
# so a bug that calls it again must not start it again (loop protection).
_install_lock = threading.Lock()
_install_attempted = False


def reset_install_guard() -> None:
    """Allow another install attempt (tests)."""
    global _install_attempted
    with _install_lock:
        _install_attempted = False


def install_loot_flatpak(timeout: int = INSTALL_TIMEOUT) -> list[str]:
    """Install LOOT from Flathub; only call after the user confirmed it.

    Runs at most once per LSMM run: a second call raises RuntimeError
    without starting anything. Returns the LOOT command from
    :func:`detect_loot` afterwards.

    Raises:
        RuntimeError: already attempted, Flatpak missing or install failed
    """
    global _install_attempted
    with _install_lock:
        if _install_attempted:
            raise RuntimeError(
                "LOOT installation was already attempted in this session; "
                f"restart LSMM or install it manually ({LOOT_WEBSITE})"
            )
        _install_attempted = True
    if not flatpak_available():
        raise RuntimeError("Flatpak is not installed")
    args = _flatpak_install_args()
    logger.info("Installing LOOT: %s", " ".join(args))
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"LOOT installation timed out after {timeout} s") from error
    except OSError as error:
        raise RuntimeError(f"Could not run flatpak: {error}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        raise RuntimeError(
            "flatpak install failed" + (f": {detail[-1]}" if detail else f" (exit {result.returncode})")
        )
    command = detect_loot()
    if command is None:
        raise RuntimeError("LOOT was installed but cannot be found; restart LSMM")
    return command
