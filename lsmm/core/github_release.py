"""Download one asset of a GitHub release and check it against GitHub's digest."""
from __future__ import annotations

import hashlib
import json
import logging
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from lsmm.core import net
from lsmm.core.limits import MAX_FRAMEWORK_DOWNLOAD

logger = logging.getLogger(__name__)

USER_AGENT = "linux-mod-manager/1.0"
_API = "https://api.github.com/repos/{repo}/releases?per_page=50"


def find_asset(repo: str, matches) -> tuple[str, dict]:
    """``(tag, asset)`` of the newest release with an asset ``matches(name)`` accepts.

    Reads the release list instead of /releases/latest, which answers 404
    for repositories that only publish pre-releases (nightly builds).
    One request; raises RuntimeError when nothing fits.
    """
    try:
        releases = json.loads(net.request(
            _API.format(repo=repo),
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        ))
    except (OSError, ValueError, urllib.error.HTTPError) as error:
        raise RuntimeError(f"Could not query the releases of {repo}: {error}") from error
    for release in releases if isinstance(releases, list) else []:
        if release.get("draft"):
            continue
        for asset in release.get("assets") or []:
            if matches(asset.get("name", "")):
                return release.get("tag_name", "unknown"), asset
    raise RuntimeError(f"No matching download found in the releases of {repo}")


def download_asset(asset: dict, dest: Path, on_progress=None) -> str:
    """Download ``asset`` to ``dest`` and verify its SHA-256. Returns the hash.

    GitHub publishes a ``digest`` for every asset uploaded since mid-2025. A
    mismatch raises RuntimeError and removes the file; an asset without a
    digest is accepted with a warning, since there is nothing to compare.
    """
    request = urllib.request.Request(
        asset["browser_download_url"], headers={"User-Agent": USER_AGENT}
    )
    sha = hashlib.sha256()
    try:
        with net.urlopen(request, timeout=120) as response, dest.open("wb") as output:
            net.stream_to_file(
                response, output, max_bytes=MAX_FRAMEWORK_DOWNLOAD,
                on_progress=on_progress, on_chunk=sha.update,
            )
        expected = str(asset.get("digest") or "")
        if expected.startswith("sha256:"):
            if sha.hexdigest() != expected[len("sha256:"):].lower():
                raise RuntimeError(
                    f"{asset.get('name')}: SHA-256 does not match the one on GitHub, "
                    "the download was discarded"
                )
        else:
            logger.warning("%s has no digest on GitHub; checksum not verified", asset.get("name"))
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return sha.hexdigest()


def fetch_zip_member(asset: dict, filename: str, on_progress=None) -> bytes:
    """Download a zip ``asset`` and return the one file called ``filename``."""
    with tempfile.TemporaryDirectory(prefix="lsmm_release_") as tmp:
        archive = Path(tmp) / "asset.zip"
        download_asset(asset, archive, on_progress=on_progress)
        with zipfile.ZipFile(archive) as z:
            for member in z.infolist():
                if member.filename.replace("\\", "/").rsplit("/", 1)[-1].casefold() != filename.casefold():
                    continue
                if member.file_size > MAX_FRAMEWORK_DOWNLOAD:
                    raise RuntimeError(f"{filename} is too large")
                return z.read(member)
    raise RuntimeError(f"{asset.get('name')} contains no {filename}")
