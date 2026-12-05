"""Diagnostics export: one zip with everything a bug report needs (issue #75).

Contents:
  lsmm.log, lsmm.log.1 ...   rotated log files (secrets redacted)
  session.log                in-memory records of this session
  sysinfo.txt                LSMM/Python/OS versions, Flatpak, Steam root
  installed_mods.json        manifest with home paths shortened to ~
  activity.txt               optional: the GUI's activity list

Never included: the app config (holds the Nexus API key) or any other
secret; every text file passes through logsetup.redact().
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import platform
import sys
import zipfile
from pathlib import Path

from lsmm.core import config, installer
from lsmm.core.logsetup import RECENT, redact
from lsmm.core.version import APP_VERSION_DISPLAY


def _home_relative(text: str) -> str:
    home = str(Path.home())
    return text.replace(home, "~") if home and home != "/" else text


def _clean(text: str) -> str:
    return _home_relative(redact(text))


def system_info() -> str:
    os_release = ""
    for candidate in ("/run/host/os-release", "/etc/os-release"):
        try:
            data = Path(candidate).read_text()
        except OSError:
            continue
        pretty = next((ln.split("=", 1)[1].strip('"') for ln in data.splitlines()
                       if ln.startswith("PRETTY_NAME=")), "")
        if pretty:
            os_release = pretty
            break
    try:
        steam_root = config.get_steam_root()
    except Exception as e:  # diagnostics must never fail on this
        steam_root = f"error: {e}"
    lines = [
        f"LSMM version: {APP_VERSION_DISPLAY}",
        f"Exported: {_dt.datetime.now().isoformat(timespec='seconds')}",
        f"Python: {sys.version.split()[0]} ({platform.python_implementation()})",
        f"Platform: {platform.platform()}",
        f"OS: {os_release or 'unknown'}",
        f"Flatpak: {'yes' if os.environ.get('FLATPAK_ID') else 'no'}",
        f"Steam root: {steam_root}",
        f"Log level: {config._load_app_config().get('log_level', 'DEBUG')}",
        f"Nexus API key set: {'yes' if config.get_nexus_api_key() else 'no'}",
    ]
    return _clean("\n".join(lines) + "\n")


def export_logs(dest: Path, activity: list[str] | None = None) -> Path:
    """Write the diagnostics zip to dest (".zip" is appended if missing)."""
    dest = Path(dest)
    if dest.suffix.lower() != ".zip":
        dest = dest.with_name(dest.name + ".zip")
    dest.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        log = config.LOG_PATH
        for path in [log] + [log.with_name(f"{log.name}.{i}") for i in range(1, 10)]:
            if path.is_file():
                z.writestr(path.name, _clean(path.read_text(encoding="utf-8", errors="replace")))
        z.writestr("session.log", _clean("\n".join(RECENT.lines()) + "\n"))
        z.writestr("sysinfo.txt", system_info())
        try:
            manifest = installer.load_raw_manifest()
        except Exception as e:
            manifest = {"error": f"could not read manifest: {e}"}
        z.writestr("installed_mods.json", _clean(json.dumps(manifest, indent=2)))
        if activity:
            z.writestr("activity.txt", _clean("\n".join(activity) + "\n"))
    return dest
