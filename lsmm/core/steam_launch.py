"""Steam launch options in ``localconfig.vdf``: DLL overrides for Proton games (#34).

DLL-proxy mod loaders (BepInEx's ``winhttp.dll``, RED4ext's ``version.dll``/
``winmm.dll`` ...) only load under Proton when Wine is told to prefer the
game's own DLL: ``WINEDLLOVERRIDES="winhttp=n,b" %command%``. These helpers
merge such overrides into each Steam user's launch options without touching
anything else the user put there, and take them out again.

Writes are careful because Steam owns the file:

* every write is atomic (temp file + rename) and keeps the previous content
  in ``localconfig.vdf.lsmm-bak``;
* nothing is written when the options already say what they should, so
  repeating a call changes nothing;
* Steam keeps this file in memory and writes it back when it exits, so a
  change made while Steam runs can be lost: callers can tell the user with
  :func:`steam_is_running`.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from lsmm.core.config import _patch_launch_option

logger = logging.getLogger(__name__)

BACKUP_SUFFIX = ".lsmm-bak"
_OVERRIDE_RE = re.compile(
    r'WINEDLLOVERRIDES=(?P<quote>["\']?)(?P<value>[^"\'\s]*)(?P=quote)\s?'
)


def _split_overrides(options: str):
    match = _OVERRIDE_RE.search(options)
    entries: list[str] = []
    if match:
        entries = [item for item in match.group("value").split(";") if item]
    return match, entries


def _with_assignment(options: str, match, entries: list[str]) -> str:
    assignment = f'WINEDLLOVERRIDES="{";".join(entries)}" ' if entries else ""
    if match:
        return (options[:match.start()] + assignment + options[match.end():]).strip()
    if not assignment:
        return options
    # A new assignment goes first: after a wrapper ("gamemoderun %command%")
    # the wrapper would try to run it as a program. Options without
    # %command% are plain game arguments, so they move behind it.
    if "%command%" not in options:
        return f"{assignment}%command% {options}".strip()
    return f"{assignment}{options}"


def merge_wine_dll_overrides(options: str, dlls: tuple[str, ...]) -> str:
    """Add ``dll=n,b`` for each DLL to Steam launch options, keeping the rest.

    DLLs that already have an override (whatever its mode) are left alone,
    so the result of a second call equals the first.
    """
    options = options.strip()
    match, entries = _split_overrides(options)
    names = {item.split("=", 1)[0].lower() for item in entries}
    for dll in dlls:
        if dll.lower() not in names:
            entries.append(f"{dll}=n,b")
            names.add(dll.lower())
    return _with_assignment(options, match, entries)


def remove_wine_dll_overrides(options: str, dlls: tuple[str, ...]) -> str:
    """Drop the overrides for ``dlls``; drop WINEDLLOVERRIDES if none is left.

    Options that end up as a bare ``%command%`` become empty, which is what
    Steam stores when a game has no launch options.
    """
    options = options.strip()
    match, entries = _split_overrides(options)
    if not match:
        return options
    drop = {dll.lower() for dll in dlls}
    kept = [item for item in entries if item.split("=", 1)[0].lower() not in drop]
    result = _with_assignment(options, match, kept)
    return "" if result == "%command%" else result


def launch_option_from_vdf(content: str, app_id: str) -> str:
    """Read an app's LaunchOptions from the small VDF subset LSMM writes."""
    in_app = False
    depth = 0
    for line in content.splitlines():
        stripped = line.strip()
        if not in_app and stripped == f'"{app_id}"':
            in_app = True
            continue
        if not in_app:
            continue
        if stripped == "{":
            depth += 1
            continue
        if stripped == "}":
            depth -= 1
            if depth <= 0:
                break
        if depth and '"LaunchOptions"' in stripped:
            match = re.match(r'^"LaunchOptions"\s+"(.*)"$', stripped)
            if match:
                return match.group(1).replace(r'\"', '"').replace('\\\\', '\\')
    return ""


def _vdf_escape(value: str) -> str:
    # KeyValues requires embedded quotes/backslashes to be escaped.
    return value.replace("\\", "\\\\").replace('"', r'\"')


def _write_atomic(path: Path, content: str) -> None:
    """Back up ``path`` and replace it in one rename, keeping its mode."""
    shutil.copy2(path, path.with_name(path.name + BACKUP_SUFFIX))
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@dataclass
class LaunchUpdate:
    """What :func:`update_wine_dll_overrides` found and changed."""

    options: list[str] = field(default_factory=list)  # resulting options per user
    changed: list[Path] = field(default_factory=list)  # files actually rewritten
    failed: list[Path] = field(default_factory=list)  # files that could not be written

    @property
    def found(self) -> bool:
        """True when at least one Steam user has a launch-options block for the game."""
        return bool(self.options)


@dataclass
class LaunchSetup:
    """Outcome of :meth:`BaseEngine.configure_launch`, for the setup dialog."""

    option: str  # the launch option in effect (written) or to copy by hand
    automatic: bool  # True: LSMM wrote it into Steam itself
    problem: str = ""  # why it could not be written automatically
    steam_running: bool = False  # Steam may overwrite the change when it exits


def update_wine_dll_overrides(
    steam_root: Path,
    app_id: str | int,
    add: tuple[str, ...] = (),
    remove: tuple[str, ...] = (),
) -> LaunchUpdate:
    """Add and/or remove DLL overrides in every Steam user's launch options.

    Only users whose ``localconfig.vdf`` already has a block for the app are
    touched (Steam creates it once the game was started or its properties
    opened). Each user's other options stay as they are.
    """
    app_id = str(app_id)
    result = LaunchUpdate()
    userdata = Path(steam_root) / "userdata"
    if not userdata.is_dir():
        return result
    for localconfig in sorted(userdata.glob("*/config/localconfig.vdf")):
        try:
            content = localconfig.read_text(encoding="utf-8", errors="replace")
        except OSError:
            logger.warning("Could not read Steam launch options in %s", localconfig)
            result.failed.append(localconfig)
            continue
        if not re.search(rf'^\s*"{re.escape(app_id)}"\s*$', content, re.MULTILINE):
            continue
        existing = launch_option_from_vdf(content, app_id)
        updated = existing
        if add:
            updated = merge_wine_dll_overrides(updated, add)
        if remove:
            updated = remove_wine_dll_overrides(updated, remove)
        result.options.append(updated)
        if updated == existing.strip():
            continue
        patched = _patch_launch_option(content, app_id, _vdf_escape(updated))
        if patched == content:
            continue
        try:
            _write_atomic(localconfig, patched)
            result.changed.append(localconfig)
            logger.info("Steam launch options for %s in %s: %s", app_id, localconfig, updated)
        except OSError:
            logger.warning("Could not update Steam launch options in %s", localconfig)
            result.failed.append(localconfig)
    return result


def steam_is_running(steam_root: Path | None = None) -> bool:
    """Best effort: is a Steam client process alive?

    Reads the pid Steam leaves in ``~/.steam/steam.pid`` (or the Steam root).
    Inside a sandbox the host's processes may not be visible: then this says
    False, so it only ever adds a hint, never blocks anything.
    """
    candidates = [Path.home() / ".steam/steam.pid"]
    if steam_root is not None:
        candidates.append(Path(steam_root) / "steam.pid")
    for pid_file in candidates:
        try:
            pid = int(pid_file.read_text().strip())
        except (OSError, ValueError):
            continue
        if pid > 0 and Path(f"/proc/{pid}").exists():
            return True
    return False
