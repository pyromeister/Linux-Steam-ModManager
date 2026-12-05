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

logger = logging.getLogger(__name__)

# Tried in order; the first one found on PATH is used.
OPENERS = (["xdg-open"], ["gio", "open"])


def open_uri(uri: str) -> bool:
    """Open ``uri`` quietly. Returns False if no opener could be started."""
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
