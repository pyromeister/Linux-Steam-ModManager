"""File conflicts between installed mods, for hints in the mod list (#154).

Works on the manifest alone (no file reads, no network), so the mod list
stays fast even with hundreds of mods.
"""

from __future__ import annotations

from pathlib import Path


def _as_ts(value) -> float | None:
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return None
    return ts if ts > 0 else None


def _file_key(path: str) -> str:
    return path.removesuffix(".disabled")


def file_conflicts(manifest: dict, game_slug: str | None) -> dict[str, dict[str, list[str]]]:
    """Mods of one game that claim the same files.

    Returns ``{mod: {other_mod: [file, ...]}}``. A file two mods install to
    the same place means one of them overwrote the other (the later install
    wins), so the hint helps to find why a mod "does nothing".
    """
    owners: dict[str, list[str]] = {}
    for mod_name, entry in manifest.items():
        if not isinstance(entry, dict) or entry.get("game") not in (None, game_slug):
            continue
        seen: set[str] = set()
        for f in entry.get("files") or []:
            key = _file_key(str(f))
            if key in seen:
                continue
            seen.add(key)
            owners.setdefault(key, []).append(mod_name)

    result: dict[str, dict[str, list[str]]] = {}
    for key, mods in owners.items():
        if len(mods) < 2:
            continue
        for mod in mods:
            for other in mods:
                if other != mod:
                    result.setdefault(mod, {}).setdefault(other, []).append(key)
    for others in result.values():
        for files in others.values():
            files.sort()
    return result


def winner(manifest: dict, mod_a: str, mod_b: str) -> str | None:
    """The mod installed last of two (its files are on disk), if known."""
    a = _as_ts((manifest.get(mod_a) or {}).get("installed_at"))
    b = _as_ts((manifest.get(mod_b) or {}).get("installed_at"))
    if a is None or b is None or a == b:
        return None
    return mod_a if a > b else mod_b


def conflict_text(mod: str, others: dict[str, list[str]], manifest: dict) -> str:
    """One line for the row, e.g. 'Overwrites 3 files of ArchiveXL'."""
    if not others:
        return ""
    if len(others) > 1:
        total = sum(len(f) for f in others.values())
        return f"Shares {total} files with {len(others)} mods"
    other, files = next(iter(others.items()))
    n = len(files)
    noun = "file" if n == 1 else "files"
    win = winner(manifest, mod, other)
    if win == mod:
        return f"Overwrites {n} {noun} of {other}"
    if win == other:
        return f"{n} {noun} overwritten by {other}"
    return f"Shares {n} {noun} with {other}"


def conflict_tooltip(others: dict[str, list[str]], limit: int = 8, mod_limit: int = 10) -> str:
    lines = []
    for other, files in sorted(others.items())[:mod_limit]:
        lines.append(f"{other}:")
        for f in files[:limit]:
            lines.append(f"  {Path(f).name}")
        if len(files) > limit:
            lines.append(f"  … and {len(files) - limit} more")
    if len(others) > mod_limit:
        lines.append(f"… and {len(others) - mod_limit} more mods")
    return "\n".join(lines)
