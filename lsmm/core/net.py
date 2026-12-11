"""Hardened HTTP client for LSMM. Use instead of urllib directly."""
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from lsmm.core.limits import LimitExceededError, format_size

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30
RETRY_STATUSES = {502, 503, 504}
MAX_RETRIES = 3
BACKOFF_BASE = 1.5


class InsecureURLError(urllib.error.URLError):
    """Raised when a request or redirect would leave HTTPS."""


def require_https(url: str) -> str:
    """Return url unchanged if it uses HTTPS, else raise InsecureURLError."""
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme != "https":
        raise InsecureURLError(f"refusing non-HTTPS URL: {url}")
    return url


class _HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only when the target is HTTPS as well.

    Without this, a redirect to plain HTTP would resend request headers
    such as the Nexus API key in clear text.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_https(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HTTPSOnlyRedirectHandler)


def urlopen(req: urllib.request.Request | str, timeout: float = DEFAULT_TIMEOUT):
    """HTTPS-only replacement for urllib.request.urlopen.

    Rejects non-HTTPS URLs up front and any redirect that leaves HTTPS.
    """
    url = req.full_url if isinstance(req, urllib.request.Request) else req
    require_https(url)
    return _OPENER.open(req, timeout=timeout)


def request(
    url: str,
    *,
    headers: dict | None = None,
    data: bytes | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    max_retries: int = MAX_RETRIES,
) -> bytes:
    """HTTP request with timeout and retry on transient errors.

    Raises urllib.error.HTTPError on non-retryable HTTP errors,
    urllib.error.URLError on connection failures after retries exhausted.
    """
    req = urllib.request.Request(url, data=data, headers=headers or {})
    for attempt in range(max_retries):
        try:
            with urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except InsecureURLError:
            raise
        except urllib.error.HTTPError as e:
            if e.code not in RETRY_STATUSES or attempt >= max_retries - 1:
                raise
            wait = BACKOFF_BASE ** attempt
            log.warning("HTTP %d on %s, retry %d/%d in %.1fs", e.code, url, attempt + 1, max_retries, wait)
            time.sleep(wait)
        except urllib.error.URLError as e:
            if attempt >= max_retries - 1:
                raise
            wait = BACKOFF_BASE ** attempt
            log.warning("URL error on %s: %s, retry %d/%d in %.1fs", url, e, attempt + 1, max_retries, wait)
            time.sleep(wait)


def stream_to_file(resp, fileobj, *, max_bytes: int, on_progress=None, on_chunk=None,
                   chunk_size: int = 65536, cancel=None) -> int:
    """Copy an HTTP response body into fileobj, enforcing max_bytes.

    Rejects up front when Content-Length is larger than max_bytes and aborts
    mid-stream once more than max_bytes arrive (the header can be missing or
    wrong). With ``cancel`` (a core.cancel.CancelToken) it stops between
    chunks once the token is cancelled and raises DownloadCancelled.
    The caller is responsible for deleting the partial file.
    Returns the number of bytes written.
    """
    total = int(resp.headers.get("Content-Length", 0) or 0)
    if total > max_bytes:
        raise LimitExceededError(
            f"Download is too large ({format_size(total)}; limit {format_size(max_bytes)})"
        )
    downloaded = 0
    while True:
        if cancel is not None:
            cancel.check()
        chunk = resp.read(chunk_size)
        if not chunk:
            break
        downloaded += len(chunk)
        if downloaded > max_bytes:
            raise LimitExceededError(
                f"Download exceeded the size limit of {format_size(max_bytes)} and was stopped"
            )
        fileobj.write(chunk)
        if on_chunk:
            on_chunk(chunk)
        if on_progress:
            on_progress(downloaded, total)
    return downloaded
