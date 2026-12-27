"""
Nexus Mods NXM URL handler and download client.
nxm://game_domain/mods/mod_id/files/file_id?key=K&expires=T&user_id=U
"""

import hashlib
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from lsmm.core import net
from lsmm.core.limits import MAX_MOD_DOWNLOAD
from lsmm.core.version import APP_NAME, APP_VERSION

NXM_PATTERN = re.compile(r"^nxm://([^/]+)/mods/(\d+)/files/(\d+)", re.IGNORECASE)


class NxmExpiredError(RuntimeError):
    """Raised when an NXM link's expiry timestamp is in the past."""


class NexusRateLimitError(RuntimeError):
    """Raised on HTTP 429; ``retry_after`` is the server's wait hint in seconds."""

    def __init__(self, retry_after: float | None = None):
        super().__init__("Nexus API 429: rate limit reached")
        self.retry_after = retry_after


class CollectionAccessError(RuntimeError):
    """Nexus refuses the collection package. The message is user-facing."""


def nxm_error_message(exc: Exception) -> str:
    """Format a user-facing error string for an NXM download failure."""
    msg = str(exc)
    if isinstance(exc, NexusRateLimitError):
        return "Nexus rate limit reached — wait a while and try again"
    if "403" in msg:
        return "Nexus API key invalid or missing — get one at nexusmods.com → Account → API Keys"
    if "404" in msg:
        return "Mod or file not found on Nexus (may have been removed or made private)"
    if "410" in msg:
        return "This file has been permanently removed from Nexus Mods"
    return f"NXM import failed: {exc}"


def check_nxm_expiry(nxm: dict) -> None:
    """Raise NxmExpiredError if the NXM link has expired."""
    expires = nxm.get("expires")
    if expires and int(expires) < time.time():
        raise NxmExpiredError("NXM link has expired")


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


NEXUS_API_BASE = "https://api.nexusmods.com/v1"


def _api_headers(api_key: str) -> dict:
    return {
        "apikey": api_key,
        "User-Agent": f"{APP_NAME}/{APP_VERSION} (+https://github.com/pyromeister/Linux-Steam-ModManager)",
        "Application-Name": APP_NAME,
        "Application-Version": APP_VERSION,
    }


def parse_nxm(url: str) -> dict | None:
    """
    Parse an nxm:// URL. Returns dict with game_domain, mod_id, file_id,
    key, expires, user_id — or None if URL doesn't match.
    """
    m = NXM_PATTERN.match(url)
    if not m:
        return None
    qs = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
    return {
        "game_domain": m.group(1),
        "mod_id": int(m.group(2)),
        "file_id": int(m.group(3)),
        "key": qs.get("key"),
        "expires": qs.get("expires"),
        "user_id": qs.get("user_id"),
    }


def get_download_link(nxm: dict, api_key: str) -> str:
    """
    Call Nexus API to get a CDN download URL for the given NXM parameters.
    Returns the download URL string.
    Raises NxmExpiredError if the link has expired.
    Raises RuntimeError on API failure.
    """
    check_nxm_expiry(nxm)
    endpoint = (
        f"{NEXUS_API_BASE}/games/{nxm['game_domain']}/mods/{nxm['mod_id']}"
        f"/files/{nxm['file_id']}/download_link.json"
    )
    qs = {}
    if nxm.get("key"):
        qs["key"] = nxm["key"]
    if nxm.get("expires"):
        qs["expires"] = nxm["expires"]
    if qs:
        endpoint += "?" + urllib.parse.urlencode(qs)

    try:
        data = json.loads(net.request(endpoint, headers=_api_headers(api_key)))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise NexusRateLimitError(_retry_after(e)) from e
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"Nexus API {e.code}: {body}") from e

    if not data:
        raise RuntimeError("Nexus returned empty download links list")
    return data[0]["URI"]


def _retry_after(err: urllib.error.HTTPError) -> float | None:
    try:
        return float(err.headers.get("Retry-After"))
    except (AttributeError, TypeError, ValueError):
        return None


_PREMIUM_CACHE: dict[str, bool] = {}


def is_premium(api_key: str) -> bool:
    """True if the API key belongs to a Nexus Premium account.

    Only Premium accounts may request download links without the key/expires
    pair that a click on the website puts into the nxm:// link. The answer is
    cached per key for the session. Raises RuntimeError if Nexus can't be asked.
    """
    if api_key in _PREMIUM_CACHE:
        return _PREMIUM_CACHE[api_key]
    endpoint = f"{NEXUS_API_BASE}/users/validate.json"
    try:
        data = json.loads(net.request(endpoint, headers=_api_headers(api_key)))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Nexus API {e.code}") from e
    premium = bool(data.get("is_premium"))
    _PREMIUM_CACHE[api_key] = premium
    return premium


def file_page_url(game_domain: str, mod_id: int, file_id: int | None = None) -> str:
    """Nexus page for one file; ``nmm=1`` opens its "Mod Manager Download" view."""
    url = f"https://www.nexusmods.com/{game_domain}/mods/{int(mod_id)}"
    if file_id:
        url += f"?tab=files&file_id={int(file_id)}&nmm=1"
    return url


def get_mod_files_data(game_domain: str, mod_id: int, api_key: str) -> dict:
    """
    Fetch files.json for a mod. Returns ``{"files": [...], "file_updates": [...]}``.

    ``files`` are file dicts (file_id, name, version, category_name,
    uploaded_timestamp, …); ``file_updates`` links old files to the files
    that replaced them (old_file_id → new_file_id), as set by the author.
    """
    endpoint = f"{NEXUS_API_BASE}/games/{game_domain}/mods/{mod_id}/files.json"
    try:
        data = json.loads(net.request(endpoint, headers=_api_headers(api_key)))
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"Nexus API {e.code}: {body}") from e

    if not isinstance(data, dict):
        data = {}
    files = data.get("files") or []
    # Normalise: ensure file_id key exists
    for f in files:
        if "file_id" not in f and "id" in f:
            f["file_id"] = f["id"][0] if isinstance(f["id"], list) else f["id"]
    return {"files": files, "file_updates": data.get("file_updates") or []}


def get_mod_files(game_domain: str, mod_id: int, api_key: str) -> list[dict]:
    """
    Fetch file list for a mod. Returns list of file dicts
    (file_id, name, version, category_name, uploaded_timestamp, …).
    """
    return get_mod_files_data(game_domain, mod_id, api_key)["files"]


_MAIN_CATEGORIES = ("MAIN", "Main")


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _follow_file_updates(start: int, file_updates: list, known: dict) -> int:
    """Last file in the author's update chain from ``start`` that still exists."""
    successor: dict[int, tuple] = {}
    for link in file_updates or []:
        old, new = _as_int(link.get("old_file_id")), _as_int(link.get("new_file_id"))
        if old is None or new is None or old == new:
            continue
        ts = link.get("uploaded_timestamp") or 0
        if old not in successor or ts >= successor[old][1]:
            successor[old] = (new, ts)
    current, seen = start, {start}
    while current in successor:
        nxt = successor[current][0]
        if nxt in seen:
            break
        seen.add(nxt)
        if nxt in known:
            start = nxt
        current = nxt
    return start


def _is_numeric_version(v: str) -> bool:
    parts = str(v).strip().lstrip("vV").split(".")
    return bool(parts) and all(p.isdigit() for p in parts)


def _not_newer(candidate: str, installed: str) -> bool:
    """True if ``candidate`` is clearly not newer than ``installed``."""
    if not candidate or not installed:
        return False
    a, b = str(candidate).strip(), str(installed).strip()
    if a == b:
        return True
    if _is_numeric_version(a) and _is_numeric_version(b):
        return version_key(a.lstrip("vV")) <= version_key(b.lstrip("vV"))
    return False


def check_update(game_domain: str, mod_id: int, current_file_id, api_key: str,
                 current_version: str = "", installed_info: dict | None = None) -> dict | None:
    """Return the file that replaces the installed one, or None.

    Only real updates count. A mod with several MAIN files (variants such as
    resolutions or editions) does not report the most recently uploaded
    variant as an update of another one:

    1. The author's update chain (``file_updates``) from the installed file
       is followed first.
    2. Without a chain, a newer MAIN file with the same name as the installed
       file counts as its update.
    3. If the installed file is gone or was moved out of MAIN and the mod
       has exactly one MAIN file left, that one is the update.

    An unknown installed file ID never reports an update, and neither does a
    candidate whose version is the same as (or older than) ``current_version``.

    If ``installed_info`` is a dict, the installed file's upload time from the
    same files.json answer is put into it as ``uploaded_timestamp``, so the
    mod list can show the date without a request of its own.
    """
    current = _as_int(current_file_id)
    if current is None:
        return None
    data = get_mod_files_data(game_domain, mod_id, api_key)
    files = [f for f in data["files"] if _as_int(f.get("file_id")) is not None]
    by_id = {_as_int(f["file_id"]): f for f in files}
    if installed_info is not None:
        uploaded = _as_int((by_id.get(current) or {}).get("uploaded_timestamp"))
        if uploaded:
            installed_info["uploaded_timestamp"] = uploaded
    main_files = [f for f in files if f.get("category_name") in _MAIN_CATEGORIES]

    candidate = None
    newest = _follow_file_updates(current, data["file_updates"], by_id)
    if newest != current:
        candidate = by_id[newest]
    else:
        installed = by_id.get(current)
        if installed is not None:
            ts = installed.get("uploaded_timestamp") or 0
            same = [f for f in main_files
                    if f.get("name") == installed.get("name")
                    and (f.get("uploaded_timestamp") or 0) > ts]
            if same:
                candidate = max(same, key=lambda f: f.get("uploaded_timestamp") or 0)
            elif installed.get("category_name") not in _MAIN_CATEGORIES and len(main_files) == 1:
                candidate = main_files[0]
        elif len(main_files) == 1:
            candidate = main_files[0]

    if candidate is None or _as_int(candidate.get("file_id")) == current:
        return None
    if _not_newer(candidate.get("version") or "", current_version or ""):
        return None
    return candidate


def version_key(v: str) -> list:
    """Sortierkey für Versionsstrings: numerische Segmente numerisch, Rest als String."""
    parts = []
    for part in str(v).split("."):
        try:
            parts.append((0, int(part)))
        except ValueError:
            parts.append((1, part))
    return parts


def filter_changelogs(changelogs: dict, installed_version: str) -> dict:
    """Gibt nur Einträge zurück, deren Version neuer als installed_version ist."""
    if not installed_version:
        return changelogs
    try:
        installed_key = version_key(installed_version)
        return {v: t for v, t in changelogs.items() if version_key(v) > installed_key}
    except Exception:
        return changelogs


def get_mod_changelogs(game_domain: str, mod_id: int, api_key: str) -> dict:
    """GET /games/{domain}/mods/{mod_id}/changelogs.json — returns {version: text}"""
    endpoint = f"{NEXUS_API_BASE}/games/{game_domain}/mods/{mod_id}/changelogs.json"
    try:
        data = json.loads(net.request(endpoint, headers=_api_headers(api_key)))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def get_tracked_mods(api_key: str) -> list[dict]:
    """GET /user/tracked_mods.json — returns list of {mod_id, domain_name, ...}"""
    endpoint = f"{NEXUS_API_BASE}/user/tracked_mods.json"
    try:
        return json.loads(net.request(endpoint, headers=_api_headers(api_key)))
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"Nexus API {e.code}: {body}") from e


def search_by_md5(game_domain: str, md5_hash: str, api_key: str) -> dict | None:
    """Query Nexus md5_search. Returns dict with mod_id, file_id, name, version, url or None."""
    endpoint = f"{NEXUS_API_BASE}/games/{game_domain}/mods/md5_search/{md5_hash}.json"
    try:
        data = json.loads(net.request(endpoint, headers=_api_headers(api_key)))
    except Exception:
        return None
    if not data:
        return None
    first = data[0]
    try:
        mod = first["mod"]
        fd = first["file_details"]
        mod_id = mod["mod_id"]
        return {
            "mod_id": mod_id,
            "file_id": fd["file_id"],
            "name": mod["name"],
            "version": fd.get("version"),
            "uploaded_timestamp": _as_int(fd.get("uploaded_timestamp")),
            "url": f"https://www.nexusmods.com/{game_domain}/mods/{mod_id}",
        }
    except (KeyError, TypeError):
        return None


def fetch_collection(slug: str, api_key: str) -> dict | None:
    """Fetch collection metadata from Nexus API. Returns None on any failure."""
    endpoint = f"{NEXUS_API_BASE}/collections/{slug}.json"
    try:
        return json.loads(net.request(endpoint, headers=_api_headers(api_key)))
    except Exception:
        return None


def fetch_collection_graphql(slug: str, api_key: str) -> dict | None:
    url = "https://api.nexusmods.com/v2/graphql"
    headers = _api_headers(api_key) | {"Content-Type": "application/json"}
    query = {
        "query": """
        query GetCollection($slug: String!) {
            collection(slug: $slug) {
                name
                game { domainName }
                latestPublishedRevision {
                    downloadLink
                    modFiles {
                        optional
                        fileId
                        file {
                            modId
                            mod { name }
                        }
                    }
                }
            }
        }
        """,
        "variables": {"slug": slug},
    }
    try:
        raw = net.request(url, data=json.dumps(query).encode(), headers=headers)
        response = json.loads(raw)
    except Exception as e:
        logging.warning("fetch_collection_graphql network error: %s", e)
        return None

    if response.get("errors"):
        logging.warning("fetch_collection_graphql API errors: %s", response["errors"])
        return None

    try:
        col = response["data"]["collection"]
        rev = col["latestPublishedRevision"]
        game_domain = col["game"]["domainName"]
        col_name = col["name"]
        mods = []
        for mf in rev.get("modFiles", []):
            f = mf.get("file") or {}
            mods.append({
                "mod_id": f.get("modId"),
                "file_id": mf.get("fileId"),
                "game_domain": game_domain,
                "name": (f.get("mod") or {}).get("name") or "",
                "optional": mf.get("optional", False),
            })
        return {"name": col_name, "game_domain": game_domain, "mods": mods,
                "download_link": rev.get("downloadLink")}
    except (KeyError, TypeError) as e:
        logging.warning("fetch_collection_graphql parse error: %s | response: %s", e, response)
        return None


def fetch_collection_download_link(slug: str, api_key: str) -> str:
    """Ask for the API path of the latest revision's package. One request, no retry."""
    query = {
        "query": "query GetCollectionPackage($slug: String!) { collection(slug: $slug) "
                 "{ latestPublishedRevision { downloadLink } } }",
        "variables": {"slug": slug},
    }
    raw = net.request("https://api.nexusmods.com/v2/graphql", data=json.dumps(query).encode(),
                      headers=_api_headers(api_key) | {"Content-Type": "application/json"},
                      max_retries=1)
    try:
        link = json.loads(raw)["data"]["collection"]["latestPublishedRevision"]["downloadLink"]
    except (KeyError, TypeError, ValueError) as e:
        raise CollectionAccessError("Nexus does not know this collection (any more)") from e
    if not link:
        raise CollectionAccessError("Nexus offers no package for this collection")
    return link


# Only plain segments, so a link from the API can't steer the request (which
# carries the API key) to another host or path.
_COLLECTION_LINK = re.compile(r"(?:https://api\.nexusmods\.com)?(/v2/collections(?:/[A-Za-z0-9_-]+)+)")


def get_collection_package_url(download_link: str, api_key: str) -> str:
    """Resolve a revision's ``downloadLink`` to a CDN URL. One request, no retry.

    ``downloadLink`` is an API path that answers with a list of mirrors, not
    the archive itself. Raises CollectionAccessError when Nexus refuses it to
    this account.
    """
    m = _COLLECTION_LINK.fullmatch(download_link or "")
    if not m:
        raise CollectionAccessError("Nexus sent an unexpected link for the collection package")
    try:
        data = json.loads(net.request(f"https://api.nexusmods.com{m.group(1)}",
                                      headers=_api_headers(api_key), max_retries=1))
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise NexusRateLimitError(_retry_after(e)) from e
        if e.code in (401, 403):
            raise CollectionAccessError(
                "Nexus refused the collection package. It may need a Premium account "
                "or a valid API key."
            ) from e
        raise
    links = data.get("download_links") if isinstance(data, dict) else data
    for link in links if isinstance(links, list) else []:
        uri = link.get("URI") if isinstance(link, dict) else None
        if isinstance(uri, str) and uri.lower().startswith("https://"):
            return uri
    raise CollectionAccessError("Nexus offers no download for the collection package")


def download_file(url: str, dest: Path, on_progress=None, expected_md5: str | None = None,
                  max_bytes: int = MAX_MOD_DOWNLOAD, cancel=None) -> None:
    """
    Download URL to dest. Calls on_progress(downloaded_bytes, total_bytes) if given.
    Raises LimitExceededError (and removes the partial file) above max_bytes.
    With ``cancel`` (core.cancel.CancelToken) it raises DownloadCancelled once
    the token is cancelled, and removes the partial file as well.
    """
    parsed = urllib.parse.urlsplit(url)
    safe_url = urllib.parse.urlunsplit(
        parsed._replace(path=urllib.parse.quote(parsed.path, safe="/:@!$&'()*+,;="))
    )
    req = urllib.request.Request(safe_url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    hasher = hashlib.md5() if expected_md5 else None
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with net.urlopen(req, timeout=net.DEFAULT_TIMEOUT) as resp, dest.open("wb") as f:
            net.stream_to_file(
                resp, f, max_bytes=max_bytes, on_progress=on_progress,
                on_chunk=hasher.update if hasher else None, cancel=cancel,
            )
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if expected_md5 and hasher:
        actual = hasher.hexdigest()
        if actual.lower() != expected_md5.lower():
            dest.unlink(missing_ok=True)
            raise RuntimeError(
                f"Checksum mismatch for {dest.name}: expected {expected_md5}, got {actual}"
            )


_UNSAFE_FILENAME_CHARS = re.compile(r'[\x00-\x1f/\\]')


def _clean_filename(name: str) -> str:
    name = _UNSAFE_FILENAME_CHARS.sub("_", name).strip().strip(".")
    return name[:200]


def nxm_archive_filename(dl_url: str, nxm: dict, file_entry: dict | None = None) -> str:
    """Choose the local file name for an NXM download.

    Prefers the archive name Nexus reports for the file (``file_name``), then
    the percent-decoded last segment of the CDN URL, then a generic name. The
    result is a single path component; the extension may still be missing or
    wrong, which installer.ensure_archive_suffix() fixes after the download.
    """
    candidates = []
    if file_entry and isinstance(file_entry.get("file_name"), str):
        candidates.append(file_entry["file_name"])
    url_path = urllib.parse.urlsplit(dl_url).path
    candidates.append(urllib.parse.unquote(url_path.rsplit("/", 1)[-1]))
    for raw in candidates:
        name = _clean_filename(raw)
        if name:
            return name
    return f"mod_{nxm['mod_id']}_{nxm['file_id']}"
