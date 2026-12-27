"""Plugin load order of a Nexus collection (#103, #104).

The Nexus API lists a collection's mods but not its load order. That is only
in the collection package: an archive with a ``collection.json`` in Vortex
format behind the revision's ``downloadLink``.

Nothing here retries or runs on its own. One call to fetch_load_order() makes
at most two API requests and one download.
"""

import http.client
import json
import logging
import tempfile
import zipfile
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path

import py7zr

from lsmm.core import nexus
from lsmm.core.installer import (
    PLUGIN_EXTENSIONS,
    detect_archive_format,
    normalize_member_name,
    safe_archive_member_path,
)
from lsmm.core.limits import (
    MAX_COLLECTION_MANIFEST,
    MAX_COLLECTION_PACKAGE,
    LimitExceededError,
    format_size,
)

logger = logging.getLogger(__name__)

MANIFEST_NAME = "collection.json"


class CollectionManifestError(RuntimeError):
    """The package can't be read. The message is user-facing."""


# ── Reading the package ───────────────────────────────────────────────────────

def _pick_manifest(members: list[tuple[str, int]]) -> str:
    """Archive name of the topmost collection.json; checks its unpacked size."""
    found = [(normalize_member_name(name), name, size) for name, size in members]
    found = [f for f in found if f[0].rsplit("/", 1)[-1].lower() == MANIFEST_NAME]
    if not found:
        raise CollectionManifestError("The collection package has no collection.json")
    _, name, size = min(found, key=lambda f: (f[0].count("/"), f[0]))
    if size > MAX_COLLECTION_MANIFEST:
        raise LimitExceededError(f"collection.json is too large ({format_size(size)})")
    return name


def read_manifest(package: Path) -> dict:
    """Return the parsed collection.json. Only that one file is unpacked."""
    fmt = detect_archive_format(package)
    try:
        if fmt == ".zip":
            with zipfile.ZipFile(package) as z:
                name = _pick_manifest([(m.filename, m.file_size) for m in z.infolist() if not m.is_dir()])
                raw = z.read(name)
        elif fmt == ".7z":
            with tempfile.TemporaryDirectory(prefix="lsmm-collection-") as tmp, \
                    py7zr.SevenZipFile(package, mode="r") as z:
                name = _pick_manifest([(e.filename, e.uncompressed or 0)
                                       for e in z.list() if not e.is_directory])
                target = safe_archive_member_path(Path(tmp), name)
                z.extract(path=tmp, targets=[name])
                raw = target.read_bytes()
        else:
            raise CollectionManifestError("The collection package is not a zip or 7z archive")
        data = json.loads(raw.decode("utf-8-sig"))
    except (CollectionManifestError, LimitExceededError):
        raise
    except Exception as e:  # broken archives raise many types, depending on the library
        raise CollectionManifestError(f"The collection package can't be read: {e}") from e
    if not isinstance(data, dict):
        raise CollectionManifestError("collection.json has an unknown format")
    return data


def _plugin_entries(raw) -> list[dict]:
    result, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        name = item.get("name") if isinstance(item, dict) else item
        if not isinstance(name, str):
            continue
        name = name.strip()
        if Path(name).suffix.lower() not in PLUGIN_EXTENSIONS or name.lower() in seen:
            continue
        seen.add(name.lower())
        enabled = item.get("enabled", True) if isinstance(item, dict) else True
        result.append({"name": name, "enabled": bool(enabled)})
    return result


def parse_load_order(manifest: dict) -> list[dict]:
    """Ordered plugins as ``[{"name", "enabled"}]``; empty if the collection sets none.

    Vortex writes a top-level ``plugins`` list; ``loadOrder.plugins`` and a
    plain ``loadOrder`` list are read as well. Entries that are no Bethesda
    plugin (``loadOrder`` can hold mod names) are ignored.
    """
    load_order = manifest.get("loadOrder")
    nested = load_order.get("plugins") if isinstance(load_order, dict) else load_order
    return _plugin_entries(nested) or _plugin_entries(manifest.get("plugins"))


def fetch_load_order(collection_slug: str, api_key: str, download_link: str | None = None) -> list[dict]:
    """Download the package of the latest revision and return its load order.

    Raises CollectionManifestError (or LimitExceededError) with a message for
    the user. Every request is made once, without retries.
    """
    try:
        link = download_link or nexus.fetch_collection_download_link(collection_slug, api_key)
        url = nexus.get_collection_package_url(link, api_key)
        with tempfile.TemporaryDirectory(prefix="lsmm-collection-") as tmp:
            package = Path(tmp) / "package"
            nexus.download_file(url, package, max_bytes=MAX_COLLECTION_PACKAGE)
            return parse_load_order(read_manifest(package))
    except (CollectionManifestError, LimitExceededError):
        raise
    except nexus.CollectionAccessError as e:
        raise CollectionManifestError(str(e)) from e
    except nexus.NexusRateLimitError as e:
        raise CollectionManifestError(nexus.nxm_error_message(e)) from e
    except (OSError, http.client.HTTPException, RuntimeError, ValueError) as e:
        # The download URL is signed, so the message must not carry it.
        logger.warning("Collection package of %s: %s", collection_slug, type(e).__name__)
        raise CollectionManifestError("Could not download the collection package from Nexus") from e


# ── Comparing ─────────────────────────────────────────────────────────────────

@dataclass
class LoadOrderComparison:
    """Positions count from 1 and only among plugins that are in both lists."""
    correct: list[dict] = field(default_factory=list)   # name, position
    wrong: list[dict] = field(default_factory=list)     # name, expected, actual, after
    missing: list[dict] = field(default_factory=list)   # name, enabled


def _longest_increasing(values: list[int]) -> set[int]:
    """Values of one longest increasing subsequence."""
    tails: list[int] = []
    previous: dict[int, int | None] = {}
    for v in values:
        i = bisect_left(tails, v)
        previous[v] = tails[i - 1] if i else None
        if i == len(tails):
            tails.append(v)
        else:
            tails[i] = v
    keep, v = set(), tails[-1] if tails else None
    while v is not None:
        keep.add(v)
        v = previous[v]
    return keep


def compare_load_order(expected: list[dict], current: list[str],
                       ignore: set[str] = frozenset()) -> LoadOrderComparison:
    """Compare the collection's plugin order with the installed one.

    Names match case-insensitively. Plugins outside the collection don't
    count. Only plugins that have to move are reported as wrong: one plugin
    at the wrong end does not turn all others wrong, although their index
    shifts. ``ignore`` holds lower-case names to leave out (base game files
    that are present but not listed in Plugins.txt).
    """
    current_keys = list(dict.fromkeys(n.lower() for n in current))
    present = set(current_keys)
    result = LoadOrderComparison()
    wanted, seen = [], set()
    for plugin in expected:
        key = plugin["name"].lower()
        if key in seen:
            continue
        seen.add(key)
        if key in present:
            wanted.append(plugin["name"])
        elif key not in ignore:
            result.missing.append({"name": plugin["name"], "enabled": plugin.get("enabled", True)})

    expected_pos = {name.lower(): i for i, name in enumerate(wanted)}
    installed = [k for k in current_keys if k in expected_pos]
    actual_pos = {k: i for i, k in enumerate(installed)}
    in_order = _longest_increasing([expected_pos[k] for k in installed])
    for i, name in enumerate(wanted):
        if i in in_order:
            result.correct.append({"name": name, "position": i + 1})
        else:
            result.wrong.append({
                "name": name, "expected": i + 1, "actual": actual_pos[name.lower()] + 1,
                "after": wanted[i - 1] if i else None,
            })
    return result
