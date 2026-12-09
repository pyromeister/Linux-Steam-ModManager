import logging
import threading
from pathlib import Path

from lsmm.core.activity import ACTIVITY, ERROR, OK, WARNING
from lsmm.core.fomod import detect_fomod
from lsmm.core.installer import (
    ArchiveVariantsError, ConflictError, VariantNotFoundError, load_manifest, save_manifest,
)
from lsmm.core.config import get_nexus_api_key
from lsmm.core.nexus import md5_file, search_by_md5

logger = logging.getLogger(__name__)


def _glib():
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib as _GLib
    return _GLib


def ask_conflict(window, conflicts: list, mod_name: str) -> bool:
    """Block the calling thread until the user responds to a conflict dialog."""
    from lsmm.gui.dialogs.conflict import show_conflict_dialog
    event = threading.Event()
    result = [False]
    _glib().idle_add(show_conflict_dialog, window, conflicts, mod_name, event, result)
    event.wait()
    return result[0]


def ask_fomod(window, config) -> list | None:
    """Block calling thread until user completes FOMOD dialog. Returns file list or None."""
    from lsmm.gui.dialogs.fomod import show_fomod_dialog
    event = threading.Event()
    result = [None]

    def show():
        def callback(files):
            result[0] = files
            event.set()
        show_fomod_dialog(window, config, callback)

    _glib().idle_add(show)
    event.wait()
    return result[0]


class InstallCancelled(Exception):
    """The user closed a choice dialog (FOMOD, variant) without picking."""


def ask_variant(window, variants: list[str], archive_name: str) -> str | None:
    """Block the calling thread until the user picks one archive variant."""
    from lsmm.gui.dialogs.variant import show_variant_dialog
    event = threading.Event()
    result = [None]
    _glib().idle_add(show_variant_dialog, window, variants, archive_name, event, result)
    event.wait()
    return result[0]


def install_with_choices(window, engine, path: Path, kwargs: dict) -> None:
    """Run ``engine.install`` and ask for a variant when the archive has several.

    The chosen variant is stored in ``kwargs`` so that a forced retry after a
    conflict installs the same one. Raises InstallCancelled when the user
    closes the dialog.
    """
    try:
        engine.install(path, **kwargs)
    except ArchiveVariantsError as error:
        if not error.variants or "variant" in kwargs:
            raise
        choice = ask_variant(window, error.variants, path.name)
        if choice is None:
            raise InstallCancelled("No variant chosen") from error
        kwargs["variant"] = choice
        engine.install(path, **kwargs)


def _game(window):
    slug = getattr(window, "_game_slug", None)
    return slug if isinstance(slug, str) else None


def report_failure(window, action: str, target: str, exc: BaseException, message: str) -> None:
    """Record a failed operation and show a toast with a "Details" button."""
    entry = ACTIVITY.add(action, target, ERROR, exc=exc, game=_game(window))
    _glib().idle_add(window._toast_details, message, entry)


def _install_one(window, path, engine) -> bool:
    """Install a single archive. Returns True on success, False on failure."""
    logger.debug("_install_one: %s", path.name)
    config = detect_fomod(path)
    fomod_files = None
    if config is not None:
        logger.debug("FOMOD detected for %s — showing dialog", path.name)
        fomod_files = ask_fomod(window, config)
        if fomod_files is None:
            logger.debug("FOMOD dialog cancelled for %s", path.name)
            ACTIVITY.add("Install", path.name, WARNING, "FOMOD installer cancelled", game=_game(window))
            return False

    kwargs = {"fomod_files": fomod_files}
    if engine.supports_staging:
        kwargs["staging"] = True
    try:
        install_with_choices(window, engine, path, kwargs)
        logger.debug("Install succeeded: %s", path.name)
        ACTIVITY.add("Install", path.name, OK, game=_game(window))
        return True
    except ConflictError as ce:
        logger.debug("Conflict for %s: %d files — asking user", path.name, len(ce.conflicts))
        confirmed = ask_conflict(window, ce.conflicts, path.name)
        if confirmed:
            try:
                engine.install(path, force=True, **kwargs)
                logger.debug("Force-install succeeded: %s", path.name)
                ACTIVITY.add("Install", path.name, OK, "Overwrote conflicting files", game=_game(window))
                return True
            except Exception as e:
                logger.exception("Force-install failed: %s", path.name)
                report_failure(window, "Install", path.name, e, f"Failed: {path.name} — {e}")
                return False
        logger.debug("Conflict not resolved — skipping %s", path.name)
        ACTIVITY.add("Install", path.name, WARNING,
                     f"Skipped: {len(ce.conflicts)} conflicting file(s)", game=_game(window))
        return False
    except InstallCancelled:
        ACTIVITY.add("Install", path.name, WARNING, "No variant chosen", game=_game(window))
        return False
    except Exception as e:
        logger.exception("Install failed: %s", path.name)
        report_failure(window, "Install", path.name, e, f"Failed: {path.name} — {e}")
        return False


def replace_mod(window, engine, mod_name: str, archive: Path, nexus_meta: dict | None) -> None:
    """Replace an installed mod with a newer archive, keeping its name.

    The old version is removed first so files dropped by the new version do
    not linger. If installing the new version fails, the old version is put
    back from its cached archive (when there is one) and the error re-raised.
    """
    old_entry = load_manifest(engine.game_slug).get(mod_name) or {}
    old_archive = old_entry.get("archive_cache") or old_entry.get("archive")
    staging_kwargs = {"staging": True} if engine.supports_staging else {}

    fomod_files = None
    config = detect_fomod(archive)
    if config is not None:
        fomod_files = ask_fomod(window, config)
        if fomod_files is None:
            raise RuntimeError("FOMOD installer cancelled — mod not updated")

    kwargs = {"mod_name": mod_name, "force": True, "nexus_meta": nexus_meta,
              "fomod_files": fomod_files, **staging_kwargs}
    old_variant = old_entry.get("variant")
    if old_variant:
        kwargs["variant"] = old_variant

    engine.uninstall(mod_name)
    try:
        try:
            install_with_choices(window, engine, archive, kwargs)
        except VariantNotFoundError:
            if kwargs.get("variant") != old_variant or not old_variant:
                raise
            # The new release renamed its variant folders: ask again.
            kwargs.pop("variant")
            install_with_choices(window, engine, archive, kwargs)
    except Exception:
        logger.exception("Update install failed for %s — restoring old version", mod_name)
        if old_archive and Path(old_archive).is_file():
            restore = {"mod_name": mod_name, "force": True,
                       "nexus_meta": old_entry.get("nexus"), **staging_kwargs}
            if old_variant:
                restore["variant"] = old_variant
            try:
                engine.install(Path(old_archive), **restore)
            except Exception:
                logger.exception("Restoring %s from %s failed", mod_name, old_archive)
        raise


def _enrich_from_md5(window, path: Path, mod_name: str) -> None:
    """Background: compute MD5, query Nexus, patch manifest nexus sub-dict if matched."""
    api_key = get_nexus_api_key()
    if not api_key:
        return
    engine = window.engine
    if engine is None:
        return
    game_domain = (getattr(engine, "profile", None) or {}).get("nexus_domain")
    if not game_domain:
        return

    try:
        md5 = md5_file(path)
        result = search_by_md5(game_domain, md5, api_key)
    except Exception as e:
        logger.debug("MD5 Nexus lookup failed for %s: %s", path.name, e)
        return

    if not result:
        return

    manifest = load_manifest(engine.game_slug)
    entry = manifest.get(mod_name)
    if entry is None:
        return
    # Only enrich when the entry has no existing Nexus metadata
    if entry.get("nexus"):
        return

    entry["nexus"] = {
        "mod_id": result["mod_id"],
        "file_id": result["file_id"],
        "version": result.get("version"),
        "url": result.get("url"),
    }
    if result.get("uploaded_timestamp"):
        entry["nexus"]["uploaded_timestamp"] = result["uploaded_timestamp"]
    save_manifest(manifest, engine.game_slug)
    _glib().idle_add(window._refresh_mods)


def install_batch(window, paths: list):
    if window._installing:
        window._toast("Installation already in progress")
        return

    window._installing = True

    def run():
        logger.debug("install_batch: %d archive(s)", len(paths))
        _glib().idle_add(window._progress_start_pulse)
        succeeded = 0
        for i, path in enumerate(paths):
            logger.debug("Starting install %d/%d: %s", i + 1, len(paths), path.name)
            _glib().idle_add(
                window.status_label.set_text,
                f"Installing {path.name} ({i + 1}/{len(paths)})..."
            )
            if _install_one(window, path, window.engine):
                succeeded += 1
                mod_name = path.stem
                threading.Thread(
                    target=_enrich_from_md5,
                    args=(window, path, mod_name),
                    daemon=True,
                ).start()
            else:
                logger.debug("Install skipped/failed: %s", path.name)

        logger.debug("install_batch done: %d/%d succeeded", succeeded, len(paths))
        window._installing = False
        _glib().idle_add(window._progress_done)
        _glib().idle_add(window.status_label.set_text, "Ready")
        _glib().idle_add(window._refresh_all)
        if len(paths) > 1:
            failed = len(paths) - succeeded
            msg = f"Installed {succeeded}/{len(paths)}"
            if failed:
                msg += f" — {failed} failed"
            _glib().idle_add(window._toast, msg)

    threading.Thread(target=run, daemon=True).start()


def do_uninstall(window, mod_name: str):
    def run():
        try:
            window.engine.uninstall(mod_name)
        except Exception as e:
            logger.exception("Uninstall failed: %s", mod_name)
            _glib().idle_add(window._refresh_all)
            report_failure(window, "Uninstall", mod_name, e, f"Uninstall failed: {mod_name} — {e}")
            return
        ACTIVITY.add("Uninstall", mod_name, OK, game=_game(window))
        _glib().idle_add(window._refresh_all)
        _glib().idle_add(window._update_setup_btn)
        _glib().idle_add(window._toast, f"Uninstalled: {mod_name}")
    threading.Thread(target=run, daemon=True).start()
