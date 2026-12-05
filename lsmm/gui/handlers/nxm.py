import logging
import threading
import time

from lsmm.core.activity import ACTIVITY, ERROR, OK, WARNING
from lsmm.core.config import ARCHIVES_DIR
from lsmm.core.installer import ConflictError, ensure_archive_suffix
from lsmm.core.nexus import NxmExpiredError, nxm_error_message as _nxm_error_message

logger = logging.getLogger(__name__)


def _glib():
    """Import GLib lazily so the NXM flow can be tested without GTK."""
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib as _GLib
    return _GLib


def _target(nxm: dict) -> str:
    return f"{nxm.get('game_domain')} mod {nxm.get('mod_id')} file {nxm.get('file_id')}"


def _report(window, nxm: dict, exc: BaseException, message: str) -> None:
    """Record a failed download and show a toast with a "Details" button."""
    entry = ACTIVITY.add("Download", _target(nxm), ERROR, exc=exc, game=window._game_slug)
    _glib().idle_add(window._toast_details, message, entry)


def do_nxm_import(window, url: str, api_key: str):
    from lsmm.core.nexus import (
        parse_nxm, get_download_link, get_mod_files, download_file, nxm_archive_filename,
    )

    nxm = parse_nxm(url.strip())
    if not nxm:
        window._toast("Invalid NXM URL — expected nxm://...")
        return

    if nxm.get("expires") and int(nxm["expires"]) < int(time.time()):
        window._toast("This Nexus download link has expired — click the download button again on Nexus Mods")
        return

    def run():
        GLib = _glib()
        try:
            GLib.idle_add(window.status_label.set_text, "Getting download link from Nexus...")
            try:
                dl_url = get_download_link(nxm, api_key)
            except Exception as link_err:
                GLib.idle_add(window._progress_done)
                GLib.idle_add(window.status_label.set_text, "Ready")
                _report(window, nxm, link_err, _nxm_error_message(link_err))
                return

            file_entry = None
            try:
                files = get_mod_files(nxm["game_domain"], nxm["mod_id"], api_key)
                file_entry = next((f for f in files if f.get("file_id") == nxm["file_id"]), None)
                expected_md5 = file_entry.get("md5") if file_entry else None
            except Exception:
                expected_md5 = None

            filename = nxm_archive_filename(dl_url, nxm, file_entry)
            slug = window._game_slug or "unknown"
            dest = ARCHIVES_DIR / slug / filename

            GLib.idle_add(window.status_label.set_text, f"Downloading {filename}...")
            GLib.idle_add(window._progress_set, 0.0)

            def on_dl_progress(downloaded: int, total: int) -> None:
                if total > 0:
                    GLib.idle_add(window._progress_set, downloaded / total)

            download_file(dl_url, dest, on_progress=on_dl_progress, expected_md5=expected_md5)
            # The CDN URL does not always carry the archive's extension; pick
            # the format from the file content so extract() can handle it.
            dest = ensure_archive_suffix(dest)
            filename = dest.name

            GLib.idle_add(window.status_label.set_text, f"Installing {filename}...")
            GLib.idle_add(window._progress_start_pulse)
            nexus_meta = {
                "game_domain": nxm["game_domain"],
                "mod_id": nxm["mod_id"],
                "file_id": nxm["file_id"],
            }
            if file_entry:
                for key in ("version", "size_kb", "uploaded_timestamp"):
                    if file_entry.get(key) is not None:
                        nexus_meta[key] = file_entry[key]
            try:
                window.engine.install(dest, nexus_meta=nexus_meta)
            except ConflictError as ce:
                from lsmm.gui.handlers.install import ask_conflict
                confirmed = ask_conflict(window, ce.conflicts, filename)
                if confirmed:
                    window.engine.install(dest, force=True, nexus_meta=nexus_meta)
                else:
                    ACTIVITY.add("Download", filename, WARNING,
                                 f"Not installed: {len(ce.conflicts)} conflicting file(s)",
                                 game=window._game_slug)
                    GLib.idle_add(window._progress_done)
                    GLib.idle_add(window.status_label.set_text, "Ready")
                    return

            GLib.idle_add(window._progress_done)
            GLib.idle_add(window.status_label.set_text, "Ready")
            GLib.idle_add(window._refresh_all)
            ACTIVITY.add("Download", filename, OK, "Downloaded and installed from Nexus",
                         game=window._game_slug)
            GLib.idle_add(window._toast, f"Installed: {filename}")

        except NxmExpiredError:
            ACTIVITY.add("Download", _target(nxm), WARNING, "Download link expired",
                         game=window._game_slug)
            GLib.idle_add(window._progress_done)
            GLib.idle_add(window.status_label.set_text, "Ready")
            GLib.idle_add(
                window._toast,
                "This Nexus download link has expired. "
                "Click 'Mod Manager Download' on Nexus again.",
            )
        except Exception as e:
            logger.exception("NXM import error")
            GLib.idle_add(window._progress_done)
            GLib.idle_add(window.status_label.set_text, "Ready")
            _report(window, nxm, e, _nxm_error_message(e))

    threading.Thread(target=run, daemon=True).start()
