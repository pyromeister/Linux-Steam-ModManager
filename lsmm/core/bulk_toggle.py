"""Enable or disable all installed mods of a game at once."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class BulkToggleResult:
    active: bool
    changed: list[str] = field(default_factory=list)
    failed: dict[str, Exception] = field(default_factory=dict)
    protected: list[str] = field(default_factory=list)

    def summary(self) -> str:
        """One line for a toast, e.g. "✓ 12 mods enabled" or "⚠ 10 disabled, 2 failed: X"."""
        verb = "enabled" if self.active else "disabled"
        count = len(self.changed)
        if not self.failed:
            if not count:
                return f"All mods are already {verb}"
            return f"✓ {count} mod{'s' if count != 1 else ''} {verb}"
        names = sorted(self.failed)
        first = f"{names[0]} ({self.failed[names[0]]})"
        more = f" (+{len(names) - 1} more)" if len(names) > 1 else ""
        return f"⚠ {count} {verb}, {len(names)} failed: {first}{more}"


def bulk_targets(engine, active: bool, query: str = "") -> tuple[list[str], list[str]]:
    """Mods whose state would change, and the protected ones left alone.

    ``query`` limits the targets to mods whose name contains it (the Mods tab
    search), so "Disable All" can act on just the filtered list.
    """
    skip_kinds = getattr(engine, "bulk_toggle_skip_kinds", frozenset({"framework"}))
    framework = getattr(engine, "framework_name", None)
    query = (query or "").strip().lower()
    targets: list[str] = []
    protected: list[str] = []
    for mod in sorted(engine.list_mods(), key=lambda m: m["name"].lower()):
        name = mod["name"]
        if query and query not in name.lower():
            continue
        if mod.get("kind") in skip_kinds or (framework and name == framework):
            protected.append(name)
            continue
        if bool(mod.get("active")) != active:
            targets.append(name)
    return targets, protected


def set_all_mods_active(
    engine, active: bool, query: str = "", on_progress=None,
) -> BulkToggleResult:
    """Enable (or disable) every installed mod; failures don't stop the rest.

    ``on_progress(done, total)`` reports how many mods are through.
    """
    targets, protected = bulk_targets(engine, active, query)
    result = BulkToggleResult(active=active, protected=protected)
    if not targets:
        return result
    logger.info("%s all: %d mods to change", "Enable" if active else "Disable", len(targets))
    try:
        failed = engine.set_mods_active(targets, active, on_progress=on_progress)
    except Exception as error:  # noqa: BLE001 - engine without batch support
        failed = {name: error for name in targets}
    result.failed = dict(failed)
    result.changed = [name for name in targets if name not in result.failed]
    for name, error in result.failed.items():
        logger.warning("Could not %s %s: %s", "enable" if active else "disable", name, error)
    logger.info(
        "%s all: %d changed, %d failed, %d protected",
        "Enable" if active else "Disable",
        len(result.changed), len(result.failed), len(result.protected),
    )
    return result
