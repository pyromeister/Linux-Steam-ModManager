import logging
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib

from lsmm.core.activity import ACTIVITY, OK, WARNING
from lsmm.core.config import ARCHIVES_DIR, get_nexus_api_key

log = logging.getLogger(__name__)


def _idle_once(fn, *args) -> None:
    """Run ``fn(*args)`` once on the main loop.

    GLib.idle_add repeats a callback for as long as it returns something
    truthy. Functions that return a window or session (show_update_results,
    start_browser_updates) would otherwise run again and again (#146).
    """
    def call():
        fn(*args)
        return GLib.SOURCE_REMOVE

    GLib.idle_add(call)


def nexus_entries(manifest: dict, game_slug: str) -> list[tuple[str, dict]]:
    """Installed mods of this game that can be checked on Nexus: (name, nexus meta)."""
    out = []
    for mod_name, entry in manifest.items():
        if entry.get("game") not in (None, game_slug):
            continue
        nx = entry.get("nexus")
        if not nx or not nx.get("game_domain") or not nx.get("mod_id"):
            continue
        if not nx.get("file_id"):
            # Without the installed file we can't tell what is newer.
            continue
        out.append((mod_name, nx))
    return out


def save_uploaded_dates(window, slug: str, stamps: dict) -> None:
    """Keep the upload dates an update check learnt; runs on the main loop."""
    from lsmm.core.installer import set_uploaded_timestamps
    try:
        changed = set_uploaded_timestamps(slug, stamps)
    except Exception:
        log.debug("Could not save upload dates", exc_info=True)
        return
    if changed and slug == getattr(window, "_game_slug", None) and hasattr(window, "_refresh_mods"):
        window._refresh_mods()


def check_status(index: int, total: int, mod_name: str) -> str:
    return f"Checking for updates {index}/{total}: {mod_name}…"


_CHECK_LOCK = threading.Lock()
_check_running = False


def do_check_updates(window, api_key: str):
    """Check every Nexus mod once, in a worker; a second click while it runs is ignored."""
    from lsmm.core.nexus import check_update
    from lsmm.core.installer import load_manifest
    from lsmm.gui.dialogs.update_results import show_update_results

    global _check_running
    with _CHECK_LOCK:
        if _check_running:
            window._toast("Update check is already running")
            return
        _check_running = True

    slug = window._game_slug

    def run():
        global _check_running
        updates: list = []
        errors: list = []
        stamps: dict = {}
        try:
            GLib.idle_add(window.status_label.set_text, "Checking for updates...")
            entries = nexus_entries(load_manifest(window._game_slug), window._game_slug)
            total = len(entries)
            # One request per mod, each exactly once: a plain for loop over a fixed list.
            for index, (mod_name, nx) in enumerate(entries, start=1):
                GLib.idle_add(window.status_label.set_text, check_status(index, total, mod_name))
                GLib.idle_add(window._progress_set, (index - 1) / total)
                try:
                    # The installed file's upload date comes with the same
                    # answer: no extra request for the date column.
                    installed: dict = {}
                    latest = check_update(nx["game_domain"], nx["mod_id"], nx["file_id"], api_key,
                                          current_version=nx.get("version") or "",
                                          installed_info=installed)
                    if installed.get("uploaded_timestamp"):
                        stamps[mod_name] = installed["uploaded_timestamp"]
                    if latest:
                        updates.append((
                            mod_name,
                            str(nx.get("file_id", "?")),
                            latest.get("version") or str(latest.get("file_id", "?")),
                            nx["game_domain"],
                            nx["mod_id"],
                            latest.get("file_id"),
                            nx.get("version") or "",
                            latest.get("uploaded_timestamp"),
                        ))
                except Exception as e:
                    errors.append(f"{mod_name}: {e}")
        except Exception as e:
            errors.append(f"Update check failed: {e}")
        finally:
            with _CHECK_LOCK:
                _check_running = False
            GLib.idle_add(window._progress_done)
            GLib.idle_add(window.status_label.set_text, "Ready")
        if slug and stamps:
            _idle_once(save_uploaded_dates, window, slug, dict(stamps))
        if slug and hasattr(window, "set_known_updates"):
            _idle_once(window.set_known_updates, slug, list(updates))
        _idle_once(show_update_results, window, updates, errors)

    threading.Thread(target=run, daemon=True).start()


def update_all_async(window, updates: list):
    """Update exactly the given mods (the rows ticked in the update dialog).

    Premium accounts download one mod after the other. Free accounts may not
    request download links, so instead of opening every Nexus page at once the
    mods go through the step-by-step guide: one page, one click on
    "Mod Manager Download", the update is installed, then the next page.
    """
    from lsmm.core.installer import ensure_archive_suffix
    from lsmm.core import nexus
    from lsmm.core.nexus import get_download_link, download_file, nxm_archive_filename

    from lsmm.core import cancel as _cancel

    api_key = get_nexus_api_key()
    updates = list(updates)
    # Cancel stops the running download and skips the mods after it; a mod
    # that is already being replaced finishes first.
    token = _cancel.register(_cancel.CancelToken("Update"))

    def run():
        try:
            _run()
        finally:
            _cancel.unregister(token)

    def _run():
        from lsmm.gui.handlers.install import replace_mod, report_failure

        browser_mods = []
        updated = 0
        failed = 0
        cancelled = False
        try:
            premium = nexus.is_premium(api_key)
        except Exception:
            premium = None  # unknown: try the API, fall back to the browser on 403

        total = len(updates)
        for index, row in enumerate(updates, start=1):
            mod_name, _old_fid, new_ver, game_domain, mod_id, new_file_id, *_ = row
            if premium is False:
                browser_mods.append(row)
                continue
            nxm = {"game_domain": game_domain, "mod_id": mod_id, "file_id": new_file_id}
            dest = None
            try:
                token.check()
                GLib.idle_add(window.status_label.set_text,
                              update_status(index, total, mod_name))
                dl_url = get_download_link(nxm, api_key)
                filename = nxm_archive_filename(dl_url, nxm)
                slug = window._game_slug or "unknown"
                dest = ARCHIVES_DIR / slug / filename

                def on_progress(downloaded, total_bytes):
                    if total_bytes > 0:
                        GLib.idle_add(window._progress_set, downloaded / total_bytes)

                GLib.idle_add(window._progress_set, 0.0)
                download_file(dl_url, dest, on_progress=on_progress, cancel=token)
                token.check()
                dest = ensure_archive_suffix(dest)
                GLib.idle_add(window._progress_start_pulse)
                nexus_meta = dict(nxm)
                if new_ver and new_ver != str(new_file_id):
                    nexus_meta["version"] = new_ver
                uploaded = row[7] if len(row) > 7 else None
                if uploaded:
                    nexus_meta["uploaded_timestamp"] = uploaded
                replace_mod(window, window.engine, mod_name, dest, nexus_meta)
                ACTIVITY.add("Update", mod_name, OK, f"Updated to {new_ver}",
                             game=window._game_slug)
                updated += 1
            except _cancel.DownloadCancelled:
                if dest is not None:
                    dest.unlink(missing_ok=True)
                cancelled = True
                skipped = total - index + 1
                ACTIVITY.add("Update", mod_name, WARNING,
                             f"Cancelled ({skipped} mod{'s' if skipped != 1 else ''} not updated)",
                             game=window._game_slug)
                break
            except Exception as e:
                if "403" in str(e):
                    browser_mods.append(row)
                else:
                    failed += 1
                    report_failure(window, "Update", mod_name, e,
                                   f"Update failed for {mod_name}: {e}")

        GLib.idle_add(window._progress_done)
        GLib.idle_add(window.status_label.set_text, "Ready")
        GLib.idle_add(window._refresh_all)
        if cancelled:
            GLib.idle_add(window._toast, f"Update cancelled — {updated} mod{'s' if updated != 1 else ''} updated")
        elif browser_mods:
            _idle_once(start_browser_updates, window, browser_mods, api_key)
        else:
            GLib.idle_add(window._toast, update_summary(updated, failed))

    threading.Thread(target=run, daemon=True).start()


def browser_update_mods(rows: list) -> list[dict]:
    """Update rows as entries for the step-by-step guide (one per Nexus mod)."""
    mods, seen = [], set()
    for mod_name, _old_fid, _new_ver, game_domain, mod_id, new_file_id, *_ in rows:
        key = (game_domain, int(mod_id))
        if key in seen:
            continue
        seen.add(key)
        mods.append({"game_domain": game_domain, "mod_id": int(mod_id),
                     "file_id": new_file_id, "name": mod_name})
    return mods


def start_browser_updates(window, rows: list, api_key: str):
    """Walk a free account through the updates, one Nexus page at a time."""
    from lsmm.gui.handlers import nxm

    mods = browser_update_mods(rows)
    for mod_name, _old, _ver, game_domain, mod_id, *_ in rows:
        nxm.expect_update(game_domain, mod_id, mod_name)
    if not mods:
        return None
    from lsmm.gui.dialogs import modpack_guide
    return modpack_guide.start(window, mods, mods[0]["game_domain"], api_key, kind="update")


def update_status(index: int, total: int, mod_name: str) -> str:
    return f"Updating {index}/{total}: {mod_name}…"


def update_summary(updated: int, failed: int) -> str:
    if failed == 0:
        return "All mods updated" if updated else "Nothing updated"
    return f"Updated {updated}/{updated + failed} — {failed} failed"
