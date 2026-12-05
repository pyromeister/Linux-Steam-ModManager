"""Hardened HTTP client for LSMM. Use instead of urllib directly."""
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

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
