"""Install the missing mods of a modpack (Nexus collection) profile.

Two ways, depending on the account:

* Nexus Premium: every missing file goes straight into the download queue.
* Free account: Nexus wants one click on the website per file. LSMM opens the
  exact file page, the user clicks "Mod Manager Download", the nxm:// link
  lands in the queue, and as soon as that mod is installed LSMM opens the
  next one. Nothing is downloaded without that click.
"""
import logging
import subprocess
import threading

from lsmm.gui.handlers import nxm as downloads

logger = logging.getLogger(__name__)


def _glib():
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib as _GLib
    return _GLib


def open_uri(uri: str) -> bool:
    """Open a web page in the default browser. Returns False if nothing opened.

    Gio goes through the desktop portal inside Flatpak and does not tie the
    browser's console output to LSMM. xdg-open is the fallback, with its
    output silenced so browser warnings don't look like LSMM errors.
    """
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
        if Gio.AppInfo.launch_default_for_uri(uri, None):
            return True
    except Exception as e:
        logger.info("Gio could not open %s: %s", uri, e)
    try:
        subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError as e:
        logger.warning("Could not open %s: %s", uri, e)
        return False


def missing_mods(collection_mods: list[dict], installed_ids: set, include_optional: bool = False) -> list[dict]:
    """Collection entries whose Nexus mod is not installed, in collection order."""
    out = []
    for mod in collection_mods or []:
        mod_id = mod.get("mod_id")
        if not mod_id or int(mod_id) in installed_ids:
            continue
        if mod.get("optional") and not include_optional:
            continue
        out.append(mod)
    return out


class GuidedSession:
    """Walks a free account through the missing files, one website click each."""

    def __init__(self, window, mods: list[dict], game_domain: str):
        self.window = window
        self.game_domain = game_domain
        self.remaining = list(mods)
        self.total = len(mods)
        self.current: dict | None = None

    @property
    def done(self) -> int:
        return self.total - len(self.remaining)

    def start(self) -> None:
        stop_guided()
        global _SESSION
        _SESSION = self
        downloads.add_listener(self._on_download)
        self._open_next()

    def stop(self) -> None:
        downloads.remove_listener(self._on_download)
        global _SESSION
        if _SESSION is self:
            _SESSION = None

    def _open_next(self) -> None:
        from lsmm.core.nexus import file_page_url
        GLib = _glib()
        if not self.remaining:
            self.stop()
            GLib.idle_add(self.window._toast, "Modpack complete — all missing mods are installed")
            return
        self.current = self.remaining[0]
        domain = self.current.get("game_domain") or self.game_domain
        url = file_page_url(domain, self.current["mod_id"], self.current.get("file_id"))
        logger.info("Modpack step %d/%d: opening %s", self.done + 1, self.total, url)
        if not open_uri(url):
            GLib.idle_add(self.window._toast, f"Could not open the browser — open {url} yourself")
            return
        GLib.idle_add(
            self.window._toast,
            f"Mod {self.done + 1} of {self.total}: click “Mod Manager Download” for "
            f"{self.current.get('name') or 'this mod'}",
        )

    def _on_download(self, window, nxm: dict, ok: bool) -> None:
        logger.info("Modpack step: download of mod %s finished (ok=%s)", nxm.get("mod_id"), ok)
        if window is not self.window or not ok:
            return
        mod_id = int(nxm.get("mod_id") or 0)
        before = len(self.remaining)
        self.remaining = [m for m in self.remaining if int(m["mod_id"]) != mod_id]
        if len(self.remaining) == before:
            return  # some other download
        if self.current and int(self.current["mod_id"]) == mod_id:
            self._open_next()


_SESSION: GuidedSession | None = None


def stop_guided() -> None:
    if _SESSION is not None:
        _SESSION.stop()


def start_guided(window, mods: list[dict], game_domain: str) -> GuidedSession:
    session = GuidedSession(window, mods, game_domain)
    session.start()
    return session


def install_all(window, mods: list[dict], game_domain: str, api_key: str,
                on_not_premium=None) -> None:
    """Queue every missing file if the account is Premium, else call on_not_premium."""
    from lsmm.core import nexus
    GLib = _glib()

    def run():
        try:
            premium = nexus.is_premium(api_key)
        except Exception as e:
            logger.warning("Premium check failed: %s", e)
            GLib.idle_add(window._toast, "Could not reach Nexus to check the account — try again later")
            return
        if not premium:
            if on_not_premium:
                GLib.idle_add(on_not_premium)
            return

        def queue():
            count = downloads.queue_collection_files(window, mods, game_domain, api_key)
            window._toast(f"Downloading {count} mods one after another")
        GLib.idle_add(queue)

    threading.Thread(target=run, daemon=True).start()
