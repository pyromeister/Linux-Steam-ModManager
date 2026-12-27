"""
Mod profile system — save/restore named loadouts (active mods + load order).
Stored per game in ~/.config/linux-mod-manager/profiles/<game_slug>.json

Active profile tracked via reserved "_active" key in the same file.
"""

import json
from pathlib import Path

PROFILES_DIR = Path.home() / ".config/linux-mod-manager/profiles"

_ACTIVE_KEY = "_active"
SYSTEM_PROFILES = ("Vanilla", "All Mods")


def _path(game_slug: str) -> Path:
    return PROFILES_DIR / f"{game_slug}.json"


def _load_raw(game_slug: str) -> dict:
    p = _path(game_slug)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception:
            return {}
    return {}


def _save_raw(game_slug: str, data: dict) -> None:
    p = _path(game_slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2))


def load_all(game_slug: str) -> dict:
    """Returns {name: {active_mods: [...], load_order: [...]}} — excludes internal keys."""
    raw = _load_raw(game_slug)
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def _save_all(game_slug: str, profiles: dict) -> None:
    raw = _load_raw(game_slug)
    new_raw = {k: v for k, v in raw.items() if k.startswith("_")}
    new_raw.update(profiles)
    _save_raw(game_slug, new_raw)


def save(game_slug: str, name: str, active_mods: list[str], load_order: list[str],
         collection_mods: list[dict] | None = None,
         collection_game_domain: str | None = None,
         collection_slug: str | None = None,
         collection_load_order: list[dict] | None = None) -> None:
    profiles = load_all(game_slug)
    entry = {"active_mods": active_mods, "load_order": load_order}
    if collection_mods is not None:
        entry["collection_mods"] = collection_mods
    if collection_game_domain is not None:
        entry["collection_game_domain"] = collection_game_domain
    if collection_slug is not None:
        entry["collection_slug"] = collection_slug
    if collection_load_order is not None:
        entry["collection_load_order"] = collection_load_order
    profiles[name] = entry
    _save_all(game_slug, profiles)


def update(game_slug: str, name: str, **fields) -> bool:
    """Change some fields of an existing profile and keep the rest (collection data).

    Returns False, and saves nothing, if the profile does not exist.
    """
    profiles = load_all(game_slug)
    if name not in profiles:
        return False
    profiles[name].update(fields)
    _save_all(game_slug, profiles)
    return True


def delete(game_slug: str, name: str) -> None:
    if name in SYSTEM_PROFILES:
        raise ValueError(f"Cannot delete system profile: {name}")
    profiles = load_all(game_slug)
    if name in profiles:
        del profiles[name]
        _save_all(game_slug, profiles)


def get(game_slug: str, name: str) -> dict | None:
    return load_all(game_slug).get(name)


# ── Active profile tracking ───────────────────────────────────────────────────

def set_active(game_slug: str, name: str | None) -> None:
    raw = _load_raw(game_slug)
    if name is None:
        raw.pop(_ACTIVE_KEY, None)
    else:
        raw[_ACTIVE_KEY] = name
    _save_raw(game_slug, raw)


def get_active(game_slug: str) -> str | None:
    return _load_raw(game_slug).get(_ACTIVE_KEY)


# ── Rename ────────────────────────────────────────────────────────────────────

def rename(game_slug: str, old: str, new: str) -> None:
    if old in SYSTEM_PROFILES:
        raise ValueError(f"Cannot rename system profile: {old}")
    if new in SYSTEM_PROFILES:
        raise ValueError(f"Cannot use reserved name: {new}")
    raw = _load_raw(game_slug)
    profiles = {k: v for k, v in raw.items() if not k.startswith("_")}
    if old not in profiles:
        raise ValueError(f"Profile '{old}' not found")
    if new in profiles:
        raise ValueError(f"Profile '{new}' already exists")
    profiles[new] = profiles.pop(old)
    new_raw = {k: v for k, v in raw.items() if k.startswith("_")}
    if new_raw.get(_ACTIVE_KEY) == old:
        new_raw[_ACTIVE_KEY] = new
    new_raw.update(profiles)
    _save_raw(game_slug, new_raw)


# ── Dirty detection ───────────────────────────────────────────────────────────

def is_dirty(game_slug: str, name: str, current_active: list[str]) -> bool:
    """True when current active mods differ from what was saved in the named profile."""
    entry = get(game_slug, name)
    if entry is None:
        return False
    return set(entry.get("active_mods", [])) != set(current_active)


# ── Applying a profile ────────────────────────────────────────────────────────

# Kinds a system profile ("Vanilla", "All Mods") switches on or off.
TOGGLEABLE_KINDS = frozenset({"mod", "se_plugin", "unmanaged"})


def target_states(mods: list[dict], name: str, data: dict | None = None) -> dict[str, bool]:
    """The mods whose state has to change to load profile ``name``.

    ``mods`` is the engine's list_mods(); ``data`` the saved profile (unused
    for system profiles). Mods already in the wanted state are left out, so
    loading a profile only touches what differs.
    """
    if name == "Vanilla":
        return {m["name"]: False for m in mods
                if m.get("active") and m.get("kind") in TOGGLEABLE_KINDS}
    if name == "All Mods":
        return {m["name"]: True for m in mods
                if not m.get("active") and m.get("kind") in TOGGLEABLE_KINDS}
    wanted = set((data or {}).get("active_mods", []))
    states = {}
    for mod in mods:
        if mod.get("kind") != "mod":
            continue
        active = mod["name"] in wanted
        if bool(mod.get("active")) != active:
            states[mod["name"]] = active
    return states


def apply(engine, game_slug: str, name: str, on_progress=None) -> dict:
    """Load profile ``name``: switch the mods that differ, then the load order.

    Runs without the GUI, so the window can call it from a worker thread.
    Returns ``{"changed": [...], "failed": {name: error}}``. Raises
    ValueError when a user profile does not exist.
    """
    data = None
    if name not in SYSTEM_PROFILES:
        data = get(game_slug, name)
        if not data:
            raise ValueError(f"Profile not found: {name}")
    states = target_states(engine.list_mods(), name, data)
    failed = engine.apply_mod_states(states, on_progress=on_progress) if states else {}
    if data and data.get("load_order") and engine.has_load_order:
        engine.set_load_order(data["load_order"])
    set_active(game_slug, name)
    return {"changed": [n for n in states if n not in failed], "failed": dict(failed)}
