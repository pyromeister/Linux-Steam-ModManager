"""Release QA report (issue #98).

Collects the facts that the manual checklists for desktop and Steam Deck
(#54, #55, #56) start with, so a tester only has to do the hands-on part:
versions, desktop session, GTK, Steam libraries, which supported games are
installed and how their mod framework looks, helper tools and writable paths.

Nothing is installed or changed. No secrets: the Nexus API key is reported
only as set / not set, home paths are shortened to ``~``.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import platform
import shutil
import sys
import tempfile
from pathlib import Path

from lsmm.core import config, installer
from lsmm.core.logsetup import redact
from lsmm.core.version import APP_VERSION_DISPLAY

TOOLS = ("unrar", "protontricks-launch", "loot", "flatpak", "xdg-open", "git")
DECK_BOARDS = {"Jupiter": "Steam Deck LCD", "Galileo": "Steam Deck OLED"}


def _home(text: str) -> str:
    home = str(Path.home())
    return text.replace(home, "~") if home and home != "/" else text


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def _os_name() -> str:
    for candidate in ("/run/host/os-release", "/etc/os-release"):
        for line in _read(candidate).splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip('"')
    return "unknown"


def steam_deck_model() -> str | None:
    """'Steam Deck LCD' / 'Steam Deck OLED' on a Deck, else None."""
    if _read("/sys/class/dmi/id/board_vendor") != "Valve" and _read("/sys/class/dmi/id/sys_vendor") != "Valve":
        return None
    return DECK_BOARDS.get(_read("/sys/class/dmi/id/board_name"), "Valve device")


def _gtk_info() -> dict:
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk
    except (ImportError, ValueError) as e:
        return {"available": False, "error": str(e)}
    info = {
        "available": True,
        "pygobject": getattr(gi, "__version__", "?"),
        "gtk": f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}",
        "libadwaita": f"{Adw.get_major_version()}.{Adw.get_minor_version()}.{Adw.get_micro_version()}",
        "monitors": [],
    }
    try:
        from gi.repository import Gdk
        display = Gdk.Display.get_default()
        if display is not None:
            monitors = display.get_monitors()
            for i in range(monitors.get_n_items()):
                geo = monitors.get_item(i).get_geometry()
                info["monitors"].append(f"{geo.width}x{geo.height}")
    except Exception:  # no display is fine for a report
        pass
    return info


def _path_status(path: Path) -> dict:
    probe = path if path.exists() else path.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return {"path": _home(str(path)), "exists": path.exists(),
            "writable": os.access(probe, os.W_OK)}


def _temp_writable() -> bool:
    try:
        with tempfile.TemporaryDirectory(prefix="lsmm-qa-") as tmp:
            (Path(tmp) / "probe").write_text("ok")
        return True
    except OSError:
        return False


def _games(libraries: list[Path]) -> list[dict]:
    from lsmm.core.utils import available_games, load_engine
    try:
        manifest = installer.load_raw_manifest()
    except Exception:  # a broken manifest is itself a finding
        manifest = {"games": {}, "unassigned": {}}
    rows = []
    for slug, name in available_games():
        row: dict = {"slug": slug, "name": name}
        try:
            profile = config.load_profile(slug)
            row["engine"] = profile.get("engine", "?")
            library = config.find_library_for_app(profile["steam_app_id"])
            row["installed"] = library is not None
            if library is not None:
                row["library"] = _home(str(library))
                row["on_microsd"] = config.is_microsd_path(library)
                engine = load_engine(slug)
                paths = getattr(engine, "paths", None)
                row["warnings"] = [_home(w) for w in paths.verify()] if paths else []
                if getattr(engine, "has_framework_setup", False):
                    row["framework"] = {
                        "name": getattr(engine, "framework_name", "?"),
                        "installed": bool(engine.is_framework_installed()),
                    }
                row["mods_tracked"] = len(manifest["games"].get(slug, {}))
        except Exception as e:  # one broken profile must not stop the report
            row["error"] = _home(redact(str(e)))
        rows.append(row)
    return rows


def collect() -> dict:
    try:
        steam_root = config.get_steam_root()
    except Exception as e:
        steam_root = None
        steam_error = str(e)
    else:
        steam_error = None
    libraries = config.get_all_library_paths(steam_root) if steam_root else []
    from lsmm.core import selfupdate
    user_profiles = sorted(p.stem for p in config.USER_GAMES_DIR.glob("*.json")) \
        if config.USER_GAMES_DIR.exists() else []
    report = {
        "generated": _dt.datetime.now().isoformat(timespec="seconds"),
        "lsmm": {"version": APP_VERSION_DISPLAY, "install_kind": selfupdate.install_kind()},
        "python": f"{sys.version.split()[0]} ({platform.python_implementation()})",
        "os": _os_name(),
        "kernel": platform.release(),
        "session": {
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "type": os.environ.get("XDG_SESSION_TYPE", ""),
            "gamescope": bool(os.environ.get("GAMESCOPE_WAYLAND_DISPLAY")),
            "flatpak": bool(os.environ.get("FLATPAK_ID")),
        },
        "steam_deck": steam_deck_model(),
        "gtk": _gtk_info(),
        "steam": {
            "root": _home(str(steam_root)) if steam_root else None,
            "error": steam_error,
            "libraries": [{"path": _home(str(p)), "on_microsd": config.is_microsd_path(p)}
                          for p in libraries],
        },
        "nexus_api_key_set": bool(config.get_nexus_api_key()),
        "user_game_profiles": user_profiles,
        "tools": {tool: bool(shutil.which(tool)) for tool in TOOLS},
        "paths": {
            "config": _path_status(config.APP_CONFIG_PATH),
            "manifest": _path_status(installer.MANIFEST_PATH),
            "archives": _path_status(installer.ARCHIVES_DIR),
            "staging": _path_status(config.STAGING_ROOT),
            "log": _path_status(config.LOG_PATH),
            "user_profiles": _path_status(config.USER_GAMES_DIR),
        },
        "temp_dir_writable": _temp_writable(),
        "games": _games(libraries),
    }
    return report


def _yes(value) -> str:
    return "yes" if value else "no"


def render_markdown(report: dict) -> str:
    gtk = report["gtk"]
    lines = [
        "# LSMM release QA report",
        "",
        f"Generated {report['generated']} · LSMM {report['lsmm']['version']} "
        f"({report['lsmm']['install_kind']})",
        "",
        "## System",
        f"- OS: {report['os']} (kernel {report['kernel']})",
        f"- Python: {report['python']}",
        f"- Session: {report['session']['desktop'] or '?'} / {report['session']['type'] or '?'}"
        f"{' · Gamescope' if report['session']['gamescope'] else ''}"
        f"{' · Flatpak' if report['session']['flatpak'] else ''}",
        f"- Steam Deck: {report['steam_deck'] or 'no'}",
        "- GTK: " + (f"{gtk['gtk']}, libadwaita {gtk['libadwaita']}, PyGObject {gtk['pygobject']}"
                     if gtk["available"] else f"not available ({gtk['error']})"),
    ]
    if gtk.get("monitors"):
        lines.append(f"- Monitors: {', '.join(gtk['monitors'])}")
    steam = report["steam"]
    lines += ["", "## Steam", f"- Root: {steam['root'] or 'not found'}"]
    if steam["error"]:
        lines.append(f"- Error: {steam['error']}")
    for lib in steam["libraries"]:
        lines.append(f"- Library: {lib['path']}{' (microSD)' if lib['on_microsd'] else ''}")
    lines += ["", "## Games", "", "| Game | Engine | Installed | Framework | Tracked mods | Notes |",
              "|---|---|---|---|---|---|"]
    for game in report["games"]:
        fw = game.get("framework")
        framework = f"{fw['name']}: {_yes(fw['installed'])}" if fw else "–"
        notes = game.get("error") or "; ".join(game.get("warnings", [])) or ""
        if game.get("on_microsd"):
            notes = ("microSD; " + notes).rstrip("; ")
        lines.append(f"| {game['name']} | {game.get('engine', '?')} | {_yes(game.get('installed'))} | "
                     f"{framework} | {game.get('mods_tracked', '–')} | {notes} |")
    lines += ["", "## Tools and paths"]
    lines += [f"- {tool}: {_yes(found)}" for tool, found in report["tools"].items()]
    for name, status in report["paths"].items():
        lines.append(f"- {name}: {status['path']} (exists: {_yes(status['exists'])}, "
                     f"writable: {_yes(status['writable'])})")
    lines += [
        f"- Temp dir writable: {_yes(report['temp_dir_writable'])}",
        f"- Nexus API key set: {_yes(report['nexus_api_key_set'])}",
        f"- User game profiles: {', '.join(report['user_game_profiles']) or 'none'}",
        "",
        "## Next: manual checks",
        "- Desktop: issue #54 · Steam Deck input/UI: #55 · Steam Deck feature parity: #56",
        "- Test one installed game per engine from the table above.",
        "",
    ]
    return "\n".join(lines)


def write_report(output: Path | None, fmt: str = "md") -> str:
    report = collect()
    text = json.dumps(report, indent=2) if fmt == "json" else render_markdown(report)
    text = redact(text)
    if output is not None:
        Path(output).write_text(text)
    return text
