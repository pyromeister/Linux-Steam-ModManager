"""How old is a mod? Dates for the mod list, without any network request.

The best date is the upload time of the installed file on Nexus Mods. LSMM
stores it when a mod comes from an nxm:// link, when an archive is matched
on Nexus by its checksum, and on every "Check for Updates" (from the same
files.json answer the check already fetches). Without it, the date the mod
was installed is used: stored in the manifest since this feature, and for
older entries the time stamp of the downloaded archive (or of its files).

A mod whose date is more than ``OLD_AFTER_DAYS`` ago is flagged as old: in a
long list these are the first suspects when the game crashes after a patch.
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

OLD_AFTER_DAYS = 730  # two years

UPLOADED = "uploaded"
INSTALLED = "installed"

_DAY = 86400


def _as_ts(value) -> int | None:
    try:
        ts = int(value)
    except (TypeError, ValueError):
        return None
    return ts if ts > 0 else None


def legacy_install_time(entry: dict) -> int | None:
    """Install time of a manifest entry written before ``installed_at`` existed.

    The downloaded archive's time stamp is close to it; failing that, the
    staging folder or the first installed file. Reads time stamps only.
    """
    candidates = [entry.get("archive_cache"), entry.get("archive"), entry.get("staging_path")]
    files = entry.get("files") or []
    if files:
        candidates.append(files[0])
    for raw in candidates:
        if not raw:
            continue
        try:
            return int(Path(raw).stat().st_mtime)
        except (OSError, ValueError):
            continue
    return None


def add_install_dates(mods: list[dict], manifest: dict) -> None:
    """Give each mod dict ``installed_at`` from its manifest entry (in place)."""
    for mod in mods:
        entry = manifest.get(mod.get("name"))
        if not isinstance(entry, dict):
            continue
        ts = _as_ts(entry.get("installed_at")) or legacy_install_time(entry)
        if ts:
            mod["installed_at"] = ts


def mod_date(mod: dict) -> tuple[int | None, str]:
    """(unix time, UPLOADED or INSTALLED) of a mod, or (None, "") if unknown."""
    uploaded = _as_ts((mod.get("nexus") or {}).get("uploaded_timestamp"))
    if uploaded:
        return uploaded, UPLOADED
    installed = _as_ts(mod.get("installed_at"))
    if installed:
        return installed, INSTALLED
    return None, ""


def is_old(mod: dict, now: float | None = None) -> bool:
    ts, _kind = mod_date(mod)
    if ts is None:
        return False
    now = time.time() if now is None else now
    return now - ts > OLD_AFTER_DAYS * _DAY


def format_date(ts: int) -> str:
    """ISO date (2021-03-12): the same in every language, sorts like it reads."""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def age_text(ts: int, now: float | None = None) -> str:
    """Rough age: 'today', '5 days', '3 months', '2 years'."""
    now = time.time() if now is None else now
    days = max(0, int((now - ts) // _DAY))
    if days == 0:
        return "today"
    if days < 60:
        return f"{days} day{'s' if days != 1 else ''}"
    if days < 730:
        return f"{days // 30} months"
    return f"{days // 365} years"


def date_label(mod: dict) -> str:
    """Part of the row subtitle: 'released 2021-03-12' or 'installed 2024-05-01'."""
    ts, kind = mod_date(mod)
    if ts is None:
        return ""
    word = "released" if kind == UPLOADED else "installed"
    return f"{word} {format_date(ts)}"


def date_tooltip(mod: dict, now: float | None = None) -> str:
    ts, kind = mod_date(mod)
    if ts is None:
        return ""
    age = age_text(ts, now)
    when = f"{format_date(ts)} (today)" if age == "today" else f"{format_date(ts)} ({age} ago)"
    if kind == UPLOADED:
        text = f"This file was uploaded to Nexus Mods on {when}."
    else:
        text = (f"Installed on {when}. The upload date on Nexus Mods is not known yet: "
                "Check for Updates fills it in.")
    if is_old(mod, now):
        text += (f"\nOlder than {OLD_AFTER_DAYS // 365} years: if the game crashes after a "
                 "patch, outdated mods are a common cause.")
    return text


def sort_key(mod: dict, newest_first: bool = False) -> tuple:
    """Oldest (or newest) first; mods without a date always go last."""
    ts, _kind = mod_date(mod)
    if ts is None:
        return (1, 0, mod.get("name", "").lower())
    return (0, -ts if newest_first else ts, mod.get("name", "").lower())
