"""GitHub release checker — debounced to once per 24h, silent on failure.

Reads the release list rather than /releases/latest: that endpoint ignores
pre-releases and answers 404 while every release is an alpha. Pre-releases
count only while the running version is a pre-release itself.
"""
import json
import logging
import re
import time
import urllib.error
from pathlib import Path

from lsmm.core import net
from lsmm.core.version import APP_VERSION

log = logging.getLogger(__name__)

_RELEASES_URL = "https://api.github.com/repos/pyromeister/Linux-Steam-ModManager/releases?per_page=20"
_CHECK_INTERVAL = 86400  # 24 h
_DEBOUNCE_PATH = Path.home() / ".local/state/linux-mod-manager/update_check.json"


def _parse_version(tag: str) -> tuple:
    """Sortable key: 'v0.4.1-alpha' -> ((0, 4, 1), 0); '1.0' -> ((1, 0, 0), 1).

    A pre-release sorts before the final release of the same number.
    """
    m = re.match(r"v?(\d+(?:\.\d+)*)(.*)$", tag.strip())
    if not m:
        return ((0, 0, 0), 0)
    nums = tuple(int(x) for x in m.group(1).split("."))
    nums = (nums + (0, 0, 0))[:3]
    return (nums, 0 if m.group(2).strip() else 1)


def _is_prerelease(version: str) -> bool:
    return _parse_version(version)[1] == 0


def _debounce_ok() -> bool:
    """Return True if enough time has passed since the last check."""
    try:
        data = json.loads(_DEBOUNCE_PATH.read_text())
        return time.time() - data.get("checked_at", 0) >= _CHECK_INTERVAL
    except Exception:
        return True


def _record_check() -> None:
    try:
        _DEBOUNCE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _DEBOUNCE_PATH.write_text(json.dumps({"checked_at": time.time()}))
    except Exception:
        pass


def check_for_update() -> tuple[str, str] | None:
    """Return (tag, html_url) if a newer release exists, else None.

    Silent on any network or parse error.
    """
    if not _debounce_ok():
        return None

    _record_check()

    try:
        releases = json.loads(net.request(_RELEASES_URL, timeout=10))
    except urllib.error.HTTPError as e:
        log.debug("Update check failed (silent): HTTP %s", e.code)
        return None
    except Exception:
        log.debug("Update check failed (silent)", exc_info=True)
        return None
    return newest_release(releases, APP_VERSION)


def newest_release(releases, current: str) -> tuple[str, str] | None:
    """(tag, html_url) of the newest release above ``current``, else None."""
    if not isinstance(releases, list):
        return None
    allow_pre = _is_prerelease(current)
    best = None
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        tag = rel.get("tag_name") or ""
        if not tag or (rel.get("prerelease") and not allow_pre):
            continue
        if best is None or _parse_version(tag) > _parse_version(best[0]):
            best = (tag, rel.get("html_url", ""))
    if best and _parse_version(best[0]) > _parse_version(current):
        return best
    return None
