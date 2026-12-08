"""Steam library art for the game header and the game list (#156).

Art is read from the local Steam cache first; Steam keeps it there for
every game in the library. Only when it is missing, one download from the
Steam CDN is tried and the result is kept in ~/.cache/lsmm/art. Game art
is never shipped with LSMM (it belongs to the publishers).

Hard guard against request loops (#151): every (app id, kind) gets at most
one download attempt per program run, successful or not, and a run makes
at most MAX_DOWNLOADS_PER_RUN downloads in total.
"""
import logging
import os
import threading
import urllib.request
from pathlib import Path

from lsmm.core import net
from lsmm.core.version import APP_NAME, APP_VERSION

log = logging.getLogger(__name__)

# kind -> file name Steam uses for it
KINDS = {
    "hero": "library_hero.jpg",        # wide background, 3840x1240
    "capsule": "library_600x900.jpg",  # portrait, game list
}

CDN_URLS = (
    "https://shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/{appid}/{file}",
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{file}",
)

MAX_BYTES = 8 * 1024 * 1024
MAX_DOWNLOADS_PER_RUN = 40
DOWNLOAD_TIMEOUT = 15

_lock = threading.Lock()
_attempted: set[tuple[str, str]] = set()
_downloads = 0


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "lsmm" / "art"


def _cached_path(appid: str, kind: str) -> Path:
    return cache_dir() / f"{appid}_{kind}.jpg"


def find_local(steam_root: Path | None, appid: str | int, kind: str) -> Path | None:
    """Art Steam already keeps on disk, or a copy LSMM downloaded earlier."""
    appid = str(appid)
    file = KINDS[kind]
    if steam_root is not None:
        cache = Path(steam_root) / "appcache" / "librarycache"
        candidates = [cache / f"{appid}_{file}", cache / appid / file]
        app_dir = cache / appid
        if app_dir.is_dir():
            # Newer clients keep some files in a hashed sub folder.
            candidates.extend(sorted(app_dir.glob(f"*/{file}")))
        for path in candidates:
            if path.is_file() and path.stat().st_size > 0:
                return path
    cached = _cached_path(appid, kind)
    if cached.is_file() and cached.stat().st_size > 0:
        return cached
    return None


def _claim_attempt(appid: str, kind: str) -> bool:
    """True exactly once per (appid, kind) and run, within the run budget."""
    global _downloads
    with _lock:
        key = (appid, kind)
        if key in _attempted or _downloads >= MAX_DOWNLOADS_PER_RUN:
            return False
        _attempted.add(key)
        _downloads += 1
        return True


def download(appid: str | int, kind: str) -> Path | None:
    """Fetch missing art once from the Steam CDN; None if not possible.

    Blocking: call from a worker thread.
    """
    appid = str(appid)
    if not appid.isdigit() or kind not in KINDS:
        return None
    if not _claim_attempt(appid, kind):
        return None
    dest = _cached_path(appid, kind)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    for template in CDN_URLS:
        url = template.format(appid=appid, file=KINDS[kind])
        req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
        try:
            with net.urlopen(req, timeout=DOWNLOAD_TIMEOUT) as resp, tmp.open("wb") as f:
                ctype = resp.headers.get("Content-Type", "")
                if ctype and not ctype.startswith("image/"):
                    raise ValueError(f"not an image: {ctype}")
                net.stream_to_file(resp, f, max_bytes=MAX_BYTES)
            tmp.replace(dest)
            return dest
        except Exception as e:  # noqa: BLE001 - art is optional, never fatal
            log.info("Steam art %s/%s not available from %s: %s", appid, kind, url, e)
            tmp.unlink(missing_ok=True)
    return None


def reset_for_tests() -> None:
    global _downloads
    with _lock:
        _attempted.clear()
        _downloads = 0
