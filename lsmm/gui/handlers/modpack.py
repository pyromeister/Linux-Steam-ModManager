"""Install the missing mods of a modpack (Nexus collection) profile.

Two ways, depending on the account:

* Nexus Premium: every missing file goes straight into the download queue.
* Free account: Nexus wants one click on the website per file. LSMM opens the
  exact file page, the user clicks "Mod Manager Download", the nxm:// link
  lands in the queue, and as soon as that mod is installed LSMM opens the
  next one. Nothing is downloaded without that click.
"""
import logging
import re
import subprocess
import threading
import time
from pathlib import Path

from lsmm.gui.handlers import nxm as downloads

logger = logging.getLogger(__name__)

ARCHIVE_SUFFIXES = {".zip", ".7z", ".rar"}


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


def nexus_mod_id_from_filename(name: str) -> int | None:
    """Mod ID in a Nexus manual-download name ``<name>-<mod id>-<version>-<time>``.

    It is the first all-digit part after the name; the last part is the
    upload timestamp. Returns None for names that don't look like that.
    """
    stem = name.rsplit(".", 1)[0]
    parts = stem.split("-")
    if len(parts) < 3 or not re.fullmatch(r"\d{9,11}", parts[-1]):
        return None
    for part in parts[1:-1]:
        if part.isdigit():
            return int(part)
    return None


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

    def __init__(self, window, mods: list[dict], game_domain: str, api_key: str = ""):
        self.window = window
        self.game_domain = game_domain
        self.api_key = api_key
        self.remaining = list(mods)
        self.skipped: list[dict] = []
        self.total = len(mods)
        self.current: dict | None = None
        self.active = False
        self.started_at = time.time()
        # Browser downloads: path -> size at the last scan; picked-up paths.
        self._sizes: dict[Path, int] = {}
        self._taken: set[Path] = set()
        # Called (on any thread) after every change; the guide window sets it.
        self.on_update = None

    @property
    def done(self) -> int:
        """Mods installed in this session."""
        return self.total - len(self.remaining) - len(self.skipped)

    @property
    def position(self) -> int:
        """1-based number of the current mod, counting skipped ones as passed."""
        return self.total - len(self.remaining) + 1

    def start(self) -> None:
        stop_guided()
        global _SESSION
        _SESSION = self
        self.active = True
        downloads.add_listener(self._on_download)
        self._open_next()

    def stop(self) -> None:
        downloads.remove_listener(self._on_download)
        self.active = False
        global _SESSION
        if _SESSION is self:
            _SESSION = None
        self._notify()

    def _notify(self) -> None:
        if self.on_update:
            try:
                self.on_update(self)
            except Exception:
                logger.exception("Modpack guide update failed")

    def reopen(self) -> None:
        """Open the current file page again (e.g. after logging in on Nexus)."""
        if self.current:
            self._open_current()

    def skip(self) -> None:
        """Leave the current mod for later and go on with the next one."""
        if self.current and self.current in self.remaining:
            self.remaining.remove(self.current)
            self.skipped.append(self.current)
        self._open_next()

    def scan_downloads(self, folder: Path) -> list[Path]:
        """Install archives the browser saved for a mod we are waiting for.

        A free account may click the manual download instead of "Mod Manager
        Download". Nexus names those files ``<name>-<mod id>-<version>-<time>``.
        A file is taken once its size is unchanged since the last scan and the
        browser's ``.part`` file is gone. Returns the files queued.
        """
        queued = []
        try:
            entries = list(Path(folder).iterdir())
        except OSError:
            return queued
        wanted = {int(m["mod_id"]): m for m in self.remaining}
        for path in entries:
            if path in self._taken or path.suffix.lower() not in ARCHIVE_SUFFIXES:
                continue
            mod = wanted.get(nexus_mod_id_from_filename(path.name))
            if mod is None:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_mtime < self.started_at - 5:
                continue
            if Path(f"{path}.part").exists() or self._sizes.get(path) != stat.st_size:
                self._sizes[path] = stat.st_size
                continue
            self._taken.add(path)
            nxm = {
                "game_domain": mod.get("game_domain") or self.game_domain,
                "mod_id": int(mod["mod_id"]),
                "file_id": int(mod["file_id"]) if mod.get("file_id") else None,
            }
            logger.info("Modpack step: taking browser download %s", path)
            downloads.enqueue(self.window, nxm, self.api_key, quiet=True, local_path=path)
            queued.append(path)
        return queued

    def _open_next(self) -> None:
        GLib = _glib()
        if not self.remaining:
            self.current = None
            self.stop()
            if self.skipped:
                GLib.idle_add(self.window._toast,
                              f"Modpack done — {len(self.skipped)} skipped mod(s) still missing")
            else:
                GLib.idle_add(self.window._toast, "Modpack complete — all missing mods are installed")
            return
        self.current = self.remaining[0]
        self._open_current()

    def _open_current(self) -> None:
        from lsmm.core.nexus import file_page_url
        GLib = _glib()
        domain = self.current.get("game_domain") or self.game_domain
        url = file_page_url(domain, self.current["mod_id"], self.current.get("file_id"))
        logger.info("Modpack step %d/%d: opening %s", self.position, self.total, url)
        self._notify()
        if not open_uri(url):
            GLib.idle_add(self.window._toast, f"Could not open the browser — open {url} yourself")
            return
        GLib.idle_add(
            self.window._toast,
            f"Mod {self.position} of {self.total}: click “Mod Manager Download” for "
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
        else:
            self._notify()


_SESSION: GuidedSession | None = None


def stop_guided() -> None:
    if _SESSION is not None:
        _SESSION.stop()


def start_guided(window, mods: list[dict], game_domain: str, api_key: str = "",
                 on_update=None) -> GuidedSession:
    session = GuidedSession(window, mods, game_domain, api_key)
    session.on_update = on_update
    session.start()
    return session


def downloads_dir() -> Path:
    """The user's download folder (XDG), falling back to ~/Downloads."""
    try:
        GLib = _glib()
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        if folder:
            return Path(folder)
    except Exception:
        pass
    return Path.home() / "Downloads"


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
