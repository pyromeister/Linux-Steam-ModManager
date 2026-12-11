"""Nexus downloads: nxm:// links and modpack batches, one at a time.

Every download goes through one queue. A single worker takes the jobs in
order, so several quick clicks on "Mod Manager Download" (or a whole
collection) never install in parallel and never ask two conflict questions
at once.

The running download can be cancelled (core.cancel): the transfer stops,
the partial archive is removed and the worker goes on with the next job.
An install that has already started is never interrupted.
"""
import logging
import shutil
import threading
import time
from collections import deque

from lsmm.core import cancel as _cancel
from lsmm.core.activity import ACTIVITY, ERROR, OK, WARNING
from lsmm.core.config import ARCHIVES_DIR
from lsmm.core.fomod import detect_fomod
from lsmm.core.installer import ConflictError, ensure_archive_suffix
from lsmm.core.nexus import (
    NexusRateLimitError, NxmExpiredError, nxm_error_message as _nxm_error_message,
)

logger = logging.getLogger(__name__)

# How often a job waits and retries after Nexus answers 429.
RATE_LIMIT_RETRIES = 3
RATE_LIMIT_DEFAULT_WAIT = 30.0
RATE_LIMIT_MAX_WAIT = 120.0

_QUEUE: deque = deque()
_LOCK = threading.Lock()
_running = False
# Called as listener(window, nxm, ok) after every job, on the worker thread.
_LISTENERS: list = []
# Waits between rate-limit retries; None waits on the job's cancel token,
# so a cancel ends the wait at once. Tests replace it.
_sleep = None
# (game_domain, mod_id) -> installed mod name, for updates downloaded through
# the browser: such a download replaces the mod instead of installing a copy.
_UPDATE_TARGETS: dict = {}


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


def expect_update(game_domain: str, mod_id, mod_name: str) -> None:
    """The next download of this Nexus mod updates ``mod_name`` in place."""
    with _LOCK:
        _UPDATE_TARGETS[(str(game_domain), int(mod_id))] = mod_name


def _take_update_target(window, nxm: dict) -> str | None:
    """Installed mod that this download updates, if one is expected and still there."""
    from lsmm.core.installer import load_manifest
    try:
        key = (str(nxm.get("game_domain")), int(nxm.get("mod_id")))
    except (TypeError, ValueError):
        return None
    with _LOCK:
        mod_name = _UPDATE_TARGETS.pop(key, None)
    if mod_name is None:
        return None
    try:
        if mod_name in load_manifest(window.engine.game_slug):
            return mod_name
    except Exception:
        logger.exception("Could not read the manifest for update of %s", mod_name)
    return None


# ── Queue ────────────────────────────────────────────────────────────────────

def add_listener(listener) -> None:
    if listener not in _LISTENERS:
        _LISTENERS.append(listener)


def remove_listener(listener) -> None:
    if listener in _LISTENERS:
        _LISTENERS.remove(listener)


def pending() -> int:
    """Downloads waiting behind the one that is running."""
    with _LOCK:
        return len(_QUEUE)


def clear_queue() -> int:
    """Drop every waiting download (the running one finishes). Returns how many."""
    with _LOCK:
        dropped = len(_QUEUE)
        _QUEUE.clear()
    return dropped


def enqueue(window, nxm: dict, api_key: str, quiet: bool = False, local_path=None) -> None:
    """Queue one Nexus file for download and install; starts the worker if idle.

    With ``local_path`` the file was already downloaded (e.g. by the browser)
    and is only installed, with ``nxm`` as its Nexus metadata.
    """
    global _running
    logger.info("Queued Nexus %s: %s", "file" if local_path else "download", _target(nxm))
    with _LOCK:
        _QUEUE.append((window, nxm, api_key, local_path))
        start = not _running
        if start:
            _running = True
        waiting = len(_QUEUE)
    if start:
        threading.Thread(target=_drain, daemon=True).start()
    elif not quiet:
        window._toast(f"Queued for download ({waiting} waiting)")


def _drain() -> None:
    global _running
    try:
        while True:
            with _LOCK:
                if not _QUEUE:
                    return
                window, nxm, api_key, local_path = _QUEUE.popleft()
            ok = _download_and_install(window, nxm, api_key, local_path)
            for listener in list(_LISTENERS):
                try:
                    listener(window, nxm, ok)
                except Exception:
                    logger.exception("Download listener failed")
    finally:
        with _LOCK:
            _running = False


# ── One job ──────────────────────────────────────────────────────────────────

def cancel_current() -> bool:
    """Stop the running download (the queue goes on). True if one was running."""
    return _cancel.cancel_active() > 0


def cancel_all() -> tuple[bool, int]:
    """Drop the waiting downloads and stop the running one."""
    dropped = clear_queue()
    return cancel_current(), dropped


def _wait(token, seconds: float) -> None:
    if _sleep is not None:
        _sleep(seconds)
    else:
        token.wait(seconds)
    token.check()


def _download_link(nxm: dict, api_key: str, token=None) -> str:
    from lsmm.core import nexus
    token = token or _cancel.CancelToken()
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        try:
            return nexus.get_download_link(nxm, api_key)
        except NexusRateLimitError as e:
            if attempt >= RATE_LIMIT_RETRIES:
                raise
            wait = min(e.retry_after or RATE_LIMIT_DEFAULT_WAIT, RATE_LIMIT_MAX_WAIT)
            logger.warning("Nexus rate limit, waiting %.0fs before retry", wait)
            _wait(token, wait)
    raise AssertionError("unreachable")


def _download_and_install(window, nxm: dict, api_key: str, local_path=None) -> bool:
    """Download one Nexus file (or take ``local_path``) and install it. True on success."""
    token = _cancel.register(_cancel.CancelToken(_target(nxm)))
    try:
        return _run_job(window, nxm, api_key, local_path, token)
    finally:
        _cancel.unregister(token)


def _run_job(window, nxm: dict, api_key: str, local_path, token) -> bool:
    from lsmm.core import nexus
    GLib = _glib()
    waiting = pending()
    more = f" ({waiting} more queued)" if waiting else ""

    def idle_status(text: str) -> None:
        GLib.idle_add(window.status_label.set_text, text)

    def finish() -> None:
        GLib.idle_add(window._progress_done)
        idle_status("Ready")

    dest = None
    try:
        dl_url = None
        if local_path is None:
            idle_status(f"Getting download link from Nexus...{more}")
            try:
                dl_url = _download_link(nxm, api_key, token)
            except (NxmExpiredError, _cancel.DownloadCancelled):
                raise
            except Exception as link_err:
                finish()
                _report(window, nxm, link_err, _nxm_error_message(link_err))
                return False

        file_entry = None
        try:
            files = nexus.get_mod_files(nxm["game_domain"], nxm["mod_id"], api_key)
            file_entry = next((f for f in files if f.get("file_id") == nxm["file_id"]), None)
            expected_md5 = file_entry.get("md5") if file_entry else None
        except Exception:
            expected_md5 = None

        token.check()
        slug = window._game_slug or "unknown"
        if local_path is not None:
            dest = ARCHIVES_DIR / slug / local_path.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(local_path, dest)
        else:
            filename = nexus.nxm_archive_filename(dl_url, nxm, file_entry)
            dest = ARCHIVES_DIR / slug / filename

            idle_status(f"Downloading {filename}...{more}")
            GLib.idle_add(window._progress_set, 0.0)

            def on_dl_progress(downloaded: int, total: int) -> None:
                if total > 0:
                    GLib.idle_add(window._progress_set, downloaded / total)

            nexus.download_file(dl_url, dest, on_progress=on_dl_progress,
                                expected_md5=expected_md5, cancel=token)
        # Last chance to cancel: from here on the mod goes into the game.
        token.check()
        _cancel.unregister(token)
        # The CDN URL does not always carry the archive's extension; pick
        # the format from the file content so extract() can handle it.
        dest = ensure_archive_suffix(dest)
        filename = dest.name

        idle_status(f"Installing {filename}...{more}")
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
        update_of = _take_update_target(window, nxm)
        if update_of is not None:
            from lsmm.gui.handlers.install import replace_mod
            replace_mod(window, window.engine, update_of, dest, nexus_meta)
            finish()
            GLib.idle_add(window._refresh_all)
            version = nexus_meta.get("version")
            ACTIVITY.add("Update", update_of, OK,
                         f"Updated to {version}" if version else "Updated from Nexus",
                         game=window._game_slug)
            GLib.idle_add(window._toast, f"Updated: {update_of}")
            return True

        from lsmm.gui.handlers.install import InstallCancelled, ask_fomod, install_with_choices
        kwargs = {"nexus_meta": nexus_meta}
        fomod_config = detect_fomod(dest)
        if fomod_config is not None:
            fomod_files = ask_fomod(window, fomod_config)
            if fomod_files is None:
                ACTIVITY.add("Download", filename, WARNING, "FOMOD installer cancelled",
                             game=window._game_slug)
                finish()
                return False
            kwargs["fomod_files"] = fomod_files
        try:
            install_with_choices(window, window.engine, dest, kwargs)
        except InstallCancelled:
            ACTIVITY.add("Download", filename, WARNING, "Not installed: no version chosen",
                         game=window._game_slug)
            finish()
            return False
        except ConflictError as ce:
            from lsmm.gui.handlers.install import ask_conflict
            confirmed = ask_conflict(window, ce.conflicts, filename)
            if confirmed:
                window.engine.install(dest, force=True, **kwargs)
            else:
                ACTIVITY.add("Download", filename, WARNING,
                             f"Not installed: {len(ce.conflicts)} conflicting file(s)",
                             game=window._game_slug)
                finish()
                return False

        finish()
        GLib.idle_add(window._refresh_all)
        ACTIVITY.add("Download", filename, OK, "Downloaded and installed from Nexus",
                     game=window._game_slug)
        GLib.idle_add(window._toast, f"Installed: {filename}")
        return True

    except _cancel.DownloadCancelled:
        logger.info("Download cancelled: %s", _target(nxm))
        if dest is not None and dest.exists():
            dest.unlink(missing_ok=True)
        ACTIVITY.add("Download", dest.name if dest is not None else _target(nxm), WARNING,
                     "Cancelled", game=window._game_slug)
        finish()
        waiting = pending()
        GLib.idle_add(window._toast, "Download cancelled" + (
            f" — {waiting} more waiting" if waiting else ""))
        return False
    except NxmExpiredError:
        ACTIVITY.add("Download", _target(nxm), WARNING, "Download link expired",
                     game=window._game_slug)
        finish()
        GLib.idle_add(
            window._toast,
            "This Nexus download link has expired. "
            "Click 'Mod Manager Download' on Nexus again.",
        )
        return False
    except Exception as e:
        logger.exception("NXM import error")
        finish()
        _report(window, nxm, e, _nxm_error_message(e))
        return False


# ── Entry points ─────────────────────────────────────────────────────────────

def do_nxm_import(window, url: str, api_key: str):
    """Queue the file behind an nxm:// link (from "Mod Manager Download")."""
    from lsmm.core.nexus import parse_nxm

    nxm = parse_nxm(url.strip())
    if not nxm:
        window._toast("Invalid NXM URL — expected nxm://...")
        return

    if nxm.get("expires") and int(nxm["expires"]) < int(time.time()):
        window._toast("This Nexus download link has expired — click the download button again on Nexus Mods")
        return

    enqueue(window, nxm, api_key)


def queue_collection_files(window, mods: list[dict], game_domain: str, api_key: str) -> int:
    """Queue every collection file for a direct download (Nexus Premium only).

    Without the key/expires pair from a website click, Nexus hands out
    download links only to Premium accounts; callers check is_premium first.
    Returns the number of files queued.
    """
    count = 0
    for mod in mods:
        mod_id, file_id = mod.get("mod_id"), mod.get("file_id")
        if not mod_id or not file_id:
            continue
        nxm = {
            "game_domain": mod.get("game_domain") or game_domain,
            "mod_id": int(mod_id),
            "file_id": int(file_id),
        }
        enqueue(window, nxm, api_key, quiet=True)
        count += 1
    return count
