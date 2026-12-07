"""Open web pages and other URIs in the user's default application.

The browser is started through ``xdg-open`` in its own session with stdout
and stderr sent to /dev/null. Launching it from inside the process (Gio,
Gtk.UriLauncher, Gtk.LinkButton) would let a freshly started browser inherit
LSMM's terminal, and its console warnings (Flatpak sandbox, zypak, MESA, …)
would look like LSMM errors.
"""
import logging
import shutil
import subprocess
import threading
import time
from collections import deque

logger = logging.getLogger(__name__)

# Tried in order; the first one found on PATH is used.
OPENERS = (["xdg-open"], ["gio", "open"])


# Safety net against loops (#146: one bug opened the same Nexus page 186
# times and Nexus blocked the IP). No caller needs more than this.
SAME_URI_SECONDS = 5.0       # the same URI again within this time is ignored
MAX_OPENS = 8                # at most this many web pages ...
WINDOW_SECONDS = 60.0        # ... within this time
_GUARD_LOCK = threading.Lock()
_RECENT: deque = deque()     # (time, uri) of pages opened recently
_clock = time.monotonic


def reset_open_guard() -> None:
    """Forget recently opened pages (tests)."""
    with _GUARD_LOCK:
        _RECENT.clear()


def _guard(uri: str) -> str | None:
    """Why ``uri`` must not be opened now, or None if it may."""
    if not uri.startswith(("http://", "https://")):
        return None  # steam:// etc. are not web requests
    now = _clock()
    with _GUARD_LOCK:
        while _RECENT and now - _RECENT[0][0] > WINDOW_SECONDS:
            _RECENT.popleft()
        if any(u == uri and now - t < SAME_URI_SECONDS for t, u in _RECENT):
            return "same page was just opened"
        if len(_RECENT) >= MAX_OPENS:
            return f"more than {MAX_OPENS} pages in {WINDOW_SECONDS:.0f}s"
        _RECENT.append((now, uri))
    return None


def open_uri(uri: str) -> bool:
    """Open ``uri`` quietly. Returns False if no opener could be started.

    Web pages are rate-limited (see ``_guard``): a repeated or runaway call
    is refused and logged instead of flooding the browser and the server.
    """
    reason = _guard(uri)
    if reason is not None:
        logger.warning("Not opening %s: %s (loop protection)", uri, reason)
        return False
    for cmd in OPENERS:
        if shutil.which(cmd[0]) is None:
            continue
        try:
            subprocess.Popen(
                [*cmd, uri],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            logger.debug("Opened %s with %s", uri, cmd[0])
            return True
        except OSError as e:
            logger.info("Could not run %s for %s: %s", cmd[0], uri, e)
    logger.warning("No way to open %s (xdg-open / gio not found)", uri)
    return False


def quiet_link_button(button) -> None:
    """Make a Gtk.LinkButton open its URI through open_uri()."""
    def on_activate(btn):
        open_uri(btn.get_uri())
        return True  # handled: GTK must not open it a second time
    button.connect("activate-link", on_activate)
